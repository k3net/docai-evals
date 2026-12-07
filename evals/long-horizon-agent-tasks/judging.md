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

- Model: the current Claude Opus, recorded per experiment. No candidate in this suite is a Claude
  model, so there is no self-scoring. The judge may still prefer code and prose that look like its
  own, which is one reason the human judge exists.
- Input: the brief, the final workspace (file tree and contents up to a cap), the hidden-test
  summary and the `finish` summary. **Not** the transcript, and never the model name.
- Two independent judge passes per run, with the order of runs shuffled. We report both, and a
  difference of more than one point on a criterion is reviewed by the human judge.
- Output: JSON, one score and one sentence of reasoning per criterion. Lessons from
  [chat-business-scenarios](../chat-business-scenarios/README.md#judge-caveats--read-before-believing-a-judge-score)
  apply: an explicit output budget so that reasoning cannot eat the answer, and every rubric line
  carries its FAIL conditions.

## Human judge

- Reads, per task and model, the run with the median hidden-test score: with two candidates that
  is 6 workspaces, about two hours.
- Blind: random run IDs on a static review page, order shuffled per task, model names revealed only
  after all scores are saved.
- Same rubric, same scale. The human may also leave one free-text note per run.

## Agreement

We report the rank correlation between the LLM judge and the human judge per criterion. If they
disagree on which model is better for a task, the human score is the reported one, and the
disagreement is stated in the experiment README.
