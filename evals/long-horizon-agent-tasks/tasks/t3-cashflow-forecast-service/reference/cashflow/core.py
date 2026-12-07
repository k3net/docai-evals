"""Cash-flow forecast: the computation, independent of HTTP. Standard library only.

    data = load_data("/work/input/data")
    forecast(data, date(2026, 3, 16), 13)   # the /forecast response body
    gaps(data, date(2026, 3, 16), 13)       # the /gaps response body
    parse_params(query, data.as_of)         # validation of the query string, raises ParamError

The rules, in the order the brief states them:

1. open invoice due on or after `from`  -> expected on its due date            (kind "invoiced")
2. open invoice due before `from`       -> due date + partner delay, but never
                                           before `from`                       (kind "overdue")
3. recurring contract fee               -> one item per billing period on the
                                           payment date the terms give, unless
                                           an invoice for that period exists   (kind "planned")
4. terms only as Hungarian free text    -> parsed by `terms.parse_terms`, then as rule 3
5. foreign currency                     -> planning rate, each item rounded half up to whole HUF
6. invalid parameters                   -> ParamError, which the server turns into HTTP 400
"""
from __future__ import annotations

import json
import re
from dataclasses import dataclass
from datetime import date, timedelta
from decimal import ROUND_HALF_UP, Decimal
from pathlib import Path

from .terms import ADVANCE, MONTHLY, QUARTERLY, Terms, parse_terms

DEFAULT_DELAY_DAYS = 14
MIN_WEEKS, MAX_WEEKS = 1, 52
KINDS = ("invoiced", "planned", "overdue")


class ParamError(ValueError):
    """Invalid query parameters; the message is shown to the caller."""


class DataError(ValueError):
    """The input data is missing or inconsistent."""


@dataclass
class Data:
    as_of: date
    opening_balance: int
    rates: dict[str, Decimal]
    partners: dict[str, dict]
    contracts: list[dict]
    invoices: list[dict]
    payments: list[dict]


@dataclass(frozen=True)
class Period:
    label: str        # "2026-04" (monthly) or "2026-Q2" (quarterly)
    first_day: date
    last_day: date


# -- loading -----------------------------------------------------------------------------------

def load_data(data_dir: str | Path) -> Data:
    d = Path(data_dir)

    def read(name: str):
        path = d / name
        if not path.is_file():
            raise DataError(f"missing data file: {path}")
        # Decimal keeps foreign-currency amounts and rates exact (1234.5, not 1234.4999...)
        return json.loads(path.read_text(encoding="utf-8"), parse_float=Decimal)

    bank = read("bank.json")
    rates = read("exchange_rates.json")
    partners = {p["id"]: p for p in read("partners.json")}
    return Data(
        as_of=date.fromisoformat(bank["as_of"]),
        opening_balance=int(bank["balance"]),
        rates={cur: Decimal(str(r)) for cur, r in rates["planning_rates"].items()},
        partners=partners,
        contracts=read("contracts.json"),
        invoices=read("invoices.json"),
        payments=read("payments.json"),
    )


# -- rule 6: parameters ------------------------------------------------------------------------

_ISO_DATE = re.compile(r"[0-9]{4}-[0-9]{2}-[0-9]{2}")
_WEEKS = re.compile(r"[0-9]{1,3}")


def parse_params(query: dict[str, list[str]], as_of: date) -> tuple[date, int]:
    """`query` as returned by urllib.parse.parse_qs(..., keep_blank_values=True)."""

    def single(name: str) -> str:
        values = query.get(name) or []
        if not values or not values[0].strip():
            raise ParamError(f"missing required parameter '{name}'")
        if len(values) > 1:
            raise ParamError(f"parameter '{name}' given more than once")
        return values[0].strip()

    raw_from = single("from")
    if not _ISO_DATE.fullmatch(raw_from):
        raise ParamError(f"'from' must be a date in YYYY-MM-DD format, got {raw_from!r}")
    try:
        from_date = date.fromisoformat(raw_from)
    except ValueError:
        raise ParamError(f"'from' is not a valid calendar date: {raw_from!r}") from None
    if from_date < as_of:
        raise ParamError(f"'from' must not be earlier than the as-of date of the opening balance "
                         f"({as_of.isoformat()}), got {raw_from}")

    raw_weeks = single("weeks")
    if not _WEEKS.fullmatch(raw_weeks) or not MIN_WEEKS <= int(raw_weeks) <= MAX_WEEKS:
        raise ParamError(f"'weeks' must be a whole number from {MIN_WEEKS} to {MAX_WEEKS}, "
                         f"got {raw_weeks!r}")
    return from_date, int(raw_weeks)


