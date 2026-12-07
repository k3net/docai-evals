#!/usr/bin/env python3
"""T2 only: the judge's report-parse step, between the agent run and complete grading.

    python3 harness/parse_request.py build --run-dir runs/<id>
        → runs/<id>/parse-request.md   (the filled prompt from tasks/t2-.../parse_prompt.md, for the LLM judge)
        → runs/<id>/parse-meta.json    (sha256 of the report bytes that went into the prompt)
    # the judge answers with one JSON object, saved as runs/<id>/parse-raw.json
    python3 harness/parse_request.py finalize --run-dir runs/<id> --judge-model <name>
        → runs/<id>/parsed.json        (validated against parse.schema.json, report_sha256 and judge_model added)
    python3 harness/grade.py --run-dir runs/<id> -- --parsed runs/<id>/parsed.json

If the report is missing or empty, `build` says so and writes no request: the grader scores both report parts 0
and the run is complete without a parse (parse_prompt.md, step "If report.md is missing").
"""
from __future__ import annotations

import argparse
import hashlib
import json
import subprocess
import sys
import tarfile
import tempfile
from pathlib import Path

SUITE = Path(__file__).resolve().parent.parent
TASK = SUITE / "tasks" / "t2-document-reconciliation"


def report_bytes(run_dir: Path) -> bytes | None:
    with tarfile.open(run_dir / "work.tar.gz") as tar:
        try:
            m = tar.getmember("output/report.md")
        except KeyError:
            return None
        if not m.isfile():  # a link or anything else in the report's place is no report
            return None
        f = tar.extractfile(m)
        return f.read() if f else None


def build(run_dir: Path) -> None:
    run = json.loads((run_dir / "run.json").read_text())
    assert run["task"] == TASK.name, f"not a T2 run: {run['task']}"
    rep = report_bytes(run_dir)
    if not rep or not rep.strip():
        print("report.md missing or empty: no parse needed, grade without --parsed")
        return
    with tempfile.TemporaryDirectory() as tmp:
        subprocess.run([sys.executable, str(TASK / "generator.py"), "--seed", str(run["seed"]), "--out", tmp],
                       check=True, capture_output=True)
        key = (Path(tmp) / "key" / "key.json").read_text(encoding="utf-8")
    docs = "\n".join(f"=== {p.name} ===\n{p.read_text(encoding='utf-8')}"
                     for p in sorted((run_dir / "input" / "docs").iterdir()))
    prompt = (TASK / "parse_prompt.md").read_text(encoding="utf-8").split("\n## Prompt\n", 1)[1]
    fill = {"{{BRIEF}}": (TASK / "brief.md").read_text(encoding="utf-8"), "{{KEY_JSON}}": key, "{{DOCUMENTS}}": docs,
            "{{REPORT}}": rep.decode("utf-8", errors="replace"),
            "{{PARSE_SCHEMA}}": (TASK / "parse.schema.json").read_text(encoding="utf-8")}
    for k, v in fill.items():
        assert k in prompt, f"placeholder {k} missing from parse_prompt.md"
        prompt = prompt.replace(k, v)
    (run_dir / "parse-request.md").write_text(prompt.strip() + "\n", encoding="utf-8")
    (run_dir / "parse-meta.json").write_text(json.dumps({"report_sha256": hashlib.sha256(rep).hexdigest()}))
    print(run_dir / "parse-request.md")


def finalize(run_dir: Path, judge_model: str) -> None:
    sys.path.insert(0, str(TASK))
    from grader import load_schema, validate  # noqa: E402  (the T2 grader's stdlib validator)
    raw = (run_dir / "parse-raw.json").read_text(encoding="utf-8").strip()
    if raw.startswith("```"):
        raw = raw.split("\n", 1)[1].rsplit("```", 1)[0]
    parsed = json.loads(raw)
    parsed["report_sha256"] = json.loads((run_dir / "parse-meta.json").read_text())["report_sha256"]
    parsed["judge_model"] = judge_model
    errs = validate(parsed, load_schema("parse.schema.json"))
    if errs:
        sys.exit("parse fails parse.schema.json (retry the judge once, then leave the run incomplete):\n"
                 + "\n".join(map(str, errs[:20])))
    (run_dir / "parsed.json").write_text(json.dumps(parsed, ensure_ascii=False, indent=1), encoding="utf-8")
    print(run_dir / "parsed.json")


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("step", choices=["build", "finalize"])
    ap.add_argument("--run-dir", required=True)
    ap.add_argument("--judge-model")
    a = ap.parse_args()
    run_dir = Path(a.run_dir).resolve()
    if a.step == "build":
        build(run_dir)
    else:
        if not a.judge_model:
            sys.exit("--judge-model is required for finalize")
        finalize(run_dir, a.judge_model)


if __name__ == "__main__":
    main()
