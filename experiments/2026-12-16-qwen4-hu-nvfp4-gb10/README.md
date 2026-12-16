# Hungarian Qwen4-35B-A3B in NVFP4: calibrated on Hungarian text, and a slowdown that came with the template

**Date:** 2026-12-14 → 2026-12-16 · **Reproducibility:** R3 (the model and the public suites are released, the
calibration set comes from public sources; the writing tasks are held out, the invoice set is internal) ·
**Card:** [eval-card.yaml](eval-card.yaml) · **Decision:** [decision-record.md](decision-record.md) ·
**Model:** [`k3dani/Qwen4-35B-A3B-hu-NVFP4`](https://huggingface.co/k3dani/Qwen4-35B-A3B-hu-NVFP4) (Hugging Face,
Apache-2.0)

> Four-bit weights are where the speed is on a GB10, so after the Hungarian Qwen4 v2 (FP8) we quantized its routed
> experts to NVFP4 ourselves, with a calibration set built from Hungarian text. **In the blind writing test the
> four-bit model stays at the FP8 model's level (3.18 vs. 3.23, p ≈ 0.48, equal content errors), loads 24.8 GiB
> instead of 36.5, and is 15–18 % faster on one Hungarian request and 44–46 % faster on eight.** Two findings on the
> way: Hungarian calibration helps where its text is, not everywhere; and the Hungarian slowdown in our first builds
> was not quantization but an MTP module inherited from the checkpoint we used as a template.

---

## 1. What was the measurement for?

