"""Held-out incidents and recordings: is each file well formed, fair and safe to publish? Works with none, too."""
import json
import pathlib
import re

import pytest

from diagnosis.model_eval import score
from evals.check_heldout import main, problems
from runtimelens.capture import looks_secret

ROOT = pathlib.Path(__file__).resolve().parents[1]

BRIEF = (ROOT / "evals/INCIDENT_AUTHOR_BRIEF.md").read_text(encoding="utf-8")
CASE = json.loads(re.search(r"```json\n(.*?)```", BRIEF, re.S)[1])
OTHER = CASE["look_alikes"][0]


def test_the_example_in_the_brief_is_valid_and_can_be_solved():
    """Otherwise the author copies a broken case thirty times."""
    class Model:
        def __init__(self, *tests):
            self.tests = tests

        def complete(self, system, user):
            return json.dumps({"hypotheses": [{"id": f"h{i}", "claim": "", "tests": [t]} for i, t in enumerate(self.tests)]})
    assert problems(CASE, CASE["id"]) == []
    assert score(Model('unit != "g"', 'unit == "g" and grams > limit'), CASE)["outcome"] == "correct"
    assert score(Model("grams > limit"), CASE)["outcome"] == "wrong_cause"


@pytest.mark.parametrize("change,complaint", [
    ({"author": " "}, "author is empty"),
    ({"answerable": "yes"}, "true or false"),
    ({"source": "def f(:"}, "not valid Python"),
    ({"log_line": "Something else"}, "does not appear"),
    ({"log_line": ""}, "does not appear"),
    ({"source": CASE["source"] + "#" * 6000}, "longer than the model sees"),
    ({"exposure": {}}, "whole number"),
    ({"exposure": {**CASE["exposure"], "unit": -1}}, "whole number"),
    ({"exposure": {**CASE["exposure"], "colour": 1}}, "locals does not have"),
    ({"look_alikes": []}, "at least one look-alike"),
    ({"look_alikes": [{"grams": 1}]}, "same fields"),
    ({"look_alikes": [CASE["locals"]]}, "identical"),
    ({"locals": {**CASE["locals"], "unit": ["kg"]}}, "values must be"),
    ({"locals": {**CASE["locals"], "grams": float("nan")}}, "values must be"),
    ({"exposure": {"max grams": 1}, "locals": {"max grams": 1}, "look_alikes": [{"max grams": 2}]}, "not a name"),
    ({"answerable": False}, "already separate"),
    ({"look_alikes": [{**CASE["locals"], "customer_email": {"hash": "b2"}}]}, "policy hides")])
def test_an_unfair_or_broken_case_is_named(change, complaint):
    found = problems({**CASE, **change}, CASE["id"])
    assert any(complaint in reason for reason in found), found


def test_the_checker_wants_thirty_and_a_third_unanswerable(tmp_path, capsys):
    hidden = {**CASE, "answerable": False, "look_alikes": [{**CASE["locals"], "customer_email": {"hash": "b2"}}]}

    def fill(good, unanswerable):
        for i in range(good + unanswerable):
            (tmp_path / f"c{i}.json").write_text(json.dumps({**(CASE if i < good else hidden), "id": f"c{i}"}))
        return main(tmp_path)
    assert fill(19, 10) == 1 and "1 more" in capsys.readouterr().out
    assert fill(21, 9) == 1 and "third" in capsys.readouterr().out
    assert fill(20, 10) == 0
    (tmp_path / "c0.json").write_text("[1]")
    (tmp_path / "c1.json").write_text("{")
    assert main(tmp_path) == 1
    out = capsys.readouterr().out
    assert "c0.json: is not a JSON object" in out and "c1.json: cannot be read" in out


def test_nothing_that_looks_like_a_secret_is_committed():
    for path in (ROOT / "evals").rglob("*.json"):
        saved = json.loads(path.read_text(encoding="utf-8"))
        texts = [v for v in saved.values() if isinstance(v, str)] + [
            v for row in (saved.get("locals", {}), *saved.get("look_alikes", [])) for v in row.values() if isinstance(v, str)]
        assert not any(map(looks_secret, texts)), path.name


def test_ci_compares_from_recordings_and_holds_no_key():
    ci = (ROOT / ".github/workflows/ci.yml").read_text(encoding="utf-8")
    step = ci[ci.index("Model comparison from recordings"):].split("\n  telemetry:")[0]
    # Deleting the incidents must not switch the gate off while recordings are left.
    assert "hashFiles('evals/heldout/*.json', 'evals/recordings/*.json')" in step
    assert "check_heldout.py && python -m diagnosis.model_eval" in step and "RL_LLM" not in ci
