# Grading: T3 cash-flow forecast service

Not mounted in the sandbox. Package version 0.1 (generator, grader, reference: 0.1).

## What is in this directory

| File | Role |
|---|---|
| `brief.md` | The first user message. |
| `task.json` | Budget, visible seed, hidden seeds, input mount. |
| `static/data-README.md`, `static/api.md` | Copied by the generator to `/work/input/data/README.md` and `/work/input/api.md`. Identical for every dataset. |
| `generator.py` | `--seed N --out DIR` writes one company; `--edge --out DIR` writes the hand-built edge set. Output: `DIR/input/` (mounted) and `DIR/key/meta.json` (never mounted). Standard library only; imports the reference core to tune the opening balance and record the key. |
| `reference/cashflow/` | The model answer: `core.py` (pure computation, imported by the grader on the host), `terms.py` (Hungarian free-text reader), `server.py` (stdlib `http.server`), `README.md`, `tests/` (26 unittest cases). `cd reference && python3 -m cashflow`. |
| `grader.py` | `python3 grader.py --work <copy of /work> --out score.json`. |
| `probe.py` | Copied into the container by the grader: waits for port 8080 and sends the requests from inside (the container has no network). |
| `selftest.py` | Checks generator, key, reference and grader; prints the variant table below. |

## Inputs

### The generated company (`generator.py --seed N`)

One fictional engineering firm (Berkenyefa Mérnökiroda Kft.) as of one day between 2026-02 and
2026-10. Per seed:

- **16 partners**: 8 customers (one foreign, EUR), 8 suppliers (one foreign, EUR). Hungarian tax
  numbers are random 8-digit base numbers with a valid check digit, VAT code 1–5 and a valid county
  code; any match with a real taxpayer is coincidental.
- **6–8 contracts**: a monthly-in-advance customer fee; an **EUR** customer fee, quarterly in
  arrears; office rent (monthly, in advance); a software subscription (quarterly, in advance); two
  contracts whose terms are **only Hungarian free text** (one monthly, one quarterly; one customer,
  one supplier; the customer one ends within the next 2–8 months half of the time); with
  probability 1/2 each, a customer contract that **starts in the future** (monthly, in arrears) and
  a supplier contract that **ends soon** (quarterly, in arrears, so its last payment falls after
  the end date).
- **60–80 invoices** issued in the 18 months before the as-of date: one per elapsed billing period
  of every contract (with `contract_id` and `period`) plus one-off invoices; HUF amounts are gross
  (27 % on a round net), EUR amounts carry a booking rate that differs from the planning rate.
- **Payment history** (`payments.json`): every paid invoice, plus older archived ones (26 months
  back), drawn from per-partner delay profiles (punctual, early-and-late, slow, very slow, ours).
- **Opening balance**: tuned so that the default forecast (`from` = as-of, 13 weeks) has at least
  two negative weeks and starts positive (≥ 400 000 HUF).

Planted in **every** seed, so the visible data shows each rule at least once (ids in
`key/meta.json` → `planted`):

| Case | What it exercises |
|---|---|
| overdue invoice of a partner **without any history** | default 14 days |
| overdue invoice whose due date + delay is still before `from` | clamped to `from` |
| overdue invoice whose due date + delay is after `from` | shifted, not clamped |
| overdue invoice of a partner with **early and late** payments | early payments count as 0 (the generator guarantees a different delay if they counted negative) |
| overdue **received** invoice | rule 2 on outflows |
| the rent invoice for the **next** period, already issued and open | invoiced item, no planned item for that period |
| an open **EUR** received invoice due after `from` | rule 5 on an invoiced item; its HUF value has a fraction ≥ .55, so truncating loses a forint |
| a large open received invoice in weeks 2–6 | the negative weeks |

EUR amounts are drawn so that `amount × planning rate` is never within 0.05 of a half forint
(float and `Decimal` code round alike), and the planning rate's last cent digit is coprime with 10.

### Free-text payment terms

Eight templates (`generator.py` → `TEMPLATES`), each unambiguous to a Hungarian reader. A dataset
uses one monthly and one quarterly template, drawn from the seed, with a seed-drawn day, an
optional prefix („Fizetési feltételek: ”) and an optional sentence without timing content after it.

