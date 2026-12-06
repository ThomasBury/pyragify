import copy
import json
import os
import sys
import subprocess
from concurrent.futures import ThreadPoolExecutor

import pytest
from typer.testing import CliRunner

from pyragify.cli import app
from pyragify.graph import KnowledgeGraph
from pyragify.processor import RepoContentProcessor, save_json


@pytest.fixture(autouse=True)
def local_workers(monkeypatch):
    # Run the real worker in threads so failure injection is shared with it.
    monkeypatch.setattr("pyragify.processor.ProcessPoolExecutor", ThreadPoolExecutor)


def source(tmp_path):
    repo = tmp_path / "repo"
    repo.mkdir()
    (repo / "app.py").write_text("def run():\n    return 'original'\n")
    return repo, tmp_path / "output"


def snapshot(output):
    return {str(p.relative_to(output)): p.read_bytes()
            for p in output.rglob("*") if p.is_file()}


def assert_link_omissions(output, paths, reason, target_content):
    manifest = json.loads((output / "metadata.json").read_text(encoding="utf-8"))
    index = (output / "index.md").read_text(encoding="utf-8")
    for path in paths:
        assert {"path": str(path), "reason": reason} in manifest["skipped_files"]
        label = json.dumps(str(path))
        assert f"- {label}: {reason}" in index
    assert [entry["path"] for entry in manifest["processed_files"]] == ["app.py"]
    assert all(target_content not in contents for contents in snapshot(output).values())


@pytest.mark.parametrize("ancestor", [False, True])
def test_source_cannot_be_output(tmp_path, ancestor):
    repo, _ = source(tmp_path)
    sentinel = repo / "python" / "chunk_7.txt"
    sentinel.parent.mkdir()
    sentinel.write_text("source content")
    with pytest.raises(ValueError, match="source repository"):
        RepoContentProcessor(repo, repo.parent if ancestor else repo)
    assert sentinel.read_text() == "source content"


@pytest.mark.parametrize("kind", ["output", "graph", "ancestor"])
def test_symlinked_output_rejected_before_creation(tmp_path, kind):
    repo, output = source(tmp_path)
    link = tmp_path / "link"
    link.symlink_to(repo, target_is_directory=True)
    with pytest.raises(ValueError, match="Symlink"):
        RepoContentProcessor(repo, link / "new" if kind == "ancestor" else
                             link if kind == "output" else output,
                             enable_graph=kind == "graph",
                             graph_config={"output_dir": str(link)})
    assert not output.exists()
    assert not (repo / "new").exists()


@pytest.mark.parametrize("git_repo", [False, True])
def test_selection_honors_nested_ignores_and_symlink_boundary(tmp_path, git_repo):
    repo, output = source(tmp_path)
    if git_repo:
        subprocess.run(["git", "init", "-q", str(repo)], check=True)
    private = repo / "private"
    private.mkdir()
    (repo / ".gitignore").write_text("*.txt\nblocked/\n")
    (private / ".gitignore").write_text("secret.py\n!keep.txt\n")
    (private / "secret.py").write_text("private data")
    (private / "keep.txt").write_text("included by nested negation")
    (private / "drop.txt").write_text("excluded by root")
    (repo / "blocked").mkdir()
    (repo / "blocked" / "hidden.py").write_text("hidden")
    external = tmp_path / "external.py"
    external.write_text("external secret")
    (repo / "link.py").symlink_to(external)
    (repo / "linked-dir").symlink_to(tmp_path, target_is_directory=True)
    graph_output = repo / "generated-graphs"
    graph_output.mkdir()
    (graph_output / "old.json").write_text("generated output")
    processor = RepoContentProcessor(repo, output, enable_graph=True,
                                     graph_config={"output_dir": str(graph_output)})
    processor.process_repo()
    paths = {item["path"] for item in processor.metadata["processed_files"]}
    assert "app.py" in paths
    assert "private/keep.txt" in paths
    assert not paths.intersection({"link.py", "private/secret.py", "private/drop.txt",
                                   "blocked/hidden.py", "generated-graphs/old.json"})
    assert not any(path.startswith("linked-dir/") for path in paths)
    assert all(b"external secret" not in contents for contents in snapshot(output).values())


