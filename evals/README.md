# Which model should write the hypotheses?

**If you are writing incidents, read only [INCIDENT_AUTHOR_BRIEF.md](INCIDENT_AUTHOR_BRIEF.md).** Stop here.

**Status, 26 December 2026.** The tools are Tested, with a stand-in for the model. The incidents and the comparison are Designed: nobody has written the incidents, and no model has been called.

| Folder | Holds |
| --- | --- |
| `heldout/` | One incident per file. At least 30, a third of them unanswerable, written by a person who has not read the prompt |
| `recordings/` | One saved model answer per file. CI replays them |

## 1. Check the incidents

```bash
python evals/check_heldout.py
```

Commit incidents and recordings **together**. As soon as either folder has a file, CI compares the models, and a missing recording is a failure.

## 2. Record, three runs per model

This costs money: 30 incidents x 3 runs is 90 calls per model. Check prices and deprecations that day. Set the key in your own terminal, never in a file.

```bash
export RL_LLM_BASE_URL=https://api.openai.com/v1
read -rs RL_LLM_API_KEY && export RL_LLM_API_KEY
python -m diagnosis.model_eval --record gpt-5.4-mini
python -m diagnosis.model_eval --record gpt-6-luna
```

If the provider fails, run the same command again. Read a few recordings before you commit them. The command exits 1 if one looks like a secret.

## 3. Compare

```bash
python -m diagnosis.model_eval --control gpt-5.4-mini --challenger gpt-6-luna --price gpt-5.4-mini=IN/OUT --price gpt-6-luna=IN/OUT
```

`IN/OUT` is dollars per million tokens.

| Exit code | Meaning |
| --- | --- |
| 0 | The challenger may replace the control |
| 1 | It may not. The reasons are printed. **Keep the table: a lost comparison is a result too.** Then name the control twice in `ci.yml`, or every pull request stays red |
| 2 | Cannot tell: no incidents, a missing recording, or the provider failed |

The challenger must name no more wrong causes, return no more malformed answers, resolve at least as many cases, never ask for a field outside the policy, and ask for no higher median exposure.

- `wrong_abstention` with `cause_listed`: the right idea was there, but a second one fitted as well.
- `unstable`: runs disagree. If that is more than the difference between the models, you need more incidents.
- Change one thing at a time: model, prompt or incidents. A new prompt needs a new `PROMPT_VERSION` and new recordings.

## 4. Shadow mode, two weeks

```bash
python rl.py propose user-7842 --shadow
python -m diagnosis.shadow .rl/shadow.jsonl
```

The first command files the same probe as without `--shadow`, then sends the source of the target function, the log line and the field names to the model. **Captured values are never sent.** The source is the one in your checkout, so check out the deployed release. The second command says whether two weeks passed without a refused answer, a field outside the policy or a doubled fallback rate.

## Known limits

- A hypothesis may say `x == None` and use a negative constant such as `-5`, since v0.2.9. `x is None`, `x < None` and `-x` are refused, and one such test makes the whole answer invalid, for any model.
- 30 incidents show large differences only.
