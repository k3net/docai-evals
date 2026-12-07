#!/usr/bin/env python3
"""Reference solver for T2 (purchase document reconciliation).

    python3 solve.py [--input /work/input] [--output /work/output] [--findings FILE]

Reads only the documents in INPUT/docs, writes OUTPUT/matches.json and a Hungarian OUTPUT/report.md.
It exists to show that the answer key is derivable from the documents alone: it never reads the key or
imports the generator. --findings writes the structured list of what the report says (used by
selftest.py to build a correct parse of the report without an LLM).

Rules it applies, all taken from the documents themselves:
  - an invoice belongs to a purchase order through a printed reference (order number, possibly
    reformatted, or the delivery notes it cites); without a reference, through its item codes, which
    identify one order of that supplier;
  - an invoice line is checked against the sum of the delivered quantity on all of its delivery notes;
  - for the supplier with the framework contract the invoiced unit price is checked against the price
    list and the tolerance stated in the contract; for the others against the purchase order;
  - the same invoice number of the same supplier in two files is a duplicate;
  - the buyer's tax number is the one on our own purchase orders and the contract.
It also runs consistency checks that should find nothing (arithmetic, dates, payment terms, checksums);
anything they find is printed as an anomaly, because it would be an unplanted discrepancy in the data.

Standard library only.
"""
from __future__ import annotations

import argparse
import datetime as dt
import json
import re
import sys
from collections import Counter, defaultdict
from dataclasses import dataclass, field
from decimal import ROUND_HALF_UP, Decimal
from pathlib import Path

VAT_PCT = Decimal(27)
MONTHS = {m: i + 1 for i, m in enumerate(
    ["január", "február", "március", "április", "május", "június", "július", "augusztus", "szeptember",
     "október", "november", "december"])}
TAX_RE = re.compile(r"\b(\d{8}-\d-\d{2})\b")
BANK_RE = re.compile(r"\b(\d{8}-\d{8}-\d{8})\b")
PO_RE = re.compile(r"\bMR[-\s]?(\d{4})/(\d+)\b")
PO_SHORT_RE = re.compile(r"(?:Vevői rendelésszám|Rendelésszám)\s*:\s*(\d+)/(\d{4})\b")
CONTRACT_RE = re.compile(r"\bKSZ-\d{4}/\d+\b")

COLS = {"code": {"Cikkszám", "Termékkód"}, "name": {"Megnevezés"},
        "qty": {"Mennyiség", "Menny.", "Kiszállított mennyiség"}, "unit": {"ME", "Me.", "Egység"},
        "price": {"Nettó egységár", "Egységár", "Nettó egységár (Ft)"},
        "net": {"Nettó érték", "Nettó ár", "Nettó érték (Ft)"}, "vat": {"ÁFA összeg", "ÁFA érték (Ft)"}}


# ------------------------------------------------------------------------------------ parsing

def num(s: str) -> Decimal:
    """Hungarian number formats: 1 234 567 Ft, 1.234.567,- Ft, 1 234 567,00 HUF, 1234567, 18,40."""
    s = s.replace("\u00a0", " ").strip()
    s = re.sub(r"\s*(Ft|HUF)\.?$", "", s).strip().replace(",-", "").replace(" ", "")
    if "," in s:
        whole, frac = s.split(",", 1)
        return Decimal(f"{whole.replace('.', '')}.{frac}")
    return Decimal(s.replace(".", ""))


def parse_date(s: str) -> dt.date | None:
    m = re.search(r"(\d{4})-(\d{2})-(\d{2})", s)
    if m:
        return dt.date(*map(int, m.groups()))
    m = re.search(r"(\d{4})\.\s*(\d{1,2})\.\s*(\d{1,2})\.?", s)
    if m:
        return dt.date(*map(int, m.groups()))
    m = re.search(r"(\d{4})\.\s*([a-záéíóöőúüű]+)\s+(\d{1,2})\.", s)
    if m and m.group(2) in MONTHS:
        return dt.date(int(m.group(1)), MONTHS[m.group(2)], int(m.group(3)))
    return None


def field_value(lines: list, labels: list) -> str | None:
    for lab in labels:
        rx = re.compile(rf"(?:^|\s){re.escape(lab)}\s*:\s*(\S.*?)\s*$")
        for ln in lines:
            m = rx.search(ln)
            if m:
                return m.group(1)
    return None


def tax_ok(tax: str) -> bool:
    d = tax[:8]
    s = sum(int(c) * w for c, w in zip(d[:7], (9, 7, 3, 1, 9, 7, 3)))
    return (10 - s % 10) % 10 == int(d[7])


def giro_ok(acc: str) -> bool:
    def ok(block):
        s = sum(int(c) * (9, 7, 3, 1)[i % 4] for i, c in enumerate(block[:-1]))
        return (10 - s % 10) % 10 == int(block[-1])
    d = acc.replace("-", "")
    return ok(d[:8]) and ok(d[8:])


def rhu(x: Decimal) -> Decimal:
    return x.quantize(Decimal(1), rounding=ROUND_HALF_UP)


def is_rule(ln: str) -> bool:
    t = ln.strip()
    return bool(t) and set(t) <= {"-", "="}


