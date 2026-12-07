"""End-to-end test of agent.py against a scripted mock of an OpenAI-compatible server (no GPU needed).

    python3 harness/tests/test_harness.py
"""
import json, subprocess, sys, tarfile, tempfile, threading, time
from http.server import BaseHTTPRequestHandler, HTTPServer
from pathlib import Path

HERE = Path(__file__).resolve().parent

def call(i, name, args, raw=None):
    return {"id": f"call_{i}", "type": "function",
            "function": {"name": name, "arguments": raw if raw is not None else json.dumps(args)}}

SCRIPT = [
    {"reasoning_content": "look around", "tool_calls": [call(1, "bash", {"command": "ls /work/input; cat /work/input/hello.txt", "timeout_s": None})]},
    {"reasoning": "the newer field name", "tool_calls": [call(2, "write_file", {"path": "src/show.py", "content": "print(open('/work/input/hello.txt').read().strip())\n"})]},
    {"tool_calls": [call(3, "bash", {"command": "python3 src/show.py"}), call(4, "bash", {"command": "python3 src/show.py"})]},
    {"tool_calls": [call(5, "bash", None, raw="{not json")]},
    {"tool_calls": [call(12, "bash", {"command": "echo hi", "timeout_s": "5m"}),
                    call(13, "bash", {"command": "mkdir -p fixtures && echo a > fixtures/noperm.xml && chmod 000 fixtures/noperm.xml "
                                                 "&& ln -s /work/input/hello.txt link_abs && mkfifo pipe1 && echo made"})]},
    {"tool_calls": [call(6, "read_file", {"path": "src/show.py"}), call(7, "write_file", {"path": "/work/input/x", "content": "x"})]},
    {"tool_calls": [call(8, "str_replace", {"path": "src/show.py", "old": ".strip()", "new": ".strip().upper()"})]},
    {"content": "I think I am done."},
    {"tool_calls": [call(9, "bash", {"command": "sleep 30", "timeout_s": 2}), call(10, "read_file", {"path": "/etc/hostname/../../work/src/show.py"})]},
    {"tool_calls": [call(11, "finish", {"summary": "show.py prints the input in upper case; checked by running it."}),
                    call(14, "bash", {"command": "rm -rf /work/src"})]},
]
REQUESTS = []

class H(BaseHTTPRequestHandler):
    def log_message(self, *a): pass
    def do_POST(self):
        body = json.loads(self.rfile.read(int(self.headers["Content-Length"])))
        if body["model"] == "slow":      # a call that outlives the wall budget: the harness must abandon it
            time.sleep(8)
            try:
                self.send_response(200); self.end_headers()
            except OSError:
                pass
            return
        REQUESTS.append(body)
        step = sum(1 for _ in REQUESTS) - 1
        msg = {"role": "assistant", "content": None, **SCRIPT[min(step, len(SCRIPT) - 1)]}
        resp = {"choices": [{"index": 0, "message": msg, "finish_reason": "tool_calls" if msg.get("tool_calls") else "stop"}],
                "usage": {"prompt_tokens": 1000 + 100 * step, "completion_tokens": 50, "total_tokens": 1050 + 100 * step}}
        data = json.dumps(resp).encode()
        self.send_response(200); self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(data))); self.end_headers(); self.wfile.write(data)

