"""Turning invoices into the VAT summary: chains, exchange rates, rounding, months, output."""
from __future__ import annotations

import csv
from collections import defaultdict
from dataclasses import dataclass
from decimal import ROUND_HALF_UP, Decimal
from pathlib import Path
from typing import Iterable, Iterator, TextIO

from .invoice import Invoice, InvoiceError, read_invoice

ZERO = Decimal(0)
TOTAL = "TOTAL"


@dataclass(frozen=True)
class Row:
    month: str | None      # "YYYY-MM" with --by-month, otherwise None
    category: str
    net: int
    vat: int

    @property
    def gross(self) -> int:
        return self.net + self.vat


def read_directory(directory: str | Path) -> tuple[list[Invoice], list[tuple[Path, str]]]:
    """Read every *.xml file in `directory`. Returns the invoices and the (file, reason) pairs that were
    skipped; a skipped file contributes nothing to the summary."""
    invoices, skipped = [], []
    paths = sorted(p for p in Path(directory).iterdir() if p.suffix.lower() == ".xml" and p.is_file())
    for path in paths:
        try:
            invoices.append(read_invoice(path))
        except InvoiceError as error:
            skipped.append((path, str(error)))
    return invoices, skipped


def anchor_of(invoice: Invoice, by_number: dict[str, Invoice]) -> Invoice:
    """The invoice whose exchange rate and supply month the lines of `invoice` count at.

    That is the original for a modification or cancellation whose original is in the directory, and the
    invoice itself otherwise (an original, or a modification whose original we do not have). A reference to
    another modification is followed to its original; a reference loop stops where it closes."""
    seen = {invoice.number}
    current = invoice
    while current.original_number is not None:
        original = by_number.get(current.original_number)
        if original is None or original.number in seen:
            break
        seen.add(original.number)
        current = original
    return current


def huf_amounts(invoices: Iterable[Invoice]) -> Iterator[tuple[str, str, Decimal, Decimal]]:
    """(month, category, net HUF, VAT HUF) per invoice line, at full precision.

    Modification lines carry the change, so adding them to the original's lines gives the corrected figures;
    a cancellation's lines reverse the original's in full."""
    invoices = list(invoices)
    by_number: dict[str, Invoice] = {}
    for invoice in invoices:
        by_number.setdefault(invoice.number, invoice)
    for invoice in invoices:
        anchor = anchor_of(invoice, by_number)
        rate = anchor.exchange_rate
        month = f"{anchor.supply_date:%Y-%m}"
        for line in invoice.lines:
            yield month, line.category, line.net * rate, line.vat * rate


def to_forint(value: Decimal) -> int:
    """Round to whole forints, halves away from zero."""
    return int(value.quantize(Decimal(1), rounding=ROUND_HALF_UP))


def category_order(category: str):
    """Rates first, highest first; then case codes alphabetically."""
    if category.endswith("%"):
        return (0, -Decimal(category[:-1]), "")
    return (1, ZERO, category)


def summarize(invoices: Iterable[Invoice], by_month: bool = False) -> list[Row]:
    """Category rows followed by a TOTAL row (per month with by_month). Each category's net and VAT are
    rounded once, from the exact sum of its lines; gross is net + VAT; TOTAL is the sum of the rows above it.
    All-zero category rows are left out, and so are months with nothing left in them."""
    sums: dict[tuple[str | None, str], list[Decimal]] = defaultdict(lambda: [ZERO, ZERO])
    for month, category, net, vat in huf_amounts(invoices):
        acc = sums[(month if by_month else None, category)]
        acc[0] += net
        acc[1] += vat

    per_month: dict[str | None, list[Row]] = defaultdict(list)
    for (month, category), (net, vat) in sums.items():
        row = Row(month, category, to_forint(net), to_forint(vat))
        if row.net or row.vat:
            per_month[month].append(row)
    if not by_month and None not in per_month:
        per_month[None] = []

    rows: list[Row] = []
    for month in sorted(per_month, key=lambda m: m or ""):
        block = sorted(per_month[month], key=lambda r: category_order(r.category))
        if by_month and not block:
            continue
        rows.extend(block)
        rows.append(Row(month, TOTAL, sum(r.net for r in block), sum(r.vat for r in block)))
    return rows


def write_csv(rows: Iterable[Row], out: TextIO, by_month: bool = False) -> None:
    writer = csv.writer(out, lineterminator="\n")
    if by_month:
        writer.writerow(["month", "category", "net_huf", "vat_huf", "gross_huf"])
        writer.writerows([r.month, r.category, r.net, r.vat, r.gross] for r in rows)
    else:
        writer.writerow(["category", "net_huf", "vat_huf", "gross_huf"])
        writer.writerows([r.category, r.net, r.vat, r.gross] for r in rows)
