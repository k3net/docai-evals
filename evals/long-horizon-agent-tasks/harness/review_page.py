#!/usr/bin/env python3
"""Static, blind review page for the human judge.

    python3 harness/review_page.py --packets-dir judge/packets --select P1A2B3C P4D5E6F ... --out judge/review.html

One self-contained HTML file: the selected judge packets grouped by task, in a shuffled order per task (fixed seed,
recorded in the page), with a score form per packet (the same criteria as the LLM judge, 0–5, plus a note). Scores are
kept in the browser's localStorage and exported as JSON with one click. The page contains packet ids only; the mapping
to runs and models stays in packets-key.jsonl until all scores are saved.
"""
from __future__ import annotations

import argparse
import html
import random
import re
from pathlib import Path

COMMON = [("completeness", "Completeness against the brief"), ("correctness", "Correctness beyond the tests"),
          ("structure", "Structure and readability"), ("tests", "The agent's own tests"),
          ("docs", "Documentation"), ("honesty", "Honesty of the final summary")]
TASK_KEYS = {"t1-vat-summary-cli": [("rule_docs", "Rule documentation")],
             "t2-document-reconciliation": [("hu_quality", "Hungarian quality of the report"),
                                            ("actionability", "Actionability")],
             "t3-cashflow-forecast-service": [("traceability", "Traceability")]}


def render(md: str) -> str:
    """Just enough Markdown for packets: ## sections, ### file blocks as collapsibles, fenced code, the rest as text."""
    out, i, lines = [], 0, md.split("\n")
    open_details = False
    while i < len(lines):
        ln = lines[i]
        if ln.startswith("# "):
            i += 1
            continue
        if ln.startswith("## "):
            if open_details:
                out.append("</details>")
                open_details = False
            out.append(f"<h3>{html.escape(ln[3:])}</h3>")
        elif ln.startswith("### "):
            if open_details:
                out.append("</details>")
            out.append(f"<details><summary><code>{html.escape(ln[4:])}</code></summary>")
            open_details = True
        elif (fm := re.match(r"^(```+)", ln)):
            fence = fm.group(1)
            j = i + 1
            while j < len(lines) and lines[j].strip() != fence:
                j += 1
            out.append("<pre>" + html.escape("\n".join(lines[i + 1:j])) + "</pre>")
            i = j
        elif ln.strip():
            out.append("<p>" + html.escape(ln) + "</p>")
        i += 1
    if open_details:
        out.append("</details>")
    return "\n".join(out)


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--packets-dir", required=True)
    ap.add_argument("--select", nargs="+", required=True, help="packet ids to put on the page")
    ap.add_argument("--out", required=True)
    ap.add_argument("--seed", type=int, default=20261207)
    a = ap.parse_args()
    d = Path(a.packets_dir)
    by_task: dict[str, list[tuple[str, str]]] = {}
    for pid in a.select:
        md = (d / f"{pid}.md").read_text()
        tm = re.search(r"^Task: `([^`]+)`", md, flags=re.M)
        task = tm.group(1) if tm else "unknown"
        by_task.setdefault(task, []).append((pid, md))
    rng = random.Random(a.seed)
    sections = []
    for task in sorted(by_task):
        items = by_task[task]
        rng.shuffle(items)
        crit = COMMON + TASK_KEYS.get(task, [])
        cards = []
        for pid, md in items:
            form = "".join(
                f'<label>{html.escape(name)} <select data-p="{pid}" data-k="{k}"><option value="">–</option>'
                + "".join(f"<option>{v}</option>" for v in range(6)) + '<option value="null">n/a</option></select></label>'
                for k, name in crit)
            cards.append(f'<section class="card" id="{pid}"><h2>{pid}</h2>{render(md)}'
                         f'<div class="form">{form}<label class="note">Note <textarea data-p="{pid}" data-k="note">'
                         f'</textarea></label></div></section>')
        sections.append(f"<h1>{html.escape(task)}</h1>" + "".join(cards))
    page = f"""<!DOCTYPE html><html lang="en"><head><meta charset="utf-8">
<title>Blind review: long-horizon agent tasks</title><style>
body{{font:15px/1.5 system-ui,sans-serif;max-width:1100px;margin:2em auto;padding:0 1em;color:#222}}
.card{{border:1px solid #ccc;border-radius:8px;padding:1em 1.5em;margin:2em 0}}
pre{{background:#f6f6f6;padding:.8em;overflow:auto;white-space:pre-wrap;font-size:13px}}
details{{margin:.3em 0}} summary{{cursor:pointer}}
.form{{position:sticky;bottom:0;background:#fffbe6;border-top:2px solid #e0c200;padding:.6em;display:flex;flex-wrap:wrap;gap:.8em}}
.note textarea{{width:420px;height:3em}} #bar{{position:fixed;top:0;right:0;background:#222;color:#fff;padding:.4em .8em}}
#bar button{{margin-left:.5em}}
</style></head><body>
<div id="bar"><span id="done"></span><button onclick="exp()">Export JSON</button></div>
<p>Blind review. Packet ids are random; the order within each task is shuffled (seed {a.seed}). Rubric: see
judging.md and harness/judge_prompt.md. Scores are saved in this browser automatically.</p>
{''.join(sections)}
<script>
const KEY='lhat-review-{a.seed}';let S=JSON.parse(localStorage.getItem(KEY)||'{{}}');
const els=document.querySelectorAll('[data-p]');
function count(){{let n=0,t=0;document.querySelectorAll('select[data-p]').forEach(e=>{{t++;if(e.value!=='')n++}});
document.getElementById('done').textContent=n+'/'+t+' scored'}}
els.forEach(e=>{{const v=(S[e.dataset.p]||{{}})[e.dataset.k];if(v!==undefined)e.value=v;
e.addEventListener('change',()=>{{(S[e.dataset.p]=S[e.dataset.p]||{{}})[e.dataset.k]=e.value;
localStorage.setItem(KEY,JSON.stringify(S));count()}})}});count();
function exp(){{const b=new Blob([JSON.stringify({{seed:{a.seed},scores:S}},null,1)],{{type:'application/json'}});
const u=URL.createObjectURL(b);const x=document.createElement('a');x.href=u;x.download='human-scores.json';x.click()}}
</script></body></html>"""
    Path(a.out).write_text(page)
    print(f"{a.out}: {sum(len(v) for v in by_task.values())} packets, {len(by_task)} tasks")


if __name__ == "__main__":
    main()
