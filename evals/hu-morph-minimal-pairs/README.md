# Eval suite: Hungarian morphology on real words (minimal pairs)

Does a model know the inflected forms of real Hungarian words where the regular rule gives the wrong
answer? Each item is a pair of sentences that differ in one inflected word: *Sokáig keresték az
**agyat**, de hiába* against *… az **agyot** …*. The model is never asked anything; we compare the
probability it gives to the two sentences.

**Version:** 1.0 (2026-12-10) · **Code:** [`tools/`](tools/) (runner: standard library; scorer:
numpy) · **Items:** [`items/`](items/) — **CC BY-SA 4.0**, not CC BY like the rest of the
repository, see [Licence](#licence) · **Item fingerprint:** `269b8d22415b6623`

---

## Why this is a useful probe

Most Hungarian inflection is regular and harmonic: a back-vowel stem takes the back suffix, a front
stem the front one, a linking vowel goes in where the rule says. A model that has learned the rule
writes fluent Hungarian, and still fails on the words that break it. There are a few thousand such
words, and they are ordinary ones: *agy* 'brain' takes *agyat* (not *agyot*), *bír* 'can bear' takes
*bírunk* (not *bírünk*), *barom* 'cattle' drops a vowel (*barmot*), *agár* 'greyhound' shortens one
(*agarat*). A native speaker never gets them wrong; a writer who over-applies the rule does, and the
mistake is exactly the kind no spell-check filter downstream of the model catches reliably in
running text.

The companion suite [hu-vowel-harmony-wug](../hu-vowel-harmony-wug/) asks whether a model generalises
the harmony rule to words it has never seen. This suite asks the opposite question: whether it knows
where the rule stops applying. The two are complementary: an over-regulariser scores well on the
wug test and badly here.

The minimal-pair design follows BLiMP (Warstadt et al. 2020) and its descendants: a forced choice
between two sentences, scored by the model's own log-probabilities. No judge, no prompt format, no
sampling: the same item gives the same answer on the same numerics, and a base model can be scored as
well as an instruction-tuned one.

## What is in the items

`items/pairs-v1.0.jsonl` holds **989 words in 8 classes, 1 970 sentence pairs** (two carrier sentences
per word; eight words kept only one after review). Every class has two **directions** in roughly equal
numbers: words where the irregular form is correct and words where the regular one is. A model that
always picks the regular form therefore scores about 50 % in a class, not 100 %; the per-direction
table in the report shows which way a model errs.

| Class | What it tests | Words | Example (correct / wrong) |
|---|---|---:|---|
| **B1** possessive | 3rd-person possessive with or without *-j-* | 180 | *acélja* / \*acéla · *adminisztrátora* / \*adminisztrátorja |
| **H1** antiharmonic stems | front-vowel (*i, í, é*) stems that take back suffixes | 85 | *bírunk* / \*bírünk · *csínynek* / \*csínynak |
| **H2** mixed stems | back + neutral vowel stems with a settled (non-vacillating) suffix | 45 | *bázisnak* / \*bázisnek · *analízisnek* / \*analízisnak |
| **H3** rounding harmony | *-hoz / -hez / -höz* after front rounded and unrounded stems | 193 | *ajánlattevőhöz* / \*ajánlattevőhez · *becshez* / \*becshöz |
| **T1** lowering stems, back | linking vowel *a* instead of *o* | 195 | *agyat* / \*agyot · *akaratot* / \*akaratat |
| **T2** lowering stems, front rounded | linking vowel *e* instead of *ö* | 75 | *alföldet* / \*alföldöt · *blöfföt* / \*blöffet |
| **T3** vowel-deleting stems | the last stem vowel drops before a suffix | 85 | *barmot* / \*baromot · *akkumulátort* / \*akkumulátrot |
| **T4** shortening stems | a long stem vowel shortens before a suffix | 131 | *agarat* / \*agárat · *ankétot* / \*anketat |

The tested forms are the accusative, nominative plural, dative, allative, 3rd-person possessive and
(for H1) the 1st-person plural present of verbs. Each word gets two of six carrier sentences per
form type, one with the target in the middle of the sentence and one with it at the end.

Every item records its frequency band (`gyakori` ≥ 10 per million Wikipedia tokens, `kozepes` ≥ 1,
`ritka` below), its word family (compounds go with their head word, at most two words per family) and
its ending (at most four words per three-letter ending), so the set cannot be dominated by one
productive compound head.

### How the pairs were built

[`tools/gen_pairs.py`](tools/gen_pairs.py) builds candidates from UniMorph `hun` and keeps a pair only
if all of these hold:

1. UniMorph lists **one** form for the feature (two forms mean the word vacillates — *fotelnak* ~
   *fotelnek* — and there is no wrong answer to test);
2. hunspell `hu_HU` accepts the correct form **and rejects** the wrong one;
3. the wrong form is not a form of any other UniMorph lemma (no accidental homographs);
4. in Hungarian Wikipedia (2023-11-01 dump) the correct form occurs at least **50 times** as often as
   the wrong one, and the citation form at least 5 times;
5. for the dative classes, the Hayes & Londe (2006) web counts agree with UniMorph (for H2 they set
   the direction).

The candidates were then sampled per class, direction and frequency band with a fixed seed. The
generator needs the three source files (see [Sources](#sources)) and `enchant-2` with the `hu_HU`
dictionary; [`tools/count_forms.py`](tools/count_forms.py) builds the Wikipedia form counts.

### Blind native-speaker review

The 1 036 generated words (2 072 pairs) went through a blind review by one native speaker before
release. The reviewer saw one sentence for each of the 1 271 distinct form pairs, with the target
slot open and two buttons, the two forms in random order, without knowing which one the generator
held to be correct, and could also answer "both are fine", "neither", or flag the word as one to
avoid.

- The reviewer chose the generator's form in **95.8 %** of the answered rows (by class: B1 90.5,
  H1 94.6, H2 95.8, H3 96.5, T1 96.2, T2 97.9, T3 96.6, T4 99.2).
- A form pair was kept only if the reviewer chose the generator's form; an excluded form pair takes
  all its carrier sentences with it. The reviewer picked the other form in 9 rows and "neither" in
  45; three words (four items) were flagged as vulgar. Together this removed 47 words entirely and
  one of two pairs from eight more: 1 036 → 989 words, 2 072 → 1 970 pairs.
- "Both are fine" was never chosen: where UniMorph lists one form, the speaker agreed there is one
  form.

Every reviewed form pair, with the answer (`correct`, `wrong`, `neither`), the avoid flag and whether
it was kept, is in [`items/review-v1.0.tsv`](items/review-v1.0.tsv) (no comments, no reviewer
identity). [`tools/apply_review.py`](tools/apply_review.py) applies it to the generator's candidate
file and reproduces `pairs-v1.0.jsonl` byte for byte.

The disagreements cluster where one would expect: rare possessives of words that are hardly ever
possessed (*vákuumja*, *ötödikje*), and loanwords at the edge of the lowering class. The review is a
filter, not a second ground truth: one reviewer, one session. An item that survived it is one that
UniMorph, hunspell, Wikipedia usage and a native speaker all agree on.

### Class selection

All eight classes are in the headline. The rule fixed before the first run: a class stays in the
headline if at least one of the pilot models scores below 97 % on it (no class is kept or dropped
because of which model it favours, and no item is dropped because a model got it wrong). The lowest
pilot score per class was between 83.4 % (H3) and 93.3 % (T2), so none is saturated. A ninth class,
**T5 v-stems** (*ló → lovat*), was planned and dropped before any model run: hunspell accepts nearly
every wrong form, so filter 2 cannot be applied.

## How a unit is scored

For a pair, both sentences are scored with `prompt_logprobs`. The scorer finds the first token where
the two token sequences differ and sums the log-probabilities **from that token to the end of each
sentence** (the shared prefix cancels; the continuation after the target counts, because *az agyat*
and *az agyot* constrain what follows differently). The pair is won if the correct sentence scores
higher; a tie counts as half.

- **Word score:** the share of its pairs won (normally out of two).
- **Class score:** the mean of its word scores.
- **Headline (*helyesség*, minimal-pair accuracy):** the **unweighted mean of the eight class
  scores**, so the large classes do not drown the small ones.

Confidence intervals come from a bootstrap (4 000 resamples, seed 20261210) over **word families
within each class**; the same resample is applied to every run in one report, so differences between
runs are paired and their intervals are much narrower than the runs' own intervals. The bootstrap
covers item sampling, not numerical noise (see [Noise floor](#noise-floor-and-padding)).

The report (Hungarian, markdown) gives the headline per run, the class table, the per-direction
table, the frequency-band table, the paired differences with P(A > B), and a prefix-noise column
(below).

## Reference results

Pilot on 2026-12-10, before the class selection (the selection rule is the one above; items, scoring
and exclusions are those of v1.0, so the numbers are v1.0 numbers). All four are 35B-class MoE
models served by vLLM on one NVIDIA GB10 (DGX Spark) each, one request at a time. These runs used
text prompts without padding; the noise this leaves is below.

| Model | Helyesség | 95 % CI |
|---|---:|---|
| Qwen4-35B-A3B FP8 + Hungarian LoRA ([`k3dani/Qwen4-35B-A3B-hu-FP8`](https://huggingface.co/k3dani/Qwen4-35B-A3B-hu-FP8)) | **94.2 %** | [93.0; 95.3] |
| Qwen3.6-35B-A3B FP8 | **93.6 %** | [92.1; 95.0] |
| Qwen3.8-Flash-Next NVFP4 | **91.7 %** | [90.2; 93.0] |
| Qwen4-35B-A3B FP8 (base) | **90.6 %** | [89.0; 92.1] |

Paired differences (percentage points, 95 % CI): Hungarian LoRA − Qwen4 base **+3.6** [+2.2; +5.1];
Hungarian LoRA − Qwen3.6 +0.6 [−0.9; +2.2]; Qwen3.6 − Flash-Next +1.9 [+0.1; +3.6]; Qwen4 base −
Qwen3.6 −3.0 [−4.7; −1.2]. The details, with the class and direction tables, are in the
[pilot experiment](../../experiments/2026-12-10-hu-morph-minimal-pairs-pilot-gb10/).

What the pilot shows about the instrument:

- **It picks up a known Hungarian regression without generation or a judge.** The Qwen4 base
  model's weaker Hungarian (see
  [qwen4-hu-lora-release-gb10](../../experiments/2026-12-08-qwen4-hu-lora-release-gb10/)) shows as
  −3.0 points against Qwen3.6, and the Hungarian LoRA's repair as +3.6 against the base.
- **The errors are over-regularisation.** In almost every class the irregular direction is the weaker
  one (T4 irregular 84–91 % for all four models, T3 irregular 85–91 %). The clearest single result:
  Flash-Next chooses *-hez* for front rounded stems so often that it gets only 69.8 % of the *-höz*
  direction of H3, against 96.9 % of the *-hez* direction.
- **Frequency matters less than expected.** The rare band is 1–2 points below the frequent band
  for every model, and the middle band is the lowest for three of the four. The filters (one listed
  form, a 50:1 usage ratio) probably keep only words whose forms are settled even when the word is
  rare, so the set does not test the long tail of words a model has barely seen.

## Running it

```bash
python3 tools/run_pairs.py --url http://HOST:PORT/v1 --model NAME --out RUNDIR --c 1
python3 tools/score_pairs.py --out REPORT.md RUNDIR [RUNDIR ...]
```

The runner needs an OpenAI-compatible server that returns `prompt_logprobs` on `/v1/completions`
(vLLM does) and, for padding, vLLM's `/tokenize`. It writes one line per pair to
`RUNDIR/logprob.jsonl` and is resumable. `meta.json` records the served model list (`/v1/models`), the
padding token (or none) and a fingerprint of the item file and the runner; runs with different
fingerprints should not be compared. The scorer leaves the fingerprint alone, so a stored run can
always be rescored. Cost: 3 940 prompt-scoring requests of 6–22 tokens (13 on average for the
Qwen tokenizer), plus as many `/tokenize` calls.

**Always run with `--c 1`.** vLLM's kernels are not batch-invariant: with parallel requests the two
sentences of a pair land in different batches and get different numerics, which shows up as noise on
the shared prefix and, for close pairs, as a flipped decision.

### Noise floor and padding

Two sentences that share a prefix should get bit-identical log-probabilities on it. In the pilot they
did not for about 3 % of pairs (57–63 of 1 970 differed by more than 0.01 nat, at most 2.1 nat): vLLM
chooses kernels by sequence length, so a 14-token and a 15-token prompt can be computed differently
from their first token on. The scorer reports this per run as the **prefix-noise** column. It is
small against the effect being measured (the median |Δ| between the two sentences of a pair is 5–7
nat, and only 11–21 pairs per run fall within 0.1 nat), and the same model on a second, identically
configured server gave the same headline to the decimal (93.6 % twice, no pair changed sign,
3 912 of 3 940 sentence scores bit-identical).

From v1.0 the runner removes the source of it: both sentences of a pair are tokenized first, the
shorter one is padded with newline tokens to the longer one's length, and both are sent as token-id
prompts. The padding is never scored (the score stops at the sentence's own last token). `--no-pad`
restores the pilot's text-prompt mode. The scorer reads both layouts.

Checked on release day: Qwen3.6 rerun with padding on the same server gave **0 pairs** with prefix
noise (from 58), the same headline (93.6 %), identical pair margins for 1 899 of 1 970 pairs and one
decision flipped (*kengyelhez*, a margin of +0.23 nat became −1.55). Padding costs nothing in score
and removes the noise source; the published pilot numbers stand.

## Known blind spots

1. **Recognition, not production.** A model that ranks *agyat* above *agyot* may still write *agyot*
   when it generates freely, for example after a long context or at high temperature. The suite
   measures what the model's distribution prefers in a neutral sentence, which is necessary but not
   sufficient for writing the form.
2. **It needs log-probabilities.** Closed API models that do not return prompt log-probabilities
   cannot be scored. A forced-choice prompt ("which is correct?") measures something else (the
   model's metalinguistic judgement) and is not a substitute.
3. **The wrong form is one rule-generated error.** Each pair tests one specific over-regularisation.
   Other misspellings of the same word, or errors in other parts of the sentence, are outside the
   instrument.
4. **Sentence-level probability includes the continuation.** The score sums from the target to the
   end of the sentence, so a model can win a pair through the words after the target rather than the
   form itself. With carrier sentences that are neutral after the target this is rare; it is the
   price of not choosing a tokenisation-dependent cut-off.
5. **Tokenisation differs between models.** The same pair may differ in one token for one tokenizer
   and in three for another. The headline compares the decision, not the log-probability margin;
   margins should not be compared across tokenizers.
6. **Ground truth is a consensus of four sources, not a grammar.** UniMorph (from Wiktionary),
   hunspell, Wikipedia usage and one native speaker. Where all four agree on a form that a
   prescriptive grammar would call non-standard (or the reverse), the item follows usage. One
   reviewer cannot rule out idiolectal choices; the agreement rate (95.8 %) and the dropped rows are
   published so that a user can judge.
7. **Contamination.** The words, their forms and the Wikipedia sentences they come from are all in
   any web-scale pretraining corpus; that is the point (the suite asks whether the model learned
   them). The carrier sentences are new. Training on this item file would make the suite worthless
   for that model; the wrong forms are labelled, so it is easy to exclude.
8. **H2 is small** (45 words) and its confidence intervals are wide (up to ±7 points). It is in the
   headline with equal weight, so one class with a wide interval carries an eighth of the score.
9. **Numerical noise is not in the CI.** The bootstrap covers item sampling only. The noise floor
   measured on one model (above) is well below the CI width, but it was measured on one model and one
   engine version.
10. **Not a fluency score.** The suite says nothing about syntax, word order, register or factual
    content. A model can score 95 % here and write stilted Hungarian.

## Sources

- **UniMorph** `hun` (Kirov et al. 2018; Batsuren et al. 2022), <https://github.com/unimorph/hun>,
  derived from English Wiktionary; CC BY-SA 3.0. The lemmas and correct forms come from here.
- **Hungarian Wikipedia**, dump of 2023-11-01: form counts only (no text is redistributed).
- **Hayes & Londe (2006)**, web counts of *-nak / -nek* for Hungarian stems: used as a filter and to
  set the H2 direction; the counts themselves are not in the item file.
- **hunspell** `hu_HU` dictionary (via `enchant-2`): filter only.

## Licence

The item file, the review table and the manifest (`items/`) are licensed under **CC BY-SA 4.0**, as an adaptation of
UniMorph `hun` (CC BY-SA 3.0, which permits adaptations under later versions of the licence). This is
an exception to the CC BY 4.0 licence of the repository's other non-code content — see
[`items/LICENSE.md`](items/LICENSE.md) and [LICENSE-DATA.md](../../LICENSE-DATA.md). The code in
`tools/` is MIT like the rest of the repository's code.

## References

- Batsuren, K. et al. (2022). UniMorph 4.0: Universal Morphology. *LREC 2022*.
- Hayes, B. & Londe, Z. C. (2006). Stochastic phonological knowledge: the case of Hungarian vowel
  harmony. *Phonology* 23(1), 59–104.
- Kirov, C. et al. (2018). UniMorph 2.0: Universal Morphology. *LREC 2018*.
- Warstadt, A. et al. (2020). BLiMP: The Benchmark of Linguistic Minimal Pairs for English. *TACL* 8,
  377–392.

## Version history

- **1.0** (2026-12-10): first release. Generated 2026-12-09/10 (candidate set: 1 036 words, 2 072
  pairs), blind native-speaker review the same day, four-model pilot, class selection (all eight
  classes kept, T5 dropped before any run), item file fixed (fingerprint `269b8d22415b6623`). The
  runner gained equal-length padding on release day, validated the same evening on Qwen3.6
  (prefix noise 58 → 0 pairs, headline unchanged); the pilot numbers above were scored from unpadded
  runs.

---

*Part of [DocAI Evals](../README.md) · [docai.hu](https://docai.hu)*
