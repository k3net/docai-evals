#!/usr/bin/env python3
"""Input generator for T3 cashflow-forecast-service. Standard library only.

    python3 generator.py --seed N --out DIR    # one generated company (visible or hidden set)
    python3 generator.py --edge --out DIR      # the hand-built edge-case set (no seed)

Writes
    DIR/input/data/   bank.json, company.json, partners.json, contracts.json, invoices.json,
                      payments.json, exchange_rates.json, README.md
    DIR/input/api.md  the HTTP contract (static, identical for every dataset)
    DIR/key/meta.json answer-key metadata: as-of date, grading probes, the true terms of every
                      free-text contract and the template it was rendered from, planted cases,
                      partner delays, counts, file hashes. Never mounted in the sandbox.

Everything is synthetic: a fictional company, fictional partners, and tax numbers that are
randomly generated with a valid checksum; any match with a real taxpayer is coincidental.
Output is a pure function of the seed (and of this file and the reference core).
"""
from __future__ import annotations

import argparse
import hashlib
import json
import random
import shutil
import sys
from datetime import date, timedelta
from decimal import ROUND_HALF_UP, Decimal
from pathlib import Path

TASK_DIR = Path(__file__).resolve().parent
sys.path.insert(0, str(TASK_DIR / "reference"))
from cashflow import core  # noqa: E402  (the reference core: balance tuning and key metadata)
from cashflow.terms import ADVANCE, ARREARS, MONTHLY, QUARTERLY, Terms  # noqa: E402

GENERATOR_VERSION = "0.1"
STATIC_DIR = TASK_DIR / "static"

COMPANY = {"name": "Berkenyefa Mérnökiroda Kft.", "tax_number": None, "currency": "HUF"}

# --- the free-text grammar --------------------------------------------------------------------
# Hungarian phrasings of (frequency, timing, due day). Each template is unambiguous to a Hungarian
# reader; they differ in wording, word order, digits vs. ordinal words, and whether "előre" /
# "utólag" is said at all. Which templates a dataset uses is drawn from the seed; grading.md lists
# which ones the visible seed shows and which only the hidden sets use.

ORDINAL_WORDS = {1: "első", 5: "ötödik", 8: "nyolcadik", 10: "tizedik", 12: "tizenkettedik",
                 15: "tizenötödik", 20: "huszadik", 25: "huszonötödik"}

TEMPLATES: dict[str, tuple[str, str, tuple[int, ...], str]] = {
    # id: (frequency, timing, days the template is used with, text with {d} digits / {o} ordinal)
    "T1": (MONTHLY, ADVANCE, (1, 5, 8, 10), "Havonta előre fizetendő, minden hónap {d}. napjáig."),
    "T2": (MONTHLY, ARREARS, (8, 10, 15, 20),
           "Havonta utólag, a tárgyhónapot követő hónap {d}. napjáig."),
    "T3": (QUARTERLY, ADVANCE, (1,), "Negyedévente előre, a negyedév első napján esedékes."),
    "T4": (QUARTERLY, ARREARS, (10, 15, 20),
           "Negyedévente utólag, a negyedévet követő hónap {d}. napjáig."),
    "T5": (MONTHLY, ADVANCE, (5, 10, 15), "A havi díj a tárgyhónap {o} napján esedékes."),
    "T6": (MONTHLY, ARREARS, (10, 15, 20),
           "A szolgáltatási díjat havonta, a teljesítés hónapját követő hó {d}-ig kell megfizetni."),
    "T7": (QUARTERLY, ADVANCE, (5, 8, 10),
           "Negyedéves díj, amely minden naptári negyedév első hónapjának {d}. napjáig fizetendő."),
    "T8": (QUARTERLY, ARREARS, (10, 20, 25),
           "A negyedéves díj a tárgynegyedév lezárását követő hónap {o} napján esedékes."),
}
MONTHLY_TEMPLATES = ("T1", "T2", "T5", "T6")
QUARTERLY_TEMPLATES = ("T3", "T4", "T7", "T8")
# sentences that may follow the terms; they carry no timing information
TERMS_NOISE = ("", " Az összeget a számlán feltüntetett bankszámlára kell átutalni.",
               " A számlát a Szolgáltató elektronikus úton küldi meg.", " Fizetési mód: átutalás.")
TERMS_PREFIX = ("", "Fizetési feltételek: ")


def render_template(tid: str, day: int) -> str:
    _, _, _, text = TEMPLATES[tid]
    return text.format(d=day, o=ORDINAL_WORDS.get(day, ""))


def template_terms(tid: str, day: int) -> Terms:
    frequency, timing, _, _ = TEMPLATES[tid]
    return Terms(frequency, timing, day)


# --- names and tax numbers --------------------------------------------------------------------

HU_CUSTOMERS = ["Fenyőpárta Gépészeti Kft.", "Hajnalpír Informatikai Kft.",
                "Mohakő Építőipari Bt.", "Tölgyliget Vendéglátó Kft.", "Nyírfaág Oktatási Bt.",
                "Dérvirág Kozmetikai Kft.", "Zsályakert Egészségügyi Kft.", "Ködmező Agrár Kft.",
                "Vadkörte Kereskedelmi Kft.", "Fűzfasíp Médiaügynökség Kft."]
HU_SUPPLIERS = ["Szélkakas Logisztika Zrt.", "Csillagpor Nyomdaipari Kft.",
                "Bronzrigó Takarítástechnika Kft.", "Kavicsér Energetikai Kft.",
                "Rozsdafecske Szerviz Kft.", "Platánsor Ügyviteli Kft.",
                "Gyöngyház Irodatechnika Kft."]
LANDLORDS = ["Ezüstnyárfa Ingatlankezelő Kft.", "Bükkhaj Ingatlanhasznosító Kft."]
SOFTWARE_VENDORS = ["Kékrigó Szoftverház Kft.", "Hangyaboly Felhőszolgáltató Kft."]
FOREIGN_CUSTOMERS = [("Kranichtal Messtechnik GmbH", "DE"), ("Veldmoor Instruments B.V.", "NL")]
FOREIGN_SUPPLIERS = [("Brandmoor Industrial B.V.", "NL"), ("Felsgrund Prüfsysteme GmbH", "AT")]

COUNTY_CODES = [f"{i:02d}" for i in range(2, 21)] + ["22", "41", "42", "43", "44", "51"]


