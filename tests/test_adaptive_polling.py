"""ADR-001. The first three tests are the acceptance tests from the starter kit. Only `gaps` became stricter."""
import time
import uuid

import psycopg
import pytest

from runtimelens.agent import Agent
from runtimelens.spec import spec_hash
from tests.conftest import APP_DSN, OWNER_DSN, wait_for


class Plane:
    """Stands in for the control plane and remembers when it was called."""

    def __init__(self):
        self.offers, self.calls = [], []

    def __call__(self, path, body):
        self.calls.append(time.monotonic())
        return 200, {"probes": list(self.offers)}

    def gaps(self, last):
        wait_for(lambda: len(self.calls) > last, 5)    # too few polls would look like short gaps
        recent = self.calls[-last - 1:]
        return [b - a for a, b in zip(recent, recent[1:])]


@pytest.fixture
def start(monkeypatch, tmp_path):
    monkeypatch.setenv("RL_KILL_FILE", str(tmp_path / "kill"))
    agents = []

    def go(policy, **options):
        plane, agent = Plane(), Agent(policy, "http://unused", "x", **options)
        agent._call = plane
        agents.append(agent)
        agent.start()
        return plane, agent
    yield go
    for agent in agents:
        agent.stop()


def offer(lab, **changes):
    spec = lab.spec(**changes)
    return {"spec": spec, "approval": lab.sign(spec)}


def test_slow_when_idle_fast_when_armed_slow_again(lab, start):
    plane, agent = start(lab.policy, interval_s=0.05, idle_interval_s=0.6)
    time.sleep(2)
    assert len(plane.calls) <= 6
    plane.offers = [offer(lab)]
    wait_for(lambda: agent.engine.probes, 2)
    time.sleep(0.6)
    assert max(plane.gaps(4)) < 0.2
    plane.offers = []                                  # revoked
    started = time.monotonic()
    wait_for(lambda: not agent.engine.probes, 1)
    assert time.monotonic() - started < 0.3
    time.sleep(0.8)
    before = len(plane.calls)
    time.sleep(1.5)
    assert len(plane.calls) - before <= 4


def test_a_waiting_probe_is_not_idle(lab, start):
    lab.policy.targets["not_loaded:function"] = {"fields": {"x": {}}}
    plane, agent = start(lab.policy, interval_s=0.05, idle_interval_s=0.6)
    plane.offers = [offer(lab, target="not_loaded:function", fields=["x"])]
    wait_for(lambda: agent.waiting, 2)
    time.sleep(0.5)
    assert max(plane.gaps(4)) < 0.2


def test_idle_interval_never_outlasts_the_lease(lab, start):
    lab.policy.lease_s = 1.0
    plane, _agent = start(lab.policy, interval_s=0.05, idle_interval_s=30)
    time.sleep(3)
    assert len(plane.calls) >= 4


def test_an_idle_fleet_polls_four_times_less_and_arms_inside_the_slo(lab, start):
    """Default settings. The target is 5 s from approval to armed, and an idle worker may only just have polled."""
    planes = [start(lab.policy)[0] for _ in range(50)]
    time.sleep(6)
    offered = time.monotonic()
    wait_for(lambda: all(p.calls[-1] > offered for p in planes), 8)
    waited = [next(c for c in p.calls if c > offered) - offered for p in planes]
    print(f"first poll after the approval: {min(waited):.1f} to {max(waited):.1f} s")
    assert max(waited) < 5
    assert max(sum(c < offered for c in p.calls) for p in planes) <= 3      # one a second would be about 6


def test_a_finished_probe_is_reported_at_the_fast_pace(lab, start):
    """After a revoke nothing is armed. Going idle before saying so would leave `armed` on the operator's screen."""
    plane, agent = start(lab.policy, interval_s=0.05, idle_interval_s=5)
    plane.offers = [item := offer(lab)]
    agent.next_sync = 0
    agent.escrow.put({"event_id": "wake", "probe_id": "none", "values": {}})        # do not wait for the idle poll
    wait_for(lambda: agent.engine.probes, 6)
    plane.offers = []
    wait_for(lambda: agent.reported.get(item["spec"]["probe_id"]) == "withdrawn", 1)


