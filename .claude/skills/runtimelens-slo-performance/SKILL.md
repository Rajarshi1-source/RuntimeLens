---
name: runtimelens-slo-performance
description: Handle observability, SLOs, benchmarks and performance claims for RuntimeLens. Use for any RuntimeLens work on Prometheus metrics and burn-rate alerts in ops/rules.yml, the Grafana dashboard, Loki, Tempo and OpenTelemetry correlation by trace id, the regression-aware SLO guard in control_plane/slo.py, k6 and in-process benchmarks, SDK overhead, control plane capacity, the ADR-001 scaling decision, or runbooks. Also use before writing any RuntimeLens performance number into a README, resume or interview answer, when two benchmark runs disagree, when overhead looks like zero or looks too high, or when someone asks what the SLOs are, what the 14.4 burn rate means, or why the guard does not simply stop probes when the error budget burns. Trigger on "benchmark it", "is the overhead ok" or "add a metric" in this repository. Pair with runtimelens-instrumentation-engine or runtimelens-agent-escrow for the code being measured.
---

# RuntimeLens SLOs and performance evidence

Two jobs share this skill because they share a standard: **a number is only useful if someone could prove it wrong.** Source of truth: `ops/`, `control_plane/slo.py`, `benchmarks/`, `docs/EVIDENCE.md`, plan sections 4, 11, 15, 19.

## SLOs

| SLI | Target | State |
| --- | --- | --- |
| Control plane availability | 99.9% over 30 days | Target. Alerts written |
| Arm latency | 99% within 5 s of approval | Measured since v0.2.7, `rl_arm_seconds`. Not "met": that needs 30 days |
| Evidence latency | 99% within 5 s of capture | Measured since v0.2.7, `rl_evidence_seconds`. Depends on two clocks |
| Bystander p99 increase | Under 5% | **Not demonstrated** |
| Scope violations | 0 | No error budget: you do not budget for leaking data |

Separate "target", "measured" and "met". Meeting a 30-day SLO needs 30 days.

**Burn rate.** 99.9% allows 0.1% errors. 14.4× is a 1.44% error ratio and spends 2% of a 30-day budget in one hour. Page when the 1 h **and** 5 min windows exceed it, or 6 h and 30 min exceed 6×. The long window avoids paging on blips; the short one stops the page soon after recovery.

## SLO guard

A naive guard stops probes when the budget burns, which removes debugging during the incident. This one records the error ratio at approval and revokes when **both** windows exceed `max(2 × baseline, baseline + 0.01)`.

- No reading (Prometheus down, no traffic, `NaN`) means do nothing. Expiry is the backstop. Do not treat unknown as healthy *or* as failing.
- **No errors is a reading: 0.** A counter with no 5xx yet has no 5xx series, so a plain ratio returns nothing. Up to v0.2.2 that switched the guard off for healthy services. Keep `or vector(0)` on the top half of any error ratio, never on the bottom half: no traffic must stay unknown.
- It detects coincidence, not cause. A false revoke costs a minute; that is the right way to be wrong.
- `http_requests_total` needs `service` and `code` labels, or the query returns nothing and the guard is silently blind.

## Metrics and correlation

- **Never** label a metric with a user, subject, trace, probe or event id. Each value becomes a new series. Use logs or traces.
- `rl_fleet` is a gauge computed from workers seen in the last 30 s, summed from their counters. It falls when a worker restarts, so do not use `rate()` on it.
- Scrape every replica. Each exports the same fleet gauges, so use `max by`, not `sum`, once you run two or more. The dashboard used `sum` until v0.2.7. A test now refuses that.
- One trace id links the Loki line, the Tempo trace, the evidence row and the `runtimelens.snapshot` span event. The span carries ids only. `tests/test_correlation.py` asserts that captured names and raw user ids appear in neither Loki nor Tempo. Extend it when you add telemetry.
- In Loki, `service_name` is a stream label. `trace_id` and `subject_ref` are structured metadata: filter with `| trace_id="..."`.

