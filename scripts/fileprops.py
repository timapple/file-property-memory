#!/usr/bin/env python3
"""fileprops.py — probe and remember a file's physical properties.

Prints one JSON object describing encoding, BOM, line endings, final newline,
indentation, trailing whitespace, max line length, non-ASCII count, size,
sha256, mtime, kind (text/empty/binary) and a confidence marker.

Never modifies the target file. The store lives at
<workspace>/.dsh/file-property-memory/ (one JSON record per path).

Usage:
  python fileprops.py <path> [--pretty] [--no-hash]          # probe only
  python fileprops.py <path> --write [--quiet]               # probe + merge into store
  python fileprops.py <path> --show                          # print stored record
  python fileprops.py <path> --edit [--text T | --stdin] [--eol crlf|lf|auto]
                                       # rewrite preserving bytes; a missing path is created
  python fileprops.py <path> --merge eol=crlf --via git --detail "diff says CRLF"
  python fileprops.py <path> --stale --via edit              # after an edit: sha256=null
  python fileprops.py --store                                # print store dir
  python fileprops.py --list                                 # list record keys

Exit codes: 0 ok, 1 file missing/unreadable, 2 bad usage.
"""

import argparse
import codecs
import datetime as _dt
import fnmatch
import hashlib
import json
import mimetypes
import os
import re
import sys

SNIFF_BYTES = 8192

# Byte-order marks, longest first (UTF-32 must be checked before UTF-16).
BOMS = [
    (codecs.BOM_UTF32_LE, "utf-32-le"),
    (codecs.BOM_UTF32_BE, "utf-32-be"),
    (codecs.BOM_UTF8, "utf-8"),
    (codecs.BOM_UTF16_LE, "utf-16-le"),
    (codecs.BOM_UTF16_BE, "utf-16-be"),
]

# Candidate codecs to try when there is no BOM. Order matters: UTF-8 first,
# then the common Windows single-byte codepages, then latin-1 (always decodes).
FALLBACK_CODECS = ["utf-8", "cp1251", "cp1252", "cp1250", "latin-1"]

# Paths we never want records for (noise). Matched on path segments and names.
NOISE_DIRS = {"node_modules", ".git", "bin", "obj", "dist", "build", "out",
              "__pycache__", ".venv", "venv", ".idea", ".vs", "target"}
NOISE_GLOBS = ["*.tmp", "*.temp", "*.swp", "*.swo", "*.bak", "*.orig",
               "*.pyc", "*.pyo", "*~", "*.log", ".DS_Store", "Thumbs.db"]


def now_iso():
    return _dt.datetime.now(_dt.timezone.utc).isoformat(timespec="seconds")


def find_workspace(explicit=None):
    """Workspace root: --workspace, $DSH_WORKSPACE, then the nearest ancestor
    of the cwd that contains a .dsh directory; else cwd."""
    if explicit:
        return os.path.abspath(explicit)
    env = os.environ.get("DSH_WORKSPACE")
    if env:
        return os.path.abspath(env)
    cwd = os.getcwd()
    cur = cwd
    while True:
        if os.path.isdir(os.path.join(cur, ".dsh")):
            return cur
        parent = os.path.dirname(cur)
        if parent == cur:
            break
        cur = parent
    return cwd


def store_dir(workspace):
    return os.path.join(workspace, ".dsh", "file-property-memory")


def is_noise(path, workspace):
    """True for temp/build/editor paths that should not get a record."""
    ap = os.path.abspath(path)
    try:
        rel = os.path.relpath(ap, workspace)
    except ValueError:
        rel = ap
    parts = [p for p in re.split(r"[\\/]+", rel) if p and p not in (".", "..")]
    for p in parts[:-1]:
        if p.lower() in NOISE_DIRS:
            return True
    name = parts[-1] if parts else ""
    for pat in NOISE_GLOBS:
        if fnmatch.fnmatch(name, pat):
            return True
    return False


