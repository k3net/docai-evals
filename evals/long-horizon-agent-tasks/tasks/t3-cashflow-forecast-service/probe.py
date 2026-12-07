#!/usr/bin/env python3
"""Runs INSIDE the sandbox during grading (copied in by grader.py). Standard library only.

    python3 -I probe.py wait <timeout_s>        # wait until something listens on 127.0.0.1:8080
    python3 -I probe.py fetch <requests.json>   # GET every request, print the responses as JSON

`requests.json` is a list of {"id": ..., "path": "/forecast?from=...&weeks=..."}. Output of
`fetch` is one JSON object {id: {"status": int|null, "body": str, "error": str|null}} on stdout.
"""
import json
import os
import socket
import sys
import time
import urllib.error
import urllib.request

HOST, PORT = "127.0.0.1", 8080
REQUEST_TIMEOUT_S = 10
TOTAL_DEADLINE_S = 240
BODY_CAP = 4_000_000


def _ancestors() -> set:
    pids, pid = set(), os.getpid()
    while pid > 1:
        pids.add(pid)
        try:
            with open(f"/proc/{pid}/stat") as f:
                pid = int(f.read().rsplit(")", 1)[1].split()[1])
        except (OSError, ValueError, IndexError):
            break
    return pids


def service_alive() -> bool:
    """Is any process running besides init, `sleep infinity` and this probe's own chain?"""
    mine = _ancestors()
    for name in os.listdir("/proc"):
        if not name.isdigit() or int(name) in mine or int(name) == 1:
            continue
        try:
            with open(f"/proc/{name}/cmdline", "rb") as f:
                cmd = f.read().replace(b"\0", b" ").strip()
        except OSError:
            continue
        if cmd and not cmd.startswith(b"sleep"):
            return True
    return False


def wait(timeout_s: float) -> int:
    t0 = time.monotonic()
    while time.monotonic() - t0 < timeout_s:
        try:
            with socket.create_connection((HOST, PORT), timeout=1):
                print(json.dumps({"ready": True, "seconds": round(time.monotonic() - t0, 2)}))
                return 0
        except OSError:
            pass
        if time.monotonic() - t0 > 3 and not service_alive():
            print(json.dumps({"ready": False, "reason": "the service process exited",
                              "seconds": round(time.monotonic() - t0, 2)}))
            return 1
        time.sleep(0.25)
    print(json.dumps({"ready": False, "reason": f"nothing listened on port {PORT} "
                                                f"within {timeout_s:.0f} s"}))
    return 1


def fetch(path: str) -> int:
    with open(path, encoding="utf-8") as f:
        requests = json.load(f)
    out = {}
    t0 = time.monotonic()
    for req in requests:
        if time.monotonic() - t0 > TOTAL_DEADLINE_S:
            out[req["id"]] = {"status": None, "body": "", "error": "grader deadline reached"}
            continue
        url = f"http://{HOST}:{PORT}{req['path']}"
        try:
            with urllib.request.urlopen(url, timeout=REQUEST_TIMEOUT_S) as resp:
                body = resp.read(BODY_CAP + 1)
                out[req["id"]] = {"status": resp.status, "body": _text(body), "error": None}
        except urllib.error.HTTPError as exc:
            try:
                body = exc.read(BODY_CAP + 1)
            except Exception:  # noqa: BLE001
                body = b""
            out[req["id"]] = {"status": exc.code, "body": _text(body), "error": None}
        except Exception as exc:  # noqa: BLE001  (timeouts, resets, garbage)
            out[req["id"]] = {"status": None, "body": "", "error": f"{type(exc).__name__}: {exc}"}
    sys.stdout.write(json.dumps(out))
    return 0


def _text(body: bytes) -> str:
    if len(body) > BODY_CAP:
        return ""  # an oversized body is treated as no body
    return body.decode("utf-8", errors="replace")


if __name__ == "__main__":
    if len(sys.argv) == 3 and sys.argv[1] == "wait":
        raise SystemExit(wait(float(sys.argv[2])))
    if len(sys.argv) == 3 and sys.argv[1] == "fetch":
        raise SystemExit(fetch(sys.argv[2]))
    print(__doc__, file=sys.stderr)
    raise SystemExit(2)
