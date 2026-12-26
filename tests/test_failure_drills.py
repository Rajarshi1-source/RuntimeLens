"""Phase 4 drills: one part fails on purpose, and the customer's request must not notice.

Each drill has been seen failing on a broken version: benchmarks/results/failure-drills.txt.
"""
import contextlib
import json
import queue
import socket
import threading
import time
import urllib.error
import urllib.request
import uuid
from collections import Counter
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

import psycopg
import pytest

from control_plane.slo import SloGuard
from demo.checkout import ACTIVE_REV, CACHE, Order, User, calculate_discount
from runtimelens.agent import Agent
from runtimelens.spec import spec_hash, subject_ref
from tests.conftest import APP_DSN, OWNER_DSN, free_port, wait_for
from tests.test_end_to_end import World, buy

needs_db = pytest.mark.skipif(not APP_DSN, reason="PostgreSQL not configured")


@contextlib.contextmanager
def server(reply, port=0):
    """An HTTP server whose answers come from reply(path, body) -> (status, bytes)."""
    class Handler(BaseHTTPRequestHandler):
        def answer(self):
            body = self.rfile.read(int(self.headers.get("Content-Length") or 0))
            status, data = reply(self, body)
            with contextlib.suppress(OSError):         # the caller may have given up, or been killed
                self.send_response(status)
                self.send_header("Content-Length", str(len(data)))
                self.end_headers()
                self.wfile.write(data)
        do_GET = do_POST = answer

        def log_message(self, *_):
            pass
    http = ThreadingHTTPServer(("127.0.0.1", port), Handler)
    http.daemon_threads, http.url = True, f"http://127.0.0.1:{http.server_port}"
    threading.Thread(target=http.serve_forever, args=(0.05,), daemon=True).start()
    try:
        yield http
    finally:
        http.shutdown()
        http.server_close()


def checkout(engine, user="user-7842"):
    """The customer's call, and the result they must always get."""
    handle = engine.enter(subject_ref("salt", user), "a" * 32)
    try:
        return calculate_discount(User(user, "PREMIUM", "a@b.com"), Order(500, "INR"), CACHE, ACTIVE_REV)
    except ValueError:
        return "rejected"
    finally:
        engine.exit(handle)


# -- 4.1 ---------------------------------------------------------------------------------------------
def test_full_escrow_drops_the_snapshot_not_the_request(lab):
    agent = Agent(lab.policy, "http://unused", "x")    # never started, so nothing drains the queue
    agent.escrow = queue.Queue(maxsize=1)
    agent.engine.MIN_INTERVAL_S = 0                    # else this measures the rate limit
    assert agent.engine.start()
    try:
        assert agent.engine.arm(lab.spec(hit_cap=3), 60) is None
        started = time.monotonic()
        assert [checkout(agent.engine) for _ in range(3)] == ["rejected"] * 3
        assert time.monotonic() - started < 1          # dropped, not waited for
        counts = agent.engine.counts
        assert (counts["captured"], counts["escrow_dropped"]) == (1, 2)
        assert counts["rate_limited"] == counts["capture_errors"] == 0
    finally:
        agent.engine.stop()


# -- 4.2 ---------------------------------------------------------------------------------------------
@needs_db
def test_prometheus_down_leaves_the_probe_to_its_expiry(lab, spawn):
    """The guard needs a baseline first. Without one it returns early and this would prove nothing."""
    ratio, port = {"now": 0.1}, free_port()

    def prometheus(*_):
        return 200, json.dumps({"data": {"result": [{"value": [0, str(ratio["now"])]}]}}).encode()
    world = World(lab, spawn, RL_PROMETHEUS_URL=f"http://127.0.0.1:{port}")
    worker = world.worker()
    with server(prometheus, port):
        probe_id = world.arm(ttl_s=8)                  # an idle worker needs up to 5 s to pick it up
        assert world.probe(probe_id)["baseline_error_ratio"] == 0.1
    states = []                                        # Prometheus is gone from here on

    def finished():
        assert buy(worker.url, "guest") == 200
        states.append(world.probe(probe_id)["state"])
        return states[-1] != "active"
    started = time.monotonic()
    wait_for(finished, 12)
    assert set(states) == {"active", "expired"}        # never revoked
    assert time.monotonic() - started > 2              # several housekeeping passes at 0.5 s
    with server(prometheus, port):                     # the same guard does act when it can read
        probe_id = world.arm()
        ratio["now"] = 0.9
        wait_for(lambda: world.probe(probe_id)["state"] == "revoked")


