"""Workers prove who they are with a token that Kubernetes made for their pod. The cluster here is a stub that answers
TokenReview the way the real API server does. deploy/kind-check.sh runs the same checks against a real one."""
import json
import os
import subprocess
import sys
import threading
import time
import uuid
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

import httpx
import pytest

from control_plane.identity import TokenReviewer, Unavailable
from runtimelens.agent import Agent
from runtimelens.spec import spec_hash
from tests.conftest import APP_DSN, TARGET, wait_for

CHECKOUT = "system:serviceaccount:shop:checkout"
BILLING = "system:serviceaccount:shop:billing"
db = pytest.mark.skipif(not APP_DSN, reason="PostgreSQL not configured")


class Cluster:
    """Tokens and what the API server says about them."""

    def __init__(self, folder):
        self.tokens, self.reviews, self.status, self.folder = {}, [], 201, folder
        cluster = self

        class Api(BaseHTTPRequestHandler):
            def do_POST(self):
                body = json.loads(self.rfile.read(int(self.headers["Content-Length"])))
                cluster.reviews.append((self.path, self.headers["Authorization"], body))
                known = cluster.tokens.get(body["spec"]["token"])
                good = known and known["audience"] in body["spec"]["audiences"]
                status = {"authenticated": True, "audiences": [known["audience"]], "user": known["user"]} if good else \
                    {"authenticated": False, "error": "invalid bearer token"}
                if known and known.get("ignores_audience"):
                    status = {"authenticated": True, "audiences": [known["audience"]], "user": known["user"]}
                reply = json.dumps({"kind": "TokenReview", "status": status}).encode()
                self.send_response(cluster.status)
                self.send_header("Content-Length", str(len(reply)))
                self.end_headers()
                self.wfile.write(reply)

            def log_message(self, *_):
                pass
        self.server = ThreadingHTTPServer(("127.0.0.1", 0), Api)
        threading.Thread(target=self.server.serve_forever, daemon=True).start()
        self.url = f"http://127.0.0.1:{self.server.server_port}"
        self.own = folder / "own-token"
        self.own.write_text("control-plane-token")

    def token(self, user=CHECKOUT, audience="runtimelens", pod=True, **more):
        text = f"head.{uuid.uuid4().hex}.sign"
        extra = {"authentication.kubernetes.io/pod-uid": [str(uuid.uuid4())]} if pod else {}
        self.tokens[text] = {"audience": audience, "user": {"username": user, "extra": extra}, **more}
        return text

    def reviewer(self, **options):
        return TokenReviewer(self.url, None, str(self.own), **options)


@pytest.fixture
def cluster(tmp_path):
    cluster = Cluster(tmp_path)
    yield cluster
    cluster.server.shutdown()


# -- asking the cluster ------------------------------------------------------------------------------
def test_a_review_names_the_account_and_the_pod(cluster):
    token = cluster.token()
    name, pod = cluster.reviewer().review(token)
    assert name == CHECKOUT and [str(pod)] == list(cluster.tokens[token]["user"]["extra"].values())[0]
    path, own, body = cluster.reviews[0]
    assert path == "/apis/authentication.k8s.io/v1/tokenreviews" and own == "Bearer control-plane-token"
    assert body["spec"] == {"token": token, "audiences": ["runtimelens"]}


@pytest.mark.parametrize("bad", [
    dict(audience="https://kubernetes.default.svc"),                        # the token every pod has by default
    dict(audience="https://kubernetes.default.svc", ignores_audience=True), # an API server that does not check audiences
    dict(pod=False),                                                        # made by hand, so it belongs to no pod
])
def test_tokens_made_for_something_else_are_refused(cluster, bad):
    assert cluster.reviewer().review(cluster.token(**bad)) is None


def test_garbage_never_reaches_the_api_server(cluster):
    assert [cluster.reviewer().review(t) for t in ("", "abc", "a.b", "x" * 40)] == [None] * 4
    assert not cluster.reviews