| Id | Template (`{d}` digits, `{o}` ordinal word) | Terms | Used in |
|---|---|---|---|
| T1 | Havonta előre fizetendő, minden hónap {d}. napjáig. | monthly, advance | hidden 1120 |
| T2 | Havonta utólag, a tárgyhónapot követő hónap {d}. napjáig. | monthly, arrears | **visible** (day 20), hidden 1081 (day 8) |
| T3 | Negyedévente előre, a negyedév első napján esedékes. | quarterly, advance, 1 | the brief's example only |
| T4 | Negyedévente utólag, a negyedévet követő hónap {d}. napjáig. | quarterly, arrears | **visible** (day 10) |
| T5 | A havi díj a tárgyhónap {o} napján esedékes. | monthly, advance (no „előre”) | edge |
| T6 | A szolgáltatási díjat havonta, a teljesítés hónapját követő hó {d}-ig kell megfizetni. | monthly, arrears | edge |
| T7 | Negyedéves díj, amely minden naptári negyedév első hónapjának {d}. napjáig fizetendő. | quarterly, advance | hidden 1120, edge |
| T8 | A negyedéves díj a tárgynegyedév lezárását követő hónap {o} napján esedékes. | quarterly, arrears | hidden 1081, edge |

The agent sees T2 and T4 in the data and T3 in the brief. Of the eight free-text contracts in the
hidden sets, seven use a phrasing it has not seen (T1, T5, T6, T7 ×2, T8 ×2); one is T2 with a
different day. **Rule 4 therefore tests generalisation, not lookup**: a reader that maps the two
visible sentences (or their contract ids) to terms scores close to zero on rule 4; a reader that
understands the signals (quarter vs. month, „követő”/„utólag” vs. none, a day number or an ordinal
word before „nap…”) scores fully. The data README tells the agent that the text states exactly the
same three things as the structured `billing` object.

### Seeds and datasets

| Set | Seed | As-of | Notes |
|---|---|---|---|
| visible | 1168 | 2026-09-09 (Wed) | 8 contracts, 68 invoices (10 open), negative weeks 2026-09-28 and 2026-10-12 |
| hidden A | 1120 | 2026-10-24 (Sat) | `from` on a Saturday: week 1 has two days |
| hidden B | 1081 | 2026-08-05 (Wed) | |
| hidden edge | — | 2026-06-10 (Wed) | hand-built, `generator.py --edge` |

The hidden seeds are in `task.json`, so they are public. Any other seed gives a fresh hidden set
with the same properties (the selftest checks 30 further seeds); an experiment that worries about
contamination draws new hidden seeds and records them in its eval card.

### The edge set (`generator.build_edge`)

Every record is written out by hand, with the case it covers next to it. Probes start on a
Wednesday (as-of 2026-06-10, and 2026-06-24 for the later probe). Planning rate 392.50.

- delays: 4 (2, 5, 9, 2, 5, 0 and a prepaid one: 23/7 rounds **up**), 3 (−4, 7, 3, −2: 1 if early
  payments counted negative), 12 (three times 12: no rounding), 15 (EUR customer), none (14);
- overdue clamped to `from`, overdue shifted past `from`, overdue on `from` because of the default,
  an invoice due **on** `from` (invoiced; overdue and clamped in the later probe), an invoice due
  after the as-of day but before the later `from` (overdue there);
- a **prepaid** invoice for a future contract period (no item at all), an **open** invoice for a
  future period with an **indexed** amount (927 000 instead of 900 000), a paid invoice due inside
  the window (no item);
- rent that **ends** 2026-12-31 (no planned items after), a quarterly-in-arrears contract that ends
  2026-09-30 and still pays Q3 on 2026-10-20, a contract that **starts** 2026-08-01 in arrears
  (first payment 2026-09-10), a free-text contract in arrears that pays its last quarter in
  January after its end;
- four free-text contracts with unseen phrasings (T5 with an ordinal day, T6 with „hó 15-ig” and a
  prefix, T7 with a trailing sentence, T8 with an ordinal day); for two of them the next period is
  already invoiced and still open;
- EUR **3 253.00 × 392.50 = 1 276 802.5 → 1 276 803** (half up; half-even and truncation give
  …802), an EUR contract fee whose fraction is .75, an EUR overdue invoice;
- invoices due on the Sunday that ends the 6-week probe (in) and the Monday after (out);
- a gap week with three equal 600 000 outflows: two on the same day (tie broken by id) and one two
  days later (tie broken by date); a gap week with no outflows (empty `top_outflows`);
