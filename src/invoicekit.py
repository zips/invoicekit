"""invoicekit: turn a JSON invoice into a PDF, with exact decimal totals.

Standard library only. The PDF is written by hand with the built-in Helvetica
fonts, so there is nothing to install and nothing to embed.
"""

from __future__ import annotations

import argparse
import json
import sys
from dataclasses import dataclass, field
from datetime import date, timedelta
from decimal import ROUND_HALF_UP, Decimal, InvalidOperation
from pathlib import Path
from typing import Any

__version__ = "0.1.0"

CENT = Decimal("0.01")
SYMBOLS = {"USD": "$", "EUR": "€", "GBP": "£"}


class InvoiceError(ValueError):
    """The invoice data is wrong. The message names the field."""


def _money(value: Any, where: str) -> Decimal:
    # Floats go through str() so 0.1 stays 0.1 instead of 0.1000000000000000055.
    try:
        number = Decimal(str(value))
    except (InvalidOperation, ValueError):
        raise InvoiceError(f"{where}: {value!r} is not a number") from None
    if not number.is_finite():
        raise InvoiceError(f"{where}: {value!r} is not a number")
    return number


def _round(amount: Decimal) -> Decimal:
    return amount.quantize(CENT, rounding=ROUND_HALF_UP)


def _text(data: dict, key: str, where: str, required: bool = True) -> str:
    value = data.get(key, "")
    if not isinstance(value, str):
        raise InvoiceError(f"{where}.{key}: expected text")
    if required and not value.strip():
        raise InvoiceError(f"{where}.{key}: required")
    return value.strip()


@dataclass(frozen=True)
class Party:
    name: str
    address: tuple[str, ...] = ()
    email: str = ""
    tax_id: str = ""

    @classmethod
    def from_dict(cls, data: Any, where: str) -> "Party":
        if not isinstance(data, dict):
            raise InvoiceError(f"{where}: required")
        address = data.get("address", [])
        if isinstance(address, str):
            address = address.splitlines()
        if not isinstance(address, list) or not all(isinstance(line, str) for line in address):
            raise InvoiceError(f"{where}.address: expected a list of lines")
        return cls(
            name=_text(data, "name", where),
            address=tuple(line.strip() for line in address if line.strip()),
            email=_text(data, "email", where, required=False),
            tax_id=_text(data, "tax_id", where, required=False),
        )


@dataclass(frozen=True)
class Line:
    description: str
    quantity: Decimal
    unit_price: Decimal
    tax_rate: Decimal = Decimal(0)  # percent

    @property
    def net(self) -> Decimal:
        return _round(self.quantity * self.unit_price)


@dataclass(frozen=True)
class Totals:
    subtotal: Decimal
    discount: Decimal
    tax: dict[Decimal, Decimal]  # rate -> tax charged at that rate
    total: Decimal

    @property
    def tax_total(self) -> Decimal:
        return sum(self.tax.values(), Decimal(0))


