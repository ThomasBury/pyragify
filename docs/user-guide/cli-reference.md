# CLI Reference

Use `pyragify --help` for root options. Processing and query options belong after
their subcommand. Short aliases such as `-r` and `-c` are not defined.

## Process a repository

```bash
pyragify process-repo --repo-path ./my-project --output-dir ./output
```

| Option | Behavior |
| --- | --- |
| `--config-file PATH` | Read this YAML file, which must exist; otherwise `pyragify.yaml` in the current directory is read if present |
| `--repo-path PATH` | Override the required source directory |
| `--output-dir PATH` | Override Markdown and manifest output; defaults to `./output` |
| `--max-words INTEGER` | Positive hard word limit per Markdown file including headers; the export fails and lists every oversized file, or fails on an oversized index |
| `--max-file-size INTEGER` | Maximum source file size in bytes; default 10485760 |
| `--skip-patterns TEXT` | Override configured skip patterns; repeat for multiple patterns |
| `--skip-dirs TEXT` | Override skipped directory names (default `node_modules`, `__pycache__`, `.venv`, `venv`); repeat for multiple names |
| `--verbose` / `--no-verbose` | Override YAML verbosity for stderr diagnostics |
| `--enable-graph` / `--no-enable-graph` | Override experimental graph building; building requires `pyragify[graph]` |
| `--scan-secrets` / `--no-scan-secrets` | Override the optional pre-publication scan, which requires `pyragify[scan]` |
| `--graph-output-dir PATH` | Graph output directory; relative paths are under text output |
| `--graph-format TEXT` | Accepts `json` in either processing mode |
| `--include-relationships TEXT` | Rejected in either processing mode |

```bash
pyragify process-repo --config-file my-config.yaml \
  --skip-patterns '*.log' --skip-patterns '*.tmp' \
  --skip-dirs node_modules --skip-dirs __pycache__
```

Configuration values apply first; supplied CLI options override them. Unknown
settings and wrongly typed values in the file fail before processing. Without a
configuration file, provide `--repo-path`. There are no `PYRAGIFY_*`
environment overrides or alternate configuration filename searches.

The first export into a directory refuses to overwrite existing files at
artifact paths such as `index.md` or `metadata.json`. Choose an empty or
dedicated output directory.

Git discovery must succeed for a worktree or explicit `GIT_DIR`. A failure
leaves the previous export intact. Plain directories use filesystem discovery.

See [Configuration](../getting-started/configuration.md) for output boundaries,
ignore behavior, cache recovery, and failed-write handling.

## Query a graph

```bash
pyragify query-graph --graph-path output/graphs/repository_graph.json --command stats
```

| Option | Behavior |
| --- | --- |
| `--graph-path PATH` | Explicit graph JSON; otherwise use the current export's manifest |
| `--config-file PATH` | YAML for the output directory and legacy graph lookup; defaults to `pyragify.yaml` if present |
| `--command TEXT` | Required: `stats`, `related`, `hierarchy`, `dependencies`, or `search` |
| `--entity TEXT` | Node ID for related context; function name or qualified ID for hierarchy; file path for dependencies |
| `--depth INTEGER` | Related-context traversal depth; default 2 |
| `--pattern TEXT` | Regular expression for search |
| `--output-format TEXT` | `json` by default; use `text` for readable output |

Implicit queries look for `metadata.json` in the configured `output_dir`. If
the current export has no graph, the query exits with an error. When there is no
manifest, the configured graph directory or `output/graphs/repository_graph.json`
is used.

```bash
pyragify query-graph --command hierarchy --entity A.run
pyragify query-graph --command dependencies --entity src/app.py
pyragify query-graph --command search --pattern '^main$'
```

Related context contains graph nodes and relationships, not source excerpts.
Graph relationships remain experimental. Missing or malformed graph JSON and
missing required query arguments cause a failing exit status.

## Script example

```bash
OUTPUT_DIR=./analysis
pyragify process-repo --repo-path ./my-project --output-dir "$OUTPUT_DIR" --enable-graph
pyragify query-graph --graph-path "$OUTPUT_DIR/graphs/repository_graph.json" \
  --command stats > "$OUTPUT_DIR/graph-stats.json"
pyragify query-graph --graph-path "$OUTPUT_DIR/graphs/repository_graph.json" \
  --command search --pattern '^main$' > "$OUTPUT_DIR/main-functions.json"
```
