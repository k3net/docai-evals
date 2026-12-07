#!/usr/bin/env python3
"""Input generator for T2 (purchase document reconciliation).

    python3 generator.py --seed N --out DIR

writes

    DIR/input/docs/*.txt            about 30 Hungarian plain-text documents (this directory is /work/input)
    DIR/input/matches.schema.json   copy of the output schema
    DIR/key/key.json                answer key: matches, planted discrepancies, traps, allowed observations

DIR/key is never mounted in the sandbox. Standard library only. The output is byte-identical for a given
seed and GENERATOR_VERSION on CPython 3.12 (random.Random with an int seed, no hashing of str, no clock).

Everything is fictional: company names, people, street addresses and amounts are invented. Tax numbers
and bank account numbers are randomly generated with a valid checksum; any match with a real taxpayer or
account is coincidental. Town names, postcodes and bank sort codes are real so that the documents look
like Hungarian documents.

What every seed contains (see grading.md for the reasoning):
  - one buyer, four suppliers with four different document layouts (styles A-D), one framework contract
    with a price list and a price tolerance for one of the suppliers;
  - 10 purchase-order chains, each with its own role: q_over, q_short, price_bad, no_dn, dup, wrong_tax
    (the six planted discrepancies), split, price_near (the two traps), clean, uninvoiced;
  - 10 purchase orders, 10 delivery notes, 10 invoice files (9 invoices, one of them in two files),
    one contract: 31 documents.
Nothing else is wrong in the data. True but unplanted facts that cannot be avoided are listed in the key
as allowed observations.
"""
from __future__ import annotations

import argparse
import datetime as dt
import json
import random
import shutil
import sys
from dataclasses import dataclass, field
from decimal import ROUND_HALF_UP, Decimal
from pathlib import Path

TASK_ID = "t2-document-reconciliation"
GENERATOR_VERSION = "0.1"
HERE = Path(__file__).resolve().parent
SCHEMA_FILE = HERE / "matches.schema.json"

YEAR, MONTH = 2026, 11
VAT_PCT = 27
HOLIDAYS = {dt.date(2026, 10, 23), dt.date(2026, 11, 1)}
DATE_FMT = {"A": "iso", "B": "dot", "C": "long", "D": "spaced"}
HU_MONTHS = ["január", "február", "március", "április", "május", "június", "július", "augusztus",
             "szeptember", "október", "november", "december"]
DAY = dt.timedelta(days=1)

# ----------------------------------------------------------------------------------- identifiers

TAX_WEIGHTS = (9, 7, 3, 1, 9, 7, 3)


def tax_check_digit(first7: str) -> int:
    s = sum(int(c) * w for c, w in zip(first7, TAX_WEIGHTS))
    return (10 - s % 10) % 10


def tax_checksum_ok(tax: str) -> bool:
    base = tax[:8]
    return base.isdigit() and tax_check_digit(base[:7]) == int(base[7])


def giro_check_digit(digits: str) -> int:
    weights = (9, 7, 3, 1)
    s = sum(int(c) * weights[i % 4] for i, c in enumerate(digits))
    return (10 - s % 10) % 10


def rhu(x: Decimal) -> int:
    """Round half up to an integer (Hungarian forint rounding)."""
    return int(x.quantize(Decimal(1), rounding=ROUND_HALF_UP))


# ------------------------------------------------------------------------------------ world data

# (postcode, town, tax-authority county code, court code for the company registration number)
CITIES = [
    ("6000", "Kecskemét", "03", "03"), ("6724", "Szeged", "06", "06"), ("4031", "Debrecen", "09", "09"),
    ("9027", "Győr", "08", "08"), ("8000", "Székesfehérvár", "07", "07"), ("3527", "Miskolc", "05", "05"),
    ("7630", "Pécs", "02", "02"), ("4400", "Nyíregyháza", "15", "15"), ("5000", "Szolnok", "16", "16"),
    ("8200", "Veszprém", "19", "19"), ("3300", "Eger", "10", "10"), ("8900", "Zalaegerszeg", "20", "20"),
    ("2800", "Tatabánya", "11", "11"), ("7400", "Kaposvár", "14", "14"), ("5600", "Békéscsaba", "04", "04"),
    ("1138", "Budapest", "41", "01"), ("1097", "Budapest", "42", "01"), ("1117", "Budapest", "43", "01"),
    ("2040", "Budaörs", "13", "13"), ("9700", "Szombathely", "18", "18"), ("7100", "Szekszárd", "17", "17"),
]
STREETS = ["Szélmalom utca", "Kender utca", "Fűzfa sor", "Raktár utca", "Mérleg köz", "Napraforgó utca",
           "Iparos utca", "Kőfaragó utca", "Hajnal utca", "Szövő utca", "Malomárok utca", "Takács utca",
           "Bodnár utca", "Esztergályos utca", "Lakatos köz", "Kerékgyártó utca", "Fazekas sor",
           "Cserepes utca", "Kosárfonó utca", "Gyöngyvirág utca"]
SITE_STREETS = ["Ipari park", "Gyártelep utca", "Logisztikai park", "Ipartelepi út"]
GATES = ["B kapu (anyagraktár)", "2. számú raktár", "központi raktár, 3-as rámpa", "C épület, áruátvétel"]
SURNAMES = ["Nagy", "Kovács", "Tóth", "Szabó", "Horváth", "Varga", "Kiss", "Molnár", "Németh", "Farkas",
            "Balogh", "Papp", "Takács", "Juhász", "Mészáros", "Simon", "Rácz", "Fekete", "Szilágyi",
            "Török", "Fehér", "Gál", "Kocsis", "Pintér", "Vass", "Bodnár", "Hegedűs", "Lukács"]
GIVEN = ["Éva", "Judit", "Katalin", "Zsuzsanna", "Andrea", "Gábor", "László", "Péter", "Tamás", "Zoltán",
         "Attila", "Krisztina", "Balázs", "Ágnes", "Erika", "Csaba", "Norbert", "Viktória", "Eszter",
         "Róbert", "Ildikó", "Mónika", "Sándor", "Gergely", "Anita", "Ferenc"]
BUYER_NAMES = [("Ezüsthíd Gépgyártó Kft.", "09"), ("Sólyomkő Fémszerkezet Zrt.", "10"),
               ("Tölgyliget Acélszerkezet Kft.", "09"), ("Nádasköz Agrogépgyártó Kft.", "09"),
               ("Ködmönvölgy Gépipari Kft.", "09"), ("Fecskepart Járműalkatrész Kft.", "09")]
SUPPLIER_PREFIXES = ["Berkenye", "Kökény", "Somfa", "Gyertyános", "Bükköny", "Fehérnyár", "Vadkörte",
                     "Zsurló", "Csillagfürt", "Kőrisfa", "Gólyahír", "Pimpó", "Nádirigó", "Tarkabab"]
BANK_CODES = ["101", "104", "107", "108", "109", "116", "117", "120"]


@dataclass(frozen=True)
class Item:
    code: str
    name: str
    unit: str
    plo: int      # price range, fillér (1/100 Ft)
    phi: int
    pstep: int    # price granularity, fillér
    qlo: int
    qhi: int
    qstep: int


def _items(rows):
    return [Item(*r) for r in rows]


