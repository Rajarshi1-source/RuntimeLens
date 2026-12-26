import http.server
import json
import threading

import pytest

from diagnosis.evals import run
from diagnosis.llm import OpenAICompatible, draft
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


@pytest.mark.parametrize("answer", [IndexError("choices is empty"), "[" * 200_000], ids=["no choices", "deep nesting"])
def test_no_answer_of_a_model_can_crash_the_fallback(answer):
    class Fake:
        def complete(self, system, user):
            if isinstance(answer, Exception):
                raise answer
            return answer
    assert draft(Fake(), "src", "log", list(ALLOWED), PACK)["hypotheses"] == PACK


@pytest.mark.parametrize("key,header", [("", None), ("k1", "Bearer k1")])
def test_a_local_model_needs_no_key(monkeypatch, key, header):
    """Over a real socket: "Bearer " with nothing after it never leaves the client, and looked like a bad model."""
    seen = []

    class Provider(http.server.BaseHTTPRequestHandler):
        def do_POST(self):
            seen.append(self.headers["Authorization"])
            self.rfile.read(int(self.headers["Content-Length"]))
            body = json.dumps({"choices": [{"message": {"content": json.dumps({"hypotheses": PACK})}}], "usage": {"prompt_tokens": 9}})
            self.send_response(200)
            self.end_headers()
            self.wfile.write(body.encode())

        def log_message(self, *_):
            pass
    with http.server.HTTPServer(("127.0.0.1", 0), Provider) as server:
        threading.Thread(target=server.handle_request, daemon=True).start()
        monkeypatch.setenv("RL_LLM_BASE_URL", f"http://127.0.0.1:{server.server_port}/")
        monkeypatch.setenv("RL_LLM_MODEL", "local")
        monkeypatch.setenv("RL_LLM_API_KEY", key)
        writer = OpenAICompatible()
        result = draft(writer, "src", "log", list(ALLOWED), [])
    assert result["origin"].startswith("model/"), result
    assert seen == [header] and writer.usage == {"prompt_tokens": 9}


def test_eval_gate():
    report = run(seed=7, per_family=20)
    assert report["planner"]["wrong_cause"] == 0
    assert report["planner"]["correct"] / report["cases"] >= 0.95
