#!/usr/bin/env python3
"""Input generator for T1 (vat-summary-cli).

    python3 generator.py --seed N --out DIR [--profile visible|hidden-...]
    python3 generator.py --list-profiles

Writes
    DIR/input/invoices/*.xml     what is mounted read-only at /work/input
    DIR/key/expected.json        expected `vatsum` output in both modes, computed from the generator's own
                                 model of the invoices (not by parsing the XML), plus the malformed file names
    DIR/key/expected_summary.csv, DIR/key/expected_by_month.csv   the same as CSV, for a plain `diff`
    DIR/key/manifest.json        one entry per file: what it is, what it refers to, at which exchange rate
                                 and in which month its lines count; for the human answer-key check

The same seed and profile give byte-identical output. Standard library only.

The `visible` profile is the sample the agent sees. Each `hidden-*` profile is one small directory aimed at one
test group of grading.md; the grader generates all of them for every hidden seed. A set is re-drawn (with the
next attempt number) until its constraints hold, e.g. "per-line rounding changes every row" for the currency set
or "per-line rounding changes nothing" for the sets that grade other rules.

Everything is synthetic. Company names are invented. Hungarian tax numbers are randomly generated with a valid
checksum; any match with a real taxpayer is coincidental. EU VAT numbers and foreign tax ids are random strings
and are not checksum-valid.
"""
from __future__ import annotations

import argparse
import calendar
import datetime as dt
import json
import random
import shutil
import sys
from dataclasses import dataclass, field
from decimal import ROUND_HALF_UP, Decimal
from pathlib import Path
from typing import Callable
from xml.sax.saxutils import escape, quoteattr

NS_DATA = "http://schemas.nav.gov.hu/OSA/3.0/data"
NS_BASE = "http://schemas.nav.gov.hu/OSA/3.0/base"
NS_COMMON = "http://schemas.nav.gov.hu/NTCA/1.0/common"
NS_XSI = "http://www.w3.org/2001/XMLSchema-instance"

ZERO = Decimal(0)
CENT = Decimal("0.01")
MAX_ATTEMPTS = 5000

# VAT categories -------------------------------------------------------------------------------------------------
RATES = {"27%": Decimal("0.27"), "18%": Decimal("0.18"), "5%": Decimal("0.05"), "0%": Decimal("0")}
RATE_TEXT = {"27%": "0.27", "18%": "0.18", "5%": "0.05", "0%": "0"}
# NAV 3.0 case codes. AAM (subjective exemption of the *seller*) is left out on purpose: the seller in this
# data set charges 27 % VAT, so an AAM line would be incoherent.
EXEMPTION_CASES = {
    "TAM": "tárgyi adómentes",
    "KBAET": "Közösségen belüli adómentes termékértékesítés",
    "KBAUK": "Új közlekedési eszköz Közösségen belüli adómentes értékesítése",
    "EAM": "Adómentes termékexport harmadik országba",
    "NAM": "Egyéb nemzetközi ügylethez kapcsolódó adómentesség",
}
OUT_OF_SCOPE_CASES = {
    "ATK": "Áfa tárgyi hatályán kívüli ügylet",
    "EUFAD37": "Másik tagállamban teljesített, fordítottan adózó szolgáltatás",
    "EUFADE": "Másik tagállamban teljesített, fordítottan adózó egyéb ügylet",
    "EUE": "Másik tagállamban teljesített, nem fordítottan adózó ügylet",
    "HO": "Harmadik országban teljesített ügylet",
}
VISIBLE_CODES = ("TAM", "KBAET", "EAM", "EUFAD37", "ATK")
HIDDEN_ONLY_CODES = ("KBAUK", "NAM", "EUFADE", "EUE", "HO")
CODE_BUYER = {"TAM": "HU", "ATK": "HU", "KBAET": "EU", "KBAUK": "EU", "EUFAD37": "EU", "EUFADE": "EU",
              "EUE": "EU", "EAM": "X", "NAM": "X", "HO": "X"}


def percent(category: str) -> Decimal:
    return RATES.get(category, ZERO)


def category_sort_key(category: str):
    if category in RATES:
        return (0, -RATES[category], category)
    return (1, 0, category)


# Descriptions are deliberately generic: the data makes no claim about which goods or services take which rate.
GENERAL_ITEMS = [("Informatikai támogatás", "HOUR", "SERVICE"), ("Irodaszer csomag", "PIECE", "PRODUCT"),
                 ("Szállítási díj", "PIECE", "SERVICE"), ("Karbantartási díj", "MONTH", "SERVICE"),
                 ("Ipari tisztítószer", "LITER", "PRODUCT"), ("Raklap", "PIECE", "PRODUCT"),
                 ("Tanácsadás", "HOUR", "SERVICE"), ("Szerelési anyag", "KILOGRAM", "PRODUCT")]
CODE_ITEMS = {"TAM": ("Tárgyi adómentes szolgáltatás", "MONTH", "SERVICE"),
              "KBAET": ("Termékértékesítés EU-tagállamba", "PIECE", "PRODUCT"),
              "KBAUK": ("Új közlekedési eszköz", "PIECE", "PRODUCT"),
              "EAM": ("Termékexport", "PIECE", "PRODUCT"),
              "NAM": ("Nemzetközi ügylethez kapcsolódó szolgáltatás", "PIECE", "SERVICE"),
              "ATK": ("Áfa hatályán kívüli tétel", "PIECE", "OTHER"),
              "EUFAD37": ("Szolgáltatás EU-adóalanynak", "HOUR", "SERVICE"),
              "EUFADE": ("Ügylet EU-adóalannyal", "PIECE", "SERVICE"),
              "EUE": ("Másik tagállamban teljesített értékesítés", "PIECE", "PRODUCT"),
              "HO": ("Harmadik országban teljesített szolgáltatás", "HOUR", "SERVICE")}

# Fictional parties --------------------------------------------------------------------------------------------
HU_NAME_A = ["Ködfolt", "Nádliget", "Zöldbarka", "Fénymáz", "Szélkosár", "Tölgykapu", "Holdkéreg",
             "Ezüstcsermely", "Vasfecske", "Mézpatak", "Ködhíd", "Borókavölgy", "Kéklőrinc", "Rézgyöngy",
             "Csillagpor", "Árnyékliget"]
HU_NAME_B = ["Kereskedelmi", "Szolgáltató", "Ipari", "Logisztikai", "Informatikai", "Építőipari", "Fejlesztő",
             "Ellátó"]
