"""Defects found in v0.2.1 on 25 December 2026. On CPython 3.14, 25 of these 28 cases fail on v0.2.1.

The other three are fingerprint guards that pass before and after: integer sets, hash seeds, async."""
import asyncio
import os
import re
import subprocess
import sys
import textwrap
import time
import types
import uuid

import httpx
import pytest

from diagnosis.planner import BadHypothesis, judge
from runtimelens.capture import minimise, snapshot
from runtimelens.policy import fingerprint
from tests.conftest import APP_DSN

needs_db = pytest.mark.skipif(not APP_DSN, reason="no db")


def test_d01_huge_string_does_not_stall_the_request():
    text = "a" * 5_000_000
    started = time.perf_counter()
    assert "withheld" in minimise(text, "raw", b"k")
    took = time.perf_counter() - started
    print(f"raw scan of 5 MB took {took * 1000:.0f} ms")
    assert took < 0.005


def test_d01b_huge_string_hash():
    text = "a" * 50_000_000
    started = time.perf_counter()
    minimise(text, "hash", b"k")
    took = time.perf_counter() - started
    print(f"hash of 50 MB took {took * 1000:.0f} ms")
    assert took < 0.005


@pytest.mark.parametrize("value", [float("inf"), "nul\x00byte", "\ud800"], ids=["inf", "nul", "surrogate"])
@needs_db
def test_d02_awkward_scalar_is_stored_or_withheld(lab, spawn, value):
    """The slot must not be burned by a value PostgreSQL jsonb rejects."""
    from control_plane.store import Store
    from runtimelens.spec import spec_hash
    from runtimelens.agent import Agent
    cp = spawn("control_plane.app:app", RL_DSN=APP_DSN, RL_PRINCIPALS=lab.principals_path)
    store = Store(APP_DSN)
    store.open()
    try:
        spec = lab.spec(fields=["discount"])
        store.create(lab.tenant, spec, spec_hash(spec))
        store.approve(lab.tenant, spec["probe_id"], lab.sign(spec), None)
        agent = Agent(lab.policy, cp.url, lab.tokens["workload"])
        payload = snapshot({"discount": value}, ["discount"], {"discount": {}}, b"k")
        statuses = []
        real = agent._call
        agent._call = lambda p, b: statuses.append((p, (r := real(p, b))[0])) or r
        agent._commit({"event_id": str(uuid.uuid4()), "probe_id": spec["probe_id"], "trace_id": "a" * 32,
                       "captured_at": time.time(), "values": payload})
        metrics = httpx.get(cp.url + "/metrics", trust_env=False).text
        print("statuses", statuses, "| 5xx in metrics:", re.findall(r'rl_api_requests_total\{code="5.*', metrics))
        print("allocated", store.probe(lab.tenant, spec["probe_id"])["allocated"])
        assert len(store.evidence(lab.tenant, spec["probe_id"], "t")) == 1
    finally:
        store.close()


@needs_db
def test_d03_unhandled_500_counts_against_the_slo(lab, spawn):
    from control_plane.store import Store
    from runtimelens.spec import spec_hash
    cp = spawn("control_plane.app:app", RL_DSN=APP_DSN, RL_PRINCIPALS=lab.principals_path)
    store = Store(APP_DSN)
    store.open()
    try:
        spec = lab.spec(fields=["discount"])
        store.create(lab.tenant, spec, spec_hash(spec))
        store.approve(lab.tenant, spec["probe_id"], lab.sign(spec), None)
        e, b = str(uuid.uuid4()), str(uuid.uuid4())
        slot = store.grant(lab.tenant, spec["probe_id"], e, b)
        reply = httpx.post(cp.url + "/v1/agent/evidence", trust_env=False, headers=lab.headers("workload"), json={
            "probe_id": spec["probe_id"], "event_id": e, "boot_id": b, "slot": slot, "trace_id": "a" * 32,
            "captured_at": time.time(), "values": {"discount": "x\x00"}})
        metrics = httpx.get(cp.url + "/metrics", trust_env=False).text
        print("status", reply.status_code)
        assert reply.status_code != 500 or 'code="500"' in metrics
    finally:
        store.close()


def test_d04_kill_switch_stops_disclosure(lab, tmp_path, monkeypatch):
    from runtimelens.agent import Agent
    kill = tmp_path / "kill"
    monkeypatch.setenv("RL_KILL_FILE", str(kill))
    sent = []
    agent = Agent(lab.policy, "http://unused", "x", interval_s=0.05)

    def call(path, body):
        sent.append(path)
        return (200, {"probes": []}) if path.endswith("sync") else (201, {"slot": 1})
    agent._call = call
    kill.touch()                                       # operator has pulled the switch
    agent.escrow.put({"event_id": "e", "probe_id": "p", "values": {"discount": 1}})   # captured just before
    agent.start()
    time.sleep(0.6)
    agent.stop()
    print("calls while killed:", sent)
    assert "/v1/agent/evidence" not in sent
    assert agent.engine.counts["escrow_destroyed"] == 1


