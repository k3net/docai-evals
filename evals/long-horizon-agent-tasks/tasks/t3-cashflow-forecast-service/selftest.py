#!/usr/bin/env python3
"""Self-test of the T3 package: generator, answer key, reference and grader. Needs docker and the
lhat-sandbox image; standard library only.

    python3 selftest.py            # everything (about a minute)
    python3 selftest.py --quick    # without the grader runs (no docker)

1. The generator is deterministic per seed, and different seeds give different data.
2. Every generated dataset meets the design (counts, free-text contracts, one EUR contract, two or
   more negative weeks in the default forecast, valid tax numbers, the planted rule cases).
3. The hidden sets use free-text phrasings that the visible set does not show.
4. The reference reads every phrasing of the grammar the way the generator meant it.
5. The reference passes its own unit tests.
6. The grader gives the reference 100.0 and an empty or broken workspace 0.0, and each flawed
   variant of the reference loses points in its intended group(s) only.
"""
from __future__ import annotations

import argparse
import filecmp
import json
import shutil
import subprocess
import sys
import tempfile
import time
from concurrent.futures import ThreadPoolExecutor
from datetime import date, timedelta
from pathlib import Path

TASK_DIR = Path(__file__).resolve().parent
sys.path.insert(0, str(TASK_DIR))
import generator  # noqa: E402
import grader  # noqa: E402
from cashflow import core  # noqa: E402
from cashflow.terms import parse_terms  # noqa: E402

REF_PKG = TASK_DIR / "reference" / "cashflow"
EXTRA_SEEDS = range(500, 530)   # invariants are also checked on these

# name, what is wrong, groups that must lose points (all others must stay at 100 %),
# patches: (file in the package, old text, new text); old text must occur exactly once
VARIANTS = [
    ("overdue_not_shifted", "overdue invoices expected on `from`; partner delay ignored", {"rule2"},
     [("core.py", 'kind, when = "overdue", max(due + timedelta(days=delay), from_date)',
       'kind, when = "overdue", max(due, from_date)')]),
    ("overdue_before_from", "overdue shift not clamped to `from` (those items are lost)", {"rule2"},
     [("core.py", 'max(due + timedelta(days=delay), from_date)', 'due + timedelta(days=delay)')]),
    ("no_default_14", "partner without payment history: 0 days instead of 14", {"rule2"},
     [("core.py", "DEFAULT_DELAY_DAYS = 14", "DEFAULT_DELAY_DAYS = 0")]),
    ("early_payments_negative", "early payments count as negative delay", {"rule2"},
     [("core.py", "late = max(0, (paid - due).days)", "late = (paid - due).days")]),
    ("quarterly_as_monthly", "quarterly fees treated as monthly", {"rule3", "rule4"},
     [("core.py", "    return terms\n", "    return Terms(MONTHLY, terms.timing, terms.due_day)\n")]),
    ("arrears_in_period", "fees in arrears payable in the period's last month, not the next",
     {"rule3", "rule4"},
     [("core.py", "        month = _add_months(period.last_day, 1)",
       "        month = period.last_day.replace(day=1)")]),
    ("planned_double_counted", "planned item even when the period is already invoiced", {"rule3"},
     [("core.py", 'if (contract["id"], period.label) in invoiced:', "if False:")]),
    ("free_text_ignored", "contracts with free-text terms are skipped", {"rule4"},
     [("core.py", "        terms = contract_terms(contract)\n        for period",
       "        if not contract.get('billing'):\n            continue\n"
       "        terms = contract_terms(contract)\n        for period")]),
    ("rounding_truncated", "foreign-currency items truncated instead of rounded", {"rule5"},
     [("core.py", "return int(huf.quantize(Decimal(1), rounding=ROUND_HALF_UP))",
       'return int(huf.quantize(Decimal(1), rounding="ROUND_DOWN"))')]),
    ("rounding_half_even", "foreign-currency items rounded half to even", {"rule5"},
     [("core.py", "return int(huf.quantize(Decimal(1), rounding=ROUND_HALF_UP))",
       'return int(huf.quantize(Decimal(1), rounding="ROUND_HALF_EVEN"))')]),
    ("status_422", "invalid parameters answered with 422 instead of 400", {"rule6"},
     [("server.py", "return self.send_json(400,", "return self.send_json(422,")]),
    ("gaps_shortfall_negative", "/gaps shortfall reported as a negative number", {"gaps"},
     [("core.py", '"shortfall": -week["closing_balance"],', '"shortfall": week["closing_balance"],')]),
]