def test_a_review_is_remembered_briefly(cluster):
    """Every worker polls every few seconds. Asking each time would load the API server, never asking would trust
    the token of a deleted pod."""
    reviewer, token = cluster.reviewer(cache_s=0.3), cluster.token()
    assert reviewer.review(token) == reviewer.review(token) and len(cluster.reviews) == 1
    del cluster.tokens[token]                          # the pod is deleted
    time.sleep(0.35)
    assert reviewer.review(token) is None
    for _ in range(50):
        reviewer.review(cluster.token())
    time.sleep(0.35)
    reviewer.review(cluster.token())
    assert len(reviewer.known) == 1                    # old entries go, tokens rotate for ever


@pytest.mark.parametrize("status", [403, 500])
def test_no_answer_is_not_a_no(cluster, status):
    cluster.status = status
    with pytest.raises(Unavailable):
        cluster.reviewer().review(cluster.token())


# -- the API -----------------------------------------------------------------------------------------
@pytest.fixture
def shop(cluster, lab, spawn):
    """A control plane that accepts only pod tokens from workers. Checkout and billing are two services of one tenant."""
    with open(lab.principals_path) as handle:
        principals = json.load(handle)
    for account, service in ((CHECKOUT, "checkout"), (BILLING, "billing")):
        principals[account] = {"tenant": lab.tenant, "name": service, "role": "workload", "service": service}
    principals["system:serviceaccount:shop:helper"] = {"tenant": lab.tenant, "name": "h", "role": "reviewer"}
    with open(lab.principals_path, "w") as handle:
        json.dump(principals, handle)
    plane = spawn("control_plane.app:app", RL_DSN=APP_DSN, RL_PRINCIPALS=lab.principals_path, RL_WORKLOAD_AUTH="kubernetes",
                  RL_KUBE_API=cluster.url, RL_KUBE_TOKEN_FILE=str(cluster.own), RL_KUBE_CA_FILE="")

    def call(token, path, body):
        return httpx.post(plane.url + path, json=body, headers={"Authorization": "Bearer " + token}, trust_env=False)
    call.url = plane.url
    return call


def heartbeat(boot, lab, service="checkout", **changes):
    return {"boot_id": boot, "service": service, "release": "v1", "python": "3.14", "states": {}, "counters": {},
            "targets": [{"target": TARGET, "fingerprint": lab.spec()["fingerprint"], "fields": {"cached_rev": {"exposure": 1}}}],
            **changes}


@pytest.fixture
def approved(lab):
    from control_plane.store import Store
    store = Store(APP_DSN)
    store.open()
    spec = lab.spec()
    store.create(lab.tenant, spec, spec_hash(spec))
    store.approve(lab.tenant, spec["probe_id"], lab.sign(spec), None)
    yield store, spec
    store.close()


@db
def test_a_pod_token_opens_the_worker_api_and_nothing_else(shop, cluster, lab):
    boot, pod = str(uuid.uuid4()), cluster.token()
    assert shop(pod, "/v1/agent/sync", heartbeat(boot, lab)).status_code == 200
    asked = len(cluster.reviews)
    for path in ("/v1/targets", "/v1/probes", "/v1/audit/verify"):
        assert httpx.get(shop.url + path, headers={"Authorization": "Bearer " + pod}, trust_env=False).status_code == 401
    assert len(cluster.reviews) == asked               # operator routes do not ask the cluster at all
    for token, code in ((lab.tokens["workload"], 401), (lab.tokens["investigator"], 403), (lab.tokens["reviewer"], 403),
                        (cluster.token(user="system:serviceaccount:shop:stranger"), 401),
                        (cluster.token(user="system:serviceaccount:shop:helper"), 401),       # listed, but not as a workload
                        (cluster.token(audience="other"), 401), (CHECKOUT, 401), ("x", 401)):
        assert shop(token, "/v1/agent/sync", heartbeat(boot, lab)).status_code == code, token


@db
def test_a_worker_speaks_only_for_its_own_service(shop, cluster, lab, approved):
    store, spec = approved
    billing, boot = cluster.token(user=BILLING), str(uuid.uuid4())
    assert shop(billing, "/v1/agent/sync", heartbeat(boot, lab)).status_code == 403
    assert shop(billing, "/v1/agent/sync", heartbeat(boot, lab, service="billing",
                                                     states={spec["probe_id"]: "armed"})).status_code == 200
    ask = {"probe_id": spec["probe_id"], "event_id": str(uuid.uuid4()), "boot_id": boot}
    assert shop(billing, "/v1/agent/permits", ask).status_code == 409
    probe = store.probe(lab.tenant, spec["probe_id"])
    assert probe["allocated"] == 0 and probe["workers"] == []
    assert shop(cluster.token(), "/v1/agent/permits", ask).json() == {"slot": 1}


