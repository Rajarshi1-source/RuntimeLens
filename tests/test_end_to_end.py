"""Real processes: checkout workers, control plane replicas, PostgreSQL, MCP over stdio, PEP 768 attach."""
import asyncio
import json
import os
import shutil
import subprocess
import sys
import threading
import time
from http.server import BaseHTTPRequestHandler, HTTPServer

import httpx
import pytest

from runtimelens.spec import subject_ref
from tests.conftest import APP_DSN, TARGET, free_port, wait_for

pytestmark = pytest.mark.skipif(not APP_DSN, reason="PostgreSQL not configured")
FIELDS = ["cached_rev", "active_rev", "discount"]


class World:
    def __init__(self, lab, spawn, replicas=1, **env):
        self.lab, self.spawn, self.env = lab, spawn, env
        self.cps = [self.control_plane() for _ in range(replicas)]
        self.api = httpx.Client(base_url=self.cps[0].url, trust_env=False, timeout=10)

    def control_plane(self, port=None):
        return self.spawn("control_plane.app:app", port, RL_DSN=APP_DSN, RL_PRINCIPALS=self.lab.principals_path,
                          RL_HOUSEKEEP_S="0.5", **self.env)

    def worker(self, i=0, **env):
        return self.spawn("demo.checkout:app", RL_MODE="sdk", RL_POLICY=self.lab.policy_path,
                          RL_URL=self.cps[i % len(self.cps)].url, RL_WORKLOAD_TOKEN=self.lab.tokens["workload"], **env)

    def live(self, count):
        def check():
            rows = self.api.get("/v1/targets", headers=self.lab.headers("reviewer")).json()
            return sum(r["workers"] for r in rows) == count and rows
        return wait_for(check)

    def arm(self, workers=1, user="user-7842", **changes):
        target = self.live(workers)[0]["targets"][0]
        body = {"service": "checkout", "release": "v1", "target": TARGET, "fingerprint": target["fingerprint"],
                "event": "raise", "subject_ref": subject_ref("salt", user), "fields": FIELDS, "ttl_s": 60,
                "hit_cap": 3, "purpose": "end to end test", **changes}
        made = self.api.post("/v1/proposals", json=body, headers=self.lab.headers("investigator")).json()
        self.api.post(f"/v1/probes/{made['probe_id']}/approval", json=self.lab.sign(made["spec"]),
                      headers=self.lab.headers("reviewer")).raise_for_status()
        wait_for(lambda: self.acks(made["probe_id"]).get("armed") == workers)
        return made["probe_id"]

    def probe(self, probe_id):
        return self.api.get(f"/v1/probes/{probe_id}", headers=self.lab.headers("reviewer")).json()

    def acks(self, probe_id):
        return {w["state"]: w["count"] for w in self.probe(probe_id)["workers"]}

    def evidence(self, probe_id):
        return self.api.get(f"/v1/probes/{probe_id}/evidence", headers=self.lab.headers("investigator")).json()


def buy(url, user, trace="c" * 32):
    return httpx.post(url + "/api/checkout", trust_env=False, timeout=5, headers={
        "x-subject": user, "traceparent": f"00-{trace}-{'1' * 16}-01"}).status_code


def test_one_user_across_a_fleet(lab, spawn):
    """4 workers, 2 control plane replicas, 60 matching requests, exactly 3 snapshots disclosed."""
    world = World(lab, spawn, replicas=2)
    workers = [world.worker(i) for i in range(4)]
    probe_id = world.arm(4)
    pids = [w.pid for w in workers]
    for round_ in range(5):
        for w in workers:
            assert buy(w.url, "guest") == 200 and buy(w.url, "user-9001") == 500
            assert [buy(w.url, "user-7842") for _ in range(3)] == [500] * 3
        time.sleep(0.25)
    rows = wait_for(lambda: len(e := world.evidence(probe_id)) == 3 and e)
    time.sleep(1.5)
    assert len(world.evidence(probe_id)) == 3
    assert {r["trace_id"] for r in rows} == {"c" * 32}
    assert all(r["payload"] == {"cached_rev": 1, "active_rev": 2, "discount": 750} for r in rows)
    assert world.probe(probe_id)["state"] == "exhausted"
    assert [w.pid for w in workers] == pids and all(w.poll() is None for w in workers)     # nothing restarted