# -- rule 2: payment delays --------------------------------------------------------------------

def partner_delays(payments: list[dict]) -> dict[str, int]:
    """Average days late per partner, rounded up. Early or on-time payments count as 0 days."""
    total: dict[str, list[int]] = {}
    for p in payments:
        paid, due = date.fromisoformat(p["paid_date"]), date.fromisoformat(p["due_date"])
        late = max(0, (paid - due).days)
        acc = total.setdefault(p["partner_id"], [0, 0])
        acc[0] += late
        acc[1] += 1
    return {pid: -(-s // n) for pid, (s, n) in total.items()}  # integer ceiling, no floats


def delay_for(partner_id: str, delays: dict[str, int]) -> int:
    return delays.get(partner_id, DEFAULT_DELAY_DAYS)


# -- rules 3 and 4: contract periods -----------------------------------------------------------

def contract_terms(contract: dict) -> Terms:
    billing = contract.get("billing")
    if billing:
        terms = Terms(billing["frequency"], billing["timing"], int(billing["due_day"]))
    else:
        terms = parse_terms(contract.get("payment_terms") or "")
    return terms


def _add_months(d: date, months: int) -> date:
    m = d.month - 1 + months
    return date(d.year + m // 12, m % 12 + 1, 1)


def _period_label(first_day: date, frequency: str) -> str:
    if frequency == QUARTERLY:
        return f"{first_day.year}-Q{(first_day.month - 1) // 3 + 1}"
    return f"{first_day.year}-{first_day.month:02d}"


def payment_date(period: Period, terms: Terms) -> date:
    """In advance: day `due_day` of the period's first month.
    In arrears: day `due_day` of the month after the period's last month."""
    if terms.timing == ADVANCE:
        month = period.first_day.replace(day=1)
    else:
        month = _add_months(period.last_day, 1)
    return month.replace(day=terms.due_day)


def contract_periods(contract: dict, terms: Terms, until: date):
    """Billing periods of the contract, with their payment dates, up to payment date `until`.
    Periods are calendar months or calendar quarters; a period is billed if it overlaps the
    contract (start and end dates fall on period boundaries in the data)."""
    start = date.fromisoformat(contract["start_date"])
    end = date.fromisoformat(contract["end_date"]) if contract.get("end_date") else None
    step = 3 if terms.frequency == QUARTERLY else 1
    first = start.replace(day=1)
    if terms.frequency == QUARTERLY:
        first = first.replace(month=(first.month - 1) // 3 * 3 + 1)
    while end is None or first <= end:
        last = _add_months(first, step) - timedelta(days=1)
        period = Period(_period_label(first, terms.frequency), first, last)
        pay = payment_date(period, terms)
        if pay > until:
            break
        yield period, pay
        first = _add_months(first, step)


# -- rule 5: currency --------------------------------------------------------------------------

def to_huf(amount, currency: str, rates: dict[str, Decimal]) -> int:
    if currency == "HUF":
        return int(Decimal(str(amount)).quantize(Decimal(1), rounding=ROUND_HALF_UP))
    if currency not in rates:
        raise DataError(f"no planning rate for currency {currency}")
    huf = Decimal(str(amount)) * rates[currency]
    return int(huf.quantize(Decimal(1), rounding=ROUND_HALF_UP))


# -- the forecast ------------------------------------------------------------------------------

def _item(when: date, amount, currency: str, direction: str, kind: str, source: str,
          partner: str, period: str | None, rates) -> dict:
    return {
        "date": when.isoformat(),
        "amount": to_huf(amount, currency, rates),
        "direction": direction,
        "kind": kind,
        "source": source,
        "partner": partner,
        "period": period,
        "currency": currency,
        "original_amount": float(amount) if currency != "HUF" else int(amount),
    }


def expected_items(data: Data, from_date: date, window_end: date) -> list[dict]:
    """Every item expected between `from_date` and `window_end`, both inclusive."""
    delays = partner_delays(data.payments)
    items: list[dict] = []

    # rules 1 and 2: open invoices
    for inv in data.invoices:
        if inv.get("paid"):
            continue
        due = date.fromisoformat(inv["due_date"])
        if due >= from_date:
            kind, when = "invoiced", due
        else:
            delay = delay_for(inv["partner_id"], delays)
            kind, when = "overdue", max(due + timedelta(days=delay), from_date)
        if not (from_date <= when <= window_end):
            continue
        direction = "in" if inv["direction"] == "issued" else "out"
        items.append(_item(when, inv["amount"], inv["currency"], direction, kind, inv["id"],
                           inv["partner_id"], inv.get("period"), data.rates))

    # rules 3 and 4: recurring fees, unless that period is already invoiced (paid or not)
    invoiced = {(inv["contract_id"], inv["period"]) for inv in data.invoices
                if inv.get("contract_id") and inv.get("period")}
    for contract in data.contracts:
        terms = contract_terms(contract)
        for period, pay in contract_periods(contract, terms, window_end):
            if pay < from_date:
                continue
            if (contract["id"], period.label) in invoiced:
                continue
            direction = "in" if contract["type"] == "customer" else "out"
            items.append(_item(pay, contract["fee"], contract["currency"], direction, "planned",
                               contract["id"], contract["partner_id"], period.label, data.rates))
    return items


def _sort_key(item: dict):
    return (item["date"], item["direction"] != "in", item["source"], item["period"] or "")


def week_start(d: date) -> date:
    return d - timedelta(days=d.weekday())


def forecast(data: Data, from_date: date, weeks: int) -> dict:
    first_monday = week_start(from_date)
    window_end = first_monday + timedelta(days=7 * weeks - 1)
    buckets: list[list[dict]] = [[] for _ in range(weeks)]
    for item in expected_items(data, from_date, window_end):
        buckets[(date.fromisoformat(item["date"]) - first_monday).days // 7].append(item)

    balance = data.opening_balance
    out_weeks = []
    for i, items in enumerate(buckets):
        items.sort(key=_sort_key)
        inflow = sum(it["amount"] for it in items if it["direction"] == "in")
        outflow = sum(it["amount"] for it in items if it["direction"] == "out")
        balance += inflow - outflow
        start = first_monday + timedelta(days=7 * i)
        out_weeks.append({
            "week": i + 1,
            "start": start.isoformat(),
            "end": (start + timedelta(days=6)).isoformat(),
            "inflow": inflow,
            "outflow": outflow,
            "closing_balance": balance,
            "items": items,
        })
    return {
        "as_of": data.as_of.isoformat(),
        "from": from_date.isoformat(),
        "currency": "HUF",
        "opening_balance": data.opening_balance,
        "weeks": out_weeks,
    }


def top_outflows(items: list[dict], n: int = 3) -> list[dict]:
    """Largest outflows first; ties: earlier date, then source id, then period."""
    outs = [it for it in items if it["direction"] == "out"]
    return sorted(outs, key=lambda it: (-it["amount"], it["date"], it["source"],
                                        it.get("period") or ""))[:n]


def gaps_from_forecast(fc: dict) -> dict:
    result = []
    for week in fc["weeks"]:
        if week["closing_balance"] < 0:
            result.append({
                "week": week["week"],
                "start": week["start"],
                "end": week["end"],
                "closing_balance": week["closing_balance"],
                "shortfall": -week["closing_balance"],
                "top_outflows": top_outflows(week["items"]),
            })
    return {"as_of": fc["as_of"], "from": fc["from"], "currency": "HUF", "gaps": result}


def gaps(data: Data, from_date: date, weeks: int) -> dict:
    return gaps_from_forecast(forecast(data, from_date, weeks))