@pytest.mark.parametrize("answer", [
    None, b"", b"not http at all\r\n\r\n", b"HTTP/1.1 502 Bad Gateway\r\nContent-Length: 0\r\n\r\n",
    b"HTTP/1.1 200 OK\r\nContent-Length: 500\r\n\r\n{}", b"HTTP/1.1 200 OK\r\nContent-Length: 4\r\n\r\nnull",
    b"HTTP/1.1 200 OK\r\nContent-Length: 6\r\n\r\n<html>"],
    ids=["refused", "closed", "not-http", "502", "cut-off", "null", "html"])
def test_a_broken_prometheus_is_no_reading(answer):
    """An approval asks for the baseline, so an exception here would block reviewers."""
    with socket.socket() as listener:
        listener.bind(("127.0.0.1", 0))

        def serve():
            with contextlib.suppress(OSError):
                while True:
                    conn, _ = listener.accept()
                    with conn:
                        conn.recv(4096)
                        conn.sendall(answer)
        if answer is not None:
            listener.listen()
            threading.Thread(target=serve, daemon=True).start()
        guard = SloGuard(url=f"http://127.0.0.1:{listener.getsockname()[1]}")
        assert guard.baseline("checkout") is None
        assert guard.regressed("checkout", 0.1) is False


# -- 4.3 ---------------------------------------------------------------------------------------------
@pytest.mark.parametrize("outage", [8, 12])
def test_a_fleet_returns_spread_out_and_inside_its_lease(lab, outage):
    """100 workers with default settings lose the control plane. The lease is 15 s, and both outages are shorter."""
    fleet = 100
    agents = [Agent(lab.policy, "http://unused", "x") for _ in range(fleet)]
    assert lab.policy.lease_s == 15 and agents[0].interval_s == 1
    accepted, refused, begin = {a.boot_id: [] for a in agents}, Counter(), time.monotonic() + 0.5
    lab.policy.targets["not_loaded:function"] = {"fields": {"x": {}}}
    spec = lab.spec(target="not_loaded:function", fields=["x"])    # waits for ever, so every worker has a lease to lose
    offers = {"probes": [{"spec": spec, "approval": lab.sign(spec)}]}

    def call(_path, body):
        now = time.monotonic() - begin
        if 0.5 < now < 0.5 + outage:
            refused[body["boot_id"]] += 1
            raise ConnectionRefusedError
        accepted[body["boot_id"]].append(now)
        return 200, offers
    for agent in agents:
        agent._call = call
    gate = threading.Barrier(fleet)

    def together(agent, run):
        gate.wait()
        time.sleep(max(0, begin - time.monotonic()))
        run()
    for agent in agents:
        agent.run = lambda a=agent, run=agent.run: together(a, run)
        agent.start()
    try:
        wait_for(lambda: all(t and t[-1] > outage for t in accepted.values()), 25)
    finally:
        for agent in agents:
            agent.stopping.set()
        for agent in agents:
            agent.stop()
    assert max(t[0] for t in accepted.values()) < 0.4   # they did start together
    back = [next(t for t in times if t > outage) for times in accepted.values()]
    away = [b - max(t for t in times if t < outage) for b, times in zip(back, accepted.values())]
    busiest = max(sum(b <= x < b + 0.1 for x in back) for b in back)
    print(f"away at most {max(away):.1f} s, past the lease {sum(a > 15 for a in away)}, "
          f"busiest 100 ms {busiest}, refused polls per worker at most {max(refused.values())}")
    assert max(away) < lab.policy.lease_s
    assert busiest <= fleet / 3
    assert max(refused.values()) <= outage * 0.6       # without backoff it would be about one a second


def test_backoff_stays_long_once_the_lease_is_gone(lab):
    """Trying hard to save a lease must not turn into hammering a control plane that stays down."""
    agent = Agent(lab.policy, "http://unused", "x")

    def call(*_):
        raise ConnectionRefusedError
    agent._call, agent.failures, agent.last_ok = call, 9, time.monotonic() - 60
    agent._sync_if_due()
    assert agent.next_sync - time.monotonic() > 5      # half the lease is 7.5 s, less jitter


