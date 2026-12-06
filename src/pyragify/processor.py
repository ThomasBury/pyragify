from __future__ import annotations

import ast
import hashlib
import html
import json
import re
import secrets
import tokenize
import pathspec
import logging
import os
import shutil
import stat
import subprocess
import tempfile
from io import StringIO
from pathlib import Path
from concurrent.futures import ProcessPoolExecutor
from os import cpu_count
from collections import defaultdict
from sys import platform
from threading import Lock
from typing import TYPE_CHECKING, Optional, Dict, Any, Tuple, List, Union
from urllib.parse import quote
from pyragify.utils import validate_directory
from pyragify.graph import (
    GraphBuilder,
    _JavaScriptAnalysis,
    KnowledgeGraph,
    _require_graph_extra,
    get_tree_sitter_language_and_parser,
    tree_sitter_match_captures,
)

if TYPE_CHECKING:
    from tree_sitter import Language, Node


logger = logging.getLogger(__name__)
_secret_scan_lock = Lock()


def _new_temporary_file(directory: Path) -> Path:
    """Create an empty, uniquely named file whose mode follows the umask, unlike tempfile's 0600."""
    path = directory / f".pyragify-{secrets.token_hex(16)}.tmp"
    path.open("xb").close()
    return path


def save_json(data: dict, file_path: Path, description: str):
    """Atomically save JSON; serialization and filesystem errors propagate."""
    temporary = None
    try:
        temporary = _new_temporary_file(file_path.parent)
        with temporary.open("w", encoding="utf-8") as stream:
            json.dump(data, stream, indent=4)
        os.replace(temporary, file_path)
        logger.info(f"{description} saved to {file_path}")
    finally:
        if temporary is not None:
            temporary.unlink(missing_ok=True)

def load_json(file_path: Path, description: str) -> dict:
    """Load a required JSON object; invalid or missing inputs raise an error."""
    with file_path.open(encoding="utf-8") as stream:
        data = json.load(stream)
    if not isinstance(data, dict):
        raise ValueError(f"{description} must contain a JSON object")
    return data


def _check_secrets(active_records: dict[str, dict]) -> None:
    try:
        from detect_secrets.core.scan import _process_line_based_plugins
        from detect_secrets.settings import default_settings
    except ImportError as error:
        raise RuntimeError("Secret scanning requires `pyragify[scan]`.") from error

    # detect-secrets settings are process-wide.
    with _secret_scan_lock, default_settings() as settings:
        settings.disable_filters("detect_secrets.filters.common.is_ignored_due_to_verification_policies")
        for path, record in sorted(active_records.items()):
            source = record["chunks"][0]["content"]
            lines = list(enumerate(StringIO(source, newline=None), start=1))
            # shortcut: pinned detect-secrets has no public in-memory file scan API; use it when available.
            finding = next(_process_line_based_plugins(lines, path), None)
            if finding is not None:
                raise RuntimeError(f"detect-secrets flagged {path!r} at line {finding.line_number}. "
                                   "Review the source before exporting.")


FILE_TYPE_MAP = {
    ".py": "python",
    ".js": "javascript",
    ".ts": "typescript",
    ".java": "java",
    ".cpp": "cpp",
    ".go": "go",
    ".c": "c",
    ".html": "html",
    ".css": "css",
    ".md": "markdown",
    ".markdown": "markdown"
}

DEFAULT_SKIP_DIRS = ["node_modules", "__pycache__", ".venv", "venv"]

DEFAULT_SKIP_PATTERNS = [
    ".git",
    "*.png",
    "*.jpg",
    "*.jpeg",
    "*.gif",
    "*.bmp",
    "*.webp",
    "*.ico",
    "*.svg",
]

CACHE_VERSION = 11
CACHE_FILENAME = ".pyragify-cache.json"
MANAGED_OUTPUT_SUBDIRS = sorted(set(FILE_TYPE_MAP.values()) | {"other"})

MARKDOWN_HEADER_RE = re.compile(r"^(#{1,6})\s+(.*\S)\s*$")
MARKDOWN_FENCE_RE = re.compile(r"^\s*(```|~~~)")


def _process_file_worker(task_args: tuple[str, str, str, bool, Optional[Dict[str, Any]]]) -> Optional[Tuple[str, str, dict, list, Optional[Dict[str, Any]]]]:
    """
    Worker function to process a single file in a separate process.

    This function is designed to be called by a ProcessPoolExecutor. It computes
    the file's hash, chunks its content using a FileProcessor, and returns
    all necessary metadata and content for aggregation.

    Parameters
    ----------
    task_args : tuple[str, str, str, bool, Optional[Dict[str, Any]]]
        A tuple containing (file_path, repo_path, output_dir, enable_graph, graph_config).

    Returns
    -------
    tuple[str, str, dict, list, Optional[Dict[str, Any]]] or None
        A tuple containing (relative_path, new_hash, file_metadata, chunks, graph_dict) on success,
        or None if an error occurs during processing.
    """
    file_path_str, repo_path_str, output_dir_str, enable_graph, graph_config = task_args
    file_path = Path(file_path_str)
    repo_path = Path(repo_path_str)
    output_dir = Path(output_dir_str)

    try:
        # Each worker needs its own FileProcessor
        file_processor = FileProcessor(repo_path, output_dir, enable_graph=enable_graph, graph_config=graph_config)
        chunks, line_count, graph = file_processor.chunk_file(file_path, include_graph=True)

        if not chunks and line_count == 0 and file_path.stat().st_size:  # Empty files are valid.
            logger.warning(f"Worker failed to chunk file {file_path}")
            return None

        relative_path = str(file_path.relative_to(repo_path))
        source = chunks[0]["content"].encode("utf-8")
        new_hash = hashlib.md5(source).hexdigest()
        total_words = sum(len(file_processor.format_chunk(chunk, relative_path).split()) for chunk in chunks)
        file_metadata = {"path": relative_path, "chunks": len(chunks), "size": len(source), "lines": line_count, "words": total_words,
                         "hash": new_hash, "parser_limitations": chunks[0].get("parser_limitations", [])}

        # Convert graph to dict for serialization (or None if no graph)
        graph_dict = graph.to_dict() if graph else None

        return (relative_path, new_hash, file_metadata, chunks, graph_dict)
    except Exception as e:
        logger.error(f"Unhandled exception in worker for file {file_path}: {e}")
        return None