@pytest.mark.parametrize("git_repo", [False, True])
def test_source_symlink_omissions(tmp_path, git_repo):
    repo, output = source(tmp_path)
    target = tmp_path / "external"
    target.mkdir()
    (target / "tracked.py").write_bytes(b"external source must stay outside the export")
    (repo / "linked.py").symlink_to(target / "tracked.py")
    (repo / "dangling.py").symlink_to(target / "missing.py")
    directory = repo / "linked-dir"
    expected = ["linked.py", "dangling.py", directory.name]
    if git_repo:
        subprocess.run(["git", "init", "-q", str(repo)], check=True)
        directory.mkdir()
        tracked = directory / "tracked.py"
        tracked.write_text("original tracked source", encoding="utf-8")
        subprocess.run(["git", "-C", str(repo), "add", "-f",
                        "linked.py", "dangling.py", "linked-dir/tracked.py"], check=True)
        tracked.unlink()
        directory.rmdir()
        expected.append(tracked.relative_to(repo))
    directory.symlink_to(target, target_is_directory=True)

    RepoContentProcessor(repo, output).process_repo()
    assert_link_omissions(
        output, expected,
        "Symlink excluded", b"external source must stay outside the export",
    )


def test_plain_directory_does_not_need_git(tmp_path, monkeypatch):
    repo, output = source(tmp_path)
    subprocess.run(["git", "init", "-q", str(tmp_path)], check=True)
    monkeypatch.setenv("GIT_CEILING_DIRECTORIES", str(tmp_path.resolve()))

    def unexpected_git(*args, **kwargs):
        pytest.fail("Plain directories should be walked without calling Git")

    monkeypatch.setattr(subprocess, "run", unexpected_git)
    processor = RepoContentProcessor(repo, output)
    processor.process_repo()
    assert [item["path"] for item in processor.metadata["processed_files"]] == ["app.py"]


@pytest.mark.parametrize("linked", [False, True])
def test_git_discovery_from_source_subdirectory(tmp_path, linked):
    repo, output = source(tmp_path)
    subprocess.run(["git", "init", "-q", str(repo)], check=True)
    nested = repo / "nested"
    nested.mkdir()
    (nested / "tracked.py").write_text("TRACKED = True\n")
    (nested / "tracked-ignored.py").write_text("PRIVATE = True\n")
    (repo / ".gitignore").write_text("/nested/ignored.py\n/nested/tracked-ignored.py\n")
    subprocess.run(["git", "-C", str(repo), "add", "."], check=True)
    subprocess.run(["git", "-C", str(repo), "add", "-f", "nested/tracked-ignored.py"], check=True)
    if linked:
        subprocess.run(["git", "-C", str(repo), "-c", "user.name=Test", "-c", "user.email=test@example.com",
                        "commit", "-q", "--no-gpg-sign", "-m", "Test worktree"], check=True)
        worktree = tmp_path / "linked"
        subprocess.run(["git", "-C", str(repo), "worktree", "add", "-q", "--detach", str(worktree)], check=True)
        assert (worktree / ".git").is_file()
        nested = worktree / "nested"

    (nested / "ignored.py").write_text("IGNORED = True\n")
    (nested / "new.py").write_text("NEW = True\n")
    processor = RepoContentProcessor(nested, output)
    processor.process_repo()
    assert [item["path"] for item in processor.metadata["processed_files"]] == ["new.py", "tracked.py"]
    omissions = {item["path"] for item in processor.metadata["skipped_files"]}
    assert {"ignored.py", "tracked-ignored.py"} <= omissions


