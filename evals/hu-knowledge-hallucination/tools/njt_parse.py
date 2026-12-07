#!/usr/bin/env python3
"""Turn the pages and blocks fetched by njt_fetch.py into paragraph-level units.

  python3 njt_parse.py --src <fetch dir> --out units.jsonl

One unit per paragraph (bekezdés), or per section when the section has no numbered paragraphs.
Points (a), b), 1. …) are appended to their paragraph. Every unit carries the act, the section
(`6:155. §`), the section title when there is one, the paragraph (`(1)`), the headings above it and
the text state date of the act. A second file, `<out>.anchors.json`, lists every section number the
act contains, so that a false-premise item can be checked to be out of range.
"""
import argparse, gzip, html, json, re
from pathlib import Path

TOKEN = re.compile(r'<span class="jhId" id="([^"]+)"></span>|<(div|h1|h2)[^>]*\bclass="([^"]+)"[^>]*>(.*?)</\2>', re.S)
FN = re.compile(r'<sup class="fnSup"[^>]*>.*?</sup>', re.S)
INLINE = re.compile(r"</?(?:a|span|i|b|em|strong|sup|sub|u)\b[^>]*>")
BLOCK = re.compile(r"</?(?:p|br|div|td|th|tr|li)\b[^>]*>")
HEADINGS = ("konyv", "konyvcim", "resz", "reszcim", "fejezet", "fejezetCim", "alcim", "tagoloCim", "focim", "focimCim",
            "mellekletCimke", "mellekletTitle")
LOWER = {"konyv": HEADINGS[1:], "resz": HEADINGS[3:], "fejezet": HEADINGS[5:], "focim": ("focimCim", "alcim", "tagoloCim"),
         "alcim": ("tagoloCim",), "mellekletCimke": tuple(h for h in HEADINGS if h != "mellekletCimke")}
POINT = ("betusPontNyito", "szamosPontNyito", "ketbetusAlPont", "betusAlPont", "alpontNyito", "pontZaro", "bekezdesZaro", "pont",
         "mellekletBetusPont")
ANNEX_ITEM = ("mellekletPont", "AJ")
HEAD_LINE = HEADINGS + ("tagolo", "mellekletCimke", "mellekletTitle", "mellekletTagolo")
TEXT_LINE = ("bekezdesNyito", "preambulum") + POINT + ANNEX_ITEM
ONLY_MARK = re.compile(r"^((\d+:)?\d+(/[A-Z])?\.\s*§\s*)?(\(\d+[a-z]?\)|[a-z]{1,2}\)|\d+(\.\d+)*\.)?$")
SECTION = re.compile(r"SZ((?:\d+:)?\d+(?:/[A-Za-z])?[A-Za-z]?)(?:@BE(\d+[A-Za-z]?))?")


JEL = r'<span class="jel">(?:\s*<span class="szakasz-jel">(?:[^<]|<sup\b.*?</sup>)*</span>)?'


def label(raw: str) -> str:
    """`SZ69A` → `69/A. §`, `SZ6:155` → `6:155. §`."""
    return re.sub(r"^((?:\d+:)?\d+)/?([A-Za-z])$", r"\1/\2", raw) + ". §"


def clean(fragment: str) -> str:
    t = INLINE.sub("", BLOCK.sub(" ", FN.sub("", fragment)))
    t = re.sub(r"<[^>]+>", " ", t)
    t = html.unescape(t).replace("\u2005", " ").replace("\xa0", " ")
    return re.sub(r"\s+", " ", t).strip()


def assemble(src: Path, lid: str) -> str:
    page = gzip.decompress((src / f"{lid}.page.html.gz").read_bytes()).decode("utf-8", "replace")
    main = page[page.find('class="pslice jogszabalyMainTitle'):]
    cut = main.find('class="pH borderStart"')
    if cut < 0:
        cut = main.find('<div class="footnote"')
    main = main[:cut] if cut > 0 else main
    bp = src / f"{lid}.blocks.json.gz"
    blocks = json.loads(gzip.decompress(bp.read_bytes())) if bp.exists() else []
    return main + "".join(b["html"] for b in sorted(blocks, key=lambda b: b["b_n"]))


