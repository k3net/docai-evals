# Decision record: the Hungarian Qwen4 is released as GGUF Q4_K_M with a Hungarian importance matrix and as a 4-bit MLX mix

**Date:** 2026-12-17 · **Status:** decided · **Experiment:** [qwen4-hu-gguf-mlx-mac](README.md)

## Decision

1. [`k3dani/Qwen4-35B-A3B-hu-GGUF`](https://huggingface.co/k3dani/Qwen4-35B-A3B-hu-GGUF): Q4_K_M with the Hungarian
   importance matrix, plus the MTP draft head (Q8_0) and the importance matrix as separate files. Apache-2.0.
2. [`k3dani/Qwen4-35B-A3B-hu-MLX-4bit`](https://huggingface.co/k3dani/Qwen4-35B-A3B-hu-MLX-4bit): routed experts and
   n-gram table at 4 bits, every other quantizable layer at 8 bits, vision tower unquantized. Apache-2.0.
3. Not released: the MoE-AWQ variant, the default 4-bit and 8-bit n-gram MLX variants, the Q5_K_M and Q6_K GGUFs.
4. Both cards say that nothing was tested on a Mac and ask Mac users to report in the Community tab.

## Why

- **The importance matrix pays everywhere:** 23–27 % lower KL divergence from Q8_0 on all four test sets, English
  included, at no cost in size.
- **The Q4_K_M passes the mechanical checks:** 300 writing tasks with no error, empty, cut-off, Han or looping answer.
- **The MLX mix is in the NVFP4 range:** +0.54–0.88 % against FP8 in bits per character, against +6–9 % for the
  default 4-bit recipe, for 2 GiB more (32 GiB instead of 30).
- **Not AWQ:** token-weighted +0.66 % against +0.69 %, with the sign changing between test sets. Within the noise, and
  the plain recipe can be reproduced from the predicate in the model card.
- **Not the 8-bit n-gram table:** 10 GiB more for a gain on one test set only.
- **Q4_K_M only:** 35.5 GB fits a 48–64 GB Mac; Q5_K_M (40.4 GB) and Q6_K (50.6 GB) are closer to Q8_0 but were not
  checked beyond KL divergence.

## What would reopen it

- A report from a Mac (speed, memory, Metal kernels) that differs from what the cards say.
- A blind writing test on either build that falls clearly below the NVFP4 release.
- A new v2-family fine-tune: the importance matrix and the MLX recipe are rebuilt and remeasured on it.
