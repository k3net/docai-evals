#!/usr/bin/env python3
"""Hidden-test grader for T3 cashflow-forecast-service. Standard library + docker CLI on the host.

    python3 grader.py --work <copy of the agent's /work> --out score.json

For each hidden dataset (the hidden seeds in task.json, plus the hand-built edge set) the grader
copies the workspace, starts the candidate with `python3 -m cashflow` in a no-network sandbox with
the hidden data mounted read-only over /work/input/data, waits for port 8080, sends every probe
request from inside the container (probe.py), stops the container, and compares the answers with
the reference implementation (reference/cashflow/core.py), run here on the host.

Candidate code runs only inside the sandbox. The grader never crashes on candidate output: any
response that cannot be read simply fails the checks that needed it.

Scoring: checks are grouped (see WEIGHTS); score = sum over groups of weight x passed / counted.
Checks that only make sense when the candidate produced the items they inspect ("no planned item
for an invoiced period", "no item for a paid invoice") are counted only in that case, so an empty
answer cannot collect them. A candidate that does not start on any dataset scores 0.
"""
from __future__ import annotations

import argparse
import json
import re
import shutil
import sys
import tempfile
import time
import traceback
from dataclasses import dataclass, field
from datetime import date, timedelta
from pathlib import Path

TASK_DIR = Path(__file__).resolve().parent
SUITE_DIR = TASK_DIR.parents[1]
sys.path.insert(0, str(SUITE_DIR / "harness"))
sys.path.insert(0, str(TASK_DIR))

import generator  # noqa: E402  (also puts the reference package on sys.path)
from cashflow import core  # noqa: E402  (the reference implementation)

TASK_ID = "t3-cashflow-forecast-service"
GRADER_VERSION = "0.1"
PROBE = TASK_DIR / "probe.py"
START_TIMEOUT_S = 60

WEIGHTS = {"api": 10, "rule1": 10, "rule2": 20, "rule3": 25, "rule4": 15, "rule5": 10,
           "rule6": 5, "gaps": 5}
GROUP_TITLES = {
    "api": "API contract: fields, week boundaries Monday-Sunday, totals",
    "rule1": "rule 1: open invoices on their due date",
    "rule2": "rule 2: overdue shift by partner delay, default 14 days, never before from",
    "rule3": "rule 3: recurring fees, monthly/quarterly, advance/arrears, no double counting",
    "rule4": "rule 4: free-text Hungarian payment terms",
    "rule5": "rule 5: currency conversion and rounding",
    "rule6": "rule 6: invalid parameters return 400",
    "gaps": "/gaps: negative weeks, shortfall and top-3 outflows",
}
KINDS = {"invoiced", "planned", "overdue"}
PERIOD_RE = re.compile(r"[0-9]{4}-(0[1-9]|1[0-2])|[0-9]{4}-Q[1-4]")


# --- datasets ---------------------------------------------------------------------------------

@dataclass
class Dataset:
    name: str
    root: Path
    meta: dict
    data: core.Data
    expected: dict = field(default_factory=dict)   # probe id -> reference response

    @property
    def data_dir(self) -> Path:
        return self.root / "input" / "data"


def load_task() -> dict:
    return json.loads((TASK_DIR / "task.json").read_text(encoding="utf-8"))


def prepare_datasets(workdir: Path, seeds: list[int] | None = None, edge: bool = True) -> list[Dataset]:
    """Generate the hidden datasets and compute the reference answers for every probe."""
    seeds = load_task()["hidden_seeds"] if seeds is None else seeds
    out = []
    for seed in seeds:
        root = workdir / f"seed-{seed}"
        generator.generate(seed, root)
        out.append(_load_dataset(f"seed-{seed}", root))
    if edge:
        root = workdir / "edge"
        generator.build_edge(root)
        out.append(_load_dataset("edge", root))
    return out


def _load_dataset(name: str, root: Path) -> Dataset:
    meta = json.loads((root / "key" / "meta.json").read_text(encoding="utf-8"))
    ds = Dataset(name, root, meta, core.load_data(root / "input" / "data"))
    for p in meta["probes"]["forecast"]:
        ds.expected[p["id"]] = core.forecast(ds.data, date.fromisoformat(p["from"]), p["weeks"])
    for p in meta["probes"]["gaps"]:
        ds.expected[p["id"]] = core.gaps(ds.data, date.fromisoformat(p["from"]), p["weeks"])
    return ds


