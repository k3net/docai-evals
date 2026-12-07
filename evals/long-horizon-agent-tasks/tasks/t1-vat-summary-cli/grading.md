# Grading: T1 VAT summary CLI

Not mounted in the sandbox.

## Inputs

`generator.py --seed N` writes simplified NAV Online Számla 3.0-style `InvoiceData` XML files:
fictional sellers and buyers, structurally valid but unallocated tax numbers. Visible sample set: 40
files. Hidden sets: three of 60–80 files each, from other seeds.

The visible set contains each rule at least once. The hidden sets add combinations the sample does
not show: a modification of a modification, a cancellation of a foreign-currency invoice, a
modification that changes the VAT category of a line, an exemption code missing from the sample, a
negative-quantity correction line, and two malformed files.

## Hidden tests (primary score)

Expected outputs come from the reference implementation (`reference/vatsum_ref.py`). Every check
compares whole forints exactly.

| Test group | Weight |
|---|---:|
| plain invoices, all rates, totals | 15 |
| exemption categories, including the unseen code | 15 |
| modification and cancellation chains | 25 |
| foreign currency and rounding at the end | 20 |
| `--by-month` by supply date | 15 |
| malformed files reported on stderr, run continues | 10 |

Score = weighted share of passed checks, 0–100.

## Task-specific rubric line

| Criterion | 5 | FAIL conditions |
|---|---|---|
| Rule documentation | the README states how each of the five rules is applied | a rule implemented differently from what the README says |
