# Brief: VAT summary CLI

Our accountants need a quick VAT overview from the invoice XML files we download from the
Hungarian tax authority's online invoice system. Sample files are in `/work/input/invoices/`.

Build a command-line tool, `vatsum`, that reads a directory of these XML files and prints a VAT
summary as CSV: one row per VAT category, with net amount, VAT amount and gross amount in HUF, and a
total row.

Rules:

- VAT categories are the rates (27 %, 18 %, 5 %, 0 %) and the exemption cases, which carry a reason
  code instead of a rate. Each exemption code is its own category.
- Modification and cancellation invoices refer to an original invoice. They adjust the original;
  they are not new sales. An original may be modified more than once.
- Foreign-currency invoices carry an exchange rate. Report everything in HUF, rounded to whole
  forints at the end, not per line.
- `--by-month` splits the summary by the month of the supply date.
- A file that cannot be parsed must not stop the run: report it on stderr and continue.

Done means: the tool runs as `python3 -m vatsum <dir> [--by-month]`, it has tests, and a short
README explains how to use it and how each rule is applied.