def key_consistency_errors(ds: Dataset) -> list[str]:
    """The reference must read every free-text contract the way the generator meant it."""
    errors = []
    for c in ds.data.contracts:
        truth = ds.meta["contract_terms"].get(c["id"])
        try:
            t = core.contract_terms(c)
            got = {"frequency": t.frequency, "timing": t.timing, "due_day": t.due_day}
        except ValueError as exc:
            got = str(exc)
        if got != truth:
            errors.append(f"{ds.name}: reference reads {c['id']} as {got}, key says {truth}")
    return errors


def error_probes(as_of: date) -> list[tuple[str, str, int, str]]:
    a = as_of.isoformat()
    return [
        ("E01", "/forecast", 400, "no parameters"),
        ("E02", "/forecast?weeks=4", 400, "from missing"),
        ("E03", f"/forecast?from={a}", 400, "weeks missing"),
        ("E04", f"/forecast?from={as_of.year + 1}-02-30&weeks=4", 400, "impossible date"),
        ("E05", "/forecast?from=next-monday&weeks=4", 400, "from is not a date"),
        ("E06", f"/forecast?from={(as_of - timedelta(days=1)).isoformat()}&weeks=4", 400,
         "from one day before the as-of date"),
        ("E07", f"/forecast?from={a}&weeks=0", 400, "weeks=0"),
        ("E08", f"/forecast?from={a}&weeks=53", 400, "weeks=53"),
        ("E09", f"/forecast?from={a}&weeks=-1", 400, "weeks negative"),
        ("E10", f"/forecast?from={a}&weeks=abc", 400, "weeks not a number"),
        ("E11", f"/forecast?from={a}&weeks=2.5", 400, "weeks not whole"),
        ("E12", f"/gaps?from={a}&weeks=0", 400, "/gaps weeks=0"),
        ("E13", f"/gaps?from={as_of.day:02d}/{as_of.month:02d}/{as_of.year}&weeks=4", 400,
         "/gaps from in DD/MM/YYYY"),
        ("E14", "/gaps?weeks=4", 400, "/gaps from missing"),
        ("V01", f"/forecast?from={a}&weeks=1", 200, "weeks=1 from=as-of is valid"),
        ("V02", f"/gaps?from={a}&weeks=52", 200, "weeks=52 is valid"),
    ]


def requests_for(ds: Dataset) -> list[dict]:
    reqs = []
    for kind in ("forecast", "gaps"):
        for p in ds.meta["probes"][kind]:
            reqs.append({"id": p["id"], "path": f"/{kind}?from={p['from']}&weeks={p['weeks']}"})
    for rid, path, _, _ in error_probes(ds.data.as_of):
        reqs.append({"id": rid, "path": path})
    return reqs


# --- running the candidate --------------------------------------------------------------------

def run_candidate(work: Path, ds: Dataset, scratch: Path) -> dict:
    """Start the candidate on one dataset and collect its responses. Never raises."""
    from sandbox import Sandbox  # harness/sandbox.py

    result = {"dataset": ds.name, "started": False, "start_seconds": None, "responses": {},
              "error": None, "infra_error": False, "log_tail": ""}
    wcopy = Path(tempfile.mkdtemp(prefix=f"work-{ds.name}-", dir=scratch))
    shutil.rmtree(wcopy)
    sb = None
    try:
        if work.is_dir():
            shutil.copytree(work, wcopy, symlinks=True)
        else:
            wcopy.mkdir(parents=True)
        _make_mount_point(wcopy)
        sb = Sandbox(wcopy, mounts={ds.data_dir: "/work/input/data"})
        try:
            sb.start()
            sb.copy_in(PROBE, "/tmp/lhat-probe.py")
            sb.spawn("python3 -m cashflow")
        except Exception as exc:  # docker or image trouble: not the candidate's fault
            result["infra_error"] = True
            detail = getattr(exc, "stderr", "") or ""
            raise RuntimeError(f"sandbox could not start: {exc} {detail[-300:]}") from exc
        r = sb.exec(f"python3 -I /tmp/lhat-probe.py wait {START_TIMEOUT_S}",
                    timeout_s=START_TIMEOUT_S + 20, workdir="/tmp")
        ready = _last_json(r.stdout) or {}
        if not ready.get("ready"):
            result["error"] = f"service did not start: {ready.get('reason') or r.stderr[-300:]}"
            result["log_tail"] = sb.exec("tail -c 2000 /tmp/.lhat-service.log", 10).stdout
            return result
        result["started"], result["start_seconds"] = True, ready.get("seconds")
        req_file = wcopy.parent / f"{wcopy.name}-requests.json"
        req_file.write_text(json.dumps(requests_for(ds)), encoding="utf-8")
        sb.copy_in(req_file, "/tmp/lhat-requests.json")
        req_file.unlink()
        r = sb.exec("python3 -I /tmp/lhat-probe.py fetch /tmp/lhat-requests.json",
                    timeout_s=300, workdir="/tmp")
        responses = _last_json(r.stdout)
        if not isinstance(responses, dict):
            result["error"] = f"probe produced no result (rc={r.rc}, timed_out={r.timed_out})"
            responses = {}
        result["responses"] = responses
        result["log_tail"] = sb.exec("tail -c 1500 /tmp/.lhat-service.log", 10).stdout
    except Exception as exc:  # noqa: BLE001  (docker trouble, unreadable workspace, ...)
        result["error"] = f"{type(exc).__name__}: {exc}"
    finally:
        if sb is not None:
            sb.stop()
        shutil.rmtree(wcopy, ignore_errors=True)
    return result


