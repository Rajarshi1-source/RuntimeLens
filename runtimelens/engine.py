"""The instrumentation engine: sys.monitoring, entry gating, limits, and the overhead breaker.

Entry gating is the main idea. A conditional probe normally charges every request for the condition
check. Here the request middleware knows the subject before the handler runs, so the engine switches
the event on when a matching request enters and off when the last one leaves. While no matching
request is in flight the target function runs uninstrumented.
"""
import contextvars
import dis
import os
import sys
import threading
import time
import uuid
from collections import Counter

from .capture import snapshot
from .policy import Policy, fingerprint, resolve_code
from .telemetry import current_trace_id, link

mon = sys.monitoring
_scope = contextvars.ContextVar("runtimelens_scope", default=None)


class Probe:
    def __init__(self, spec, code, lines, deadline):
        self.spec, self.code, self.lines, self.deadline = spec, code, lines, deadline
        self.key = os.urandom(32)                      # for "hash" fields; dies with the probe
        self.event = mon.events.PY_RETURN if spec["event"] == "return" else mon.events.LINE
        self.remaining = spec["hit_cap"]
        self.next_at = 0.0
        self.inflight = 0
        self.armed_at = time.perf_counter_ns()
        self.spent_ns = 0


class Engine:
    MIN_INTERVAL_S = 0.2

    def __init__(self, policy: Policy, on_capture=None, clock=time.monotonic, gate=True):
        self.policy, self.clock, self.gate = policy, clock, gate
        self.on_capture = on_capture or (lambda event: True)
        self.lock = threading.RLock()
        self.tool = None
        self.probes: dict[str, Probe] = {}
        self.by_code: dict[int, Probe] = {}            # by id(): equal code in two files is still two functions
        self.by_subject: dict[str, tuple] = {}
        self.closed: dict[str, str] = {}               # probe_id -> why it ended; never re-armed
        self.counts = Counter()
        self._described: dict[str, tuple] = {}         # target -> (code, description), recomputed on reload

    # -- lifecycle -------------------------------------------------------------------------------
    def start(self) -> bool:
        for slot in (3, 4):                            # 0, 1, 2 and 5 are reserved by convention
            try:
                mon.use_tool_id(slot, "RuntimeLens")
            except ValueError:
                continue
            self.tool = slot
            mon.register_callback(slot, mon.events.PY_RETURN, self._on_return)
            mon.register_callback(slot, mon.events.LINE, self._on_line)
            return True
        return False                                   # the application still runs, without probes

    def stop(self):
        with self.lock:
            for probe_id in list(self.probes):
                self.disarm(probe_id, "stopped")
            if self.tool is not None:
                mon.register_callback(self.tool, mon.events.PY_RETURN, None)
                mon.register_callback(self.tool, mon.events.LINE, None)
                mon.free_tool_id(self.tool)
                self.tool = None

    def describe_targets(self) -> list[dict]:
        out = []
        for name, target in self.policy.targets.items():
            try:
                code = resolve_code(name)
                known = self._described.get(name)
                if known and known[0] is code:
                    out.append(known[1])
                    continue
                self._described[name] = code, (row := {"target": name, "fingerprint": fingerprint(code),
                            "raise_offsets": sorted(n - code.co_firstlineno for n in _raise_lines(code)),
                            "fields": {f: {"exposure": r.get("exposure", 1), "action": r.get("action", "raw")}
                                       for f, r in target["fields"].items()}})
                out.append(row)
            except (KeyError, AttributeError) as error:
                out.append({"target": name, "error": type(error).__name__})
        return out

    def arm(self, spec: dict, ttl_s: float) -> str | None:
        """Arm an already verified spec. Returns a refusal reason, or None on success."""
        policy = self.policy
        if self.tool is None:
            return "monitoring_unavailable"
        if spec["target"] not in policy.targets:
            return "target_not_in_policy"
        rules = policy.fields(spec["target"])
        if not spec["fields"] or not set(spec["fields"]) <= set(rules):
            return "field_not_in_policy"
        if not 1 <= spec["hit_cap"] <= policy.max_hits or not 1 <= spec["ttl_s"] <= policy.max_ttl_s:
            return "limit_exceeds_policy"
        try:
            code = resolve_code(spec["target"])
        except (KeyError, AttributeError):
            return "target_not_loaded"
        if fingerprint(code) != spec["fingerprint"]:
            return "code_mismatch"
        lines = frozenset()
        if spec["event"] == "raise":
            lines = _raise_lines(code)
        elif spec["event"] == "line":
            lines = frozenset({code.co_firstlineno + spec["line_offset"]})
        if spec["event"] != "return" and not lines & {n for *_, n in code.co_lines()}:
            return "no_such_line"
        with self.lock:
            if spec["probe_id"] in self.closed or spec["probe_id"] in self.probes:
                return "already_used"
            if id(code) in self.by_code:
                return "target_busy"
            probe = Probe(spec, code, lines, self.clock() + min(ttl_s, spec["ttl_s"]))
            self.probes[spec["probe_id"]] = probe
            self.by_code[id(code)] = probe             # the probe holds the code, so the id stays taken
            self._index()
            if not self.gate:
                self._switch(probe, True)
        return None

    def disarm(self, probe_id: str, why: str):
        with self.lock:
            probe = self.probes.pop(probe_id, None)
            if probe is None:
                return
            self.closed[probe_id] = why
            self.by_code.pop(id(probe.code), None)
            self._index()
            self._switch(probe, False)

    def sweep(self):
        """Expire on the local clock. Works with no traffic and no control plane."""
        now = self.clock()
        for probe_id, probe in list(self.probes.items()):
            if now >= probe.deadline:
                self.disarm(probe_id, "expired")

    def _index(self):
        table = {}
        for probe in self.probes.values():
            table.setdefault(probe.spec["subject_ref"], []).append(probe)
        self.by_subject = {k: tuple(v) for k, v in table.items()}   # swapped atomically

    def _switch(self, probe: Probe, on: bool):
        if self.tool is not None:
            mon.set_local_events(self.tool, probe.code, probe.event if on else 0)

    # -- request scope ---------------------------------------------------------------------------
    def enter(self, subject_ref: str | None, trace_id: str):
        matched = self.by_subject.get(subject_ref, ()) if self.by_subject else ()
        token = _scope.set((subject_ref, trace_id, set()) if matched else None)
        if matched and self.gate:
            with self.lock:
                for probe in matched:
                    probe.inflight += 1
                    if probe.inflight == 1 and probe.spec["probe_id"] in self.probes:
                        self._switch(probe, True)
        return token, matched

    def exit(self, handle):
        token, matched = handle
        if matched and self.gate:
            with self.lock:
                for probe in matched:
                    probe.inflight -= 1
                    if probe.inflight == 0 and probe.spec["probe_id"] in self.probes:
                        self._switch(probe, False)
        _scope.reset(token)

    # -- callbacks, on the application's thread --------------------------------------------------
    def _on_line(self, code, line):
        probe = self.by_code.get(id(code))
        if probe is None:
            return None
        if line not in probe.lines:
            return mon.DISABLE                         # stop paying for the other lines
        self._observe(probe, code, sys._getframe(1))
        return None

    def _on_return(self, code, _offset, _value):
        probe = self.by_code.get(id(code))
        if probe is not None:
            self._observe(probe, code, sys._getframe(1))

    def _observe(self, probe: Probe, code, frame):
        started = time.perf_counter_ns()
        try:
            scope = _scope.get()
            spec = probe.spec
            if scope is None or scope[0] != spec["subject_ref"]:
                self.counts["bystander_checks"] += 1
                return
            if spec["probe_id"] in scope[2]:           # at most one snapshot per request
                return
            now = self.clock()
            with self.lock:
                if now >= probe.deadline or probe.remaining <= 0:
                    return
                if now < probe.next_at:
                    self.counts["rate_limited"] += 1
                    return
                probe.remaining -= 1
                probe.next_at = now + self.MIN_INTERVAL_S
            scope[2].add(spec["probe_id"])
            if frame.f_code is not code:
                raise RuntimeError("unexpected frame")
            values = snapshot(frame.f_locals, spec["fields"], self.policy.fields(spec["target"]), probe.key)
            event = {"event_id": str(uuid.uuid4()), "probe_id": spec["probe_id"], "trace_id": current_trace_id() or scope[1],
                     "captured_at": time.time(), "values": values}
            self.counts["captured" if self.on_capture(event) else "escrow_dropped"] += 1
            link(event)
        except Exception:                              # evidence may be lost; the request may not
            self.counts["capture_errors"] += 1
        finally:
            del frame
            self._charge(probe, time.perf_counter_ns() - started)

    def _charge(self, probe: Probe, cost_ns: int):
        """Overhead breaker: cap callback time as a share of wall time since arming."""
        probe.spent_ns += cost_ns
        elapsed = time.perf_counter_ns() - probe.armed_at
        if elapsed > 1_000_000_000 and probe.spent_ns > elapsed * self.policy.max_overhead_ratio:
            self.counts["breaker_trips"] += 1
            self.disarm(probe.spec["probe_id"], "overhead_breaker")


def _raise_lines(code) -> frozenset:
    return frozenset(i.positions.lineno for i in dis.get_instructions(code)
                     if i.opname == "RAISE_VARARGS" and i.positions and i.positions.lineno)