**A histogram knows only what finished.** `rl_arm_seconds` cannot show a worker that never armed, and `rl_evidence_seconds` cannot show a lost snapshot. So `rl_fleet{what="unanswered"}` and the burned slots are watched apart. Ask this of every latency metric you add.

**What must not count.** A worker that started after the approval was not slow, and one that waited for another probe was not either: `rl_arm_excluded_total{reason}`. The worker reports a new state within 0.1 s. Before that, the metric contained a poll that nobody waited for.

**Silence needs an alert too.** `SyncRejected` covers 4xx on sync, `SloGuardBlind` a guard without Prometheus, `ProbeUnguarded` an approval without a baseline. Every alert needs a firing case in `tests/rules_test.yml` and a runbook section. A test checks both.

After changing rules, add a case to `tests/rules_test.yml` and run `make telemetry`. After changing a panel, run `make observe && make demo-observe`. Copy each new dashboard query into a temporary rule file to check that too.

## Measuring overhead

Read `references/benchmark-protocol.md` before running or changing a benchmark.

| Tool | Answers | Cannot answer |
| --- | --- | --- |
| `micro.py` | What does one call of the hooked function cost? | Anything about threads or requests |
| `asgi_bench.py` | CPU per request, without network noise | Latency, tail behaviour |
| `http_bench.py` | Latency and CPU under real load | Small differences, on a noisy machine |
| `sync_bench.py` with `sync.js` | Polls per second one replica can serve, old version against new | The load of a real idle fleet |
| `idle_bench.py` | Polls per idle worker, and the wait for the next one | Network and arming time |

**What is known** (23 December 2026, two-core VM, CPython 3.14.6):

| | No SDK | Idle | Armed, gated | Armed, always on |
| --- | ---: | ---: | ---: | ---: |
| ns per call | 113.7 | 113.8 | 114.0 | 820.7 |
| CPU µs per request, one core | 167.6 | 169.4 | 176.3 | 175.7 |
| CPU µs per request, two cores | 166.0 | 170.2 | 179.7 | 177.9 |

- Gating saves 0.7 µs per *call*. This function runs once per request, so gating does **not** help per request here. It pays off in functions called hundreds of times.
- Three HTTP runs disagreed about the sign. The p99 cost is not established.
- The surprise was a background thread waking on another core. The hook was innocent.

**When a result pleases you, attack it.** The first run here showed the service faster *with* the SDK. Believing it would have hidden the thread cost. Before accepting "no overhead", ask how big a difference this setup could have detected.

## Capacity and ADR-001

Plan for 400 polls/s per core. v0.2 on a two-core VM: p99 6.8 ms at 400, 39.7 ms at 500. v0.2.5 on the laptop: 42.2 ms at 400, and 500 is not sustained. Never mix the two machines.

ADR-001 is built (`docs/ADR-001-adaptive-polling.md`). Idle workers poll every 4 s, so a core carries about 1,600 of them instead of 400. The saving is in the number of polls: one poll costs as much CPU as before. Compare two versions with `sync_bench.py`, `idle_bench.py` and `BEFORE=` for `asgi_bench.py`; they pair the runs.

A scaling decision needs context, options, decision, consequence and status, plus a before and after table from the same machine.

## Writing claims

| Do not write | Write |
| --- | --- |
| Zero overhead | 114.0 ns per call against 113.7 with no SDK; 5% to 8% CPU per request while armed, on a very small request |
| Faster than HyperProbe or Datadog | Nothing. It was never compared |
| Production-ready, 99.9% available | Tested lab; 99.9% is the target |
| Reduces MTTR by X% | Nothing, without real incidents |

> **Interview line.** "My microbenchmark said zero, and it was right about the hook. The real cost was a thread waking on another core. I found it because I didn't believe a result I liked."

## Done when

Raw output is committed under `benchmarks/results/`, `docs/EVIDENCE.md` states the setup and what was **not** run, and every number in the README can be traced to a file.
