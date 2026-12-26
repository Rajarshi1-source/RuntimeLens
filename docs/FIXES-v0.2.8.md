# RuntimeLens v0.2.8

Phase 8 of the [detailed plan](../RuntimeLens_Detailed_Implementation_Plan.md): the tools to choose a model with evidence. **No live model has been called, and no held-out incident exists yet,** so there is no result to quote. Tests are in `tests/test_model_eval.py`, `tests/test_heldout.py` and `tests/test_shadow.py`.

## New

| What | Command |
| --- | --- |
| Compare two models from recordings, no key needed | `python -m diagnosis.model_eval --control A --challenger B` |
| Record a model. Costs money. An interrupted run continues where it stopped | `python -m diagnosis.model_eval --record MODEL` |
| Check incidents for format and fairness | `python evals/check_heldout.py` |
| Ask a model next to the rule pack. The answer is only logged | `python rl.py propose USER --shadow` |
| Two clean weeks yet? | `python -m diagnosis.shadow .rl/shadow.jsonl` |

How to use them: [evals/README.md](../evals/README.md).

## Fixed in the model adapter

| Area | Was | Now |
| --- | --- | --- |
| No API key set | The client sent `Bearer ` with nothing after it, which the HTTP library refuses. A local model could never answer, and it looked like a bad model | No header without a key |
| An answer with no choices, or nested very deeply | `draft` crashed | Falls back to the rules |

## Changed from the harness in the eval skill

| Area | Was | Now |
| --- | --- | --- |
| Provider timeout while recording | Counted as a malformed answer of the model | Recording stops with exit code 2. Saved answers are kept |
| Damaged recording | Counted as a malformed answer | Treated as missing |
| Fields outside the policy | Invisible: they only showed up as abstentions | Counted, and one is enough to refuse the challenger |
| True cause listed, latency, tokens, cost | Missing, although Rev 2 §16.4 asks for them | In the table. A cost appears only if you pass a price and no token count is missing |
| Runs that disagree | Not shown | `unstable`: the number of incidents with different outcomes |
| Incidents deleted | The CI step would be skipped | It still runs while recordings exist, and fails |

## Workbench

- **Break 3.7 works again.** Since v0.2.7 its test could no longer fail, because a new state is now reported within 0.1 s. It watches `test_a_waiting_probe_is_not_idle`, and that test was too short to see a slow poll. It now waits for enough polls.
- **Step 3.8, the tenant quota,** is part of the workbench. A new test shows a missing lock every time. The race test alone passes now and then without it.

No migration. The two services behave as in v0.2.7.
