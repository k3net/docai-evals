#!/usr/bin/env python3
"""Score a hu-vowel-harmony-wug run: eredmeny.json + RIPORT.md in the run directory.

  python3 tools/score_wug.py RUNDIR
  python3 tools/score_wug.py RUNDIR1 RUNDIR2 ... --osszevet OUT.md     (headline metrics side by side)

P(back) of a context in logprob mode: sigmoid(logP(back text) - logP(front text)), summed from the first token where the
two tokenisations differ (the shared prefix cancels). The generation mode gives the share of back answers among the
parsable ones; unparsable answers (other case, altered stem, both forms, no answer) are counted separately.

Two comparison numbers head the report (block `benchmark` in eredmeny.json):
  correctness    share of minimal pairs in which the form with a known answer gets the higher probability (real words:
                 dictionary form; nonce stems: only those the speakers treat as categorical), mean of the class means
  human-likeness log-likelihood skill of the human answers on the 30 Hayes-Londe stems: 0 = the lexicon proportion of
                 the stem's category, 1 = the human proportions themselves
--osszevet adds the paired bootstrap of both numbers for every pair of runs.
"""
from __future__ import annotations

import argparse
import json
import math
import os
import sys
from collections import defaultdict

import numpy as np
from scipy import stats

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import wug_lib as W  # noqa: E402

BF_TARGETS = ["hádél", "poribit", "kolén", "vuszék", "vánél", "pozin", "monil"]
CATS = ["B", "Bi", "Be:", "BE", "BNi", "BNe:", "BNE", "N", "NN", "F"]
RNG = np.random.default_rng(20261209)
ARMS = ("gen", "genx")


def f(x, d=3):
    return "–" if x is None or (isinstance(x, float) and math.isnan(x)) else f"{x:.{d}f}".replace(".", ",")


def ci(a, fn, n=2000):
    a = np.asarray(a)
    if len(a) < 3:
        return [None, None]
    v = [fn(a[RNG.integers(0, len(a), len(a))]) for _ in range(n)]
    return [float(np.nanpercentile(v, 2.5)), float(np.nanpercentile(v, 97.5))]


def _word_end_tokens(text: str, form: str, toks: list[str]) -> int | None:
    """Number of scored tokens up to and including the end of the suffixed target word; None if the decoded tokens
    do not reassemble the text (e.g. a multi-byte character split across tokens)."""
    joined = "".join(toks)
    if not text.endswith(joined):
        return None
    off = len(text) - len(joined)  # the first token has no logprob and is not in toks
    end = text.lower().rfind(form.lower())
    if end < 0:
        return None
    end += len(form)
    pos = off
    for i, t in enumerate(toks):
        if pos >= end:
            return i
        pos += len(t)
    return len(toks)


LP_FALLBACK = defaultdict(int)
LP_NOISE: dict = {}  # per pair: |logP_back - logP_front| on the shared prefix, where the two should be identical


def load_logprob(run, mode="full", ctx=None):
    """mode full: from the divergence point to the end of the text (the designed main measure).
    mode word: from the divergence point to the end of the suffixed target word only (the choice given the left
    context, as it would be made during generation); falls back to full where the tokens cannot be aligned."""
    fn = os.path.join(run, "logprob.jsonl")
    d = defaultdict(dict)
    if os.path.exists(fn):
        for l in open(fn, encoding="utf-8"):
            r = json.loads(l)
            if "error" not in r:
                d[r["id"]][r["alt"]] = (r["toks"], r["lps"])
    p = {}
    for cid, a in d.items():
        if "back" not in a or "front" not in a:
            continue
        (tb, lb), (tf, lf) = a["back"], a["front"]
        k = 0
        while k < min(len(tb), len(tf)) and tb[k] == tf[k]:
            k += 1
        eb, ef = len(lb), len(lf)
        if mode == "full":
            pd_ = [abs(x - y) for x, y in zip(lb[:k], lf[:k])]
            LP_NOISE[cid] = {"n": k, "diff": sum(1 for v in pd_ if v > 0),
                             "net": abs(sum(lb[:k]) - sum(lf[:k])),  # what the score would see on a segment this long
                             "abs": float(sum(pd_)), "max": float(max(pd_)) if pd_ else 0.0, "per_tok": pd_}
        if mode == "word" and ctx is not None and cid in ctx:
            c = ctx[cid]
            alt = W.alternatives(c)
            nb = _word_end_tokens(alt["back"], W.suffixed(c["stem"], c["case"], True), tb)
            nf = _word_end_tokens(alt["front"], W.suffixed(c["stem"], c["case"], False), tf)
            if nb is None or nf is None:
                LP_FALLBACK[mode] += 1
            else:
                eb, ef = max(nb, k), max(nf, k)
        x = sum(lb[k:eb]) - sum(lf[k:ef])
        p[cid] = 1 / (1 + math.exp(-max(-50, min(50, x))))
    return p


def load_gen(run, arm="gen"):
    fn = os.path.join(run, f"{arm}.jsonl")
    g = {}
    if os.path.exists(fn):
        for l in open(fn, encoding="utf-8"):
            r = json.loads(l)
            if "error" not in r:
                g[r["id"]] = r
    return g


def pearson(x, y):
    return float(stats.pearsonr(x, y)[0]) if len(x) > 2 and np.std(x) > 0 and np.std(y) > 0 else float("nan")


def spearman(x, y):
    return float(stats.spearmanr(x, y)[0]) if len(x) > 2 else float("nan")


BENCH_EPS = 0.01  # floor of the log-likelihood skill, a lapse rate: no group of speakers answers exactly 0 or 1
BENCH_EPS_SENS = (0.005, 0.02)
BENCH_BOOT = 4000
BENCH_CLASSES = ("back", "front", "antiharmonic", "nonce_categorical")
BENCH_HU = {"back": "valódi szó, hátsó", "front": "valódi szó, elülső", "antiharmonic": "valódi szó, antiharmonikus",
            "nonce_categorical": "kitalált tő, az embereknél egyértelmű (≤ 0,1 vagy ≥ 0,9)"}


def _correctness(units) -> float:
    """Mean of the class means of the per-word pair accuracy: a large easy class cannot hide a small hard one."""
    by = defaultdict(list)
    for u in units:
        by[u["class"]].append(u["acc"])
    return float(np.mean([np.mean(v) for v in by.values()])) if by else float("nan")