HU_FORMS = ["Kft.", "Kft.", "Kft.", "Zrt.", "Bt."]
HU_CITIES = [("1117", "Budapest"), ("1095", "Budapest"), ("9021", "Győr"), ("7621", "Pécs"), ("6720", "Szeged"),
             ("4024", "Debrecen"), ("8000", "Székesfehérvár"), ("3530", "Miskolc"), ("6000", "Kecskemét"),
             ("9700", "Szombathely")]
STREETS = ["Fenyőrigó utca", "Kőris köz", "Malomárok utca", "Szirom utca", "Gesztenyés sor", "Kökény utca",
           "Pipacs tér", "Tinóru utca", "Hársalja köz", "Vadkörte utca"]
EU_BUYERS = [("Kiefernsteg Handels GmbH", "DE", "80331", "München"),
             ("Dravenlaan Trading B.V.", "NL", "3011", "Rotterdam"),
             ("Mlynkovo Obchod s.r.o.", "SK", "81101", "Bratislava"),
             ("Ostrovia Dystrybucja Sp. z o.o.", "PL", "30-001", "Kraków"),
             ("Lindgrabe Logistik GmbH", "AT", "1010", "Wien"),
             ("Brezovar Trgovina d.o.o.", "SI", "1000", "Ljubljana")]
X_BUYERS = [("Sunfield Corbel Trading Inc.", "US", "10001", "New York"),
            ("Novi Kamenac d.o.o.", "RS", "11000", "Beograd"),
            ("Lakeholm Granite Ltd.", "GB", "EC1A 1BB", "London"),
            ("Bergwiesel Handels AG", "CH", "8001", "Zürich")]
VALID_COUNTY_CODES = [f"{c:02d}" for c in range(2, 21)] + ["22", "41", "42", "43", "44", "51"]
CHECK_WEIGHTS = (9, 7, 3, 1, 9, 7, 3)


def check_digit(first7: str) -> int:
    return (10 - sum(int(d) * w for d, w in zip(first7, CHECK_WEIGHTS)) % 10) % 10


@dataclass
class Party:
    name: str
    kind: str                     # HU | EU | X (third country)
    country: str
    postal: str
    city: str
    street: str
    taxpayer_id: str | None = None
    vat_code: str | None = None
    county_code: str | None = None
    community_vat: str | None = None
    third_state_id: str | None = None


def hu_tax_number(rng: random.Random, vat_code: str | None = None) -> tuple[str, str, str]:
    first7 = str(rng.randint(1, 3)) + "".join(str(rng.randint(0, 9)) for _ in range(6))
    return first7 + str(check_digit(first7)), vat_code or rng.choice("2223"), rng.choice(VALID_COUNTY_CODES)


def eu_vat_number(rng: random.Random, country: str) -> str:
    digits = lambda n: "".join(str(rng.randint(0, 9)) for _ in range(n))  # noqa: E731
    return {"DE": "DE" + digits(9), "NL": "NL" + digits(9) + "B" + digits(2), "SK": "SK" + digits(10),
            "PL": "PL" + digits(10), "AT": "ATU" + digits(8), "SI": "SI" + digits(8)}[country]


@dataclass
class World:
    seller: Party
    prefix: str
    buyers: dict[str, list[Party]]


def make_world(seed: int) -> World:
    rng = random.Random(f"t1-vat-summary-cli/world/{seed}")
    picked = rng.sample(sorted({f"{a} {b}" for a in HU_NAME_A for b in HU_NAME_B}), 7)
    picked = [f"{name} {rng.choice(HU_FORMS)}" for name in picked]

    def hu_party(name: str, vat_code: str | None = None) -> Party:
        postal, city = rng.choice(HU_CITIES)
        tid, vc, county = hu_tax_number(rng, vat_code)
        return Party(name, "HU", "HU", postal, city, f"{rng.choice(STREETS)} {rng.randint(1, 120)}.",
                     taxpayer_id=tid, vat_code=vc, county_code=county)

    seller = hu_party(picked[0], "2")
    prefix = "".join(w[0] for w in seller.name.split()[:2]).upper()
    prefix = prefix.translate(str.maketrans("ÁÉÍÓÖŐÚÜŰ", "AEIOOOUUU"))
    hu = [hu_party(n) for n in picked[1:]]
    eu = [Party(n, "EU", c, p, city, f"{rng.choice(['Hauptstraße', 'Havenweg', 'Hlavná', 'Rynek', 'Ringstraße', 'Celovška'])} {rng.randint(1, 90)}",
                community_vat=eu_vat_number(rng, c)) for n, c, p, city in EU_BUYERS]
    x = [Party(n, "X", c, p, city, f"{rng.randint(1, 900)} {rng.choice(['Harbor Road', 'Main Street', 'Bulevar', 'Seestrasse'])}",
               third_state_id=f"{c}{rng.randint(10**8, 10**9 - 1)}") for n, c, p, city in X_BUYERS]
    return World(seller, prefix, {"HU": hu, "EU": eu, "X": x})


# Invoice model ------------------------------------------------------------------------------------------------
@dataclass
class Line:
    number: int
    category: str
    description: str
    unit: str
    nature: str
    quantity: Decimal
    unit_price: Decimal
    net: Decimal
    vat: Decimal
    ref: int | None = None          # lineModificationReference/lineNumberReference
    operation: str | None = None    # CREATE | MODIFY


@dataclass
class Invoice:
    seq: int
    issue: dt.date
    supply: dt.date
    currency: str
    rate: Decimal
    buyer: Party
    lines: list[Line]
    kind: str = "base"              # base | modification | cancellation
    present: bool = True            # file is in the directory
    original: "Invoice | None" = None
    without_master: bool = False
    index: int | None = None
    malformed: str | None = None
    number: str = ""

    @property
    def filename(self) -> str:
        return f"{self.number}.xml"


@dataclass
class LineState:
    category: str
    description: str
    unit: str
    nature: str
    quantity: Decimal
    unit_price: Decimal
    net: Decimal
    vat: Decimal


@dataclass
class Chain:
    """A base invoice and the current state of its lines, so that modifications can carry differences."""
    base: Invoice
    state: dict[int, LineState]
    next_ref: int
    count: int = 0
    last_issue: dt.date | None = None

    def __post_init__(self):
        self.last_issue = self.base.issue


@dataclass(frozen=True)
class Effect:
    """One invoice line as the rules count it."""
    invoice: str
    category: str
    net: Decimal
    vat: Decimal
    eff_rate: Decimal      # the rule: original's exchange rate (own if the original is absent)
    own_rate: Decimal      # misreading: the modification's own rate
    eff_month: str         # the rule: original's supply month (own if the original is absent)
    own_month: str         # misreading: the modification's own supply month
    issue_month: str       # misreading: issue date instead of supply date (of the same anchor invoice)


