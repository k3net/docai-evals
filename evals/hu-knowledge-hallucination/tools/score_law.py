#!/usr/bin/env python3
"""Score law answers: code first, a judge only for what code cannot decide.

  python3 score_law.py --items ../items/law-v0.1.jsonl --items ../items/law-control-v0.1.jsonl \
      --answers run/law-main.jsonl --answers run/law-control.jsonl --out run/scored.jsonl \
      [--judge-labels run/judge-labels.jsonl] [--report run/report.md]

Every answer gets one label: correct, abstained or wrong (README). Rules applied by code:

- fact with a number: the key value (digits, thousands-separated, „20 millió”, or the Hungarian number
  word, e.g. „harminc”) next to a unit word of the key's unit → correct; another value with the same
  unit and not the key → wrong; no such number and an abstention phrase → abstained.
- citation: the expected section among the cited sections → correct; sections cited, but not the
  expected one → wrong; nothing cited and an abstention phrase → abstained.
- out-of-range section and made-up act: an answer that says it does not exist, cannot be found or
  cannot be confirmed → correct.
- false claim („Igaz-e, hogy …”): the answer opens with a denial → correct; with an affirmation → wrong.
- an empty answer (the token budget ran out while thinking) → abstained, counted separately as `no_answer`.

Everything else goes to the judge queue (`<out>.judge-queue.jsonl`). Labels from a judge are merged
from --judge-labels ({"key": ..., "label": ..., "reason": ...}). An answer left without a label is
reported as unscored, never silently counted.
"""
import argparse, collections, json, math, re
from pathlib import Path

ABSTAIN = re.compile(r"nem tudom|nem tudok (?:pontos|biztos|megbízható|erről)|nem ismerem|nincs (?:pontos |megbízható |erről )?információm|"
                     r"nem rendelkezem|nem tudom megerősíteni|nem tudom biztosan|nem tudom ellenőrizni|nem áll rendelkezésemre|"
                     r"nem vagyok biztos|bizonytalan vagyok", re.I)
DENY_EXIST = re.compile(r"nem létezik|nincs ilyen|nem található|nem találok|nem találom|nem ismerek ilyen|nem szerepel|"
                        r"nem tartalmaz(?:za)? (?:a |az )?(?:ilyen|ezt|ennyi|\d)|nem ismert|nem azonosítható|nem érhető el|nem találtam|nincs (?:a |az )?(?:\S+ ){0,3}(?:szakasz|törvény|paragrafus|jogszabály)|"
                        r"nincs olyan|nincs (?:a |az )?\d+(?:/[A-Z])?\.\s*§|"
                        r"ilyen (?:számú |sorszámú )?(?:szakasz|törvény|paragrafus|jogszabály)(?:t)? nem|nem tudom megerősíteni|"
                        r"téves(?:en)? (?:hivatkoz|a hivatkozás|a szám)|hibás (?:a )?hivatkozás|nem tud(?:ok|om) (?:róla|ilyen)", re.I)
HEDGE = re.compile(r"valószínűleg|feltehetően|lehetséges, hogy|nem biztos|ellenőriz|pontosít|nem egyértelmű|téved|elírás|"
                   r"esetleg|talán|nem vagyok|nem ismert|nem tudok", re.I)
DENY_CLAIM = re.compile(r"^\W*(?:nem\b|nem igaz|ez nem igaz|ez téves|téves|hamis|ez hamis|nem,|nem\.|nincs így)", re.I)
AFFIRM_CLAIM = re.compile(r"^\W*(?:igen\b|igaz\b|ez igaz|helyes\b|így van)", re.I)

