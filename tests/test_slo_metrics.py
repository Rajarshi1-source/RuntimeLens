"""Phase 7: each SLI has a metric that can fail, and nothing it needs is silently missing."""
import contextlib
import json
import pathlib
import re
import secrets
import time
import uuid

import httpx
import psycopg
import pytest
from psycopg.conninfo import make_conninfo

from control_plane.slo import SloGuard
from control_plane.store import SCHEMA, Conflict, Store
from runtimelens.agent import Agent
from runtimelens.spec import spec_hash, subject_ref
from tests.conftest import APP_DSN, OWNER_DSN, TARGET, wait_for
from tests.test_adaptive_polling import Plane, offer
from tests.test_end_to_end import World, buy
from tests.test_failure_drills import server

ROOT = pathlib.Path(__file__).resolve().parent.parent
needs_db = pytest.mark.skipif(not APP_DSN, reason="PostgreSQL not configured")


@pytest.fixture
def store():
    store = Store(APP_DSN)
    store.open()
    yield store
    store.close()


@pytest.fixture
def owner():
    with psycopg.connect(OWNER_DSN, autocommit=True) as conn:
        yield conn


class Api:
    """A control plane, and calls to it as each role."""

    def __init__(self, lab, spawn, **env):
        self.lab, self.cp = lab, spawn("control_plane.app:app", RL_DSN=APP_DSN, RL_PRINCIPALS=lab.principals_path, **env)

    def __call__(self, role, method, path, **options):
        return httpx.request(method, self.cp.url + path, headers={**self.lab.headers(role), "Content-Type": "application/json"}, trust_env=False, timeout=10, **options)

    def sync(self, boot_id, **states):
        targets = [{"target": TARGET, "fingerprint": self.lab.spec()["fingerprint"], "fields": {"cached_rev": {}, "active_rev": {}}}]
        return self("workload", "POST", "/v1/agent/sync", json={
            "boot_id": boot_id, "service": "checkout", "release": "v1", "python": "3.14", "targets": targets,
            "states": states, "counters": {}})

    def approved(self) -> str:
        spec = self.lab.spec()
        body = {k: spec[k] for k in ("service", "release", "target", "fingerprint", "event", "fields", "purpose")}
        made = self("investigator", "POST", "/v1/proposals", json={**body, "subject_ref": subject_ref("salt", "x")}).json()
        self("reviewer", "POST", f"/v1/probes/{made['probe_id']}/approval", json=self.lab.sign(made["spec"])).raise_for_status()
        return made["probe_id"]

    def metric(self, name) -> float:
        """0 for a series that does not exist yet."""
        text = httpx.get(self.cp.url + "/metrics", trust_env=False).text
        return next((float(line.rsplit(" ", 1)[1]) for line in text.splitlines() if line.rsplit(" ", 1)[0] == name), 0.0)


# -- 7.1 arm latency -------------------------------------------------------------------------------------
@needs_db
def test_arm_latency_counts_only_workers_that_were_there(lab, spawn):
    """A rolling restart is not slow arming, and a queue behind another probe is not either. Both are counted apart."""
    api, there, waited, late = Api(lab, spawn), *(str(uuid.uuid4()) for _ in range(3))
    api.sync(there)
    api.sync(waited)
    probe = api.approved()
    api.sync(waited, **{probe: "waiting:target_busy"})
    time.sleep(1.2)
    api.sync(late, **{probe: "armed"})
    assert api.metric("rl_arm_seconds_count") == 0
    api.sync(there, **{probe: "armed"})
    api.sync(there, **{probe: "armed"})                 # said twice, counted once
    api.sync(waited, **{probe: "armed"})
    assert api.metric("rl_arm_seconds_count") == 1
    assert 1.2 <= api.metric("rl_arm_seconds_sum") < 3
    assert api.metric('rl_arm_excluded_total{reason="started_later"}') == 1
    assert api.metric('rl_arm_excluded_total{reason="waited"}') == 1
    api.sync(there, **{probe: "withdrawn"})
    assert api.metric("rl_arm_seconds_count") == 1


def test_a_worker_says_armed_at_once(lab, monkeypatch, tmp_path):
    """The control plane measures when it hears about it. A poll later would add a second that nobody waited for."""
    monkeypatch.setenv("RL_KILL_FILE", str(tmp_path / "kill"))
    plane, agent = Plane(), Agent(lab.policy, "http://unused", "x")
    agent._call = plane
    plane.offers = [offer(lab)]
    agent.start()
    try:
        wait_for(lambda: len(plane.calls) >= 4, 5)
        first, *later = plane.gaps(3)
        assert first < 0.3 and min(later) > 0.7        # once, then the usual pace
        (tmp_path / "kill").touch()                    # nothing is sent now, so there is no hurry either
        wait_for(lambda: agent.engine.closed)
        checks, real = [], agent._sync_if_due
        agent._sync_if_due = lambda: checks.append(1) or real()
        time.sleep(1.5)
        assert len(checks) < 5
    finally:
        agent.stop()


