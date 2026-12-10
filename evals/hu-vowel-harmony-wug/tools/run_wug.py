#!/usr/bin/env python3
"""Run the hu-vowel-harmony-wug suite against an OpenAI-compatible (vLLM) endpoint.

Three modes, all resumable (finished keys are skipped):
  logprob  every context is scored twice as plain text (back and front suffix) with /v1/completions and
           prompt_logprobs (echo as fallback); the scorer turns the two log-probabilities into P(back).
  gen      the oldH wug contexts, the real words and the homonym items are asked as a fill-in-the-blank chat
           question with the profile's sampling (thinking off by default); one sample per context. The case is not
           named, as in the human questionnaire (the model has to infer it from the sentence).
  genx     the same with the case named ("részes esetű alakja"); the suffix itself is never shown.

  python3 tools/run_wug.py --url http://HOST:PORT/v1 --model NAME --profile qwen36-nothink --out RUNDIR \
      [--modes logprob,gen] [--c 4] [--stop-at 16:45] [--limit N]
"""
from __future__ import annotations

import argparse
import concurrent.futures as cf
import datetime as dt
import hashlib
import json
import os
import sys
import threading
import time
import urllib.error
import urllib.request

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import wug_lib as W  # noqa: E402

LOCK = threading.Lock()


def post(url: str, body: dict, timeout: int = 120) -> dict:
    req = urllib.request.Request(url, data=json.dumps(body).encode(), headers={"Content-Type": "application/json"})
    last = None
    for i in range(4):
        try:
            with urllib.request.urlopen(req, timeout=timeout) as f:
                return json.load(f)
        except urllib.error.HTTPError as e:
            last = f"HTTP {e.code}: {e.read().decode(errors='replace')[:300]}"
            if e.code < 500:
                break
        except Exception as e:  # noqa: BLE001
            last = repr(e)[:300]
        time.sleep(2 * (i + 1))
    raise RuntimeError(last)


def done_keys(fn: str) -> set:
    if not os.path.exists(fn):
        return set()
    out = set()
    for l in open(fn, encoding="utf-8"):
        try:
            r = json.loads(l)
        except json.JSONDecodeError:
            continue
        if "error" not in r:
            out.add(r["key"])
    return out


def append(fn: str, rec: dict):
    with LOCK, open(fn, "a", encoding="utf-8") as f:
        f.write(json.dumps(rec, ensure_ascii=False) + "\n")