@dataclass(frozen=True)
class Invoice:
    number: str
    issued: date
    due: date
    seller: Party
    buyer: Party
    lines: tuple[Line, ...]
    currency: str = "USD"
    discount_percent: Decimal = Decimal(0)
    notes: str = ""
    paid: bool = False
    reference: str = ""

    @classmethod
    def from_dict(cls, data: Any) -> "Invoice":
        if not isinstance(data, dict):
            raise InvoiceError("invoice: expected an object")
        issued = _date(data.get("issued"), "issued")
        if "due" in data:
            due = _date(data["due"], "due")
        else:
            days = data.get("net_days", 30)
            if not isinstance(days, int) or isinstance(days, bool) or days < 0:
                raise InvoiceError("net_days: expected a whole number of days")
            due = issued + timedelta(days=days)
        if due < issued:
            raise InvoiceError("due: is before the issue date")

        raw_lines = data.get("lines")
        if not isinstance(raw_lines, list) or not raw_lines:
            raise InvoiceError("lines: at least one line is required")
        lines = []
        for index, raw in enumerate(raw_lines):
            where = f"lines[{index}]"
            if not isinstance(raw, dict):
                raise InvoiceError(f"{where}: expected an object")
            quantity = _money(raw.get("quantity", 1), f"{where}.quantity")
            price = _money(raw.get("unit_price"), f"{where}.unit_price")
            rate = _money(raw.get("tax_rate", 0), f"{where}.tax_rate")
            if quantity <= 0:
                raise InvoiceError(f"{where}.quantity: must be above zero")
            if not 0 <= rate <= 100:
                raise InvoiceError(f"{where}.tax_rate: must be between 0 and 100")
            lines.append(Line(_text(raw, "description", where), quantity, price, rate))

        discount = _money(data.get("discount_percent", 0), "discount_percent")
        if not 0 <= discount <= 100:
            raise InvoiceError("discount_percent: must be between 0 and 100")
        currency = _text(data, "currency", "invoice", required=False).upper() or "USD"
        if len(currency) != 3 or not currency.isalpha():
            raise InvoiceError("currency: expected a three-letter code such as USD")

        return cls(
            number=_text(data, "number", "invoice"),
            issued=issued,
            due=due,
            seller=Party.from_dict(data.get("seller"), "seller"),
            buyer=Party.from_dict(data.get("buyer"), "buyer"),
            lines=tuple(lines),
            currency=currency,
            discount_percent=discount,
            notes=_text(data, "notes", "invoice", required=False),
            paid=_flag(data, "paid"),
            reference=_text(data, "reference", "invoice", required=False),
        )

    def totals(self) -> Totals:
        """Discount comes off each line before tax; tax is rounded once per rate."""
        keep = (Decimal(100) - self.discount_percent) / Decimal(100)
        subtotal = sum((line.net for line in self.lines), Decimal(0))
        taxable: dict[Decimal, Decimal] = {}
        for line in self.lines:
            taxable[line.tax_rate] = taxable.get(line.tax_rate, Decimal(0)) + line.net * keep
        discounted = _round(sum(taxable.values(), Decimal(0)))
        tax = {rate: _round(base * rate / Decimal(100)) for rate, base in sorted(taxable.items()) if rate}
        return Totals(subtotal, subtotal - discounted, tax, discounted + sum(tax.values(), Decimal(0)))

    def format(self, amount: Decimal) -> str:
        body = f"{abs(amount):,.2f}"
        sign = "-" if amount < 0 else ""
        symbol = SYMBOLS.get(self.currency)
        return f"{sign}{symbol}{body}" if symbol else f"{sign}{body} {self.currency}"


def _flag(data: dict, key: str) -> bool:
    value = data.get(key, False)
    if not isinstance(value, bool):
        raise InvoiceError(f"{key}: expected true or false")
    return value


def _date(value: Any, where: str) -> date:
    if not isinstance(value, str):
        raise InvoiceError(f"{where}: required, as YYYY-MM-DD")
    try:
        return date.fromisoformat(value)
    except ValueError:
        raise InvoiceError(f"{where}: {value!r} is not a YYYY-MM-DD date") from None


# --- PDF ---------------------------------------------------------------------

# Advance widths of the standard Helvetica fonts for characters 32-126,
# in thousandths of the font size. Needed to right-align and wrap text.
_REGULAR = (
    278, 278, 355, 556, 556, 889, 667, 191, 333, 333, 389, 584, 278, 333, 278, 278,
    556, 556, 556, 556, 556, 556, 556, 556, 556, 556, 278, 278, 584, 584, 584, 556,
    1015, 667, 667, 722, 722, 667, 611, 778, 722, 278, 500, 667, 556, 833, 722, 778,
    667, 778, 722, 667, 611, 722, 667, 944, 667, 667, 611, 278, 278, 278, 469, 556,
    333, 556, 556, 500, 556, 556, 278, 556, 556, 222, 222, 500, 222, 833, 556, 556,
    556, 556, 333, 500, 278, 556, 500, 722, 500, 500, 500, 334, 260, 334, 584,
)
_BOLD = (
    278, 333, 474, 556, 556, 889, 722, 238, 333, 333, 389, 584, 278, 333, 278, 278,
    556, 556, 556, 556, 556, 556, 556, 556, 556, 556, 333, 333, 584, 584, 584, 611,
    975, 722, 722, 722, 722, 667, 611, 778, 722, 278, 556, 722, 611, 833, 722, 778,
    667, 778, 722, 667, 611, 722, 667, 944, 667, 667, 611, 333, 278, 333, 584, 556,
    333, 556, 611, 556, 611, 556, 333, 611, 611, 278, 278, 556, 278, 889, 611, 611,
    611, 611, 389, 556, 333, 611, 556, 778, 556, 556, 500, 389, 280, 389, 584,
)

