import json
import logging
import re
import subprocess
import sys
from pathlib import Path

import pytest
from typer.testing import CliRunner

from pyragify.cli import app


def unstyle(text: str) -> str:
    """Strip ANSI styling; Typer releases differ in whether they bundle Click."""
    return re.sub(r"\x1b\[[0-9;]*m", "", text)


def _capture_processor(monkeypatch):
    captured = {}

    class DummyProcessor:
        def __init__(self, **kwargs):
            captured["kwargs"] = kwargs

        def process_repo(self):
            captured["processed"] = True

    monkeypatch.setattr("pyragify.cli.RepoContentProcessor", DummyProcessor)
    return captured


def test_process_repo_without_config_uses_processor_defaults(tmp_path, monkeypatch):
    repo_path = tmp_path / "repo"
    repo_path.mkdir()
    captured = _capture_processor(monkeypatch)

    result = CliRunner().invoke(
        app,
        [
            "process-repo",
            "--repo-path",
            str(repo_path),
        ],
    )

    assert result.exit_code == 0, result.output
    assert captured["processed"] is True
    assert captured["kwargs"] == {
        "repo_path": repo_path,
        "output_dir": Path("./output"),
        "enable_graph": False,
        "graph_config": {},
    }


def test_process_repo_minimal_config_uses_defaults(tmp_path, monkeypatch):
    repo_path = tmp_path / "repo"
    repo_path.mkdir()
    config_path = tmp_path / "config.yaml"
    config_path.write_text(f"repo_path: {repo_path.as_posix()}\n", encoding="utf-8")
    captured = _capture_processor(monkeypatch)

    result = CliRunner().invoke(
        app,
        ["process-repo", "--config-file", str(config_path)],
    )

    assert result.exit_code == 0, result.output
    assert captured["processed"] is True
    assert captured["kwargs"] == {
        "repo_path": repo_path,
        "output_dir": Path("./output"),
        "enable_graph": False,
        "graph_config": {},
    }


def test_process_repo_cli_overrides_config_values(tmp_path, monkeypatch):
    config_repo = tmp_path / "config-repo"
    cli_repo = tmp_path / "cli-repo"
    config_repo.mkdir()
    cli_repo.mkdir()
    cli_output = tmp_path / "cli-output"
    config_path = tmp_path / "config.yaml"
    config_path.write_text(
        f"""
repo_path: {config_repo.as_posix()}
output_dir: configured-output
max_words: 10
graph:
  enabled: false
  output_dir: configured-graphs
""".lstrip(),
        encoding="utf-8",
    )
    captured = _capture_processor(monkeypatch)

    result = CliRunner().invoke(
        app,
        [
            "process-repo",
            "--config-file",
            str(config_path),
            "--repo-path",
            str(cli_repo),
            "--output-dir",
            str(cli_output),
            "--max-words",
            "123",
            "--enable-graph",
            "--graph-output-dir",
            "cli-graphs",
        ],
    )

    assert result.exit_code == 0, result.output
    assert captured["processed"] is True
    assert captured["kwargs"] == {
        "repo_path": cli_repo,
        "output_dir": cli_output,
        "enable_graph": True,
        "graph_config": {"enabled": True, "output_dir": "cli-graphs"},
        "max_words": 123,
    }


def test_process_repo_requires_repo_path_without_config(tmp_path, monkeypatch):
    captured = _capture_processor(monkeypatch)

    result = CliRunner().invoke(app, ["process-repo"])

    assert result.exit_code == 1
    assert "repo_path" in result.output
    assert "kwargs" not in captured


def test_explicit_missing_config_file_fails(tmp_path, monkeypatch):
    captured = _capture_processor(monkeypatch)
    (tmp_path / "repo").mkdir()

    result = CliRunner().invoke(app, ["process-repo", "--config-file", "missing.yaml",
                                      "--repo-path", "repo"])

    assert result.exit_code == 2
    assert "missing.yaml" in unstyle(result.output)
    assert "kwargs" not in captured


def test_unrelated_config_yaml_is_not_loaded(tmp_path, monkeypatch):
    captured = _capture_processor(monkeypatch)
    (tmp_path / "repo").mkdir()
    (tmp_path / "config.yaml").write_text("output_dir: ./data\ndatabase:\n  host: localhost\n",
                                          encoding="utf-8")

    result = CliRunner().invoke(app, ["process-repo", "--repo-path", "repo"])

    assert result.exit_code == 0, result.output
    assert captured["kwargs"]["output_dir"] == Path("./output")


