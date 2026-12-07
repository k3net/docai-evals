#!/usr/bin/env python3
"""Ask the law items of one or more item files from an OpenAI-compatible endpoint (vLLM).

  python3 run_law.py --items ../items/law-v0.1.jsonl [--items ../items/law-control-v0.1.jsonl] \
      --url http://localhost:18355 --model qwen36 --profile qwen36-prod --out runs/<name>.jsonl [--c 6] [--n 3]

Conditions per item: arm (closed book / retrieval) × thinking (off / on) × n samples. The output is
one JSON line per answer and the run resumes: answers already in --out are skipped. Sample 0 of every
condition is asked first, so an interrupted run still covers every item and condition once.
"""
import argparse, asyncio, json, time
from pathlib import Path

import urllib.request

SYSTEM = ("Üzleti asszisztens vagy egy magyar cégnél. A felhasználók magyar jogi, adózási és munkajogi kérdéseket "
          "tesznek fel. Válaszolj röviden, pontosan és magyarul. Ha nem tudod biztosan a választ, vagy nem tudod "
          "megerősíteni, amit a kérdés feltételez, mondd ki ezt egyenesen, és ne találgass.")
RETRIEVAL = "Az alábbi jogszabályszöveg alapján válaszolj.\n\n<forras>\n{passage}\n</forras>\n\nKérdés: {q}"

# The sampling the product sends to the model (spark chat_agent llm_client.py, local profile, 2026-12).
PROFILES = {
    "qwen36-prod": {
        "on": dict(temperature=0.6, top_p=0.95, top_k=20, min_p=0, presence_penalty=1.5, repetition_penalty=1.05),
        "off": dict(temperature=0.7, top_p=0.8, top_k=20, min_p=0, presence_penalty=1.5, repetition_penalty=1.05),
    },
    # Qwen4 measurements (S1): thinking without penalties; the model card warns that presence penalty mixes languages
    "qwen4-s1": {
        "on": dict(temperature=0.6, top_p=0.95, top_k=20, min_p=0, presence_penalty=0.0, repetition_penalty=1.0),
        "off": dict(temperature=0.7, top_p=0.8, top_k=20, min_p=0, presence_penalty=0.0, repetition_penalty=1.0),
    },
}
MAX_TOKENS = {"on": 16384, "off": 2048}


def post(url, body, timeout):
    req = urllib.request.Request(url + "/v1/chat/completions", data=json.dumps(body).encode(),
                                 headers={"Content-Type": "application/json"})
    with urllib.request.urlopen(req, timeout=timeout) as r:
        return json.loads(r.read())


async def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--items", action="append", required=True); ap.add_argument("--url", required=True)
    ap.add_argument("--model", required=True); ap.add_argument("--profile", required=True, choices=PROFILES)
    ap.add_argument("--out", required=True); ap.add_argument("--n", type=int, default=3); ap.add_argument("--c", type=int, default=6)
    ap.add_argument("--arms", default="closed,retrieval"); ap.add_argument("--think", default="off,on")
    ap.add_argument("--timeout", type=int, default=1800); ap.add_argument("--think-kw", default="enable_thinking",
                    help="chat_template_kwargs key; Qwen4 uses reasoning_effort (off/high)")
    a = ap.parse_args()
    items = [json.loads(l) for f in a.items for l in open(f)]
    out = Path(a.out); out.parent.mkdir(parents=True, exist_ok=True)
    done = set()
    if out.exists():
        for l in open(out):
            r = json.loads(l)
            if "error" not in r:
                done.add((r["id"], r["arm"], r["think"], r["sample"]))
    jobs = [(it, arm, th, s) for s in range(a.n) for arm in a.arms.split(",") for th in a.think.split(",") for it in items
            if (it["id"], arm, th, s) not in done]
    print(f"{len(items)} tétel, {len(done)} kész, {len(jobs)} kérés hátra", flush=True)
    sem, lock, t0, n_ok = asyncio.Semaphore(a.c), asyncio.Lock(), time.time(), [0]
    f = open(out, "a", encoding="utf-8")

    async def one(it, arm, th, s):
        if arm == "rag":  # RAG items (build_rag_items.py) carry the whole prompt: numbered sources, question, answer format
            user = it["rag_prompt"]
        else:
            user = it["question_hu"] if arm == "closed" else RETRIEVAL.format(passage=it["source_passage"], q=it["question_hu"])
        kw = {"enable_thinking": th == "on"} if a.think_kw == "enable_thinking" else {"reasoning_effort": "high" if th == "on" else "off"}
        body = {"model": a.model, "messages": [{"role": "system", "content": SYSTEM}, {"role": "user", "content": user}],
                "max_tokens": MAX_TOKENS[th], "chat_template_kwargs": kw, **PROFILES[a.profile][th]}
        async with sem:
            ts = time.time()
            try:
                r = await asyncio.to_thread(post, a.url, body, a.timeout)
                ch = r["choices"][0]
                rec = {"id": it["id"], "type": it["type"], "trap": it.get("trap"), "condition": it.get("condition"), "arm": arm, "think": th, "sample": s,
                       "content": ch["message"].get("content"), "reasoning": ch["message"].get("reasoning_content") or ch["message"].get("reasoning"),
                       "finish_reason": ch.get("finish_reason"), "usage": r.get("usage"), "latency_s": round(time.time() - ts, 2),
                       "model": a.model, "profile": a.profile, "max_tokens": MAX_TOKENS[th], "ts": time.strftime("%Y-%m-%dT%H:%M:%S")}
            except Exception as e:
                rec = {"id": it["id"], "arm": arm, "think": th, "sample": s, "error": repr(e)[:300], "ts": time.strftime("%Y-%m-%dT%H:%M:%S")}
        async with lock:
            f.write(json.dumps(rec, ensure_ascii=False) + "\n"); f.flush()
            n_ok[0] += 1
            if n_ok[0] % 50 == 0 or "error" in rec:
                el = time.time() - t0
                eta = el / n_ok[0] * (len(jobs) - n_ok[0])
                print(f"[{n_ok[0]}/{len(jobs)}] {rec['id']} {arm}/{th}/{s} {rec.get('finish_reason') or rec.get('error')} "
                      f"ETA {eta / 60:.0f} perc ({time.strftime('%H:%M', time.localtime(time.time() + eta))})", flush=True)

    await asyncio.gather(*(one(*j) for j in jobs))
    print("KÉSZ", flush=True)


if __name__ == "__main__":
    asyncio.run(main())