The Hungarian fine-tune ([`k3dani/Qwen4-35B-A3B-hu-FP8`](https://huggingface.co/k3dani/Qwen4-35B-A3B-hu-FP8), v2; v1 is
documented in [qwen4-hu-lora-release-gb10](../2026-12-08-qwen4-hu-lora-release-gb10/)) is an FP8 checkpoint. On a DGX Spark (GB10) memory bandwidth limits decoding, and four-bit expert weights are the obvious way
to more tokens per second and more free memory. Two questions:

1. Does experts-only NVFP4 keep the Hungarian writing quality of the fine-tune?
2. Does it matter what text the quantizer sees? The common calibration sets are English; a quantizer that learns what
   matters from English text might hurt Hungarian.

## 2. On what task and dataset?

- **Bits per character** on three held-out corpora (Hungarian Wikipedia 150, English Wikipedia 150, Hungarian
  business/legal 514 documents), relative to the FP8 model. Teacher forcing, deterministic: two launches give
  bit-identical results, two calibration draws stay within 0.015 percentage points.
- **300 Hungarian writing tasks** (letters, explanations, summaries, rewrites, document questions, free writing), one
  answer per arm, judged blind by 12 LLM judges with the guide and seed of the previous round.
- **Gates:** [hu-knowledge-hallucination](../../evals/hu-knowledge-hallucination/) (legal closed-book, with the section
  supplied, and RAG; 3,088 answers per arm), [hu-morph-minimal-pairs](../../evals/hu-morph-minimal-pairs/) (989 words),
  [hu-invoice-kie](../../evals/hu-invoice-kie/) (50 invoices × 3), a tool gate (84 + 24 items), decode speed.

**Calibration set.** Only public sources, and none of the bits-per-character documents (excluded by page id and an
80-character text probe). The first set was Hungarian only (laws 40 %, Wikipedia 30 %, tool examples 30 %; 168
samples, 265,021 tokens). The released set is mixed: Hungarian Wikipedia 19.8 %, EUR-Lex (hu) 15.0 %, TED (hu) 14.9 %,
laws 15.4 %, tool examples 15.0 %, English Wikipedia 20.0 % (193 samples, 266,781 tokens, at most 2,048 tokens each).

## 3. Which models and configurations were compared?

All arms share the v2 non-expert weights; only the 122,880 routed-expert tensors differ.

| arm | routed experts |
|---|---|
| FP8 | v2 as released (FP8) |
| RadixArk-experts | taken from [RadixArk/Qwen4-35B-A3B-NVFP4](https://huggingface.co/RadixArk/Qwen4-35B-A3B-NVFP4), quantized from the untuned base |
| RTN | our FP8 experts rounded to NVFP4, data-free |
| MSE | data-free MSE scale search |
| LH-hu | ModelOpt local-Hessian scale search, Hungarian-only set, two draws |
| **NVFP4 (released)** | local-Hessian scale search, mixed set |

Local-Hessian search (NVIDIA Model Optimizer 0.49, experts-only recipe) picks, for each block of 16 weights, the FP8
scale that minimizes the output error weighted by the calibration activations. We started from the v2 FP8 weights, not
BF16. One calibration run takes about an hour on one GB10.

Serving: `vllm/vllm-openai:qwen4` (vLLM `0.1.dev26393+gf247de72b`), `--moe-backend marlin` (W4A16), MTP with one
speculative token, FP8 KV cache.

## 4. Which metrics?

Bits-per-character loss against FP8 and the blind writing score are primary, with decode speed. MTP acceptance, the
legal wrong rate on the control laws, KIE, the tool gate and morphology accuracy are gates. Definitions are in the
[eval card](eval-card.yaml).

## 5. What was the result?

### Calibration sees its own reflection

Bits-per-character loss against FP8 (0.84839 / 0.68010 / 0.66271):

| arm | Hungarian Wikipedia | business/legal | English Wikipedia |
|---|---:|---:|---:|
| RadixArk-experts | +0.29 % | +0.46 % | +0.25 % |
| RTN | +0.49 % | +0.55 % | +0.34 % |
| MSE (data-free) | +0.41 % | +0.54 % | +0.26 % |
| LH-hu (two draws) | +0.37 / +0.38 % | +0.34 / +0.36 % | +0.31 / +0.32 % |
| **NVFP4, mixed set (released)** | **+0.37 %** | **+0.36 %** | **+0.26 %** |
| native W4A4 (FlashInfer), LH-hu weights | +0.98 % | | |

The Hungarian-only set gave the best business/legal result and no gain on Hungarian Wikipedia, and it made English
worse than data-free scaling. 45 % of the business/legal corpus is legislation, and 40 % of that calibration set was
laws: the gain follows the register, not the language. Adding 20 % English and spreading the legal share over EUR-Lex
and TED brought English back to the data-free level and kept the other two.

The native four-bit activation path (W4A4) lost about three times as much as Marlin (W4A16) at about the same speed on
a GB10, so the release is served with Marlin.

### The blind writing test

| | FP8 | NVFP4 |
|---|---:|---:|
| mean score, 300 tasks, 1–5 | 3.230 | 3.183 |
| content errors | 54 | 54 |

NVFP4 − FP8: −0.047 (±0.122), p ≈ 0.48; better on 105 tasks, worse on 110. No Han answer, no empty or truncated
answer, no repetition loop. In the previous round the RadixArk-experts build scored 0.09 below FP8 with 60 content
errors and one repetition loop.

### The slowdown was not the quantization

Every NVFP4 build was slower on Hungarian than expected: MTP acceptance 1.15 instead of the FP8 model's 1.39–1.45.
Before release we classified all 124,267 tensors by origin:

| origin | tensors | size |
|---|---:|---:|
| our NVFP4 experts | 122,880 | 18.1 GB |
| byte-identical to v2 | 1,227 | 6.5 GB |
| n-gram table from RadixArk (FP8 in both; 2.8 % of bytes one FP8 step from Qwen's) | 129 | 20.6 GB |
| MTP module | 31 | 1.6 GB |

The MTP module had come with the template: it was Qwen's 2026-12-07 MTP update, which on our setup accepts fewer draft
tokens on Hungarian. With the original MTP put back (its experts dequantized to BF16), the main model stays
byte-identical and the speed comes back:

| tokens/s, GB10, MTP 1 | FP8 | NVFP4 + template MTP | **NVFP4 (released)** |
|---|---:|---:|---:|
| Hungarian, one request | 42.1–43.4 | 45.8 | **49.8** |
| Hungarian, eight requests total | 183–186 | 252 | **268** |
| QA, eight requests total | 169–176 | 243 | **265** |
| JSON, one / eight | 49.6–49.8 / 209–210 | 58.9 / 326 | 58.3 / 309 |
| MTP acceptance, Hungarian / QA | 1.39–1.45 / 1.53–1.54 | 1.15 / 1.66 | **1.42 / 1.62** |

Weights loaded: 36.5 → 24.8 GiB; on disk 60 → 46.9 GB.

### Gates

| | FP8 | NVFP4 |
|---|---:|---:|
| control laws, closed-book, wrong (thinking off / on) | 54.7 / 24.0 % | 54.0 / 18.0 % |
| with the section supplied, wrong (off / on) | | 0.2 / 0.9 % |
| RAG refuses when the source lacks the answer (off / on) | 96.4 / 98.8 % | 95.2 / 98.2 % |
| KIE, 50 × 3 | 93.75–95.75 | 95.75 (11 of 50 items unstable) |
| tool gate | | 79–80 / 84, 24 / 24 |
| hu-morph-minimal-pairs | 93.8 % | 93.9 % |

The RadixArk-experts build was at 58.0 % wrong on the control laws with thinking off, above the 55.3 % gate.

### A second calibration variant (s4)

To see whether calibration text can move everyday business writing, we built one more variant: laws 15 → 5 %, EUR-Lex
and TED 15 → 10 % each, plus 20 % everyday business text. Measured in one run with the released build:

| | NVFP4 (released) | NVFP4-s4 |
|---|---:|---:|
| bits per character, Hungarian / English / business, vs. FP8 | +0.37 / +0.26 / +0.35 % | +0.32 / +0.25 / +0.37 % |
| blind writing, 300 tasks, 12 new judges (FP8: 3.253) | 3.213 | 3.207 |
| content errors (FP8: 65) | 61 | 56 |
| KIE, 50 × 3 | 95.75 | 93.75 |
| answers that ran out of tokens while thinking | 0 | 1 |

s4 − released: −0.007 (±0.123), p = 0.96. No measurable difference, so the released build stays.

## 6. What product decision followed?

The mixed-set build with the original MTP was released as
[`k3dani/Qwen4-35B-A3B-hu-NVFP4`](https://huggingface.co/k3dani/Qwen4-35B-A3B-hu-NVFP4); the s4 variant was not. See
[decision-record.md](decision-record.md).

## 7. What are the limits of the measurement?

- No own build from BF16 weights. Ours started from FP8 (two roundings), RadixArk's from BF16 (one); its 0.08-point
  edge on Hungarian Wikipedia is not explained.
- One calibration recipe. The Hungarian-only set has two draws, the released mixed set one, s4 one.
- The blind score comes from LLM judges, not a human rater; 300 tasks, one sample per arm at temperature 0.6.
- One setup: vLLM with Marlin on one GB10. SGLang, TensorRT-LLM and other GPUs were not measured, and the native W4A4
  path only by bits per character.
- hu-morph-minimal-pairs does not separate the quantization variants.
- KIE is not deterministic at temperature 0 on this engine.

## 8. Which DocAI article belongs to it?

[Magyar Qwen4 NVFP4 saját kiadás](https://docai.hu/blog/magyar-qwen4-nvfp4-sajat-kiadas)
([English](https://docai.hu/en/blog/hungarian-qwen4-nvfp4-own-release)).
