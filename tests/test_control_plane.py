"""Needs PostgreSQL. Set RL_TEST_OWNER_DSN and RL_TEST_APP_DSN (see README)."""
import threading
import time
import uuid

import httpx
import psycopg
import pytest
from psycopg.conninfo import make_conninfo

from control_plane.store import Conflict, EvidenceConflict, Store
from runtimelens.spec import spec_hash
from tests.conftest import APP_DSN, OWNER_DSN, TARGET, Lab, wait_for

pytestmark = pytest.mark.skipif(not APP_DSN, reason="PostgreSQL not configured")


@pytest.fixture
def store():
    store = Store(APP_DSN, max_size=20)
    store.open()
    yield store
    store.close()


def active(store, lab, **changes):
    spec = lab.spec(**changes)
    store.create(lab.tenant, spec, spec_hash(spec))
    store.approve(lab.tenant, spec["probe_id"], lab.sign(spec), None)
    return spec


def test_100_workers_race_for_3_slots(store, lab):
    """The guarded UPDATE must decide alone. The table constraints would stop a fourth slot too, but only by failing."""
    spec, results, errors, gate = active(store, lab), [], [], threading.Barrier(100)

    def worker():
        event, boot = str(uuid.uuid4()), str(uuid.uuid4())
        gate.wait()
        while True:
            try:
                results.append((store.grant(lab.tenant, spec["probe_id"], event, boot), event, boot))
                return
            except psycopg.OperationalError:           # pool or lock pressure: retry the same event
                time.sleep(0.05)
            except Exception as error:                 # UniqueViolation: two workers were promised one slot
                errors.append(type(error).__name__)
                return
    threads = [threading.Thread(target=worker) for _ in range(100)]
    [t.start() for t in threads]
    [t.join() for t in threads]
    granted = sorted(r for r in results if r[0])
    assert not errors
    assert [g[0] for g in granted] == [1, 2, 3] and len(results) == 100
    slot, event, boot = granted[0]                     # a lost reply is retried without burning a slot
    assert store.grant(lab.tenant, spec["probe_id"], event, boot) == slot
    assert store.grant(lab.tenant, spec["probe_id"], event, str(uuid.uuid4())) is None
    assert store.probe(lab.tenant, spec["probe_id"])["state"] == "exhausted"


def allocated(store, lab, spec):
    with store.tx(lab.tenant) as conn:
        return conn.execute("SELECT allocated FROM probe WHERE tenant_id=%s AND id=%s", (lab.tenant, spec["probe_id"])).fetchone()["allocated"]


@pytest.mark.parametrize("hit_cap,other_probe", [(1, False), (3, False), (3, True)])
def test_one_event_asked_for_by_many_requests_gets_one_slot(store, lab, hit_cap, other_probe):
    """A worker that gives up waiting asks again while its first request still runs. That was a 500. No luck needed:
    the first transaction stays open until all the others wait for it."""
    first, event, boot, results = active(store, lab, hit_cap=hit_cap), str(uuid.uuid4()), str(uuid.uuid4()), []
    second, name = active(store, lab) if other_probe else first, "race-" + event[:8]
    others = Store(make_conninfo(APP_DSN, application_name=name), max_size=8)
    others.open()
    others.pool.resize(8, 8)
    others.pool.wait()

    def ask():
        try:
            results.append(others.grant(lab.tenant, second["probe_id"], event, boot))
        except Exception as error:
            results.append(type(error).__name__)
    threads = [threading.Thread(target=ask) for _ in range(8)]
    try:
        with psycopg.connect(OWNER_DSN, autocommit=True) as watch, store.tx(lab.tenant) as conn:
            assert conn.execute("SELECT grant_slot(%s,%s,%s,%s) AS s", (lab.tenant, first["probe_id"], event, boot)).fetchone()["s"] == 1
            [t.start() for t in threads]
            waiting = "SELECT count(*) FROM pg_stat_activity WHERE application_name=%s AND wait_event_type='Lock'"
            wait_for(lambda: watch.execute(waiting, (name,)).fetchone()[0] == 8, seconds=0.8)       # lock_timeout is 1 s
        [t.join() for t in threads]
    finally:
        others.close()
    assert results == [None if other_probe else 1] * 8                    # an event belongs to one probe
    assert allocated(store, lab, first) == 1 and allocated(store, lab, second) == (0 if other_probe else 1)


def evidence(spec, slot, event, boot, **changes):
    return {"probe_id": spec["probe_id"], "slot": slot, "event_id": event, "boot_id": boot, "trace_id": "a" * 32,
            "captured_at": time.time(), "values": {f: 1 for f in spec["fields"]}, **changes}


