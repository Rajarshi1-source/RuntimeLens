# RuntimeLens eval harness

Contents: [Pipeline gate](#pipeline-gate) · [Model evaluation](#model-evaluation) · [Incident format](#incident-format) · [The harness](#the-harness) · [Tests](#tests) · [Recording](#recording) · [CI wiring](#ci-wiring) · [Reading results](#reading-results)

## Pipeline gate

Exists in v0.2 as `diagnosis/evals.py`.

| Family | Expected |
| --- | --- |
| `stale_cache`, `bad_rule`, `currency_mismatch` | That cause |
| `cause_not_on_the_list` | Abstain |
| `two_faults_at_once` | Abstain |

Seed 7, 40 cases each. Last result: 200 correct, 0 wrong causes, 80 abstentions, exposure 7 of 23. The baseline that always answers "stale cache" gets 40 right and 160 wrong.

Prove the gate works by breaking something once: make `judge` treat `UNKNOWN` as `False`, or delete a guard from `bad_rule`, and confirm a non-zero exit.

## Model evaluation

**The repository has a corrected version since v0.2.8: `diagnosis/model_eval.py`. Use that one.** The code below is the first version. It counts a provider outage as a bad answer and does not see fields outside the policy. See `docs/FIXES-v0.2.8.md`. It was run with a fake model; **no live model has been called.**

How a case is scored:

1. The model gets source, log line and field names, and returns hypotheses. `planner.load` validates them.
2. `planner.plan` chooses fields within the policy.
3. The incident's locals are projected onto those fields, so the judge sees only what would have been captured.
4. `planner.judge` names a surviving hypothesis or abstains.
5. That hypothesis is **correct** if its tests are true for this incident and false for every look-alike with a different cause.

Step 5 is what makes wording irrelevant.

## Incident format

One file per incident in `evals/heldout/`:

```json
{
  "id": "stale-policy-001",
  "author": "someone who has not read the prompt",
  "source": "def calculate_discount(user, order, cache, active_rev): ...",
  "log_line": "Invalid order price",
  "exposure": {"cached_rev": 1, "active_rev": 1, "discount": 2, "rule_cap": 1, "user.email": 9},
  "locals": {"cached_rev": 1, "active_rev": 2, "discount": 750, "rule_cap": 100, "user.email": {"hash": "aa"}},
  "look_alikes": [
    {"cached_rev": 2, "active_rev": 2, "discount": 750, "rule_cap": 100, "user.email": {"hash": "aa"}}
  ],
  "answerable": true
}
```

- `look_alikes` are other failures with the same symptom and a different cause. Without them, a hypothesis that merely restates the symptom would score as correct.
- Set `answerable` to false when the policy hides the deciding field. The right result is then to abstain.
- Aim for at least 30 incidents before comparing models, a third of them unanswerable.

## The harness

```python
# file: diagnosis/model_eval.py
"""Compare hypothesis writers on held-out incidents. CI replays recordings and never calls a model."""
import argparse
import hashlib
import json
import pathlib
import statistics
import sys

from .llm import PROMPT_VERSION, draft
from .planner import UNKNOWN, evaluate, judge, parse, plan


class MissingRecording(RuntimeError):
    """Not an httpx or value error, so llm.draft cannot mistake it for a bad answer and fall back."""


class Recorded:
    """Wraps a live writer to save answers, or replays saved ones when there is no live writer."""

    def __init__(self, model: str, folder: pathlib.Path, live=None):
        self.model, self.folder, self.live, self.run = model, folder, live, 0

    def complete(self, system: str, user: str) -> str:
        key = hashlib.sha256(json.dumps([self.model, PROMPT_VERSION, system, user, self.run]).encode()).hexdigest()
        path = self.folder / f"{key[:32]}.json"
        if self.live is None:
            if not path.exists():
                raise MissingRecording(f"{self.model} run {self.run}: record it before running the gate")
            return json.loads(path.read_text())["answer"]
        answer = self.live.complete(system, user)
        self.folder.mkdir(parents=True, exist_ok=True)
        path.write_text(json.dumps({"model": self.model, "prompt": PROMPT_VERSION, "run": self.run, "answer": answer}))
        return answer


def holds(tests: list[str], values: dict) -> bool | None:
    """True or False when the alternatives that can be evaluated agree, otherwise None."""
    seen = {r for r in (evaluate(parse(t), values) for t in tests) if r is not UNKNOWN}
    return seen.pop() if len(seen) == 1 else None


def score(writer, incident: dict) -> dict:
    result = draft(writer, incident["source"], incident["log_line"], list(incident["exposure"]), [])
    out = {"id": incident["id"], "outcome": "invalid", "exposure": None}
    if result["origin"] == "rules":                    # malformed answer; the product would fall back
        return out
    chosen = plan(result["hypotheses"], incident["exposure"])
    if chosen["status"] == "undecidable_under_policy":
        out["outcome"] = "wrong_abstention" if incident["answerable"] else "correct_abstention"
        return out
    out["exposure"] = chosen["exposure"]
    captured = {f: incident["locals"].get(f, {"withheld": "not_present"}) for f in chosen["fields"]}
    named = judge(result["hypotheses"], [{"event_id": incident["id"], "payload": captured}])["supported"]
    if named is None:
        out["outcome"] = "wrong_abstention" if incident["answerable"] else "correct_abstention"
        return out
    tests = next(h["tests"] for h in result["hypotheses"] if h["id"] == named)
    separates = holds(tests, incident["locals"]) is True and all(
        holds(tests, other) is False for other in incident["look_alikes"])
    out["outcome"] = "correct" if separates and incident["answerable"] else "wrong_cause"
    return out


def run(writer: Recorded, incidents: list[dict], runs: int) -> dict:
    rows = []
    for writer.run in range(runs):
        rows += [score(writer, i) | {"run": writer.run} for i in incidents]
    counts = {k: sum(r["outcome"] == k for r in rows) for k in
              ("correct", "correct_abstention", "wrong_abstention", "wrong_cause", "invalid")}
    exposures = [r["exposure"] for r in rows if r["exposure"] is not None]
    return {"model": writer.model, "prompt": PROMPT_VERSION, "incidents": len(incidents), "runs": runs, **counts,
            "median_exposure": statistics.median(exposures) if exposures else None,
            "misses": [r for r in rows if r["outcome"] in ("wrong_cause", "invalid", "wrong_abstention")]}


def may_replace(control: dict, challenger: dict) -> list[str]:
    """Reasons to refuse. An empty list means the challenger may replace the control."""
    reasons = []
    if challenger["wrong_cause"] > control["wrong_cause"]:
        reasons.append("names more wrong causes")
    if challenger["invalid"] > control["invalid"]:
        reasons.append("returns more malformed answers")
    good = [r["correct"] + r["correct_abstention"] for r in (control, challenger)]
    if good[1] < good[0]:
        reasons.append("resolves fewer cases")
    if None not in (control["median_exposure"], challenger["median_exposure"]) \
            and challenger["median_exposure"] > control["median_exposure"]:
        reasons.append("asks for more sensitive fields")
    return reasons


def main(argv=None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--incidents", type=pathlib.Path, default=pathlib.Path("evals/heldout"))
    parser.add_argument("--recordings", type=pathlib.Path, default=pathlib.Path("evals/recordings"))
    parser.add_argument("--control", required=True)
    parser.add_argument("--challenger", required=True)
    parser.add_argument("--runs", type=int, default=3)
    parser.add_argument("--record", metavar="MODEL", help="call this model now, using RL_LLM_BASE_URL and RL_LLM_API_KEY")
    args = parser.parse_args(argv)
    incidents = [json.loads(p.read_text()) for p in sorted(args.incidents.glob("*.json"))]
    if not incidents:
        print("no incidents found", file=sys.stderr)
        return 2
    if args.record:
        import os
        os.environ["RL_LLM_MODEL"] = args.record
        from .llm import OpenAICompatible
        report = run(Recorded(args.record, args.recordings, live=OpenAICompatible()), incidents, args.runs)
        print(json.dumps(report, indent=2))
        return 0
    reports = [run(Recorded(m, args.recordings), incidents, args.runs) for m in (args.control, args.challenger)]
    reasons = may_replace(*reports)
    print(json.dumps({"control": reports[0], "challenger": reports[1], "refuse_because": reasons}, indent=2))
    return 1 if reasons else 0


if __name__ == "__main__":
    sys.exit(main())
```

A field outside the policy never reaches a probe: `plan` treats a test that needs it as unusable, so asking for one shows up as an abstention, not a leak.

## Tests

```python
# file: tests/test_model_eval.py
import json

import pytest

from diagnosis.model_eval import MissingRecording, Recorded, main, may_replace, run, score

INCIDENT = {
    "id": "stale-001", "source": "def f(): ...", "log_line": "Invalid order price", "answerable": True,
    "exposure": {"cached_rev": 1, "active_rev": 1, "discount": 2, "rule_cap": 1, "user.email": 9},
    "locals": {"cached_rev": 1, "active_rev": 2, "discount": 750, "rule_cap": 100},
    "look_alikes": [{"cached_rev": 2, "active_rev": 2, "discount": 750, "rule_cap": 100}]}


def answers(*tests):
    return json.dumps({"hypotheses": [{"id": f"h{i}", "claim": "", "tests": [t]} for i, t in enumerate(tests)]})


class Fake:
    def __init__(self, answer):
        self.answer = answer

    def complete(self, system, user):
        assert "750" not in user                       # captured values are never sent
        return self.answer


GOOD = answers("cached_rev < active_rev", "cached_rev == active_rev and discount > rule_cap")


@pytest.mark.parametrize("answer,outcome", [
    (GOOD, "correct"),
    (answers("discount > rule_cap"), "wrong_cause"),   # restates the symptom: also true of the look-alike
    (answers("cached_rev == active_rev"), "wrong_abstention"),
    (answers("password == 1"), "wrong_abstention"),    # not in the policy
    ("I think it is the cache.", "invalid"),
    (answers("__import__('os').getcwd() == 1"), "invalid")])
def test_scoring(answer, outcome):
    assert score(Fake(answer), INCIDENT)["outcome"] == outcome


def test_abstaining_is_right_when_policy_hides_the_answer():
    hidden = {**INCIDENT, "answerable": False, "exposure": {"discount": 2, "rule_cap": 1}}
    assert score(Fake(GOOD), hidden)["outcome"] == "correct_abstention"


def test_replay_matches_recording_and_never_calls_out(tmp_path):
    live = run(Recorded("m", tmp_path, live=Fake(GOOD)), [INCIDENT], 3)
    assert run(Recorded("m", tmp_path), [INCIDENT], 3) == live and live["correct"] == 3
    with pytest.raises(MissingRecording):
        run(Recorded("other", tmp_path), [INCIDENT], 1)


def test_gate_exit_codes(tmp_path):
    (tmp_path / "in").mkdir()
    (tmp_path / "in" / "a.json").write_text(json.dumps(INCIDENT))
    for model, answer in {"good": GOOD, "bad": answers("discount > rule_cap")}.items():
        run(Recorded(model, tmp_path / "rec", live=Fake(answer)), [INCIDENT], 3)
    args = ["--incidents", str(tmp_path / "in"), "--recordings", str(tmp_path / "rec")]
    assert main([*args, "--control", "good", "--challenger", "good"]) == 0
    assert main([*args, "--control", "good", "--challenger", "bad"]) == 1
    assert main(["--incidents", str(tmp_path), "--control", "a", "--challenger", "b"]) == 2


def test_replacement_rule():
    base = {"wrong_cause": 0, "invalid": 0, "correct": 10, "correct_abstention": 5, "median_exposure": 4}
    assert may_replace(base, base) == []
    assert may_replace(base, {**base, "wrong_cause": 1, "correct": 12}) == ["names more wrong causes"]
    assert may_replace(base, {**base, "median_exposure": 9}) == ["asks for more sensitive fields"]
```

## Recording

```bash
export RL_LLM_BASE_URL=https://api.openai.com/v1 RL_LLM_API_KEY=...
python -m diagnosis.model_eval --record gpt-5.4-mini
python -m diagnosis.model_eval --record gpt-6-luna
```

This spends money: incidents × 3 runs × 2 models. Read a few recordings before committing them.

## CI wiring

Add to the `test` job, after the existing gate:

```yaml
- name: Model comparison from recordings
  if: hashFiles('evals/heldout/*.json', 'evals/recordings/*.json') != ''
  run: python evals/check_heldout.py && python -m diagnosis.model_eval --control gpt-5.4-mini --challenger gpt-6-luna
```

Model names live in the CI file and the recordings, not in application code. A prompt change alters the recording key, so CI fails with `MissingRecording` until someone records again. That is the reminder working.

## Reading results

| Pattern | Likely meaning |
| --- | --- |
| Many `wrong_cause` | Tests restate the symptom. Improve the prompt, not the judge |
| Many `wrong_abstention` | Hypotheses need fields the policy hides, or overlap so that two fit |
| Many `invalid` | Output format. Check structured output support for that endpoint |
| Runs disagree | Sampling noise is larger than the difference you want to measure. Add incidents |
| Everything correct | Too easy, or leaked. Ask someone else to write ten more |