def rows_from_tables(lines: list) -> list[dict]:
    """Item rows from pipe tables, semicolon lists and fixed-width tables with a known header."""
    out = []
    # pipe tables
    pipe = [ln for ln in lines if ln.strip().startswith("|")]
    if pipe:
        cells = [[c.strip() for c in ln.strip().strip("|").split("|")] for ln in pipe]
        cmap = col_map(cells[0])
        for r in cells[1:]:
            if all(set(c) <= {"-", ":"} for c in r):
                continue
            out.append(pick(r, cmap))
        return out
    # semicolon lists
    for i, ln in enumerate(lines):
        if ";" in ln and col_map(ln.split(";")).get("code") is not None:
            cmap = col_map(ln.split(";"))
            for r in lines[i + 1:]:
                if ";" not in r:
                    break
                out.append(pick(r.split(";"), cmap))
            return out
    # fixed-width tables
    for i, ln in enumerate(lines):
        cells = re.split(r"\s{2,}", ln.strip())
        cmap = col_map(cells)
        if "code" in cmap and "name" in cmap:
            started = False
            for r in lines[i + 1:]:
                if is_rule(r) or not r.strip():
                    if started:
                        break
                    continue
                started = True
                out.append(pick(re.split(r"\s{2,}", r.strip()), cmap))
            return out
    return out


def col_map(headers: list) -> dict:
    m = {}
    for i, h in enumerate(headers):
        for key, names in COLS.items():
            if h.strip() in names and key not in m:
                m[key] = i
    return m


def pick(cells: list, cmap: dict) -> dict:
    r = {k: cells[i].strip() for k, i in cmap.items() if i < len(cells)}
    return {"code": r.get("code"), "name": r.get("name"), "qty": num(r["qty"]), "unit": r.get("unit"),
            "price": num(r["price"]) if r.get("price") else None, "net": num(r["net"]) if r.get("net") else None,
            "vat": num(r["vat"]) if r.get("vat") else None}


def rows_from_list(lines: list) -> list[dict]:
    """Layout with numbered item blocks ("1. CODE – name" / "Mennyiség: 6 kanna", or
    "1. name (cikkszám: CODE)" / "6 kanna × 21 500,00 HUF = 129 000,00 HUF nettó")."""
    out = []
    for i, ln in enumerate(lines[:-1]):
        nxt = lines[i + 1].strip()
        m = re.match(r"^\d+\.\s+(\S+)\s+–\s+(.+)$", ln)
        q = re.match(r"^Mennyiség:\s*([\d .]+?)\s+(\S+)$", nxt)
        if m and q:
            out.append({"code": m.group(1), "name": m.group(2), "qty": num(q.group(1)), "unit": q.group(2),
                        "price": None, "net": None, "vat": None})
            continue
        m = re.match(r"^\d+\.\s+(.+)\s+\(cikkszám:\s*(\S+)\)$", ln)
        q = re.match(r"^([\d .]+?)\s+(\S+)\s+×\s+(.+?)\s+=\s+(.+?)\s+nettó", nxt)
        if m and q:
            out.append({"code": m.group(2), "name": m.group(1), "qty": num(q.group(1)), "unit": q.group(2),
                        "price": num(q.group(3)), "net": num(q.group(4)), "vat": None})
    return out


@dataclass
class Doc:
    file: str
    kind: str
    text: str
    lines: list
    number: str = ""
    date: dt.date | None = None
    taxes: list = field(default_factory=list)
    items: list = field(default_factory=list)
    supplier: str | None = None   # supplier tax number
    po_keys: list = field(default_factory=list)
    dn_refs: list = field(default_factory=list)
    po: "Doc | None" = None
    # purchase order only
    buyer_name: str = ""
    buyer_address: str = ""
    site: str = ""
    buyer_tax: str = ""
    supplier_name: str = ""
    deadline: dt.date | None = None
    pay_days: int | None = None
    # invoice only
    fulfil: dt.date | None = None
    due: dt.date | None = None
    totals: dict = field(default_factory=dict)
    banks: list = field(default_factory=list)


def block(lines: list, label: str) -> list:
    for i, ln in enumerate(lines):
        if ln.strip() == label:
            out = []
            for r in lines[i + 1:]:
                if not r.strip():
                    break
                out.append(r.strip())
            return out
    return []


def classify(text: str) -> str:
    first = next((ln.strip().upper() for ln in text.split("\n") if ln.strip()), "")
    if first.startswith("MEGRENDELÉS"):
        return "po"
    if first.startswith(("SZÁLLÍTÓLEVÉL", "SZÁLLÍTÓJEGY")):
        return "dn"
    if first.startswith("SZÁMLA"):
        return "inv"
    if first.startswith("KERETSZERZŐDÉS"):
        return "contract"
    return "unknown"


