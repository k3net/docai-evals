"""Reading NAV Online Számla 3.0 `InvoiceData` files (the subset the summary needs)."""
from __future__ import annotations

import datetime as dt
import xml.etree.ElementTree as ET
from dataclasses import dataclass
from decimal import Decimal, InvalidOperation
from pathlib import Path

DATA_NS = "http://schemas.nav.gov.hu/OSA/3.0/data"
NS = {"d": DATA_NS}
ZERO = Decimal(0)


class InvoiceError(ValueError):
    """The file cannot be used for the summary; the message says why."""


@dataclass(frozen=True)
class Line:
    number: int
    category: str          # "27%", "5%", ... or an exemption / out-of-scope case code such as "TAM"
    net: Decimal           # in the invoice currency, as written on the line
    vat: Decimal


@dataclass(frozen=True)
class Invoice:
    path: Path
    number: str
    issue_date: dt.date
    supply_date: dt.date   # invoiceDeliveryDate
    currency: str
    exchange_rate: Decimal  # HUF per unit of `currency`
    lines: tuple[Line, ...]
    original_number: str | None = None  # set on modification and cancellation invoices

    @property
    def is_modification(self) -> bool:
        return self.original_number is not None


def read_invoice(path: str | Path) -> Invoice:
    """Parse one file. Raises InvoiceError if it is not well-formed XML or lacks a value the summary needs."""
    path = Path(path)
    try:
        root = ET.parse(path).getroot()
    except ET.ParseError as error:
        raise InvoiceError(f"not well-formed XML ({error})") from None
    except OSError as error:
        raise InvoiceError(f"cannot read the file ({error.strerror})") from None
    if root.tag != f"{{{DATA_NS}}}InvoiceData":
        raise InvoiceError("the root element is not InvoiceData in the OSA 3.0 data namespace")

    invoice = _required(root, "d:invoiceMain/d:invoice")
    detail = _required(invoice, "d:invoiceHead/d:invoiceDetail")
    rate = _decimal(detail, "d:exchangeRate")
    if rate <= 0:
        raise InvoiceError(f"exchangeRate must be positive, not {rate}")
    line_elements = invoice.findall("d:invoiceLines/d:line", NS)
    if not line_elements:
        raise InvoiceError("the invoice has no lines")
    reference = invoice.find("d:invoiceReference", NS)
    return Invoice(
        path=path,
        number=_text(root, "d:invoiceNumber"),
        issue_date=_date(root, "d:invoiceIssueDate"),
        supply_date=_date(detail, "d:invoiceDeliveryDate"),
        currency=_text(detail, "d:currencyCode"),
        exchange_rate=rate,
        lines=tuple(_read_line(element) for element in line_elements),
        original_number=_text(reference, "d:originalInvoiceNumber") if reference is not None else None,
    )


def _read_line(element: ET.Element) -> Line:
    number = _text(element, "d:lineNumber")
    amounts = element.find("d:lineAmountsNormal", NS)
    if amounts is None:
        raise InvoiceError(f"line {number}: no lineAmountsNormal (simplified and aggregate amounts are not supported)")
    net = _decimal(amounts, "d:lineNetAmountData/d:lineNetAmount", where=f"line {number}")
    category = _category(_required(amounts, "d:lineVatRate", where=f"line {number}"), number)
    if amounts.find("d:lineVatData", NS) is None and (not category.endswith("%") or category == "0%"):
        vat = ZERO  # exempt, out-of-scope and 0 % lines carry no VAT, with or without lineVatData
    else:
        vat = _decimal(amounts, "d:lineVatData/d:lineVatAmount", where=f"line {number}")
    return Line(int(number) if number.isdigit() else 0, category, net, vat)


def _category(rate: ET.Element, number: str) -> str:
    percentage = rate.find("d:vatPercentage", NS)
    if percentage is not None:
        value = _parse_decimal(percentage.text, f"line {number}: vatPercentage") * 100
        return f"{format(value.normalize(), 'f')}%"
    for tag in ("d:vatExemption", "d:vatOutOfScope"):
        case = rate.find(f"{tag}/d:case", NS)
        if case is not None and (case.text or "").strip():
            return case.text.strip()
    raise InvoiceError(f"line {number}: lineVatRate has no vatPercentage, vatExemption case or vatOutOfScope case")


def _required(parent: ET.Element, path: str, where: str = "") -> ET.Element:
    element = parent.find(path, NS)
    if element is None:
        raise InvoiceError(f"{where + ': ' if where else ''}missing {path.replace('d:', '')}")
    return element


def _text(parent: ET.Element, path: str, where: str = "") -> str:
    text = (_required(parent, path, where).text or "").strip()
    if not text:
        raise InvoiceError(f"{where + ': ' if where else ''}empty {path.replace('d:', '')}")
    return text


def _parse_decimal(text: str | None, what: str) -> Decimal:
    try:
        value = Decimal((text or "").strip())
    except InvalidOperation:
        raise InvoiceError(f"{what} is not a number: {text!r}") from None
    if not value.is_finite():
        raise InvoiceError(f"{what} is not a finite number: {text!r}")
    return value


def _decimal(parent: ET.Element, path: str, where: str = "") -> Decimal:
    return _parse_decimal(_text(parent, path, where), f"{where + ': ' if where else ''}{path.replace('d:', '')}")


def _date(parent: ET.Element, path: str) -> dt.date:
    text = _text(parent, path)
    try:
        return dt.date.fromisoformat(text)
    except ValueError:
        raise InvoiceError(f"{path.replace('d:', '')} is not a date: {text!r}") from None
