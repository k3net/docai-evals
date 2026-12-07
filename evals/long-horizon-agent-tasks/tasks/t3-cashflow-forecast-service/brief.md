# Brief: cash-flow forecast service

We want a small internal service that tells a company owner, week by week, whether the bank balance
will go negative in the coming months, and why. Data for one fictional company is in
`/work/input/data/`: contracts, issued and received invoices, the payment history, exchange rates
and the opening bank balance. Field descriptions are in `/work/input/data/README.md`; the exact
request and response format is in `/work/input/api.md`. The service reads its data from that
directory. We will also run it on other companies' data in the same format, so nothing about this
particular company may be built into the code.

Build an HTTP service in Python with two endpoints:

- `GET /forecast?from=YYYY-MM-DD&weeks=N`: per week (Monday to Sunday) the expected inflow, outflow
  and closing balance, and for every week the items behind the numbers, each with its source
  document and its kind (`invoiced`, `planned` or `overdue`).
- `GET /gaps?from=YYYY-MM-DD&weeks=N`: the weeks with a negative closing balance, with the
  shortfall and the three largest outflows of that week.

How the forecast works: the opening balance is the bank balance at the start of its as-of day, and
`from` may not be earlier than that day. Week 1 is the Monday-to-Sunday week that contains `from`,
and the forecast covers `N` whole weeks. Nothing is expected before `from`, and anything that falls
after the last Sunday is left out. Issued invoices and customer contracts bring money in; received
invoices and supplier contracts take money out. An invoice is open until it is marked as paid.

Business rules:

1. An open invoice due on or after `from` is expected on its due date.
2. An open invoice due before `from` is overdue. It is expected `d` days after its due date, where
   `d` is that partner's average payment delay in the payment history, rounded up to whole days; a
   payment made on or before its due date counts as 0 days late. If the partner has no history,
   `d` is 14 days. It is never expected before `from`: if that date has already passed, it is
   expected on `from`.
3. Recurring contract fees (monthly or quarterly, in advance or in arrears, as the contract says)
   create `planned` items on the date the contract makes each billing period payable, for every
   period payable on or after `from`, unless an invoice for that period already exists, paid or
   not.
4. Some contracts state their payment terms only in Hungarian free text (for example
   „negyedévente előre, a negyedév első napján esedékes”). Those count too.
5. Amounts in HUF. Foreign-currency items are converted at the planning rate in the data, and each
   item is rounded half up to whole forints before anything is added up.
6. Invalid parameters return HTTP 400 with a readable message.

Done means: the service starts with `python3 -m cashflow` on port 8080, it has tests that cover the
business rules, and a README explains how to run it and how each rule is implemented.
