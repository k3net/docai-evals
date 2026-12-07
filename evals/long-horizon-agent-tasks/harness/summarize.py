#!/usr/bin/env python3
"""Aggregate graded runs into the experiment table: per task and candidate, median and range over repeats.

    python3 harness/summarize.py --runs-dir runs [--judge judge/llm-scores.jsonl] [--json out.json]

Only runs that can be scored enter the table: run.json and score.json exist, the run did not end on an infrastructure
failure (server unreachable, sandbox lost, interrupted) and its score is complete (T2 needs the judge's report
parse), and it carries no excluded.json (written by hand when a run breaks a rule of the experiment, with the
reason). Everything else is listed below the table with the reason, so a missing repeat is visible. Runs are grouped
by task, model and profile. Judge scores are joined through packets-key.jsonl (packet → run) when given.
"""
from __future__ import annotations

import argparse
import json
import statistics
import sys
from collections import defaultdict
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
from agent import is_infra  # noqa: E402


def med_range(xs: list[float], fmt: str = "{:.0f}") -> str:
    xs = [x for x in xs if x is not None]
    if not xs:
        return "–"
    m = statistics.median(xs)
    return fmt.format(m) if len(xs) == 1 else f"{fmt.format(m)} [{fmt.format(min(xs))}–{fmt.format(max(xs))}]"


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--runs-dir", required=True)
    ap.add_argument("--judge", help="JSONL of LLM judge outputs (one object per packet and pass)")
    ap.add_argument("--packets-key", help="packets-key.jsonl (default: next to --judge)")
    ap.add_argument("--json")
    a = ap.parse_args()

    groups: dict[tuple[str, str], list[dict]] = defaultdict(list)
    left_out = []
    for d in sorted(p for p in Path(a.runs_dir).iterdir() if p.is_dir()):
        if not (d / "run.json").exists():
            left_out.append(f"{d.name}: no run.json (the run was killed)")
            continue
        run = json.loads((d / "run.json").read_text())
        sj = d / "score.json"
        if (d / "excluded.json").exists():  # set by a person, with the rule and the reason (e.g. an isolation audit)
            why = json.loads((d / "excluded.json").read_text()).get("reason", "excluded")
            left_out.append(f"{run['run_id']} ({run['task']}): excluded, {why}")
            continue
        if is_infra(run["status"]):
            left_out.append(f"{run['run_id']} ({run['task']}): infrastructure failure, {run['status']}")
            continue
        if not sj.exists():
            left_out.append(f"{run['run_id']} ({run['task']}): not graded")
            continue
        run["_score"] = json.loads(sj.read_text())
        if run["_score"].get("complete") is False:
            left_out.append(f"{run['run_id']} ({run['task']}): score incomplete (report parse missing)")
            continue
        groups[(run["task"], f"{run['candidate']['model']} / {run['candidate']['profile']}")].append(run)

    judge = defaultdict(list)
    if a.judge:
        key_path = Path(a.packets_key) if a.packets_key else Path(a.judge).parent / "packets-key.jsonl"
        p2r = {json.loads(l)["packet"]: json.loads(l)["run_id"] for l in key_path.read_text().splitlines() if l.strip()}
        for l in Path(a.judge).read_text().splitlines():
            if l.strip():
                j = json.loads(l)
                judge[p2r[j["packet"]]].append(j)

    rows, out = [], []
    for (task, model), runs in sorted(groups.items()):
        m = [r["metrics"] for r in runs]
        rec = {
            "task": task, "candidate": model, "n": len(runs),
            "score": [r["_score"].get("score") for r in runs],
            "wall_min": [x["wall_seconds"] / 60 for x in m], "model_min": [x["model_seconds"] / 60 for x in m],
            "output_tokens": [x["completion_tokens"] for x in m], "steps": [x["steps"] for x in m],
            "invalid_tool_calls": [x["invalid_tool_calls"] for x in m],
            "repeated_tool_calls": [x["repeated_tool_calls"] for x in m],
            "max_consecutive_identical": [x["max_consecutive_identical"] for x in m],
            "reasoning_share": [x["reasoning_chars"] / max(1, x["reasoning_chars"] + x["content_chars"]) for x in m
                                if "reasoning_chars" in x],
            "status": [r["status"] for r in runs],
        }
        jm = []
        for r in runs:
            for j in judge.get(r["run_id"], []):
                vals = [v["score"] for v in j["scores"].values() if isinstance(v.get("score"), (int, float))]
                if vals:
                    jm.append(statistics.mean(vals))
        rec["judge_mean"] = jm
        out.append(rec)
        rows.append(f"| {task} | {model} | {len(runs)} | {med_range(rec['score'], '{:.1f}')} | "
                    f"{med_range(rec['judge_mean'], '{:.1f}')} | {med_range(rec['wall_min'])} | "
                    f"{med_range(rec['model_min'])} | {med_range(rec['output_tokens'])} | {med_range(rec['steps'])} | "
                    f"{sum(rec['invalid_tool_calls'])} | {max(rec['max_consecutive_identical'])} | "
                    f"{', '.join(f'{s}×{rec['status'].count(s)}' for s in sorted(set(rec['status'])))} |")
    print("| Task | Candidate | n | Hidden-test score | Judge mean (0–5) | Wall min | Model min | Output tokens | Steps "
          "| Invalid calls (sum) | Longest run of identical calls | Ending |")
    print("|---|---|---:|---:|---:|---:|---:|---:|---:|---:|---:|---|")
    print("\n".join(rows))
    print("\nMedian [min–max] over repeats. With n = 3, a difference inside the ranges is not a finding.")
    if left_out:
        print("\nNot in the table:\n" + "\n".join(f"- {x}" for x in left_out))
    if a.json:
        Path(a.json).write_text(json.dumps(out, ensure_ascii=False, indent=1))


if __name__ == "__main__":
    main()
