"""Bugs found in v0.2 after release. Each test fails on v0.2."""
import decimal
import threading
import time
import uuid

import psycopg
import pytest

from control_plane.store import Store
from diagnosis.planner import judge
from runtimelens.agent import Agent
from runtimelens.capture import minimise, snapshot
from tests.conftest import APP_DSN, OWNER_DSN

needs_database = pytest.mark.skipif(not APP_DSN, reason="PostgreSQL not configured")


@pytest.fixture
def store():
    store = Store(APP_DSN)
    store.open()
    yield store
    store.close()


@needs_database
def test_a_long_lived_worker_can_still_sync(lab, spawn):
    """v0.2 resent every finished probe on each poll and hit the API limit of 500, for ever."""
    cp = spawn("control_plane.app:app", RL_DSN=APP_DSN, RL_PRINCIPALS=lab.principals_path)
    agent = Agent(lab.policy, cp.url, lab.tokens["workload"])
    agent.engine.start()
    try:
        agent.engine.closed = {str(uuid.uuid4()): "expired" for _ in range(1200)}
        for _ in range(6):
            agent._sync()
        assert len(agent.reported) == 1200
        agent.engine.closed[(late := str(uuid.uuid4()))] = "expired"
        agent._sync()
        assert agent.reported[late] == "expired"
    finally:
        agent.engine.stop()


@needs_database
def test_audit_verification_during_writes(store, lab):
    """v0.2 read the head and the rows in two snapshots, so a concurrent append looked like tampering."""
    stop = threading.Event()

    def write():
        while not stop.is_set():
            with store.tx(lab.tenant) as conn:
                store.audit(conn, lab.tenant, "writer", "noop")
    writer = threading.Thread(target=write)
    writer.start()
    try:
        deadline = time.monotonic() + 3
        while time.monotonic() < deadline:
            assert store.verify_audit(lab.tenant)["intact"]
    finally:
        stop.set()
        writer.join()


@needs_database
@pytest.mark.parametrize("damage", ["DELETE FROM audit WHERE tenant_id=%(t)s AND seq=3",
                                    "DELETE FROM audit_head WHERE tenant_id=%(t)s",
                                    "DELETE FROM audit WHERE tenant_id=%(t)s"])
def test_missing_rows_are_detected(store, lab, damage):
    """v0.2 called a chain without its head intact."""
    assert store.verify_audit(lab.tenant) == {"intact": True, "entries": 0, "head": "0" * 64}
    with store.tx(lab.tenant) as conn:
        for _ in range(3):
            store.audit(conn, lab.tenant, "writer", "noop")
    assert store.verify_audit(lab.tenant)["intact"]
    with psycopg.connect(OWNER_DSN, autocommit=True) as conn:
        conn.execute(damage, {"t": lab.tenant})        # the owner here is a superuser, so RLS does not apply
    assert not store.verify_audit(lab.tenant)["intact"]


D = decimal.Decimal


def verdict(test, **values):
    payload = snapshot(values, list(values), {k: {} for k in values}, b"k")
    return judge([{"id": "h", "claim": "", "tests": [test]}], [{"event_id": "e", "payload": payload}])["status"]


@pytest.mark.parametrize("test,a,b,expected", [
    ("a > b", D("500"), D("90"), "supported"),         # v0.2 compared text and refuted the true cause
    ("a < b", D("500"), D("90"), "none_fit"),
    ("a - b > 100", D("500.00"), D("90.00"), "supported"),
    ("a == b", D("5.0"), D("5.00"), "supported"),
    ("a == b", D("500"), 500, "supported"),
    ("a == b", D("0.1"), 0.1, "supported"),
    ("a > b", "500", "90", "insufficient"),            # real text has no useful order
    ("a == b", "x", "x", "supported"),
    ("a > b", D("NaN"), D("1"), "insufficient")])
def test_amounts_are_compared_as_numbers(test, a, b, expected):
    assert verdict(test, a=a, b=b) == expected


def test_hashed_amounts_match_when_equal():
    assert minimise(D("5.0"), "hash", b"k") == minimise(D("5.00"), "hash", b"k")
    assert minimise(D("4111111111111111"), "raw", b"k") == {"withheld": "secret_pattern"}