def encode_key(path, workspace):
    """Workspace-relative path with forward slashes; absolute path otherwise.
    Percent-encode characters that are unsafe in a filename."""
    ap = os.path.abspath(path)
    try:
        rel = os.path.relpath(ap, workspace)
    except ValueError:  # different drive on Windows
        rel = ap
    if rel.startswith("..") or os.path.isabs(rel) or os.path.splitdrive(rel)[0]:
        key = ap.replace("\\", "/")
    else:
        key = rel.replace("\\", "/")
    unsafe = '%/\\:*?"<>|'
    out = []
    for ch in key:
        if ch in unsafe or ord(ch) < 32:
            out.append("%%%02X" % ord(ch))
        else:
            out.append(ch)
    enc = "".join(out).rstrip(" .")
    return enc, key


def record_path(path, workspace):
    enc, _ = encode_key(path, workspace)
    return os.path.join(store_dir(workspace), enc + ".json")


def looks_binary(data):
    if not data:
        return False
    if b"\x00" in data:
        return True
    # Control bytes other than tab/LF/CR/FF/ESC are a strong binary signal.
    bad = sum(1 for b in data if b < 0x09 or (0x0E <= b < 0x20 and b != 0x1B))
    return bad / len(data) > 0.10


def decode_text(raw, head):
    """Return (encoding, bom_flag, text). Tries BOM first, then candidates."""
    for bom, name in BOMS:
        if raw.startswith(bom):
            codec = name
            try:
                text = raw[len(bom):].decode(codec)
            except UnicodeDecodeError:
                text = raw[len(bom):].decode(codec, errors="replace")
            return codec, True, text
    for codec in FALLBACK_CODECS:
        try:
            return codec, False, raw.decode(codec)
        except UnicodeDecodeError:
            continue
    return "latin-1", False, raw.decode("latin-1")


def eol_stats(text):
    crlf = text.count("\r\n")
    lf = text.count("\n") - crlf
    cr = text.count("\r") - crlf
    counts = {"crlf": crlf, "lf": lf, "cr": cr}
    non_zero = [k for k, v in counts.items() if v]
    if not non_zero:
        eol = "none"
    elif len(non_zero) == 1:
        eol = non_zero[0]
    else:
        eol = "mixed"
    return eol, counts


def indent_stats(lines):
    styles = {"tab": 0, "space": 0}
    widths = {}
    mixed = False
    for line in lines:
        m = re.match(r"^([ \t]+)", line)
        if not m:
            continue
        ws = m.group(1)
        if "\t" in ws and " " in ws:
            mixed = True
        if ws.startswith("\t"):
            styles["tab"] += 1
        elif ws.startswith(" "):
            styles["space"] += 1
            widths[len(ws)] = widths.get(len(ws), 0) + 1
    if styles["tab"] == 0 and styles["space"] == 0:
        style = "none"
    elif styles["tab"] > styles["space"]:
        style = "tab"
    else:
        style = "space"
    width = None
    if style == "space" and widths:
        cand = [w for w in widths if w > 0]
        if cand:
            width = sorted(cand, key=lambda w: (-widths[w], w))[0]
    if style == "tab":
        width = None
    return {"style": style, "width": width, "mixed": mixed}


def analyze_lines(text):
    lines = text.splitlines()
    total = len(lines)
    trailing_ws = sum(1 for ln in lines if ln.rstrip(" \t") != ln)
    max_len = max((len(ln) for ln in lines), default=0)
    non_ascii = sum(1 for ch in text if ord(ch) > 127)
    ind = indent_stats(lines)
    return {
        "total_lines": total,
        "trailing_ws_lines": trailing_ws,
        "max_line_length": max_len,
        "non_ascii_chars": non_ascii,
        "indent": ind,
    }


def mime_guess(path):
    mt, _ = mimetypes.guess_type(path)
    return mt