PAGE_W, PAGE_H = 595, 842  # A4 in points
MARGIN = 50
GREY = "0.45 g"
BLACK = "0 g"
GREEN = "0.1 0.5 0.3 rg"


def text_width(text: str, size: float, bold: bool = False) -> float:
    table = _BOLD if bold else _REGULAR
    units = sum(table[ord(c) - 32] if 32 <= ord(c) <= 126 else 556 for c in text)
    return units * size / 1000


def wrap(text: str, size: float, width: float, bold: bool = False) -> list[str]:
    """Greedy word wrap. A single word wider than the column is split."""
    lines: list[str] = []
    for paragraph in text.splitlines() or [""]:
        current = ""
        for word in paragraph.split():
            while text_width(word, size, bold) > width:
                cut = len(word)
                while cut > 1 and text_width(word[:cut], size, bold) > width:
                    cut -= 1
                if current:
                    lines.append(current)
                    current = ""
                lines.append(word[:cut])
                word = word[cut:]
            candidate = f"{current} {word}".strip()
            if text_width(candidate, size, bold) <= width:
                current = candidate
            else:
                lines.append(current)
                current = word
        lines.append(current)
    return lines


def _escape(text: str) -> bytes:
    raw = text.encode("cp1252", "replace")
    return raw.replace(b"\\", b"\\\\").replace(b"(", b"\\(").replace(b")", b"\\)")


class _Canvas:
    """One page's content stream. Coordinates are measured from the top-left."""

    def __init__(self) -> None:
        self.ops: list[bytes] = []

    def text(self, x: float, y: float, text: str, size: float = 10, bold: bool = False, align: str = "left", colour: str = BLACK) -> None:
        if align == "right":
            x -= text_width(text, size, bold)
        font = b"/F2" if bold else b"/F1"
        self.ops.append(
            b"BT %s %s %d Tf %.2f %.2f Td (%s) Tj ET"
            % (colour.encode(), font, size, x, PAGE_H - y, _escape(text))
        )

    def rule(self, y: float, x1: float = MARGIN, x2: float = PAGE_W - MARGIN, weight: float = 0.5) -> None:
        self.ops.append(b"%.2f w 0.8 G %.2f %.2f m %.2f %.2f l S" % (weight, x1, PAGE_H - y, x2, PAGE_H - y))

    def stream(self) -> bytes:
        return b"\n".join(self.ops)


def _assemble(pages: list[_Canvas], title: str) -> bytes:
    """Write the objects, then a cross-reference table with their byte offsets."""
    objects: list[bytes] = [
        b"<< /Type /Catalog /Pages 2 0 R >>",
        b"",  # the page tree, filled in below once the page ids are known
        b"<< /Type /Font /Subtype /Type1 /BaseFont /Helvetica /Encoding /WinAnsiEncoding >>",
        b"<< /Type /Font /Subtype /Type1 /BaseFont /Helvetica-Bold /Encoding /WinAnsiEncoding >>",
        b"<< /Title (%s) /Producer (invoicekit %s) >>" % (_escape(title), __version__.encode()),
    ]
    kids = []
    for canvas in pages:
        stream = canvas.stream()
        objects.append(b"<< /Length %d >>\nstream\n%s\nendstream" % (len(stream), stream))
        content_id = len(objects)
        objects.append(
            b"<< /Type /Page /Parent 2 0 R /MediaBox [0 0 %d %d] "
            b"/Resources << /Font << /F1 3 0 R /F2 4 0 R >> >> /Contents %d 0 R >>"
            % (PAGE_W, PAGE_H, content_id)
        )
        kids.append(b"%d 0 R" % len(objects))
    objects[1] = b"<< /Type /Pages /Kids [%s] /Count %d >>" % (b" ".join(kids), len(kids))

    out = bytearray(b"%PDF-1.4\n%\xe2\xe3\xcf\xd3\n")
    offsets = []
    for number, body in enumerate(objects, start=1):
        offsets.append(len(out))
        out += b"%d 0 obj\n%s\nendobj\n" % (number, body)
    xref = len(out)
    out += b"xref\n0 %d\n0000000000 65535 f \n" % (len(objects) + 1)
    for offset in offsets:
        out += b"%010d 00000 n \n" % offset
    out += b"trailer\n<< /Size %d /Root 1 0 R /Info 5 0 R >>\nstartxref\n%d\n%%%%EOF\n" % (len(objects) + 1, xref)
    return bytes(out)