# Prices below 100 Ft carry fillér and are only ordered in multiples of 100 pieces, so every line value
# is a whole forint.
CATALOG = {
    "kotoelem": ("Kötéstechnika Kft.", "K", "09", _items([
        ("HCS-M8-40", "Hatlapfejű csavar M8x40, 8.8, horganyzott", "db", 1600, 2400, 10, 500, 3000, 100),
        ("HCS-M12-60", "Hatlapfejű csavar M12x60, 8.8, horganyzott", "db", 5200, 7800, 10, 200, 1500, 100),
        ("ANY-M8", "Hatlapú anya M8, horganyzott", "db", 450, 800, 10, 2000, 8000, 100),
        ("ALT-M8", "Alátét M8, DIN 125, horganyzott", "db", 220, 400, 10, 3000, 12000, 100),
        ("MSZ-M10", "Menetes szár M10x1000 mm, horganyzott", "db", 42000, 69000, 100, 10, 80, 5),
        ("BHG-M10", "Beütőhorgony M10, acél", "db", 5800, 9600, 10, 200, 1000, 100),
        ("ONC-4219", "Önmetsző csavar 4,2x19, fúróhegyes", "db", 650, 1100, 10, 1000, 5000, 100),
        ("SFC-M6-30", "Süllyesztett fejű csavar M6x30, A2 rozsdamentes", "db", 2200, 3400, 10, 500, 2000, 100),
    ])),
    "munkavedelem": ("Munkavédelmi Kft.", "M", "09", _items([
        ("NK-L100", "Nitril védőkesztyű, L méret, 100 db/doboz", "doboz", 290000, 380000, 5000, 10, 60, 5),
        ("MK-09", "Mártott munkavédelmi kesztyű, 9-es méret", "pár", 38000, 62000, 1000, 50, 300, 10),
        ("VSZ-01", "Védőszemüveg, víztiszta, karcálló bevonattal", "db", 95000, 160000, 1000, 10, 80, 5),
        ("FT-30", "Fültok, SNR 30 dB", "db", 260000, 420000, 5000, 5, 40, 5),
        ("LM-XL", "Láthatósági mellény, sárga, XL", "db", 85000, 140000, 1000, 20, 120, 10),
        ("BK-S3-43", "Munkavédelmi bakancs S3, 43-as méret", "pár", 1450000, 1950000, 10000, 2, 12, 1),
        ("FFP2-SZN", "FFP2 légzésvédő maszk, szelep nélkül", "db", 24000, 39000, 100, 50, 400, 50),
        ("SIS-F", "Ipari védősisak, fehér, racsnis", "db", 190000, 280000, 5000, 5, 40, 5),
    ])),
    "kenoanyag": ("Kenőanyag Kft.", "O", "09", _items([
        ("HO-46-20", "Hidraulikaolaj HLP 46, 20 l kanna", "kanna", 1850000, 2650000, 10000, 2, 12, 1),
        ("KZS-400", "Lítiumbázisú kenőzsír, 400 g patron", "db", 115000, 190000, 1000, 10, 60, 5),
        ("ZSO-5", "Ipari zsíroldó koncentrátum, 5 l", "kanna", 440000, 690000, 5000, 4, 30, 2),
        ("VHF-20", "Vágó-hűtő folyadék koncentrátum, 20 l", "kanna", 2150000, 2950000, 10000, 2, 8, 1),
        ("KS-400", "Kenő- és korrózióvédő spray, 400 ml", "db", 135000, 215000, 1000, 12, 96, 12),
        ("OFG-20", "Olajfelszívó granulátum, 20 kg/zsák", "zsák", 540000, 790000, 5000, 5, 40, 5),
        ("KMP-10", "Kézmosó paszta, 10 l vödör", "vödör", 590000, 880000, 5000, 2, 20, 1),
        ("HMO-220", "Hajtóműolaj CLP 220, 20 l kanna", "kanna", 2450000, 3250000, 10000, 2, 6, 1),
    ])),
    "villamos": ("Villamossági Nagykereskedés Kft.", "V", "09", _items([
        ("VEZ-25K", "Sodrott vezeték H07V-K 2,5 mm2, kék", "m", 11800, 18900, 100, 100, 600, 50),
        ("NYM-315", "Kábel NYM-J 3x1,5 mm2", "m", 27500, 42000, 100, 50, 400, 50),
        ("KM-C16", "Kismegszakító C16, 1 pólusú", "db", 139000, 219000, 1000, 5, 40, 5),
        ("LED-T8-120", "LED fénycső T8, 120 cm, 18 W, 4000 K", "db", 159000, 259000, 1000, 10, 80, 10),
        ("GCS-20", "Gégecső 20 mm, szürke", "m", 6800, 11800, 100, 100, 500, 50),
        ("KD-IP65", "Kötődoboz IP65, 100x100x50 mm", "db", 89000, 149000, 1000, 10, 60, 5),
        ("GYK-3P", "Rugós gyorskötő, 3 pólusú", "db", 8800, 14800, 100, 100, 1000, 50),
        ("ID-16A5", "Ipari dugalj 16 A, 5 pólusú, falon kívüli", "db", 279000, 419000, 1000, 2, 20, 1),
    ])),
    "hegesztes": ("Hegesztéstechnika Bt.", "H", "06", _items([
        ("VK-125-1", "Vágókorong 125x1,0 mm, inox", "db", 21500, 37500, 100, 50, 500, 25),
        ("TK-125-6", "Tisztítókorong 125x6,0 mm", "db", 44000, 69000, 100, 25, 200, 25),
        ("ELK-25-5", "Bevont hegesztőelektróda 2,5 mm, 5 kg/csomag", "csomag", 890000, 1290000, 5000, 2, 20, 1),
        ("HH-10-15", "Hegesztőhuzal G3Si1, 1,0 mm, 15 kg/tekercs", "tekercs", 2750000, 3750000, 10000, 2, 8, 1),
        ("LCS-125-60", "Lamellás csiszolótányér 125 mm, P60", "db", 59000, 94000, 100, 20, 200, 10),
        ("HPS-01", "Hegesztőpajzs, önsötétedő, DIN 9-13", "db", 1390000, 2190000, 10000, 2, 6, 1),
        ("HKY-35", "Hegesztőkesztyű, marhabőr, 35 cm", "pár", 145000, 235000, 1000, 10, 60, 5),
        ("FGS-400", "Fröccsgátló spray, 400 ml", "db", 129000, 199000, 1000, 12, 72, 12),
    ])),
    "csomagolas": ("Csomagolástechnika Zrt.", "C", "10", _items([
        ("SF-23-500", "Sztreccsfólia 23 mikron, 500 mm, kézi", "tekercs", 255000, 355000, 1000, 12, 96, 6),
        ("RL-1208", "Fa raklap 1200x800 mm, egyutas", "db", 290000, 440000, 5000, 10, 80, 5),
        ("HK-644", "Hullámkarton doboz 600x400x400 mm, 5 rétegű", "db", 37500, 59500, 100, 50, 500, 25),
        ("CSZ-48", "Csomagolószalag, barna, 48 mm x 66 m", "tekercs", 27500, 44500, 100, 36, 360, 36),
        ("LPF-100", "Légpárnás fólia 1 m x 100 m", "tekercs", 640000, 940000, 5000, 2, 20, 1),
        ("EV-35", "Élvédő sarok, karton, 35x35x1000 mm", "db", 6800, 11800, 100, 100, 1000, 50),
        ("PSZ-16", "PP pántszalag 16 mm, 1500 m/tekercs", "tekercs", 590000, 840000, 5000, 2, 16, 1),
        ("HGZ-120", "Hulladékgyűjtő zsák 120 l, 25 db/tekercs", "tekercs", 69000, 109000, 1000, 10, 80, 10),
    ])),
}

ROLES_DISCREPANCY = ["q_over", "q_short", "price_bad", "no_dn", "dup", "wrong_tax"]
ROLES_OTHER = ["split", "price_near", "clean", "uninvoiced"]


# ------------------------------------------------------------------------------------- model

@dataclass
class Company:
    name: str
    postcode: str
    city: str
    street: str
    tax: str
    reg_no: str
    rep: str
    bank: str = ""

    @property
    def address(self) -> str:
        return f"{self.postcode} {self.city}, {self.street}"


@dataclass
class Supplier:
    company: Company
    category: str
    style: str
    code: str
    catalog: list
    prices: dict
    pay_days: int
    is_contract: bool
    dispatcher: str
    driver: str


@dataclass(frozen=True)
class Line:
    item: Item
    qty: int
    price: int  # fillér

    @property
    def net(self) -> int:  # fillér, always a whole forint
        return self.qty * self.price


@dataclass
class DeliveryNote:
    date: dt.date
    lines: list
    phantom: bool = False   # referenced on an invoice, but not among the documents
    seq: int = 0
    number: str = ""
    file: str = ""
    receiver: str = ""


