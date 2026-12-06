---
name: pyragify-export
description: Export a local repository as complete Markdown source with Pyragify and inspect its provenance manifest before handing it to an agent or reader.
---

# Export source with Pyragify

Use the project's Python 3.12+ environment with `pyragify` installed. Choose the
source repository explicitly; it need not be the current project. Use dedicated
output directories: they must not equal or contain the source root, and output
paths must not contain symlinks. A first export refuses to overwrite existing
files at artifact paths such as `index.md`; never point it at a docs or source
folder. Keep unrelated files out of output directories and do not run concurrent
exports to the same paths.

The CLI loads `pyragify.yaml` from the current working directory when present.
`--config-file` chooses another file, which must exist; supplied CLI options
override YAML values, then built-in defaults fill missing settings. Unknown
settings and wrongly typed values fail before processing. Paths are relative to the working
directory, except relative `graph.output_dir` paths, which are under `output_dir`.
Inspect the chosen config instead of inheriting unknown selection settings.

For example, save this as `pyragify-export.yaml`, adapting paths and exclusions:

```yaml
repo_path: ./my-project
output_dir: ./pyragify-output
max_words: 200000
max_file_size: 10485760
skip_patterns: ["*.log", ".env", ".env.*"]
skip_dirs: [node_modules, __pycache__, .venv, venv]
graph:
  enabled: false
```

```bash
uv run pyragify process-repo --config-file pyragify-export.yaml --repo-path ./my-project --output-dir ./pyragify-output --no-enable-graph
```

Keep graphs explicitly disabled for a source-only handoff. Each selected UTF-8
file is retained once and whole, preserving source bytes independently of parsers.
`max_words` counts whitespace-separated words, not model tokens, including
Markdown framing. Oversized source blocks or an oversized index fail the export; the error lists
every oversized file. Increase the limit or deliberately narrow selection. `max_file_size` instead excludes
oversized inputs and records the omission.

Use Git on `PATH` for worktree exports. A worktree marker or explicit `GIT_DIR`
requires successful Git discovery. If discovery fails, preserve the previous
handoff and fix the Git error before retrying. Plain directories use filesystem
discovery. Subdirectory exports apply ancestor `.gitignore` rules up to the
validated Git worktree root, including for tracked files.

Selection also applies the source root's `.dockerignore`, configured exclusions,
size limits, and binary filtering. Inspect omissions for missing tracked paths,
special files, symlinks, and excluded subtrees. Filters do not detect secrets:
inspect the result before sharing it.

Open `pyragify-output/index.md`, follow its source links, and review omissions.
Inspect `metadata.json`: `processed_files` includes fresh and cached files;
`skipped_files` records excluded files or directories and the rule behind each,
such as `Git ignore rule`, `Configured skip directory`, `Configured skip pattern`,
`.dockerignore rule`, or `File exceeds size limit` (a directory entry ends with
`/` and covers descendants); `failed_files` is empty on successful publication.
For each processed file, `output.part` and `output.anchor` locate the Markdown
block. Slice the part's raw bytes with `[output.start_byte:output.end_byte]`:
these zero-based, half-open UTF-8 offsets select only the original source, without
fences or the extra framing newline. Compare those bytes to the source and its
`hash` (MD5); MD5 identifies a snapshot and is not a security signature.
`output.start_line`/`end_line` are inclusive source lines, or 0–0 for an empty file.

Unchanged files reuse the versioned cache; deleted sources disappear on the next
successful export. Do not change sources during a run: repository-wide snapshot
isolation is unsupported. Ordinary raised publication errors restore previous
artifacts; process termination and power loss are outside that guarantee.
