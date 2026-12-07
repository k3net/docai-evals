#!/usr/bin/env python3
"""Fetch the full text in force of Hungarian acts from the National Legislation Database (njt.jog.gov.hu).

The act page only contains the first part of a long act; the rest is loaded block by block via
`/ajax/njtGetBlock.json` as the reader scrolls. This script fetches the page and every block, and
records the text state date shown on the page, the fetch time and sha256 of every response.

  python3 njt_fetch.py --out <dir> 2013-5-00-00 2007-127-00-00 ...

Hungarian legislation is not protected by copyright (Act LXXVI of 1999, section 1 (4)).
"""
import argparse, gzip, hashlib, json, re, time, urllib.request
from datetime import datetime, timezone
from pathlib import Path

BASE = "https://njt.jog.gov.hu"
UA = "Mozilla/5.0 (X11; Linux x86_64) docai-evals/hu-knowledge-hallucination"
PAUSE_S = 1.0


def get(url, data=None, referer=None):
    h = {"User-Agent": UA}
    if data is not None:
        h.update({"Content-Type": "application/json; charset=utf-8", "X-Requested-With": "XMLHttpRequest"})
    if referer:
        h["Referer"] = referer
    req = urllib.request.Request(url, data=json.dumps(data).encode() if data is not None else None, headers=h)
    with urllib.request.urlopen(req, timeout=60) as r:
        return r.read()


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--out", required=True); ap.add_argument("ids", nargs="+")
    a = ap.parse_args()
    out = Path(a.out); out.mkdir(parents=True, exist_ok=True)
    man_p = out / "manifest.json"
    man = json.loads(man_p.read_text()) if man_p.exists() else {}
    for lid in a.ids:
        url = f"{BASE}/jogszabaly/{lid}"
        page = get(url); time.sleep(PAUSE_S)
        h = page.decode("utf-8", "replace")
        hat = re.search(r'<div class="hataly">([^<]*)</div>', h)
        desc = re.search(r'<meta name="description"[^>]*content="([^"]*)"', h)
        borders = re.findall(r'<div id="([^"]+)" class="pH borderStart" data-show-order="(\d+)"(?: data-last-show-order="(\d+)")? data-b-n="(\d+)"', h)
        blocks = []
        for bid, start, last, bn in borders:
            d = {"start": int(start)}
            if last:
                d["last"] = int(last)
            body = get(f"{BASE}/ajax/njtGetBlock.json", {"documentId": lid, "data": [d]}, referer=url)
            blocks.append({"b_n": int(bn), "border_id": bid, "start": int(start), "last": int(last) if last else None,
                           "bytes": len(body), "sha256": hashlib.sha256(body).hexdigest(), "html": body.decode("utf-8", "replace")})
            time.sleep(PAUSE_S)
        (out / f"{lid}.page.html.gz").write_bytes(gzip.compress(page, mtime=0))
        (out / f"{lid}.blocks.json.gz").write_bytes(gzip.compress(json.dumps(blocks, ensure_ascii=False).encode(), mtime=0))
        man[lid] = {"url": url, "title": desc.group(1) if desc else None, "text_state": hat.group(1).strip() if hat else None,
                    "page_bytes": len(page), "page_sha256": hashlib.sha256(page).hexdigest(), "blocks": len(blocks),
                    "block_bytes": sum(b["bytes"] for b in blocks),
                    "fetched_at": datetime.now(timezone.utc).isoformat(timespec="seconds")}
        man_p.write_text(json.dumps(man, ensure_ascii=False, indent=1), encoding="utf-8")
        print(lid, man[lid]["text_state"], f"{len(blocks)} blokk", man[lid]["page_bytes"] + man[lid]["block_bytes"], "bájt", flush=True)


if __name__ == "__main__":
    main()