def probe(path, do_hash=True):
    rec = {"path": path}
    try:
        st = os.stat(path)
        rec["size"] = st.st_size
        rec["mtime"] = _dt.datetime.fromtimestamp(st.st_mtime, _dt.timezone.utc).isoformat(timespec="seconds")
    except OSError as exc:
        rec.update({"errors": [str(exc)], "confidence": "verified"})
        return rec

    try:
        with open(path, "rb") as fh:
            raw = fh.read()
    except OSError as exc:
        rec.update({"errors": [str(exc)], "confidence": "verified"})
        return rec

    if do_hash:
        rec["sha256"] = hashlib.sha256(raw).hexdigest()
    else:
        rec["sha256"] = None

    if len(raw) == 0:
        rec.update({"kind": "empty", "encoding": None, "bom": False, "eol": "none",
                    "final_newline": False, "total_lines": 0,
                    "indent": {"style": "none", "width": None, "mixed": False},
                    "trailing_ws_lines": 0, "max_line_length": 0,
                    "non_ascii_chars": 0, "has_cr_only_lines": False,
                    "confidence": "verified"})
        return rec

    head = raw[:SNIFF_BYTES]
    # A BOM decides text before binary sniffing: UTF-16/UTF-32 text is full of
    # NUL bytes and would otherwise be misclassified as binary.
    has_bom = any(raw.startswith(bom) for bom, _ in BOMS)
    if not has_bom and looks_binary(head):
        rec.update({"kind": "binary", "confidence": "verified"})
        mg = mime_guess(path)
        if mg:
            rec["mime_guess"] = mg
        return rec

    encoding, bom, text = decode_text(raw, head)
    eol, counts = eol_stats(text)
    rec["kind"] = "text"
    rec["encoding"] = encoding
    rec["bom"] = bom
    rec["eol"] = eol
    rec["eol_counts"] = counts
    rec["final_newline"] = text.endswith(("\n", "\r"))
    rec["has_cr_only_lines"] = counts["cr"] > 0
    rec.update(analyze_lines(text))
    rec["confidence"] = "verified"
    return rec


# ---------------------------------------------------------------------------
# Store


def load_record(path, workspace):
    rp = record_path(path, workspace)
    if os.path.isfile(rp):
        try:
            with open(rp, "r", encoding="utf-8") as fh:
                return json.load(fh), rp
        except (OSError, ValueError):
            return None, rp
    return None, rp


def save_record(rp, rec):
    os.makedirs(os.path.dirname(rp), exist_ok=True)
    with open(rp, "w", encoding="utf-8", newline="\n") as fh:
        json.dump(rec, fh, indent=2, ensure_ascii=False)
        fh.write("\n")


def merge_into_store(rec, workspace, mode="probe", via="fileprops.py",
                     fields=None, detail=None, preserved=None, force=False,
                     path=None):
    """Merge `rec` into the store.
    mode 'probe': replace observed fields, confidence verified.
    mode 'tool-observation': merge only `fields`, mark inferred.
    mode 'edit': set sha256 null + stale true, keep everything else.
    """
    # `rec["path"]` is store-facing; the real path keeps cwd-independent keys.
    if path is not None:
        old, rp = find_record_ci(path, workspace)
    else:
        old, rp = load_record(rec["path"], workspace)
    ts = now_iso()
    merged = dict(old) if old else {}
    if mode == "probe":
        merged.update(rec)
        merged["confidence"] = rec.get("confidence", "verified")
        merged["stale"] = False
    elif mode == "edit":
        merged.setdefault("path", rec["path"])
        merged["sha256"] = None
        merged["stale"] = True
    else:
        for f in (fields or rec.keys()):
            if f in rec:
                merged[f] = rec[f]
        merged.setdefault("path", rec["path"])
        if merged.get("confidence") != "verified":
            merged["confidence"] = "inferred"
    merged.setdefault("first_seen", ts)
    merged["last_seen"] = ts
    events = list(old.get("events", [])) if old else []
    ev = {"ts": ts, "type": mode, "via": via}
    if detail:
        ev["detail"] = detail
    if preserved is not None:
        ev["preserved"] = preserved
    if fields:
        ev["fields"] = fields
    events.append(ev)
    merged["events"] = events
    save_record(rp, merged)
    return rp, merged


