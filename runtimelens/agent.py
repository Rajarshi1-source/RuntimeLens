"""Background agent: pulls signed probes, verifies them locally, and commits escrowed snapshots.

Two-phase capture. A match is copied into a small in-process escrow at once, so a rare failure is
not missed while asking for permission. It leaves the process only after the control plane grants
one of the probe's fleet-wide disclosure slots. No slot means the copy is destroyed.
"""
import json
import math
import os
import queue
import random
import sys
import threading
import time
import urllib.error
import urllib.request
import uuid

from .engine import Engine
from .policy import Policy
from .spec import verify_approval

MAX_STATES = 200                                       # per sync; the rest follow on the next one
TIMEOUT_S = 2
REPORT_S = 0.1                                         # from a new state to telling the control plane
CLOCK_JUMP_S = 300                                     # how far a host clock may step back and still be safe


class Agent(threading.Thread):
    def __init__(self, policy: Policy, url: str, token="", interval_s=1.0, idle_interval_s=4.0,
                 gate=True, token_file=""):
        super().__init__(name="runtimelens-agent", daemon=True)
        self.policy, self.url, self.token, self.interval_s = policy, url.rstrip("/"), token, interval_s
        self.idle_interval_s, self.token_file = idle_interval_s, token_file
        self.boot_id = str(uuid.uuid4())
        self.escrow: queue.Queue = queue.Queue(maxsize=32)
        self.engine = Engine(policy, on_capture=self._offer, gate=gate)
        self.refused: dict[str, str] = {}
        self.waiting: dict[str, str] = {}              # verified, but cannot be armed yet
        self.reported: dict[str, str] = {}             # states the control plane has already stored
        self.expires: dict[str, float] = {}            # signed expiry of every probe armed here
        self.stopping = threading.Event()
        self.armed = threading.Event()
        self.last_ok = time.monotonic()
        self.next_sync = 0.0
        self.failures = 0
        self.kill_file = os.getenv("RL_KILL_FILE", "/tmp/runtimelens.kill")

    def _offer(self, event) -> bool:
        try:
            self.escrow.put_nowait(event)
            return True
        except queue.Full:                             # never block the request
            return False

    def _call(self, path: str, body: dict) -> tuple[int, dict]:
        if self.token_file:                            # each time: Kubernetes replaces the token while we run
            with open(self.token_file, encoding="utf-8") as handle:
                self.token = handle.read().strip()
        request = urllib.request.Request(self.url + path, json.dumps(body).encode(), method="POST", headers={
            "Authorization": "Bearer " + self.token, "Content-Type": "application/json"})
        try:
            with urllib.request.urlopen(request, timeout=TIMEOUT_S) as response:
                return response.status, json.loads(response.read() or b"{}")
        except urllib.error.HTTPError as error:
            error.read()
            return error.code, {}

    def _watch(self):
        """Safety limits on their own thread: a hung control plane call must not delay them.

        Sleeps while nothing is armed, because every wake-up disturbs the serving thread a little.
        """
        while not self.stopping.wait(0.25):
            if not self.engine.probes:
                self.armed.clear()
                if not self.engine.probes:             # re-check: arming sets the event after adding
                    self.armed.wait()
                continue
            self.engine.sweep()
            if os.path.exists(self.kill_file):         # break-glass switch, no network needed
                self._disarm_all("kill_switch")
            elif time.monotonic() - self.last_ok > self.policy.lease_s:
                self._disarm_all("control_plane_lost")

    def run(self):
        self.engine.start()
        threading.Thread(target=self._watch, name="runtimelens-watchdog", daemon=True).start()
        while not self.stopping.is_set():
            self._sync_if_due()
            try:
                event = self.escrow.get(timeout=max(0.02, self.next_sync - time.monotonic()))
            except queue.Empty:
                continue
            if event is not None:                      # None only wakes this thread, see stop()
                self._commit(event)

    def _sync_if_due(self):
        if time.monotonic() < self.next_sync:
            return
        asked = not os.path.exists(self.kill_file)
        try:
            if asked:
                self._sync()
            self.last_ok, self.failures = time.monotonic(), 0
        except Exception:
            self.failures += 1
        pace = self._pace()                            # after the sync, so arming speeds up the very next one
        delay = min(pace * 2 ** min(self.failures, 4), self.policy.lease_s / 2)
        # Half the lease, plus jitter, can overshoot what is left of it. So try again before it ends, and
        # then at the normal pace until it has ended. Only after that is there nothing left to save.
        gone = time.monotonic() - self.last_ok
        if gone < self.policy.lease_s:
            delay = min(delay, max((self.policy.lease_s - TIMEOUT_S - gone) / 1.2, pace))
        if asked and not self.failures and self._news():
            delay = min(delay, REPORT_S)               # an operator waits for `armed`, and rl_arm_seconds ends there
        self.next_sync = time.monotonic() + delay * random.uniform(0.8, 1.2)

    def _news(self) -> dict[str, str]:
        """States the control plane does not know yet."""
        states = {p: "armed" for p in self.engine.probes} | self.engine.closed | self.refused | self.waiting
        return {p: s for p, s in states.items() if self.reported.get(p) != s}

    def _pace(self) -> float:
        """ADR-001: seconds until the next poll, before backoff and jitter."""
        # A waiting probe may be armable any moment, and an unreported state would leave `armed` on the operator's screen.
        busy = self.engine.probes or self.waiting or self._news()
        return self.interval_s if busy else self.idle_interval_s

    def _disarm_all(self, why):
        for probe_id in list(self.engine.probes):
            self.engine.disarm(probe_id, why)

    def _sync(self):
        engine = self.engine
        news = dict(list(self._news().items())[:MAX_STATES])       # the API caps a sync at 500 states
        status, body = self._call("/v1/agent/sync", {
            "boot_id": self.boot_id, "service": self.policy.service, "release": self.policy.release,
            "python": sys.version.split()[0], "targets": engine.describe_targets(),
            "states": news, "counters": dict(engine.counts)})
        if status != 200:
            raise ConnectionError(status)
        self.reported.update(news)
        wanted = {item["spec"]["probe_id"]: item for item in body["probes"]}
        for probe_id in list(engine.probes):
            if probe_id not in wanted:
                engine.disarm(probe_id, "withdrawn")
        self.waiting = {}
        for probe_id, item in wanted.items():
            if probe_id in engine.probes or probe_id in engine.closed or probe_id in self.refused:
                continue
            why = self._refusal(item["spec"], item["approval"])
            if why is None:
                self.expires[probe_id] = item["approval"]["expires_at"]
                why = engine.arm(item["spec"], item["approval"]["expires_at"] - time.time())
                self.armed.set()
            if why in ("target_busy", "target_not_loaded", "monitoring_unavailable"):
                self.waiting[probe_id] = "waiting:" + why      # retried on every sync
            elif why:
                self.refused[probe_id] = "refused:" + why
        self._forget(wanted)

    def _forget(self, wanted):
        """Drop what has been reported and is no longer offered, or a worker would remember every probe for life.

        A finished probe must never be armed again. Its entry is what prevents that, until the signature is
        too old for _refusal to accept.
        """
        for probe_id, state in list(self.refused.items()):
            if probe_id not in wanted and self.reported.get(probe_id) == state:
                del self.refused[probe_id]             # offered again, it is checked again
        for probe_id, state in list(self.engine.closed.items()):
            useless = self.expires.get(probe_id, math.inf) + CLOCK_JUMP_S < time.time()
            if useless and probe_id not in wanted and self.reported.get(probe_id) == state:
                del self.engine.closed[probe_id]
        known = wanted.keys() | self.engine.probes.keys() | self.engine.closed.keys() | self.refused.keys()
        self.reported = {p: s for p, s in self.reported.items() if p in known}
        self.expires = {p: t for p, t in self.expires.items() if p in known}

    def _refusal(self, spec, approval) -> str | None:
        """Local verification. The control plane is treated as an untrusted courier."""
        why = verify_approval(self.policy.reviewers, spec, approval, time.time())
        if why:
            return why
        if (spec["tenant"], spec["service"]) != (self.policy.tenant, self.policy.service):
            return "wrong_service"
        return None if spec["release"] == self.policy.release else "wrong_release"

    def _commit(self, event):
        """Ask for a slot, then disclose. Same event_id on retry, so a lost reply costs nothing."""
        for attempt in range(3):
            if os.path.exists(self.kill_file):         # break-glass stops disclosure, not only arming
                break
            try:
                status, body = self._call("/v1/agent/permits", {
                    "probe_id": event["probe_id"], "event_id": event["event_id"], "boot_id": self.boot_id})
                if status == 201 and os.path.exists(self.kill_file):
                    break                              # pulled while the permit call was in flight
                if status == 201:
                    status, _ = self._call("/v1/agent/evidence", {
                        **event, "boot_id": self.boot_id, "slot": body["slot"]})
                if status == 201:
                    self.engine.counts["disclosed"] += 1
                    return
                if status < 500:
                    break
            except Exception:
                pass
            if self.stopping.wait(0.2 * 2 ** attempt * random.uniform(0.5, 1.5)):
                break
            self._sync_if_due()                        # three slow attempts could outlast the lease
        self.engine.counts["escrow_destroyed"] += 1

    def stop(self):
        self.stopping.set()
        self.armed.set()
        self._offer(None)                              # it may be asleep until the next poll
        self.join(timeout=5)
        self.engine.stop()


def start(policy_path: str, url: str, token="", **options) -> Agent:
    agent = Agent(Policy.load(policy_path), url, token, **options)
    agent.start()
    return agent


def instrument(app, policy_path: str, url: str, token="", **options) -> Agent:
    """The normal install: one call while building a Starlette or FastAPI app. In Kubernetes pass token_file, not token."""
    from .middleware import LensMiddleware
    agent = start(policy_path, url, token, **options)
    app.add_middleware(LensMiddleware, engine=agent.engine)
    return agent
