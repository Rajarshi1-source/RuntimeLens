"""Cost per call of the target function in five conditions, in randomised blocks. No HTTP, no database.

    python benchmarks/micro.py > benchmarks/results/micro-<python>.json
"""
import json
import platform
import random
import statistics
import sys
import time
import uuid

sys.path.insert(0, ".")
from demo.checkout import ACTIVE_REV, CACHE, Order, User, calculate_discount  # noqa: E402
from runtimelens.engine import Engine  # noqa: E402
from runtimelens.policy import Policy, fingerprint, resolve_code  # noqa: E402
from runtimelens.spec import subject_ref  # noqa: E402

TARGET = "demo.checkout:calculate_discount"
CALLS, BLOCKS = 100_000, 15
POLICY = Policy({"tenant": "t", "service": "checkout", "release": "v1", "subject_salt": "s", "reviewers": {},
                 "max_overhead_ratio": 1e9, "targets": {TARGET: {"fields": {
                     f: {} for f in ("discount", "final_price", "cached_rev", "active_rev", "order.total")}}}})
GUEST, ORDER = User("guest", "", ""), Order(500, "INR")


def spec(event):
    return {"v": 1, "probe_id": str(uuid.uuid4()), "tenant": "t", "service": "checkout", "release": "v1", "target": TARGET,
            "fingerprint": fingerprint(resolve_code(TARGET)), "event": event, "line_offset": None,
            "subject_ref": subject_ref("s", "user-7842"), "fields": ["discount", "final_price", "cached_rev", "active_rev"],
            "ttl_s": 600, "hit_cap": 5, "requester": "r", "purpose": "benchmark"}


def block(condition):
    engine = None
    if condition != "no_sdk":
        engine = Engine(POLICY, gate=condition.startswith("gated"))
        assert engine.start()
        if condition != "idle":
            assert engine.arm(spec("return"), 600) is None
    call = calculate_discount
    started = time.perf_counter_ns()
    for _ in range(CALLS):
        call(GUEST, ORDER, CACHE, ACTIVE_REV)
    cost = (time.perf_counter_ns() - started) / CALLS
    if engine:
        engine.stop()
    return cost


def capture_cost(repeats=2000):
    """Whole matching request path: enter, switch on, capture four fields, switch off, exit."""
    engine, out = Engine(POLICY), []
    engine.start()
    engine.MIN_INTERVAL_S = 0
    ref = subject_ref("s", "user-7842")
    for _ in range(repeats):
        s = spec("return")
        engine.arm(s, 600)
        started = time.perf_counter_ns()
        handle = engine.enter(ref, "a" * 32)
        calculate_discount(GUEST, ORDER, CACHE, ACTIVE_REV)
        engine.exit(handle)
        out.append(time.perf_counter_ns() - started)
        engine.disarm(s["probe_id"], "done")
    assert engine.counts["captured"] == repeats
    engine.stop()
    return sorted(out)


conditions = ["no_sdk", "idle", "gated_bystander", "always_on_bystander"]
samples = {c: [] for c in conditions}
rng = random.Random(1)
for _ in range(BLOCKS):
    for c in rng.sample(conditions, len(conditions)):
        samples[c].append(block(c))
costs = capture_cost()
print(json.dumps({
    "python": platform.python_version(), "arch": platform.machine(), "calls_per_block": CALLS, "blocks": BLOCKS,
    "median_ns_per_call": {c: round(statistics.median(v), 1) for c, v in samples.items()},
    "min_ns_per_call": {c: round(min(v), 1) for c, v in samples.items()},
    "matching_request_us": {"p50": costs[len(costs) // 2] / 1000, "p99": costs[int(len(costs) * .99)] / 1000}}, indent=2))