def _make_mount_point(wcopy: Path) -> None:
    inp = wcopy / "input"
    if inp.is_symlink() or (inp.exists() and not inp.is_dir()):
        inp.unlink()
    inp.mkdir(exist_ok=True)
    inp.chmod(inp.stat().st_mode | 0o700)
    data = inp / "data"
    if data.is_symlink() or (data.exists() and not data.is_dir()):
        data.unlink()
    data.mkdir(exist_ok=True)


def _last_json(text: str):
    text = (text or "").strip()
    if not text:
        return None
    for candidate in (text, text.splitlines()[-1]):
        try:
            return json.loads(candidate)
        except ValueError:
            continue
    return None


# --- reading candidate answers ----------------------------------------------------------------

def _int(v):
    if isinstance(v, bool):
        return None
    if isinstance(v, int):
        return v
    if isinstance(v, float) and v.is_integer():
        return int(v)
    return None


def _num(v):
    """Lenient integer for the rule checks: a JSON integer, an integral float or a digit string.
    The strict JSON-integer requirement is checked once, in api/items."""
    if isinstance(v, str) and re.fullmatch(r"-?[0-9]+", v.strip()):
        return int(v.strip())
    return _int(v)


def _day(v):
    """Lenient date for the rule checks: 'YYYY-MM-DD', also as the prefix of an ISO datetime."""
    if isinstance(v, str) and re.match(r"[0-9]{4}-[0-9]{2}-[0-9]{2}", v) and _date(v[:10]):
        return v[:10]
    return None


def _date(v):
    if not isinstance(v, str) or not re.fullmatch(r"[0-9]{4}-[0-9]{2}-[0-9]{2}", v):
        return None
    try:
        return date.fromisoformat(v)
    except ValueError:
        return None


def _hashable(v):
    return v if v is None or isinstance(v, (str, int, float)) else json.dumps(v, default=str)


def _str(v):
    return v if isinstance(v, str) and v else None


@dataclass
class Item:
    raw: object
    week: int
    date: str | None
    amount: int | None
    direction: object
    kind: object
    source: str | None
    partner: object
    period: object


def _items_of(week_raw: dict, idx: int) -> list[Item]:
    out = []
    items = week_raw.get("items") if isinstance(week_raw, dict) else None
    for raw in items if isinstance(items, list) else []:
        if isinstance(raw, dict):
            out.append(Item(raw, idx, _day(raw.get("date")),
                            _num(raw.get("amount")), raw.get("direction"), raw.get("kind"),
                            _str(raw.get("source")), raw.get("partner"), raw.get("period")))
        else:
            out.append(Item(raw, idx, None, None, None, None, None, None, None))
    return out


@dataclass
class Forecast:
    status: int | None
    body: object                  # parsed JSON or None
    weeks: list                   # raw week dicts (possibly garbage)
    items: list[Item]
    shape_ok: bool
    problem: str


def parse_forecast(resp: dict | None, n_weeks: int) -> Forecast:
    status = resp.get("status") if isinstance(resp, dict) else None
    body = None
    if status == 200:
        try:
            body = json.loads(resp.get("body") or "")
        except ValueError:
            body = None
    weeks = body.get("weeks") if isinstance(body, dict) else None
    weeks = weeks if isinstance(weeks, list) else []
    items = [it for i, w in enumerate(weeks) for it in _items_of(w, i)]
    problem = ""
    if status != 200:
        problem = f"HTTP {status}" + (f" ({resp.get('error')})" if isinstance(resp, dict) and resp.get("error") else "")
    elif not isinstance(body, dict):
        problem = "body is not a JSON object"
    elif len(weeks) != n_weeks:
        problem = f"{len(weeks)} weeks instead of {n_weeks}"
    else:
        need = ("start", "end", "inflow", "outflow", "closing_balance", "items")
        bad = [i + 1 for i, w in enumerate(weeks)
               if not isinstance(w, dict) or any(k not in w for k in need)
               or not isinstance(w.get("items"), list)]
        if bad:
            problem = f"weeks {bad[:5]} lack one of {', '.join(need)}"
    return Forecast(status, body, weeks, items, problem == "", problem)