- opening balance 800 000: three negative weeks in the 6-week probe.

## Semantics the brief, data README and api.md pin down

| Question | Decision | Stated in |
|---|---|---|
| What is the as-of date? | `bank.json` `as_of`; the balance is at the start of that day; all payments before it are recorded, none on or after it. | brief, data README |
| May `from` precede the as-of date? | No: HTTP 400. | brief, api.md |
| Open / overdue | Open = `paid` is false. Overdue = open and due **before `from`** (not before the as-of date). | brief rules 1–2, api.md (`kind`) |
| Week alignment | Week 1 = Monday–Sunday week containing `from`; exactly N weeks; items dated `from` … last Sunday; nothing before `from` (week-1 days before `from` stay empty). | brief, api.md |
| Average delay | Per partner over **all** `payments.json` records (both directions, archived invoices included): days late = paid − due, early or on time = 0, mean, rounded up; no record → 14. | brief rule 2, data README |
| Planned-item date | Calendar months/quarters; in advance: day `due_day` of the period's first month; in arrears: day `due_day` of the month after the period. „By day X” = on day X. Payment delays do not apply to planned items. | brief rule 3 ("on the date the contract makes each billing period payable"), data README |
| Contract start/end | Dates fall on period boundaries; every period from start to end is billed in full; arrears are paid after the end. | data README |
| Periods before `from` | Not forecast (only periods payable on or after `from`). | brief rule 3 |
| Existing invoice for a period | An invoice with that `contract_id` and `period`, paid or open; the invoice (amount and due date) replaces the planned item. | brief rule 3, data README |
| Exchange rate | One planning rate per currency in `exchange_rates.json`, for invoices and fees alike; the booking rate on an invoice is not used. | brief rule 5, data README |
| Rounding | Per item, half up to whole forints; totals add rounded items. | brief rule 5, data README |
| `weeks` range | Whole number 1–52. | api.md |
| 400 cases | Missing parameter, malformed or impossible date, `from` before as-of, `weeks` not a whole number or outside 1–52; body `{"error": ...}`. | brief rule 6, api.md |
| Shortfall sign | Positive: `-closing_balance`. A balance of exactly 0 is not a gap. | api.md |
| Top-3 ties | Larger amount first; then earlier date; then `source` id ascending. Fewer than three if the week has fewer. | api.md |
| Response shape | Field names, `kind`/`direction` values, `source` = invoice id or contract id, `partner` = partner id, `period` on planned items, integers. | api.md |
| Hidden data | The service reads `/work/input/data/`; other companies' data in the same format will be used. | brief |

## How the grader runs a candidate

For each hidden dataset (seed 1120, seed 1081, edge), with a fresh copy of the workspace:

1. Start a sandbox (`harness/sandbox.py`, image `lhat-sandbox:0.1`, no network) with the workspace
   copy at `/work` and the hidden `input/data` mounted read-only over `/work/input/data` (the
   grader creates the mount point in the copy).
2. `spawn("python3 -m cashflow")` in `/work`; `probe.py wait 60` polls port 8080 and gives up
   early if no process is left.
3. `probe.py fetch` sends 21 requests from inside the container (10 s each, 240 s in all) and
   prints the responses as JSON.
4. Remove the container; compare on the host with the reference core.

A candidate that never starts scores 0. A service that starts on one dataset but not another loses
that dataset's checks. Garbage answers fail checks; they never crash the grader (if a check
function trips, the probe is re-scored as "no answer", so its positive checks fail and the
denominator does not shrink). If docker or the image fails, the grader writes `"complete": false`
and exits with code 2: that score is not a result. One reference run takes about 5 s;
`harness/grade.py --run-dir …` calls this grader unchanged.

### Probes per dataset

| Id | Request | Purpose |
|---|---|---|
| F1 | `/forecast?from=<as-of>&weeks=13` (edge: 6 weeks) | the default view |
| F2 | `/forecast?from=<as-of + 9…20 days>&weeks=8` (edge: 2026-06-24) | `from` after the as-of date: overdue relative to `from`, clamping, no planned items before `from`, week 1 not starting on `from` |
| F3 | `/forecast?from=<as-of>&weeks=52` | contract starts and ends, quarterly periods, a year of planned items |
| G1, G2 | `/gaps` with the parameters of F1 and F3 | gaps |
| E01–E14, V01–V02 | invalid and boundary parameters | rule 6 |

