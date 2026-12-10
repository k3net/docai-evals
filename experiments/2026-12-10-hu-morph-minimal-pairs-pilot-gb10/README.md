# Hungarian morphology minimal pairs: the pilot that fixed v1.0, on four 35B-class models

**Date:** 2026-12-10 · **Reproducibility:** R1 (items, code and every run record are published; rescoring reproduces
the numbers) · **Card:** [eval-card.yaml](eval-card.yaml) · **Suite:**
[hu-morph-minimal-pairs](../../evals/hu-morph-minimal-pairs/)

> We built a minimal-pair test of the Hungarian inflected forms that break the regular rule (*agyat*, not \*agyot),
> had a native speaker review it blind, and ran it on the four models we were weighing for Hungarian. All eight classes
> carry signal, the suite reproduces a Hungarian regression we had measured with writing tests and a human rater, and it
> does so with nothing but prompt log-probabilities: **Qwen4 base 90.6 %, its Hungarian LoRA 94.2 %, Qwen3.6 93.6 %,
> Flash-Next 91.7 %.** The errors are over-regularisation, almost always in the irregular direction.

---

## 1. What was the measurement for?

Two things. First, to fix the suite: the generator had produced nine candidate classes, and the rule for which of them
go into the headline was set before any model saw them (a class stays if at least one model scores below 97 % on it).
That needs a pilot on real models. Second, to see whether the suite separates models that we already knew to differ in
Hungarian: the release-day Qwen4 base model, our Hungarian LoRA of it
([qwen4-hu-lora-release-gb10](../2026-12-08-qwen4-hu-lora-release-gb10/)), the production model Qwen3.6, and
Qwen3.8-Flash-Next. A Hungarian test that ranks them arbitrarily would not be worth publishing.

## 2. On what task and dataset?

[hu-morph-minimal-pairs v1.0](../../evals/hu-morph-minimal-pairs/): 989 real Hungarian words in eight classes, two
carrier sentences each, 1 970 sentence pairs. Each pair differs in one inflected form: the correct one (from UniMorph,
filtered by hunspell, Wikipedia usage and, for the dative, web counts) and a rule-generated over-regularisation.

| Class | Words | Example (correct / wrong) |
|---|---:|---|
| B1 possessive *-a / -ja* | 180 | *acélja* / \*acéla |
| H1 antiharmonic stems | 85 | *bírunk* / \*bírünk |
| H2 mixed back + neutral stems | 45 | *bázisnak* / \*bázisnek |
| H3 rounding harmony *-hoz / -hez / -höz* | 193 | *ajánlattevőhöz* / \*ajánlattevőhez |
| T1 lowering stems, back | 195 | *agyat* / \*agyot |
| T2 lowering stems, front rounded | 75 | *alföldet* / \*alföldöt |
| T3 vowel-deleting stems | 85 | *barmot* / \*baromot |
| T4 shortening stems | 131 | *agarat* / \*agárat |

Every class is balanced between words whose irregular form is correct and words whose regular form is, so a model that
always regularises scores about 50 % per class.