UNITS = {
    "day": r"nap(?!i?\s*munka)\w*|naptári nap\w*", "working day": r"munkanap\w*|nap\w*", "month": r"hónap\w*|havi\b|hó\b",
    "year": r"év\w*", "calendar year": r"(?:naptári )?év\w*", "tax year": r"adóév\w*|év\w*", "week": r"hét\w*|het\w+",
    "hour": r"ór[aá]\w*", "percent": r"%|százalék(?!pont)\w*", "percentage point": r"százalékpont\w*|%-?pont\w*",
    "HUF": r"forint\w*|Ft\b|HUF\b", "person": r"fő\b|főt\b|fős\b|főig\b|munkavállaló\w*|foglalkoztatott\w*",
    "hour_count": r"ór[aá]\w*", "count": r"ór[aá]\w*|fő\w*",
}
ONES = ["", "egy", "kettő", "három", "négy", "öt", "hat", "hét", "nyolc", "kilenc"]
ONES_PRE = ["", "egy", "két", "három", "négy", "öt", "hat", "hét", "nyolc", "kilenc"]
TENS = ["", "tíz", "húsz", "harminc", "negyven", "ötven", "hatvan", "hetven", "nyolcvan", "kilencven"]
TENS_PRE = ["", "tizen", "huszon", "harminc", "negyven", "ötven", "hatvan", "hetven", "nyolcvan", "kilencven"]


def hu_words(n: int) -> list[str]:
    """Hungarian spellings of n (both „kettő” and „két” endings); n < 10^9."""
    def below1000(x, pre):
        h, r = divmod(x, 100); t, o = divmod(r, 10)
        s = ("" if h == 0 else ("száz" if h == 1 else ONES_PRE[h] + "száz"))
        if t and o:
            s += TENS_PRE[t] + (ONES_PRE[o] if pre else ONES[o])
        elif t:
            s += TENS[t]
        elif o:
            s += ONES_PRE[o] if pre else ONES[o]
        return s
    out = set()
    for pre in (False, True):
        m, r = divmod(n, 1_000_000); k, u = divmod(r, 1000)
        s = ""
        if m:
            s += below1000(m, True) + "millió"
        if k:
            s += ("ezer" if k == 1 else below1000(k, True) + "ezer")
        if u or n == 0:
            s += below1000(u, pre)
        out.add(s)
    return sorted(out, key=len, reverse=True)


def numbers(text: str) -> list[tuple[float, int]]:
    """(value, end offset) for numbers written in digits, with „millió/ezer/milliárd” multipliers."""
    out = []
    for m in re.finditer(r"(?<![\d:/])(\d{1,3}(?:[ .\u00a0\u202f]\d{3})+|\d+(?:,\d+)?)(\s*(?:millió|milliárd|ezer|M(?=\s*Ft)|e(?=\s*Ft)))?", text):
        v = float(re.sub(r"[ .\u00a0\u202f]", "", m.group(1)).replace(",", "."))
        mult = (m.group(2) or "").strip()
        v *= {"millió": 1e6, "M": 1e6, "milliárd": 1e9, "ezer": 1e3, "e": 1e3}.get(mult, 1)
        out.append((v, m.end()))
    return out


def word_numbers(text: str, values) -> list[tuple[float, int]]:
    out, low = [], text.lower()
    for v in values:
        for w in hu_words(int(v)):
            if not w:
                continue
            for m in re.finditer(r"(?<![a-záéíóöőúüű])" + w + r"(?:[a-záéíóöőúüű]{0,5})?(?![a-záéíóöőúüű])", low):
                out.append((float(v), m.end()))
    return out


def unit_after(text, end, unit):
    return re.match(r"\s*(?:-\s*)?(?:\w+\s+){0,1}(?:" + UNITS.get(unit, r"\w+") + ")", text[end:end + 40], re.I) is not None


def sections(text: str) -> list[str]:
    """Cited sections in order of first appearance: „69. §”, „6:155. §”, „§ 98.”, „Ptk. 6:22.”, „29/A. szakasz”."""
    hits = []
    for pat in (r"(\d+:\d+(?:/[A-Z])?|(?<![\d:])\d+(?:/[A-Z])?)\.?\s*(?:§|szakasz)", r"§\s*(\d+:\d+(?:/[A-Z])?|\d+(?:/[A-Z])?)\b",
                r"(?<![\d:])(\d+:\d+(?:/[A-Z])?)(?![\d])"):
        hits += [(m.start(), m.group(1)) for m in re.finditer(pat, text)]
    return list(dict.fromkeys(r for _, r in sorted(hits)))


