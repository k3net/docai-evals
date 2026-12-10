#!/usr/bin/env python3
"""Score minimal-pair runs: helyesség (minimal-pair accuracy) per class and overall, with bootstrap CIs over word
families and paired differences between runs.

    python3 tools/score_pairs.py [--pairs items/pairs-v1.0.jsonl] [--out REPORT.md] RUNDIR [RUNDIR ...]

A pair is won when the correct sentence is more probable: the two log-probabilities are summed from the first
token where the texts differ (the shared prefix cancels). A word scores the share of its pairs won, a class the mean
of its words, the headline the unweighted mean of the classes. CIs resample word families within each class, the
same resample for every run, so differences between runs are paired.
"""
from __future__ import annotations

import argparse
import collections
import gzip
import json
import os

import numpy as np

CLASS_HU = {"H1": "antiharmonikus tő", "H2": "vegyes hangrendű tő", "H3": "kerekségi illeszkedés",
            "T1": "nyitótő, hátsó", "T2": "nyitótő, elülső kerek", "T3": "hangkivető tő", "T4": "rövidülő tő",
            "T5": "v-tő", "B1": "birtokos személyjel"}
N_BOOT = 4000
SEED = 20261210


def _delta(g_ids, g_lps, g_n, b_ids, b_lps, b_n):
    """Score of one pair: log P(correct) - log P(wrong) from the first differing token to each sentence's own end,
    and the largest log-probability gap on the shared prefix (which should be zero)."""
    i = 0
    while i < min(g_n, b_n) and g_ids[i] == b_ids[i]:
        i += 1
    assert i > 0, "the first token differs: the score would need the unconditional first-token probability"
    d = sum(g_lps[i:g_n]) - sum(b_lps[i:b_n])
    noise = max([abs(x - y) for x, y in zip(g_lps[1:i], b_lps[1:i]) if x is not None and y is not None], default=0.0)
    return d, noise


def load_run(run: str):
    """Two record layouts: the suite's (one line per pair, token ids, padded to equal length, lps[0] is None) and the
    pilot's (one line per sentence, decoded tokens, no first position). Pair indices refer to the item file the run
    was made with; the published pilot runs were remapped to v1.0."""
    out, noise = {}, []
    half = collections.defaultdict(dict)
    fn = os.path.join(run, "logprob.jsonl")
    f = open(fn, encoding="utf-8") if os.path.exists(fn) else gzip.open(fn + ".gz", "rt", encoding="utf-8")
    for line in f:
        r = json.loads(line)
        if "error" in r:
            continue
        if "good" in r:  # suite layout
            g, b = r["good"], r["bad"]
            gi, bi = g.get("ids") or g["toks"], b.get("ids") or b["toks"]
            d, nz = _delta(gi, g["lps"], g["n"], bi, b["lps"], b["n"])
            out[(r["item"], r["pair"])] = d; noise.append(nz)
        else:  # pilot layout
            half[(r["item"], r["pair"])][r["alt"]] = (r["toks"], r["lps"])
    for k, a in half.items():
        if "good" in a and "bad" in a:
            (tg, lg), (tb, lb) = a["good"], a["bad"]
            d, nz = _delta([None] + tg, [None] + lg, len(lg) + 1, [None] + tb, [None] + lb, len(lb) + 1)
            out[k] = d; noise.append(nz)
    meta = json.load(open(os.path.join(run, "meta.json"), encoding="utf-8"))
    return out, np.array(noise), meta


def word_scores(items, delta, excluded_pairs, excluded_items):
    """item id -> share of its pairs won (ties count half); only words with every kept pair scored."""
    ws = {}
    for c in items:
        if c["id"] in excluded_items:
            continue
        keep = [i for i, p in enumerate(c["pairs"]) if (c["id"], p["good"], p["bad"]) not in excluded_pairs]
        if not keep or any((c["id"], i) not in delta for i in keep):
            continue
        ws[c["id"]] = float(np.mean([1.0 if delta[(c["id"], i)] > 0 else 0.5 if delta[(c["id"], i)] == 0 else 0.0
                                     for i in keep]))
    return ws


