"""CPU per request without network noise: the full ASGI app called in process, one fresh process per sample.

    taskset -c 0 python benchmarks/asgi_bench.py > benchmarks/results/asgi-one-core.json
    python benchmarks/asgi_bench.py > benchmarks/results/asgi-two-cores.json
    BEFORE=/path/to/old/tree ...    also measure an older version, in the same random order. before_no_sdk and no_sdk
                                    run the same code, so their difference is the noise of this setup
Bystander traffic only. The agent thread runs and polls a stub, so its cost is included.
"""
import asyncio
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

sys.path.insert(0, ".")
CONDITIONS = ["no_sdk", "idle", "armed_gated", "armed_always_on"]
REQUESTS, SAMPLES = 15_000, 10


def child(condition):
    import demo.checkout as demo
    agent = None
    if condition != "no_sdk":
        from runtimelens.agent import Agent
        from runtimelens.middleware import LensMiddleware
        from tests.conftest import Lab
        lab = Lab(pathlib.Path(tempfile.mkdtemp()))
        spec = lab.spec(ttl_s=600)
        offer = {"probes": [{"spec": spec, "approval": lab.sign(spec, seconds=600)}] if condition != "idle" else []}
        agent = Agent(lab.policy, "http://stub", "x", gate=condition != "armed_always_on")
        agent._call = lambda path, body: (200, json.loads(json.dumps(offer)) if json.dumps(body) else {})
        agent.start()
        demo.app.add_middleware(LensMiddleware, engine=agent.engine)
        while condition != "idle" and not agent.engine.probes:
            time.sleep(0.01)
    scope = {"type": "http", "asgi": {"version": "3.0"}, "http_version": "1.1", "method": "POST", "scheme": "http",
             "path": "/api/checkout", "raw_path": b"/api/checkout", "query_string": b"", "root_path": "",
             "headers": [(b"host", b"x"), (b"x-subject", b"guest")], "client": ("127.0.0.1", 1), "server": ("x", 80)}

    async def receive():
        return {"type": "http.request", "body": b"", "more_body": False}

    async def send(message):
        assert message.get("status", 200) == 200

    async def load(count):
        for _ in range(count):
            await demo.app({**scope, "state": {}}, receive, send)

    async def main():
        await load(1000)
        started = time.process_time_ns()
        await load(REQUESTS)
        return (time.process_time_ns() - started) / REQUESTS / 1000
    print(asyncio.run(main()))
    os._exit(0) if sys.stdout.flush() is None else None


if len(sys.argv) > 1:
    child(sys.argv[1])
trees = {"": os.getcwd()} | ({"before_": os.environ["BEFORE"]} if "BEFORE" in os.environ else {})
samples = {prefix + c: [] for prefix in trees for c in CONDITIONS}
order = [(prefix, c) for prefix in trees for c in CONDITIONS] * SAMPLES
random.Random(5).shuffle(order)
for prefix, c in order:
    done = subprocess.run([sys.executable, os.path.abspath(__file__), c], cwd=trees[prefix], capture_output=True, text=True, check=True)
    samples[prefix + c].append(float(done.stdout))
print(json.dumps({"python": platform.python_version(), "cores": len(os.sched_getaffinity(0)), "requests_per_sample": REQUESTS, "samples": SAMPLES,
                  "unit": "CPU microseconds per request", "median": {c: round(statistics.median(v), 2) for c, v in samples.items()},
                  "quartiles": {c: [round(q, 2) for q in statistics.quantiles(v, n=4)] for c, v in samples.items()}}, indent=2))
