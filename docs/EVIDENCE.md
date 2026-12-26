# What was tested

Raw output is in `benchmarks/results/`.

## v0.2.10, 27 December 2026

Same setup, run locally. Capture no longer runs a metaclass: [FIXES-v0.2.10.md](FIXES-v0.2.10.md). CI has not run on it yet.

| Check | Result |
| --- | --- |
| Full suite, CPython 3.14.11 | 376 passed, 3 skipped, in six parts (`tests-v0.2.10-3.14.11.txt`). The three need real telemetry servers and were not run for this version |
| Same suite, 3.13.18 and 3.12.16 | 375 passed, 4 skipped: the same three, and attach |
| Calls into application code while reading a class with a trapping metaclass | None. With the code of v0.2.9 the same test counts 87, on 3.14 |
| Same answers as the standard library | 22 kinds of owner, every name in their classes |
| Can the tests fail? | 12 breaks were planted, and each was caught (`lookup-breaks.txt`) |
| Diagnosis gate | Unchanged: 200 correct including 80 correct abstentions, exposure 7 of 23 |

- Compose, kind and the benchmarks were not run for this version. Only the SDK changed.

## v0.2.9, 27 December 2026

Same setup, run locally. Eight weaknesses in the core fixed, and hypotheses may use `None` and negative constants: [FIXES-v0.2.9.md](FIXES-v0.2.9.md). CI passed on pull request 10, telemetry, Compose and kind included.

| Check | Result |
| --- | --- |
| Full suite, CPython 3.14.11 | 353 passed, 3 skipped, in six parts (`tests-v0.2.9-3.14.11.txt`). The three need real telemetry servers and were not run for this version |
| Same suite, 3.13.18 and 3.12.16 | 352 passed, 4 skipped: the same three, and attach |
| Can the tests fail? | 30 breaks were planted: 19 for the weaknesses, at least one for each, and 11 for the hypothesis language. All were caught (`core-breaks.txt`) |
| 100 workers for 3 slots | The real `grant_slot` passed 10 of 10 runs. Four broken ones failed 40 of 40, two of them with the new lock still in place |
| Migration `003_grant_slot.sql` | From version 1 and from version 2, run twice, the result equals a new database |
| v0.2.8 on the migrated database | 36 passed, 3 skipped (control plane, quota and end-to-end tests) |
| Rebuild workbench, step 3.5 | Blanks the new function, refuses the original, passes a changed version, and fails it without the lock |
| Diagnosis gate | Unchanged: 200 correct including 80 correct abstentions, exposure 7 of 23 |

- Compose, kind and the telemetry tests ran only in CI. The benchmarks were not run for this version: the overhead numbers further down are from older code.
- The first version of the test for weakness 8 passed on the unfixed code, because it needed luck. It now holds the first transaction open until eight others wait for it.
- Found on the way: the standard library's `getattr_static` can also run a metaclass. Fixed in v0.2.10.

## v0.2.8, 26 December 2026

Same setup, run locally. Tools to choose a model: [FIXES-v0.2.8.md](FIXES-v0.2.8.md). **No live model was called and no held-out incident exists, so there is no result for any model.** CI has not run on it yet.

| Check | Result |
| --- | --- |
| Full suite, CPython 3.14.11 | 268 passed, 3 skipped, in three parts (`tests-v0.2.8-3.14.11.txt`). The three need real telemetry servers and were not run for this version |
| Same suite, 3.13.18 and 3.12.16 | 267 passed, 4 skipped: the same three, and attach |
| Record, replay and compare with a stand-in model | A planted bad challenger exits 1. A missing recording and a failing provider exit 2. No key was set (`model-eval-drill.txt`) |
| `rl.py propose --shadow` against the Compose lab | The probe was filed with a good and with a failing stand-in. The answer went to the log only |
| Compose, base profile | Smoke test passed. Kind and the `observe` profile were not run: the two services changed only their version number |
| Can the tests fail? | 37 breaks were planted. Five were missed at first, the tests were corrected, and all 37 are now caught (`model-eval-breaks.txt`) |
| Diagnosis gate | Unchanged: 200 correct including 80 correct abstentions, exposure 7 of 23 |

