import json
import re
from datetime import date
from decimal import Decimal

import pytest

import invoicekit
from invoicekit import Invoice, InvoiceError, render_pdf, text_width, wrap


def data(**changes):
    base = {
        "number": "INV-0042",
        "issued": "2026-03-01",
        "seller": {"name": "Northwind Studio", "address": ["1 Mill Lane", "Leeds"], "email": "billing@northwind.test"},
        "buyer": {"name": "Acme (UK) Ltd", "address": "9 High St\nYork", "tax_id": "GB123"},
        "currency": "GBP",
        "lines": [
            {"description": "Design work", "quantity": 12.5, "unit_price": 80, "tax_rate": 20},
            {"description": "Stock photos", "quantity": 3, "unit_price": "19.99"},
        ],
    }
    base.update(changes)
    return base


def test_totals_are_exact_decimals():
    totals = Invoice.from_dict(data()).totals()
    assert totals.subtotal == Decimal("1059.97")
    assert totals.tax == {Decimal("20"): Decimal("200.00")}
    assert totals.total == Decimal("1259.97")


def test_float_input_does_not_leak_binary_error():
    lines = [{"description": "x", "quantity": 3, "unit_price": 0.1}]
    assert Invoice.from_dict(data(lines=lines)).totals().total == Decimal("0.30")


def test_discount_comes_off_before_tax():
    totals = Invoice.from_dict(data(discount_percent=10)).totals()
    assert totals.discount == Decimal("106.00")  # 105.997 rounded half up
    assert totals.tax == {Decimal("20"): Decimal("180.00")}
    assert totals.total == Decimal("1133.97")
    assert totals.subtotal - totals.discount + totals.tax_total == totals.total


def test_half_cents_round_up():
    lines = [{"description": "x", "quantity": 1, "unit_price": "0.125", "tax_rate": 0}]
    assert Invoice.from_dict(data(lines=lines)).totals().total == Decimal("0.13")


def test_tax_is_grouped_by_rate():
    lines = [
        {"description": "a", "unit_price": 100, "tax_rate": 20},
        {"description": "b", "unit_price": 50, "tax_rate": 5},
        {"description": "c", "unit_price": 10, "tax_rate": 20},
    ]
    assert Invoice.from_dict(data(lines=lines)).totals().tax == {Decimal("5"): Decimal("2.50"), Decimal("20"): Decimal("22.00")}


def test_due_date_defaults_to_thirty_days_and_honours_net_days():
    assert Invoice.from_dict(data()).due == date(2026, 3, 31)
    assert Invoice.from_dict(data(net_days=14)).due == date(2026, 3, 15)
    assert Invoice.from_dict(data(due="2026-04-30")).due == date(2026, 4, 30)


@pytest.mark.parametrize(
    "changes, message",
    [
        ({"number": " "}, "invoice.number: required"),
        ({"issued": "01/03/2026"}, "issued:"),
        ({"due": "2026-02-01"}, "due: is before"),
        ({"lines": []}, "lines: at least one"),
        ({"lines": [{"description": "x", "unit_price": "abc"}]}, "lines[0].unit_price"),
        ({"lines": [{"description": "x", "unit_price": 1, "quantity": 0}]}, "lines[0].quantity"),
        ({"lines": [{"description": "x", "unit_price": 1, "tax_rate": 120}]}, "lines[0].tax_rate"),
        ({"lines": [{"unit_price": 1}]}, "lines[0].description: required"),
        ({"buyer": None}, "buyer: required"),
        ({"currency": "pounds"}, "currency:"),
        ({"discount_percent": 101}, "discount_percent:"),
        ({"net_days": -1}, "net_days:"),
    ],
)
def test_bad_input_names_the_field(changes, message):
    with pytest.raises(InvoiceError) as caught:
        Invoice.from_dict(data(**changes))
    assert message in str(caught.value)


def test_money_formatting():
    invoice = Invoice.from_dict(data())
    assert invoice.format(Decimal("1234567.5")) == "£1,234,567.50"
    assert invoice.format(Decimal("-3")) == "-£3.00"
    assert Invoice.from_dict(data(currency="chf")).format(Decimal("9")) == "9.00 CHF"


def test_text_width_and_wrap():
    assert text_width("iii", 10) < text_width("WWW", 10)
    assert text_width("Total", 10, bold=True) > text_width("Total", 10)
    lines = wrap("the quick brown fox jumps over the lazy dog " * 4, 10, 120)
    assert len(lines) > 3 and all(text_width(line, 10) <= 120 for line in lines)
    assert all(text_width(piece, 10) <= 60 for piece in wrap("x" * 80, 10, 60))
    assert wrap("one\ntwo", 10, 200) == ["one", "two"]