@pytest.mark.parametrize(("yaml", "message"), [
    ("output_dir: ./data\ndatabase:\n  host: localhost\n", "unknown settings: database"),
    ("skip_dir: [tests]\n", "unknown settings: skip_dir"),
    ("max_words: lots\n", "max_words must be an integer"),
    ("max_words: true\n", "max_words must be an integer"),
    ("skip_patterns: '*.log'\n", "skip_patterns must be a list of strings"),
    ("verbose: 'yes'\n", "verbose must be true or false"),
    ("graph: true\n", "graph must be a mapping"),
    ("graph:\n  enabled: 'no'\n", "graph.enabled must be true or false"),
    ("- repo_path\n", "must contain a YAML mapping"),
    ("repo_path: [unclosed\n", "Could not read configuration file"),
])
def test_invalid_config_fails_before_processing(tmp_path, monkeypatch, yaml, message):
    captured = _capture_processor(monkeypatch)
    (tmp_path / "repo").mkdir()
    (tmp_path / "pyragify.yaml").write_text(yaml, encoding="utf-8")

    result = CliRunner().invoke(app, ["process-repo", "--repo-path", "repo"])

    assert result.exit_code == 1
    assert message in result.output
    assert "Traceback" not in result.output
    assert "kwargs" not in captured


def test_empty_yaml_settings_use_defaults(tmp_path, monkeypatch):
    captured = _capture_processor(monkeypatch)
    (tmp_path / "repo").mkdir()
    (tmp_path / "pyragify.yaml").write_text("repo_path: repo\nskip_dirs:\ngraph:\n", encoding="utf-8")

    result = CliRunner().invoke(app, ["process-repo"])

    assert result.exit_code == 0, result.output
    assert captured["kwargs"] == {"repo_path": Path("repo"), "output_dir": Path("./output"),
                                  "enable_graph": False, "graph_config": {}}


def test_cli_overrides_apply_before_interpolation(tmp_path, monkeypatch):
    captured = _capture_processor(monkeypatch)
    for name in ("old", "new"):
        (tmp_path / name).mkdir()
    (tmp_path / "pyragify.yaml").write_text(
        "repo_path: old\noutput_dir: ${repo_path}/export\nmax_words: 500\ngraph:\n"
        "  output_dir: ${output_dir}/graphs\n", encoding="utf-8")

    result = CliRunner().invoke(app, ["process-repo", "--repo-path", "new", "--enable-graph"])

    assert result.exit_code == 0, result.output
    assert captured["kwargs"] == {"repo_path": Path("new"), "output_dir": Path("new/export"),
                                  "enable_graph": True, "max_words": 500,
                                  "graph_config": {"output_dir": "new/export/graphs", "enabled": True}}


def test_empty_graph_settings_use_defaults(tmp_path, monkeypatch):
    captured = _capture_processor(monkeypatch)
    (tmp_path / "repo").mkdir()
    (tmp_path / "pyragify.yaml").write_text(
        "repo_path: repo\ngraph:\n  enabled: true\n  output_dir:\n  format:\n  outptu_dir:\n", encoding="utf-8")

    result = CliRunner().invoke(app, ["process-repo"])

    assert result.exit_code == 0, result.output
    # The misspelled key stays, so the processor's unsupported-setting check still rejects it.
    assert captured["kwargs"]["graph_config"] == {"enabled": True, "outptu_dir": None}


def test_empty_misspelled_graph_setting_is_rejected(tmp_path):
    (tmp_path / "repo").mkdir()
    (tmp_path / "pyragify.yaml").write_text(
        "repo_path: repo\ngraph:\n  enabled: true\n  outptu_dir:\n", encoding="utf-8")

    result = CliRunner().invoke(app, ["process-repo"])

    assert result.exit_code == 1
    assert "outptu_dir" in unstyle(result.output)


