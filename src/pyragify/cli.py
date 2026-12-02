import typer
import logging
from pathlib import Path
from typing import Any
from omegaconf import OmegaConf
from pyragify.processor import RepoContentProcessor, load_json

# Configure logging
logging.basicConfig(
    format="%(asctime)s - %(levelname)s - %(message)s",
    level=logging.INFO,
    handlers=[logging.StreamHandler()]
)
logger = logging.getLogger(__name__)

app = typer.Typer(help="Export complete repository source as Markdown with a provenance manifest.")


def _config_value(config: Any, key: str, default: Any = None) -> Any:
    return config[key] if key in config else default


def _plain_dict(config: Any) -> dict[str, Any]:
    if config is None:
        return {}
    if OmegaConf.is_config(config):
        config = OmegaConf.to_container(config, resolve=True)
    return dict(config)


def _output_dir(config: Any) -> Path:
    return Path(_config_value(config, "output_dir", "./output") or "./output")


@app.command()
def process_repo(
    config_file: Path = typer.Option("config.yaml", help="Path to the configuration YAML file."),
    repo_path: Path = typer.Option(None, help="Override: Path to the repository to process."),
    output_dir: Path = typer.Option(None, help="Override: Directory to save output files."),
    max_words: int = typer.Option(None, help="Positive word limit per Markdown file, including headers. Oversized files fail."),
    max_file_size: int = typer.Option(None, help="Override: Maximum file size to process (in bytes)."),
    skip_patterns: list[str] = typer.Option(None, help="Override: List of file patterns to skip."),
    skip_dirs: list[str] = typer.Option(None, help="Override: List of directories to skip."),
    verbose: bool = typer.Option(None, help="Override: Enable verbose output."),
    enable_graph: bool = typer.Option(None, help="Override: Enable experimental graph output (outside the source handoff)."),
    graph_output_dir: str = typer.Option(None, help="Override: Directory to save graph files."),
    graph_format: str = typer.Option(None, help="Override: Graph serialization format (only json is supported)."),
    include_relationships: list[str] = typer.Option(None, help="Unsupported: relationship filtering is not implemented."),
    scan_secrets: bool = typer.Option(None, help="Block publication if detect-secrets flags selected source."),
) -> None:
    """
    Export complete UTF-8 source, a Markdown index, and metadata.json.

    This command processes a repository using a configuration file and optional command-line overrides. 
    Each source file is retained once. A file or index that cannot fit the word limit fails before publication.
    A Git worktree or explicit GIT_DIR requires successful Git discovery. If discovery fails,
    the previous handoff stays intact. Plain directories use filesystem discovery.

    Parameters
    ----------
    config_file : pathlib.Path, optional
        The path to the configuration YAML file. Default is "config.yaml".
    repo_path : pathlib.Path, optional
        Override for the path to the repository to process. Defaults to the value in the configuration file.
    output_dir : pathlib.Path, optional
        Override for the directory where output files will be saved. Defaults to the value in the configuration file.
    max_words : int, optional
        Override for the maximum number of words allowed per output file. Defaults to the value in the configuration file.
    max_file_size : int, optional
        Override for the maximum file size (in bytes) to process. Defaults to the value in the configuration file.
    skip_patterns : list of str, optional
        Override for the list of file patterns to skip (e.g., "*.log", "*.tmp"). Defaults to the value in the configuration file.
    skip_dirs : list of str, optional
        Override for the list of directory names to skip (e.g., "node_modules", "__pycache__"). Defaults to the value in the configuration file.
    verbose : bool, optional
        Override for enabling verbose output. When enabled, the logging level is set to DEBUG. Defaults to the value in the configuration file.

    Notes
    -----
    - If a configuration file exists, its settings are loaded first.
    - Command-line options take precedence and override corresponding configuration file values.
    - The repository is processed based on the final resolved configuration, and results are saved to the specified output directory.
    - Errors during processing are logged, and the command exits with an error code.

    Examples
    --------
    Run the command with the default configuration file:
        $ pyragify process-repo

    Override the repository path and enable verbose output:
        $ pyragify process-repo --repo-path /path/to/repo --verbose

    Specify a custom configuration file:
        $ pyragify process-repo --config-file custom_config.yaml
    """

    if include_relationships:
        raise typer.BadParameter("Relationship filtering is unsupported.", param_hint="--include-relationships")
    if graph_format is not None and graph_format != "json":
        raise typer.BadParameter("Only JSON graph output is supported.", param_hint="--graph-format")

    # Load configuration from YAML
    if config_file.exists():
        config = OmegaConf.load(config_file)
        logger.info(f"Loaded configuration from '{config_file}'")
    else:
        config = OmegaConf.create()
        if repo_path is None: # No --repo-path override
            logger.error(f"Configuration file '{config_file}' not found and --repo-path not provided.")
            raise typer.Exit(code=1)

    # Apply CLI overrides
    overrides = {
        "repo_path": repo_path,
        "output_dir": output_dir,
        "max_words": max_words,
        "max_file_size": max_file_size,
        "skip_patterns": skip_patterns,
        "skip_dirs": skip_dirs,
        "verbose": verbose,
        "scan_secrets": scan_secrets,
    }
    for key, value in overrides.items():
        if value is not None:
            config[key] = value

    # Handle graph configuration
    if "graph" not in config:
        config["graph"] = {}

    graph_overrides = {
        "enabled": enable_graph,
        "output_dir": graph_output_dir,
        "format": graph_format,
    }
    for key, value in graph_overrides.items():
        if value is not None:
            config["graph"][key] = value

    # Validate repo_path after config is loaded and merged
    resolved_repo_path = _config_value(config, "repo_path")
    if not resolved_repo_path:
        typer.echo("Error: repo_path must be defined in the config file or via --repo-path.", err=True)
        raise typer.Exit(code=1)

    repo_path_obj = Path(resolved_repo_path)
    if not repo_path_obj.exists():
        typer.echo(f"Error: Repository path '{resolved_repo_path}' does not exist.", err=True)
        raise typer.Exit(code=1)
    if not repo_path_obj.is_dir():
        typer.echo(f"Error: Repository path '{resolved_repo_path}' is not a directory.", err=True)
        raise typer.Exit(code=1)

    graph_config = _plain_dict(_config_value(config, "graph", {}))

    processor_kwargs = {
        "repo_path": repo_path_obj,
        "output_dir": _output_dir(config),
        "enable_graph": graph_config.get("enabled", False),
        "graph_config": graph_config,
    }
    for key in ("max_words", "max_file_size", "skip_patterns", "skip_dirs", "scan_secrets"):
        value = _config_value(config, key)
        if value is not None:
            processor_kwargs[key] = value

    # Initialize and run the processor
    package_logger = logging.getLogger("pyragify")
    previous_level = package_logger.level
    package_logger.setLevel(logging.DEBUG if _config_value(config, "verbose", False) else logging.INFO)
    try:
        processor = RepoContentProcessor(**processor_kwargs)
        processor.process_repo()
        logger.info("Repository processing completed successfully!")
    except Exception as e:
        typer.echo(f"Error: {e}", err=True)
        raise typer.Exit(code=1)
    finally:
        package_logger.setLevel(previous_level)