# -- 4.4 ---------------------------------------------------------------------------------------------
@needs_db
def test_worker_killed_after_a_grant_burns_the_slot(lab, spawn):
    """The control plane cannot tell a dead worker from a slow one, so the slot is never handed out again."""
    world, uploading, over, permits = World(lab, spawn), threading.Event(), threading.Event(), []

    def proxy(request, body):
        if request.path.endswith("evidence"):
            uploading.set()
            over.wait(20)                              # never forwarded
            return 503, b"{}"
        if request.path.endswith("sync") and uploading.is_set():
            return 503, b"{}"                          # the second worker must not learn that the cap is used up
        forward = urllib.request.Request(world.cps[0].url + request.path, body, {
            k: request.headers[k] for k in ("Authorization", "Content-Type")})
        try:
            with urllib.request.urlopen(forward, timeout=5) as response:
                status, data = response.status, response.read()
        except urllib.error.HTTPError as error:
            status, data = error.code, error.read()
        if request.path.endswith("permits"):
            permits.append(status)
        return status, data
    with server(proxy) as middle:
        first, second = (spawn("demo.checkout:app", RL_MODE="sdk", RL_POLICY=lab.policy_path, RL_URL=middle.url,
                               RL_WORKLOAD_TOKEN=lab.tokens["workload"]) for _ in range(2))
        probe_id = world.arm(2, hit_cap=1)
        assert buy(first.url, "user-7842") == 500      # the customer's own error, unchanged
        assert uploading.wait(5)
        first.kill()                                   # not terminate(): no clean shutdown
        first.wait()
        assert buy(second.url, "user-7842") == 500 and buy(second.url, "guest") == 200
        wait_for(lambda: len(permits) == 2)
        over.set()
    assert permits == [201, 409]
    time.sleep(1.2)                                    # housekeeping passes, and must not return the slot
    row = world.probe(probe_id)
    assert (row["allocated"], row["state"]) == (1, "exhausted")
    assert world.evidence(probe_id) == []


# -- 4.5 ---------------------------------------------------------------------------------------------
def test_hung_uploads_do_not_starve_sync(lab):
    """Permits hang and the escrow is full, but polling works. The worker must keep its lease."""
    lab.policy.lease_s = 5
    lab.policy.max_overhead_ratio = 100                # a busy machine can trip the breaker. Then the worker is idle and has no lease
    spec, syncs, hang = lab.spec(), [], threading.Event()
    reply = json.dumps({"probes": [{"spec": spec, "approval": lab.sign(spec)}]}).encode()

    def control_plane(request, _body):
        if request.path.endswith("sync"):
            syncs.append(time.monotonic())
            return 200, reply
        hang.wait(20)
        return 503, b"{}"
    with server(control_plane) as cp:
        agent = Agent(lab.policy, cp.url, "x")
        agent.start()
        try:
            wait_for(lambda: spec["probe_id"] in agent.engine.probes)
            while not agent.escrow.full():
                agent._offer({"event_id": str(uuid.uuid4()), "probe_id": spec["probe_id"], "values": {}})
            stop = time.monotonic() + 10
            while time.monotonic() < stop:
                assert checkout(agent.engine) == "rejected"
                time.sleep(0.05)
            gaps = [b - a for a, b in zip(syncs, syncs[1:])]
            print(f"{len(syncs)} syncs, longest gap {max(gaps, default=10):.1f} s, closed {agent.engine.closed}")
            assert spec["probe_id"] in agent.engine.probes and not agent.engine.closed
            assert max(gaps) < lab.policy.lease_s
        finally:
            hang.set()
            agent.stop()


# -- 4.6 ---------------------------------------------------------------------------------------------
@pytest.fixture
def store():
    from control_plane.store import Store
    store = Store(APP_DSN)
    store.open()
    yield store
    store.close()


@needs_db
def test_one_bad_tenant_does_not_stop_housekeeping_for_the_next(lab, store):
    from control_plane.app import tidy
    bad, probes = "a" + uuid.uuid4().hex[:8], {}       # sorts before lab.tenant, so it is served first
    with psycopg.connect(OWNER_DSN) as owner:
        owner.execute("INSERT INTO tenant VALUES (%s)", (bad,))
        owner.commit()
        for tenant in (bad, lab.tenant):
            spec = lab.spec(tenant=tenant)
            probes[tenant] = spec["probe_id"]
            store.create(tenant, spec, spec_hash(spec))
            owner.execute("UPDATE probe SET expires_at = now() WHERE id = %s", (spec["probe_id"],))
        owner.commit()
        owner.execute("SELECT FROM probe WHERE id = %s FOR UPDATE", (probes[bad],))     # a real lock timeout
        tidy(store, SloGuard(url=""))
        assert store.probe(lab.tenant, probes[lab.tenant])["state"] == "expired"
        assert store.probe(bad, probes[bad])["state"] == "pending"
        owner.rollback()
    tidy(store, SloGuard(url=""))                      # and the bad tenant recovers by itself
    assert store.probe(bad, probes[bad])["state"] == "expired"


def test_a_dead_database_ends_the_housekeeping_pass():
    """Every tenant would wait 2 s for a connection. One is enough to know."""
    from psycopg_pool import PoolTimeout

    from control_plane.app import tidy
    asked = []

    class NoDatabase:
        def tenants(self):
            return ["a", "b", "c"]

        def housekeep(self, tenant):
            asked.append(tenant)
            raise PoolTimeout
    with pytest.raises(PoolTimeout):
        tidy(NoDatabase(), SloGuard(url=""))
    assert asked == ["a"]
