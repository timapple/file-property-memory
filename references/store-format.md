# Store format

Store: `$(workspace)/.dsh/file-property-memory/`, one JSON record per path,
named `<encoded-key>.json`. Created by `fileprops.py <path> --write` /
`--prepare`; `--edit` refreshes it.

## Key

Workspace-relative path with `/` separators (`src/app/config.json`). Paths
outside the workspace use an absolute path with forward slashes
(`C:/Users/me/x.txt`) — the two shapes cannot collide. Percent-encode
`% / \ : * ? " < > |` and control chars; trim trailing spaces/dots. The
record keeps the real path in `path`. Lookups are case-insensitive (Windows).
`--prepare`, `--show`, `--merge`, `--stale`, `--edit` compute the key for you.

## Record

Text record (`kind: "text"`):

```json
{
  "path": "src/app/config.json", "kind": "text", "size": 1820,
  "encoding": "utf-8", "bom": false,
  "eol": "lf", "eol_counts": {"crlf": 0, "lf": 41, "cr": 0},
  "final_newline": true, "total_lines": 42,
  "indent": {"style": "space", "width": 2, "mixed": false},
  "trailing_ws_lines": 0, "max_line_length": 118, "non_ascii_chars": 0,
  "has_cr_only_lines": false,
  "sha256": "…", "mtime": "2026-12-15T18:38:39+00:00",
  "confidence": "verified", "stale": false,
  "first_seen": "…", "last_seen": "…",
  "events": [{"ts": "…", "type": "probe", "via": "fileprops.py"}]
}
```

| field | meaning |
|---|---|
| `kind` | `text`, `binary`, `empty` |
| `encoding`, `bom` | codec the bytes decode as; BOM present |
| `eol` | `lf`, `crlf`, `cr`, `mixed`, `none`; `eol_counts` is per-ending |
| `final_newline` | last line ends with a newline |
| `indent` | `style` tab/space/none, `width` common step, `mixed` |
| `has_cr_only_lines` | bare `\r` (old Mac) present |
| `sha256`, `mtime` | current hash/time; `sha256: null` = stale |
| `confidence` | `verified` (from bytes) or `inferred` (tool prose/guess) |
| `stale` | `true` after an unexplained edit; re-probe before trusting |
| `events` | append-only `{ts, type, via, …}`: `probe`, `tool-observation`, `edit` |

Binary record: `kind`, `size`, `sha256`, `mtime`, `mime_guess` (if known),
`confidence`. Empty: `kind: "empty"`, `encoding: null`, `eol: "none"`.

## Merge rules

- **Probe/`--prepare`/`--write`**: replace byte-derived fields; keep
  `first_seen`, `events`; `stale: false`.
- **Tool observation (`--merge`)**: merge only named fields; `confidence`
  becomes `inferred` unless already `verified`; append `tool-observation`.
- **Edit (`--stale` or `--edit`)**: `--stale` sets `sha256: null`,
  `stale: true`, appends `edit`. `--edit` re-probes and stores fresh values.
- **New file (`--edit` on a missing path)**: creates the file as UTF-8
  without BOM, `final_newline: true`, `eol` `crlf` on Windows (`lf`
  elsewhere) unless `--eol lf|crlf` overrides it; the post-write probe
  records the actual bytes.
- **Contradiction**: trust bytes — `--write` updates fields; mention it to the
  user.
