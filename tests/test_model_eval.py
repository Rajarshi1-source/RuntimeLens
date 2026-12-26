"""The first part is from the eval skill, unchanged. It never calls a model."""
import json

import httpx
import pytest

from diagnosis.model_eval import MissingRecording, ProviderFailed, Recorded, main, may_replace, run, score, table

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


# -- from here on: what the first version of the harness did not notice ---------------------------
class Broken:
    def __init__(self, error):
        self.error, self.calls = error, 0

    def complete(self, system, user):
        self.calls += 1
        raise self.error


@pytest.mark.parametrize("error", [httpx.ConnectTimeout("slow"), IndexError("choices is empty"), KeyError("choices")])
def test_a_provider_failure_is_not_a_bad_answer(tmp_path, error):
    """Counted as "invalid", an outage would lose the comparison for a model that never answered."""
    with pytest.raises(ProviderFailed):
        run(Recorded("m", tmp_path, live=Broken(error)), [INCIDENT], 1)
    assert list(tmp_path.glob("*")) == []


def test_recording_again_asks_only_for_what_is_missing(tmp_path):
    first = run(Recorded("m", tmp_path, live=Fake(GOOD)), [INCIDENT], 2)
    broken = Broken(httpx.ConnectTimeout("slow"))
    assert run(Recorded("m", tmp_path, live=broken), [INCIDENT], 2) == first and broken.calls == 0
    with pytest.raises(ProviderFailed):
        run(Recorded("m", tmp_path, live=broken), [INCIDENT], 3)


@pytest.mark.parametrize("content", ["", '{"answer', "[]", "{}"])
def test_a_damaged_recording_is_missing_not_malformed(tmp_path, content):
    run(Recorded("m", tmp_path, live=Fake(GOOD)), [INCIDENT], 1)
    next(tmp_path.glob("*.json")).write_text(content)
    with pytest.raises(MissingRecording):
        run(Recorded("m", tmp_path), [INCIDENT], 1)


def test_asking_outside_the_policy_is_counted_and_refused(tmp_path):
    """The planner never captures such a field. The third switching rule still needs to know that it was asked for."""
    sneaky = json.dumps({"hypotheses": [{"id": "a", "claim": "", "tests": ["cached_rev < active_rev", "user.password == 1"]},
                                        {"id": "b", "claim": "", "tests": ["cached_rev == active_rev and discount > rule_cap"]}]})
    good, bad = (run(Recorded(n, tmp_path, live=Fake(a)), [INCIDENT], 1) for n, a in (("good", GOOD), ("bad", sneaky)))
    assert (good["outside_policy"], bad["outside_policy"], bad["correct"]) == (0, 1, 1)
    assert may_replace(good, bad) == ["asks for fields outside the policy"]


def test_the_report_has_what_the_plan_asks_for(tmp_path):
    """Rev 2, section 16.4: valid lists, true cause included, exposure, latency and cost."""
    class Counting(Fake):
        usage = {"prompt_tokens": 1000, "completion_tokens": 200}
    vague = {**INCIDENT, "id": "two", "log_line": "other", "locals": {**INCIDENT["locals"], "discount": 7}}
    report = run(Recorded("m", tmp_path, live=Counting(answers("cached_rev < active_rev", "discount > 1"))), [INCIDENT, vague], 1)
    assert report["wrong_abstention"] == report["cause_listed"] == 2          # it was on the list, but two explanations fitted
    assert (report["tokens_in"], report["tokens_out"]) == (2000, 400) and report["median_seconds"] >= 0
    page = table([report, report], {"m": (0.75, 4.50)})
    assert "$0.0033" in page and "| wrong_abstention | 2 | 2 |" in page
    assert "$" not in table([report, report], {})


def test_a_bill_with_a_gap_is_not_shown(tmp_path):
    run(Recorded("m", tmp_path, live=Fake(GOOD)), [INCIDENT], 1)                # this provider reports no tokens
    Fake.usage = {"prompt_tokens": 1000, "completion_tokens": 200}
    try:
        report = run(Recorded("m", tmp_path, live=Fake(GOOD)), [INCIDENT], 2)
    finally:
        del Fake.usage
    assert report["tokens_in"] is None and "$" not in table([report], {"m": (1, 1)})