def check_structure(pdf: bytes) -> int:
    """Verify the cross-reference table and return the page count."""
    assert pdf.startswith(b"%PDF-1.4") and pdf.rstrip().endswith(b"%%EOF")
    start = int(re.search(rb"startxref\n(\d+)", pdf).group(1))
    assert pdf[start:start + 4] == b"xref"
    offsets = [int(m) for m in re.findall(rb"(\d{10}) 00000 n ", pdf[start:])]
    for number, offset in enumerate(offsets, start=1):
        assert pdf[offset:].startswith(b"%d 0 obj" % number)
    for length, body in re.findall(rb"/Length (\d+) >>\nstream\n(.*?)\nendstream", pdf, re.S):
        assert int(length) == len(body)
    return int(re.search(rb"/Count (\d+)", pdf).group(1))


def test_pdf_is_well_formed_and_carries_the_figures():
    pdf = render_pdf(Invoice.from_dict(data(notes="Payment within 30 days.")))
    assert check_structure(pdf) == 1
    for expected in (b"INV-0042", b"\xa31,259.97", b"Acme \\(UK\\) Ltd", b"Tax ID GB123", b"Page 1 of 1"):
        assert expected in pdf


def test_paid_invoices_are_stamped_and_drop_the_due_date():
    pdf = render_pdf(Invoice.from_dict(data(paid=True)))
    assert check_structure(pdf) == 1
    assert b"(PAID)" in pdf and b"(Total paid)" in pdf
    assert b"Due 2026" not in pdf and b"Total due" not in pdf
    assert b"(PAID)" not in render_pdf(Invoice.from_dict(data()))
    with pytest.raises(InvoiceError, match="paid: expected true or false"):
        Invoice.from_dict(data(paid="yes"))


def test_reference_is_printed_when_given():
    assert b"(Ref PO-7781)" in render_pdf(Invoice.from_dict(data(reference="PO-7781")))
    assert b"(Ref " not in render_pdf(Invoice.from_dict(data()))


def test_long_invoices_flow_onto_more_pages():
    lines = [{"description": f"Service item number {n} " + "with a long description " * 4, "unit_price": n + 1} for n in range(60)]
    pdf = render_pdf(Invoice.from_dict(data(lines=lines)))
    pages = check_structure(pdf)
    assert pages > 1 and b"Page %d of %d" % (pages, pages) in pdf
    assert pdf.count(b"DESCRIPTION") == pages


def test_cli_writes_pdf_and_prints_totals(tmp_path, capsys):
    source = tmp_path / "invoice.json"
    source.write_text(json.dumps(data()), encoding="utf-8")
    target = tmp_path / "out.pdf"
    assert invoicekit.main([str(source), "-o", str(target)]) == 0
    assert check_structure(target.read_bytes()) == 1
    capsys.readouterr()
    assert invoicekit.main([str(source), "--totals"]) == 0
    assert json.loads(capsys.readouterr().out)["total"] == "1259.97"


def test_cli_batch_writes_one_pdf_per_invoice_and_reports_bad_files(tmp_path, capsys):
    good, bad = tmp_path / "a.json", tmp_path / "b.json"
    good.write_text(json.dumps(data(number="INV-1")), encoding="utf-8")
    bad.write_text(json.dumps(data(number="INV-2", lines=[])), encoding="utf-8")
    out = tmp_path / "pdfs"
    assert invoicekit.main([str(good), str(bad), "-o", str(out)]) == 2
    assert check_structure((out / "INV-1.pdf").read_bytes()) == 1 and not (out / "INV-2.pdf").exists()
    assert "b.json: lines: at least one" in capsys.readouterr().err
    assert invoicekit.main([str(good), str(good), "-o", str(out)]) == 0


def test_cli_reports_errors_on_stderr(tmp_path, capsys):
    source = tmp_path / "bad.json"
    source.write_text(json.dumps(data(lines=[])), encoding="utf-8")
    assert invoicekit.main([str(source)]) == 2
    assert "lines: at least one" in capsys.readouterr().err
    source.write_text("{not json", encoding="utf-8")
    assert invoicekit.main([str(source)]) == 2
    assert invoicekit.main([str(tmp_path / "missing.json")]) == 2