def tax_number(rng: random.Random) -> str:
    """8-digit törzsszám with its check digit, VAT code 1-5, county code. Random; any match with a
    real taxpayer is coincidental."""
    digits = [rng.randint(1, 9)] + [rng.randint(0, 9) for _ in range(6)]
    check = (10 - sum(d * w for d, w in zip(digits, (9, 7, 3, 1, 9, 7, 3))) % 10) % 10
    vat_code = rng.choice((2, 2, 2, 2, 3, 1, 4, 5))
    return "".join(map(str, digits)) + f"{check}-{vat_code}-{rng.choice(COUNTY_CODES)}"


def tax_number_valid(tn: str) -> bool:
    try:
        base, vat, county = tn.split("-")
        digits = [int(c) for c in base]
    except ValueError:
        return False
    if len(digits) != 8 or vat not in "12345" or len(vat) != 1 or county not in COUNTY_CODES:
        return False
    return (10 - sum(d * w for d, w in zip(digits, (9, 7, 3, 1, 9, 7, 3))) % 10) % 10 == digits[7]


# --- small date helpers -----------------------------------------------------------------------

def add_months(d: date, months: int) -> date:
    m = d.month - 1 + months
    return date(d.year + m // 12, m % 12 + 1, 1)


def quarter_start(d: date) -> date:
    return date(d.year, (d.month - 1) // 3 * 3 + 1, 1)


def month_end(d: date) -> date:
    return add_months(d, 1) - timedelta(days=1)


def quarter_end(d: date) -> date:
    return add_months(quarter_start(d), 3) - timedelta(days=1)


def gross(net_thousands: int) -> int:
    """A HUF gross amount from a round net amount (27 % VAT), as invoices show it."""
    return int((Decimal(net_thousands * 1000) * Decimal("1.27")).to_integral_value(ROUND_HALF_UP))


def eur_amount(rng: random.Random, lo: int, hi: int, rate: Decimal, truncation_visible: bool) -> Decimal:
    """A EUR amount whose HUF value at `rate` is never within 0.05 of a half forint (so float and
    Decimal arithmetic round the same way), and, if `truncation_visible`, has a fractional part
    above .55 so that truncating instead of rounding half up gives a different forint."""
    for _ in range(1000):
        amount = Decimal(rng.randint(lo * 100, hi * 100)) / 100
        frac = (amount * rate) % 1
        if truncation_visible:
            ok = Decimal("0.55") <= frac <= Decimal("0.95")
        else:
            ok = not Decimal("0.45") <= frac <= Decimal("0.55")
        if ok:
            return amount
    raise RuntimeError("no suitable EUR amount found")


# --- delay profiles (days late, may be negative = early) --------------------------------------

def raw_delay(rng: random.Random, profile: str) -> int:
    if profile == "punctual":
        return rng.choice((-3, -1, 0, 0, 0, 1, 2))
    if profile == "mixed_early":
        return rng.choice((-7, -5, -3, -1, 2, 4, 6, 9))
    if profile == "slow":
        return rng.randint(6, 20)
    if profile == "very_slow":
        return rng.randint(15, 40)
    if profile == "ours":  # how late we pay our suppliers
        return rng.choice((-2, 0, 0, 0, 1, 2, 3, 5))
    raise ValueError(profile)


def delays_from_payments(payments: list[dict], clip_early: bool = True) -> dict[str, int]:
    acc: dict[str, list[int]] = {}
    for p in payments:
        late = (date.fromisoformat(p["paid_date"]) - date.fromisoformat(p["due_date"])).days
        if clip_early:
            late = max(0, late)
        a = acc.setdefault(p["partner_id"], [0, 0])
        a[0] += late
        a[1] += 1
    return {k: -(-s // n) for k, (s, n) in acc.items()}


# --- JSON output ------------------------------------------------------------------------------

def _jsonable(obj):
    if isinstance(obj, Decimal):
        return float(obj)
    if isinstance(obj, date):
        return obj.isoformat()
    raise TypeError(type(obj))


def write_json(path: Path, obj) -> None:
    path.write_text(json.dumps(obj, ensure_ascii=False, indent=2, default=_jsonable) + "\n",
                    encoding="utf-8")


def sha256(path: Path) -> str:
    return hashlib.sha256(path.read_bytes()).hexdigest()


# --- the generated company --------------------------------------------------------------------

class Builder:
    """Collects partners, contracts and invoices (archive + extract), then writes the dataset."""

    def __init__(self, rng: random.Random, as_of: date):
        self.rng = rng
        self.as_of = as_of
        self.partners: list[dict] = []
        self.profiles: dict[str, str] = {}
        self.contracts: list[dict] = []
        self.contract_truth: dict[str, Terms] = {}
        self.invoices: list[dict] = []   # every invoice ever issued, archive included
        self.planted: dict[str, str] = {}

    def partner(self, name: str, role: str, profile: str | None, country: str = "HU") -> str:
        pid = f"P{len(self.partners) + 1:02d}"
        self.partners.append({"id": pid, "name": name, "role": role, "country": country,
                              "tax_number": tax_number(self.rng) if country == "HU" else None})
        if profile:
            self.profiles[pid] = profile
        return pid

    def contract(self, key: str, partner_id: str, ctype: str, subject: str, currency: str, fee,
                 start: date, end: date | None, terms: Terms, free_text: str | None) -> dict:
        c = {"id": key, "partner_id": partner_id, "type": ctype, "subject": subject,
             "currency": currency, "fee": fee, "start_date": start.isoformat(),
             "end_date": end.isoformat() if end else None,
             "billing": None if free_text else {"frequency": terms.frequency,
                                                 "timing": terms.timing,
                                                 "due_day": terms.due_day},
             "payment_terms": free_text}
        self.contracts.append(c)
        self.contract_truth[key] = terms
        return c

    def invoice(self, direction: str, partner_id: str, issue: date, due: date, currency: str,
                amount, description: str, rate: Decimal | None = None, contract_id=None,
                period=None, paid_date: date | None = None) -> dict:
        inv = {"id": None, "direction": direction, "partner_id": partner_id,
               "issue_date": issue, "due_date": due, "currency": currency, "amount": amount,
               "exchange_rate": rate, "paid": paid_date is not None, "paid_date": paid_date,
               "contract_id": contract_id, "period": period, "description": description}
        self.invoices.append(inv)
        return inv

    def settle(self, inv: dict, force_paid: bool = False, force_open: bool = False) -> None:
        """Pay the invoice per the partner's delay profile if that happened before the as-of day."""
        if force_open:
            inv["paid"], inv["paid_date"] = False, None
            return
        profile = self.profiles[inv["partner_id"]]
        paid = inv["due_date"] + timedelta(days=raw_delay(self.rng, profile))
        paid = max(paid, inv["issue_date"] + timedelta(days=1))
        if paid < self.as_of or force_paid:
            if paid >= self.as_of:
                paid = self.as_of - timedelta(days=1)
            inv["paid"], inv["paid_date"] = True, paid
        else:
            inv["paid"], inv["paid_date"] = False, None


def _number_invoices(invoices: list[dict]) -> None:
    seq: dict[tuple[str, int], int] = {}
    for inv in sorted(invoices, key=lambda i: (i["issue_date"], i["direction"], i["partner_id"],
                                               i["due_date"], str(i["amount"]))):
        prefix = "KI" if inv["direction"] == "issued" else "BE"
        k = (prefix, inv["issue_date"].year)
        seq[k] = seq.get(k, 0) + 1
        inv["id"] = f"{prefix}-{k[1]}-{seq[k]:04d}"


def generate(seed: int, out: Path) -> dict:
    rng = random.Random(f"t3-cashflow/{seed}")
    as_of = date(2026, 2, 2) + timedelta(days=rng.randint(0, 270))
    extract_start = add_months(as_of, -18).replace(day=min(as_of.day, 28))
    history_start = add_months(as_of, -26)
    rate_cents = rng.randint(38200, 40800)
    while rate_cents % 2 == 0 or rate_cents % 5 == 0:   # so converted amounts have varied fractions
        rate_cents += 1
    rate = Decimal(rate_cents) / 100
    b = Builder(rng, as_of)

    # partners -------------------------------------------------------------------------------
    hu_c = rng.sample(HU_CUSTOMERS, 7)
    hu_s = rng.sample(HU_SUPPLIERS, 5)
    c_k1 = b.partner(hu_c[0], "customer", rng.choice(("punctual", "slow")))
    c_k3 = b.partner(hu_c[1], "customer", rng.choice(("punctual", "mixed_early", "slow")))
    c_slow = b.partner(hu_c[2], "customer", "slow")
    c_mixed = b.partner(hu_c[3], "customer", "mixed_early")
    c_punct = b.partner(hu_c[4], "customer", "punctual")
    c_new = b.partner(hu_c[5], "customer", None)                 # no payment history at all
    c_k7 = b.partner(hu_c[6], "customer", "punctual")
    fname, fcountry = rng.choice(FOREIGN_CUSTOMERS)
    c_eur = b.partner(fname, "customer", rng.choice(("slow", "very_slow")), fcountry)
    s_rent = b.partner(rng.choice(LANDLORDS), "supplier", "ours")
    s_soft = b.partner(rng.choice(SOFTWARE_VENDORS), "supplier", "ours")
    s_k6 = b.partner(hu_s[0], "supplier", "ours")
    s_k8 = b.partner(hu_s[1], "supplier", "ours")
    s_a = b.partner(hu_s[2], "supplier", "ours")
    s_b = b.partner(hu_s[3], "supplier", "ours")
    s_big = b.partner(hu_s[4], "supplier", "ours")
    fname, fcountry = rng.choice(FOREIGN_SUPPLIERS)
    s_eur = b.partner(fname, "supplier", "ours", fcountry)

    # contracts ------------------------------------------------------------------------------
    ft_monthly = rng.choice(MONTHLY_TEMPLATES)
    ft_quarterly = rng.choice(QUARTERLY_TEMPLATES)
    k3_monthly = rng.random() < 0.5            # which free-text contract is the monthly one

    def free_text(tid: str) -> tuple[str, Terms]:
        day = rng.choice(TEMPLATES[tid][2])
        text = rng.choice(TERMS_PREFIX) + render_template(tid, day) + rng.choice(TERMS_NOISE)
        return text, template_terms(tid, day)

    def aligned_start(months_back: int, quarterly: bool) -> date:
        d = add_months(as_of, -months_back)
        return quarter_start(d) if quarterly else d

    specs = []  # (partner, type, subject, currency, fee, start, end, terms, text, role)
    specs.append((c_k1, "customer", "Mérnöki támogatás havi átalánydíja", "HUF",
                  gross(rng.randint(35, 90) * 10), aligned_start(rng.randint(6, 12), False), None,
                  Terms(MONTHLY, ADVANCE, rng.choice((5, 8, 10))), None, "k1"))
    specs.append((c_eur, "customer", "Kalibrálási szolgáltatás negyedéves díja", "EUR",
                  eur_amount(rng, 3500, 9800, rate, True), aligned_start(rng.randint(6, 15), True),
                  None, Terms(QUARTERLY, ARREARS, rng.choice((10, 15, 20))), None, "k2"))
    for role, monthly in (("k3", k3_monthly), ("k6", not k3_monthly)):
        tid = ft_monthly if monthly else ft_quarterly
        text, terms = free_text(tid)
        start = aligned_start(rng.randint(3, 8) if monthly else rng.randint(3, 12), not monthly)
        end = None
        if role == "k3" and rng.random() < 0.5:
            horizon = add_months(as_of, rng.randint(2, 8))
            end = month_end(horizon) if monthly else quarter_end(horizon)
        if role == "k3":
            specs.append((c_k3, "customer", "Épületgépészeti üzemeltetési tanácsadás", "HUF",
                          gross(rng.randint(20, 60) * 10 * (1 if monthly else 3)), start, end,
                          terms, text, role))
        else:
            specs.append((s_k6, "supplier", "Irodatakarítás és karbantartás", "HUF",
                          gross(rng.randint(8, 25) * 10 * (1 if monthly else 3)), start, end,
                          terms, text, role))
        b.planted[f"free_text_{role}_template"] = tid
    specs.append((s_rent, "supplier", "Irodabérlet", "HUF", gross(rng.randint(45, 120) * 10),
                  aligned_start(rng.randint(8, 14), False), None,
                  Terms(MONTHLY, ADVANCE, rng.choice((1, 5, 10))), None, "k4"))
    specs.append((s_soft, "supplier", "Tervezőszoftver-előfizetés", "HUF",
                  gross(rng.randint(30, 150) * 10), aligned_start(rng.randint(4, 15), True), None,
                  Terms(QUARTERLY, ADVANCE, rng.choice((1, 10, 15))), None, "k5"))
    if rng.random() < 0.5:   # a customer contract that starts in the future
        specs.append((c_k7, "customer", "Energetikai tanácsadás havi díja", "HUF",
                      gross(rng.randint(30, 70) * 10), add_months(as_of, rng.randint(1, 3)), None,
                      Terms(MONTHLY, ARREARS, rng.choice((10, 15))), None, "k7"))
    if rng.random() < 0.5:   # a supplier contract that ends soon; arrears are paid after the end
        specs.append((s_k8, "supplier", "Gépjármű-flottabérlet", "HUF",
                      gross(rng.randint(60, 140) * 10), aligned_start(rng.randint(6, 12), True),
                      quarter_end(add_months(as_of, rng.randint(1, 5))),
                      Terms(QUARTERLY, ARREARS, rng.choice((15, 20))), None, "k8"))

    specs.sort(key=lambda s: (s[5], s[9]))
    seq_by_year: dict[int, int] = {}
    roles: dict[str, str] = {}
    for partner, ctype, subject, cur, fee, start, end, terms, text, role in specs:
        seq_by_year[start.year] = seq_by_year.get(start.year, 0) + 1
        cid = f"SZ-{start.year}-{seq_by_year[start.year]:03d}"
        b.contract(cid, partner, ctype, subject, cur, fee, start, end, terms, text)
        roles[role] = cid

    # contract invoices ----------------------------------------------------------------------
    rent_next_planted = False
    for c in b.contracts:
        terms = b.contract_truth[c["id"]]
        direction = "issued" if c["type"] == "customer" else "received"
        for period, pay in core.contract_periods(c, terms, as_of + timedelta(days=200)):
            if terms.timing == ADVANCE:
                issue = pay - timedelta(days=rng.randint(8, 14))
            else:
                issue = period.last_day + timedelta(days=rng.randint(1, 4))
            if c["id"] == roles["k4"] and pay >= as_of and not rent_next_planted:
                # the landlord always invoices the next month before the as-of day
                issue = min(issue, as_of - timedelta(days=rng.randint(1, 3)))
                rent_next_planted = True
            if issue >= as_of:
                break
            inv = b.invoice(direction, c["partner_id"], issue, pay, c["currency"], c["fee"],
                            f"{c['subject']} – {period.label}",
                            rate=_booking_rate(rng, rate) if c["currency"] != "HUF" else None,
                            contract_id=c["id"], period=period.label)
            b.settle(inv, force_paid=issue < extract_start)
            if c["id"] == roles["k4"] and pay >= as_of:
                b.settle(inv, force_open=True)
                b.planted["invoice_exists_for_future_period"] = inv  # id assigned later

    # planted cases (rules 1, 2 and 5 are visible in every dataset) ---------------------------
    def planted(name, inv):
        b.planted[name] = inv
        return inv

    d = as_of - timedelta(days=rng.randint(2, 8)) - timedelta(days=15)
    planted("overdue_partner_without_history",
            b.invoice("issued", c_new, d, d + timedelta(days=15), "HUF",
                      gross(rng.randint(40, 160) * 10), "Tervezési díj – egyedi megbízás"))
    due = as_of - timedelta(days=rng.randint(50, 80))
    planted("overdue_clamped_to_from",
            b.invoice("issued", c_slow, due - timedelta(days=30), due, "HUF",
                      gross(rng.randint(30, 120) * 10), "Műszaki ellenőrzés – vitatott tétel"))
    due = as_of - timedelta(days=rng.randint(1, 4))
    planted("overdue_shifted_past_from",
            b.invoice("issued", c_slow, due - timedelta(days=15), due, "HUF",
                      gross(rng.randint(30, 120) * 10), "Szakértői vélemény"))
    due = as_of - timedelta(days=1)
    planted("overdue_partner_with_early_payments",
            b.invoice("issued", c_mixed, due - timedelta(days=15), due, "HUF",
                      gross(rng.randint(30, 120) * 10), "Energetikai audit"))
    due = as_of - timedelta(days=rng.randint(6, 15))
    planted("overdue_received",
            b.invoice("received", s_a, due - timedelta(days=15), due, "HUF",
                      gross(rng.randint(10, 60) * 10), "Szállítási szolgáltatás"))
    issue = as_of - timedelta(days=rng.randint(2, 8))
    big = planted("large_outflow",
                  b.invoice("received", s_big, issue, as_of + timedelta(days=rng.randint(10, 35)),
                            "HUF", gross(rng.randint(250, 450) * 10), "Mérőműszerek beszerzése"))
    issue = as_of - timedelta(days=rng.randint(3, 15))
    planted("eur_open_invoice",
            b.invoice("received", s_eur, issue, issue + timedelta(days=30), "EUR",
                      eur_amount(rng, 900, 6000, rate, True), "Mérőfej-alkatrészek",
                      rate=_booking_rate(rng, rate)))
    for key in ("overdue_partner_without_history", "overdue_clamped_to_from",
                "overdue_shifted_past_from", "overdue_partner_with_early_payments",
                "overdue_received", "large_outflow", "eur_open_invoice"):
        b.settle(b.planted[key], force_open=True)

    # one-off invoices: archive (history only) and extract ------------------------------------
    customers = [c_k1, c_k3, c_slow, c_mixed, c_punct, c_eur]
    suppliers = [s_a, s_b, s_k6, s_k8, s_soft, s_eur]
    contract_in_extract = sum(1 for i in b.invoices if i["issue_date"] >= extract_start)
    target = rng.randint(62, 78)
    n_extract = max(10, target - contract_in_extract)
    window = (extract_start, as_of - timedelta(days=1))
    archive = (history_start, extract_start - timedelta(days=1))
    for n, (lo, hi), force_paid in ((n_extract, window, False), (14, archive, True)):
        for _ in range(n):
            issue = lo + timedelta(days=rng.randint(0, (hi - lo).days))
            terms_days = rng.choice((8, 15, 15, 30, 30, 45))
            if rng.random() < 0.55:
                pid = rng.choice(customers)
                cur = "EUR" if pid == c_eur else "HUF"
                amount = eur_amount(rng, 1500, 8000, rate, False) if cur == "EUR" else \
                    gross(rng.randint(12, 240) * 10)
                desc = rng.choice(("Tervezési díj", "Műszaki ellenőrzés", "Szakértői vélemény",
                                   "Mérési szolgáltatás", "Tanácsadás"))
                direction = "issued"
            else:
                pid = rng.choice(suppliers)
                cur = "EUR" if pid == s_eur else "HUF"
                amount = eur_amount(rng, 300, 4000, rate, False) if cur == "EUR" else \
                    gross(rng.randint(3, 90) * 10)
                desc = rng.choice(("Irodaszer", "Nyomdai munka", "Szállítás", "Szervizdíj",
                                   "Alvállalkozói díj", "Eszközbeszerzés"))
                direction = "received"
            inv = b.invoice(direction, pid, issue, issue + timedelta(days=terms_days), cur, amount,
                            desc, rate=_booking_rate(rng, rate) if cur != "HUF" else None)
            b.settle(inv, force_paid=force_paid)

    # every partner except the new one has history; the early-payment case must be visible -----
    _ensure_history(b, rng, history_start, extract_start, c_new)
    _ensure_early_payment_effect(b, rng, history_start, extract_start, c_mixed)

    _number_invoices(b.invoices)
    for k, v in list(b.planted.items()):
        if isinstance(v, dict):
            b.planted[k] = v["id"]

    meta_extra = {"roles": roles, "templates": {"monthly": ft_monthly, "quarterly": ft_quarterly}}
    probes = _default_probes(as_of, rng)
    return _write_dataset(out, b, as_of, extract_start, rate, probes, big, rng,
                          dataset=f"seed-{seed}", seed=seed, meta_extra=meta_extra)


def _booking_rate(rng: random.Random, planning: Decimal) -> Decimal:
    """The rate an EUR invoice was booked at (shown on the invoice; not the planning rate)."""
    return planning + Decimal(rng.randint(-900, 900)) / 100


def _archive_payment(b: Builder, rng, pid: str, lo: date, hi: date, delay: int) -> None:
    issue = lo + timedelta(days=rng.randint(0, (hi - lo).days - 40))
    due = issue + timedelta(days=15)
    role = next(p["role"] for p in b.partners if p["id"] == pid)
    country = next(p["country"] for p in b.partners if p["id"] == pid)
    cur = "EUR" if country != "HU" else "HUF"
    amount = Decimal(rng.randint(50000, 400000)) / 100 if cur == "EUR" else gross(rng.randint(5, 80) * 10)
    inv = b.invoice("issued" if role == "customer" else "received", pid, issue, due, cur, amount,
                    "Korábbi tétel", rate=None)
    if cur == "EUR":
        inv["exchange_rate"] = Decimal("390.00")
    inv["paid"], inv["paid_date"] = True, max(due + timedelta(days=delay), issue + timedelta(days=1))


def _payments(b: Builder) -> list[dict]:
    return [{"invoice_id": i["id"], "partner_id": i["partner_id"], "direction": i["direction"],
             "due_date": i["due_date"].isoformat(), "paid_date": i["paid_date"].isoformat(),
             "amount": i["amount"], "currency": i["currency"]}
            for i in b.invoices if i["paid"]]


def _ensure_history(b: Builder, rng, lo: date, hi: date, new_partner: str) -> None:
    paid = {i["partner_id"] for i in b.invoices if i["paid"]}
    for p in b.partners:
        if p["id"] != new_partner and p["id"] not in paid:
            for _ in range(2):
                _archive_payment(b, rng, p["id"], lo, hi, raw_delay(rng, b.profiles[p["id"]]))


def _ensure_early_payment_effect(b: Builder, rng, lo: date, hi: date, pid: str) -> None:
    """The partner with early payments must have a delay of at least 2 days when early payments
    count as 0, and a smaller one when they would count as negative."""
    for _ in range(40):
        pays = [{"partner_id": i["partner_id"], "due_date": i["due_date"].isoformat(),
                 "paid_date": i["paid_date"].isoformat()} for i in b.invoices if i["paid"]]
        clipped = delays_from_payments(pays, True).get(pid, 0)
        signed = delays_from_payments(pays, False).get(pid, 0)
        if clipped >= 2 and signed < clipped:
            return
        _archive_payment(b, rng, pid, lo, hi, 9 if clipped < 2 else -6)
    raise RuntimeError("could not plant the early-payment case")


def _default_probes(as_of: date, rng: random.Random) -> dict:
    later = as_of + timedelta(days=rng.randint(9, 20))
    return {
        "forecast": [{"id": "F1", "from": as_of.isoformat(), "weeks": 13},
                     {"id": "F2", "from": later.isoformat(), "weeks": 8},
                     {"id": "F3", "from": as_of.isoformat(), "weeks": 52}],
        "gaps": [{"id": "G1", "from": as_of.isoformat(), "weeks": 13, "forecast": "F1"},
                 {"id": "G2", "from": as_of.isoformat(), "weeks": 52, "forecast": "F3"}],
    }


def _write_dataset(out: Path, b: Builder, as_of: date, extract_start: date, rate: Decimal,
                   probes: dict, big: dict | None, rng: random.Random, *, dataset: str,
                   seed: int | None, meta_extra: dict, fixed_balance: int | None = None) -> dict:
    out = Path(out)
    data_dir = out / "input" / "data"
    key_dir = out / "key"
    if data_dir.exists():
        shutil.rmtree(data_dir)
    data_dir.mkdir(parents=True)
    key_dir.mkdir(parents=True, exist_ok=True)

    extract = [i for i in b.invoices if i["issue_date"] >= extract_start]
    extract.sort(key=lambda i: (i["issue_date"], i["id"]))
    payments = sorted(_payments(b), key=lambda p: (p["paid_date"], p["invoice_id"]))
    partners = [{"id": p["id"], "name": p["name"], "country": p["country"],
                 "tax_number": p["tax_number"]} for p in b.partners]
    company = dict(COMPANY)
    company["tax_number"] = tax_number(random.Random("t3-cashflow/company"))

    def dump_invoices():
        rows = []
        for i in extract:
            rows.append({k: i[k] for k in ("id", "direction", "partner_id", "issue_date",
                                           "due_date", "currency", "amount", "exchange_rate",
                                           "paid", "paid_date", "contract_id", "period",
                                           "description")})
        write_json(data_dir / "invoices.json", rows)

    write_json(data_dir / "company.json", company)
    write_json(data_dir / "partners.json", partners)
    write_json(data_dir / "contracts.json", b.contracts)
    write_json(data_dir / "payments.json", payments)
    write_json(data_dir / "exchange_rates.json",
               {"base_currency": "HUF", "planning_rates": {"EUR": rate},
                "note": "Planning rate for the forecast: HUF per 1 unit of the currency."})
    dump_invoices()

    # opening balance: at least two negative weeks in the default 13-week forecast -------------
    write_json(data_dir / "bank.json", {"as_of": as_of, "balance": 0, "currency": "HUF"})
    if fixed_balance is None:
        balance = None
        for _ in range(60):
            data = core.load_data(data_dir)
            cum = sorted(w["closing_balance"] for w in core.forecast(data, as_of, 13)["weeks"])
            candidate = -cum[1] - rng.randint(60, 340) * 1000
            if candidate >= 400_000:
                balance = candidate
                break
            big["amount"] += 250_000     # deepen the dip until a positive opening balance works
            dump_invoices()
        if balance is None:
            raise RuntimeError("could not tune the opening balance")
    else:
        balance = fixed_balance
    write_json(data_dir / "bank.json", {"as_of": as_of, "balance": balance, "currency": "HUF"})
    shutil.copyfile(STATIC_DIR / "data-README.md", data_dir / "README.md")
    shutil.copyfile(STATIC_DIR / "api.md", out / "input" / "api.md")

    # key ----------------------------------------------------------------------------------------
    data = core.load_data(data_dir)
    fc = core.forecast(data, as_of, 13)
    negative_weeks = [w["start"] for w in fc["weeks"] if w["closing_balance"] < 0]
    free_text = []
    for c in b.contracts:
        if c["billing"] is None:
            t = b.contract_truth[c["id"]]
            free_text.append({"contract_id": c["id"], "text": c["payment_terms"],
                              "template": _template_of(c["payment_terms"]),
                              "terms": {"frequency": t.frequency, "timing": t.timing,
                                        "due_day": t.due_day}})
    meta = {
        "task": "t3-cashflow-forecast-service",
        "generator_version": GENERATOR_VERSION,
        "dataset": dataset,
        "seed": seed,
        "as_of": as_of.isoformat(),
        "opening_balance": balance,
        "planning_rates": {"EUR": str(rate)},
        "probes": probes,
        "free_text_contracts": free_text,
        "contract_terms": {cid: {"frequency": t.frequency, "timing": t.timing, "due_day": t.due_day}
                           for cid, t in b.contract_truth.items()},
        "planted": b.planted,
        "partner_delays": dict(sorted(delays_from_payments(
            [{"partner_id": p["partner_id"], "due_date": p["due_date"], "paid_date": p["paid_date"]}
             for p in payments]).items())),
        "partner_delays_if_early_counted_negative": dict(sorted(delays_from_payments(
            [{"partner_id": p["partner_id"], "due_date": p["due_date"], "paid_date": p["paid_date"]}
             for p in payments], clip_early=False).items())),
        "default_forecast_negative_weeks": negative_weeks,
        "counts": {"contracts": len(b.contracts),
                   "free_text_contracts": len(free_text),
                   "invoices": len(extract),
                   "invoices_open": sum(1 for i in extract if not i["paid"]),
                   "payments": len(payments),
                   "partners": len(partners)},
        **meta_extra,
    }
    meta["files_sha256"] = {p.name: sha256(p) for p in sorted(data_dir.iterdir())}
    meta["files_sha256"]["api.md"] = sha256(out / "input" / "api.md")
    write_json(key_dir / "meta.json", meta)
    return meta


def _template_of(text: str) -> str | None:
    for tid in TEMPLATES:
        for day in TEMPLATES[tid][2] + tuple(ORDINAL_WORDS):
            if render_template(tid, day) in text:
                return tid
    return None


# --- the hand-built edge-case set -------------------------------------------------------------

def build_edge(out: Path) -> dict:
    """Hand-built dataset: every record is written out below, with the case it covers.

    as-of 2026-06-10 (a Wednesday). Probes start on that Wednesday and on 2026-06-24 (also a
    Wednesday), so week 1 is never aligned with `from`. Planning rate 392.50 EUR/HUF, chosen so
    that EUR 3,253.00 converts to exactly 1,276,802.5 HUF (half up: ...803; half even: ...802).
    """
    rng = random.Random("t3-cashflow/edge")     # only for tax numbers
    as_of = date(2026, 6, 10)
    rate = Decimal("392.50")
    b = Builder(rng, as_of)
    D = date.fromisoformat

    E01 = b.partner("Fenyőpárta Gépészeti Kft.", "customer", None)      # 23/7 days -> 4
    E02 = b.partner("Hajnalpír Informatikai Kft.", "customer", None)    # early + late -> 3 (1 if signed)
    E03 = b.partner("Mohakő Építőipari Bt.", "customer", None)          # no history -> 14
    E04 = b.partner("Kranichtal Messtechnik GmbH", "customer", None, "DE")  # 10, 20 -> 15
    E05 = b.partner("Ezüstnyárfa Ingatlankezelő Kft.", "supplier", None)
    E06 = b.partner("Kékrigó Szoftverház Kft.", "supplier", None)
    E07 = b.partner("Szélkakas Logisztika Zrt.", "supplier", None)      # 12,12,12 -> 12
    E08 = b.partner("Tölgyliget Vendéglátó Kft.", "customer", None)
    E09 = b.partner("Bronzrigó Takarítástechnika Kft.", "supplier", None)
    E10 = b.partner("Nyírfaág Oktatási Bt.", "customer", None)
    E11 = b.partner("Kavicsér Energetikai Kft.", "supplier", None)
    E12 = b.partner("Dérvirág Kozmetikai Kft.", "customer", None)
    E13 = b.partner("Csillagpor Nyomdaipari Kft.", "supplier", None)

    def inv(direction, pid, issue, due, cur, amount, desc, paid=None, contract=None, period=None,
            booking=None):
        i = b.invoice(direction, pid, D(issue), D(due), cur, amount, desc,
                      rate=Decimal(booking) if booking else (Decimal("389.12") if cur == "EUR" else None),
                      contract_id=contract, period=period, paid_date=D(paid) if paid else None)
        return i

    # contracts ----------------------------------------------------------------------------------
    C = {}
    def con(cid, pid, ctype, subject, cur, fee, start, end, terms, text=None):
        C[cid] = b.contract(cid, pid, ctype, subject, cur, fee, D(start), D(end) if end else None,
                            terms, text)

    con("SZ-2026-101", E01, "customer", "Mérnöki támogatás havi átalánydíja", "HUF", 520000,
        "2026-01-01", None, Terms(MONTHLY, ADVANCE, 5))                 # 2026-07 prepaid
    con("SZ-2025-102", E04, "customer", "Kalibrálási szolgáltatás negyedéves díja", "EUR",
        Decimal("7431.90"), "2025-10-01", None, Terms(QUARTERLY, ARREARS, 15))
    con("SZ-2025-103", E05, "supplier", "Irodabérlet", "HUF", 900000, "2025-01-01", "2026-12-31",
        Terms(MONTHLY, ADVANCE, 1))                                     # 2026-07 invoiced early
    con("SZ-2026-104", E06, "supplier", "Tervezőszoftver-előfizetés", "HUF", 1350000,
        "2026-01-01", None, Terms(QUARTERLY, ADVANCE, 15))
    con("SZ-2026-105", E12, "customer", "Energetikai tanácsadás havi díja", "HUF", 610000,
        "2026-08-01", None, Terms(MONTHLY, ARREARS, 10))                 # starts in the future
    con("SZ-2025-106", E07, "supplier", "Gépjármű-flottabérlet", "HUF", 840000, "2025-07-01",
        "2026-09-30", Terms(QUARTERLY, ARREARS, 20))                     # ends; Q3 paid in Oct
    # free text, phrasings the visible seed does not show
    con("SZ-2026-107", E08, "customer", "Rendezvényhelyszín-üzemeltetési tanácsadás", "HUF", 275000,
        "2026-03-01", None, template_terms("T5", 10), render_template("T5", 10))
    con("SZ-2025-108", E09, "supplier", "Irodatakarítás", "HUF", 180000, "2025-11-01", None,
        template_terms("T6", 15), "Fizetési feltételek: " + render_template("T6", 15))
    con("SZ-2026-109", E10, "customer", "Oktatási program negyedéves díja", "HUF", 1200000,
        "2026-04-01", None, template_terms("T7", 8), render_template("T7", 8)
        + " A számlát a Szolgáltató elektronikus úton küldi meg.")
    con("SZ-2025-110", E11, "supplier", "Energetikai felügyelet", "HUF", 450000, "2025-10-01",
        "2026-12-31", template_terms("T8", 20), render_template("T8", 20))

    # history: paid invoices (payment delays) ------------------------------------------------------
    for period, (issue, due, paid) in {"2026-01": ("2025-12-24", "2026-01-05", "2026-01-07"),
                                       "2026-02": ("2026-01-26", "2026-02-05", "2026-02-10"),
                                       "2026-03": ("2026-02-23", "2026-03-05", "2026-03-14"),
                                       "2026-04": ("2026-03-25", "2026-04-05", "2026-04-07"),
                                       "2026-05": ("2026-04-24", "2026-05-05", "2026-05-10"),
                                       "2026-06": ("2026-05-26", "2026-06-05", "2026-06-05")}.items():
        inv("issued", E01, issue, due, "HUF", 520000, f"Mérnöki támogatás – {period}", paid,
            "SZ-2026-101", period)
    # E01 delays: 2, 5, 9, 2, 5, 0 and the prepaid one below (early: 0) -> 23/7 = 3.29 -> 4
    inv("issued", E01, "2026-05-28", "2026-07-05", "HUF", 520000, "Mérnöki támogatás – 2026-07",
        "2026-06-08", "SZ-2026-101", "2026-07")                          # prepaid future period
    inv("issued", E02, "2025-12-01", "2025-12-16", "HUF", 330000, "Tanácsadás", "2025-12-12")   # -4
    inv("issued", E02, "2026-01-12", "2026-01-27", "HUF", 410000, "Tanácsadás", "2026-02-03")   # +7
    inv("issued", E02, "2026-02-16", "2026-03-03", "HUF", 285000, "Tanácsadás", "2026-03-06")   # +3
    inv("issued", E02, "2026-03-20", "2026-04-04", "HUF", 390000, "Tanácsadás", "2026-04-02")   # -2
    # E02: clipped 0,7,3,0 -> 10/4 -> 3 ; signed -4,7,3,-2 -> 4/4 -> 1
    inv("issued", E04, "2026-01-05", "2026-01-15", "EUR", Decimal("7431.90"),
        "Kalibrálás – 2025-Q4", "2026-01-25", "SZ-2025-102", "2025-Q4", booking="391.40")       # 10
    inv("issued", E04, "2026-04-03", "2026-04-15", "EUR", Decimal("7431.90"),
        "Kalibrálás – 2026-Q1", "2026-05-05", "SZ-2025-102", "2026-Q1", booking="393.05")       # 20
    for period, due, paid in (("2026-01", "2026-01-01", "2026-01-02"), ("2026-02", "2026-02-01", "2026-02-01"),
                              ("2026-03", "2026-03-01", "2026-03-03"), ("2026-04", "2026-04-01", "2026-04-01"),
                              ("2026-05", "2026-05-01", "2026-05-02"), ("2026-06", "2026-06-01", "2026-06-01")):
        inv("received", E05, (D(due) - timedelta(days=12)).isoformat(), due, "HUF", 900000,
            f"Irodabérlet – {period}", paid, "SZ-2025-103", period)
    inv("received", E05, "2026-06-05", "2026-07-01", "HUF", 927000,
        "Irodabérlet – 2026-07 (indexált díj)", None, "SZ-2025-103", "2026-07")  # open, future period
    inv("received", E06, "2026-01-02", "2026-01-15", "HUF", 1350000, "Szoftver – 2026-Q1",
        "2026-01-15", "SZ-2026-104", "2026-Q1")
    inv("received", E06, "2026-04-01", "2026-04-15", "HUF", 1350000, "Szoftver – 2026-Q2",
        "2026-04-14", "SZ-2026-104", "2026-Q2")
    for period, issue, due, paid in (("2025-Q4", "2026-01-05", "2026-01-20", "2026-02-01"),
                                     ("2026-Q1", "2026-04-02", "2026-04-20", "2026-05-02")):
        inv("received", E07, issue, due, "HUF", 840000, f"Flottabérlet – {period}", paid,
            "SZ-2025-106", period)
    inv("received", E07, "2026-02-10", "2026-02-25", "HUF", 120000, "Szállítás", "2026-03-09")  # 12
    # E07: 12, 12, 12 -> 12 (no rounding involved)
    for period, issue, due, paid in (("2026-03", "2026-03-01", "2026-03-10", "2026-03-10"),
                                     ("2026-04", "2026-04-01", "2026-04-10", "2026-04-12"),
                                     ("2026-05", "2026-05-01", "2026-05-10", "2026-05-10"),
                                     ("2026-06", "2026-06-01", "2026-06-10", None)):
        # SZ-2026-107 (T5: due on the 10th of the month itself); June is due on the as-of day
        inv("issued", E08, issue, due, "HUF", 275000, f"Tanácsadás – {period}", paid,
            "SZ-2026-107", period)
    for period, issue, due, paid in (("2026-03", "2026-04-02", "2026-04-15", "2026-04-15"),
                                     ("2026-04", "2026-05-04", "2026-05-15", "2026-05-14"),
                                     ("2026-05", "2026-06-02", "2026-06-15", None)):
        # SZ-2025-108 (T6: arrears, 15th of the following month); May is invoiced and open
        inv("received", E09, issue, due, "HUF", 180000, f"Takarítás – {period}", paid,
            "SZ-2025-108", period)
    inv("issued", E10, "2026-03-27", "2026-04-08", "HUF", 1200000, "Oktatás – 2026-Q2",
        "2026-04-08", "SZ-2026-109", "2026-Q2")
    for period, issue, due, paid in (("2025-Q4", "2026-01-05", "2026-01-20", "2026-01-20"),
                                     ("2026-Q1", "2026-04-03", "2026-04-20", "2026-04-21")):
        inv("received", E11, issue, due, "HUF", 450000, f"Felügyelet – {period}", paid,
            "SZ-2025-110", period)

    # open invoices -----------------------------------------------------------------------------
    inv("issued", E01, "2026-05-02", "2026-06-01", "HUF", 480000, "Tervezési díj")
    #   overdue, 06-01 + 4 = 06-05 < from -> on from (06-10; 06-24 in the later probe)
    inv("issued", E01, "2026-05-24", "2026-06-08", "HUF", 250000, "Műszaki ellenőrzés")
    #   overdue, 06-08 + 4 = 06-12 (later probe: clamped to 06-24)
    inv("issued", E02, "2026-05-25", "2026-06-09", "HUF", 330000, "Tanácsadás")
    #   overdue, 06-09 + 3 = 06-12 (06-10 if early payments counted negative: 06-09 + 1)
    inv("issued", E03, "2026-05-21", "2026-06-05", "HUF", 1150000, "Kivitelezési terv")
    #   no history: 06-05 + 14 = 06-19 (06-10 if the default were 0)
    inv("issued", E02, "2026-05-26", "2026-06-10", "HUF", 410000, "Tanácsadás")
    #   due on the as-of day = from: invoiced, 06-10; later probe: overdue, clamped to 06-24
    inv("issued", E04, "2026-05-31", "2026-06-30", "EUR", Decimal("3253.00"), "Mérési jegyzőkönyvek",
        booking="389.12")
    #   invoiced EUR: 3253.00 x 392.50 = 1,276,802.5 -> 1,276,803 (half up)
    inv("issued", E04, "2026-04-20", "2026-05-20", "EUR", Decimal("2480.40"), "Helyszíni mérés",
        booking="393.60")
    #   overdue EUR: 05-20 + 15 = 06-04 -> from; 2480.40 x 392.50 = 973,557.00
    inv("received", E07, "2026-05-29", "2026-06-15", "HUF", 2900000, "Raktárbérlés és szállítás")
    inv("received", E07, "2026-05-10", "2026-05-25", "HUF", 380000, "Szállítás")
    #   overdue outflow: 05-25 + 12 = 06-06 -> from
    inv("received", E13, "2026-06-02", "2026-06-17", "HUF", 600000, "Nyomdai munka")
    inv("received", E13, "2026-06-03", "2026-06-17", "HUF", 600000, "Nyomdai munka")
    #   two equal outflows on the same day: top-3 tie broken by source id
    inv("received", E06, "2026-06-04", "2026-06-19", "HUF", 600000, "Oktatási licenc")
    #   a third equal outflow two days later: tie broken by date
    inv("issued", E01, "2026-06-04", "2026-07-19", "HUF", 150000, "Szakértői vélemény")
    #   due on the Sunday that ends the 6-week probe: inside
    inv("issued", E01, "2026-06-05", "2026-07-20", "HUF", 175000, "Szakértői vélemény")
    #   due the Monday after: outside the 6-week probe, inside the longer ones
    inv("issued", E12, "2026-05-30", "2026-06-20", "HUF", 95000, "Előkészítő felmérés",
        "2026-06-02")
    #   paid early, due inside the window: no item

    _number_invoices(b.invoices)
    probes = {
        "forecast": [{"id": "F1", "from": "2026-06-10", "weeks": 6},
                     {"id": "F2", "from": "2026-06-24", "weeks": 8},
                     {"id": "F3", "from": "2026-06-10", "weeks": 52}],
        "gaps": [{"id": "G1", "from": "2026-06-10", "weeks": 6, "forecast": "F1"},
                 {"id": "G2", "from": "2026-06-10", "weeks": 52, "forecast": "F3"}],
    }
    return _write_dataset(out, b, as_of, date(2024, 12, 10), rate, probes, None, rng,
                          dataset="edge", seed=None, meta_extra={"roles": {}},
                          fixed_balance=800_000)


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    g = ap.add_mutually_exclusive_group(required=True)
    g.add_argument("--seed", type=int)
    g.add_argument("--edge", action="store_true", help="write the hand-built edge-case set")
    ap.add_argument("--out", required=True, type=Path)
    args = ap.parse_args(argv)
    meta = build_edge(args.out) if args.edge else generate(args.seed, args.out)
    print(json.dumps({"dataset": meta["dataset"], "as_of": meta["as_of"],
                      "opening_balance": meta["opening_balance"], "counts": meta["counts"],
                      "default_forecast_negative_weeks": meta["default_forecast_negative_weeks"]},
                     ensure_ascii=False))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
