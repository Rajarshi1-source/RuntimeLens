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


class Slotted:
    __slots__ = ("total",)


def test_d08_one_unreadable_field_does_not_lose_the_rest():
    out = snapshot({"ok": 1, "cls": Slotted}, ["ok", "cls.total"], {"ok": {}, "cls.total": {}}, b"k")
    assert out["ok"] == 1 and "withheld" in out["cls.total"]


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
