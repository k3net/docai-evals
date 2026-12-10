#!/usr/bin/env python3
"""Apply the blind review to the generated candidate set: candidate file + items/review-v1.0.tsv -> item file.

    python3 -I tools/gen_pairs.py ... --out ki
    python3 -I tools/apply_review.py ki/pairs-jelolt.jsonl items/review-v1.0.tsv --out pairs-v1.0.jsonl

A form pair stays only if the reviewer chose the generator's correct form (answer = correct) and the word was not
flagged as one to avoid (a flag drops every item of that word, in every class); an excluded form pair takes all its
carrier sentences with it. Words left without a pair are dropped, words that lost a pair get a flag. The `hayes` field (filter input only) is dropped. With the published
sources this reproduces items/pairs-v1.0.jsonl byte for byte (sha256 prefix 269b8d22415b6623).
"""
from __future__ import annotations

import argparse
import csv
import hashlib
import json

FLAG = "a kézi átnézés egy alakpárt kizárt"


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("candidates"); ap.add_argument("review"); ap.add_argument("--out", required=True)
    a = ap.parse_args()
    bad_pairs, bad_words = set(), set()
    with open(a.review, encoding="utf-8", newline="") as f:
        for r in csv.DictReader(f, delimiter="\t"):
            if r["flagged_avoid"] == "1":
                bad_words.add(r["word"])
            if r["answer"] != "correct":
                bad_pairs.add((r["item"], r["correct"], r["wrong"]))
    n_in = n_out = 0
    with open(a.candidates, encoding="utf-8") as f, open(a.out, "w", encoding="utf-8") as g:
        for line in f:
            if not line.strip():
                continue
            d = json.loads(line); n_in += 1
            if d["lemma"] in bad_words:
                continue
            pairs = [p for p in d["pairs"] if (d["id"], p["good"], p["bad"]) not in bad_pairs]
            if not pairs:
                continue
            if len(pairs) < len(d["pairs"]):
                d["flags"] = d["flags"] + [FLAG]
            d["pairs"] = pairs
            d.pop("hayes", None)
            g.write(json.dumps(d, ensure_ascii=False) + "\n"); n_out += 1
    sha = hashlib.sha256(open(a.out, "rb").read()).hexdigest()
    print(f"{n_in} -> {n_out} words, sha256 {sha[:16]}")


if __name__ == "__main__":
    main()
