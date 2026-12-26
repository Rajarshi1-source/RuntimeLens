"""k6 against the real app in four conditions, randomised, fresh server per run, pinned to separate cores.

    RL_TEST_OWNER_DSN=... RL_TEST_APP_DSN=... K6=k6 python benchmarks/http_bench.py > benchmarks/results/http.json
All traffic is from bystanders. It answers: what do other customers pay while a probe is armed?
"""
import json
import os
import pathlib
import platform
import random
import statistics
import subprocess
import sys
import tempfile
import time

import httpx
import psycopg

sys.path.insert(0, ".")
from tests.conftest import APP_DSN, OWNER_DSN, TARGET, Lab, free_port, wait_for  # noqa: E402

RUNS, RATE, DURATION = int(os.getenv("RUNS", "6")), os.getenv("RATE", "300"), os.getenv("DURATION", "15s")
CONDITIONS = {"no_sdk": {}, "idle": {"RL_MODE": "sdk"}, "armed_gated": {"RL_MODE": "sdk"},
              "armed_always_on": {"RL_MODE": "sdk", "RL_GATE": "0"}}
folder = pathlib.Path(tempfile.mkdtemp())
lab = Lab(folder)
with psycopg.connect(OWNER_DSN, autocommit=True) as conn:
    conn.execute("INSERT INTO tenant VALUES (%s)", (lab.tenant,))


def serve(target, core, **env):
    port = free_port()
    process = subprocess.Popen(
        ["taskset", "-c", core, sys.executable, "-m", "uvicorn", target, "--port", str(port), "--log-level", "error"],
        env={**os.environ, "RL_KILL_FILE": "/nonexistent", **env}, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
    url = f"http://127.0.0.1:{port}"

    def up():
        try:
            return httpx.get(url + "/healthz", trust_env=False).status_code == 200
        except httpx.TransportError:
            return False
    wait_for(up)
    return process, url


def cpu_seconds(pid):
    with open(f"/proc/{pid}/stat") as handle:
        fields = handle.read().rsplit(")", 1)[1].split()
    return (int(fields[11]) + int(fields[12])) / os.sysconf("SC_CLK_TCK")


cp, cp_url = serve("control_plane.app:app", "1", RL_DSN=APP_DSN, RL_PRINCIPALS=lab.principals_path, RL_WORKLOAD_AUTH="static")
api = httpx.Client(base_url=cp_url, trust_env=False)


def arm():
    spec = lab.spec(ttl_s=120)
    body = {k: spec[k] for k in ("service", "release", "target", "fingerprint", "event", "subject_ref", "fields",
                                 "ttl_s", "purpose")}
    wait_for(lambda: api.get("/v1/targets", headers=lab.headers("reviewer")).json())
    made = api.post("/v1/proposals", json=body, headers=lab.headers("investigator")).json()
    api.post(f"/v1/probes/{made['probe_id']}/approval", json=lab.sign(made["spec"], seconds=120),
             headers=lab.headers("reviewer")).raise_for_status()
    wait_for(lambda: any(w["state"] == "armed" for w in api.get(
        f"/v1/probes/{made['probe_id']}", headers=lab.headers("reviewer")).json()["workers"]))
    return made["probe_id"]


def one(condition):
    app, url = serve("demo.checkout:app", "0", RL_POLICY=lab.policy_path, RL_URL=cp_url,
                     RL_WORKLOAD_TOKEN=lab.tokens["workload"], **CONDITIONS[condition])
    probe = arm() if condition.startswith("armed") else None
    with httpx.Client(base_url=url, trust_env=False) as warm:
        for _ in range(500):
            warm.post("/api/checkout", headers={"x-subject": "guest"})
    before, out = cpu_seconds(app.pid), folder / "k6.json"
    subprocess.run(["taskset", "-c", "1", os.getenv("K6", "k6"), "run", "--quiet", "--summary-export", str(out), "-e",
                    f"URL={url}", "-e", f"RATE={RATE}", "-e", f"DURATION={DURATION}", "benchmarks/load.js"],
                   check=True, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
    used = cpu_seconds(app.pid) - before
    metrics = json.loads(out.read_text())["metrics"]
    if probe:
        state = api.get(f"/v1/probes/{probe}", headers=lab.headers("reviewer")).json()
        assert state["state"] == "active" and state["allocated"] == 0, state
        api.post(f"/v1/probes/{probe}/revoke", json={}, headers=lab.headers("reviewer"))
    app.terminate()
    app.wait()
    count, latency = metrics["http_reqs"]["count"], metrics["http_req_duration"]
    return {"condition": condition, "requests": count, "cpu_us_per_request": round(used / count * 1e6, 1),
            **{k: round(latency[f"p({k[1:]})"], 3) for k in ("p50", "p95", "p99")}}


order = [c for c in CONDITIONS for _ in range(RUNS)]
random.Random(3).shuffle(order)
runs = [one(c) for c in order]
cp.terminate()
cp.wait()
summary = {c: {k: round(statistics.median(r[k] for r in runs if r["condition"] == c), 3)
               for k in ("cpu_us_per_request", "p50", "p95", "p99")} for c in CONDITIONS}
print(json.dumps({"python": platform.python_version(), "cores": os.cpu_count(), "rate_per_s": int(RATE), "duration": DURATION,
                  "runs_per_condition": RUNS, "median": summary, "runs": runs}, indent=2))
