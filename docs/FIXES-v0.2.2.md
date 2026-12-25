# RuntimeLens v0.2.2 fixes

Defect numbers refer to section 3.2 of the [detailed plan](../RuntimeLens_Detailed_Implementation_Plan.md). The tests are in `tests/test_regressions_v022.py`: on CPython 3.14, 25 of its 28 cases fail on v0.2.1.

| Defect | Was | Now |
| --- | --- | --- |
| D-01 | A long string in a captured field held the customer's request while it was scanned | Length is checked first. Over 64 characters, or 4,096 for hashed fields, is withheld unread |
| D-02 | NUL, lone surrogates and infinities were rejected by PostgreSQL, losing the evidence and its slot | Withheld in the worker, so the other fields arrive |
| D-03 | Crashes in the control plane were missing from the SLO metric | Counted as 500. Logged by type and stack only, because a database message can quote captured values |
| D-04 | The kill switch did not stop snapshots already held in escrow | Checked before each attempt and again before the upload |
| D-05 | The fingerprint missed nested functions, constant order, moved lines, the exception table and the signature | All are covered |
| D-06 | A condition that uses no field, such as `1 == 1`, could be reported as the cause | Rejected, and so are bare names in `and`/`or` |
| D-07 | `rl.py export-test` could run captured text as code | Emits only literals of known types. `Decimal` amounts work |
| D-08 | One unreadable field lost the whole snapshot | That field is withheld as `read_error` |
| D-09 | Every poll recomputed every target's description | Cached until the function is reloaded |
| D-10 | Kubernetes logs held a subject reference that matched no probe | The checkout pod gets the salt |
| D-13 | A non-ASCII user id gave different references in the CLI and the worker | Both hash the same bytes |
| D-14 | A hanging Prometheus delayed expiry by 4 s per active probe | At most 2 s per service in each pass |
| D-15 | The smoke test failed when standard error was a pipe | Fixed |

## Upgrading

1. Deploy the control plane first, then the workers.
2. **Propose open probes again.** Every fingerprint has changed, so approvals signed before the upgrade are refused with `code_mismatch`. During the rollout `rl.py targets` shows two groups for the same release.
3. On Kubernetes, the `rl-workload` Secret needs a `salt` key, equal to `subject_salt` in the policy. `deploy/kind-up.sh` creates it.