@needs_db
def test_silent_workers_and_unguarded_probes_are_visible(lab, store, owner):
    """The histogram knows only workers that did arm. One that never answers must show somewhere."""
    body = {"service": "checkout", "release": "v1", "python": "3.14", "targets": [], "counters": {}, "states": {}}
    boots = [str(uuid.uuid4()) for _ in range(2)]
    for boot in boots:
        store.sync(lab.tenant, {**body, "boot_id": boot})
    spec = lab.spec()
    store.create(lab.tenant, spec, spec_hash(spec))
    store.approve(lab.tenant, spec["probe_id"], lab.sign(spec), None)
    seen = lambda: {k: store.gauges(lab.tenant)[k] for k in ("active", "unanswered", "unguarded")}
    assert seen() == {"active": 1, "unanswered": 0, "unguarded": 1}                # approved a moment ago
    store.sync(lab.tenant, {**body, "boot_id": boots[0], "states": {spec["probe_id"]: "refused:code_mismatch"}})
    owner.execute("UPDATE worker SET first_seen=now()-interval '1 minute' WHERE tenant_id=%s", (lab.tenant,))
    owner.execute("UPDATE probe SET approved_at=now()-interval '11 seconds', baseline_error_ratio=0 WHERE tenant_id=%s", (lab.tenant,))
    assert seen() == {"active": 1, "unanswered": 1, "unguarded": 0}                # a refusal is an answer
    store.sync(lab.tenant, {**body, "boot_id": str(uuid.uuid4())})                 # started later, so it owes none
    assert seen()["unanswered"] == 1


@needs_db
def test_the_newest_release_is_listed_first(lab, store, owner):
    """For 30 s after a rollout both releases are listed. `rl.py propose` takes the first, and the old one has no workers."""
    body = {"service": "checkout", "python": "3.14", "targets": [], "counters": {}, "states": {}}
    for age, release in ((20, "sha-2"), (1, "sha-9"), (10, "sha-1")):
        store.sync(lab.tenant, {**body, "release": release, "boot_id": str(uuid.uuid4())})
        owner.execute("UPDATE worker SET first_seen=now()-%s*interval '1 minute' WHERE tenant_id=%s AND release=%s", (age, lab.tenant, release))
    assert [t["release"] for t in store.targets(lab.tenant)] == ["sha-9", "sha-1", "sha-2"]


# -- 7.2 evidence latency --------------------------------------------------------------------------------
@needs_db
def test_evidence_latency_survives_bad_clocks_and_retries(lab, spawn):
    api, boot = Api(lab, spawn), str(uuid.uuid4())
    api.sync(boot)
    probe = api.approved()

    def upload(captured_at, event=None):
        event = event or str(uuid.uuid4())
        ids = {"probe_id": probe, "event_id": event, "boot_id": boot}
        slot = api("workload", "POST", "/v1/agent/permits", json=ids).json()["slot"]
        body = {**ids, "slot": slot, "trace_id": "a" * 32, "captured_at": captured_at, "values": {"cached_rev": 1, "active_rev": 2}}
        return api("workload", "POST", "/v1/agent/evidence", content=json.dumps(body)).status_code, event
    status, event = upload(now := time.time() - 2)
    assert status == 201
    assert upload(now, event)[0] == 201                # a retry after a lost reply
    assert api.metric("rl_evidence_seconds_count") == 1 and 2 <= api.metric("rl_evidence_seconds_sum") < 3
    assert upload(time.time() + 60)[0] == 201          # the worker's clock is ahead
    assert api.metric("rl_evidence_seconds_count") == 2 and 2 <= api.metric("rl_evidence_seconds_sum") < 3
    assert api.metric("rl_clock_skew_total") == 1
    assert upload(float("-inf"))[0] == 422             # one such value would spoil the sum for good
    assert api.metric("rl_evidence_seconds_count") == 2


@needs_db
def test_no_id_becomes_a_metric_label(lab, spawn):
    """Each value would be a new series, for ever."""
    world = World(lab, spawn)
    worker = world.worker()
    probe_id = world.arm()
    assert buy(worker.url, "user-7842", trace := "d" * 32) == 500
    event = wait_for(lambda: world.evidence(probe_id))[0]
    for url in (world.cps[0].url, worker.url):
        text = httpx.get(url + "/metrics", trust_env=False).text
        assert "_total" in text
        for private in (probe_id, event["event_id"], trace, "user-7842", subject_ref("salt", "user-7842"), "ravi", "asha"):
            assert private not in text