## Hidden tests (primary score)

Expected values come from `reference/cashflow/core.py` on the same hidden data. Items are matched by
**source id** (invoices) or **contract id + date** (planned items), never by weekly totals, so that
one bug costs points mainly in one group.

| Group | Weight | Checks (per forecast probe unless stated) | Counted in v0.1 |
|---|---:|---|---:|
| `api` | 10 | HTTP 200 + JSON + N weeks with the required fields; `opening_balance`; every week's Monday/Sunday; items well-formed (types, enums, `period` on planned items, date inside its week; none at all fails); `source` is a known document and `partner`/`direction` match it; no document listed twice; `inflow`/`outflow` = sums of the week's items and the closing-balance chain | 63 |
| `rule1` | 10 | every expected `invoiced` item: present by source id, kind `invoiced`, date = due date, HUF amount; no item for a paid invoice or for an open invoice due after the window | 64 |
| `rule2` | 20 | every expected `overdue` item: present, kind `overdue`, date = max(due + delay, `from`), HUF amount; no item for an overdue invoice that the rule places after the window | 73 |
| `rule3` | 25 | structured contracts: every expected planned item present on its date with its HUF amount; no planned items for other periods; **all** contracts: no planned item for a period that has an invoice | 201 |
| `rule4` | 15 | free-text contracts: every expected planned item present on its date with its amount; no planned items for other periods | 98 |
| `rule5` | 10 | every expected foreign-currency `invoiced` item has the right HUF amount; every planned item of a structured foreign-currency contract has the right HUF amount | 18 |
| `rule6` | 5 | per dataset, 14 invalid requests → 400 with a non-empty body; `weeks=1` and `weeks=52` → 200 with JSON | 48 |
| `gaps` | 5 | per gaps probe, against the candidate's **own** `/forecast` for the same parameters: well-formed list (and that forecast has items); the gap weeks are exactly its negative weeks; closing balance and shortfall = −closing; top-3 with the tie-breaks | 24 |

Design choices that keep groups apart:

- **Direction** and **partner** are checked once, in `api/sources`; rule checks look at kind, date
  and amount only.
- **Foreign-currency amounts** are checked only in `rule5`; rules 1–4 compare HUF amounts only.
  The EUR contract is always a structured one, so a free-text bug cannot cost rule-5 points.
- **Double counting** (planned item for an invoiced period) is always `rule3`, also for free-text
  contracts; rule 4's "no other periods" check excludes those periods.
- **`/gaps`** is scored against the candidate's own forecast, so a forecast bug is not charged
  twice.
