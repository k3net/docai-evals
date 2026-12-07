#!/usr/bin/env python3
"""Pre-flight checks against a candidate endpoint, before any scored run. The result goes into the experiment record.

    python3 harness/preflight.py --url http://localhost:8000/v1 --model qwen4-35b-a3b-fp8 --profile qwen4 --out preflight.json

1. Tool calling: the model is asked to call `bash` with `echo ok`; the engine's parser must return a structured call.
2. Reasoning is returned separately (reasoning_content / reasoning), so the harness can log it and send it back.
3. Reasoning sent back is actually rendered: the prompt is tokenized (vLLM /tokenize) with and without an earlier
   assistant turn's reasoning, under the field name the server itself returned (the name agent.py sends it back
   with). Equal token counts mean the engine or the chat template drops it, whatever the profile says. Checked twice:
   inside a tool loop, and again after a later user message (the turn the loop's reminder creates), which only a
   template that preserves thinking keeps.
4. Determinism probe: the same short request twice at the profile's sampling; informational only.

The verdict is "ok" only if 1 and 2 hold and, for a profile that sends reasoning back, 3 holds as well.
"""
from __future__ import annotations

import argparse
import json
import sys
import urllib.request
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
from agent import TOOLS  # noqa: E402


def post(url: str, body: dict, timeout: int = 600) -> dict:
    req = urllib.request.Request(url, data=json.dumps(body).encode(), headers={"Content-Type": "application/json"})
    with urllib.request.urlopen(req, timeout=timeout) as r:
        return json.loads(r.read())


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--url", required=True)
    ap.add_argument("--model", required=True)
    ap.add_argument("--profile", required=True)
    ap.add_argument("--out", required=True)
    a = ap.parse_args()
    prof = json.loads((HERE / "profiles.json").read_text())[a.profile]
    base = a.url.rstrip("/")
    res: dict = {"model": a.model, "profile": a.profile}

    msgs = [{"role": "system", "content": "You are in a sandbox. Use the tools."},
            {"role": "user", "content": "Run the shell command `echo ok` with the bash tool. Do nothing else."}]
    body = {"model": a.model, "messages": msgs, "tools": TOOLS, "tool_choice": "auto", "max_tokens": 4096,
            **prof["sampling"], **({"chat_template_kwargs": prof["chat_template_kwargs"]}
                                   if prof.get("chat_template_kwargs") else {})}
    r = post(base + "/chat/completions", body)
    m = r["choices"][0]["message"]
    calls = m.get("tool_calls") or []
    rfield = next((k for k in ("reasoning", "reasoning_content") if m.get(k)), None)
    reasoning = m.get(rfield) if rfield else ""
    res["reasoning_field"] = rfield
    res["tool_call_parsed"] = bool(calls) and calls[0]["function"]["name"] == "bash"
    res["tool_call"] = calls[0]["function"] if calls else None
    res["content_if_no_call"] = None if calls else (m.get("content") or "")[:500]
    res["reasoning_returned"] = bool(reasoning)
    res["reasoning_chars"] = len(reasoning)

    # 3. does the prompt keep an earlier turn's reasoning? Compare prompt token counts via /tokenize.
    root = base[:-3] if base.endswith("/v1") else base
    hist = msgs + [{"role": "assistant", "content": "", "tool_calls": [
        {"id": "call_0", "type": "function", "function": {"name": "bash", "arguments": "{\"command\": \"echo ok\"}"}}]},
        {"role": "tool", "tool_call_id": "call_0", "content": "ok\n[exit code 0]"}]
    later = [{"role": "assistant", "content": "Done."}, {"role": "user", "content": "Run it once more."}]
    text = "I will run echo ok with the bash tool because the user asked for it. " * 5
    kw = {"chat_template_kwargs": prof.get("chat_template_kwargs") or {}, "tools": TOOLS, "add_generation_prompt": True}

    def count(field: str | None, tail: list) -> int:
        h = [dict(x) for x in hist]
        if field:
            h[2][field] = text
        return post(root + "/tokenize", {"model": a.model, "messages": h + tail, **kw})["count"]

    try:
        res["tokenize"] = {
            "in_tool_loop": {f or "none": count(f, []) for f in (None, "reasoning", "reasoning_content")},
            "after_user_turn": {f or "none": count(f, later) for f in (None, "reasoning", "reasoning_content")}}
        t = res["tokenize"]
        res["reasoning_kept_in_history"] = bool(rfield) and t["in_tool_loop"][rfield] > t["in_tool_loop"]["none"]
        res["reasoning_kept_after_user_turn"] = (bool(rfield)
                                                 and t["after_user_turn"][rfield] > t["after_user_turn"]["none"])
    except Exception as e:  # /tokenize may be disabled; then this is unknown, and a profile that relies on it fails
        res["reasoning_kept_in_history"] = res["reasoning_kept_after_user_turn"] = None
        res["tokenize_error"] = repr(e)[:300]

    # 4. two identical requests
    short = {"model": a.model, "messages": [{"role": "user", "content": "Name three prime numbers above 100."}],
             "max_tokens": 2048, **prof["sampling"],
             **({"chat_template_kwargs": prof["chat_template_kwargs"]} if prof.get("chat_template_kwargs") else {})}
    o1 = post(base + "/chat/completions", short)["choices"][0]["message"].get("content")
    o2 = post(base + "/chat/completions", short)["choices"][0]["message"].get("content")
    res["identical_repeat"] = o1 == o2

    problems = []
    if not res["tool_call_parsed"]:
        problems.append("no structured tool call")
    if not res["reasoning_returned"]:
        problems.append("no separate reasoning in the response")
    if prof.get("send_back_reasoning"):
        if res["reasoning_kept_in_history"] is not True:
            problems.append("reasoning sent back is not rendered into the prompt (or /tokenize is unavailable)")
        if (prof.get("chat_template_kwargs") or {}).get("preserve_thinking") and \
                res["reasoning_kept_after_user_turn"] is not True:
            problems.append("preserve_thinking is set but reasoning is dropped after a later user message")
    ok = not problems
    res["problems"] = problems
    res["verdict"] = "ok" if ok else "NOT READY"
    Path(a.out).write_text(json.dumps(res, ensure_ascii=False, indent=1))
    print(json.dumps(res, ensure_ascii=False, indent=1))
    sys.exit(0 if ok else 1)


if __name__ == "__main__":
    main()