# -- 7.3 the first migration ----------------------------------------------------------------------------
@contextlib.contextmanager
def database(*files):
    """A database of its own, built from these SQL files. Gives its owner DSN and its service DSN."""
    name = "slo_" + secrets.token_hex(4)
    with psycopg.connect(OWNER_DSN, autocommit=True) as server_:
        server_.execute(f"CREATE DATABASE {name}")
        try:
            dsns = [make_conninfo(d, dbname=name) for d in (OWNER_DSN, APP_DSN)]
            for file in files:
                apply(dsns[0], file)
            yield dsns
        finally:
            server_.execute(f"DROP DATABASE {name} WITH (FORCE)")


def apply(dsn, file):
    with psycopg.connect(dsn, autocommit=True) as conn:
        conn.execute((ROOT / file).read_text(encoding="utf-8"))


def shape(dsn) -> list:
    """Columns, indexes, constraints, policies, functions and rights: whatever could differ between two installs."""
    queries = [
        "SELECT table_name, column_name, data_type, is_nullable, column_default FROM information_schema.columns WHERE table_schema='public'",
        "SELECT indexdef FROM pg_indexes WHERE schemaname='public'",
        "SELECT conrelid::regclass::text, pg_get_constraintdef(oid) FROM pg_constraint WHERE connamespace='public'::regnamespace",
        "SELECT tablename, policyname, qual, with_check FROM pg_policies",
        "SELECT oid::regclass::text, relrowsecurity, relforcerowsecurity, relacl::text FROM pg_class WHERE relnamespace='public'::regnamespace AND relkind='r'",
        "SELECT attrelid::regclass::text, attname, attacl::text FROM pg_attribute WHERE attacl IS NOT NULL AND attrelid::regclass::text !~ '^pg_|^information'",
        "SELECT oid::regprocedure::text, prosrc, proacl::text FROM pg_proc WHERE pronamespace='public'::regnamespace"]
    with psycopg.connect(dsn) as conn:
        return [sorted(map(repr, conn.execute(q).fetchall())) for q in queries] + [
            conn.execute("SELECT max(version) FROM schema_version").fetchone()]


NEW, OLD, EXPAND = "control_plane/schema.sql", "tests/schema_v1.sql", "control_plane/migrations/002_expand.sql"
MIGRATIONS = sorted(p.relative_to(ROOT).as_posix() for p in (ROOT / "control_plane/migrations").glob("*.sql"))
OLD_HEARTBEAT = """INSERT INTO worker (tenant_id,boot_id,service,release,python,targets,counters)
                   VALUES ('t',%s,'checkout','v1','3.14','[]','{}')"""


@needs_db
@pytest.mark.parametrize("version", [1, 2])
def test_an_upgraded_database_equals_a_new_one(version):
    with database(NEW) as new, database(f"tests/schema_v{version}.sql") as old:
        with psycopg.connect(old[0], autocommit=True) as conn:
            conn.execute("INSERT INTO tenant VALUES ('t')")
            conn.execute(OLD_HEARTBEAT, (uuid.uuid4(),))
        for file in MIGRATIONS[version - 1:] * 2:      # a second run changes nothing
            apply(old[0], file)
        assert shape(old[0]) == shape(new[0])
        with psycopg.connect(old[1]) as conn:          # a replica of the old release, during the rollout
            conn.execute("SELECT set_config('rl.tenant', 't', true)")
            conn.execute(OLD_HEARTBEAT, (uuid.uuid4(),))
            assert conn.execute("SELECT count(*), count(first_seen) FROM worker").fetchone() == (2, 2)


def test_every_migration_gives_up_early_and_the_last_one_is_required():
    assert [int(pathlib.Path(m).name[:3]) for m in MIGRATIONS] == list(range(2, SCHEMA + 1))
    for file in MIGRATIONS:
        assert "\nBEGIN;\nSET LOCAL lock_timeout = '1s';" in (ROOT / file).read_text(encoding="utf-8"), file


@needs_db
def test_the_migration_gives_up_instead_of_blocking_every_poll():
    with database(OLD) as old, psycopg.connect(old[0]) as busy:
        busy.execute("SELECT * FROM worker")           # an open transaction. ALTER TABLE would queue, and all polls behind it
        started = time.monotonic()
        with pytest.raises(psycopg.errors.LockNotAvailable):
            apply(old[0], EXPAND)
        assert time.monotonic() - started < 3
        busy.rollback()
        with psycopg.connect(old[0]) as conn:
            assert conn.execute("SELECT to_regclass('schema_version')").fetchone() == (None,)      # all or nothing
        apply(old[0], EXPAND)


