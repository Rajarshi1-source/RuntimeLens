# Failure drills

These are built, in `tests/test_failure_drills.py`. Plan section 13.1 listed the four behaviours as designed but not tested. Use the fixtures in `tests/conftest.py` (`lab`, `spawn`, `wait_for`) and `World` and `buy` in `tests/test_end_to_end.py`.

## 1. Escrow full

**Claim.** A full queue drops the snapshot and the request is unaffected.
**Setup.** Build an `Agent`, replace `escrow` with `queue.Queue(maxsize=1)`, call `engine.start()` but do not start the thread, so nothing drains. Arm with `hit_cap=3` and set `engine.MIN_INTERVAL_S = 0`.
**Assert.** The function's result is unchanged on every call, `counts["captured"] == 1`, `counts["escrow_dropped"] == 2`.
**False pass.** Leaving the rate limit on. You then measure `rate_limited`, not a full queue.

## 2. Prometheus down

**Claim.** The SLO guard has no reading and does nothing. The probe still expires.
**Setup.** A stub Prometheus that answers at approval and then stops. Arm with `ttl_s=5`. Check that `baseline_error_ratio` is a number first.
**Assert.** The state is `active` after several housekeeping ticks, then `expired`, never `revoked`. Also unit-test `SloGuard.regressed("checkout", 0.1)` is False with a dead URL.
**False pass.** A URL that is empty or dead from the start. Then there is no baseline, and the guard returns before it asks.

## 3. Retry storm

**Claim.** After an outage, workers come back spread out rather than together.
**Setup.** Run many `Agent` objects against a stub that records arrival times. Refuse for a while, then accept.
**Assert.** The busiest 100 ms window holds a small share of the agents, and none gives up before its lease.
**False pass.** Starting the agents over several seconds. Start them together, or the spread comes from your loop.
**Note.** Test two outages, 8 s and 12 s of a 15 s lease. A fix that looked right at 8 s was worse than none at 12 s.

## 4. Worker killed after a grant

**Claim.** The slot is burned; nothing extra is disclosed.
**Setup.** Put a small proxy or stub between worker and control plane that forwards `/permits` and stalls on `/evidence`. When the stall starts, `worker.kill()`.
**Assert.** `allocated == 1`, no evidence row, and with `hit_cap=1` a second worker's match is refused.
**False pass.** `terminate()` instead of `kill()`. A clean shutdown is a different path.

## General rules

- Check the customer's result in every drill. It is rule 1.
- Wait for a condition with `wait_for`. Fixed sleeps make these tests flaky.
- Stop only processes the fixture started.
- Break the behaviour once and watch the test fail before trusting it.