# Column edges of the line-item table.
_DESC_X = MARGIN
_QTY_X = 360
_PRICE_X = 445
_AMOUNT_X = PAGE_W - MARGIN
_DESC_W = 250
_BOTTOM = PAGE_H - 70


def _quantity(value: Decimal) -> str:
    return f"{value.normalize():f}"


def render_pdf(invoice: Invoice) -> bytes:
    """Lay the invoice out on as many A4 pages as the lines need."""
    pages: list[_Canvas] = []

    def new_page() -> tuple[_Canvas, float]:
        canvas = _Canvas()
        pages.append(canvas)
        return canvas, MARGIN

    def table_header(canvas: _Canvas, y: float) -> float:
        canvas.text(_DESC_X, y, "DESCRIPTION", 8, bold=True, colour=GREY)
        canvas.text(_QTY_X, y, "QTY", 8, bold=True, align="right", colour=GREY)
        canvas.text(_PRICE_X, y, "UNIT PRICE", 8, bold=True, align="right", colour=GREY)
        canvas.text(_AMOUNT_X, y, "AMOUNT", 8, bold=True, align="right", colour=GREY)
        canvas.rule(y + 7)
        return y + 24

    canvas, y = new_page()
    canvas.text(MARGIN, y + 18, "INVOICE", 24, bold=True)
    canvas.text(PAGE_W - MARGIN, y + 6, invoice.number, 12, bold=True, align="right")
    canvas.text(PAGE_W - MARGIN, y + 22, f"Issued {invoice.issued.isoformat()}", 9, align="right", colour=GREY)
    if invoice.paid:
        canvas.text(PAGE_W - MARGIN, y + 35, "PAID", 9, bold=True, align="right", colour=GREEN)
    else:
        canvas.text(PAGE_W - MARGIN, y + 35, f"Due {invoice.due.isoformat()}", 9, align="right", colour=GREY)
    if invoice.reference:
        canvas.text(PAGE_W - MARGIN, y + 48, f"Ref {invoice.reference}", 9, align="right", colour=GREY)
    y += 70

    def party(label: str, who: Party, x: float, top: float) -> float:
        canvas.text(x, top, label, 8, bold=True, colour=GREY)
        canvas.text(x, top + 16, who.name, 11, bold=True)
        row = top + 31
        extras = [*who.address, who.email, f"Tax ID {who.tax_id}" if who.tax_id else ""]
        for item in filter(None, extras):
            for piece in wrap(item, 9, 220):
                canvas.text(x, row, piece, 9)
                row += 13
        return row

    y = max(party("FROM", invoice.seller, MARGIN, y), party("BILL TO", invoice.buyer, 320, y)) + 25
    y = table_header(canvas, y)

    for line in invoice.lines:
        pieces = wrap(line.description, 10, _DESC_W)
        height = 14 * len(pieces) + 8
        if y + height > _BOTTOM:
            canvas, y = new_page()
            y = table_header(canvas, y + 10)
        for offset, piece in enumerate(pieces):
            canvas.text(_DESC_X, y + 14 * offset, piece, 10)
        canvas.text(_QTY_X, y, _quantity(line.quantity), 10, align="right")
        canvas.text(_PRICE_X, y, invoice.format(line.unit_price), 10, align="right")
        canvas.text(_AMOUNT_X, y, invoice.format(line.net), 10, align="right")
        y += height
        canvas.rule(y - 12, weight=0.25)

    totals = invoice.totals()
    rows = [("Subtotal", invoice.format(totals.subtotal))]
    if totals.discount:
        rows.append((f"Discount ({_quantity(invoice.discount_percent)}%)", invoice.format(-totals.discount)))
    rows += [(f"Tax {_quantity(rate)}%", invoice.format(amount)) for rate, amount in totals.tax.items()]
    notes = wrap(invoice.notes, 9, PAGE_W - 2 * MARGIN) if invoice.notes else []

    if y + 16 * len(rows) + 40 + 13 * len(notes) + 30 > _BOTTOM + 20:
        canvas, y = new_page()
    y += 8
    for label, value in rows:
        canvas.text(_PRICE_X, y, label, 10, align="right", colour=GREY)
        canvas.text(_AMOUNT_X, y, value, 10, align="right")
        y += 16
    canvas.rule(y - 4, x1=_QTY_X - 40, weight=1)
    y += 14
    canvas.text(_PRICE_X, y, "Total paid" if invoice.paid else "Total due", 12, bold=True, align="right")
    canvas.text(_AMOUNT_X, y, invoice.format(totals.total), 12, bold=True, align="right")

    if notes:
        y += 40
        canvas.text(MARGIN, y, "NOTES", 8, bold=True, colour=GREY)
        for piece in notes:
            y += 13
            canvas.text(MARGIN, y, piece, 9)

    for number, page in enumerate(pages, start=1):
        page.text(PAGE_W / 2 + text_width(f"Page {number} of {len(pages)}", 8) / 2, PAGE_H - 30, f"Page {number} of {len(pages)}", 8, align="right", colour=GREY)
    return _assemble(pages, f"Invoice {invoice.number}")