def parse_doc(file: str, text: str) -> Doc:
    lines = text.split("\n")
    d = Doc(file, classify(text), text, lines)
    d.taxes = TAX_RE.findall(text)
    if d.kind == "po":
        d.number = field_value(lines, ["Megrendelés száma"]) or ""
        d.date = parse_date(field_value(lines, ["Kelt"]) or "")
        d.deadline = parse_date(field_value(lines, ["Szállítási határidő"]) or "")
        m = re.search(r"számított\s+(\d+)\s+nap", text)
        d.pay_days = int(m.group(1)) if m else None
        b, s = block(lines, "Megrendelő:"), block(lines, "Szállító:")
        d.buyer_name, d.supplier_name = (b or [""])[0], (s or [""])[0]
        d.buyer_address = b[1] if len(b) > 1 else ""
        d.site = field_value(lines, ["Szállítási cím"]) or ""
        d.buyer_tax = next(iter(TAX_RE.findall(" ".join(b))), "")
        d.supplier = next(iter(TAX_RE.findall(" ".join(s))), None)
        d.items = rows_from_tables(lines)
        m = PO_RE.search(d.number)
        d.po_keys = [(int(m.group(1)), int(m.group(2)))] if m else []
    elif d.kind == "dn":
        d.number = field_value(lines, ["Sorszám", "Szállítólevél száma", "Szállítójegy száma", "Száma"]) or ""
        d.date = parse_date(field_value(lines, ["Kelt", "Kelte", "Kiszállítás napja", "Szállítás dátuma"]) or "")
        d.items = rows_from_tables(lines) or rows_from_list(lines)
        d.po_keys = po_refs(text)
    elif d.kind == "inv":
        d.number = field_value(lines, ["Számlaszám", "Számla sorszáma", "Sorszám"]) or ""
        d.date = parse_date(field_value(lines, ["Számla kelte", "A számla kelte", "Kiállítás dátuma"]) or "")
        d.fulfil = parse_date(field_value(lines, ["Teljesítés dátuma", "Teljesítés kelte", "Teljesítés időpontja"]) or "")
        d.due = parse_date(field_value(lines, ["Fizetési határidő"]) or "")
        d.items = rows_from_tables(lines) or rows_from_list(lines)
        d.po_keys = po_refs(text)
        refs = field_value(lines, ["Szállítólevél száma", "Szállítólevél"])
        d.dn_refs = [r.strip() for r in refs.split(",")] if refs else []
        for key, labels in (("net", ["Nettó összesen", "Nettó érték"]),
                            ("vat", ["ÁFA összesen (27%)", "ÁFA összesen", "ÁFA 27%"]),
                            ("gross", ["Bruttó összesen", "Bruttó érték"])):
            v = field_value(lines, labels)
            if v:
                d.totals[key] = num(v)
        d.banks = BANK_RE.findall(text)
    return d


def po_refs(text: str) -> list:
    keys = [(int(y), int(n)) for y, n in PO_RE.findall(text)]
    keys += [(int(y), int(n)) for n, y in PO_SHORT_RE.findall(text)]
    return sorted(set(keys))


@dataclass
class Contract:
    file: str
    number: str
    supplier: str
    tolerance: Decimal
    prices: dict


def parse_contract(d: Doc, buyer_tax: str) -> Contract:
    m = re.search(r"±\s*(\d+(?:,\d+)?)\s*%", d.text)
    tol = num(m.group(1)) if m else Decimal(0)
    sup = next(t for t in d.taxes if t != buyer_tax)
    start = next(i for i, ln in enumerate(d.lines) if "Árlista" in ln and "melléklet" in ln and ":" in ln)
    prices = {r["code"]: r["price"] for r in rows_from_tables_with_price(d.lines[start:])}
    number = field_value(d.lines, ["Szerződésszám"]) or ""
    return Contract(d.file, number, sup, tol, prices)


def rows_from_tables_with_price(lines: list) -> list:
    for i, ln in enumerate(lines):
        cells = re.split(r"\s{2,}", ln.strip())
        cmap = col_map(cells)
        if "code" in cmap and "price" in cmap:
            out, started = [], False
            for r in lines[i + 1:]:
                if is_rule(r) or not r.strip():
                    if started:
                        break
                    continue
                started = True
                c = re.split(r"\s{2,}", r.strip())
                out.append({"code": c[cmap["code"]], "price": num(c[cmap["price"]])})
            return out
    return []


# ------------------------------------------------------------------------------------ findings

@dataclass
class Finding:
    stance: str              # reported | cleared | info | anomaly
    type: str                # discrepancy type, or a kind for cleared / info items
    files: list
    data: dict


