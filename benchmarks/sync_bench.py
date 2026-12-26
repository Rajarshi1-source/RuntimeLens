"""Control plane capacity: agent polls per second for one replica on one core. Compares two versions fairly.

    RL_TEST_OWNER_DSN=... RL_TEST_APP_DSN=... K6=k6 python benchmarks/sync_bench.py after=. before=/path/to/old/tree \\
        > benchmarks/results/sync-<version>.json
Versions are compared in pairs, in random order, with a fresh server for each run. The server gets core 0 and k6 the cores in K6_CORES.
Pin PostgreSQL to a core of its own. A poll counts as served if k6 could send it on time and got a 200.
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

import httpx
import psycopg

sys.path.insert(0, ".")
from tests.conftest import APP_DSN, OWNER_DSN, Lab, free_port, wait_for  # noqa: E402

TREES = dict(a.split("=", 1) for a in sys.argv[1:]) or {"this": "."}
RUNS, SECONDS = int(os.getenv("RUNS", "5")), int(os.getenv("SECONDS_PER_RATE", "10"))
RATES = [int(r) for r in os.getenv("RATES", "200,400,600,800,1000,1200").split(",")]
folder = pathlib.Path(tempfile.mkdtemp())
lab = Lab(folder)
owner = psycopg.connect(OWNER_DSN, autocommit=True)
owner.execute("INSERT INTO tenant VALUES (%s)", (lab.tenant,))


def cpu_seconds(pid):
    with open(f"/proc/{pid}/stat") as handle:
        fields = handle.read().rsplit(")", 1)[1].split()
    return (int(fields[11]) + int(fields[12])) / os.sysconf("SC_CLK_TCK")


def wal():
    return owner.execute("SELECT pg_current_wal_lsn() - '0/0'").fetchone()[0]


def one(tree):
    port = free_port()
    url = f"http://127.0.0.1:{port}"
    server = subprocess.Popen(
        ["taskset", "-c", "0", sys.executable, "-m", "uvicorn", "control_plane.app:app", "--port", str(port), "--log-level", "error"],
        cwd=TREES[tree], env={**os.environ, "PYTHONPATH": ".", "RL_DSN": APP_DSN, "RL_PRINCIPALS": lab.principals_path, "RL_WORKLOAD_AUTH": "static"},
        stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)

    def up():
        try:
            return httpx.get(url + "/readyz", trust_env=False).status_code == 200
        except httpx.TransportError:
            return False
    wait_for(up)
    rows = []
    for rate in RATES:
        out = folder / "k6.json"
        stages = json.dumps([{"target": rate, "duration": "0s"}, {"target": rate, "duration": f"{SECONDS}s"}])
        cpu, logged = cpu_seconds(server.pid), wal()
        subprocess.run(["taskset", "-c", os.getenv("K6_CORES", "4-7"), os.getenv("K6", "k6"), "run", "--quiet", "--summary-export", str(out),
                        "-e", f"URL={url}", "-e", f"TOKEN={lab.tokens['workload']}", "-e", f"STAGES={stages}", "benchmarks/sync.js"],
                       check=True, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
        cpu, logged = cpu_seconds(server.pid) - cpu, wal() - logged
        metrics = json.loads(out.read_text())["metrics"]
        count, latency = metrics["http_reqs"]["count"], metrics["http_req_duration"]
        rows.append({"version": tree, "offered_per_s": rate, "completed_per_s": round(count / SECONDS, 1),
                     **{f"{k}_ms": round(latency[f"p({k[1:]})"], 2) for k in ("p50", "p95", "p99")},
                     "failed": metrics["checks"]["fails"], "dropped": metrics.get("dropped_iterations", {}).get("count", 0),
                     "cpu_us_per_poll": round(cpu / count * 1e6), "wal_bytes_per_poll": round(float(logged) / count)})
    server.terminate()
    server.wait()
    return rows


rng = random.Random(4)
order = [tree for _ in range(RUNS) for tree in rng.sample(list(TREES), len(TREES))]      # shuffled in pairs: a slow drift hits both
runs = [row for tree in order for row in one(tree)]
median = [{"version": t, "offered_per_s": rate, **{k: statistics.median(r[k] for r in runs if (r["version"], r["offered_per_s"]) == (t, rate))
           for k in runs[0] if k not in ("version", "offered_per_s")}} for t in TREES for rate in RATES]
print(json.dumps({"what": "agent sync requests, 500 distinct workers, one control plane replica on one core", "python": platform.python_version(),
                  "seconds_per_rate": SECONDS, "runs_per_version": RUNS, "order": order, "median": median, "runs": runs}, indent=1))
