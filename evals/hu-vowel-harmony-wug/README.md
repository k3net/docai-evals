# Eval suite: Hungarian vowel harmony on nonce words (wug test)

Does a model pick the suffix a Hungarian speaker would pick for a word it has never seen, and does
it vacillate where speakers vacillate? The suite replays two published human experiments on a model
and compares the two directly, item by item, against the human proportions.

**Version:** 0.1 (2026-12-09) · **Code:** [`tools/`](tools/) (numpy and scipy) · **Items:** [`items/`](items/)

---

## Why this is a useful probe

Hungarian suffixes come in back and front variants (*asztal-nak* 'table-DAT', *függöny-nek*
'curtain-DAT'). For most stems the choice is categorical. For stems ending in a back vowel followed
by one or more neutral vowels (*fotel* 'armchair' → *fotelnak* ~ *fotelnek*) native speakers
**vacillate**, and they do so in a lawful, gradient way. Hayes & Londe (2006) showed that speakers
extend these gradients to nonce words: the more neutral vowels and the lower the neutral vowel, the
more front suffixes they choose.

Biró & Füredi (2016) then showed that the gradient also moves with **non-phonological** context:
the same nonce word takes more back suffixes when it is introduced as an old Hungarian artefact or
natural object, and more front suffixes when it is introduced as a personal name in a modern
foreign setting.

A model that has memorised the rule "back vowel → back suffix" fails the gradient. A model that
has learned Hungarian from text alone may or may not show the semantic shift. Both are measurable
without a judge: the scoring is a comparison of two probabilities, or a string match.

## Sources