Before the pilot, one native speaker reviewed all 1 271 distinct form pairs of the 1 036 candidate words blind (both
forms offered in random order, the generator's choice not shown). The reviewer agreed with the generator on 95.8 %; the
54 form pairs where they chose the other form or neither, and the three words flagged as vulgar, were removed, which
left 989 words.

## 3. Which models and configurations were compared?

| Label | Model | Weights | Engine | Role |
|---|---|---|---|---|
| Qwen4 base | `Qwen/Qwen4-35B-A3B-FP8` | FP8 | `vllm/vllm-openai:qwen4` (day-0 image) | baseline |
| Qwen4 + hu LoRA | [`k3dani/Qwen4-35B-A3B-hu-FP8`](https://huggingface.co/k3dani/Qwen4-35B-A3B-hu-FP8) | FP8 | same | candidate |
| Qwen3.6 | `Qwen/Qwen3.6-35B-A3B-FP8` | FP8 | vLLM 0.19.1rc1.dev328, production profile | reference |
| Flash-Next | `RadixArk/Qwen3.8-Flash-Next-NVFP4` | NVFP4 | vLLM 0.29.0 | reference |

Each model on its own NVIDIA GB10 (DGX Spark), scored through `/v1/completions` with `prompt_logprobs`, **one request
at a time** (vLLM's kernels are not batch-invariant, so parallel requests would put the two sentences of a pair in
different numerics). The pilot sent each sentence as a text prompt, without the equal-length padding the v1.0 runner
adds (§5.4). Qwen3.6 was run twice on the same server to measure the noise floor.

## 4. Which metrics?

- **Helyesség (minimal-pair accuracy):** a pair is won if the correct sentence's log-probability, summed from the first
  differing token to the end of the sentence, is higher. Word = share of its pairs won; class = mean of its words;
  headline = unweighted mean of the eight classes.
- **95 % CIs** from a bootstrap over word families within each class (4 000 resamples, seed 20261210), the same
  resample for every run, so model-to-model differences are paired.
- **By direction:** each class split into "irregular form correct" and "regular form correct".
- **Noise:** pairs whose shared prefix got different log-probabilities in the two requests (should be zero), and the
  repeat run's agreement.

## 5. What was the result?

### 5.1 Headline

| Model | Helyesség | 95 % CI |
|---|---:|---|
| Qwen4 + hu LoRA | **94.2 %** | [93.0; 95.3] |
| Qwen3.6 | **93.6 %** | [92.1; 95.0] |
| Flash-Next | **91.7 %** | [90.2; 93.0] |
| Qwen4 base | **90.6 %** | [89.0; 92.1] |

| A − B (percentage points) | Difference | 95 % CI | P(A > B) |
|---|---:|---|---:|
| Qwen4 + hu LoRA − Qwen4 base | **+3.6** | [+2.2; +5.1] | 1.00 |
| Qwen4 + hu LoRA − Qwen3.6 | +0.6 | [−0.9; +2.2] | 0.78 |
| Qwen4 + hu LoRA − Flash-Next | +2.5 | [+1.0; +4.1] | 1.00 |
| Qwen4 base − Qwen3.6 | **−3.0** | [−4.7; −1.2] | 0.00 |
| Qwen4 base − Flash-Next | −1.1 | [−3.0; +0.8] | 0.12 |
| Qwen3.6 − Flash-Next | +1.9 | [+0.1; +3.6] | 0.98 |

The base model's Hungarian regression and the LoRA's repair, which the release experiment measured with text prediction
and a blind human rater, show up here as clear paired differences. The LoRA reaches Qwen3.6 on this test (+0.6, interval
across zero), while it stayed well behind it in the blind writing test: knowing the forms is necessary for writing
Hungarian, not sufficient.

### 5.2 By class

| Class | Words | Qwen4 + hu LoRA | Qwen4 base | Qwen3.6 | Flash-Next |
|---|---:|---:|---:|---:|---:|
| B1 possessive | 180 | 92.5 | 88.9 | 93.1 | 90.3 |
| H1 antiharmonic | 85 | 97.6 | 93.5 | 93.5 | 92.4 |
| H2 mixed stems | 45 | 98.9 | 91.1 | 92.2 | 96.7 |
| H3 rounding harmony | 193 | 91.5 | 87.6 | 91.5 | **83.4** |
| T1 lowering, back | 195 | 94.9 | 93.1 | 95.1 | 96.4 |
| T2 lowering, front rounded | 75 | 95.3 | 93.3 | 96.7 | 94.7 |
| T3 vowel-deleting | 85 | 93.5 | 89.4 | 93.5 | 91.8 |
| T4 shortening | 131 | 89.3 | 87.8 | 93.1 | 87.8 |

**Class selection.** The lowest score per class runs from 83.4 % (H3) to 93.3 % (T2): every class has at least one
model below 97 %, so all eight stay in the headline and there is no control class. T1 is the closest to saturation (best
model 96.4 %); if a later model family passes 97 % everywhere on it, it becomes a control in the next version. A ninth
class, v-stems (*ló → lovat*), had been dropped before any run because hunspell accepts nearly all of its wrong forms.

### 5.3 By direction: over-regularisation

| Class · direction | Qwen4 + hu LoRA | Qwen4 base | Qwen3.6 | Flash-Next |
|---|---:|---:|---:|---:|
| B1 with *-j-* | 90.1 | 86.3 | 89.0 | 87.4 |
| B1 without *-j-* | 94.9 | 91.6 | 97.2 | 93.3 |
| H3 *-höz* (rounded) | 88.5 | 83.3 | 88.0 | **69.8** |
| H3 *-hez* (unrounded) | 94.3 | 91.8 | 94.8 | 96.9 |
| T3 irregular (vowel drops) | 90.5 | 84.5 | 86.9 | 86.9 |
| T3 regular | 96.5 | 94.2 | 100.0 | 96.5 |
| T4 irregular (vowel shortens) | 83.8 | 84.6 | 90.8 | 86.2 |
| T4 regular | 94.7 | 90.9 | 95.5 | 89.4 |

In almost every class the direction where the rule must *not* be applied is the weaker one, for every model. The
sharpest case is Flash-Next on rounding harmony: it prefers *-hez* after front rounded vowels so strongly that it gets
under 70 % of the *-höz* words right while getting 96.9 % of the *-hez* words. The full direction and frequency-band
tables are in the scorer's report.

Frequency matters less than expected: the rare band (below 1 per million Wikipedia tokens) is 1–2 points below the
frequent band for every model, and the middle band is the lowest for three of the four.

### 5.4 Noise

- **Repeat run.** Qwen3.6, same server, twice: 93.6 % both times, no pair changed its decision, 3 912 of 3 940 sentence
  scores bit-identical (the other 28 differ by at most 3.4 nat).
- **Prefix noise.** In 57–63 of 1 970 pairs per model the two sentences got different log-probabilities on their shared
  prefix (at most 2.1 nat). vLLM picks kernels by sequence length, so prompts of different length can be computed
  differently from the first token. Against a median pair margin of 5–7 nat it changes little: only 11–21 pairs per run
  are within 0.1 nat.

- **Padding removes it.** The v1.0 runner pads both sentences of a pair to the same token length. Qwen3.6 rerun that
  way on the same server: prefix noise in **0** pairs (from 58), headline 93.6 % again, identical pair margins for
  1 899 of 1 970 pairs, one decision flipped (*kengyel* 'stirrup', +0.23 → −1.55 nat). The pilot numbers stand; new
  runs should use the padded runner.

## 6. What product decision followed?

The suite is fixed as v1.0, all eight classes in the headline, and published with its items. It joins
[hu-vowel-harmony-wug](../../evals/hu-vowel-harmony-wug/) as a Hungarian-competence check: the wug test rewards a model
for generalising the harmony rule, this one for knowing where it stops. No serving decision was taken on this result
alone; production stays on Qwen3.6 for the reasons in the release experiment.

## 7. What are the limits of the measurement?

- One run per model (Qwen3.6 twice), one engine build and one GB10 per model; the pilot used text prompts without
  padding.
- Recognition, not production: a won pair means the model prefers the correct sentence, not that it writes the form
  when generating.
- Ground truth is the agreement of UniMorph, hunspell, Wikipedia usage and one native-speaker reviewer in one session,
  not a grammar.
- H2 has 45 words; its CIs are up to ±7 points, and it carries an eighth of the headline.
- The bootstrap covers item sampling, not numerical noise; the noise floor was measured on one model.
- The four models reported here are the ones the class-selection rule was applied to. The rule was fixed before the
  runs and kept every class, so the headline is not tuned to them, but a fifth model is the first out-of-sample one.

## 8. Which DocAI article belongs to it?

None yet.

## Files

- [`eval-card.yaml`](eval-card.yaml) — the machine-readable summary.
- [`runs/`](runs/) — one directory per run: `logprob.jsonl.gz` (one line per sentence, decoded tokens and their
  log-probabilities, pair indices remapped from the candidate file to v1.0) and `meta.json` (served model, run times,
  hashes of the candidate file and the pilot runner; the server address removed).

Rescore:

```bash
cd experiments/2026-12-10-hu-morph-minimal-pairs-pilot-gb10/runs
python3 ../../../evals/hu-morph-minimal-pairs/tools/score_pairs.py --out report.md \
    2026-12-10-qwen4-L1LPF-dev 2026-12-10-qwen4-alap-dev 2026-12-10-qwen36-alpha 2026-12-10-flash-next-beta \
    2026-12-10-qwen36-alpha-ismetles 2026-12-10-qwen36-alpha-pad
```

The scorer writes its report in Hungarian, and an `eredmeny.json` into each run directory. Run directory names are the
internal ones: `qwen4-L1LPF` is the Hungarian LoRA, `qwen4-alap` the base, `ismetles` the repeat, `pad` the padded validation run (suite record layout: one line per pair, token ids).

---

*Part of [DocAI Evals](../../README.md) · [docai.hu](https://docai.hu)*
