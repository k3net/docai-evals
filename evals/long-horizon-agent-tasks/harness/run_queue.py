#!/usr/bin/env python3
"""Run one candidate's tasks one after another: every task, N repeats, each run graded when it ends.

    python3 harness/run_queue.py --url http://localhost:8000/v1 --model <name> --profile <profile> \
        --max-context <max-model-len> --out-dir <experiment dir> --serving-note "<image, flags, MTP>" \
        [--repeats 3] [--tasks t1-vat-summary-cli,...] [--stop-at 16:45]

Writes into <experiment dir>:
    runs/<run_id>/     what agent.py and grade.py write
    queue.jsonl        one line per finished run: task, repeat, run id, status, score
    server-load.jsonl  the server's own load every 30 s (vLLM /metrics), so that a run that shared the GPU with other
                       traffic can be told from one that had it alone
The queue can be stopped and started again: runs already in queue.jsonl are skipped.

--stop-at HH:MM (local time, today): a run is only started if its whole wall budget fits before that time. Use it
when the server is only available in a window. A run that does not fit is skipped, a shorter one may still start.
"""
from __future__ import annotations

import argparse
import json
import re
import signal
import subprocess
import sys
import threading
import time
import urllib.request
from datetime import datetime
from pathlib import Path

HERE = Path(__file__).resolve().parent
SUITE = HERE.parent
sys.path.insert(0, str(HERE))
from agent import is_infra  # noqa: E402
METRICS = ("vllm:num_requests_running", "vllm:num_requests_waiting", "vllm:kv_cache_usage_perc",
           "vllm:generation_tokens_total", "vllm:prompt_tokens_total")


def log(msg: str) -> None:
    print(f"{datetime.now():%Y-%m-%d %H:%M:%S} {msg}", flush=True)


def sample_load(root: str, out: Path, stop: threading.Event) -> None:
    while not stop.is_set():
        rec: dict = {"t": datetime.now().astimezone().isoformat(timespec="seconds")}
        try:
            with urllib.request.urlopen(root + "/metrics", timeout=10) as r:
                for line in r.read().decode(errors="replace").splitlines():
                    m = re.match(r"^(vllm:[a-z_]+)\{[^}]*\}\s+([0-9.eE+-]+)$", line)
                    if m and m.group(1) in METRICS:
                        rec[m.group(1)[5:]] = rec.get(m.group(1)[5:], 0.0) + float(m.group(2))
        except Exception as e:  # the sampler never stops a run
            rec["error"] = repr(e)[:200]
        with open(out, "a", encoding="utf-8") as f:
            f.write(json.dumps(rec) + "\n")
        stop.wait(30)


def served(url: str, model: str) -> bool:
    try:
        with urllib.request.urlopen(url.rstrip("/") + "/models", timeout=15) as r:
            return any(m.get("id") == model for m in json.loads(r.read()).get("data", []))
    except Exception:
        return False