def main():
    srv = HTTPServer(("127.0.0.1", 0), H); threading.Thread(target=srv.serve_forever, daemon=True).start()
    with tempfile.TemporaryDirectory() as tmp:
        r = subprocess.run([sys.executable, str(HERE.parent / "agent.py"), "--task", str(HERE / "dummy-task"),
                            "--url", f"http://127.0.0.1:{srv.server_port}/v1", "--model", "mock", "--profile", "mock",
                            "--max-context", "200000", "--runs-dir", tmp, "--run-id", "t1"], capture_output=True, text=True)
        assert r.returncode == 0, r.stderr[-3000:]
        d = Path(tmp) / "t1"
        run = json.loads((d / "run.json").read_text()); m = run["metrics"]
        ev = [json.loads(l) for l in (d / "transcript.jsonl").read_text().splitlines()]
        tools = [e for e in ev if e["type"] == "tool"]
        res = {t.get("args", {}).get("command", t["name"]) if t["name"] == "bash" else t["name"]: t["result"] for t in tools if not t.get("invalid")}
        checks = {
            "finished": run["status"] == "finished",
            "summary kept": run["finish_summary"].startswith("show.py prints"),
            "steps = 10": m["steps"] == 10,
            "invalid tool calls counted (bad JSON, non-integer timeout)": m["invalid_tool_calls"] == 2 and any(
                "timeout_s must be an integer" in t["result"] for t in ev if t["type"] == "tool" and t.get("invalid")),
            "null for an optional argument is the default": "hello seed 1" in tools[0]["result"],
            "nothing runs after finish": not any("rm -rf" in json.dumps(t) for t in tools),
            "run.json survives an unreadable file and a FIFO": run["notes"].get("workspace_left_out") == ["pipe1 (special file)"]
                and "fixtures/noperm.xml" in tarfile.open(d / "work.tar.gz").getnames(),
            "reasoning tokens unknown, not zero, when the server does not report them": m["reasoning_tokens"] is None,
            "no-tool turn counted": m["no_tool_turns"] == 1,
            "repeat detected": m["repeated_tool_calls"] == 1 and m["max_consecutive_identical"] == 2,
            "input visible": "hello seed 1" in tools[0]["result"],
            "script ran": "hello seed 1" in res["python3 src/show.py"],
            "input read-only": "Read-only" in [t for t in tools if t["name"] == "write_file"][1]["result"],
            "bash timeout": "[timed out after 2 s]" in res["sleep 30"],
            "nudge sent": any(m_.get("content", "").startswith("No tool call") for m_ in REQUESTS[8]["messages"] if m_["role"] == "user"),
            "reasoning sent back": REQUESTS[1]["messages"][2].get("reasoning_content") == "look around",
            "reasoning goes back under the name it came with": (lambda a: a.get("reasoning") == "the newer field name"
                                                                and "reasoning_content" not in a)(REQUESTS[2]["messages"][4]),
            "reasoning length measured": m["reasoning_chars"] == len("look around") + len("the newer field name"),
            "str_replace applied": "upper()" in (d / "work" / "src" / "show.py").read_text(),
            "key not in run dir": not list(d.rglob("secret.txt")),
            "tar has src, no input": (lambda n: "src/show.py" in n and not any(x.startswith("input") for x in n))(tarfile.open(d / "work.tar.gz").getnames()),
            "tokens summed": m["completion_tokens"] == 500,
            "model name only in run.json": "mock" not in (d / "transcript.jsonl").read_text().replace('"mock"', ""),
        }
        sys.path.insert(0, str(HERE.parent))
        import workspace
        import os as _os
        left = workspace.unpack(d / "work.tar.gz", Path(tmp) / "unpacked")
        checks["absolute link into /work is kept as a relative link"] = (
            left == [] and _os.readlink(Path(tmp) / "unpacked" / "link_abs") == "input/hello.txt")
        # packet + review page on the same run (pack.py looks the task up under tasks/, so point it at the dummy)
        (d / "score.json").write_text(json.dumps({"score": 50.0, "groups": [{"name": "g", "weight": 100, "passed": 1, "total": 2}],
                                                  "checks": [{"group": "g", "id": "c2", "ok": False, "detail": "expected X"}]}))
        import os
        env = dict(os.environ, LHAT_TASKS_DIR=str(HERE))
        run = json.loads((d / "run.json").read_text()); run["task"] = "dummy-task"; (d / "run.json").write_text(json.dumps(run))
        p = subprocess.run([sys.executable, str(HERE.parent / "pack.py"), "--run-dir", str(d), "--out-dir", f"{tmp}/packets"],
                           capture_output=True, text=True, env=env)
        pid = p.stdout.strip()
        pk = (Path(tmp) / "packets" / f"{pid}.md").read_text() if p.returncode == 0 else p.stderr[-2000:]
        checks["packet built"] = p.returncode == 0 and pid.startswith("P")
        checks["packet blind"] = "t1" not in pk.replace("t1-vat", "") and "mock" not in pk
        checks["packet has rubric, tests, summary, file"] = all(x in pk for x in ("Upper case", "pytest", "upper case; checked", "src/show.py"))
        r2 = subprocess.run([sys.executable, str(HERE.parent / "review_page.py"), "--packets-dir", f"{tmp}/packets",
                             "--select", pid, "--out", f"{tmp}/review.html"], capture_output=True, text=True)
        checks["review page built"] = r2.returncode == 0 and pid in Path(f"{tmp}/review.html").read_text()
        # the wall budget is hard: a model call that is still running at the limit is abandoned
        t0 = time.monotonic()
        r3 = subprocess.run([sys.executable, str(HERE.parent / "agent.py"), "--task", str(HERE / "dummy-task"),
                             "--url", f"http://127.0.0.1:{srv.server_port}/v1", "--model", "slow", "--profile", "mock",
                             "--max-context", "200000", "--runs-dir", tmp, "--run-id", "t2", "--max-wall-s", "2"],
                            capture_output=True, text=True)
        run3 = json.loads((Path(tmp) / "t2" / "run.json").read_text()) if r3.returncode == 0 else {}
        checks["hard wall limit"] = (run3.get("status") == "budget_wall" and run3["metrics"]["steps"] == 0
                                     and time.monotonic() - t0 < 7 and (Path(tmp) / "t2" / "work.tar.gz").exists())
        for k, v in checks.items():
            print(("PASS " if v else "FAIL ") + k)
        if not all(checks.values()):
            print(json.dumps(m, indent=1)); sys.exit(1)

if __name__ == "__main__":
    main()