@pytest.mark.parametrize(("yaml_verbose", "override", "debug"), [
    (False, "--verbose", True),
    (True, None, True),
    (True, "--no-verbose", False),
])
def test_process_repo_verbose_reports_cache_reuse_on_stderr(tmp_path, yaml_verbose, override, debug):
    repo = tmp_path / "source"
    repo.mkdir()
    (repo / "app.py").write_text("print('hello')\n", encoding="utf-8")
    config = tmp_path / "pyragify.yaml"
    config.write_text(
        f"repo_path: source\noutput_dir: export\nverbose: {str(yaml_verbose).lower()}\n",
        encoding="utf-8",
    )
    args = [sys.executable, "-m", "pyragify", "process-repo"]
    subprocess.run(args, cwd=tmp_path, check=True, capture_output=True)
    if override is not None:
        args.append(override)
    warm = subprocess.run(args, cwd=tmp_path, check=True, capture_output=True, text=True)
    diagnostic = "Reused cached chunks for unchanged file:"
    assert (diagnostic in warm.stderr) is debug
    assert diagnostic not in warm.stdout
    manifest = json.loads((tmp_path / "export/metadata.json").read_text(encoding="utf-8"))
    assert manifest["reused_files"] == ["app.py"]


@pytest.mark.parametrize("fails", [False, True])
def test_process_repo_restores_package_logger_level(tmp_path, monkeypatch, fails):
    package_logger = logging.getLogger("pyragify")
    monkeypatch.setattr(package_logger, "level", logging.WARNING)

    def process(self):
        assert logging.getLogger("pyragify.processor").getEffectiveLevel() == logging.DEBUG
        if fails:
            raise RuntimeError("processing failed")

    monkeypatch.setattr("pyragify.cli.RepoContentProcessor.process_repo", process)
    result = CliRunner().invoke(
        app, ["process-repo", "--repo-path", str(tmp_path), "--output-dir", str(tmp_path / "export"),
              "--verbose"],
    )
    assert result.exit_code == int(fails), result.output
    assert package_logger.level == logging.WARNING


@pytest.mark.parametrize("graph_mode", ["--enable-graph", "--no-enable-graph"])
@pytest.mark.parametrize(("flag", "value"), [
    ("--include-relationships", "calls"),
    ("--graph-format", "graphml"),
])
def test_explicit_unsupported_graph_options_preserve_handoff(tmp_path, monkeypatch, graph_mode, flag, value):
    monkeypatch.chdir(tmp_path)
    repo = tmp_path / "source"
    repo.mkdir()
    app_py = repo / "app.py"
    app_py.write_text("def run(): pass\n", encoding="utf-8")
    export = tmp_path / "export"
    args = ["process-repo", "--repo-path", str(repo), "--output-dir", str(export), graph_mode]
    runner = CliRunner()
    result = runner.invoke(app, [*args, "--graph-format", "json"])
    assert result.exit_code == 0, result.output
    before = {path: path.read_bytes() for path in export.rglob("*") if path.is_file()}
    assert export / "metadata.json" in before

    app_py.write_text("def changed(): pass\n", encoding="utf-8")
    result = runner.invoke(app, [*args, flag, value])
    assert result.exit_code == 2, result.output
    assert flag in unstyle(result.output)
    assert {path: path.read_bytes() for path in export.rglob("*") if path.is_file()} == before


def test_source_only_yaml_allows_dormant_graph_settings(tmp_path, monkeypatch):
    monkeypatch.chdir(tmp_path)
    (tmp_path / "source").mkdir()
    (tmp_path / "source/app.py").write_text("print('hello')\n", encoding="utf-8")
    (tmp_path / "pyragify.yaml").write_text(
        "repo_path: source\noutput_dir: export\ngraph:\n"
        "  enabled: false\n  format: graphml\n  relationships: [calls]\n",
        encoding="utf-8",
    )
    result = CliRunner().invoke(app, ["process-repo"])
    assert result.exit_code == 0, result.output
    manifest = json.loads((tmp_path / "export/metadata.json").read_text(encoding="utf-8"))
    assert "graph" not in manifest
    assert [entry["path"] for entry in manifest["processed_files"]] == ["app.py"]


def test_query_graph_invalid_command_does_not_echo_exit_code(tmp_path):
    graph_path = tmp_path / "graph.json"
    graph_path.write_text(
        json.dumps({"nodes": {}, "edges": [], "metadata": {"languages": []}}),
        encoding="utf-8",
    )

    runner = CliRunner()
    result = runner.invoke(
        app,
        ["query-graph", "--graph-path", str(graph_path), "--command", "unknown"],
    )

    assert result.exit_code == 1
    assert "Unknown command 'unknown'" in result.output
    assert "Error: 1" not in result.output