| Source | What it provides here |
|---|---|
| B. Hayes & Z. C. Londe (2006), *Stochastic phonological knowledge: the case of Hungarian vowel harmony.* Phonology 23: 59–104 | The 30 nonce stems (two questionnaire sets of 15), their vowel-pattern categories, the per-stem human counts (n ≈ 80 speakers per stem), Table III (wug test by category), Table I (lexicon by category), the height and count effects |
| [Hayes' questionnaire](https://brucehayes.org/HungarianVH/HungarianWugQuestionnaire.pdf) and [per-stem data file](https://brucehayes.org/HungarianVH/HayesLondeHungarianWugTestData.txt) | Stem spellings and the back/valid counts per stem |
| T. Biró & M. Füredi (2016), [*Non-phonological factors of phonological variation: a large scale wug-experiment for Hungarian vowel harmony.*](https://www.birot.hu/publications/2016-OCP-wug.pdf) OCP 13, Budapest, slides | The domain effect (old Hungarian vs. new foreign frame) by semantic category, the weather connotation effect, per-condition counts for *hádél*, Exp 1 / Exp 2 backness for the 7 target stems (N = 2,999 / 689) |
| [nyest.hu, 2015-08-26](https://www.nyest.hu/hirek/regi-magyar-legendak-szerint-a-kolen-a-balaton-melyen-elt-csak-a-pogany-ujev-ejjelen-volt-ebren-eg) | The recruiting note for the Biró & Füredi online experiment; it shows the style of the frames ("according to old Hungarian legends, the *kolén* lived at the bottom of Lake Balaton…") |

The idea of turning this into an LLM benchmark came from a Reddit comment (December 2026) that
pointed at the semantic effect and at real-word examples (*tejföl*, *lángos*, *farmer*). The
homonym block tests *farmer* 'jeans' vs. *farmer* 'farmer' without assuming a direction:
`expected_back` is left empty for both meanings.

Only the **published aggregate human numbers** are reused. The sentence frames are our own; the
original frames of the online experiment were not available to us.

## What is in the items

| File | Content |
|---|---|
| `stems-v0.1.jsonl` | 51 nonce stems: the 30 Hayes–Londe stems with human counts, *monil* from Biró–Füredi, and **20 fresh stems** made up for this suite (2 per category) |
| `frames-v0.1.jsonl` | 28 three-sentence frames: 7 semantic categories (human, animal, plant, artefact, natural object, weather, personal name) × 2 frames × 2 domains (**oldH**: old Hungarian setting, **newF**: modern foreign setting). The two variants of a pair share the structure, but the oldH variant is in the past tense and the newF variant in the present (see blind spot 10). Weather frame 1 is a harmful event, frame 2 a pleasant one |
| `human-reference-v0.1.json` | Table III, Table I, the expected effects with their sources |
| `real-v0.1.jsonl`, `real-frames-v0.1.json` | 41 real words in 2 frames: 10 back, 10 front, 13 antiharmonic (*híd* → *hídnak*), 8 vacillating loans with lexicon proportions where published |
| `homonym-v0.1.jsonl` | *farmer* in both meanings, dative and instrumental, plus *tejföl* and *lángos* as controls |

In total 1,520 contexts: 1,428 nonce-word contexts (51 stems × 28 frames), 82 real-word contexts
and 10 homonym contexts. Every nonce-word context is a three-sentence Hungarian text in which the
target word appears twice in the bare form and once with the suffix; the real-word and homonym
contexts are single sentences.

## How a unit is scored

Three arms, run from one command.

**`logprob` (main arm).** Each context is rendered twice, once with the back suffix and once with
the front one, and both texts are scored as plain text with `/v1/completions` and
`prompt_logprobs`. Starting from the first token where the two tokenisations differ,
log-probabilities are summed to the end of the text:

```
P(back) = sigmoid( logP(text_back) − logP(text_front) )
```

No sampling, no chat template, no parsing. This is the closest analogue of a speaker's
preference, and it needs only an OpenAI-compatible server that returns prompt log-probabilities
(vLLM does; `echo` with `logprobs` is the fallback).

The scorer also reports a **word-only** variant as a sensitivity check: the same sum, stopped at
the end of the suffixed target word, i.e. the choice given the left context only. It was added
after the first run, when one control item (*A tejfölt lángos___ eszem.*) came out wrong on the full
text although the suffix itself strongly preferred the correct *lángossal*: the unusual sentence
after the word tipped the balance. Half of the frames continue after the target word, so the two
variants are reported side by side; the full-text variant stays the main measure, as designed.

**`gen`.** The oldH nonce contexts, the real words and the homonyms are asked as a fill-in-the-blank
chat question, with thinking off and one sample per context (seed fixed per item). The case is
**not** named: like the human participants, the model has to infer it from the sentence. Answers
that contain neither the back nor the front form (a bare stem, another case, an altered stem) are
counted as `other` and reported as the valid rate.

**`genx`.** The same with the case named ("részes esetű alakja"), never the suffix itself. It
separates "does not know which case" from "knows the case, chooses the wrong vowel".

## What it reports

`tools/score_wug.py RUNDIR` writes `eredmeny.json` and a Hungarian `RIPORT.md`.

| Block | Metric | Human reference |
|---|---|---|
| **Comparison numbers** (head of the report, see below) | correctness (minimal-pair accuracy) and human-likeness (log-likelihood skill), each with a bootstrap CI | dictionary form; per-stem human counts |
| Hayes–Londe replication (30 stems, oldH frames) | Pearson / Spearman with bootstrap CI, MAE, bias, categorical accuracy (stems the humans treat as ≤ 0.1 or ≥ 0.9), MAE on vacillating stems; the same for `gen` / `genx` with their valid rate | per-stem human proportion |
| Category means | per category: HL stems vs. fresh stems vs. Table III | Table III |
| Effects | 4 height and 3 count comparisons: does the model order the categories as speakers do? | all 7 hold in the human wug data |
| Biró–Füredi domain effect | Δ = P(oldH) − P(newF) per semantic category, on the 7 target stems and on all 30 HL stems, bootstrap CI and sign check | personal name < 0, artefact > 0, natural object > 0, others n.s. |
| Connotation | Δ = P(harmful weather) − P(pleasant weather) | > 0 |
| *hádél* by condition | model vs. Exp 1 proportions | per-condition counts |
| Real words | accuracy per class and arm; antiharmonic errors listed | dictionary form |
| Vacillating loans and homonyms | P(back) per item; *farmer* by meaning and case | lexicon proportions where published |

`--osszevet OUT.md RUN1 RUN2 …` puts several runs side by side and adds the paired bootstrap of the two
comparison numbers for every pair of runs.

### The two comparison numbers

The report opens with two numbers meant for comparing models. Both come from the logprob arm.

**Correctness** is a minimal-pair accuracy: the share of pairs in which the form with a known answer gets the
higher probability. A known answer is the dictionary form of a real word (the back, front and antiharmonic
classes; the vacillating loans are left out) or, for a nonce stem, the side that at least 90% of the speakers
chose (22 of the 30 Hayes–Londe stems, oldH frames). A word scores the share of its own pairs, a class the mean
of its words, and the headline is the mean of the four class means, so the 308 easy nonce pairs cannot hide the
26 antiharmonic ones. 50% is chance.

**Human-likeness** is the log-likelihood skill of the human answers on the 30 Hayes–Londe stems:

```
skill = (LL_model − LL_lexicon) / (LL_human − LL_lexicon)        LL = Σ over stems of k·log p + (n − k)·log(1 − p)
```

where k of the n speakers chose the back suffix, and p is the model's mean P(back) on the oldH frames, the
lexicon proportion of the stem's category (Table I), or the human proportion itself. 0 means the model predicts
the speakers no better than a phonology-free lookup of the category, 1 means as well as the human proportions
themselves, and a negative value is worse than the lookup. Probabilities are clipped to [0.01, 0.99]; the report
also prints the skill at 0.005 and 0.02, and a Brier skill (1 − SSE_model / SSE_lexicon), which needs no clipping.

Both come with a bootstrap CI over words (stems), not over contexts: the frames of one word are not
independent. Treat two models as different only if the CI of the paired difference excludes 0. The paired
bootstrap covers the sampling of items, not the numerical noise of a run (blind spot 13): on 2026-12-09 it
separated the c 1 and the c 4 run of the same model. Compare c 1 runs only.

The two numbers measure different things and can rank two models in opposite order; they do on the 2026-12-09
reference runs (correctness 92.2% vs. 94.7%, human-likeness 0.39 vs. −0.07). With 55 words and 30 stems, v0.1
cannot separate two strong models: the correctness difference of those runs is 2.5 points with a CI of
[−0.6; 6.4]. A larger, generated real-word pair set is planned for that purpose.

## Running it

```bash
python3 tools/run_wug.py --url http://HOST:PORT/v1 --model NAME --profile qwen36-nothink \
    --out RUNDIR --c 4 [--modes logprob,gen,genx] [--stop-at HH:MM]
python3 tools/score_wug.py RUNDIR
```

Run the logprob arm with `--c 1` (see blind spot 13); the generation arms sample and may run at
higher concurrency. Runs are resumable. `meta.json` records the served model list, the profile and a fingerprint of
`items/` and the runner code (prompts included; the scorer and `profiles.json` left out: a stored run
can always be rescored, and each run stores its own profile definition); runs with different
fingerprints should not be compared. Cost: 3,040
prompt-scoring requests and 2 × 806 one-word generations. On one GB10 serving a 35B-A3B model at
concurrency 4, the logprob arm took 170 s and one generation arm 98 s.

Sampling profiles live in `tools/profiles.json`. Use the same profile for every model you compare.

## Known blind spots

1. **Contamination.** Hayes & Londe's stems, their categories and their proportions have been
   public since 2006, and the questionnaire is a PDF on the web. A model could reproduce the
   published numbers without any phonological knowledge. The 20 fresh stems are the control: if a
   model fits the HL stems much better than the fresh stems of the same category, read the HL
   correlation as memory, not competence. Two stems per category is a weak control: within one
   category the HL stems themselves can differ by more than 0.6 in the model's P(back), so only a
   gap that holds across most categories means anything.
2. **The fresh stems are not validated by speakers.** They were built to fit the categories, but no
   native-speaker survey has been run on them. Their only role is the contamination check above.
3. **The frames are ours.** The domain effect is reproduced in spirit, not with the original
   sentences, so a difference between model and humans may come from the frames.
4. **The human numbers come from volunteer samples** of the two studies, not from a representative
   sample of Hungarian speakers, and the two studies used different tasks and different frames.
5. **One suffix.** Nonce items use only the dative *-nak/-nek*. Speakers are known to vacillate
   differently across suffixes; the instrumental appears only in the homonym block.
6. **`logprob` is not a choice.** It compares two continuations of the whole text, including the
   sentence after the target word. A model can prefer one text for reasons that have nothing to do
   with harmony; the *lángos* control is a documented case. The word-only variant and the `gen`
   arms exist to check that the preference also shows up when the continuation is ignored and
   when the model has to produce the form.
7. **Tokenisation.** The divergence point is found per pair; when a tokenizer merges the stem and
   the suffix differently in the two variants, the comparison starts earlier. This is correct for
   the probability of the text, but it means the score is not a per-suffix probability.
8. **The generation arms also measure instruction following.** An answer that is not the
   requested form (another case, another word, a sentence) counts as `other`; on real words the
   accuracy is computed over all answers, so `other` lowers it. Read `gen`/`genx` accuracy together
   with the valid rate.
9. **Generation arms are single samples at temperature 0.7.** Per-stem `gen` proportions rest on 14
   samples; read them as a check on the direction, not as a precise estimate.
10. **The 30-stem correlation is not the gradient.** The human data are bimodal: B and Bi stems sit
    near 1, everything else near 0. A rule that knows no phonology ("B or Bi → 1, otherwise 0")
    reaches r = 0.935 and MAE 0.102 on the 30 stems, and the lexicon proportion of the stem's
    category (Table I) reaches r = 0.901. The scorer prints both baselines next to the model. The
    gradient lives in the 8 vacillating stems (0.1 < human < 0.9): read their r, ρ and MAE as the
    headline, and keep in mind that n = 8 makes that correlation itself wide.
11. **The frame pairs differ in more than the setting.** Every oldH frame is in the past tense and
    every newF frame in the present; several newF frames put a verb ending in *-nak/-nek* (*visznek,
    dobnak, örülnek*) right before the target, and *plant-1* has *betegeknek* in one variant and
    *turistáknak* in the other. A language model is sensitive to such literal priming. The domain
    Δ therefore mixes setting, tense and suffix priming.
12. **Two frame pairs per category is pseudo-replication.** The bootstrap CI of the domain Δ resamples
    the 30 stems, but the manipulated unit is the frame pair, of which there are 2 per category and 1
    for the connotation contrast. The per-pair Δ often disagree in sign. Read the CIs as "is the
    direction stable across stems for these frames", not as evidence about the effect in general.
13. **Numerical noise of the logprob arm.** The back and front texts share every token before the
    divergence point, so their log-probabilities there should be identical. With concurrent requests
    they are not: the kernels are not batch-invariant, and the same noise sits on the scored tail.
    Measured on 2026-12-09: Qwen3.6 FP8 at c 4, 43% of prefix positions differ, median net error on
    the prefix 0.12 nat, p90 1.1 nat; Qwen3.8-Flash-Next NVFP4 at c 3, 65% / 0.90 / 4.9 nat. At c 1
    most prefixes match bit for bit, but not all: the kernel configuration is chosen by the number of
    tokens in the step, so when the back and the front text fall on the two sides of a threshold
    (e.g. 63/64, 66/67, 70/71 tokens on vLLM 0.19 and on the flash build, GB10) the whole prefix differs.
    This part is deterministic: 69 of 1520 pairs for Qwen3.6 (median net 0.42 nat), 91 for the flash
    model (median 2.6 nat). Leaving those pairs out moves the headline numbers by less than 0.01 in r,
    but frame-level effects by up to 0.06 (connotation, plant), see blind spots 11–12. The scorer
    reports the noise floor of every run, including the number of pairs whose prefix differs at all;
    run the logprob arm with `--c 1` (it is cheap), and do not read single-context items (homonyms,
    *hádél* by condition) from a run where they differ. v0.2 pads both texts to the same length after
    the scored segment, which removes the remainder.
14. **Two antiharmonic real words coincide with verb forms.** *sírnak* 'they cry' and *nyílnak* 'they
    open' are frequent verb forms, which can inflate the antiharmonic accuracy on *sír* and *nyíl*.
15. **The *lángos* control sentence is unnatural.** *A tejfölt lángossal eszem* reads oddly, and the
    model's continuation after the correct form is what tipped the full-text score. The item will
    be replaced in v0.2.
16. **Five oldH frames let the bare stem be a correct `gen` answer.** In *artefact-1*, *animal-2*,
    *natural_object-1*, *plant-1* and *natural_object-2* the possessor may also be in the nominative
    (*a monyil különleges ereje volt*), so a bare-stem answer is grammatical but counts as `other`.
    Two further frames need *örül* + dative, which the models often miss. The `gen` valid rate is
    therefore partly a frame artefact; the `gen` correlation with the human proportions is stable
    across frame subsets (0.84–0.87 on the 2026-12-09 runs).

## Version history

- **0.1** (2026-12-09): first version. Qwen3.6-35B-A3B and Qwen3.8-Flash-Next runs on the same day.
  Same-day review added the phonology-free baselines, the vacillating-stem metrics and the noise
  floor to the scorer (items and prompts unchanged, fingerprint `4f38ce28029e9537`), and blind spots
  10–16. Planned for 0.2: harmony scoring of any harmonizing suffix in the generation arms, frames
  with a forced dative and matched tense, fresh stems screened against the lexicon, a replaced
  *lángos* control, per-context output for paired model-to-model comparison, back and front
  requests padded to equal length (blind spot 13). The same evening the logprob arms of both runs
  were repeated at c 1 (Qwen3.6 on a second, identically configured server); those are the
  reference logprob runs. Later that evening the scorer gained the two comparison numbers and the paired
  bootstrap (scorer only: items, prompts and fingerprint unchanged, stored runs rescored).

---

*Part of [DocAI Evals](../README.md) · [docai.hu](https://docai.hu)*
