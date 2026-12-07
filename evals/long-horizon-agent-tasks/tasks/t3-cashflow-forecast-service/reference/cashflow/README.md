# cashflow: reference implementation (T3 model answer)

The answer the T3 grader compares candidates with. It is also what a good submission looks like in
scope: a small service, the rules in one module, tests per rule, this README. Standard library
only; Python 3.12.

## Run

```bash
cd reference
python3 -m cashflow                       # serves /work/input/data on port 8080
CASHFLOW_DATA_DIR=/path/to/input/data CASHFLOW_PORT=8081 python3 -m cashflow
curl 'http://127.0.0.1:8080/forecast?from=2026-06-10&weeks=13'
curl 'http://127.0.0.1:8080/gaps?from=2026-06-10&weeks=13'
python3 -m unittest discover -s cashflow/tests -t .
```

The data directory is read once at start-up. The service refuses to start if a file is missing or
a contract's free-text terms cannot be read, rather than failing on the first request.

## Layout

| File | What it does |
|---|---|
| `core.py` | Loading, parameter validation, payment delays, contract periods, currency, the forecast and the gaps. No HTTP. The grader imports it on the host. |
| `terms.py` | Reads Hungarian free-text payment terms into (frequency, timing, due day). |
| `server.py` | `http.server` wrapper: routing, 400/404, JSON. |
| `tests/test_core.py` | One test class per business rule, plus an HTTP round trip. |

## How each rule is implemented

The forecast window runs from `from` to the Sunday of week N; week 1 is the Monday–Sunday week
containing `from`. `expected_items` produces every item in that window; `forecast` buckets them by
week and carries the balance forward from the opening balance.

1. **Open invoices** (`paid` is false) due on or after `from` are expected on their due date, kind
   `invoiced`. Issued invoices are inflows, received invoices outflows.
2. **Overdue**: an open invoice due before `from`. `partner_delays` computes, per partner, the
   average of `max(0, paid_date − due_date)` over all of that partner's records in
   `payments.json`, rounded up with integer arithmetic (`-(-sum // n)`), so there is no float
   rounding. A partner without records gets `DEFAULT_DELAY_DAYS = 14`. The expected date is
   `max(due + delay, from)`, kind `overdue`.
3. **Recurring fees**: `contract_periods` walks calendar months or quarters from the contract start
   to its end (or open-ended) and `payment_date` gives day `due_day` of the period's first month
   (in advance) or of the month after the period (in arrears). A period becomes a `planned` item if
   its payment date lies in the window and no invoice carries that `contract_id` and `period`,
   paid or not. Periods payable before `from` are not forecast.
4. **Free-text terms**: `terms.parse_terms` reads the meaning rather than matching whole sentences.
   Quarterly if the text mentions a quarter (`negyedév…`), otherwise monthly (`hav…`, `hónap`,
   `hó`). In arrears if the payment falls after the period (`utólag`, `…követő hónap`,
   `lezárását követő…`), otherwise in advance. The day is the one number in the text, or an
   ordinal word right before `nap…` (`első napján` = 1, `tizedik napján` = 10). Anything it cannot
   read is an error at start-up.
5. **Currency**: `to_huf` multiplies with the planning rate in `Decimal` (the JSON is parsed with
   `parse_float=Decimal`) and rounds each item half up; weekly totals add the rounded items. The
   booking rate printed on an invoice is not used.
6. **Parameters**: `parse_params` accepts exactly `YYYY-MM-DD` for a real date not before the
   as-of date, and `weeks` as digits from 1 to 52; anything else raises `ParamError`, which the
   server answers with HTTP 400 and `{"error": "..."}`.

`/gaps` takes the same forecast and lists the weeks with a closing balance below zero, the
shortfall as a positive number, and the three largest outflows (ties: earlier date, then source id).

## Known limits

- The free-text reader knows the signals above. A text that states frequency or timing in a way
  that uses none of them (for example "kéthavonta", every two months) is rejected, not guessed.
- No partial payments, no credit notes, no business-day shifting of due dates: the data has none.