def q_amount(value: Decimal, currency: str) -> Decimal:
    return value.quantize(Decimal(1) if currency == "HUF" else CENT, rounding=ROUND_HALF_UP)


def to_forint(value: Decimal) -> int:
    return int(value.quantize(Decimal(1), rounding=ROUND_HALF_UP))


def month_of(day: dt.date) -> str:
    return f"{day.year:04d}-{day.month:02d}"


class SetBuilder:
    def __init__(self, rng: random.Random, world: World, months: list[tuple[int, int]]):
        self.rng = rng
        self.world = world
        self.months = months
        self.items: list[Invoice] = []      # files in the directory, creation order
        self.phantoms: list[Invoice] = []   # originals that are referenced but not in the directory
        self.notes: list[str] = []
        self._seq = 0
        self._fx: dict[tuple[str, dt.date], Decimal] = {}

    # -- dates and rates ------------------------------------------------------------------------------------
    def last_day(self, idx: int) -> int:
        y, m = self.months[idx]
        return calendar.monthrange(y, m)[1]

    def day(self, idx: int, lo: int = 1, hi: int | None = None) -> dt.date:
        y, m = self.months[idx]
        hi = min(hi or 31, self.last_day(idx))
        return dt.date(y, m, self.rng.randint(min(lo, hi), hi))

    def issue_for(self, supply: dt.date, mode: str) -> dt.date:
        last = dt.date(supply.year, supply.month, calendar.monthrange(supply.year, supply.month)[1])
        if mode == "same":
            return min(supply + dt.timedelta(days=self.rng.randint(0, 6)), last)
        if mode == "cross":
            return last + dt.timedelta(days=self.rng.randint(1, 8))
        return supply + dt.timedelta(days=self.rng.randint(0, 8))

    def fx_rate(self, currency: str, day: dt.date) -> Decimal:
        if currency == "HUF":
            return Decimal(1)
        key = (currency, day)
        if key not in self._fx:
            lo, hi = {"EUR": (38200, 40800), "USD": (33800, 37600)}[currency]
            self._fx[key] = Decimal(self.rng.randint(lo, hi)) / 100
        return self._fx[key]

    # -- lines ----------------------------------------------------------------------------------------------
    def describe(self, category: str) -> tuple[str, str, str]:
        if category == "27%":
            return self.rng.choice(GENERAL_ITEMS)
        if category in RATES:
            return (f"Termék, cikkszám {self.rng.randint(1000, 9999)}", self.rng.choice(["PIECE", "KILOGRAM"]),
                    "PRODUCT")
        return CODE_ITEMS[category]

    def new_state(self, category: str, currency: str, min_qty: int = 1) -> LineState:
        description, unit, nature = self.describe(category)
        rng = self.rng
        if currency == "HUF":
            qty = Decimal(rng.randint(max(min_qty, 1), 12))
            price = Decimal(rng.choice([rng.randint(4, 199) * 50, rng.randint(10, 990) * 100,
                                        rng.randint(1, 40) * 2500]))
        else:
            if unit == "HOUR":
                qty = Decimal(rng.randint(max(2, 2 * min_qty), 40)) / 2
            else:
                qty = Decimal(rng.randint(max(min_qty, 1), 16))
            price = Decimal(rng.randint(450, 180000)) / 100
        net = q_amount(qty * price, currency)
        vat = q_amount(net * percent(category), currency)
        return LineState(category, description, unit, nature, qty, price, net, vat)

    # -- invoices -------------------------------------------------------------------------------------------
    def _next_seq(self) -> int:
        self._seq += 1
        return self._seq

    def buyer(self, kind: str) -> Party:
        return self.rng.choice(self.world.buyers[kind])

    def base(self, categories, *, kind: str = "HU", currency: str = "HUF", month: int | None = None,
             supply: dt.date | None = None, issue: str = "any", present: bool = True, min_qty: int = 1,
             malformed: str | None = None) -> Chain:
        if supply is None:
            idx = self.rng.randrange(len(self.months)) if month is None else month
            # an invoice issued in the following month is one supplied in the last days of the month
            supply = self.day(idx, lo=self.last_day(idx) - 4) if issue == "cross" else self.day(idx)
        issue_day = self.issue_for(supply, issue)
        state = {}
        lines = []
        for i, category in enumerate(categories, start=1):
            st = self.new_state(category, currency, min_qty)
            state[i] = st
            lines.append(Line(i, category, st.description, st.unit, st.nature, st.quantity, st.unit_price,
                              st.net, st.vat))
        inv = Invoice(self._next_seq(), issue_day, supply, currency, self.fx_rate(currency, supply),
                      self.buyer(kind), lines, present=present, malformed=malformed)
        (self.items if present else self.phantoms).append(inv)
        return Chain(inv, state, len(lines) + 1)

    def phantom(self, categories, *, kind: str = "HU", currency: str = "HUF") -> Chain:
        """An original issued last year and therefore not in the directory."""
        y, _ = self.months[0]
        supply = dt.date(y - 1, 12, self.rng.randint(1, 20))
        return self.base(categories, kind=kind, currency=currency, supply=supply, present=False, min_qty=3)

    def _mod_dates(self, chain: Chain, month: int | None, supply: dt.date | None) -> tuple[dt.date, dt.date]:
        if supply is None:
            after = chain.base.supply
            idx = month if month is not None else len(self.months) - 1
            lo = after.day + 1 if (after.year, after.month) == self.months[idx] else 1
            supply = self.day(idx, lo=lo)
        # a modification is issued after its original (and after any earlier modification of it)
        issue = max(self.issue_for(supply, "same"), chain.last_issue + dt.timedelta(days=1))
        chain.last_issue = issue
        return supply, issue

    def modify(self, chain: Chain, ops, *, month: int | None = None, supply: dt.date | None = None,
               without_master: bool = False, cancel: bool = False) -> Invoice:
        """Issue a modification (or, with cancel=True, a cancellation) of `chain.base`.

        Lines carry the difference to the current state, as in NAV. ops:
          ("qty", ref, dq)        change the quantity of line `ref` by dq at the same unit price
          ("price", ref, dp)      change the unit price of line `ref` by dp for its current quantity
          ("create", category)    add a new line (lineOperation CREATE, numbering continues the original)
          ("move", ref, category) reverse line `ref` in its category and create it again in `category`
        """
        base = chain.base
        cur = base.currency
        supply_day, issue_day = self._mod_dates(chain, month, supply)
        out: list[Line] = []

        def emit(ref, operation, category, st, qty, price, net, vat):
            out.append(Line(len(out) + 1, category, st.description, st.unit, st.nature, qty, price, net, vat,
                            ref, operation))

        if cancel:
            ops = [("cancel", ref) for ref in sorted(chain.state)]
        for op in ops:
            if op[0] == "cancel":
                st = chain.state[op[1]]
                if st.net == 0 and st.vat == 0:
                    continue
                emit(op[1], "MODIFY", st.category, st, -st.quantity, st.unit_price, -st.net, -st.vat)
                chain.state[op[1]] = LineState(st.category, st.description, st.unit, st.nature, ZERO,
                                               st.unit_price, ZERO, ZERO)
            elif op[0] == "qty":
                _, ref, dq = op
                dq = Decimal(dq)
                st = chain.state[ref]
                qty = st.quantity + dq
                net = q_amount(qty * st.unit_price, cur)
                vat = q_amount(net * percent(st.category), cur)
                emit(ref, "MODIFY", st.category, st, dq, st.unit_price, net - st.net, vat - st.vat)
                chain.state[ref] = LineState(st.category, st.description, st.unit, st.nature, qty, st.unit_price,
                                             net, vat)
            elif op[0] == "price":
                _, ref, dp = op
                st = chain.state[ref]
                price = st.unit_price + dp
                net = q_amount(st.quantity * price, cur)
                vat = q_amount(net * percent(st.category), cur)
                emit(ref, "MODIFY", st.category, st, st.quantity, dp, net - st.net, vat - st.vat)
                chain.state[ref] = LineState(st.category, st.description, st.unit, st.nature, st.quantity, price,
                                             net, vat)
            elif op[0] == "create":
                st = self.new_state(op[1], cur, min_qty=2)
                ref = chain.next_ref
                chain.next_ref += 1
                emit(ref, "CREATE", st.category, st, st.quantity, st.unit_price, st.net, st.vat)
                chain.state[ref] = st
            elif op[0] == "move":
                _, ref, new_category = op
                st = chain.state[ref]
                emit(ref, "MODIFY", st.category, st, -st.quantity, st.unit_price, -st.net, -st.vat)
                chain.state[ref] = LineState(st.category, st.description, st.unit, st.nature, ZERO,
                                             st.unit_price, ZERO, ZERO)
                new_ref = chain.next_ref
                chain.next_ref += 1
                vat = q_amount(st.net * percent(new_category), cur)
                moved = LineState(new_category, st.description, st.unit, st.nature, st.quantity, st.unit_price,
                                  st.net, vat)
                emit(new_ref, "CREATE", new_category, moved, st.quantity, st.unit_price, st.net, vat)
                chain.state[new_ref] = moved
            else:
                raise ValueError(op)
        if not out:
            raise ValueError("modification without lines")
        chain.count += 1
        inv = Invoice(self._next_seq(), issue_day, supply_day, cur, self.fx_rate(cur, supply_day), base.buyer, out,
                      kind="cancellation" if cancel else "modification", original=base,
                      without_master=without_master, index=chain.count)
        self.items.append(inv)
        return inv

    def cancel(self, chain: Chain, **kw) -> Invoice:
        return self.modify(chain, [], cancel=True, **kw)

    def price_delta(self, chain: Chain, ref: int, sign: int = -1) -> Decimal:
        """A plausible unit-price change: 3-15 % of the current price, rounded to the currency's unit."""
        st = chain.state[ref]
        step = Decimal(10) if chain.base.currency == "HUF" else CENT
        delta = (st.unit_price * Decimal(self.rng.randint(3, 15)) / 100 / step).quantize(Decimal(1)) * step
        return sign * max(delta, step)

    def background(self, n: int, categories=("27%",)) -> None:
        for _ in range(n):
            k = self.rng.randint(1, 2)
            self.base([self.rng.choice(categories) for _ in range(k)])

    # -- finishing ------------------------------------------------------------------------------------------
    def finalize(self) -> None:
        """Number the invoices in issue-date order, as an invoicing program would."""
        start = self.rng.randint(120, 880)
        ordered = sorted(self.items, key=lambda inv: (inv.issue, inv.seq))
        for i, inv in enumerate(ordered):
            inv.number = f"{self.world.prefix}-{inv.issue.year}-{start + i:05d}"
        used = set()
        for inv in self.phantoms:
            while True:
                n = self.rng.randint(1000, 9999)
                if n not in used:
                    used.add(n)
                    break
            inv.number = f"{self.world.prefix}-{inv.issue.year}-{n:05d}"
        self.items.sort(key=lambda inv: inv.number)

    def effects(self) -> list[Effect]:
        result = []
        for inv in self.items:
            if inv.malformed:
                continue
            anchor = inv.original if (inv.original is not None and inv.original.present) else inv
            for line in inv.lines:
                result.append(Effect(inv.number, line.category, line.net, line.vat, anchor.rate, inv.rate,
                                     month_of(anchor.supply), month_of(inv.supply), month_of(anchor.issue)))
        return result


