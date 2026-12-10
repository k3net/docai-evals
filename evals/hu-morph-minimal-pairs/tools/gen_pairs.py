#!/usr/bin/env python3
"""Candidate generator for the Hungarian morphological minimal-pair set.

  python3 -I tools/gen_pairs.py --unimorph forrasok/unimorph/hun --hayes forrasok/hayes/HungarianFromGoogleRevised.txt \\
      --freq forrasok/gyakorisag/huwiki-20231101-alakok.tsv.gz --out ki [--per-class 200] [--seed 20261210]

A candidate is a real word with a correct inflected form and a minimally different wrong form. The correct form comes
from UniMorph (for H2 the direction comes from the Hayes web counts); the wrong form is built by the rule of the class.
A pair survives only if
  - UniMorph lists a single form for the feature (two forms mean the word vacillates),
  - hunspell hu_HU accepts the correct form and rejects the wrong one,
  - the wrong form is not a form of any UniMorph lemma,
  - the Wikipedia count of the correct form is at least RATIO times that of the wrong form,
  - for the dative classes the Hayes web counts agree.
Words are then sampled per class and direction over three frequency bands, with a cap per word family (compounds go
with their head) and per word ending, and every word gets two carrier sentences.

Classes: H1 antiharmonic stems, H2 mixed back + neutral stems, H3 rounding harmony, T1 lowering stems (back),
T2 lowering stems (front rounded), T3 vowel-deleting stems, T4 shortening stems, T5 v-stems, B1 possessive -a / -ja.

Output in --out: pairs-jelolt.jsonl, manifest.json, atnezes-jelolt.tsv (for the manual review), kiesettek.tsv.
"""
from __future__ import annotations

import argparse
import collections
import gzip
import hashlib
import json
import os
import random
import re
import subprocess
import sys

V_BACK, V_ROUND, V_NEUT = set("aáoóuú"), set("öőüű"), set("eéií")
VOWELS = V_BACK | V_ROUND | V_NEUT
SHORT = {"á": "a", "é": "e", "í": "i", "ó": "o", "ő": "ö", "ú": "u", "ű": "ü"}
LEMMA = re.compile(r"[a-záéíóöőúüű]{2,}")
DIGRAPHS = ("dzs", "cs", "dz", "gy", "ly", "ny", "sz", "ty", "zs")
B1_FINAL = set("bdfgklmnprtv")  # after a sibilant or a palatal the possessive never takes j: nothing to test there
# first members that are not UniMorph lemmas (UniMorph has nouns, adjectives and verbs only)
PREVERBS = ("abba agyon alá át be bele benn el ellen elő előre fel fenn félbe félre fölé föl fönn haza hátra hozzá ide "
            "keresztül ketté ki körül közbe közre külön le létre meg mellé neki oda össze rá rajta szét tele tovább tönkre "
            "túl újra utána végbe végig vissza").split()
PREFIXES = set(PREVERBS) | set("al ál bel elő fő köz kül ős utó ön egy két három négy öt hat hét nyolc száz ezer fél sok "
                               "össz mai mű nem mind tizen huszon harminc negyven ötven hatvan hetven nyolcvan kilencven".split())
ACC, PL, DAT, ALL, PSS, V1PL = "N;ACC;SG", "N;NOM;PL", "N;DAT;SG", "N;AT+ALL;SG", "N;PSS3S;SG", "V;IND;PRS;INDF;1;PL"
FAMILY_FEATS = (ACC, PL, DAT)  # not the possessive: UniMorph often has tökje beside lopótöke
BANDS = ("gyakori", "kozepes", "ritka")
CLASSES = {"H1": "antiharmonikus tő", "H2": "vegyes hangrendű tő, egyértelmű használattal", "H3": "kerekségi illeszkedés",
           "T1": "nyitótő, hátsó", "T2": "nyitótő, elülső kerek", "T3": "hangkivető tő", "T4": "rövidülő tő",
           "T5": "v-tő", "B1": "birtokos személyjel j-vel vagy anélkül"}
