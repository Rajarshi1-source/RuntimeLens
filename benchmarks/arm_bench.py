"""How long from an approval until each worker is known to be armed. Real control plane and PostgreSQL, real agent threads.

    python benchmarks/arm_bench.py [/path/to/old/tree] > benchmarks/results/arm-<version>.json
The control plane is always this tree's, because it measures. The agents come from the given tree. Their engine is a
stub: one process has only two monitoring tool ids. Needs RL_TEST_OWNER_DSN and RL_TEST_APP_DSN.
"""
import json
import os
import pathlib
import random
import re
import subprocess
import sys
import tempfile
import threading
import time

import httpx

HERE = pathlib.Path(__file__).resolve().parent.parent
sys.path[:0] = [sys.argv[1] if len(sys.argv) > 1 else str(HERE), str(HERE)]
import runtimelens  # noqa: E402
from runtimelens.agent import Agent  # noqa: E402
from tests.conftest import APP_DSN, OWNER_DSN, Lab, free_port  # noqa: E402

import psycopg  # noqa: E402

WORKERS, ROUNDS = 60, 6
lab, port = Lab(pathlib.Path(tempfile.mkdtemp())), free_port()
with psycopg.connect(OWNER_DSN, autocommit=True) as conn:
    conn.execute("INSERT INTO tenant VALUES (%s)", (lab.tenant,))
url = f"http://127.0.0.1:{port}"
plane = subprocess.Popen([sys.executable, "-m", "uvicorn", "control_plane.app:app", "--port", str(port), "--log-level", "error"], cwd=HERE,
                         env={**os.environ, "PYTHONPATH": str(HERE), "RL_DSN": APP_DSN, "RL_PRINCIPALS": lab.principals_path, "RL_WORKLOAD_AUTH": "static"})
api = httpx.Client(base_url=url, trust_env=False, timeout=10)


def call(role, method, path, body=None):
    return api.request(method, path, headers=lab.headers(role), json=body).raise_for_status().json()


def stub(agent):
    engine = agent.engine
    engine.start, engine.stop, engine.sweep = lambda: True, lambda: None, lambda: None
    engine.arm = lambda spec, left: engine.probes.__setitem__(spec["probe_id"], spec)
    engine.disarm = lambda probe_id, why: (engine.probes.pop(probe_id), engine.closed.__setitem__(probe_id, why))


try:
    for _ in range(100):
        try:
            api.get("/readyz").raise_for_status()
            break
        except httpx.HTTPError:
            time.sleep(0.1)
    for _ in range(WORKERS):
        agent = Agent(lab.policy, url, lab.tokens["workload"])
        stub(agent)
        threading.Timer(random.random() * 4, agent.start).start()
    time.sleep(8)
    for _ in range(ROUNDS):
        spec = lab.spec()
        body = {k: spec[k] for k in ("service", "release", "target", "fingerprint", "event", "subject_ref", "fields", "ttl_s", "purpose")}
        made = call("investigator", "POST", "/v1/proposals", body)
        path = f"/v1/probes/{made['probe_id']}"
        call("reviewer", "POST", path + "/approval", lab.sign(made["spec"]))
        while sum(w["count"] for w in call("reviewer", "GET", path)["workers"] if w["state"] == "armed") < WORKERS:
            time.sleep(0.1)
        call("reviewer", "POST", path + "/revoke", {})
        time.sleep(3 + 3 * random.random())            # idle again, and spread out
    text = api.get("/metrics").text
finally:
    plane.terminate()
buckets = {float(le): float(n) for le, n in re.findall(r'rl_arm_seconds_bucket\{le="([^"]+)"\} (\S+)', text)}
total = buckets[float("inf")]
print(json.dumps({"agents": runtimelens.__version__, "workers": WORKERS, "approvals": ROUNDS, "armed": int(total),
                  "within_5_s": round(buckets[5] / total, 4), "mean_s": round(float(re.search(r"rl_arm_seconds_sum (\S+)", text)[1]) / total, 2),
                  "at_most_s": {str(k): int(v) for k, v in buckets.items()}}, indent=1), flush=True)
os._exit(0)
