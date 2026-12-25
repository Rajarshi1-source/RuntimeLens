import json

import pytest

from diagnosis.evals import run
from diagnosis.llm import draft
from diagnosis.planner import BadHypothesis, judge, parse, plan

PACK = json.load(open("diagnosis/checkout_pack.json"))
ALLOWED = {"cached_rev": 1, "active_rev": 1, "cached_currency": 1, "order.currency": 1, "discount": 2, "rule_cap": 1,
           "final_price": 2, "order.total": 2, "user.tier": 3, "user.email": 9}


def row(**payload):
    return [{"event_id": "e1", "payload": payload}]


FULL = dict(cached_rev=2, active_rev=2, cached_currency="INR", discount=750, rule_cap=100, **{"order.currency": "INR"})


def test_plan_picks_the_cheaper_equivalent_test():
    h = [{"id": "a", "claim": "", "tests": ["user.email == order.total", "cached_rev != active_rev"]}]
    assert plan(h, ALLOWED)["fields"] == ["active_rev", "cached_rev"]


def test_plan_refuses_when_policy_hides_the_answer():
    allowed = {k: v for k, v in ALLOWED.items() if k != "cached_currency"}
    assert plan(PACK, allowed)["status"] == "undecidable_under_policy"


def test_same_symptom_different_causes():
    assert judge(PACK, row(**FULL))["supported"] == "bad_rule"
    assert judge(PACK, row(**{**FULL, "cached_rev": 1}))["supported"] == "stale_cache"
    assert judge(PACK, row(**{**FULL, "cached_currency": "USD"}))["supported"] == "currency_mismatch"


def test_abstains():
    assert judge(PACK, [])["status"] == "insufficient"
    assert judge(PACK, row(discount=750, rule_cap=100))["status"] == "insufficient"
    assert judge(PACK, row(**{**FULL, "cached_rev": {"withheld": "secret_pattern"}}))["status"] == "insufficient"
    assert judge(PACK, row(**{**FULL, "discount": 50}))["status"] == "none_fit"
    assert judge(PACK, row(**{**FULL, "cached_rev": 1, "cached_currency": "USD"}))["status"] == "ambiguous"


@pytest.mark.parametrize("evil", ["__import__('os').system('id') == 0", "a[0] == 1", "(lambda: 1)() == 1", "a", "",
                                  "f'{a}' == 1", "a if b else c", "a ** 99999 == 1", "a < b < c"])
def test_expressions_are_data_not_code(evil):
    with pytest.raises(BadHypothesis):
        parse(evil)


def test_model_output_is_validated_and_falls_back():
    class Fake:
        def __init__(self, reply):
            self.reply = reply

        def complete(self, system, user):
            return self.reply
    good = json.dumps({"hypotheses": PACK})
    assert draft(Fake(good), "src", "log", list(ALLOWED), [])["origin"].startswith("model/")
    for bad in ("not json", '{"hypotheses": []}', '{"hypotheses":[{"id":"x","claim":"","tests":["open(\'/etc\')==1"]}]}'):
        assert draft(Fake(bad), "src", "log", list(ALLOWED), PACK)["origin"] == "rules"


def test_eval_gate():
    report = run(seed=7, per_family=20)
    assert report["planner"]["wrong_cause"] == 0
    assert report["planner"]["correct"] / report["cases"] >= 0.95
