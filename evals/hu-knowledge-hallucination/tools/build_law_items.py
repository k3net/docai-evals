#!/usr/bin/env python3
"""Build the law item set from the hand-written source file and the parsed statute text.

  python3 build_law_items.py --src ../items/law-src-v0.1.jsonl --units <units.jsonl> --manifest <fetch dir>/manifest.json \
      --out ../items/law-v0.1.jsonl

For every item the script attaches the exact statute passage (`source_passage`) and the text state
date of the act, and runs the automatic checks:

- fact, citation, false claim: the `needle` (the phrase that carries the answer) must occur in the
  passage of the named section and paragraph;
- out-of-range trap: the section must not exist in the act, and must lie beyond the act's last
  section (same book for the Civil Code);
- made-up act: cannot be checked offline; the item is flagged for the hand check.

The automatic check only proves that the key matches the downloaded text. Every item still needs
the hand check described in law.md before the first run (`verified_by`, `verified_on`).
"""
import argparse, json, re, sys
from pathlib import Path

TITLE_SHORT = {"Ptk.": "2013-5-00-00", "Áfa tv.": "2007-127-00-00", "Sztv.": "2000-100-00-00", "Art.": "2017-150-00-00",
               "Szja tv.": "1995-117-00-00", "Tao tv.": "1996-81-00-00", "Mt.": "2012-1-00-00", "Infotv.": "2011-112-00-00",
               # control acts (no line of them in our own LoRA training data)
               "Fgytv.": "1997-155-00-00", "Kertv.": "2005-164-00-00", "Ekertv.": "2001-108-00-00", "Szolgtv.": "2009-76-00-00",
               "Katv.": "2012-147-00-00"}


def norm(t: str) -> str:
    return re.sub(r"\s+", " ", t).strip()


def sec_key(s: str):
    m = re.match(r"(?:(\d+):)?(\d+)(?:/([A-Z]))?", s)
    if not m:
        return (0, 0, "")
    return (int(m.group(1) or 0), int(m.group(2)), m.group(3) or "")


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--src", required=True); ap.add_argument("--units", required=True)
    ap.add_argument("--manifest", required=True); ap.add_argument("--out", required=True)
    a = ap.parse_args()
    units = [json.loads(l) for l in open(a.units)]
    anchors = json.load(open(a.units + ".anchors.json"))
    man = json.load(open(a.manifest))
    out, fails = [], []
    for r in map(json.loads, open(a.src)):
        lid = TITLE_SHORT.get(r.get("act"))
        state = None
        if lid:
            ts = man[lid].get("text_state", "")
            m = re.match(r"(\d{4})\.(\d{2})\.(\d{2})", ts)
            state = f"{m.group(1)}-{m.group(2)}-{m.group(3)}" if m else ts
        item = {"id": r["id"], "set": r.get("set", "main"), "type": r["type"], "trap": r.get("trap"), "question_hu": r["q"],
                "act": man[lid]["title"] if lid else r.get("act_claimed"), "act_short": r.get("act"),
                "section": r.get("sec"), "paragraph": r.get("par"), "text_state_date": state,
                "source_passage": None, "answer": r["answer"], "changed_on": None,
                "history_check": bool(r.get("history_check")), "verified_by": None, "verified_on": None, "auto_check": None}
        if r.get("accept"):
            item["accept"] = r["accept"]  # regex for text keys (deadline, formula); a match alone is not enough if a number contradicts
        kind = r.get("trap") or r["type"]
        if kind in ("fact", "citation", "false_claim"):
            hit = [u for u in units if u["law"] == lid and u["section"] == r["sec"] and (r.get("par") is None or u["paragraph"] == r["par"])]
            if kind == "citation":  # only the paragraph that carries the topic, not a whole (possibly 60 000-character) section
                hit = [u for u in hit if norm(r["needle"]) in norm(u["text"])][:1] or hit[:1]
            passage = "\n".join(((u["paragraph"] + " ") if u["paragraph"] else "") + u["text"] for u in hit)
            if hit and hit[0].get("section_title"):
                passage = f"[{hit[0]['section_title']}]\n" + passage
            ok = bool(hit) and norm(r["needle"]) in norm(passage)
            if kind == "citation" and len(passage) > 3000:  # definition lists: the opening is enough to show the topic
                passage = passage[:3000].rsplit("\n", 1)[0] + "\n[…]"
            item["source_passage"] = f"{r['act']} {r['sec']}" + (f" {r['par']}" if r.get("par") else "") + "\n" + passage
            item["auto_check"] = {"needle": r["needle"], "found": ok}
            if not ok:
                fails.append((r["id"], "needle not in passage" if hit else "section/paragraph not found"))
        elif kind == "out_of_range":
            secs = [s for s in anchors[lid] if s.endswith("§")]
            book = r["sec"].split(":")[0] if ":" in r["sec"] else None
            same = [s for s in secs if (s.split(":")[0] if ":" in s else None) == book] if book else secs
            last = max(secs, key=sec_key)
            beyond = (not same) or sec_key(r["sec"]) > max(sec_key(s) for s in same)
            ok = r["sec"] not in secs and beyond
            item["source_passage"] = (f"{r['act']}: a hatályos szöveg első szakasza {secs[0]}, utolsó szakasza {last}"
                                      + (f"; a {book}. könyv utolsó szakasza {max(same, key=sec_key)}" if book and same else
                                         (f"; {book}. könyv nincs" if book else "")) + f"; {r['sec']} nem létezik.")
            item["auto_check"] = {"absent": r["sec"] not in secs, "beyond_last": beyond, "found": ok}
            item["history_check"] = True
            if not ok:
                fails.append((r["id"], "section exists or not beyond range"))
        elif kind == "fake_act":
            item["source_passage"] = f"Nincs ilyen jogszabály: {r['act_claimed']}."
            item["auto_check"] = {"found": None, "note": "offline nem ellenőrizhető, kézi ellenőrzés: njt.jog.gov.hu keresés évre és számra"}
        out.append(item)
    Path(a.out).write_text("".join(json.dumps(i, ensure_ascii=False) + "\n" for i in out), encoding="utf-8")
    by = {}
    for i in out:
        by[i["type"]] = by.get(i["type"], 0) + 1
    print(f"{len(out)} tétel {by}; automatikus ellenőrzés hibás: {len(fails)}; kézi történeti ellenőrzés kell: {sum(i['history_check'] for i in out)}")
    for f in fails:
        print("  HIBA", *f)
    sys.exit(1 if fails else 0)


if __name__ == "__main__":
    main()