def summary(invoice: Invoice) -> dict[str, Any]:
    totals = invoice.totals()
    return {
        "number": invoice.number,
        "currency": invoice.currency,
        "subtotal": str(totals.subtotal),
        "discount": str(totals.discount),
        "tax": str(totals.tax_total),
        "total": str(totals.total),
        "due": invoice.due.isoformat(),
        "paid": invoice.paid,
    }


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(prog="invoicekit", description="Turn a JSON invoice into a PDF.")
    parser.add_argument("source", nargs="+", help="invoice JSON file(s), or - for standard input")
    parser.add_argument("-o", "--output", help="PDF to write, or a folder when several files are given (default: <number>.pdf)")
    parser.add_argument("--totals", action="store_true", help="print the totals as JSON and write no PDF")
    parser.add_argument("--version", action="version", version=__version__)
    args = parser.parse_args(argv)

    many = len(args.source) > 1
    if many and args.output:
        Path(args.output).mkdir(parents=True, exist_ok=True)
    failed = sum(_process(source, args, many) for source in args.source)
    return 2 if failed else 0


def _process(source: str, args: argparse.Namespace, many: bool) -> int:
    """Handle one invoice file. Returns 1 when it could not be processed."""
    label = f"invoicekit: {source}: " if many else "invoicekit: "
    try:
        raw = sys.stdin.read() if source == "-" else Path(source).read_text(encoding="utf-8")
        invoice = Invoice.from_dict(json.loads(raw))
    except OSError as exc:
        print(f"{label}{exc}", file=sys.stderr)
        return 1
    except json.JSONDecodeError as exc:
        print(f"{label}not valid JSON: {exc}", file=sys.stderr)
        return 1
    except InvoiceError as exc:
        print(f"{label}{exc}", file=sys.stderr)
        return 1

    if args.totals:
        print(json.dumps(summary(invoice), indent=2))
        return 0
    safe = "".join(c if c.isalnum() or c in "-_." else "_" for c in invoice.number)
    if many:
        target = Path(args.output or ".") / f"{safe}.pdf"
    else:
        target = Path(args.output or f"{safe}.pdf")
    target.write_bytes(render_pdf(invoice))
    state = "paid" if invoice.paid else f"due {invoice.due.isoformat()}"
    print(f"{target}: {invoice.format(invoice.totals().total)} {state}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
