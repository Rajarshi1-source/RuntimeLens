"""One trace id, four systems: Loki log -> Tempo trace -> snapshot -> span event. Real binaries.

Set RL_CORRELATION=1 with Loki on 3100, Tempo on 3200 and the Collector's OTLP/HTTP port in RL_TEST_OTLP.
"""
import json
import os
import time

import httpx
import pytest

from tests.conftest import APP_DSN, wait_for
from tests.test_end_to_end import World, buy

pytestmark = pytest.mark.skipif(not (os.getenv("RL_CORRELATION") and APP_DSN), reason="telemetry stack not running")


def test_one_trace_id_everywhere(lab, spawn):
    otlp = os.getenv("RL_TEST_OTLP", "http://127.0.0.1:4318")
    world = World(lab, spawn)
    worker = world.worker(OTEL_EXPORTER_OTLP_ENDPOINT=otlp, RL_SUBJECT_SALT="salt")
    probe_id = world.arm()
    trace_id = os.urandom(16).hex()
    assert buy(worker.url, "user-7842", trace_id) == 500
    evidence = wait_for(lambda: world.evidence(probe_id))[0]
    assert evidence["trace_id"] == trace_id

    def loki():
        reply = httpx.get("http://127.0.0.1:3100/loki/api/v1/query_range", trust_env=False, timeout=15, params={
            "query": f'{{service_name="checkout"}} | trace_id="{trace_id}"', "start": int(time.time() - 300) * 10**9})
        return reply.json()["data"]["result"]
    stream = wait_for(loki, 40)[0]
    assert "Invalid order price" in stream["values"][0][1]

    def tempo():
        reply = httpx.get(f"http://127.0.0.1:3200/api/traces/{trace_id}", trust_env=False, timeout=15,
                          headers={"Accept": "application/json"})
        return reply.text if reply.status_code == 200 else None
    trace = wait_for(tempo, 40)
    assert evidence["event_id"] in trace and "runtimelens.snapshot" in trace
    for system in (json.dumps(stream), trace):         # values stay in the evidence store
        assert not any(word in system for word in ("discount", "cached_rev", "user-7842"))
    metrics = "".join(httpx.get(p.url + "/metrics", trust_env=False).text for p in (worker, *world.cps))
    assert 'rl_evidence_seconds_count 1.0' in metrics and "rl_arm_seconds_count 1.0" in metrics
    for private in (trace_id, probe_id, evidence["event_id"], stream["stream"]["subject_ref"], "cached_rev", "user-7842"):
        assert private not in metrics                  # a label value is a new series, for ever
    assert stream["stream"]["subject_ref"]             # the pseudonym a proposer copies into a probe
