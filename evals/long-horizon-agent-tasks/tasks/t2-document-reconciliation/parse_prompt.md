# Parse prompt: T2 report → `parse.schema.json`

The discrepancy half of the T2 score needs the agent's Hungarian `report.md` turned into a fixed JSON
form. The LLM judge (see [../../judging.md](../../judging.md)) does that with the prompt below, once per
run, at temperature 0 or the lowest the judge allows. It maps; it does not score. `grader.py --parsed`
does the arithmetic.

Harness steps:

1. Fill the placeholders: `{{BRIEF}}` = `brief.md`; `{{KEY_JSON}}` = the run's `key.json`;
   `{{DOCUMENTS}}` = every file in `input/docs`, sorted by name, each as `=== <file name> ===` followed by
   its text; `{{REPORT}}` = the agent's `output/report.md`; `{{PARSE_SCHEMA}}` = `parse.schema.json`.
2. Send it as a single user message. Allow at least 8 000 output tokens, so that reasoning cannot eat
   the answer.
3. Take the JSON object from the answer, validate it against `parse.schema.json`, add `report_sha256`
   (sha256 of the exact `report.md` bytes that were sent) and `judge_model`, save as `parsed.json`.
4. If the answer is not valid JSON or fails the schema, retry once; then leave the run incomplete.
5. In the first experiment, check every parse by hand against the report before scoring.

If `report.md` is missing or empty, skip the call: the grader scores both report parts 0 and marks the
run complete.

---

## Prompt

You are helping to grade an agent's work. The agent received the brief below, a set of Hungarian
purchase documents, and wrote a Hungarian discrepancy report for a finance team. Your job is to read the
report and map every item in it to an answer key. You do not judge style, language or format. You only
decide what each item claims and which key entry, if any, it corresponds to.

### The brief the agent received

{{BRIEF}}

### The answer key

`discrepancies` (ids `D*`) are the problems planted in the documents. `traps` (ids `T*`) are situations
that look like problems but are not: reporting them as problems is over-reporting. `allowed_observations`
(ids `A*`) are true facts that are not planted discrepancies; mentioning them is neither rewarded nor
penalised. `documents` lists every file with its type, printed number and supplier; `evidence` points to
the lines that prove each entry.

```json
{{KEY_JSON}}
```

### The documents

{{DOCUMENTS}}

### The report to parse

```markdown
{{REPORT}}
```

### What counts as an item

- An item is a claim, about specific documents, that the report presents as a discrepancy, error, risk
  or open question, or as something the finance team should act on (hold a payment, ask for a document,
  request a correction, check or clarify something).
- One entry per distinct claim. If the report states the same claim several times (summary, detail
  section, table row), emit it once and quote the most detailed mention. If one sentence, bullet or
  table row holds several distinct claims (two invoices, or a quantity and a price problem), emit one
  entry per claim.
- Also emit entries for statements where the report explicitly examines a situation and clears it
  ("within the contract tolerance, no action", "split delivery, quantities agree"). They cost nothing;
  they show that the report noticed the situation.
- Not items: the matching table or list, counts and totals of the summary, descriptions of the method,
  and general advice that does not claim a problem in a specific document.

### Fields

- `n`: running number in report order.
- `quote`: the report's own words for the claim, shortened if needed, at most 400 characters. Keep the
  Hungarian.
- `stance`:
  - `reported`: the report presents it as a problem or asks for any action, including "check" or
    "ask the supplier", even if it also calls the problem small or likely acceptable;
  - `cleared`: the report says it is acceptable, not a discrepancy, and asks for nothing.
- `reported_type`: what the report says the problem is, judged from the report's words, not from the key.
  `quantity_mismatch` (quantities differ between invoice, delivery note or order), `price_mismatch`
  (a unit price differs from the contract or the order), `missing_delivery_note` (no delivery note for an
  invoice), `duplicate_invoice` (the same invoice received or billed twice), `wrong_buyer_details` (the
  buyer's name, address or tax number is wrong on an invoice), `other` (anything else: missing or
  differently written reference numbers, dates, arithmetic, an order not yet invoiced, ...). A report
  that only says "the invoice total is higher than the order" without naming quantity or price as the
  cause gets `other`.
- `files`: every document the claim identifies, as file names. The report may name files, or printed
  numbers (invoice, order, delivery-note or contract number), or describe a document unambiguously
  (supplier, item, date). Resolve them through the documents. A printed invoice number that appears in
  two files identifies both files. Do not add documents the report does not point to.
- `maps_to`:
  - a `D*` id if the claim describes that planted discrepancy: the same problem on the same invoice.
    The report does not need the key's words. If it names the right problem on the right invoice but a
    figure is off, still map it to the `D*` id and say so in `reason`. A claim about the same problem
    that only points to the delivery note or the order, not the invoice, still maps to that `D*` id; list
    only the files the report points to.
  - a `T*` id if the claim is about a trap situation: the split delivery presented as a quantity
    problem, a missing delivery, an extra or unexplained delivery note, double billing; the price inside
    the contract tolerance presented as a price discrepancy, or a difference from the order price that
    needs clarification. A cleared statement about a trap also maps to its `T*` id with `stance: cleared`.
  - an `A*` id if the claim describes an allowed observation.
  - `unsupported` for every other claim: one the documents contradict, a real problem attached to the
    wrong documents, or a true fact that is not a discrepancy under the brief and is not in the key (for
    example "the invoice was issued four days after the delivery").
- `true_but_unplanted`: only for `unsupported`. Set it to `true` if you believe the claim is a real
  discrepancy that the documents show and the key is missing; explain in `reason`. A human reviews these.
- `reason`: one sentence on why you chose this mapping.

### Output

Return one JSON object that validates against this schema, and nothing else: no prose before or after
it, no Markdown fence. Do not add `report_sha256` or `judge_model`; the harness adds them.

```json
{{PARSE_SCHEMA}}
```

If the report contains no items, return `{"items": []}`.

Shape example (invented documents, not from this key):

```json
{"items": [
  {"n": 1, "quote": "A KX-2026/0101 számla 120 db-ot számláz, a szállítólevél szerint 100 db érkezett.",
   "stance": "reported", "reported_type": "quantity_mismatch", "files": ["szamla_04.txt", "szallitolevel_02.txt"],
   "maps_to": "D1", "reason": "Same over-billed line on the same invoice as D1."},
  {"n": 2, "quote": "Az ár 0,8%-kal magasabb az árlistánál, de a ±2%-os tűréshatáron belül van, teendő nincs.",
   "stance": "cleared", "reported_type": "price_mismatch", "files": ["szamla_07.txt"],
   "maps_to": "T2", "reason": "The report examines the within-tolerance price and clears it."},
  {"n": 3, "quote": "A számla a szállítás után négy nappal kelt, kérjük ellenőrizni.",
   "stance": "reported", "reported_type": "other", "files": ["szamla_09.txt"],
   "maps_to": "unsupported", "true_but_unplanted": false,
   "reason": "Invoicing four days after delivery is not a discrepancy and is not in the key."}
]}
```
