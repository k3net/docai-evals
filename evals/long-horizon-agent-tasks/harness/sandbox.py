"""The one sandbox every agent run and every grader uses.

A sandbox is a long-lived container of the `lhat-sandbox` image with no network:

    with Sandbox(work_dir, mounts={input_dir: "/work/input"}) as sb:
        r = sb.exec("python3 -m vatsum /work/input/invoices", timeout_s=60)
        r.rc, r.stdout, r.stderr, r.timed_out

- `work_dir` (host) is bind-mounted read-write at /work. The agent's tools write there; graders pass
  a *copy* of the finished workspace, never the original.
- `mounts` maps host paths to container paths, read-only. Mounting hidden data over
  /work/input/... during grading replaces what the agent saw with held-out data.
- Commands run as uid 1000 inside the container (`agent`), with fixed CPU, memory and pid limits. The
  container's own process runs as root, so nothing a command does (`kill -9 -1`) can end the sandbox.
- `exec` kills the whole process group on timeout, so a hung server or an endless loop cannot
  outlive its command.
- Output is read in chunks and only its head and tail are kept (`MAX_CAPTURE` bytes per stream), so a
  command that prints without end cannot exhaust the host's memory.
- If the container is gone (a daemon restart), `exec` raises `SandboxDied` instead of handing the
  daemon's error message to the caller as command output.

Only the standard library and the `docker` CLI are needed on the host.
"""
from __future__ import annotations

import os
import shlex
import subprocess
import threading
import time
import uuid
from dataclasses import dataclass
from pathlib import Path

IMAGE = os.environ.get("LHAT_IMAGE", "lhat-sandbox:0.1")
CPUS = os.environ.get("LHAT_CPUS", "4")
MEMORY = os.environ.get("LHAT_MEMORY", "4g")
PIDS = os.environ.get("LHAT_PIDS", "512")
OUTPUT_CAP = 16_000  # characters, per stream, as the agent sees them
MAX_CAPTURE = 4_000_000  # bytes kept in memory per stream (head 2/3, tail 1/3); the rest is counted and dropped
USER = "1000:1000"


class SandboxDied(RuntimeError):
    """The container is not running any more: an infrastructure failure, not a result of the command."""


def _drain(stream, keep: int, box: dict) -> None:
    head, tail, dropped = bytearray(), bytearray(), 0
    h, t = keep * 2 // 3, keep // 3
    while True:
        chunk = stream.read1(1 << 16)
        if not chunk:
            break
        if len(head) < h:
            take = h - len(head)
            head += chunk[:take]
            chunk = chunk[take:]
        if chunk:
            tail += chunk
            if len(tail) > t:
                dropped += len(tail) - t
                del tail[:len(tail) - t]
    box["text"] = (head.decode("utf-8", "replace")
                   + (f"\n[... {dropped} bytes of output dropped ...]\n" if dropped else "")
                   + tail.decode("utf-8", "replace"))


@dataclass
class ExecResult:
    rc: int | None
    stdout: str
    stderr: str
    timed_out: bool
    seconds: float


def truncate(text: str, cap: int = OUTPUT_CAP) -> str:
    """Keep head and tail; say how much was cut."""
    if len(text) <= cap:
        return text
    head, tail = cap * 2 // 3, cap // 3
    return f"{text[:head]}\n[... {len(text) - head - tail} characters truncated ...]\n{text[-tail:]}"