# six carrier sentences per form type; the target is in the middle in 0, 2, 4 and at the end in 1, 3, 5, and a word
# gets frames i and i + 3, so every word has one of each
FRAMES = {
    "dat": ["Ennek {az} {X} is megvan a maga története.",
            "Nem tulajdonítottunk különösebb jelentőséget {az} {X}.",
            "Sokan örültek {az} {X}, amikor először meglátták.",
            "A könyv egy egész fejezetet szentel {az} {X}.",
            "{Az} {X} köszönhetően minden megváltozott.",
            "Végül ezt a nevet adták {az} {X}."],
    "acc": ["Sokáig keresték {az} {X}, de hiába.",
            "Tegnap végre megtaláltuk {az} {X}.",
            "Először {az} {X} kell megnézni, csak utána a többit.",
            "Már régóta ismerem ezt {az} {X}.",
            "{Az} {X} mindenki látta, aki arra járt.",
            "A képen jól lehet látni {az} {X}."],
    "pl": ["Ezek {az} {X} mind egyformák.",
           "Errefelé ritkák az ilyen {X}.",
           "{Az} {X} mindig is fontosak voltak itt.",
           "Azt mondják, ezek a legjobb {X}.",
           "A kiállításon régi {X} is szerepeltek.",
           "Mindenütt ugyanolyanok {az} {X}."],
    "all": ["{Az} {X} sok emlék fűződik.",
            "Lassan közeledtünk {az} {X}.",
            "Hasonlít {az} {X}, amelyet tavaly láttunk.",
            "Mindenki ragaszkodott {az} {X}.",
            "{Az} {X} képest ez semmiség.",
            "Ennek semmi köze sincs {az} {X}."],
    "pss": ["A szomszéd {X} mindenkinek feltűnt.",
            "Mindenkinek megvan a maga {X}.",
            "A város {X} messze földön híres.",
            "Senki sem tudta, hol van a tanár {X}.",
            "Péter {X} egészen más, mint a többieké.",
            "Ez volt a nagyapám {X}."],
    "v1pl": ["Mi is {X}, ha eljön az ideje.",
             "Holnap már mi {X}.",
             "Azt mondták, hogy mi {X} a legtöbbet.",
             "Ha kell, egész nap {X}.",
             "Nem tudom, mikor {X} újra.",
             "Ilyenkor mi is mindig {X}."],
}
CASE_FRAME = {ACC: "acc", PL: "pl", DAT: "dat", ALL: "all", PSS: "pss", V1PL: "v1pl"}
HAYES_MIN = 30    # web hits (nak + nek) below which the Hayes counts say nothing
H2_FRAC = 0.98    # H2: share of the winning dative in the web counts
H1_FRAC = 0.95    # H1: the web counts must not contradict UniMorph
RATIO = 50        # Wikipedia count of the correct form : count of the wrong form
MIN_BAD = 2       # a wrong form seen once is a typo, not a variant
MIN_LEMMA = 5     # Wikipedia count of the citation form below which the word is too obscure
BAND_PMW = (10.0, 1.0)  # gyakori: at least 10 per million tokens, kozepes: at least 1, ritka: below


def vowels(w: str) -> list[str]:
    return [c for c in w if c in VOWELS]


def graphemes(w: str) -> list[str]:
    out, i = [], 0
    while i < len(w):
        for d in DIGRAPHS:
            if w.startswith(d, i):
                out.append(d); i += len(d); break
        else:
            out.append(w[i]); i += 1
    return out


def link_vowel(stem: str) -> str:
    """The regular linking vowel of a stem by its last vowel: o, e or ö."""
    v = vowels(stem)
    if not v or v[-1] in V_NEUT:
        return "o" if any(c in V_BACK for c in v) else "e"
    return "o" if v[-1] in V_BACK else "ö"


def sha256(path: str) -> str:
    h = hashlib.sha256()
    with open(path, "rb") as fh:
        for block in iter(lambda: fh.read(1 << 20), b""):
            h.update(block)
    return h.hexdigest()


# ---------------------------------------------------------------- sources
def load_unimorph(path):
    nouns, verbs = collections.defaultdict(lambda: collections.defaultdict(set)), collections.defaultdict(lambda: collections.defaultdict(set))
    lemmas, forms, inflected = set(), collections.defaultdict(set), collections.defaultdict(set)
    for line in open(path, encoding="utf-8"):
        p = line.rstrip("\n").split("\t")
        if len(p) != 3:
            continue
        lem, form, feat = p
        lemmas.add(lem); forms[form].add(lem)
        if form != lem:
            inflected[form].add(lem)
        if feat.startswith("N;"):
            nouns[lem][feat].add(form)
        elif feat.startswith("V;"):
            verbs[lem][feat].add(form)
    return nouns, verbs, lemmas, forms, inflected