def parse_merge_args(pairs):
    """['eol=crlf', 'final_newline=false'] -> dict with typed values."""
    out = {}
    for p in pairs:
        if "=" not in p:
            raise ValueError("--merge expects field=value, got: %r" % p)
        k, v = p.split("=", 1)
        k = k.strip()
        v = v.strip()
        low = v.lower()
        if low == "true":
            val = True
        elif low == "false":
            val = False
        elif low in ("null", "none"):
            val = None
        elif re.fullmatch(r"-?\d+", v):
            val = int(v)
        elif re.fullmatch(r"-?\d+\.\d+", v):
            val = float(v)
        else:
            val = v
        out[k] = val
    return out


def store_facing_path(path, workspace):
    ap_abs = os.path.abspath(path)
    try:
        rel = os.path.relpath(ap_abs, workspace)
    except ValueError:
        rel = ap_abs
    if rel.startswith("..") or os.path.isabs(rel) or os.path.splitdrive(rel)[0]:
        return ap_abs.replace("\\", "/")
    return rel.replace("\\", "/")


# ---------------------------------------------------------------------------
# Compact front-end: prepare / edit / brief
#
# `prepare <file>` is the single call the model should make before touching a
# file. It looks up the record, probes and records if unknown or stale, and
# prints ONE short contract line instead of a JSON blob, e.g.
#   FPM known eol=crlf enc=utf-8 bom=1 fnl=1 ind=space:2 stale=0
# That keeps the always-loaded instructions and per-file output tiny.
#
# `edit <file> [--text T | --stdin]` rewrites the file as text while
# preserving the recorded encoding, BOM, EOL and final-newline, then
# re-probes and updates the record. All byte-fidelity mechanics live here so
# the model never has to remember them.

def contract_line(rec, known=True):
    kind = rec.get("kind")
    if rec.get("errors"):
        return "FPM error %s" % "; ".join(str(e) for e in rec["errors"])
    parts = ["FPM", "known" if known else "new", "kind=%s" % kind]
    if kind == "text":
        parts.append("eol=%s" % rec.get("eol"))
        parts.append("enc=%s" % rec.get("encoding"))
        parts.append("bom=%d" % (1 if rec.get("bom") else 0))
        parts.append("fnl=%d" % (1 if rec.get("final_newline") else 0))
        ind = rec.get("indent") or {}
        if ind.get("style") == "space":
            parts.append("ind=%s:%s" % (ind.get("style"), ind.get("width")))
        else:
            parts.append("ind=%s" % ind.get("style", "none"))
        if ind.get("mixed"):
            parts.append("mixed=1")
        if rec.get("has_cr_only_lines"):
            parts.append("cr=1")
    elif kind == "binary":
        if rec.get("mime_guess"):
            parts.append("mime=%s" % rec["mime_guess"])
    if rec.get("stale"):
        parts.append("stale=1")
    return " ".join(parts)


def prepare(path, workspace, force=False, quiet=False):
    """Look up; if unknown/stale, probe + record; return the contract line."""
    store_path = store_facing_path(path, workspace)
    if not os.path.exists(path):
        fresh = probe(path, do_hash=False)
        fresh["path"] = store_path
        if not quiet:
            print(contract_line(fresh, known=False))
        return fresh
    rec, rp = find_record_ci(path, workspace)
    known = rec is not None
    if rec is None or rec.get("stale") or rec.get("sha256") is None:
        fresh = probe(path, do_hash=True)
        fresh["path"] = store_path
        if fresh.get("errors"):
            if not quiet:
                print(contract_line(fresh, known=False))
            return fresh
        if is_noise(path, workspace) and not force:
            fresh["stale"] = False
            if not quiet:
                print(contract_line(fresh, known=False))
            return fresh
        rp, merged = merge_into_store(fresh, workspace, path=path)
        rec = merged
        known = known and not rec.get("stale")
    else:
        # Touch last_seen without rewriting everything.
        rec["last_seen"] = now_iso()
        save_record(rp, rec)
    if not quiet:
        print(contract_line(rec, known=known))
    return rec