def test_evidence_needs_a_matching_permit(store, lab):
    spec, event, boot = active(store, lab), str(uuid.uuid4()), str(uuid.uuid4())
    assert not store.add_evidence(lab.tenant, evidence(spec, 1, event, boot), 60)
    slot = store.grant(lab.tenant, spec["probe_id"], event, boot)
    assert not store.add_evidence(lab.tenant, evidence(spec, slot, event, str(uuid.uuid4())), 60)
    assert not store.add_evidence(lab.tenant, evidence(spec, slot, event, boot, values={"user.email": 1}), 60)
    assert store.add_evidence(lab.tenant, evidence(spec, slot, event, boot), 60)
    assert store.add_evidence(lab.tenant, evidence(spec, slot, event, boot), 60)     # duplicate delivery
    assert len(store.evidence(lab.tenant, spec["probe_id"], "t")) == 1


@pytest.mark.parametrize("change", [{"values": {"cached_rev": 2, "active_rev": 1}}, {"trace_id": "b" * 32}])
def test_a_second_upload_with_other_content_is_recorded(store, lab, change):
    """The first copy stays. A different one means a bug or a tampered worker, and used to vanish without a word."""
    spec, event, boot = active(store, lab), str(uuid.uuid4()), str(uuid.uuid4())
    slot = store.grant(lab.tenant, spec["probe_id"], event, boot)
    first = evidence(spec, slot, event, boot)
    assert store.add_evidence(lab.tenant, first, 60)
    entries = store.verify_audit(lab.tenant)["entries"]
    for _ in range(3):
        with pytest.raises(EvidenceConflict):
            store.add_evidence(lab.tenant, {**first, **change}, 60)
    assert store.verify_audit(lab.tenant) == {**store.verify_audit(lab.tenant), "intact": True, "entries": entries + 1}
    assert {"state": "evidence_conflict", "count": 1} in store.probe(lab.tenant, spec["probe_id"])["workers"]
    with store.tx(lab.tenant) as conn:
        last = conn.execute("SELECT canon FROM audit WHERE tenant_id=%s ORDER BY seq DESC LIMIT 1", (lab.tenant,)).fetchone()
    assert '"evidence_conflict"' in last["canon"] and "cached_rev" not in last["canon"]      # names no value
    assert store.add_evidence(lab.tenant, first, 60)                                         # a true repeat is still fine
    assert store.evidence(lab.tenant, spec["probe_id"], "t")[0]["payload"] == first["values"]


@pytest.mark.parametrize("name,good", [("checkout", True), ("a-b_2", True), ("Checkout", False), ("", False), ("-a", False),
                                       ('x"} or vector(1) #', False), ("checkout\n", False), ("a" * 81, False)])
def test_service_names_are_plain(name, good):
    """The name is formatted into a Prometheus query."""
    from pydantic import ValidationError
    from control_plane.app import Proposal, Sync
    sync = {"boot_id": uuid.uuid4(), "release": "v1", "python": "3", "targets": [], "states": {}, "counters": {}}
    ask = {"release": "v1", "target": TARGET, "fingerprint": "a" * 64, "event": "raise", "subject_ref": "a" * 24,
           "fields": ["x"], "purpose": "unit test"}
    for model, body in ((Sync, sync), (Proposal, ask)):
        if good:
            assert model(service=name, **body).service == name
        else:
            with pytest.raises(ValidationError):
                model(service=name, **body)


def test_revoked_probe_grants_and_stores_nothing(store, lab):
    spec, event, boot = active(store, lab), str(uuid.uuid4()), str(uuid.uuid4())
    slot = store.grant(lab.tenant, spec["probe_id"], event, boot)
    store.revoke(lab.tenant, spec["probe_id"], "asha", "stop")
    assert store.grant(lab.tenant, spec["probe_id"], str(uuid.uuid4()), boot) is None
    assert not store.add_evidence(lab.tenant, evidence(spec, slot, event, boot), 60)
    with pytest.raises(Conflict):
        store.approve(lab.tenant, spec["probe_id"], lab.sign(spec), None)


def test_expiry_and_retention(store, lab):
    spec, event, boot = active(store, lab), str(uuid.uuid4()), str(uuid.uuid4())
    slot = store.grant(lab.tenant, spec["probe_id"], event, boot)
    store.add_evidence(lab.tenant, evidence(spec, slot, event, boot), 0)
    with store.tx(lab.tenant) as conn:
        conn.execute("UPDATE probe SET expires_at=now() WHERE tenant_id=%s", (lab.tenant,))
    result = store.housekeep(lab.tenant)
    assert (result["expired"], result["purged"]) == (1, 1)
    assert store.grant(lab.tenant, spec["probe_id"], str(uuid.uuid4()), boot) is None