def load_hayes(path):
    """word -> (count of word + nak, count of word + nek); the file is cp1250, tab separated, one header line."""
    out = {}
    text = open(path, "rb").read().decode("cp1250").replace("\r\n", "\n").replace("\r", "\n")
    for line in text.split("\n")[1:]:
        c = line.split("\t")
        if len(c) > 6 and c[5].strip().isdigit() and c[6].strip().isdigit():
            out[c[1].strip()] = (int(c[5]), int(c[6]))
    return out


def load_freq(path):
    counts, tokens, head = {}, None, []
    with gzip.open(path, "rt", encoding="utf-8") as fh:
        for line in fh:
            if line.startswith("#"):
                head.append(line[1:].strip())
                m = re.search(r"tokens=(\d+)", line)
                if m:
                    tokens = int(m.group(1))
                continue
            w, c = line.rstrip("\n").split("\t")
            counts[w] = int(c)
    if not tokens:
        sys.exit("the frequency table has no tokens= header")
    return counts, tokens, head


def misspelled(words, lang="hu_HU") -> set[str]:
    """The subset of `words` that hunspell rejects (through enchant-2, one word per line)."""
    words = sorted(set(words))
    r = subprocess.run(["enchant-2", "-d", lang, "-l"], input="\n".join(words) + "\n", capture_output=True, text=True)
    if r.returncode != 0:
        sys.exit("enchant-2 failed: " + r.stderr[:300])
    bad = set(r.stdout.split())
    if not bad <= set(words):
        sys.exit("enchant-2 returned tokens that were not sent: " + ", ".join(sorted(bad - set(words))[:10]))
    return bad


# ---------------------------------------------------------------- word families
def build_families(table, feats, first_members, heads, stem_feat=None):
    """lemma -> head of its family. A lemma is a compound of `head` if it is first member + head and its forms are the
    first member + the forms of the head (határ is not hat + ár: határt, but árat). Because a short head can match by
    chance (kalap is not ka + lap), one more piece of evidence is needed: the first member is a known word, or the head
    has two syllables, or the head changes its stem in `stem_feat` and the lemma changes it the same way (alagút: utat)."""
    head_of = {}
    for lem in table:
        for i in range(2, len(lem) - 1):
            pre, head = lem[:i], lem[i:]
            if head not in heads or not vowels(head):  # heads: clean lemmas only (belem is a possessed form, not a head)
                continue
            changes = stem_feat is not None and any(not x.startswith(head) for x in table[head].get(stem_feat, ()))
            if not (pre in first_members or (len(vowels(head)) >= 2 and len(head) >= 4) or (changes and vowels(pre))):
                continue
            same = [bool(table[lem].get(f)) and table[lem].get(f) == {pre + x for x in table[head].get(f, ())} for f in feats]
            if same[0] and sum(same) >= min(2, len(feats)):  # the first feature must agree; UniMorph has typos in others
                head_of[lem] = head  # the shortest first member wins, i.e. the longest head
                break

    def root(lem, depth=0):
        return lem if lem not in head_of or depth > 5 else root(head_of[lem], depth + 1)
    return {lem: root(lem) for lem in table}


# ---------------------------------------------------------------- class rules
def one(forms):
    """The form if UniMorph lists exactly one for the feature, else None (missing, or the word vacillates)."""
    return next(iter(forms)) if forms and len(forms) == 1 else None


def derived(lem, nouns) -> bool:
    """True if the dative of `lem` is decided by a suffix or by a last member rather than by the stem: -ság / -ség, or
    a two-syllable noun at the end with the same dative (gyógynövény: növény). Used for H2 only."""
    if lem.endswith(("ság", "ség")):
        return True
    for i in range(2, len(lem) - 3):
        head = lem[i:]
        if head in nouns and len(vowels(head)) >= 2 and nouns[lem].get(DAT) == {lem[:i] + x for x in nouns[head].get(DAT, ())}:
            return True
    return False


