"""Shadow mode logs what a model would have said. It may never change, delay for long or stop an investigation."""
import json
import pathlib
from types import SimpleNamespace

import httpx
import pytest

import rl
from diagnosis import shadow

ROOT = pathlib.Path(__file__).resolve().parents[1]

ALLOWED = {f: r["exposure"] for f, r in rl.FIELDS.items()}
GOOD = json.dumps({"hypotheses": [{"id": "old_rule", "claim": "", "tests": ["cached_rev < active_rev"]},
                                  {"id": "cap", "claim": "", "tests": ["discount > rule_cap and cached_rev == active_rev"]}]})


class Fake:
    def __init__(self, reply):
        self.reply = reply

    def complete(self, system, user):
        self.sent = user
        if isinstance(self.reply, Exception):
            raise self.reply
        return self.reply


def rows(path):
    return [json.loads(line) for line in path.read_text(encoding="utf-8").splitlines()]


def test_both_answers_are_logged_side_by_side(tmp_path):
    log, fake = tmp_path / "shadow.jsonl", Fake(GOOD)
    shadow.observe(fake, "m", "def f(): ...", "Invalid order price", ALLOWED, {"fields": ["discount"], "exposure": 2}, log)
    row = rows(log)[0]
    assert row["origin"].startswith("model/") and [h["id"] for h in row["hypotheses"]] == ["old_rule", "cap"]
    assert (row["fields"], row["exposure"]) == (["active_rev", "cached_rev", "discount", "rule_cap"], 5)
    assert row["rules"] == {"fields": ["discount"], "exposure": 2} and row["outside_policy"] == []
    assert set(json.loads(fake.sent)) == {"fields", "log_line", "source"}


@pytest.mark.parametrize("reply,reason", [("nonsense", "JSONDecodeError"), (httpx.ConnectTimeout("slow"), "ConnectTimeout"),
                                          (IndexError(), "IndexError"), ("[" * 200_000, "RecursionError")],
                         ids=["prose", "timeout", "no choices", "deep nesting"])
def test_a_bad_answer_is_logged_as_a_fallback(tmp_path, reply, reason):
    shadow.observe(Fake(reply), "m", "s", "l", ALLOWED, {}, tmp_path / "log")
    assert rows(tmp_path / "log")[0]["fallback_reason"] == reason


def test_a_failure_to_log_never_stops_the_investigation(tmp_path, capsys):
    shadow.observe(Fake(GOOD), "m", "s", "l", ALLOWED, {}, tmp_path)          # a folder, not a file
    assert "nothing logged" in capsys.readouterr().err


def entry(day, origin="model/hypotheses-v1", **more):
    return {"at": f"2027-01-{day:02}T10:00:00+00:00", "model": "m", "prompt": "hypotheses-v1", "origin": origin,
            "outside_policy": [], **more}


def test_two_clean_weeks_are_needed():
    assert shadow.reasons_to_wait([entry(1), entry(15)]) == []
    assert shadow.reasons_to_wait([entry(1), entry(14)]) == ["13 of 14 days"]
    assert "asked for fields outside the policy" in shadow.reasons_to_wait([entry(1), entry(8, outside_policy=["x"]), entry(15)])[0]
    assert "refused by the validator" in shadow.reasons_to_wait(
        [entry(1), entry(8, "rules", fallback_reason="BadHypothesis"), entry(15)])[0]


def test_a_doubled_fallback_rate_is_named():
    """A provider that changes a model behind its alias shows up here first."""
    down = dict(origin="rules", fallback_reason="JSONDecodeError")
    steady = [entry(d) for d in range(1, 8)] + [entry(8, **down)] + [entry(d) for d in range(9, 16)]
    assert shadow.reasons_to_wait([*steady, entry(16, **down)] + [entry(d) for d in (17, 18, 19, 20, 21)]) == []
    assert "fallback rate" in shadow.reasons_to_wait([*steady, *(entry(d, **down) for d in (16, 17, 18))] + [entry(20)])[0]


def test_report_from_the_command_line(tmp_path, capsys):
    log = tmp_path / "log"
    assert shadow.main([str(log)]) == 2
    log.write_text("\n".join([json.dumps(entry(1)), json.dumps(entry(15)), '{"cut off']))
    assert shadow.main([str(log)]) == 0
    out = capsys.readouterr().out
    assert "1 unreadable" in out and "| m | hypotheses-v1 |" in out
    log.write_text(json.dumps(entry(1)))
    assert shadow.main([str(log)]) == 1


def test_propose_files_the_same_probe_with_and_without_shadow(monkeypatch, tmp_path, capsys):
    filed = []
    item = {"fields": rl.FIELDS, "fingerprint": "f"}
    monkeypatch.setattr(rl, "HOME", str(tmp_path))
    monkeypatch.setattr(rl, "live_target", lambda: ({"service": "checkout", "release": "r"}, item))
    monkeypatch.setattr(rl, "load", lambda name: {"subject_salt": "s"})
    monkeypatch.setattr(rl, "call", lambda *a, json: filed.append(json) or {"probe_id": "p"})
    monkeypatch.chdir(ROOT)
    args = SimpleNamespace(user="u", also=[], ttl=60, hits=1, purpose="p", hypotheses="diagnosis/checkout_pack.json", log_line="x")
    rl.propose(SimpleNamespace(**vars(args), shadow=False))
    assert not (tmp_path / "shadow.jsonl").exists()
    for name in ("RL_LLM_MODEL", "RL_LLM_BASE_URL"):
        monkeypatch.delenv(name, raising=False)
    with pytest.raises(SystemExit, match="RL_LLM_"):   # said before anything is filed
        rl.propose(SimpleNamespace(**vars(args), shadow=True))
    assert len(filed) == 1
    monkeypatch.setenv("RL_LLM_MODEL", "m")
    monkeypatch.setenv("RL_LLM_BASE_URL", "http://unused")
    replies = [httpx.Response(200, request=httpx.Request("POST", "http://unused"), json={"choices": [{"message": {"content": GOOD}}]}),
               httpx.Response(503, request=httpx.Request("POST", "http://unused"))]
    monkeypatch.setattr("diagnosis.llm.httpx.post", lambda *a, **k: replies.pop(0))
    for _ in range(2):
        rl.propose(SimpleNamespace(**vars(args), shadow=True))
    good, down = rows(tmp_path / "shadow.jsonl")
    assert filed[0] == filed[1] == filed[2] and good["hypotheses"] and down["fallback_reason"] == "HTTPStatusError"
    assert "old_rule" not in capsys.readouterr().out   # logged, not shown


def test_the_model_reads_the_target_function():
    source = rl.source_of(rl.TARGET)
    assert source.startswith("def calculate_discount(") and "raise ValueError" in source and "app = FastAPI" not in source
