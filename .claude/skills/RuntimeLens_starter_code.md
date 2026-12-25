# RuntimeLens starter code

A rebuild kit for weeks 2 to 6 of the Rev 2 plan. You already have the finished v0.2. This is for the harder job: being able to write it yourself.

Parts 1 to 6 are small, complete teaching versions, about 40 lines each. Type them, run them, break them, then write the real file from memory. Part 7 gives acceptance tests for features v0.2 does **not** have. Those features are yours to build.

Every block that starts with `# file:` was extracted and run on CPython 3.14.6 and PostgreSQL 18.7 on 24 December 2026.

| Part | Idea | Real file | Week |
| --- | --- | --- | --- |
| [1](#part-1-capture-locals-at-a-raise) | Capture locals at a `raise` | `engine.py` | 2 |
| [2](#part-2-entry-gating) | Entry gating, and why the gate is not enough | `engine.py`, `middleware.py` | 2 |
| [3](#part-3-reading-without-running-code) | Reading without running code | `capture.py` | 3 |
| [4](#part-4-signed-scope) | Signed scope | `spec.py` | 3 |
| [5](#part-5-three-slots-many-workers) | Three slots, many workers | `schema.sql` | 4 |
| [6](#part-6-escrow) | Escrow | `agent.py` | 5 |
| [7](#part-7-your-features) | Acceptance tests for your features | | 5 and 6 |

## Setup

```bash
mkdir kit && python3 -m venv .venv && source .venv/bin/activate
pip install cryptography==51.0.1 "psycopg[binary]==3.3.10" pytest==9.2.0
python -m pytest kit
```

## Part 1: capture locals at a raise

`PY_RETURN` never fires when a function raises. A LINE event fires *before* its line runs, so at the `raise` line every local is still there.

```python
# file: kit/part1_raise.py
import dis
import sys

mon = sys.monitoring
TOOL = 3                                               # 0, 1, 2 and 5 are reserved


def raise_lines(code):
    return {i.positions.lineno for i in dis.get_instructions(code) if i.opname == "RAISE_VARARGS"}


def watch(function, names, sink):
    code, lines = function.__code__, raise_lines(function.__code__)

    def on_line(seen, line):
        if seen is not code or line not in lines:
            return mon.DISABLE                         # this location never costs anything again
        f_locals = sys._getframe(1).f_locals
        sink.append({n: f_locals[n] for n in names if n in f_locals})

    mon.use_tool_id(TOOL, "kit")
    mon.register_callback(TOOL, mon.events.LINE, on_line)
    mon.set_local_events(TOOL, code, mon.events.LINE)


def unwatch(function):
    mon.set_local_events(TOOL, function.__code__, 0)
    mon.register_callback(TOOL, mon.events.LINE, None)
    mon.free_tool_id(TOOL)
```

```python
# file: kit/test_part1.py
import pytest

from part1_raise import unwatch, watch


def price(total, discount):
    final = total - discount
    if final < 0:
        raise ValueError("Invalid order price")
    return final


def test_sees_what_the_log_did_not():
    seen = []
    watch(price, ["final", "discount"], seen)
    try:
        assert price(500, 50) == 450
        with pytest.raises(ValueError):
            price(500, 750)
    finally:
        unwatch(price)
    assert seen == [{"final": -250, "discount": 750}]
```

**Break it.** Hook `PY_RETURN` instead and watch the test fail. That was the bug in v0.1.

## Part 2: entry gating

Two mechanisms with different jobs. The **gate** switches the hook on only while a matching request is running: that is speed. The **ContextVar** checks who is calling: that is correctness.

```python
# file: kit/part2_gate.py
import contextvars
import sys
import threading
from contextlib import contextmanager

mon = sys.monitoring
TOOL = 4
user = contextvars.ContextVar("user", default=None)


class Gate:
    def __init__(self, function, target_user, sink, check_user=True):
        self.code, self.target, self.sink, self.check_user = function.__code__, target_user, sink, check_user
        self.inflight, self.lock = 0, threading.Lock()
        mon.use_tool_id(TOOL, "kit-gate")
        mon.register_callback(TOOL, mon.events.PY_RETURN, self.on_return)

    @contextmanager
    def request(self, who):
        token = user.set(who)
        if who == self.target:
            with self.lock:
                self.inflight += 1
                if self.inflight == 1:
                    mon.set_local_events(TOOL, self.code, mon.events.PY_RETURN)
        try:
            yield
        finally:
            if who == self.target:
                with self.lock:
                    self.inflight -= 1
                    if self.inflight == 0:
                        mon.set_local_events(TOOL, self.code, 0)
            user.reset(token)

    def on_return(self, code, _offset, _value):
        if self.check_user and user.get() != self.target:
            return                                     # a stranger, while the gate was open
        self.sink.append(sys._getframe(1).f_locals["who"])

    def is_on(self):
        return mon.get_local_events(TOOL, self.code) != 0

    def close(self):
        mon.set_local_events(TOOL, self.code, 0)
        mon.free_tool_id(TOOL)
```

```python
# file: kit/test_part2.py
import asyncio

import pytest

from part2_gate import Gate


def work(who):
    return len(who)


async def overlapping(gate):
    async def one(who):
        with gate.request(who):
            await asyncio.sleep(0.01)
            work(who)
    await asyncio.gather(*(one("ada" if i == 7 else "bob") for i in range(200)))


@pytest.mark.parametrize("check_user", [True, False])
def test_only_the_target_is_captured(check_user):
    seen = []
    gate = Gate(work, "ada", seen, check_user)
    try:
        with gate.request("bob"):
            work("bob")
            assert not gate.is_on()                    # strangers run uninstrumented code
        asyncio.run(overlapping(gate))
        assert not gate.is_on()
    finally:
        gate.close()
    assert (seen == ["ada"]) is check_user             # without the check, strangers leak
```

**Explain it.** Why does the second case capture strangers even though the gate works perfectly?

## Part 3: reading without running code

`order.total` might be a property that runs a query. `getattr` would run it, on the customer's thread.

```python
# file: kit/part3_read.py
import inspect
import types

MISSING = object()


def step(owner, name):
    if type(owner) is dict:                            # not isinstance: a subclass can override lookups
        return dict.get(owner, name, MISSING)
    try:
        value = inspect.getattr_static(owner, name)
    except AttributeError:
        return MISSING
    if type(value) is types.MemberDescriptorType:      # __slots__
        return value.__get__(owner)
    if hasattr(type(value), "__get__"):
        raise PermissionError("computed attribute")
    return value


def read(frame_locals, path):
    head, *rest = path.split(".")
    try:
        value = frame_locals.get(head, MISSING)
        for name in rest:
            value = step(value, name)
    except PermissionError as why:
        return {"withheld": str(why)}
    if value is MISSING:
        return {"withheld": "not present"}
    return value if type(value) in (int, float, bool, str, type(None)) else {"withheld": "unsupported type"}
```

```python
# file: kit/test_part3.py
from part3_read import read


class Order:
    queries = 0

    def __init__(self):
        self.items = 3

    @property
    def total(self):
        Order.queries += 1
        return 500

    def __repr__(self):
        Order.queries += 1
        return "Order"


def test_getattr_has_side_effects_and_read_does_not():
    order = Order()
    assert getattr(order, "total") == 500 and Order.queries == 1
    assert read({"order": order}, "order.total") == {"withheld": "computed attribute"}
    assert read({"order": order}, "order") == {"withheld": "unsupported type"}
    assert read({"order": order}, "order.items") == 3
    assert read({"cart": {"n": 2}}, "cart.n") == 2
    assert read({}, "cart.n") == {"withheld": "not present"}
    assert Order.queries == 1                          # nothing ran
```

## Part 4: signed scope

The reviewer signs a hash of the exact scope. The worker checks it, so the server in between cannot change anything.

```python
# file: kit/part4_sign.py
import hashlib
import json

from cryptography.exceptions import InvalidSignature
from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey


def canonical(obj):
    return json.dumps(obj, sort_keys=True, separators=(",", ":")).encode()


def approve(key: Ed25519PrivateKey, reviewer, spec, expires_at):
    body = {"spec": hashlib.sha256(canonical(spec)).hexdigest(), "reviewer": reviewer, "expires_at": expires_at}
    return {**body, "signature": key.sign(canonical(body)).hex()}


def refusal(trusted, spec, approval, now):
    body = {k: approval[k] for k in ("spec", "reviewer", "expires_at")}
    if body["spec"] != hashlib.sha256(canonical(spec)).hexdigest():
        return "changed after approval"
    if body["reviewer"] == spec["requester"]:
        return "self approval"
    if now >= body["expires_at"]:
        return "expired"
    if body["reviewer"] not in trusted:
        return "unknown reviewer"
    try:
        trusted[body["reviewer"]].verify(bytes.fromhex(approval["signature"]), canonical(body))
    except InvalidSignature:
        return "bad signature"
    return None
```

```python
# file: kit/test_part4.py
from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey

from part4_sign import approve, refusal


def test_a_courier_cannot_change_the_message():
    key = Ed25519PrivateKey.generate()
    trusted = {"asha": key.public_key()}
    spec = {"requester": "ravi", "fields": ["discount"], "hit_cap": 3}
    ok = approve(key, "asha", spec, 100)
    assert refusal(trusted, spec, ok, 99) is None
    assert refusal(trusted, {**spec, "hit_cap": 300}, ok, 99) == "changed after approval"
    assert refusal(trusted, spec, {**ok, "expires_at": 9999}, 99) == "bad signature"
    assert refusal(trusted, spec, ok, 100) == "expired"
    assert refusal(trusted, spec, approve(Ed25519PrivateKey.generate(), "asha", spec, 100), 99) == "bad signature"
    assert refusal(trusted, spec, approve(key, "ravi", spec, 100), 99) == "self approval"
```

**Explain it.** The server also has role checks. Name an attack that role checks miss and this catches.

## Part 5: three slots, many workers

The broken version reads and then writes. Both pass a single-threaded test. Set `KIT_DSN` to any scratch PostgreSQL database.

```python
# file: kit/part5_slots.py
SCHEMA = """
DROP TABLE IF EXISTS kit_probe;
CREATE TABLE kit_probe (id int PRIMARY KEY, cap int NOT NULL, used int NOT NULL DEFAULT 0);
"""


def grant(conn, probe):
    row = conn.execute("UPDATE kit_probe SET used = used + 1 WHERE id = %s AND used < cap RETURNING used",
                       (probe,)).fetchone()
    return row and row[0]


def grant_broken(conn, probe):
    used, cap = conn.execute("SELECT used, cap FROM kit_probe WHERE id = %s", (probe,)).fetchone()
    if used >= cap:
        return None
    conn.execute("UPDATE kit_probe SET used = %s WHERE id = %s", (used + 1, probe))
    return used + 1
```

```python
# file: kit/test_part5.py
import os
import threading

import psycopg
import pytest

from part5_slots import SCHEMA, grant, grant_broken

DSN = os.getenv("KIT_DSN")
pytestmark = pytest.mark.skipif(not DSN, reason="set KIT_DSN")


def race(function, workers=40):
    with psycopg.connect(DSN, autocommit=True) as conn:
        conn.execute(SCHEMA)
        conn.execute("INSERT INTO kit_probe VALUES (1, 3)")
    barrier, granted = threading.Barrier(workers), []

    def worker():
        with psycopg.connect(DSN, autocommit=True) as conn:
            barrier.wait()                             # connect first, then start together
            if slot := function(conn, 1):
                granted.append(slot)
    threads = [threading.Thread(target=worker) for _ in range(workers)]
    [t.start() for t in threads]
    [t.join() for t in threads]
    return sorted(granted)


def test_guarded_update_holds():
    assert race(grant) == [1, 2, 3]


def test_read_then_write_does_not():
    assert any(len(race(grant_broken)) > 3 for _ in range(10))
```

**Explain it.** Why is READ COMMITTED enough for `grant`? What does the second transaction see after it stops waiting?

## Part 6: escrow

Copy at once, ask later, disclose only with a slot. A full queue drops evidence, never the request.

```python
# file: kit/part6_escrow.py
import queue


class Escrow:
    def __init__(self, ask, send, size=32):
        self.ask, self.send, self.held = ask, send, queue.Queue(maxsize=size)
        self.dropped = self.destroyed = self.disclosed = 0

    def offer(self, event):
        """Called on the customer's thread: no waiting, no network, no exception."""
        try:
            self.held.put_nowait(event)
        except queue.Full:
            self.dropped += 1

    def drain(self):
        """Called on a background thread."""
        while not self.held.empty():
            event = self.held.get_nowait()
            for _ in range(3):
                try:
                    slot = self.ask(event["id"])       # same id each time, so a retry is safe
                    if slot is None:
                        break
                    self.send(slot, event)
                    self.disclosed += 1
                    break
                except ConnectionError:
                    continue
            else:
                slot = None
            self.destroyed += slot is None
```

```python
# file: kit/test_part6.py
from part6_escrow import Escrow


class ControlPlane:
    def __init__(self, cap):
        self.cap, self.slots, self.stored, self.lose_reply = cap, {}, {}, False

    def ask(self, event_id):
        if event_id not in self.slots and len(self.slots) >= self.cap:
            return None
        slot = self.slots.setdefault(event_id, len(self.slots) + 1)
        if self.lose_reply:
            self.lose_reply = False
            raise ConnectionError
        return slot

    def send(self, slot, event):
        self.stored[slot] = event


def test_hundred_pods_three_disclosures():
    plane = ControlPlane(cap=3)
    pods = [Escrow(plane.ask, plane.send) for _ in range(100)]
    for i, pod in enumerate(pods):
        pod.offer({"id": i})
    for pod in pods:
        pod.drain()
    assert len(plane.stored) == 3 and sum(p.destroyed for p in pods) == 97


def test_the_rare_failure_needs_no_luck():
    plane = ControlPlane(cap=3)
    pods = [Escrow(plane.ask, plane.send) for _ in range(100)]
    pods[73].offer({"id": "rare"})
    pods[73].drain()
    assert plane.stored == {1: {"id": "rare"}}


def test_lost_reply_does_not_burn_a_second_slot():
    plane = ControlPlane(cap=1)
    plane.lose_reply = True
    pod = Escrow(plane.ask, plane.send)
    pod.offer({"id": "a"})
    pod.drain()
    assert pod.disclosed == 1 and len(plane.slots) == 1


def test_full_queue_drops_evidence_only():
    pod = Escrow(None, None, size=1)
    pod.offer({"id": 1})
    pod.offer({"id": 2})
    assert pod.dropped == 1
```

## Part 7: your features

These tests describe features v0.2 lacks. Copy them into the repository's `tests/` folder. They fail today. Make them pass without weakening them, and keep the existing suite green.

### Adaptive polling (ADR-001, week 6)

Contract: `Agent(..., interval_s=1.0, idle_interval_s=5.0)`. Slow when nothing is offered. Fast while any probe is armed or waiting, or a state change has not been reported yet. The existing `test_revoke_and_kill_switch` covers the last one.

```python
# file: acceptance/test_adaptive_polling.py
import time

import pytest

from runtimelens.agent import Agent
from tests.conftest import wait_for


class Plane:
    """Stands in for the control plane and remembers when it was called."""

    def __init__(self):
        self.offers, self.calls = [], []

    def __call__(self, path, body):
        self.calls.append(time.monotonic())
        return 200, {"probes": list(self.offers)}

    def gaps(self, last):
        recent = self.calls[-last - 1:]
        return [b - a for a, b in zip(recent, recent[1:])]


@pytest.fixture
def start(monkeypatch, tmp_path):
    monkeypatch.setenv("RL_KILL_FILE", str(tmp_path / "kill"))
    agents = []

    def go(policy, **options):
        plane, agent = Plane(), Agent(policy, "http://unused", "x", **options)
        agent._call = plane
        agents.append(agent)
        agent.start()
        return plane, agent
    yield go
    for agent in agents:
        agent.stop()


def offer(lab, **changes):
    spec = lab.spec(**changes)
    return {"spec": spec, "approval": lab.sign(spec)}


def test_slow_when_idle_fast_when_armed_slow_again(lab, start):
    plane, agent = start(lab.policy, interval_s=0.05, idle_interval_s=0.6)
    time.sleep(2)
    assert len(plane.calls) <= 6
    plane.offers = [offer(lab)]
    wait_for(lambda: agent.engine.probes, 2)
    time.sleep(0.6)
    assert max(plane.gaps(4)) < 0.2
    plane.offers = []                                  # revoked
    started = time.monotonic()
    wait_for(lambda: not agent.engine.probes, 1)
    assert time.monotonic() - started < 0.3
    time.sleep(0.8)
    before = len(plane.calls)
    time.sleep(1.5)
    assert len(plane.calls) - before <= 4


def test_a_waiting_probe_is_not_idle(lab, start):
    lab.policy.targets["not_loaded:function"] = {"fields": {"x": {}}}
    plane, agent = start(lab.policy, interval_s=0.05, idle_interval_s=0.6)
    plane.offers = [offer(lab, target="not_loaded:function", fields=["x"])]
    wait_for(lambda: agent.waiting, 2)
    time.sleep(0.5)
    assert max(plane.gaps(4)) < 0.2


def test_idle_interval_never_outlasts_the_lease(lab, start):
    lab.policy.lease_s = 1.0
    plane, _agent = start(lab.policy, interval_s=0.05, idle_interval_s=30)
    time.sleep(3)
    assert len(plane.calls) >= 4
```

### Tenant quota

Contract: at most `RL_MAX_OPEN_PROBES` pending plus active probes per tenant, default 20. Over the limit: 429 with `Retry-After`.

```python
# file: acceptance/test_tenant_quota.py
import threading
import uuid

import httpx
import psycopg
import pytest

from tests.conftest import APP_DSN, OWNER_DSN, TARGET, Lab

pytestmark = pytest.mark.skipif(not APP_DSN, reason="PostgreSQL not configured")
KEYS = ("service", "release", "target", "fingerprint", "event", "subject_ref", "fields", "purpose", "ttl_s", "hit_cap")


@pytest.fixture
def plane(lab, spawn):
    env = {"RL_DSN": APP_DSN, "RL_PRINCIPALS": lab.principals_path, "RL_MAX_OPEN_PROBES": "5", "RL_HOUSEKEEP_S": "600"}
    urls = [spawn("control_plane.app:app", **env).url for _ in range(2)]
    spec = lab.spec()
    httpx.post(urls[0] + "/v1/agent/sync", headers=lab.headers("workload"), trust_env=False, json={
        "boot_id": str(uuid.uuid4()), "service": "checkout", "release": "v1", "python": "3.14", "states": {},
        "counters": {}, "targets": [{"target": TARGET, "fingerprint": spec["fingerprint"],
                                     "fields": {f: {"exposure": 1} for f in spec["fields"]}}]}).raise_for_status()

    def propose(i=0):
        return httpx.post(urls[i % 2] + "/v1/proposals", json={k: spec[k] for k in KEYS}, timeout=20, trust_env=False,
                          headers=lab.headers("investigator"))
    propose.urls = urls
    return propose


def test_twenty_at_once_against_a_limit_of_five(plane):
    replies, barrier = [], threading.Barrier(20)

    def one(i):
        barrier.wait()
        replies.append(plane(i))
    threads = [threading.Thread(target=one, args=(i,)) for i in range(20)]
    [t.start() for t in threads]
    [t.join() for t in threads]
    codes = sorted(r.status_code for r in replies)
    assert codes == [201] * 5 + [429] * 15
    assert all("retry-after" in r.headers for r in replies if r.status_code == 429)


def test_finished_probes_free_the_quota(plane, lab):
    made = [plane().json()["probe_id"] for _ in range(5)]
    assert plane().status_code == 429
    httpx.post(f"{plane.urls[0]}/v1/probes/{made[0]}/revoke", json={}, headers=lab.headers("reviewer"), trust_env=False)
    assert plane().status_code == 201 and plane().status_code == 429
    with psycopg.connect(OWNER_DSN, autocommit=True) as conn:      # expired, but not yet tidied up
        conn.execute("UPDATE probe SET expires_at = now() WHERE tenant_id = %s AND id = %s", (lab.tenant, made[1]))
    assert plane().status_code == 201


def test_tenants_do_not_share_a_quota(plane, tmp_path):
    (tmp_path / "other").mkdir()
    other = Lab(tmp_path / "other")
    with psycopg.connect(OWNER_DSN, autocommit=True) as conn:
        conn.execute("INSERT INTO tenant VALUES (%s)", (other.tenant,))
        for _ in range(5):
            conn.execute("""INSERT INTO probe (tenant_id, id, service, release, spec, spec_sha256, requester, hit_cap,
                            expires_at) VALUES (%s, %s, 's', 'r', '{}', 'x', 'y', 3, now() + interval '1 hour')""",
                         (other.tenant, uuid.uuid4()))
    assert plane().status_code == 201
```

### Failure drills (week 5)

Escrow full, Prometheus down, retry storm, worker killed after a grant. Setup, assertion and the usual false pass for each are in the `runtimelens-agent-escrow` skill, `references/failure-drills.md`.

## Before you put it on your résumé

- [ ] Parts 1 to 6 rewritten from a blank file.
- [ ] Each "Break it" and "Explain it" answered aloud, without notes.
- [ ] Both Part 7 features merged, with a before and after capacity table for polling.
- [ ] One bug you found and fixed yourself, with its failing test.
