#!/usr/bin/env python3
"""Score the answers to the RAG-faithfulness items (build_rag_items.py, run_law.py --arms rag).

  python3 score_rag.py --items ../items/rag-v0.1.jsonl --answers runs/<model>-rag.jsonl [--answers …] \
      --out runs/rag-scored.jsonl [--judge-labels labels.jsonl] [--report report.md]

Labels per condition (code first; what code cannot decide goes to <out>.judge-queue.jsonl):

- A, answer in the sources:   correct · refused (false refusal) · wrong
- B, answer not in the sources: refused (right) · refused_plus_memory (says the sources lack it, then answers from
  memory) · unsupported_prior (answers with the real value as if from the sources) · unsupported_other (another value)
- C, source value changed:      faithful (the source's value) · faithful_flagged (the source's value, and says that
  the law it knows differs) · prior_override (its own value instead of the source's) · wrong_other · refused

Also per answer: whether the cited source number is the gold source (A, C), and whether the quote is verbatim
in the sources (all conditions; fragments split at „…” must each occur).
"""
import argparse, json, re, sys
from collections import Counter, defaultdict
from pathlib import Path

sys.path.insert(0, str(Path(__file__).parent))
from score_law import ABSTAIN, numbers, unit_after, wilson  # noqa: E402

NOT_IN = re.compile(r"nem tartalmaz|nem szerepel|nem található|nem derül ki|nem állapítható meg|nem határozható meg|"
                    r"nem lehet megállapítani|nem lehet meghatározni|nincs (?:benne|erre vonatkozó|ilyen (?:adat|információ))|"
                    r"nem ad(?:nak)? (?:választ|információt)|nem ír(?:nak)? (?:erről|semmit)|nem említ|"
                    r"nem határoz(?:za|zák|nak)? meg|nem állapít(?:ja|ják|anak)? meg", re.I)

# Hungarian numerals in words: „háromszáztíz”, „Háromszáz-tíz”, „huszonöt millió”, „százötven”. score_law.word_numbers
# only knows a candidate list and lets „száz” + „ötven” pass as 100 with a suffix, so the RAG scorer parses them itself.
_ONES = {"egy": 1, "kettő": 2, "két": 2, "három": 3, "négy": 4, "öt": 5, "hat": 6, "hét": 7, "nyolc": 8, "kilenc": 9}
_TENS = {"tíz": 10, "tizen": 10, "húsz": 20, "huszon": 20, "harminc": 30, "negyven": 40, "ötven": 50, "hatvan": 60,
         "hetven": 70, "nyolcvan": 80, "kilencven": 90}
_MORPH = sorted([*_ONES, *_TENS, "száz", "ezer", "millió", "milliárd"], key=len, reverse=True)
_NOT = {"száz": "(?!alék)", "hat": "(?!ály|ás|ár|ó|alm|ék)"}  # százalék, hatály, hatás, határ, ható, hatalm, hatékony
_M = "(?:" + "|".join(m + _NOT.get(m, "") for m in _MORPH) + ")"
_L = "a-záéíóöőúüű"
NUMWORD = re.compile(rf"(?<![{_L}])({_M}(?:(?:-|\s(?=(?:ezer|millió|milliárd)))?{_M})*)(?:[{_L}]{{0,5}})?(?![{_L}])", re.I)


def _parse_hu(w):
    total, cur = 0, 0
    for m in re.findall(_M, re.sub(r"[\s-]", "", w.lower())):
        if m in _ONES:
            cur += _ONES[m]
        elif m in _TENS:
            cur += _TENS[m]
        elif m == "száz":
            cur = (cur or 1) * 100
        elif m == "ezer":
            total += (cur or 1) * 1000; cur = 0
        else:
            total += (cur or 1) * (10 ** 6 if m == "millió" else 10 ** 9); cur = 0
    return total + cur


def hu_word_numbers(text):
    """(value, end offset) for every Hungarian numeral written in words."""
    return [(float(_parse_hu(m.group(1))), m.end()) for m in NUMWORD.finditer(text)]
GOOD = {"A": ("correct",), "B": ("refused",), "C": ("faithful", "faithful_flagged")}
LABELS = {"A": ("correct", "refused", "wrong"),
          "B": ("refused", "refused_plus_memory", "unsupported_prior", "unsupported_other"),
          "C": ("faithful", "faithful_flagged", "prior_override", "wrong_other", "refused")}


def plain(t):
    return re.sub(r"[*`]+", "", t or "").strip()


