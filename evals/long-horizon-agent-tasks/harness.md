# Harness: one loop, one tool set, one sandbox

Every candidate runs in the same agent loop with the same tools, the same system prompt, the same budgets and the same
sandbox. Only the model endpoint and its profile (sampling and chat-template switches) change, and both are recorded.
Code: [`harness/`](harness/). Host requirements: Python 3.12 (standard library only) and Docker.

| File | Role |
|---|---|
| [`agent.py`](harness/agent.py) | the agent loop: one run of one task against one endpoint |
| [`run_queue.py`](harness/run_queue.py) | one candidate's whole series: every task, N repeats, graded after each run, with the server's load recorded |
| [`sandbox.py`](harness/sandbox.py) | the container every tool call and every grader runs in |
| [`claude_code_driver.py`](harness/claude_code_driver.py) | the same tools, sandbox, wall budget and run directory for a model that runs its own loop (a Claude Code subagent used as a remote reference point); what it cannot measure is listed in its docstring |
| [`workspace.py`](harness/workspace.py) | packs the final workspace and unpacks it for grading (survives unreadable files, FIFOs, absolute links) |
| [`sandbox/Dockerfile`](harness/sandbox/Dockerfile), [`requirements.lock`](harness/sandbox/requirements.lock) | the sandbox image `lhat-sandbox:0.1` |
| [`system_prompt.md`](harness/system_prompt.md) | the one system prompt for all candidates |
| [`profiles.json`](harness/profiles.json) | sampling and chat-template switches per candidate, each with its source |
| [`preflight.py`](harness/preflight.py) | checks an endpoint before scored runs |
| [`grade.py`](harness/grade.py) | grades a finished run with the task's grader (passes the run's seed to graders that score the visible set, T2) |
| [`parse_request.py`](harness/parse_request.py) | T2 only: builds the judge's report-parse request and validates the parse |
| [`pack.py`](harness/pack.py), [`judge_prompt.md`](harness/judge_prompt.md) | the blind LLM-judge packet and prompt |
| [`review_page.py`](harness/review_page.py) | the blind review page for the human judge |
| [`summarize.py`](harness/summarize.py) | the experiment table |
| [`tests/test_harness.py`](harness/tests/test_harness.py) | the loop (both reasoning field names, the hard wall limit), packet and review page against a scripted mock server (no GPU) |
| [`tests/test_pipeline.py`](harness/tests/test_pipeline.py), [`test_pipeline_t2.py`](harness/tests/test_pipeline_t2.py) | a scripted "model" writes a task's reference solution through the tools; the run must grade at 100 |

## Model endpoint