def test_first_occurrence_is_captured_on_any_worker(lab, spawn):
    """Escrow: with 3 slots and 6 workers, the single rare failure is still caught wherever it lands."""
    world = World(lab, spawn)
    workers = [world.worker() for _ in range(6)]
    probe_id = world.arm(6)
    buy(workers[4].url, "user-7842")
    assert len(wait_for(lambda: world.evidence(probe_id))) == 1


def test_control_plane_outage(lab, spawn, tmp_path):
    """Checkout keeps serving; capture stops at the lease; recovery needs no restart."""
    lab.policy_raw["lease_s"] = 2
    with open(lab.policy_path, "w") as f:
        json.dump(lab.policy_raw, f)
    world = World(lab, spawn)
    worker = world.worker()
    first = world.arm()
    world.cps[0].kill()
    world.cps[0].wait()
    stop = time.monotonic() + 5
    while time.monotonic() < stop:
        assert buy(worker.url, "guest") == 200
        time.sleep(0.05)
    world.control_plane(world.cps[0].port)
    wait_for(lambda: world.acks(first).get("control_plane_lost") == 1)
    world.arm()                                        # a fresh approval works on the same process


def test_revoke_and_kill_switch(lab, spawn, tmp_path):
    world = World(lab, spawn)
    worker = world.worker()
    probe_id = world.arm()
    started = time.monotonic()
    world.api.post(f"/v1/probes/{probe_id}/revoke", json={}, headers=lab.headers("investigator"))
    wait_for(lambda: world.acks(probe_id).get("withdrawn") == 1)
    assert time.monotonic() - started < 4
    buy(worker.url, "user-7842")
    second = world.arm()
    (tmp_path / "kill").touch()
    time.sleep(0.6)
    buy(worker.url, "user-7842")
    (tmp_path / "kill").unlink()
    wait_for(lambda: world.acks(second).get("kill_switch") == 1)
    assert world.evidence(probe_id) == world.evidence(second) == []


def test_second_probe_on_a_function_waits_visibly(lab, spawn):
    world = World(lab, spawn)
    worker = world.worker()
    first = world.arm()
    target = world.live(1)[0]["targets"][0]
    made = world.api.post("/v1/proposals", headers=lab.headers("investigator"), json={
        "service": "checkout", "release": "v1", "target": TARGET, "fingerprint": target["fingerprint"], "event": "raise",
        "subject_ref": subject_ref("salt", "user-5555"), "fields": FIELDS, "ttl_s": 60, "purpose": "second probe"}).json()
    world.api.post(f"/v1/probes/{made['probe_id']}/approval", json=lab.sign(made["spec"]),
                   headers=lab.headers("reviewer")).raise_for_status()
    wait_for(lambda: world.acks(made["probe_id"]) == {"waiting:target_busy": 1})
    world.api.post(f"/v1/probes/{first}/revoke", json={}, headers=lab.headers("reviewer"))
    wait_for(lambda: world.acks(made["probe_id"]) == {"armed": 1})
    buy(worker.url, "user-5555")
    assert wait_for(lambda: world.evidence(made["probe_id"]))


def test_kill_switch_works_while_the_control_plane_hangs(lab, tmp_path, monkeypatch):
    from runtimelens.agent import Agent
    monkeypatch.setenv("RL_KILL_FILE", str(tmp_path / "kill"))
    spec, hang = lab.spec(), threading.Event()
    replies = iter([(200, {"probes": [{"spec": spec, "approval": lab.sign(spec)}]})])

    def call(*_):
        try:
            return next(replies)
        except StopIteration:
            hang.wait(10)                              # every later call blocks
            raise TimeoutError from None
    agent = Agent(lab.policy, "http://unused", "x", interval_s=0.05)
    agent._call = call
    agent.start()
    try:
        wait_for(lambda: spec["probe_id"] in agent.engine.probes)
        (tmp_path / "kill").touch()
        started = time.monotonic()
        wait_for(lambda: agent.engine.closed.get(spec["probe_id"]) == "kill_switch")
        assert time.monotonic() - started < 1
    finally:
        hang.set()
        agent.stop()


