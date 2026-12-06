# Contributing to Pyragify

We welcome contributions from the community! This guide explains how to get started with contributing to Pyragify.

## Ways to Contribute

### 🐛 Bug Reports
- Use the [GitHub Issues](https://github.com/ThomasBury/pyragify/issues) page
- Include detailed steps to reproduce
- Provide sample code/files if applicable
- Include your environment details (OS, Python version, etc.)

### 💡 Feature Requests
- Check if the feature is already requested
- Provide detailed use case and benefits
- Consider backward compatibility

### 🛠️ Code Contributions
- Fix bugs
- Add new features
- Improve documentation
- Write tests

### 📚 Documentation
- Improve existing docs
- Add examples and tutorials
- Translate documentation
- Create video tutorials

## Development Setup

### Prerequisites

- Python 3.12 or newer (`>=3.12`); `.python-version` selects 3.12 for development, and CI also tests 3.13 and 3.14
- Git
- uv package manager (recommended) or pip

### Clone and Setup

```bash
# Clone the repository
git clone https://github.com/ThomasBury/pyragify.git
cd pyragify

# Create virtual environment
python -m venv venv
source venv/bin/activate  # Linux/macOS
# venv\Scripts\activate   # Windows

# Install in development mode
uv sync --locked --active --group dev --group docs

```

### Verify Installation

```bash
# Check installation
pyragify --help

# Run tests
pytest

# Check code quality
# (Add linting commands as needed)
```

## Development Workflow

### 1. Choose an Issue

- Check [GitHub Issues](https://github.com/ThomasBury/pyragify/issues) for open tasks
- Look for issues labeled `good first issue` or `help wanted`
- Comment on the issue to indicate you're working on it

### 2. Create a Branch

```bash
# Create and switch to feature branch
git checkout -b feature/your-feature-name

# Or for bug fixes
git checkout -b fix/issue-number-description
```

### 3. Make Changes

- Write clear, concise commit messages
- Follow the existing code style
- Add tests for new features
- Update documentation as needed

### 4. Test Your Changes

```bash
# Run the full test suite
pytest

# Run specific tests
pytest tests/test_specific_feature.py

# Test CLI commands
pyragify --help
pyragify process-repo --help

# Manual testing
mkdir test-repo
cd test-repo
echo "def test(): pass" > test.py
pyragify process-repo --repo-path . --verbose
```

### 5. Update Documentation

```bash
# Build documentation locally
mkdocs serve

# Check documentation builds
mkdocs build
```

### 6. Commit and Push

```bash
# Stage your changes
git add .

# Commit with descriptive message
git commit -m "feat: add new feature description

- What was changed
- Why it was changed
- How it affects users"

# Push to your fork
git push origin feature/your-feature-name
```

### 7. Create Pull Request

- Go to the [Pull Requests](https://github.com/ThomasBury/pyragify/pulls) page
- Click "New Pull Request"
- Select your branch
- Fill out the pull request template
- Link to any related issues

## Code Guidelines

### Python Style

- Follow [PEP 8](https://pep8.org/) style guidelines
- Use type hints for function parameters and return values
- Write docstrings for all public functions and classes
- Use descriptive variable and function names

### Example Code Style

```python
from typing import List, Optional
from pathlib import Path

def process_repository(
    repo_path: Path,
    output_dir: Optional[Path] = None,
    max_words: int = 200000
) -> List[Path]:
    """
    Process a repository and return output file paths.

    Args:
        repo_path: Path to the repository to process
        output_dir: Directory for output files (default: ./output)
        max_words: Maximum words per output chunk

    Returns:
        List of generated output file paths

    Raises:
        ValueError: If repo_path doesn't exist
    """
    if not repo_path.exists():
        raise ValueError(f"Repository path {repo_path} does not exist")

    # Implementation here
    pass
```

### Commit Messages

Follow conventional commit format:

```
type(scope): description

[optional body]

[optional footer]
```

Types:
- `feat`: New feature
- `fix`: Bug fix
- `docs`: Documentation changes
- `style`: Code style changes
- `refactor`: Code refactoring
- `test`: Test additions/changes
- `chore`: Maintenance tasks

Examples:
```
feat: add support for TypeScript files
fix: resolve memory leak in graph processing
docs: update installation instructions
test: add unit tests for CLI commands
```

## Testing

### Running Tests

```bash
# Run all tests
pytest

# Run specific test file
pytest tests/test_processor.py

# Run tests matching pattern
pytest -k "test_process"
```

### Writing Tests

- Use `pytest` framework
- Place test files in `tests/` directory
- Name test files as `test_*.py`
- Use descriptive test function names

```python
import pytest
from pathlib import Path
from pyragify.processor import FileProcessor

class TestFileProcessor:
    def test_python_chunking(self, tmp_path):
        """Test that Python files are chunked correctly."""
        # Arrange
        processor = FileProcessor(tmp_path, tmp_path / "output")
        test_file = tmp_path / "test.py"
        test_file.write_text("""
def hello_world():
    '''A simple function.'''
    return "Hello, World!"
""")

        # Act
        chunks, line_count = processor.chunk_python_file(test_file)

        # Assert
        assert line_count == 4
        assert len(chunks) == 1
        assert chunks[0]["type"] == "function"
        assert chunks[0]["name"] == "hello_world"
```

## Documentation

### Building Docs Locally

```bash
# Install documentation dependencies
uv sync --locked --group docs

# Serve docs locally
uv run --locked --group docs mkdocs serve

# Build docs
uv run --locked --group docs mkdocs build --strict
```

### Documentation Guidelines

- Use clear, concise language
- Include code examples
- Provide troubleshooting sections
- Keep screenshots up to date
- Test all examples

## Adding Language Support

Ordinary UTF-8 files are already retained by `FileProcessor.chunk_file` without
a language parser. Add a parser only when extending experimental graph analysis.

For graph support, extend `GraphBuilder.extract_dependencies` in
`src/pyragify/graph.py` and, where needed, the semantic chunk extraction in
`src/pyragify/processor.py`. Update `FILE_TYPE_MAP` in the processor and the
grammar factories in `src/pyragify/graph.py` when introducing a new language or
grammar.

Follow the existing parser checks in
[`tests/test_processor.py`](https://github.com/ThomasBury/pyragify/blob/main/tests/test_processor.py)
and dependency and call tests in
[`tests/test_graph_call_hierarchy.py`](https://github.com/ThomasBury/pyragify/blob/main/tests/test_graph_call_hierarchy.py).
Test both the extracted relationships and complete source retention; parser
failures must not remove source from the handoff.

Before expanding the experimental graph, measure its caller results against a
simple search on a pinned real repository. Verify the expected call sites
against the source.

## Performance Optimization

### Profiling Code

```python
import cProfile
import pstats

def profile_processing():
    """Profile repository processing performance."""
    profiler = cProfile.Profile()
    profiler.enable()

    # Your code to profile
    processor.process_repo()

    profiler.disable()
    stats = pstats.Stats(profiler).sort_stats('cumulative')
    stats.print_stats(20)  # Top 20 functions
```

### Memory Optimization

- Use generators for large file processing
- Implement streaming for big repositories
- Cache expensive operations
- Use appropriate data structures

## Release Process

### Version Management

Pyragify uses [semantic versioning](https://semver.org/):

- **MAJOR**: Breaking changes
- **MINOR**: New features
- **PATCH**: Bug fixes

### Creating a Release

1. Update the version in `pyproject.toml`, refresh `uv.lock`, and update
   `docs/changelog.md`. Confirm that neither PyPI nor GitHub Releases has
   published that version and that the Git tag is available.
2. On the final reviewed commit, require the full Linux suite, strict MkDocs
   build, wheel and sdist packaging and bundled-skill checks, and the targeted
   Windows export job.
3. After merge and separate publication authorization, verify that the reviewed
   release commit is on the target branch. Check it out in a clean tree, tag
   it with the plain version number, such as `0.7.0`, and verify the tag on
   GitHub. If the merge changes the release commit, verify review and checks
   on the new commit first.
4. Run `uv build --no-sources` once to produce the wheel and sdist in an
   empty `dist/`. Record the SHA-256 digests of both files. Verify the pair
   with `uv run --locked python scripts/check_skill_packaging.py --artifacts dist`.
5. Upload the same wheel and sdist to GitHub Releases and PyPI. Attach
   `SHA256SUMS` to the GitHub release. Compare the SHA-256 digest of each
   downloaded file from both channels against the build's digest.
6. Smoke-test the downloaded artifacts in fresh Python 3.12 environments with
   the packaging script. It checks that base installs have no Tree-sitter
   packages, both extras and both skills work, and broken Git discovery and
   invalid UTF-8 leave a previous handoff intact. Also verify the documented
   PyPI CLI and agent install commands resolve to the new release. The release
   is complete once both channels pass verification.

Pushing a tag does not create a release or publish a package automatically;
the repository workflows currently run tests and deploy documentation.

## Community

### Communication

- **GitHub Issues**: Bug reports and feature requests
- **GitHub Discussions**: General questions and ideas
- **Pull Request Comments**: Code review discussions

### Code of Conduct

- Be respectful and inclusive
- Provide constructive feedback
- Help newcomers learn
- Focus on solutions, not blame

### Recognition

Contributors are recognized in:
- GitHub contributor statistics
- docs/changelog.md entries
- Release notes

## Getting Help

### Resources

- [Documentation](https://thomasbury.github.io/pyragify/)
- [Source Code](https://github.com/ThomasBury/pyragify)
- [GitHub Issues](https://github.com/ThomasBury/pyragify/issues)
- [GitHub Discussions](https://github.com/ThomasBury/pyragify/discussions)

### Asking Questions

When asking for help:

1. **Search existing issues** first
2. **Provide context** about your setup
3. **Include error messages** and stack traces
4. **Share minimal reproducible examples**
5. **Specify versions** of Python and Pyragify

Thank you for contributing to Pyragify! Your efforts help make code analysis more accessible and powerful for everyone.
