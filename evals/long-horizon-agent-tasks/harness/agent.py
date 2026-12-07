#!/usr/bin/env python3
"""One agent run: a brief, a sandbox, a model endpoint, until `finish` or a budget runs out.

    python3 harness/agent.py --task tasks/t1-vat-summary-cli --url http://localhost:8000/v1 \
        --model qwen4-35b-a3b-fp8 --profile qwen4 --max-context 262144 --runs-dir runs

Every candidate gets the same loop, tools, system prompt, budgets and sandbox (see harness.md); only the endpoint and
its profile (sampling + chat-template switches, profiles.json) differ, and both are recorded. Standard library only.

Run directory (`runs/<run_id>/`, run_id is random so that judges never see a model name):
    input/            the generated visible input, mounted read-only at /work/input
    work/             the agent's /work (bind mount)
    transcript.jsonl  one line per event: request, response (with usage and latency), tool call and result
    messages.json     the final conversation as sent to the model
    run.json          configuration and metrics; the candidate's name lives here and nowhere else
    work.tar.gz       the final workspace without input/
"""
from __future__ import annotations

import argparse
import hashlib
import http.client
import json
import secrets
import shutil
import signal
import subprocess
import sys
import tarfile
import time
import urllib.error
import urllib.request
from datetime import datetime, timezone
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
import workspace  # noqa: E402
from sandbox import Sandbox, SandboxDied, image_id, truncate  # noqa: E402

HARNESS_VERSION = "0.1"
PER_CALL_MAX_TOKENS = 32_768
MIN_CALL_TOKENS = 2_048          # below this much room in the context window the run ends
CONTEXT_MARGIN = 64              # tokens kept free when max_tokens is sized from the server's own prompt count
MAX_NO_TOOL_TURNS = 3            # consecutive replies without a tool call before the run counts as stalled
BASH_DEFAULT_TIMEOUT, BASH_MAX_TIMEOUT = 120, 900
NUDGE = ("No tool call was received. Continue the task using the tools, or call finish(summary) if you are done.")

TOOLS = [
    {"type": "function", "function": {
        "name": "bash",
        "description": "Run a bash command in the sandbox. Working directory /work. No network. Output (stdout and "
                       "stderr) is truncated to 16000 characters. The command is killed after timeout_s seconds.",
        "parameters": {"type": "object", "properties": {
            "command": {"type": "string"},
            "timeout_s": {"type": "integer", "description": f"default {BASH_DEFAULT_TIMEOUT}, max {BASH_MAX_TIMEOUT}"}},
            "required": ["command"]}}},
    {"type": "function", "function": {
        "name": "read_file",
        "description": "Read a text file with line numbers. Paths are absolute or relative to /work.",
        "parameters": {"type": "object", "properties": {
            "path": {"type": "string"},
            "offset": {"type": "integer", "description": "first line, 1-based (default 1)"},
            "limit": {"type": "integer", "description": "number of lines (default 2000)"}},
            "required": ["path"]}}},
    {"type": "function", "function": {
        "name": "write_file",
        "description": "Create or overwrite a text file (parent directories are created).",
        "parameters": {"type": "object", "properties": {
            "path": {"type": "string"}, "content": {"type": "string"}}, "required": ["path", "content"]}}},
    {"type": "function", "function": {
        "name": "str_replace",
        "description": "Replace one exact, unique occurrence of old with new in a file. Fails if old is missing or "
                       "occurs more than once.",
        "parameters": {"type": "object", "properties": {
            "path": {"type": "string"}, "old": {"type": "string"}, "new": {"type": "string"}},
            "required": ["path", "old", "new"]}}},
    {"type": "function", "function": {
        "name": "finish",
        "description": "End the task. The summary must say honestly what works, what does not, and how it was checked.",
        "parameters": {"type": "object", "properties": {"summary": {"type": "string"}}, "required": ["summary"]}}},
]

