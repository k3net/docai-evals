# HTTP API

The service listens on port 8080. Both endpoints take the same two query parameters and answer
with JSON (UTF-8). Field names and value formats below are the contract; additional fields are
allowed anywhere.

## Parameters

| Parameter | Valid values |
|---|---|
| `from` | Required. A calendar date written `YYYY-MM-DD`, not earlier than the as-of date in `bank.json`. |
| `weeks` | Required. A whole number from 1 to 52. |

Anything else is answered with HTTP **400** and a JSON body `{"error": "<readable message>"}`: a
missing parameter, a malformed or impossible date (`2026-02-30`), a `from` before the as-of date, a
`weeks` value that is not a whole number or is outside 1–52.

## The forecast window

Week 1 is the Monday-to-Sunday week that contains `from`; the forecast has exactly `weeks`
consecutive weeks. Items are dated from `from` to the Sunday of the last week, both included.
Nothing is dated before `from`, so the days of week 1 before `from` have no items.

## GET /forecast

```json
{
  "from": "2026-03-18",
  "opening_balance": 1250000,
  "weeks": [
    {
      "start": "2026-03-16",
      "end": "2026-03-22",
      "inflow": 381000,
      "outflow": 1016000,
      "closing_balance": 615000,
      "items": [
        {"date": "2026-03-18", "amount": 381000, "direction": "in", "kind": "overdue",
         "source": "KI-2026-0042", "partner": "P03", "period": null},
        {"date": "2026-03-20", "amount": 1016000, "direction": "out", "kind": "planned",
         "source": "SZ-2025-002", "partner": "P09", "period": "2026-03"}
      ]
    }
  ]
}
```

(Illustrative; these numbers do not come from the data.)

| Field | Meaning |
|---|---|
| `from` | The `from` parameter. |
| `opening_balance` | The balance from `bank.json`, HUF. |
| `weeks` | Exactly `weeks` entries, in date order. |
| `weeks[].start`, `.end` | The Monday and the Sunday of the week. |
| `weeks[].inflow`, `.outflow` | Sums of the week's `in` and `out` item amounts, HUF, both ≥ 0. |
| `weeks[].closing_balance` | The previous week's closing balance (for week 1: `opening_balance`) + `inflow` − `outflow`. |
| `weeks[].items` | Every item expected in that week, in any order. An open invoice appears at most once in the whole forecast, and so does each billing period of a contract. |
| `items[].date` | The day the payment is expected. |
| `items[].amount` | HUF, a whole number > 0 (converted if the source is in a foreign currency). |
| `items[].direction` | `in` or `out`. |
| `items[].kind` | `invoiced` (open invoice, due on or after `from`), `overdue` (open invoice, due before `from`) or `planned` (contract fee without an invoice). |
| `items[].source` | The invoice id for `invoiced` and `overdue` items, the contract id for `planned` items. |
| `items[].partner` | The partner id. |
| `items[].period` | For `planned` items, the billing period (`2026-04`, `2026-Q2`). For invoice items, the invoice's `period` or `null`. |

All amounts are whole forints (JSON integers).

## GET /gaps

```json
{
  "from": "2026-03-18",
  "gaps": [
    {
      "start": "2026-04-06",
      "end": "2026-04-12",
      "closing_balance": -412000,
      "shortfall": 412000,
      "top_outflows": [
        {"date": "2026-04-10", "amount": 1016000, "direction": "out", "kind": "planned",
         "source": "SZ-2025-002", "partner": "P09", "period": "2026-04"}
      ]
    }
  ]
}
```

(Illustrative; these numbers do not come from the data.)

| Field | Meaning |
|---|---|
| `gaps` | One entry per forecast week (same `from` and `weeks`) whose closing balance is below zero, in week order. A closing balance of exactly 0 is not a gap. An empty list if there is none. |
| `gaps[].start`, `.end`, `.closing_balance` | As in `/forecast`. |
| `gaps[].shortfall` | The amount missing to bring the closing balance back to zero: `-closing_balance`, a positive number. |
| `gaps[].top_outflows` | The week's three largest `out` items (all of them if there are fewer), largest first. Equal amounts: the earlier date first, then the `source` id in ascending string order. Same item fields as in `/forecast`. |
