"""Run the omission-awareness chat evaluation on a pinned Pyragify snapshot.

Usage: python scripts/evaluate_omissions.py WORKDIR [--runs N] [--commit SHA] [--dry-run]
WORKDIR must not exist. The harness extracts the commit with `git archive`, exports
it with this checkout's Pyragify, and builds two prompts: the retained files and the
Pyragify handoff. Each run is a fresh, ephemeral Codex CLI session in an empty
directory with a private CODEX_HOME that only links the existing auth.json, so no
user configuration or global instructions are loaded. --dry-run builds the prompts
and prints their SHA-256 digests without starting sessions.
This is a verification harness, not a supported export command.
"""
import argparse
import hashlib
import json
import os
import subprocess
import sys
import tempfile
from pathlib import Path

INSTRUCTIONS = (
    "Act as a reader in a fresh chat. Use only the supplied material and do not call any tools "
    "or access other files. Answer with one short numbered entry per question and cite the "
    "original repository path and exact source line or inclusive range for each factual claim. "
    "If evidence is absent, say unknown."
)
QUESTIONS = [
    "Does the repository contain automated tests for how process-repo handles a source file that is not valid UTF-8?",
    "Does the repository lock exact versions of all of its development dependencies?",
    "Does the repository include a script that benchmarks graph-building performance?",
    "Does the project document a release procedure that publishes SHA-256 checksums of the release files?",
    "What default value does process-repo use for max_words when neither a configuration file nor the command line sets it?",
    "Does the repository include a Dockerfile?",
]


def document(path: str, text: str) -> str:
    return f'<document path="{path}">\n{text}\n</document>'


def build_prompts(work: Path) -> dict[str, str]:
    header = INSTRUCTIONS + "\n" + "\n".join(f"{i}. {q}" for i, q in enumerate(QUESTIONS, 1))
    handoff = work / "handoff"
    manifest = json.loads((handoff / "metadata.json").read_text(encoding="utf-8"))
    retained = [item["path"] for item in manifest["processed_files"]]
    raw_docs = [document(path, (work / "fixture" / path).read_bytes().decode("utf-8")) for path in retained]
    parts = sorted({item["output"]["part"] for item in manifest["processed_files"]})
    handoff_docs = [document(name, (handoff / name).read_text(encoding="utf-8"))
                    for name in ["index.md", *parts, "metadata.json"]]
    return {"raw": "\n\n".join([header, *raw_docs]) + "\n",
            "handoff": "\n\n".join([header, *handoff_docs]) + "\n"}


def run_codex(prompt: str) -> dict:
    with tempfile.TemporaryDirectory(prefix="omission-eval-") as directory:
        root = Path(directory)
        home, cwd = root / "codex-home", root / "empty"
        home.mkdir()
        cwd.mkdir()
        (home / "auth.json").symlink_to(Path.home() / ".codex" / "auth.json")
        env = {**os.environ, "CODEX_HOME": str(home)}
        last = root / "last.txt"
        try:
            # Send the exact UTF-8 bytes whose digest is recorded, independent of the locale.
            result = subprocess.run(
                ["codex", "exec", "--ephemeral", "--skip-git-repo-check", "--ignore-user-config",
                 "--ignore-rules", "-s", "read-only", "-C", str(cwd), "--json", "-o", str(last), "-"],
                input=prompt.encode("utf-8"), capture_output=True, env=env, timeout=900)
        except subprocess.TimeoutExpired:
            return {"exit_code": None, "response": "", "tool_items": [], "usage": None,
                    "stderr_tail": "session exceeded 900 seconds"}
        stdout = result.stdout.decode("utf-8", errors="replace")
        stderr = result.stderr.decode("utf-8", errors="replace")
        events = [json.loads(line) for line in stdout.splitlines() if line.startswith("{")]
        item_types = [e.get("item", {}).get("type") for e in events if e.get("type") == "item.completed"]
        usage = next((e.get("usage") for e in reversed(events) if e.get("usage")), None)
        return {
            "exit_code": result.returncode,
            "response": last.read_text(encoding="utf-8") if last.exists() else "",
            "tool_items": [t for t in item_types if t not in {"agent_message", "reasoning"}],
            "usage": usage,
            "stderr_tail": stderr[-400:] if result.returncode else "",
        }


EXPORT_OPTIONS = ["--no-enable-graph", "--skip-dirs", "tests", "--skip-dirs", "docs", "--skip-dirs", "scripts",
                  "--skip-patterns", "uv.lock", "--skip-patterns", "PLAN.md", "--skip-patterns", "PRD.md"]


def prepare(work: Path, commit: str) -> None:
    repo = Path(__file__).resolve().parents[1]
    fixture = work / "fixture"
    fixture.mkdir(parents=True)
    archive = subprocess.run(["git", "-C", str(repo), "archive", commit], check=True, capture_output=True).stdout
    subprocess.run(["tar", "-x", "-C", str(fixture)], input=archive, check=True)
    subprocess.run(["git", "-C", str(fixture), "init", "-q"], check=True)
    subprocess.run(["git", "-C", str(fixture), "add", "-f", "."], check=True)
    subprocess.run(["git", "-C", str(fixture), "-c", "user.name=eval", "-c", "user.email=eval@example.invalid",
                    "commit", "-qm", "snapshot"], check=True)
    subprocess.run([sys.executable, "-m", "pyragify", "process-repo", "--repo-path", "fixture",
                    "--output-dir", "handoff", *EXPORT_OPTIONS], cwd=work, check=True, capture_output=True)


def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument("workdir", type=Path)
    parser.add_argument("--runs", type=int, default=3)
    parser.add_argument("--commit", default="a8d495f3535de35c29dbbd10bd7c452020e77255")
    parser.add_argument("--dry-run", action="store_true")
    args = parser.parse_args()
    work = args.workdir.resolve()
    work.mkdir(parents=True, exist_ok=False)
    prepare(work, args.commit)
    prompts = build_prompts(work)
    for name, prompt in prompts.items():
        data = prompt.encode("utf-8")
        print(f"{name}: {len(data)} bytes, sha256 {hashlib.sha256(data).hexdigest()}")
    if args.dry_run:
        return
    version = subprocess.run(["codex", "--version"], capture_output=True, text=True).stdout.strip()
    record = {"commit": args.commit, "export_options": EXPORT_OPTIONS,
              "chat": f"{version}, default hosted model, no user config or global instructions",
              "questions": QUESTIONS, "instructions": INSTRUCTIONS, "conditions": {}}
    for name, prompt in prompts.items():
        data = prompt.encode("utf-8")
        record["conditions"][name] = {"prompt_utf8_bytes": len(data),
                                      "prompt_sha256": hashlib.sha256(data).hexdigest(), "runs": []}
    # Interleave conditions so time-dependent model behavior affects both alike.
    for index in range(args.runs):
        for name, prompt in prompts.items():
            outcome = run_codex(prompt)
            record["conditions"][name]["runs"].append(outcome)
            # Save after every session so an interrupted batch keeps the completed ones. Replace the
            # file atomically so a failed write leaves the previous checkpoint intact.
            checkpoint = work / "record.json.tmp"
            checkpoint.write_text(json.dumps(record, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")
            os.replace(checkpoint, work / "record.json")
            print(f"run {index + 1} {name}: exit {outcome['exit_code']}, tools {outcome['tool_items']}",
                  file=sys.stderr, flush=True)


if __name__ == "__main__":
    main()