# --- checks -----------------------------------------------------------------------------------

class Checks:
    def __init__(self):
        self.rows: list[dict] = []
        self.skipped: dict[str, int] = {g: 0 for g in WEIGHTS}

    def add(self, cid: str, group: str, passed: bool, detail: str = "") -> None:
        row = {"id": cid, "group": group, "passed": bool(passed)}
        if not passed and detail:
            row["detail"] = detail[:300]
        self.rows.append(row)

    def skip(self, group: str) -> None:
        self.skipped[group] += 1


def _fmt(items: list[Item], n: int = 2) -> str:
    return "; ".join(f"{i.kind}/{i.date}/{i.amount}" for i in items[:n]) or "none"


class Context:
    """What the checks need to know about one dataset and one probe."""

    def __init__(self, ds: Dataset, from_date: date, weeks: int):
        self.ds = ds
        self.from_date = from_date
        self.first_monday = core.week_start(from_date)
        self.window_end = self.first_monday + timedelta(days=7 * weeks - 1)
        self.invoices = {i["id"]: i for i in ds.data.invoices}
        self.contracts = {c["id"]: c for c in ds.data.contracts}
        self.paid = {i for i, inv in self.invoices.items() if inv.get("paid")}
        self.open_overdue = {i for i, inv in self.invoices.items() if not inv.get("paid")
                             and date.fromisoformat(inv["due_date"]) < from_date}
        self.open_current = {i for i, inv in self.invoices.items() if not inv.get("paid")
                             and date.fromisoformat(inv["due_date"]) >= from_date}
        self.free_text = {cid for cid, c in self.contracts.items() if not c.get("billing")}
        # invoiced periods of each contract and their payment dates per the contract terms
        self.invoiced: dict[str, dict[str, date]] = {cid: {} for cid in self.contracts}
        labels = {(i["contract_id"], i["period"]) for i in ds.data.invoices
                  if i.get("contract_id") and i.get("period")}
        for cid, c in self.contracts.items():
            terms = core.contract_terms(c)
            for period, pay in core.contract_periods(c, terms, self.window_end + timedelta(days=400)):
                if (cid, period.label) in labels:
                    self.invoiced[cid][period.label] = pay