def headline(groups, ws):
    """groups: class -> list of families, each a list of item ids. Returns (overall, {class: score})."""
    per = {}
    for cls, fams in groups.items():
        v = [ws[i] for f in fams for i in f if i in ws]
        if v:
            per[cls] = float(np.mean(v))
    return (float(np.mean(list(per.values()))) if per else float("nan")), per


def boot(groups, ws_list, rng):
    """Shared family resample for every run: array [n_boot, n_runs] of overall scores, and per class.
    Every word in groups is scored in every run, so a family's word count is the same for all runs."""
    classes = sorted(groups)
    tot = np.zeros((N_BOOT, len(ws_list)))
    per = {}
    for c in classes:
        fsum = np.array([[sum(ws[i] for i in f) for ws in ws_list] for f in groups[c]])  # [n_fam, n_runs]
        fcnt = np.array([len(f) for f in groups[c]], dtype=float)
        idx = rng.integers(0, len(fcnt), (N_BOOT, len(fcnt)))
        per[c] = fsum[idx].sum(axis=1) / fcnt[idx].sum(axis=1)[:, None]
        tot += per[c]
    return tot / len(classes), per


def ci(x):
    x = x[~np.isnan(x)]
    return (float(np.percentile(x, 2.5)), float(np.percentile(x, 97.5))) if len(x) else (float("nan"), float("nan"))