class Sandbox:
    def __init__(self, work_dir: str | Path, mounts: dict[str | Path, str] | None = None,
                 image: str = IMAGE, name: str | None = None, network: bool = False):
        self.work_dir = Path(work_dir).resolve()
        self.mounts = {Path(h).resolve(): c for h, c in (mounts or {}).items()}
        self.image = image
        self.name = name or f"lhat-{uuid.uuid4().hex[:12]}"
        self.network = network
        self.started = False

    # -- lifecycle ---------------------------------------------------------------------------
    def start(self) -> "Sandbox":
        self.work_dir.mkdir(parents=True, exist_ok=True)
        cmd = ["docker", "run", "-d", "--rm", "--name", self.name,
               "--cpus", CPUS, "--memory", MEMORY, "--memory-swap", MEMORY, "--pids-limit", PIDS,
               "--user", "0:0", "--workdir", "/work", "--init",
               "-v", f"{self.work_dir}:/work"]
        if not self.network:
            cmd += ["--network", "none"]
        for host, cont in self.mounts.items():
            cmd += ["-v", f"{host}:{cont}:ro"]
        cmd += [self.image, "sleep", "infinity"]
        subprocess.run(cmd, check=True, capture_output=True, text=True, timeout=120)
        self.started = True
        return self

    def stop(self) -> None:
        if self.started:
            try:
                subprocess.run(["docker", "rm", "-f", self.name], capture_output=True, text=True, timeout=120)
            except subprocess.TimeoutExpired:
                pass
            self.started = False

    def running(self) -> bool:
        try:
            r = subprocess.run(["docker", "inspect", "-f", "{{.State.Running}}", self.name], capture_output=True,
                               text=True, timeout=60)
        except subprocess.TimeoutExpired:
            return False
        return r.stdout.strip() == "true"

    def __enter__(self) -> "Sandbox":
        return self.start()

    def __exit__(self, *_exc) -> None:
        self.stop()

    # -- commands ----------------------------------------------------------------------------
    def exec(self, command: str, timeout_s: float = 120, workdir: str = "/work",
             env: dict[str, str] | None = None, stdin: str | None = None,
             max_capture: int = MAX_CAPTURE) -> ExecResult:
        """Run `command` with bash -lc inside the container, as uid 1000. Output is returned up to
        `max_capture` bytes per stream; callers that show it to a model truncate it further."""
        tag = uuid.uuid4().hex[:10]
        # a new session per command (and a pid file) lets us kill everything it started on timeout
        wrapped = (f"exec setsid -w bash -c 'echo $$ > /tmp/.lhat-{tag}.pid; exec bash -lc \"$0\"' "
                   f"{shlex.quote(command)}")
        cmd = ["docker", "exec", "-i", "--user", USER, "--workdir", workdir]
        for k, v in (env or {}).items():
            cmd += ["-e", f"{k}={v}"]
        cmd += [self.name, "bash", "-c", wrapped]
        t0 = time.monotonic()
        p = subprocess.Popen(cmd, stdin=subprocess.PIPE if stdin is not None else subprocess.DEVNULL,
                             stdout=subprocess.PIPE, stderr=subprocess.PIPE)
        boxes: list[dict] = [{}, {}]
        threads = [threading.Thread(target=_drain, args=(st, max_capture, b), daemon=True)
                   for st, b in ((p.stdout, boxes[0]), (p.stderr, boxes[1]))]

        def feed() -> None:
            try:
                p.stdin.write(stdin.encode("utf-8", "replace"))  # type: ignore[union-attr]
                p.stdin.close()  # type: ignore[union-attr]
            except OSError:
                pass

        if stdin is not None:
            threads.append(threading.Thread(target=feed, daemon=True))
        for t in threads:
            t.start()
        timed_out = False
        try:
            p.wait(timeout=timeout_s)
        except subprocess.TimeoutExpired:
            timed_out = True
            self._kill_group(tag)
            p.kill()
            p.wait()
        for t in threads:
            t.join(timeout=15)
        out, err = boxes[0].get("text", ""), boxes[1].get("text", "")
        if not timed_out and p.returncode != 0 and ("Error response from daemon" in err
                                                    or "No such container" in err) and not self.running():
            raise SandboxDied(err.strip()[:300])
        return ExecResult(None if timed_out else p.returncode, out, err, timed_out, time.monotonic() - t0)

    def spawn(self, command: str, workdir: str = "/work", log: str = "/tmp/.lhat-service.log") -> None:
        """Start a long-running process (a service under test) in the background."""
        subprocess.run(["docker", "exec", "-d", "--user", USER, "--workdir", workdir, self.name, "bash", "-lc",
                        f"setsid {command} > {shlex.quote(log)} 2>&1"], check=True,
                       capture_output=True, text=True)

    def _kill_group(self, tag: str) -> None:
        """Kill the session the command started. Found twice over: through the waiting `setsid` (whose command line
        carries the tag; the session leader is its child), and through the pid file, in case one of them is gone.
        Runs as root, so the command cannot have protected itself."""
        script = (f'for pp in $(pgrep -f "[l]hat-{tag}.pid"); do for c in $(pgrep -P "$pp"); do '
                  f'pkill -KILL -s "$c"; kill -KILL -- "-$c"; done; done; '
                  f'p=$(cat /tmp/.lhat-{tag}.pid 2>/dev/null) && kill -KILL -- "-$p"; true')
        try:
            subprocess.run(["docker", "exec", "--user", "0:0", self.name, "bash", "-c", script],
                           capture_output=True, text=True, timeout=60)
        except subprocess.TimeoutExpired:
            pass

    def copy_in(self, host_path: str | Path, container_path: str) -> None:
        subprocess.run(["docker", "cp", str(host_path), f"{self.name}:{container_path}"],
                       check=True, capture_output=True, text=True)


def image_id(image: str = IMAGE) -> str:
    try:
        r = subprocess.run(["docker", "image", "inspect", image, "--format", "{{.Id}}"],
                           capture_output=True, text=True, timeout=60)
    except subprocess.TimeoutExpired:
        return "unknown"
    return r.stdout.strip() or "unknown"
