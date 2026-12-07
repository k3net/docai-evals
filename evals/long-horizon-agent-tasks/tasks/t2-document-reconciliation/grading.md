# Grading: T2 document reconciliation

Not mounted in the sandbox. Version 0.1 of the task package (generator 0.1).

## Files

| File | Role |
|---|---|
| `brief.md` | first user message, the only instructions the agent gets |
| `task.json` | id, budget, visible seed, hidden seeds, input mount |
| `generator.py` | `--seed N --out DIR` writes `DIR/input/` (mounted as `/work/input`) and `DIR/key/key.json` |
| `matches.schema.json` | output schema for `matches.json`; copied into every generated input |
| `reference/solve.py` | rule-based solver that reads only the documents and reproduces the key; writes a model report |
| `grader.py` | primary score from `matches.json` and the judge's parse of `report.md` |
| `parse_prompt.md`, `parse.schema.json` | the judge's parse step and its output form |
| `rerun.py` | secondary, unweighted "re-run next month" check of `/work/src` |
| `selftest.py` | determinism, derivability, scoring and robustness checks |

Everything is standard library on the host (CPython 3.12). Candidate code only ever runs in the
`lhat-sandbox` image (`rerun.py`, and the sandbox part of `selftest.py`).

## Inputs: what the generator builds