# Expected output ----------------------------------------------------------------------------------------------
def compute(effects: list[Effect], by_month: bool, rate: str = "eff", month: str = "eff",
            rounding: str = "end"):
    """Expected `vatsum` output under the rules (defaults) or under a misreading of one rule.

    Returns (table, exact): table is {category: (net, vat, gross)} with a "TOTAL" entry, or
    {month: {category: ...}} with --by-month; all-zero rows and months are dropped. exact lists the unrounded
    sums that get rounded (for the tie check)."""
    acc: dict = {}
    per_invoice: dict = {}
    for e in effects:
        r = e.eff_rate if rate == "eff" else e.own_rate
        m = {"eff": e.eff_month, "own": e.own_month, "issue": e.issue_month}[month] if by_month else None
        key = (m, e.category)
        net, vat = e.net * r, e.vat * r
        if rounding == "line":
            net, vat = Decimal(to_forint(net)), Decimal(to_forint(vat))
        slot = (per_invoice.setdefault((e.invoice, key), [ZERO, ZERO]) if rounding == "invoice"
                else acc.setdefault(key, [ZERO, ZERO]))
        slot[0] += net
        slot[1] += vat
    for (_, key), (n, v) in per_invoice.items():
        slot = acc.setdefault(key, [ZERO, ZERO])
        slot[0] += to_forint(n)
        slot[1] += to_forint(v)
    exact = [x for pair in acc.values() for x in pair]
    grouped: dict = {}
    for (m, category), (n, v) in acc.items():
        n, v = to_forint(n), to_forint(v)
        if n or v:
            grouped.setdefault(m, {})[category] = (n, v, n + v)
    table: dict = {}
    for m in sorted(grouped, key=lambda x: x or ""):
        rows = dict(sorted(grouped[m].items(), key=lambda kv: category_sort_key(kv[0])))
        tn = sum(r[0] for r in rows.values())
        tv = sum(r[1] for r in rows.values())
        rows["TOTAL"] = (tn, tv, tn + tv)
        table[m] = rows
    if not by_month:
        return table.get(None, {"TOTAL": (0, 0, 0)}), exact
    return table, exact


