#!/usr/bin/env python3
"""The harness's tools for a model that is not behind an OpenAI-compatible endpoint, here a Claude Code subagent.

The agent loop is not ours in this mode: the subagent runs its own loop and calls the harness's tools through a
command, one tool call per invocation, with the tool's JSON arguments on stdin. Everything else is the harness's:
the same task preparation, the same sandbox container, the same five tools with the same arguments, limits, output
truncation and error messages, the same wall-time budget (hard, enforced by a watchdog), and the same run directory
(transcript.jsonl, run.json, work.tar.gz), so grade.py, pack.py and summarize.py work unchanged.

    python3 harness/claude_code_driver.py start --task tasks/t1-vat-summary-cli --runs-dir <dir> \
        --model claude-sonnet --wrapper <path of a one-line command for the subagent>
    <wrapper> bash <<'LHAT_JSON'
    {"command": "ls /work/input"}
    LHAT_JSON
    python3 harness/claude_code_driver.py close --run-dir <dir>/runs/<id>     # if the subagent stopped without finish

What differs from agent.py, and is recorded in run.json (`candidate.mode`):
- the system prompt is the subagent's own (Claude Code's) plus ours as the first part of its task message;
- model calls, tokens and reasoning are not visible: `steps` counts tool calls, token fields are null, and
  `model_seconds` is wall time minus tool time (model time plus the client's own overhead);
- the step budget is applied to tool calls with a factor of 1.5 (one model call of agent.py may carry several tool
  calls; the Qwen runs made 1.2-1.4 tool calls per step).
"""
from __future__ import annotations

import argparse
import contextlib
import fcntl
import hashlib
import json
import math
import os
import shutil
import subprocess
import sys
import time
from datetime import datetime, timezone
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
import workspace  # noqa: E402
from agent import (BASH_DEFAULT_TIMEOUT, FILE_TOOL, HARNESS_VERSION, TOOLS, is_infra, shlex_quote,  # noqa: E402
                   type_errors)
from sandbox import Sandbox, SandboxDied, image_id, truncate  # noqa: E402

TOOL_CALL_FACTOR = 1.5
BASH_MAX_HERE = 570  # the subagent's own Bash tool stops a command after 600 s


def now() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="milliseconds")


@contextlib.contextmanager
def locked(run_dir: Path):
    with open(run_dir / ".lock", "a") as f:
        fcntl.flock(f, fcntl.LOCK_EX)
        try:
            yield
        finally:
            fcntl.flock(f, fcntl.LOCK_UN)


def load(run_dir: Path) -> dict:
    return json.loads((run_dir / "state.json").read_text())


def save(run_dir: Path, st: dict) -> None:
    tmp = run_dir / "state.json.tmp"
    tmp.write_text(json.dumps(st, ensure_ascii=False, indent=1))
    tmp.replace(run_dir / "state.json")


def event(run_dir: Path, kind: str, step: int, **kw) -> None:
    with open(run_dir / "transcript.jsonl", "a", encoding="utf-8") as f:
        f.write(json.dumps({"t": now(), "step": step, "type": kind, **kw}, ensure_ascii=False) + "\n")


def sandbox_for(run_dir: Path, st: dict) -> Sandbox:
    sb = Sandbox(run_dir / "work", mounts={run_dir / "input": "/work/input"}, name=st["container"])
    sb.started = True
    return sb


# -- start ------------------------------------------------------------------------------------------------------------
def start(a: argparse.Namespace) -> None:
    task_dir = Path(a.task).resolve()
    task = json.loads((task_dir / "task.json").read_text())
    run_id = a.run_id or os.urandom(4).hex()
    run_dir = Path(a.runs_dir).resolve() / run_id
    if run_dir.exists():
        sys.exit(f"run dir exists: {run_dir}")
    (run_dir / "work").mkdir(parents=True)
    seed = task["visible_seed"]
    gen = run_dir / "_gen"
    subprocess.run([sys.executable, str(task_dir / "generator.py"), "--seed", str(seed), "--out", str(gen)],
                   check=True, capture_output=True, text=True)
    shutil.move(str(gen / "input"), str(run_dir / "input"))
    shutil.rmtree(gen)  # the key never sits next to a run
    budget = dict(task["budget"])
    if a.max_wall_s:
        budget["wall_s"] = a.max_wall_s  # tests only
    st = {"run_id": run_id, "task": task["id"], "seed": seed, "budget": budget,
          "max_tool_calls": math.ceil(budget["steps"] * TOOL_CALL_FACTOR), "container": f"lhat-run-{run_id}",
          "model": a.model, "started": now(), "t0": time.time(), "deadline": time.time() + budget["wall_s"],
          "final": None, "tool_calls": 0, "invalid_tool_calls": 0, "repeated_tool_calls": 0,
          "max_consecutive_identical": 0, "consecutive": 0, "last_call": None, "seen": [], "tool_counts": {},
          "tool_seconds": 0.0}
    Sandbox(run_dir / "work", mounts={run_dir / "input": "/work/input"}, name=st["container"]).start()
    save(run_dir, st)
    event(run_dir, "start", 0, mode="claude-code-subagent", brief=(task_dir / "brief.md").read_text())
    subprocess.Popen([sys.executable, str(Path(__file__).resolve()), "watchdog", "--run-dir", str(run_dir)],
                     start_new_session=True, stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL,
                     stderr=subprocess.DEVNULL)
    if a.wrapper:
        w = Path(a.wrapper)
        w.parent.mkdir(parents=True, exist_ok=True)
        w.write_text(f"#!/bin/sh\nexec {shlex_quote(sys.executable)} {shlex_quote(str(Path(__file__).resolve()))} "
                     f"call --run-dir {shlex_quote(str(run_dir))} --tool \"$1\"\n")
        w.chmod(0o755)
    print(json.dumps({"run_id": run_id, "run_dir": str(run_dir), "deadline": datetime.fromtimestamp(
        st["deadline"]).astimezone().isoformat(timespec="seconds"), "max_tool_calls": st["max_tool_calls"]}))