def candidates(nouns, verbs, hayes, noun_family, ok_noun, ok_verb):
    """Yields (class, direction, pos, lemma, [(feature, good, bad)], note). No validity filter yet."""
    # endings (last vowel + consonant) of the vowel-deleting and of the shortening stems: the regular words of T3 and
    # T4 are taken from the same endings, otherwise the two directions could be told apart by the shape of the word
    t3_end, t4_end, t3_cluster = collections.Counter(), collections.Counter(), collections.Counter()
    t3, t4 = {}, {}
    for lem in ok_noun:
        g = graphemes(lem)
        acc = one(nouns[lem].get(ACC))
        if not acc or len(g) < 2 or g[-1] in VOWELS or g[-2] not in VOWELS:
            continue
        if g[-2] in "aeoö" and len(g) >= 4 and g[-3] not in VOWELS:
            stem = "".join(g[:-2]) + g[-1]
            if len(acc) == len(stem) + 2 and acc.startswith(stem) and acc[-1] == "t" and acc[-2] in "aeoö":
                t3[lem] = (acc, lem + acc[-2] + "t"); t3_end[g[-2] + g[-1]] += 1; t3_cluster[(g[-3], g[-1])] += 1
        elif g[-2] in SHORT:
            stem = "".join(g[:-2]) + SHORT[g[-2]] + g[-1]
            if len(acc) == len(stem) + 2 and acc.startswith(stem) and acc[-1] == "t" and acc[-2] in "aeoö":
                t4[lem] = (acc, lem + acc[-2] + "t"); t4_end[g[-2] + g[-1]] += 1
    t3_ok = {e for e, n in t3_end.items() if n >= 3}
    t3_cl = {e for e, n in t3_cluster.items() if n >= 2}
    t4_ok = {e for e, n in t4_end.items() if n >= 3}

    for lem in ok_noun:
        f = nouns[lem]
        v, g = vowels(lem), graphemes(lem)
        if not v:
            continue
        acc, pl, dat, al, pss = (one(f.get(x)) for x in (ACC, PL, DAT, ALL, PSS))
        cons_final = g[-1] not in VOWELS
        simple = noun_family[lem] == lem
        # H1: only neutral vowels; the dative shows whether the stem is antiharmonic
        if dat and dat in (lem + "nak", lem + "nek") and all(c in V_NEUT for c in v) and simple:
            if dat.endswith("nak"):
                yield "H1", "irregular", "N", lem, [(DAT, dat, lem + "nek")], ""
            elif len(v) <= 2 and all(c in "iíé" for c in v):  # same shape as the antiharmonic stems
                yield "H1", "regular", "N", lem, [(DAT, dat, lem + "nak")], ""
        # H2: back vowel + neutral last vowel, direction from the web counts
        if lem in hayes and simple and v[-1] in V_NEUT and any(c in V_BACK for c in v) and not derived(lem, nouns):
            nak, nek = hayes[lem]
            if nak + nek >= HAYES_MIN:
                fr = nak / (nak + nek)
                if fr >= H2_FRAC or fr <= 1 - H2_FRAC:
                    back = fr >= H2_FRAC
                    good, bad = (lem + "nak", lem + "nek") if back else (lem + "nek", lem + "nak")
                    note = "" if dat == good else f"unimorph: {'/'.join(sorted(f.get(DAT, []))) or '-'}"
                    yield "H2", "back" if back else "front", "N", lem, [(DAT, good, bad)], note
        # H3: -höz after a front rounded last vowel, -hez after a front unrounded one
        if al and simple and al[-3:] in ("höz", "hez"):
            if al.endswith("höz") and v[-1] in V_ROUND:
                yield "H3", "rounded", "N", lem, [(ALL, al, al[:-3] + "hez")], "mixed" if any(c in V_NEUT for c in v) else ""
            elif al.endswith("hez") and v[-1] in V_NEUT and not any(c in V_BACK for c in v):
                yield "H3", "unrounded", "N", lem, [(ALL, al, al[:-3] + "höz")], "mixed" if any(c in V_ROUND for c in v) else ""
        # T1, T2: linking vowel of the accusative and of the plural
        if cons_final and acc:
            for cls, low, reg, test in (("T1", "a", "o", v[-1] in V_BACK), ("T2", "e", "ö", v[-1] in V_ROUND)):
                if not test:
                    continue
                for direction, good_v, bad_v in (("irregular", low, reg), ("regular", reg, low)):
                    if acc == lem + good_v + "t":
                        pairs = [(ACC, acc, lem + bad_v + "t")]
                        if pl == lem + good_v + "k":
                            pairs.append((PL, pl, lem + bad_v + "k"))
                        yield cls, direction, "N", lem, pairs, ""
        # T3: bokor -> bokrot; the wrong form keeps the vowel. Regular words: the wrong form drops it
        if lem in t3:
            yield "T3", "irregular", "N", lem, [(ACC, t3[lem][0], t3[lem][1])], ""
        elif (cons_final and acc and len(g) >= 4 and g[-2] in "aeoö" and g[-3] not in VOWELS and g[-4] in VOWELS
              and g[-2] + g[-1] in t3_ok and (g[-3], g[-1]) in t3_cl and len(vowels(noun_family[lem])) >= 2
              and dat and acc.startswith(lem) and acc[-1] == "t" and len(acc) - len(lem) in (1, 2)):
            # motor -> motrot: only where dropping the vowel gives a cluster that the real vowel-deleting stems have,
            # and the wrong form keeps the harmony that the word shows in its dative
            lv = "o" if dat.endswith("nak") else "ö" if v[-1] in V_ROUND else "e"
            yield "T3", "regular", "N", lem, [(ACC, acc, "".join(g[:-2]) + g[-1] + lv + "t")], ""
        # T4: madár -> madarat; the wrong form keeps the long vowel. Regular words: the wrong form shortens it
        if lem in t4:
            yield "T4", "irregular", "N", lem, [(ACC, t4[lem][0], t4[lem][1])], ""
        elif (cons_final and acc and len(g) >= 2 and g[-2] in SHORT and g[-2] + g[-1] in t4_ok
              and acc.startswith(lem) and acc[-1] == "t" and len(acc) - len(lem) in (1, 2)):
            stem = "".join(g[:-2]) + SHORT[g[-2]] + g[-1]
            # the shortening stems are lowering stems (madarat, kezet); back or front as the word itself shows it
            back = acc[-2] in "ao" if len(acc) - len(lem) == 2 else bool(dat) and dat.endswith("nak")
            low = "a" if back else "e"
            yield "T4", "regular", "N", lem, [(ACC, acc, stem + low + "t")], ""
        # T5: ló -> lovat; wrong form: lót
        if acc and not cons_final and len(acc) == len(lem) + 3 and acc[-3] == "v" and acc[-1] == "t" and acc.startswith(lem[:-1]):
            yield "T5", "irregular", "N", lem, [(ACC, acc, lem + "t")], ""
        # B1: possessive with or without j, only where both are possible
        if pss and cons_final and g[-1] in B1_FINAL:
            for j, plain in (("ja", "a"), ("je", "e")):
                if pss == lem + j:
                    yield "B1", "j", "N", lem, [(PSS, pss, lem + plain)], ""
                elif pss == lem + plain:
                    yield "B1", "no_j", "N", lem, [(PSS, pss, lem + j)], ""
    # H1 verbs: first person plural, the same for the -ik verbs
    for lem in ok_verb:
        v = vowels(lem)
        form = one(verbs[lem].get(V1PL))
        if not form or not v or not all(c in V_NEUT for c in v):
            continue
        if form.endswith("unk"):
            yield "H1", "irregular", "V", lem, [(V1PL, form, form[:-3] + "ünk")], ""
        elif form.endswith("ünk") and len(v) <= 2 and all(c in "iíé" for c in v):
            yield "H1", "regular", "V", lem, [(V1PL, form, form[:-3] + "unk")], ""


