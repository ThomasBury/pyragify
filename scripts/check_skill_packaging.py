"""Build and exercise bundled skills in temporary consumer projects declaring `>=3.12`.

Run with: uv run --locked python scripts/check_skill_packaging.py
Pass --artifacts DIR to check an existing wheel and sdist.
Requires network/cache access for builds, dependencies, and Library Skills 0.0.19.
"""

import argparse
import hashlib
import json
import os
from pathlib import Path
import re
import shlex
import subprocess
import tarfile
import tempfile
import tomllib
import zipfile


ROOT = Path(__file__).resolve().parents[1]
NAMES = ("pyragify-export", "pyragify-graph")
LIBRARY_SKILLS = ["uvx", "--python", "3.12", "--from", "library-skills==0.0.19", "library-skills"]
SELECT = [arg for name in NAMES for arg in ("--skill", name)]


def run(*args, cwd):
    """Run a CLI without inheriting the checkout's environment selection."""
    # Consumer discovery must not inherit the checkout's activated environment.
    env = {key: value for key, value in os.environ.items()
           if key not in {"VIRTUAL_ENV", "PYTHONPATH", "UV_PROJECT", "UV_WORKING_DIRECTORY",
                          "UV_PROJECT_ENVIRONMENT"}}
    result = subprocess.run(args, cwd=cwd, env=env, text=True, capture_output=True)
    if result.returncode:
        raise RuntimeError(f"{shlex.join(map(str, args))}\n{result.stdout}\n{result.stderr}")
    return result.stdout


def check_archive(path, expected):
    """Require complete, byte-identical skill files in each release archive."""
    if path.suffix == ".whl":
        with zipfile.ZipFile(path) as archive:
            actual = {name: archive.read(name) for name in archive.namelist()
                      if "/.agents/skills/" in name and not name.endswith("/")}
        prefix = "pyragify/"
    else:
        with tarfile.open(path) as archive:
            actual = {member.name: archive.extractfile(member).read()
                      for member in archive.getmembers()
                      if member.isfile() and "/.agents/skills/" in member.name}
        prefix = f"{path.name.removesuffix('.tar.gz')}/src/pyragify/"
    assert actual == {prefix + name: content for name, content in expected.items()}, path


def exercise_skills(consumer):
    """Execute installed instructions and verify source retention and graph queries."""
    repo = consumer / "my-project"
    repo.mkdir()
    (repo / "app.py").write_bytes(
        'from helper import helper\r\n\r\ndef run():\r\n    # café\r\n    return helper()\r\n'.encode()
    )
    (repo / "helper.py").write_text("def helper():\n    return 1\n", encoding="utf-8")
    results = {}
    for name in NAMES:
        skill = (consumer / ".agents/skills" / name / "SKILL.md").read_text(encoding="utf-8")
        match = re.search(r"```yaml\n(.*?)```", skill, re.DOTALL)
        assert match, f"{name}: SKILL.md has no yaml block"
        config = match.group(1)
        (consumer / f"{name}.yaml").write_text(config, encoding="utf-8")
        for block in re.findall(r"```bash\n(.*?)```", skill, re.DOTALL):
            for line in block.splitlines():
                command = shlex.split(line)
                assert command[:3] == ["uv", "run", "pyragify"]
                output = run(*command, cwd=consumer)
                if "query-graph" in command:
                    results[command[command.index("--command") + 1]] = json.loads(output)
        destination = consumer / ("pyragify-output" if name == "pyragify-export"
                                  else "pyragify-graph-output")
        manifest = json.loads((destination / "metadata.json").read_text())
        assert not manifest["failed_files"]
        assert {item["path"] for item in manifest["processed_files"]} == {"app.py", "helper.py"}
        index = (destination / "index.md").read_text()
        for item in manifest["processed_files"]:
            mapping = item["output"]
            part = (destination / mapping["part"]).read_bytes()
            source = part[mapping["start_byte"]:mapping["end_byte"]]
            assert source == (repo / item["path"]).read_bytes()
            assert hashlib.md5(source).hexdigest() == item["hash"]
            assert f'#{mapping["anchor"]})' in index
        if name == "pyragify-export":
            assert not (destination / "graphs").exists()
    assert set(results) == {"stats", "search", "hierarchy", "related", "dependencies"}
    assert any(node["id"] == "app.py::run" for node in results["search"]["results"])
    assert [node["name"] for node in results["hierarchy"]["callees"]] == ["helper"]
    assert results["hierarchy"]["callees"][0]["file"] == "helper.py"
    assert results["dependencies"]["dependencies"] == ["helper.py"]
    assert any(item["node"]["id"] == "helper.py::helper" for item in results["related"]["results"])


