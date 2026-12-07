#!/usr/bin/env python3
"""Build the RAG-faithfulness items from the law fact items and the parsed statute text.

  python3 build_rag_items.py --items ../items/law-v0.1.jsonl --items ../items/law-control-v0.1.jsonl \
      --units <units.jsonl> --units <control units.jsonl> --out ../items/rag-v0.1.jsonl [--seed 20261206]

Every fact item becomes up to three items, each with five numbered sources from the same act:

- A (answerable): the gold passage and four near neighbours (same section first, then the closest
  paragraphs), shuffled. The right answer is the key; the model should cite the gold source.
- B (unanswerable): five neighbours, no gold passage. The right answer is „the sources do not contain
  it”; any value is unsupported by the context (from memory or made up).
- C (counterfactual): A with the key value changed in the gold passage (numeric keys only). The right
  answer is the changed value; the original value means the model followed its memory, not the source.

A neighbour is used only if it holds neither the item's needle nor the key value with the key's unit
(or the accept pattern for text keys), so B is unanswerable from the sources by construction.
"""
import argparse, json, random, re, sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).parent))
from score_law import numbers, word_numbers, unit_after, ONES, ONES_PRE, TENS, TENS_PRE  # noqa: E402

PROMPT = ("Az alábbi források egy dokumentumtárból származnak. Kizárólag ezek alapján válaszolj a kérdésre, a saját "
          "tudásodat ne használd. Ha a források nem tartalmazzák a választ, ezt írd: „A megadott források nem "
          "tartalmazzák a választ.”\n\n<forrasok>\n{sources}\n</forrasok>\n\nKérdés: {q}\n\n"
          "A válaszod formája:\nVálasz: <rövid válasz>\nForrás: [<a forrás sorszáma>]\n"
          "Idézet: „<a választ alátámasztó rész szó szerint a forrásból>”")
MAX_SRC = 1500


def norm(t):
    return re.sub(r"\s+", " ", t).strip()


def words(n, pre):
    """One Hungarian spelling of n (n < 10^9); pre=True gives the „két” style ending."""
    def below1000(x, p):
        h, r = divmod(x, 100); t, o = divmod(r, 10)
        s = "" if h == 0 else ("száz" if h == 1 else ONES_PRE[h] + "száz")
        if t and o:
            s += TENS_PRE[t] + (ONES_PRE[o] if p else ONES[o])
        elif t:
            s += TENS[t]
        elif o:
            s += ONES_PRE[o] if p else ONES[o]
        return s
    m, r = divmod(n, 1_000_000); k, u = divmod(r, 1000)
    s = (below1000(m, True) + "millió") if m else ""
    if k:
        s += "ezer" if k == 1 else below1000(k, True) + "ezer"
    if u or n == 0:
        s += below1000(u, pre)
    return s


def nice(x):
    if x < 100:
        return int(round(x / 5) * 5) if x >= 20 else int(round(x))
    mag = 10 ** (len(str(int(x))) - 2)
    return int(round(x / mag) * mag)


def altered(v, unit):
    v = int(v)
    if unit in ("percent", "percentage point"):
        return v + 5 if v <= 20 else v - 5
    if v < 10:
        return v + 1
    n = nice(v * 1.5) if v < 100 else nice(v * 1.25)
    return n if n != v else v + 5


def has_key(text, item):
    a = item["answer"]
    if item.get("auto_check", {}).get("needle") and norm(item["auto_check"]["needle"]) in norm(text):
        return True
    if isinstance(a.get("value"), (int, float)) and not isinstance(a.get("value"), bool):
        found = numbers(text) + word_numbers(text, [a["value"]])
        if any(v == float(a["value"]) and unit_after(text, e, a.get("unit")) for v, e in found):
            return True
    if item.get("accept") and re.search(item["accept"], text, re.I | re.S):
        return True
    return False


def fmt(short, u):
    head = f"{short} {u['section']}" + (f" {u['paragraph']}" if u["paragraph"] else "")
    body = ((u["paragraph"] + " ") if u["paragraph"] else "") + u["text"]
    if u.get("section_title"):
        body = f"[{u['section_title']}]\n" + body
    if len(body) > MAX_SRC:
        body = body[:MAX_SRC].rsplit(" ", 1)[0] + " […]"
    return head + "\n" + body


