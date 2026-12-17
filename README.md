# DocAI Evals

**Reproducible evaluations for Hungarian document AI:** extraction quality, business-critical
error gates, model comparisons and DGX Spark (GB10) inference performance.

This repository is the *evidence layer* behind the engineering write-ups published on
**[docai.hu/blog](https://docai.hu/blog)**. The blog tells the story; this repository holds the
method, the configuration, the raw numbers and — deliberately — the negative results.

> DocAI is a Hungarian document-processing and document-AI platform: OCR → classification →
> key information extraction (KIE) → business validation → chat over your own documents.
> Product site: **[docai.hu](https://docai.hu)**

---

## Why this repository exists

Most published LLM benchmarks measure English, generic tasks, on data centre GPUs. We run a
production system that does something narrower and harder to fake:

- **Hungarian business documents** — invoices, payroll records, contracts, bank statements;
- **strict JSON key information extraction**, where a single wrong tax number is a real
  accounting error, not a lost benchmark point;
- **on a single 128 GB DGX Spark (GB10, `sm_121a`)**, not on an H100/B200 fleet.

Every conclusion we publish has to survive that setting. Several of the results here are
*negative* — a quantisation format we did not adopt, a vendor-recommended kernel backend that
turned out to be 3× slower on our hardware, a bigger model that lost to a smaller one on the task
that mattered. Those are the most useful ones.

One experiment deliberately steps outside business documents:
[lora-vs-reranker-hu-verse](experiments/2026-08-14-lora-vs-reranker-hu-verse/) measures fine-tuning
against a training-free baseline on Hungarian public-domain poetry. The question — does a LoRA earn
its cost, or would a deterministic scorer do the same job — is one we face on production text we
cannot publish. Public-domain verse lets us answer it at **R1**: fully reproducible, exact numbers,
nothing withheld.

## What is here — and what is not

| Published | Not published |
|---|---|
| Evaluation methodology and scoring code | Real customer documents |
| Run configurations, launch flags, engine versions | Any personal or company-confidential data |
| Synthetic sample documents and ground truth | Internal APIs, infrastructure, production secrets |
| Aggregated results, plots, negative findings | Undocumented or non-comparable numbers |
| The product decision each measurement produced | The DocAI application source code |

The full rule set is in **[docs/data-policy.md](docs/data-policy.md)**.

## Repository layout

```text
docai-evals/
├── docs/           # methodology, reproducibility levels, hardware, data policy, glossary
├── evals/          # task definitions: what we measure and how it is scored
├── performance/    # inference benchmark definitions (workloads, metrics)
├── experiments/    # one directory per measurement: README + eval-card + decision record
├── results/        # aggregated, cross-experiment result tables
├── schemas/        # JSON Schemas for eval cards, ground truth, chat scenarios
└── scripts/        # scoring, normalisation and significance-testing tools
```

## Experiments

| Experiment | Question | Outcome | Repro |
|---|---|---|---|
| [moe-kernel-tuning-gb10](experiments/2026-04-14-moe-kernel-tuning-gb10/) | Does an autotuned MoE kernel help real serving? | No — and a routine engine update turned out to be a 5 % regression | R2 |
| [qwen36-mtp-ab-gb10](experiments/2026-04-18-qwen36-mtp-ab-gb10/) | Is speculative decoding worth enabling in production? | Yes — and it helps most where theory says it should help least | R2 |
| [gemma4-vs-qwen36-json-kie](experiments/2026-04-30-gemma4-vs-qwen36-json-kie/) | Can an alternative open model replace the KIE model on Hungarian invoices? | No — line-item extraction collapses while header fields stay plausible | R3 |
| [qwen35-122b-nvfp4-bringup-gb10](experiments/2026-05-22-qwen35-122b-nvfp4-bringup-gb10/) | What does it cost to serve a 122B MoE on one 128 GB machine? | It fits, and speculative decoding is what makes it viable | R3 |
| [35b-vs-122b-business-tasks](experiments/2026-05-22-35b-vs-122b-business-tasks/) | When is a four-times-larger model actually worth it? | Not for extraction — it is worse. Yes for multi-step analysis: 5× fewer tool calls | R3 |
| [qwen36-fp8-vllm-flag-sweep](experiments/2026-07-01-qwen36-fp8-vllm-flag-sweep/) | Do vendor "agent-ready" recipe flags help an FP8 MoE on GB10? | No — every flag is neutral or negative on our load | R3 |
| [qwen36-fp8-vs-nvfp4-quality](experiments/2026-07-16-qwen36-fp8-vs-nvfp4-quality/) | Does 4-bit NVFP4 keep extraction quality? | Field extraction survives; multi-entity reasoning does not | R2 |
| [invoice-counterparty-role](experiments/2026-07-16-invoice-counterparty-role/) | Who is the counterparty — us or them? | The business-critical gate: NVFP4 roughly doubles the error rate | R2 |
| [moe-backend-selection-gb10](experiments/2026-07-23-moe-backend-selection-gb10/) | Which vLLM MoE kernel backend wins on GB10? | Marlin, by up to 3.3× — against the model publisher's own recommendation | R3 |
| [mtp-speculative-decoding-gb10](experiments/2026-07-23-mtp-speculative-decoding-gb10/) | Is multi-token prediction worth it on GB10? | Yes, on every configuration measured — and more so at 4-bit | R3 |
| [vllm-prod-config-tuning-gb10](experiments/2026-08-04-vllm-prod-config-tuning-gb10/) | Which serving flags actually matter in production? | Two of six proposed measurements were worth running; async scheduling stays off | R3 |
| [lora-vs-reranker-hu-verse](experiments/2026-08-14-lora-vs-reranker-hu-verse/) | Does fine-tuning beat a deterministic best-of-8 selector? | On form, no — the untrained selector wins every metric. On voice, only training works: +36 points | **R1** |
| [where-knowledge-lives-hu-en-zh](experiments/2026-08-26-where-knowledge-lives-hu-en-zh/) | Does a multilingual model reach Hungarian facts through English? | No — the pull is semantic, not English; but Hungarian-only knowledge scored lowest in Hungarian in this sample (7%, n = 15) | **R1** |
| [cjk-damping-dose-response-gb10](experiments/2026-09-18-cjk-damping-dose-response-gb10/) | How much may be taken from a token class before it costs? | S = 0.7: CJK risk exactly zero on the production sampler, Chinese intact; one step further loses 45 % of Chinese, and the Hungarian cost is zero by construction — the temperature firefight was not a fix | R1 |
| [decision-lora-where-to-train-gb10](experiments/2026-10-09-decision-lora-where-to-train-gb10/) | Where is it worth training a decision adapter? | Where the base model is weak: the same LoRA recipe automates 13.7 points more on invoice-line matching, and loses to the calibrated base model on tool selection | R1 |
| [general-decision-lora-negative-gb10](experiments/2026-10-15-general-decision-lora-negative-gb10/) | Does one decision adapter trained on many Hungarian task families transfer to task groups it never saw? | No — a pre-registered negative result: it decides 7.2–11.1 points more on all three held-out groups, but at 0.866–0.912 precision, because it confidently answers where "none of these" is correct | R1 |
| [verified-chain-and-checking-head-gb10](experiments/2026-11-08-verified-chain-and-checking-head-gb10/) | Can code that verifies and computes before the decision remove confident mistakes, and does a checking head catch what the code cannot? | On synthetic trap items the chain lifts correct answers from 28–59 % to 97.5–98.9 %; the head's pre-registered gain was a text-construction artefact, survives only in a narrowed form (+0.075 on minimal pairs) and is not usable at the operating point; no product claim follows | R2 |
| [decision-trap-items-dataset-gb10](experiments/2026-11-22-decision-trap-items-dataset-gb10/) | How often does the model pick a surface-matching decoy or decide without the needed data, and does thinking change either? | A public dataset of 21,067 synthetic items with a re-runnable baseline: thinking lifts calculation traps from 42.3 % to 95.1 % correct, but on undecidable items the model still picks an option (79–82 % without thinking, 92–95 % with it); descriptive, one model | R1 |
| [qwen4-hu-lora-release-gb10](experiments/2026-12-08-qwen4-hu-lora-release-gb10/) | Can Qwen4-35B-A3B replace Qwen3.6 for Hungarian, and how far does Hungarian training on one GB10 get? | Not yet: an `lm_head` fix removes the Chinese tokens, a Hungarian LoRA removes most misspellings and 82 % of the text-prediction gap, together zero Han answers; the blind writing test closed half the gap (2.50 vs. 3.12, p ≈ 0.02); production stays on Qwen3.6, the checkpoint is published | R3 |
| [hu-morph-minimal-pairs-pilot-gb10](experiments/2026-12-10-hu-morph-minimal-pairs-pilot-gb10/) | Does a log-probability minimal-pair test of Hungarian inflection separate the models we serve, and which classes carry signal? | Yes: all eight classes stay in the headline; Qwen4 base 90.6 %, its Hungarian LoRA 94.2 %, Qwen3.6 93.6 %, Flash-Next 91.7 %; the errors are over-regularisation; items published (CC BY-SA 4.0) | **R1** |
| [qwen4-hu-nvfp4-gb10](experiments/2026-12-16-qwen4-hu-nvfp4-gb10/) | Does experts-only NVFP4 keep the Hungarian Qwen4's writing quality, and does a Hungarian calibration set help? | Yes, released: blind writing at the FP8 level (3.18 vs. 3.23, p ≈ 0.48), 24.8 GiB instead of 36.5, 15–18 % faster on one Hungarian request and 44–46 % on eight; calibration helps where its text is (business/legal register); the Hungarian slowdown came from an MTP module inherited with the template checkpoint | R3 |
| [qwen4-hu-gguf-mlx-mac](experiments/2026-12-17-qwen4-hu-gguf-mlx-mac/) | Can the Hungarian Qwen4 ship at 4 bits for llama.cpp and MLX without losing much, and does a Hungarian importance matrix help? | Yes, released (measured on a GB10; a community tester confirmed both run on an M3 Max): the imatrix cuts the Q4_K_M's KL divergence by 23–27 % everywhere; the MLX build loses 0.5–0.9 % in bits per character once everything but the routed experts and the n-gram table stays at 8 bits, against 6–9 % for the default 4-bit recipe; AWQ adds nothing measurable | R3 |

`R1/R2/R3` are reproducibility levels — see **[docs/reproducibility.md](docs/reproducibility.md)**.
Six entries are **R1**, all because their corpus is one we are allowed to publish: the verse
experiment runs on public-domain poetry, where-knowledge-lives on a purpose-built set of factual
questions that ships in the repository, cjk-damping on a synthetic trap corpus (the customer traces
behind its risk numbers stay private), decision-lora-where-to-train on a synthetic dataset and
public benchmarks, whose rows it ships as hashed references, and general-decision-lora-negative on
public and synthetic training data and the earlier rounds' held-out tests (its per-item read-outs are
published by hash only), and hu-morph-minimal-pairs on its own item file, built from UniMorph and
published with every run record. Everything else here measures customer documents.

For where-knowledge-lives, CI re-runs the reproduction on every push
([`.github/workflows/reproduce.yml`](.github/workflows/reproduce.yml)): it rebuilds the prompts from
the corpus and re-runs the CPU analyses from a clean checkout, then compares the result against the
committed reports byte for byte. The steps that need a GPU — the generation itself and the SAE
forward passes — are listed as skipped rather than quietly dropped.

## Evaluation suites

| Suite | What it measures |
|---|---|
| [hu-invoice-kie](evals/hu-invoice-kie/) | Field-level precision / recall / F1 for strict-JSON extraction from Hungarian invoices |
| [counterparty-role](evals/counterparty-role/) | Whether the model puts the *other* company in the partner slot — a deterministic, business-critical gate |
| [chat-business-scenarios](evals/chat-business-scenarios/) | Tool selection and multi-step financial reasoning over a document corpus |
| [hu-verse-prosody](evals/hu-verse-prosody/) | A deterministic ruler for Hungarian verse form — syllable count, rhyme, scheme — validated against external truth and a control group |
| [hu-morph-minimal-pairs](evals/hu-morph-minimal-pairs/) | Whether a model prefers the correct inflected form of real Hungarian words where the regular rule gives the wrong one — 1 970 sentence pairs, blind native-speaker review, items CC BY-SA 4.0 |
| [performance](performance/) | Decode throughput, TTFT, aggregate throughput under concurrency, speculative-decoding acceptance |

## Related write-ups on docai.hu

Each experiment links back to the article that tells its story. The articles are in Hungarian.

- [Negyven százalékkal gyorsabb, és mégsem váltunk](https://docai.hu/blog/nvfp4-kvantalas-miert-nem-valtottunk) — the quantisation decision, and the gate that reversed it
- [Kövesd a gyártói doksit, és háromszor lassabb leszel](https://docai.hu/blog/backend-valasztas-gb10) — two vendors, one machine, opposite advice
- [Gemma4-et néztem, MTP-t találtam](https://docai.hu/blog/gemma4-vs-qwen36) — a model comparison that turned into a speculative-decoding finding
- [122B-os modell egy DGX Sparkon: élesben mérve](https://docai.hu/blog/qwen35-122b-spark) — how far a 122B MoE gets on 128 GB
- [Mikor érdemes nagyobb AI-modellt használni — és mikor nem?](https://docai.hu/blog/122b-vs-35b-mikor-jobb-a-nagyobb-modell) — 35B vs 122B on real business tasks
- [A Qwen3.6 ott hozott, ahol nem kellett volna](https://docai.hu/blog/qwen36-mtp-gb10) — multi-token prediction, measured four ways
- [Két nap, hat óra Triton tuning, egy GB10, és egy nagy semmi](https://docai.hu/blog/vllm-gb10-tuning) — why a kernel benchmark is not a serving gain
- [Versel nekünk az AI — de tud-e Arany Jánosul?](https://docai.hu/blog/versel-nekunk-az-ai) — a fine-tune that lost to a few dozen lines of scoring code, and won on the one axis the scorer cannot see
- [Hol érdemes tanítani a modellt?](https://docai.hu/blog/hol-erdemes-tanitani) — one decision adapter, two tasks, opposite results: train where the base model is weak (long form: [research report](https://docai.hu/kutatas/hol-erdemes-tanitani))
- [Az általános döntési adapter, amely nem lett általános](https://docai.hu/blog/altalanos-dontesi-adapter-negativ-eredmeny) — one decision adapter for many Hungarian task families did not transfer to held-out groups: it confidently answers where "none of these" is correct ([English](https://docai.hu/en/blog/general-decision-adapter-negative-result))
- All articles: **[docai.hu/blog](https://docai.hu/blog)**

## Reading a result honestly

Every experiment README answers the same eight questions, and the last one is always *"what are
the limits of this measurement?"*. Known weaknesses that recur across this repository:

- **Small corpora.** Human-validated Hungarian ground truth is expensive; several experiments run
  on 25–100 documents. Where the sample cannot support a claim, we say so and run McNemar's exact
  test instead of eyeballing point estimates.
- **Single-run performance numbers.** Unless a run count is stated, `n=1` per variant. One of our
  own workloads turned out to have a **CV of 8.1 %** run-to-run — we flag it wherever it is used.
- **Our hardware, our load.** GB10 has 273 GB/s unified memory bandwidth and a production
  concurrency of 1–3 requests. Conclusions about kernels and batch sizes are *not* portable to
  B200-class hardware, and we mark where a vendor recommendation failed precisely for that reason.

## Who runs this

**DocAI** is built and operated by **[K3Net Kft.](https://k3.hu)**, a Hungarian software company.
The measurements in this repository come from the production system we run for our customers — on
our own hardware, against their real documents, with results published in aggregate.

## Licence

- Code in `scripts/` — [MIT](LICENSE)
- Documentation, evaluation definitions and results — [CC BY 4.0](LICENSE-DATA.md)

Attribution: *DocAI by K3Net Kft. — [docai.hu](https://docai.hu)*.

## Contact

Questions about the methodology, or a Hungarian document set you want evaluated?

**[docai.hu](https://docai.hu)** — the product · [Blog](https://docai.hu/blog) — the write-ups ·
**[k3.hu](https://k3.hu)** — the company

Magyar nyelvű összefoglaló: **[README.hu.md](README.hu.md)**
