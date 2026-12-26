# RuntimeLens v0.2.7

Phase 7 of the [detailed plan](../RuntimeLens_Detailed_Implementation_Plan.md): each target has a metric, and what a metric cannot show has its own alert. Tests are in `tests/test_slo_metrics.py` and `tests/rules_test.yml`.

| Area | Was | Now |
| --- | --- | --- |
| Time from approval to armed | No metric | `rl_arm_seconds`. Workers that started after the approval, or had to wait for another probe, are counted apart in `rl_arm_excluded_total` |
| Workers that never arm | Invisible, also to the new histogram | `ApprovalUnanswered`: a live worker has said nothing about an approval |
| Reporting `armed` | At the next poll, about 1 s later | After 0.1 s. Without this the metric would show a wait that did not happen |
| Time from capture to stored | No metric | `rl_evidence_seconds`. Retries are not counted twice. A snapshot from the future counts as 0 s and in `rl_clock_skew_total` |
| SLO guard without Prometheus | Silent | `rl_slo_guard_up`, `SloGuardBlind`, and `ProbeUnguarded` for a probe without a baseline |
| Dead Prometheus | Housekeeping waited 2 s per service | 2 s per pass |
| Refused workers | No alert, because alerts counted only 5xx | `SyncRejected` |
| Fleet panels | Two replicas doubled every number | One value per tenant |
| Schema changes | Load `schema.sql` into an empty database | `control_plane/migrations`, a `schema_version` table, and `/readyz` refuses an older schema |
| Audit check | Always the whole chain, limited to 2 s | Also from a checkpoint: `rl.py audit --from <seq>:<hash>`. This is the only way to notice that a whole chain was deleted |
| Old probes and audit entries | Kept for ever | The owner can run `trim_history`. The service cannot |
| `Infinity` in a malformed upload | 500, so the worker tried again | 422 |
| `rl.py propose` after a rollout | Could pick the old release, whose workers were gone | Picks the newest |

## Upgrading

1. **Migrate first,** as the owner. It only adds, takes no time, and v0.2.6 keeps working on it:
   `psql "$OWNER_DSN" -v ON_ERROR_STOP=1 -f control_plane/migrations/002_expand.sql`
   If it stops with a lock timeout, nothing was changed. Run it again.
2. If your database is from before v0.2.6, first add the index from [FIXES-v0.2.6.md](FIXES-v0.2.6.md).
3. Then the control plane, then the workers. Without step 1 the new replicas stay unready and the old ones keep serving.
4. Load the new `ops/rules.yml` and the dashboard. `ProbeUnguarded` fires for every approval if you run no Prometheus behind the guard.

## Decide before real use

Nothing is trimmed until the owner calls `trim_history`. The runbook uses 90 days for probes, permits and answers, and one year for the audit chain. Your own rules may require longer.
