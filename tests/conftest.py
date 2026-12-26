import hashlib
import json
import os
import secrets
import socket
import subprocess
import sys
import time
import uuid

import psycopg
import pytest

import demo.checkout  # noqa: F401  targets must already be loaded
from runtimelens.policy import Policy, fingerprint, resolve_code
from runtimelens.spec import new_keypair, sign_approval, subject_ref

TARGET = "demo.checkout:calculate_discount"
OWNER_DSN = os.getenv("RL_TEST_OWNER_DSN")             # e.g. postgresql://postgres@127.0.0.1:5518/postgres
APP_DSN = os.getenv("RL_TEST_APP_DSN")                 # the same database as rl_app


class Lab:
    """Keys, tokens and policy for one test."""

    def __init__(self, folder):
        self.private, self.public = new_keypair()
        self.tenant = "t" + uuid.uuid4().hex[:8]
        self.tokens = {r: secrets.token_hex(16) for r in ("investigator", "reviewer", "workload")}
        names = {"investigator": "ravi", "reviewer": "asha", "workload": "checkout"}
        principals = {hashlib.sha256(t.encode()).hexdigest():
                      {"tenant": self.tenant, "name": names[r], "role": r} for r, t in self.tokens.items()}
        next(p for p in principals.values() if p["role"] == "reviewer")["public_key"] = self.public
        fields = {"order.total": {}, "order.currency": {}, "discount": {}, "final_price": {}, "rule_cap": {},
                  "cached_rev": {}, "active_rev": {}, "cached_currency": {}, "user.tier": {"exposure": 3},
                  "user.email": {"exposure": 9, "action": "hash"}}
        self.policy_raw = {"tenant": self.tenant, "service": "checkout", "release": "v1", "subject_salt": "salt",
                           "reviewers": {"asha": self.public}, "targets": {TARGET: {"fields": fields}}}
        self.policy = Policy(self.policy_raw)
        self.principals_path = str(folder / "principals.json")
        self.policy_path = str(folder / "policy.json")
        with open(self.principals_path, "w") as f:
            json.dump(principals, f)
        with open(self.policy_path, "w") as f:
            json.dump(self.policy_raw, f)

    def headers(self, role):
        return {"Authorization": "Bearer " + self.tokens[role]}

    def spec(self, user="user-7842", **changes):
        return {"v": 1, "probe_id": str(uuid.uuid4()), "tenant": self.tenant, "service": "checkout", "release": "v1",
                "target": TARGET, "fingerprint": fingerprint(resolve_code(TARGET)), "event": "raise",
                "line_offset": None, "subject_ref": subject_ref("salt", user),
                "fields": ["cached_rev", "active_rev"], "ttl_s": 60, "hit_cap": 3, "requester": "ravi",
                "purpose": "unit test", **changes}

    def sign(self, spec, reviewer="asha", seconds=60):
        return sign_approval(self.private, reviewer, spec, int(time.time()) + seconds)


@pytest.fixture
def lab(tmp_path):
    lab = Lab(tmp_path)
    if OWNER_DSN:
        with psycopg.connect(OWNER_DSN, autocommit=True) as conn:
            conn.execute("INSERT INTO tenant VALUES (%s)", (lab.tenant,))
    return lab


def free_port():
    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        return s.getsockname()[1]


@pytest.fixture
def spawn(tmp_path):
    """Start real server processes and always stop the ones we started."""
    running = []

    def start(target, port=None, **env):
        port = port or free_port()
        log = open(tmp_path / f"{target.replace(':', '_')}-{port}.log", "w+")
        process = subprocess.Popen(
            [sys.executable, "-m", "uvicorn", target, "--host", "127.0.0.1", "--port", str(port),
             "--log-level", "warning"], stdout=log, stderr=log,
            env={**os.environ, "RL_KILL_FILE": str(tmp_path / "kill"), "RL_WORKLOAD_AUTH": "static", **env})
        process.log, process.port, process.url = log, port, f"http://127.0.0.1:{port}"
        running.append(process)
        import httpx
        for _ in range(100):
            try:
                httpx.get(process.url + "/healthz", timeout=1, trust_env=False)
                return process
            except httpx.TransportError:
                assert process.poll() is None, open(log.name).read()
                time.sleep(0.1)
        raise AssertionError("server did not start")

    yield start
    for process in running:
        if process.poll() is None:
            process.terminate()
    for process in running:
        process.wait(timeout=10)
        process.log.close()


def wait_for(check, seconds=10):
    deadline = time.monotonic() + seconds
    while time.monotonic() < deadline:
        if value := check():
            return value
        time.sleep(0.05)
    raise AssertionError("timed out waiting for condition")


def pytest_sessionfinish(session, exitstatus):
    """RL_NO_SKIPS=1 turns a skip into a failure, for runs that exist to prove those tests ran."""
    reporter = session.config.pluginmanager.get_plugin("terminalreporter")
    if os.getenv("RL_NO_SKIPS") and exitstatus == 0 and reporter.stats.get("skipped"):
        session.exitstatus = 1