- The first run against a real socket found that the adapter could never talk to a model without a key. All tests with stand-ins inside Python had passed.
- Eight weaknesses in capture, engine and `grant_slot` were reported and reproduced on v0.2.7. They are **not fixed** in v0.2.8, but in v0.2.9. The list is in the [detailed plan](../RuntimeLens_Detailed_Implementation_Plan.md#phase-8-model-evaluation).

## v0.2.7, 26 December 2026

Same setup, run locally. Both latency targets now have a metric: [FIXES-v0.2.7.md](FIXES-v0.2.7.md). **Measured is not met**: a 30-day target needs 30 days. CI passed on pull request 8, kind included.

| Check | Result |
| --- | --- |
| Full suite, CPython 3.14.11 | 202 passed, 3 skipped, in two parts (`tests-v0.2.7-3.14.11.txt`). The three need real telemetry servers and passed in `tests/telemetry.sh` |
| Same suite, 3.13.18 and 3.12.16 | 201 passed, 4 skipped: the same three, and attach |
| Approval to armed, 60 idle workers, 6 approvals | 100% within 5 s, mean 1.94 s (`arm-v0.2.7.json`). With the v0.2.6 worker: 97.5%, mean 2.71 s (`arm-v0.2.6.json`). One run each |
| New alerts | All six fired once against a real Prometheus, and so did the breaker and lost-evidence alerts (`system-v0.2.7.txt`). The burn-rate alerts fired only in rule tests |
| Rolling upgrade from v0.2.6, kind and Compose | The new replica stays unready until the migration has run. On kind the old ones kept serving meanwhile |
| v0.2.6 on the migrated database | 61 passed, 2 skipped |
| Poll query with 200,000 finished probes | Index scan, 0.05 ms (`plans-v0.2.7.txt`) |
| Audit check, 400,000 entries | 1.73 s for the whole chain, close to its 2 s limit. 0.01 s from a checkpoint 1,000 entries back |
| Dashboard and trace | Every panel has data: [dashboard](grafana-observe.png), [trace with the snapshot event](tempo-trace.png) |
| Can the tests fail? | 29 breaks were planted, and each was caught (`slo-breaks.txt`) |
| Diagnosis gate | Unchanged: 200 correct including 80 correct abstentions, exposure 7 of 23 |

- In the arm benchmark the workers are threads in one process with a stubbed engine, on the same machine as the server. It shows polling and reporting, not a real network.
- The first smoke test after the kind upgrade failed. `rl.py propose` chose the old release, whose workers were gone. With the fix it passed right after the next rollout.
- The telemetry and Compose runs used the code before that last fix, which changes the order of one list.

## v0.2.6, 26 December 2026

Same setup, run locally. Limits on proposals, and workers that prove who they are: [FIXES-v0.2.6.md](FIXES-v0.2.6.md). CI passed on pull request 7, kind included.

| Check | Result |
| --- | --- |
| Full suite, CPython 3.14.11 | 186 passed, 3 skipped, in two parts (`tests-v0.2.6-3.14.11.txt`). The three need real telemetry servers and passed in `tests/telemetry.sh` |
| Same suite, 3.13.18 and 3.12.16 | 185 passed, 4 skipped: the same three, and attach |
| 20 proposals at once, two replicas, limit 5 | 5 accepted, 15 refused with a 429 |
| Real Kubernetes API server, kind v0.33.0 | A pod's own token works for its own service only. The shared lab token, a token made for no pod and a token for the Kubernetes API are refused. The control plane may create token reviews, but not read secrets, list pods or make tokens (`system-v0.2.6.txt`) |
| Token of a deleted pod | Refused by every replica 68 s after the pod was gone, one run. Answers are remembered for 60 s |
| Can the tests fail? | 23 breaks were planted and 22 were caught. The other removed a tenant filter that row-level security applies again (`quota-identity-breaks.txt`) |
| Hourly limit with 200,000 old probes | 67.064 ms without the new index, 0.109 ms with it, one query plan each |
| Compose, base and `observe` profile | Smoke test, SLO guard baseline and dashboard check passed |
| Diagnosis gate | Unchanged: 200 correct including 80 correct abstentions, exposure 7 of 23 |

- The kind run used the code just before the index was added. Everything else in it is the same.
- One drill failed once on 3.12, in the first full run: 5.18 s between polls with a 5 s lease. On a busy machine the cost breaker had ended the probe, so the worker was idle and had no probe to lose. The drill now switches the breaker off and requires the probe to stay armed. That part of the suite was then run again on all three Pythons and passed.

## v0.2.5, 26 December 2026

Same setup, run locally. Idle workers poll less often: [FIXES-v0.2.5.md](FIXES-v0.2.5.md) and [ADR-001](ADR-001-adaptive-polling.md). CI passed on pull request 6, kind included.

| Check | Result |
| --- | --- |
| Full suite, CPython 3.14.11 | 152 passed, 3 skipped (`tests-v0.2.5-3.14.11.txt`). The three need real telemetry servers and passed in `tests/telemetry.sh` |
| Same suite, 3.13.18 and 3.12.16 | 151 passed, 4 skipped: the same three, and attach |
| Idle load | 0.249 polls per worker per second, was 0.999 |
| Wait for the next poll | At most 4.79 s for 200 idle workers over 60 s, was 1.20 s |
| Poll with nothing new | Leaves the worker's row untouched, not even a row lock |
| Finished probe | Forgotten 300 s after its signed expiry. Offered again, it is refused |
| Can the tests fail? | Twelve breaks were planted. Eleven were caught at first. One test was too weak, was corrected, and now catches the twelfth (`polling-breaks.txt`) |
| Compose, base and `observe` profile | Smoke test, SLO guard baseline and every dashboard panel passed (`system-v0.2.5.txt`) |
| Diagnosis gate | Unchanged: 200 correct including 80 correct abstentions, exposure 7 of 23 |

**SDK cost, measured again.** The laptop is slower and noisier than the machine used for v0.2, so compare only within a row.

| | No SDK | Idle | Armed, gated | Armed, always on |
| --- | ---: | ---: | ---: | ---: |
| ns per call, 3.14.11 (`micro-v0.2.5-*-run2.json`) | 212.3 | 214.0 | 213.3 | 1,489.9 |
| CPU µs per request, one core (`asgi-v0.2.5-one-core-run2.json`) | 337.5 | 319.2 | 354.6 | 366.8 |
| CPU µs per request, two cores (`asgi-v0.2.5-two-cores.json`) | 329.6 | 327.4 | 347.5 | 348.2 |

- "No SDK" was measured twice as if it were two versions. The two differ by 2.9% and 3.7%, so this setup cannot detect less than that. The idle cost is below it.
- An armed probe cost 5.1%, 5.4% and, in an earlier run (`asgi-v0.2.5-one-core-run1.json`), 7.6% CPU for other users' requests. v0.2.4 in the same series: 13.4% and 8.1%. The spread is too wide to call v0.2.5 cheaper.
- HTTP p99 is still **not established**. It needs a separate load machine and at least 20 runs per condition.

## v0.2.4, 26 December 2026

Same setup, run locally. This release adds the failure drills of plan section 13.1 and fixes what they found: [FIXES-v0.2.4.md](FIXES-v0.2.4.md). CI passed on pull request 5, kind included.

| Check | Result |
| --- | --- |
| Full suite, CPython 3.14.11 | 141 passed, 3 skipped (`tests-v0.2.4-3.14.11.txt`). The three need real telemetry servers and passed in `tests/telemetry.sh` |
| Same suite, 3.13.18 and 3.12.16 | 140 passed, 4 skipped: the same three, and attach |
| Escrow full | Three matching requests keep their result, one snapshot kept, two dropped |
| Prometheus stops after an approval | The probe stays active, then expires. It is never revoked. Seven kinds of broken reply count as no reading |
| 100 workers lose the control plane for 8 s, then for 12 s | All return inside the 15 s lease. The busiest 100 ms held at most 12 and 23 of them over four runs. On v0.2.3, 34 and 38 passed the lease in one run |
| Worker killed after a grant | The slot stays used, no evidence is stored, and a second worker gets a 409 |
| Uploads hang, 5 s lease | The probe stays armed. Longest gap between polls 3.2 s over four runs |
| One tenant's housekeeping fails | The next tenant's probe still expires |
| Can the drills fail? | Yes. Twelve breaks were planted one at a time, and each was caught (`failure-drills.txt`) |
| Database process killed under Compose | API ready again after 1.1 s, no failed checkout or health check meanwhile. Without the restart policy it stayed down for the 222 s observed (`system-v0.2.4.txt`) |
| Docker's Linux system restarted | Everything came back without a command, and the smoke test passed |
| Diagnosis gate | Unchanged: 200 correct including 80 correct abstentions, exposure 7 of 23 |

In the fleet drill the workers are threads in one process with a stubbed connection. It shows their timing, not how a server copes with the load.

## v0.2.3, 25 December 2026

Same setup. This release turns the SLO guard on for healthy services and adds the telemetry checks: [FIXES-v0.2.3.md](FIXES-v0.2.3.md). All of it ran locally first, then in [CI for pull request 3](https://github.com/Rajarshi1-source/RuntimeLens/actions/runs/51824268434): all six jobs passed on the first attempt.

| Check | Result |
| --- | --- |
| Full suite, CPython 3.14.11 | 112 passed, 3 skipped (`tests-v0.2.3-3.14.11.txt`). The three need real telemetry servers and passed in the next row |
| `make telemetry`: Prometheus 3.17.0, Loki 3.7.11, Tempo 3.1.2, Collector 0.167.0 | 3 passed, and a skip would fail the run. The alert rules pass their own tests, including one that must page |
| Same suite, 3.13.18 and 3.12.16 | 111 passed, 4 skipped: the same three, and attach |
| SLO guard on a service with no errors | v0.2.2 stored no baseline, so the guard was off (`regressions-on-v0.2.2.txt`). Now revoked after a jump from 0% to 50% |
| Compose `observe` profile, Grafana 13.4.1 | First run. All nine panels return data, and a trace id from Loki opens in Tempo, both read through Grafana |
| kind with Prometheus | Smoke test passed, all five pods scraped, SLO guard has a baseline (`system-v0.2.3.txt`) |
| Network policies in kind | Enforced. The check fails when either the database or the Prometheus policy is removed |
| `subject_ref` in the checkout log | Equals `rl.py ref` on Compose and kind, now part of the smoke test |
| Image | 38 Python packages, was 57. 270 MB, was 306 MB. Trivy 0.70.0 finds nothing critical or high with a fix |
| Diagnosis gate | Unchanged: 200 correct including 80 correct abstentions, exposure 7 of 23. A planted regression is now a test |
| Can the slot race test fail? | Not before. On a `grant_slot` that reads and then writes, it passed, because the table constraints raised and the test retried. Repaired in Phase 3: two broken variants fail 15 of 15 runs, the real one passes 15 of 15 (`race-test-check.txt`) |

## v0.2.2, 25 December 2026

Same setup as v0.2.1 below. This release fixes 13 defects, listed in [FIXES-v0.2.2.md](FIXES-v0.2.2.md).

| Check | Result |
| --- | --- |
| Full suite, CPython 3.14.11 | 107 passed, 2 skipped: no Prometheus binary, no Loki and Tempo (`tests-v0.2.2-3.14.11.txt`) |
| Same suite, 3.13.18 and 3.12.16 | 106 passed, 3 skipped: the same two, and attach |
| New tests against v0.2.1 | 25 of 28 fail, 3 are guards (`regressions-on-v0.2.1.txt`) |
| Reading a 5 MB string from a captured field | 3.6 s on v0.2.1, one run. The test requires under 5 ms on v0.2.2 |
| Diagnosis gate | Unchanged: 200 correct including 80 correct abstentions, exposure 7 of 23. Exits 1 on a planted regression |
| Compose and kind | `tests/smoke.sh` passed on both, by hand (`system-v0.2.2.txt`) |
| `subject_ref` in the checkout log | Equals `rl.py ref` on Compose and on kind, by hand |
| [CI on `main`](https://github.com/Rajarshi1-source/RuntimeLens/actions/runs/51816264231) | Passed: tests on three Pythons, Compose with the Trivy scan, kind |

## v0.2.1, 25 December 2026

From a fresh clone, in Docker under WSL2, with the pinned `python:3.14.11-slim` and `postgres:18.7` images.

| Check | Result |
| --- | --- |
| Full suite, CPython 3.14.11 | 79 passed, 2 skipped: no Prometheus binary, no Loki and Tempo (`tests-v0.2.1-3.14.11.txt`) |
| Same suite, 3.13.18 and 3.12.16 | 78 passed, 3 skipped: the same two, and attach, which needs 3.14 |
| Attach on the pinned 3.14.11 image | Passed. The caller needs ptrace rights. Without them it fails with `PermissionError` |
| Diagnosis gate | 200 correct including 80 correct abstentions, exposure 7 of 23 points |
| Can the gate fail? | Yes. With one condition removed from the `bad_rule` hypothesis it scored 160 of 200 and exited 1 |
| Compose, base profile | Built, four containers healthy, `tests/smoke.sh` passed, by hand (`compose-v0.2.1.txt`) and in CI |
| kind, two control plane replicas | `tests/smoke.sh` passed in CI |
| [First CI run](https://github.com/Rajarshi1-source/RuntimeLens/actions/runs/51806372133) | Tests on three Pythons, the Compose demo and kind passed. Trivy failed on CVE-2025-47273 in the part of setuptools bundled inside pip. The affected file is not in that copy. The image no longer ships pip |

## v0.2, 23 December 2026

Run in a two-core x86-64 Linux container. The benchmark numbers below also come from v0.2. Later versions changed the capture and polling code: see v0.2.5 above.

| Check | Result |
| --- | --- |
| Full suite, CPython 3.14.6 | 66 passed |
| Same suite, 3.13.18 and 3.12.3 | 64 passed, 2 skipped (PEP 768 attach needs 3.14; the correlation test ran on 3.14 only) |
| 100 threads race for 3 slots, PostgreSQL 18.7 | Exactly slots 1, 2, 3 granted |
| 4 workers, 2 control plane replicas, 60 matching requests | Exactly 3 snapshots disclosed, no worker restarted |
| 6 workers, 1 failing request | Captured on whichever worker got it |
| 500 overlapping requests, 499 of them another user failing on the same line | Only the target user's request captured |
| Hostile control plane, five forged offers | All refused in the worker |
| Kill switch while every control plane call hangs | Probe disarmed in under 1 s |
| Attach to a plain process | 0.09 to 0.10 s over five runs. Slowest health check meanwhile 3.6 to 35.3 ms |
| SLO guard with Prometheus 3.17.0 | Left the probe alone at a steady 10% error ratio, revoked it after a jump to 50% |
| One trace id in Loki 3.7.11, Tempo 3.1.2, evidence and span event | Found in all four. Captured values in neither Loki nor Tempo |
| Diagnosis gate, 200 synthetic incidents | 200 correct including 80 correct abstentions, exposure 7 of 23 points |

## Overhead

Nanoseconds per call of the target function, median of 15 randomised blocks of 100,000 calls (`micro-*.json`).

| Condition | 3.14.6 | 3.13.18 | 3.12.3 |
| --- | ---: | ---: | ---: |
| No SDK | 113.7 | 127.1 | 148.3 |
| SDK idle | 113.8 | 126.2 | 148.8 |
| Probe armed, bystander, entry gating | 114.0 | 126.8 | 148.3 |
| Probe armed, bystander, always on | 820.7 | 930.8 | 969.6 |

The whole matching path (enter, switch on, call, capture four fields, switch off) took 12.4 µs at p50 and 36.6 µs at p99 on 3.14.6.

CPU microseconds per whole request, in process, bystanders only, median of 10 fresh processes (`asgi-*.json`).

| Condition | One core | Two cores |
| --- | ---: | ---: |
| No SDK | 167.6 | 166.0 |
| SDK idle | 169.4 | 170.2 |
| Probe armed, entry gating | 176.3 | 179.7 |
| Probe armed, always on | 175.7 | 177.9 |

Over HTTP at 300 requests/s, three runs disagreed about the sign of the difference (`http-run1.json` to `http-run3.json`). The HTTP p99 cost is not established. Runs 1 and 2 predate the background thread fix; run 3 predates only the middleware shortcut for bystanders. The plan's section 19 tells the full story.

## Control plane capacity

One replica on one core, 500 distinct workers polling (`sync-capacity.json`): p99 6.8 ms at 400 polls/s, 39.7 ms at 500, 121 ms at 600. For v0.2.5 see [ADR-001](ADR-001-adaptive-polling.md).

## Not run

Attach inside Kubernetes. The `release-replay` job and the EC2 switch. HTTP latency on any version after v0.2. kind on v0.2.4 and v0.2.5, outside CI. A Kubernetes cluster with more than one node, or a managed one. No language model was called.