# -- one tool call ----------------------------------------------------------------------------------------------------
def call(a: argparse.Namespace) -> None:
    run_dir = Path(a.run_dir).resolve()
    raw = sys.stdin.read()
    with locked(run_dir):
        st = load(run_dir)
        if st["final"]:
            print(f"The task has ended ({st['final']}). No further tool calls are possible.")
            return
        if time.time() >= st["deadline"]:
            finalize(run_dir, "budget_wall", None, have_lock=True)
            print("The time limit of the task has been reached. The task has ended; no further tool calls are "
                  "possible.")
            return
        if st["tool_calls"] >= st["max_tool_calls"]:
            finalize(run_dir, "budget_steps", None, have_lock=True)
            print("The step limit of the task has been reached. The task has ended; no further tool calls are "
                  "possible.")
            return
        st["tool_calls"] += 1
        n = st["tool_calls"]
        name = a.tool
        try:
            args = json.loads(raw) if raw.strip() else {}
            if not isinstance(args, dict):
                raise ValueError("arguments are not a JSON object")
            spec = next((t["function"] for t in TOOLS if t["function"]["name"] == name), None)
            missing = [k for k in (spec or {}).get("parameters", {}).get("required", []) if k not in args]
            if spec is None or missing:
                raise ValueError(f"unknown tool {name!r}" if spec is None else f"missing arguments {missing}")
            wrong = type_errors(spec, args)
            if wrong:
                raise ValueError("; ".join(wrong))
            args = {k: v for k, v in args.items() if v is not None}
        except (ValueError, TypeError) as e:
            st["invalid_tool_calls"] += 1
            save(run_dir, st)
            result = f"ERROR: invalid tool call: {e}"
            event(run_dir, "tool", n, name=name, raw=raw[:4000], invalid=True, result=result)
            print(result)
            return
        key = hashlib.sha1((name + "\x00" + json.dumps(args, sort_keys=True, ensure_ascii=False)).encode()).hexdigest()
        if key in st["seen"]:
            st["repeated_tool_calls"] += 1
        else:
            st["seen"].append(key)
        st["consecutive"] = st["consecutive"] + 1 if key == st["last_call"] else 1
        st["last_call"] = key
        st["max_consecutive_identical"] = max(st["max_consecutive_identical"], st["consecutive"])
        st["tool_counts"][name] = st["tool_counts"].get(name, 0) + 1
        save(run_dir, st)
    if name == "finish":
        event(run_dir, "tool", n, name=name, args=args, result="ok")
        finalize(run_dir, "finished", str(args.get("summary", "")))
        print("ok. The task has ended.")
        return
    remaining = st["deadline"] - time.time()
    sb = sandbox_for(run_dir, st)
    t0 = time.monotonic()
    try:
        if name == "bash":
            to = max(1, min(int(args.get("timeout_s") or BASH_DEFAULT_TIMEOUT), BASH_MAX_HERE))
            cut = remaining < to
            r = sb.exec(str(args["command"]), timeout_s=max(1, int(min(to, remaining))))
            text = r.stdout + (("\n[stderr]\n" + r.stderr) if r.stderr else "")
            tail = (("\n[stopped: the time limit of the task was reached]" if cut else f"\n[timed out after {to} s]")
                    if r.timed_out else f"\n[exit code {r.rc}]")
            result = truncate(text) + tail
        else:
            r = sb.exec("python3 -I -c " + shlex_quote(FILE_TOOL), timeout_s=60, stdin=json.dumps({"op": name, **args}))
            result = truncate(r.stdout or r.stderr or "(no output)")
    except SandboxDied as e:
        event(run_dir, "end", n, reason="sandbox_died", detail=str(e))
        finalize(run_dir, "sandbox_died", None)
        print("ERROR: the sandbox is gone. The task has ended.")
        return
    dt = time.monotonic() - t0
    with locked(run_dir):
        st = load(run_dir)
        st["tool_seconds"] += dt
        save(run_dir, st)
    event(run_dir, "tool", n, name=name, args=args, result=result, seconds=round(dt, 3))
    print(result)


