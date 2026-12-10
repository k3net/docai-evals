#!/usr/bin/env python3
"""Word-form frequency table from the Hungarian Wikipedia (Hugging Face `wikimedia/wikipedia`, config 20231101.hu).

  python3 -I tools/count_forms.py SHARD_DIR OUT.tsv.gz [--min-count 2]

A token is a maximal run of Hungarian letters, lower-cased, so a sentence-initial or proper-name spelling is counted
together with the common word. Only the counts are kept; the article text is not stored. The header lines of the
output record the shards (sha256), the number of articles, tokens and types, and the cut-off.
"""
import site
import sys

sys.path.append(site.getusersitepackages())  # -I drops the user site-packages, where pyarrow is installed

import argparse  # noqa: E402
import collections  # noqa: E402
import gzip  # noqa: E402
import hashlib  # noqa: E402
import os  # noqa: E402
import re  # noqa: E402

import pyarrow.parquet as pq  # noqa: E402

TOKEN = re.compile(r"[a-záéíóöőúüű]+")


def sha256(path: str) -> str:
    h = hashlib.sha256()
    with open(path, "rb") as fh:
        for block in iter(lambda: fh.read(1 << 20), b""):
            h.update(block)
    return h.hexdigest()


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("shard_dir"); ap.add_argument("out"); ap.add_argument("--min-count", type=int, default=2)
    a = ap.parse_args()
    shards = sorted(f for f in os.listdir(a.shard_dir) if f.endswith(".parquet"))
    if not shards:
        sys.exit("no parquet shard in " + a.shard_dir)
    counts = collections.Counter()
    articles = 0
    meta = []
    for name in shards:
        path = os.path.join(a.shard_dir, name)
        meta.append(f"{name} sha256={sha256(path)} bytes={os.path.getsize(path)}")
        for batch in pq.ParquetFile(path).iter_batches(batch_size=2000, columns=["text"]):
            for text in batch.column(0).to_pylist():
                if text:
                    counts.update(TOKEN.findall(text.lower()))
                    articles += 1
        print(f"{name}: {articles} articles, {len(counts)} types so far", flush=True)
    tokens = sum(counts.values())
    kept = [(w, c) for w, c in counts.items() if c >= a.min_count]
    kept.sort(key=lambda x: (-x[1], x[0]))
    with gzip.open(a.out, "wt", encoding="utf-8") as out:
        out.write("# source=huggingface.co/datasets/wikimedia/wikipedia config=20231101.hu\n")
        for m in meta:
            out.write(f"# shard {m}\n")
        out.write(f"# articles={articles} tokens={tokens} types={len(counts)} min_count={a.min_count} kept={len(kept)}\n")
        out.write("# tokenisation: maximal runs of [a-záéíóöőúüű] after lower-casing\n")
        for w, c in kept:
            out.write(f"{w}\t{c}\n")
    print(f"done: {articles} articles, {tokens} tokens, {len(counts)} types, {len(kept)} kept -> {a.out}")


if __name__ == "__main__":
    main()
