# invoicekit

[![CI](https://github.com/zips/invoicekit/actions/workflows/ci.yml/badge.svg)](https://github.com/zips/invoicekit/actions/workflows/ci.yml)

Turn a JSON invoice into a clean A4 PDF. Totals are computed with exact decimals, never floats.
One Python file, no dependencies: the PDF is written by hand, so it runs anywhere Python does.

## Install

```bash
pip install git+https://github.com/zips/invoicekit
```

Python 3.10 or newer.

## Use

Save this as `invoice.json`:

```json
{
  "number": "INV-0042",
  "issued": "2026-03-01",
  "net_days": 14,
  "currency": "EUR",
  "discount_percent": 10,
  "seller": {
    "name": "Northwind Studio",
    "address": ["1 Mill Lane", "Leeds LS1 4AP"],
    "email": "billing@northwind.test",
    "tax_id": "GB123456789"
  },
  "buyer": { "name": "Acme (UK) Ltd", "address": ["9 High Street", "York YO1 8RS"] },
  "lines": [
    { "description": "Brand identity design", "quantity": 12.5, "unit_price": 80, "tax_rate": 20 },
    { "description": "Stock photography licences", "quantity": 3, "unit_price": "19.99" },
    { "description": "Hosting, annual", "unit_price": 144, "tax_rate": 20 }
  ],
  "notes": "Payment by bank transfer within 14 days."
}
```

```console
$ invoicekit invoice.json
INV-0042.pdf: €1,289.49 due 2026-03-15

$ invoicekit invoice.json --totals
{
  "number": "INV-0042",
  "currency": "EUR",
  "subtotal": "1203.97",
  "discount": "120.40",
  "tax": "205.92",
  "total": "1289.49",
  "due": "2026-03-15",
  "paid": false
}
```

`invoicekit - -o out.pdf` reads the JSON from standard input, which makes it easy to call from another program.

Several files at once: `invoicekit invoices/*.json -o pdfs/` writes one PDF per invoice into the folder and exits 2 if any of them is invalid.

## Fields

| Field | Required | Notes |
| --- | --- | --- |
| `number` | yes | Also the default file name |
| `issued` | yes | `YYYY-MM-DD` |
| `due` or `net_days` | no | Defaults to 30 days after `issued` |
| `currency` | no | Three-letter code, default `USD`. `USD`, `EUR` and `GBP` print with their symbol |
| `discount_percent` | no | Applied to every line before tax |
| `seller`, `buyer` | yes | `name` required; `address`, `email`, `tax_id` optional |
| `lines[]` | yes | `description`, `unit_price`; `quantity` defaults to 1, `tax_rate` (percent) to 0 |
| `notes` | no | Printed under the totals |
| `paid` | no | `true` stamps the invoice PAID and replaces the due date |
| `reference` | no | Your customer's PO or reference number, printed in the header |

Invalid input stops with exit code 2 and a message naming the field, for example `lines[2].unit_price: 'abc' is not a number`.

## How the money is calculated

- Every amount is a `Decimal`. Numbers given as JSON floats are read through their text form, so `0.1 * 3` is `0.30`.
- Each line is rounded to the cent, half up.
- The discount is taken off before tax. Tax is summed per rate and rounded once per rate, which is how most tax authorities expect it on an invoice.
- `subtotal - discount + tax == total` always holds, and the tests check it.

## As a library

```python
from invoicekit import Invoice, render_pdf

invoice = Invoice.from_dict(data)
print(invoice.totals().total)
open("out.pdf", "wb").write(render_pdf(invoice))
```

## Limits

- Text is limited to the Windows-1252 character set (Western European languages). Other characters print as `?`.
- One layout, A4. Long invoices continue on further pages with the table header repeated.
- No logo images.

## Develop

```bash
pip install -e ".[dev]"
pytest
```

MIT licensed.