def test_row_level_security_blocks_other_tenants(store, lab, tmp_path):
    (tmp_path / "b").mkdir()
    other, spec = Lab(tmp_path / "b"), active(store, lab)
    with store.tx(other.tenant) as conn:               # a forgotten WHERE clause still leaks nothing
        assert conn.execute("SELECT count(*) AS n FROM probe").fetchone()["n"] == 0
        with pytest.raises(psycopg.errors.InsufficientPrivilege):
            conn.execute("INSERT INTO audit VALUES (%s,1,'{}','','')", (lab.tenant,))
    with store.pool.connection() as conn:              # no tenant set, no rows
        assert conn.execute("SELECT count(*) AS n FROM probe").fetchone()["n"] == 0
    assert store.probe(other.tenant, spec["probe_id"]) is None


def test_audit_chain_detects_tampering(store, lab):
    active(store, lab)
    assert store.verify_audit(lab.tenant) == {**store.verify_audit(lab.tenant), "intact": True, "entries": 2}
    with store.tx(lab.tenant) as conn, pytest.raises(psycopg.errors.InsufficientPrivilege):
        conn.execute("UPDATE audit SET canon='{}'")    # the service role cannot
    with psycopg.connect(OWNER_DSN, autocommit=True) as conn:       # a DBA can, and it shows
        conn.execute("ALTER TABLE audit NO FORCE ROW LEVEL SECURITY")
        conn.execute("UPDATE audit SET canon=replace(canon,'ravi','eve') WHERE tenant_id=%s AND seq=1", (lab.tenant,))
        conn.execute("ALTER TABLE audit FORCE ROW LEVEL SECURITY")
    assert store.verify_audit(lab.tenant) == {"intact": False, "first_bad_seq": 1}


def test_api_roles_and_validation(lab, spawn):
    cp = spawn("control_plane.app:app", RL_DSN=APP_DSN, RL_PRINCIPALS=lab.principals_path)
    api = httpx.Client(base_url=cp.url, trust_env=False)
    agent, reviewer, workload = (lab.headers(r) for r in ("investigator", "reviewer", "workload"))
    spec = lab.spec()
    body = {k: spec[k] for k in ("service", "release", "target", "fingerprint", "event", "subject_ref", "fields",
                                 "purpose", "ttl_s", "hit_cap")}
    assert api.get("/v1/targets").status_code == 401
    assert api.post("/v1/proposals", json=body, headers=reviewer).status_code == 403
    assert api.post("/v1/proposals", json=body, headers=agent).status_code == 409           # no live worker yet
    sync = {"boot_id": str(uuid.uuid4()), "service": "checkout", "release": "v1", "python": "3.14", "states": {},
            "counters": {}, "targets": [{"target": TARGET, "fingerprint": spec["fingerprint"],
                                         "fields": {f: {"exposure": 1} for f in spec["fields"]}}]}
    assert api.post("/v1/agent/sync", json=sync, headers=agent).status_code == 403
    assert api.post("/v1/agent/sync", json=sync, headers=workload).json() == {"probes": []}
    assert api.post("/v1/proposals", json={**body, "fields": ["user.password"]}, headers=agent).status_code == 422
    assert api.post("/v1/proposals", json={**body, "extra": 1}, headers=agent).status_code == 422
    made = api.post("/v1/proposals", json=body, headers=agent).json()
    route = f"/v1/probes/{made['probe_id']}/approval"
    good = lab.sign(made["spec"])
    assert api.post(route, json=good, headers=agent).status_code == 403                     # agents cannot approve
    assert api.post(route, json=lab.sign({**made["spec"], "hit_cap": 5}), headers=reviewer).status_code == 422
    assert api.post("/v1/agent/sync", json=sync, headers=workload).json() == {"probes": []}  # still pending
    assert api.post(route, json=good, headers=reviewer).json() == {"state": "active"}
    assert api.post(route, json=good, headers=reviewer).status_code == 409                   # single use
    assert len(api.post("/v1/agent/sync", json=sync, headers=workload).json()["probes"]) == 1
    assert "rl_api_requests_total" in api.get("/metrics").text


def test_fails_closed_without_a_database(lab, spawn):
    cp = spawn("control_plane.app:app", RL_DSN="postgresql://rl_app@127.0.0.1:1/x", RL_PRINCIPALS=lab.principals_path)
    api = httpx.Client(base_url=cp.url, trust_env=False, timeout=10)
    assert api.get("/healthz").status_code == 200 and api.get("/readyz").status_code == 503
    assert api.get("/v1/targets", headers=lab.headers("reviewer")).status_code == 503