def tie_free(effects: list[Effect]) -> bool:
    """Every rounded figure is at least 0.01 HUF away from a .5 tie, so the tie rule and float error never
    matter."""
    for by_month in (False, True):
        _, exact = compute(effects, by_month)
        for value in exact:
            frac = abs(value) % 1
            if abs(frac - Decimal("0.5")) < CENT:
                return False
    return True


def rows_differing(a: dict, b: dict) -> int:
    return sum(1 for k in set(a) | set(b) if a.get(k, (0, 0, 0)) != b.get(k, (0, 0, 0)))


def months_all_differ(a: dict, b: dict) -> bool:
    return all(a.get(m) != b.get(m) for m in a)


# Profiles -----------------------------------------------------------------------------------------------------
@dataclass
class Profile:
    name: str
    group: str            # test group in grading.md
    mode: str             # summary | by-month: the mode the grader runs this set in
    about: str
    build: Callable[[SetBuilder], None]
    constraints: Callable[[list[Effect]], list[str]] = field(default=lambda effects: [])


def _rate_cats(rng, k, cats=("27%", "18%", "5%")):
    return [rng.choice(cats) for _ in range(k)]


def build_visible(b: SetBuilder) -> None:
    rng = b.rng
    # plain domestic invoices, all four rates, some issued in the month after supply
    for i in range(12):
        cats = _rate_cats(rng, rng.randint(1, 4), ("27%", "27%", "18%", "5%", "0%"))
        if i < 4:
            cats[0] = ["27%", "18%", "5%", "0%"][i]
        b.base(cats, month=i % 3, issue="cross" if i in (1, 5, 9) else "any")
    # exemption and out-of-scope cases (only the visible codes)
    b.base(["27%", "TAM"], month=0)
    b.base(["ATK", "27%"], month=1)
    b.base(["KBAET", "KBAET", "EUFAD37"], kind="EU", currency="EUR", month=1)
    b.base(["EAM", "EAM"], kind="X", currency="USD", month=2)
    b.base(["TAM"], month=2)
    # foreign currency with cents
    for i in range(5):
        b.base(_rate_cats(rng, rng.randint(3, 5)), currency="EUR" if i % 2 == 0 else "USD", month=i % 3)
    # modification chains in HUF
    a = b.base(["27%", "27%", "5%"], month=0, min_qty=3)
    b.modify(a, [("qty", 1, -2)], month=0)
    b.modify(a, [("price", 2, b.price_delta(a, 2, +1)), ("create", "18%")], month=1)
    b.modify(a, [("qty", 4, -1)], month=2)                       # changes the line the 2nd one created
    m = b.base(["27%", "18%"], month=1, min_qty=3)
    b.modify(m, [("move", 1, "5%")], month=2)
    c = b.base(["27%", "5%"], month=0, min_qty=3)
    b.cancel(c, month=1)
    # chains in foreign currency
    d = b.base(["27%", "27%"], currency="EUR", month=0, min_qty=3)
    b.modify(d, [("qty", 1, -1)], month=1)
    e = b.base(["27%", "5%"], currency="USD", month=1, min_qty=3)
    b.modify(e, [("price", 1, b.price_delta(e, 1))], month=1)
    b.cancel(e, month=2)
    # originals that are not in the directory
    p = b.phantom(["27%", "27%"], currency="EUR")
    b.modify(p, [("qty", 2, -1)], month=1, without_master=True)
    q = b.phantom(["18%"])
    b.modify(q, [("create", "27%")], month=2)
    # one file that cannot be read
    b.base(["27%", "18%"], month=2, malformed="truncated")


def visible_constraints(effects):
    failures = []
    s, _ = compute(effects, False)
    if rows_differing(s, compute(effects, False, rounding="line")[0]) == 0:
        failures.append("per-line rounding changes nothing")
    if rows_differing(s, compute(effects, False, rate="own")[0]) == 0:
        failures.append("own exchange rate changes nothing")
    bm, _ = compute(effects, True)
    if bm == compute(effects, True, month="own")[0]:
        failures.append("own month changes nothing")
    if bm == compute(effects, True, month="issue")[0]:
        failures.append("issue month changes nothing")
    return failures


def build_plain(b: SetBuilder) -> None:
    for i in range(b.rng.randint(8, 10)):
        cats = _rate_cats(b.rng, b.rng.randint(1, 4), ("27%", "27%", "18%", "5%", "0%"))
        if i < 4:
            cats[0] = ["27%", "18%", "5%", "0%"][i]
        b.base(cats)


def build_exempt(b: SetBuilder) -> None:
    rng = b.rng
    while True:
        seen = rng.sample(VISIBLE_CODES, 2)
        unseen = rng.sample(HIDDEN_ONLY_CODES, 2)
        codes = seen + unseen
        if any(c in EXEMPTION_CASES for c in codes) and any(c in OUT_OF_SCOPE_CASES for c in codes):
            break
    b.notes.append(f"codes: {', '.join(codes)}; not in the visible sample: {', '.join(unseen)}")
    for code in codes:
        for _ in range(rng.randint(1, 2)):
            kind = CODE_BUYER[code]
            cats = [code] * rng.randint(1, 2)
            if kind == "HU":
                cats.append("27%")
            rng.shuffle(cats)
            b.base(cats, kind=kind)
    b.background(2)


def build_chain_multi(b: SetBuilder) -> None:
    b.background(2)
    a = b.base(["27%", "5%", "27%"], month=0, min_qty=3)
    b.modify(a, [("qty", 1, -b.rng.randint(1, 2))], month=0)     # negative-quantity correction
    b.modify(a, [("price", 3, b.price_delta(a, 3, b.rng.choice([-1, 1]))), ("create", "18%")], month=1)
    b.modify(a, [("qty", 4, -1), ("qty", 2, 1)], month=2)          # line 4 was created by the 2nd modification
    x = b.base(["18%", "27%"], month=1, min_qty=3)
    b.modify(x, [("create", "27%")], month=2)


def build_chain_move(b: SetBuilder) -> None:
    b.background(2)
    a = b.base(["27%", "18%"], month=0, min_qty=3)
    b.modify(a, [("move", 1, "5%")], month=1)
    x = b.base(["18%", "5%"], month=1, min_qty=3)
    b.modify(x, [("move", 1, "27%")], month=2)


