# Hungarian Qwen4-35B-A3B for llama.cpp and MLX: a Hungarian importance matrix, and a 4-bit recipe that keeps the small layers at 8 bits

**Date:** 2026-12-16 → 2026-12-17 · **Reproducibility:** R3 (both builds, the importance matrix and the quantization
recipe are released, the calibration set comes from public sources; the writing tasks are held out) ·
**Card:** [eval-card.yaml](eval-card.yaml) · **Decision:** [decision-record.md](decision-record.md) ·
**Models:** [`k3dani/Qwen4-35B-A3B-hu-GGUF`](https://huggingface.co/k3dani/Qwen4-35B-A3B-hu-GGUF),
[`k3dani/Qwen4-35B-A3B-hu-MLX-4bit`](https://huggingface.co/k3dani/Qwen4-35B-A3B-hu-MLX-4bit) (Hugging Face,
Apache-2.0)

> After the NVFP4 release ([qwen4-hu-nvfp4-gb10](../2026-12-16-qwen4-hu-nvfp4-gb10/)) the Hungarian Qwen4 still ran
> only on NVIDIA. We made a GGUF for llama.cpp and an MLX build for Apple silicon, both at about 4 bits. **A Hungarian
> importance matrix lowers the GGUF Q4_K_M's difference from Q8_0 by 23–27 % on every test set, English included. The
> default MLX 4-bit recipe loses 6–9 % in bits per character; keeping everything except the routed experts and the
> n-gram table at 8 bits brings that to 0.5–0.9 %, the range of the NVFP4 release, for 2 GiB more.** A MoE-aware AWQ
> we wrote for the MLX build changed the result by less than the variation between test sets, so it was not used.
> **None of our measurements ran on a Mac**: all numbers here come from a GB10, with llama.cpp's CUDA backend and MLX's
> CUDA backend. A community tester has since run both builds on an M3 Max ([results](https://gist.github.com/karolyp/b96ae37aae8afba21e8e72fe733300a3), see section 7).

---

## 1. What was the measurement for?

The Hungarian fine-tune ([`k3dani/Qwen4-35B-A3B-hu-FP8`](https://huggingface.co/k3dani/Qwen4-35B-A3B-hu-FP8), v2) was
available in FP8 and NVFP4, both for vLLM on NVIDIA. People with a Mac or a CPU box use llama.cpp (GGUF) or MLX. Three
questions:

1. Does a Hungarian importance matrix make the GGUF Q4_K_M measurably closer to the unquantized model?
2. Does the Q4_K_M write Hungarian without the mechanical failures we track (Chinese characters, empty or cut-off
   answers, repetition loops)?
3. Which MLX 4-bit recipe keeps the loss near the NVFP4 release, and does activation-aware scaling (AWQ) add anything?

## 2. On what task and dataset?

- **KL divergence (GGUF)** of the quantized model's next-token distribution from the Q8_0 model's, with
  `llama-perplexity --kl-divergence`: 20 chunks of 2,048 tokens on each of four test sets (Hungarian Wikipedia,
  Hungarian business/legal, everyday Hungarian business replies, English Wikipedia).
- **Bits per character (MLX)** against the FP8 model, on subsets of the same corpora as the NVFP4 experiment: Hungarian
  Wikipedia 30 documents (28,064 tokens), everyday business replies 40 (9,689), business/legal 30 (19,257), English
  Wikipedia 20 (13,011). The MLX scorer mirrors the vLLM scorer (teacher forcing, first token skipped) and gives the
  same token count on every document, so the totals are compared on identical tokens.
- **300 Hungarian writing tasks (GGUF only)**, the task set of the blind tests, thinking on, temperature 0.6, top_p
  0.95, top_k 20, `llama-server` with 8 parallel slots. Automatic checks only: error, empty, cut off, Chinese
  characters in the answer, CJK characters in the reasoning, repetition loop.

**Calibration.** The importance matrix uses the calibration set of the NVFP4 release (193 sequences, 266,781 tokens,
public sources, about 20 % English, the bits-per-character documents excluded by page id and a text probe), rendered
in the chat format (`--parse-special`), context 2,048, 130 chunks, computed on the Q8_0 model. The AWQ statistics come
from 32 sequences of the same set (29,819 tokens) run through the 4-bit mix model.

## 3. Which models and configurations were compared?

Source for both: the v2 FP8 checkpoint dequantized to BF16 (merged Hungarian LoRA and `lm_head` fix included).

| family | build | size | role |
|---|---|---:|---|
| GGUF (llama.cpp b13385) | Q8_0 | 59.1 GB | reference logits |
| | Q4_K_M without importance matrix | | control |
| | **Q4_K_M with the Hungarian importance matrix** | **35.5 GB** | **released** |
| | Q5_K_M, Q6_K with the same matrix | 40.4 / 50.6 GB | measured, not released |
| MLX (mlx 0.32.5, mlx-vlm 0.8.5) | 8-bit | 56 GiB | checks the conversion |
| | default 4-bit (everything 4-bit, the two router gates 8-bit) | 30 GiB | control |
| | default 4-bit, n-gram table 8-bit | 40 GiB | control |
| | **4-bit mix: routed experts and n-gram table 4-bit, every other layer 8-bit, vision BF16** | **32 GiB** | **released** |
| | 4-bit mix + our MoE-AWQ | 32 GiB | control |

In the Q4_K_M, llama.cpp keeps the 128-column n-gram table (`per_layer_token_embd`) in Q8_0 because it does not fit
the 256-wide K-quant blocks: 14.1 of the 35.5 GB. The MTP draft head ships as a separate 2.0 GB Q8_0 file.

## 4. Which metrics?

- KL divergence from Q8_0 (primary for GGUF), plus the share of positions with the same top token and the perplexity
  ratio on Hungarian Wikipedia.
- Relative change of total negative log-likelihood against FP8 on identical tokens (primary for MLX).
- Counts of the six automatic failure types on the 300 writing tasks.
- Single-request decode speed on the GB10, informative only.

## 5. What was the result?

### The Hungarian importance matrix helps everywhere

| KL divergence vs. Q8_0 | Hungarian Wikipedia | business/legal | everyday business | English Wikipedia |
|---|---:|---:|---:|---:|
| Q4_K_M without imatrix | 0.0398 | 0.0323 | 0.0370 | 0.0348 |
| **Q4_K_M, Hungarian imatrix** | **0.0306** | **0.0236** | **0.0280** | **0.0259** |
| Q5_K_M, Hungarian imatrix | 0.0138 | 0.0108 | 0.0138 | 0.0117 |
| Q6_K, Hungarian imatrix | 0.0089 | 0.0071 | 0.0087 | 0.0074 |

The error bars are 0.0003–0.0007, far below the gap between the two Q4_K_M builds. On Hungarian Wikipedia the Q4_K_M
picks the Q8_0 model's top token in 91.86 % of positions (91.20 % without the matrix), and its perplexity is 1.74 %
above Q8_0 (2.31 % without). Unlike the NVFP4 calibration, where the gain followed the register of the calibration
text, the importance matrix lowered the difference by a similar share on all four sets; the calibration text is about
a fifth English, and English improved as much as Hungarian.

### The Q4_K_M passes the automatic checks

| 300 writing tasks | error | empty | cut off | Han in answer | CJK in reasoning | loop | completion tokens, median / mean |
|---|---:|---:|---:|---:|---:|---:|---:|
| GGUF Q4_K_M | 0 | 0 | 0 | 0 | 0 | 0 | 368 / 606 |
| NVFP4, unreleased s4 variant (for comparison) | 0 | 1 | 1 | 0 | 0 | 0 | 393 / 759 |

Wall time 883 s with 8 parallel slots. This is not a quality judgment: no blind test was run on the GGUF.

Speed on the GB10, one request: 67–70 tokens per second. With the MTP head as a draft model the acceptance was 33–39 %
and the speed 60–83 tokens per second, so at the default draft settings it did not help on this machine.

### The MLX loss comes from the small layers

| total NLL vs. FP8 | size | Hungarian Wikipedia | everyday business | business/legal | English Wikipedia |
|---|---:|---:|---:|---:|---:|
| FP8 (bits per character) | | 0.85228 | 0.88153 | 0.81510 | 0.64511 |
| NVFP4 release (vLLM) | | +0.47 % | +0.57 % | +0.35 % | |
| MLX 8-bit | 56 GiB | −0.01 % | | | |
| **MLX 4-bit mix (released)** | **32 GiB** | **+0.88 %** | **+0.59 %** | **+0.56 %** | **+0.54 %** |
| MLX 4-bit mix + MoE-AWQ | 32 GiB | +0.80 % | +0.82 % | +0.54 % | +0.43 % |
| MLX default 4-bit | 30 GiB | +6.35 % | +9.20 % | +6.95 % | +6.35 % |
| MLX default 4-bit, n-gram 8-bit | 40 GiB | +6.36 % | +8.09 % | +6.87 % | +6.06 % |

The 8-bit build matches FP8, so the conversion itself is sound and the loss of the default 4-bit build comes from its
recipe. That recipe puts the hyper-connection projections, the attention, the shared experts and the n-gram table at 4
bits. The NVFP4 release quantizes only the routed experts, and the GGUF Q4_K_M keeps the n-gram table at Q8_0 and part
of `ffn_down_exps` and `attn_v` at Q6_K. Raising the n-gram table to 8 bits alone (40 GiB) left the loss at 6–8 %;
raising everything except the routed experts and the n-gram table (32 GiB) brought it to 0.5–0.9 %. **The sensitive
part is the small layers, not the experts and not the n-gram table.** The predicate is in the MLX model card.

### Our MoE-AWQ: within the noise

The built-in mlx-vlm AWQ (`--quant-method awq`) looks for dense `mlp.gate_proj/up_proj/down_proj` after an
`nn.RMSNorm` and calibrates on 16 English sentences; on this model it would change nothing. We wrote one for the MoE
block:

1. **gate/up:** one channel scale shared by all experts, folded into the zero-centred hyper-connection norm before the
   MLP. The stream mix is linear per channel, so the fold is exact; the router, the shared expert, its gate and the
   hyper-connection projections are compensated.
2. **down:** a scale per expert, folded into the rows of that expert's up projection.
3. A 20-point grid over the activation/weight ratio on the calibration rows actually routed to each expert; plain
   rounding is kept unless a scale beats it.
4. A per-layer identity check before quantizing (with fixed routing, because bf16 rounding of the router flips top-k
   on random input): at most 1.1 % relative difference on all 40 layers.

Per-layer quantization error fell by 4–12 % for gate/up and 17–44 % for down. In bits per character the token-weighted
mean moved from +0.69 % to +0.66 %, and the sign changed between test sets (better on three, worse on the everyday
replies). That is within the variation between sets, so the simpler recipe was released.

### Tokenizer files

The converted folder's `auto_map` entries point to remote-code tokenizer files that need a `tiktoken.model` the
checkpoint does not have; `mlx_vlm.load()` then returns a video processor and `generate` fails. The released folder
has `auto_map` removed from three JSON files and no Python files. With that the tokenizer loads from `tokenizer.json`,
gives the reference token ids on 400 of 400 documents, and renders the chat template identically with thinking on and
off. A short Hungarian generation produced no Chinese characters.

## 6. What product decision followed?

Both builds were released, private first and public on 2026-12-17: the GGUF Q4_K_M with the importance matrix and the
MTP head as separate files, and the MLX 4-bit mix. The AWQ variant, the 8-bit n-gram variant and the Q5_K_M / Q6_K
GGUFs were not. Production is unchanged (vLLM on GB10). See [decision-record.md](decision-record.md).

## 7. What are the limits of the measurement?

- **None of our own runs was on Apple silicon**, and the GB10 speeds say nothing about a Mac. After the release a
  community tester ran both builds on one MacBook Pro (M3 Max, 64 GB) and [published the results](https://gist.github.com/karolyp/b96ae37aae8afba21e8e72fe733300a3): both started
  with the commands from the model cards, the GGUF generated 64–66 tokens per second, the MLX build 52 with a peak of
  34.6 GB, and no answer contained Chinese characters. That is one machine and a few prompts, outside this
  measurement; other Macs, 48 GB included, are untested.
- No blind writing judgment on either build. The automatic checks ran on the GGUF only.
- The GGUF is measured against its own Q8_0, not against FP8; the MLX numbers use 20–40 documents per test set.
- One AWQ configuration (one calibration draw, 20-point grid, at most 64 rows per expert).
- Image input (kept unquantized in the MLX build, absent from the GGUF) was not tested. Ollama, LM Studio and mlx-lm
  were not tried.

## 8. Which DocAI article belongs to it?

None yet. The NVFP4 article ([Magyar Qwen4 NVFP4 saját kiadás](https://docai.hu/blog/magyar-qwen4-nvfp4-sajat-kiadas))
covers the model and its calibration set.
