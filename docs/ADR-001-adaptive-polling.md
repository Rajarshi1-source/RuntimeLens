# ADR-001: lengthen the poll interval before adding a cache

**Status:** implemented in v0.2.5, 26 December 2026. **Chosen idle interval: 4 s.** The original text is in section 11.2 of [Rev 2](../RuntimeLens_Implementation_Plan_REV2.md), which still says "Designed" and 5 s.

## Context

Every worker asked the control plane for work every second, and every poll rewrote the worker's row. 2,000 workers meant 2,000 requests/s, although almost none of them had a probe.

## Options

| Option | Why, or why not |
| --- | --- |
| More replicas | Cost grows with the fleet, and the database becomes the limit |
| Redis for the list of active probes | Another system to run, and the heartbeat write remains |
| **Poll slowly while there is nothing to do** | No new system. The price is a later first arm |

## Decision

A worker polls every second while it is busy and every 4 s while it is idle, both ± 20%. It is busy while a probe is armed, a probe is waiting, or a state change has not been reported yet.

- **4 s and not 5 s.** With jitter 5 s becomes 6 s, which breaks the target of 5 s from approval to armed. 4 s becomes 4.8 s.
- Both intervals stay capped at half the lease, so a short lease does not end probes on healthy workers.
- A heartbeat is written when a counter or target changed, or after 15 s. The fleet view treats a worker as live for 30 s.

## Before and after

v0.2.4 against v0.2.5 on one laptop, CPython 3.14.11. Real agent threads with a stubbed connection, 200 idle workers, 60 s (`idle-v0.2.4.json`, `idle-v0.2.5.json`):

| | Before | After |
| --- | ---: | ---: |
| Polls per idle worker per second | 0.999 | 0.249 |
| Wait from a random moment to the next poll, p50 / p99 / max | 0.50 / 1.11 / 1.20 s | 2.01 / 4.46 / 4.79 s |

One control plane replica on one core, PostgreSQL on another, 500 workers. Medians of six paired runs of 8 s per rate (`sync-v0.2.5-run2.json`):

| Offered polls/s | Served, before / after | p99 ms, before / after | WAL bytes per poll, before / after |
| ---: | ---: | ---: | ---: |
| 200 | 200 / 200 | 20.0 / 21.1 | 390 / 0 |
| 300 | 300 / 300 | 34.9 / 33.5 | 416 / 81 |
| 400 | 400 / 400 | 92.6 / 42.2 | 416 / 8 |
| 500 | 441 / 484 | 1,082 / 463 | 415 / 49 |

An earlier series of five runs (`sync-v0.2.5-run1.json`) shows the same direction with more noise: 426 and 452 served at 500 offered, and p99 of 161 and 151 ms at 400. Its runs were shuffled freely instead of in pairs, so a slow spell could hit one version more.

## What this shows

- **The saving comes from asking less often.** 2,000 idle workers now send about 500 polls/s instead of 2,000. One poll still costs about 2.5 ms of CPU at 400 polls/s, before and after.
- **Skipping the write helps only near the limit.** Up to 300 polls/s the latency is the same.
- **One core is not enough for 2,000 idle workers on this laptop.** Rev 2 expected it to be. Neither version keeps up with 500 polls/s here. At the planned 400 polls/s, one core carries about 1,600 idle workers, against 400 before.
- Workers of a service with an active probe poll every second, so size for that service at the old rate.
- The load test polls each worker about once a second. A real idle worker polls every 4 s, so about every fourth poll writes, more than in this table.
- These numbers cannot be compared with the older `sync-capacity.json`: other machine, other method.

## Consequences

- Arming on an idle fleet takes up to about 5 s. With two workers under Compose, `rl.py approve` returned after 1.8 to 5.5 s in eight tries, including the start of the command itself (`system-v0.2.5.txt`). The 5 s target is not proven over a real network: `rl_arm_seconds` measures it since v0.2.7, and nobody has run it there.
- Since v0.2.7 a worker reports a new state after 0.1 s and not at its next poll. With 60 idle workers and six approvals, 100% were known to be armed within 5 s, and 97.5% with the v0.2.6 worker. One run each (`arm-v0.2.6.json`, `arm-v0.2.7.json`).
- `rl.py approve` waits for the live workers, because a failure reproduced earlier is missed.
- Revoking is as fast as before, because a worker with a probe is busy.

## Next trigger

More than about 400 polls/s per core. Add a replica first. Rev 2 section 11.3 plans a cache at 10,000 workers.