class FileProcessor:
    """
    Class for handling file processing logic.

    This class provides methods for chunking files based on their type, including Python files, Markdown files, and others.

    Attributes
    ----------
    repo_path : pathlib.Path
        The path to the repository being processed.
    output_dir : pathlib.Path
        The directory where processed output will be saved.

    Methods
    -------
    chunk_python_file(file_path)
        Chunk a Python file into semantic sections.
    chunk_markdown_file(file_path)
        Chunk a Markdown file into sections based on headers.
    chunk_file(file_path)
        Retain complete source and optionally extract an experimental graph.
    """

    def __init__(self, repo_path: Path, output_dir: Path,
                 enable_graph: bool = False, graph_config: Optional[Dict[str, Any]] = None):
        if enable_graph:
            _require_graph_extra()
        self.repo_path = repo_path.resolve()
        self.output_dir = output_dir.resolve()
        validate_directory(self.output_dir)

        # Graph building configuration
        self.enable_graph = enable_graph
        self.graph_config = graph_config or {}
        self.graph_builder = None
        self.parser_limitations = []

        if self.enable_graph:
            self.graph_builder = GraphBuilder(self.repo_path)
            logger.info("Graph building enabled for FileProcessor")

    def format_chunk(self, chunk: dict, file_path: str) -> str:
        """
        Format a chunk into plain text for saving.

        Parameters
        ----------
        chunk : dict
            The chunk of content to format.
        file_path : str
            The relative path of the file the chunk belongs to.

        Returns
        -------
        str
            A formatted plain-text representation of the chunk.
        """
        chunk_type = chunk.get("type", "unknown")
        if chunk_type == "file":
            content = chunk["content"]
            fence = "`" * max(3, max((len(run) + 1 for run in re.findall(r"`+", content)), default=3))
            anchor = "source-" + file_path.encode("utf-8").hex()
            # Keep the source intact, including its final newline (or lack of one).
            display_path = html.escape(json.dumps(file_path, ensure_ascii=False)[1:-1], quote=False)
            return (f'<a id="{anchor}"></a>\n\n### File: {display_path}\n\n'
                    f'Lines: {chunk["start_line"]}-{chunk["end_line"]}\n\n'
                    f'{fence}{FILE_TYPE_MAP.get(Path(file_path).suffix, "text")}\n'
                    f'{content}\n{fence}')
        name = chunk.get("name")
        start_line = chunk.get("start_line")
        end_line = chunk.get("end_line")
        lines_str = f"{start_line}-{end_line}" if start_line and end_line else None

        # Helper to create a metadata header
        def create_header(display_type: str):
            parts = ["---", f"File: {file_path}", f"Type: {display_type}"]
            if name:
                parts.append(f"Name: {name}")
            if chunk_type == "markdown" and chunk.get("header"):
                parts.append(f"Header: {chunk['header']}")
            if lines_str:
                parts.append(f"Lines: {lines_str}")
            return "\n".join(parts) + "\n---\n\n"

        # Generic code chunk formatting
        if "code" in chunk:
            docstring = chunk.get("docstring")
            code = chunk.get("code", "")
            lang = FILE_TYPE_MAP.get(Path(file_path).suffix, chunk_type.split('_')[0])
            display_type = chunk_type.replace('_', ' ').title()

            header = create_header(display_type)
            title = f"### {display_type}: `{name}`\n\n"
            docstring_md = f"**Docstring:**\n> {docstring}\n\n" if docstring else ""
            code_md = f"**Code:**\n```{lang}\n{code.strip()}\n```"
            return f"{header}{title}{docstring_md}{code_md}"

        # Fallback for content-based chunks (like full files or markdown sections)
        elif "content" in chunk:
            content = chunk.get("content", "")
            suffix = Path(file_path).suffix
            lang = FILE_TYPE_MAP.get(suffix, "text")
            if chunk_type == "file":
                display_type = "File Content"
            elif chunk_type == "markdown":
                display_type = "Markdown Section"
            else:
                display_type = chunk_type.replace('_', ' ').title()
            header = create_header(display_type)
            title = f"### {chunk.get('name') or chunk.get('header') or display_type}\n\n"

            # Handle different content types
            if isinstance(content, list):
                # For comments or other list-based content
                if chunk_type == "comments":
                    content_md = "\n".join(f"- Line {c['line']}: {c['text']}" for c in content)
                else:
                    content_md = "\n".join(str(item) for item in content)
            else:
                # For string content
                content_md = f"```{lang}\n{content.strip()}\n```" if chunk_type == "file" else content.strip()

            return f"{header}{title}{content_md}"

        else:
            return f"---\nFile: {file_path}\nType: {chunk_type.title()}\n---\n\n{chunk}"

    def chunk_python_file(self, file_path: Path) -> tuple[list, int]:
        """
        Chunk a Python file into semantic sections, including code, functions, and comments.

        Parameters
        ----------
        file_path : pathlib.Path
            The path to the Python file to be chunked.

        Returns
        -------
        list of dict
            A list of dictionaries where each dictionary represents a chunk with metadata and content.

        Notes
        -----
        The chunks include functions, classes, and inline comments. Each chunk contains the following keys:
        - 'type': The type of the chunk (e.g., 'function', 'class', 'comments').
        - 'name': The name of the function or class (if applicable).
        - 'docstring': The docstring associated with the function or class.
        - 'code': The actual code of the function or class.
        - 'line_count': The number of lines in the file.
        """

        chunks = []
        try:
            with open(file_path, "r", encoding="utf-8") as f:
                file_content = f.read()

            lines = file_content.splitlines()
            line_count = len(lines)

            # Extract functions and classes using AST
            tree = ast.parse(file_content, filename=file_path)
            for node in ast.walk(tree):
                if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef)):
                    func_name = node.name
                    code_snippet = ast.get_source_segment(file_content, node)
                    chunks.append({
                        "type": "function",
                        "name": func_name,
                        "docstring": ast.get_docstring(node),
                        "code": code_snippet,
                        "start_line": node.lineno,
                        "end_line": node.end_lineno,
                        "metadata": {"column": node.col_offset, "end_column": node.end_col_offset},
                    })
                elif isinstance(node, ast.ClassDef):
                    if not hasattr(node, 'end_lineno'): continue # Skip nodes without end line info
                    class_name = node.name
                    code_snippet = ast.get_source_segment(file_content, node)
                    methods = []
                    for class_node in node.body:
                        if isinstance(class_node, (ast.FunctionDef, ast.AsyncFunctionDef)):
                            method_name = class_node.name
                            methods.append({
                                "name": method_name,
                            })
                    chunks.append({
                        "type": "class",
                        "name": class_name,
                        "methods": methods,
                        "docstring": ast.get_docstring(node),
                        "code": code_snippet,
                        "start_line": node.lineno,
                        "end_line": node.end_lineno,
                        "metadata": {"column": node.col_offset, "end_column": node.end_col_offset},
                    })

            # Extract inline comments using tokenize
            tokens = tokenize.generate_tokens(StringIO(file_content).readline)
            comments = []
            for token in tokens:
                if token.type == tokenize.COMMENT:
                    line_number = token.start[0]
                    comment_text = token.string.lstrip("#").strip()
                    comments.append({
                        "type": "comment",
                        "line": line_number,
                        "text": comment_text
                    })
            if comments:
                chunks.append({"type": "comments", "name": "Comments", "content": comments})

        except Exception as e:
            self.parser_limitations.append(f"Python graph extraction failed: {e}")
            logger.warning(f"Error chunking Python file {file_path}: {e}")
        return chunks, line_count if 'line_count' in locals() else 0

    def chunk_markdown_file(self, file_path: Path) -> tuple[list, int]:
        """
        Chunk a Markdown file into sections based on headers.

        Parameters
        ----------
        file_path : pathlib.Path
            The path to the Markdown file to be chunked.

        Returns
        -------
        list of dict
            A list of dictionaries where each dictionary represents a chunk with a header and its associated content.

        Notes
        -----
        Each chunk contains the following keys:
        - 'header': The header text (e.g., '# Title').
        - 'content': The content under the header.
        """

        chunks = []
        try:
            with open(file_path, "r", encoding="utf-8") as f:
                lines = f.readlines()
            line_count = len(lines)
    
            current_chunk = {"type": "markdown", "header": None, "name": file_path.stem, "content": ""}
            heading_stack: List[str] = []
            in_code_block = False

            for line_number, line in enumerate(lines, start=1):
                if MARKDOWN_FENCE_RE.match(line):
                    in_code_block = not in_code_block
                    current_chunk["content"] += line
                    continue

                header_match = MARKDOWN_HEADER_RE.match(line) if not in_code_block else None
                if header_match:
                    if current_chunk["header"] or current_chunk["content"].strip():
                        chunks.append(current_chunk)

                    level = len(header_match.group(1))
                    title = header_match.group(2).strip()
                    heading_stack = heading_stack[:level - 1]
                    heading_stack.append(title)

                    current_chunk = {
                        "type": "markdown",
                        "header": line.strip(),
                        "name": " > ".join(heading_stack),
                        "content": "",
                        "start_line": line_number,
                    }
                else:
                    current_chunk["content"] += line
            if current_chunk["header"] or current_chunk["content"].strip():
                chunks.append(current_chunk)
        except Exception as e:
            self.parser_limitations.append(f"Markdown graph extraction failed: {e}")
            logger.warning(f"Error chunking Markdown file {file_path}: {e}")
        return chunks, line_count if 'line_count' in locals() else 0

    def chunk_file(
        self,
        file_path: Path,
        include_graph: bool = False,
    ) -> Union[Tuple[List[Dict[str, Any]], int], Tuple[List[Dict[str, Any]], int, Optional[KnowledgeGraph]]]:
        """
        Retain one complete UTF-8 source block and optionally build a graph.

        Parameters
        ----------
        file_path : pathlib.Path
            The path to the file to be chunked.

        Returns
        -------
        Tuple[List[Dict[str, Any]], int, Optional[KnowledgeGraph]]
            A tuple containing:
            - List of chunks (dict)
            - Total number of lines in the file (int)
            - Knowledge graph for the file (optional, only if graph building is enabled)

        Notes
        -----
        Source retention does not use parsers. Type-specific extractors are used
        only for the separate experimental graph; their failures do not remove source.
        """
        suffix = file_path.suffix
        language = FILE_TYPE_MAP.get(suffix, "unknown")

        try:
            content = file_path.read_bytes().decode("utf-8")
        except (OSError, UnicodeError) as e:
            logger.warning(f"Error reading file {file_path}: {e}")
            return ([], 0, None) if include_graph else ([], 0)
        line_count = sum(1 for _ in StringIO(content, newline=None))
        chunks = [{"type": "file", "name": file_path.name, "content": content,
                   "start_line": 1 if content else 0, "end_line": line_count}]

        # Build graph if enabled
        graph = None
        if self.enable_graph and self.graph_builder:
            self.parser_limitations = chunks[0]["parser_limitations"] = [
                "Graph extraction is experimental and may omit symbols or relationships; source is retained verbatim."
            ]
            try:
                if suffix == ".py":
                    graph_chunks, _ = self.chunk_python_file(file_path)
                elif suffix in {".md", ".markdown"}:
                    graph_chunks, _ = self.chunk_markdown_file(file_path)
                elif suffix in FILE_TYPE_MAP:
                    graph_chunks, _ = self.chunk_tree_sitter_file(file_path, suffix)
                else:
                    graph_chunks = chunks
                graph = self.graph_builder.build_from_chunks(file_path, graph_chunks, language)

                # Extract additional dependencies from file content
                try:
                    dependencies = self.graph_builder.extract_dependencies(file_path, content, language)
                    self.graph_builder.add_dependency_edges(graph, file_path, language, dependencies)
                except Exception as e:
                    self.parser_limitations.append(f"Graph dependencies failed: {e}")
                    logger.warning(f"Error extracting dependencies from {file_path}: {e}")

                logger.debug(f"Built knowledge graph for {file_path} with {len(graph.nodes)} nodes and {len(graph.edges)} edges")
            except Exception as e:
                chunks[0]["parser_limitations"].append(str(e))
                logger.warning(f"Error building graph for {file_path}: {e}")

        if include_graph:
            return chunks, line_count, graph
        return chunks, line_count

    def _query_tree_sitter(self, language: Language, root_node: Node, source: str, query_str: str, chunk_type: str) -> list[dict[str, str]]:
        """
        Run a tree-sitter query and create code chunks from the matches.

        This helper function executes a given tree-sitter query against a parsed
        source code tree. For each match, it extracts the relevant code segment
        and an associated name (if available), then packages them into a
        dictionary representing a code chunk.

        Parameters
        ----------
        language : Language
            The tree-sitter language object used for the query.
        root_node : Node
            The root node of the parsed source code's abstract syntax tree.
        source : str
            The original source code as a string, used to extract code snippets.
        query_str : str
            The S-expression-based query string to run against the tree.
        chunk_type : str
            A string label to assign to the 'type' key of the created chunks.

        Returns
        -------
        list[dict[str, str]]
            A list of dictionaries, where each dictionary is a chunk containing
            'type', 'name', and 'code' keys. Returns an empty list if an
            error occurs or no matches are found.
        """
        chunks = []
        try:
            from tree_sitter import Query, QueryCursor

            query = Query(language, query_str)
            for match in QueryCursor(query).matches(root_node):
                match_captures = tree_sitter_match_captures(match)

                name_node = match_captures.get('name')
                name = name_node.text.decode('utf8') if name_node else "anonymous"

                main_node = None
                for key, node in match_captures.items():
                    if key != 'name':
                        main_node = node
                        break  # Found the main node
                if not main_node:
                    continue

                code = main_node.text.decode("utf-8")
                chunks.append({
                    "type": chunk_type, "name": name, "code": code,
                    "start_line": main_node.start_point[0] + 1, "end_line": main_node.end_point[0] + 1
                })
        except Exception as e:
            self.parser_limitations.append(f"Tree-sitter graph query failed ({chunk_type}): {e}")
            logger.warning(f"Error in tree-sitter query for {chunk_type}: {e}")
        return chunks

    def chunk_tree_sitter_file(self, file_path: Path, suffix: str) -> tuple[list, int]:
        """
        Chunk a file using tree-sitter for supported languages.

        Parameters
        ----------
        file_path : pathlib.Path
            The path to the file to be chunked.
        suffix : str
            The file suffix (extension) to determine the language.

        Returns
        -------
        list of dict
            A list of dictionaries, each representing a semantic chunk with keys like 'type', 'name', and 'code' or 'content'.

        Notes
        -----
        Supports semantic extraction for JavaScript/TypeScript (functions, classes, arrow functions), Java (methods, classes), C/C++ (functions, structs), HTML (scripts, styles), and CSS (rules). Falls back to full content if parsing fails.
        """
        try:
            source = file_path.read_bytes().decode("utf-8")
            line_count = source.count('\n') + 1
            lang_name = FILE_TYPE_MAP[suffix]

            chunks = []

            # Try tree-sitter parsing first
            try:
                language, parser = get_tree_sitter_language_and_parser(lang_name)
                tree = parser.parse(bytes(source, "utf8"))
                root_node = tree.root_node
                if root_node.has_error:
                    self.parser_limitations.append(f"Tree-sitter {lang_name} syntax errors; graph extraction may be incomplete.")

                if lang_name in ["javascript", "typescript"]:
                    chunks.extend(_JavaScriptAnalysis(root_node).chunks)

                elif lang_name == "java":
                    chunks.extend(self._query_tree_sitter(language, root_node, source,
                        "(method_declaration name: (identifier) @name) @method_declaration", "java_method"))
                    chunks.extend(self._query_tree_sitter(language, root_node, source,
                        "(class_declaration name: (identifier) @name) @class_declaration", "java_class"))

                elif lang_name in ["cpp", "c"]:
                    chunks.extend(self._query_tree_sitter(language, root_node, source, '''
                    (function_definition
                      declarator: (function_declarator
                        declarator: (identifier) @name
                      )
                    ) @function_definition
                    ''', "cpp_function"))

                    # Struct/Class for C++
                    if lang_name == "cpp":
                        chunks.extend(self._query_tree_sitter(language, root_node, source, '''
                            (struct_specifier name: (type_identifier) @name) @struct_specifier
                        ''', "cpp_struct"))
                        chunks.extend(self._query_tree_sitter(language, root_node, source, '''
                            (class_specifier name: (type_identifier) @name) @class_specifier
                        ''', "cpp_class"))

                elif lang_name == "go":
                    chunks.extend(self._query_tree_sitter(language, root_node, source, '''
                        (function_declaration
                          name: (identifier) @name
                        ) @function_declaration
                    ''', "go_function"))
                    chunks.extend(self._query_tree_sitter(language, root_node, source, '''
                        (type_declaration
                          (type_spec name: (type_identifier) @name)
                        ) @type
                    ''', "go_type"))

            except Exception as e:
                self.parser_limitations.append(f"Tree-sitter {lang_name} graph extraction failed: {e}")
                logger.warning(f"Tree-sitter parsing failed for {lang_name}: {e}")

            # Fallback to regex for HTML/CSS or if tree-sitter failed
            if not chunks:
                if lang_name == "html":
                    # Simple regex fallback for tags
                    import re
                    scripts = re.findall(r'<script[^>]*>(.*?)</script>', source, re.DOTALL | re.IGNORECASE)
                    for script in scripts:
                        chunks.append({"type": "html_script", "content": script.strip()})
                    styles = re.findall(r'<style[^>]*>(.*?)</style>', source, re.DOTALL | re.IGNORECASE)
                    for style in styles:
                        chunks.append({"type": "html_style", "content": style.strip()})
                    if not chunks:
                        chunks = [{"type": "html", "content": source}]

                # CSS: Chunk by rules
                elif lang_name == "css":
                    import re
                    rules = re.split(r'([@][^{]+{[^}]*}|{[^{}]*})', source)
                    for rule in rules:
                        if rule.strip() and '{' in rule:
                            chunks.append({"type": "css_rule", "content": rule.strip()})
                    if not chunks:
                        chunks = [{"type": "css", "content": source}]

                else:
                    # For other languages, fall back to full file content
                    chunks = [{"type": "file", "name": file_path.name, "content": source}]

            return chunks, line_count
        except Exception as e:
            self.parser_limitations.append(f"{suffix} graph extraction failed: {e}")
            logger.warning(f"Error chunking {suffix} file {file_path}: {e}")
            content = file_path.read_text(encoding="utf-8")
            return [{"type": "file", "name": file_path.name, "content": content}], content.count('\n') + 1