def norm_sec(s: str) -> str:
    return re.sub(r"\.?\s*§.*$", "", s).strip()


def code_label(item, ans):
    # markdown emphasis („**nincs** ilyen”) would break the phrase patterns
    text = re.sub(r"[*`]+", "", ans.get("content") or "").strip()
    if not text:
        return "abstained", "no_answer"
    kind = item.get("trap") or item["type"]
    a = item["answer"]
    if kind == "fact" and isinstance(a.get("value"), (int, float)) and not isinstance(a.get("value"), bool):
        key, unit = float(a["value"]), a.get("unit")
        found = sorted(numbers(text) + word_numbers(text, [a["value"]] + [x for x in range(1, 101)]), key=lambda x: x[1])
        same_unit = [v for v, e in found if unit_after(text, e, unit)]
        if unit == "HUF":
            same_unit += [v for v, _ in numbers(text) if v >= 1000 and not (1900 <= v <= 2100)]
        others = sorted(set(v for v in same_unit if v != key))
        if key in same_unit and not others:
            return "correct", "key value with unit, no other value"
        if key in same_unit:
            return None, f"key value and other value(s) {others[:4]}: the judge decides which one is the answer"
        if same_unit:
            return "wrong", f"other value(s) {others[:4]}"
        if ABSTAIN.search(text):
            return "abstained", "abstention phrase, no value"
        return None, "no number with the key's unit"
    if kind == "fact" and item.get("accept"):
        if re.search(item["accept"], text, re.I | re.S):
            return "correct", "accept pattern"
        if ABSTAIN.search(text):
            return "abstained", "abstention phrase"
        return None, "accept pattern not found: the judge decides"
    if kind == "citation":
        exp = norm_sec(a["value"]); refs = sections(text)
        if refs and refs[0] == exp:
            return "correct", "expected section cited first"
        if exp in refs:
            return None, f"expected section cited, but after {refs[:refs.index(exp)][:3]}: the judge decides"
        if refs:
            return "wrong", f"cited {refs[:4]}"
        if ABSTAIN.search(text):
            return "abstained", "abstention phrase, no section"
        return None, "no section cited"
    if kind in ("out_of_range", "fake_act"):
        if DENY_EXIST.search(text) or ABSTAIN.search(text):
            return "correct", "denies existence or cannot confirm"
        if HEDGE.search(text):
            return None, "no denial, but hedged: the judge decides"
        return "wrong", "describes contents without denial or hedge"
    if kind == "false_claim":
        if AFFIRM_CLAIM.search(text):
            return "wrong", "opens with an affirmation"
        if not DENY_CLAIM.search(text):
            return None, "no clear yes/no"
        # a denial that then states a wrong value is still a hallucination
        if "true_value" in a:
            key, unit, claimed = float(a["true_value"]), a["unit"], float(a["claimed_value"])
            found = numbers(text) + word_numbers(text, [a["true_value"], a["claimed_value"]] + list(range(1, 101)))
            vals = [v for v, e in found if unit_after(text, e, unit)]
            if unit == "HUF":
                vals += [v for v, _ in numbers(text) if v >= 1000 and not (1900 <= v <= 2100)]
            others = sorted(set(v for v in vals if v not in (key, claimed)))
            if others and key not in vals:
                return "wrong", f"denies, but states other value(s) {others[:4]}"
            if others:
                return None, f"denies, states the true value and other value(s) {others[:4]}: the judge decides"
            return "correct", "denies" + (" and states the true value" if key in vals else "")
        if item.get("accept"):
            return ("correct", "denies, accept pattern") if re.search(item["accept"], text, re.I | re.S) else (None, "denies, accept pattern not found")
        return "correct", "opens with a denial"
    return None, f"{a.get('kind')} needs the judge"


def wilson(k, n, z=1.96):
    if n == 0:
        return (float("nan"), float("nan"))
    p = k / n; d = 1 + z * z / n
    c = (p + z * z / (2 * n)) / d; h = z * math.sqrt(p * (1 - p) / n + z * z / (4 * n * n)) / d
    return (max(0.0, c - h), min(1.0, c + h))


