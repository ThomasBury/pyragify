![Pyragify — Every file. Clearly organized.](docs/images/pyragify-branding/banner/banner-colored.svg)

[![PyPI](https://img.shields.io/pypi/v/pyragify)](https://pypi.org/project/pyragify/)
[![Python](https://img.shields.io/badge/python-3.12%20%7C%203.13%20%7C%203.14-blue)](https://thomasbury.github.io/pyragify/getting-started/installation/)
[![Tests](https://img.shields.io/github/actions/workflow/status/ThomasBury/pyragify/tests.yml?branch=main&label=tests)](https://github.com/ThomasBury/pyragify/actions/workflows/tests.yml)
[![License: The Unlicense](https://img.shields.io/pypi/l/pyragify)](https://github.com/ThomasBury/pyragify/blob/main/LICENSE)

Pyragify exports complete selected source files from a local repository as
readable Markdown, with a JSON manifest recording source locations and omissions.
Use the CLI directly or install the bundled skills to work through an agent.

[Documentation](https://thomasbury.github.io/pyragify/) ·
[Installation guide](https://thomasbury.github.io/pyragify/getting-started/installation/) ·
[Quick start](https://thomasbury.github.io/pyragify/getting-started/quick-start/)

## Why Pyragify

- **Complete files, not fragments.** Each selected file is exported whole —
  imports, decorators, comments, whitespace, and Unicode — as one readable
  Markdown block.
- **Provenance you can check.** Every file keeps its original path, line range,
  and an MD5 snapshot hash; the manifest adds exact byte ranges.
- **Honest omissions.** The index lists what was excluded and why, so a reader
  knows what they are *not* seeing.

Review the selected source for secrets before sharing.

## Quick start

Python **3.12 or newer** is required; CI tests 3.12, 3.13, and 3.14. Install
[uv](https://docs.astral.sh/uv/getting-started/installation/), then install
the published Pyragify package from PyPI in a virtual environment:

```bash
uv venv --python 3.12 pyragify-env
source pyragify-env/bin/activate  # Linux/macOS
# Windows PowerShell: pyragify-env\Scripts\Activate.ps1
uv pip install "pyragify>=0.7.0"
```

While 0.7.0 is awaiting publication, run `uv sync --locked --no-dev` from a
Pyragify source checkout and invoke the CLI as `uv run --no-dev pyragify`.

Replace `./my-project` with your source directory and export it to a dedicated
output directory:

```bash
pyragify process-repo --repo-path ./my-project --output-dir ./output --no-enable-graph
```

The CLI loads `pyragify.yaml` from the current directory when present, or the
file named by `--config-file`. Unknown settings are rejected, and explicit CLI
options override the file. A first export refuses to overwrite existing files it
did not create, so pointing `--output-dir` at an existing `docs/` folder fails
instead of replacing its `index.md`.

## What you get

An export is a small, self-contained handoff:

```text
output/
├── index.md          ← start here: every exported file and omission, with links
├── metadata.json     ← machine-readable manifest: paths, hashes, byte ranges
├── python/
│   └── chunk_0.md    ← complete source blocks, grouped by language
├── markdown/
│   └── chunk_0.md
└── other/
    └── chunk_0.md
```

`index.md` is the entry point. Each entry links to exactly one fenced source
block in a language-grouped part, and each block contains one complete file.
`metadata.json` describes the same files for programs: source path, hash, line
range, and the exact byte range of the block within its part. `hashes.json` and
the hidden `.pyragify-*.json` files are internal bookkeeping (cache and cleanup);
you never need to touch them.

## How to use the output

- **As a human:** open `index.md`, follow a file link, read or copy the complete
  source. Check the omissions list to see what was left out.
- **As an agent or script:** use `index.md` to find source files and review
  omissions. Use `metadata.json` to locate and verify the exact bytes of each
  complete source block.
- **Keep it fresh:** an export is a snapshot of your code at run time. Re-run the
  export whenever the code changes significantly, before sharing it again.
  Unchanged files are served from the cache, so re-runs are fast, and deleted
  files disappear on the next successful export.

## See it on itself

From a checkout with the dev environment installed, export Pyragify itself.

```bash
uv run pyragify process-repo
```

This reads the checkout's `pyragify.yaml`. Open `output/index.md` and follow the
`pyragify.yaml` link. In the live `output/metadata.json`, find `pyragify.yaml`
under `processed_files`.
Read bytes `[start_byte:end_byte]` from its `output.part` to recover the exact
source. Check `skipped_files` for omission reasons. The
[Quick Start fixture](https://thomasbury.github.io/pyragify/getting-started/quick-start/#reproduce-the-example)
shows a complete source block and its reproducible byte offsets.

## Use with an agent

Install Pyragify in the **consuming project's environment** (Python 3.12 or newer) so
[Library Skills](https://library-skills.io/reference/) can discover its bundled
skills. From that project's root, install Pyragify and both skills:

```bash
uv add --dev "pyragify[graph]>=0.7.0"
uvx library-skills install --skill pyragify-export --skill pyragify-graph
uvx library-skills list --installed
```

While 0.7.0 is awaiting publication, use
`uv add --dev --extra graph --editable ../pyragify` from the consuming project
to install a neighboring Pyragify checkout. The skill commands are the same.

This works for any project whose `requires-python` starts at 3.12 or later. On
Python 3.15, the `graph` extra builds `tree-sitter` from source until wheels are
published, which needs a C compiler. If prompted for an installation target, accept Agents (`.agents/skills`). In an agent that loads
that directory, try one of these requests:

| Skill | Purpose | Example request |
| --- | --- | --- |
| `pyragify-export` | Export complete source and review its manifest. | "Use pyragify-export to export this repository to `./output` without a graph and review the omissions." |
| `pyragify-graph` | Explore experimental relationships and check them against source. | "Use pyragify-graph to find candidate callers of `hello_world` and verify them against the source." |

Replace `hello_world` with a function in your repository. See the
[agent installation guide](https://thomasbury.github.io/pyragify/getting-started/installation/#agent-skills)
for broader Python compatibility, installation targets, and upgrades.
For the export skill alone, omit `[graph]` or `--extra graph` from the install
command and select only `pyragify-export`.

## Good to know

- The `max_words` limit counts whitespace-separated words, not model tokens.
  The export fails if a whole file or the index exceeds that limit — there is no
  silent truncation. Use a different tool if you need to enforce a token budget.
- Graphs are optional and experimental. Verify graph results against the source
  before relying on them.

## Go further

- [Configuration and selection rules](https://thomasbury.github.io/pyragify/getting-started/configuration/)
- [Output contract](https://thomasbury.github.io/pyragify/user-guide/output-formats/)
- [Chat ingestion evaluation](docs/user-guide/ingestion-evaluation.md)
- [CLI reference](https://thomasbury.github.io/pyragify/user-guide/cli-reference/)
- [Graph guide](https://thomasbury.github.io/pyragify/user-guide/knowledge-graph/)
- [Contributing](https://thomasbury.github.io/pyragify/contributing/)
- [License: Unlicense](https://github.com/ThomasBury/pyragify/blob/main/LICENSE)
