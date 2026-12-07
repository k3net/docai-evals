# Input data

Data for one company, as of one day. Everything here is synthetic: the company and its partners are
fictional, and tax numbers are randomly generated with a valid checksum (any match with a real
taxpayer is coincidental).

All files are UTF-8 JSON. Dates are `YYYY-MM-DD`. HUF amounts are whole forints; amounts in other
currencies have at most two decimals. Invoice amounts and contract fees are **gross**: the amount
that is actually paid.

## bank.json

| Field | Meaning |
|---|---|
| `as_of` | The as-of date. Every payment made **before** this day is reflected in `balance` and recorded in `invoices.json` and `payments.json`; nothing on or after it is. |
| `balance` | The bank balance in HUF at the start of the as-of day. |
| `currency` | Always `HUF`. |

## company.json

The company the forecast is for: `name`, `tax_number`, `currency`.

## partners.json

One record per business partner: `id` (e.g. `P07`), `name`, `country`, `tax_number` (`null` for
foreign partners).

## contracts.json

Recurring fees.

| Field | Meaning |
|---|---|
| `id` | Contract id, e.g. `SZ-2025-003`. |
| `partner_id` | The partner. |
| `type` | `customer`: we invoice the partner, money comes in. `supplier`: the partner invoices us, money goes out. |
| `subject` | What the contract is for (Hungarian). |
| `currency` | `HUF` or a foreign currency. |
| `fee` | The amount payable for **one billing period**, gross, in `currency`. |
| `start_date` | First day of the first billing period. |
| `end_date` | Last day of the last billing period, or `null` if the contract has no end. |
| `billing` | The payment terms as structured data, or `null` (see `payment_terms`): `frequency` (`monthly` or `quarterly`), `timing` (`advance` or `arrears`), `due_day` (1–28). |
| `payment_terms` | `null` when `billing` is given. When `billing` is `null`, the payment terms as Hungarian free text. The text states the same three things: monthly or quarterly, in advance or in arrears, and the day of the month. |

Billing periods are calendar months (`monthly`) or calendar quarters (`quarterly`: January–March,
April–June, July–September, October–December). Start and end dates always fall on period
boundaries, so there are no partial periods; every period from start to end is billed in full.
Period labels are `2026-04` for a month and `2026-Q2` for a quarter.

The payment date of a billing period:

- **in advance**: day `due_day` of the period's first month. Quarterly, in advance, `due_day` 10,
  period `2026-Q2`: 2026-04-10.
- **in arrears**: day `due_day` of the month after the period ends. Monthly, in arrears, `due_day`
  10, period `2026-04`: 2026-05-10. Quarterly, period `2026-Q2`: 2026-07-10. So the last payment of
  a contract in arrears falls after its end date.

A fee payable "by" a day of the month is expected on that day. Partner payment delays (below) apply
only to overdue invoices, not to contract fees.

## invoices.json

Issued and received invoices of the last 18 months. Older invoices are archived; their payments are
still in `payments.json`.

| Field | Meaning |
|---|---|
| `id` | Unique. `KI-…` invoices we issued, `BE-…` invoices we received. |
| `direction` | `issued` (money comes in) or `received` (money goes out). |
| `partner_id` | The partner. |
| `issue_date`, `due_date` | |
| `currency` | `HUF` or a foreign currency. |
| `amount` | Gross, in `currency`. |
| `exchange_rate` | For foreign-currency invoices, the HUF rate the invoice was booked at. **Not** used for the forecast (see `exchange_rates.json`). `null` for HUF invoices. |
| `paid` | `true` if the invoice was paid before the as-of date. There are no partial payments. |
| `paid_date` | When it was paid, or `null`. |
| `contract_id` | The contract this invoice bills, or `null` for one-off invoices. |
| `period` | The billing period this invoice bills (labels as above), or `null`. |
| `description` | Free text (Hungarian). |

An invoice with a `contract_id` and a `period` is the invoice for that period of that contract,
whether or not it has been paid. Its amount can differ from the contract fee (indexation, for
example); the invoice is what will be paid.

## payments.json

The payment history: one record per paid invoice, including invoices that are no longer in
`invoices.json`.

| Field | Meaning |
|---|---|
| `invoice_id`, `partner_id`, `direction` | The invoice, its partner, `issued` or `received`. |
| `due_date`, `paid_date` | When it was due and when it was paid. |
| `amount`, `currency` | As on the invoice. |

**Payment delay of a partner.** For each record of that partner, in either direction, days late =
`paid_date` − `due_date`; a payment on or before its due date counts as 0 days late. The partner's
average payment delay is the mean of these values, rounded **up** to whole days (2.25 → 3). A
partner with no record here has no payment history.

## exchange_rates.json

`planning_rates`: HUF per one unit of each foreign currency. Every foreign-currency amount in the
forecast (open invoices and contract fees alike) is converted at this rate, and each item is rounded
to a whole forint half up (x.5 → x+1) before anything is added up.
