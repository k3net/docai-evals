# Brief: cash-flow forecast service

We want a small internal service that tells a company owner, week by week, whether the bank balance
will go negative in the coming months, and why. Data for one fictional company is in
`/work/input/data/`: contracts, issued and received invoices, the payment history and the opening
bank balance. Field descriptions are in `/work/input/data/README.md`.

Build an HTTP service in Python with two endpoints:

- `GET /forecast?from=YYYY-MM-DD&weeks=N`: per week (Monday to Sunday) the expected inflow, outflow
  and closing balance, and for every week the items behind the numbers, each with its source
  document and its kind (`invoiced`, `planned` or `overdue`).
- `GET /gaps?from=YYYY-MM-DD&weeks=N`: the weeks with a negative closing balance, with the
  shortfall and the three largest outflows of that week.

Business rules:

1. An open invoice is expected on its due date.
2. An overdue open invoice is expected `d` days after its due date, where `d` is that partner's
   average payment delay in the history, rounded up to whole days; if the partner has no history,
   14 days. It is never expected before the `from` date.
3. Recurring contract fees (monthly or quarterly, in advance or in arrears, as the contract says)
   create `planned` items, unless an invoice for that period already exists.
4. Some contracts state their payment terms only in Hungarian free text (for example
   „negyedévente előre, a negyedév első napján esedékes”). Those count too.
5. Amounts in HUF; foreign-currency items at the exchange rate in the data, rounded to whole forints.
6. Invalid parameters return HTTP 400 with a readable message.

Done means: the service starts with `python3 -m cashflow` on port 8080, it has tests that cover the
business rules, and a README explains how to run it and how each rule is implemented.
