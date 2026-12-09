# Qwen4-35B-A3B in Hungarian: a release-day regression, and a Hungarian LoRA that closes half of it

**Date:** 2026-12-04 → 2026-12-08 · **Reproducibility:** R3 (the model, the adapter, a training-data subset and two
of the eval suites are public; the blind writing tasks are held out for the next round, the invoice and chat sets are
internal) · **Card:** [eval-card.yaml](eval-card.yaml) · **Decision:** [decision-record.md](decision-record.md) ·
**Model:** [`k3dani/Qwen4-35B-A3B-hu-FP8`](https://huggingface.co/k3dani/Qwen4-35B-A3B-hu-FP8) (Hugging Face,
Apache-2.0)

> Qwen4-35B-A3B was the natural successor of our production model, and on release day it wrote worse Hungarian than
> its predecessor: 30 % worse text prediction, Chinese characters inside Hungarian sentences, and misspelled Hungarian
> words that no script filter catches. We trained a Hungarian LoRA on the official FP8 checkpoint, merged a community
> `lm_head` fix next to it, and measured what each part does. **Text prediction closed 82 % of the gap, the Chinese
> characters went to zero, and the blind writing test closed half of it.** Production stays on Qwen3.6.

---

## 1. What was the measurement for?

Two decisions. First, whether `Qwen/Qwen4-35B-A3B-FP8` can replace `Qwen/Qwen3.6-35B-A3B-FP8` in production, where most
traffic is Hungarian business text. Second, once the base model failed on Hungarian, whether Hungarian training on a
single GB10 can close the gap, and which part of the problem it fixes.

The release-day measurements (2026-12-04/05) showed two kinds of error: a foreign token (a Chinese character in a
Hungarian sentence), which is decided in the output layer, and a misspelled Hungarian word ("Tiszelt" for "Tisztelt"),
which is not. So the plan had three arms: an output-head fix alone, a Hungarian LoRA alone, and both. The story is in
the two articles linked in §8.

## 2. On what task and dataset?

| instrument | what it measures | n | public |
|---|---|---|---|
| **bits per character** | how well the model predicts human-written text (teacher forcing, no sampling) | 150 Hungarian Wikipedia articles, 150 English documents, 514 Hungarian business and legal documents; all excluded from training | no (corpus lists internal) |
| **24 Hungarian writing tasks** | blind 1–5 score by one rater; content errors flagged by the rater; answers with Han; unknown words per 1,000 (Hunspell hu_HU + en_US + a domain allow-list); `a`/`az` article errors | 24 tasks (letters, explanations, summaries, rewrites, free writing), one sample per arm | **no**: held out as the yardstick of the next round |
| **300 Hungarian writing tasks** | the same automatic counts on a larger set | 300 tasks, one sample | no |
| [`hu-knowledge-hallucination`](../../evals/hu-knowledge-hallucination/) | wrong and abstaining answers on Hungarian legal questions, closed-book and with the relevant section; Han in answers | 3,088 legal and RAG answers per arm; control laws: 50 questions × 3 answers | **yes** (the suite) |
| [`hu-invoice-kie`](../../evals/hu-invoice-kie/) | invoice field extraction score; items that change between identical runs | 50 invoices × 3 runs | no (customer invoices) |
| [`chat-business-scenarios`](../../evals/chat-business-scenarios/) | multi-step business chat with tools, scenario pass | 19 scenarios | no |
| tool gate | right tool chosen / correctly no tool | 84 + 24 items | no |
| [`long-horizon-agent-tasks`](../../evals/long-horizon-agent-tasks/) | three long agent tasks, median of 3 runs | 3 tasks × 3 runs | **yes** (the suite) |
| memorization probe | 64-token prefix, 128 greedy tokens, word-for-word matching tokens | 1,293 probes in three groups, base vs. candidate | no (training documents) |

## 3. Which models and configurations were compared?

