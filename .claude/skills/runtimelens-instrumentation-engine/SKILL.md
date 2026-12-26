---
name: runtimelens-instrumentation-engine
description: Build, extend, rewrite or debug the in-process SDK of RuntimeLens, the Python production-debugging capstone, meaning engine.py, capture.py, middleware.py, policy.py and attach.py. Use for any RuntimeLens work on sys.monitoring hooks, return, raise and line probes, entry gating, reading locals from a live frame, secret redaction, hash or length fields, the service policy allowlist, code fingerprints, the overhead breaker, attaching to a running process with sys.remote_exec (PEP 768), or porting the SDK to Django, Celery or Python 3.15. Also use when a RuntimeLens probe is armed but captures nothing, captures the wrong user, raises inside a customer request, or reports code_mismatch or target_not_loaded, and when rebuilding the engine from a blank file in week 2 or 3 of the plan, even if the user only says "my probe never fires". Pair with runtimelens-agent-escrow for what happens to a snapshot after capture, and runtimelens-slo-performance before claiming anything about overhead.
---

# RuntimeLens instrumentation engine

This code runs on a customer's request thread, inside someone else's process. Two rules follow, in this order, and they settle most design questions:

1. **Never change the outcome of the request.** Losing evidence is fine.
2. **Never read outside the signed scope.**

Source of truth: `runtimelens/` in the repository, plan sections 6.2, 6.5, 6.7. Read the file before editing it; this skill explains the reasons, not every line.

## Files

| File | Job |
| --- | --- |
| `engine.py` | Tool registration, arming, gating, callbacks, breaker |
| `capture.py` | Read a dotted path safely, then minimise the value |
| `middleware.py` | Work out the subject, open and close the gate |
| `policy.py` | Allowlist, limits, `resolve_code`, `fingerprint` |
| `telemetry.py` | Put ids, never values, on the current OpenTelemetry span |
| `attach.py` | PEP 768 bootstrap. Read `references/pep768-attach.md` before touching it |

## How a capture works

1. `LensMiddleware` reads the subject header, hashes it with the policy salt, and looks it up in `engine.by_subject`. No match: call the app and do nothing else.
2. On a match, `engine.enter` sets a `ContextVar` and turns the event on for that one code object if it is the first matching request in flight.
3. The function returns, raises or reaches a line. CPython calls `_on_return` or `_on_line`.
4. `_observe` checks, in order: subject, already captured in this request, deadline, remaining hits, rate, frame identity. Only then does it touch locals.
5. `engine.exit` turns the event off when the last matching request leaves.

## Things that look wrong but are deliberate

**The callback checks the subject even though the gate already did.** Requests overlap. While the target user's request is in flight, a stranger can run the same function and hit the hook. The gate is for speed; the `ContextVar` is for correctness. Removing the second check leaks another customer's data, and only a concurrency test will notice.

**`raise` probes use LINE events.** A function that raises never fires `PY_RETURN`. v0.1 hooked returns only and captured nothing on the bug in the project brief. LINE fires *before* the line runs, so at a `raise` every local is still there. `_raise_lines` finds those lines from `RAISE_VARARGS` in the bytecode.

**`_on_line` returns `DISABLE` for other lines.** They then cost nothing. Turning events off and on again re-enables them. Never call `sys.monitoring.restart_events()`: it affects every tool in the process, including coverage and debuggers.

**`resolve_code` never imports.** Importing would run module code in production. Worse, a module already loaded as `__main__` would be imported a second time, and the probe would arm on a copy nobody calls. A target that is not in `sys.modules` reports `waiting:target_not_loaded`.

**`by_code` is keyed by `id(code)`.** Code objects compare by content and ignore the file name, so a copied function would count as the original. The probe holds the code object, so the id cannot be reused.

**Tool ids 3 and 4 only.** 0, 1, 2 and 5 are reserved for debuggers, coverage, profilers and optimisers. If both are taken, `start()` returns False and the app runs without probes.

## Safe capture