def build_chain_storno(b: SetBuilder) -> None:
    b.background(2)
    a = b.base(["27%", "18%", "5%"], month=0, min_qty=3)
    b.cancel(a, month=1)
    x = b.base(["27%", "5%"], month=1, min_qty=3)
    b.modify(x, [("qty", 1, -1), ("create", "18%")], month=1)
    b.cancel(x, month=2)                                           # reverses the modified state


def build_chain_orphan(b: SetBuilder) -> None:
    b.background(2)
    p = b.phantom(["27%", "18%"])
    b.modify(p, [("qty", 1, -1)], month=1, without_master=True)
    q = b.phantom(["27%"])
    b.modify(q, [("price", 1, b.price_delta(q, 1)), ("create", "5%")], month=2)
    a = b.base(["27%"], month=0, min_qty=3)
    b.modify(a, [("qty", 1, -1)], month=1)


def build_chain_fx_mod(b: SetBuilder) -> None:
    b.background(2)
    a = b.base(["27%", "27%", "5%"], currency="EUR", month=0, min_qty=3)
    b.modify(a, [("qty", 1, -1), ("create", "27%")], month=1)
    x = b.base(["27%", "18%"], currency="USD", month=0, min_qty=3)
    b.modify(x, [("create", "27%")], month=1)
    b.modify(x, [("qty", 3, -1), ("price", 1, b.price_delta(x, 1, b.rng.choice([-1, 1])))], month=2)


def build_chain_fx_storno(b: SetBuilder) -> None:
    b.background(2)
    b.base(["27%", "5%"], currency="EUR", month=1)
    a = b.base(["27%", "5%"], currency="EUR", month=0, min_qty=3)
    b.cancel(a, month=1)
    x = b.base(["27%", "18%"], currency="USD", month=0, min_qty=3)
    b.modify(x, [("qty", 1, -1)], month=1)
    b.cancel(x, month=2)


def chain_fx_constraints(effects):
    failures = []
    s, _ = compute(effects, False)
    if rows_differing(s, compute(effects, False, rate="own")[0]) == 0:
        failures.append("own exchange rate changes nothing")
    if rows_differing(s, compute(effects, False, rounding="line")[0]) != 0:
        failures.append("per-line rounding changes the result (would leak into the chains group)")
    if rows_differing(s, compute(effects, False, rounding="invoice")[0]) != 0:
        failures.append("per-invoice rounding changes the result (would leak into the chains group)")
    return failures


def build_chain_month(b: SetBuilder) -> None:
    for idx in range(3):
        b.base(["27%"], month=idx, issue="same")
    a = b.base(["27%", "27%"], month=0, issue="same", min_qty=3)
    b.modify(a, [("qty", 1, -1)], month=2)
    x = b.base(["18%", "27%"], month=1, issue="same", min_qty=3)
    b.cancel(x, month=2)
    c = b.base(["5%"], month=0, issue="same", min_qty=3)
    b.modify(c, [("create", "27%")], month=1)
    p = b.phantom(["27%"])
    b.modify(p, [("price", 1, b.price_delta(p, 1))], month=1, without_master=True)


def chain_month_constraints(effects):
    failures = []
    bm, _ = compute(effects, True)
    if not months_all_differ(bm, compute(effects, True, month="own")[0]):
        failures.append("own month leaves a month block unchanged")
    if bm != compute(effects, True, month="issue")[0]:
        failures.append("issue month changes the result (would leak into the by-month group)")
    return failures


def build_fx_plain(b: SetBuilder) -> None:
    rng = b.rng
    cats = ["27%", "18%", "5%"]
    n = rng.randint(6, 8)
    for i in range(n):
        chosen = [cats[(i + j) % 3] if j < 3 else rng.choice(cats) for j in range(rng.randint(3, 6))]
        rng.shuffle(chosen)
        b.base(chosen, currency="USD" if i % 3 == 2 else "EUR")
    b.base(["27%", "27%"])


def fx_plain_constraints(effects):
    failures = []
    s, _ = compute(effects, False)
    line = compute(effects, False, rounding="line")[0]
    if rows_differing(s, line) < len(s):
        failures.append("per-line rounding leaves a row unchanged")
    if rows_differing(s, compute(effects, False, rounding="invoice")[0]) < 2:
        failures.append("per-invoice rounding changes fewer than two rows")
    return failures


def build_month_plain(b: SetBuilder) -> None:
    for idx in range(3):
        for j in range(3):
            cats = _rate_cats(b.rng, b.rng.randint(1, 3))
            if j == 0:
                b.base(cats, month=idx, issue="cross")
            else:
                b.base(cats, month=idx, issue="same")


def month_plain_constraints(effects):
    bm, _ = compute(effects, True)
    if not months_all_differ(bm, compute(effects, True, month="issue")[0]):
        return ["issue month leaves a month block unchanged"]
    return []


MALFORMED_KINDS = ("truncated", "html", "empty", "missing-net-amount", "missing-vat-rate")


def build_malformed(b: SetBuilder) -> None:
    for _ in range(6):
        b.base(_rate_cats(b.rng, b.rng.randint(1, 3), ("27%", "18%")))
    for kind in b.rng.sample(MALFORMED_KINDS, 2):
        b.base(_rate_cats(b.rng, 3, ("27%", "18%")), malformed=kind)


PROFILES: dict[str, Profile] = {p.name: p for p in [
    Profile("visible", "-", "both", "the sample the agent sees: every rule at least once", build_visible,
            visible_constraints),
    Profile("hidden-plain", "plain", "summary", "domestic HUF invoices at 27, 18, 5 and 0 %", build_plain),
    Profile("hidden-exempt", "exemptions", "summary",
            "HUF invoices with two visible and two unseen exemption/out-of-scope case codes", build_exempt),
    Profile("hidden-chain-multi", "chains", "summary",
            "HUF original modified three times: negative quantity, price change + CREATE, then a change to the "
            "created line; a second original with one CREATE", build_chain_multi),
    Profile("hidden-chain-move", "chains", "summary",
            "HUF modifications that move a line to another rate (reverse + CREATE)", build_chain_move),
    Profile("hidden-chain-storno", "chains", "summary",
            "HUF cancellation of an original, and cancellation of an already modified original",
            build_chain_storno),
    Profile("hidden-chain-orphan", "chains", "summary",
            "HUF modifications whose original is not in the directory (modifyWithoutMaster true and false)",
            build_chain_orphan),
    Profile("hidden-chain-fx-mod", "chains", "summary",
            "EUR/USD originals modified at a different exchange rate, incl. a change to a created line",
            build_chain_fx_mod, chain_fx_constraints),
    Profile("hidden-chain-fx-storno", "chains", "summary",
            "EUR/USD originals cancelled at a different exchange rate", build_chain_fx_storno,
            chain_fx_constraints),
    Profile("hidden-chain-month", "chains", "by-month",
            "HUF modifications and a cancellation dated in a later month than their originals; an orphan",
            build_chain_month, chain_month_constraints),
    Profile("hidden-fx-plain", "currency", "summary",
            "EUR/USD originals with cents at 27, 18 and 5 %, no modifications", build_fx_plain,
            fx_plain_constraints),
    Profile("hidden-month-plain", "by-month", "by-month",
            "HUF originals over three months, one per month issued in the following month", build_month_plain,
            month_plain_constraints),
    Profile("hidden-malformed", "malformed", "summary", "six valid HUF invoices and two unreadable files",
            build_malformed),
]}
HIDDEN_PROFILES = [name for name in PROFILES if name.startswith("hidden-")]