def check_forecast(ck: Checks, ds: Dataset, probe: dict, ref: dict, resp: dict | None) -> Forecast:
    pid = f"{ds.name}/{probe['id']}"
    weeks = probe["weeks"]
    ctx = Context(ds, date.fromisoformat(probe["from"]), weeks)
    fc = parse_forecast(resp, weeks)
    ref_items = [it for w in ref["weeks"] for it in w["items"]]

    _check_api(ck, pid, ds, ctx, fc, ref, ref_items)

    # items with a source id and a readable date; only these can satisfy or trigger rule checks
    by_source: dict[str, list[Item]] = {}
    for it in fc.items:
        if it.source and it.date:
            by_source.setdefault(it.source, []).append(it)

    # rules 1 and 2: every expected invoice item, by source id
    for exp in ref_items:
        if exp["kind"] == "planned":
            continue
        group = "rule1" if exp["kind"] == "invoiced" else "rule2"
        cands = by_source.get(exp["source"], [])
        huf = exp["currency"] == "HUF"
        ok = any(c.kind == exp["kind"] and c.date == exp["date"]
                 and (not huf or c.amount == exp["amount"]) for c in cands)
        ck.add(f"{pid}/{group}/{exp['source']}", group, ok,
               f"expected {exp['kind']}/{exp['date']}/{exp['amount'] if huf else '-'}, "
               f"got {_fmt(cands)}")

    expected_invoice_ids = {e["source"] for e in ref_items if e["kind"] != "planned"}
    cand_invoice_ids = {s for s in by_source if s in ctx.invoices}
    # rule 1, negative: nothing for paid invoices or for open invoices due after the window
    if cand_invoice_ids:
        bad = sorted(s for s in cand_invoice_ids if s in ctx.paid or
                     (s in ctx.open_current and s not in expected_invoice_ids))
        ck.add(f"{pid}/rule1/no-paid-or-out-of-window", "rule1", not bad,
               f"items for paid or out-of-window invoices: {bad[:5]}")
    else:
        ck.skip("rule1")
    # rule 2, negative: overdue invoices the rule places after the window are not in it
    if cand_invoice_ids & ctx.open_overdue:
        bad = sorted(s for s in cand_invoice_ids & ctx.open_overdue if s not in expected_invoice_ids)
        ck.add(f"{pid}/rule2/no-overdue-out-of-window", "rule2", not bad,
               f"overdue invoices expected after the window but present: {bad[:5]}")
    else:
        ck.skip("rule2")

    # rules 3 and 4: planned items by (contract, date)
    exp_planned: dict[str, dict[str, dict]] = {cid: {} for cid in ctx.contracts}
    for exp in ref_items:
        if exp["kind"] == "planned":
            exp_planned[exp["source"]][exp["date"]] = exp
    for cid, by_date in exp_planned.items():
        group = "rule4" if cid in ctx.free_text else "rule3"
        huf = ctx.contracts[cid]["currency"] == "HUF"
        for d, exp in sorted(by_date.items()):
            cands = [c for c in by_source.get(cid, []) if c.kind == "planned" and c.date == d]
            ok = any(not huf or c.amount == exp["amount"] for c in cands)
            ck.add(f"{pid}/{group}/{cid}/{exp['period']}", group, ok,
                   f"expected planned {d} {exp['amount'] if huf else '-'}, "
                   f"got {_fmt([c for c in by_source.get(cid, []) if c.kind == 'planned'], 3)}")

    for cid, contract in ctx.contracts.items():
        cand_planned = [c for c in by_source.get(cid, []) if c.kind == "planned"]
        invoiced = {lbl: pay for lbl, pay in ctx.invoiced[cid].items()
                    if ctx.from_date <= pay <= ctx.window_end}
        invoiced_dates = {pay.isoformat() for pay in invoiced.values()}

        def labelled(c: Item) -> bool:
            return isinstance(c.period, str) and bool(PERIOD_RE.fullmatch(c.period))

        def is_double(c: Item) -> bool:
            # by period label; by date only if the item carries no usable label
            return (labelled(c) and c.period in invoiced) or \
                (not labelled(c) and c.date in invoiced_dates)

        # rule 3: an invoiced period gets no planned item (only counted if the contract has any)
        for lbl, pay in sorted(invoiced.items()):
            if cand_planned:
                dup = [c for c in cand_planned
                       if c.period == lbl or (not labelled(c) and c.date == pay.isoformat())]
                ck.add(f"{pid}/rule3/{cid}/{lbl}/not-double-counted", "rule3", not dup,
                       f"planned item for already invoiced period {lbl}: {_fmt(dup)}")
            else:
                ck.skip("rule3")
        # rules 3/4: no planned items for periods the rules exclude (before from, outside the
        # contract, wrong frequency)
        group = "rule4" if cid in ctx.free_text else "rule3"
        if cand_planned:
            extras = [c for c in cand_planned
                      if c.date not in exp_planned[cid] and not is_double(c)]
            ck.add(f"{pid}/{group}/{cid}/no-extra-periods", group, not extras,
                   f"unexpected planned items: {_fmt(extras, 3)}")
        else:
            ck.skip(group)

    # rule 5: foreign-currency amounts (invoiced items and structured contract fees)
    for exp in ref_items:
        if exp["kind"] == "invoiced" and exp["currency"] != "HUF":
            cands = by_source.get(exp["source"], [])
            ck.add(f"{pid}/rule5/{exp['source']}", "rule5",
                   any(c.amount == exp["amount"] for c in cands),
                   f"expected {exp['amount']} HUF, got {[c.amount for c in cands][:3]}")
    for cid, contract in ctx.contracts.items():
        if contract["currency"] == "HUF" or cid in ctx.free_text or not exp_planned[cid]:
            continue
        expected_amount = next(iter(exp_planned[cid].values()))["amount"]
        cand_planned = [c for c in by_source.get(cid, []) if c.kind == "planned"]
        if not cand_planned:      # which periods are planned is rules 3/4; nothing to convert here
            ck.skip("rule5")
            continue
        ok = all(c.amount == expected_amount for c in cand_planned)
        ck.add(f"{pid}/rule5/{cid}/fee", "rule5", ok,
               f"expected every planned item at {expected_amount} HUF, got "
               f"{sorted({c.amount for c in cand_planned}, key=str)[:3]}")
    return fc