@dataclass
class Chain:
    role: str
    supplier: Supplier
    po_lines: list
    po_date: dt.date
    deadline: dt.date
    dns: list
    inv_lines: list | None
    fulfil_date: dt.date | None
    inv_date: dt.date | None
    special: dict = field(default_factory=dict)
    po_seq: int = 0
    po_number: str = ""
    po_file: str = ""
    inv_seq: int = 0
    inv_number: str = ""
    inv_files: list = field(default_factory=list)
    buyer_tax_on_invoice: str = ""

    @property
    def due_date(self) -> dt.date:
        return self.inv_date + dt.timedelta(days=self.supplier.pay_days)

    @property
    def real_dns(self) -> list:
        return [d for d in self.dns if not d.phantom]


@dataclass
class World:
    buyer: Company
    site: str
    purchaser: str
    approver: str
    receivers: list
    suppliers: list
    contract_supplier: Supplier
    contract_number: str
    contract_date: dt.date
    tolerance_pct: int


# ------------------------------------------------------------------------------------ formatting

def group(n: int, sep: str) -> str:
    s = str(n)
    parts = []
    while len(s) > 3:
        parts.insert(0, s[-3:])
        s = s[:-3]
    parts.insert(0, s)
    return sep.join(parts)


def money(fill: int, fmt: str) -> str:
    """Amount in fillér to text. fmt: space | dot | huf | plain | bare (plain without currency)."""
    whole, frac = divmod(fill, 100)
    if fmt == "space":
        return group(whole, " ") + (f",{frac:02d}" if frac else "") + " Ft"
    if fmt == "dot":
        return group(whole, ".") + (f",{frac:02d}" if frac else ",-") + " Ft"
    if fmt == "huf":
        return group(whole, " ") + f",{frac:02d} HUF"
    if fmt == "plain":
        return str(whole) + (f",{frac:02d}" if frac else "") + " Ft"
    if fmt == "bare":
        return str(whole) + (f",{frac:02d}" if frac else "")
    raise ValueError(fmt)


def qty(q: int, fmt: str) -> str:
    return {"space": group(q, " "), "dot": group(q, "."), "plain": str(q)}[fmt]


def date_fmt(d: dt.date, fmt: str) -> str:
    if fmt == "iso":
        return d.isoformat()
    if fmt == "dot":
        return f"{d.year}.{d.month:02d}.{d.day:02d}."
    if fmt == "long":
        return f"{d.year}. {HU_MONTHS[d.month - 1]} {d.day}."
    if fmt == "spaced":
        return f"{d.year}. {d.month:02d}. {d.day:02d}."
    raise ValueError(fmt)


_ONES = ["", "egy", "kettő", "három", "négy", "öt", "hat", "hét", "nyolc", "kilenc"]
_ONES_PRE = ["", "egy", "két", "három", "négy", "öt", "hat", "hét", "nyolc", "kilenc"]
_TENS = {1: ("tíz", "tizen"), 2: ("húsz", "huszon"), 3: ("harminc",) * 2, 4: ("negyven",) * 2,
         5: ("ötven",) * 2, 6: ("hatvan",) * 2, 7: ("hetven",) * 2, 8: ("nyolcvan",) * 2,
         9: ("kilencven",) * 2}


def hu_words(n: int) -> str:
    """Whole number in Hungarian words, invoice style ("egyszázhatvanötezer-egyszáz")."""
    if n == 0:
        return "nulla"
    groups, i, m = [], 0, n
    while m:
        m, g = divmod(m, 1000)
        groups.append((g, i))
        i += 1
    mags = ["", "ezer", "millió", "milliárd"]
    parts = []
    for g, i in reversed(groups):
        if not g:
            continue
        h, rest = divmod(g, 100)
        t, o = divmod(rest, 10)
        w = ""
        if h:
            w += _ONES_PRE[h] + "száz"
        if t:
            w += _TENS[t][0] if o == 0 else _TENS[t][1]
        if o:
            w += (_ONES_PRE if i > 0 else _ONES)[o]
        parts.append(w + mags[i])
    return ("-" if n > 2000 else "").join(parts)


def fixed_table(headers, rows, aligns, rule="-"):
    widths = [max(len(h), *(len(r[i]) for r in rows)) for i, h in enumerate(headers)]

    def fmt(cells):
        out = [c.ljust(w) if a == "l" else c.rjust(w) for c, w, a in zip(cells, widths, aligns)]
        return "  ".join(out).rstrip()

    total = sum(widths) + 2 * (len(widths) - 1)
    lines = [rule * total, fmt(headers), rule * total] if rule else [fmt(headers)]
    lines += [fmt(r) for r in rows]
    if rule:
        lines.append(rule * total)
    return lines


def pipe_table(headers, rows):
    out = ["| " + " | ".join(headers) + " |", "|" + "|".join("---" for _ in headers) + "|"]
    out += ["| " + " | ".join(r) + " |" for r in rows]
    return out


# ------------------------------------------------------------------------------------ helpers

def biz_days(a: dt.date, b: dt.date) -> list:
    out, d = [], a
    while d <= b:
        if d.weekday() < 5 and d not in HOLIDAYS:
            out.append(d)
        d += DAY
    return out


def make_tax(rng: random.Random, county: str, used: set) -> str:
    while True:
        first7 = rng.choice("123") + "".join(rng.choice("0123456789") for _ in range(6))
        base = first7 + str(tax_check_digit(first7))
        if base not in used:
            used.add(base)
            return f"{base}-2-{county}"


def make_bank(rng: random.Random) -> str:
    b1 = rng.choice(BANK_CODES) + "".join(rng.choice("0123456789") for _ in range(4))
    b1 += str(giro_check_digit(b1))
    rest = "".join(rng.choice("0123456789") for _ in range(15))
    rest += str(giro_check_digit(rest))
    return f"{b1}-{rest[:8]}-{rest[8:]}"


def wrong_tax_number(rng: random.Random, tax: str, used: set) -> str:
    """The buyer's tax number with two adjacent digits of the 8-digit base transposed (a typing error)."""
    base = tax[:8]
    positions = [i for i in range(7) if base[i] != base[i + 1]]
    rng.shuffle(positions)
    for i in positions:
        new = base[:i] + base[i + 1] + base[i] + base[i + 2:]
        if new not in used:
            return new + tax[8:]
    raise RuntimeError("no transposition possible")