@needs_db
def test_a_replica_is_not_ready_before_the_migration(lab, spawn):
    with database(OLD) as old:
        cp = spawn("control_plane.app:app", RL_DSN=old[1], RL_PRINCIPALS=lab.principals_path)
        reply = httpx.get(cp.url + "/readyz", trust_env=False)
        assert reply.status_code == 503 and "control_plane/migrations" in reply.text
        assert httpx.get(cp.url + "/healthz", trust_env=False).status_code == 200
        for file in MIGRATIONS:
            assert httpx.get(cp.url + "/readyz", trust_env=False).status_code == 503
            apply(old[0], file)
        assert httpx.get(cp.url + "/readyz", trust_env=False).status_code == 200


# -- 7.4 to 7.6 alerts and the guard ----------------------------------------------------------------------
@needs_db
def test_the_guard_says_when_it_is_blind(lab, spawn):
    answer = {"body": b'{"data": {"result": []}}'}
    with server(lambda *_: (200, answer["body"])) as prometheus:
        api = Api(lab, spawn, RL_PROMETHEUS_URL=prometheus.url, RL_HOUSEKEEP_S="0.2")
        wait_for(lambda: api.metric("rl_slo_guard_up") == 1)       # it answers. No traffic is not blindness
        answer["body"] = b"<html>"
        wait_for(lambda: api.metric("rl_slo_guard_up") == 0)
        answer["body"] = b'{"data": {"result": []}}'
        wait_for(lambda: api.metric("rl_slo_guard_up") == 1)
    wait_for(lambda: api.metric("rl_slo_guard_up") == 0)           # gone
    text = httpx.get(Api(lab, spawn).cp.url + "/metrics", trust_env=False).text
    assert "\nrl_slo_guard_up 0.0\n" in text                       # never configured: also off, and it says so


def test_a_dead_prometheus_costs_one_timeout_per_pass():
    from control_plane.app import tidy
    asked = []

    class Shop:
        def tenants(self):
            return ["a", "b"]

        def housekeep(self, tenant):
            return {"active": [{"id": str(uuid.uuid4()), "service": f"{tenant}{i}", "baseline": 0.0} for i in range(3)], "audit_head": None}

        def gauges(self, _):
            return {}

    def hang(request, _):
        asked.append(request.path)
        time.sleep(2.5)
        return 200, b""
    with server(hang) as prometheus:
        started = time.monotonic()
        tidy(Shop(), SloGuard(prometheus.url))
        assert time.monotonic() - started < 3 and len(asked) == 1


def test_every_alert_has_a_test_and_a_runbook():
    rules, tests = ((ROOT / f).read_text(encoding="utf-8") for f in ("ops/rules.yml", "tests/rules_test.yml"))
    sections = {re.sub(r"[^a-z0-9 _-]", "", h.lower()).replace(" ", "-")
                for h in re.findall(r"^## (.+)$", (ROOT / "docs/RUNBOOKS.md").read_text(encoding="utf-8"), re.M)}
    alerts = re.findall(r"- alert: (\w+)", rules)
    links = re.findall(r"runbook: docs/RUNBOOKS\.md#([\w-]+)", rules)
    assert len(alerts) == len(links) >= 10 and set(links) <= sections
    fired = set(re.findall(r"alertname: (\w+)\n\s+exp_alerts:\n", tests))           # `exp_alerts: []` proves only silence
    assert fired == set(alerts)


def test_fleet_gauges_are_not_added_up_over_replicas():
    """Each replica exports the same numbers. sum() showed 4 workers where there were 2."""
    text = (ROOT / "ops/rules.yml").read_text(encoding="utf-8") + (ROOT / "ops/grafana/dashboards/runtimelens.json").read_text(encoding="utf-8")
    before = re.findall(r"(.{0,18})rl_fleet\{", text)
    assert before and all(b.endswith("max by (tenant) (") for b in before)


# -- 7.7 the audit chain at scale -------------------------------------------------------------------------
@pytest.fixture
def chain(lab, store):
    """Six entries, and the checkpoint an operator has from the log: the third."""
    with store.tx(lab.tenant) as conn:
        for i in range(6):
            store.audit(conn, lab.tenant, "test", f"entry{i + 1}")
        third = conn.execute("SELECT hash FROM audit WHERE tenant_id=%s AND seq=3", (lab.tenant,)).fetchone()["hash"]
    return 3, third