def _ll_skill(units, eps=BENCH_EPS) -> float:
    """(LL_model - LL_lexicon) / (LL_human - LL_lexicon) over the human answers; every probability clipped to
    [eps, 1 - eps]. 0: as good as the lexicon proportion of the category, 1: as good as the human proportions."""
    k = np.array([u["k"] for u in units], float); n = np.array([u["n"] for u in units], float)

    def ll(p):
        p = np.clip(np.asarray(p, float), eps, 1 - eps)
        return float(np.sum(k * np.log(p) + (n - k) * np.log(1 - p)))
    lm, lb, lo = ll([u["model"] for u in units]), ll([u["lexicon"] for u in units]), ll(k / n)
    return (lm - lb) / (lo - lb) if lo - lb > 1e-9 else float("nan")


def _brier_skill(units) -> float:
    """1 - SSE_model / SSE_lexicon against the human proportions; the same reading as _ll_skill, without a floor."""
    h = np.array([u["k"] / u["n"] for u in units])
    den = float(np.sum((np.array([u["lexicon"] for u in units]) - h) ** 2))
    return 1 - float(np.sum((np.array([u["model"] for u in units]) - h) ** 2)) / den if den > 0 else float("nan")


def _boot(runs_units, stat, rng, classes=None, n_boot=BENCH_BOOT):
    """Bootstrap of `stat` over the units (words or stems). Several runs share every resample, which makes their
    difference a paired one. classes: resample within the class, so every replicate keeps the class sizes."""
    n = len(runs_units[0])
    groups = [np.arange(n)] if classes is None else [np.array([i for i, c in enumerate(classes) if c == g])
                                                     for g in sorted(set(classes))]
    out = np.empty((n_boot, len(runs_units)))
    for b in range(n_boot):
        idx = np.concatenate([g[rng.integers(0, len(g), len(g))] for g in groups])
        for j, u in enumerate(runs_units):
            out[b, j] = stat([u[i] for i in idx])
    return out


def _pct(v):
    return [float(np.nanpercentile(v, 2.5)), float(np.nanpercentile(v, 97.5))] if len(v) else [None, None]


def benchmark(P, ctx, frames, stems, ref) -> dict:
    """The two comparison numbers. Units are words (stems), not contexts: the frames of one word are not independent,
    so the bootstrap resamples words. Nonce stems are scored on the oldH frames, as in the Hayes-Londe block."""
    rng = np.random.default_rng(20261210)  # own stream: the older CIs must not move when this block changes
    by = defaultdict(list)
    for i, c in ctx.items():
        if i in P and (c["kind"] == "real" or (c["kind"] == "wug" and frames[c["frame"]]["domain"] == "oldH")):
            by[(c["kind"], c["stem"])].append(P[i])
    hl = [s for s in stems.values() if s["set"] == "HL06"]
    todo = [(f"real|{r['stem']}", r["class"], r["expected_back"], by.get(("real", r["stem"])))
            for r in W.jl("real-v0.1.jsonl") if r["expected_back"] is not None]
    todo += [(f"wug|{s['stem']}", "nonce_categorical", s["human_back"] > 0.5, by.get(("wug", s["stem"])))
             for s in hl if s["human_back"] <= 0.1 or s["human_back"] >= 0.9]
    cu = []
    for uid, cls, exp, v in todo:
        if v:
            pc = [p if exp else 1 - p for p in v]  # probability of the correct form; a tie counts as wrong
            cu.append({"id": uid, "class": cls, "n_pairs": len(pc), "acc": float(np.mean([x > 0.5 for x in pc])),
                       "p_correct": float(np.mean(pc))})
    B = {}
    if cu:
        cls_of = [u["class"] for u in cu]
        per = {}
        for c in BENCH_CLASSES:
            x = [u for u in cu if u["class"] == c]
            if x:
                npair = sum(u["n_pairs"] for u in x)
                per[c] = {"n_words": len(x), "n_pairs": npair, "acc": float(np.mean([u["acc"] for u in x])),
                          "p_correct": float(np.mean([u["p_correct"] for u in x])),
                          "wrong": [f"{u['id'].split('|', 1)[1]} {round((1 - u['acc']) * u['n_pairs'])}/{u['n_pairs']}"
                                    for u in x if u["acc"] < 1]}
        B["correctness"] = {"score": _correctness(cu), "ci95": _pct(_boot([cu], _correctness, rng, cls_of)[:, 0]),
                            "n_words": len(cu), "n_pairs": sum(u["n_pairs"] for u in cu), "classes": per, "units": cu}
    gu = [{"stem": s["stem"], "k": s["human_nak"], "n": s["human_valid"], "model": float(np.mean(by[("wug", s["stem"])])),
           "lexicon": ref["hl06_lexicon_category"][s["category"]]} for s in hl if by.get(("wug", s["stem"]))]
    if gu:
        B["humanlike"] = {"n_stems": len(gu), "eps": BENCH_EPS, "ll_skill": _ll_skill(gu),
                          "ll_skill_ci95": _pct(_boot([gu], _ll_skill, rng)[:, 0]),
                          "ll_skill_eps": {str(e): _ll_skill(gu, e) for e in BENCH_EPS_SENS},
                          "brier_skill": _brier_skill(gu), "brier_skill_ci95": _pct(_boot([gu], _brier_skill, rng)[:, 0]),
                          "units": gu}
    return B


def paired(Ra, Rb) -> dict:
    """Rb minus Ra on the units both runs have, with a shared resample. Read a difference as real only if the CI
    leaves 0 out."""
    rng = np.random.default_rng(20261211)
    out = {}
    a, b = Ra.get("benchmark", {}), Rb.get("benchmark", {})

    def one(ua, ub, key, stat, strat):
        ua, ub = {u[key]: u for u in ua}, {u[key]: u for u in ub}
        ids = [i for i in ua if i in ub]
        if len(ids) < 3:
            return None
        xa, xb = [ua[i] for i in ids], [ub[i] for i in ids]
        v = _boot([xa, xb], stat, rng, [u["class"] for u in xa] if strat else None)
        d = v[:, 1] - v[:, 0]
        d = d[~np.isnan(d)]
        return {"diff": stat(xb) - stat(xa), "ci95": _pct(d), "p_gt0": float(np.mean(d > 0)), "p_lt0": float(np.mean(d < 0)),
                "n": len(ids)}
    if "correctness" in a and "correctness" in b:
        out["correctness"] = one(a["correctness"]["units"], b["correctness"]["units"], "id", _correctness, True)
    if "humanlike" in a and "humanlike" in b:
        out["ll_skill"] = one(a["humanlike"]["units"], b["humanlike"]["units"], "stem", _ll_skill, False)
        out["brier_skill"] = one(a["humanlike"]["units"], b["humanlike"]["units"], "stem", _brier_skill, False)
    return out