# ---------------------------------------------------------------- sampling and frames
def sample(cands, n, rng, family_cap, ending_cap):
    """Up to n words, taken in turn from the three frequency bands, with a cap per family and per ending."""
    pools = {b: sorted((c for c in cands if c["freq_band"] == b), key=lambda c: c["lemma"]) for b in BANDS}
    for p in pools.values():
        rng.shuffle(p)
        p.sort(key=lambda c: c["lemma"] == c["family_head"])  # stable; pop() takes from the end: plain words first
    out, fam, end = [], collections.Counter(), collections.Counter()
    while len(out) < n and any(pools.values()):
        for b in BANDS:
            while pools[b]:
                c = pools[b].pop()
                if fam[c["family"]] < family_cap and end[c["ending"]] < ending_cap:
                    fam[c["family"]] += 1; end[c["ending"]] += 1; out.append(c)
                    break
            if len(out) >= n:
                break
    return out


def render(frame: str, form: str) -> str:
    az = "az" if form[0] in VOWELS else "a"
    return frame.replace("{Az}", az.capitalize()).replace("{az}", az).replace("{X}", form)


def add_frames(item, index):
    """Two pairs per word: two frames of one form type, or one frame each for two form types (accusative, plural)."""
    specs = item.pop("specs")
    if len(specs) == 1:
        specs = specs * 2
    pairs = []
    for k, (feat, good, bad) in enumerate(specs[:2]):
        kind = CASE_FRAME[feat]
        fi = (index + 3 * k) % 6
        frame = FRAMES[kind][fi]
        pairs.append({"feature": feat, "good": good, "bad": bad, "frame": f"{kind}-{fi + 1}",
                      "good_text": render(frame, good), "bad_text": render(frame, bad)})
    item["pairs"] = pairs