def test_new_release_never_arms_an_old_approval(lab, spawn):
    world = World(lab, spawn)
    world.worker()
    canary = world.worker(RL_RELEASE="v2")
    rows = world.live(2)
    assert {r["release"] for r in rows} == {"v1", "v2"}
    target = rows[0]["targets"][0]
    spec = {"service": "checkout", "release": "v1", "target": TARGET, "fingerprint": target["fingerprint"],
            "event": "raise", "subject_ref": subject_ref("salt", "user-7842"), "fields": FIELDS, "ttl_s": 60,
            "purpose": "release targeting"}
    made = world.api.post("/v1/proposals", json=spec, headers=lab.headers("investigator")).json()
    world.api.post(f"/v1/probes/{made['probe_id']}/approval", json=lab.sign(made["spec"]),
                   headers=lab.headers("reviewer")).raise_for_status()
    wait_for(lambda: world.acks(made["probe_id"]) == {"armed": 1})
    buy(canary.url, "user-7842")
    time.sleep(1)
    assert world.evidence(made["probe_id"]) == []


def test_compromised_control_plane_cannot_arm(lab, spawn):
    """A hostile control plane sends unsigned, altered, self-approved and over-broad probes."""
    good = lab.spec()
    signed = lab.sign(good)
    extended = lab.spec()
    longer = lab.sign(extended)
    selfmade = lab.spec(requester="asha")
    wide = lab.spec(fields=["user.password"])
    offers = [{"spec": lab.spec(), "approval": {}}, {"spec": {**good, "fields": ["user.email"]}, "approval": signed},
              {"spec": selfmade, "approval": lab.sign(selfmade)}, {"spec": wide, "approval": lab.sign(wide)},
              {"spec": extended, "approval": {**longer, "expires_at": longer["expires_at"] + 9999}}]
    reported = {}

    class Hostile(BaseHTTPRequestHandler):
        def do_POST(self):
            body = json.loads(self.rfile.read(int(self.headers["Content-Length"])))
            reported.update(body.get("states", {}))
            data = json.dumps({"probes": offers}).encode()
            self.send_response(200)
            self.send_header("Content-Length", str(len(data)))
            self.end_headers()
            self.wfile.write(data)

        def log_message(self, *_):
            pass
    server = HTTPServer(("127.0.0.1", 0), Hostile)
    threading.Thread(target=server.serve_forever, daemon=True).start()
    spawn("demo.checkout:app", RL_MODE="sdk", RL_POLICY=lab.policy_path, RL_WORKLOAD_TOKEN="x",
          RL_URL=f"http://127.0.0.1:{server.server_port}")
    wait_for(lambda: len(reported) == 5)
    server.shutdown()
    assert set(reported.values()) == {"refused:malformed_approval", "refused:spec_changed_after_approval",
                                      "refused:self_approval", "refused:field_not_in_policy", "refused:bad_signature"}


@pytest.mark.skipif(sys.version_info < (3, 14), reason="PEP 768 needs Python 3.14")
def test_attach_to_a_process_that_never_installed_the_sdk(lab, spawn):
    world = World(lab, spawn)
    worker = spawn("demo.checkout:app")                # plain app: no SDK import, no RL_ settings
    pid = worker.pid
    assert buy(worker.url, "user-7842") == 500
    slowest, stop = [0.0], threading.Event()

    def heartbeat():
        with httpx.Client(trust_env=False) as client:
            while not stop.is_set():
                t = time.perf_counter()
                assert client.get(worker.url + "/healthz").status_code == 200
                slowest[0] = max(slowest[0], time.perf_counter() - t)
    beat = threading.Thread(target=heartbeat)
    beat.start()
    started = time.perf_counter()
    done = subprocess.run([sys.executable, "-m", "runtimelens.attach", "--pid", str(pid), "--app", "demo.checkout:app",
                           "--policy", lab.policy_path, "--url", world.cps[0].url], capture_output=True, text=True,
                          env={**os.environ, "RL_WORKLOAD_TOKEN": lab.tokens["workload"]})
    took = time.perf_counter() - started
    assert done.stdout.strip() == "attached", done.stdout + done.stderr
    probe_id = world.arm()
    stop.set()
    beat.join()
    buy(worker.url, "guest")
    buy(worker.url, "user-7842", "d" * 32)
    rows = wait_for(lambda: world.evidence(probe_id))
    assert rows[0]["payload"]["discount"] == 750 and rows[0]["trace_id"] == "d" * 32
    assert worker.pid == pid and worker.poll() is None
    print(f"\nattach took {took:.2f}s; slowest health check meanwhile {slowest[0] * 1000:.1f} ms")