def test_naming_a_cause_is_wrong_when_nobody_can_know_it():
    assert score(Fake(GOOD), {**INCIDENT, "answerable": False})["outcome"] == "wrong_cause"


def test_the_judge_sees_only_what_was_captured():
    """The second test of h0 is false here, but its field was too expensive to capture. The product would name h0, and h0 is flawed."""
    flawed = json.dumps({"hypotheses": [{"id": "h0", "claim": "", "tests": ["cached_rev < active_rev", "discount == 1"]},
                                        {"id": "h1", "claim": "", "tests": ["cached_rev == active_rev"]}]})
    assert score(Fake(flawed), INCIDENT)["outcome"] == "wrong_cause"


def test_runs_that_disagree_are_counted(tmp_path):
    class Moody(Fake):
        def complete(self, system, user):
            self.answer = GOOD if self.answer != GOOD else answers("discount > rule_cap")
            return self.answer
    assert run(Recorded("m", tmp_path, live=Moody("")), [INCIDENT], 3)["unstable"] == 1
    assert run(Recorded("n", tmp_path, live=Fake(GOOD)), [INCIDENT], 3)["unstable"] == 0


def test_the_prompt_never_gives_the_case_away():
    sent = []

    class Spy(Fake):
        def complete(self, system, user):
            sent.append(system + user)
            return self.answer
    score(Spy(GOOD), {**INCIDENT, "id": "stale-policy", "author": "Mira", "locals": {**INCIDENT["locals"], "hidden_flag": 1}})
    assert not any(word in sent[0] for word in ("stale-policy", "Mira", "hidden_flag", "750", "look_alikes", "answerable"))


def test_incidents_in_any_language_give_the_same_key(tmp_path):
    (tmp_path / "in").mkdir()
    (tmp_path / "in" / "a.json").write_bytes(json.dumps({**INCIDENT, "log_line": "Ung\u00fcltiger Preis \u20b9"}, ensure_ascii=False).encode())
    args = ["--incidents", str(tmp_path / "in"), "--recordings", str(tmp_path / "rec"), "--control", "m", "--challenger", "m"]
    run(Recorded("m", tmp_path / "rec", live=Fake(GOOD)), [{**INCIDENT, "log_line": "Ung\u00fcltiger Preis \u20b9"}], 3)
    assert main(args) == 0


def test_a_missing_recording_fails_without_a_key(tmp_path, monkeypatch, capsys):
    monkeypatch.delenv("RL_LLM_API_KEY", raising=False)
    monkeypatch.setattr(httpx, "post", lambda *a, **k: pytest.fail("called a model"))
    (tmp_path / "a.json").write_text(json.dumps(INCIDENT))
    assert main(["--incidents", str(tmp_path), "--recordings", str(tmp_path / "rec"), "--control", "a", "--challenger", "b"]) == 2
    assert "record it" in capsys.readouterr().err


def test_recording_from_the_command_line(tmp_path, monkeypatch, capsys):
    """A recording that looks like a secret must be read by a person before it is committed."""
    monkeypatch.setenv("RL_LLM_BASE_URL", "http://unused")
    monkeypatch.setenv("RL_LLM_MODEL", "restored afterwards")
    seen, answer = [], [GOOD]

    def post(url, **options):
        seen.append(options["json"]["model"])
        return httpx.Response(200, request=httpx.Request("POST", url), json={
            "choices": [{"message": {"content": answer[0]}}], "usage": {"prompt_tokens": 9, "completion_tokens": 3}})
    monkeypatch.setattr(httpx, "post", post)
    (tmp_path / "a.json").write_text(json.dumps(INCIDENT))
    args = ["--incidents", str(tmp_path), "--recordings", str(tmp_path / "rec"), "--runs", "2"]
    assert main([*args, "--record", "one"]) == 0 and seen == ["one", "one"]
    assert json.loads(next((tmp_path / "rec").glob("*")).read_text())["usage"] == {"prompt_tokens": 9, "completion_tokens": 3}
    answer[0] = GOOD.replace('"claim": ""', '"claim": "mail bob@example.com"', 1)
    assert main([*args, "--record", "two"]) == 1 and "looks like a secret" in capsys.readouterr().err
    with pytest.raises(SystemExit):
        main(args)                                     # neither a recording nor two models to compare
