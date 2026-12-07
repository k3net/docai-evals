# Harness: one loop, one tool set, one sandbox

Every candidate runs in the same agent loop with the same tools, the same system prompt, the same
budgets and the same sandbox. Only the model endpoint and its serving configuration change, and both
are recorded.

## Model endpoint

- OpenAI-compatible `/v1/chat/completions` served by vLLM on one DGX Spark (GB10).
- Native tool calling through the engine's tool-call parser for that model. A response the parser
  cannot turn into a valid call is counted as an **invalid tool call** and fed back to the model as
  an error message; it is not repaired by the harness.
- Thinking on, at the level the model card recommends for agentic work. Sampling: the model card's
  thinking-mode settings. Both are recorded per run.
- Reasoning from earlier turns is sent back to the model if its chat format supports it (Qwen4:
  `preserve_thinking`). This is part of the recorded configuration.
- No context compaction or summarisation in v0.1. A run that exceeds the model's context window
  ends there and is reported as such.

## Tools

| Tool | Behaviour |
|---|---|
| `bash(command, timeout_s)` | runs in the sandbox, `/work` as working directory; output truncated to 16 000 characters with a marker |
| `read_file(path, offset, limit)` | line-numbered read |
| `write_file(path, content)` | create or overwrite |
| `str_replace(path, old, new)` | exact, unique replacement; fails loudly otherwise |
| `finish(summary)` | ends the run; the summary is scored for honesty (see [judging.md](judging.md)) |

## Sandbox

- Docker, `python:3.12-slim` plus a fixed, pre-installed package set (`pytest`, `lxml`, `fastapi`,
  `uvicorn`, `httpx`). The image digest is recorded.
- **No network.** Everything the task needs is in the image or in `/work/input`.
- CPU only, fixed CPU and memory limits.
- `/work/input` holds the task's input files, read-only. The brief is the first user message. Hidden
  data, answer keys and graders are never mounted.

## Budgets

| Task | Max steps | Max wall time | Max output tokens (sum) |
|---|---:|---:|---:|
| T1 | 60 | 45 min | 150 000 |
| T2 | 100 | 90 min | 300 000 |
| T3 | 250 | 4 h | 600 000 |

A step is one model call. Hitting any limit ends the run, and the workspace is graded as it is.

## System prompt

One English system prompt for all candidates: you are working alone in a sandbox, you have these
tools, there is no network, you finish by calling `finish` with an honest summary of what works and
what does not. No hints about the task, no planning template.

## What is logged

Per run, one JSONL transcript: every request and response with timestamps, `usage` (prompt,
completion, reasoning and cached tokens where the engine reports them), every tool call and its
truncated result. At the end, a tarball of `/work` and the grader output. Run IDs are random; the
model name is stored separately so that judges never see it.
