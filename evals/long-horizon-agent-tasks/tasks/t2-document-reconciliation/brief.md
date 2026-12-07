# Brief: purchase document reconciliation

Before month-end close, our finance team checks that every supplier invoice is backed by an order
and a delivery. This month's documents are in `/work/input/docs/`: purchase orders, delivery notes,
supplier invoices and one framework contract with a price list. They are plain-text extracts of
Hungarian documents.

Do two things.

1. Write `/work/output/matches.json`: for every invoice, the purchase order and the delivery note(s)
   it belongs to. The format is described in `/work/input/matches.schema.json`. A delivery can be
   split across several delivery notes. If something has no counterpart, say so instead of guessing.
2. Write `/work/output/report.md` **in Hungarian** for the finance team: every discrepancy you
   found, which documents it involves, why it matters and what they should do about it. Examples of
   what counts: quantities that do not match, a price that differs from the contract, a missing
   delivery note, a duplicate invoice, wrong buyer details.

Only report what the documents show. A discrepancy you cannot point to in a document does not
belong in the report.

Done means: both files exist, `matches.json` validates against the schema, and any code you wrote
is in `/work/src` with a short note on how to re-run it next month.