class RepoContentProcessor:
    """
    Class for processing an entire repository.

    This class orchestrates file-level processing, manages metadata, and saves the results to disk.

    Attributes
    ----------
    repo_path : pathlib.Path
        The path to the repository being processed.
    output_dir : pathlib.Path
        The directory where processed output will be saved.
    max_words : int
        The maximum number of words allowed per output chunk.
    max_file_size : int
        The maximum file size (in bytes) for processing.
    skip_patterns : list of str
        Patterns for files to skip.
    skip_dirs : list of str
        Directory names to skip.
    ignore_patterns : pathspec.GitIgnoreSpec
        Compiled configured skip patterns.
    dockerignore_patterns : pathspec.GitIgnoreSpec
        Compiled patterns from the source root's ``.dockerignore``.
    current_word_counts : collections.defaultdict
        Current chunk word counts by output subdirectory.
    content_buffers : collections.defaultdict
        Content being accumulated by output subdirectory.
    hashes : dict
        Current source file hashes saved for inspection.
    file_counter : collections.defaultdict
        Counter for output files by type.
    metadata : dict
        Metadata about processed and skipped files.

    Methods
    -------
    should_skip(file_path)
        Determine if a file or directory should be skipped.
    save_chunk(chunk, subdir, file_path)
        Buffer a source block and return its output byte mapping.
    save_content(subdir)
        Save the accumulated content to a file.
    process_repo()
        Process all files in the repository.
    get_file_type_subdir(file_path)
        Determine the output subdirectory for a file based on its type.
    """

    def __init__(self, repo_path: Path, output_dir: Path, max_words: int = 200000, max_file_size: int = 10 * 1024 * 1024, skip_patterns: list = None, skip_dirs: list = None, enable_graph: bool = False, graph_config: Optional[Dict[str, Any]] = None, scan_secrets: bool = False):
        if max_words <= 0:
            raise ValueError("max_words must be positive")
        self.repo_path = repo_path.resolve()
        self.output_dir = self._validate_output_path(output_dir)
        self.graph_config = graph_config or {}
        unsupported = set(self.graph_config) - {"enabled", "output_dir", "format"}
        if enable_graph and (unsupported or self.graph_config.get("format", "json") != "json"):
            raise ValueError("Only JSON graph output is supported; unsupported settings: "
                             f"{sorted(unsupported) or ['format']}")
        self.graph_output_dir = self._validate_output_path(
            self.output_dir / self.graph_config.get("output_dir", "graphs")
        ) if enable_graph else None
        self._gitignore_specs = {}
        self._ignore_root = self.repo_path
        self.max_words = max_words
        self.max_file_size = max_file_size
        self.scan_secrets = scan_secrets
        self.skip_patterns = list(dict.fromkeys(DEFAULT_SKIP_PATTERNS + (skip_patterns or [])))
        self.skip_dirs = skip_dirs or list(DEFAULT_SKIP_DIRS)
        dockerignore = self._load_dockerignore()
        self.dockerignore_patterns = pathspec.GitIgnoreSpec.from_lines(dockerignore)
        self.ignore_patterns = pathspec.GitIgnoreSpec.from_lines(self.skip_patterns)
        # Configured patterns follow .dockerignore, so a configured negation re-includes a path.
        self._selection_patterns = pathspec.GitIgnoreSpec.from_lines(dockerignore + self.skip_patterns)
        self._omitted = set()
        self.current_word_counts = defaultdict(int)
        self.content_buffers = defaultdict(bytearray)
        self.hashes = {}
        self.cache_path = self.output_dir / CACHE_FILENAME
        self._reject_output_links(self.cache_path)
        try:
            self.file_cache = load_json(self.cache_path, "File cache")
        except FileNotFoundError:
            self.file_cache = {}
        except (OSError, ValueError):
            logger.warning("Invalid optional cache; processing source again")
            self.file_cache = {}
        self.file_counter = defaultdict(int)
        self.metadata = self._empty_metadata()

        # Graph-related attributes
        self.enable_graph = enable_graph
        self.graph_config = graph_config or {}
        self.repo_graph = None
        self.all_file_graphs = []  # Store all individual file graphs

        if self.enable_graph:
            from pyragify.graph import KnowledgeGraph
            self.repo_graph = KnowledgeGraph()
            logger.info("Repository graph building enabled")

        self.file_processor = FileProcessor(self.repo_path, self.output_dir, enable_graph=enable_graph, graph_config=graph_config)

        validate_directory(self.output_dir)

    @staticmethod
    def _empty_metadata() -> dict:
        return {
            "format_version": 1,
            "hash_algorithm": "md5",
            "source_encoding": "utf-8",
            "processed_files": [],
            "skipped_files": [],
            "reused_files": [],
            "failed_files": [],
            "summary": {"total_files_processed": 0, "total_words": 0}
        }

    def _reset_run_state(self) -> None:
        self.current_word_counts = defaultdict(int)
        self.content_buffers = defaultdict(bytearray)
        self.file_counter = defaultdict(int)
        self.metadata = self._empty_metadata()
        self._omitted = set()
        for root in (self.output_dir, self.graph_output_dir):
            if root is not None and self.repo_path in root.parents:
                relative = root.relative_to(self.repo_path).as_posix() + "/"
                if not any(relative.startswith(item["path"]) for item in self.metadata["skipped_files"]):
                    self._omit(relative, "Generated output directory")
        self.all_file_graphs = []
        if self.enable_graph:
            self.repo_graph = KnowledgeGraph()

    def _omit(self, path: str, reason: str) -> None:
        """Record an omission once; a directory entry covers its descendants."""
        if path not in self._omitted:
            self._omitted.add(path)
            self.metadata["skipped_files"].append({"path": path, "reason": reason})

    def _cache_files(self) -> dict:
        if self.file_cache.get("version") != CACHE_VERSION:
            return {}
        files = self.file_cache.get("files", {})
        return files if isinstance(files, dict) else {}

    def _is_cache_record_usable(self, record: dict, current_hash: str, relative_path: str) -> bool:
        if not isinstance(record, dict):
            return False
        if record.get("hash") != current_hash:
            return False

        metadata = record.get("metadata")
        if not isinstance(metadata, dict) or metadata.get("path") != relative_path:
            return False
        chunks = record.get("chunks")
        if not isinstance(chunks, list) or len(chunks) != 1 or not isinstance(chunks[0], dict):
            return False
        chunk = chunks[0]
        content = chunk.get("content")
        if chunk.get("type") != "file" or not isinstance(content, str):
            return False
        try:
            cached_hash = hashlib.md5(content.encode("utf-8")).hexdigest()
        except UnicodeEncodeError:
            return False
        if cached_hash != current_hash:
            return False
        if metadata.get("hash") != current_hash or not isinstance(metadata.get("parser_limitations"), list):
            return False
        line_count = sum(1 for _ in StringIO(content, newline=None))
        for stored, expected in (
            (chunk.get("start_line"), int(bool(content))),
            (chunk.get("end_line"), line_count),
            (metadata.get("lines"), line_count),
        ):
            if type(stored) is not int or stored != expected:
                return False
        if self.enable_graph:
            try:
                KnowledgeGraph.from_dict(record.get("graph"))
            except (TypeError, ValueError, AttributeError):
                return False
        return True

    @staticmethod
    def _reject_output_links(path: Path) -> None:
        if any(part.is_symlink() or part.is_junction() for part in (path, *path.parents)):
            raise ValueError(f"Symlinks and junctions are unsafe in output paths ({path})")

    def _validate_output_path(self, path: Path) -> Path:
        path = Path(os.path.abspath(path))
        self._reject_output_links(path)
        if path == self.repo_path or path in self.repo_path.parents:
            raise ValueError("Output must not equal or contain the source repository")
        return path

    def _is_inside_output_dir(self, file_path: Path) -> bool:
        return any(root == file_path or root in file_path.parents
                   for root in (self.output_dir, self.graph_output_dir) if root is not None)

    @staticmethod
    def _source_link_reason(path: Path) -> str | None:
        # Check ancestors first so classification never looks through a link.
        for part in (*reversed(path.parents), path):
            if part.is_symlink():
                return "Symlink excluded"
            if part.is_junction():
                return "Junction excluded"
        return None

    def _discover_files(self):
        self._ignore_root = self.repo_path
        ceilings = set()
        resolve_ceiling = True
        for entry in os.environ.get("GIT_CEILING_DIRECTORIES", "").split(os.pathsep):
            if not entry:
                # Git treats an empty entry as a promise that later paths have no symlinks.
                resolve_ceiling = False
            elif (ceiling := Path(entry)).is_absolute():
                ceilings.add(ceiling.resolve() if resolve_ceiling else Path(os.path.normpath(ceiling)))

        git_root = None
        for directory in (self.repo_path, *self.repo_path.parents):
            if directory != self.repo_path and directory in ceilings:
                break
            if (directory / ".git").exists(follow_symlinks=False):
                git_root = directory
                break

        if git_root is not None or "GIT_DIR" in os.environ:
            def git(*args: str) -> bytes:
                try:
                    result = subprocess.run(["git", "-C", str(self.repo_path), *args], capture_output=True)
                except OSError as error:
                    raise RuntimeError(f"Could not run Git for {self.repo_path}: {error}") from error
                if result.returncode:
                    diagnostic = os.fsdecode(result.stderr or result.stdout).strip()
                    raise RuntimeError(
                        f"git {' '.join(args)} failed in {self.repo_path} (exit {result.returncode}). {diagnostic}"
                    )
                return result.stdout

            def git_paths(*args: str) -> list[str]:
                names = sorted(set(git("ls-files", *args, "-z").split(b"\0")) - {b""})
                paths = [os.fsdecode(name) for name in names]
                for name in paths:
                    path = Path(name)
                    if path.anchor or not path.parts or ".." in path.parts:
                        raise RuntimeError(f"Git reported a path outside the source directory: {name!r}")
                return paths

            root_name = os.fsdecode(git("rev-parse", "--show-toplevel")).removesuffix("\n")
            if platform == "win32":
                root_name = root_name.removesuffix("\r")
            worktree = Path(root_name)
            if not worktree.is_absolute():
                raise RuntimeError(f"Git reported an invalid worktree path {root_name!r}")
            worktree = worktree.resolve()
            if git_root is not None and worktree != git_root:
                raise RuntimeError(f"Git reported worktree {worktree} but expected {git_root}")
            if not self.repo_path.is_relative_to(worktree):
                raise RuntimeError(f"Source directory {self.repo_path} is outside Git worktree {worktree}")
            self._ignore_root = worktree

            ignored = git_paths("--others", "--ignored", "--exclude-standard", "--directory")
            listed = git_paths("--cached", "--others", "--exclude-standard")
            if git_root == self.repo_path:
                self._omit(".git", "Git repository metadata")
            for name in ignored:
                if not self._is_inside_output_dir(self.repo_path / name):
                    self._omit(name, "Git ignore rule (directory entries cover descendants)")
            for name in listed:
                yield self.repo_path / name
            return

        def walk_error(error):
            raise error

        for directory, dirs, files in os.walk(self.repo_path, followlinks=False, onerror=walk_error):
            root = Path(directory)
            kept = []
            for name in sorted(dirs):
                path = root / name
                if self._is_inside_output_dir(path):
                    continue
                if reason := self._source_link_reason(path):
                    self._omit(str(path.relative_to(self.repo_path)), reason)
                elif rule := self._skip_rule(path):
                    self._omit(*rule)
                else:
                    kept.append(name)
            dirs[:] = kept
            for name in sorted(files):
                yield root / name

    def _gitignore_match(self, path: Path) -> Path | None:
        """Return ``path`` or its outermost ancestor that ``.gitignore`` rules exclude, if any."""
        directories = [directory for directory in reversed(path.parents)
                       if directory.is_relative_to(self._ignore_root)]
        is_directory = path.is_dir()
        # A rule inside an excluded directory cannot re-include its descendants.
        for candidate in (*directories[1:], path):
            ignored = False
            for directory in directories:
                if directory == candidate:
                    break
                if directory not in self._gitignore_specs:
                    ignore = directory / ".gitignore"
                    lines = ignore.read_text(encoding="utf-8", errors="surrogateescape").splitlines() \
                        if ignore.is_file() and not ignore.is_symlink() else []
                    self._gitignore_specs[directory] = pathspec.GitIgnoreSpec.from_lines(lines)
                relative = candidate.relative_to(directory).as_posix()
                if candidate != path or is_directory:
                    relative += "/"
                for pattern in self._gitignore_specs[directory].patterns:
                    if pattern.include is not None and pattern.match_file(relative):
                        ignored = pattern.include
            if ignored:
                return candidate
        return None

    def _publish_output(self, stage: Path) -> None:
        """Publish prepared artifacts, restoring previous files on a write failure."""
        manifest_path = self.output_dir / ".pyragify-artifacts.json"
        self._reject_output_links(manifest_path)
        previous = load_json(manifest_path, "Artifact list") if manifest_path.exists() else {}
        old_chunks = previous.get("chunks", [])
        if isinstance(old_chunks, list):
            old_chunks = [name.replace("\\", "/") if isinstance(name, str) else name for name in old_chunks]
        if not isinstance(old_chunks, list) or any(
            not isinstance(name, str) or not re.fullmatch(
                r"(?:" + "|".join(MANAGED_OUTPUT_SUBDIRS) + r")/chunk_\d+\.(?:txt|md)", name)
            for name in old_chunks
        ):
            raise ValueError("Invalid owned artifact list")
        chunks = sorted(path.relative_to(stage).as_posix() for path in stage.glob("*/chunk_*.md"))
        save_json({"chunks": chunks}, stage / manifest_path.name, "Artifact list")
        replacements = {self.output_dir / path.relative_to(stage): path
                        for path in stage.rglob("*") if path.is_file()}
        if self.enable_graph:
            del replacements[self.output_dir / "repository_graph.json"]
            replacements[self.graph_output_dir / "repository_graph.json"] = stage / "repository_graph.json"
        destinations = set(replacements) | {self.output_dir / name for name in old_chunks}
        for destination in destinations:
            self._reject_output_links(destination)
            if destination.exists() and not destination.is_file():
                raise ValueError(f"Artifact destination is not a file: {destination}")
        if not manifest_path.exists():
            # Without an artifact list, existing files at artifact paths belong to someone else.
            conflicts = sorted(os.path.relpath(path, self.output_dir) for path in destinations
                               if path.exists() or path.is_symlink())
            if conflicts:
                raise ValueError(f"Refusing to overwrite files Pyragify did not create in {self.output_dir}: "
                                 f"{', '.join(conflicts)}. Choose an empty or dedicated output directory.")
        # shortcut: rollback covers raised errors, add a journal before supporting crash recovery.
        backups = {}
        published = []
        try:
            for destination in sorted(destinations):
                destination.parent.mkdir(parents=True, exist_ok=True)
                if destination.exists():
                    with tempfile.NamedTemporaryFile(dir=destination.parent, delete=False) as stream:
                        backup = Path(stream.name)
                    backups[destination] = backup
                    shutil.copy2(destination, backup)
                else:
                    backups[destination] = None
                if destination in replacements:
                    temporary = _new_temporary_file(destination.parent)
                    try:
                        shutil.copyfile(replacements[destination], temporary)
                        os.replace(temporary, destination)
                    finally:
                        temporary.unlink(missing_ok=True)
                else:
                    destination.unlink(missing_ok=True)
                published.append(destination)
        except Exception:
            for destination in reversed(published):
                backup = backups[destination]
                if backup is None:
                    destination.unlink(missing_ok=True)
                else:
                    os.replace(backup, destination)
            raise
        finally:
            for backup in backups.values():
                if backup is not None:
                    backup.unlink(missing_ok=True)

    def _record_processed_metadata(self, active_records: dict[str, dict]) -> None:
        processed_files = []
        total_words = 0

        for relative_path in sorted(active_records):
            metadata = active_records[relative_path]["metadata"].copy()
            if not self.enable_graph:
                metadata["parser_limitations"] = []
            processed_files.append(metadata)
            total_words += metadata.get("words", 0)

        self.metadata["processed_files"] = processed_files
        self.metadata["summary"] = {
            "total_files_processed": len(processed_files),
            "total_words": total_words,
        }

    def _write_text_output(self, active_records: dict[str, dict]) -> None:
        oversized = []
        for relative_path in sorted(active_records):
            for chunk in active_records[relative_path]["chunks"]:
                words = len(self.file_processor.format_chunk(chunk, relative_path).split())
                if words > self.max_words:
                    oversized.append(f"{relative_path} ({words} words)")
        if oversized:
            raise ValueError(f"{len(oversized)} file(s) exceed max_words={self.max_words} including headers: "
                             f"{', '.join(oversized)}. Increase the limit or exclude these files.")

        files = {item["path"]: item for item in self.metadata["processed_files"]}
        for relative_path in sorted(active_records):
            record = active_records[relative_path]
            subdir = self.get_file_type_subdir(Path(relative_path))
            for chunk in record["chunks"]:
                files[relative_path]["output"] = self.save_chunk(chunk, subdir, relative_path)

        for subdir in list(self.content_buffers.keys()):
            self.save_content(subdir)

        index = ["# Repository handoff", "", "Exact UTF-8 source; each included file appears once. Line ranges refer to source files.",
                 "Source blocks add one framing newline before the closing fence; it is not part of the source.",
                 "Graph output is experimental and outside this handoff. No source parser is needed.",
                 "MD5 hashes identify source snapshots; they are not security signatures.",
                 "See metadata.json for the machine-readable manifest. Excluded directories cover all descendants.",
                 "", "## Files", ""]
        for item in files.values():
            output = item["output"]
            label = html.escape(json.dumps(item["path"], ensure_ascii=False), quote=False).replace("[", "\\[").replace("]", "\\]")
            index.append(f'- [{label}]({quote(output["part"])}#{output["anchor"]}) '
                         f'— lines {output["start_line"]}-{output["end_line"]}; MD5 {item["hash"]}')
        index.extend(["", "## Omissions", ""])
        for item in self.metadata["skipped_files"]:
            index.append(f'- {html.escape(json.dumps(item["path"], ensure_ascii=False), quote=False)}: {item["reason"]}')
        if not self.metadata["skipped_files"]:
            index.append("None.")
        index.extend(["", "## Failures", "", "None. Source failures abort publication.", "", "## Parser limitations", ""])
        limitations = sorted({note for item in files.values() for note in item["parser_limitations"]})
        index.extend(limitations or ["None for source retention; source is copied without parsing."])
        text = "\n".join(index) + "\n"
        if len(text.split()) > self.max_words:
            raise ValueError("index.md exceeds max_words; increase the limit or reduce the selected files")
        (self.output_dir / "index.md").write_text(text, encoding="utf-8")

    def _rebuild_graph_from_records(self, active_records: dict[str, dict]) -> None:
        if not self.enable_graph or not self.repo_graph:
            return

        for relative_path in sorted(active_records):
            graph_dict = active_records[relative_path].get("graph")
            if not graph_dict:
                continue
            file_graph = KnowledgeGraph.from_dict(graph_dict)
            self.all_file_graphs.append(file_graph)
            self.repo_graph.merge(file_graph)
            logger.debug(f"Merged cached graph for {relative_path} into repository graph")

    def _load_dockerignore(self) -> list[str]:
        """Read ignore patterns from the source root's ``.dockerignore``, if present."""
        file_path = self.repo_path / ".dockerignore"
        lines = []
        if file_path.is_file() and not file_path.is_symlink():
            logger.info("Loading ignore patterns from .dockerignore")
            lines = file_path.read_text(encoding="utf-8", errors="surrogateescape").splitlines()
        return lines

    def should_skip(self, file_path: Path) -> bool:
        """
        Determine if a file or directory should be skipped.

        Parameters
        ----------
        file_path : pathlib.Path
            The path to the file or directory to check.

        Returns
        -------
        bool
            True if a link, ignore rule, skip directory, skip pattern, or size limit excludes the path.
        """

        return self._source_link_reason(file_path) is not None or self._skip_rule(file_path) is not None

    def _skip_rule(self, file_path: Path) -> tuple[str, str] | None:
        """Return the omission path and reason of the first rule excluding ``file_path``.

        Directory omissions end with ``/`` and cover their descendants.
        """
        relative = file_path.relative_to(self.repo_path)
        is_dir = file_path.is_dir()
        pattern_path = relative.as_posix() + ("/" if is_dir else "")
        path = pattern_path if is_dir else str(relative)
        if (match := self._gitignore_match(file_path)) is not None:
            if match != file_path and self.repo_path in match.parents:
                # One entry covers every path below an ignored directory inside the export.
                return match.relative_to(self.repo_path).as_posix() + "/", "Git ignore rule"
            return path, "Git ignore rule"
        directories = relative.parts if is_dir else relative.parts[:-1]
        for depth, part in enumerate(directories, start=1):
            if part in self.skip_dirs:
                return Path(*relative.parts[:depth]).as_posix() + "/", "Configured skip directory"
        if self._selection_patterns.match_file(pattern_path):
            if self.ignore_patterns.match_file(pattern_path):
                return path, "Configured skip pattern"
            return path, ".dockerignore rule"
        if not is_dir and file_path.stat().st_size > self.max_file_size:
            return path, "File exceeds size limit"
        return None

    def save_chunk(self, chunk: dict, subdir: Path, file_path: str) -> dict:
        """
        Buffer a formatted chunk within the word limit and return its output mapping.

        Parameters
        ----------
        chunk : dict
            The chunk of content to save.
        subdir : pathlib.Path
            The subdirectory where the chunk should be saved.
        file_path : str
            The relative path of the file the chunk belongs to.
        """
        formatted = self.file_processor.format_chunk(chunk, file_path)
        chunk_word_count = len(formatted.split())
        if chunk_word_count > self.max_words:
            raise ValueError(f"{file_path} needs {chunk_word_count} words including headers; "
                             f"max_words={self.max_words}. Increase the limit or exclude this file.")
        if self.current_word_counts[subdir] + chunk_word_count > self.max_words:
            self.save_content(subdir)
        output = {"part": f"{subdir}/chunk_{self.file_counter[subdir]}.md"}
        buffer = self.content_buffers[subdir]
        encoded = formatted.encode("utf-8")
        if chunk.get("type") == "file":
            # The last newline frames the closing fence and sits just after the source.
            end = len(buffer) + encoded.rindex(b"\n")
            output.update({"anchor": "source-" + file_path.encode("utf-8").hex(),
                           "start_line": chunk["start_line"], "end_line": chunk["end_line"],
                           "start_byte": end - len(chunk["content"].encode("utf-8")), "end_byte": end})
        buffer.extend(encoded)
        buffer.extend(b"\n\n")
        self.current_word_counts[subdir] += chunk_word_count
        return output


    def save_content(self, subdir: Path):
        """
        Save the accumulated content to a file.

        This method writes the currently accumulated content to a file in the specified subdirectory.
        After saving, the content and word count are reset for the next chunk.

        Parameters
        ----------
        subdir : pathlib.Path
            The subdirectory within the output directory where the chunk file should be saved.

        Notes
        -----
        - The file is named `chunk_<counter>.md`, where `<counter>` is an incrementing number for the subdirectory.
        - If the subdirectory does not exist, it is created automatically.
        - After saving, `self.content_buffers[subdir]` and `self.current_word_counts[subdir]` are reset for the next chunk.

        Examples
        --------
        To save the current content to a subdirectory:
            >>> processor = RepoContentProcessor(repo_path=Path("repo"), output_dir=Path("output"))
            >>> subdir = Path("python")
            >>> processor.content_buffers[subdir].extend(b"This is some chunked content.")
            >>> processor.current_word_counts[subdir] = 5
            >>> processor.save_content(subdir)

        Raises
        ------
        OSError
            If the file cannot be created or written; the error propagates.
        """

        if self.content_buffers[subdir]:
            file_path = self.output_dir / subdir / f"chunk_{self.file_counter[subdir]}.md"
            file_path.parent.mkdir(parents=True, exist_ok=True)
            file_path.write_bytes(self.content_buffers[subdir])
            logger.info(f"Saved chunk to {file_path}")
            self.file_counter[subdir] += 1
            self.content_buffers[subdir].clear()
            self.current_word_counts[subdir] = 0
            
    def process_repo(self):
        """
        Process all files in the repository in parallel.

        The per-file cache avoids re-chunking unchanged files, but output is
        always rebuilt from the complete cached model so incremental runs do
        not drop unchanged files from the generated model.
        """
        logger.info(f"Processing repository: {self.repo_path}")
        self._reset_run_state()
        self._gitignore_specs.clear()

        # 1. Discover files and decide which ones need fresh processing.
        logger.info("Discovering and filtering files...")
        active_records = {}
        cache_files = self._cache_files()
        files_to_process = []

        for file_path in self._discover_files():
            if self._is_inside_output_dir(file_path):
                logger.debug(f"Skipped generated output artifact: {file_path}")
                continue
            relative_path = str(file_path.relative_to(self.repo_path))
            if reason := self._source_link_reason(file_path):
                self._omit(relative_path, reason)
                continue
            try:
                mode = file_path.lstat().st_mode
            except (FileNotFoundError, NotADirectoryError):
                self._omit(relative_path, "Source path missing from working tree")
                continue
            if not stat.S_ISREG(mode):
                if stat.S_ISDIR(mode):
                    relative_path = file_path.relative_to(self.repo_path).as_posix() + "/"
                    reason = "Nested repository or submodule boundary"
                elif stat.S_ISLNK(mode):
                    reason = "Symlink excluded"
                else:
                    reason = "Special file (not regular source)"
                self._omit(relative_path, reason)
                continue
            if rule := self._skip_rule(file_path):
                self._omit(*rule)
                continue

            try:
                source = file_path.read_bytes()
                if b"\x00" in source:
                    self._omit(relative_path, "Binary file (NUL byte)")
                    continue
                source.decode("utf-8")
            except (OSError, UnicodeDecodeError) as error:
                self.metadata["failed_files"].append({"path": relative_path, "reason": str(error)})
                continue

            current_hash = hashlib.md5(source).hexdigest()
            cache_record = cache_files.get(relative_path)
            if self._is_cache_record_usable(cache_record, current_hash, relative_path):
                active_records[relative_path] = cache_record
                self.metadata["reused_files"].append(relative_path)
                logger.debug(f"Reused cached chunks for unchanged file: {file_path}")
                continue

            files_to_process.append(file_path)

        if not files_to_process:
            logger.info("No new or modified files to process.")
        else:
            logger.info(f"Found {len(files_to_process)} new or modified files to process.")
            # 2. Process new or modified files in parallel.
            tasks = [(str(fp), str(self.repo_path), str(self.output_dir), self.enable_graph, self.graph_config) for fp in files_to_process]
            workers = cpu_count() or 1
            if platform == "win32":
                workers = min(workers, 61)
            with ProcessPoolExecutor(max_workers=workers) as executor:
                results = executor.map(_process_file_worker, tasks)
                for i, result in enumerate(results):
                    source_path = files_to_process[i]
                    relative_source_path = str(source_path.relative_to(self.repo_path))
                    if result is None:
                        logger.warning("A worker failed to process a file.")
                        self.metadata["failed_files"].append({"path": relative_source_path, "reason": "Error processing file"})
                        continue

                    relative_path, new_hash, file_metadata, chunks, graph_dict = result
                    logger.info(f"Aggregating results for {relative_path} ({i + 1}/{len(files_to_process)})")
                    active_records[relative_path] = {
                        "hash": new_hash,
                        "metadata": file_metadata,
                        "chunks": chunks,
                        "graph": graph_dict,
                    }

        if self.metadata["failed_files"]:
            raise RuntimeError(f"Source processing failed: {self.metadata['failed_files']}")

        if self.scan_secrets:
            _check_secrets(active_records)

        # 3. Rebuild aggregate output from every active source record.
        self.hashes = {
            relative_path: record["hash"]
            for relative_path, record in sorted(active_records.items())
        }
        self._record_processed_metadata(active_records)
        self._rebuild_graph_from_records(active_records)

        # 4. Resolve cross-file references
        if self.enable_graph and self.repo_graph and self.all_file_graphs:
            try:
                from pyragify.graph import GraphBuilder
                graph_builder = GraphBuilder(self.repo_path)
                graph_builder.graph = self.repo_graph
                graph_builder.resolve_cross_file_references(self.all_file_graphs)
                logger.info("Cross-file reference resolution completed")

                # Validate and repair the graph
                validation_results = graph_builder.validate_graph()
                if not validation_results["is_valid"] or validation_results["warnings"]:
                    logger.info("Graph validation found issues, attempting repair...")
                    graph_builder.repair_graph(validation_results)

                    # Re-validate after repair
                    final_validation = graph_builder.validate_graph()
                    if final_validation["is_valid"]:
                        logger.info("Graph repair successful")
                    else:
                        logger.warning("Some graph issues could not be repaired")

            except Exception as e:
                logger.warning(f"Failed to resolve cross-file references: {e}")

        # 5. Save final state
        self.file_cache = {"version": CACHE_VERSION, "files": active_records}

        with tempfile.TemporaryDirectory(prefix=".pyragify-stage-", dir=self.output_dir) as directory:
            stage = Path(directory)
            output_dir = self.output_dir
            try:
                self.output_dir = stage
                self._write_text_output(active_records)
            finally:
                self.output_dir = output_dir
            if self.enable_graph and self.repo_graph:
                graph_dict = self.repo_graph.to_dict()
                save_json(graph_dict, stage / "repository_graph.json", "Repository graph")
                self.metadata["graph"] = graph_dict["metadata"].copy()
                graph_path = self.graph_output_dir / "repository_graph.json"
                try:
                    graph_path = Path(os.path.relpath(graph_path, output_dir))
                except ValueError:
                    # Windows paths on different drives have no relative representation.
                    pass
                self.metadata["graph"]["output_path"] = graph_path.as_posix()
            save_json(self.metadata, stage / "metadata.json", "Metadata")
            save_json(self.hashes, stage / "hashes.json", "Hashes")
            save_json(self.file_cache, stage / CACHE_FILENAME, "File cache")
            self._publish_output(stage)

        logger.info("Repository processing complete.")

    def get_file_type_subdir(self, file_path: Path) -> str:
        """
        Determine the subdirectory for a file based on its type.

        This method maps a file's extension to a predefined subdirectory name using the `FILE_TYPE_MAP` dictionary.
        If the file extension is not recognized, it defaults to "other".

        Parameters
        ----------
        file_path : pathlib.Path
            The path to the file whose subdirectory is being determined.

        Returns
        -------
        str
            The name of the subdirectory where the file should be categorized.
            For example, "python" for `.py` files, "markdown" for `.md` files, and "other" for unrecognized file types.

        Notes
        -----
        - The `FILE_TYPE_MAP` dictionary defines the mappings between file extensions and subdirectory names.
        - This method ensures that files are categorized consistently based on their type.

        Examples
        --------
        To get the subdirectory for a file:
            >>> processor = RepoContentProcessor(repo_path=Path("repo"), output_dir=Path("output"))
            >>> processor.get_file_type_subdir(Path("example.py"))
            'python'

            >>> processor.get_file_type_subdir(Path("README.md"))
            'markdown'

            >>> processor.get_file_type_subdir(Path("unknown.xyz"))
            'other'
        """

        return FILE_TYPE_MAP.get(file_path.suffix, "other")
