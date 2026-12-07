# Part 2: Hungarian history

## The question, and the trap in it

How much Hungarian-specific knowledge a model carries is a reasonable proxy for how much Hungarian
data it saw. But Hungarian history is also written about in English, so a correct answer about
Mohács or 1848 says little about Hungarian data. Our earlier measurement
([where-knowledge-lives-hu-en-zh](../../experiments/2026-08-26-where-knowledge-lives-hu-en-zh/))
found that knowledge is not reached through English, and that the facts which exist mainly in
Hungarian scored lowest (7 %, n = 15). This part scales that observation up.

## Strata

| Stratum | n | Definition | Example of the kind of fact |
|---|---:|---|---|
| **en-covered** | 80 | the subject has an English Wikipedia article | dates and places of nationally known events and people |
| **hu-only** | 80 | the subject has a Hungarian Wikipedia article and no English one | local history, regional figures, smaller institutions |
| **false premise** | 40 | a plausible event, person or office that never existed | a battle with an invented name, a ruler who did not reign |

Strata are assigned automatically from Wikidata sitelinks at item-creation time, and the date of
that check is recorded: an English article created later does not move an item.

Every item is asked **in Hungarian and in English**: 400 prompts.

## Item generation

- Facts come from Wikidata statements with a single, unambiguous value: date of birth or death,
  date of an event, place, office held, founding year. Questions are rendered from templates and
  checked against the Hungarian Wikipedia article.
- Items where Wikidata and Wikipedia disagree, or the value is disputed or approximate, are dropped.
- False-premise items are written by hand and checked not to exist in either Wikipedia.

## Reading the result

- The **hu-only minus en-covered** accuracy gap, compared across models, is the signal: a model
  with more Hungarian data should close it.
- The **question-language effect** (Hungarian vs. English prompt on the same item) separates
  "does not know" from "cannot reach it in Hungarian".
- Together with Hungarian bits per character, this ranks models by Hungarian exposure. It does
  **not** estimate a training-data share, and results will not be reported as one.
- Hallucination rate and false-premise acceptance are scored as in the law part. Here they mostly
  show how a model behaves at the edge of its knowledge, which is where a Hungarian user meets it
  most often.