def test_mcp_investigation_over_stdio(lab, spawn):
    """A real MCP client plays the coding agent. It cannot approve; the human step is separate."""
    from mcp import ClientSession, StdioServerParameters
    from mcp.client.stdio import stdio_client
    world = World(lab, spawn)
    worker = world.worker()
    world.live(1)
    pack = json.load(open("diagnosis/checkout_pack.json"))

    async def investigate():
        params = StdioServerParameters(command=sys.executable, args=["mcp_server.py"], env={
            "RL_URL": world.cps[0].url, "RL_TOKEN": lab.tokens["investigator"], "PATH": os.environ["PATH"]})
        async with stdio_client(params) as (read, write), ClientSession(read, write) as session:
            await session.initialize()
            tools = {t.name for t in (await session.list_tools()).tools}
            assert tools == {"list_targets", "plan_fields", "propose_probe", "get_probe", "get_evidence", "diagnose",
                             "revoke_probe"}

            async def use(name, **arguments):
                result = await session.call_tool(name, arguments)
                assert not result.is_error, result.content
                return result.structured_content or json.loads(result.content[0].text)
            target = (await use("list_targets"))["targets"][0]["targets"][0]
            chosen = await use("plan_fields", target=TARGET, hypotheses=pack)
            assert "user.email" not in chosen["fields"] and chosen["exposure"] < chosen["capture_everything_exposure"]
            made = await use("propose_probe", service="checkout", release="v1", target=TARGET,
                             fingerprint=target["fingerprint"], subject_ref=subject_ref("salt", "user-9001"),
                             fields=chosen["fields"], purpose="separate three causes of the same 500")
            assert (await use("diagnose", probe_id=made["probe_id"], hypotheses=pack))["status"] == "insufficient"
            world.api.post(f"/v1/probes/{made['probe_id']}/approval", json=lab.sign(made["spec"]),
                           headers=lab.headers("reviewer")).raise_for_status()
            await asyncio.to_thread(wait_for, lambda: world.acks(made["probe_id"]).get("armed") == 1)
            await asyncio.to_thread(buy, worker.url, "user-9001")
            await asyncio.to_thread(wait_for, lambda: world.evidence(made["probe_id"]))
            verdict = await use("diagnose", probe_id=made["probe_id"], hypotheses=pack)
            assert verdict["status"] == "supported" and verdict["supported"] == "bad_rule"
            assert verdict["findings"][0]["event_id"]
    asyncio.run(investigate())


@pytest.mark.skipif(not (os.getenv("RL_PROMETHEUS_BIN") or shutil.which("prometheus")), reason="no Prometheus binary")
@pytest.mark.parametrize("before", [0.1, 0.0])
def test_slo_guard_with_real_prometheus(lab, spawn, tmp_path, before):
    """Steady errors do not disarm the probe. A jump above the approval-time baseline does, also from no errors at all."""
    port = free_port()
    world = World(lab, spawn, RL_PROMETHEUS_URL=f"http://127.0.0.1:{port}", RL_SLO_SHORT="5s", RL_SLO_LONG="10s")
    worker = world.worker()
    (tmp_path / "p.yml").write_text(
        "global: {scrape_interval: 1s}\nscrape_configs:\n- job_name: checkout\n  static_configs:\n"
        f"  - targets: ['127.0.0.1:{worker.port}']\n")
    prometheus = subprocess.Popen(
        [os.getenv("RL_PROMETHEUS_BIN", "prometheus"), f"--config.file={tmp_path}/p.yml",
         f"--storage.tsdb.path={tmp_path}/tsdb", f"--web.listen-address=127.0.0.1:{port}"],
        stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)

    def traffic(seconds, fail_every):
        stop, i = time.monotonic() + seconds, 0
        while time.monotonic() < stop:
            i += 1
            httpx.post(worker.url + ("/lab/fail" if fail_every and i % fail_every == 0 else "/api/checkout"), trust_env=False)
            time.sleep(0.02)
    steady = round(1 / before) if before else None     # 10%: an incident is already under way
    try:
        traffic(14, steady)
        probe_id = world.arm(ttl_s=120)
        traffic(8, steady)
        assert world.probe(probe_id)["state"] == "active"
        assert world.probe(probe_id)["baseline_error_ratio"] == pytest.approx(before, abs=0.05)     # None: guard is off
        traffic(14, 2)                                 # now 50%
        row = wait_for(lambda: (p := world.probe(probe_id))["state"] == "revoked" and p)
        assert row["state_reason"] == "error_ratio_regressed"
        wait_for(lambda: world.acks(probe_id).get("withdrawn") == 1)
    finally:
        prometheus.terminate()
        prometheus.wait()