| arm | what it is | role |
|---|---|---|
| `base` | `Qwen/Qwen4-35B-A3B-FP8` @ `4d35041` | baseline |
| `LPF` | base + [LPFchan Multilingual-Fix LoRA](https://huggingface.co/LPFchan/Qwen4-35B-A3B-Multilingual-Fix-LoRA) v3.0 (`afb3ded6`), merged into the BF16 `lm_head` at scale 1.0 | control: head fix alone |
| `L1` | base + our Hungarian LoRA, merged into the BF16 modules | control: training alone |
| **`L1LPF`** | both; **the released checkpoint** | candidate |
| `Qwen3.6` | `Qwen/Qwen3.6-35B-A3B-FP8`, the production model and serving profile | reference |

**The LoRA:** rank 64, α 128, on 310 BF16 modules (attention `q/k/v/o`, Gated DeltaNet `in_proj_qkv/z/a/b` and
`out_proj`, shared expert `gate/up/down`), 84.7 M trainable parameters. Trained directly on the FP8 checkpoint with the
routed experts frozen in FP8, on one DGX Spark (GB10). 22,124 examples, about 21.8 M tokens, one epoch, learning rate
1e-4, maximum length 6,144. Data: Hungarian running text (legislation, Wikipedia, web; loss on the first 1,024 tokens),
Hungarian chat examples whose assistant turns were written by a larger Qwen-family model (loss on the final turn only),
and tool-calling examples generated from code with fictitious companies. No customer or user data. The redistributable
part is public: [`k3dani/hu-qwen4-lora-open-subset`](https://huggingface.co/datasets/k3dani/hu-qwen4-lora-open-subset).

The merge rewrote 7 of the 33 shards; routed experts, embeddings, the MTP module and the vision weights are byte-identical
to the base. The MTP module has no `lm_head` of its own, so draft tokens use the fixed head too.

**Serving (Qwen4 arms):** `vllm/vllm-openai:qwen4` (vLLM `0.1.dev26393+gf247de72b`), FP8 weights, FP8 KV cache, MTP with
one draft token (the MTP weights of the `4d35041` snapshot), prefix caching, one GB10. Writing tasks: thinking on,
temperature 0.6, top_p 0.95, top_k 20, no presence penalty, the production chat system prompt.

## 4. Which metrics?

- **Bits per character:** total negative log-likelihood in bits divided by the character count. The two model families
  tokenize the Hungarian corpus almost identically (146,066 vs. 146,080 tokens), so the comparison is direct.
- **Han answers:** answers containing at least one CJK ideograph.
- **Unknown words per 1,000:** words that Hunspell (hu_HU + en_US) and a domain allow-list do not accept.
- **Article errors:** `a` before a word that is pronounced with an initial vowel (rule-based, counted on the answer text).
- **Blind score:** 1–5 per answer, one rater, model identities hidden, answer order shuffled per task; arm differences
  by a paired permutation test over the 24 tasks. A **content error** is an invented or wrong fact flagged by the rater.
- **Round-1 stopping rule, fixed before training:** if one night of training on running text did not bring Hungarian
  below 0.92 bits per character, there would be no second round. **Round-2 gates, fixed after round 1:** zero truncated
  answers on the blind set and zero loops in invoice extraction.

## 5. What was the result?

| | base | `LPF` | `L1` | **`L1LPF`** | Qwen3.6 |
|---|---:|---:|---:|---:|---:|
| bits/char, Hungarian Wikipedia | 1.044 | 1.041 | 0.841 | **0.846** | 0.801 |
| bits/char, Hungarian business and legal | 0.890 | 0.887 | 0.679 | **0.680** | 0.706 |
| bits/char, English | 0.704 | 0.706 | 0.658 | **0.662** | 0.655 |
| 24 tasks: Han answers / unknown per 1,000 / article errors | 3 / 10.0 / 4 | 0 / 7.7 / 8 | 0 / 4.7 / 5 | **0 / 4.6 / 7** | 0 / 3.4 / 0 |
| 300 tasks: Han answers / unknown per 1,000 / article errors / truncated | – | – | 8 / 3.9 / 44 / 1 | **0 / 3.4 / 23 / 0** | 1 / 3.1 / 10 / 0 |
| legal + RAG answers with Han | 175 / 3,088 | 1 / 1,184 | 25 / 3,088 | **0 / 3,088** | – |
| invoice KIE, 50 × 3 (items unstable across runs) | 93.75 (11) | 93.75 (12) | 93.75 (11) | **95.75 (10)** | 96.0 |
| tool gate: right tool / correctly no tool | 80/84, 23/24 | 80/84, 23/24 | 81/84, 24/24 | **80/84, 24/24** | – |
| chat scenarios passed, of 19 | 12 | – | – | **17** | 15 |
| blind writing score, 24 tasks, 1–5 | 2.00 | – | – | **2.50** | 3.12 |
| … answers with a content error | 23 | – | – | **17** | 15 |
| Hungarian text, one stream, tokens/s | 41.2 | – | – | **42.1** | 51.6 |

1. **Each part fixes one kind of error.** The head fix alone zeroes the Han answers and leaves text prediction
   unchanged (1.044 → 1.041); unknown words fall only from 10.0 to 7.7 per 1,000. The LoRA alone closes 82 % of the
   text-prediction gap to Qwen3.6 (1.044 → 0.841, Qwen3.6 0.801) and brings unknown words to 4.7, but leaves 25 Han
   answers in 3,088. Together: zero Han on every set, at a text-prediction cost of 0.005 bits per character, with KIE and
   the tool gate unchanged.
2. **The blind test closed half the gap, not all of it.** 2.50 against 3.12 for production; the candidate was better on
   5 tasks and worse on 15 (paired permutation p ≈ 0.02). The base model scored 2.00 in an earlier round on the same 24
   tasks, where production scored 3.29. The widest gap is letters (2.17 vs. 3.67), and the typical error is an invented
   fact (a contract clause the task never gave, a made-up reason for a delay). The candidate writes longer (median 1,154
   characters, production 667), and within a task the score moved against length (Spearman −0.35).
3. **Article errors did not follow.** 23 wrong `a`/`az` in 300 answers, production 10. They are same-script errors, so no
   script filter sees them.
4. **Better business-text prediction than production is not a win.** 0.680 vs. 0.706 on business and legal text, but
   that corpus comes from the same source distribution as part of the training data. English improved by 6 % with no
   English text in the training; we do not know why.
5. **Legal facts without a source got worse, as predicted before training.** On the control laws of
   `hu-knowledge-hallucination` (laws not in the training), closed-book with thinking off: base 55.3 % wrong, `L1` 78.7 %,
   `L1LPF` 72.7 %. The base abstained in 24.0 % of answers, the candidate in 5.3 %. With thinking: 28.7 % → 18.0 %. With
   the relevant section supplied: 0.7 % / 1.9 % (base, thinking off / on) and 0.4 % / 1.5 % (candidate). The share of
   correct answers did not grow meaningfully even on the eight laws whose full text was in the training.
6. **Two smaller signals.** On `long-horizon-agent-tasks`, `L1` (no head fix) scored 100 and 100 on T1 and T2 like the
   base (Qwen3.6: 63.6 and 66.7), but 38.7 on T3 against 91.7 for the base and 89.1 for Qwen3.6: in all three runs its
   code stopped the service on an unknown payment term (n = 3, a signal, not a finding). In one chat scenario the
   candidate repeated the same tool call 33 times; closed-book with thinking, 10 of 540 legal answers ran into the
   16,384-token limit (base 4).
7. **No memorization found.** 64-token prefixes, 128 greedy tokens:

   | probe group | probes | mean matching tokens, base → candidate | ≥ 50 matching | longest, base / candidate |
   |---|---:|---|---:|---|
   | web text in the training data | 553 | 2.1 → 2.3 | 0 | 34 / 34 |
   | legislation in the training data | 163 | 2.4 → 4.5 | 0 | 16 / 34 |
   | web text not in the training data (control) | 577 | 2.7 → 2.7 | 0 | 49 / 49 |

   The control's longest match is the same for both models, so it comes from pretraining. On legislation there is a
   small learning signal; that is why the legal eval is read on the control laws.

## 6. What product decision followed?

Not adopted: Qwen3.6-35B-A3B stays in production, because the Hungarian writing quality is significantly below it and
Qwen4 is slower on our hardware. The checkpoint is released as a research artifact with every limitation above on its
model card. The next round changes the chat training data (several teacher answers per task, blind review, fact check)
and its success rule was written down before it started; see [decision-record.md](decision-record.md).

## 7. What are the limits of the measurement?

- **One rater, 24 tasks.** The blind test was scored by one person who did not know the models, but styles become
  recognizable over time. The base model was scored in an earlier round on the same tasks; production scored 3.29 then
  and 3.12 now, which shows the scale's drift between rounds.
- **Small internal sets.** 19 chat scenarios and 50 invoices: small differences are noise. The KIE number is not
  deterministic at temperature 0 on this engine (10–12 of 50 items change across three runs, base included).
- **One sample per writing task**; the 300-task counts are automatic, without a review.
- **Contamination.** The full text of the eight laws of `hu-knowledge-hallucination` was in the training, so results on
  those laws are not a test of legal knowledge; only the control laws are. The business bits-per-character corpus is
  from the same source distribution as part of the training data.
- **One setup:** FP8 weights, one vLLM build, one GB10, context up to 32k. Not measured: OpenHuEval, HuLU, code, math,
  vision input, safety and refusal behaviour, other quantizations.
- The memorization probe used greedy decoding and 64-token prefixes; it does not rule out longer matches under sampling
  or longer prefixes.

## 8. Which DocAI article belongs to it?

- [A rés felét bezártuk](https://docai.hu/blog/qwen4-magyar-kiadas) · English:
  [We closed half the gap](https://docai.hu/en/blog/qwen4-hungarian-release) (the release, 2026-12-08)
- Background: [Újabb, nagyobb, de magyarul rosszabb a Qwen4](https://docai.hu/blog/qwen4-magyarul-rosszabb) · English:
  [Qwen4: newer, bigger, but worse in Hungarian](https://docai.hu/en/blog/qwen4-worse-in-hungarian) (the release-day regression)
- Community thread with the cross-language data: [QwenLM/Qwen4#15](https://github.com/QwenLM/Qwen4/issues/15)

---

*Part of [DocAI Evals](../../README.md) · [docai.hu](https://docai.hu) · [Blog](https://docai.hu/blog)*