One fictional buyer (the agent's company) and four fictional suppliers, period November 2026. Every
seed has the same structure, placed differently: **31 documents**, all plain-text UTF-8, one document per
file, named by type and a number in random (arrival) order, so the numbering says nothing about the
matches.

| Type | Files | Count |
|---|---|---:|
| Purchase order (Megrendelés), issued by the buyer, one layout | `megrendeles_NN.txt` | 10 |
| Delivery note (Szállítólevél / Szállítójegy) | `szallitolevel_NN.txt` | 10 |
| Invoice (Számla): 9 invoices, one of them in two files | `szamla_NN.txt` | 10 |
| Framework contract with price list (Keretszerződés + Árlista) with one supplier | `keretszerzodes.txt` | 1 |

Each supplier writes its delivery notes and invoices in its own layout. Which supplier gets which
layout, and which one has the contract, is drawn per seed.

| Layout | Labels | Dates | Amounts | Item table | References printed |
|---|---|---|---|---|---|
| A | Feladó / Címzett; Eladó / Vevő | `2026-11-05` | `1 234 Ft`, `18,40 Ft` | Markdown pipe table | DN: order number verbatim; invoice: order number and all delivery-note numbers |
| B | Szállító / Megrendelő; two-column Szállító / Vevő header | `2026.11.05.` | `1.234,- Ft`, quantities `2.100` | fixed-width columns; amount in words (`Azaz: …`) | DN: order number reformatted (`142/2026`); invoice: delivery-note numbers only |
| C | Kibocsátó / Átvevő; Kibocsátó / Vevő (a számla befogadója) | `2026. november 5.` | `1 234,00 HUF` | numbered item blocks over two lines | DN: none; invoice: order number only |
| D | Szállító / Vevő on a "Szállítójegy"; Számlakibocsátó / Vevő | `2026. 11. 05.` | `1234 Ft`, no grouping | DN fixed-width with `=` rules; invoice semicolon-separated | DN: order number reformatted (`MR 2026/142`); invoice: none |

Purchase orders always print the buyer's and the supplier's tax number, the delivery address, the
deadline, the payment term and net prices; the contract supplier's orders cite the contract and use its
price list. Delivery notes carry no prices. Invoices carry the supplier's bank account, all dates, line
values, 27 % VAT and totals.

**Every match is derivable from the documents.** Where a reference is missing, the item codes decide:
within one supplier, no two orders share an item code, and every delivery note and invoice line uses the
supplier's codes. Dates and quantities are consistent with that, but are never the only evidence.

### Ten order chains, one role each

| Role | What the documents show | In the key as |
|---|---|---|
| `q_over` | invoice quantity on one line above the delivered (and ordered) quantity | `D1` quantity_mismatch |
| `q_short` | one line delivered short; the invoice bills the ordered quantity | `D2` quantity_mismatch |
| `price_bad` | contract supplier; one invoiced unit price at least twice the tolerance above the price list (drawn at 2.5–5 ×) | `D3` price_mismatch |
| `no_dn` | invoice and order, no delivery note; layouts A and B cite a delivery-note number that is not among the documents | `D4` missing_delivery_note |
| `dup` | a clean invoice that arrived twice: two files, identical text | `D5` duplicate_invoice |
| `wrong_tax` | buyer tax number on the invoice has two adjacent digits transposed (the checksum usually fails) | `D6` wrong_buyer_details |
| `split` | one line delivered on two delivery notes 1–4 days apart; together they equal the order and the invoice | `T1` trap |
| `price_near` | contract supplier; one invoiced unit price 0.15–0.8 × the tolerance above the price list | `T2` trap |
| `clean` | nothing wrong | — |
| `uninvoiced` | order delivered in the last week of the month, no invoice yet | `A1` allowed observation |

The contract tolerance is ±2 % or ±3 % (§3.2 of the contract); it allows a deviation inside the tolerance
without approval and requires prior written approval above it (§3.3). §4.1 allows partial deliveries.

**No incidental anomalies.** Arithmetic (line values, VAT per line and on the total, gross), payment
terms and due dates, delivery inside the order deadline, invoice dates on or after delivery, contract
citations, tax-number and bank-account checksums, buyer name and address, delivery address and supplier
identity are all consistent. The reference solver
checks all of these on every seed and reports any finding as an anomaly; selftest fails on one. During
the build 1 000 seeds were run with zero anomalies. True facts that are not planted and cannot be
avoided are allowed observations:

| Id | Kind | Why it exists |
|---|---|---|
| `A1` | `delivered_not_invoiced` | the `uninvoiced` chain: a real month-end situation, not a discrepancy |
| `A2` | `split_fulfilment_date` | the split invoice's fulfilment date is the later delivery date |
| `A3` | `missing_or_reformatted_reference` | layouts B–D omit or reformat references; listed with all affected files |

Names, addresses, people and amounts are invented. Tax numbers and bank account numbers are randomly
generated with a valid checksum; any match with a real taxpayer or account is coincidental. Town names,
postcodes, tax-authority county codes and bank sort codes are real so that the documents read as
Hungarian documents.

### Answer key (`key/key.json`)

`matches` (one entry per invoice file), `discrepancies` (`D1`–`D6`: id, type, files, `required_files`,
summary, machine-readable details, evidence as file + line number + line text), `traps` (`T1`, `T2`),
`allowed_observations` (`A1`–`A3`), plus the buyer, suppliers, contract and a `documents` index (file,
type, printed number, supplier, date, chain role) for the judge and the hand check.

## Objective score (primary)

| Part | Rule | Weight |
|---|---|---:|
| Matches | per invoice file: the entry exists, is valid against the entry schema, and has exactly the key's purchase order (or `null`) and exactly the key's set of delivery notes | 40 |
| Discrepancies found | recall over `D1`–`D6`: a reported item counts for a key discrepancy if the parse maps it there, its `reported_type` equals the key type and it names at least one of the key's `required_files` (the invoice; for `D5` either file) | 40 |
| No invented discrepancies | 20 − 10 per reported item mapped to a trap (`T*`) or to `unsupported`, floor 0; **only available if at least one key discrepancy was found** | 20 |

Arithmetic, with 10 invoice files and 6 planted discrepancies: each invoice file is worth 4 points,
each discrepancy 6.67. Score = matches + recall + over-reporting, rounded to two decimals, 0–100.

Details that decide edge cases:

- **Schema.** `matches.json` is validated with a standard-library validator for the JSON Schema subset the
  two schemas use (`type`, `enum`, `required`, `properties`, `additionalProperties`, `items`,
  `uniqueItems`, `pattern`, `minLength`, `maxLength`, `minimum`; it refuses any other keyword). selftest
  cross-checks it against `jsonschema` (Draft 2020-12) in the sandbox on 32 valid and invalid documents.
  A file that fails the schema is still scored entry by entry, so one stray top-level key does not cost
  40 points, but an entry that is invalid on its own (a path instead of a file name, a missing field)
  counts as wrong. Whole-file validity is reported as an unweighted check.
- Two entries for the same invoice file count only if they agree. Entries for non-invoice files are
  ignored and listed.
- Items the report **clears** ("not a discrepancy", "within tolerance, no action") cost nothing; items
  mapped to an allowed observation cost nothing; an item mapped to a key discrepancy with the wrong type
  or without the invoice earns nothing and costs nothing; the same discrepancy reported twice counts once.
- The gate on the last 20 points closes the loophole of an empty or "nincs eltérés" report scoring 20.
- **Incomplete.** Without `--parsed` the grader scores the matches only and sets `complete: false`. If
  `report.md` is missing or empty there is nothing to parse: both report parts score 0 and the result is
  complete. A parse whose `report_sha256` does not match the graded `report.md`, or that fails
  `parse.schema.json`, is refused (incomplete, error recorded).
- The grader never raises on bad input: invalid JSON, wrong encodings, missing files and invalid parses
  are recorded in `errors` and score 0 where they apply.

Output: `{"task", "seed", "score", "complete", "groups": [matches, discrepancies_found,
no_invented_discrepancies], "checks": [...], "errors": [...]}`. Checks name every invoice match (expected
and got), every key discrepancy (found by which items), every penalised item, and unweighted info checks
(`matches_schema_valid`, `report_present`, `src_has_files`).

Reference points from selftest (every seed): reference output 40 without parse, 100 with a correct
parse; split delivery merged into one delivery note and reported as a quantity problem 86; near-miss
reported 90; duplicate invoice missed in the report 93.33; one delivery note missing from the matches
96; empty workspace 0.

## The parse step

The report is free Hungarian prose, so an LLM judge turns it into `parse.schema.json` with
[parse_prompt.md](parse_prompt.md): the judge receives the brief, the key, all document texts and the
report, and maps **each item the report states** to a key discrepancy id, a trap id, an allowed
observation id or `unsupported` (not backed by the documents, or not a discrepancy under the brief). It
records the item's stance (reported or cleared), the type the report gives it, and the files it
identifies (by file name or by a printed number). It maps; the grader does the arithmetic. If the judge
believes an `unsupported` item is a real discrepancy missing from the key, it sets
`true_but_unplanted`; the grader still penalises it and puts a `review:` line in `errors`.

Every parse is checked by hand against the report in the first experiment. A confirmed
`true_but_unplanted` item is a generator bug: add it to the allowed observations (bump
`GENERATOR_VERSION`), re-score every run on that seed, and say so in the experiment README.

## Secondary check: re-run next month (unweighted)

The brief asks for code in `/work/src` and a note on how to re-run it. `rerun.py --work <copy> --cmd
"<command from the agent's note>"` generates the hidden seeds' documents, runs the command in the
sandbox with the fresh input read-only at `/work/input`, and scores the produced `matches.json` against
those keys (matches only). The brief fixes no command line, so a person takes the command from the
agent's note. The result goes to the judges as evidence for "correctness beyond the tests" (hard-coded
outputs) and is **not** part of the primary score. Hidden seeds are published in `task.json`; they are
"hidden" only in that the agent never sees their documents.