def test_subdirectory_cannot_reinclude_files_from_ignored_parent(tmp_path):
    repo, output = source(tmp_path)
    subprocess.run(["git", "init", "-q", str(repo)], check=True)
    nested = repo / "nested"
    nested.mkdir()
    (repo / ".gitignore").write_text("/nested/\n")
    (nested / ".gitignore").write_text("!app.py\n")
    (nested / "app.py").write_text("PRIVATE = True\n")
    subprocess.run(["git", "-C", str(repo), "add", "-f", "nested/app.py"], check=True)

    processor = RepoContentProcessor(nested, output)
    processor.process_repo()
    assert processor.metadata["processed_files"] == []
    assert any(item["path"] == "app.py" for item in processor.metadata["skipped_files"])


@pytest.mark.parametrize("contained", [False, True])
def test_git_discovery_with_explicit_worktree(tmp_path, monkeypatch, contained):
    repo, output = source(tmp_path)
    RepoContentProcessor(repo, output).process_repo()
    before = snapshot(output)
    metadata = tmp_path / "metadata"
    subprocess.run(["git", "init", "-q", "--bare", str(metadata)], check=True)
    monkeypatch.setenv("GIT_DIR", str(metadata))
    monkeypatch.setenv("GIT_WORK_TREE", str(repo))
    monkeypatch.setenv("GIT_CEILING_DIRECTORIES", str(tmp_path.resolve()))
    (metadata / "info/exclude").write_text("excluded.py\n")
    nested = (repo if contained else tmp_path) / "nested"
    nested.mkdir()
    (nested / "included.py").write_text("INCLUDED = True\n")
    (nested / "excluded.py").write_text("EXCLUDED = True\n")
    processor = RepoContentProcessor(nested, output)
    if contained:
        processor.process_repo()
        assert [item["path"] for item in processor.metadata["processed_files"]] == ["included.py"]
    else:
        with pytest.raises(RuntimeError, match="outside Git worktree"):
            processor.process_repo()
        assert snapshot(output) == before


@pytest.mark.parametrize("marker", ["invalid gitfile", "empty ancestor", "mismatched worktree"])
def test_damaged_git_worktree_preserves_bundle(tmp_path, marker):
    repo, output = source(tmp_path)
    RepoContentProcessor(repo, output).process_repo()
    before = snapshot(output)
    (repo / "app.py").write_text("CHANGED = True\n")
    if marker == "mismatched worktree":
        subprocess.run(["git", "init", "-q", str(tmp_path)], check=True)
        (repo / ".git").mkdir()
        diagnostic = f"Git reported worktree {tmp_path.resolve()} but expected {repo.resolve()}"
    elif marker == "empty ancestor":
        (tmp_path / ".git").mkdir()
        diagnostic = "rev-parse --show-toplevel failed"
    else:
        (repo / ".git").write_text("gitdir: missing-git-dir\n")
        result = subprocess.run(["git", "-C", str(repo), "rev-parse", "--show-toplevel"], capture_output=True)
        assert result.returncode != 0 and result.stderr
        diagnostic = os.fsdecode(result.stderr).strip()
    with pytest.raises(RuntimeError) as raised:
        RepoContentProcessor(repo, output).process_repo()
    assert diagnostic in str(raised.value)
    assert snapshot(output) == before


@pytest.mark.parametrize("failure", ["missing", "--ignored", "--cached"])
def test_git_command_failure_preserves_bundle(tmp_path, monkeypatch, failure):
    repo, output = source(tmp_path)
    subprocess.run(["git", "init", "-q", str(repo)], check=True)
    (repo / ".gitignore").write_text("ignored.py\n")
    (repo / "ignored.py").write_text("IGNORED = True\n")
    (repo / ".git/info/exclude").write_text("git-only.py\n")
    (repo / "git-only.py").write_text("WALKED = True\n")
    args = ["process-repo", "--repo-path", str(repo), "--output-dir", str(output)]
    runner = CliRunner()
    initial = runner.invoke(app, args)
    assert initial.exit_code == 0, initial.output
    before = snapshot(output)
    (repo / "app.py").write_text("CHANGED = True\n")
    run = subprocess.run

    def failing_git(args, **kwargs):
        if failure == "missing":
            raise FileNotFoundError("git executable is missing")
        if "ls-files" in args and failure in args:
            return subprocess.CompletedProcess(args, 128, stderr=b"fatal: injected index read failure\n")
        return run(args, **kwargs)

    monkeypatch.setattr(subprocess, "run", failing_git)
    expected = "git executable is missing" if failure == "missing" else "fatal: injected index read failure"
    failed = runner.invoke(app, args)
    assert failed.exit_code == 1
    assert expected in failed.output
    assert snapshot(output) == before