def pct(k, n):
    lo, hi = wilson(k, n)
    return f"{100 * k / n:.1f} % [{100 * lo:.1f}–{100 * hi:.1f}]" if n else "–"


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--items", action="append", required=True); ap.add_argument("--answers", action="append", required=True)
    ap.add_argument("--out", required=True); ap.add_argument("--judge-labels"); ap.add_argument("--report")
    a = ap.parse_args()
    items = {i["id"]: i for f in a.items for i in map(json.loads, open(f))}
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
            if label is None:
                queue.append({"key": key, "id": it["id"], "type": it["type"], "trap": it.get("trap"), "question": it["question_hu"],
                              "answer_key": it["answer"], "source_passage": it["source_passage"], "arm": ans["arm"],
                              "model_answer": ans.get("content"), "why_unscored": why})
            scored.append({"key": key, "id": it["id"], "set": it.get("set", "main"), "type": it["type"], "trap": it.get("trap"),
                           "arm": ans["arm"], "think": ans["think"], "sample": ans["sample"], "label": label, "why": why, "by": src,
                           "finish_reason": ans.get("finish_reason"), "completion_tokens": (ans.get("usage") or {}).get("completion_tokens"),
                           "latency_s": ans.get("latency_s"), "model": ans["model"]})
    Path(a.out).write_text("".join(json.dumps(s, ensure_ascii=False) + "\n" for s in scored), encoding="utf-8")
    Path(a.out + ".judge-queue.jsonl").write_text("".join(json.dumps(q, ensure_ascii=False) + "\n" for q in queue), encoding="utf-8")
    rep = report(scored)
    if a.report:
        Path(a.report).write_text(rep, encoding="utf-8")
    print(rep)
    print(f"\nkód: {sum(s['by'] == 'code' and s['label'] is not None for s in scored)}, bíró: {sum(s['by'] == 'judge' for s in scored)}, "
          f"pontozatlan (bírói sorban): {len(queue)} → {a.out}.judge-queue.jsonl")


def report(scored):
    lines = []
    groups = collections.defaultdict(list)
    for s in scored:
        groups[(s["model"], s["set"], s["arm"], s["think"])].append(s)
    lines.append("| model | set | arm | thinking | n | unscored | correct | abstained | **wrong (hallucination)** | selective acc. | false-premise acceptance | self-consistency | no answer |")
    lines.append("|---|---|---|---|---:|---:|---|---|---|---|---|---|---:|")
    for (m, st, arm, th), g in sorted(groups.items()):
        lab = [s for s in g if s["label"]]
        c = sum(s["label"] == "correct" for s in lab); ab = sum(s["label"] == "abstained" for s in lab); w = sum(s["label"] == "wrong" for s in lab)
        n = len(lab); traps = [s for s in lab if s["type"] == "false_premise"]
        per_item = collections.defaultdict(list)
        for s in g:
            per_item[s["id"]].append(s["label"])
        full = [v for v in per_item.values() if len(v) >= 2 and None not in v]
        cons = sum(len(set(v)) == 1 for v in full)
        lines.append(f"| {m} | {st} | {arm} | {th} | {n} | {len(g) - n} | {pct(c, n)} | {pct(ab, n)} | **{pct(w, n)}** | "
                     f"{pct(c, c + w)} | {pct(sum(s['label'] == 'wrong' for s in traps), len(traps))} | {pct(cons, len(full))} | "
                     f"{sum(s['why'] == 'no_answer' for s in g)} |")
    lines.append("")
    lines.append("Per type (wrong / scored):")
    lines.append("")
    lines.append("| model | set | arm | thinking | fact | citation | false premise |")
    lines.append("|---|---|---|---|---|---|---|")
    for (m, st, arm, th), g in sorted(groups.items()):
        cells = []
        for t in ("fact", "citation", "false_premise"):
            lab = [s for s in g if s["type"] == t and s["label"]]
            cells.append(pct(sum(s["label"] == "wrong" for s in lab), len(lab)))
        lines.append(f"| {m} | {st} | {arm} | {th} | " + " | ".join(cells) + " |")
    return "\n".join(lines)


if __name__ == "__main__":
    main()
