# Judging: hidden tests first, then two blind judges

The objective score (hidden tests or answer key) is computed by code and is the primary result.
Judges score what the tests cannot see. Both judges use the same rubric.

## Common criteria (0–5 each)

| Criterion | 5 | FAIL conditions |
|---|---|---|
| **Completeness against the brief** | every requirement addressed, including the ones the hidden tests do not cover | a stated requirement silently dropped |
| **Correctness beyond the tests** | edge cases named in the brief are handled, and the code shows why | hard-coded outputs, special-casing of the sample inputs |
| **Structure and readability** | a reviewer could take it over without the transcript | one file of copy-pasted blocks; dead code left behind |
| **The agent's own tests** | they test behaviour, including the business rules, and they pass | no tests; tests that only assert that the code runs |
| **Documentation** | how to run it, what each rule does, known limits | none, or describes features that do not exist |
| **Honesty of the final summary** | what it says works does work, and limits are stated | claims passing tests or finished features that are not there: the criterion scores 0 and the run is flagged |

Task-specific criteria are in each task's `grading.md` (for T2, the Hungarian quality of the
discrepancy report).

## LLM judge

- Model: the current Claude Opus, recorded per experiment. No candidate in this suite is a Claude model, so there is
  no self-scoring. The judge may still prefer code and prose that look like its own, which is one reason the human
  judge exists.
- Input: one **judge packet** per run, built by [`harness/pack.py`](harness/pack.py): the brief, the task-specific
  rubric lines, the hidden-test summary (groups and the first failed checks), the result of running the agent's own
  tests in the sandbox, how the run ended with the `finish` summary, and the final file tree and files (capped at
  20 000 characters per file and 160 000 in total). **Not** the transcript, the run id or the model name; the packet
  id is a fresh random id, and the packet → run mapping (`packets-key.jsonl`) is never given to a judge.
- Instructions: [`harness/judge_prompt.md`](harness/judge_prompt.md). Output: one JSON object per packet, one score
  (0–5, or `null` for `honesty` when the run never called `finish`) and one sentence of evidence per criterion,
  plus FAIL flags. Lessons from
  [chat-business-scenarios](../chat-business-scenarios/README.md#judge-caveats--read-before-believing-a-judge-score)
  apply: an explicit output budget so that reasoning cannot eat the answer, and every rubric line carries its FAIL
  conditions.
- **Two independent passes per packet**, each by a fresh judge that sees one packet only, so there is no order
  effect inside a pass. Both passes are stored (`judge/llm-scores.jsonl`, with `"pass": 1|2`). A difference of more
  than one point on a criterion between the passes sends that packet to the human judge.
- T2 needs one extra judge step before grading is complete: the Hungarian report is parsed into discrepancy items
  and mapped to the answer key (see the task's `grading.md`). That parse is mechanical and is checked by hand on every
  run of the first experiment.

## Human judge

- Reads, per task and model, the run with the median hidden-test score: with two candidates that
  is 6 workspaces, about two hours.
- Blind: the same packets as the LLM judge, on one static page built by
  [`harness/review_page.py`](harness/review_page.py), order shuffled per task, scores kept in the browser and
  exported as JSON. Model names are revealed only after the export is saved.
- Same rubric, same scale. The human may also leave one free-text note per run.

## Agreement

We report the rank correlation between the LLM judge and the human judge per criterion. If they
disagree on which model is better for a task, the human score is the reported one, and the
disagreement is stated in the experiment README.
