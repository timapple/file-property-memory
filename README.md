# file-property-memory

[![tests](https://github.com/timapple/file-property-memory/actions/workflows/tests.yml/badge.svg?branch=main)](https://github.com/timapple/file-property-memory/actions/workflows/tests.yml)

A DeepSeek Harness (DSH) skill that remembers a file's physical properties —
encoding, BOM, line-ending style, final newline, indentation — and consults
that memory before a file is read or edited.

The goal is simple: editing a file should not silently change a UTF-8 BOM into
plain UTF-8, CRLF into LF, or a tab-indented file into spaces. The skill stores
one small JSON record per file under `$(workspace)/.dsh/file-property-memory/`
and gives the agent a compact contract line before it touches the file.

## What it does

- `--prepare <file>` looks up the record, probes and records a new or stale
  file, and prints one line such as:

  ```text
  FPM known kind=text eol=crlf enc=utf-8 bom=1 fnl=1 ind=space:2
  ```

  A missing or unreadable path prints `FPM error …` and exits 1.

- `--edit <file> --text ...` or `--edit <file> --stdin` writes text through the
  script, preserving the recorded encoding, BOM, EOL and final newline. A
  missing path is created as UTF-8 without BOM, with a final newline and the
  platform EOL (CRLF on Windows, LF elsewhere); `--eol lf|crlf` overrides the
  style and `--eol auto` keeps the recorded one.
- `--merge field=value ... --via "<tool>"` records facts reported by other
  tools, such as a diff saying `no newline at end of file`.
- `--stale --via edit` marks a record as needing a re-probe after an edit.
- Binary and temporary/build paths are detected and excluded from the store.
- The script is standard library only and never sends data anywhere.

## Requirements

- Python 3.9 or newer
- DeepSeek Harness (DSH) with filesystem skill discovery

No third-party packages are required.

## Install

Clone the repository into a DSH skill root. For the current user on
PowerShell:

```powershell
New-Item -ItemType Directory -Force "$HOME\.dsh\skills" | Out-Null
git clone https://github.com/timapple/file-property-memory.git "$HOME\.dsh\skills\file-property-memory"
```

For one workspace only, clone it into that workspace instead:

```powershell
git clone https://github.com/timapple/file-property-memory.git ".dsh\skills\file-property-memory"
```

DSH discovers a skill as `<root>/<name>/SKILL.md`, so the cloned directory must
keep its name. The skill automatically finds the workspace using `--workspace`,
`$DSH_WORKSPACE`, or the nearest ancestor containing a `.dsh` directory.

## Usage

The skill instructions tell the agent when to call the helper. It can also be
used directly:

```powershell
# Before touching a file
python "$HOME\.dsh\skills\file-property-memory\scripts\fileprops.py" .\src\app.py --prepare

# Replace content while preserving the recorded byte conventions
python "$HOME\.dsh\skills\file-property-memory\scripts\fileprops.py" .\src\app.py --edit --text "print('hello')`n" --via edit

# Record an observation from another tool
python "$HOME\.dsh\skills\file-property-memory\scripts\fileprops.py" .\src\app.py --merge eol=crlf --via "git diff"

# Inspect or list records
python "$HOME\.dsh\skills\file-property-memory\scripts\fileprops.py" .\src\app.py --show --pretty
python "$HOME\.dsh\skills\file-property-memory\scripts\fileprops.py" --list
```

| Command | Purpose |
|---|---|
| `<file>` | Probe and print the full JSON record |
| `<file> --prepare` | One-line contract; probe and record if new or stale |
| `<file> --edit --text "..."` / `--stdin` | Rewrite as text, preserving recorded properties |
| `<file> --write` | Probe and merge into the store (`--quiet` suppresses output) |
| `<file> --merge field=value ...` | Merge tool-observed fields as inferred |
| `<file> --stale` | Set `sha256: null` and `stale: true` after an edit |
| `<file> --show` | Print the stored JSON record |
| `<file> --brief` | Probe and print only the compact contract line |
| `--list` | List record keys and stored paths |
| `--store` | Print the store directory |

Other flags: `--pretty`, `--no-hash`, `--via <who>`, `--detail <text>`,
`--preserved true|false`, `--force`, `--workspace <dir>`, `--quiet`,
`--eol auto|crlf|lf`.

## What is stored

One `<encoded-key>.json` per path. A record includes:

- `kind`: `text`, `binary` or `empty`
- `encoding`, `bom`, `eol`, `eol_counts`, `final_newline`
- `indent`: `{style, width, mixed}`, plus line and whitespace statistics
- `sha256`, `mtime`, `confidence`, `stale`
- `first_seen`, `last_seen`, and an append-only `events` list

No file contents are stored. The complete schema, path-key rules and merge
rules are in [references/store-format.md](references/store-format.md).

The store is runtime state and is not meant to be committed. If the workspace
uses Git, add `.dsh/` to its `.gitignore`; this repository's own root
`.gitignore` does exactly that.

## Limitations

- Binary files are detected and only their size, hash and guessed MIME type are
  recorded. Do not pass binary files to `--edit`.
- Mixed line endings are reported as `eol=mixed`. `--edit` normalizes them to
  LF unless `--eol crlf|lf` is given; ask the user before editing such a file.
- Probes read the whole file into memory to compute metadata and the hash.
  Avoid probing very large files unless the hash is needed.
- Path-key lookups are case-insensitive, and one record represents one path;
  symlink and network-share edge cases are not specially tracked.
- The skill is DSH-specific; the CLI itself can still be used independently.

## Development

Run the test suite with the standard library:

```powershell
python -m unittest discover -s tests -v
```

The repository layout is:

```text
SKILL.md                     skill instructions
scripts/fileprops.py         metadata probe and store helper
references/store-format.md   record format reference
tests/test_fileprops.py      stdlib tests
.github/workflows/tests.yml  CI on Python 3.9, 3.12 and 3.13
```

## License

MIT. See [LICENSE](LICENSE).