@db
def test_a_worker_cannot_use_the_boot_id_of_another_pod(shop, cluster, lab, approved):
    store, spec = approved
    mine, other, boot = cluster.token(), cluster.token(), str(uuid.uuid4())
    for token, state in ((mine, "armed"), (other, "kill_switch")):
        assert shop(token, "/v1/agent/sync", heartbeat(boot, lab, states={spec["probe_id"]: state})).status_code == 200
    assert store.probe(lab.tenant, spec["probe_id"])["workers"] == [{"state": "armed", "count": 1}, {"state": "kill_switch", "count": 1}]
    assert store.targets(lab.tenant)[0]["workers"] == 2
    ask = {"probe_id": spec["probe_id"], "event_id": str(uuid.uuid4()), "boot_id": boot}
    assert shop(mine, "/v1/agent/permits", ask).json() == {"slot": 1}
    upload = {**ask, "slot": 1, "trace_id": "a" * 32, "captured_at": time.time(), "values": {f: 1 for f in spec["fields"]}}
    assert shop(other, "/v1/agent/permits", ask).status_code == 409
    assert shop(other, "/v1/agent/evidence", upload).status_code == 409
    assert shop(mine, "/v1/agent/evidence", upload).status_code == 201


@db
def test_a_silent_cluster_fails_closed_and_the_worker_may_retry(shop, cluster, lab):
    cluster.status = 500
    reply = shop(cluster.token(), "/v1/agent/sync", heartbeat(str(uuid.uuid4()), lab))
    assert reply.status_code == 503 and "retry-after" in reply.headers     # not a 4xx: a worker gives up on those
    assert httpx.get(shop.url + "/v1/targets", headers=lab.headers("investigator"), trust_env=False).status_code == 200


@pytest.mark.parametrize("env,word", [({}, "RL_WORKLOAD_AUTH"), ({"RL_WORKLOAD_AUTH": "both"}, "RL_WORKLOAD_AUTH"),
                                      ({"RL_WORKLOAD_AUTH": "kubernetes"}, "RL_KUBE_API")])
def test_the_choice_must_be_explicit(env, word):
    """A default of static tokens would leave the lab shortcut on in a cluster, and nobody would notice."""
    clean = {k: v for k, v in os.environ.items() if not k.startswith(("RL_WORKLOAD_AUTH", "RL_KUBE", "KUBERNETES_"))}
    done = subprocess.run([sys.executable, "-c", "from control_plane.identity import workload_reviewer; workload_reviewer()"],
                          env={**clean, **env}, capture_output=True, text=True)
    assert done.returncode != 0 and word in done.stderr


# -- the worker --------------------------------------------------------------------------------------
def test_the_agent_reads_a_rotated_token(lab, tmp_path):
    """The kubelet replaces the file long before the token expires. A token read once at start would stop working."""
    path, seen = tmp_path / "token", []

    class Plane(BaseHTTPRequestHandler):
        def do_POST(self):
            self.rfile.read(int(self.headers["Content-Length"]))
            seen.append(self.headers["Authorization"])
            self.send_response(200)
            self.end_headers()
            self.wfile.write(b'{"probes": []}')

        def log_message(self, *_):
            pass
    server = ThreadingHTTPServer(("127.0.0.1", 0), Plane)
    threading.Thread(target=server.serve_forever, daemon=True).start()
    path.write_text("first\n")
    agent = Agent(lab.policy, f"http://127.0.0.1:{server.server_port}", token_file=str(path), idle_interval_s=0.05)
    agent.start()
    try:
        wait_for(lambda: "Bearer first" in seen)
        path.unlink()                                  # a gap must not end the thread
        time.sleep(0.2)
        path.write_text("second")
        wait_for(lambda: "Bearer second" in seen)
    finally:
        agent.stop()
        server.shutdown()
