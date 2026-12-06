# Changelog

All notable changes to Pyragify will be documented in this file.

The format is based on [Keep a Changelog](https://keepachangelog.com/en/1.0.0/),
and this project adheres to [Semantic Versioning](https://semver.org/spec/v2.0.0.html).

## [0.7.0] — 2026-12-06

### Breaking

- Load `pyragify.yaml`, not `config.yaml`, from the current directory by default,
  so an unrelated application `config.yaml` can no longer redirect an export.
  Rename your file or pass `--config-file config.yaml`.
- Fail when an explicit `--config-file` does not exist instead of silently
  using defaults. Without the option, Pyragify reads `pyragify.yaml` from the
  current directory when it exists and otherwise uses defaults.
- Reject unknown settings and wrongly typed values in the configuration file
  before processing. Dormant graph settings remain allowed for source-only exports.
- Refuse a first export into a directory without `.pyragify-artifacts.json`
  when it would overwrite an existing file such as `index.md` or `metadata.json`.
  Export into a new directory instead of one created before 0.3.0, or remove
  only its old artifacts after moving unrelated files elsewhere.
- Report specific omission reasons: `Git ignore rule`, `Configured skip
  directory`, `Configured skip pattern`, `.dockerignore rule`, and `File exceeds
  size limit` replace `Skipped by pattern or size` and `Excluded directory`.
  Directory omissions end with `/`. A directory excluded by `skip_dirs` or a
  Git ignore rule is recorded once rather than once per file.
- Skip `.venv` and `venv` directories by default, in addition to `node_modules`
  and `__pycache__`.
- Remove `RepoContentProcessor.load_ignore_patterns()`. `ignore_patterns` now
  holds only configured skip patterns, and `dockerignore_patterns` holds root
  `.dockerignore` rules.

### Changed

- Require successful Git discovery for worktree exports and exports with an
  explicit `GIT_DIR`. Discovery errors preserve the previous handoff. Plain
  directories still use filesystem discovery.
- Locate the current graph through the handoff manifest for implicit queries.
  A source-only handoff reports that it has no graph. Explicit graph paths and
  legacy lookup without a manifest remain available.
- Assemble Markdown parts in byte buffers while preserving source bytes and
  manifest offsets.
- Use file cache version 11. The next export rebuilds records from source if
  the old cache has a different version, including any cached graph data when
  graph output is enabled.
- Use PyPI as the primary installation route. GitHub Releases offers the same
  wheel and source archive for direct download.
- Document how handoff recipients can identify omitted paths locally.
- Support Python 3.12 and newer (`>=3.12`), so projects with open-ended
  `requires-python` ranges can install Pyragify and its skills. CI tests 3.12,
  3.13, and 3.14 with locked dependencies, and 3.14 with the newest releases.
- List every oversized source file and its word count in one error.
- Show paths in `index.md` and source headings with plain quotes instead of
  `&quot;` entities.
- Use pathspec's `GitIgnoreSpec`, avoiding deprecation warnings with pathspec 1.x.
- Exclude planning notes, local configuration, and screenshots from the sdist.
- Document a paired chat evaluation of answers when evidence is omitted, with a
  reproducible harness in `scripts/evaluate_omissions.py`.

### Fixed

- Apply ancestor `.gitignore` rules to tracked paths in subdirectory exports.
  Record missing tracked paths and discovered special files as omissions.
- Keep `self` and `cls` calls in Python static methods unresolved.
- Apply verbose logging to the processor during CLI exports. Warm runs report
  cache reuse on stderr when verbose logging is enabled.
- Include module-level and class-body callers in graph hierarchy queries. Text
  output shows each caller's file and call-site line.
- Record symlink and junction omissions with distinct reasons in the index
  and manifest, including when a discovered file is under a link.
- Reject explicit relationship filters and non-JSON graph formats before
  processing, even for source-only exports.
- Create published files with permissions from the umask instead of `0600`.
- Stop configuring the root logger when `pyragify.processor` is imported.

## [0.6.0] — 2026-11-20

- Fall back to directory walking with a warning when Git discovery fails.
  Validate selected files as UTF-8 and report decoding errors before publication.
- Rebuild cache records with invalid source line ranges. Include the callee file
  in hierarchy results and resolve the default graph query path from configuration.
- Install `pyragify[graph]` to build graphs. Base installations can still
  export source and query graph JSON. The optional `pyragify[scan]` extra
  enables a pre-publication detect-secrets check.
- Document a paired chat evaluation of raw files and a Pyragify handoff.
- Remove the unused `load_yaml_config`, `is_documentation_file`,
  `read_file_in_chunks`, and `compute_file_hash` helpers.

## [0.5.6] — 2026-11-18

### Changed

- Restructure the README for first-time readers: add PyPI, Python, tests, and
  license badges; show the output tree and how the index, source parts, and
  manifest relate; explain how to use the export as a human or with an AI
  assistant such as NotebookLM, and to re-export after significant code changes.
  Runtime behavior and dependencies are unchanged.

## [0.5.5] — 2026-11-18

### Added

- Apply the Pyragify brand kit to the README and hosted documentation: banner,
  header logo, favicon, and a charcoal/ivory/vermilion palette in both color
  schemes.
- Show Pyragify exported from its own repository in the README and Quick Start,
  with real index entries, omissions, a complete source block, and manifest
  byte ranges.

### Changed

- Ignore generated `output/` and `graphs/` handoffs in Git. Runtime behavior
  and dependencies are unchanged.

## [0.5.4] — 2026-11-18

### Added

- Show a real export in the README and use the Quick Start to reproduce it.
  The example links to a complete source block and records an omitted file and
  the source hash and byte range.

### Changed

- Use PyPI for CLI and agent setup on Python 3.12, with 0.5.3 as the minimum
  version in the installation commands.

## [0.5.3] — 2026-11-18

### Fixed

- Stop exports with a Git error when Git cannot open the expected worktree or
  list its files. The previous export stays intact. Respect Git discovery
  ceilings and exclusions in explicitly configured worktrees.
- Use forward slashes in artifact ownership lists and clean up stale parts from
  older Windows exports, including parts already removed. Reject output
  junctions before they can redirect writes or cleanup.
- Cap the Windows worker pool at 61 and exercise cold exports and reruns on
  Windows in CI.

## [0.5.2] — 2026-11-17

### Fixed

- Add installed-skill checks and example requests, and distinguish standalone
  CLI usage from consuming-project and source-checkout workflows.
- Correct contributor commands, graph-extension guidance, and the manual
  GitHub release process; remove commands requiring undeclared coverage tools.
- Correct API docstrings and remove the stale cache-version claim.
  Executable Python behavior and dependencies are unchanged.

## [0.5.1] — 2026-11-16

### Changed

- Make the README the starting point for CLI and agent workflows, with a first
  source export, skill examples, output guidance, and hosted documentation links.
- Retain the Python 3.12 requirement and experimental graph limitations.
  Runtime behavior and dependencies are unchanged.

### Fixed

- Use release wheels and activated Python 3.12 environments in the installation
  guide, with version constraints for future package-index installs.

## [0.5.0] — 2026-11-10

### Added

- Bundle `pyragify-export` and `pyragify-graph` agent skills with the Python
  package for discovery and installation through Library Skills.
- Verify skill contents, executable examples, release archives, and isolated
  consumer installations locally and in test CI. PyPI publication is a separate
  step; versions before 0.5.0 do not include the bundled skills.

## [0.4.0] — 2026-11-10

### Changed

- Require Python 3.12 only (`>=3.12,<3.13`), with locked installation in test CI.
- Replace `tree-sitter-languages` with official Tree-sitter 0.26.1 bindings and
  individually pinned grammars for JavaScript, TypeScript, Java, C, C++, Go, HTML,
  and CSS. Python analysis still uses the standard-library `ast` module.
- Cache version 10 rebuilds records from version 9 and earlier on the next export.

### Fixed

- JavaScript and TypeScript inheritance queries use each grammar's node shapes
  and parser positions to identify subclasses sharing a source line.
- JavaScript and TypeScript superclass resolution respects lexical shadowing and
  leaves uncertain bindings unresolved.
- C files no longer execute C++ class queries; dependency query failures log warnings.
- Regression checks cover resource declarations (`using` and `await using`),
  including initializer ownership, shadowing, and block scope.

## [0.3.0] — 2026-11-10

### Added

- Complete source exports with a provenance manifest, source hashes, and line mappings.
- Resolution of explicit Python function imports and aliases in root and `src/` layouts.
- JavaScript and TypeScript arrow-function callers and callees, including nested callbacks.
- A reproducible synthetic graph benchmark with recorded results and limitations.

### Changed

- Graph queries build a temporary adjacency map; cross-file resolution shares import indexes.
- Cache version 8 rebuilds records created by earlier graph extractors.
- Graphs remain experimental and opt-in. Dynamic calls, re-export chains, and JavaScript module resolution remain unsupported.

### Fixed

- Python shadowed names no longer resolve to unrelated local functions.
- Definition defaults and decorators retain their containing execution owner.
- JavaScript and TypeScript calls use parser positions, including same-line definitions and CRLF input.
- Documentation deployment uses the locked docs dependency group on Python 3.12.
- Export safety, CLI query validation, and relationship traversal fixes accumulated since 0.2.0.

## [0.2.0] — 2026-04-12

### Added

- Knowledge graph integration with comprehensive relationship analysis
- Graph query interface for exploring code relationships
- Support for cross-file reference resolution
- Tree-sitter integration for advanced language parsing (with regex fallback)
- Mkdocs documentation with comprehensive user guides
- CLI query commands for graph analysis
- Performance optimizations for large repositories
- Incremental processing with file hashing
- Graph validation and repair functionality
- Cross-file reference resolution
- Advanced query patterns and pattern matching

- Knowledge Graph Integration (Phase 1-3)
  - Graph data structures (GraphNode, GraphEdge, KnowledgeGraph)
  - Python dependency extraction using AST
  - Graph serialization to JSON format
  - Basic graph query capabilities
- Multi-language support infrastructure
  - Tree-sitter integration for JavaScript, TypeScript, Java, C/C++
  - Regex-based fallback parsing
  - Language detection and routing
- CLI enhancements
  - Graph-related command-line options
  - Verbose logging improvements
  - Better error messages and validation

### Changed

- Improved Python AST parsing with better error handling
- Enhanced output formatting for better NotebookLM compatibility
- Updated configuration system with graph-specific options
- Restructured documentation for better user experience
- Enhanced CLI with additional query commands and options

- Refactored FileProcessor for better modularity
- Improved chunking algorithms for semantic preservation
- Enhanced configuration validation
- Updated dependency management

### Fixed

- Format chunk method to handle list-type content properly
- Tree-sitter version compatibility issues with automatic fallback to regex parsing
- Memory usage optimization for large codebases
- Encoding issues with non-UTF8 files
- Graph serialization and deserialization edge cases

- Various parsing edge cases
- Memory leaks in large file processing
- File encoding detection issues
- Skip pattern matching inconsistencies

## [0.1.0] — date not recorded

### Added

- Initial release of Pyragify
- Python file processing with AST-based parsing
- Basic multi-language support (JavaScript, TypeScript, Java, C/C++, Markdown, HTML, CSS)
- Semantic chunking for code files
- NotebookLM-compatible output formatting
- YAML configuration system
- CLI interface with comprehensive options
- File hashing for incremental processing
- Basic documentation and examples

### Features

- Process Python functions, classes, and imports
- Extract docstrings and code structure
- Generate syntax-highlighted output
- Support for custom skip patterns and file size limits
- Parallel processing for improved performance
- Comprehensive metadata generation

---

## Development Versions

### [0.0.1-alpha] — date not recorded

- Initial prototype
- Basic Python file processing
- Simple CLI interface
- Proof of concept for NotebookLM integration

---

## Version History Notes

### Semantic Versioning

Pyragify follows semantic versioning:

- **MAJOR** version for incompatible API changes
- **MINOR** version for backwards-compatible functionality additions
- **PATCH** version for backwards-compatible bug fixes

### Release Frequency

- Major releases: When significant new features are added
- Minor releases: Monthly for feature additions and improvements
- Patch releases: As needed for bug fixes

### Support Policy

- Latest major version receives active support
- Previous major version receives security updates for 6 months
- Older versions are community-supported

---

## Contributing to Changelog

When contributing to Pyragify:

1. **Keep entries concise** but descriptive
2. **Group related changes** together
3. **Use consistent formatting** for similar entries
4. **Include issue/PR references** when applicable
5. **Test changes** before documenting

### Entry Format

```markdown
### Added
- New feature description ([#123](https://github.com/ThomasBury/pyragify/pull/123))

### Changed
- Modified existing functionality for better performance

### Fixed
- Resolved issue with file encoding detection
```

---

For the most up-to-date information, check the [GitHub Releases](https://github.com/ThomasBury/pyragify/releases) page.