def apply_edit(path, text, rec, workspace):
    """Write `text` (decoded string) preserving the record's byte conventions."""
    eol = rec.get("eol")
    # Normalise to LF first, then emit the recorded line ending.
    text = text.replace("\r\n", "\n").replace("\r", "\n")
    if eol == "crlf":
        text = text.replace("\n", "\r\n")
    elif eol == "cr":
        text = text.replace("\n", "\r")
    elif eol == "none" and "\n" in text:
        # Single-line file: the record has no newline convention; keep the
        # text as given (do not invent line endings).
        pass
    fnl = rec.get("final_newline")
    if fnl is True:
        if not text.endswith(("\n", "\r")):
            text += {"crlf": "\r\n", "lf": "\n", "cr": "\r"}.get(eol or "lf", "\n")
    elif fnl is False:
        text = text.rstrip("\r\n")
    enc = rec.get("encoding") or "utf-8"
    data = text.encode(enc, errors="replace")
    if rec.get("bom"):
        bom = {n: b for b, n in BOMS}.get(enc)
        if bom and not data.startswith(bom):
            data = bom + data
    with open(path, "wb") as fh:
        fh.write(data)


def main(argv=None):
    ap = argparse.ArgumentParser(description="Probe and remember a file's physical properties.")
    ap.add_argument("path", nargs="?")
    ap.add_argument("--pretty", action="store_true", help="indent the JSON")
    ap.add_argument("--no-hash", action="store_true", help="skip sha256")
    ap.add_argument("--quiet", action="store_true", help="suppress stdout")
    ap.add_argument("--write", action="store_true", help="probe and merge the record into the store")
    ap.add_argument("--show", action="store_true", help="print the stored record (if any)")
    ap.add_argument("--prepare", action="store_true", help="one-line contract (auto probe+record)")
    ap.add_argument("--edit", action="store_true", help="rewrite file preserving byte conventions")
    ap.add_argument("--text", default=None, help="new file text for --edit")
    ap.add_argument("--stdin", action="store_true", help="read new file text for --edit from stdin")
    ap.add_argument("--eol", default=None, choices=["auto", "crlf", "lf"],
                    help="for --edit: line ending to write (auto = recorded, or platform default for a new file)")
    ap.add_argument("--brief", action="store_true", help="compact JSON instead of full")
    ap.add_argument("--merge", nargs="+", metavar="FIELD=VALUE",
                    help="merge tool-observed fields (inferred) into the record")
    ap.add_argument("--stale", action="store_true",
                    help="mark the record stale after an edit (sha256=null)")
    ap.add_argument("--via", default="fileprops.py", help="who observed/edited (for events)")
    ap.add_argument("--detail", default=None, help="free-text detail for the event")
    ap.add_argument("--preserved", default=None, choices=["true", "false"],
                    help="for --stale: whether the edit preserved the recorded properties")
    ap.add_argument("--force", action="store_true", help="record even noise-looking paths")
    ap.add_argument("--workspace", default=None, help="workspace root (default: auto-detect)")
    ap.add_argument("--store", action="store_true", help="print the store directory and exit")
    ap.add_argument("--list", action="store_true", help="list record keys and paths")
    args = ap.parse_args(argv)
    if args.eol is not None and not args.edit:
        ap.error("--eol requires --edit")

    workspace = find_workspace(args.workspace)

    if args.store:
        print(store_dir(workspace))
        return 0
    if args.list:
        sd = store_dir(workspace)
        if not os.path.isdir(sd):
            return 0
        for name in sorted(os.listdir(sd)):
            if not name.endswith(".json"):
                continue
            fp = os.path.join(sd, name)
            try:
                with open(fp, "r", encoding="utf-8") as fh:
                    r = json.load(fh)
                print("%s\t%s" % (name[:-5], r.get("path", "?")))
            except (OSError, ValueError):
                print("%s\t<unreadable>" % name[:-5])
        return 0
    if not args.path:
        ap.error("a path is required (or use --store/--list)")

    path = args.path
    store_path = store_facing_path(path, workspace)

    if args.prepare:
        rec = prepare(path, workspace, force=args.force, quiet=args.quiet)
        return 1 if rec.get("errors") else 0

    if args.edit:
        rec, rp = find_record_ci(path, workspace)
        is_new = not os.path.exists(path)
        if rec is None:
            if is_new:
                # New file: UTF-8, no BOM, final newline, platform EOL.
                rec = {"path": store_path, "encoding": "utf-8", "bom": False,
                       "eol": "crlf" if os.name == "nt" else "lf",
                       "final_newline": True}
            else:
                rec = probe(path, do_hash=False)
                rec["path"] = store_path
        if args.eol in ("crlf", "lf"):
            rec = dict(rec)
            rec["eol"] = args.eol
        if args.text is not None:
            new_text = args.text
        elif args.stdin:
            new_text = sys.stdin.read()
        else:
            ap.error("--edit needs --text or --stdin")
        if is_new:
            os.makedirs(os.path.dirname(os.path.abspath(path)), exist_ok=True)
        apply_edit(path, new_text, rec, workspace)
        fresh = probe(path, do_hash=True)
        fresh["path"] = store_path
        rp, merged = merge_into_store(fresh, workspace, mode="probe", via=args.via, path=path)
        if not args.quiet:
            print(contract_line(merged, known=True))
        return 0

    if args.show:
        rec, rp = find_record_ci(path, workspace)
        if rec is None:
            print(json.dumps({"path": store_path, "found": False}))
            return 1
        print(json.dumps(rec, indent=2 if args.pretty else None, ensure_ascii=False))
        return 0

    if args.merge:
        try:
            vals = parse_merge_args(args.merge)
        except ValueError as exc:
            ap.error(str(exc))
        vals["path"] = store_path
        rp, merged = merge_into_store(vals, workspace, mode="tool-observation",
                                      via=args.via, fields=list(vals.keys()),
                                      detail=args.detail, path=path)
        if not args.quiet:
            print(json.dumps(merged, indent=2 if args.pretty else None, ensure_ascii=False))
        return 0

    if args.stale:
        rp, merged = merge_into_store({"path": store_path}, workspace, mode="edit",
                                      via=args.via,
                                      preserved=(args.preserved == "true") if args.preserved else None,
                                      detail=args.detail, path=path)
        if not args.quiet:
            print(json.dumps(merged, indent=2 if args.pretty else None, ensure_ascii=False))
        return 0

    rec = probe(path, do_hash=not args.no_hash)
    rec["path"] = store_path

    if args.write:
        if is_noise(path, workspace) and not args.force:
            sys.stderr.write("skipped noise path (use --force to record): %s\n" % store_path)
            if not args.quiet:
                print(json.dumps(rec, indent=2 if args.pretty else None, ensure_ascii=False))
            return 0
        rp, merged = merge_into_store(rec, workspace, path=path)
        if not args.quiet:
            print(json.dumps(merged, indent=2 if args.pretty else None, ensure_ascii=False))
        return 0

    if args.brief:
        print(contract_line(rec, known=False))
        return 0
    print(json.dumps(rec, indent=2 if args.pretty else None, ensure_ascii=False))
    return 0


def find_record_ci(path, workspace):
    """Case-insensitive record lookup (Windows paths). Returns (rec, rp)."""
    rec, rp = load_record(path, workspace)
    if rec is not None or os.path.isfile(rp):
        return rec, rp
    sd = store_dir(workspace)
    if not os.path.isdir(sd):
        return None, rp
    target = os.path.basename(rp).lower()
    for name in os.listdir(sd):
        if name.lower() == target:
            fp = os.path.join(sd, name)
            try:
                with open(fp, "r", encoding="utf-8") as fh:
                    return json.load(fh), fp
            except (OSError, ValueError):
                return None, fp
    return None, rp


if __name__ == "__main__":
    try:
        sys.stdout.reconfigure(encoding="utf-8", errors="replace")
    except Exception:
        pass
    sys.exit(main())
