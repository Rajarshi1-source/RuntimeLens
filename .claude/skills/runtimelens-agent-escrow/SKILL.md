---
name: runtimelens-agent-escrow
description: Work on the RuntimeLens worker agent in runtimelens/agent.py, the background thread that pulls signed probes, verifies them and commits escrowed snapshots. Use for any RuntimeLens task on polling and sync, adaptive poll intervals (ADR-001), two-phase capture, disclosure slots, leases, the watchdog, the kill switch, backoff and jitter, fleet-wide hit limits, probe states such as armed, waiting, refused or control_plane_lost, or behaviour when the control plane is slow, hung, hostile or gone. Also use for its failure tests, for example worker killed after a grant or escrow full, and for symptoms such as workers that stop arming after days of uptime, a revoked probe that keeps firing, too many snapshots across pods, or a kill switch that reacts late. Reach for it whenever someone asks how 100 RuntimeLens pods share 3 captures. Pair with runtimelens-control-plane for the other end of each call and runtimelens-postgres-store for how a slot is granted.
---

# RuntimeLens agent and escrow

One `Agent` thread per application process. It treats the control plane as an **untrusted courier**: useful for delivery, never for authority. Source of truth: `runtimelens/agent.py`, plan sections 6.3, 6.4, 10, 13.

## The central idea

| Design | Fleet limit | Rare failure on an unlucky pod |
| --- | --- | --- |
| Cap per process | Broken: 3 × 100 pods = 300 | Captured |
| Permit before reading | Exact | Missed if that pod holds no permit |
| **Escrow, permit before disclosure** | Exact for what leaves the process | Captured |

A match is copied into a 32-item queue at once. The agent asks for a slot, and sends the snapshot only if one is granted. Otherwise the copy is destroyed. **The limit is on disclosure, not on reading.** Say this precisely: each process may briefly hold up to `hit_cap` copies.

A crash between grant and upload burns the slot. The system under-reports and never over-discloses. Do not "fix" this by returning slots, because the control plane cannot tell a dead worker from a slow one.

## Two threads, and why

| Thread | Does | Must never |
| --- | --- | --- |
| Agent | `_sync`, then `_commit` as events arrive | Be relied on for safety: a network call can hang it for seconds |
| Watchdog | Expiry, lease, kill switch, every 0.25 s while something is armed | Touch the network |

The kill switch once lived on the agent thread, so a hung control plane delayed it. Keep safety limits off any thread that does I/O.

The watchdog sleeps on an event while nothing is armed. Waking threads measurably slowed the serving thread across cores (plan section 19). Avoid adding periodic wake-ups, and re-measure if you must.

## Sync

One POST carries heartbeat, state changes, counters and targets, and returns the desired probes. The agent then reconciles like a kubelet:

1. Armed here but not in the reply: disarm as `withdrawn`. This is how revocation arrives.
2. New: verify signature, tenant, service, release. Then `engine.arm` checks policy and fingerprint.
3. `target_busy`, `target_not_loaded`, `monitoring_unavailable`: report `waiting:` and retry, because these can clear.
4. Any other refusal is permanent for that probe id: `refused:<reason>`.

Never send a request from the customer's thread. Never arm before verifying.

### Known v0.2 defect: check before you build on it

v0.2 sends every finished probe on each sync. The API accepts at most 500 states, so after about 500 finished probes every sync gets 422 and that worker can never arm again. If `agent.py` has no `self.reported`, it still has the bug. The fix sends only states that changed since the last accepted sync, in batches, and marks them reported **after** a 200. `tests/test_regressions_v021.py` covers it.

It was hard to notice because the agent swallows sync errors and the alerts counted only 5xx. `SyncRejected` covers it since v0.2.7. Look for `rl_api_requests_total{route="/v1/agent/sync",code="422"}`, and for a worker missing from `rl.py targets`. A fix reaches a worker only when its process restarts.

## Time

