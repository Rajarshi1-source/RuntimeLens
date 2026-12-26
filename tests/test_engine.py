import asyncio
import sys
import time
import types

import pytest

from demo.checkout import ACTIVE_REV, CACHE, Order, User, calculate_discount
from runtimelens.engine import Engine
from runtimelens.policy import fingerprint, resolve_code
from runtimelens.spec import subject_ref
from tests.conftest import TARGET


@pytest.fixture
def rig(lab):
    class Rig:
        now = 0.0
        events = []
    rig = Rig()
    rig.events = []
    rig.engine = Engine(lab.policy, on_capture=lambda e: rig.events.append(e) or True, clock=lambda: rig.now)
    assert rig.engine.start()
    yield rig
    rig.engine.stop()


def request(engine, user, trace="a" * 32):
    handle = engine.enter(subject_ref("salt", user), trace)
    try:
        return calculate_discount(User(user, "PREMIUM", "a@b.com"), Order(500, "INR"), CACHE, ACTIVE_REV)
    except ValueError:
        return "rejected"
    finally:
        engine.exit(handle)


def instrumented(engine):
    return sys.monitoring.get_local_events(engine.tool, resolve_code(TARGET))


def test_captures_locals_at_the_raise(lab, rig):
    """The exact bug in the brief: v0.1 hooked returns only and saw nothing here."""
    assert rig.engine.arm(lab.spec(fields=["discount", "final_price", "cached_rev"]), 60) is None
    assert request(rig.engine, "user-7842") == "rejected"
    assert rig.events[0]["values"] == {"discount": 750, "final_price": -250, "cached_rev": 1}
    assert rig.events[0]["trace_id"] == "a" * 32


def test_return_and_line_events(lab, rig):
    spec = lab.spec("guest", event="return", fields=["final_price"])
    rig.engine.arm(spec, 60)
    assert request(rig.engine, "guest") == 450
    rig.engine.disarm(spec["probe_id"], "done")
    offset = next(t for t in rig.engine.describe_targets())["raise_offsets"][0] - 1
    rig.engine.arm(lab.spec("guest", event="line", line_offset=offset, fields=["final_price"]), 60)
    request(rig.engine, "guest")
    assert [e["values"] for e in rig.events] == [{"final_price": 450}] * 2


def test_entry_gating_leaves_bystanders_uninstrumented(lab, rig):
    rig.engine.arm(lab.spec(), 60)
    for _ in range(50):
        request(rig.engine, "guest")
        assert instrumented(rig.engine) == 0
    assert rig.engine.counts["bystander_checks"] == 0 and rig.events == []
    handle = rig.engine.enter(subject_ref("salt", "user-7842"), "b" * 32)
    assert instrumented(rig.engine) != 0
    rig.engine.exit(handle)
    assert instrumented(rig.engine) == 0


def test_no_cross_user_capture_with_overlapping_requests(lab, rig):
    rig.engine.arm(lab.spec(), 60)

    async def one(i):
        user = "user-7842" if i == 77 else "user-9001"         # both raise on the same line
        handle = rig.engine.enter(subject_ref("salt", user), f"{i:032x}")
        try:
            await asyncio.sleep(0.01)                           # all 500 overlap
            calculate_discount(User(user, "", ""), Order(500, "INR"), CACHE, ACTIVE_REV)
        except ValueError:
            pass
        finally:
            rig.engine.exit(handle)

    async def everyone():
        await asyncio.gather(*(one(i) for i in range(500)))
    asyncio.run(everyone())
    assert [e["trace_id"] for e in rig.events] == [f"{77:032x}"]
    assert rig.engine.counts["bystander_checks"] > 0            # they ran while it was switched on
    assert instrumented(rig.engine) == 0


def test_limits_expiry_and_single_use(lab, rig):
    spec = lab.spec(hit_cap=2, ttl_s=30)
    rig.engine.arm(spec, 60)
    request(rig.engine, "user-7842")
    request(rig.engine, "user-7842")
    assert len(rig.events) == 1 and rig.engine.counts["rate_limited"] == 1
    for _ in range(3):
        rig.now += 1
        request(rig.engine, "user-7842")
    assert len(rig.events) == 2                                 # per-process cap
    rig.now = 30
    rig.engine.sweep()
    assert rig.engine.closed[spec["probe_id"]] == "expired"
    assert rig.engine.arm(spec, 60) == "already_used"


def test_deadline_holds_even_if_nothing_sweeps(lab, rig):
    rig.engine.arm(lab.spec(ttl_s=5), 60)
    rig.now = 5
    request(rig.engine, "user-7842")
    assert rig.events == []


@pytest.mark.parametrize("change,reason", [
    ({"fields": ["user.password"]}, "field_not_in_policy"), ({"fields": []}, "field_not_in_policy"),
    ({"target": "os:getenv"}, "target_not_in_policy"), ({"fingerprint": "0" * 64}, "code_mismatch"),
    ({"hit_cap": 99}, "limit_exceeds_policy"), ({"ttl_s": 9999}, "limit_exceeds_policy"),
    ({"event": "line", "line_offset": 4000}, "no_such_line")])
def test_policy_is_a_ceiling(lab, rig, change, reason):
    assert rig.engine.arm(lab.spec(**change), 60) == reason