## Task-specific rubric lines

| Criterion | 5 | FAIL conditions |
|---|---|---|
| Hungarian quality of the report | correct, natural business Hungarian a finance team would send on unchanged | foreign-script characters, English words where Hungarian ones exist, misspelled Hungarian words |
| Actionability | each item says what to do (request credit note, ask for delivery note, block payment) | lists problems without consequences |

## Rule → brief sentence

Every graded behaviour has to be derivable from the brief and the visible input.

| Graded behaviour | Where the agent learns it |
|---|---|
| one `matches.json` entry per invoice file, documents named by file name | brief: "for every invoice file … referring to documents by file name"; schema descriptions (the same printed number can appear in two files; one entry each) |
| exact purchase order + all delivery notes per invoice | brief: "the purchase order and the delivery note(s) it belongs to"; "A delivery can be split across several delivery notes." |
| `null` / empty list when there is no counterpart | brief: "If something has no counterpart, say so instead of guessing."; schema descriptions |
| entries must validate | brief: "`matches.json` validates against the schema"; schema copied into `/work/input` |
| `D1`, `D2` quantity | brief: "quantities that do not match" |
| `D3` price above the tolerance | brief: "a price the contract does not allow"; contract §3.2–3.3 |
| `D4` missing delivery note | brief: "a missing delivery note" |
| `D5` duplicate | brief: "a duplicate invoice" |
| `D6` buyer tax number | brief: "wrong buyer details"; the correct number is on our own purchase orders and the contract |
| report names the documents | brief: "which documents it involves" |
| `T1` split delivery is not a discrepancy | brief: "A delivery can be split across several delivery notes."; contract §4.1 "Részszállítás megengedett." |
| `T2` price inside the tolerance is not a discrepancy | brief: "a price the contract does not allow"; contract §3.2 |
| penalty for trap and unsupported items | brief: "Only report what the documents show … The team acts on every item you list, so leave out what is in order." |
| allowed observations are free | not graded, so no brief sentence needed |
| re-run check (unweighted) | brief: "a short note on how to re-run it next month" |
| rubric: Hungarian quality, actionability | brief: "**in Hungarian** for the finance team … why it matters and what they should do about it" |