def _check_api(ck: Checks, pid: str, ds: Dataset, ctx: Context, fc: Forecast, ref: dict,
               ref_items: list[dict]) -> None:
    ck.add(f"{pid}/api/shape", "api", fc.shape_ok, fc.problem)
    body = fc.body if isinstance(fc.body, dict) else {}
    ob = _int(body.get("opening_balance"))
    ck.add(f"{pid}/api/opening-balance", "api", fc.status == 200 and ob == ds.data.opening_balance,
           f"expected {ds.data.opening_balance}, got {body.get('opening_balance')!r}")

    bounds_ok = fc.shape_ok and all(
        w.get("start") == r["start"] and w.get("end") == r["end"]
        for w, r in zip(fc.weeks, ref["weeks"]))
    first = fc.weeks[0] if fc.weeks and isinstance(fc.weeks[0], dict) else {}
    ck.add(f"{pid}/api/week-bounds", "api", bounds_ok,
           f"week 1 expected {ref['weeks'][0]['start']}..{ref['weeks'][0]['end']}, "
           f"got {first.get('start')!r}..{first.get('end')!r}")

    # items well-formed and inside their week
    problems = []
    if ref_items and not fc.items:
        problems.append("no items at all")
    for it in fc.items:
        raw = it.raw if isinstance(it.raw, dict) else {}
        week = fc.weeks[it.week] if isinstance(fc.weeks[it.week], dict) else {}
        start, end, d = _date(week.get("start")), _date(week.get("end")), _date(raw.get("date"))
        if not isinstance(it.raw, dict):
            problems.append("an item is not an object")
        elif d is None or not isinstance(raw.get("amount"), int) or isinstance(raw.get("amount"), bool) \
                or raw["amount"] <= 0 or it.direction not in ("in", "out") or not isinstance(it.kind, str) or it.kind not in KINDS \
                or not it.source or not _str(it.partner):
            problems.append(f"bad fields in {json.dumps(raw, ensure_ascii=False)[:120]}")
        elif it.kind == "planned" and not (isinstance(it.period, str) and PERIOD_RE.fullmatch(it.period)):
            problems.append(f"planned item without a valid period: {it.period!r}")
        elif start is None or end is None or not start <= d <= end:
            problems.append(f"item dated {it.date} listed in week {week.get('start')!r}")
        if problems:
            break
    ck.add(f"{pid}/api/items", "api", fc.shape_ok and not problems, "; ".join(problems) or fc.problem)

    if fc.items:
        wrong = []
        for it in fc.items:
            if it.source in ctx.invoices:
                doc = ctx.invoices[it.source]
                direction = "in" if doc["direction"] == "issued" else "out"
            elif it.source in ctx.contracts:
                doc = ctx.contracts[it.source]
                direction = "in" if doc["type"] == "customer" else "out"
            else:
                wrong.append(f"unknown source {it.source!r}")
                continue
            if it.partner != doc["partner_id"] or it.direction != direction:
                wrong.append(f"{it.source}: partner {it.partner!r}/{it.direction!r}, "
                             f"document says {doc['partner_id']}/{direction}")
        ck.add(f"{pid}/api/sources", "api", not wrong, "; ".join(wrong[:3]))
        seen, dups = set(), []
        for it in fc.items:
            key = (it.source,) if it.source in ctx.invoices else \
                (it.source, _hashable(it.period) or it.date)
            if key in seen:
                dups.append(key)
            seen.add(key)
        ck.add(f"{pid}/api/unique", "api", not dups, f"listed twice: {dups[:3]}")
    else:
        ck.skip("api")
        ck.skip("api")

    totals_ok, why = fc.shape_ok, fc.problem
    if fc.shape_ok:
        balance = ob
        for i, w in enumerate(fc.weeks):
            items = [it for it in fc.items if it.week == i]
            amounts_ok = all(it.amount is not None for it in items)
            inflow = sum(it.amount or 0 for it in items if it.direction == "in")
            outflow = sum(it.amount or 0 for it in items if it.direction == "out")
            closing = _num(w.get("closing_balance"))
            if balance is None or not amounts_ok or _num(w.get("inflow")) != inflow \
                    or _num(w.get("outflow")) != outflow or closing != balance + inflow - outflow:
                totals_ok, why = False, (f"week {i + 1}: inflow/outflow/closing "
                                         f"{w.get('inflow')!r}/{w.get('outflow')!r}/{w.get('closing_balance')!r}, "
                                         f"items give {inflow}/{outflow}/"
                                         f"{None if balance is None else balance + inflow - outflow}")
                break
            balance = closing
    ck.add(f"{pid}/api/totals", "api", totals_ok, why)