def test_capture_failure_never_reaches_the_request(lab, rig, monkeypatch):
    rig.engine.arm(lab.spec(), 60)
    monkeypatch.setattr("runtimelens.engine.snapshot", lambda *a: 1 / 0)
    assert request(rig.engine, "user-7842") == "rejected"       # original outcome kept
    assert rig.engine.counts["capture_errors"] == 1


def test_overhead_breaker(lab, rig):
    spec = lab.spec()
    rig.engine.arm(spec, 60)
    probe = rig.engine.probes[spec["probe_id"]]
    probe.armed_at = time.perf_counter_ns() - 2_000_000_000     # armed 2 s ago
    probe.spent_ns = 20_000_000                                 # 1% of wall time, limit is 0.5%
    request(rig.engine, "user-7842")
    assert rig.engine.closed[spec["probe_id"]] == "overhead_breaker" and not rig.engine.probes


def test_a_line_disabled_by_one_probe_works_for_the_next(lab, rig):
    """DISABLE is remembered per location; re-arming must not inherit it."""
    first = lab.spec()
    rig.engine.arm(first, 60)
    request(rig.engine, "user-7842")
    rig.engine.disarm(first["probe_id"], "done")
    offset = rig.engine.describe_targets()[0]["raise_offsets"][0] - 1
    rig.engine.arm(lab.spec(event="line", line_offset=offset), 60)
    request(rig.engine, "user-7842")
    assert len(rig.events) == 2


def test_never_imports_a_module_to_find_a_target(lab, rig):
    lab.policy.targets["antigravity:fly"] = {"fields": {"x": {}}}
    assert rig.engine.arm(lab.spec(target="antigravity:fly", fields=["x"]), 60) == "target_not_loaded"
    assert "antigravity" not in sys.modules
    assert {"target": "antigravity:fly", "error": "KeyError"} in rig.engine.describe_targets()


def test_equal_code_in_two_files_is_two_targets(lab, rig, monkeypatch):
    """Code objects compare by content, without the file name. A copied helper took the place of the original."""
    source = "def check(total):\n    net = total - 10\n    if net < 0:\n        raise ValueError(net)\n    return net\n"
    codes, specs = {}, {}
    for name in ("billing_a", "billing_b"):
        module = types.ModuleType(name)
        exec(compile(source, f"{name}.py", "exec"), module.__dict__)
        monkeypatch.setitem(sys.modules, name, module)
        codes[name] = module.check.__code__
        lab.policy.targets[f"{name}:check"] = {"fields": {"net": {}}}
        specs[name] = lab.spec("ada" if name == "billing_a" else "bob", target=f"{name}:check", fields=["net"],
                               fingerprint=fingerprint(codes[name]))
    monkeypatch.setattr(sys.modules["billing_b"], "alias", sys.modules["billing_b"].check, raising=False)
    lab.policy.targets["billing_b:alias"] = {"fields": {"net": {}}}
    assert codes["billing_a"] == codes["billing_b"] and codes["billing_a"] is not codes["billing_b"]

    def call(user, name, total):
        handle = rig.engine.enter(subject_ref("salt", user), "a" * 32)
        try:
            sys.modules[name].check(total)
        except ValueError:
            pass
        finally:
            rig.engine.exit(handle)
        rig.now += 1
    assert [rig.engine.arm(s, 60) for s in specs.values()] == [None, None]
    same = lab.spec("eve", target="billing_b:alias", fields=["net"], fingerprint=fingerprint(codes["billing_b"]))
    assert rig.engine.arm(same, 60) == "target_busy"            # still one probe per function
    for user, name, total in (("ada", "billing_a", 1), ("bob", "billing_b", 2), ("ada", "billing_b", 3), ("bob", "billing_a", 4)):
        call(user, name, total)
    seen = [(e["probe_id"], e["values"]["net"]) for e in rig.events]
    assert seen == [(specs["billing_a"]["probe_id"], -9), (specs["billing_b"]["probe_id"], -8)]      # each inside its own scope
    rig.engine.disarm(specs["billing_a"]["probe_id"], "done")
    call("bob", "billing_b", 5)                                 # ending one leaves the other armed
    assert rig.events[2]["values"] == {"net": -5}
    assert rig.engine.counts["capture_errors"] == 0


async def async_target(total):
    await asyncio.sleep(0.01)
    net = total - 10
    if net < 0:
        raise ValueError("negative")
    return net


def test_async_functions(lab):
    """Return and raise work across an await, with 100 overlapping strangers in the same coroutine."""
    lab.policy.targets[f"{__name__}:async_target"] = {"fields": {"net": {}, "total": {}}}
    events = []
    engine = Engine(lab.policy, on_capture=lambda e: events.append(e) or True)
    assert engine.start()
    target = f"{__name__}:async_target"
    try:
        for event, total in (("return", 50), ("raise", 5)):
            spec = lab.spec("ada", target=target, event=event, fields=["net"],
                            fingerprint=fingerprint(resolve_code(target)))
            assert engine.arm(spec, 60) is None

            async def one(user, amount):
                handle = engine.enter(subject_ref("salt", user), "a" * 32)
                try:
                    await async_target(amount)
                except ValueError:
                    pass
                finally:
                    engine.exit(handle)

            async def everyone():
                await asyncio.gather(one("ada", total), *(one(f"u{i}", total + 1) for i in range(100)))
            asyncio.run(everyone())
            engine.disarm(spec["probe_id"], "done")
        assert [e["values"]["net"] for e in events] == [40, -5]
    finally:
        engine.stop()