# -- end of a run -----------------------------------------------------------------------------------------------------
def finalize(run_dir: Path, status: str, summary: str | None, have_lock: bool = False,
             ended_at: float | None = None) -> None:
    ctx = contextlib.nullcontext() if have_lock else locked(run_dir)
    with ctx:
        st = load(run_dir)
        if st["final"]:
            return
        st["final"] = status
        save(run_dir, st)
        ended = ended_at or time.time()
        sandbox_for(run_dir, st).stop()
        notes: dict = {}
        try:
            left_out = workspace.pack(run_dir / "work", run_dir / "work.tar.gz")
            if left_out:
                notes["workspace_left_out"] = left_out
        except Exception as e:
            notes["workspace_error"] = repr(e)[:300]
        wall = ended - st["t0"]
        rec = {
            "run_id": st["run_id"], "harness_version": HARNESS_VERSION, "task": st["task"],
            "candidate": {"model": st["model"], "url": None, "profile": "claude-code-subagent",
                          "profile_settings": {"mode": "Claude Code subagent; the subagent's own loop, system prompt "
                                                       "and context management; thinking and effort at the client's "
                                                       "defaults"},
                          "mode": "claude-code-subagent", "max_context": None, "serving_note": "Anthropic API via "
                          "Claude Code", "reasoning_field": None},
            "seed": st["seed"], "budget": {**st["budget"], "max_tool_calls": st["max_tool_calls"]},
            "sandbox_image": image_id(), "started": st["started"], "ended": now(), "status": status,
            "finish_summary": summary, "budget_exhausted": status != "finished",
            "infrastructure_failure": is_infra(status), "notes": notes,
            "metrics": {"steps": st["tool_calls"], "tool_calls": st["tool_calls"],
                        "invalid_tool_calls": st["invalid_tool_calls"], "no_tool_turns": None,
                        "parser_failures": None, "repeated_tool_calls": st["repeated_tool_calls"],
                        "max_consecutive_identical": st["max_consecutive_identical"], "prompt_tokens": None,
                        "completion_tokens": None, "reasoning_tokens": None, "cached_tokens": None,
                        "tool_counts": st["tool_counts"], "wall_seconds": round(wall, 1),
                        "model_seconds": round(wall - st["tool_seconds"], 1),
                        "tool_seconds": round(st["tool_seconds"], 1)},
        }
        (run_dir / "run.json").write_text(json.dumps(rec, ensure_ascii=False, indent=1))
        event(run_dir, "end", st["tool_calls"], reason=status)


def close(a: argparse.Namespace) -> None:
    """For a subagent that stopped without calling finish: the run ends at its last tool call, not now."""
    run_dir = Path(a.run_dir).resolve()
    last = None
    for line in (run_dir / "transcript.jsonl").read_text().splitlines():
        last = json.loads(line)["t"]
    ended_at = datetime.fromisoformat(last).timestamp() if last else None
    finalize(run_dir, a.status, None, ended_at=ended_at)
    print((Path(a.run_dir) / "run.json").read_text())


def watchdog(a: argparse.Namespace) -> None:
    run_dir = Path(a.run_dir).resolve()
    while True:
        st = load(run_dir)
        if st["final"]:
            return
        if time.time() >= st["deadline"]:
            finalize(run_dir, "budget_wall", None)
            return
        time.sleep(max(1.0, min(15.0, st["deadline"] - time.time())))


def main() -> None:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    sub = ap.add_subparsers(dest="cmd", required=True)
    s = sub.add_parser("start")
    s.add_argument("--task", required=True)
    s.add_argument("--runs-dir", required=True)
    s.add_argument("--model", required=True)
    s.add_argument("--run-id")
    s.add_argument("--wrapper")
    s.add_argument("--max-wall-s", type=int, help="tests only")
    c = sub.add_parser("call")
    c.add_argument("--run-dir", required=True)
    c.add_argument("--tool", required=True)
    cl = sub.add_parser("close")
    cl.add_argument("--run-dir", required=True)
    cl.add_argument("--status", default="ended_without_finish")
    w = sub.add_parser("watchdog")
    w.add_argument("--run-dir", required=True)
    a = ap.parse_args()
    {"start": start, "call": call, "close": close, "watchdog": watchdog}[a.cmd](a)


if __name__ == "__main__":
    main()
