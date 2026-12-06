# Configuration

Provide a source directory through YAML or `--repo-path`. The CLI reads
`pyragify.yaml` in the current directory when it exists. Use `--config-file` to
choose another file; an explicit path must exist. No other filenames or
environment variables are searched, so an unrelated `config.yaml` is never loaded.

Pyragify validates the file before processing. Unknown settings, such as a
misspelled `skip_dir`, and values of the wrong type, such as `max_words: lots`,
fail with an error that names the file and setting. An empty value, such as
`skip_dirs:` with nothing after it, uses the default.

```yaml
repo_path: .
output_dir: ./output
max_words: 200000
max_file_size: 10485760
skip_patterns: ["*.log", "*.tmp"]
skip_dirs: [node_modules, __pycache__, .venv, venv]
verbose: false
graph:
  enabled: false
  output_dir: graphs
```

## Supported settings

| Setting | Default | Meaning |
| --- | --- | --- |
| `repo_path` | Required | Source directory |
| `output_dir` | `./output` | Dedicated Markdown and manifest output directory |
| `max_words` | `200000` | Positive hard word limit per Markdown file, including formatting; oversized files or index fail |
| `max_file_size` | `10485760` | Maximum source size in bytes |
| `skip_patterns` | Built-in image patterns and `.git` | Additional patterns, using gitignore syntax; they follow `.dockerignore` rules, so `!path` re-includes a file `.dockerignore` excludes. In a plain directory, it cannot re-include a file below a directory `.dockerignore` excludes, because that directory is not read |
| `skip_dirs` | `[node_modules, __pycache__, .venv, venv]` | Directory names to exclude at any depth; a list you supply replaces these defaults, and an empty list uses them |
| `verbose` | `false` | Enable debug logging |
| `scan_secrets` | `false` | Check selected source with detect-secrets before publication |
| `graph.enabled` | `false` | Build the experimental repository graph |
| `graph.output_dir` | `graphs` | Graph directory; relative paths are under `output_dir` |
| `graph.format` | `json` | Only JSON is supported |

Relationship filtering, compression, and configuration switches for graph
resolution, validation, repair, or traversal depth are not implemented.
Source-only processing leaves graph settings in YAML dormant. Graph-enabled
processing rejects unsupported settings. On the command line,
`--include-relationships` and non-JSON `--graph-format` values fail in either mode.
Use `query-graph --depth` to control related-context traversal.

## Command-line overrides

```bash
pyragify process-repo --config-file my-config.yaml --repo-path ./my-project \
  --output-dir ./export --max-words 100000 --verbose --enable-graph

pyragify process-repo --repo-path ./my-project \
  --skip-patterns '*.log' --skip-patterns '*.tmp' \
  --skip-dirs node_modules --skip-dirs __pycache__
```

Command-line values replace file values before OmegaConf interpolations
resolve, so `output_dir: ${repo_path}/export` follows `--repo-path`.
Repeat list options rather than joining values with commas. See the
[CLI reference](../user-guide/cli-reference.md) for all options.

## Incremental processing

Unchanged files reuse versioned cached chunks and graph data after the stored
line ranges are checked against the retained source. Exports are rebuilt
from all current records, including unchanged files. Deleted sources disappear.
To force reprocessing, remove `.pyragify-cache.json` from your configured
`output_dir` and run the same command again. `hashes.json` is an inspection artifact, not the processing cache.

## Safe paths and export failures

Use dedicated output directories. Text output and graph output must not equal or
contain the source repository. Output paths and artifact destinations containing
symlinks are rejected. Relative graph output paths are resolved under
`output_dir`; an absolute graph output path is used directly. Both locations are
excluded from source discovery.

In a Git working tree, discovery uses Git's tracked and untracked file list with
standard ignore rules. A worktree marker or explicit `GIT_DIR` requires Git to
succeed. If discovery fails, the command exits with an error and keeps the
previous handoff intact. For a subdirectory export, `.gitignore` rules also
apply to tracked paths from the worktree root down to their own directory.

For a plain directory, Pyragify walks the filesystem, applies root and nested
`.gitignore` rules, and prunes ignored directories before reading their
children. Both modes also apply configured skip patterns, the source root's
`.dockerignore`, size limits, and binary filtering. Selection excludes symlinks
and junctions and stops at Git submodule boundaries.

The index and manifest record exclusions and omissions, including absent tracked
paths and discovered special files such as named pipes. Each entry names the rule
that excluded it:

| Reason | Cause |
| --- | --- |
| `Git ignore rule (directory entries cover descendants)` | Git reported the path as ignored |
| `Git ignore rule` | A `.gitignore` rule matched, including a tracked path in a subdirectory export or a force-added file |
| `Configured skip directory` | A directory named in `skip_dirs`; recorded once as `name/` |
| `Configured skip pattern` | A `skip_patterns` entry or a built-in pattern |
| `.dockerignore rule` | A pattern in the source root's `.dockerignore` |
| `File exceeds size limit` | Larger than `max_file_size` |
| `Binary file (NUL byte)` | Contains a NUL byte |
| `Symlink excluded`, `Junction excluded` | The path or one of its ancestors is a link |

Directory entries end with `/` and cover their descendants.
Inspect the selected source before sharing it.

Files containing NUL bytes are skipped as binary. After selection filters,
Pyragify validates the entire file as UTF-8. A decode error is reported with
the source path and aborts publication. Convert legacy text to UTF-8, or add
its path to `skip_patterns` (for example, `["legacy/*.txt"]`) or pass
`--skip-patterns 'legacy/*.txt'` to intentionally exclude it.

### Troubleshoot Git discovery

```bash
git -C <source> rev-parse --show-toplevel
```

Replace `<source>` with the source directory. If this reports an unexpected
root, inspect that directory for a `.git` marker. If Git itself errors, check for a
`.git` directory or file in the source and its parents. A damaged marker can
make Pyragify stop the export. An explicit `GIT_DIR` can also direct discovery.

If you know the source is a plain directory such as
`/work/scratch/plain-source` and found an unrelated marker in
`/work/scratch`, stop discovery at that parent for this export:

```bash
GIT_CEILING_DIRECTORIES=/work/scratch pyragify process-repo \
  --repo-path /work/scratch/plain-source --output-dir ./output
```

Use the absolute path of the ancestor as the ceiling. This Bash assignment
applies to a single command and still allows discovery of a marker inside the
source or below the ceiling. An explicit `GIT_DIR` takes precedence.

## Scan for potential secrets

Install the optional scanner, then enable it with `--scan-secrets` or
`scan_secrets: true` in YAML.

```bash
uv pip install "pyragify[scan]>=0.7.0"
pyragify process-repo --repo-path ./my-project --scan-secrets
```

[detect-secrets](https://github.com/Yelp/detect-secrets) checks each line of the
source that would be exported, including reused cache entries, using its
built-in detectors without network verification. The first finding reports its
source path and line number and aborts publication. The secret value is omitted.
The scan uses the retained text directly, honors detect-secrets inline
allowlists, and skips file transformers. Detection can miss secrets and flag
harmless text. Review the handoff before sharing it.

## Publication failures

Replacement text, graph, metadata, hashes, and cache files are prepared before
publication. Serialization or write errors fail the command; ordinary publication
errors restore previous artifact contents. Source read/worker failures are
reported separately from exclusions and abort publication. A missing or invalid
optional cache triggers processing again; malformed graph query inputs fail.

`.pyragify-artifacts.json` marks an output directory as Pyragify's and records
owned Markdown parts (and recognizes owned legacy text parts). Only previously
listed chunks are removed when obsolete. When this list is absent, the export
refuses to overwrite any existing file at an artifact path, such as `index.md`,
`metadata.json`, or `python/chunk_0.md`, and names the conflicting files. Choose
an empty or dedicated directory instead. Exports from before Pyragify 0.3.0 lack
the list; export into a new directory, or move unrelated files elsewhere and
remove only the old artifacts before exporting into it again.
Unrelated files that do not collide with artifact names are left untouched, but
keep them elsewhere. Do not run concurrent exports into the same
output directories. Rollback handles raised errors, not process termination or
power loss during publication.

Graph symbols carry enclosing scopes, so `A.run` and `B.run` have separate
identities. Hierarchy queries accept a bare name, a qualified name, or a node ID.
Python dependency queries resolve exact module paths at the repository root or
under `src/`, including relative imports. Custom import roots and dynamic
receivers remain unresolved. Cross-file edges require explicit imports.

The graph remains experimental: these safety guarantees do not establish correct
relationships. Source retention is separate and complete for every selected UTF-8
file; see the [output contract](../user-guide/output-formats.md). Source-only exports
do not use parsers. Do not edit sources during a run or expect repository-wide
snapshot isolation.
