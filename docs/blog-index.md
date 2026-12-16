# Articles and their measurements

The write-ups on [docai.hu/blog](https://docai.hu/blog) are the narrative version of the
experiments in this repository. This page maps one to the other in both directions.

The articles are in Hungarian; the experiment documentation is in English.

| Article (HU) | What it argues | Experiments behind it |
|---|---|---|
| [Negyven százalékkal gyorsabb, és mégsem váltunk](https://docai.hu/blog/nvfp4-kvantalas-miert-nem-valtottunk) | 4-bit weights are genuinely faster and genuinely worse at the one thing we could not afford to lose | [qwen36-fp8-vs-nvfp4-quality](../experiments/2026-07-16-qwen36-fp8-vs-nvfp4-quality/) · [invoice-counterparty-role](../experiments/2026-07-16-invoice-counterparty-role/) |
| [Kövesd a gyártói doksit, és háromszor lassabb leszel](https://docai.hu/blog/backend-valasztas-gb10) | Two vendors, one machine, opposite advice — and the recommended kernel is 3.3× slower | [moe-backend-selection-gb10](../experiments/2026-07-23-moe-backend-selection-gb10/) |
| [Gemma4-et néztem, MTP-t találtam](https://docai.hu/blog/gemma4-vs-qwen36) | A model comparison that turned into a speculative-decoding finding: strict JSON drafts at ~99 % acceptance, which the global average hides | [gemma4-vs-qwen36-json-kie](../experiments/2026-04-30-gemma4-vs-qwen36-json-kie/) · [mtp-speculative-decoding-gb10](../experiments/2026-07-23-mtp-speculative-decoding-gb10/) |
| [122B-os modell egy DGX Sparkon: élesben mérve](https://docai.hu/blog/qwen35-122b-spark) | How far a 122B MoE gets on 128 GB — where it holds, and where it breaks | [qwen35-122b-nvfp4-bringup-gb10](../experiments/2026-05-22-qwen35-122b-nvfp4-bringup-gb10/) |
| [Mikor érdemes nagyobb AI-modellt használni — és mikor nem?](https://docai.hu/blog/122b-vs-35b-mikor-jobb-a-nagyobb-modell) | The four-times-larger model lost on the core task and won on multi-step analysis — so it got routed, not adopted | [35b-vs-122b-business-tasks](../experiments/2026-05-22-35b-vs-122b-business-tasks/) |
| [A Qwen3.6 ott hozott, ahol nem kellett volna](https://docai.hu/blog/qwen36-mtp-gb10) | Multi-token prediction measured four ways — it wins where nobody expected and loses where everyone did | [qwen36-mtp-ab-gb10](../experiments/2026-04-18-qwen36-mtp-ab-gb10/) · synthesis: [mtp-speculative-decoding-gb10](../experiments/2026-07-23-mtp-speculative-decoding-gb10/) |
| [Két nap, hat óra Triton tuning, egy GB10, és egy nagy semmi](https://docai.hu/blog/vllm-gb10-tuning) | A pure-kernel benchmark is not a serving gain — and a routine engine update was a 5 % regression | [moe-kernel-tuning-gb10](../experiments/2026-04-14-moe-kernel-tuning-gb10/) |
| [Versel nekünk az AI — de tud-e Arany Jánosul?](https://docai.hu/blog/versel-nekunk-az-ai) | Fine-tuning lost to a deterministic best-of-8 selector on every form metric — and was the only thing that moved the voice, by 36 points | [lora-vs-reranker-hu-verse](../experiments/2026-08-14-lora-vs-reranker-hu-verse/) |
| [A gyorsítótár megváltoztatta a választ](https://docai.hu/blog/prefix-cache-megvaltoztatja-a-valaszt) | A full prefix-cache hit changed the greedy logits when a differently sized request had written the shared prefix; the root cause turned out to be a Mamba checkpoint the scheduler skips under MTP, and one line removes it | [prefix-cache-cross-request-gb10](../experiments/2026-09-12-qwen38-flash-next-prefix-cache-cross-request-gb10/) · [prefix-cache-root-cause-gb10](../experiments/2026-09-14-qwen38-flash-next-prefix-cache-root-cause-gb10/) |
| [Hol érdemes tanítani a modellt?](https://docai.hu/blog/hol-erdemes-tanitani) | The same decision adapter automates 13.7 points more on invoice lines and does worse than the calibrated base model on tool selection — train where the base model is weak (long form: [research report](https://docai.hu/kutatas/hol-erdemes-tanitani)) | [decision-lora-where-to-train-gb10](../experiments/2026-10-09-decision-lora-where-to-train-gb10/) |
| [Az általános döntési adapter, amely nem lett általános](https://docai.hu/blog/altalanos-dontesi-adapter-negativ-eredmeny) | One decision adapter trained on many Hungarian task families decides 7.2–11.1 points more on three held-out groups but misses the pre-registered precision line on all of them — the errors are "none of these" items it confidently answers ([English](https://docai.hu/en/blog/general-decision-adapter-negative-result)) | [general-decision-lora-negative-gb10](../experiments/2026-10-15-general-decision-lora-negative-gb10/) |
| [A rés felét bezártuk](https://docai.hu/blog/qwen4-magyar-kiadas) · background: [Újabb, nagyobb, de magyarul rosszabb a Qwen4](https://docai.hu/blog/qwen4-magyarul-rosszabb) | Qwen4 wrote worse Hungarian than its predecessor on release day; an output-head fix and a Hungarian LoRA each remove one kind of error, and together close half the gap on the blind writing test ([English](https://docai.hu/en/blog/qwen4-hungarian-release), [background in English](https://docai.hu/en/blog/qwen4-worse-in-hungarian)) | [qwen4-hu-lora-release-gb10](../experiments/2026-12-08-qwen4-hu-lora-release-gb10/) |
| [Magyar Qwen4 NVFP4 saját kiadás](https://docai.hu/blog/magyar-qwen4-nvfp4-sajat-kiadas) | Our first self-quantized release: four-bit experts calibrated on Hungarian text keep the fine-tune at the FP8 level in blind tests; the calibration helps where its text is, and the Hungarian slowdown came from an MTP module inherited with the template, not from quantization ([English](https://docai.hu/en/blog/hungarian-qwen4-nvfp4-own-release)) | [qwen4-hu-nvfp4-gb10](../experiments/2026-12-16-qwen4-hu-nvfp4-gb10/) |

## Two experiments without an article yet

- [qwen36-fp8-vllm-flag-sweep](../experiments/2026-07-01-qwen36-fp8-vllm-flag-sweep/) — a vendor
  "agent-ready" recipe that improved nothing on our hardware.
- [vllm-prod-config-tuning-gb10](../experiments/2026-08-04-vllm-prod-config-tuning-gb10/) — six
  proposed measurements, four resolved without touching a GPU, and a serving profile that had
  silently drifted between two machines.

Both continue the thread of the kernel-tuning article: measure the load before you choose the
metric, and a benchmark number is not a serving gain. Both also re-confirmed its async-scheduling
finding on later engine builds — three independent measurements, same conclusion.

## Division of labour

**The blog** carries the story: why the question came up, what we expected, what surprised us, and
what it means for someone running a document-processing system. It is written to be read.

**This repository** carries the evidence: configurations, launch flags, engine versions, scoring
code, sample sizes, significance tests, and the limits of each measurement. It is written to be
checked.

**Decision records** — one per experiment — carry the third thing: what we actually did as a
result, who it binds, and what evidence would reopen the question. A benchmark without a decision
attached tends to get re-argued every quarter.

## If you only read one

- Interested in **document AI quality**: start with
  [invoice-counterparty-role](../experiments/2026-07-16-invoice-counterparty-role/) — the clearest
  case in this repository of an aggregate metric hiding the error that matters.
- Interested in **inference on DGX Spark**: start with
  [moe-backend-selection-gb10](../experiments/2026-07-23-moe-backend-selection-gb10/) — a 3.3×
  difference from a single flag, in the opposite direction to the published recommendation.
- Interested in **model selection**: start with
  [35b-vs-122b-business-tasks](../experiments/2026-05-22-35b-vs-122b-business-tasks/) — where a
  bigger model helps, where it hurts, and how to tell the two apart before committing.

---

*Part of [DocAI Evals](../README.md) · [docai.hu](https://docai.hu) · [Blog](https://docai.hu/blog)*