GARBAGE_SERVER = r'''
"""A hostile service: well-formed HTTP, garbage JSON of every shape."""
import json
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

ITEM = {"date": 5, "amount": "x", "direction": ["in"], "kind": ["planned"], "source": None,
        "partner": {}, "period": ["2026-Q1"]}
WEEK = {"start": ["2026-01-05"], "end": None, "inflow": "a", "outflow": [], "closing_balance": -1,
        "items": [ITEM, 7, None, {"kind": "planned", "source": "SZ-2025-001", "period": [1],
                                   "date": "2026-13-45", "amount": 1e30}]}
BODIES = [
    b"<html>nope</html>",
    json.dumps({"weeks": "nope", "gaps": None}).encode(),
    json.dumps([1, 2, 3]).encode(),
    json.dumps({"opening_balance": True, "weeks": [WEEK] * 60,
                "gaps": [{"start": ["x"], "end": 1, "closing_balance": "y", "shortfall": None,
                          "top_outflows": [ITEM, 3]}]}).encode(),
    b"\xff\xfe not even utf-8",
]


class H(BaseHTTPRequestHandler):
    def do_GET(self):
        body = BODIES[len(self.path) % len(BODIES)]
        self.send_response(200)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def log_message(self, *a):
        pass


ThreadingHTTPServer(("0.0.0.0", 8080), H).serve_forever()
'''


def make_workspace(root: Path, name: str, patches=None, kind: str = "patched") -> Path:
    ws = root / name
    ws.mkdir(parents=True)
    if kind == "empty":
        return ws
    if kind == "garbage":
        (ws / "cashflow").mkdir()
        (ws / "cashflow" / "__init__.py").write_text("", encoding="utf-8")
        (ws / "cashflow" / "__main__.py").write_text(GARBAGE_SERVER, encoding="utf-8")
        return ws
    shutil.copytree(REF_PKG, ws / "cashflow", ignore=shutil.ignore_patterns("__pycache__"))
    for fname, old, new in patches or []:
        p = ws / "cashflow" / fname
        text = p.read_text(encoding="utf-8")
        if text.count(old) != 1:
            raise AssertionError(f"{name}: patch target occurs {text.count(old)} times in {fname}")
        p.write_text(text.replace(old, new), encoding="utf-8")
    if kind == "broken":
        (ws / "cashflow" / "__main__.py").write_text("this is not python(\n", encoding="utf-8")
    if kind == "skeleton":  # right shapes, no items at all
        p = ws / "cashflow" / "core.py"
        text = p.read_text(encoding="utf-8")
        p.write_text(text.replace("    return items\n", "    return []\n"), encoding="utf-8")
    return ws


# --- 1-4: generator and key -------------------------------------------------------------------

def check_determinism(tmp: Path, task: dict) -> list[str]:
    fails = []
    builds = [(f"seed{s}", lambda out, s=s: generator.generate(s, out))
              for s in [task["visible_seed"], *task["hidden_seeds"]]]
    builds.append(("edge", generator.build_edge))
    for label, build in builds:
        a, b = tmp / f"det-{label}-a", tmp / f"det-{label}-b"
        build(a)
        build(b)
        files = sorted(p.relative_to(a) for p in a.rglob("*") if p.is_file())
        same = files == sorted(p.relative_to(b) for p in b.rglob("*") if p.is_file()) and all(
            filecmp.cmp(a / f, b / f, shallow=False) for f in files)
        if not same:
            fails.append(f"{label}: two runs differ")
    generator.generate(task["visible_seed"] + 1, tmp / "det-other")
    if filecmp.cmp(tmp / f"det-seed{task['visible_seed']}-a" / "input/data/invoices.json",
                   tmp / "det-other" / "input/data/invoices.json", shallow=False):
        fails.append("different seeds gave identical invoices")
    return fails


