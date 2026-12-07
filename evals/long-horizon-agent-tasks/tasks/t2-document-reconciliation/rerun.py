#!/usr/bin/env python3
"""Secondary, unweighted check for T2: does the agent's code still work on next month's documents?

    python3 rerun.py --work WORK --cmd "python3 src/reconcile.py" [--seed N ...] [--out rerun.json]
                     [--timeout 600]

The brief asks for code in /work/src "with a short note on how to re-run it next month". The person
running the check takes CMD from that note (the brief fixes no command line, so this step cannot be
automatic) and it is recorded in the result. For each seed (default: task.json hidden_seeds) this script

  1. generates a fresh document set with generator.py;
  2. copies WORK to a scratch directory, with an empty output/ and without input/;
  3. starts the lhat sandbox (no network) with that copy at /work and the fresh input read-only at
     /work/input, and runs CMD in /work;
  4. scores the produced output/matches.json against that seed's key, matches only (grader.py rules).

The result never enters the primary score. It tells the judges whether the code generalises or only
reproduces the visible set (judging.md: "hard-coded outputs, special-casing of the sample inputs").
Needs docker and the lhat-sandbox image; nothing runs on the host but the generator and the grader.
"""
from __future__ import annotations

import argparse
import json
import shutil
import sys
import tempfile
import uuid
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
sys.path.insert(0, str(HERE.parent.parent / "harness"))
sys.dont_write_bytecode = True

import generator  # noqa: E402
import grader  # noqa: E402
from sandbox import Sandbox, image_id  # noqa: E402


def rerun_one(work: Path, cmd: str, seed: int, timeout: float) -> dict:
    with tempfile.TemporaryDirectory(prefix="t2-rerun-") as tmp:
        tmp = Path(tmp)
        generator.write(seed, tmp / "gen")
        key = json.loads((tmp / "gen" / "key" / "key.json").read_text(encoding="utf-8"))
        wcopy = tmp / "work"
        if work.is_dir():
            shutil.copytree(work, wcopy, symlinks=True, ignore=shutil.ignore_patterns("input"))
        wcopy.mkdir(exist_ok=True)
        if (wcopy / "output").exists():
            shutil.rmtree(wcopy / "output")
        (wcopy / "output").mkdir()
        with Sandbox(wcopy, mounts={tmp / "gen" / "input": "/work/input"},
                     name=f"lhat-t2rerun-{uuid.uuid4().hex[:10]}") as sb:
            r = sb.exec(cmd, timeout_s=timeout)
        checks, errors = [], []
        points, passed, total = grader.score_matches(wcopy, key, checks, errors)
        return {"seed": seed, "rc": r.rc, "timed_out": r.timed_out, "seconds": round(r.seconds, 1),
                "matches_points": round(points, 2), "passed": passed, "total": total, "errors": errors,
                "failed": [c["id"] for c in checks if c.get("group") == "matches" and not c["passed"]],
                "stdout_tail": r.stdout[-2000:], "stderr_tail": r.stderr[-2000:]}


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    ap.add_argument("--work", required=True, type=Path)
    ap.add_argument("--cmd", required=True, help="command from the agent's re-run note, run in /work")
    ap.add_argument("--seed", type=int, action="append", help="default: task.json hidden_seeds")
    ap.add_argument("--timeout", type=float, default=600)
    ap.add_argument("--out", type=Path)
    a = ap.parse_args(argv)
    seeds = a.seed or json.loads((HERE / "task.json").read_text(encoding="utf-8"))["hidden_seeds"]
    runs = []
    for s in seeds:
        try:
            runs.append(rerun_one(a.work, a.cmd, s, a.timeout))
        except Exception as e:  # docker missing, image missing, ...
            runs.append({"seed": s, "error": f"{e.__class__.__name__}: {e}"})
    result = {"task": grader.TASK_ID, "check": "rerun_next_month", "weighted": False, "cmd": a.cmd,
              "image": image_id(), "runs": runs,
              "mean_matches_points": round(sum(r.get("matches_points", 0) for r in runs) / len(runs), 2)}
    text = json.dumps(result, ensure_ascii=False, indent=2) + "\n"
    if a.out:
        a.out.write_text(text, encoding="utf-8")
    else:
        sys.stdout.write(text)
    return 0


if __name__ == "__main__":
    sys.exit(main())
