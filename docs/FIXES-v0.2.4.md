# RuntimeLens v0.2.4 fixes

Found and fixed while building Phase 4 of the [detailed plan](../RuntimeLens_Detailed_Implementation_Plan.md). Each has a test in `tests/test_failure_drills.py` or `tests/test_delivery.py`.

| Defect | Was | Now |
| --- | --- | --- |
| D-17 | **An outage shorter than the lease could still end probes.** The retry delay grew to 9 s with jitter, so a worker could miss the rest of its 15 s lease. After 8 s, about a third of 100 workers had lost it | A worker tries again before the lease ends, then at the normal pace until it has ended. After outages of 8 s and 12 s, all 100 return in time |
| D-18 | **Slow uploads held back polling.** One snapshot could use three slow attempts with no poll between them: 13.4 s measured with a 15 s lease. With a 5 s lease the worker dropped its probe while polling worked | It polls between attempts. 5.0 s measured. No extra thread |
| D-19 | One tenant's error, such as a locked row, ended housekeeping for every tenant after it. Their probes were not marked expired and their evidence was not purged | Each tenant is handled by itself. Without a database the pass still stops at once |
| D-20 | A cut-off or invalid reply from Prometheus raised an error. An approval asks for the error ratio, so the reviewer got a 500 | It counts as no reading, like an unreachable Prometheus |
| D-21 | After a restart, Compose brought back every service except the database | The database has the same restart policy as the services that need it |

`tests/telemetry.sh` also left one empty Docker volume behind on each run.

## Upgrading

1. D-17 and D-18 are in the worker, so they reach a service when its process restarts.
2. D-19 and D-20 are in the control plane. Either side can be upgraded first.
3. For D-21, run `make up` once so Compose applies the new policy.