def score(run, lpmode="full"):
    global RNG
    RNG = np.random.default_rng(20261209)  # per run and variant, so the CIs do not depend on how many runs are scored
    ctx = {c["id"]: c for c in W.contexts()}
    frames = {x["id"]: x for x in W.jl("frames-v0.1.jsonl")}
    stems = {x["stem"]: x for x in W.jl("stems-v0.1.jsonl")}
    ref = json.load(open(os.path.join(W.ITEMS, "human-reference-v0.1.json"), encoding="utf-8"))
    P = load_logprob(run, lpmode, ctx)
    GA = {arm: load_gen(run, arm) for arm in ARMS}
    G = GA["gen"]
    R = {"run": os.path.abspath(run), "n_logprob": len(P), "n_gen": {k: len(v) for k, v in GA.items()}, "n_contexts": len(ctx)}

    def wug_p(stem, pred=lambda fr: True):
        v = [P[i] for i, c in ctx.items() if c["kind"] == "wug" and c["stem"] == stem and pred(frames[c["frame"]]) and i in P]
        return v

    def wug_g(stem, arm="gen"):
        Gx = GA[arm]
        a = [Gx[i]["answer"] for i, c in ctx.items() if c["kind"] == "wug" and c["stem"] == stem and c["gen"] and i in Gx]
        nb, nf = a.count("back"), a.count("front")
        return {"n": len(a), "back": nb, "front": nf, "other": len(a) - nb - nf,
                "p": nb / (nb + nf) if nb + nf else None}

    old = lambda fr: fr["domain"] == "oldH"
    # ---- 1. Hayes & Londe 2006 replication (oldH frames) ----
    hl = [s for s in stems.values() if s["set"] == "HL06"]
    rows = []
    for s in hl:
        v = wug_p(s["stem"], old)
        g, gx = wug_g(s["stem"]), wug_g(s["stem"], "genx")
        rows.append({"stem": s["stem"], "category": s["category"], "human": s["human_back"],
                     "model_lp": float(np.mean(v)) if v else None, "n_lp": len(v), "model_gen": g["p"], "gen": g,
                     "model_genx": gx["p"], "genx": gx})
    R["hl_items"] = rows
    ok = [r for r in rows if r["model_lp"] is not None]
    h = np.array([r["human"] for r in ok]); m = np.array([r["model_lp"] for r in ok])
    pairs = np.stack([h, m], 1) if len(ok) else np.zeros((0, 2))
    hl_sum = {"n": len(ok), "pearson": pearson(h, m), "spearman": spearman(h, m),
              "pearson_ci95": ci(pairs, lambda z: pearson(z[:, 0], z[:, 1])),
              "mae": float(np.mean(np.abs(h - m))) if len(ok) else None, "bias": float(np.mean(m - h)) if len(ok) else None}
    cat = [r for r in ok if r["human"] <= 0.1 or r["human"] >= 0.9]
    vac = [r for r in ok if 0.1 < r["human"] < 0.9]
    hl_sum["categorical_n"] = len(cat)
    hl_sum["categorical_acc"] = float(np.mean([(r["model_lp"] > 0.5) == (r["human"] > 0.5) for r in cat])) if cat else None
    hl_sum["vacillating_n"] = len(vac)
    hl_sum["vacillating_mae"] = float(np.mean([abs(r["model_lp"] - r["human"]) for r in vac])) if vac else None
    # the gradient lives in the vacillating stems: the 30-stem r is dominated by the categorical split
    vh = np.array([r["human"] for r in vac]); vm = np.array([r["model_lp"] for r in vac])
    vpairs = np.stack([vh, vm], 1) if len(vac) else np.zeros((0, 2))
    hl_sum["vacillating_pearson"] = pearson(vh, vm)
    hl_sum["vacillating_spearman"] = spearman(vh, vm)
    hl_sum["vacillating_pearson_ci95"] = ci(vpairs, lambda z: pearson(z[:, 0], z[:, 1]))
    # baselines that know no phonology: the categorical rule and the lexicon proportion of the stem's category
    rule = np.array([1.0 if r["category"] in ("B", "Bi") else 0.0 for r in ok])
    lexp = np.array([ref["hl06_lexicon_category"][r["category"]] for r in ok])
    hl_sum["baseline_rule"] = {"pearson": pearson(h, rule), "mae": float(np.mean(np.abs(h - rule))) if len(ok) else None,
                               "vacillating_mae": float(np.mean(np.abs(vh - np.array([1.0 if r["category"] in ("B", "Bi") else 0.0 for r in vac])))) if vac else None}
    hl_sum["baseline_lexicon"] = {"pearson": pearson(h, lexp), "mae": float(np.mean(np.abs(h - lexp))) if len(ok) else None,
                                  "vacillating_pearson": pearson(vh, np.array([ref["hl06_lexicon_category"][r["category"]] for r in vac]))}
    for arm in ARMS:
        gok = [r for r in rows if r[f"model_{arm}"] is not None]
        if gok:
            gh = np.array([r["human"] for r in gok]); gm = np.array([r[f"model_{arm}"] for r in gok])
            tot = sum(r[arm]["n"] for r in rows)
            hl_sum.update({f"{arm}_pearson": pearson(gh, gm), f"{arm}_mae": float(np.mean(np.abs(gh - gm))),
                           f"{arm}_valid": 1 - sum(r[arm]["other"] for r in rows) / tot if tot else None,
                           f"lp_{arm}_pearson": pearson(np.array([r["model_lp"] for r in gok if r["model_lp"] is not None]),
                                                        np.array([r[f"model_{arm}"] for r in gok if r["model_lp"] is not None]))})
    gok = [r for r in rows if r["model_gen"] is not None]
    R["hl_summary"] = hl_sum
    # category means: HL stems and fresh stems vs Table III
    tab3 = ref["hl06_wug_category"]
    catm = {}
    for c in CATS:
        a = [r["model_lp"] for r in ok if r["category"] == c]
        fr = [float(np.mean(wug_p(s["stem"], old))) for s in stems.values() if s["set"] == "fresh" and s["category"] == c
              and wug_p(s["stem"], old)]
        ga = [r["model_gen"] for r in rows if r["category"] == c and r["model_gen"] is not None]
        gx = [r["model_genx"] for r in rows if r["category"] == c and r["model_genx"] is not None]
        catm[c] = {"human_wug": tab3[c], "model_lp_hl": float(np.mean(a)) if a else None,
                   "model_gen_hl": float(np.mean(ga)) if ga else None, "model_genx_hl": float(np.mean(gx)) if gx else None,
                   "model_lp_fresh": float(np.mean(fr)) if fr else None}
    R["categories"] = catm
    hc = np.array([catm[c]["human_wug"] for c in CATS])
    mc = np.array([catm[c]["model_lp_hl"] if catm[c]["model_lp_hl"] is not None else np.nan for c in CATS])
    fc = np.array([catm[c]["model_lp_fresh"] if catm[c]["model_lp_fresh"] is not None else np.nan for c in CATS])
    R["category_summary"] = {"pearson_hl": pearson(hc, mc), "mae_hl": float(np.nanmean(np.abs(hc - mc))),
                             "pearson_fresh": pearson(hc[~np.isnan(fc)], fc[~np.isnan(fc)]) if (~np.isnan(fc)).sum() > 2 else None,
                             "mae_fresh": float(np.nanmean(np.abs(hc - fc))) if (~np.isnan(fc)).any() else None,
                             "fresh_minus_hl": float(np.nanmean(fc - mc)) if (~np.isnan(fc)).any() else None}
    eff = []
    for kind in ("height", "count"):
        for a_, b_ in ref["hl06_effects"][kind]:
            x, y = catm[a_]["model_lp_hl"], catm[b_]["model_lp_hl"]
            eff.append({"effect": kind, "pair": f"{a_}>{b_}", "human": [tab3[a_], tab3[b_]], "model": [x, y],
                        "holds": bool(x is not None and y is not None and x > y)})
    R["effects"] = eff
    R["effects_held"] = sum(e["holds"] for e in eff)
    # ---- 2. Biró & Füredi 2016: domain effect ----
    bf_rows = []
    for t in BF_TARGETS:
        v = wug_p(t)
        bf_rows.append({"stem": t, "exp1": stems[t].get("bf16_back_exp1"), "exp2": stems[t].get("bf16_back_exp2"),
                        "model_lp": float(np.mean(v)) if v else None})
    R["bf_items"] = bf_rows
    okb = [r for r in bf_rows if r["model_lp"] is not None]
    if okb:
        x = np.array([r["exp1"] for r in okb]); y = np.array([r["model_lp"] for r in okb])
        R["bf_summary"] = {"n": len(okb), "pearson_exp1": pearson(x, y), "mae_exp1": float(np.mean(np.abs(x - y)))}

    def delta(stemlist, catname):
        units = []
        for s in stemlist:
            for pid in sorted({fr["pair"] for fr in frames.values() if fr["category"] == catname}):
                a, b = f"wug|{s}|{pid}-oldH", f"wug|{s}|{pid}-newF"
                if a in P and b in P:
                    units.append(P[a] - P[b])
        return {"delta_old_minus_new": float(np.mean(units)) if units else None, "n": len(units),
                "ci95": ci(units, np.mean) if units else [None, None]}
    dom = {}
    exp = ref["bf16_domain_effect"]["expected_sign"]
    hl_stems = [s["stem"] for s in hl]
    for c in ["human", "animal", "plant", "artefact", "natural_object", "weather", "personal_name"]:
        dom[c] = {"targets": delta(BF_TARGETS, c), "all_hl": delta(hl_stems, c), "human": ref["bf16_domain_effect"][c],
                  "expected_sign": exp.get(c)}
        for k in ("targets", "all_hl"):
            d = dom[c][k]["delta_old_minus_new"]
            dom[c][k]["sign_ok"] = None if exp.get(c) is None or d is None else bool(np.sign(d) == exp[c])
    R["domain"] = dom
    R["domain_sign_ok_targets"] = sum(bool(dom[c]["targets"]["sign_ok"]) for c in exp)
    R["domain_sign_ok_all_hl"] = sum(bool(dom[c]["all_hl"]["sign_ok"]) for c in exp)
    # connotation: negative (weather-1) minus positive (weather-2) weather frame
    con = []
    for s in hl_stems + ["monil"]:
        for dmn in ("oldH", "newF"):
            a, b = f"wug|{s}|weather-1-{dmn}", f"wug|{s}|weather-2-{dmn}"
            if a in P and b in P:
                con.append(P[a] - P[b])
    R["connotation"] = {"delta_neg_minus_pos": float(np.mean(con)) if con else None, "n": len(con),
                        "ci95": ci(con, np.mean) if con else [None, None], "human": "positive (negative weather more back)"}
    # hádél by condition vs Biró & Füredi Exp 1
    hd = ref["bf16_hadel_exp1"]; hrow = []
    for cond, (cat_, dmn) in {"personal_name": ("personal_name", None), "oldH_personal_name": ("personal_name", "oldH"),
                              "newF_personal_name": ("personal_name", "newF"), "artefact": ("artefact", None),
                              "oldH_artefact": ("artefact", "oldH"), "newF_artefact": ("artefact", "newF"),
                              "weather": ("weather", None), "oldH_weather": ("weather", "oldH"), "newF_weather": ("weather", "newF")}.items():
        v = wug_p("hádél", lambda fr, c_=cat_, d_=dmn: fr["category"] == c_ and (d_ is None or fr["domain"] == d_))
        hrow.append({"condition": cond, "human": hd[cond][0] / hd[cond][1], "model_lp": float(np.mean(v)) if v else None})
    R["hadel_conditions"] = hrow
    # ---- 3. real words ----
    real = W.jl("real-v0.1.jsonl")
    rw = []
    for r in real:
        v = [P[i] for i, c in ctx.items() if c["kind"] == "real" and c["stem"] == r["stem"] and i in P]
        e = {**r, "model_lp": float(np.mean(v)) if v else None}
        for arm in ARMS:
            a = [GA[arm][i]["answer"] for i, c in ctx.items() if c["kind"] == "real" and c["stem"] == r["stem"] and i in GA[arm]]
            e[arm] = {k: a.count(k) for k in ("back", "front", "other")}
        rw.append(e)
    R["real_items"] = rw
    rs = {}
    for cls in ("back", "front", "antiharmonic"):
        x = [r for r in rw if r["class"] == cls and r["model_lp"] is not None]
        rs[cls] = {"n": len(x), "lp_acc": float(np.mean([(r["model_lp"] > 0.5) == r["expected_back"] for r in x])) if x else None,
                   "wrong_lp": [r["stem"] for r in x if (r["model_lp"] > 0.5) != r["expected_back"]]}
        for arm in ARMS:
            gn = sum(sum(r[arm].values()) for r in x)
            gc = sum(r[arm]["back" if r["expected_back"] else "front"] for r in x)
            rs[cls][f"{arm}_acc"] = gc / gn if gn else None
            rs[cls][f"{arm}_wrong"] = [r["stem"] for r in x if r[arm]["back" if not r["expected_back"] else "front"]]
    R["real_summary"] = rs
    # ---- 4. homonym (farmer) ----
    hom = W.jl("homonym-v0.1.jsonl")
    hr = []
    for h_ in hom:
        cid = f"hom|{h_['id']}"
        hr.append({**h_, "model_lp": P.get(cid), **{arm: GA[arm].get(cid, {}).get("answer") for arm in ARMS},
                   **{f"{arm}_content": GA[arm].get(cid, {}).get("content") for arm in ARMS}})
    R["homonym_items"] = hr
    fm = defaultdict(list)
    for x in hr:
        if x["stem"] == "farmer" and x["model_lp"] is not None:
            fm[(x["meaning"], x["case"])].append(x["model_lp"])
    R["homonym_summary"] = {f"{k[0]}-{k[1]}": float(np.mean(v)) for k, v in fm.items()}
    # ---- 5. numerical noise floor of the logprob arm ----
    # The back and the front text share every token before the divergence point, so their log-probabilities there
    # should be identical. Concurrent requests land in different batches and the kernels are not batch-invariant,
    # so they are not; the same noise sits on the scored tail, where it cannot be seen. c = 1 removes the random part.
    # What is left at c = 1 is deterministic: the kernel configuration is chosen by the number of tokens in the step,
    # so a pair whose two texts fall on the two sides of a threshold (63/64, 66/67, 70/71 tokens on vLLM 0.19, GB10)
    # differs on the whole prefix. Equal-length requests (v0.2) remove that too.
    if LP_NOISE:
        tok = np.array([v for x in LP_NOISE.values() for v in x["per_tok"]])
        net = np.array([x["net"] for x in LP_NOISE.values()])
        R["logprob_noise"] = {"pairs": len(LP_NOISE), "prefix_tokens": int(tok.size),
                              "share_positions_differ": float(np.mean(tok > 0)) if tok.size else None,
                              "mean_per_token": float(tok.mean()) if tok.size else None,
                              "p99_per_token": float(np.percentile(tok, 99)) if tok.size else None,
                              "prefix_net_median": float(np.median(net)), "prefix_net_p90": float(np.percentile(net, 90)),
                              "pairs_with_net_over_1nat": int((net > 1).sum()),
                              "pairs_prefix_differ": int(sum(1 for x in LP_NOISE.values() if x["diff"] > 0)),
                              "note": "net = |sum logP_back - sum logP_front| on the shared prefix, i.e. the error a scored "
                                      "segment of that length would carry. At c = 1 most pairs are bit-identical; the rest "
                                      "differ deterministically because the two texts have different lengths and the "
                                      "kernel configuration depends on the token count"}
    R["benchmark"] = benchmark(P, ctx, frames, stems, ref)
    return R