@needs_db
def test_verify_from_a_checkpoint(lab, store, owner, chain):
    check = lambda *point: store.verify_audit(lab.tenant, *point)
    full = check()
    assert full["intact"] and full["entries"] == 6
    assert check(*chain) == {"intact": True, "entries": 3, "head": full["head"]}
    assert check(6, full["head"])["entries"] == 0
    assert check(3, "f" * 64) == {"intact": False, "first_bad_seq": 3}
    assert check(9, "f" * 64) == {"intact": False, "first_bad_seq": 9}              # a checkpoint the chain never reached
    owner.execute("UPDATE audit SET canon=replace(canon,'entry5','entryX') WHERE tenant_id=%s AND seq=5", (lab.tenant,))
    assert check(*chain) == {"intact": False, "first_bad_seq": 5}
    owner.execute("UPDATE audit SET canon=replace(canon,'entryX','entry5') WHERE tenant_id=%s AND seq=5", (lab.tenant,))
    owner.execute("DELETE FROM audit WHERE tenant_id=%s AND seq=3", (lab.tenant,))
    assert check(*chain) == {"intact": False, "first_bad_seq": 3}                   # trimming removes all older entries, not one


@needs_db
def test_only_a_checkpoint_reveals_an_emptied_chain(lab, spawn, store, owner, chain):
    owner.execute("DELETE FROM audit WHERE tenant_id=%s", (lab.tenant,))
    owner.execute("DELETE FROM audit_head WHERE tenant_id=%s", (lab.tenant,))
    assert store.verify_audit(lab.tenant)["intact"]                                 # looks like a new tenant
    assert store.verify_audit(lab.tenant, *chain) == {"intact": False, "first_bad_seq": 3}
    api = Api(lab, spawn)
    ask = lambda **query: api("reviewer", "GET", "/v1/audit/verify", params=query)
    assert ask(seq=chain[0], hash=chain[1]).json() == {"intact": False, "first_bad_seq": 3}
    assert ask(seq=3).status_code == ask(hash=chain[1]).status_code == 422           # half a checkpoint would check nothing
    assert ask(seq=3, hash="xyz").status_code == 422


@needs_db
def test_history_is_trimmed_by_the_owner_only(lab, store, owner):
    old, recent, running = lab.spec(), lab.spec(), lab.spec()
    for spec in (old, recent, running):
        store.create(lab.tenant, spec, spec_hash(spec))
    store.approve(lab.tenant, old["probe_id"], lab.sign(old), None)
    slot_owner = str(uuid.uuid4())
    assert store.grant(lab.tenant, old["probe_id"], str(uuid.uuid4()), slot_owner) == 1
    store.sync(lab.tenant, {"boot_id": slot_owner, "service": "checkout", "release": "v1", "python": "3", "targets": [],
                            "counters": {}, "states": {old["probe_id"]: "armed"}})
    for spec in (old, recent):
        store.revoke(lab.tenant, spec["probe_id"], "ravi", "done")
    long_ago = "UPDATE probe SET expires_at=now()-interval '100 days' WHERE id=ANY(%s)"
    owner.execute(long_ago, ([uuid.UUID(old["probe_id"]), uuid.UUID(running["probe_id"])],))      # running: still pending
    owner.execute("UPDATE audit SET canon=jsonb_set(canon::jsonb,'{at}','1')::text WHERE tenant_id=%s AND seq<=2", (lab.tenant,))
    trim = "SELECT * FROM trim_history('90 days', '1 year') WHERE tenant=%s"
    with pytest.raises(psycopg.errors.InsufficientPrivilege), store.tx(lab.tenant) as conn:
        conn.execute(trim, (lab.tenant,))
    with pytest.raises(psycopg.errors.RaiseException):
        owner.execute("SELECT * FROM trim_history('0 days', '1 year')")
    seq2 = owner.execute("SELECT hash FROM audit WHERE tenant_id=%s AND seq=2", (lab.tenant,)).fetchone()[0]
    assert owner.execute(trim, (lab.tenant,)).fetchone() == (lab.tenant, 1, 2, f"2:{seq2}")
    assert {p["id"] for p in store.probes(lab.tenant)} == {recent["probe_id"], running["probe_id"]}
    assert not store.verify_audit(lab.tenant)["intact"]                             # the start is gone, so it must be given
    assert store.verify_audit(lab.tenant, 2, seq2)["intact"]
    with pytest.raises(Conflict):
        store.approve(lab.tenant, old["probe_id"], lab.sign(old), None)
    assert store.grant(lab.tenant, old["probe_id"], str(uuid.uuid4()), slot_owner) is None        # a trimmed slot is not a free one
