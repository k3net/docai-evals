"""Pipeline test on a real task: a scripted "model" writes the task's reference solution into /work with tool
calls and finishes; then grade.py grades the run from its tarball. Expected: the reference score (100).

    python3 harness/tests/test_pipeline.py t1-vat-summary-cli
"""
import json, subprocess, sys, tempfile, threading
from http.server import BaseHTTPRequestHandler, HTTPServer
from pathlib import Path

HERE = Path(__file__).resolve().parent
SUITE = HERE.parent.parent
TASK = sys.argv[1] if len(sys.argv) > 1 else "t1-vat-summary-cli"
REF = SUITE / "tasks" / TASK / "reference"

files = [p for p in sorted(REF.rglob("*")) if p.is_file() and "__pycache__" not in p.parts]
SCRIPT = [{"tool_calls": [{"id": f"c{i}", "type": "function", "function": {"name": "write_file", "arguments": json.dumps(
    {"path": str(p.relative_to(REF)), "content": p.read_text()})}}]} for i, p in enumerate(files)]
SCRIPT.append({"tool_calls": [{"id": "t", "type": "function", "function": {"name": "bash", "arguments": json.dumps(
    {"command": "python3 -m pytest -q -p no:cacheprovider 2>&1 | tail -3"})}}]})
SCRIPT.append({"tool_calls": [{"id": "f", "type": "function", "function": {"name": "finish", "arguments": json.dumps(
    {"summary": "Copied the reference implementation."})}}]})
N = [0]

class H(BaseHTTPRequestHandler):
    def log_message(self, *a): pass
    def do_POST(self):
        self.rfile.read(int(self.headers["Content-Length"]))
        msg = {"role": "assistant", "content": None, **SCRIPT[min(N[0], len(SCRIPT) - 1)]}; N[0] += 1
        data = json.dumps({"choices": [{"message": msg, "finish_reason": "tool_calls"}],
                           "usage": {"prompt_tokens": 100, "completion_tokens": 10}}).encode()
        self.send_response(200); self.send_header("Content-Length", str(len(data))); self.end_headers(); self.wfile.write(data)

srv = HTTPServer(("127.0.0.1", 0), H); threading.Thread(target=srv.serve_forever, daemon=True).start()
with tempfile.TemporaryDirectory() as tmp:
    r = subprocess.run([sys.executable, str(HERE.parent / "agent.py"), "--task", str(SUITE / "tasks" / TASK),
                        "--url", f"http://127.0.0.1:{srv.server_port}/v1", "--model", "mock", "--profile", "mock",
                        "--max-context", "200000", "--runs-dir", tmp, "--run-id", "p1"], capture_output=True, text=True)
    assert r.returncode == 0, r.stderr[-2000:]
    run = json.loads((Path(tmp) / "p1" / "run.json").read_text())
    tests = [json.loads(l) for l in (Path(tmp) / "p1" / "transcript.jsonl").read_text().splitlines()
             if '"bash"' in l and '"tool"' in l]
    print("status:", run["status"], "| steps:", run["metrics"]["steps"], "| own tests:", tests[-1]["result"].strip().splitlines()[-2:])
    g = subprocess.run([sys.executable, str(HERE.parent / "grade.py"), "--run-dir", str(Path(tmp) / "p1")],
                       capture_output=True, text=True)
    print(g.stdout.strip() or g.stderr[-2000:])
    s = json.loads((Path(tmp) / "p1" / "score.json").read_text())
    print("groups:", [(x["name"], x["passed"], x["total"]) for x in s["groups"]])
    sys.exit(0 if s["score"] == 100 or (TASK.startswith("t2") and s["score"] == 40) else 1)
