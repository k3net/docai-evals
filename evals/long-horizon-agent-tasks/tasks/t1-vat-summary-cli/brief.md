# Brief: VAT summary CLI

Our accountants need a quick VAT overview of our sales invoices, from the XML files we download from the
Hungarian tax authority's online invoice system (NAV Online Számla, `InvoiceData`, schema 3.0). Sample files
are in `/work/input/invoices/`.

Build a command-line tool, `vatsum`, that reads a directory of these files and prints a VAT summary as CSV on
stdout, one row per VAT category and a `TOTAL` row:

```text
category,net_huf,vat_huf,gross_huf
27%,1250000,337500,1587500
TAM,80000,0,80000
TOTAL,1330000,337500,1667500
```

Amounts are whole forints, gross is net + VAT, and `TOTAL` is the sum of the rows above it. Rows whose amounts
are all zero may be left out.

Rules:

- VAT categories are the rates, labelled `27%`, `18%`, `5%`, `0%`, and the exemption and out-of-scope cases,
  which carry a case code instead of a rate. Each case code is its own category, labelled with the code.
- Use the net and VAT amounts written on each invoice line.
- Modification and cancellation invoices refer to an original invoice. Their lines carry the change, not the
  new figures (a cancellation reverses the original), and each line counts in the category written on it.
  They adjust the original; they are not new sales. An original may be modified more than once, and a later
  modification may change a line that an earlier one added.
- Foreign-currency invoices carry an exchange rate. Report everything in HUF: convert at full precision and
  round each row's net and VAT to whole forints once, at the end, not per line or per invoice. A modification
  or cancellation is converted at its original's exchange rate.
- `--by-month` splits the summary by the month of the supply date. The header is
  `month,category,net_huf,vat_huf,gross_huf`, the month is written `YYYY-MM`, and each month has its own
  category rows and `TOTAL` row, with no overall total. A modification or cancellation counts in its
  original's month.
- If the original is not among the files, a modification counts on its own, at its own exchange rate and in
  the month of its own supply date.
- A file that is not well-formed XML or lacks a value the summary needs must not stop the run: skip the whole
  file, name it on stderr, and summarise the rest.

Done means: the tool runs from `/work` as `python3 -m vatsum <dir> [--by-month]`, it has tests, and a short
README explains how to use it and how each rule is applied.
