---
name: runtimelens-mlops-eval
description: Evaluate and gate the AI side of RuntimeLens, the production-debugging capstone, meaning diagnosis/evals.py, the CI quality gate, held-out incidents, and comparing or switching language models and prompts. Use for any RuntimeLens work on eval harnesses, choosing between GPT-5.4 mini, GPT-6 Luna or another model, recording and replaying model answers so CI needs no API key, prompt versions, wrong-cause and abstention metrics, regression thresholds, shadow mode, fallback rate, model cost, or adding a new synthetic fault family. Also use when the RuntimeLens eval gate fails in CI, when someone wants to quote its 200 out of 200 score, asks whether that score means anything, or asks which LLM the project should use. Trigger on "eval harness", "compare models" or "is GPT-5 right for this" whenever the RuntimeLens project is the subject. Pair with runtimelens-mcp-diagnosis for how hypotheses are written and judged, and runtimelens-platform-delivery for the CI job.
---

# RuntimeLens evals and model lifecycle

There are two different evaluations. Mixing them up is the easiest way to mislead an interviewer, or yourself.

| | Pipeline gate | Model evaluation |
| --- | --- | --- |
| Question | Did a code change break planning, capture or judging? | Does this model write useful hypotheses? |
| Where | `python -m diagnosis.evals`, runs in CI | `python -m diagnosis.model_eval`, since v0.2.8. CI runs it once incidents or recordings exist. Steps: `evals/README.md` |
| Cases | 200 generated, five fault families | Held out, written by someone who did not write the prompt |
| Model needed | None | Recorded answers, or a live key |
| A perfect score means | Nothing regressed | Look for leakage |

Source of truth: `diagnosis/evals.py`, `diagnosis/llm.py`, plan section 16.

## Pipeline gate

It runs the real demo function, captures its locals with the production capture code, plans, judges, and compares with the known cause. CI fails on **any** wrong cause, or below 95% correct.

- A **wrong cause** is worse than no answer. It sends an engineer to fix the wrong thing. That is why its limit is zero.
- **Abstaining is correct** when the cause is not listed or when two faults are present. 80 of the 200 cases check this.
- The fault generator and rule pack share an author, so 200/200 proves the pipeline works, not that it is clever. Say so before you are asked.

**When the gate fails,** read which family failed before touching a threshold. A drop in one family usually means a pack or capture change. A drop everywhere usually means the judge. Lowering the limit to go green removes the gate.

**Adding a fault family:** add the generator branch, its expected answer (`None` to abstain) and nothing else. Run it and look at the result *before* changing the pack, so you learn whether the pack already covered it.

## Choosing a model

Facts as of 23 December 2026. Recheck OpenAI's deprecations and pricing pages before quoting them.

| Model | Position |
| --- | --- |
| `gpt-5` | Shut down on 11 December 2026. Not an option |
| `gpt-5.4-mini` | Portfolio baseline, so it is the **control** |
| `gpt-6-luna` | **Challenger**: $0.10 / $0.50 per million tokens against $0.75 / $4.50 |

No model name goes in code. `RL_LLM_MODEL` and `RL_LLM_BASE_URL` select it, through the `HypothesisWriter` protocol. One investigation costs under a cent on either, so quality decides, not price.

**Switching rule.** The challenger replaces the control only if, on held-out cases with three runs each:

1. It names no more wrong causes than the control.
2. It resolves at least as many cases.
3. It never asks for a field outside the policy.
4. Its median exposure requested is not higher.

Change one thing at a time: model, or prompt, or cases. Otherwise you cannot say what helped.

## Rules for the harness

- **Score by behaviour, not wording.** A model may call the cause `outdated_policy`. Check that its test separates the true incident from look-alikes with other causes.
- **Record and replay.** CI replays saved answers keyed by model, prompt version and input. A missing recording is a failure, never a silent skip or a live call.
- **Keep held-out cases held out.** Never paste one into the prompt. If you tune on it, retire it.
- **Report counts,** with the number of cases and runs. "95%" of 12 cases is not a finding.
- **Report misses.** Keep the transcripts of failures.
- **An outage is not a bad answer.** A provider error or a damaged recording ends the run with exit code 2.
- **Judge with code.** The deterministic judge already exists, so do not add a model to grade a model.

## Lifecycle

| Stage | What happens | Move on when |
| --- | --- | --- |
| Draft | Prompt or model change in a branch, new recordings | The gate passes |
| Shadow | Runs beside the rule pack. Its output is logged, not shown | Two weeks with no unsafe output |
| Active | Shown to engineers, rule pack as fallback | |
| Rollback | Change one environment variable | Wrong cause reported, or fallback rate doubles |

Shadow is `rl.py propose USER --shadow`, and `python -m diagnosis.shadow` says whether two clean weeks have passed.

Watch the **fallback rate**: the share of `origin` values equal to `rules`. When a provider changes a model behind an alias, malformed output often rises first. Bump `PROMPT_VERSION` with any prompt edit, or old recordings will be replayed against the new prompt.

There is no training here, so no GPU, feature store or model registry. Say that plainly rather than adding tools to look like MLOps.

## Data rules

Prompts carry source, one log line and field names, never captured values. Do not turn real evidence into eval cases: it expires after an hour for a reason. Write synthetic incidents with the same shape. Treat recordings as reviewable files, and check them for secrets before committing.

> **Interview line.** "My eval scores 200 out of 200, and I'd be suspicious too. I wrote the faults and the rules. It's a regression gate; the held-out set is where a model can actually lose."

## Done when

The gate exits non-zero on a planted regression that you have seen fail, the comparison table shows counts for both models, and CI passes with no API key set.
