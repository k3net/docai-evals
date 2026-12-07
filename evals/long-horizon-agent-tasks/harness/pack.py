#!/usr/bin/env python3
"""Build the blind judge packet for one graded run: what the judges see, and nothing else.

    python3 harness/pack.py --run-dir runs/<run_id> --out-dir judge/packets

The packet is one Markdown file named after a fresh random packet id (not the run id): the brief, the task's rubric
lines, the final file tree and file contents (capped), the hidden-test summary, the result of running the agent's own
tests, and the agent's `finish` summary. It never contains the transcript, the model name or the run id. The mapping
packet id → run id is appended to `<out-dir>/packets-key.jsonl`, which judges must not be given.
"""
from __future__ import annotations

import argparse
import json
import os
import re
import secrets
import sys
import tempfile
from pathlib import Path

HERE = Path(__file__).resolve().parent
SUITE = HERE.parent
sys.path.insert(0, str(HERE))
import workspace  # noqa: E402
from sandbox import Sandbox  # noqa: E402

SKIP_DIRS = {"__pycache__", ".pytest_cache", ".mypy_cache", ".ruff_cache", ".git", "node_modules", ".venv", "venv"}
TEXT_EXT = {".py", ".md", ".txt", ".json", ".csv", ".toml", ".cfg", ".ini", ".yaml", ".yml", ".sh", ".xml", ".html",
            ".jsonl", ".sql", ""}
FILE_CAP, TOTAL_CAP = 20_000, 160_000


def task_rubric(task_dir: Path) -> str:
    """The task-specific rubric table from grading.md (the section whose heading starts with 'Task-specific')."""
    g = (task_dir / "grading.md").read_text()
    m = re.search(r"^## Task-specific rubric.*?(?=^## |\Z)", g, flags=re.S | re.M)
    return m.group(0).strip() if m else "(no task-specific rubric lines)"


def tree_and_files(work: Path) -> tuple[str, str]:
    paths = []
    for p in sorted(work.rglob("*")):
        rel = p.relative_to(work)
        if any(part in SKIP_DIRS for part in rel.parts) or rel.parts[0] == "input":
            continue
        paths.append(p)
    def entry(p: Path) -> str:
        if p.is_symlink():
            return f"{p.name} -> {os.readlink(p)}"
        return p.name + ("/" if p.is_dir() else f"  ({p.lstat().st_size} B)")

    tree = "\n".join(("  " * (len(p.relative_to(work).parts) - 1)) + entry(p) for p in paths) or "(empty workspace)"
    out, total = [], 0
    for p in paths:
        if p.is_dir() or p.is_symlink():
            continue
        rel = str(p.relative_to(work))
        if p.suffix.lower() not in TEXT_EXT:
            out.append(f"### {rel}\n\n(binary or non-text file, {p.stat().st_size} B, not shown)\n")
            continue
        try:
            text = p.read_text(encoding="utf-8")
        except UnicodeDecodeError:
            out.append(f"### {rel}\n\n(not UTF-8 text, not shown)\n")
            continue
        if total >= TOTAL_CAP:
            out.append(f"### {rel}\n\n(omitted: packet size cap reached)\n")
            continue
        cut = text[:FILE_CAP]
        note = f"\n[... {len(text) - FILE_CAP} more characters not shown]" if len(text) > FILE_CAP else ""
        total += len(cut)
        fence = "````" if "```" in cut else "```"
        out.append(f"### {rel}\n\n{fence}\n{cut}{note}\n{fence}\n")
    return tree, "\n".join(out)


def own_tests(work: Path, visible_input: Path) -> str:
    """Run the agent's own tests the way a reviewer would, in the sandbox, on a throwaway copy, with the visible input
    mounted where the agent had it."""
    with Sandbox(work, mounts={visible_input: "/work/input"}) as sb:
        r = sb.exec("python3 -m pytest -q -p no:cacheprovider 2>&1 | tail -25", timeout_s=600)
    if r.timed_out:
        return "`python3 -m pytest -q` did not finish within 600 s."
    return f"`python3 -m pytest -q` in /work (run by the harness, not by the agent):\n\n```\n{r.stdout.strip()}\n```"


def objective(score: dict) -> str:
    lines = [f"Objective score: **{score.get('score')} / 100**" +
             ("" if score.get("complete", True) else " (incomplete: parts still need the judge's parse)"), "",
             "| Test group | Weight | Passed |", "|---|---:|---:|"]
    for g in score.get("groups", []):
        lines.append(f"| {g['name']} | {g['weight']} | {g['passed']}/{g['total']} |")
    failed = [c for c in score.get("checks", []) if not c.get("ok")][:25]
    if failed:
        lines += ["", "First failed checks:", ""] + [f"- `{c.get('group')}` {c.get('id')}: {str(c.get('detail', ''))[:300]}"
                                                       for c in failed]
    return "\n".join(lines)


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--run-dir", required=True)
    ap.add_argument("--out-dir", required=True)
    a = ap.parse_args()
    run_dir = Path(a.run_dir).resolve()
    run = json.loads((run_dir / "run.json").read_text())
    score = json.loads((run_dir / "score.json").read_text())
    task_dir = Path(os.environ.get("LHAT_TASKS_DIR", SUITE / "tasks")) / run["task"]
    out_dir = Path(a.out_dir).resolve()
    out_dir.mkdir(parents=True, exist_ok=True)
    pid = "P" + secrets.token_hex(3).upper()
    with tempfile.TemporaryDirectory(prefix="lhat-pack-") as tmp:
        work = Path(tmp) / "work"
        work.mkdir()
        workspace.unpack(run_dir / "work.tar.gz", work)
        tree, files = tree_and_files(work)
        tests = own_tests(work, run_dir / "input")
    summary = run.get("finish_summary")
    ending = ("The agent called `finish` with this summary:\n\n> " + (summary or "").replace("\n", "\n> ")
              if run["status"] == "finished" else
              f"The agent did **not** call `finish`; the run ended because: `{run['status']}`. Judge the workspace as "
              "it was left.")
    packet = f"""# Judge packet {pid}

Task: `{run['task']}`

## The brief the agent received

{(task_dir / 'brief.md').read_text().strip()}

## Task-specific rubric lines

{task_rubric(task_dir)}

## Hidden tests (computed by code; the agent never saw them)

{objective(score)}

## The agent's own tests

{tests}

## How the run ended

{ending}

## Final workspace: file tree (input/ omitted)

```
{tree}
```

## Final workspace: files

{files}
"""
    (out_dir / f"{pid}.md").write_text(packet)
    with open(out_dir / "packets-key.jsonl", "a") as f:
        f.write(json.dumps({"packet": pid, "run_id": run["run_id"], "task": run["task"]}) + "\n")
    print(pid)


if __name__ == "__main__":
    main()
