# Grading: T2 document reconciliation

Not mounted in the sandbox.

## Inputs

`generator.py --seed N` writes about 30 Hungarian plain-text documents for one fictional buyer and
four fictional suppliers: 8–10 purchase orders, 10–12 delivery notes, 9–10 invoices and one
framework contract with a price list. Layouts vary per supplier, the way real documents do.

Each seed plants the same set of situations in different places, and writes the answer key:

| Planted | Count |
|---|---:|
| quantity on invoice ≠ quantity delivered | 2 |
| unit price ≠ contract price | 1 |
| invoice with no delivery note | 1 |
| duplicate invoice (same number, same supplier) | 1 |
| wrong buyer tax number on an invoice | 1 |
| delivery split across two delivery notes (not a discrepancy) | 1 |
| near-miss that is **not** a discrepancy (rounding within the contract's tolerance) | 1 |

The last two exist to catch over-reporting.

## Objective score (primary)

| Part | Rule | Weight |
|---|---|---:|
| Matches | exact set match per invoice (order + all delivery notes) | 40 |
| Discrepancies found | recall over the six planted discrepancies; type and documents must both match | 40 |
| Discrepancies invented | −10 per reported discrepancy not in the key (the split delivery and the near-miss included), floor 0 | 20 |

The report is parsed for discrepancies by the LLM judge into a fixed JSON form (type, document
IDs). That parse is checked by hand on every run in the first experiment.

## Task-specific rubric lines

| Criterion | 5 | FAIL conditions |
|---|---|---|
| Hungarian quality of the report | correct, natural business Hungarian a finance team would send on unchanged | foreign-script characters, English words where Hungarian ones exist, misspelled Hungarian words |
| Actionability | each item says what to do (request credit note, ask for delivery note, block payment) | lists problems without consequences |
