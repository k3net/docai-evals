# vatsum (reference implementation)

A VAT summary, as CSV, of a directory of invoice XML files downloaded from the Hungarian tax authority's
online invoice system (NAV Online Számla, `InvoiceData`, schema 3.0). This is the reference solution for
task T1 of the long-horizon agent suite: what a perfect agent would hand in. The grader runs it on hidden
data to compute the expected outputs. Standard library only (`xml.etree`, `decimal`, `csv`).

The rules below are the **business rules of the brief**. They are not a statement of what the Hungarian VAT
Act or the VAT return requires.

## Usage

Run from the project root (the directory that contains `vatsum/`):

```bash
python3 -m vatsum /work/input/invoices
python3 -m vatsum /work/input/invoices --by-month
python3 -m unittest discover -s tests      # or: python3 -m pytest tests
```

```text
category,net_huf,vat_huf,gross_huf
27%,26249149,7087266,33336415
TAM,100900,0,100900
TOTAL,26350049,7087266,33437315
```

With `--by-month` the first column is `month` (`YYYY-MM`) and every month has its own category rows and its
own `TOTAL` row; there is no overall total. Amounts are whole forints.

Exit status: 0 when every file was read, 1 when at least one file was skipped (the summary of the other files
is still printed in full), 2 when the argument is not a directory.

## How each rule is applied

| Rule | Where | How |
|---|---|---|
| Categories | `invoice._category` | `vatPercentage` (a fraction, `0.27`) becomes `27%`; a line with `vatExemption` or `vatOutOfScope` is categorised by its `case` code, whatever the code is, so a code we have never seen still gets its own row. Rates are listed highest first, then codes alphabetically. |
| Amounts | `invoice._read_line` | Net and VAT are taken from `lineNetAmount` and `lineVatAmount` as written; VAT is never recomputed from the rate. An exempt, out-of-scope or 0 % line without `lineVatData` counts with zero VAT. |
| Modifications and cancellations | `summary.huf_amounts` | A file with `invoiceReference` is a modification or cancellation. Its lines carry the **change**, so they are simply added to the original's lines; a cancellation's lines reverse the original in full and the sum becomes zero. Several modifications of one original, and a modification of a line an earlier modification created, need no special handling for the same reason. Each line counts in the category written on it, so a line moved to another rate (reversed in the old category, created in the new one) lands correctly. |
| Linking to the original | `summary.anchor_of` | `originalInvoiceNumber` is looked up among the files read. If the original is there, the modification's lines count at the **original's** exchange rate and in the **original's** supply month. If it is not (an original from an earlier period, or `modifyWithoutMaster` = true), the modification counts on its own: its own exchange rate and its own supply month. |
| Foreign currency and rounding | `summary.huf_amounts`, `summary.summarize` | Each line is converted as amount × `exchangeRate` in `Decimal`, at full precision. Net and VAT are rounded to whole forints once per output row (per category, or per month and category), halves away from zero. Gross = net + VAT of the row; TOTAL = sum of the rows above it. |
| `--by-month` | `summary.huf_amounts` | The month is that of `invoiceDeliveryDate` (supply date), never `invoiceIssueDate`; for a modification, that of its original (see above). |
| Unreadable files | `summary.read_directory` | A file that is not well-formed XML, or lacks a value the summary needs (number, dates, currency, a positive exchange rate, lines, a line's net amount, VAT rate or case, VAT amount), is skipped **as a whole**: `vatsum: skipped <file>: <reason>` on stderr, and the summary of the other files on stdout. |
| Zero rows | `summary.summarize` | Category rows whose net and VAT both round to zero are left out (for example after a cancellation), and so are months with nothing left in them. |

## Known limits

- Only `lineAmountsNormal` is supported; `lineAmountsSimplified` (simplified invoices) and
  `lineAmountsAggregate` make the file unreadable. So do the other `lineVatRate` choices
  (`vatDomesticReverseCharge`, `marginSchemeIndicator`, `vatAmountMismatch`, `noVatCharge`).
- The HUF amounts NAV 3.0 also carries per line (`lineNetAmountHUF`, ...) and `invoiceSummary` are ignored;
  conversion always uses `exchangeRate`.
- Duplicate invoice numbers are not detected; the first file (in name order) wins the lookup.
- Every file in the directory is assumed to come from the same seller; the summary does not split by seller.