def main() -> None:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--url", required=True)
    ap.add_argument("--model", required=True)
    ap.add_argument("--profile", required=True)
    ap.add_argument("--max-context", type=int, required=True)
    ap.add_argument("--out-dir", required=True)
    ap.add_argument("--serving-note", required=True)
    ap.add_argument("--repeats", type=int, default=3)
    ap.add_argument("--tasks", help="comma-separated task ids (default: all, in order)")
    ap.add_argument("--stop-at", help="HH:MM local time today")
    a = ap.parse_args()

    out = Path(a.out_dir).resolve()
    (out / "runs").mkdir(parents=True, exist_ok=True)
    tasks = a.tasks.split(",") if a.tasks else sorted(p.name for p in (SUITE / "tasks").iterdir() if p.is_dir())
    budgets = {t: json.loads((SUITE / "tasks" / t / "task.json").read_text())["budget"]["wall_s"] for t in tasks}
    stop_at = None
    if a.stop_at:
        h, m = map(int, a.stop_at.split(":"))
        stop_at = datetime.now().replace(hour=h, minute=m, second=0, microsecond=0).timestamp()
        if stop_at <= time.time():
            stop_at += 86400            # a time already past means tomorrow
    qfile = out / "queue.jsonl"
    done = set()
    if qfile.exists():          # only results count as done; a run lost to the infrastructure is repeated
        done = {(r["task"], r["repeat"]) for r in map(json.loads, qfile.read_text().splitlines()) if r.get("valid")}
    live = subprocess.run(["docker", "ps", "-q", "--filter", "name=lhat-run-"], capture_output=True, text=True).stdout
    if live.strip():
        sys.exit("a run container (lhat-run-*) is still alive: another run is in progress, or one was killed. "
                 "Two runs on one server distort each other's times. Remove it first (docker rm -f).")
    child: list[subprocess.Popen] = []

    def stop_all(signum, _frame):       # pass the signal on, so the run ends with run.json and without a container
        for c in child:
            if c.poll() is None:
                c.send_signal(signal.SIGTERM)
        raise SystemExit(128 + signum)

    for sig in (signal.SIGTERM, signal.SIGHUP, signal.SIGINT):
        signal.signal(sig, stop_all)

    stop = threading.Event()
    base = a.url.rstrip("/")
    root = base[:-3] if base.endswith("/v1") else base
    threading.Thread(target=sample_load, args=(root, out / "server-load.jsonl", stop), daemon=True).start()
    try:
        for rep in range(1, a.repeats + 1):
            for task in tasks:
                if (task, rep) in done:
                    continue
                if stop_at and time.time() + budgets[task] + 120 > stop_at:
                    log(f"not started: {task} repeat {rep} (its {budgets[task] // 60} min budget does not fit before "
                        f"{a.stop_at})")
                    continue
                if not served(a.url, a.model):
                    log(f"stopping: {a.model} is not served at {a.url}")
                    return
                log(f"start {task} repeat {rep}")
                p = subprocess.Popen([sys.executable, str(HERE / "agent.py"), "--task", str(SUITE / "tasks" / task),
                                      "--url", a.url, "--model", a.model, "--profile", a.profile,
                                      "--max-context", str(a.max_context), "--runs-dir", str(out / "runs"),
                                      "--serving-note", a.serving_note], stdout=subprocess.PIPE,
                                     stderr=subprocess.PIPE, text=True)
                child[:] = [p]
                stdout, stderr = p.communicate()
                if p.returncode != 0:
                    log(f"stopping: agent.py failed (harness error, not a model result)\n{stderr[-3000:]}")
                    return
                res = json.loads(stdout.strip().splitlines()[-1])
                run_dir = out / "runs" / res["run_id"]
                g = subprocess.run([sys.executable, str(HERE / "grade.py"), "--run-dir", str(run_dir)],
                                   capture_output=True, text=True)
                score = json.loads(g.stdout.strip().splitlines()[-1]) if g.returncode == 0 and g.stdout.strip() else {}
                if task.startswith("t2-"):  # the report parse by the judge follows by hand (harness.md)
                    subprocess.run([sys.executable, str(HERE / "parse_request.py"), "build", "--run-dir", str(run_dir)],
                                   capture_output=True, text=True)
                valid = not is_infra(res["status"]) and g.returncode == 0
                rec = {"task": task, "repeat": rep, "run_id": res["run_id"], "status": res["status"], "valid": valid,
                       "score": score.get("score"), "complete": score.get("complete"),
                       "graded": g.returncode == 0, "steps": res["metrics"]["steps"],
                       "wall_min": round(res["metrics"]["wall_seconds"] / 60, 1),
                       "completion_tokens": res["metrics"]["completion_tokens"],
                       "ended": datetime.now().astimezone().isoformat(timespec="seconds")}
                with open(qfile, "a", encoding="utf-8") as f:
                    f.write(json.dumps(rec, ensure_ascii=False) + "\n")
                log("done " + json.dumps(rec, ensure_ascii=False))
                if not valid:   # an outage would otherwise burn through every task: stop and let a person look
                    log(f"stopping: {res['run_id']} is not a result (status {res['status']}, graded: "
                        f"{g.returncode == 0})\n{(g.stderr or g.stdout)[-1500:] if g.returncode else ''}")
                    return
        log("queue finished")
    finally:
        stop.set()


if __name__ == "__main__":
    main()
