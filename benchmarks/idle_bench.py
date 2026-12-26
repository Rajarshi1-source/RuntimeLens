"""What an idle fleet costs, and how long an approval waits for it. Default settings, no network.

    python benchmarks/idle_bench.py [/path/to/old/tree] > benchmarks/results/idle-<version>.json
200 real agent threads poll a stub. Their poll times give the load, and the wait from a random moment to a worker's next poll.
"""
import json
import pathlib
import random
import sys
import tempfile
import threading
import time

sys.path.insert(0, sys.argv[1] if len(sys.argv) > 1 else ".")
import runtimelens  # noqa: E402
from runtimelens.agent import Agent  # noqa: E402
from tests.conftest import Lab  # noqa: E402

WORKERS, WARM_UP, SECONDS = 200, 10, 60
lab, calls = Lab(pathlib.Path(tempfile.mkdtemp())), []
for _ in range(WORKERS):
    agent, times = Agent(lab.policy, "http://unused", "x"), []
    agent._call = lambda path, body, times=times: times.append(time.monotonic()) or (200, {"probes": []})
    calls.append(times)
    threading.Timer(random.random() * WARM_UP / 2, agent.start).start()        # real workers do not start together
begin = time.monotonic() + WARM_UP
time.sleep(WARM_UP + SECONDS + 10)
end = begin + SECONDS
rng, waits = random.Random(1), []
for times in calls:
    for _ in range(100):
        approved = rng.uniform(begin, end)
        waits.append(next(t for t in times if t > approved) - approved)
waits.sort()
print(json.dumps({"version": runtimelens.__version__, "workers": WORKERS, "seconds": SECONDS,
                  "polls_per_worker_per_s": round(sum(begin <= t < end for times in calls for t in times) / WORKERS / SECONDS, 3),
                  "wait_for_next_poll_s": {"p50": round(waits[len(waits) // 2], 2), "p99": round(waits[int(len(waits) * .99)], 2),
                                           "max": round(waits[-1], 2)}}, indent=1))