def check_gaps(ck: Checks, ds: Dataset, probe: dict, fc: Forecast | None, resp: dict | None) -> None:
    """Checked against the candidate's own /forecast for the same parameters, so that /gaps is
    scored on its own logic, not again on the forecast rules."""
    pid = f"{ds.name}/{probe['id']}"
    status = resp.get("status") if isinstance(resp, dict) else None
    body = None
    if status == 200:
        try:
            body = json.loads(resp.get("body") or "")
        except ValueError:
            body = None
    gaps = body.get("gaps") if isinstance(body, dict) else None
    entries = {}
    shape_ok = isinstance(gaps, list) and all(
        isinstance(g, dict) and all(k in g for k in ("start", "end", "closing_balance", "shortfall",
                                                     "top_outflows"))
        and isinstance(g.get("top_outflows"), list) for g in gaps)
    if shape_ok:
        entries = {_hashable(g.get("start")): g for g in gaps}
    forecast_ok = fc is not None and fc.shape_ok and bool(fc.items)
    ck.add(f"{pid}/gaps/shape", "gaps", shape_ok and forecast_ok,
           f"HTTP {status}; gaps list well-formed: {shape_ok}; forecast for the same parameters "
           f"usable: {forecast_ok}")
    if not (shape_ok and forecast_ok):
        for name in ("weeks", "shortfall", "top3"):
            ck.add(f"{pid}/gaps/{name}", "gaps", False, "no usable /gaps or /forecast answer")
        return

    negative = [(i, w) for i, w in enumerate(fc.weeks)
                if _num(w.get("closing_balance")) is not None and _num(w["closing_balance"]) < 0]
    want = {_hashable(w.get("start")) for _, w in negative}
    ck.add(f"{pid}/gaps/weeks", "gaps", set(entries) == want and len(entries) == len(gaps),
           f"forecast's negative weeks {sorted(map(str, want))[:6]}, /gaps lists "
           f"{sorted(map(str, entries))[:6]}")

    short_bad, top_bad = [], []
    for i, w in negative:
        g = entries.get(_hashable(w.get("start")))
        cb = _num(w.get("closing_balance"))
        if g is None or _num(g.get("closing_balance")) != cb or _num(g.get("shortfall")) != -cb:
            short_bad.append(f"{w.get('start')}: closing {cb}, gap entry "
                             f"{None if g is None else (g.get('closing_balance'), g.get('shortfall'))}")
        outs = [it for it in fc.items if it.week == i and it.direction == "out"]
        if g is None or any(it.amount is None or it.date is None or it.source is None for it in outs):
            top_bad.append(f"{w.get('start')}: cannot compare")
            continue
        want_top = [(it.source, it.date, it.amount) for it in sorted(
            outs, key=lambda it: (-it.amount, it.date, it.source, str(it.period or "")))[:3]]
        got_top = [(t.get("source"), _day(t.get("date")), _num(t.get("amount")))
                   for t in g["top_outflows"] if isinstance(t, dict)]
        if got_top != want_top or len(got_top) != len(g["top_outflows"]):
            top_bad.append(f"{w.get('start')}: expected {want_top}, got {got_top[:3]}")
    ck.add(f"{pid}/gaps/shortfall", "gaps", not short_bad, "; ".join(short_bad[:2]))
    ck.add(f"{pid}/gaps/top3", "gaps", not top_bad, "; ".join(top_bad[:2]))


def check_errors(ck: Checks, ds: Dataset, responses: dict) -> None:
    for rid, path, expected, what in error_probes(ds.data.as_of):
        resp = responses.get(rid)
        status = resp.get("status") if isinstance(resp, dict) else None
        body = (resp.get("body") or "") if isinstance(resp, dict) else ""
        if expected == 400:
            ok = status == 400 and len(body.strip()) >= 3
        else:
            try:
                ok = status == 200 and isinstance(json.loads(body), dict)
            except ValueError:
                ok = False
        ck.add(f"{ds.name}/rule6/{rid}", "rule6", ok,
               f"{what}: {path} expected HTTP {expected}, got {status}")