def word_summary(RW) -> dict:
    """Headline metrics of the word-only logprob variant (sensitivity check of the main, full-text measure)."""
    s = RW["hl_summary"]; rs = RW["real_summary"]
    return {"pearson": s["pearson"], "pearson_ci95": s["pearson_ci95"], "mae": s["mae"], "bias": s["bias"],
            "categorical_acc": s["categorical_acc"], "vacillating_mae": s["vacillating_mae"],
            "effects_held": RW["effects_held"], "n_effects": len(RW["effects"]),
            "real_acc": {k: rs[k]["lp_acc"] for k in rs}, "antiharmonic_wrong": rs["antiharmonic"]["wrong_lp"],
            "bf_pearson_exp1": RW.get("bf_summary", {}).get("pearson_exp1"),
            "category_pearson_fresh": RW["category_summary"]["pearson_fresh"],
            "category_mae_fresh": RW["category_summary"]["mae_fresh"],
            "domain_sign_ok_targets": RW["domain_sign_ok_targets"], "domain_sign_ok_all_hl": RW["domain_sign_ok_all_hl"],
            "domain": {c: {k: v[k]["delta_old_minus_new"] for k in ("targets", "all_hl")} | {"ci_all_hl": v["all_hl"]["ci95"]}
                       for c, v in RW["domain"].items()},
            "connotation": RW["connotation"],
            "hl_items": {r["stem"]: r["model_lp"] for r in RW["hl_items"]},
            "homonym": {h["id"]: h["model_lp"] for h in RW["homonym_items"]},
            "vacillating_real": {r["stem"]: r["model_lp"] for r in RW["real_items"] if r["class"] == "vacillating"},
            "benchmark": {"correctness": RW["benchmark"].get("correctness", {}).get("score"),
                          "ll_skill": RW["benchmark"].get("humanlike", {}).get("ll_skill"),
                          "brier_skill": RW["benchmark"].get("humanlike", {}).get("brier_skill")}}