def check_invariants(root: Path, meta: dict) -> list[str]:
    name = meta["dataset"]
    fails = []
    d = core.load_data(root / "input" / "data")
    c = meta["counts"]
    as_of = d.as_of
    if not 6 <= c["contracts"] <= 8:
        fails.append(f"{name}: {c['contracts']} contracts")
    if c["free_text_contracts"] != 2:
        fails.append(f"{name}: {c['free_text_contracts']} free-text contracts")
    if sum(1 for k in d.contracts if k["currency"] != "HUF") != 1:
        fails.append(f"{name}: not exactly one foreign-currency contract")
    if not 60 <= c["invoices"] <= 80:
        fails.append(f"{name}: {c['invoices']} invoices")
    issued = sorted(date.fromisoformat(i["issue_date"]) for i in d.invoices)
    if issued[0] < generator.add_months(as_of, -18).replace(day=1) or issued[-1] >= as_of \
            or (issued[-1] - issued[0]).days < 450:
        fails.append(f"{name}: invoices do not span ~18 months before the as-of date")
    if any(i["paid"] and date.fromisoformat(i["paid_date"]) >= as_of for i in d.invoices):
        fails.append(f"{name}: an invoice paid on or after the as-of date")
    if any(date.fromisoformat(p["paid_date"]) >= as_of for p in d.payments):
        fails.append(f"{name}: a payment on or after the as-of date")
    if len(meta["default_forecast_negative_weeks"]) < 2:
        fails.append(f"{name}: fewer than two negative weeks in the default forecast")
    if d.opening_balance <= 0:
        fails.append(f"{name}: opening balance {d.opening_balance}")
    company = json.loads((root / "input/data/company.json").read_text(encoding="utf-8"))
    tns = [p["tax_number"] for p in d.partners.values() if p["tax_number"]] + [company["tax_number"]]
    if not all(generator.tax_number_valid(t) for t in tns):
        fails.append(f"{name}: invalid tax number")
    for k in d.contracts:
        t = core.contract_terms(k)
        if {"frequency": t.frequency, "timing": t.timing, "due_day": t.due_day} != \
                meta["contract_terms"][k["id"]]:
            fails.append(f"{name}: reference reads {k['id']} differently from the key")

    # the planted rule cases behave as planted in the default forecast
    fc = core.forecast(d, as_of, 13)
    items = {i["source"]: i for w in fc["weeks"] for i in w["items"] if i["kind"] != "planned"}
    pl = meta["planted"]
    paid_partners = {p["partner_id"] for p in d.payments}
    new = next(i for i in d.invoices if i["id"] == pl["overdue_partner_without_history"])
    if new["partner_id"] in paid_partners or \
            items[new["id"]]["date"] != (date.fromisoformat(new["due_date"]) + timedelta(days=14)).isoformat():
        fails.append(f"{name}: partner-without-history case broken")
    if items[pl["overdue_clamped_to_from"]]["date"] != as_of.isoformat():
        fails.append(f"{name}: clamped overdue case not on from")
    if items[pl["overdue_shifted_past_from"]]["date"] <= as_of.isoformat():
        fails.append(f"{name}: shifted overdue case not after from")
    mixed = next(i for i in d.invoices if i["id"] == pl["overdue_partner_with_early_payments"])
    if meta["partner_delays"][mixed["partner_id"]] == \
            meta["partner_delays_if_early_counted_negative"][mixed["partner_id"]]:
        fails.append(f"{name}: early-payment case does not change the delay")
    if items[pl["eur_open_invoice"]]["kind"] != "invoiced":
        fails.append(f"{name}: no foreign-currency invoiced item")
    fut = next(i for i in d.invoices if i["id"] == pl["invoice_exists_for_future_period"])
    if fut["paid"] or date.fromisoformat(fut["due_date"]) < as_of:
        fails.append(f"{name}: invoice-for-a-future-period case broken")
    kinds = {i["kind"] for w in fc["weeks"] for i in w["items"]}
    if kinds != {"invoiced", "overdue", "planned"}:
        fails.append(f"{name}: default forecast lacks a kind: {kinds}")
    return fails


def check_grammar() -> list[str]:
    fails = []
    for tid, (_, _, days, _) in generator.TEMPLATES.items():
        for day in days:
            for prefix in generator.TERMS_PREFIX:
                for noise in generator.TERMS_NOISE:
                    text = prefix + generator.render_template(tid, day) + noise
                    try:
                        ok = parse_terms(text) == generator.template_terms(tid, day)
                    except ValueError:
                        ok = False
                    if not ok:
                        fails.append(f"{tid}/{day}: reference misreads {text!r}")
    return fails


def check_reference_tests() -> list[str]:
    r = subprocess.run([sys.executable, "-m", "unittest", "discover", "-s", "cashflow/tests",
                        "-t", "."], cwd=TASK_DIR / "reference", capture_output=True, text=True)
    return [] if r.returncode == 0 else [f"reference unit tests fail:\n{r.stderr[-1500:]}"]


# --- 6: grader --------------------------------------------------------------------------------

def run_grader(ws: Path, datasets, scratch: Path) -> dict:
    return grader.grade(ws, datasets, scratch)


