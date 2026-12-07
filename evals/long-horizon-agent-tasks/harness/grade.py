#!/usr/bin/env python3
"""Grade one finished run with its task's grader, on a fresh copy of the final workspace.

    python3 harness/grade.py --run-dir runs/<run_id> [-- <extra grader arguments>]

The workspace is unpacked from `work.tar.gz` into a temporary directory, so grading never sees (or changes) the live
run directory, and a second grading of the same run starts from identical files. Writes `<run_dir>/score.json`.
"""
from __future__ import annotations

import argparse
import json
import re
import subprocess
import sys
import tempfile
from pathlib import Path

HERE = Path(__file__).resolve().parent
SUITE = HERE.parent
sys.path.insert(0, str(HERE))
import workspace  # noqa: E402


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--run-dir", required=True)
    ap.add_argument("extra", nargs=argparse.REMAINDER, help="after --: passed to the task's grader unchanged")
    a = ap.parse_args()
    run_dir = Path(a.run_dir).resolve()
    run = json.loads((run_dir / "run.json").read_text())
    task_dir = SUITE / "tasks" / run["task"]
    extra = [x for x in a.extra if x != "--"]
    # graders that score the visible set itself (T2) need the run's seed to rebuild the answer key
    helptext = subprocess.run([sys.executable, str(task_dir / "grader.py"), "--help"], capture_output=True,
                              text=True).stdout
    if re.search(r"--seed\b(?!s)", helptext) and "--seed" not in extra and "--key" not in extra:
        extra += ["--seed", str(run["seed"])]
    with tempfile.TemporaryDirectory(prefix="lhat-grade-") as tmp:
        work = Path(tmp) / "work"
        work.mkdir()
        left_out = workspace.unpack(run_dir / "work.tar.gz", work)  # no absolute paths, links out, devices
        cmd = [sys.executable, str(task_dir / "grader.py"), "--work", str(work), "--out", str(run_dir / "score.json"),
               *extra]
        r = subprocess.run(cmd, capture_output=True, text=True)
        (run_dir / "grade.log").write_text(r.stdout + "\n[stderr]\n" + r.stderr
                                           + ("\n[left out when unpacking]\n" + "\n".join(left_out) if left_out else ""))
        if r.returncode != 0:
            sys.exit(f"grader failed (rc={r.returncode}), see {run_dir / 'grade.log'}")
    s = json.loads((run_dir / "score.json").read_text())
    if left_out:
        s["workspace_left_out_when_unpacking"] = left_out
        (run_dir / "score.json").write_text(json.dumps(s, ensure_ascii=False, indent=1))
    print(json.dumps({"run_id": run["run_id"], "task": run["task"], "score": s.get("score"),
                      "complete": s.get("complete", True)}, ensure_ascii=False))


if __name__ == "__main__":
    main()