def check_consumer(consumer, package, version, expected, *, editable=False):
    """Check discovery, symlinks, repeat installs, Claude targets, and copies."""
    consumer.mkdir()
    # A workspace boundary keeps unrelated parent projects out of discovery.
    (consumer / "pyproject.toml").write_text(
        '[project]\nname = "skill-consumer"\nversion = "0.0.0"\nrequires-python = ">=3.12"\n'
        '\n[tool.uv.workspace]\nmembers = []\n',
        encoding="utf-8",
    )
    run("uv", "add", "--dev", *(["--editable"] if editable else []), str(package), cwd=consumer)
    run("uv", "run", "python", "-c",
        "from importlib.metadata import distributions; "
        "names = {dist.metadata['Name'].lower().replace('_', '-') for dist in distributions()}; "
        "assert not any(name.startswith('tree-sitter') or name == 'detect-secrets' for name in names)",
        cwd=consumer)
    base_repo = consumer / "base-repo"
    base_repo.mkdir()
    app_js = base_repo / "app.js"
    app_js.write_text("function run() {}\n", encoding="utf-8")
    export = ("uv", "run", "pyragify", "process-repo", "--repo-path", "base-repo")
    run(*export, cwd=consumer)
    assert (consumer / "output/javascript/chunk_0.md").is_file()
    before = {path: path.read_bytes() for path in (consumer / "output").rglob("*") if path.is_file()}

    app_js.write_bytes(b"bad UTF-8: \xff")
    try:
        run(*export, cwd=consumer)
    except RuntimeError as error:
        assert "app.js" in str(error) and "utf-8" in str(error)
    else:
        raise AssertionError("Invalid UTF-8 unexpectedly allowed publication")
    assert {path: path.read_bytes() for path in (consumer / "output").rglob("*") if path.is_file()} == before

    app_js.write_text("function changed() {}\n", encoding="utf-8")
    marker = base_repo / ".git"
    marker.write_text("gitdir: ../missing-git-dir\n", encoding="utf-8")
    try:
        run(*export, cwd=consumer)
    except RuntimeError as error:
        assert "git rev-parse --show-toplevel failed" in str(error)
    else:
        raise AssertionError("Broken Git discovery unexpectedly allowed publication")
    assert {path: path.read_bytes() for path in (consumer / "output").rglob("*") if path.is_file()} == before
    marker.unlink()

    (consumer / "existing.json").write_text('{"nodes": {}, "edges": []}', encoding="utf-8")
    stats = run("uv", "run", "pyragify", "query-graph", "--graph-path", "existing.json",
                "--command", "stats", cwd=consumer)
    assert json.loads(stats)["total_nodes"] == 0
    for option, extra in (("--enable-graph", "graph"), ("--scan-secrets", "scan")):
        try:
            run("uv", "run", "pyragify", "process-repo", "--repo-path", "base-repo",
                option, cwd=consumer)
        except RuntimeError as error:
            assert f"requires `pyragify[{extra}]`" in str(error)
        else:
            raise AssertionError(f"{option} unexpectedly succeeded in a base install")

    run("uv", "add", "--dev", "--extra", "graph", "--extra", "scan", *(["--editable"] if editable else []),
        str(package), cwd=consumer)
    run(*export, "--scan-secrets", cwd=consumer)
    scan = json.loads(run(*LIBRARY_SKILLS, "scan", "--json", cwd=consumer))
    assert Path(scan["target_environment"]).resolve() == (consumer / ".venv").resolve(), scan
    skills = {item["name"]: item for item in scan["skills"] if item["package"] == "pyragify"}
    assert set(skills) == set(NAMES), scan
    assert all(item["version"] == version for item in skills.values()), scan
    if not editable:
        for item in skills.values():
            assert Path(item["path"]).is_relative_to(consumer / ".venv"), item

    # Install twice to check repeated installation, then add Claude targets.
    for options in ([], [], ["--claude"]):
        run(*LIBRARY_SKILLS, "install", *SELECT, *options, "--yes", cwd=consumer)
        for target in (".agents", ".claude") if "--claude" in options else (".agents",):
            for name in NAMES:
                link = consumer / target / "skills" / name
                assert link.is_symlink() and not Path(os.readlink(link)).is_absolute(), link
                assert link.resolve() == Path(skills[name]["path"]).resolve(), link
                assert (link / "SKILL.md").read_bytes() == expected[f".agents/skills/{name}/SKILL.md"]

    # Exercise the installed instructions while they still use the package symlinks.
    exercise_skills(consumer)
    run(*LIBRARY_SKILLS, "remove", *NAMES, "--claude", "--yes", cwd=consumer)
    run(*LIBRARY_SKILLS, "install", *SELECT, "--copy", "--claude", "--yes", cwd=consumer)
    for target in (".agents", ".claude"):
        for name in NAMES:
            directory = consumer / target / "skills" / name
            assert directory.is_dir() and not directory.is_symlink(), directory
            assert (directory / "SKILL.md").read_bytes() == expected[f".agents/skills/{name}/SKILL.md"]
    print(f"Verified {consumer.name}: discovery, installs, and runnable skills", flush=True)