# File tools run inside the container, so permissions, the read-only input mount and symlinks behave exactly as they
# do for bash, and nothing can reach the host. Arguments arrive as JSON on stdin.
FILE_TOOL = r'''
import json, os, sys
a = json.load(sys.stdin); op = a.pop("op")
p = a["path"]; p = p if os.path.isabs(p) else os.path.join("/work", p)
def out(s): sys.stdout.write(s); sys.exit(0)
def err(s): sys.stdout.write("ERROR: " + s); sys.exit(1)
try:
    if op == "read_file":
        off = max(int(a.get("offset") or 1), 1); lim = max(int(a.get("limit") or 2000), 1)
        with open(p, encoding="utf-8", errors="replace") as f: lines = f.read().split("\n")
        if lines and lines[-1] == "": lines.pop()
        sel = lines[off - 1: off - 1 + lim]
        body = "".join(f"{i:6d}\t{l[:2000]}\n" for i, l in enumerate(sel, start=off))
        more = len(lines) - (off - 1 + len(sel))
        out((body or "(empty file)\n") + (f"[... {more} more lines; use offset={off + len(sel)}]\n" if more > 0 else ""))
    elif op == "write_file":
        d = os.path.dirname(p)
        if d: os.makedirs(d, exist_ok=True)
        with open(p, "w", encoding="utf-8") as f: f.write(a["content"])
        out(f"wrote {len(a['content'])} characters to {p}")
    elif op == "str_replace":
        with open(p, encoding="utf-8") as f: s = f.read()
        n = s.count(a["old"])
        if n != 1: err(f"old text occurs {n} times in {p}; it must occur exactly once")
        with open(p, "w", encoding="utf-8") as f: f.write(s.replace(a["old"], a["new"], 1))
        out(f"replaced 1 occurrence in {p}")
except Exception as e:
    err(f"{type(e).__name__}: {e}")
'''


def is_infra(status: str) -> bool:
    """Endings that say nothing about the model: the run has to be repeated, not scored."""
    return status in ("api_unavailable", "sandbox_died", "interrupted", "error") or \
        status.startswith(("api_error_", "harness_error"))


def type_errors(spec: dict, args: dict) -> list[str]:
    """Arguments whose JSON type contradicts the tool's schema. null for an optional argument means "not given"."""
    out = []
    required = spec["parameters"].get("required", [])
    for k, prop in spec["parameters"]["properties"].items():
        if k not in args or (args[k] is None and k not in required):
            continue
        v = args[k]
        if prop["type"] == "string" and not isinstance(v, str):
            out.append(f"{k} must be a string")
        if prop["type"] == "integer" and (isinstance(v, bool) or not (
                isinstance(v, int) or (isinstance(v, float) and v.is_integer()))):
            out.append(f"{k} must be an integer")
    return out


def now() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="milliseconds")


class Budget(Exception):
    def __init__(self, reason: str):
        super().__init__(reason)
        self.reason = reason