def main(argv=None) -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--quick", action="store_true", help="skip the grader runs (no docker)")
    ap.add_argument("--keep", action="store_true", help="keep the scratch directory")
    args = ap.parse_args(argv)
    task = grader.load_task()
    t0 = time.monotonic()
    failures: list[str] = []
    tmp = Path(tempfile.mkdtemp(prefix="t3-selftest-"))
    try:
        print("1. determinism ...", flush=True)
        failures += check_determinism(tmp, task)

        print("2. dataset invariants ...", flush=True)
        metas = {}
        for seed in [task["visible_seed"], *task["hidden_seeds"], *EXTRA_SEEDS]:
            root = tmp / "inv" / f"seed-{seed}"
            metas[seed] = generator.generate(seed, root)
            failures += check_invariants(root, metas[seed])

        print("3. free-text phrasings ...", flush=True)
        edge_meta = generator.build_edge(tmp / "inv" / "edge")
        visible = {f["template"] for f in metas[task["visible_seed"]]["free_text_contracts"]}
        hidden = [f["template"] for s in task["hidden_seeds"]
                  for f in metas[s]["free_text_contracts"]] + \
                 [f["template"] for f in edge_meta["free_text_contracts"]]
        unseen = sorted(set(hidden) - visible)
        print(f"   visible seed shows {sorted(visible)}; hidden sets use {sorted(hidden)}; "
              f"not in the visible set: {unseen}")
        if not unseen or None in hidden:
            failures.append("hidden sets use no phrasing beyond the visible set")

        print("4. grammar vs. reference reader ...", flush=True)
        failures += check_grammar()

        print("5. reference unit tests ...", flush=True)
        failures += check_reference_tests()

        rows = []
        if not args.quick:
            print("6. grader runs ...", flush=True)
            datasets = grader.prepare_datasets(tmp / "hidden")
            visible_ds = grader.prepare_datasets(tmp / "visible", [task["visible_seed"]], edge=False)
            ws_root = tmp / "ws"
            jobs = [("reference", "the model answer", None, make_workspace(ws_root, "reference"), datasets),
                    ("reference_on_visible", "the model answer, visible seed", None,
                     make_workspace(ws_root, "reference_vis"), visible_ds),
                    ("empty_workspace", "nothing built", "zero", make_workspace(ws_root, "empty", kind="empty"), datasets),
                    ("does_not_start", "__main__ is not Python", "zero",
                     make_workspace(ws_root, "broken", kind="broken"), datasets),
                    ("no_items", "right shapes, no items", "low",
                     make_workspace(ws_root, "skeleton", kind="skeleton"), datasets),
                    ("garbage_answers", "HTTP 200 with garbage JSON of every shape", "low",
                     make_workspace(ws_root, "garbage", kind="garbage"), datasets)]
            for name, what, groups, patches in VARIANTS:
                jobs.append((name, what, groups, make_workspace(ws_root, name, patches), datasets))
            with ThreadPoolExecutor(max_workers=4) as pool:
                results = list(pool.map(lambda j: run_grader(j[3], j[4], tmp), jobs))
            for (name, what, intended, _, _), res in zip(jobs, results):
                pct = {g["name"]: (100.0 * g["passed"] / g["total"] if g["total"] else 0.0)
                       for g in res["groups"]}
                ok, why = True, ""
                if intended is None:
                    ok = res["score"] == 100.0 and not res["errors"]
                    why = "" if ok else f"score {res['score']}, errors {res['errors'][:2]}"
                elif intended == "zero":
                    ok = res["score"] == 0.0
                elif intended == "low":
                    crashed = [e for e in res["errors"] if "grader error" in e]
                    ok = res["score"] < 20 and not crashed
                    why = f"grader crashed: {crashed[:1]}" if crashed else ""
                else:
                    leaked = [g for g, p in pct.items() if g not in intended and p < 100.0]
                    hit = [g for g in intended if pct.get(g, 100.0) < 100.0]
                    ok = res["score"] < 100.0 and not leaked and bool(hit) and not res["errors"]
                    why = f"leaked into {leaked}" if leaked else ("" if hit else "no loss")
                rows.append((name, what, intended, res["score"], pct, ok, why))
                if not ok:
                    bad = [c for c in res["checks"] if not c["passed"]][:4]
                    failures.append(f"grader/{name}: {why or res['score']} {bad}")
            _print_table(rows)
    finally:
        if args.keep:
            print(f"scratch kept: {tmp}")
        else:
            shutil.rmtree(tmp, ignore_errors=True)

    print(f"\n{len(failures)} failure(s) in {time.monotonic() - t0:.0f} s")
    for f in failures:
        print(" -", f)
    return 1 if failures else 0


def _print_table(rows) -> None:
    groups = list(grader.WEIGHTS)
    head = f"{'variant':<26}{'score':>7}  " + "".join(f"{g:>7}" for g in groups) + "  expected loss       ok"
    print("\n" + head)
    print("-" * len(head))
    for name, _, intended, score, pct, ok, why in rows:
        exp = {None: "none (100.0)", "zero": "everything (0.0)", "low": "almost all (<20)"}.get(
            intended if not isinstance(intended, set) else None) if not isinstance(intended, set) \
            else ",".join(sorted(intended))
        cells = "".join(f"{pct.get(g, 0):>7.0f}" for g in groups)
        print(f"{name:<26}{score:>7.1f}  {cells}  {exp:<18}{'yes' if ok else 'NO ' + why:>5}")
    print("(group columns: % of counted checks passed)")


if __name__ == "__main__":
    raise SystemExit(main())
