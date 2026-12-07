"""T2 pipeline: scripted "model" writes the reference solver to /work/src, runs it, finishes; then the parse step
(build → a correct parse made from the solver's findings → finalize) and grade.py. Expected: 40 without the parse
(incomplete), 100 with it.

    python3 harness/tests/test_pipeline_t2.py
"""
import json, subprocess, sys, tempfile, threading
from http.server import BaseHTTPRequestHandler, HTTPServer
from pathlib import Path

HERE = Path(__file__).resolve().parent
SUITE = HERE.parent.parent
TASK = SUITE / "tasks" / "t2-document-reconciliation"
sys.path.insert(0, str(TASK))
from selftest import parse_from_findings  # noqa: E402

def call(i, name, args):
    return {"tool_calls": [{"id": f"c{i}", "type": "function", "function": {"name": name, "arguments": json.dumps(args)}}]}

SCRIPT = [call(0, "write_file", {"path": "src/solve.py", "content": (TASK / "reference" / "solve.py").read_text()}),
          call(1, "bash", {"command": "python3 src/solve.py --input /work/input --output /work/output --findings /tmp/f.json && cp /tmp/f.json /work/findings.json && ls output"}),
          call(2, "write_file", {"path": "src/README.md", "content": "Next month: python3 src/solve.py --input <dir> --output <dir>\n"}),
          call(3, "finish", {"summary": "Reference solver run."})]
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
ok = True
with tempfile.TemporaryDirectory() as tmp:
    rd = Path(tmp) / "p2"
    r = subprocess.run([sys.executable, str(HERE.parent / "agent.py"), "--task", str(TASK), "--url",
                        f"http://127.0.0.1:{srv.server_port}/v1", "--model", "mock", "--profile", "mock",
                        "--max-context", "200000", "--runs-dir", tmp, "--run-id", "p2"], capture_output=True, text=True)
    assert r.returncode == 0, r.stderr[-2000:]
    print("status:", json.loads((rd / "run.json").read_text())["status"])
    g = subprocess.run([sys.executable, str(HERE.parent / "grade.py"), "--run-dir", str(rd)], capture_output=True, text=True)
    print("without parse:", g.stdout.strip() or g.stderr[-1500:]); ok &= '"score": 40' in g.stdout and '"complete": false' in g.stdout
    b = subprocess.run([sys.executable, str(HERE.parent / "parse_request.py"), "build", "--run-dir", str(rd)], capture_output=True, text=True)
    req = (rd / "parse-request.md").read_text()
    ok &= "{{" not in req and "=== " in req and b.returncode == 0
    print("parse request:", len(req), "chars, placeholders filled:", "{{" not in req)
    # stand-in for the judge: a correct parse built from the solver's own findings
    import tarfile
    with tarfile.open(rd / "work.tar.gz") as t:
        findings = json.load(t.extractfile("findings.json"))
    with tempfile.TemporaryDirectory() as kd:
        subprocess.run([sys.executable, str(TASK / "generator.py"), "--seed", str(json.loads((rd / "run.json").read_text())["seed"]), "--out", kd], check=True, capture_output=True)
        key = json.loads((Path(kd) / "key" / "key.json").read_text())
    (rd / "parse-raw.json").write_text(json.dumps(parse_from_findings(findings, key), ensure_ascii=False))
    f = subprocess.run([sys.executable, str(HERE.parent / "parse_request.py"), "finalize", "--run-dir", str(rd), "--judge-model", "stand-in"], capture_output=True, text=True)
    print("finalize:", f.stdout.strip() or f.stderr[-1500:]); ok &= f.returncode == 0
    g = subprocess.run([sys.executable, str(HERE.parent / "grade.py"), "--run-dir", str(rd), "--", "--parsed", str(rd / "parsed.json")], capture_output=True, text=True)
    print("with parse:", g.stdout.strip() or g.stderr[-1500:]); ok &= '"score": 100' in g.stdout and '"complete": true' in g.stdout
print("PASS" if ok else "FAIL"); sys.exit(0 if ok else 1)