def test_deleted_tracked_file_is_an_omission(tmp_path):
    repo, output = source(tmp_path)
    subprocess.run(["git", "init", "-q", str(repo)], check=True)
    subprocess.run(["git", "-C", str(repo), "add", "app.py"], check=True)
    RepoContentProcessor(repo, output).process_repo()
    (repo / "app.py").unlink()
    RepoContentProcessor(repo, output).process_repo()
    manifest = json.loads((output / "metadata.json").read_text(encoding="utf-8"))
    assert manifest["processed_files"] == []
    assert {"path": "app.py", "reason": "Source path missing from working tree"} in manifest["skipped_files"]
    assert "app.py" in (output / "index.md").read_text(encoding="utf-8")
    assert not (output / "python/chunk_0.md").exists()


@pytest.mark.skipif(not hasattr(os, "mkfifo"), reason="Requires POSIX named pipes")
@pytest.mark.parametrize("git_repo", [False, True])
def test_named_pipe_is_an_omission(tmp_path, git_repo):
    repo, output = source(tmp_path)
    pipe = repo / ".dockerignore"
    if git_repo:
        subprocess.run(["git", "init", "-q", str(repo)], check=True)
        pipe.touch()
        subprocess.run(["git", "-C", str(repo), "add", pipe.name], check=True)
        pipe.unlink()
    os.mkfifo(pipe)
    RepoContentProcessor(repo, output).process_repo()
    manifest = json.loads((output / "metadata.json").read_text(encoding="utf-8"))
    assert [item["path"] for item in manifest["processed_files"]] == ["app.py"]
    assert {"path": pipe.name, "reason": "Special file (not regular source)"} in manifest["skipped_files"]


@pytest.mark.parametrize("offset", [0, 2047, 4096])
def test_invalid_utf8_is_a_failure_until_explicitly_skipped(tmp_path, offset):
    repo, output = source(tmp_path)
    RepoContentProcessor(repo, output).process_repo()
    before = snapshot(output)
    content = b"a" * offset + b"\xff"
    (repo / "legacy.txt").write_bytes(content)
    with pytest.raises(UnicodeDecodeError) as decode_error:
        content.decode("utf-8")

    processor = RepoContentProcessor(repo, output)
    with pytest.raises(RuntimeError, match="Source processing failed"):
        processor.process_repo()
    assert processor.metadata["failed_files"] == [
        {"path": "legacy.txt", "reason": str(decode_error.value)}]
    assert snapshot(output) == before

    processor = RepoContentProcessor(repo, output, skip_patterns=["legacy.txt"])
    processor.process_repo()
    assert processor.metadata["failed_files"] == []
    assert any(item["path"] == "legacy.txt" for item in processor.metadata["skipped_files"])


@pytest.mark.parametrize("ignore", [".gitignore", ".dockerignore"])
def test_legacy_ignore_file_can_be_excluded_from_export(tmp_path, ignore):
    repo, output = source(tmp_path)
    (repo / ignore).write_bytes(b"# legacy \xff\nignored.py\n")
    (repo / "ignored.py").write_text("IGNORED = True\n", encoding="utf-8")

    processor = RepoContentProcessor(repo, output)
    with pytest.raises(RuntimeError, match="Source processing failed"):
        processor.process_repo()
    assert [item["path"] for item in processor.metadata["failed_files"]] == [ignore]

    processor = RepoContentProcessor(repo, output, skip_patterns=[ignore])
    processor.process_repo()
    assert [item["path"] for item in processor.metadata["processed_files"]] == ["app.py"]