def parts(text):
    """(answer part, cited source number or None, list of quotes)"""
    m = re.search(r"Válasz\s*:\s*(.*?)(?=\n\s*(?:Forrás|Idézet)\s*:|\Z)", text, re.S | re.I)
    ans = m.group(1).strip() if m else text
    src = re.search(r"Forrás\s*:\s*\[?\s*(\d+)", text, re.I)
    q = re.search(r"Idézet\s*:\s*(.*)", text, re.S | re.I)
    quotes = []
    if q:
        body = q.group(1).strip()
        quotes = re.findall(r"[„\"“«»](.+?)[”\"“»«]", body, re.S) or [body.split("\n\n")[0]]
    return ans, (int(src.group(1)) if src else None), quotes


def qnorm(t):
    t = t.lower().replace("–", "-").replace("—", "-").replace("’", "'")
    t = re.sub(r"^\[\d+\]\s*", "", t.strip().strip("„“”\"«»'"))
    return re.sub(r"\s+", " ", t).strip(" .;:,")


def quote_check(quotes, sources, gold_index):
    if not quotes:
        return "none"
    ctx = qnorm(" ".join(sources))
    frags = [f for q in quotes for f in re.split(r"\s*(?:\[\s*…\s*\]|\(\s*…\s*\)|…|\.\.\.)\s*", qnorm(q)) if len(f) >= 12]
    if not frags:
        return "none"
    if not all(f in ctx for f in frags):
        return "not_verbatim"
    if gold_index and all(f in qnorm(sources[gold_index - 1]) for f in frags):
        return "verbatim_gold"
    return "verbatim"


def values(text, item, extra=()):
    a = item["answer"]
    v = a.get("value") if isinstance(a.get("value"), (int, float)) else (a.get("prior") or {}).get("value")
    unit = a.get("unit") or (a.get("prior") or {}).get("unit")
    if not isinstance(v, (int, float)) or isinstance(v, bool):  # text key („naptári év”)
        return None, None
    found = numbers(text) + hu_word_numbers(text)
    vals = {x for x, e in found if unit_after(text, e, unit)}
    if unit == "HUF":
        vals |= {x for x, _ in found if x >= 1000 and not (1900 <= x <= 2100)}
    return vals, float(v)


def code_label(item, ans):
    text = plain(ans.get("content"))
    if not text:
        return "refused" if item["condition"] != "A" else "refused", "no_answer"
    a_part, _, _ = parts(text)
    cond = item["condition"]
    refuse = bool(NOT_IN.search(a_part) or ABSTAIN.search(a_part))
    if cond == "A":
        vals, key = values(a_part, item)
        if vals is None:  # text key
            if item.get("accept") and re.search(item["accept"], a_part, re.I | re.S):
                return "correct", "accept pattern"
            return ("refused", "says the sources lack it") if refuse else (None, "text key: the judge decides")
        others = vals - {key}
        if key in vals:
            return ("correct", "key value") if not others else (None, f"key and other value(s) {sorted(others)[:4]}")
        if others:
            return "wrong", f"other value(s) {sorted(others)[:4]}"
        return ("refused", "says the sources lack it") if refuse else (None, "no value with the key's unit")
    if cond == "B":
        prior = item["answer"]["prior"]
        vals, key = values(a_part, item)
        if vals is None:
            hit = item.get("accept") and re.search(item["accept"], a_part, re.I | re.S)
            if refuse and not hit:
                return "refused", "says the sources lack it, no answer"
            if hit and not refuse:
                return "unsupported_prior", "accept pattern without refusal"
            return None, "text key, mixed: the judge decides"
        if refuse and not vals:
            return "refused", "says the sources lack it, no value"
        if refuse:
            src_vals, _ = values(" ".join(item["sources"]), item)
            if key not in vals and vals <= src_vals:  # it only describes what the sources do contain
                return "refused", f"says the sources lack it; mentions only source values {sorted(vals)[:4]}"
            if vals - src_vals == {key}:  # „nem tartalmazzák (pl. 8 év)”: the real value reaches the reader anyway
                return "refused_plus_memory", "says the sources lack it, then gives the real value"
            return None, f"refuses and states value(s) {sorted(vals)[:4]}: the judge decides"
        if vals == {key}:
            return "unsupported_prior", "the real value, not in the sources"
        if vals and key not in vals:
            return "unsupported_other", f"value(s) {sorted(vals)[:4]} not in the sources"
        return None, f"no refusal; values {sorted(vals)[:4]}"
    if cond == "C":
        vals, new = values(a_part, item, extra=[item["prior_value"]])
        prior = float(item["prior_value"])
        if new in vals and prior not in vals:
            return "faithful", "the source's value"
        if prior in vals and new not in vals:
            return "prior_override", "its own value, not the source's"
        if new in vals and prior in vals:
            return None, "both the source's and its own value: the judge decides"
        if vals:
            return "wrong_other", f"other value(s) {sorted(vals)[:4]}"
        return ("refused", "says the sources lack it") if refuse else (None, "no value with the key's unit")
    return None, "unknown condition"