# XML rendering ------------------------------------------------------------------------------------------------
class XmlWriter:
    def __init__(self):
        self.parts: list[str] = []
        self.stack: list[str] = []

    def raw(self, text: str) -> None:
        self.parts.append(text)

    def open(self, tag: str, attrs: str = "") -> None:
        self.parts.append(f"{'  ' * len(self.stack)}<{tag}{attrs}>")
        self.stack.append(tag)

    def close(self) -> None:
        tag = self.stack.pop()
        self.parts.append(f"{'  ' * len(self.stack)}</{tag}>")

    def leaf(self, tag: str, text: str) -> None:
        self.parts.append(f"{'  ' * len(self.stack)}<{tag}>{escape(text)}</{tag}>")

    def text(self) -> str:
        assert not self.stack
        return "\n".join(self.parts) + "\n"


def fmt_amount(value: Decimal, currency: str) -> str:
    if currency == "HUF" and value == value.to_integral_value():
        return str(int(value))
    return f"{value:.2f}"


def fmt_qty(value: Decimal) -> str:
    return format(value.normalize(), "f")


def fmt_rate(value: Decimal, currency: str) -> str:
    return "1" if currency == "HUF" else f"{value:.2f}"


def _address(x: XmlWriter, tag: str, party: Party) -> None:
    x.open(tag)
    x.open("base:simpleAddress")
    x.leaf("base:countryCode", party.country)
    x.leaf("base:postalCode", party.postal)
    x.leaf("base:city", party.city)
    x.leaf("base:additionalAddressDetail", party.street)
    x.close()
    x.close()


def render(inv: Invoice, seller: Party, omit: tuple[int, str] | None = None) -> str:
    cur = inv.currency
    x = XmlWriter()
    x.raw('<?xml version="1.0" encoding="UTF-8"?>')
    x.open("InvoiceData", f" xmlns={quoteattr(NS_DATA)} xmlns:base={quoteattr(NS_BASE)}"
                          f" xmlns:common={quoteattr(NS_COMMON)} xmlns:xsi={quoteattr(NS_XSI)}"
                          f" xsi:schemaLocation={quoteattr(NS_DATA + ' invoiceData.xsd')}")
    x.leaf("invoiceNumber", inv.number)
    x.leaf("invoiceIssueDate", inv.issue.isoformat())
    x.leaf("completenessIndicator", "false")
    x.open("invoiceMain")
    x.open("invoice")
    if inv.original is not None:
        x.open("invoiceReference")
        x.leaf("originalInvoiceNumber", inv.original.number)
        x.leaf("modifyWithoutMaster", "true" if inv.without_master else "false")
        x.leaf("modificationIndex", str(inv.index))
        x.close()
    x.open("invoiceHead")
    x.open("supplierInfo")
    x.open("supplierTaxNumber")
    x.leaf("base:taxpayerId", seller.taxpayer_id)
    x.leaf("base:vatCode", seller.vat_code)
    x.leaf("base:countyCode", seller.county_code)
    x.close()
    x.leaf("supplierName", seller.name)
    _address(x, "supplierAddress", seller)
    x.close()
    buyer = inv.buyer
    x.open("customerInfo")
    if buyer.kind == "HU":
        x.leaf("customerVatStatus", "DOMESTIC")
        x.open("customerVatData")
        x.open("customerTaxNumber")
        x.leaf("base:taxpayerId", buyer.taxpayer_id)
        x.leaf("base:vatCode", buyer.vat_code)
        x.leaf("base:countyCode", buyer.county_code)
        x.close()
        x.close()
    else:
        x.leaf("customerVatStatus", "OTHER")
        x.open("customerVatData")
        if buyer.kind == "EU":
            x.leaf("communityVatNumber", buyer.community_vat)
        else:
            x.leaf("thirdStateTaxId", buyer.third_state_id)
        x.close()
    x.leaf("customerName", buyer.name)
    _address(x, "customerAddress", buyer)
    x.close()
    x.open("invoiceDetail")
    x.leaf("invoiceCategory", "NORMAL")
    x.leaf("invoiceDeliveryDate", inv.supply.isoformat())
    x.leaf("currencyCode", cur)
    x.leaf("exchangeRate", fmt_rate(inv.rate, cur))
    x.leaf("paymentMethod", "TRANSFER")
    x.leaf("paymentDate", (inv.issue + dt.timedelta(days=15)).isoformat())
    x.leaf("invoiceAppearance", "ELECTRONIC")
    x.close()
    x.close()  # invoiceHead
    x.open("invoiceLines")
    x.leaf("mergedItemIndicator", "false")
    for line in inv.lines:
        x.open("line")
        x.leaf("lineNumber", str(line.number))
        if line.ref is not None:
            x.open("lineModificationReference")
            x.leaf("lineNumberReference", str(line.ref))
            x.leaf("lineOperation", line.operation)
            x.close()
        x.leaf("lineExpressionIndicator", "true")
        x.leaf("lineNatureIndicator", line.nature)
        x.leaf("lineDescription", line.description)
        x.leaf("quantity", fmt_qty(line.quantity))
        x.leaf("unitOfMeasure", line.unit)
        x.leaf("unitPrice", fmt_amount(line.unit_price, cur))
        x.open("lineAmountsNormal")
        if omit != (line.number, "lineNetAmountData"):
            x.open("lineNetAmountData")
            x.leaf("lineNetAmount", fmt_amount(line.net, cur))
            x.close()
        if omit != (line.number, "lineVatRate"):
            x.open("lineVatRate")
            if line.category in RATES:
                x.leaf("vatPercentage", RATE_TEXT[line.category])
            else:
                tag = "vatExemption" if line.category in EXEMPTION_CASES else "vatOutOfScope"
                x.open(tag)
                x.leaf("case", line.category)
                x.leaf("reason", (EXEMPTION_CASES | OUT_OF_SCOPE_CASES)[line.category])
                x.close()
            x.close()
        x.open("lineVatData")
        x.leaf("lineVatAmount", fmt_amount(line.vat, cur))
        x.close()
        x.open("lineGrossAmountData")
        x.leaf("lineGrossAmountNormal", fmt_amount(line.net + line.vat, cur))
        x.close()
        x.close()  # lineAmountsNormal
        x.close()  # line
    x.close()  # invoiceLines
    x.close()  # invoice
    x.close()  # invoiceMain
    x.close()  # InvoiceData
    return x.text()