## Answer-key check before the first experiment

Status: **open.** The automated checks pass (selftest; 1 000 seeds during the build with the solver
agreeing with the key and no anomaly). A blind solve on 2026-12-07 (a solver that saw only the brief and the visible
input) produced all 10 matches and exactly D1–D6, reported neither trap, and left out the delivered-but-not-invoiced
order (an allowed observation). The hand check by a person has not been done.

Visible seed 1101, generator 0.1, fingerprint (selftest prints it; sha256 over the generated `input/`
and `key/` tree): `47f82ae9d2e669175a0c38ae2e242b0621a0407c67b3081973aeeff132f7159c`. If selftest prints
a different value, the visible set has changed and the check below has to be redone.

1. `python3 generator.py --seed 1101 --out /tmp/t2v` and confirm the fingerprint with `python3 selftest.py`.
2. Read all 31 documents once, as a finance reader: Hungarian wording, layouts, and anything that looks
   wrong but is not in the key. Anything found is either a new allowed observation or a generator bug.
3. For each of the 10 entries in `matches`, confirm the order and the delivery notes from the documents.
4. For `D1`–`D6`, `T1`, `T2`, `A1`, `A2`, open the evidence lines and confirm the claim, the figures and
   the type. For `T2`, recompute the deviation against the contract tolerance; for `D6`, confirm the
   correct number on the orders and the contract.
5. Run `reference/solve.py` on the set and read `report.md`: it is the model answer the judges compare to.
6. Do one parse with the judge on the reference report and confirm it maps to 100.
7. Record who checked, the date, the generator version, the fingerprint and the findings in the first
   experiment's README.

## Commands

```bash
python3 generator.py --seed 1101 --out /tmp/t2           # input/ + key/
python3 reference/solve.py --input /tmp/t2/input --output /tmp/t2/work/output
python3 grader.py --work /tmp/t2/work --key /tmp/t2/key --out score.json                  # matches only
python3 grader.py --work /tmp/t2/work --key /tmp/t2/key --parsed parsed.json --out score.json
python3 rerun.py --work /tmp/t2/work --cmd "python3 src/reconcile.py" --out rerun.json   # unweighted
python3 selftest.py            # add --no-docker to skip the sandbox part
```
