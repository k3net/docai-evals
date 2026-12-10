#!/usr/bin/env python3
"""Run the hu-morph-minimal-pairs suite against an OpenAI-compatible (vLLM) endpoint.

Every pair is scored as two plain sentences (correct and wrong). Both are tokenized with the server's /tokenize, the
shorter token list is padded at the end to the length of the longer one, and both are sent as token-id prompts to
/v1/completions with prompt_logprobs. The padding never enters the score (the scorer stops at the sentence's own last
token); it only makes the two requests the same length, because vLLM picks kernels by token count and two prompts of
different length can get different numerics even on their shared prefix (hu-vowel-harmony-wug, 2026-12-09).
Without /tokenize the runner falls back to text prompts (no padding) and records it.

Always run with --c 1: parallel requests land in different batches, and the kernels are not batch-invariant.

    python3 tools/run_pairs.py --url http://HOST:PORT/v1 --model NAME --out RUNDIR [--c 1] [--limit N] [--no-pad]

Resumable: finished keys are skipped. Standard library only.
"""
from __future__ import annotations

import argparse
import concurrent.futures as cf
import datetime as dt
import hashlib
import json
import os
import threading
import time
import urllib.error
import urllib.request

SUITE = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
ITEMS = os.path.join(SUITE, "items", "pairs-v1.0.jsonl")
VERSION = "1.0"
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


def fingerprint() -> str:
    """Hash of what shapes the requests: the item file and this runner. The scorer is left out on purpose."""
    h = hashlib.sha256()
    for p in (ITEMS, os.path.abspath(__file__)):
        h.update(os.path.basename(p).encode()); h.update(open(p, "rb").read())
    return h.hexdigest()[:16]


def prompt_lps(base: str, model: str, prompt) -> tuple[list, list]:
    """Decoded tokens and log-probabilities of every prompt position (None for the first)."""
    d = post(base + "/completions", {"model": model, "prompt": prompt, "max_tokens": 1, "temperature": 0,
                                     "prompt_logprobs": 0})
    toks, lps = [], []
    for e in d["choices"][0]["prompt_logprobs"]:
        if not e:
            toks.append(None); lps.append(None)
            continue
        (tid, v), = list(e.items())[:1]
        toks.append(v.get("decoded_token", tid)); lps.append(v["logprob"])
    return toks, lps


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--url", required=True, help="the OpenAI base, ending in /v1")
    ap.add_argument("--model", required=True); ap.add_argument("--out", required=True)
    ap.add_argument("--c", type=int, default=1)
    ap.add_argument("--limit", type=int, default=0, help="smoke test: only the first N words")
    ap.add_argument("--no-pad", action="store_true", help="send text prompts without padding (the pilot's mode)")
    a = ap.parse_args()
    base = a.url.rstrip("/")
    root = base[:-3] if base.endswith("/v1") else base
    items = [json.loads(l) for l in open(ITEMS, encoding="utf-8") if l.strip()]
    if a.limit:
        items = items[: a.limit]
    os.makedirs(a.out, exist_ok=True)
    models = json.load(urllib.request.urlopen(base + "/models", timeout=30))
    pad_id = None
    if not a.no_pad:
        try:
            pad_id = post(root + "/tokenize", {"model": a.model, "prompt": "\n"})["tokens"][-1]
        except (RuntimeError, KeyError, IndexError) as e:
            print(f"FIGYELEM: /tokenize nem érhető el ({e}), kitöltés nélkül megy", flush=True)
    meta_fn = os.path.join(a.out, "meta.json")
    meta: dict = json.load(open(meta_fn)) if os.path.exists(meta_fn) else {"runs": []}
    fp = fingerprint()
    if meta.get("fingerprint") and meta["fingerprint"] != fp:
        raise SystemExit(f"a futás korábbi része más ujjlenyomattal készült ({meta['fingerprint']} -> {fp})")
    meta.update({"suite": "hu-morph-minimal-pairs", "suite_version": VERSION, "fingerprint": fp, "url": a.url,
                 "model": a.model, "server_models": models.get("data"), "n_items": len(items),
                 "padding": {"token_id": pad_id} if pad_id is not None else None})
    run = {"start": dt.datetime.now().isoformat(timespec="seconds"), "c": a.c, "limit": a.limit}
    meta["runs"].append(run)
    json.dump(meta, open(meta_fn, "w"), ensure_ascii=False, indent=1)

    fn = os.path.join(a.out, "logprob.jsonl")
    done = set()
    if os.path.exists(fn):
        for l in open(fn, encoding="utf-8"):
            try:
                r = json.loads(l)
            except json.JSONDecodeError:
                continue
            if "error" not in r:
                done.add(r["key"])
    jobs = [(c["id"], i, p) for c in items for i, p in enumerate(c["pairs"]) if f"{c['id']}|{i}" not in done]

    def job(j):
        item, i, p = j
        key = f"{item}|{i}"
        rec: dict = {"key": key, "item": item, "pair": i}
        try:
            if pad_id is None:
                for alt in ("good", "bad"):
                    toks, lps = prompt_lps(base, a.model, p[alt + "_text"])
                    rec[alt] = {"toks": toks, "lps": lps, "n": len(lps)}
            else:
                ids = {alt: post(root + "/tokenize", {"model": a.model, "prompt": p[alt + "_text"]})["tokens"]
                       for alt in ("good", "bad")}
                n = max(len(v) for v in ids.values())
                for alt in ("good", "bad"):
                    padded = ids[alt] + [pad_id] * (n - len(ids[alt]))
                    toks, lps = prompt_lps(base, a.model, padded)
                    rec[alt] = {"ids": ids[alt], "toks": toks, "lps": lps, "n": len(ids[alt])}
            ok = "ok"
        except (RuntimeError, KeyError, ValueError) as e:
            rec["error"] = str(e)
            ok = "error"
        with LOCK, open(fn, "a", encoding="utf-8") as f:
            f.write(json.dumps(rec, ensure_ascii=False) + "\n")
        return ok

    t0 = time.time()
    n = {"ok": 0, "error": 0}
    print(f"{dt.datetime.now():%H:%M:%S} {a.model}: {len(jobs)} pár (kész: {len(done)}), kitöltés: {pad_id is not None}",
          flush=True)
    with cf.ThreadPoolExecutor(a.c) as ex:
        for k, r in enumerate(ex.map(job, jobs)):
            n[r] += 1
            if (k + 1) % 250 == 0:
                el = time.time() - t0
                eta = dt.datetime.now() + dt.timedelta(seconds=el / (k + 1) * (len(jobs) - k - 1))
                print(f"{dt.datetime.now():%H:%M:%S} {k + 1}/{len(jobs)} {n} vége kb. {eta:%H:%M}", flush=True)
    print(f"{dt.datetime.now():%H:%M:%S} KÉSZ: {n}, {time.time() - t0:.0f} s", flush=True)
    run.update({"end": dt.datetime.now().isoformat(timespec="seconds"), "result": n})
    json.dump(meta, open(meta_fn, "w"), ensure_ascii=False, indent=1)
    raise SystemExit(0 if n["error"] == 0 else 2)


if __name__ == "__main__":
    main()