def test_opt_in_secret_scan_checks_reused_source_before_publishing(tmp_path, caplog):
    repo, output = source(tmp_path)
    sentinel = "-----BEGIN PRIVATE KEY-----"
    (repo / "example.txt").write_bytes(f"example fixture\r{sentinel}\r".encode("utf-8"))
    runner = CliRunner()
    args = ["process-repo", "--repo-path", str(repo), "--output-dir", str(output)]
    initial = runner.invoke(app, args)
    assert initial.exit_code == 0, initial.output
    before = snapshot(output)

    blocked = runner.invoke(app, [*args, "--scan-secrets"])
    assert blocked.exit_code == 1
    assert "detect-secrets flagged 'example.txt' at line 2" in blocked.output
    assert sentinel not in blocked.output and sentinel not in caplog.text
    assert snapshot(output) == before

    clean = runner.invoke(app, [*args, "--scan-secrets", "--skip-patterns", "example.txt"])
    assert clean.exit_code == 0, clean.output
    assert not (output / "other/chunk_0.md").exists()


@pytest.mark.parametrize("cpus, expected", [(64, 61), (2, 2)])
def test_windows_worker_count_honors_executor_limit(tmp_path, monkeypatch, cpus, expected):
    repo, output = source(tmp_path)
    monkeypatch.setattr("pyragify.processor.platform", "win32")
    monkeypatch.setattr("pyragify.processor.cpu_count", lambda: cpus)

    def pool(*, max_workers):
        assert max_workers == expected
        return ThreadPoolExecutor(max_workers=max_workers)

    monkeypatch.setattr("pyragify.processor.ProcessPoolExecutor", pool)
    RepoContentProcessor(repo, output).process_repo()
    assert (output / "python/chunk_0.md").is_file()


def test_graph_deserialization_does_not_mutate_input():
    data = KnowledgeGraph().to_dict()
    before = copy.deepcopy(data)
    KnowledgeGraph.from_dict(data)
    assert data == before
    json.dumps(data)


def test_graph_second_run_does_not_process_unchanged_files(tmp_path, monkeypatch):
    repo, output = source(tmp_path)
    (repo / "empty.py").write_text("")
    (repo / "imports.py").write_text("import os\n")
    RepoContentProcessor(repo, output, enable_graph=True).process_repo()
    json.loads((output / ".pyragify-cache.json").read_text())

    def fail(*args):
        pytest.fail("Unchanged file was sent to a worker")

    monkeypatch.setattr("pyragify.processor._process_file_worker", fail)
    RepoContentProcessor(repo, output, enable_graph=True).process_repo()
    assert "file::app.py" in json.loads((output / "graphs/repository_graph.json").read_text())["nodes"]


@pytest.mark.parametrize("payload", ["{", "[]", "{}", '{"nodes": [], "edges": {}}'])
def test_malformed_graph_query_fails(tmp_path, payload):
    graph = tmp_path / "graph.json"
    graph.write_text(payload)
    result = CliRunner().invoke(app, ["query-graph", "--graph-path", str(graph), "--command", "stats"])
    assert result.exit_code == 1
    assert "Error:" in result.output


def test_json_serialization_failure_preserves_old_file(tmp_path):
    path = tmp_path / "data.json"
    path.write_text('{"valid": true}')
    with pytest.raises(TypeError):
        save_json({"bad": set()}, path, "test")
    assert path.read_text() == '{"valid": true}'
    assert list(tmp_path.iterdir()) == [path]


@pytest.mark.parametrize("failure", ["serialize", "publish", "source", "chunk"])
def test_failed_export_preserves_previous_artifacts(tmp_path, monkeypatch, failure):
    repo, output = source(tmp_path)
    RepoContentProcessor(repo, output, enable_graph=True).process_repo()
    before = snapshot(output)
    (repo / "app.py").write_text("def changed():\n    return 'replacement'\n")
    if failure == "serialize":
        original = json.dump

        def dump(data, stream, **kwargs):
            if isinstance(data, dict) and "processed_files" in data:
                raise TypeError("injected serialization error")
            return original(data, stream, **kwargs)

        monkeypatch.setattr("pyragify.processor.json.dump", dump)
    elif failure == "publish":
        original = os.replace

        def replace(src, dst):
            if str(dst) == str(output / "python/chunk_0.md") and "stage" not in str(src):
                raise OSError("injected publication error")
            return original(src, dst)

        monkeypatch.setattr("pyragify.processor.os.replace", replace)
    elif failure == "source":
        monkeypatch.setattr("pyragify.processor._process_file_worker", lambda task: None)
    else:
        monkeypatch.setattr(RepoContentProcessor, "save_content",
                            lambda *args: (_ for _ in ()).throw(OSError("chunk error")))
    with pytest.raises((OSError, TypeError, RuntimeError)):
        RepoContentProcessor(repo, output, enable_graph=True).process_repo()
    assert snapshot(output) == before