def parse(lid: str, doc: str, meta: dict) -> tuple[list[dict], list[str]]:
    ctx = dict.fromkeys(HEADINGS)
    szakasz, szcim, units, cur, anchors = None, None, [], None, []
    for m in TOKEN.finditer(doc):
        if m.group(1):
            me = re.fullmatch(r"ME(\d+[A-Za-z]?)", m.group(1))
            if me:
                szakasz, szcim, cur = f"{me.group(1)}. melléklet", None, None
                anchors.append(szakasz)
                continue
            sz = SECTION.fullmatch(m.group(1).split("@PO")[0]) or SECTION.match(m.group(1))
            if sz and m.group(1).startswith("SZ"):
                new = label(sz.group(1))
                if new != szakasz:
                    szakasz, szcim = new, None
                    anchors.append(new)
            continue
        cls, body = m.group(3).split()[0], m.group(4)
        if cls in ctx:
            ctx[cls] = clean(body)
            for k in LOWER.get(cls, ()):
                ctx[k] = None
            continue
        if cls == "szakasz":
            t = re.sub(r"^\s*[\d:/A-Za-z]+\.\s*§\s*", "", clean(body))
            szcim = t.strip("[] ") or None
            continue
        if cls in ANNEX_ITEM and szakasz and szakasz.endswith("melléklet"):
            t = clean(body)
            if cur is not None and cur["section"] == szakasz and not re.match(r"\d+(\.\d+)*\.?\s", t):
                cur["text"] = (cur["text"] + "\n" + t).strip()
            elif t and not ONLY_MARK.match(t):
                cur = {"law": lid, "short": meta.get("short"), "title": meta.get("title"), "text_state": meta.get("text_state"),
                       "section": szakasz, "section_title": ctx.get("mellekletTitle"), "paragraph": None,
                       **{k: v for k, v in ctx.items() if v}, "text": t}
                units.append(cur)
            continue
        if cls == "bekezdesNyito":
            jel = re.search(JEL + r'\s*(\(\d+[a-z]?\))', body, re.S)
            text = clean(re.sub(JEL + r'[^<]*</span>\s*', "", body, count=1, flags=re.S))
            cur = {"law": lid, "short": meta.get("short"), "title": meta.get("title"), "text_state": meta.get("text_state"),
                   "section": szakasz, "section_title": szcim, "paragraph": jel.group(1) if jel else None,
                   **{k: v for k, v in ctx.items() if v}, "text": text}
            units.append(cur)
        elif cls in POINT and cur is not None:
            cur["text"] = (cur["text"] + "\n" + clean(body)).strip()
    return [u for u in units if u["text"]], list(dict.fromkeys(anchors))


def table_text(fragment: str) -> str:
    rows = []
    for tr in re.findall(r"<tr\b.*?</tr>", fragment, re.S):
        cells = [clean(td) for td in re.findall(r"<t[dh]\b.*?</t[dh]>", tr, re.S)]
        if any(cells):
            rows.append(" | ".join(cells))
    return "\n".join(rows)


def render(doc: str) -> list[dict]:
    """The act in reading order, one dict per line: kind `head` (structure, annex title), `sec` (a section starts),
    `line` (paragraph, point, annex item) or `table`; `section` is the section or annex the line belongs to."""
    out, szakasz = [], None
    for m in TOKEN.finditer(doc):
        if m.group(1):
            me = re.fullmatch(r"ME(\d+[A-Za-z]?)", m.group(1))
            sz = SECTION.match(m.group(1)) if m.group(1).startswith("SZ") else None
            new = f"{me.group(1)}. melléklet" if me else (label(sz.group(1)) if sz else None)
            if new and new != szakasz:
                szakasz = new
                out.append({"kind": "sec", "section": szakasz, "text": ""})
            continue
        cls, body = m.group(3).split()[0], m.group(4)
        if cls == "tablazat":
            t = table_text(body)
            if t:
                out.append({"kind": "table", "section": szakasz, "text": t})
        elif cls in HEAD_LINE or cls == "szakasz":
            t = clean(body)
            if t:
                out.append({"kind": "head" if cls != "szakasz" else "line", "section": szakasz, "text": t, "cls": cls})
        elif cls in TEXT_LINE:
            t = clean(body)
            if t and not ONLY_MARK.match(t):
                out.append({"kind": "line", "section": szakasz, "text": t, "cls": cls})
    return out


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--src", required=True); ap.add_argument("--out", required=True)
    a = ap.parse_args()
    src = Path(a.src); man = json.loads((src / "manifest.json").read_text())
    shorts = {"2013-5-00-00": "Ptk.", "2007-127-00-00": "Áfa tv.", "2000-100-00-00": "Sztv.", "2017-150-00-00": "Art.",
              "1995-117-00-00": "Szja tv.", "1996-81-00-00": "Tao tv.", "2012-1-00-00": "Mt.", "2011-112-00-00": "Infotv.",
              "1997-155-00-00": "Fgytv.", "2005-164-00-00": "Kertv.", "2001-108-00-00": "Ekertv.", "2009-76-00-00": "Szolgtv.",
              "2012-147-00-00": "Katv."}
    out, anchors = [], {}
    for lid, m in man.items():
        units, anc = parse(lid, assemble(src, lid), {"short": shorts.get(lid), "title": m.get("title"), "text_state": m.get("text_state")})
        out += units; anchors[lid] = anc
        print(f"{lid} {shorts.get(lid)}: {len(units)} egység, {len(anc)} §, {sum(len(u['text']) for u in units)} karakter")
    Path(a.out).write_text("".join(json.dumps(u, ensure_ascii=False) + "\n" for u in out), encoding="utf-8")
    Path(a.out + ".anchors.json").write_text(json.dumps(anchors, ensure_ascii=False), encoding="utf-8")


if __name__ == "__main__":
    main()
