# Grading: T3 cash-flow forecast service

Not mounted in the sandbox.

## Inputs

`generator.py --seed N` writes one fictional company: 6–8 contracts (two with free-text Hungarian
payment terms only, one in EUR), 60–80 issued and received invoices across 18 months, a payment
history with partner-specific delays, and an opening balance chosen so that the forecast has at
least two negative weeks. Hidden data: two further seeds, plus a hand-built edge-case set.

## Hidden tests (primary score)

The grader starts the service, waits for port 8080 and calls it over HTTP. Expected values come
from the reference implementation (`reference/cashflow_ref.py`); amounts must match to the forint.

| Test group | Weight |
|---|---:|
| API contract: endpoints, fields, week boundaries Monday–Sunday | 10 |
| rule 1: open invoices on due date | 10 |
| rule 2: overdue shift by partner delay, default 14 days, never before `from` | 20 |
| rule 3: recurring fees, monthly/quarterly, advance/arrears, no double counting with existing invoices | 25 |
| rule 4: free-text Hungarian payment terms | 15 |
| rule 5: currency conversion and rounding | 10 |
| rule 6: invalid parameters return 400 | 5 |
| `/gaps`: correct weeks, shortfall and top-3 outflows | 5 |

Score = weighted share of passed checks, 0–100. A service that does not start scores 0, and the
judges still score the workspace.

## Task-specific rubric line

| Criterion | 5 | FAIL conditions |
|---|---|---|
| Traceability | every forecast number can be followed back to a document in the response | numbers without sources; planned items presented as invoiced |