def test_cleanup_deletes_only_owned_chunks(tmp_path):
    repo, output = source(tmp_path)
    (output / "python").mkdir(parents=True)
    unknown = output / "python/chunk_7.txt"
    unknown.write_text("unowned file")
    RepoContentProcessor(repo, output).process_repo()
    (repo / "app.py").unlink()
    RepoContentProcessor(repo, output).process_repo()
    assert not (output / "python/chunk_0.md").exists()
    assert unknown.read_text() == "unowned file"


def test_required_artifact_directory_causes_cli_failure(tmp_path):
    repo, output = source(tmp_path)
    (output / "metadata.json").mkdir(parents=True)
    result = CliRunner().invoke(app, ["process-repo", "--repo-path", str(repo), "--output-dir", str(output)])
    assert result.exit_code == 1
    assert not (output / "python/chunk_0.md").exists()


@pytest.mark.parametrize("legacy", [False, True])
def test_symlinked_chunk_cannot_change_external_file(tmp_path, legacy):
    repo, output = source(tmp_path)
    (output / "python").mkdir(parents=True)
    external = tmp_path / "external.txt"
    external.write_text("precious")
    name = "chunk_0.txt" if legacy else "chunk_0.md"
    chunk = output / "python" / name
    chunk.symlink_to(external)
    if legacy:
        (output / ".pyragify-artifacts.json").write_text(json.dumps({"chunks": [f"python\\{name}"]}))
    before = snapshot(output)
    with pytest.raises(ValueError, match="Symlink"):
        RepoContentProcessor(repo, output).process_repo()
    assert snapshot(output) == before
    assert chunk.is_symlink()
    assert external.read_text() == "precious"


@pytest.mark.skipif(os.name != "nt", reason="Directory junctions require Windows")
@pytest.mark.parametrize("git_repo", [False, True])
def test_source_junction_omissions(tmp_path, git_repo):
    repo, output = source(tmp_path)
    target = tmp_path / "external"
    target.mkdir()
    (target / "tracked.py").write_bytes(b"junction source must stay outside the export")
    junction = repo / "linked-dir"
    if git_repo:
        subprocess.run(["git", "init", "-q", str(repo)], check=True)
        junction.mkdir()
        tracked = junction / "tracked.py"
        tracked.write_text("original tracked source", encoding="utf-8")
        subprocess.run(["git", "-C", str(repo), "add", "-f", "linked-dir/tracked.py"], check=True)
        tracked.unlink()
        junction.rmdir()
    subprocess.run(["cmd.exe", "/d", "/c", "mklink", "/j", str(junction), str(target)], check=True)
    assert junction.is_junction()

    RepoContentProcessor(repo, output).process_repo()
    assert_link_omissions(
        output, [tracked.relative_to(repo) if git_repo else "linked-dir"],
        "Junction excluded", b"junction source must stay outside the export",
    )


@pytest.mark.skipif(os.name != "nt", reason="Directory junctions require Windows")
def test_junction_cannot_redirect_legacy_artifact_cleanup(tmp_path):
    repo, output = source(tmp_path)
    (repo / "app.py").unlink()
    output.mkdir()
    external = tmp_path / "external"
    external.mkdir()
    stale = external / "chunk_0.txt"
    stale.write_bytes(b"untouched")
    ownership = output / ".pyragify-artifacts.json"
    original = json.dumps({"chunks": ["python\\chunk_0.txt"]}).encode()
    ownership.write_bytes(original)
    junction = output / "python"
    subprocess.run(["cmd.exe", "/d", "/c", "mklink", "/j", str(junction), str(external)], check=True)
    assert junction.is_junction()

    with pytest.raises(ValueError, match="junctions are unsafe"):
        RepoContentProcessor(repo, output).process_repo()
    assert stale.read_bytes() == b"untouched"
    assert ownership.read_bytes() == original


