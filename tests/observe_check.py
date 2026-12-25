"""Does the telemetry really reach Grafana? Run it through `make demo-observe`, after `make observe`.

It asks Grafana, not the backends, so a wrong data source, a wrong query or an empty panel fails here.
"""
import json
import pathlib
import sys
import time

import httpx

ROOT = pathlib.Path(__file__).resolve().parent.parent
env = dict(line.split("=", 1) for line in (ROOT / ".rl/lab.env").read_text().splitlines())
grafana = httpx.Client(base_url="http://127.0.0.1:3000", auth=("admin", env["RL_GRAFANA_PASSWORD"]),
                       timeout=15, trust_env=False)
PROXY = "/api/datasources/proxy/uid"


def eventually(name: str, check, seconds=60):
    deadline = time.monotonic() + seconds
    while True:
        try:
            if value := check():
                print("ok  ", name)
                return value
            problem = "no data"
        except (httpx.HTTPError, KeyError, ValueError) as error:
            problem = f"{type(error).__name__}: {error}"
        if time.monotonic() > deadline:
            sys.exit(f"FAIL {name}: {problem}")
        time.sleep(1)


def get(path, **params):
    return grafana.get(path, params=params).raise_for_status().json()


def points(expr: str) -> int:
    query = {"refId": "A", "datasource": {"uid": "prom"}, "expr": expr, "range": True, "intervalMs": 5000, "maxDataPoints": 200}
    reply = grafana.post("/api/ds/query", json={"queries": [query], "from": "now-15m", "to": "now"}).raise_for_status().json()
    frames = reply["results"]["A"].get("frames", [])
    return sum(v is not None for f in frames for v in (f["data"]["values"] or [[], []])[1])


def failed_checkout() -> dict | None:
    query = '{service_name="checkout"} |= "Invalid order price"'
    streams = get(f"{PROXY}/loki/loki/api/v1/query_range", query=query, start=int(time.time() - 900) * 10**9)["data"]["result"]
    return next((s["stream"] for s in streams if s["stream"].get("trace_id")), None)


eventually("Grafana is up", lambda: get("/api/health")["database"] == "ok")
for uid in ("prom", "loki", "tempo"):
    eventually(f"data source {uid}", lambda: get(f"/api/datasources/uid/{uid}/health")["status"] == "OK")
for panel in json.loads((ROOT / "ops/grafana/dashboards/runtimelens.json").read_text())["panels"]:
    for target in panel.get("targets", []):
        eventually(f"panel {panel['title']!r}", lambda: points(target["expr"]))
log = eventually("Loki has the failed checkout", failed_checkout)
eventually("Tempo has the trace that log line names", lambda: get(f"{PROXY}/tempo/api/traces/{log['trace_id']}"))
print("telemetry check passed")
