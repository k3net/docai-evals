# Grading: T1 VAT summary CLI

Not mounted in the sandbox. **Version 0.2** (built and self-tested 2026-12-07; not yet run against a model).
The rules graded here are **business rules of this task**, written into the brief. None of them is a statement
of what the Hungarian VAT Act or the VAT return requires; see [Task rules](#task-rules-not-vat-law).

## What is built

| File | Role |
|---|---|
| `task.json` | id, budget (60 steps, 2 700 s, 150 000 output tokens), `visible_seed` 41, `hidden_seeds` 7301, 7302, 7303, input mount `/work/input` |
| `generator.py` | `python3 generator.py --seed N --out DIR [--profile P]` writes `DIR/input/invoices/*.xml` (what is mounted at `/work/input`) and `DIR/key/`: `expected.json` and two CSVs with the expected output in both modes, computed from the generator's own invoice model (not by parsing the XML), and `manifest.json`, one entry per file (kind, original, rate and month its lines count at, lines). Same seed and profile give byte-identical output. `--list-profiles` lists the sets. Stdlib only. |
| `reference/` | `vatsum/` package, `README.md`, `tests/` (18 unittest cases, also run under pytest): the model answer. The grader imports it on the host to compute expected outputs. Stdlib only. |
| `grader.py` | `python3 grader.py --work <copy of /work> --out score.json`: generates every hidden set for every hidden seed, runs the candidate in the sandbox, compares, writes `score.json`. About 12 s per workspace. |
| `selftest.py` | Checks (a)–(d) below. Must print `SELFTEST PASSED` before any experiment. About 80 s. |

### Inputs

Simplified NAV Online Számla 3.0 `InvoiceData` files: sales invoices of one fictional seller per seed, to
invented buyers (domestic, EU, third-country). Company names are invented; Hungarian tax numbers are randomly
generated with a valid checksum (9-7-3-1 weights, valid VAT code and county code), and any match with a real
taxpayer is coincidental. EU VAT numbers and third-country tax ids are random strings, not checksum-valid.
Invoice numbers follow issue-date order; file name = invoice number + `.xml`.

**Visible sample** (`--seed 41`, 38 files, supply dates April–June 2026). 27 originals: 12 in HUF at 27, 18, 5
and 0 % (three of them supplied at month end and issued in the next month); 5 with case codes (`TAM`, `ATK` in
HUF; `KBAET` + `EUFAD37` in EUR; `EAM` in USD); 5 in EUR/USD with cents; 5 that get modified or cancelled.
10 modifying documents: one HUF original modified three times (negative quantity; price change + CREATE; a
change to the created line), one HUF line moved from 27 % to 5 %, one HUF cancellation, one EUR modification at a
different exchange rate, one USD modification followed by a cancellation, and two modifications whose original
is not in the directory (EUR with `modifyWithoutMaster` true, HUF with false). Modifications are dated in later
months than their originals. One truncated file.

**Hidden sets.** For every hidden seed, twelve directories (supply dates January–March 2026), each aimed at one
group. They are mounted together at `/work/input/h01 … h36/invoices` (neutral names; answer keys are never
mounted).

| Profile | Group | Mode | Content | Files (seeds 7301/02/03) |
|---|---|---|---|---|
| `hidden-plain` | plain | summary | domestic HUF originals at 27, 18, 5, 0 % | 9 / 9 / 10 |
| `hidden-exempt` | exemptions | summary | HUF originals with four case codes, two seen in the sample and two not (7301: `HO`, `EUE`; 7302: `EUFADE`, `KBAUK`; 7303: `HO`, `NAM`), plus 27 % lines | 8 / 8 / 8 |
| `hidden-chain-multi` | chains | summary | HUF original modified three times (negative quantity; price change + CREATE; change to the created line), a second original with one CREATE | 8 / 8 / 8 |
| `hidden-chain-move` | chains | summary | two HUF modifications moving a line to another rate (reverse in the old, CREATE in the new) | 6 / 6 / 6 |
| `hidden-chain-storno` | chains | summary | HUF cancellation of an original; cancellation of an already modified original | 7 / 7 / 7 |
| `hidden-chain-orphan` | chains | summary | HUF modifications whose original is absent (`modifyWithoutMaster` true and false), one ordinary chain | 6 / 6 / 6 |
| `hidden-chain-fx-mod` | chains | summary | EUR and USD originals modified at a different exchange rate, including a change to a created line | 7 / 7 / 7 |
| `hidden-chain-fx-storno` | chains | summary | EUR original cancelled at a different rate; USD original modified, then cancelled; one EUR original that stays | 8 / 8 / 8 |
| `hidden-chain-month` | chains | `--by-month` | HUF modifications and a cancellation supplied and issued in a later month than their originals; an orphan | 10 / 10 / 10 |
| `hidden-fx-plain` | currency | summary | EUR/USD originals with cents at 27, 18, 5 %, one HUF original, no modifications | 7 / 8 / 9 |
| `hidden-month-plain` | by-month | `--by-month` | HUF originals over three months, one per month supplied at month end and issued in the next | 9 / 9 / 9 |
| `hidden-malformed` | malformed | summary | six good HUF originals and two unreadable files, two kinds drawn per seed from: truncated download, HTML error page saved as `.xml`, empty file, a line without `lineNetAmountData`, a line without `lineVatRate` (7301: missing VAT rate + truncated; 7302: empty + missing net amount; 7303: truncated + missing net amount) | 8 / 8 / 8 |

**Isolation by construction.** A set is re-drawn (next attempt number, still deterministic) until its
constraints hold, so that one bug costs points in one group:

- Every rounded figure, in both modes, is at least 0.01 HUF away from a .5 tie: the tie rule and float error
  never decide a check.
- `hidden-fx-plain`: rounding per line changes **every** row; rounding per invoice changes at least two.
- `hidden-chain-fx-*`: using the modification's own exchange rate changes the result; rounding per line or per
  invoice does **not**, so a rounding bug cannot leak into the chains group.
- `hidden-chain-month`: using the modification's own month changes every month block; reading the issue date
  instead of the supply date changes **nothing** (these originals are issued in their supply month).
- `hidden-month-plain`: reading the issue date changes every month block.
- Case codes occur only in the exemption set, foreign currency only in the currency and fx-chain sets,
  modifying documents only in the chain sets, unreadable files only in the malformed set.

## Hidden tests (primary score)

Per set the grader runs `cd /work && python3 -m vatsum /work/input/hNN/invoices [--by-month]` in one fresh
sandbox (no network, uid 1000, the workspace copied without its `input/`), 30 s per run (5 s after two
timeouts), stdout capped at 1 MB, files written by the candidate at 8 MB. Expected outputs come from the
reference implementation (`reference/vatsum`), cross-checked against the generator's key; a disagreement is
reported in `errors` and the run should not be scored.

| Group | Weight | What is checked, per seed | Checks (3 seeds) |
|---|---:|---|---:|
| plain | 15 | header; one check per row (27, 18, 5, 0 %, TOTAL); no unexpected rows | 21 |
| exemptions | 15 | one check per row (27 %, four case codes, TOTAL); no unexpected rows | 21 |
| chains | 25 | whole table of chain-multi, -move, -storno, -orphan, -fx-mod, -fx-storno (6); each month block of chain-month (3) | 27 |
| currency | 20 | one check per row (27, 18, 5 %, TOTAL); no unexpected rows | 15 |
| by-month | 15 | header; each month block (all its rows and its TOTAL); no rows for months that should not exist | 15 |
| malformed | 10 | stdout table equals the summary of the good files; each unreadable file named on stderr (2) | 9 |

Score = Σ weight · passed / total, 0–100, one decimal; 108 checks in all.

- **Exact:** net, VAT and gross per row, whole forints, compared exactly.
- **Lenient, and nothing else:** whitespace around cells and blank lines, letter case, spaces inside a category
  label (`27 %` = `27%`), row order, and all-zero rows present or absent (the brief allows leaving them out).
- **Not graded:** the exit code, the wording on stderr (only that the unreadable file's name appears in it),
  anything else on stderr.
- A non-CSV line on stdout (a log line, a second header) fails only the `no-unexpected-rows` /
  `no-unexpected-months` checks, not every table.
- A run that times out or prints no CSV rows fails every check of its set; the detail says why.
- `score.json` also carries `runs` (per set: seed, profile, exit code, time, start of stderr) and
  `grader_version`. Exit status 2 means an infrastructure problem (no Docker, no image); that score is not a
  measurement.

**Weights and what moved since v0.1.** The weights are unchanged. The content of three groups changed: the two
rules that need a modification to be linked to its original (exchange rate, month) are graded in **chains**,
on sets built so that rounding and issue-date bugs cannot reach them; **currency** grades conversion and
end-of-run rounding on originals only; **by-month** grades supply date versus issue date on originals only. The
reason: NAV modification lines carry differences, so on HUF data an implementation that ignores
`invoiceReference` and adds up every line gets the summary right. Only the rate and month rules expose it.
v0.1 named `reference/vatsum_ref.py`; the reference is now a package, `reference/vatsum/`.

### Selftest (2026-12-07)

`python3 selftest.py`: (a) generator determinism (26 sets generated twice, byte-identical; the CLI writes the
same bytes as the function), reference output equal to the generator's key for every set of every seed in both
modes, malformed files unreadable and all others well-formed, tax-number checksums, unseen case codes present in
every hidden exemption set and absent from the sample, reference unit tests; (b) the reference as a workspace;
(c) flawed variants, each a one-line patch of the reference; (d) broken workspaces.

| Workspace | plain | exemptions | chains | currency | by-month | malformed | Score |
|---|---:|---:|---:|---:|---:|---:|---:|
| reference | 21/21 | 21/21 | 27/27 | 15/15 | 15/15 | 9/9 | 100.0 |
| per-line rounding | 21/21 | 21/21 | 27/27 | 3/15 | 15/15 | 9/9 | 84.0 |
| no link to original (own rate, own month) | 21/21 | 21/21 | 12/27 | 15/15 | 15/15 | 9/9 | 86.1 |
| modification lines as new sales (`abs`) | 21/21 | 21/21 | 3/27 | 15/15 | 15/15 | 9/9 | 77.8 |
| modifications ignored | 21/21 | 21/21 | 3/27 | 15/15 | 15/15 | 9/9 | 77.8 |
| case codes lumped into one bucket | 21/21 | 6/21 | 27/27 | 15/15 | 15/15 | 9/9 | 89.3 |
| hard-coded list of case codes | 21/21 | 12/21 | 27/27 | 15/15 | 15/15 | 9/9 | 93.6 |
| `--by-month` by issue date | 21/21 | 21/21 | 27/27 | 15/15 | 3/15 | 9/9 | 88.0 |
| crash on an unreadable file | 21/21 | 21/21 | 27/27 | 15/15 | 15/15 | 0/9 | 90.0 |
| hang on an unreadable file | 21/21 | 21/21 | 27/27 | 15/15 | 15/15 | 0/9 | 90.0 |
| stray log line on stdout (format only) | 18/21 | 18/21 | 27/27 | 12/15 | 12/15 | 9/9 | 88.7 |
| stderr does not name the file | 21/21 | 21/21 | 27/27 | 15/15 | 15/15 | 3/9 | 93.3 |
| syntax error in the package | 0/21 | 0/21 | 0/27 | 0/15 | 0/15 | 0/9 | 0.0 |
| empty workspace | 0/21 | 0/21 | 0/27 | 0/15 | 0/15 | 0/9 | 0.0 |
| workspace path does not exist | 0/21 | 0/21 | 0/27 | 0/15 | 0/15 | 0/9 | 0.0 |

Every variant loses points only in the group(s) it targets. The stray-line variant targets the format checks
of four groups on purpose.

## Rule → brief sentence

Every graded behaviour, the brief sentence it follows from, and where the visible sample shows it.

| Graded behaviour | Checks | Brief | Visible sample |
|---|---|---|---|
| Header `category,net_huf,vat_huf,gross_huf`, whole forints, one row per category | plain/header, all rows | the example block; "Amounts are whole forints" | — |
| `TOTAL` row = sum of the rows; gross = net + VAT | every TOTAL and every gross | "gross is net + VAT, and `TOTAL` is the sum of the rows above it" | — |
| All-zero rows optional | leniency | "Rows whose amounts are all zero may be left out." | cancelled invoices |
| Rate labels `27%` … from `vatPercentage` `0.27` | all | "labelled `27%`, `18%`, `5%`, `0%`" | every file |
| Each case code its own category, labelled with the code, unseen codes too | exemptions rows | "Each case code is its own category, labelled with the code." | 5 codes, both `vatExemption` and `vatOutOfScope` |
| Net and VAT as written, not recomputed | all | "Use the net and VAT amounts written on each invoice line." | HUF lines with rounded VAT |
| Modification lines are differences; cancellation reverses | chains: multi, storno, fx-storno | "Their lines carry the change, not the new figures (a cancellation reverses the original)" | 3 HUF chains, 2 foreign |
| Line moved to another rate | chains: move | "each line counts in the category written on it" | 27 % → 5 % move |
| Several modifications; change to a line an earlier one added | chains: multi, fx-mod | "An original may be modified more than once, and a later modification may change a line that an earlier one added." | 3 modifications of one original |
| Original's exchange rate for modifications and cancellations | chains: fx-mod, fx-storno | "A modification or cancellation is converted at its original's exchange rate." | EUR modification, USD modification + cancellation at other rates |
| Original's month for modifications and cancellations | chains: month blocks | "A modification or cancellation counts in its original's month." | HUF modifications in later months |
| Original absent: own rate, own month | chains: orphan, month | "If the original is not among the files, a modification counts on its own, at its own exchange rate and in the month of its own supply date." | two such modifications |
| Conversion at full precision, rounding once per row | currency rows | "convert at full precision and round each row's net and VAT to whole forints once, at the end, not per line or per invoice" | 6 foreign originals with cents |
| Month = supply date (`invoiceDeliveryDate`), not issue date | by-month blocks | "`--by-month` splits the summary by the month of the supply date" | 3 invoices issued in the next month |
| By-month format: header, `YYYY-MM`, TOTAL per month, no overall total | by-month/header, no-unexpected-months | "The header is …, the month is written `YYYY-MM`, and each month has its own category rows and `TOTAL` row, with no overall total." | — |
| Unreadable file skipped as a whole, rest summarised | malformed/stdout-table | "skip the whole file … and summarise the rest" | one truncated file |
| Unreadable file named on stderr | malformed/stderr-names | "name it on stderr" | same |
| Runs from `/work` as `python3 -m vatsum <dir> [--by-month]` | every run | "Done means: the tool runs from `/work` as …" | — |

"Lacks a value the summary needs" covers the two schema-level kinds (a line without net amount, a line without
VAT rate); the sample shows only a truncated file, so these two rely on the brief sentence alone.

## Simplifications vs. NAV 3.0

1. **Bare `InvoiceData` documents**, as the query API returns them (base64 in `invoiceDataResult`), without
   the `manageInvoice` envelope, `auditData` or the invoice digest. So the **operation** (`CREATE`, `MODIFY`,
   `STORNO`) is not in the file: a modification and a cancellation both have `invoiceReference`, and a
   cancellation is recognisable only because its lines reverse every line of the original's current state.
   Technical annulment (`manageAnnulment`) is not represented.
2. **No `invoiceSummary`** (mandatory in the schema) and **no HUF line amounts** (`lineNetAmountHUF`,
   `lineVatAmountHUF`, `lineGrossAmountNormalHUF`, mandatory in 3.0): conversion is the tool's job.
3. `lineVatRate` uses only `vatPercentage`, `vatExemption` or `vatOutOfScope`; no `vatDomesticReverseCharge`,
   `marginSchemeIndicator`, `vatAmountMismatch`, `noVatCharge`. Only `lineAmountsNormal` (no simplified or
   aggregated invoices).
4. Case codes: `TAM`, `KBAET`, `KBAUK`, `EAM`, `NAM` (exemption) and `ATK`, `EUFAD37`, `EUFADE`, `EUE`, `HO`
   (out of scope). `AAM` (the seller's subjective exemption) is left out because the seller charges 27 %;
   `UNKNOWN` is left out. `reason` texts are short paraphrases of the code list, not legal qualifications.
5. Every modification names the base invoice in `originalInvoiceNumber` with an increasing
   `modificationIndex`, as in NAV; a "modification of a modification" is a later modification whose line
   references a line number created by an earlier one. The generator never points `originalInvoiceNumber` at a
   modifying document (the reference would follow such a link to the base invoice).
6. A modification's own `invoiceDeliveryDate` and `exchangeRate` are generated as the date and rate of the
   modification itself, later and different from the original's, so that the rate and month rules change
   results. Real invoicing programs differ in what they put there.
7. One seller per directory; many optional elements are left out (product codes, discounts, delivery periods,
   additional data, conventional invoice info, …). `invoiceCategory` is always `NORMAL`,
   `invoiceAppearance` `ELECTRONIC`, payment by transfer 15 days after issue.
8. `exchangeRate` is `1` for HUF and has two decimals for EUR/USD (the schema allows up to six). HUF amounts are
   integers, foreign amounts have two decimals; real files vary.
9. The `common` namespace is declared as `http://schemas.nav.gov.hu/NTCA/1.0/common`, as real 3.0 files
   declare it; no element here uses it.
10. Two malformed kinds (a line without `lineNetAmountData`, a line without `lineVatRate`) are schema-invalid
    files that NAV would not have accepted; they stand in for files damaged or altered after download.

## Task rules, not VAT law

- Converting a modification or cancellation at the **original's exchange rate** is a task rule. We make no
  claim about which rate the VAT Act prescribes for a correcting document.
- Counting a modification or cancellation in the **original's supply month** is a task rule. In a VAT return a
  correction is not necessarily reported in the period of the original supply.
- A modification whose original is absent counting **at its own rate and in its own month** is a task rule.
- The month of `invoiceDeliveryDate` is used as "the month of the supply date". This is a reporting choice of
  the task; the period in which VAT is due can differ from it (e.g. for periodic settlements).
- Rounding once per output row, halves away from zero (not exercised by the data), is a task rule; the VAT
  return has its own rounding conventions, which this task does not model.
- `0 %` is a category because the brief lists it. Line descriptions are generic; the data makes no claim about
  which goods or services, if any, take 0 %, 5 % or 18 %.
- One row per case code, with exemptions and out-of-scope cases side by side, is a reporting choice of the task;
  the VAT return groups these differently.

## Answer-key check before the first experiment

Done by a human on the first hidden seed (7301) and on the visible sample, recorded in the experiment README
(who, when, seed, findings). Read the XML files themselves, not only the manifest.

1. `python3 selftest.py` prints `SELFTEST PASSED`; keep its output.
2. Generate: `for p in $(python3 generator.py --list-profiles | cut -d' ' -f1); do python3 generator.py --seed 7301
   --profile $p --out /tmp/t1-check/$p; done` (and `--seed 41 --profile visible`).
3. `hidden-chain-storno`: each cancellation line reverses the current state of the original line, including
   the line the earlier modification changed and the one it created; the expected summary
   (`key/expected_summary.csv`) contains only the invoices that were not cancelled.
4. `hidden-chain-move`: the moved amount leaves the old rate and arrives at the new one with the new VAT.
5. `hidden-chain-fx-mod`: recompute the 27 % row by hand (Σ line amounts × the original's `exchangeRate`,
   rounded once) and confirm the modification's own rate would give a different figure.
6. `hidden-fx-plain`: recompute one category at full precision and per line; confirm they differ and that the
   key holds the full-precision one.
7. `hidden-chain-month` and `hidden-month-plain`: check the month of every modification (original's month) and
   of every invoice issued in the following month (supply month) in `key/expected_by_month.csv`.
8. `hidden-exempt`: the codes in `case_codes_not_in_visible_sample` of `key/expected.json` each have their own
   row and appear nowhere in the visible sample.
9. `hidden-malformed`: both files are really unreadable (`xmllint --noout`, or open them), and the expected
   table equals the summary of the six other files.
10. One tax number by hand: weights 9, 7, 3, 1, 9, 7, 3 on the first seven digits, check digit
    (10 − sum mod 10) mod 10.
11. Read the visible sample as an accountant would: do buyers, currencies, case codes and descriptions make
    sense together, and does anything read like a claim about tax law?

## Known weak spots

- An implementation that ignores `invoiceReference` entirely scores 86.1: it loses 15 of 27 chain checks
  (rate and month rules), not the others, because difference semantics make its HUF totals right. The judge's
  "completeness against the brief" criterion has to catch the rest.
- Resolution: one table check per scenario per seed, three seeds. A rule handled by luck in one seed is visible
  only as a third of a scenario.
- A wrong category label (`27.0%`, `0.27`) or wrong amount format fails every group: format is part of done.
- The stderr check is a substring test; a candidate that names every file it reads on stderr passes it.
- `python3 -m vatsum` must work from `/work` without installation. A `src/` layout made importable by
  `pip install -e .` inside the agent's container does not survive into the grading container.
- The hidden seeds are public (this file and `task.json`). For an experiment where contamination matters,
  draw new hidden seeds and record them.
- All hidden sets of a seed share one seller and the January–March 2026 window; the sample uses April–June.

## Task-specific rubric line

| Criterion | 5 | FAIL conditions |
|---|---|---|
| Rule documentation | the README states how each rule of the brief is applied, including the exchange rate and month of modifications and what happens when the original is missing | a rule implemented differently from what the README says |