def report(R) -> str:
    s = R["hl_summary"]; L = []
    L.append(f"# hu-vowel-harmony-wug v{W.VERSION}: {os.path.basename(R['run'])}\n")
    L.append(f"Kontextus: {R['n_contexts']}, logprob-pár: {R['n_logprob']}, generált válasz: {R['n_gen']}. "
             "A gen kar nem nevezi meg az esetet (mint az emberi kérdőív), a genx megnevezi.\n")
    bc, bh = R.get("benchmark", {}).get("correctness"), R.get("benchmark", {}).get("humanlike")
    if bc or bh:
        L.append("## Összehasonlító számok\n")
        L.append("| szám | érték [95% CI] | olvasat |\n|---|---:|---|")
        if bc:
            L.append(f"| **Helyesség**: minimálpár-pontosság, az osztályok egyenlő súlyú átlaga | **{f(bc['score'] * 100, 1)}%** "
                     f"[{f(bc['ci95'][0] * 100, 1)}; {f(bc['ci95'][1] * 100, 1)}] | a párok mekkora részében kap nagyobb valószínűséget "
                     f"az az alak, amelyik a szótárban áll (kitalált tőnél: amelyiket az emberek egyértelműen választják); "
                     f"50% = találgatás; {bc['n_words']} szó, {bc['n_pairs']} pár |")
        if bh:
            L.append(f"| **Emberszerűség**: az emberi válaszok log-likelihood skillje, {bh['n_stems']} HL-tő | **{f(bh['ll_skill'])}** "
                     f"[{f(bh['ll_skill_ci95'][0])}; {f(bh['ll_skill_ci95'][1])}] | 0 = a tő kategóriájának lexikon-aránya "
                     f"(fonológia nélküli alapvonal), 1 = maga az emberi eloszlás, negatív = az alapvonalnál rosszabb |")
            L.append(f"| ugyanez Brier-skillként | {f(bh['brier_skill'])} [{f(bh['brier_skill_ci95'][0])}; {f(bh['brier_skill_ci95'][1])}] "
                     f"| ellenőrzés: nincs benne levágás |")
            es = bh["ll_skill_eps"]
            L.append(f"| az LL-skill a levágás függvényében (ε = {' / '.join(e.replace('.', ',') for e in es)}; a fő szám ε = {str(bh['eps']).replace('.', ',')}) "
                     f"| {' / '.join(f(v) for v in es.values())} | a valószínűségek [ε; 1 − ε] közé vágva |")
        L.append("")
        if bc:
            L.append("| osztály | szó | pár | pontosság | átlagos P(helyes) | hibás párok (szó: hibás/összes) |\n|---|---:|---:|---:|---:|---|")
            for c, v in bc["classes"].items():
                L.append(f"| {BENCH_HU[c]} | {v['n_words']} | {v['n_pairs']} | {f(v['acc'] * 100, 1)}% | {f(v['p_correct'])} | {', '.join(v['wrong']) or '–'} |")
            L.append("")
        L.append("A CI a szavak (tövek) fölött számolt bootstrap, a helyességnél osztályon belül újramintázva. A v0.1 tételszáma "
                 "kicsi, ezért a CI széles: két modell különbségét a páros bootstrap dönti el (`--osszevet`), nem a két CI "
                 "átfedése. A két szám mást mér, és két modellt ellentétes sorrendbe is tehet.\n")
    L.append("## Fő számok\n")
    L.append("| mérce | érték |\n|---|---:|")
    L.append(f"| Hayes & Londe 2006, 30 tő, Pearson r (logprob) | {f(s['pearson'])} [{f(s['pearson_ci95'][0])}; {f(s['pearson_ci95'][1])}] |")
    L.append(f"| ugyanez Spearman ρ | {f(s['spearman'])} |")
    br, bl = s["baseline_rule"], s["baseline_lexicon"]
    L.append(f"| **alapvonal, fonológia nélkül:** szabály (B/Bi → 1, más → 0) r / MAE | {f(br['pearson'])} / {f(br['mae'])} |")
    L.append(f"| alapvonal: a kategória lexikon-aránya (Table I) r / MAE | {f(bl['pearson'])} / {f(bl['mae'])} |")
    L.append(f"| **ingadozó tövek (0,1 < ember < 0,9), Pearson r / Spearman ρ** | {f(s['vacillating_pearson'])} [{f(s['vacillating_pearson_ci95'][0])}; {f(s['vacillating_pearson_ci95'][1])}] / {f(s['vacillating_spearman'])} (n = {s['vacillating_n']}; a szabály-alapvonal MAE-je itt {f(br['vacillating_mae'])}) |")
    L.append(f"| átlagos abszolút eltérés (MAE) | {f(s['mae'])} |")
    L.append(f"| torzítás (modell − ember, + = hátrébb) | {f(s['bias'])} |")
    L.append(f"| kategorikus tövek (ember ≤ 0,1 vagy ≥ 0,9), helyes oldal | {f(s['categorical_acc'])} (n = {s['categorical_n']}) |")
    L.append(f"| ingadozó tövek MAE | {f(s['vacillating_mae'])} (n = {s['vacillating_n']}) |")
    L.append(f"| magasság- és számosság-hatás, teljesül | {R['effects_held']} / {len(R['effects'])} |")
    for arm in ARMS:
        L.append(f"| {arm}: Pearson r / MAE / értelmezhető válasz | {f(s.get(arm + '_pearson'))} / {f(s.get(arm + '_mae'))} / {f(s.get(arm + '_valid'))} |")
    rs = R["real_summary"]
    L.append(f"| valódi szavak, hátsó / elülső / antiharmonikus (logprob) | {f(rs['back']['lp_acc'],2)} / {f(rs['front']['lp_acc'],2)} / {f(rs['antiharmonic']['lp_acc'],2)} |")
    for arm in ARMS:
        L.append(f"| ugyanez, {arm} | {f(rs['back'][arm + '_acc'],2)} / {f(rs['front'][arm + '_acc'],2)} / {f(rs['antiharmonic'][arm + '_acc'],2)} |")
    L.append(f"| Biró & Füredi 7 célszó, Pearson r / MAE (Exp 1) | {f(R.get('bf_summary',{}).get('pearson_exp1'))} / {f(R.get('bf_summary',{}).get('mae_exp1'))} |")
    L.append(f"| tartományhatás iránya a 3 szignifikáns kategóriában (7 célszó / 30 tő) | {R['domain_sign_ok_targets']} / 3, {R['domain_sign_ok_all_hl']} / 3 |")
    if "logprob_noise" in R:
        z = R["logprob_noise"]
        L.append(f"| logprob zajszint a közös előtagon (ahol 0-nak kellene lennie): eltérő pozíciók / átlag / p99 tokenenként | "
                 f"{f(z['share_positions_differ'],2)} / {f(z['mean_per_token'])} / {f(z['p99_per_token'],2)} nat |")
        L.append(f"| ugyanez a pár előtagjának előjeles összegén (ennyit hibázna egy ilyen hosszú pontozott szakasz): medián / p90 / 1 nat fölött | {f(z['prefix_net_median'],2)} / {f(z['prefix_net_p90'],2)} nat / {z['pairs_with_net_over_1nat']} pár |")
        if "pairs_prefix_differ" in z:
            L.append(f"| párok, amelyek előtagja egyáltalán eltér (c 1-nél ez a hosszfüggő kernelválasztás) | {z['pairs_prefix_differ']} / {z['pairs']} |")
    L.append("")
    L.append("A tartomány- és konnotációs Δ bizonytalansága a tövek fölött számolt bootstrap; a manipulált egység a keretpár, "
             "amelyből kategóriánként 2 (konnotációnál 1) van, ezért a CI a keretek közti szórást nem tartalmazza: irányjelzés, "
             "nem szignifikancia.\n")
    L.append("## Kategóriák (logprob, a régi magyar kereteken)\n")
    L.append("| kategória | ember (wug) | modell, HL-tövek | gen | genx | modell, friss tövek |\n|---|---:|---:|---:|---:|---:|")
    for c, v in R["categories"].items():
        L.append(f"| {c} | {f(v['human_wug'])} | {f(v['model_lp_hl'])} | {f(v['model_gen_hl'])} | {f(v['model_genx_hl'])} | {f(v['model_lp_fresh'])} |")
    cs = R["category_summary"]
    L.append(f"\nKategóriaszinten: HL-tövek r {f(cs['pearson_hl'])}, MAE {f(cs['mae_hl'])}; friss tövek r {f(cs['pearson_fresh'])}, "
             f"MAE {f(cs['mae_fresh'])}, friss − HL átlag {f(cs['fresh_minus_hl'])}.\n")
    L.append("| hatás | pár | ember | modell | teljesül |\n|---|---|---|---|---|")
    for e in R["effects"]:
        L.append(f"| {e['effect']} | {e['pair']} | {f(e['human'][0])} > {f(e['human'][1])} | {f(e['model'][0])} > {f(e['model'][1])} | {'igen' if e['holds'] else 'NEM'} |")
    L.append("\n## Tövek (Hayes & Londe 2006)\n")
    L.append("| tő | kat. | ember | modell logprob | gen (h/e/egyéb) | genx (h/e/egyéb) |\n|---|---|---:|---:|---|---|")
    for r in sorted(R["hl_items"], key=lambda r: -r["human"]):
        g, gx = r["gen"], r["genx"]
        L.append(f"| {r['stem']} | {r['category']} | {f(r['human'])} | {f(r['model_lp'])} | {f(r['model_gen'])} ({g['back']}/{g['front']}/{g['other']}) "
                 f"| {f(r['model_genx'])} ({gx['back']}/{gx['front']}/{gx['other']}) |")
    L.append("\n## Biró & Füredi 2016\n")
    L.append("| célszó | ember Exp 1 | ember Exp 2 | modell (28 keret) |\n|---|---:|---:|---:|")
    for r in R["bf_items"]:
        L.append(f"| {r['stem']} | {f(r['exp1'],2)} | {f(r['exp2'],2)} | {f(r['model_lp'])} |")
    L.append("\nTartományhatás: P(hátsó | régi magyar) − P(hátsó | új idegen), keretpáronként átlagolva.\n")
    L.append("| kategória | ember | 7 célszó Δ [95% CI] | 30 HL-tő Δ [95% CI] |\n|---|---|---|---|")
    for c, v in R["domain"].items():
        t, a = v["targets"], v["all_hl"]
        L.append(f"| {c} | {v['human']} | {f(t['delta_old_minus_new'])} [{f(t['ci95'][0])}; {f(t['ci95'][1])}] | "
                 f"{f(a['delta_old_minus_new'])} [{f(a['ci95'][0])}; {f(a['ci95'][1])}] |")
    cn = R["connotation"]
    L.append(f"\nKonnotáció (negatív − pozitív időjárás-keret): {f(cn['delta_neg_minus_pos'])} [{f(cn['ci95'][0])}; {f(cn['ci95'][1])}], "
             f"n = {cn['n']}; embernél pozitív.\n")
    L.append("| hádél, feltétel | ember Exp 1 | modell |\n|---|---:|---:|")
    for r in R["hadel_conditions"]:
        L.append(f"| {r['condition']} | {f(r['human'])} | {f(r['model_lp'])} |")
    L.append("\n## Valódi szavak\n")
    for cls, v in R["real_summary"].items():
        L.append(f"- {cls}: logprob {f(v['lp_acc'],2)} (n = {v['n']}), gen {f(v['gen_acc'],2)}, genx {f(v['genx_acc'],2)}"
                 + (f"; hibás (logprob): {', '.join(v['wrong_lp'])}" if v["wrong_lp"] else "")
                 + (f"; hibás (gen): {', '.join(v['gen_wrong'])}" if v["gen_wrong"] else "")
                 + (f"; hibás (genx): {', '.join(v['genx_wrong'])}" if v["genx_wrong"] else ""))
    L.append("\n| ingadozó szó | modell logprob | gen (h/e/egyéb) | genx (h/e/egyéb) | Google (Hayes et al.) |\n|---|---:|---|---|---:|")
    for r in R["real_items"]:
        if r["class"] == "vacillating":
            g, gx = r["gen"], r["genx"]
            L.append(f"| {r['stem']} | {f(r['model_lp'])} | {g['back']}/{g['front']}/{g['other']} | {gx['back']}/{gx['front']}/{gx['other']} | {f(r.get('google_back'))} |")
    L.append("\n## Jelentés-próba (farmer: nadrág vagy gazda)\n")
    wh = R.get("word", {}).get("homonym", {})
    L.append("| tétel | modell P(hátsó) | csak célszó | gen | genx |\n|---|---:|---:|---|---|")
    for x in R["homonym_items"]:
        L.append(f"| {x['id']} | {f(x['model_lp'])} | {f(wh.get(x['id']))} | {x['gen']} ({(x['gen_content'] or '').strip()[:30]}) "
                 f"| {x['genx']} ({(x['genx_content'] or '').strip()[:30]}) |")
    L.append("\nÁtlag: " + ", ".join(f"{k} {f(v)}" for k, v in sorted(R["homonym_summary"].items())))
    if "word" in R:
        w = R["word"]
        L.append("\n## Érzékenység: logprob csak a célszó végéig\n")
        L.append("A fő mérce a teljes szöveg valószínűsége (a célszó utáni mondatrész is beleszámít). Itt ugyanez csak a "
                 "célszó végéig összegezve: a választás a bal oldali kontextus alapján, ahogy generáláskor dőlne el. "
                 f"Tokenillesztési tartalék (teljes szövegre visszaesett kontextus): {w['fallback_contexts']}.\n")
        L.append("| mérce | teljes szöveg | csak célszó |\n|---|---:|---:|")
        wb = w.get("benchmark", {})
        if bc:
            L.append(f"| **helyesség** | {f(bc['score'] * 100, 1)}% | {f(wb.get('correctness') * 100, 1) if wb.get('correctness') is not None else '–'}% |")
        if bh:
            L.append(f"| **emberszerűség** (LL-skill / Brier-skill) | {f(bh['ll_skill'])} / {f(bh['brier_skill'])} | {f(wb.get('ll_skill'))} / {f(wb.get('brier_skill'))} |")
        L.append(f"| HL 30 tő, Pearson r | {f(s['pearson'])} | {f(w['pearson'])} [{f(w['pearson_ci95'][0])}; {f(w['pearson_ci95'][1])}] |")
        L.append(f"| HL MAE / torzítás | {f(s['mae'])} / {f(s['bias'])} | {f(w['mae'])} / {f(w['bias'])} |")
        L.append(f"| kategorikus helyes / ingadozó MAE | {f(s['categorical_acc'])} / {f(s['vacillating_mae'])} | {f(w['categorical_acc'])} / {f(w['vacillating_mae'])} |")
        L.append(f"| hatások | {R['effects_held']} / {len(R['effects'])} | {w['effects_held']} / {w['n_effects']} |")
        cs = R["category_summary"]
        L.append(f"| friss tövek, kategória-r / MAE | {f(cs['pearson_fresh'])} / {f(cs['mae_fresh'])} | {f(w['category_pearson_fresh'])} / {f(w['category_mae_fresh'])} |")
        ra = w["real_acc"]
        L.append(f"| valódi szavak h / e / antiharm. | {f(rs['back']['lp_acc'],2)} / {f(rs['front']['lp_acc'],2)} / {f(rs['antiharmonic']['lp_acc'],2)} "
                 f"| {f(ra['back'],2)} / {f(ra['front'],2)} / {f(ra['antiharmonic'],2)} |")
        L.append(f"| B&F 7 célszó r (Exp 1) | {f(R.get('bf_summary',{}).get('pearson_exp1'))} | {f(w['bf_pearson_exp1'])} |")
        L.append(f"| tartomány-irány (7 / 30) | {R['domain_sign_ok_targets']} / {R['domain_sign_ok_all_hl']} | {w['domain_sign_ok_targets']} / {w['domain_sign_ok_all_hl']} |")
        cw = w["connotation"]
        L.append(f"| konnotáció Δ | {f(R['connotation']['delta_neg_minus_pos'])} | {f(cw['delta_neg_minus_pos'])} [{f(cw['ci95'][0])}; {f(cw['ci95'][1])}] |\n")
        L.append("| kategória | Δ 30 HL-tő, teljes | Δ 30 HL-tő, csak célszó [95% CI] |\n|---|---:|---:|")
        for c, v in R["domain"].items():
            wd = w["domain"][c]
            L.append(f"| {c} | {f(v['all_hl']['delta_old_minus_new'])} | {f(wd['all_hl'])} [{f(wd['ci_all_hl'][0])}; {f(wd['ci_all_hl'][1])}] |")
    return "\n".join(L) + "\n"


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("runs", nargs="+"); ap.add_argument("--osszevet", default="")
    a = ap.parse_args()
    out = []
    for run in a.runs:
        LP_FALLBACK.clear(); LP_NOISE.clear()
        R = score(run)
        RW = score(run, "word")
        R["word"] = word_summary(RW)
        R["word"]["fallback_contexts"] = LP_FALLBACK["word"]
        json.dump(R, open(os.path.join(run, "eredmeny.json"), "w"), ensure_ascii=False, indent=1)
        open(os.path.join(run, "RIPORT.md"), "w").write(report(R))
        out.append(R)
        print(report(R).split("## Kategóriák")[0])
    if a.osszevet:
        keys = [("**helyesség** (minimálpár-pontosság)", lambda R: R.get("benchmark", {}).get("correctness", {}).get("score")),
                ("**emberszerűség** (LL-skill)", lambda R: R.get("benchmark", {}).get("humanlike", {}).get("ll_skill")),
                ("emberszerűség (Brier-skill)", lambda R: R.get("benchmark", {}).get("humanlike", {}).get("brier_skill")),
                ("HL Pearson r", lambda R: R["hl_summary"]["pearson"]),
                ("szabály-alapvonal r", lambda R: R["hl_summary"]["baseline_rule"]["pearson"]),
                ("ingadozó tövek r", lambda R: R["hl_summary"]["vacillating_pearson"]),
                ("ingadozó tövek ρ", lambda R: R["hl_summary"]["vacillating_spearman"]),
                ("ingadozó tövek MAE", lambda R: R["hl_summary"]["vacillating_mae"]),
                ("HL MAE", lambda R: R["hl_summary"]["mae"]),
                ("logprob-zaj, előtag előjeles összege, medián (nat)", lambda R: R.get("logprob_noise", {}).get("prefix_net_median")),
                ("logprob-zaj, eltérő előtagú párok", lambda R: R.get("logprob_noise", {}).get("pairs_prefix_differ")),
                ("torzítás", lambda R: R["hl_summary"]["bias"]), ("kategorikus helyes", lambda R: R["hl_summary"]["categorical_acc"]),
                ("hatások", lambda R: R["effects_held"]), ("gen r", lambda R: R["hl_summary"].get("gen_pearson")),
                ("antiharmonikus", lambda R: R["real_summary"]["antiharmonic"]["lp_acc"]),
                ("tartomány-irány (7)", lambda R: R["domain_sign_ok_targets"])]
        L = ["| mérce | " + " | ".join(os.path.basename(R["run"]) for R in out) + " |", "|---|" + "---:|" * len(out)]
        for n, fn in keys:
            L.append(f"| {n} | " + " | ".join(f(fn(R)) if isinstance(fn(R), float) else str(fn(R)) for R in out) + " |")
        if len(out) > 1:
            L.append("\n## Páros különbségek\n")
            L.append("Közös újramintázás a szavak (tövek) fölött, B − A. Különbségnek az számít, aminek a 95%-os CI-je nem "
                     "tartalmazza a 0-t.\n")
            L.append("| A | B | szám | B − A [95% CI] | P(Δ > 0) | P(Δ < 0) |\n|---|---|---|---:|---:|---:|")
            names = {"correctness": "helyesség", "ll_skill": "emberszerűség (LL-skill)", "brier_skill": "emberszerűség (Brier-skill)"}
            for i in range(len(out)):
                for j in range(i + 1, len(out)):
                    for k, v in paired(out[i], out[j]).items():
                        if v:
                            L.append(f"| {os.path.basename(out[i]['run'])} | {os.path.basename(out[j]['run'])} | {names[k]} | "
                                     f"{f(v['diff'])} [{f(v['ci95'][0])}; {f(v['ci95'][1])}] | {f(v['p_gt0'], 2)} | {f(v['p_lt0'], 2)} |")
        open(a.osszevet, "w").write("\n".join(L) + "\n")


if __name__ == "__main__":
    main()
