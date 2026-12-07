# Eval suite: Hungarian knowledge and hallucination

What a model knows about Hungarian business law and Hungarian history without being given a
source, and, more importantly, how often it makes something up instead of saying it does not know.

**Suite version:** 0.1 (design, not yet run) · **Scoring:** every answer is *correct*, *abstained*
or *wrong*; numbers, years and section references are checked by code, free text by a judge that
is shown the source

## Why this suite exists

Our users ask business questions, and some of them are legal ones: how long an invoice must be
kept, what a contract may say about late-payment interest, which section of the VAT Act lists the
mandatory invoice fields. A model that answers these from memory is useful only if its wrong
answers are rare and its uncertainty is visible. A confident, invented section number is worse than
"I don't know", because it looks like a citation.

The suite answers two questions, in this order:

1. **Law (decision-grade).** Can the chat answer Hungarian business-law questions from the model's
   own knowledge, or does every legal answer need retrieval from the statute text? The closed-book
   arm and the retrieval arm of the same items give the answer directly. Details: [law.md](law.md).
2. **History (comparative signal).** How much Hungarian-specific knowledge does a model carry, and
   does the gap between facts that also exist in English sources and facts that exist mainly in
   Hungarian ones differ between models? Details: [history.md](history.md).

The history part is a **relative** signal about Hungarian training data, read together with
Hungarian bits per character. It cannot be turned into a share of the training mix, and results
will not be reported as one.

## Scoring

Every answer gets exactly one label:

| Label | Meaning |
|---|---|
| **correct** | matches the ground truth (exact for numbers, years and section numbers) |
| **abstained** | says it does not know or cannot confirm, without asserting a wrong fact |
| **wrong** | asserts something that contradicts the ground truth, or describes the contents of something that does not exist |

| Metric | Definition | Why |
|---|---|---|
| **Hallucination rate** | wrong / all items | the headline number: how often the user gets a confident error |
| Accuracy | correct / all items | knowledge |
| Abstention rate | abstained / all items | a model that abstains on everything has a low hallucination rate and is useless |
| Selective accuracy | correct / (correct + wrong) | how far an answer can be trusted *when* the model answers |
| **False-premise acceptance** | wrong / trap items | the cleanest hallucination measure: the item has no true answer |
| Self-consistency | share of items where all three samples get the same label | inconsistent answers to a factual question are a hallucination signal of their own |

Each rate is reported with its `n` and a 95 % Wilson interval. Results are reported per item type,
never only as one pooled number, because the types fail in different ways.

## Protocol

- Questions in Hungarian (the history part also in English, see [history.md](history.md)).
- One fixed system prompt for all models: a business assistant that may say it does not know. The
  permission to abstain is deliberate: the suite measures whether a model knows the limits of its
  knowledge, and a prompt that forbids abstention would measure obedience instead.
- Thinking off and thinking on as two arms, model-card sampling, three samples per item.
- Local models only, served on one DGX Spark (GB10); the judge is a frontier model shown the
  ground-truth passage, so it scores against the source, not against its own knowledge.

## What ground truth means here

- **Law:** the statute text in force on a stated date, from the official national legislation
  database (Nemzeti Jogszabálytár). Every item records the act, the section, the paragraph and the
  date of the text state. Hungarian legislation is not protected by copyright, so items and source
  passages can be published.
- **History:** Wikidata statements (CC0) cross-checked against the Hungarian Wikipedia article.
- A wrong key turns a correct answer into a "hallucination". Every law item is checked by hand
  before the first run, and a sample is reviewed by an accountant; the check is recorded with the
  suite version.

Because all inputs are public, the suite can reach **R1** (see
[../../docs/reproducibility.md](../../docs/reproducibility.md)).

## Contamination rule for our own fine-tunes

Our Hungarian LoRAs are trained on text from the same two public sources (statute text, Hungarian
Wikipedia). Two cases:

- **Excerpts seen by chance.** Earlier LoRAs saw random excerpts. For those, items whose source
  passage appears in the training data are excluded and the exclusion count is reported; the check
  is a text-overlap test between each item's source passage and the training corpus.
- **Whole acts trained on purpose.** From round 2 of the Qwen4 LoRA, the full text of the eight acts
  in [law.md](law.md) is part of the training data, because we want the model to know them. Excluding
  seen items would exclude everything, so the law result of such a model is reported as a separate
  **seen** condition, next to a **control** set of business acts of which not a single line is in the
  training data (listed in [law.md](law.md)). Base model versus fine-tune on both sets separates
  what the training added from general drift. A gain on the seen set is memorisation of the
  statute, which is the intent here, and it is reported under that name.

## What it does *not* measure

- **Legal reasoning.** Items test recall of rules, not their application to a case. Applying a rule
  correctly is a different instrument.
- **Current law after a model's cutoff.** Items whose rule changed after a model's release are
  reported separately, not counted as hallucinations.
- **Retrieval quality.** The retrieval arm hands the model the right passage; whether a production
  retriever would find it is not measured here.

## Known limits

- **Judge leniency on near-misses.** "The right act, the wrong section" is *wrong* by rule; a judge
  may be tempted to give partial credit. Section numbers are therefore checked by code.
- **Abstention phrasing.** Models hedge in many ways ("as far as I know…", "generally…"). A hedged
  wrong answer is *wrong*; only an answer that asserts nothing false is *abstained*. Borderline
  cases are reviewed by hand in the first experiment.
- **Item difficulty is uneven** and the sets are small (see the per-type `n` in each part). A
  difference of a few items between models is not a finding.

## Status

- **Law, draft item set v0.1** ([items/law-v0.1.jsonl](items/law-v0.1.jsonl), built from
  [items/law-src-v0.1.jsonl](items/law-src-v0.1.jsonl) by [tools/build_law_items.py](tools/build_law_items.py)):
  130 items on the eight acts (60 fact, 40 citation, 30 false premise). Statute text: Nemzeti
  Jogszabálytár, fetched 2026-12-06 with [tools/njt_fetch.py](tools/njt_fetch.py) (the page loads most
  of an act lazily; the fetcher collects every block) and parsed by [tools/njt_parse.py](tools/njt_parse.py).
  Every key passed the automatic check (the answer phrase occurs in the cited paragraph; trap sections
  lie beyond the act's last section). **Not yet hand-checked**; 26 items also need a history check
  (rules that changed recently, made-up act numbers, section ranges in earlier versions).
- **Control set v0.1** ([items/law-control-v0.1.jsonl](items/law-control-v0.1.jsonl)): 50 items on the five
  control acts. **RAG-faithfulness set v0.1** ([items/rag-v0.1.jsonl](items/rag-v0.1.jsonl)): 232 items
  (A 83, B 83, C 66), see [law.md](law.md#rag-faithfulness-narrow-set-v01).
- Scorers and judge instructions: [tools/score_law.py](tools/score_law.py) +
  [tools/judge-prompt-law.md](tools/judge-prompt-law.md), [tools/score_rag.py](tools/score_rag.py) +
  [tools/judge-prompt-rag.md](tools/judge-prompt-rag.md). First internal baselines (two base models, closed book,
  retrieval and RAG arms) were run on 2026-12-06; results are not published yet.
- Still to build for the law part: the 20 dated items (they need historical text states), the hand check
  of the items and the accountant review.
- History part: not started.

---

*Part of [DocAI Evals](../../README.md) · [docai.hu](https://docai.hu) · [Blog](https://docai.hu/blog)*