@app.command()
def query_graph(
    graph_path: Path = typer.Option(None, help="Path to the knowledge graph JSON file."),
    command: str = typer.Option(..., help="Query command to execute."),
    entity: str = typer.Option(None, help="Entity ID or name for queries."),
    depth: int = typer.Option(2, help="Traversal depth for related context."),
    pattern: str = typer.Option(None, help="Search pattern for pattern matching."),
    output_format: str = typer.Option("json", help="Output format (json, text)."),
    config_file: Path = typer.Option("config.yaml", help="Configuration YAML for locating the current export."),
) -> None:
    """
    Query the knowledge graph for context and relationships.

    Available commands:
    - related: Find related context for an entity
    - hierarchy: Get call hierarchy for a function
    - dependencies: Find dependencies for a file
    - search: Search nodes by pattern
    - stats: Show graph statistics

    Examples:
        python -m pyragify.cli query-graph --graph-path output/graphs/repository_graph.json --command related --entity "src/pyragify/graph.py::GraphBuilder"
        python -m pyragify.cli query-graph --graph-path output/graphs/repository_graph.json --command hierarchy --entity "add_node"
        python -m pyragify.cli query-graph --graph-path output/graphs/repository_graph.json --command dependencies --entity "src/pyragify/graph.py"
        python -m pyragify.cli query-graph --graph-path output/graphs/repository_graph.json --command search --pattern "function"
    """

    try:
        from pyragify.graph import KnowledgeGraph, GraphQuery

        if graph_path is None:
            config = OmegaConf.load(config_file) if config_file.exists() else {}
            output_dir = _output_dir(config)
            try:
                manifest = load_json(output_dir / "metadata.json", "Handoff manifest")
            except FileNotFoundError:
                graph_config = _plain_dict(_config_value(config, "graph", {}))
                graph_path = output_dir / graph_config.get("output_dir", "graphs") / "repository_graph.json"
            else:
                if "graph" not in manifest:
                    typer.echo("Error: The current export has no graph. Export with --enable-graph "
                               "or pass --graph-path for an archived graph.", err=True)
                    raise typer.Exit(1)
                graph_info = manifest["graph"]
                path = graph_info.get("output_path") if isinstance(graph_info, dict) else None
                if not isinstance(path, str) or not path.strip():
                    raise ValueError("Handoff manifest is missing a valid graph.output_path")
                graph_path = output_dir / path
        if not graph_path.exists():
            typer.echo(f"Error: Graph file '{graph_path}' not found.", err=True)
            raise typer.Exit(1)

        # Load graph
        graph = KnowledgeGraph.from_dict(load_json(graph_path, "graph"))
        query = GraphQuery(graph)

        # Execute command
        if command == "related":
            if not entity:
                typer.echo("Error: --entity required for 'related' command", err=True)
                raise typer.Exit(1)

            results = query.find_related_context(entity, depth)
            if output_format == "json":
                import json
                output = {
                    "entity": entity,
                    "results": [
                        {
                            "node": {
                                "id": chunk.node.id,
                                "type": chunk.node.type,
                                "name": chunk.node.name,
                                "file": chunk.node.file
                            },
                            "relevance_score": chunk.relevance_score,
                            "relationship_path": chunk.relationship_path
                        } for chunk in results
                    ]
                }
                typer.echo(json.dumps(output, indent=2))
            else:
                typer.echo(f"Related context for {entity}:")
                for chunk in results:
                    relationships = " -> ".join(chunk.relationship_path)
                    typer.echo(f"  {chunk.node.name} ({chunk.node.type}) - Score: {chunk.relevance_score:.2f} - Relationships: {relationships}")

        elif command == "hierarchy":
            if not entity:
                typer.echo("Error: --entity required for 'hierarchy' command", err=True)
                raise typer.Exit(1)

            results = query.get_call_hierarchy(entity)
            if output_format == "json":
                import json
                typer.echo(json.dumps(results, indent=2))
            else:
                typer.echo(f"Call hierarchy for {entity}:")
                typer.echo(f"  Locations: {results['locations']}")
                typer.echo("  Callers:")
                for caller in results["callers"]:
                    location = caller["file"]
                    if caller["line"] is not None:
                        location = f"{location}:{caller['line']}"
                    typer.echo(f"    {caller['name']} ({location})")
                typer.echo(f"  Callees: {results['callees']}")

        elif command == "dependencies":
            if not entity:
                typer.echo("Error: --entity required for 'dependencies' command", err=True)
                raise typer.Exit(1)

            results = query.find_dependencies(entity)
            if output_format == "json":
                import json
                typer.echo(json.dumps({"file": entity, "dependencies": results}, indent=2))
            else:
                typer.echo(f"Dependencies for {entity}:")
                for dep in results:
                    typer.echo(f"  {dep}")

        elif command == "search":
            if not pattern:
                typer.echo("Error: --pattern required for 'search' command", err=True)
                raise typer.Exit(1)

            results = query.search_by_pattern(pattern)
            if output_format == "json":
                import json
                output = {
                    "pattern": pattern,
                    "results": [
                        {
                            "id": node.id,
                            "type": node.type,
                            "name": node.name,
                            "file": node.file
                        } for node in results
                    ]
                }
                typer.echo(json.dumps(output, indent=2))
            else:
                typer.echo(f"Search results for pattern '{pattern}':")
                for node in results:
                    typer.echo(f"  {node.name} ({node.type}) in {node.file}")

        elif command == "stats":
            # Use GraphBuilder to get statistics
            from pyragify.graph import GraphBuilder
            builder = GraphBuilder(Path("."))  # Dummy path, won't be used for stats
            builder.graph = graph
            stats = builder.get_statistics()

            if output_format == "json":
                import json
                typer.echo(json.dumps(stats, indent=2))
            else:
                typer.echo("Graph Statistics:")
                typer.echo(f"  Total nodes: {stats['total_nodes']}")
                typer.echo(f"  Total edges: {stats['total_edges']}")
                typer.echo(f"  Languages: {', '.join(stats['languages'])}")
                typer.echo("  Node types:")
                for node_type, count in stats['node_types'].items():
                    typer.echo(f"    {node_type}: {count}")
                typer.echo("  Edge types:")
                for edge_type, count in stats['edge_types'].items():
                    typer.echo(f"    {edge_type}: {count}")

        else:
            typer.echo(f"Error: Unknown command '{command}'", err=True)
            typer.echo("Available commands: related, hierarchy, dependencies, search, stats", err=True)
            raise typer.Exit(1)

    except typer.Exit:
        raise
    except Exception as e:
        logger.error(f"Error executing query: {e}")
        typer.echo(f"Error: {e}", err=True)
        raise typer.Exit(1)


if __name__ == "__main__":
    app()