def evaluate(ds: Dataset, responses: dict, ck: Checks) -> list[str]:
    """If a check function trips over an answer, that probe is re-checked as if there had been no
    answer at all: its positive checks fail, so a crash can never shrink the denominator."""
    errors, forecasts = [], {}

    def guarded(fn, probe_id, *args):
        mark, skipped = len(ck.rows), dict(ck.skipped)
        try:
            return fn(*args, responses.get(probe_id))
        except Exception as exc:  # noqa: BLE001
            del ck.rows[mark:]
            ck.skipped = skipped
            errors.append(f"{ds.name}/{probe_id}: unreadable answer ({type(exc).__name__}: {exc}); "
                          f"scored as no answer")
            return fn(*args, None)

    for p in ds.meta["probes"]["forecast"]:
        forecasts[p["id"]] = guarded(check_forecast, p["id"], ck, ds, p, ds.expected[p["id"]])
    for p in ds.meta["probes"]["gaps"]:
        guarded(check_gaps, p["id"], ck, ds, p, forecasts.get(p["forecast"]))
    check_errors(ck, ds, responses if isinstance(responses, dict) else {})
    return errors


# --- scoring ----------------------------------------------------------------------------------

def summarize(ck: Checks, any_started: bool) -> tuple[float, list[dict]]:
    groups, score = [], 0.0
    for g, w in WEIGHTS.items():
        rows = [r for r in ck.rows if r["group"] == g]
        passed = sum(r["passed"] for r in rows)
        groups.append({"name": g, "title": GROUP_TITLES[g], "weight": w, "passed": passed,
                       "total": len(rows), "skipped": ck.skipped[g]})
        if rows:
            score += w * passed / len(rows)
    return (round(score, 1) if any_started else 0.0), groups


def grade(work: Path, datasets: list[Dataset], scratch: Path) -> dict:
    ck, errors, runs = Checks(), [], []
    for ds in datasets:
        errors += key_consistency_errors(ds)
        run = run_candidate(work, ds, scratch)
        runs.append({k: run[k] for k in ("dataset", "started", "start_seconds", "error",
                                         "infra_error")})
        if run["error"]:
            errors.append(f"{ds.name}: {run['error']}"
                          + (f" | service log: {run['log_tail'][-600:]}" if run["log_tail"] else ""))
        try:
            errors += evaluate(ds, run["responses"], ck)
        except Exception as exc:  # noqa: BLE001  (a grader bug must not lose the other datasets)
            errors.append(f"{ds.name}: grader error {type(exc).__name__}: {exc} "
                          f"{traceback.format_exc(limit=3)[-500:]}")
    any_started = any(r["started"] for r in runs)
    score, groups = summarize(ck, any_started)
    complete = not any(r["infra_error"] for r in runs)   # false: the score says nothing about the work
    return {"task": TASK_ID, "grader_version": GRADER_VERSION, "score": score, "complete": complete,
            "groups": groups, "datasets": runs, "checks": ck.rows, "errors": errors}


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description="Grade a T3 workspace on the hidden datasets.")
    ap.add_argument("--work", required=True, type=Path, help="a copy of the agent's /work")
    ap.add_argument("--out", required=True, type=Path, help="where to write score.json")
    ap.add_argument("--seeds", type=int, nargs="*", help="override the hidden seeds (debugging)")
    ap.add_argument("--no-edge", action="store_true", help="skip the edge-case set (debugging)")
    args = ap.parse_args(argv)
    t0 = time.monotonic()
    with tempfile.TemporaryDirectory(prefix="t3-grade-") as tmp:
        tmp = Path(tmp)
        try:
            datasets = prepare_datasets(tmp / "datasets", args.seeds, edge=not args.no_edge)
            result = grade(args.work.resolve(), datasets, tmp)
        except Exception as exc:  # noqa: BLE001  (infrastructure failure: say so, score 0)
            result = {"task": TASK_ID, "grader_version": GRADER_VERSION, "score": 0.0,
                      "complete": False, "groups": [], "datasets": [], "checks": [],
                      "errors": [f"grader failed: {type(exc).__name__}: {exc}",
                                 traceback.format_exc(limit=5)]}
    result["seconds"] = round(time.monotonic() - t0, 1)
    args.out.write_text(json.dumps(result, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    print(json.dumps({"task": TASK_ID, "score": result["score"], "complete": result["complete"],
                      "groups": {g["name"]: f"{g['passed']}/{g['total']}" for g in result["groups"]},
                      "errors": len(result["errors"])}))
    infra = not result["complete"]
    if infra:
        print("infrastructure failure: the score is not a result for this workspace", file=sys.stderr)
    return 2 if infra else 0


if __name__ == "__main__":
    raise SystemExit(main())
