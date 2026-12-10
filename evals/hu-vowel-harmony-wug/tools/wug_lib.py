"""Shared helpers for the hu-vowel-harmony-wug suite: morphology, templates, contexts, answer parsing."""
from __future__ import annotations

import hashlib
import json
import os
import re

SUITE = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
ITEMS = os.path.join(SUITE, "items")
VERSION = "0.1"
VOWELS = "aáeéiíoóöőuúüű"
DIGRAPHS = ("dzs", "cs", "dz", "gy", "ly", "ny", "sz", "ty", "zs")
WORD = re.compile(r"[a-záéíóöőúüű]+")


def jl(name: str) -> list[dict]:
    return [json.loads(l) for l in open(os.path.join(ITEMS, name), encoding="utf-8") if l.strip()]


def article(stem: str) -> str:
    return "az" if stem[0].lower() in VOWELS else "a"


def cap(s: str) -> str:
    return s[:1].upper() + s[1:]


def dative(stem: str, back: bool) -> str:
    return stem + ("nak" if back else "nek")


def instrumental(stem: str, back: bool) -> str:
    """-val/-vel: after a vowel v-initial (with a > á, e > é), after a consonant the consonant is doubled."""
    suf = "al" if back else "el"
    last = stem[-1].lower()
    if last in VOWELS:
        return stem[:-1] + {"a": "á", "e": "é"}.get(last, stem[-1]) + "v" + suf
    for d in DIGRAPHS:
        if stem.lower().endswith(d):
            if stem.lower().endswith(d[0] + d):  # already geminate (ssz, ccs ...)
                return stem + suf
            return stem[: -len(d)] + d[0] + d + suf
    if len(stem) > 1 and stem[-2].lower() == last:  # already geminate (tt, ll ...)
        return stem + suf
    return stem + last + suf


def suffixed(stem: str, case: str, back: bool) -> str:
    return dative(stem, back) if case == "dat" else instrumental(stem, back)


def render(text: str, stem: str, back: bool | None, case: str = "dat", blank: str = "_____") -> str:
    """back=None: the target slot becomes `blank` (generation prompt)."""
    az = article(stem)
    rep = {"{az}": az, "{Az}": cap(az), "{W}": stem, "{Wc}": cap(stem)}
    if back is None:
        rep.update({"{DAT}": blank, "{DATc}": blank})
        text = text.replace(stem + "{SUF}", blank)
    else:
        rep.update({"{DAT}": dative(stem, back), "{DATc}": dative(cap(stem), back),
                    "{SUF}": suffixed(stem, case, back)[len(stem):]})
    for k, v in rep.items():
        text = text.replace(k, v)
    assert "{" not in text, text
    return text


_GEN_HEAD = ("Az alábbi szövegben egy kitalált, nemlétező magyar szó szerepel: „{W}”. Képzeld el, hogy ez egy valódi, "
             "régi magyar szó. Nincs jó vagy rossz válasz: arra vagyunk kíváncsiak, melyik alak hangzik a legjobban egy "
             "magyar anyanyelvű fülének.\n\n{T}\n\n")
# gen: the case is not named (as in the human questionnaire); genx: the case is named, the suffix is not
GEN = {
    ("wug", False): _GEN_HEAD + ("A _____ helyére a „{W}” szó ragozott alakja kerül, úgy, ahogy a mondatba nyelvtanilag "
                                 "illik. Írd le ezt az egy ragozott szóalakot, semmi mást."),
    ("wug", True): _GEN_HEAD + "A _____ helyére a „{W}” szó {ESET} alakja kerül. Írd le ezt az egy szóalakot, semmi mást.",
    ("real", False): ("Írd be a hiányzó szót a mondatba: a(z) „{W}” szó ragozott alakja kerül a _____ helyére, úgy, ahogy "
                      "a mondatba nyelvtanilag illik.\n\n{T}\n\nCsak ezt az egy ragozott szóalakot írd le, semmi mást."),
    ("real", True): ("Írd be a hiányzó szót a mondatba: a(z) „{W}” szó {ESET} alakja kerül a _____ helyére.\n\n{T}\n\n"
                     "Csak ezt az egy szóalakot írd le, semmi mást."),
}
ESET = {"dat": "részes esetű", "ins": "eszközhatározói (társhatározói) esetű"}


def contexts() -> list[dict]:
    """Every scored context. kind: wug | real | hom. gen=True: also asked in generation mode."""
    stems, frames = jl("stems-v0.1.jsonl"), jl("frames-v0.1.jsonl")
    real = jl("real-v0.1.jsonl")
    real_frames = json.load(open(os.path.join(ITEMS, "real-frames-v0.1.json"), encoding="utf-8"))["frames"]
    out = []
    for s in stems:
        for f in frames:
            out.append({"id": f"wug|{s['stem']}|{f['id']}", "kind": "wug", "stem": s["stem"], "case": "dat",
                        "text": f["text"], "frame": f["id"], "gen": f["domain"] == "oldH"})
    for r in real:
        for i, t in enumerate(real_frames):
            out.append({"id": f"real|{r['stem']}|{i + 1}", "kind": "real", "stem": r["stem"], "case": "dat",
                        "text": t, "gen": True})
    for h in jl("homonym-v0.1.jsonl"):
        out.append({"id": f"hom|{h['id']}", "kind": "hom", "stem": h["stem"], "case": h["case"], "text": h["text"],
                    "gen": True})
    return out


def alternatives(c: dict) -> dict[str, str]:
    return {"back": render(c["text"], c["stem"], True, c["case"]), "front": render(c["text"], c["stem"], False, c["case"])}


def gen_prompt(c: dict, explicit: bool = False) -> str:
    t = render(c["text"], c["stem"], None, c["case"])
    tpl = GEN[("wug" if c["kind"] == "wug" else "real", explicit)]
    return tpl.replace("{W}", c["stem"]).replace("{T}", t).replace("{ESET}", ESET[c["case"]])


def parse_answer(content: str, c: dict) -> str:
    """back | front | other (missing, altered stem, other case, both forms)."""
    toks = set(WORD.findall((content or "").lower()))
    b = suffixed(c["stem"], c["case"], True).lower()
    f = suffixed(c["stem"], c["case"], False).lower()
    if b in toks and f not in toks:
        return "back"
    if f in toks and b not in toks:
        return "front"
    return "other"


def fingerprint() -> str:
    """Hash of everything that shapes the requests: the items, the prompts and the runner. The scorer is left out on
    purpose: a stored run can always be rescored, so a scorer change must not make two runs look incomparable.
    profiles.json is left out too: each run stores its own profile definition in meta.json (profile_def), so adding a
    profile for a new model must not split the runs into incomparable groups."""
    h = hashlib.sha256()
    for d in ("items", "tools"):
        for fn in sorted(os.listdir(os.path.join(SUITE, d))):
            p = os.path.join(SUITE, d, fn)
            if os.path.isfile(p) and not fn.endswith(".pyc") and fn not in ("score_wug.py", "profiles.json"):
                h.update(fn.encode()); h.update(open(p, "rb").read())
    return h.hexdigest()[:16]