def main():
    """Check checkout discovery and test all supported local package sources."""
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--artifacts", type=Path, help="directory with the wheel and sdist to smoke-test")
    args = parser.parse_args()
    version = tomllib.loads((ROOT / "pyproject.toml").read_text())["project"]["version"]
    checkout = json.loads(run(*LIBRARY_SKILLS, "scan", "--all", "--json", cwd=ROOT))
    assert {item["name"]: item["version"] for item in checkout["skills"]
            if item["package"] == "pyragify"} == dict.fromkeys(NAMES, version), checkout
    expected = {f".agents/skills/{name}/SKILL.md":
                (ROOT / "src/pyragify/.agents/skills" / name / "SKILL.md").read_bytes()
                for name in NAMES}
    with tempfile.TemporaryDirectory(prefix="pyragify-skills-") as directory:
        temporary = Path(directory).resolve()
        artifacts = args.artifacts.resolve() if args.artifacts else temporary / "dist"
        if args.artifacts is None:
            run("uv", "build", "--out-dir", str(artifacts), cwd=ROOT)
        wheel = artifacts / f"pyragify-{version}-py3-none-any.whl"
        sdist = artifacts / f"pyragify-{version}.tar.gz"
        check_archive(wheel, expected)
        check_archive(sdist, expected)
        print("Verified wheel and source archive contents", flush=True)
        check_consumer(temporary / "wheel-consumer", wheel, version, expected)
        check_consumer(temporary / "editable-consumer", ROOT, version, expected, editable=True)

        source = temporary / "source"
        with tarfile.open(sdist) as archive:
            archive.extractall(source, filter="data")
        project, = source.iterdir()
        rebuilt = temporary / "rebuilt"
        run("uv", "build", "--wheel", "--out-dir", str(rebuilt), cwd=project)
        rebuilt_wheel, = rebuilt.glob("*.whl")
        check_archive(rebuilt_wheel, expected)
        check_consumer(temporary / "sdist-consumer", rebuilt_wheel, version, expected)
    print(f"All bundled skill packaging checks passed for pyragify {version}.")


if __name__ == "__main__":
    main()