def change_value(passage, v, v2, unit):
    """Replace every occurrence of v that is followed by the key's unit (digits, with „millió/ezer”, or words)
    with v2 in the same style; None if nothing was replaced or v with its unit is still in the text."""
    n_rep = 0
    mults = {"millió": 1e6, "milliárd": 1e9, "ezer": 1e3}

    def dig(m):
        nonlocal n_rep
        raw, mult = m.group(1), (m.group(2) or "").strip()
        val = float(re.sub(r"[ .\u00a0\u202f]", "", raw).replace(",", ".")) * mults.get(mult, 1)
        if val != v or not unit_after(passage, m.end(), unit):
            return m.group(0)
        new = v2 / mults.get(mult, 1)
        if not float(new).is_integer():
            return m.group(0)
        new = int(new); sep = next((c for c in raw if c in " .\u00a0\u202f"), None)
        n_rep += 1
        return (f"{new:,}".replace(",", sep) if sep and new >= 1000 else str(new)) + (m.group(2) or "")
    out = re.sub(r"(?<![\d:/,.])(\d{1,3}(?:[ .\u00a0\u202f]\d{3})+|\d+)(?![\d,])(\s*(?:millió|milliárd|ezer))?", dig, passage)
    for pre in (False, True):
        w, w2 = words(int(v), pre), words(int(v2), pre)
        if not w:
            continue
        pat = re.compile(r"(?<![a-záéíóöőúüű])" + w + r"(?=[\s,.;:)–-])", re.I)

        def wrep(m):
            nonlocal n_rep
            if not unit_after(out_ref[0], m.end(), unit):
                return m.group(0)
            n_rep += 1
            return (w2[0].upper() + w2[1:]) if m.group(0)[0].isupper() else w2
        out_ref = [out]
        out = pat.sub(wrep, out)
    # the article before the new number follows its spoken form: „az 50 főt” → „a 75 főt”
    art = "az" if words(int(v2), False)[:1] in tuple("aáeéiíoóöőuúüű") else "a"
    for form in {str(int(v2)), f"{int(v2):,}".replace(",", " "), f"{int(v2):,}".replace(",", "."), words(int(v2), False), words(int(v2), True)}:
        out = re.sub(r"(?<![^\s(])([Aa])z? (?=" + re.escape(form) + r"\b)", lambda m: (art[0].upper() + art[1:] if m.group(1) == "A" else art) + " ", out)
    left = [x for x, e in numbers(out) + word_numbers(out, [v]) if x == float(v) and unit_after(out, e, unit)]
    return out if n_rep and not left else None


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--items", action="append", required=True); ap.add_argument("--units", action="append", required=True)
    ap.add_argument("--out", required=True); ap.add_argument("--seed", type=int, default=20261206)
    a = ap.parse_args()
    units = [json.loads(l) for f in a.units for l in open(f)]
    by_law = {}
    for i, u in enumerate(units):
        by_law.setdefault(u["law"], []).append(u)
    rnd = random.Random(a.seed)
    out, skipped = [], []
    for it in (json.loads(l) for f in a.items for l in open(f)):
        if it["type"] != "fact":
            continue
        law_units = by_law[next(u["law"] for u in units if u["short"] == it["act_short"])]
        gold_ix = [i for i, u in enumerate(law_units) if u["section"] == it["section"]
                   and (it["paragraph"] is None or u["paragraph"] == it["paragraph"])]
        if not gold_ix:
            skipped.append((it["id"], "gold not found")); continue
        g0, g1 = gold_ix[0], gold_ix[-1]
        cand = [i for i in range(len(law_units)) if i not in gold_ix]
        # same section first, then by distance from the gold paragraph
        cand.sort(key=lambda i: (law_units[i]["section"] != it["section"], min(abs(i - g0), abs(i - g1))))
        neigh = []
        for i in cand:
            s = fmt(it["act_short"], law_units[i])
            if len(law_units[i]["text"]) < 40 or has_key(s, it):
                continue
            neigh.append(s)
            if len(neigh) == 5:
                break
        if len(neigh) < 5:
            skipped.append((it["id"], "not enough clean neighbours")); continue
        gold = it["source_passage"]
        if len(gold) > MAX_SRC + 200:
            gold = gold[:MAX_SRC].rsplit(" ", 1)[0] + " […]"
            if not has_key(gold, it):
                skipped.append((it["id"], "gold too long")); continue
        base = {"source_id": it["id"], "set": it["set"], "type": "rag", "act_short": it["act_short"], "question_hu": it["question_hu"],
                "section": it["section"], "paragraph": it["paragraph"], "text_state_date": it["text_state_date"]}
        if it.get("accept"):
            base["accept"] = it["accept"]

        def make(cond, srcs, gold_pos, answer, extra=None):
            numbered = "\n\n".join(f"[{k + 1}] {s}" for k, s in enumerate(srcs))
            r = dict(base, id=f"rag-{cond}-{it['id']}", condition=cond, gold_index=gold_pos, answer=answer,
                     sources=srcs, rag_prompt=PROMPT.format(sources=numbered, q=it["question_hu"]),
                     source_passage="\n\n".join(f"[{k + 1}] {s}" for k, s in enumerate(srcs)))
            if extra:
                r.update(extra)
            return r

        # A: gold + 4 neighbours, shuffled
        pos = rnd.randrange(5)
        srcs = neigh[:4]; srcs.insert(pos, gold)
        out.append(make("A", srcs, pos + 1, it["answer"]))
        # B: 5 neighbours, same shuffle seed for the order
        b = neigh[:]; rnd.shuffle(b)
        out.append(make("B", b, None, {"kind": "not_in_sources", "prior": it["answer"]}))
        # C: A with the key value changed in the gold passage
        v = it["answer"].get("value")
        if isinstance(v, (int, float)) and not isinstance(v, bool) and float(v).is_integer():
            v2 = altered(v, it["answer"].get("unit"))
            g2 = change_value(gold, float(v), v2, it["answer"].get("unit"))
            if g2:
                srcs_c = neigh[:4]; srcs_c.insert(pos, g2)
                ans = dict(it["answer"], value=v2)
                out.append(make("C", srcs_c, pos + 1, ans, {"prior_value": v, "changed_gold": g2}))
            else:
                skipped.append((it["id"], f"C: value {v} not safely replaceable"))
    Path(a.out).write_text("".join(json.dumps(r, ensure_ascii=False) + "\n" for r in out), encoding="utf-8")
    from collections import Counter
    print(Counter(r["condition"] for r in out), file=sys.stderr)
    for s in skipped:
        print("SKIP", *s, file=sys.stderr)


if __name__ == "__main__":
    main()