| Value | Default | Rule |
| --- | --- | --- |
| Poll interval, busy | 1 s ± 20% | Jitter stops synchronised polling |
| Poll interval, idle | 4 s ± 20% | At most 4.8 s, so arming stays inside its 5 s target |
| New state to report | 0.1 s | An operator waits for `armed`, and `rl_arm_seconds` ends there. Only after a successful poll: never during backoff or with the kill file present, or the worker hurries for ever |
| Backoff | Doubles to at most half the lease | That alone is not enough: with jitter it is 9 s, so an 8 s outage cost a third of the workers their lease (D-17). While the lease runs, `_sync_if_due` also tries before it ends, then at the normal pace. Check any change at 8 s **and** 12 s |
| Lease | 15 s | No successful sync for this long: disarm all |
| Request timeout | 2 s | |
| Expiry | Smaller of signed expiry and signed TTL | Converted once to a monotonic deadline |

Use `time.monotonic()` for every duration. Wall time appears once, when reading the signed `expires_at`.

## ADR-001, adaptive polling (built in v0.2.5, `docs/ADR-001-adaptive-polling.md`)

Poll every 4 s when idle and every second when busy. `_pace` decides. Things that go wrong if you change it:

- "Busy" includes probes that are **waiting**, not only armed ones. Otherwise a busy target is retried slowly.
- "Busy" also includes a **state change not yet reported**. After a revoke the agent has no probes, so it would go idle and tell the control plane about it 5 s later. `rl.py show` would keep saying `armed`, and `test_revoke_and_kill_switch` fails.
- Cap **both** intervals at half the lease, as backoff already is. Otherwise a policy with a short lease disarms healthy workers.
- After arming, the *next* sync must already use the fast interval, or revocation is slow at the worst time.
- Backoff should grow from the current interval but keep its cap.
- Fleet views treat a worker as live for 30 s. Keep the idle interval far below that.
- First-probe arm latency is about the idle interval. `rl.py approve` waits until the live workers have answered, because a failure reproduced earlier is missed. A probe with a TTL near 5 s can expire before an idle worker sees it.
- `stop()` must wake the thread, or a slower poll means a slower shutdown for the service.
- A test that needs the fast pace must make its worker busy. The fleet drill offers a waiting probe for that.
- Keep both intervals configurable. Tests pass small values.

**Forgetting finished probes.** `engine.closed` is what stops a finished probe from being armed again. `_forget` drops an entry only when it was reported, is no longer offered, and its signed expiry passed at least 300 s ago, so a host clock that steps back cannot revive it. Refusals can go sooner, because an offered probe is checked again.

## When the other side misbehaves

| Situation | Expected |
| --- | --- |
| Refused connection or 5xx | Backoff. Disarm at the lease |
| Hangs | 2 s timeout; the watchdog keeps enforcing limits |
| Sends forged or altered probes | Refused locally, reason reported |
| Hides a revocation | Bounded by the signed expiry |
| Grants extra slots | Bounded by `hit_cap` per process |
| Restarts | New approvals arm without restarting workers; finished probes stay finished |

## Changing `_commit`

- Keep the same `event_id` on every retry. A lost reply then returns the same slot.
- Stop on any 4xx. Retrying a 409 only adds load.
- Call `_sync_if_due` between attempts. Without it, three slow attempts can outlast the lease (D-18).
- Three attempts, then destroy and count `escrow_destroyed`. Never keep evidence for later.

## Failure drills

All are in `tests/test_failure_drills.py`. Read `references/failure-drills.md` before changing or adding one. It has the setup, the assertion that matters and the usual false pass for each.

> **Interview line.** "Three captures and a hundred pods gives you 300 with a naive limit. I limit what leaves the process, not what is read, so the pod that sees the rare failure never has to be lucky."

## Done when

`python -m pytest tests/test_end_to_end.py` passes with PostgreSQL configured, and you have tested the change with the control plane stopped, hung and restarted.