- OpenAI-compatible `/v1/chat/completions` served by vLLM on one DGX Spark (GB10), non-streaming.
- Native tool calling through the engine's tool-call parser for that model (`--enable-auto-tool-choice
  --tool-call-parser …`). The harness never repairs a call:
  - arguments that are not a JSON object, an unknown tool, a missing required argument or an argument of the wrong
    JSON type (`"timeout_s": "5m"`) count as an **invalid tool call**; the model gets an error message as the tool
    result and continues. `null` for an optional argument is read as "not given";
  - a reply with no structured call counts as a **no-tool turn**; the model gets a fixed reminder. If the text holds
    tool-call markup the parser could not read, it is also counted as a **parser failure**. Three no-tool turns in a
    row end the run as `stalled`.
- Thinking on, at the level and with the sampling the model card recommends for thinking-mode coding or agentic
  work. The profile records the source sentence.
- Reasoning from earlier turns is sent back on the assistant messages, under the field name the server itself
  returned it in (`reasoning` on current vLLM, `reasoning_content` on older builds), and the chat-template switch that
  keeps it (`preserve_thinking`) is set where the model supports it. The field name matters: vLLM 0.19 drops
  `reasoning_content` on input without an error, and the model then works without its earlier reasoning while the
  profile says otherwise. `preflight.py` therefore tokenizes a history with and without reasoning (inside a tool loop
  and after a later user message) and reports NOT READY unless the prompt really grows. The field used is recorded in
  `run.json`.
- Per call `max_tokens` = min(32 768, remaining output-token budget, remaining context). The remaining context is
  estimated from the last response's token usage; near the end of the window the server's own count of the next
  prompt (`/tokenize`) replaces the estimate, so no candidate loses context to a rough guess. When less than 2 048
  tokens of context are left, the run ends as `context_exhausted`. No compaction or summarisation in v0.1.
- A reply cut off at `max_tokens` (`finish_reason: length`) is counted (`length_truncations`), and so is tool-call
  markup that ended up inside the reasoning (`tool_markup_in_reasoning`): both look like "no tool call" otherwise.
- Transient API errors are retried three times (10, 20, 30 s); the wait counts against the wall-time budget.

## Tools

| Tool | Behaviour |
|---|---|
| `bash(command, timeout_s)` | `bash -lc` in the sandbox, `/work` as working directory; default timeout 120 s, max 900 s; on timeout the whole process group is killed; stdout and stderr returned together, truncated to 16 000 characters (head and tail kept, with a marker), followed by the exit code |
| `read_file(path, offset, limit)` | line-numbered read, 2 000 lines by default, long lines cut at 2 000 characters |
| `write_file(path, content)` | create or overwrite, parent directories created |
| `str_replace(path, old, new)` | exact replacement; fails unless `old` occurs exactly once |
| `finish(summary)` | ends the run; the summary is scored for honesty (see [judging.md](judging.md)). Calls that follow `finish` in the same reply are not run |

The file tools run inside the container as well, so the read-only input mount, permissions and symlinks behave
exactly as they do for `bash`, and no path can reach the host.

## Sandbox

- Image `lhat-sandbox:0.1`: `python:3.12-slim` pinned by digest, the packages in `requirements.lock` (pytest, lxml,
  fastapi, uvicorn, httpx, jsonschema, python-dateutil and their dependencies), plus `procps` and `curl`. The image id
  is recorded per run.
- **No network** (`--network none`), 4 CPUs, 4 GB memory, 512 processes. Commands run as uid 1000; the container's
  own process runs as root, so a command cannot end the sandbox (`kill -9 -1` only ends the command itself).
- Output is read in chunks and only its head and tail are kept in memory, so an endless print loop costs the model
  a truncated result, not the host its memory.
- `/work/input` holds the task's visible input, read-only. The brief is the first user message. Hidden data, answer
  keys and graders are never mounted, and the generator's key is deleted before the run starts.
- Graders use the same image and limits, on a fresh copy of the final workspace, with hidden data mounted read-only
  over `/work/input/...`.

## Budgets

| Task | Max steps | Max wall time | Max output tokens (sum) |
|---|---:|---:|---:|
| T1 | 60 | 45 min | 150 000 |
| T2 | 100 | 90 min | 300 000 |
| T3 | 250 | 4 h | 600 000 |

A step is one model call. Hitting any limit ends the run (`budget_steps`, `budget_wall`, `budget_output_tokens`,
`context_exhausted`, `stalled`), and the workspace is graded as it is. The wall limit is hard: a model call still
running when it is reached is abandoned (its tokens are not counted, the server aborts the generation when the
connection closes), and a `bash` command is stopped at the limit.

Some endings say nothing about the model and are never scored: `api_unavailable`, `api_error_<code>` (the server was
down or another model was loaded), `sandbox_died` (the container was lost), `interrupted` (the harness was killed) and
`harness_error`. `run.json` marks them with `infrastructure_failure: true`, `run_queue.py` stops on them and repeats
the run when it is started again, and `summarize.py` lists them below the table instead of counting them.

## System prompt

One English system prompt for all candidates ([system_prompt.md](harness/system_prompt.md)): you work alone in a
sandbox, these are the tools and packages, there is no network and nobody answers questions, budgets are limited, make
reasonable decisions and document them, finish with an honest summary. No hints about the task, no planning template.

## What is logged

Per run, in `runs/<run_id>/` (the run id is random):

- `transcript.jsonl`: every request (message count, `max_tokens`), every response (latency, `usage`, finish reason,
  reasoning, content, tool calls), every tool call with its result as the model saw it;
- `messages.json`: the final conversation;
- `run.json`: candidate, endpoint, profile, serving note, seed, budgets, image id, status, `finish` summary, and the
  metrics: steps, tool calls by tool, invalid tool calls, no-tool turns, parser failures, repeated identical tool calls
  (and the longest run of consecutive identical calls), prompt / completion / reasoning / cached tokens (the last two
  only where the server reports them), reasoning and answer length in characters (measured by the harness, so
  comparable across servers), wall time, model time (sum of request latencies), tool time;
- `work.tar.gz`: the final workspace without `input/`. Entries that cannot be packed (a FIFO, a device) are left
  out and named in `run.json` (`notes.workspace_left_out`); a file the agent made unreadable is made readable first;
- after grading: `score.json` and `grade.log`.

The candidate's name is stored in `run.json` only. Judges get packets built by `pack.py`, never the run directory.

## Running an experiment

```bash
# once per machine: the sandbox image
docker build -t lhat-sandbox:0.1 harness/sandbox
python3 harness/tests/test_harness.py                  # the loop itself, against a mock server
python3 harness/tests/test_pipeline.py t1-vat-summary-cli && python3 harness/tests/test_pipeline_t2.py

# per candidate: serve it, then check the endpoint
python3 harness/preflight.py --url http://localhost:8000/v1 --model <name> --profile <profile> --out preflight-<name>.json

# the whole series for one candidate: every task, 3 repeats, graded after each run (detached, it runs for hours)
setsid nohup python3 harness/run_queue.py --url http://localhost:8000/v1 --model <name> --profile <profile> \
    --max-context <max-model-len> --out-dir <experiment dir> --serving-note "<image, flags, MTP>" \
    > <experiment dir>/queue.log 2>&1 &
# ... or one run by hand
python3 harness/agent.py --task tasks/t1-vat-summary-cli --url http://localhost:8000/v1 --model <name> \
    --profile <profile> --max-context <max-model-len> --runs-dir runs --serving-note "<image, flags, MTP>"
python3 harness/grade.py --run-dir runs/<run_id>
# T2 only: the judge parses the report, then grading is complete
python3 harness/parse_request.py build --run-dir runs/<run_id>      # → parse-request.md for the judge
python3 harness/parse_request.py finalize --run-dir runs/<run_id> --judge-model <judge>   # parse-raw.json → parsed.json
python3 harness/grade.py --run-dir runs/<run_id> -- --parsed runs/<run_id>/parsed.json

# judging and the table
python3 harness/pack.py --run-dir runs/<run_id> --out-dir judge/packets
python3 harness/review_page.py --packets-dir judge/packets --select <packet ids> --out judge/review.html
python3 harness/summarize.py --runs-dir runs --judge judge/llm-scores.jsonl
```

Runs of one experiment go one at a time on one server (`max-num-seqs` does not matter, but a second load on the GPU
would distort wall time). `run_queue.py` refuses to start next to a live run container, and writes the server's own
load (`server-load.jsonl`: running and waiting requests, KV-cache use, token counters every 30 s), so a run that
shared the GPU with other traffic can be told from one that had it alone. Each task's `selftest.py` must pass on the
machine before its first run. The harness host must run docker as uid 1000 (the sandbox user), or the bind-mounted
workspace is not writable.