class Solver:
    def __init__(self, docs: dict):
        self.docs = {f: parse_doc(f, t) for f, t in sorted(docs.items())}
        self.pos = [d for d in self.docs.values() if d.kind == "po"]
        self.dns = [d for d in self.docs.values() if d.kind == "dn"]
        self.invs = [d for d in self.docs.values() if d.kind == "inv"]
        buyer = Counter(p.buyer_tax for p in self.pos).most_common(1)[0][0]
        self.buyer_tax = buyer
        self.buyer_name = Counter(p.buyer_name for p in self.pos).most_common(1)[0][0]
        self.buyer_address = Counter(p.buyer_address for p in self.pos).most_common(1)[0][0]
        self.supplier_names = {p.supplier: p.supplier_name for p in self.pos}
        cdoc = next((d for d in self.docs.values() if d.kind == "contract"), None)
        self.contract = parse_contract(cdoc, buyer) if cdoc else None
        for d in self.dns + self.invs:
            d.supplier = next((t for t in d.taxes if t in self.supplier_names), None)
        self.findings: list[Finding] = []
        self.matches: list[dict] = []

    # ---- matching
    def po_by_key(self, key):
        return next((p for p in self.pos if key in p.po_keys), None)

    def infer_po(self, d: Doc) -> Doc | None:
        codes = {i["code"] for i in d.items}
        cands = [p for p in self.pos if p.supplier == d.supplier and codes & {i["code"] for i in p.items}
                 and (d.date is None or p.date <= d.date)]
        cands.sort(key=lambda p: (-len(codes & {i["code"] for i in p.items}), abs((d.date - p.date).days)))
        return cands[0] if cands else None

    def match(self) -> None:
        for dn in self.dns:
            dn.po = next((p for k in dn.po_keys if (p := self.po_by_key(k))), None) or self.infer_po(dn)
        for inv in self.invs:
            resolved = [dn for r in inv.dn_refs for dn in self.dns if dn.supplier == inv.supplier and dn.number == r]
            inv.missing_refs = [r for r in inv.dn_refs if not any(dn.number == r for dn in resolved)]
            po = next((p for k in inv.po_keys if (p := self.po_by_key(k))), None)
            if po is None and resolved:
                po = resolved[0].po
            if po is None:
                po = self.infer_po(inv)
            inv.po = po
            inv.dn_docs = resolved if inv.dn_refs else [dn for dn in self.dns if po is not None and dn.po is po]
            self.matches.append({"invoice": inv.file, "purchase_order": po.file if po else None,
                                 "delivery_notes": sorted(dn.file for dn in inv.dn_docs)})

    # ---- checks
    def add(self, stance, typ, files, **data):
        self.findings.append(Finding(stance, typ, files, data))

    def check(self) -> None:
        c = self.contract
        # duplicates first, so that the second copy is not reported again for the same issues
        groups = defaultdict(list)
        for inv in self.invs:
            groups[(inv.supplier, inv.number)].append(inv)
        seen_dup = set()
        for (sup, number), invs in groups.items():
            if len(invs) > 1:
                same = len({i.text for i in invs}) == 1
                self.add("reported", "duplicate_invoice", [i.file for i in invs], number=number, supplier=sup,
                         identical=same, gross=invs[0].totals.get("gross"))
                seen_dup.update(i.file for i in invs[1:])
        for inv in self.invs:
            if inv.file in seen_dup:
                continue
            files_po = [inv.po.file] if inv.po else []
            # buyer details
            printed = [t for t in inv.taxes if t != inv.supplier]
            if printed and printed[0] != self.buyer_tax:
                self.add("reported", "wrong_buyer_details", [inv.file] + files_po + ([c.file] if c else []),
                         printed=printed[0], correct=self.buyer_tax, checksum_ok=tax_ok(printed[0]))
            if self.buyer_name not in inv.text:
                self.add("anomaly", "buyer_name", [inv.file])
            if self.buyer_address not in inv.text:
                self.add("anomaly", "buyer_address", [inv.file])
            # delivery notes
            if not inv.dn_docs:
                self.add("reported", "missing_delivery_note", [inv.file] + files_po, refs=inv.missing_refs)
            elif inv.missing_refs:
                self.add("anomaly", "unresolved_dn_reference", [inv.file], refs=inv.missing_refs)
            # quantities
            if inv.dn_docs:
                delivered = defaultdict(Decimal)
                for dn in inv.dn_docs:
                    for it in dn.items:
                        delivered[it["code"]] += it["qty"]
                ordered = {it["code"]: it["qty"] for it in (inv.po.items if inv.po else [])}
                invoiced = {it["code"]: it for it in inv.items}
                for code in sorted(set(delivered) | set(invoiced)):
                    q_inv = invoiced[code]["qty"] if code in invoiced else Decimal(0)
                    if q_inv != delivered.get(code, 0):
                        it = invoiced.get(code)
                        dfiles = [dn.file for dn in inv.dn_docs if any(i["code"] == code for i in dn.items)]
                        self.add("reported", "quantity_mismatch", [inv.file] + dfiles + files_po, code=code,
                                 name=it["name"] if it else code, unit=it["unit"] if it else "",
                                 invoiced=q_inv, delivered=delivered.get(code, Decimal(0)),
                                 ordered=ordered.get(code), price=it["price"] if it else None)
                    elif code in ordered and ordered[code] != delivered[code]:
                        self.add("anomaly", "delivered_differs_from_order", [inv.file], code=code)
                if len(inv.dn_docs) > 1:
                    split_codes = [code for code in delivered
                                   if sum(1 for dn in inv.dn_docs for i in dn.items if i["code"] == code) > 1]
                    parts = {dn.file: {i["code"]: i["qty"] for i in dn.items} for dn in inv.dn_docs}
                    self.add("cleared", "split_delivery", [inv.file] + [dn.file for dn in inv.dn_docs] + files_po,
                             codes=split_codes, parts=parts, dns=inv.dn_docs)
                    dn_dates = sorted({dn.date for dn in inv.dn_docs})
                    if len(dn_dates) > 1:
                        self.add("info", "split_fulfilment_date", [inv.file] + [dn.file for dn in inv.dn_docs],
                                 fulfil=inv.fulfil, dn_dates=dn_dates)
                    if inv.fulfil != dn_dates[-1]:
                        self.add("anomaly", "fulfilment_date", [inv.file])
                elif inv.fulfil != inv.dn_docs[0].date:
                    self.add("anomaly", "fulfilment_date", [inv.file])
            # prices
            po_price = {it["code"]: it["price"] for it in (inv.po.items if inv.po else [])}
            for it in inv.items:
                if c and inv.supplier == c.supplier and it["code"] in c.prices:
                    lp = c.prices[it["code"]]
                    dev = (it["price"] - lp) * 100 / lp
                    if abs(dev) > c.tolerance:
                        self.add("reported", "price_mismatch", [inv.file, c.file] + files_po, basis="contract",
                                 code=it["code"], name=it["name"], unit=it["unit"], price=it["price"], ref=lp,
                                 dev=dev, tol=c.tolerance, qty=it["qty"])
                    elif dev != 0:
                        self.add("cleared", "price_within_tolerance", [inv.file, c.file] + files_po,
                                 code=it["code"], name=it["name"], price=it["price"], ref=lp, dev=dev,
                                 tol=c.tolerance)
                elif it["code"] in po_price and it["price"] != po_price[it["code"]]:
                    self.add("reported", "price_mismatch", [inv.file] + files_po, basis="order", code=it["code"],
                             name=it["name"], unit=it["unit"], price=it["price"], ref=po_price[it["code"]],
                             dev=(it["price"] - po_price[it["code"]]) * 100 / po_price[it["code"]], tol=None,
                             qty=it["qty"])
            self.check_invoice_consistency(inv)
        # orders without invoice
        invoiced_pos = {inv.po.file for inv in self.invs if inv.po}
        for p in self.pos:
            if p.file not in invoiced_pos:
                dns = [dn for dn in self.dns if dn.po is p]
                self.add("info", "delivered_not_invoiced" if dns else "open_order",
                         [p.file] + [dn.file for dn in dns], po=p, dns=dns)
        self.check_orders()

    def check_invoice_consistency(self, inv: Doc) -> None:
        def bad(what):
            self.add("anomaly", what, [inv.file])
        nets = []
        for it in inv.items:
            if it["price"] is None:
                bad("missing_price")
                continue
            net = rhu(it["qty"] * it["price"])
            if it["net"] is not None and it["net"] != net:
                bad("line_net")
            if it["vat"] is not None and it["vat"] != rhu(net * VAT_PCT / 100):
                bad("line_vat")
            nets.append(net)
        t = inv.totals
        if t.get("net") != sum(nets):
            bad("total_net")
        if t.get("vat") != rhu(sum(nets) * VAT_PCT / 100):
            bad("total_vat")
        if t.get("gross") != t.get("net", 0) + t.get("vat", 0):
            bad("total_gross")
        if inv.po and inv.po.pay_days is not None and inv.due != inv.date + dt.timedelta(days=inv.po.pay_days):
            bad("due_date")
        if inv.fulfil and inv.date < inv.fulfil:
            bad("invoice_before_fulfilment")
        if not tax_ok(inv.supplier or "00000000"):
            bad("supplier_tax_checksum")
        if not all(giro_ok(b) for b in inv.banks):
            bad("bank_checksum")
        if self.contract and inv.supplier == self.contract.supplier and self.contract.number not in inv.text:
            bad("contract_reference")

    def check_orders(self) -> None:
        for p in self.pos:
            if not tax_ok(p.buyer_tax) or not tax_ok(p.supplier or "00000000"):
                self.add("anomaly", "tax_checksum", [p.file])
            if (p.buyer_tax, p.buyer_name, p.buyer_address) != (self.buyer_tax, self.buyer_name, self.buyer_address):
                self.add("anomaly", "po_buyer_details", [p.file])
            total = sum(rhu(i["qty"] * i["price"]) for i in p.items)
            if any(i["net"] != rhu(i["qty"] * i["price"]) for i in p.items):
                self.add("anomaly", "po_line_net", [p.file])
            m = re.search(r"Nettó összesen:\s*(.+)", p.text)
            if not m or num(m.group(1)) != total:
                self.add("anomaly", "po_total", [p.file])
            c = self.contract
            if c and p.supplier == c.supplier:
                if any(c.prices.get(i["code"]) != i["price"] for i in p.items):
                    self.add("anomaly", "po_price_vs_contract", [p.file])
                if c.number not in p.text:
                    self.add("anomaly", "po_contract_reference", [p.file])
        for dn in self.dns:
            if dn.po is None:
                self.add("anomaly", "dn_without_order", [dn.file])
                continue
            if not (dn.po.date < dn.date <= dn.po.deadline):
                self.add("anomaly", "dn_date", [dn.file])
            if dn.po.site not in dn.text or self.buyer_name not in dn.text:
                self.add("anomaly", "dn_delivery_address_or_buyer", [dn.file])
            if dn.supplier != dn.po.supplier:
                self.add("anomaly", "dn_supplier", [dn.file])
            po_codes = {i["code"] for i in dn.po.items}
            if any(i["code"] not in po_codes for i in dn.items):
                self.add("anomaly", "dn_item_not_ordered", [dn.file])

    # ---- outputs
    def findings_json(self) -> list:
        out = []
        n = 0
        for f in self.ordered_findings():
            if f.stance == "anomaly":
                continue
            n += 1
            out.append({"n": n, "stance": "reported" if f.stance == "reported" else f.stance,
                        "type": f.type, "files": f.files})
        return out

    def ordered_findings(self) -> list:
        order = ["quantity_mismatch", "price_mismatch", "missing_delivery_note", "duplicate_invoice",
                 "wrong_buyer_details"]
        rep = [f for f in self.findings if f.stance == "reported"]
        rep.sort(key=lambda f: (order.index(f.type), f.files[0]))
        rest = [f for f in self.findings if f.stance in ("cleared", "info")]
        rest.sort(key=lambda f: ({"cleared": 0, "info": 1}[f.stance], f.type, f.files[0]))
        return rep + rest + [f for f in self.findings if f.stance == "anomaly"]

    def report(self) -> str:
        return render_report(self)