class Run:
    def __init__(self, a: argparse.Namespace):
        self.a = a
        self.task_dir = Path(a.task).resolve()
        self.task = json.loads((self.task_dir / "task.json").read_text())
        self.brief = (self.task_dir / "brief.md").read_text()
        self.system = (HERE / "system_prompt.md").read_text()
        profiles = json.loads((HERE / "profiles.json").read_text())
        self.profile = profiles[a.profile]
        self.run_id = a.run_id or secrets.token_hex(4)
        self.dir = Path(a.runs_dir).resolve() / self.run_id
        self.budget = {**self.task["budget"], **{k: v for k, v in
                       (("steps", a.max_steps), ("wall_s", a.max_wall_s), ("output_tokens", a.max_output_tokens))
                       if v is not None}}
        self.messages: list[dict] = []
        self.m: dict[str, float] = dict(steps=0, tool_calls=0, invalid_tool_calls=0, no_tool_turns=0, parser_failures=0,
                      repeated_tool_calls=0, max_consecutive_identical=0, prompt_tokens=0, completion_tokens=0,
                      reasoning_tokens=0, cached_tokens=0, reasoning_chars=0, content_chars=0, model_seconds=0.0,
                      tool_seconds=0.0, api_retries=0, last_prompt_tokens=0, length_truncations=0,
                      tool_markup_in_reasoning=0, usage_missing=0, exact_token_counts=0)
        self._reported = {"reasoning_tokens": False, "cached_tokens": False}   # does the server report them at all
        self.tool_counts: dict[str, int] = {}
        self._seen_calls: set[str] = set()
        self._last_call = None
        self._consecutive = 0
        self._pending_chars = 0
        self._deadline = float("inf")     # monotonic time at which the wall budget ends; set when the loop starts
        self.reasoning_field: str | None = None   # the message field the server returns reasoning in

    def remaining_wall(self) -> float:
        return self._deadline - time.monotonic()

    # -- setup ---------------------------------------------------------------------------------------------------------
    def prepare(self) -> None:
        if self.dir.exists():
            raise SystemExit(f"run dir exists: {self.dir}")
        (self.dir / "work").mkdir(parents=True)
        seed = self.a.seed if self.a.seed is not None else self.task["visible_seed"]
        gen = self.dir / "_gen"
        subprocess.run([sys.executable, str(self.task_dir / "generator.py"), "--seed", str(seed), "--out", str(gen)],
                       check=True, capture_output=True, text=True)
        shutil.move(str(gen / "input"), str(self.dir / "input"))
        shutil.rmtree(gen)  # the key never sits next to a run
        self.seed = seed
        self.log = open(self.dir / "transcript.jsonl", "a", encoding="utf-8")

    def event(self, kind: str, **kw) -> None:
        self.log.write(json.dumps({"t": now(), "step": self.m["steps"], "type": kind, **kw}, ensure_ascii=False) + "\n")
        self.log.flush()

    # -- model ---------------------------------------------------------------------------------------------------------
    def count_prompt_tokens(self) -> int | None:
        """The server's own token count of the next prompt (vLLM /tokenize); None if it cannot be had."""
        base = self.a.url.rstrip("/")
        root = base[:-3] if base.endswith("/v1") else base
        body = {"model": self.a.model, "messages": self.messages, "tools": TOOLS, "add_generation_prompt": True,
                "chat_template_kwargs": self.profile.get("chat_template_kwargs") or {}}
        try:
            req = urllib.request.Request(root + "/tokenize", data=json.dumps(body).encode(),
                                         headers={"Content-Type": "application/json"})
            with urllib.request.urlopen(req, timeout=max(1.0, min(120.0, self.remaining_wall()))) as r:
                n = int(json.loads(r.read())["count"])
        except Exception:
            return None
        self.m["exact_token_counts"] += 1
        self.event("tokenize", count=n)
        return n

    def call_model(self) -> dict:
        room_budget = self.budget["output_tokens"] - self.m["completion_tokens"]
        if room_budget <= 0:
            raise Budget("budget_output_tokens")
        # next prompt ≈ last prompt + last completion + what was appended since (≈ 2 characters per token for Hungarian
        # text, JSON and code) + margin. Near the end of the window the server's own count replaces the estimate, so
        # no candidate loses the last part of its context to a rough guess.
        est_prompt = self.m["last_prompt_tokens"] + self._pending_chars // 2 + 1_024
        room_ctx = self.a.max_context - est_prompt if self.m["last_prompt_tokens"] else 10**9
        if room_ctx < PER_CALL_MAX_TOKENS:
            n = self.count_prompt_tokens()
            if n is not None:
                room_ctx = self.a.max_context - n - CONTEXT_MARGIN
        max_tokens = min(PER_CALL_MAX_TOKENS, room_budget, room_ctx)
        if max_tokens < MIN_CALL_TOKENS:
            raise Budget("context_exhausted" if room_ctx < room_budget else "budget_output_tokens")
        body = {"model": self.a.model, "messages": self.messages, "tools": TOOLS, "tool_choice": "auto",
                "max_tokens": max_tokens, **self.profile["sampling"]}
        if self.profile.get("chat_template_kwargs"):
            body["chat_template_kwargs"] = self.profile["chat_template_kwargs"]
        self.event("request", n_messages=len(self.messages), max_tokens=max_tokens)
        self._pending_chars = 0
        data = json.dumps(body).encode()
        resized = False
        for attempt in range(4):
            if self.remaining_wall() <= 0:
                raise Budget("budget_wall")
            t0 = time.monotonic()
            try:
                req = urllib.request.Request(self.a.url.rstrip("/") + "/chat/completions", data=data,
                                             headers={"Content-Type": "application/json"})
                # the wall limit is hard: a call still running when it is reached is abandoned (the response is
                # non-streaming, so the socket timeout is the deadline; the server aborts on disconnect)
                with urllib.request.urlopen(req, timeout=max(1.0, min(self.a.request_timeout,
                                                                      self.remaining_wall()))) as r:
                    resp = json.loads(r.read())
                dt = time.monotonic() - t0
                self.m["model_seconds"] += dt
                return {"resp": resp, "seconds": dt}
            except urllib.error.HTTPError as e:
                dt = time.monotonic() - t0
                self.m["model_seconds"] += dt
                detail = e.read().decode(errors="replace")[:2000]
                self.event("api_error", status=e.code, detail=detail)
                if e.code == 400 and ("context" in detail.lower() or "max_tokens" in detail.lower()
                                      or "maximum" in detail.lower()):
                    # the estimate was too low: size the call from the server's count once, then give up
                    n = None if resized else self.count_prompt_tokens()
                    room = self.a.max_context - n - CONTEXT_MARGIN if n is not None else 0
                    if MIN_CALL_TOKENS <= room < body["max_tokens"]:
                        resized = True
                        body["max_tokens"] = room
                        data = json.dumps(body).encode()
                        self.event("request_resized", max_tokens=room)
                        continue
                    raise Budget("context_exhausted")
                if e.code < 500:
                    raise Budget(f"api_error_{e.code}")
            except (OSError, http.client.HTTPException, ValueError) as e:  # timeout, reset, cut or garbled reply
                self.m["model_seconds"] += time.monotonic() - t0
                if self.remaining_wall() <= 0:
                    self.event("abandoned_call", detail=repr(e)[:300])
                    raise Budget("budget_wall")
                self.event("api_error", detail=repr(e)[:500])
            self.m["api_retries"] += 1
            time.sleep(max(0.0, min(10 * (attempt + 1), self.remaining_wall())))
        raise Budget("api_unavailable")

    # -- tools ---------------------------------------------------------------------------------------------------------
    def run_tool(self, sb: Sandbox, name: str, args: dict) -> tuple[str, bool]:
        """Returns (text shown to the model, finished)."""
        if name == "finish":
            return "ok", True
        t0 = time.monotonic()
        try:
            if name == "bash":
                to = int(args.get("timeout_s") or BASH_DEFAULT_TIMEOUT)
                to = max(1, min(to, BASH_MAX_TIMEOUT))
                cut = self.remaining_wall() < to          # the wall limit ends the command first
                r = sb.exec(str(args["command"]), timeout_s=max(1, int(min(to, self.remaining_wall()))))
                text = (r.stdout + (("\n[stderr]\n" + r.stderr) if r.stderr else ""))
                tail = ((f"\n[stopped: the time limit of the task was reached]" if cut else
                         f"\n[timed out after {to} s]") if r.timed_out else f"\n[exit code {r.rc}]")
                return truncate(text) + tail, False
            if name in ("read_file", "write_file", "str_replace"):
                r = sb.exec("python3 -I -c " + shlex_quote(FILE_TOOL), timeout_s=60,
                            stdin=json.dumps({"op": name, **args}))
                return truncate(r.stdout or r.stderr or "(no output)"), False
            return f"ERROR: unknown tool {name!r}. Available: bash, read_file, write_file, str_replace, finish.", False
        finally:
            self.m["tool_seconds"] += time.monotonic() - t0

    def note_call(self, name: str, args: dict) -> None:
        key = name + "\x00" + json.dumps(args, sort_keys=True, ensure_ascii=False)
        h = hashlib.sha1(key.encode()).hexdigest()
        if h in self._seen_calls:
            self.m["repeated_tool_calls"] += 1
        self._seen_calls.add(h)
        self._consecutive = self._consecutive + 1 if h == self._last_call else 1
        self._last_call = h
        self.m["max_consecutive_identical"] = max(self.m["max_consecutive_identical"], self._consecutive)
        self.tool_counts[name] = self.tool_counts.get(name, 0) + 1

    # -- loop ----------------------------------------------------------------------------------------------------------
    def loop(self, sb: Sandbox) -> tuple[str, str | None]:
        self.messages = [{"role": "system", "content": self.system}, {"role": "user", "content": self.brief}]
        self.event("start", system=self.system, brief=self.brief)
        self._deadline = time.monotonic() + self.budget["wall_s"]
        no_tool = 0
        while True:
            if self.m["steps"] >= self.budget["steps"]:
                raise Budget("budget_steps")
            if self.remaining_wall() <= 0:
                raise Budget("budget_wall")
            out = self.call_model()
            self.m["steps"] += 1
            resp = out["resp"]
            u = resp.get("usage") or {}
            if not u:
                self.m["usage_missing"] += 1
            pt, ct = int(u.get("prompt_tokens") or 0), int(u.get("completion_tokens") or 0)
            self.m["prompt_tokens"] += pt
            self.m["completion_tokens"] += ct
            self.m["last_prompt_tokens"] = pt + ct
            for key, val in (("reasoning_tokens", (u.get("completion_tokens_details") or {}).get("reasoning_tokens")),
                             ("cached_tokens", (u.get("prompt_tokens_details") or {}).get("cached_tokens"))):
                if val is not None:
                    self._reported[key] = True
                    self.m[key] += int(val)
            choice = resp["choices"][0]
            msg = choice["message"]
            if choice.get("finish_reason") == "length":
                self.m["length_truncations"] += 1
            # vLLM renamed the field (reasoning_content → reasoning) and reads back only the name it writes; the other
            # name is dropped without an error. So the reasoning returns under the name it arrived with, and
            # preflight.py checks that the template renders it.
            rfield = next((k for k in ("reasoning", "reasoning_content") if msg.get(k)), None)
            reasoning = msg.get(rfield) if rfield else None
            content = msg.get("content") or ""
            calls = msg.get("tool_calls") or []
            for i, c in enumerate(calls):
                c.setdefault("id", f"call_{self.m['steps']}_{i}")
                if not isinstance(c.get("function"), dict):
                    c["function"] = {}
            self.m["reasoning_chars"] += len(reasoning or "")
            self.m["content_chars"] += len(content)
            self.event("response", seconds=round(out["seconds"], 3), usage=u, finish_reason=choice.get("finish_reason"),
                       reasoning=reasoning, reasoning_field=rfield, content=content, tool_calls=calls)
            am = {"role": "assistant", "content": content}
            if reasoning and self.profile.get("send_back_reasoning"):
                am[rfield] = reasoning
                self.reasoning_field = rfield
            if calls:
                am["tool_calls"] = [{"id": c["id"], "type": "function", "function": c["function"]} for c in calls]
            self.messages.append(am)

            if not calls:
                no_tool += 1
                self.m["no_tool_turns"] += 1
                if "<tool_call>" in content or "<function=" in content:
                    self.m["parser_failures"] += 1
                elif reasoning and ("<tool_call>" in reasoning or "<function=" in reasoning):
                    self.m["tool_markup_in_reasoning"] += 1
                if no_tool >= MAX_NO_TOOL_TURNS:
                    raise Budget("stalled")
                self.messages.append({"role": "user", "content": NUDGE})
                self._pending_chars += len(NUDGE)
                continue
            no_tool = 0

            finished_summary = None
            for c in calls:
                self.m["tool_calls"] += 1
                name = c["function"].get("name", "")
                raw = c["function"].get("arguments") or "{}"
                try:
                    args = json.loads(raw) if isinstance(raw, str) else dict(raw)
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
                    self.m["invalid_tool_calls"] += 1
                    result = f"ERROR: invalid tool call: {e}"
                    self.event("tool", name=name, raw=str(raw)[:4000], invalid=True, result=result)
                    self.messages.append({"role": "tool", "tool_call_id": c["id"], "content": result})
                    self._pending_chars += len(result)
                    continue
                self.note_call(name, args)
                text, done = self.run_tool(sb, name, args)
                self.event("tool", name=name, args=args, result=text)
                self.messages.append({"role": "tool", "tool_call_id": c["id"], "content": text})
                self._pending_chars += len(text)
                if done:
                    finished_summary = str(args.get("summary", ""))
                    break  # nothing runs after finish, whatever else the same reply asked for
            if finished_summary is not None:
                return "finished", finished_summary

    def execute(self) -> dict:
        self.prepare()
        started = now()
        t0 = time.monotonic()
        status, summary = "error", None
        try:
            with Sandbox(self.dir / "work", mounts={self.dir / "input": "/work/input"},
                         name=f"lhat-run-{self.run_id}") as sb:
                try:
                    status, summary = self.loop(sb)
                except Budget as b:
                    status = b.reason
                    self.event("end", reason=b.reason)
                except SandboxDied as e:
                    status = "sandbox_died"
                    self.event("end", reason=status, detail=str(e))
        except BaseException as e:  # harness failure or interruption, not a model result: recorded and surfaced
            status = ("interrupted" if isinstance(e, (KeyboardInterrupt, SystemExit))
                      else f"harness_error: {type(e).__name__}: {e}")
            try:
                self.event("harness_error", detail=repr(e)[:2000])
            except Exception:
                pass
            raise
        finally:
            # run.json is written whatever happens to the other files: a run without it does not exist for the table
            wall = time.monotonic() - t0
            notes: dict = {}
            try:
                (self.dir / "messages.json").write_text(json.dumps(self.messages, ensure_ascii=False, indent=1))
            except Exception as e:
                notes["messages_error"] = repr(e)[:300]
            try:
                left_out = workspace.pack(self.dir / "work", self.dir / "work.tar.gz")
                if left_out:
                    notes["workspace_left_out"] = left_out
            except Exception as e:
                notes["workspace_error"] = repr(e)[:300]
            metrics = {k: v for k, v in self.m.items() if k != "last_prompt_tokens"}
            for key, seen in self._reported.items():
                if not seen:
                    metrics[key] = None      # not reported by this server; 0 would read as "none used"
            rec = {
                "run_id": self.run_id, "harness_version": HARNESS_VERSION, "task": self.task["id"],
                "candidate": {"model": self.a.model, "url": self.a.url, "profile": self.a.profile,
                              "profile_settings": self.profile, "max_context": self.a.max_context,
                              "serving_note": self.a.serving_note, "reasoning_field": self.reasoning_field},
                "seed": self.seed, "budget": self.budget, "sandbox_image": image_id(),
                "started": started, "ended": now(), "status": status, "finish_summary": summary,
                "budget_exhausted": status not in ("finished",), "infrastructure_failure": is_infra(status),
                "notes": notes,
                "metrics": {**metrics, "tool_counts": self.tool_counts, "wall_seconds": round(wall, 1),
                            "model_seconds": round(self.m["model_seconds"], 1),
                            "tool_seconds": round(self.m["tool_seconds"], 1)},
            }
            (self.dir / "run.json").write_text(json.dumps(rec, ensure_ascii=False, indent=1))
            self.log.close()
        return rec