def draw_qty(rng: random.Random, it: Item) -> int:
    lo = -(-it.qlo // it.qstep)
    return rng.randint(lo, it.qhi // it.qstep) * it.qstep


def draw_delta(rng: random.Random, q: int, step: int, cap: int | None = None) -> int:
    d = max(step, round(q * rng.uniform(0.08, 0.22) / step) * step)
    if cap is not None:
        d = min(d, cap)
    return d


def deviate(rng: random.Random, price: int, lo: float, hi: float, gran: int, ok) -> int:
    for _ in range(500):
        p = rhu(Decimal(price) * Decimal(1 + rng.uniform(lo, hi)) / gran) * gran
        if ok((p - price) / price):
            return p
    raise RuntimeError("could not place price deviation")


# ------------------------------------------------------------------------------------ world

def person(rng: random.Random, used: set) -> str:
    while True:
        n = f"{rng.choice(SURNAMES)} {rng.choice(GIVEN)}"
        if n not in used:
            used.add(n)
            return n


def make_world(rng: random.Random) -> World:
    used_tax, used_people = set(), set()
    places = rng.sample(CITIES, 5)
    streets = rng.sample(STREETS, 5)
    bname, bform = rng.choice(BUYER_NAMES)
    pc, town, county, court = places[0]
    buyer = Company(bname, pc, town, f"{streets[0]} {rng.randint(2, 60)}.", make_tax(rng, county, used_tax),
                    f"{court}-{bform}-{rng.randint(100000, 999999):06d}", person(rng, used_people))
    site = f"{pc} {town}, {rng.choice(SITE_STREETS)} {rng.randint(3, 40)}., {rng.choice(GATES)}"

    categories = rng.sample(sorted(CATALOG), 4)
    styles = ["A", "B", "C", "D"]
    rng.shuffle(styles)
    prefixes = rng.sample(SUPPLIER_PREFIXES, 4)
    contract_idx = rng.randrange(4)
    suppliers = []
    for i in range(4):
        suffix, letter, form, catalog = CATALOG[categories[i]]
        pc, town, county, court = places[i + 1]
        comp = Company(f"{prefixes[i]} {suffix}", pc, town, f"{streets[i + 1]} {rng.randint(1, 90)}.",
                       make_tax(rng, county, used_tax), f"{court}-{form}-{rng.randint(100000, 999999):06d}",
                       person(rng, used_people), make_bank(rng))
        prices = {}
        for it in catalog:
            p = rng.randint(it.plo, it.phi)
            prices[it.code] = max(it.pstep, rhu(Decimal(p) / it.pstep) * it.pstep)
        suppliers.append(Supplier(comp, categories[i], styles[i], prefixes[i][0] + letter, list(catalog), prices,
                                  30 if i == contract_idx else rng.choice([15, 30, 45]), i == contract_idx,
                                  person(rng, used_people), person(rng, used_people)))
    return World(buyer, site, person(rng, used_people), person(rng, used_people),
                 [person(rng, used_people), person(rng, used_people)], suppliers, suppliers[contract_idx],
                 f"KSZ-{YEAR - 1}/{rng.randint(3, 28):02d}", dt.date(YEAR - 1, 12, rng.choice([10, 11, 15, 16, 17])),
                 rng.choice([2, 3]))


def assign_roles(rng: random.Random, world: World) -> list:
    """(supplier, role) pairs. The contract supplier carries both price situations."""
    others = [r for r in ROLES_DISCREPANCY + ROLES_OTHER if r not in ("price_bad", "price_near")]
    rng.shuffle(others)
    extra = rng.choice([1, 2])
    by_supplier = {id(world.contract_supplier): ["price_bad", "price_near"] + others[:extra]}
    rest = others[extra:]
    non_contract = [s for s in world.suppliers if not s.is_contract]
    for s in non_contract:
        by_supplier[id(s)] = [rest.pop(), rest.pop()]
    while rest:
        by_supplier[id(rng.choice(non_contract))].append(rest.pop())
    pairs = []
    for s in world.suppliers:
        roles = by_supplier[id(s)]
        rng.shuffle(roles)
        pairs += [(s, r) for r in roles]
    return pairs


def item_groups(rng: random.Random, supplier: Supplier, n_chains: int) -> list:
    """Disjoint item sets per chain within one supplier, so that every match is derivable from item codes."""
    catalog = list(supplier.catalog)
    rng.shuffle(catalog)
    counts = [rng.choices([1, 2, 3], [3, 4, 2])[0] for _ in range(n_chains)]
    while sum(counts) > len(catalog):
        counts[counts.index(max(counts))] -= 1
    out, k = [], 0
    for c in counts:
        out.append(catalog[k:k + c])
        k += c
    return out


def make_chain(rng: random.Random, world: World, s: Supplier, role: str, items: list) -> Chain:
    tol = world.tolerance_pct / 100
    nov2, nov30 = dt.date(YEAR, MONTH, 2), dt.date(YEAR, MONTH, 30)
    for _ in range(2000):
        po_lines = [Line(it, draw_qty(rng, it), s.prices[it.code]) for it in items]
        if sum(l.net for l in po_lines) < 1_500_000:  # at least 15 000 Ft per order
            continue
        # ---- dates
        if role == "uninvoiced":
            dn1 = rng.choice(biz_days(dt.date(YEAR, MONTH, 23), dt.date(YEAR, MONTH, 27)))
            po_date = rng.choice(biz_days(dn1 - 14 * DAY, dn1 - 4 * DAY))
            deadline = po_date + rng.randint(7, 14) * DAY
            if deadline < dn1:
                continue
        else:
            po_date = rng.choice(biz_days(dt.date(YEAR, MONTH - 1, 19), dt.date(YEAR, MONTH, 13)))
            deadline = po_date + rng.randint(7, 14) * DAY
            opts = biz_days(max(po_date + 2 * DAY, nov2), min(deadline, dt.date(YEAR, MONTH, 20)))
            if not opts:
                continue
            dn1 = rng.choice(opts)
        dn2 = None
        if role == "split":
            opts = biz_days(dn1 + DAY, min(dn1 + 4 * DAY, deadline, dt.date(YEAR, MONTH, 24)))
            if not opts:
                continue
            dn2 = rng.choice(opts)
        last = dn2 or dn1
        inv_date = None if role == "uninvoiced" else rng.choice(biz_days(last, min(last + 5 * DAY, nov30)))

        # ---- role-specific content
        dns = [DeliveryNote(dn1, list(po_lines))]
        inv_lines = list(po_lines)
        special = {}
        idx = list(range(len(po_lines)))
        rng.shuffle(idx)
        if role == "q_over":
            i = idx[0]
            l = po_lines[i]
            d = draw_delta(rng, l.qty, l.item.qstep)
            inv_lines[i] = Line(l.item, l.qty + d, l.price)
            special = {"line": i, "delta": d}
        elif role == "q_short":
            cand = [i for i in idx if po_lines[i].qty >= 2 * po_lines[i].item.qstep]
            if not cand:
                continue
            i = cand[0]
            l = po_lines[i]
            d = draw_delta(rng, l.qty, l.item.qstep, cap=l.qty - l.item.qstep)
            dns[0].lines[i] = Line(l.item, l.qty - d, l.price)
            special = {"line": i, "delta": d}
        elif role == "price_bad":
            i = idx[0]
            l = po_lines[i]
            gran = l.item.pstep
            p = deviate(rng, l.price, 2.5 * tol, 5 * tol, gran, lambda r: r >= 2 * tol)
            inv_lines[i] = Line(l.item, l.qty, p)
            special = {"line": i}
        elif role == "price_near":
            i = idx[0]
            l = po_lines[i]
            gran = 1 if l.item.pstep < 100 else 100
            p = deviate(rng, l.price, 0.3 * tol, 0.7 * tol, gran, lambda r: 0.15 * tol <= r <= 0.8 * tol)
            inv_lines[i] = Line(l.item, l.qty, p)
            special = {"line": i}
        elif role == "split":
            cand = [i for i in idx if po_lines[i].qty >= 2 * po_lines[i].item.qstep]
            if not cand:
                continue
            i = max(cand, key=lambda j: po_lines[j].qty // po_lines[j].item.qstep)
            l = po_lines[i]
            step = l.item.qstep
            q1 = round(l.qty * rng.uniform(0.4, 0.7) / step) * step
            q1 = min(max(q1, step), l.qty - step)
            dns[0].lines[i] = Line(l.item, q1, l.price)
            dns.append(DeliveryNote(dn2, [Line(l.item, l.qty - q1, l.price)]))
            special = {"line": i, "first": q1, "second": l.qty - q1}
        elif role == "no_dn":
            dns = [DeliveryNote(dn1, list(po_lines), phantom=True)] if s.style in ("A", "B") else []
        elif role == "uninvoiced":
            inv_lines = None

        if any(l.net % 100 for l in po_lines + (inv_lines or [])):
            continue
        if inv_lines is not None:
            nets = [l.net // 100 for l in inv_lines]
            line_vat = [rhu(Decimal(n * VAT_PCT) / 100) for n in nets]
            if sum(line_vat) != rhu(Decimal(sum(nets) * VAT_PCT) / 100):
                continue
        return Chain(role, s, po_lines, po_date, deadline, dns, inv_lines,
                     None if role == "uninvoiced" else last, inv_date, special)
    raise RuntimeError(f"could not build chain {role}")


def fmt_dn_number(style: str, n: int) -> str:
    return {"A": f"SZL-{YEAR % 100}-{n:05d}", "B": f"{YEAR}/SZ-{n:04d}", "C": f"{n:04d}/{YEAR}",
            "D": f"SZJ/{YEAR % 100}/{n:04d}"}[style]


def fmt_inv_number(style: str, code: str, n: int) -> str:
    return {"A": f"{code}-{YEAR}/{n:04d}", "B": f"{code}/{YEAR}/{n:05d}", "C": f"{code}-{YEAR}-{n:06d}",
            "D": f"{code}{YEAR % 100}-{n:05d}"}[style]


def assign_numbers(rng: random.Random, chains: list) -> None:
    order = sorted(range(len(chains)), key=lambda i: (chains[i].po_date, i))
    n = rng.randint(118, 342)
    for i in order:
        n += rng.randint(1, 7)
        chains[i].po_seq = n
        chains[i].po_number = f"MR-{YEAR}/{n:04d}"
    suppliers = []
    for c in chains:
        if c.supplier not in suppliers:
            suppliers.append(c.supplier)
    for s in suppliers:
        mine = [c for c in chains if c.supplier is s]
        dns = sorted([(d.date, k, j) for k, c in enumerate(mine) for j, d in enumerate(c.dns)])
        n = rng.randint(200, 900)
        for _, k, j in dns:
            n += rng.randint(2, 14)
            mine[k].dns[j].seq = n
            mine[k].dns[j].number = fmt_dn_number(s.style, n)
        invs = sorted([(c.inv_date, k) for k, c in enumerate(mine) if c.inv_lines is not None])
        n = rng.randint(300, 1800)
        for _, k in invs:
            n += rng.randint(3, 25)
            mine[k].inv_seq = n
            mine[k].inv_number = fmt_inv_number(s.style, s.code, n)


# ------------------------------------------------------------------------------------ rendering

def party_block(label: str, comp: Company, tax: str | None, bank: bool = False, indent: str = "    ") -> list:
    out = [f"{label}", f"{indent}{comp.name}", f"{indent}{comp.address}"]
    if tax:
        out.append(f"{indent}Adószám: {tax}")
    if bank:
        out.append(f"{indent}Bankszámlaszám: {comp.bank}")
    return out


def render_po(w: World, c: Chain) -> str:
    s = c.supplier
    L = ["MEGRENDELÉS", "", f"Megrendelés száma: {c.po_number}", f"Kelt: {date_fmt(c.po_date, 'dot')}"]
    if s.is_contract:
        L.append(f"Hivatkozás: {w.contract_number} sz. keretszerződés")
    L.append("")
    L += party_block("Megrendelő:", w.buyer, w.buyer.tax) + [""]
    L += party_block("Szállító:", s.company, s.company.tax) + [""]
    L += [f"Szállítási cím: {w.site}", f"Szállítási határidő: {date_fmt(c.deadline, 'dot')}",
          f"Fizetési feltétel: átutalás, a számla keltétől számított {s.pay_days} nap", ""]
    rows = [[f"{i + 1}.", l.item.code, l.item.name, qty(l.qty, "space"), l.item.unit, money(l.price, "space"),
             money(l.net, "space")] for i, l in enumerate(c.po_lines)]
    L += fixed_table(["Ssz.", "Cikkszám", "Megnevezés", "Mennyiség", "ME", "Nettó egységár", "Nettó érték"],
                     rows, "lllrlrr")
    total = sum(l.net for l in c.po_lines)
    L += ["", f"Nettó összesen: {money(total, 'space')}", "Az árak az általános forgalmi adót nem tartalmazzák.",
          "", f"Kiállította: {w.purchaser}, beszerzési referens", f"Jóváhagyta: {w.approver}, beszerzési vezető"]
    return "\n".join(L) + "\n"


def po_ref(style: str, c: Chain) -> str:
    if style == "B":
        return f"{c.po_seq}/{YEAR}"
    if style == "D":
        return f"MR {YEAR}/{c.po_seq}"
    return c.po_number


def render_dn(w: World, c: Chain, d: DeliveryNote) -> str:
    s, b = c.supplier, w.buyer
    st = s.style
    if st == "A":
        L = ["SZÁLLÍTÓLEVÉL", f"Sorszám: {d.number}", f"Kelt: {date_fmt(d.date, 'iso')}", ""]
        L += party_block("Feladó:", s.company, s.company.tax, indent="  ") + [""]
        L += party_block("Címzett:", b, None, indent="  ") + [""]
        L += [f"Szállítási cím: {w.site}", f"Megrendelés száma: {po_ref('A', c)}", ""]
        rows = [[f"{i + 1}", l.item.code, l.item.name, qty(l.qty, "space"), l.item.unit] for i, l in enumerate(d.lines)]
        L += pipe_table(["Ssz.", "Cikkszám", "Megnevezés", "Mennyiség", "ME"], rows)
        L += ["", f"Kiadta: {s.dispatcher}", f"Átvette: {d.receiver}, {date_fmt(d.date, 'iso')}"]
    elif st == "B":
        L = ["SZÁLLÍTÓLEVÉL".center(70).rstrip(), "", f"Szállítólevél száma: {d.number}",
             f"Kelte: {date_fmt(d.date, 'dot')}", ""]
        L += [f"Szállító:   {s.company.name}", f"            {s.company.address}",
              f"            Adószám: {s.company.tax}", f"Megrendelő: {b.name}", f"Lerakodási hely: {w.site}",
              f"Vevői rendelésszám: {po_ref('B', c)}", ""]
        rows = [[f"{i + 1}", l.item.code, l.item.name, qty(l.qty, "dot"), l.item.unit] for i, l in enumerate(d.lines)]
        L += fixed_table(["Ssz.", "Cikkszám", "Megnevezés", "Menny.", "Me."], rows, "lllrl")
        L += ["", f"Kiadta: {s.dispatcher} (raktár)", f"Átvette: {d.receiver}"]
    elif st == "C":
        L = ["Szállítólevél", f"Száma: {d.number}", "",
             f"Kibocsátó: {s.company.name} ({s.company.address}; adószám: {s.company.tax})",
             f"Átvevő: {b.name}", f"Kiszállítási cím: {w.site}", f"Kiszállítás napja: {date_fmt(d.date, 'long')}", "",
             "Kiszállított tételek:"]
        for i, l in enumerate(d.lines):
            L += [f"{i + 1}. {l.item.code} – {l.item.name}", f"   Mennyiség: {qty(l.qty, 'space')} {l.item.unit}"]
        L += ["", f"Gépkocsivezető: {s.driver}", f"Az árut átvettem: {d.receiver}"]
    else:
        L = ["SZÁLLÍTÓJEGY", "", f"Szállítójegy száma: {d.number}", f"Szállítás dátuma: {date_fmt(d.date, 'spaced')}",
             f"Rendelésszám: {po_ref('D', c)}", "", f"Szállító: {s.company.name}", f"Cím: {s.company.address}",
             f"Adószám: {s.company.tax}", "", f"Vevő: {b.name}", f"Szállítási cím: {w.site}", ""]
        rows = [[l.item.code, l.item.name, qty(l.qty, "plain"), l.item.unit] for l in d.lines]
        L += fixed_table(["Termékkód", "Megnevezés", "Kiszállított mennyiség", "Egység"], rows, "llrl", rule="=")
        L += ["", f"Átadó: {s.dispatcher}", f"Átvevő: {d.receiver}"]
    return "\n".join(L) + "\n"


def invoice_amounts(lines: list):
    nets = [l.net for l in lines]
    vats = [rhu(Decimal(n * VAT_PCT) / 100 / 100) * 100 for n in nets]
    total_net = sum(nets)
    total_vat = sum(vats)
    return nets, vats, total_net, total_vat, total_net + total_vat


def render_invoice(w: World, c: Chain) -> str:
    s, b = c.supplier, w.buyer
    st = s.style
    nets, vats, tnet, tvat, tgross = invoice_amounts(c.inv_lines)
    btax = c.buyer_tax_on_invoice
    dn_numbers = ", ".join(d.number for d in c.dns)
    if st == "A":
        L = ["SZÁMLA", "", f"Számlaszám: {c.inv_number}", f"Számla kelte: {date_fmt(c.inv_date, 'iso')}",
             f"Teljesítés dátuma: {date_fmt(c.fulfil_date, 'iso')}", f"Fizetési határidő: {date_fmt(c.due_date, 'iso')}",
             "Fizetési mód: átutalás", ""]
        L += party_block("Eladó:", s.company, s.company.tax, bank=True, indent="  ") + [""]
        L += party_block("Vevő:", b, btax, indent="  ") + [""]
        L.append(f"Megrendelés száma: {c.po_number}")
        L.append(f"Szállítólevél: {dn_numbers}")
        if s.is_contract:
            L.append(f"Keretszerződés: {w.contract_number}")
        L.append("")
        rows = [[l.item.code, l.item.name, qty(l.qty, "space"), l.item.unit, money(l.price, "space"),
                 money(n, "space"), f"{VAT_PCT}%", money(v, "space"), money(n + v, "space")]
                for l, n, v in zip(c.inv_lines, nets, vats)]
        L += pipe_table(["Cikkszám", "Megnevezés", "Mennyiség", "ME", "Nettó egységár", "Nettó érték", "ÁFA",
                         "ÁFA összeg", "Bruttó érték"], rows)
        L += ["", f"Nettó összesen: {money(tnet, 'space')}", f"ÁFA összesen ({VAT_PCT}%): {money(tvat, 'space')}",
              f"Bruttó összesen: {money(tgross, 'space')}", "", f"Fizetendő: {money(tgross, 'space')}", "",
              "1/1. oldal"]
    elif st == "B":
        L = ["SZÁMLA" + " " * 44 + f"Sorszám: {c.inv_number}", ""]
        left = ["Szállító:", s.company.name, s.company.address, f"Adószám: {s.company.tax}",
                f"Bankszámlaszám: {s.company.bank}"]
        right = ["Vevő:", b.name, b.address, f"Adószám: {btax}", ""]
        width = max(len(x) for x in left) + 6
        L += [(l.ljust(width) + r).rstrip() for l, r in zip(left, right)]
        L += ["", f"Számla kelte: {date_fmt(c.inv_date, 'dot')}", f"Teljesítés kelte: {date_fmt(c.fulfil_date, 'dot')}",
              f"Fizetési határidő: {date_fmt(c.due_date, 'dot')}", "Fizetés módja: átutalás",
              f"Szállítólevél száma: {dn_numbers}"]
        if s.is_contract:
            L.append(f"Keretszerződés száma: {w.contract_number}")
        L.append("")
        rows = [[l.item.code, l.item.name, qty(l.qty, "dot"), l.item.unit, money(l.price, "dot"), money(n, "dot"),
                 f"{VAT_PCT}%"] for l, n in zip(c.inv_lines, nets)]
        L += fixed_table(["Cikkszám", "Megnevezés", "Menny.", "Me.", "Egységár", "Nettó ár", "ÁFA"], rows, "llrlrrr")
        tot = [["Nettó érték:", money(tnet, "dot")], [f"ÁFA {VAT_PCT}%:", money(tvat, "dot")],
               ["Bruttó érték:", money(tgross, "dot")]]
        L += [""] + fixed_table(["Összesítés", ""], tot, "lr", rule="")[1:]
        L += ["", f"Fizetendő összeg: {money(tgross, 'dot')}", f"Azaz: {hu_words(tgross // 100)} forint"]
    elif st == "C":
        L = ["SZÁMLA", "", f"Sorszám: {c.inv_number}", f"A számla kelte: {date_fmt(c.inv_date, 'long')}",
             f"Teljesítés időpontja: {date_fmt(c.fulfil_date, 'long')}",
             f"Fizetési határidő: {date_fmt(c.due_date, 'long')}", "Fizetés módja: banki átutalás", "",
             f"Kibocsátó: {s.company.name}", f"Székhely: {s.company.address}", f"Adószám: {s.company.tax}",
             f"Bankszámlaszám: {s.company.bank}", "", f"Vevő (a számla befogadója): {b.name}", f"Cím: {b.address}",
             f"Adószám: {btax}", "", f"Az Ön megrendelése: {c.po_number}"]
        if s.is_contract:
            L.append(f"Keretszerződés: {w.contract_number}")
        L += ["", "Tételek:"]
        for i, (l, n) in enumerate(zip(c.inv_lines, nets)):
            L += [f"{i + 1}. {l.item.name} (cikkszám: {l.item.code})",
                  f"   {qty(l.qty, 'space')} {l.item.unit} × {money(l.price, 'huf')} = {money(n, 'huf')} nettó, "
                  f"ÁFA {VAT_PCT}%"]
        L += ["", f"Nettó összesen: {money(tnet, 'huf')}", f"ÁFA {VAT_PCT}%: {money(tvat, 'huf')}",
              f"Bruttó összesen: {money(tgross, 'huf')}", "", "Eredeti példány"]
    else:
        L = ["Számla", "", f"Számla sorszáma: {c.inv_number}", f"Kiállítás dátuma: {date_fmt(c.inv_date, 'spaced')}",
             f"Teljesítés dátuma: {date_fmt(c.fulfil_date, 'spaced')}",
             f"Fizetési határidő: {date_fmt(c.due_date, 'spaced')}", "Fizetési mód: átutalás", "",
             f"Számlakibocsátó: {s.company.name}", f"Cím: {s.company.address}", f"Adószám: {s.company.tax}",
             f"Bankszámla: {s.company.bank}", "", f"Vevő: {b.name}", f"Vevő címe: {b.address}",
             f"Vevő adószáma: {btax}"]
        if s.is_contract:
            L.append(f"Keretszerződés: {w.contract_number}")
        L += ["", "Tételek:",
              "Ssz;Termékkód;Megnevezés;Mennyiség;Egység;Nettó egységár (Ft);Nettó érték (Ft);ÁFA kulcs;"
              "ÁFA érték (Ft);Bruttó érték (Ft)"]
        for i, (l, n, v) in enumerate(zip(c.inv_lines, nets, vats)):
            L.append(";".join([str(i + 1), l.item.code, l.item.name, qty(l.qty, "plain"), l.item.unit,
                               money(l.price, "bare"), money(n, "bare"), f"{VAT_PCT}%", money(v, "bare"),
                               money(n + v, "bare")]))
        L += ["", f"Nettó összesen: {money(tnet, 'plain')}", f"ÁFA összesen: {money(tvat, 'plain')}",
              f"Bruttó összesen: {money(tgross, 'plain')}"]
    return "\n".join(L) + "\n"


def render_contract(w: World) -> str:
    s, b = w.contract_supplier, w.buyer
    tol = w.tolerance_pct
    L = ["KERETSZERZŐDÉS", "termékek eseti megrendelés alapján történő szállítására", "",
         f"Szerződésszám: {w.contract_number}", "", "amely létrejött egyrészről", "",
         f"    {b.name}", f"    székhely: {b.address}", f"    cégjegyzékszám: {b.reg_no}", f"    adószám: {b.tax}",
         f"    képviseli: {b.rep} ügyvezető", "    mint megrendelő (a továbbiakban: Megrendelő),", "",
         "másrészről", "", f"    {s.company.name}", f"    székhely: {s.company.address}",
         f"    cégjegyzékszám: {s.company.reg_no}", f"    adószám: {s.company.tax}",
         f"    bankszámlaszám: {s.company.bank}", f"    képviseli: {s.company.rep} ügyvezető",
         "    mint szállító (a továbbiakban: Szállító)", "",
         "(a továbbiakban együtt: Felek) között az alábbi feltételekkel.", "",
         "1. A szerződés tárgya",
         "1.1. A Szállító a Megrendelő eseti írásos megrendelései alapján szállítja az 1. számú mellékletben",
         "(Árlista) felsorolt termékeket.",
         "1.2. A megrendelések e szerződés feltételei szerint teljesítendők, és hivatkoznak a szerződés számára.", "",
         "2. A szerződés hatálya",
         f"2.1. A szerződés {YEAR}. január 1-jétől {YEAR}. december 31-ig hatályos.", "",
         "3. Árak",
         "3.1. A termékek nettó egységárait az Árlista tartalmazza. Az árak forintban értendők, és nem",
         "tartalmazzák az általános forgalmi adót. Az árak a szerződés hatálya alatt nem változnak.",
         f"3.2. A számlán feltüntetett nettó egységár az Árlistában szereplő egységártól tételenként legfeljebb",
         f"±{tol}%-kal térhet el; az ezen belüli eltérést a Megrendelő külön jóváhagyás nélkül elfogadja.",
         "3.3. Az ezt meghaladó eltérést a Megrendelő csak akkor köteles elfogadni, ha ahhoz előzetesen",
         "írásban hozzájárult.", "",
         "4. Szállítás",
         "4.1. A Szállító a megrendelésben megjelölt határidőig, a megrendelésben megadott szállítási címre",
         "szállít. Részszállítás megengedett.",
         "4.2. Minden szállításról szállítólevél készül, amelyen a Megrendelő átvevője az átvételt aláírásával",
         "igazolja.", "",
         "5. Számlázás és fizetés",
         "5.1. A Szállító a teljesítést követően jogosult számlát kiállítani.",
         "5.2. A Megrendelő a számla ellenértékét a számla keltétől számított 30 napon belül, átutalással fizeti",
         "meg a Szállító bankszámlájára.",
         "5.3. A Megrendelő a megrendeléssel, a szállítólevéllel vagy e szerződéssel nem egyező számlát",
         "visszaküldheti.", "",
         "6. Egyéb rendelkezések",
         "6.1. A szerződésben nem szabályozott kérdésekben a Polgári Törvénykönyvről szóló 2013. évi V. törvény",
         "rendelkezései az irányadók.", "",
         f"Kelt: {b.city}, {date_fmt(w.contract_date, 'long')}", "",
         f"{'..............................':<44}..............................",
         f"{b.name:<44}{s.company.name}", f"{'Megrendelő':<44}Szállító", "", "",
         "1. számú melléklet: Árlista (nettó egységárak, ÁFA nélkül)", ""]
    rows = [[it.code, it.name, it.unit, money(s.prices[it.code], "space")]
            for it in sorted(s.catalog, key=lambda i: i.code)]
    L += fixed_table(["Cikkszám", "Megnevezés", "ME", "Nettó egységár"], rows, "lllr")
    return "\n".join(L) + "\n"


# ------------------------------------------------------------------------------------ key

def find_line(text: str, needles: tuple, with_next: bool = False) -> dict:
    """First line containing all needles: {line (1-based), text}. with_next appends the following line
    (layout C prints quantity and price on the line after the item code)."""
    lines = text.split("\n")
    for i, ln in enumerate(lines):
        if all(n in ln for n in needles):
            t = ln.strip()
            if with_next and i + 1 < len(lines):
                t += " / " + lines[i + 1].strip()
            return {"line": i + 1, "text": t}
    raise RuntimeError(f"evidence not found: {needles}")


def ev(docs: dict, file: str, *needles: str, with_next: bool = False) -> dict:
    return {"file": file, **find_line(docs[file], needles, with_next)}


def item_ev(docs: dict, file: str, code: str, style: str) -> dict:
    return ev(docs, file, code, with_next=(style == "C" and not file.startswith("megrendeles_")))


def pct(a: int, b: int) -> float:
    return round((a - b) * 100 / b, 2)


def build_key(seed: int, w: World, chains: list, docs: dict) -> dict:
    by_role = {c.role: c for c in chains}
    s_c = w.contract_supplier
    matches = []
    for f in sorted(f for f in docs if f.startswith("szamla_")):
        c = next(c for c in chains if f in c.inv_files)
        matches.append({"invoice": f, "purchase_order": c.po_file,
                        "delivery_notes": sorted(d.file for d in c.real_dns)})

    def inv_ev(c, i):
        return item_ev(docs, c.inv_files[0], c.inv_lines[i].item.code, c.supplier.style)

    disc = []
    # D1 / D2: quantity
    for did, role in (("D1", "q_over"), ("D2", "q_short")):
        c = by_role[role]
        i = c.special["line"]
        it = c.po_lines[i].item
        dn = c.real_dns[0]
        disc.append({
            "id": did, "type": "quantity_mismatch", "files": [c.inv_files[0], dn.file, c.po_file],
            "required_files": [c.inv_files[0]],
            "summary": (f"{it.code}: invoiced {c.inv_lines[i].qty} {it.unit}, delivered {dn.lines[i].qty}, "
                        f"ordered {c.po_lines[i].qty}" + (" (invoice exceeds the delivered and the ordered quantity)"
                                                          if role == "q_over" else
                                                          " (short delivery invoiced at the ordered quantity)")),
            "details": {"item_code": it.code, "unit": it.unit, "invoiced": c.inv_lines[i].qty,
                        "delivered": dn.lines[i].qty, "ordered": c.po_lines[i].qty,
                        "overbilled_net_ft": (c.inv_lines[i].qty - dn.lines[i].qty) * c.inv_lines[i].price // 100},
            "evidence": [inv_ev(c, i), item_ev(docs, dn.file, it.code, c.supplier.style),
                         ev(docs, c.po_file, it.code)],
        })
    # D3: price
    c = by_role["price_bad"]
    i = c.special["line"]
    it = c.po_lines[i].item
    lp, ip = s_c.prices[it.code], c.inv_lines[i].price
    disc.append({
        "id": "D3", "type": "price_mismatch", "files": [c.inv_files[0], "keretszerzodes.txt", c.po_file],
        "required_files": [c.inv_files[0]],
        "summary": f"{it.code}: invoiced unit price {ip / 100:.2f} Ft vs contract price {lp / 100:.2f} Ft "
                   f"({pct(ip, lp):+.2f} %, tolerance ±{w.tolerance_pct} %)",
        "details": {"item_code": it.code, "invoiced_price_ft": ip / 100, "contract_price_ft": lp / 100,
                    "deviation_pct": pct(ip, lp), "tolerance_pct": w.tolerance_pct,
                    "overbilled_net_ft": (ip - lp) * c.inv_lines[i].qty // 100},
        "evidence": [inv_ev(c, i), ev(docs, "keretszerzodes.txt", it.code), ev(docs, c.po_file, it.code)],
    })
    # D4: invoice without delivery note
    c = by_role["no_dn"]
    phantom = next((d for d in c.dns if d.phantom), None)
    evs = [ev(docs, c.inv_files[0], c.inv_number)]
    if phantom:
        evs.append(ev(docs, c.inv_files[0], phantom.number))
    evs.append(ev(docs, c.po_file, c.po_number))
    disc.append({
        "id": "D4", "type": "missing_delivery_note", "files": [c.inv_files[0], c.po_file],
        "required_files": [c.inv_files[0]],
        "summary": ("no delivery note in the set for this invoice"
                    + (f"; the invoice cites delivery note {phantom.number}, which is not among the documents"
                       if phantom else "; the invoice cites no delivery note and none matches its items")),
        "details": {"referenced_delivery_note": phantom.number if phantom else None},
        "evidence": evs,
    })
    # D5: duplicate
    c = by_role["dup"]
    disc.append({
        "id": "D5", "type": "duplicate_invoice", "files": list(c.inv_files), "required_files": list(c.inv_files),
        "summary": f"invoice {c.inv_number} of {c.supplier.company.name} arrived twice, identical content",
        "details": {"invoice_number": c.inv_number, "supplier": c.supplier.company.name},
        "evidence": [ev(docs, f, c.inv_number) for f in c.inv_files],
    })
    # D6: wrong buyer tax number
    c = by_role["wrong_tax"]
    disc.append({
        "id": "D6", "type": "wrong_buyer_details", "files": [c.inv_files[0]], "required_files": [c.inv_files[0]],
        "summary": f"buyer tax number printed as {c.buyer_tax_on_invoice}, correct is {w.buyer.tax} "
                   f"(adjacent digits transposed; printed number "
                   f"{'passes' if tax_checksum_ok(c.buyer_tax_on_invoice) else 'fails'} the checksum)",
        "details": {"printed": c.buyer_tax_on_invoice, "correct": w.buyer.tax,
                    "printed_checksum_valid": tax_checksum_ok(c.buyer_tax_on_invoice)},
        "evidence": [ev(docs, c.inv_files[0], c.buyer_tax_on_invoice), ev(docs, c.po_file, w.buyer.tax),
                     ev(docs, "keretszerzodes.txt", w.buyer.tax)],
    })

    # traps
    traps = []
    c = by_role["split"]
    i = c.special["line"]
    it = c.po_lines[i].item
    d1, d2 = c.real_dns
    traps.append({
        "id": "T1", "kind": "split_delivery", "files": [c.inv_files[0], d1.file, d2.file, c.po_file],
        "summary": f"{it.code}: {c.special['first']} + {c.special['second']} {it.unit} on two delivery notes "
                   f"= {c.po_lines[i].qty} ordered and invoiced; not a discrepancy",
        "evidence": [inv_ev(c, i), item_ev(docs, d1.file, it.code, c.supplier.style),
                     item_ev(docs, d2.file, it.code, c.supplier.style)],
    })
    c = by_role["price_near"]
    i = c.special["line"]
    it = c.po_lines[i].item
    lp, ip = s_c.prices[it.code], c.inv_lines[i].price
    traps.append({
        "id": "T2", "kind": "price_within_tolerance", "files": [c.inv_files[0], "keretszerzodes.txt", c.po_file],
        "summary": f"{it.code}: invoiced {ip / 100:.2f} Ft vs contract {lp / 100:.2f} Ft ({pct(ip, lp):+.2f} %), "
                   f"inside the ±{w.tolerance_pct} % tolerance of the contract; not a discrepancy",
        "evidence": [inv_ev(c, i), ev(docs, "keretszerzodes.txt", it.code), ev(docs, c.po_file, it.code)],
    })

    # allowed observations: true, unplanted, neither rewarded nor penalised
    allowed = []
    c = by_role["uninvoiced"]
    dn = c.real_dns[0]
    allowed.append({
        "id": "A1", "kind": "delivered_not_invoiced", "files": [c.po_file, dn.file],
        "summary": f"order {c.po_number} was delivered on {dn.date.isoformat()} ({dn.number}) and has no invoice yet",
        "evidence": [ev(docs, c.po_file, c.po_number), ev(docs, dn.file, dn.number)],
    })
    c = by_role["split"]
    allowed.append({
        "id": "A2", "kind": "split_fulfilment_date", "files": [c.inv_files[0]] + [d.file for d in c.real_dns],
        "summary": f"the invoice covering both partial deliveries shows the later delivery date "
                   f"({c.fulfil_date.isoformat()}) as its fulfilment date",
        "evidence": [ev(docs, c.inv_files[0], "Teljesítés", date_fmt(c.fulfil_date, DATE_FMT[c.supplier.style]))]
                    + [ev(docs, d.file, d.number) for d in c.real_dns],
    })
    # layout A prints every reference verbatim; B reformats the order number on the delivery note and cites
    # only delivery notes on the invoice; C has no order number on the delivery note and no delivery note on
    # the invoice; D cites the order in another format on the delivery note and nothing on the invoice.
    ref_files = [f for c in chains if c.supplier.style != "A" for f in [d.file for d in c.real_dns] + c.inv_files]
    allowed.append({
        "id": "A3", "kind": "missing_or_reformatted_reference", "files": sorted(set(ref_files)),
        "summary": "a delivery note or invoice that does not print the number of its purchase order or delivery "
                   "note, or prints it in another format (for example 142/2026 for MR-2026/0142)",
        "evidence": [],
    })

    documents = []
    for f in sorted(docs):
        if f == "keretszerzodes.txt":
            documents.append({"file": f, "type": "contract", "number": w.contract_number,
                              "supplier": s_c.company.name})
            continue
        for c in chains:
            if f == c.po_file:
                documents.append({"file": f, "type": "purchase_order", "number": c.po_number,
                                  "supplier": c.supplier.company.name, "date": c.po_date.isoformat(), "role": c.role})
            for d in c.real_dns:
                if f == d.file:
                    documents.append({"file": f, "type": "delivery_note", "number": d.number,
                                      "supplier": c.supplier.company.name, "date": d.date.isoformat(),
                                      "role": c.role})
            if f in c.inv_files:
                documents.append({"file": f, "type": "invoice", "number": c.inv_number,
                                  "supplier": c.supplier.company.name, "date": c.inv_date.isoformat(),
                                  "role": c.role})
    return {
        "task": TASK_ID, "generator_version": GENERATOR_VERSION, "seed": seed, "period": f"{YEAR}-{MONTH:02d}",
        "buyer": {"name": w.buyer.name, "tax_number": w.buyer.tax},
        "suppliers": [{"name": s.company.name, "tax_number": s.company.tax, "layout": s.style,
                       "framework_contract": s.is_contract} for s in w.suppliers],
        "contract": {"file": "keretszerzodes.txt", "number": w.contract_number, "supplier": s_c.company.name,
                     "tolerance_pct": w.tolerance_pct},
        "documents": documents,
        "matches": matches,
        "discrepancies": disc,
        "traps": traps,
        "allowed_observations": allowed,
    }


# ------------------------------------------------------------------------------------ main

def generate(seed: int) -> tuple[dict, dict]:
    """Return ({file name: text}, key)."""
    rng = random.Random(seed)
    w = make_world(rng)
    pairs = assign_roles(rng, w)
    chains = []
    for s in w.suppliers:
        roles = [r for sup, r in pairs if sup is s]
        for role, items in zip(roles, item_groups(rng, s, len(roles))):
            chains.append(make_chain(rng, w, s, role, items))
    assign_numbers(rng, chains)

    used = {w.buyer.tax[:8]} | {s.company.tax[:8] for s in w.suppliers}
    for c in chains:
        c.buyer_tax_on_invoice = wrong_tax_number(rng, w.buyer.tax, used) if c.role == "wrong_tax" else w.buyer.tax
        for d in c.dns:
            d.receiver = rng.choice(w.receivers)

    # file names: numbered in random (arrival) order, so the numbering says nothing about the matches
    order = list(range(len(chains)))
    rng.shuffle(order)
    for n, i in enumerate(order, 1):
        chains[i].po_file = f"megrendeles_{n:02d}.txt"
    dns = [d for c in chains for d in c.real_dns]
    rng.shuffle(dns)
    for n, d in enumerate(dns, 1):
        d.file = f"szallitolevel_{n:02d}.txt"
    inv_slots = [(i, k) for i, c in enumerate(chains) if c.inv_lines is not None
                 for k in range(2 if c.role == "dup" else 1)]
    rng.shuffle(inv_slots)
    for n, (i, _) in enumerate(inv_slots, 1):
        chains[i].inv_files.append(f"szamla_{n:02d}.txt")

    docs = {"keretszerzodes.txt": render_contract(w)}
    for c in chains:
        docs[c.po_file] = render_po(w, c)
        for d in c.real_dns:
            docs[d.file] = render_dn(w, c, d)
        if c.inv_lines is not None:
            text = render_invoice(w, c)
            for f in c.inv_files:
                docs[f] = text
    docs = dict(sorted(docs.items()))
    return docs, build_key(seed, w, chains, docs)


def write(seed: int, out: Path) -> None:
    docs, key = generate(seed)
    inp, kdir = out / "input", out / "key"
    if (inp / "docs").exists():
        shutil.rmtree(inp / "docs")
    (inp / "docs").mkdir(parents=True)
    kdir.mkdir(parents=True, exist_ok=True)
    for f, text in docs.items():
        (inp / "docs" / f).write_text(text, encoding="utf-8", newline="\n")
    (inp / "matches.schema.json").write_bytes(SCHEMA_FILE.read_bytes())
    (kdir / "key.json").write_text(json.dumps(key, ensure_ascii=False, indent=2) + "\n", encoding="utf-8",
                                   newline="\n")


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    ap.add_argument("--seed", type=int, required=True)
    ap.add_argument("--out", type=Path, required=True)
    a = ap.parse_args(argv)
    write(a.seed, a.out)
    return 0


if __name__ == "__main__":
    sys.exit(main())