Reading `order.total` with `getattr` can run a property: a query, a lock, a side effect. So:

- Use `_lookup`, not `getattr` and not `inspect.getattr_static`: the latter compares and hashes the owner's class, which runs its metaclass. For the same reason compare types with `is`, never with `in` or `==`. Refuse anything whose type defines `__get__` (looked up in the MRO dictionaries: `hasattr` on a type runs its metaclass), except `__slots__` members, which are read through the C descriptor.
- Use `type(x) is dict`, not `isinstance`. A subclass can override `__getitem__`.
- Never call `repr`, `str`, `==`, `bool` or a serialiser on an unknown object. Check `type(value)` first.
- Return only `int`, `float`, `bool`, `str`, `None`, and `Decimal` wrapped as `{"decimal": "500.00"}`. v0.2 returned it as plain text, and the judge then compared amounts alphabetically. If `minimise` has no `"decimal"` wrapper, that bug is still there.
- Never do arithmetic on a `Decimal`, `normalize()` included. It rounds to the service's context and sets flags there. Work on the digits.
- A path through `None` is a gap (`not_present`), not the value `None`.
- Record a gap as `{"withheld": reason}`. A silent omission looks like "the value was empty" and misleads the diagnosis.
- On 3.13 and later `frame.f_locals` is a write-through proxy. Read from it, never write to it or keep it, and `del frame` when done.

**When someone needs a computed value,** do not relax the rule. Allowlist the stored attribute behind the property, or have the application assign the result to a local before the raise. A policy change can do the first; the second needs an ordinary deploy.

Secret patterns are a second net. The allowlist is the control. When adding a pattern, add the matching case to `test_secret_shapes_are_withheld`.

## Adding a new event or target type

1. Write the failing test in `tests/test_engine.py` first, including one overlapping request from another user.
2. Resolve locations when arming, not in the callback.
3. Keep the subject check first in the callback. It is the path most calls take.
4. Wrap everything in the existing `try/except` that counts `capture_errors`.
5. Confirm the events are off afterwards: `sys.monitoring.get_local_events(tool, code) == 0`.

**Python 3.15** makes `PY_UNWIND` usable per code object, which catches exceptions that start deeper in the stack. Guard it with a version check; 3.12 to 3.14 raise `ValueError` if you pass it to `set_local_events`.

**Another framework** needs only a new way to open the scope: work out the subject, call `enter`, and call `exit` in a `finally`. The engine does not change. Clear the scope when handing work to a background task, because `ContextVar` values are copied into it.

## A probe is armed but nothing is captured

| Check | Why |
| --- | --- |
| Worker state from `rl.py show` | `waiting:` and `refused:` already name the reason |
| Did the failure recur for *that* subject? | Compare `rl.py ref <user>` with `subject_ref` in the error log |
| Is the subject header set before this middleware runs? | A gateway or auth layer may add it later |
| Is the raise in a callee? | Target the function that contains the `raise` |
| Is the function a generator? | Untested. Plain and `async def` functions work |
| `rate_limited`, `escrow_dropped`, `capture_errors` counters | Captured, then dropped |

## Limits to state plainly

CPython with the GIL only. One probe per function at a time. Starlette and FastAPI over HTTP. Free-threaded builds are unsupported: `by_code`, `by_subject` and the counters rely on the GIL.

## Why not

| Alternative | Reason |
| --- | --- |
| `sys.settrace` | Per thread, traces far more than one function, conflicts with debuggers |
| Rewriting bytecode | Breaks tracebacks and other tools; hard to undo safely under load |
| eBPF or a sidecar | Python locals live in interpreter structures that change between versions |
| `eval` of a user expression | Arbitrary code execution in production |

> **Interview line.** "The gate makes it fast. The ContextVar makes it correct. If I had to delete one, I'd delete the gate."

## Done when

`python -m pytest tests/test_engine.py tests/test_capture_and_spec.py` passes on 3.12, 3.13 and 3.14, and the new test fails when you remove the change.
