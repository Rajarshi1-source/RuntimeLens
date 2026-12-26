"""Tenant quota. The first three tests are the acceptance tests from the starter kit, unchanged."""
import threading
import uuid

import httpx
import psycopg
import pytest

from tests.conftest import APP_DSN, OWNER_DSN, TARGET, Lab

pytestmark = pytest.mark.skipif(not APP_DSN, reason="PostgreSQL not configured")
KEYS = ("service", "release", "target", "fingerprint", "event", "subject_ref", "fields", "purpose", "ttl_s", "hit_cap")


@pytest.fixture
def plane(lab, spawn):
    env = {"RL_DSN": APP_DSN, "RL_PRINCIPALS": lab.principals_path, "RL_MAX_OPEN_PROBES": "5", "RL_HOUSEKEEP_S": "600"}
    urls = [spawn("control_plane.app:app", **env).url for _ in range(2)]
    spec = lab.spec()
    httpx.post(urls[0] + "/v1/agent/sync", headers=lab.headers("workload"), trust_env=False, json={
        "boot_id": str(uuid.uuid4()), "service": "checkout", "release": "v1", "python": "3.14", "states": {},
        "counters": {}, "targets": [{"target": TARGET, "fingerprint": spec["fingerprint"],
                                     "fields": {f: {"exposure": 1} for f in spec["fields"]}}]}).raise_for_status()

    def propose(i=0):
        return httpx.post(urls[i % 2] + "/v1/proposals", json={k: spec[k] for k in KEYS}, timeout=20, trust_env=False,
                          headers=lab.headers("investigator"))
    propose.urls = urls
    return propose


def test_twenty_at_once_against_a_limit_of_five(plane):
    replies, barrier = [], threading.Barrier(20)

    def one(i):
        barrier.wait()
        replies.append(plane(i))
    threads = [threading.Thread(target=one, args=(i,)) for i in range(20)]
    [t.start() for t in threads]
    [t.join() for t in threads]
    codes = sorted(r.status_code for r in replies)
    assert codes == [201] * 5 + [429] * 15
    assert all("retry-after" in r.headers for r in replies if r.status_code == 429)


def test_a_second_proposal_waits_until_the_first_is_committed(lab):
    """The race above needs luck: without the lock it still passes now and then. This one does not."""
    from control_plane.store import QuotaExceeded, Store
    from runtimelens.spec import spec_hash
    store, inserted, commit, answers = Store(APP_DSN, max_open=1), threading.Event(), threading.Event(), []
    store.open()

    def file():
        spec = lab.spec()
        try:
            store.create(lab.tenant, spec, spec_hash(spec))
            answers.append("filed")
        except QuotaExceeded:
            answers.append("refused")

    def pause(*_, **__):                               # create() writes the audit entry last, before the commit
        if not inserted.is_set():
            inserted.set()
            commit.wait(5)
    store.audit = pause
    first, second = threading.Thread(target=file), threading.Thread(target=file)
    try:
        first.start()
        assert inserted.wait(5)
        second.start()
        second.join(0.3)
        assert answers == []                           # the second one may not count yet
        commit.set()
        first.join(5)
        second.join(5)
        assert sorted(answers) == ["filed", "refused"]
    finally:
        commit.set()
        store.close()


def test_finished_probes_free_the_quota(plane, lab):
    made = [plane().json()["probe_id"] for _ in range(5)]
    assert plane().status_code == 429
    httpx.post(f"{plane.urls[0]}/v1/probes/{made[0]}/revoke", json={}, headers=lab.headers("reviewer"), trust_env=False)
    assert plane().status_code == 201 and plane().status_code == 429
    with psycopg.connect(OWNER_DSN, autocommit=True) as conn:      # expired, but not yet tidied up
        conn.execute("UPDATE probe SET expires_at = now() WHERE tenant_id = %s AND id = %s", (lab.tenant, made[1]))
    assert plane().status_code == 201


def test_tenants_do_not_share_a_quota(plane, tmp_path):
    (tmp_path / "other").mkdir()
    other = Lab(tmp_path / "other")
    with psycopg.connect(OWNER_DSN, autocommit=True) as conn:
        conn.execute("INSERT INTO tenant VALUES (%s)", (other.tenant,))
        for _ in range(5):
            conn.execute("""INSERT INTO probe (tenant_id, id, service, release, spec, spec_sha256, requester, hit_cap,
                            expires_at) VALUES (%s, %s, 's', 'r', '{}', 'x', 'y', 3, now() + interval '1 hour')""",
                         (other.tenant, uuid.uuid4()))
    assert plane().status_code == 201


def test_the_answer_says_when_to_come_back(plane, lab):
    """The CLI and the MCP server show only the body, so the wait must be there too. An agent must not be told to
    revoke: the open probes may belong to its teammates."""
    for _ in range(5):
        assert plane().status_code == 201
    with psycopg.connect(OWNER_DSN, autocommit=True) as conn:
        conn.execute("""UPDATE probe SET expires_at = now() + interval '40 seconds' WHERE tenant_id = %s
                        AND id = (SELECT id FROM probe WHERE tenant_id = %s LIMIT 1)""", (lab.tenant, lab.tenant))
    reply = plane()
    wait = int(reply.headers["retry-after"])
    assert reply.status_code == 429 and 30 <= wait <= 40       # the first one to expire frees a place
    assert str(wait) in reply.json()["detail"] and "ask" in reply.json()["detail"]


def test_one_requester_cannot_file_all_day(lab, spawn):
    """A cap alone still allows 80 proposals an hour, because pending ones expire after 15 minutes."""
    from control_plane.store import QuotaExceeded, Store
    from runtimelens.spec import spec_hash
    store = Store(APP_DSN, max_open=2, per_hour=3)
    store.open()

    def file(who="ravi"):
        spec = lab.spec(requester=who)
        store.create(lab.tenant, spec, spec_hash(spec))
        store.revoke(lab.tenant, spec["probe_id"], who, "done")        # so the cap on open probes never applies
    try:
        for _ in range(3):
            file()
        with pytest.raises(QuotaExceeded) as caught:
            file()
        assert caught.value.limit == "hourly" and 3500 < caught.value.retry_s <= 3600
        file("someone-else")
        with psycopg.connect(OWNER_DSN, autocommit=True) as conn:
            conn.execute("UPDATE probe SET created_at = now() - interval '61 minutes' WHERE tenant_id = %s", (lab.tenant,))
        file()
    finally:
        store.close()


def test_refusals_are_counted_but_do_not_grow_the_audit_chain(plane, lab):
    for _ in range(5):
        plane()
    chain = lambda: httpx.get(plane.urls[0] + "/v1/audit/verify", headers=lab.headers("reviewer"), trust_env=False).json()
    before = chain()
    assert [plane().status_code for _ in range(3)] == [429] * 3
    assert chain() == before
    metrics = httpx.get(plane.urls[0] + "/metrics", trust_env=False).text
    assert f'rl_quota_refusals_total{{limit="open",tenant="{lab.tenant}"}} 3.0' in metrics


@pytest.mark.parametrize("name", ["RL_MAX_OPEN_PROBES", "RL_MAX_PROPOSALS_PER_HOUR"])
def test_a_limit_below_one_stops_the_server(lab, name):
    import os
    import subprocess
    import sys
    done = subprocess.run([sys.executable, "-c", "import control_plane.app"], capture_output=True, text=True,
                          env={**os.environ, name: "0"})
    assert done.returncode != 0 and name in done.stderr