def pct(v):
    return "–" if v is None or v != v else f"{100 * v:.1f}".replace(".", ",")


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--pairs", default=os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "items", "pairs-v1.0.jsonl"))
    ap.add_argument("--kizart", default="", help="exclusions from the manual review (collect_review.py)")
    ap.add_argument("--out", default="")
    ap.add_argument("runs", nargs="+")
    a = ap.parse_args()
    items = [json.loads(l) for l in open(a.pairs, encoding="utf-8") if l.strip()]
    ex_pairs, ex_items = set(), set()
    if a.kizart:
        k = json.load(open(a.kizart, encoding="utf-8"))
        ex_pairs = {tuple(x) for x in k["pairs"]}
        ex_items = set(k["items"])
    by_id = {c["id"]: c for c in items}
    runs = []
    for r in a.runs:
        delta, noise, meta = load_run(r)
        runs.append({"dir": r, "name": os.path.basename(os.path.normpath(r)), "delta": delta, "noise": noise, "meta": meta,
                     "ws": word_scores(items, delta, ex_pairs, ex_items)})
    # common words only, so the runs are compared on the same items
    common = set.intersection(*(set(r["ws"]) for r in runs))
    groups = collections.defaultdict(lambda: collections.defaultdict(list))
    for i in sorted(common):
        c = by_id[i]
        groups[c["class"]][c["family"]].append(i)
    groups = {c: list(f.values()) for c, f in groups.items()}
    rng = np.random.default_rng(SEED)
    tot, per = boot(groups, [r["ws"] for r in runs], rng)
    L = ["# Minimálpár-próbafutás: helyesség", ""]
    L.append(f"Tételfájl: `{os.path.basename(a.pairs)}`; közös, teljesen pontozott szavak: {len(common)}"
             + (f"; a kézi átnézés kizárásai: {len(ex_items)} szó, {len(ex_pairs)} alakpár" if a.kizart else "; kézi átnézés nélkül") + ".")
    L.append("")
    L.append("| Futás | Modell | Helyesség | 95% CI | pár | előtag-zaj > 0,01 nat |")
    L.append("|---|---|---:|---|---:|---:|")
    res = {}
    for k, r in enumerate(runs):
        h, pc = headline(groups, {i: r["ws"][i] for i in common})
        lo, hi = ci(tot[:, k])
        res[r["name"]] = {"helyesseg": h, "ci95": [lo, hi], "osztalyok": pc}
        L.append(f"| {r['name']} | {r['meta'].get('model')} | **{pct(h)}%** | [{pct(lo)}; {pct(hi)}] | {len(r['delta'])} | "
                 f"{int((r['noise'] > 0.01).sum())} |")
    L += ["", "## Osztályonként", "", "| Osztály | Szó | " + " | ".join(r["name"] for r in runs) + " |",
          "|---|---:|" + "---:|" * len(runs)]
    for c in sorted(groups):
        n = sum(len(f) for f in groups[c])
        cells = []
        for k, r in enumerate(runs):
            lo, hi = ci(per[c][:, k])
            cells.append(f"{pct(res[r['name']]['osztalyok'].get(c))} [{pct(lo)}; {pct(hi)}]")
        L.append(f"| {c} {CLASS_HU.get(c, '')} | {n} | " + " | ".join(cells) + " |")
    L += ["", "## Irányonként (a szabályos és a rendhagyó alak külön)", "",
          "Ha egy modell mindig a szabályos alakot választja, egy osztályban 50%-ot ér el: az irányok különbsége a túláltalánosítást mutatja.", "",
          "| Osztály | Irány | Szó | " + " | ".join(r["name"] for r in runs) + " |", "|---|---|---:|" + "---:|" * len(runs)]
    for c in sorted(groups):
        dirs = sorted({by_id[i]["direction"] for f in groups[c] for i in f})
        for d in dirs:
            ids = [i for f in groups[c] for i in f if by_id[i]["direction"] == d]
            L.append(f"| {c} | {d} | {len(ids)} | " + " | ".join(pct(np.mean([r['ws'][i] for i in ids])) for r in runs) + " |")
    L += ["", "## Gyakorisági sávonként", "", "| Sáv | Szó | " + " | ".join(r["name"] for r in runs) + " |",
          "|---|---:|" + "---:|" * len(runs)]
    for band in ("gyakori", "kozepes", "ritka"):
        ids = [i for i in common if by_id[i]["freq_band"] == band]
        if ids:
            L.append(f"| {band} | {len(ids)} | " + " | ".join(pct(np.mean([r['ws'][i] for i in ids])) for r in runs) + " |")
    if len(runs) > 1:
        L += ["", "## Páros különbségek (helyesség, százalékpont)", "", "| A | B | A − B | 95% CI | P(A > B) |", "|---|---|---:|---|---:|"]
        for x in range(len(runs)):
            for y in range(x + 1, len(runs)):
                d = tot[:, x] - tot[:, y]
                lo, hi = ci(d)
                diff = res[runs[x]["name"]]["helyesseg"] - res[runs[y]["name"]]["helyesseg"]
                f1 = lambda v: f"{100 * v:+.1f}".replace(".", ",")  # noqa: E731
                L.append(f"| {runs[x]['name']} | {runs[y]['name']} | {f1(diff)} | [{f1(lo)}; {f1(hi)}] | "
                         f"{float(np.mean(d > 0)):.2f}".replace(".", ",") + " |")
    L += ["", "A CI a szócsaládok újramintázásából jön (osztályon belül, minden futásra ugyanaz a minta); a numerikai zajt "
          "nem fedi le. Az előtag-zaj oszlop azokat a párokat számolja, ahol a két mondat közös elején a log-valószínűség "
          "eltér: c 1-es futásnál ennek nullának kellene lennie."]
    text = "\n".join(L) + "\n"
    print(text)
    if a.out:
        open(a.out, "w", encoding="utf-8").write(text)
    for r in runs:
        json.dump({"helyesseg": res[r["name"]], "szavak": len(common), "kizart": bool(a.kizart),
                   "elotag_zaj_db": int((r["noise"] > 0.01).sum()), "parok": len(r["delta"])},
                  open(os.path.join(r["dir"], "eredmeny.json"), "w", encoding="utf-8"), ensure_ascii=False, indent=1)


if __name__ == "__main__":
    main()
