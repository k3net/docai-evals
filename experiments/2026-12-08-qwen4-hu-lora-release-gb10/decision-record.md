# Decision record: Qwen3.6 stays in production; the Hungarian Qwen4 is released as a research artifact

**Date:** 2026-12-08 · **Status:** decided · **Experiment:** [qwen4-hu-lora-release-gb10](README.md)

## Decision

1. `Qwen/Qwen3.6-35B-A3B-FP8` stays the production model. Neither the base Qwen4 nor the Hungarian fine-tune replaces it.
2. The fine-tune is published as [`k3dani/Qwen4-35B-A3B-hu-FP8`](https://huggingface.co/k3dani/Qwen4-35B-A3B-hu-FP8)
   (Apache-2.0), with the LoRA alone as a PEFT adapter next to it, and with every limitation of this experiment on the
   model card: weaker Hungarian writing than production, more than twice the article errors, more confidently wrong closed-book
   legal answers, and the contamination of the eight trained laws.

## Why

- **The blind writing test, the reason the work was done, is below production:** 2.50 against 3.12, worse on 15 of 24
  tasks, p ≈ 0.02. Letters show the widest gap (2.17 vs. 3.67).
- **Speed:** on one GB10 the Qwen4 arms decode Hungarian at 41–42 tokens/s against 51.6 for production. The LoRA costs
  nothing here; the gap is the base model's.
- What the fine-tune does pass: zero Han answers on every set, KIE 95.75 (production 96.0, within noise on 50 items),
  17 of 19 chat scenarios (production 15). These would not justify a slower model that writes worse Hungarian.

## Next round, rule fixed before it started (2026-12-09)

The weak points are letters and invented facts, and both come from the chat part of the training data. The next round
keeps the recipe and changes that data: several teacher answers per task, a blind review and a fact check, at most one
answer kept per task, across letters, explanations, summaries, rewrites, document questions and free writing.

Success means:

1. **Main yardstick:** the 24-task blind writing test reaches production's 3.12.
2. **Alongside it:** fewer content errors than the first-round LoRA on the reviewed 300-task set.
3. **Gates:** KIE at least 95.5; no truncated answer; no Han answer; on the control laws of
   `hu-knowledge-hallucination`, closed-book, at most the base model's 55.3 % wrong.

## What would reopen the production question

- A round that meets the rule above.
- A new official Qwen4 release or checkpoint revision that improves Hungarian on its own: re-run bits per character and
  the 24-task set first.