def score_text(base: str, model: str, text: str, state: dict) -> dict:
    """Token strings and log-probabilities of the prompt. prompt_logprobs first, echo if the server refuses it."""
    if state.get("mod") != "echo":
        try:
            d = post(base + "/completions", {"model": model, "prompt": text, "max_tokens": 1, "temperature": 0,
                                             "prompt_logprobs": 0})
            pl = d["choices"][0].get("prompt_logprobs")
            if pl:
                toks, lps = [], []
                for e in pl:
                    if not e:
                        continue
                    (tid, v), = list(e.items())[:1]
                    toks.append(v.get("decoded_token", tid)); lps.append(v["logprob"])
                state["mod"] = "prompt_logprobs"
                return {"toks": toks, "lps": lps, "via": "prompt_logprobs"}
        except RuntimeError as e:
            if state.get("mod") == "prompt_logprobs":
                raise
            state["err_pl"] = str(e)
        state["mod"] = "echo"
    d = post(base + "/completions", {"model": model, "prompt": text, "max_tokens": 1, "temperature": 0, "echo": True,
                                     "logprobs": 0})
    lp = d["choices"][0]["logprobs"]
    toks, lps = lp["tokens"][:-1], lp["token_logprobs"][:-1]  # the last one is the generated token
    keep = [i for i, v in enumerate(lps) if v is not None]
    return {"toks": [toks[i] for i in keep], "lps": [lps[i] for i in keep], "via": "echo"}


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--url", required=True); ap.add_argument("--model", required=True)
    ap.add_argument("--profile", required=True); ap.add_argument("--out", required=True)
    ap.add_argument("--modes", default="logprob,gen,genx"); ap.add_argument("--c", type=int, default=4)
    ap.add_argument("--stop-at", default="", help="HH:MM local time: no new request after this")
    ap.add_argument("--limit", type=int, default=0, help="smoke test: only the first N contexts per mode")
    a = ap.parse_args()
    base = a.url.rstrip("/")
    prof = json.load(open(os.path.join(W.SUITE, "tools", "profiles.json"), encoding="utf-8"))[a.profile]
    os.makedirs(a.out, exist_ok=True)
    stop = None
    if a.stop_at:
        h, m = map(int, a.stop_at.split(":"))
        stop = dt.datetime.now().replace(hour=h, minute=m, second=0, microsecond=0)
    ctx = W.contexts()
    models = json.load(urllib.request.urlopen(base + "/models", timeout=30))
    meta_fn = os.path.join(a.out, "meta.json")
    meta = json.load(open(meta_fn)) if os.path.exists(meta_fn) else {"runs": []}
    fp = W.fingerprint()
    if meta.get("fingerprint") and meta["fingerprint"] != fp:
        print(f"FIGYELEM: a futás korábbi része más ujjlenyomattal készült ({meta['fingerprint']} -> {fp}); "
              "ellenőrizd, hogy a tételek és a promptok nem változtak", flush=True)
    meta.update({"suite": "hu-vowel-harmony-wug", "suite_version": W.VERSION, "fingerprint": fp,
                 "url": a.url, "model": a.model, "profile": a.profile, "profile_def": prof,
                 "server_models": models.get("data"), "n_contexts": len(ctx)})
    run = {"start": dt.datetime.now().isoformat(timespec="seconds"), "modes": a.modes, "c": a.c, "limit": a.limit,
           "fingerprint": fp}
    meta["runs"].append(run)
    json.dump(meta, open(meta_fn, "w"), ensure_ascii=False, indent=1)

    def late() -> bool:
        return stop is not None and dt.datetime.now() >= stop

    state: dict = {}
    for mode in a.modes.split(","):
        fn = os.path.join(a.out, f"{mode}.jsonl")
        kesz = done_keys(fn)
        if mode == "logprob":
            jobs = [(c, alt, txt) for c in ctx for alt, txt in W.alternatives(c).items()]
            if a.limit:
                jobs = jobs[: 2 * a.limit]
            jobs = [j for j in jobs if f"{j[0]['id']}|{j[1]}" not in kesz]

            def job(j):
                if late():
                    return "late"
                c, alt, txt = j
                key = f"{c['id']}|{alt}"
                try:
                    r = score_text(base, a.model, txt, state)
                    append(fn, {"key": key, "id": c["id"], "alt": alt, **r})
                except RuntimeError as e:
                    append(fn, {"key": key, "id": c["id"], "alt": alt, "error": str(e)})
                    return "error"
                return "ok"
        else:
            jobs = [c for c in ctx if c["gen"]]
            if a.limit:
                jobs = jobs[: a.limit]
            jobs = [c for c in jobs if c["id"] not in kesz]

            def job(c):
                if late():
                    return "late"
                prompt = W.gen_prompt(c, mode == "genx")
                body = {"model": a.model, "messages": [{"role": "user", "content": prompt}],
                        "max_tokens": prof.get("max_tokens", 32), **prof["sampling"],
                        "seed": int(hashlib.sha1(c["id"].encode()).hexdigest()[:8], 16)}
                if prof.get("chat_template_kwargs") is not None:
                    body["chat_template_kwargs"] = prof["chat_template_kwargs"]
                try:
                    d = post(base + "/chat/completions", body, timeout=300)
                    ch = d["choices"][0]
                    msg = ch["message"]
                    append(fn, {"key": c["id"], "id": c["id"], "prompt_sha": hashlib.sha256(prompt.encode()).hexdigest()[:16],
                                "content": msg.get("content"),
                                "reasoning": msg.get("reasoning") or msg.get("reasoning_content"),
                                "finish_reason": ch.get("finish_reason"), "usage": d.get("usage"),
                                "answer": W.parse_answer(msg.get("content") or "", c)})
                except RuntimeError as e:
                    append(fn, {"key": c["id"], "id": c["id"], "error": str(e)})
                    return "error"
                return "ok"
        t0 = time.time()
        n = {"ok": 0, "error": 0, "late": 0}
        print(f"{dt.datetime.now():%H:%M:%S} {mode}: {len(jobs)} request (kész: {len(kesz)})", flush=True)
        with cf.ThreadPoolExecutor(a.c) as ex:
            for i, r in enumerate(ex.map(job, jobs)):
                n[r] += 1
                if (i + 1) % 200 == 0:
                    el = time.time() - t0
                    eta = dt.datetime.now() + dt.timedelta(seconds=el / (i + 1) * (len(jobs) - i - 1))
                    print(f"{dt.datetime.now():%H:%M:%S} {mode}: {i + 1}/{len(jobs)} {n} vége kb. {eta:%H:%M}", flush=True)
        print(f"{dt.datetime.now():%H:%M:%S} {mode} KÉSZ: {n}, {time.time() - t0:.0f} s"
              + (f", logprob-út: {state.get('mod')}" if mode == "logprob" else ""), flush=True)
        run[mode] = n
    run["end"] = dt.datetime.now().isoformat(timespec="seconds")
    json.dump(meta, open(meta_fn, "w"), ensure_ascii=False, indent=1)


if __name__ == "__main__":
    main()
