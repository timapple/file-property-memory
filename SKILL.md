---
name: file-property-memory
description: Remember a file's physical properties (encoding, BOM, line endings, final newline, indent) in $(workspace)/.dsh/file-property-memory and consult them before reading/editing a file. Use when a task reads, writes, edits, converts, or generates text files and byte fidelity matters (CRLF vs LF, BOM, UTF-8 vs UTF-16, tabs vs spaces).
---

# File Property Memory

Per-file record of physical conventions that `read` hides (BOM, CRLF, UTF-16,
final newline, tabs). Store: `$(workspace)/.dsh/file-property-memory/`.

`$SCRIPT` = `scripts/fileprops.py` in this skill's base directory (the loader
reports it). The script finds the workspace itself (`--workspace`, then
`$DSH_WORKSPACE`, then nearest `.dsh` ancestor). It handles all byte-fidelity
mechanics; you only follow this loop.

## Loop

1. **Before touching any file** (read, edit, generate):

   ```
   python "$SCRIPT" <path> --prepare
   ```

   It looks up the record, probes+records if unknown/stale, and prints one line:
   `FPM new|known kind=text eol=crlf enc=utf-8 bom=1 fnl=1 ind=space:2`.
   If `kind=binary` — do not read the bytes as text; use the record only.
   If it reports `FPM error …` and exits 1 — the path is missing/unreadable.

2. **Write back through the script** when you are replacing file content:

   ```
   python "$SCRIPT" <path> --edit --text "<new content>" --via "<tool>"
   ```

   (or `--stdin`). It preserves the recorded encoding, BOM, EOL and
   final-newline and refreshes the record. If the path is **new** (no record
   and no file), the same call creates it as UTF-8 without BOM, with a final
   newline and the platform EOL (`crlf` on Windows, `lf` elsewhere);
   `--eol lf|crlf` overrides that (or converts an existing file), `--eol auto`
   keeps the recorded style. If you must use `edit`/`write` instead,
   **check afterwards** (`--prepare` again, or `--write`) — those tools often
   normalise CRLF/BOM.

3. **Record what tools tell you** (diff "no newline at end of file", linter
   "CRLF", compiler "mixed line endings") without re-reading the file:

   ```
   python "$SCRIPT" <path> --merge eol=crlf final_newline=false --via "git diff"
   ```

4. **After your own edit** you cannot re-probe right now:

   ```
   python "$SCRIPT" <path> --stale --via edit --preserved true
   ```

   (`stale=1` / `sha256: null` → re-probe before trusting.)

## Rules (the part that is not automated)

- Never guess encoding from the extension: `confidence` stays `inferred`
  unless bytes were observed. Only `--prepare`/`--write`/`--edit` make it
  `verified`.
- Preserve `indent` style/width and `max_line_length` when generating new
  lines; do not re-indent existing lines. `mixed=1` is a red flag — don't
  silently add to it.
- New file on Windows: create it through `--edit` (default `eol=crlf`), or
  use the `eol=` the repo's `.gitattributes` sets for the path with `--eol`.
  `write`/`apply_patch` emit LF unless `\r\n` is already in the text.
- `eol=mixed`: ask the user before normalising.
- Bytes beat the record: if a re-probe contradicts the record, trust the
  bytes, update (`--write`), and tell the user.
- Noise paths (node_modules, .git, bin, obj, dist, build, .venv, *.tmp, *.bak,
  *.pyc, *.log, …) are skipped automatically; `--force` only on request.
- Don't store secrets — properties only, never content snippets.
- Do not probe files > ~50 MB unless the hash is really needed.

## Other commands

`--show` (record JSON), `--list`, `--write` (probe+merge, `--quiet`),
`--edit` (rewrite preserving bytes; creates a new file),
`--eol lf|crlf|auto`, `--merge f=v…`, `--stale`, `--store`, `--pretty`,
`--no-hash`, `--force`, `--workspace <dir>`. Schema/keys/merge rules:
`references/store-format.md` (load only if you need to edit a record by hand).