def compiled(body):
    space = {}
    exec(textwrap.dedent(body), space)                 # test source, not user input
    return space["f"].__code__


def test_d05_fingerprint_sees_nested_code():
    a = compiled("def f(x):\n    return list(map(lambda i: i + 1, x))\n")
    b = compiled("def f(x):\n    return list(map(lambda i: i * 9, x))\n")
    assert fingerprint(a) != fingerprint(b)


def test_d05b_fingerprint_sees_set_constants():
    a = compiled("def f(x):\n    return x in {1, 2}\n")
    b = compiled("def f(x):\n    return x in {7, 8}\n")
    assert fingerprint(a) != fingerprint(b)


def test_d05c_fingerprint_sees_moved_lines():
    a = compiled("def f(x):\n    y = x\n    return y\n")
    b = compiled("def f(x):\n    # comment\n    y = x\n    return y\n")
    assert fingerprint(a) != fingerprint(b)            # line_offset now points elsewhere


def test_d06_condition_without_fields_is_rejected():
    pack = [{"id": "always", "claim": "", "tests": ["1 == 1"]}, {"id": "stale", "claim": "", "tests": ["a != b"]}]
    try:
        verdict = judge(pack, [{"event_id": "e", "payload": {"a": 1, "b": 1}}])
    except BadHypothesis:
        return
    print(verdict["status"], verdict["supported"])
    assert verdict["supported"] != "always"


def test_d06b_bare_name_in_boolean():
    pack = [{"id": "h", "claim": "", "tests": ["flag and a != b"]}]
    try:
        verdict = judge(pack, [{"event_id": "e", "payload": {"flag": 0, "a": 1, "b": 2}}])
    except BadHypothesis:
        return
    print(verdict["status"])
    assert verdict["status"] != "supported"


def export(payload, tmp_path, monkeypatch, capsys):
    import rl
    monkeypatch.setattr(rl, "call", lambda *a, **k: [{"event_id": str(uuid.UUID(int=1)), "payload": payload}])
    rl.export_test(types.SimpleNamespace(probe="p"))
    return capsys.readouterr().out


BASE = {"order.total": 500, "order.currency": "INR", "cached_rev": 1, "active_rev": 2, "cached_currency": "INR", "discount": 750}


def test_d07_export_test_never_emits_code_from_evidence(tmp_path, monkeypatch, capsys):
    marker = tmp_path / "owned"
    evil = f"1, **(open({str(marker)!r}, 'w').close() or {{}})"
    out = export({**BASE, "cached_rev": evil}, tmp_path, monkeypatch, capsys)
    (tmp_path / "test_gen.py").write_text(out)
    subprocess.run([sys.executable, "-m", "pytest", "-q", "-p", "no:cacheprovider", str(tmp_path / "test_gen.py")], capture_output=True,
                   env={**os.environ, "PYTHONPATH": os.getcwd()})
    assert not marker.exists(), "captured text ran as code on the reviewer's machine"


def test_d07b_export_test_handles_decimal(tmp_path, monkeypatch, capsys):
    out = export({**BASE, "order.total": {"decimal": "500.00"}, "discount": {"decimal": "750.00"}}, tmp_path, monkeypatch, capsys)
    (tmp_path / "test_gen.py").write_text(out)
    done = subprocess.run([sys.executable, "-m", "pytest", "-q", "-p", "no:cacheprovider", str(tmp_path / "test_gen.py")], capture_output=True, text=True,
                          env={**os.environ, "PYTHONPATH": os.getcwd()})
    print(done.stdout[-600:])
    assert "Invalid order price" in done.stdout and "TypeError" not in done.stdout


class Slotted:
    __slots__ = ("total",)


def test_d08_one_unreadable_field_does_not_lose_the_rest():
    out = snapshot({"ok": 1, "cls": Slotted}, ["ok", "cls.total"], {"ok": {}, "cls.total": {}}, b"k")
    assert out["ok"] == 1 and "withheld" in out["cls.total"]


def test_d09_describe_targets_is_cheap(lab):
    from runtimelens.engine import Engine
    engine = Engine(lab.policy)
    started = time.perf_counter()
    for _ in range(200):
        engine.describe_targets()
    each = (time.perf_counter() - started) / 200 * 1e6
    print(f"describe_targets: {each:.0f} us per poll for one 9-line function")
    assert each < 20


def test_d10_k8s_checkout_has_the_salt():
    text = open("deploy/k8s/checkout.yaml").read()
    assert "RL_SUBJECT_SALT" in text, "log subject_ref is an HMAC with an empty key in Kubernetes"