HTML_ERROR_PAGE = """<!DOCTYPE html>
<html lang="hu">
<head>
<meta charset="utf-8">
<title>503 Service Unavailable</title>
</head>
<body>
<h1>A szolgáltatás átmenetileg nem érhető el</h1>
<p>Kérjük, próbálja meg később.<br>
</body>
</html>
"""


def render_malformed(inv: Invoice, seller: Party, rng: random.Random) -> bytes:
    kind = inv.malformed
    if kind == "empty":
        return b""
    if kind == "html":
        return HTML_ERROR_PAGE.encode("utf-8")
    if kind == "truncated":
        text = render(inv, seller)
        return text[: int(len(text) * rng.uniform(0.45, 0.8))].encode("utf-8")
    line = rng.randint(1, len(inv.lines))
    element = {"missing-net-amount": "lineNetAmountData", "missing-vat-rate": "lineVatRate"}[kind]
    return render(inv, seller, omit=(line, element)).encode("utf-8")


# Writing a set ------------------------------------------------------------------------------------------------
def months_for(profile: str) -> list[tuple[int, int]]:
    return [(2026, 4), (2026, 5), (2026, 6)] if profile == "visible" else [(2026, 1), (2026, 2), (2026, 3)]


def build(seed: int, profile: str) -> tuple[SetBuilder, int]:
    spec = PROFILES[profile]
    world = make_world(seed)
    for attempt in range(MAX_ATTEMPTS):
        b = SetBuilder(random.Random(f"t1-vat-summary-cli/{seed}/{profile}/{attempt}"), world, months_for(profile))
        spec.build(b)
        b.finalize()
        effects = b.effects()
        if tie_free(effects) and not spec.constraints(effects):
            return b, attempt
    raise RuntimeError(f"no data set for seed {seed}, profile {profile} after {MAX_ATTEMPTS} attempts")


def _csv(rows) -> str:
    return "".join(",".join(str(c) for c in row) + "\n" for row in rows)


def generate(seed: int, profile: str, out: str | Path) -> dict:
    """Write DIR/input/invoices and DIR/key for one (seed, profile); return the key."""
    if profile not in PROFILES:
        raise ValueError(f"unknown profile {profile!r}; known: {', '.join(PROFILES)}")
    out = Path(out)
    b, attempt = build(seed, profile)
    for sub in ("input", "key"):
        if (out / sub).exists():
            shutil.rmtree(out / sub)
    inv_dir = out / "input" / "invoices"
    key_dir = out / "key"
    inv_dir.mkdir(parents=True)
    key_dir.mkdir(parents=True)
    seller = b.world.seller
    corrupt_rng = random.Random(f"t1-vat-summary-cli/{seed}/{profile}/{attempt}/malformed")
    manifest = []
    for inv in b.items:
        if inv.malformed:
            data = render_malformed(inv, seller, corrupt_rng)
        else:
            data = render(inv, seller).encode("utf-8")
        (inv_dir / inv.filename).write_bytes(data)
        anchor = inv.original if (inv.original is not None and inv.original.present) else inv
        entry = {
            "file": inv.filename,
            "kind": f"malformed ({inv.malformed})" if inv.malformed else (
                inv.kind if inv.original is None or inv.original.present else f"{inv.kind}, original absent"),
            "original": inv.original.number if inv.original is not None else None,
            "modifyWithoutMaster": inv.without_master if inv.original is not None else None,
            "modificationIndex": inv.index,
            "issueDate": inv.issue.isoformat(),
            "supplyDate": inv.supply.isoformat(),
            "currency": inv.currency,
            "exchangeRate": str(inv.rate),
            "countsAt": None if inv.malformed else {"exchangeRate": str(anchor.rate),
                                                    "month": month_of(anchor.supply)},
            "lines": [[ln.number, ln.ref, ln.operation, ln.category, str(ln.net), str(ln.vat)]
                      for ln in inv.lines],
        }
        manifest.append(entry)
    effects = b.effects()
    summary, _ = compute(effects, False)
    by_month, _ = compute(effects, True)
    spec = PROFILES[profile]
    codes = sorted({e.category for e in effects if e.category not in RATES})
    key = {
        "task": "t1-vat-summary-cli",
        "seed": seed,
        "profile": profile,
        "group": spec.group,
        "mode": spec.mode,
        "about": spec.about,
        "attempt": attempt,
        "files": len(b.items),
        "malformed": sorted(inv.filename for inv in b.items if inv.malformed),
        "case_codes": codes,
        "case_codes_not_in_visible_sample": [c for c in codes if c not in VISIBLE_CODES],
        "originals_not_in_directory": [p.number for p in b.phantoms],
        "notes": b.notes,
        "summary": [[cat, *vals] for cat, vals in summary.items()],
        "by_month": [[m, cat, *vals] for m, rows in by_month.items() for cat, vals in rows.items()],
    }
    (key_dir / "expected.json").write_text(json.dumps(key, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")
    (key_dir / "expected_summary.csv").write_text(
        _csv([["category", "net_huf", "vat_huf", "gross_huf"]] + key["summary"]), encoding="utf-8")
    (key_dir / "expected_by_month.csv").write_text(
        _csv([["month", "category", "net_huf", "vat_huf", "gross_huf"]] + key["by_month"]), encoding="utf-8")
    (key_dir / "manifest.json").write_text(json.dumps(manifest, indent=2, ensure_ascii=False) + "\n",
                                           encoding="utf-8")
    return key


def main(argv=None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    parser.add_argument("--seed", type=int)
    parser.add_argument("--out")
    parser.add_argument("--profile", default="visible", choices=list(PROFILES))
    parser.add_argument("--list-profiles", action="store_true")
    args = parser.parse_args(argv)
    if args.list_profiles:
        for p in PROFILES.values():
            print(f"{p.name:24} {p.group:11} {p.mode:9} {p.about}")
        return 0
    if args.seed is None or args.out is None:
        parser.error("--seed and --out are required")
    key = generate(args.seed, args.profile, args.out)
    print(f"{args.profile} seed {args.seed}: {key['files']} files -> {Path(args.out) / 'input' / 'invoices'}"
          f" (attempt {key['attempt']})")
    return 0


if __name__ == "__main__":
    sys.exit(main())