# ---------------------------------------------------------------- main

def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--unimorph", required=True); ap.add_argument("--hayes", required=True); ap.add_argument("--freq", required=True)
    ap.add_argument("--out", required=True); ap.add_argument("--per-class", type=int, default=200)
    ap.add_argument("--seed", type=int, default=20261210); ap.add_argument("--family-cap", type=int, default=2)
    ap.add_argument("--ending-cap", type=int, default=4)
    a = ap.parse_args()
    os.makedirs(a.out, exist_ok=True)

    nouns, verbs, lemmas, forms, inflected = load_unimorph(a.unimorph)
    hayes = load_hayes(a.hayes)
    freq, tokens, freq_head = load_freq(a.freq)

    def ok_lemma(lem):  # a plain common word that is not itself an inflected form of another lemma
        return bool(LEMMA.fullmatch(lem)) and bool(vowels(lem)) and not (inflected.get(lem, set()) - {lem})
    ok_noun = sorted(l for l in nouns if ok_lemma(l) and nouns[l].get(PSS))
    ok_verb = sorted(l for l in verbs if ok_lemma(l))
    noun_family = build_families(nouns, FAMILY_FEATS, lemmas | PREFIXES | {x for x in forms if len(x) >= 4}, set(ok_noun), ACC)
    verb_family = build_families(verbs, (V1PL,), set(PREVERBS), set(ok_verb))

    raw = list(candidates(nouns, verbs, hayes, noun_family, ok_noun, ok_verb))
    spell_bad = misspelled([x for c in raw for _, good, bad in c[4] for x in (good, bad)])

    funnel = collections.defaultdict(collections.Counter)  # (class, direction) -> stage -> words
    dropped, kept = [], []
    for cls, direction, pos, lem, specs, note in raw:
        key = (cls, direction)
        funnel[key]["1_jelolt"] += 1
        reasons, good_specs = [], []
        for feat, good, bad in specs:
            gc, bc = freq.get(good, 0), freq.get(bad, 0)
            why = None
            if good in spell_bad:
                why = "a hunspell elutasítja a helyes alakot"
            elif bad not in spell_bad:
                why = "a hunspell elfogadja a hibás alakot"
            elif bad in forms:
                why = "a hibás alak UniMorph-alak: " + ", ".join(sorted(forms[bad])[:3])
            elif bc >= MIN_BAD and gc < RATIO * bc:
                why = f"gyakorisági arány {gc}:{bc}"
            if why:
                reasons.append(f"{good}/{bad}: {why}")
            else:
                good_specs.append((feat, good, bad))
        lemma_count = freq.get(lem, 0)
        why_word = None
        if not good_specs:
            why_word = "; ".join(reasons)
        elif note.startswith("unimorph:"):
            why_word = "a Hayes-számlálás és a UniMorph nem egyezik (" + note + ")"
        elif cls == "H1" and pos == "N" and lem in hayes and sum(hayes[lem]) >= HAYES_MIN:
            nak, nek = hayes[lem]
            fr = nak / (nak + nek)
            if (fr if direction == "irregular" else 1 - fr) < H1_FRAC:
                why_word = f"Hayes-arány nem egyértelmű ({nak}:{nek})"
        if not why_word and lemma_count < MIN_LEMMA:
            why_word = f"a szótári alak ritkább, mint {MIN_LEMMA} előfordulás ({lemma_count})"
        if why_word:
            stage = ("x_hunspell" if "hunspell" in why_word else "x_unimorph_alak" if "UniMorph-alak" in why_word else
                     "x_gyakorisagi_arany" if "gyakorisági arány" in why_word else "x_hayes" if "Hayes" in why_word else "x_ritka_lemma")
            funnel[key][stage] += 1
            dropped.append((cls, direction, lem, "; ".join(f"{g}/{b}" for _, g, b in specs), why_word))
            continue
        funnel[key]["2_ervenyes"] += 1
        pmw = lemma_count * 1e6 / tokens
        head = (noun_family if pos == "N" else verb_family).get(lem, lem)
        family = head if pos == "N" else head + " (ige)"
        flags = []
        for _, good, _ in good_specs:
            other = sorted(forms.get(good, set()) - {lem})
            if other:
                flags.append(f"a helyes alak más lemmáé is: {good} ({', '.join(other[:3])})")
        if note == "mixed":
            flags.append("kerek és kerekítetlen magánhangzó is van a tőben")
        if len(good_specs) < len(specs):
            flags.append("egy pár kiesett: " + "; ".join(reasons))
        item = {"id": f"{cls}|{pos}|{lem}", "class": cls, "direction": direction, "pos": pos, "lemma": lem, "family": family,
                "family_head": head,
                "ending": "".join(graphemes(lem)[-3:]), "freq_band": BANDS[0] if pmw >= BAND_PMW[0] else BANDS[1] if pmw >= BAND_PMW[1] else BANDS[2],
                "lemma_count": lemma_count, "lemma_pmw": round(pmw, 3), "specs": good_specs,
                "counts": {good: [freq.get(good, 0), freq.get(bad, 0)] for _, good, bad in good_specs},
                "hayes": list(hayes[lem]) if lem in hayes and pos == "N" else None, "flags": flags}
        kept.append(item)

    best = {}
    for c in kept:
        key = (c["class"], c["pos"], tuple(g for _, g, _ in c["specs"]))
        if key not in best or (c["lemma_count"], c["lemma"]) > (best[key]["lemma_count"], best[key]["lemma"]):
            best[key] = c
    for c in kept:
        if best[(c["class"], c["pos"], tuple(g for _, g, _ in c["specs"]))] is not c:
            funnel[(c["class"], c["direction"])]["x_azonos_alak"] += 1
            funnel[(c["class"], c["direction"])]["2_ervenyes"] -= 1
            dropped.append((c["class"], c["direction"], c["lemma"], "; ".join(f"{g}/{b}" for _, g, b in c["specs"]), "ugyanez az alak egy gyakoribb lemmánál is megvan"))
    kept = [c for c in kept if best[(c["class"], c["pos"], tuple(g for _, g, _ in c["specs"]))] is c]

    # balanced sampling: the same number of words in every direction of a class
    rng = random.Random(a.seed)
    chosen, class_stats = [], {}
    for cls in CLASSES:
        mine = [c for c in kept if c["class"] == cls]
        dirs = sorted({c["direction"] for c in mine})
        stat = {"nev": CLASSES[cls], "szavak": 0, "iranyok": {}}
        class_stats[cls] = stat
        if not dirs:
            continue
        # H1 has nouns and verbs: each part of speech is balanced on its own, so the two directions have the same mix
        blocks = sorted({c["pos"] for c in mine})
        per_dir = a.per_class // max(2, len(dirs)) // len(blocks)
        sel = collections.defaultdict(list)
        for pos in blocks:
            picked = {d: sample([c for c in mine if c["direction"] == d and c["pos"] == pos], per_dir, rng, a.family_cap, a.ending_cap)
                      for d in dirs}
            n = min(len(v) for v in picked.values())
            for d in dirs:
                sel[d].extend(picked[d][:n])
        for d in dirs:
            pool = [c for c in mine if c["direction"] == d]
            funnel[(cls, d)]["3_mintaban"] = len(sel[d])
            stat["iranyok"][d] = {"szavak": len(sel[d]), "csaladok": len({c["family"] for c in sel[d]}),
                                  "savok": dict(collections.Counter(c["freq_band"] for c in sel[d])),
                                  "szofaj": dict(collections.Counter(c["pos"] for c in sel[d])),
                                  "ervenyes_keszlet": len(pool), "ervenyes_csaladok": len({c["family"] for c in pool})}
            stat["szavak"] += len(sel[d])
            chosen.extend(sel[d])
    for cls in CLASSES:
        for i, item in enumerate(sorted((c for c in chosen if c["class"] == cls), key=lambda c: (c["direction"], c["lemma"]))):
            add_frames(item, i)
    chosen.sort(key=lambda c: (c["class"], c["direction"], c["lemma"]))

    with open(os.path.join(a.out, "pairs-jelolt.jsonl"), "w", encoding="utf-8") as fh:
        for c in chosen:
            fh.write(json.dumps(c, ensure_ascii=False) + "\n")
    with open(os.path.join(a.out, "atnezes-jelolt.tsv"), "w", encoding="utf-8") as fh:
        fh.write("osztály\tirány\tszó\thelyes\thibás\tsáv\tszó db\thelyes db\thibás db\tmegjegyzés\tdöntés (ok / ki)\n")
        for c in chosen:
            seen = []
            for p in c["pairs"]:
                if (p["good"], p["bad"]) in seen:
                    continue
                seen.append((p["good"], p["bad"]))
                gc, bc = c["counts"][p["good"]]
                fh.write("\t".join([c["class"], c["direction"], c["lemma"], p["good"], p["bad"], c["freq_band"], str(c["lemma_count"]),
                                    str(gc), str(bc), " | ".join(c["flags"]), ""]) + "\n")
    with open(os.path.join(a.out, "kiesettek.tsv"), "w", encoding="utf-8") as fh:
        fh.write("osztály\tirány\tszó\tpárok\tok\n")
        for d in sorted(dropped):
            fh.write("\t".join(d) + "\n")
    manifest = {
        "keszult": "tools/gen_pairs.py", "seed": a.seed, "per_class": a.per_class,
        "kuszobok": {"hayes_min_talalat": HAYES_MIN, "h2_arany": H2_FRAC, "h1_arany": H1_FRAC, "gyakorisagi_arany": RATIO,
                     "hibas_alak_min_db": MIN_BAD, "lemma_min_db": MIN_LEMMA, "sav_pmw": {"gyakori": BAND_PMW[0], "kozepes": BAND_PMW[1]},
                     "csalad_korlat": a.family_cap, "vegzodes_korlat": a.ending_cap},
        "forrasok": {"unimorph": {"fajl": os.path.basename(a.unimorph), "sha256": sha256(a.unimorph),
                                  "fonev_lemma": len(nouns), "ige_lemma": len(verbs), "alak": len(forms)},
                     "hayes": {"fajl": os.path.basename(a.hayes), "sha256": sha256(a.hayes), "to": len(hayes)},
                     "gyakorisag": {"fajl": os.path.basename(a.freq), "sha256": sha256(a.freq), "token": tokens, "fejlec": freq_head},
                     "hunspell": {"szotar": "hu_HU (enchant-2)", "dic_sha256": sha256("/usr/share/hunspell/hu_HU.dic"),
                                  "aff_sha256": sha256("/usr/share/hunspell/hu_HU.aff")}},
        "lemma_szures": {"fonev_ok": len(ok_noun), "ige_ok": len(ok_verb),
                         "osszetett_fonev": sum(1 for l in ok_noun if noun_family[l] != l),
                         "igekotos_ige": sum(1 for l in ok_verb if verb_family[l] != l)},
        "osszesen": {"szo": len(chosen), "par": sum(len(c["pairs"]) for c in chosen)},
        "osztalyok": class_stats,
        "tolcser": {f"{k[0]}|{k[1]}": dict(sorted(v.items())) for k, v in sorted(funnel.items())},
    }
    with open(os.path.join(a.out, "manifest.json"), "w", encoding="utf-8") as fh:
        json.dump(manifest, fh, ensure_ascii=False, indent=1)
    print(json.dumps({"osszesen": manifest["osszesen"], "osztalyok": {k: v["szavak"] for k, v in class_stats.items()}}, ensure_ascii=False))


if __name__ == "__main__":
    main()