def test_d13_non_ascii_subject_matches_between_cli_and_worker():
    from runtimelens.spec import subject_ref
    typed = subject_ref("salt", "jos\u00e9")
    from runtimelens.middleware import LensMiddleware
    seen = []

    class Table(dict):
        def __contains__(self, key):
            seen.append(key)
            return False
    engine = types.SimpleNamespace(policy=types.SimpleNamespace(subject_header="x-subject", subject_salt="salt"), probes={1: 1},
                                   by_subject=Table())

    async def app(*_):
        pass
    asyncio.run(LensMiddleware(app, engine)({"type": "http", "headers": [(b"x-subject", "jos\u00e9".encode())]}, None, None))
    assert seen == [typed]


def test_d14_slow_prometheus_does_not_stall_housekeeping(monkeypatch):
    """tidy() asks Prometheus twice per active probe, in series, each with a 2 s timeout."""
    from control_plane import app as cp
    from control_plane.slo import SloGuard
    import socket
    hole = socket.socket()
    hole.bind(("127.0.0.1", 0))
    hole.listen(50)                                    # accepts, never answers
    guard = SloGuard(url=f"http://127.0.0.1:{hole.getsockname()[1]}")

    class FakeStore:
        def tenants(self):
            return ["t"]

        def housekeep(self, _):
            return {"active": [{"id": str(i), "service": "s", "baseline": 0.1} for i in range(4)], "audit_head": None}

        def gauges(self, _):
            return {}
    started = time.perf_counter()
    cp.tidy(FakeStore(), guard)
    took = time.perf_counter() - started
    print(f"one housekeeping pass with 4 active probes: {took:.1f} s")
    assert took < 5


def test_d05d_fingerprint_sees_swapped_constants():
    a = compiled("def f():\n    low = 1000\n    high = 2000\n    return high - low\n")
    b = compiled("def f():\n    low = 2000\n    high = 1000\n    return high - low\n")
    assert fingerprint(a) != fingerprint(b)


def test_d05e_fingerprint_sees_a_changed_set_member():
    a = compiled("def f(x):\n    return x in {'a', 'b'}\n")
    b = compiled("def f(x):\n    return x in {'a', 'c'}\n")
    assert fingerprint(a) != fingerprint(b)


def test_d05f_fingerprint_is_stable_across_hash_seeds():
    code = "import runtimelens.policy as p; f = lambda x: x in {'a', 'b', 'c', 'd'}; print(p.fingerprint(f.__code__))"
    seen = {subprocess.run([sys.executable, "-c", code], capture_output=True, text=True, check=True,
                           env={**os.environ, "PYTHONHASHSEED": s, "PYTHONPATH": os.getcwd()}).stdout for s in ("1", "2", "3")}
    assert len(seen) == 1


def test_d03b_unhandled_error_log_has_no_values(caplog):
    """PostgreSQL quotes the failing row in its message, and that row holds captured values."""
    from control_plane import app as cp

    message = "Failing row contains (captured-value-1234)"

    async def broken(_request):
        raise ValueError(message)
    request = types.SimpleNamespace(scope={})
    reply = asyncio.run(cp.measure(request, broken))
    assert reply.status_code == 500
    assert "ValueError" in caplog.text and "in broken" in caplog.text      # still enough to find the bug
    assert "captured-value-1234" not in caplog.text


def test_d04b_kill_switch_between_permit_and_upload(lab, tmp_path, monkeypatch):
    from runtimelens.agent import Agent
    kill = tmp_path / "kill"
    monkeypatch.setenv("RL_KILL_FILE", str(kill))
    sent = []
    agent = Agent(lab.policy, "http://unused", "x")

    def call(path, _body):
        sent.append(path)
        kill.touch()                                   # pulled while the permit call was in flight
        return 201, {"slot": 1}
    agent._call = call
    agent._commit({"event_id": "e", "probe_id": "p", "values": {"discount": 1}})
    assert sent == ["/v1/agent/permits"]
    assert agent.engine.counts["escrow_destroyed"] == 1 and agent.engine.counts["disclosed"] == 0


@pytest.mark.parametrize("a, b", [
    ("def f(a, b): return a", "def f(a, *, b): return a"),
    ("def f(a, b): return a", "def f(a, b, /): return a"),
    ("def f(a): return a", "async def f(a): return a"),
], ids=["keyword_only", "positional_only", "async"])
def test_d05g_fingerprint_sees_the_signature(a, b):
    assert fingerprint(compiled(a)) != fingerprint(compiled(b))


def test_d05h_fingerprint_sees_the_exception_table():
    a = compiled("def f(x):\n    try:\n        return x\n    except ValueError:\n        return 0\n")
    assert a.co_exceptiontable
    b = a.replace(co_exceptiontable=b"")               # same bytecode, but the error is no longer caught
    assert fingerprint(a) != fingerprint(b)