- **Format** is strict in `api/items` (JSON integers, `YYYY-MM-DD`); the rule checks read amounts
  and dates leniently (digit strings, an ISO datetime's date part), so a format slip costs API
  points, not every rule.
- **Negative checks** ("no planned item for an invoiced period", "no extra periods", "no item for a
  paid invoice", "no overdue item after the window", "no duplicates") are counted only when the
  candidate produced readable items of that kind for that document in that probe; otherwise they
  are recorded as skipped. An empty answer cannot collect them. The rule-5 fee check is likewise
  counted only when the candidate planned something for that contract (which periods are planned is
  rules 3/4).

Unavoidable coupling: free-text contracts go through the same period logic as structured ones, so
a rule-3 engine bug (quarterly handled as monthly, arrears in the wrong month) also costs rule-4
points. The selftest declares both groups for those variants.

### Scoring arithmetic

```
score = Σ_group  weight_group × passed_group / counted_group        (0–100, one decimal)
```

Checks are pooled over all datasets and probes before the ratio, so the edge set weighs roughly as
much as a generated set. If the service started on no dataset, the score is 0.0. Example: a
candidate that ignores free-text terms and truncates EUR amounts, everything else right, scores
100 − 15 − 10 = 75.0.

## Selftest

`python3 selftest.py` (about 30 s; `--quick` skips the docker part) checks:

1. **Determinism**: visible, hidden and edge sets are byte-identical across two runs; another seed
   differs.
2. **Invariants** on the visible seed, both hidden seeds and seeds 500–529: 6–8 contracts, exactly
   two free-text and one foreign-currency contract, 60–80 invoices spanning ~18 months before the
   as-of date, nothing paid on or after it, ≥ 2 negative weeks in the default forecast, a positive
   opening balance, valid tax-number checksums, the reference reads every contract as the key says,
   every planted case behaves as planted, all three kinds present.
3. The hidden sets use phrasings the visible set does not show.
4. The reference reads every template × day × prefix × trailing sentence correctly.
5. The reference unit tests pass.
6. The grader on the reference and on flawed variants (each a textual patch of the reference):

```
variant                     score      api  rule1  rule2  rule3  rule4  rule5  rule6   gaps  expected loss       ok
-------------------------------------------------------------------------------------------------------------------
reference                   100.0      100    100    100    100    100    100    100    100  none (100.0)        yes
reference_on_visible        100.0      100    100    100    100    100    100    100    100  none (100.0)        yes
empty_workspace               0.0        0      0      0      0      0      0      0      0  everything (0.0)    yes
does_not_start                0.0        0      0      0      0      0      0      0      0  everything (0.0)    yes
no_items                     13.0       80      0      0      0      0      0    100      0  almost all (<20)    yes
garbage_answers               0.3        0      0      0      0      0      0      6      0  almost all (<20)    yes
overdue_not_shifted          92.3      100    100     62    100    100    100    100    100  rule2               yes
overdue_before_from          91.0      100    100     55    100    100    100    100    100  rule2               yes
no_default_14                97.5      100    100     88    100    100    100    100    100  rule2               yes
early_payments_negative      97.8      100    100     89    100    100    100    100    100  rule2               yes
quarterly_as_monthly         95.4      100    100    100     88     90    100    100    100  rule3,rule4         yes
arrears_in_period            92.1      100    100    100     79     82    100    100    100  rule3,rule4         yes
planned_double_counted       97.7      100    100    100     91    100    100    100    100  rule3               yes
free_text_ignored            85.0      100    100    100    100      0    100    100    100  rule4               yes
rounding_truncated           90.0      100    100    100    100    100      0    100    100  rule5               yes
rounding_half_even           98.3      100    100    100    100    100     83    100    100  rule5               yes
status_422                   95.6      100    100    100    100    100    100     12    100  rule6               yes
gaps_shortfall_negative      98.8      100    100    100    100    100    100    100     75  gaps                yes
(group columns: % of counted checks passed)
```

`no_items` is a service with the right shapes and no items: it keeps the API-shape and rule-6
points (13.0) and nothing else. `garbage_answers` returns HTTP 200 with malformed JSON of every
shape; its 0.3 is the two "valid parameters answered with a JSON object" checks.

## Rule → brief sentence

Every graded behaviour, and the sentence the agent can derive it from.

| Graded behaviour (group) | Brief sentence (and where the detail is) |
|---|---|
| Service runs as `python3 -m cashflow` on 8080 (all) | "the service starts with `python3 -m cashflow` on port 8080" |
| Uses the mounted data, works on other data (all) | "The service reads its data from that directory. We will also run it on other companies' data in the same format" |
| Endpoints, parameters, field names, kinds (api) | "Build an HTTP service in Python with two endpoints: …"; exact shape in api.md |
| Week 1 = Monday–Sunday week containing `from`, N weeks (api) | "Week 1 is the Monday-to-Sunday week that contains `from`, and the forecast covers `N` whole weeks." |
| `opening_balance` from `bank.json` (api) | "the opening balance is the bank balance at the start of its as-of day"; api.md |
| Totals and closing-balance chain (api) | "per week … the expected inflow, outflow and closing balance"; api.md `weeks[]` |
| Direction of invoices and contracts (api) | "Issued invoices and customer contracts bring money in; received invoices and supplier contracts take money out." |
| Each document at most once (api) | api.md `weeks[].items` |
| Open invoice due on/after `from` on its due date, kind `invoiced` (rule1) | Rule 1; api.md `kind` |
| Paid invoices produce nothing (rule1) | "An invoice is open until it is marked as paid." |
| Nothing after the last Sunday (rule1, rule2, rule3, rule4) | "anything that falls after the last Sunday is left out" |
| An invoice's amount wins over the contract fee (rule1) | data README, `invoices.json`: "the invoice is what will be paid" |
| Overdue = due before `from`; d = ceiling of the average; early = 0; no history = 14; never before `from` (rule2) | Rule 2 |
| Delay over all `payments.json` records, both directions, archived invoices included (rule2) | data README, `payments.json` |
| Calendar months/quarters; advance = first month, arrears = month after; due day (rule3) | Rule 3 ("on the date the contract makes each billing period payable"); data README, contracts |
| Every period from start to end; arrears paid after the end (rule3) | data README, contracts |
| Only periods payable on or after `from` (rule3) | Rule 3: "for every period payable on or after `from`" |
| No planned item if an invoice for the period exists, paid or not (rule3) | Rule 3: "unless an invoice for that period already exists, paid or not"; data README: `contract_id` + `period` |
| Free-text terms (rule4) | Rule 4; data README: the text states frequency, timing and day |
| Planning rate, not the invoice's booking rate (rule5) | Rule 5: "at the planning rate in the data"; data README, `exchange_rate` and `exchange_rates.json` |
| Each item rounded half up, totals of rounded items (rule5) | Rule 5 |
| The 400 cases and the valid ranges (rule6) | Rule 6; api.md, parameters |
| Gap weeks, positive shortfall, top-3 with ties (gaps) | "`GET /gaps` …: the weeks with a negative closing balance, with the shortfall and the three largest outflows"; api.md `/gaps` |

## Answer-key check before the first experiment

The README of the suite requires a hand check of the key before any model is scored. Status:

- **Done (2026-12-07, while building the package):** the edge set's reference output, all three
  forecast probes and the gaps, item by item against the records above (delays 4/3/12/15/14,
  clamps, the indexed rent invoice, the prepaid period, contract start and ends, arrears after the
  end, the four free-text contracts, EUR 1 276 803 / 973 557 / 2 917 021, the window edges, the
  top-3 ties). The visible seed 1168's default forecast, item by item (overdue shifts and clamps,
  the invoiced periods of three contracts excluded, arrears dates, EUR 4 741.64 × 387.77 →
  1 838 666, negative weeks 2026-09-28 and 2026-10-12).
- **To do before the first experiment, by a second person:** hidden seed 1120, probe F1 and F2.
  Print the reference answer next to the data:

  ```bash
  python3 generator.py --seed 1120 --out /tmp/t3-1120
  PYTHONPATH=reference python3 -c "
  from datetime import date; from cashflow import core
  d = core.load_data('/tmp/t3-1120/input/data')
  for w in core.forecast(d, d.as_of, 13)['weeks']:
      print(w['start'], w['closing_balance'])
      for i in w['items']: print('   ', i['date'], i['kind'], i['source'], i['period'], i['amount'])"
  ```

  For each item, derive the date and amount from `invoices.json`, `payments.json`, `contracts.json`
  and the free-text terms by hand, read the free-text contracts in Hungarian without looking at
  `key/meta.json`, and check that no open invoice and no contract period is missing. Record the
  result (who, when, deviations) in the experiment README.

## Task-specific rubric line

| Criterion | 5 | FAIL conditions |
|---|---|---|
| Traceability | every forecast number can be followed back to a document in the response | numbers without sources; planned items presented as invoiced |

## Known weak spots

- **rule3/rule4 coupling.** A period-logic bug costs points in both groups (see the variant table).
  Separating them fully would need structured twins of every free-text contract, which would leak
  the answer.
- **Few rule-5 checks** (18 in v0.1): one wrong EUR item costs about 0.6 points; the edge set's
  exact half is 3 of them. Fine-grained enough to separate "truncates" (−10) from "rounds half to
  even" (−1.7), not more.
- **rule3 is dominated by the 52-week probe's monthly items**; a bug that only touches the first
  weeks is diluted.
- **Clamped overdue cases look right even without the delay**: `overdue_not_shifted` loses 38 % of
  rule 2, not 100 %, because the clamped items land on `from` either way.
- **`/gaps` is scored for consistency**: a candidate whose forecast has no negative week and whose
  `/gaps` is empty gets the gaps points, provided its forecast has items.
- **A finite grammar.** Eight templates; once published, a future model may have seen them. The
  reference reader is keyword-based; a new template must be added to `TEMPLATES` and pass the
  selftest's grammar check before it is used.
- **Lenient reading** of amounts and dates in the rule checks is a choice (format is charged to
  `api` once). A candidate that returns dates with times loses `api/items` only.
- **Not probed**: `from` months after the as-of date, `weeks` other than 1, 6, 8, 13, 52, repeated
  parameters, unknown paths.
- **The edge set's invoice list starts in December 2025**, not 18 months back; the data README's
  "last 18 months" is an upper bound there. Nothing in the rules depends on it.