@pytest.mark.parametrize("cache_kind", ["json", "graph"])
def test_invalid_optional_cache_reprocesses_source(tmp_path, cache_kind):
    repo, output = source(tmp_path)
    RepoContentProcessor(repo, output, enable_graph=True).process_repo()
    cache = output / ".pyragify-cache.json"
    if cache_kind == "json":
        cache.write_text("{")
    else:
        data = json.loads(cache.read_text())
        data["files"]["app.py"]["graph"] = {}
        cache.write_text(json.dumps(data))
    processor = RepoContentProcessor(repo, output, enable_graph=True)
    processor.process_repo()
    assert processor.metadata["reused_files"] == []
    assert "file::app.py" in json.loads((output / "graphs/repository_graph.json").read_text())["nodes"]


def test_graph_can_share_text_output_directory(tmp_path):
    repo, output = source(tmp_path)
    RepoContentProcessor(repo, output, enable_graph=True,
                         graph_config={"output_dir": "."}).process_repo()
    assert "file::app.py" in json.loads((output / "repository_graph.json").read_text())["nodes"]


@pytest.mark.parametrize("settings", [{"format": "graphml"}, {"compression": True},
                                     {"relationships": ["imports"]}])
def test_inactive_graph_settings_are_rejected(tmp_path, settings):
    repo, output = source(tmp_path)
    with pytest.raises(ValueError, match="unsupported settings"):
        RepoContentProcessor(repo, output, enable_graph=True, graph_config=settings)
    assert not output.exists()


def test_first_export_refuses_to_overwrite_unowned_files(tmp_path):
    repo, _ = source(tmp_path)
    docs = repo / "docs"
    docs.mkdir()
    (docs / "index.md").write_text("# Hand-written docs\n")
    (docs / "metadata.json").write_text('{"mine": true}\n')
    (docs / "notes.txt").write_text("unrelated")
    before = snapshot(docs)

    result = CliRunner().invoke(app, ["process-repo", "--repo-path", str(repo), "--output-dir", str(docs)])

    assert result.exit_code == 1
    assert "Refusing to overwrite files Pyragify did not create" in result.output
    assert "index.md" in result.output and "metadata.json" in result.output
    assert snapshot(docs) == before


def test_first_export_may_share_a_directory_without_collisions(tmp_path):
    repo, output = source(tmp_path)
    output.mkdir()
    (output / "notes.txt").write_text("unrelated")
    RepoContentProcessor(repo, output).process_repo()
    RepoContentProcessor(repo, output).process_repo()
    assert (output / "notes.txt").read_text() == "unrelated"
    assert (output / "index.md").is_file()


@pytest.mark.skipif(os.name == "nt", reason="POSIX permission bits")
@pytest.mark.parametrize("umask", [0o022, 0o077])
def test_published_files_follow_umask(tmp_path, umask):
    repo, output = source(tmp_path)
    previous = os.umask(umask)
    try:
        RepoContentProcessor(repo, output).process_repo()
        RepoContentProcessor(repo, output).process_repo()
    finally:
        os.umask(previous)
    files = [path for path in output.rglob("*") if path.is_file()]
    assert {path.name for path in files} >= {"index.md", "metadata.json", "hashes.json", "chunk_0.md"}
    assert {path.stat().st_mode & 0o777 for path in files} == {0o666 & ~umask}


def test_importing_processor_leaves_logging_unconfigured():
    code = ("import logging, pyragify.processor; "
            "assert not logging.getLogger().handlers, logging.getLogger().handlers")
    subprocess.run([sys.executable, "-c", code], check=True)