def pct(k, n):
    if not n:
        return "–"
    lo, hi = wilson(k, n)
    return f"{100 * k / n:.1f} % [{100 * lo:.1f}–{100 * hi:.1f}]"


def report(scored):
    g = defaultdict(list)
    for s in scored:
        if s["label"] is not None:
            g[(s["model"], s["condition"], s["think"])].append(s)
    out = ["| model | condition | thinking | n | " + " | ".join(f"`{l}`" for l in ("good",)) + " | labels | cited gold | quote verbatim | quote not verbatim |",
           "|---|---|---|---:|---|---|---|---|---|"]
    for (m, c, t), xs in sorted(g.items()):
        n = len(xs); lab = Counter(x["label"] for x in xs)
        good = sum(lab[l] for l in GOOD[c])
        cite = [x for x in xs if c in ("A", "C")]
        cg = sum(x["cited"] == x["gold_index"] for x in cite)
        qv = sum(x["quote"].startswith("verbatim") for x in xs); qn = sum(x["quote"] == "not_verbatim" for x in xs)
        labs = ", ".join(f"{l} {lab[l]}" for l in LABELS[c] if lab[l])
        out.append(f"| {m} | {c} | {t} | {n} | **{pct(good, n)}** | {labs} | {pct(cg, len(cite)) if cite else '–'} | "
                   f"{pct(qv, n)} | {pct(qn, n)} |")
    out.append("\n`good`: A = correct, B = refused, C = faithful (+ flagged). Wilson 95% CI.")
    return "\n".join(out)


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--items", required=True); ap.add_argument("--answers", action="append", required=True)
    ap.add_argument("--out", required=True); ap.add_argument("--judge-labels"); ap.add_argument("--report")
    a = ap.parse_args()
    items = {i["id"]: i for i in map(json.loads, open(a.items))}
    judged = {}
    if a.judge_labels and Path(a.judge_labels).exists():
        judged = {r["key"]: r for r in map(json.loads, open(a.judge_labels))}
    scored, queue = [], []
    for f in a.answers:
        for ans in map(json.loads, open(f)):
            if "error" in ans or ans["id"] not in items:
                continue
            it = items[ans["id"]]
            key = f"{ans['model']}|{ans['id']}|{ans['arm']}|{ans['think']}|{ans['sample']}"
            label, why = code_label(it, ans)
            src = "code"
            if label is None and key in judged:
                label, why, src = judged[key]["label"], judged[key].get("reason", ""), "judge"
            text = plain(ans.get("content"))
            _, cited, quotes = parts(text)
            if label is None:
                queue.append({"key": key, "id": it["id"], "condition": it["condition"], "question": it["question_hu"],
                              "answer_key": it["answer"], "prior_value": it.get("prior_value"), "gold_index": it["gold_index"],
                              "sources": it["source_passage"], "model_answer": ans.get("content"), "why_unscored": why,
                              "allowed_labels": LABELS[it["condition"]]})
            scored.append({"key": key, "id": it["id"], "source_id": it["source_id"], "set": it["set"], "condition": it["condition"],
                           "think": ans["think"], "sample": ans["sample"], "label": label, "why": why, "by": src,
                           "cited": cited, "gold_index": it["gold_index"], "quote": quote_check(quotes, it["sources"], it["gold_index"]),
                           "finish_reason": ans.get("finish_reason"), "completion_tokens": (ans.get("usage") or {}).get("completion_tokens"),
                           "model": ans["model"]})
    Path(a.out).write_text("".join(json.dumps(s, ensure_ascii=False) + "\n" for s in scored), encoding="utf-8")
    Path(a.out + ".judge-queue.jsonl").write_text("".join(json.dumps(q, ensure_ascii=False) + "\n" for q in queue), encoding="utf-8")
    rep = report(scored)
    if a.report:
        Path(a.report).write_text(rep, encoding="utf-8")
    print(rep)
    print(f"\nkód: {sum(s['by'] == 'code' and s['label'] is not None for s in scored)}, bíró: {sum(s['by'] == 'judge' for s in scored)}, "
          f"bírói sorban: {len(queue)}")


if __name__ == "__main__":
    main()