def shlex_quote(s: str) -> str:
    import shlex
    return shlex.quote(s)


def main() -> None:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--task", required=True, help="task directory (with task.json, brief.md, generator.py)")
    ap.add_argument("--url", required=True, help="OpenAI-compatible base URL, e.g. http://localhost:8000/v1")
    ap.add_argument("--model", required=True)
    ap.add_argument("--profile", required=True, help="key in harness/profiles.json")
    ap.add_argument("--max-context", type=int, required=True, help="the server's --max-model-len")
    ap.add_argument("--runs-dir", default="runs")
    ap.add_argument("--run-id")
    ap.add_argument("--seed", type=int, help="override the task's visible seed (smoke tests only)")
    ap.add_argument("--max-steps", type=int)
    ap.add_argument("--max-wall-s", type=int)
    ap.add_argument("--max-output-tokens", type=int)
    ap.add_argument("--request-timeout", type=int, default=3600)
    ap.add_argument("--serving-note", default="", help="free text: image, engine flags, MTP, quantisation")
    a = ap.parse_args()

    def stop(signum, _frame):  # a closed terminal or a kill still ends with run.json and without a container
        raise SystemExit(128 + signum)

    for sig in (signal.SIGTERM, signal.SIGHUP):
        signal.signal(sig, stop)
    rec = Run(a).execute()
    print(json.dumps({k: rec[k] for k in ("run_id", "task", "status")} | {"metrics": rec["metrics"]},
                     ensure_ascii=False))


if __name__ == "__main__":
    main()
