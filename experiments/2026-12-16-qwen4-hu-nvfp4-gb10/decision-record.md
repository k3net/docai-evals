# Decision record: the Hungarian Qwen4 is released in NVFP4, with the mixed calibration set and the original MTP

**Date:** 2026-12-16 · **Status:** decided · **Experiment:** [qwen4-hu-nvfp4-gb10](README.md)

## Decision

1. The NVFP4 build calibrated on the mixed set, with the original MTP module, is published as
   [`k3dani/Qwen4-35B-A3B-hu-NVFP4`](https://huggingface.co/k3dani/Qwen4-35B-A3B-hu-NVFP4) (Apache-2.0), next to the
   FP8 model it was quantized from.
2. The model card recommends `--moe-backend marlin` (W4A16), not the native W4A4 path.
3. The s4 calibration variant (less legal text, more everyday business text) is not released.

## Why

- **The blind writing test shows no significant difference from FP8:** 3.18 against 3.23, p ≈ 0.48, 54 content
  errors each, no Han answer, no truncated answer, no repetition loop.
- **The gates hold:** KIE 95.75 (gate 95.5), closed-book wrong rate on the control laws 54.0 % with thinking off (gate
  55.3 %), tool gate 79–80 / 84 and 24 / 24, morphology 93.9 %.
- **Speed and memory:** 15–18 % faster on one Hungarian request and 44–46 % on eight, 24.8 GiB of weights instead of
  36.5 GiB, on one GB10.
- **Mixed rather than Hungarian-only calibration:** equal on Hungarian and business/legal text, better on English.
- **Original MTP rather than the template's:** the main model is byte-identical either way, and the original MTP
  restores Hungarian acceptance from 1.15 to 1.42.
- **Not s4:** no measurable difference in the blind test (p = 0.96), KIE one item lower, and one answer that ran out of
  tokens while thinking. With nothing measurably better, the build already measured and documented stays.

## What would reopen it

- A build from BF16 weights, to explain RadixArk's small Hungarian bits-per-character edge.
- A new v2-family fine-tune: the calibration and the gates are re-run on it before any NVFP4 release.
