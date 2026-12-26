# RuntimeLens v0.2.5

Phase 5 of the [detailed plan](../RuntimeLens_Detailed_Implementation_Plan.md): workers ask less often when there is nothing to do. The decision and its measurements are in [ADR-001](ADR-001-adaptive-polling.md). Tests are in `tests/test_adaptive_polling.py`.

| Area | Was | Now |
| --- | --- | --- |
| Polling | Every worker asked every second | Every 4 s when idle. Every second while a probe is armed or waiting, or while a state change is not yet reported |
| Heartbeat | Every poll rewrote the worker's row | Written when a counter or target changed, or after 15 s. Any other poll writes nothing |
| Memory | A worker remembered every finished or refused probe for as long as it lived | Forgotten once reported, no longer offered and, for a finished probe, 300 s past its signed expiry. It still cannot be armed again |
| `rl.py approve` | Returned at once | Waits up to 6 s for every live worker to answer and shows their states. An idle worker needs up to 5 s, so a failure reproduced at once would be missed |
| Shutdown | `stop()` could wait for the next poll | It wakes the thread. With a 4 s poll, the old way took 3.3 s in the test |

## Upgrading

1. Polling, memory and shutdown are in the worker, so they reach a service when its process restarts. Heartbeats are in the control plane. Either side can be upgraded first, and the database schema does not change.
2. `Agent(...)` takes a new optional `idle_interval_s`, 4 s by default. For the old behaviour set it to 1.
3. A script that approves a probe through the API and then reproduces the failure must first wait until the workers report `armed`.
4. Do not sign a probe with a lifetime near 5 s. It can expire before an idle worker has seen it.