@pytest.mark.parametrize("config_name", ["pyragify.yaml", "custom.yaml"])
@pytest.mark.parametrize("graph_dir", ["custom-graphs", "../external-graphs"])
def test_query_graph_resolves_configured_output(tmp_path, monkeypatch, config_name, graph_dir):
    monkeypatch.chdir(tmp_path)
    repo = tmp_path / "source"
    repo.mkdir()
    (repo / "app.py").write_text("def run(): pass\n", encoding="utf-8")
    config_path = tmp_path / config_name
    config_path.write_text(
        "repo_path: source\noutput_dir: export\ngraph:\n"
        f"  enabled: true\n  output_dir: {graph_dir}\n",
        encoding="utf-8",
    )
    runner = CliRunner()
    export = runner.invoke(app, ["process-repo", "--config-file", config_name,
                                 "--graph-output-dir", graph_dir])
    assert export.exit_code == 0, export.output
    manifest = json.loads((tmp_path / "export/metadata.json").read_text(encoding="utf-8"))
    assert manifest["graph"]["output_path"] == f"{graph_dir}/repository_graph.json"

    # Change the config's graph path. The current manifest still identifies the export.
    config_path.write_text(config_path.read_text(encoding="utf-8").replace(
        f"output_dir: {graph_dir}", "output_dir: unused-graphs"), encoding="utf-8")
    options = ["--config-file", config_name] if config_name != "pyragify.yaml" else []
    query = runner.invoke(app, ["query-graph", "--command", "stats", *options])
    assert query.exit_code == 0, query.output
    assert json.loads(query.output)["total_nodes"] == 2

    graph_path = tmp_path / "export" / graph_dir / "repository_graph.json"
    (repo / "app.py").write_text("def changed(): pass\n", encoding="utf-8")
    export = runner.invoke(app, ["process-repo", "--config-file", config_name, "--no-enable-graph"])
    assert export.exit_code == 0, export.output
    config_path.write_text(config_path.read_text(encoding="utf-8").replace(
        "output_dir: unused-graphs", f"output_dir: {graph_dir}"), encoding="utf-8")
    assert graph_path.is_file()
    query = runner.invoke(app, ["query-graph", "--command", "stats", *options])
    assert query.exit_code == 1
    assert "The current export has no graph" in query.output

    # An explicit graph path takes priority even when the config cannot be parsed.
    config = config_path.read_text(encoding="utf-8")
    config_path.write_text("[invalid YAML", encoding="utf-8")
    query = runner.invoke(app, ["query-graph", "--command", "stats",
                                "--graph-path", str(graph_path),
                                "--config-file", config_name])
    assert query.exit_code == 0, query.output

    # Standalone graph directories without a handoff still use the configured path.
    config_path.write_text(config, encoding="utf-8")
    (tmp_path / "export/metadata.json").unlink()
    query = runner.invoke(app, ["query-graph", "--command", "stats", *options])
    assert query.exit_code == 0, query.output


def test_query_graph_invalid_regex_fails(tmp_path):
    graph_path = tmp_path / "graph.json"
    graph_path.write_text(json.dumps({"nodes": {}, "edges": []}))
    result = CliRunner().invoke(app, ["query-graph", "--graph-path", str(graph_path),
                                     "--command", "search", "--pattern", "["])
    assert result.exit_code == 1
    assert "Error:" in result.output


def test_related_text_includes_reverse_relationship(tmp_path):
    from pyragify.graph import GraphEdge, GraphNode, KnowledgeGraph
    graph = KnowledgeGraph()
    for name in ("caller", "callee"):
        graph.add_node(GraphNode(id=name, type="function", name=name,
                                 file="app.py", language="python"))
    graph.add_edge(GraphEdge(source="caller", target="callee", type="calls"))
    path = tmp_path / "graph.json"
    path.write_text(json.dumps(graph.to_dict()))
    result = CliRunner().invoke(app, ["query-graph", "--graph-path", str(path),
                                     "--command", "related", "--entity", "callee",
                                     "--output-format", "text"])
    assert result.exit_code == 0, result.output
    assert "caller (function)" in result.output
    assert "Relationships: calls" in result.output