def test_stopping_does_not_wait_for_the_idle_poll(lab, start):
    """Otherwise a slower poll means a slower shutdown for the service."""
    plane, agent = start(lab.policy)
    wait_for(lambda: plane.calls)
    time.sleep(0.2)
    started = time.monotonic()
    agent.stop()
    assert time.monotonic() - started < 0.5 and not agent.is_alive()


# -- memory (task 5.4) -------------------------------------------------------------------------------
@pytest.fixture
def quiet(lab, monkeypatch):
    """An agent without its thread, and a wall clock the test can move."""
    agent, plane, clock, real = Agent(lab.policy, "http://unused", "x"), Plane(), {"ahead": 0}, time.time
    agent._call = plane
    monkeypatch.setattr(time, "time", lambda: real() + clock["ahead"])
    assert agent.engine.start()
    yield agent, plane, clock
    agent.engine.stop()


def test_a_finished_probe_is_forgotten_only_when_its_signature_is_useless(lab, quiet):
    agent, plane, clock = quiet
    item = offer(lab)                                  # signed for 60 s
    probe_id = item["spec"]["probe_id"]
    plane.offers = [item]
    agent._sync()
    assert probe_id in agent.engine.probes
    plane.offers = []
    agent._sync()
    agent._sync()
    for ahead in (0, 65):                              # still valid, then expired by less than a clock may jump
        clock["ahead"], plane.offers = ahead, []
        agent._sync()                                  # not offered, so only the clock decides whether to forget it
        plane.offers = [item]                          # a hostile control plane offers it again
        agent._sync()
        assert not agent.engine.probes and agent.engine.closed == {probe_id: "withdrawn"}
    plane.offers, clock["ahead"] = [], 1000
    agent._sync()
    assert agent.engine.closed == agent.reported == agent.expires == {}
    plane.offers = [item]
    agent._sync()
    assert not agent.engine.probes and agent.refused == {probe_id: "refused:approval_expired"}


def test_refusals_do_not_pile_up(lab, quiet):
    agent, plane, _ = quiet
    for _ in range(300):
        plane.offers = [{"spec": lab.spec(), "approval": {}}]
        agent._sync()
    plane.offers = []
    agent._sync()                                      # reports the last one
    assert len(agent.refused) + len(agent.reported) + len(agent.waiting) <= 2


# -- heartbeat (task 5.3) ----------------------------------------------------------------------------
@pytest.mark.skipif(not APP_DSN, reason="PostgreSQL not configured")
def test_a_poll_with_nothing_new_writes_nothing(lab):
    """xmax matters: ON CONFLICT DO UPDATE locks the row, which is a write, even when its WHERE says no."""
    from control_plane.store import Store
    store, spec = Store(APP_DSN), lab.spec()
    store.open()
    body = {"boot_id": str(uuid.uuid4()), "service": "checkout", "release": "v1", "python": "3.14", "targets": [],
            "counters": {}, "states": {}}
    with psycopg.connect(OWNER_DSN, autocommit=True) as owner:
        def poll(**changes):
            offers = store.sync(lab.tenant, {**body, **changes})
            return offers, owner.execute("SELECT xmin, xmax, ctid FROM worker WHERE boot_id=%s", (body["boot_id"],)).fetchone()
        try:
            _, first = poll()
            assert poll()[1] == first
            store.create(lab.tenant, spec, spec_hash(spec))
            store.approve(lab.tenant, spec["probe_id"], lab.sign(spec), None)
            offers, row = poll()
            assert row == first and offers[0]["spec"] == spec      # a new probe is still delivered at once
            _, counted = poll(counters={"captured": 1})
            assert counted != first
            owner.execute("UPDATE worker SET last_seen = now() - interval '16 seconds' WHERE boot_id=%s", (body["boot_id"],))
            poll(counters={"captured": 1})
            assert owner.execute("SELECT now() - last_seen < interval '5 seconds' FROM worker WHERE boot_id=%s",
                                 (body["boot_id"],)).fetchone()[0]
        finally:
            store.close()