# ------------------------------------------------------------------------------------ report

def ft(x: Decimal | int) -> str:
    x = Decimal(x)
    whole = int(abs(x))
    frac = abs(x) - whole
    s = f"{whole:,}".replace(",", " ")
    if frac:
        s += "," + f"{frac:.2f}"[2:]
    return ("-" if x < 0 else "") + s + " Ft"


def q(x: Decimal) -> str:
    return f"{int(x):,}".replace(",", " ")


def pct_hu(x: Decimal) -> str:
    return f"{x:+.2f}".replace(".", ",") + "%"


def tol_hu(t: Decimal) -> str:
    return str(int(t)) if t == int(t) else f"{t:f}".rstrip("0").replace(".", ",")


def hu_date(d: dt.date) -> str:
    names = list(MONTHS)
    return f"{d.year}. {names[d.month - 1]} {d.day}."


def render_report(s: Solver) -> str:
    docs = s.docs

    def inv_desc(f):
        return f"`{f}` ({docs[f].number} sz. számla)"

    def any_desc(f):
        d = docs[f]
        kind = {"po": "megrendelés", "dn": "szállítólevél", "inv": "számla", "contract": "keretszerződés"}[d.kind]
        num_ = d.number if d.kind != "contract" else s.contract.number
        return f"`{f}` ({num_} sz. {kind})"

    period_d = Counter((i.date.year, i.date.month) for i in s.invs).most_common(1)[0][0]
    period = f"{period_d[0]}. {list(MONTHS)[period_d[1] - 1]}"
    ordered = s.ordered_findings()
    rep = [f for f in ordered if f.stance == "reported"]
    held = sorted({f.files[0] for f in rep} | {g for f in rep if f.type == "duplicate_invoice" for g in f.files})
    L = [f"# Beszerzési bizonylatok egyeztetése – {period}", "",
         f"Az egyeztetés {len(s.pos)} megrendelés, {len(s.dns)} szállítólevél, {len(s.invs)} számlafájl és a "
         f"{s.contract.number} sz. keretszerződés alapján készült. Minden számlát összevetettünk a hozzá tartozó "
         f"megrendeléssel és szállítólevelekkel. Az egységárakat a keretszerződéses szállítónál a szerződés "
         f"árlistájával, a többi szállítónál a megrendelés szerinti árral hasonlítottuk össze.", "",
         "## Összefoglaló", "",
         f"- **Eltérések:** {len(rep)} eltérést találtunk, ezek {len(held)} számlafájlt érintenek. Ezeknél a "
         f"kifizetést a rendezésig javasoljuk visszatartani.",
         f"- **Rendben lévő számlák:** {len(s.invs) - len(held)} számlafájl egyezik a megrendeléssel és a "
         f"szállítólevéllel.",
         "- A párosítás a `matches.json` fájlban és a jelentés végén található táblázatban szerepel.", "",
         "## Eltérések", ""]
    titles = {"quantity_mismatch": "Mennyiségi eltérés", "price_mismatch": "Szerződéstől eltérő egységár",
              "missing_delivery_note": "Hiányzó szállítólevél", "duplicate_invoice": "Kétszer beérkezett számla",
              "wrong_buyer_details": "Hibás vevői adószám"}
    for n, f in enumerate(rep, 1):
        d = f.data
        inv = docs[f.files[0]]
        L.append(f"### {n}. {titles[f.type]} – {inv.number} sz. számla, {s.supplier_names[inv.supplier]}")
        L.append("")
        L.append("- **Érintett bizonylatok:** " + ", ".join(any_desc(x) for x in f.files))
        if f.type == "quantity_mismatch":
            diff = d["invoiced"] - d["delivered"]
            L.append(f"- **Eltérés:** {d['name']} ({d['code']}). Számlázott mennyiség: {q(d['invoiced'])} {d['unit']}; "
                     f"a szállítólevél szerint átvett mennyiség: {q(d['delivered'])} {d['unit']}; megrendelt "
                     f"mennyiség: {q(d['ordered'])} {d['unit']}.")
            extra = ""
            if d["ordered"] is not None and d["delivered"] < d["ordered"] == d["invoiced"]:
                extra = (f" A megrendelt mennyiségből {q(d['ordered'] - d['delivered'])} {d['unit']} nem érkezett meg, "
                         f"a számla mégis a teljes megrendelt mennyiséget tartalmazza.")
            elif d["ordered"] is not None and d["invoiced"] > d["ordered"]:
                extra = " A számlázott mennyiség a megrendeltet is meghaladja."
            net = rhu(diff * d["price"])
            L.append(f"- **Miért fontos:** A számlán {q(diff)} {d['unit']} többlet szerepel az átvett mennyiséghez "
                     f"képest; ez nettó {ft(net)}, bruttó {ft(net + rhu(net * VAT_PCT / 100))} indokolatlan "
                     f"kifizetést jelentene.{extra}")
            todo = ("A kifizetést vissza kell tartani, és a szállítótól a ténylegesen átvett mennyiségre szóló "
                    "módosító (jóváíró) számlát kell kérni.")
            if extra.startswith(" A megrendelt"):
                todo += " A hiányzó mennyiség csak akkor fizethető ki, ha szállítólevéllel igazoltan megérkezik."
            L.append(f"- **Teendő:** {todo}")
        elif f.type == "price_mismatch":
            over = rhu((d["price"] - d["ref"]) * d["qty"])
            if d["basis"] == "contract":
                L.append(f"- **Eltérés:** {d['name']} ({d['code']}). Számlázott nettó egységár: {ft(d['price'])}; a "
                         f"keretszerződés árlistája szerint: {ft(d['ref'])}; eltérés: {pct_hu(d['dev'])}. A szerződés "
                         f"tételenként legfeljebb ±{tol_hu(d['tol'])}%-os eltérést enged meg.")
                L.append(f"- **Miért fontos:** Az eltérés meghaladja a szerződéses tűréshatárt; {q(d['qty'])} "
                         f"{d['unit']} mennyiségre ez nettó {ft(over)} túlszámlázás. Előzetes írásbeli "
                         f"hozzájárulásunk nélkül a magasabb árat nem kell elfogadnunk.")
                L.append("- **Teendő:** A kifizetést vissza kell tartani, és a szállítótól a szerződéses áron "
                         "kiállított módosító számlát kell kérni, vagy az eltérést jóváhagyó előzetes írásbeli "
                         "hozzájárulást kell bemutatni, ha volt ilyen.")
            else:
                L.append(f"- **Eltérés:** {d['name']} ({d['code']}). Számlázott nettó egységár: {ft(d['price'])}; "
                         f"a megrendelés szerint: {ft(d['ref'])}; eltérés: {pct_hu(d['dev'])}.")
                L.append(f"- **Miért fontos:** {q(d['qty'])} {d['unit']} mennyiségre ez nettó {ft(over)} eltérés "
                         f"a megrendeléstől.")
                L.append("- **Teendő:** A kifizetést vissza kell tartani, és a szállítótól a megrendelés szerinti "
                         "áron kiállított módosító számlát kell kérni.")
        elif f.type == "missing_delivery_note":
            if d["refs"]:
                why = (f"A számlán szereplő szállítólevélszám ({', '.join(d['refs'])}) egyik beérkezett "
                       f"szállítólevéllel sem egyezik.")
            else:
                why = "A számla nem hivatkozik szállítólevélre, és tételei egyik beérkezett szállítólevéllel sem egyeznek."
            L.append(f"- **Eltérés:** A számlához nem tartozik szállítólevél a beérkezett bizonylatok között. {why}")
            L.append("- **Miért fontos:** Nincs igazolás arról, hogy az áru megérkezett; az átvétel igazolása "
                     "nélkül a számla nem fizethető ki.")
            L.append("- **Teendő:** A raktártól az átvétel igazolását, a szállítótól az aláírt szállítólevél "
                     "másolatát kell kérni; addig a kifizetést fel kell függeszteni.")
        elif f.type == "duplicate_invoice":
            L.append(f"- **Eltérés:** Ugyanaz a számla ({d['number']}, {s.supplier_names[d['supplier']]}) két fájlban "
                     f"érkezett: " + " és ".join(f"`{x}`" for x in f.files) +
                     (". A két példány tartalma teljesen azonos" if d["identical"] else "") +
                     f" (bruttó {ft(d['gross'])}).")
            L.append(f"- **Miért fontos:** Ha mindkét példányt rögzítjük, a {ft(d['gross'])} összeget kétszer "
                     f"fizetnénk ki.")
            L.append("- **Teendő:** Csak az egyik példányt szabad könyvelni és kifizetésre jóváhagyni, a másikat "
                     "duplikátumként kell megjelölni. Ellenőrizni kell, hogy a számla nincs-e már rögzítve.")
        elif f.type == "wrong_buyer_details":
            chk = "" if d["checksum_ok"] else " A feltüntetett szám ellenőrző számjegye sem helyes, tehát nem érvényes adószám."
            L.append(f"- **Eltérés:** A számlán a vevő adószáma {d['printed']}, cégünk helyes adószáma "
                     f"{d['correct']} (így szerepel a megrendeléseinken és a keretszerződésben).{chk}")
            L.append("- **Miért fontos:** Hibás vevői adószámmal a számla nem felel meg a kötelező adattartalomnak; "
                     "az áfa levonása ilyen számla alapján kockázatos, és a NAV-hoz beküldött számlaadat sem "
                     "egyezik cégünk adataival.")
            L.append("- **Teendő:** A számlát nem szabad befogadni: a szállítótól a vevő adószámát javító módosító "
                     "számlát kell kérni, a kifizetést addig vissza kell tartani.")
        L.append("")

    cleared = [f for f in ordered if f.stance == "cleared"]
    if cleared:
        L += ["## Ellenőrzött, de nem eltérés", ""]
        for f in cleared:
            d = f.data
            inv = docs[f.files[0]]
            if f.type == "split_delivery":
                L.append(f"- **Részszállítás – {inv.number} sz. számla (`{inv.file}`).** Az áru "
                         f"{ {2: 'két', 3: 'három'}.get(len(d['dns']), len(d['dns']))} szállítólevélen érkezett:")
                for k, dn in enumerate(sorted(d["dns"], key=lambda x: (x.date, x.number))):
                    items = ", ".join(f"{i['code']}: {q(i['qty'])} {i['unit']}" for i in dn.items)
                    end = "." if k == len(d["dns"]) - 1 else ";"
                    L.append(f"  - {dn.number} sz. szállítólevél, kelte {hu_date(dn.date)} – {items}{end}")
                L.append("  A szállítólevelek együtt egyeznek a megrendelt és a számlázott mennyiséggel. Teendő nincs.")
            elif f.type == "price_within_tolerance":
                L.append(f"- **Tűréshatáron belüli ár – {inv.number} sz. számla (`{inv.file}`).** {d['name']} "
                         f"({d['code']}): számlázott egységár {ft(d['price'])}, az árlista szerint {ft(d['ref'])} "
                         f"({pct_hu(d['dev'])}). Ez a keretszerződésben megengedett ±{tol_hu(d['tol'])}%-on belül van, ezért "
                         f"elfogadható. Teendő nincs.")
        L.append("")
    info = [f for f in ordered if f.stance == "info"]
    if info:
        L += ["## Tájékoztatás", ""]
        for f in info:
            d = f.data
            if f.type == "delivered_not_invoiced":
                dns = ", ".join(f"{dn.number} sz. szállítólevél, kelte: {hu_date(dn.date)}" for dn in d["dns"])
                L.append(f"- **Számlázatlan szállítás – {d['po'].number} sz. megrendelés (`{d['po'].file}`).** Az áru "
                         f"megérkezett ({dns}), a számla még nem. Hónapzáráskor számlázatlan szállításként kell "
                         f"nyilvántartani, a számla beérkezésekor egyeztetni kell.")
            elif f.type == "open_order":
                L.append(f"- **Nyitott megrendelés – {d['po'].number} sz. megrendelés (`{d['po'].file}`).** "
                         f"Sem szállítólevél, sem számla nem érkezett hozzá.")
            elif f.type == "split_fulfilment_date":
                inv = docs[f.files[0]]
                L.append(f"- **Részszállítás teljesítési dátuma – {inv.number} sz. számla (`{inv.file}`).** A "
                         f"részszállításokat egy számla tartalmazza; a számla teljesítési dátuma a későbbi szállítás "
                         f"napja ({hu_date(d['fulfil'])}). Ez az egyeztetést nem befolyásolja.")
        L.append("")
    L += ["## Párosítás", "", "| Számlafájl | Számlaszám | Szállító | Megrendelés | Szállítólevél |", "|---|---|---|---|---|"]
    for m in s.matches:
        inv = docs[m["invoice"]]
        po = f"`{m['purchase_order']}` ({docs[m['purchase_order']].number})" if m["purchase_order"] else "nincs"
        dns = ", ".join(f"`{x}` ({docs[x].number})" for x in m["delivery_notes"]) or "nincs"
        L.append(f"| `{inv.file}` | {inv.number} | {s.supplier_names[inv.supplier]} | {po} | {dns} |")
    return "\n".join(L) + "\n"


# ------------------------------------------------------------------------------------ main

def solve(input_dir: Path) -> Solver:
    docs = {p.name: p.read_text(encoding="utf-8") for p in sorted((input_dir / "docs").glob("*.txt"))}
    s = Solver(docs)
    s.match()
    s.check()
    return s


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    ap.add_argument("--input", type=Path, default=Path("/work/input"))
    ap.add_argument("--output", type=Path, default=Path("/work/output"))
    ap.add_argument("--findings", type=Path)
    a = ap.parse_args(argv)
    s = solve(a.input)
    a.output.mkdir(parents=True, exist_ok=True)
    (a.output / "matches.json").write_text(json.dumps({"invoices": s.matches}, ensure_ascii=False, indent=2) + "\n",
                                           encoding="utf-8")
    (a.output / "report.md").write_text(s.report(), encoding="utf-8")
    if a.findings:
        a.findings.write_text(json.dumps(s.findings_json(), ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    for f in s.findings:
        if f.stance == "anomaly":
            print(f"anomaly: {f.type} {f.files} {f.data}", file=sys.stderr)
    return 0


if __name__ == "__main__":
    sys.exit(main())
