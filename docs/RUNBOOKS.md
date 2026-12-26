# Runbooks

## Stop everything now
1. `python rl.py revoke <probe_id>`. Workers drop the probe at their next poll, normally within about a second. They poll every second while a probe is armed.
2. Control plane unreachable: create `/tmp/runtimelens.kill` in the container (`RL_KILL_FILE`). A watchdog thread checks every 0.25 s and needs no network. Snapshots still in the worker are destroyed. An upload already on the wire completes.
3. Do nothing: probes end at their signed expiry, and at the 15 s lease if workers cannot reach the control plane.

## No evidence
Run `python rl.py show <probe_id>` and read `workers`.

| Worker state | Meaning | Next step |
| --- | --- | --- |
| (none) | Approved less than 5 s ago, or no live worker on that release | Wait: an idle worker polls every 4 s. Then `python rl.py targets`, compare release and fingerprint |
| `armed` | Waiting. The failure has not recurred on a matching subject | Check the subject reference in the error log. Widen the TTL, not the fields |
| `waiting:target_busy` | Another probe holds this function | Revoke it, or wait for it to finish |
| `refused:code_mismatch` | The function changed since the proposal, or the SDK was upgraded to v0.2.2 | Propose again against the current fingerprint |
| `refused:*` (other) | Local verification failed | Treat `bad_signature` or `spec_changed_after_approval` as a security incident |
| `overhead_breaker` | Too expensive | See below |
| `control_plane_lost` | Lease ran out | Fix the control plane, propose again |

`rl.py approve` waits up to 6 s for the live workers to answer. Reproduce the failure only after it returns, and check that they say `armed`. Do not approve a probe with a TTL near 5 s: it can expire before an idle worker has seen it.

If workers are armed and the failure did recur, check `escrow_destroyed`, `escrow_dropped` and `capture_errors` in the worker counters.

## A proposal gets a 429
The text names the limit and the wait.

| Text | Meaning | Next step |
| --- | --- | --- |
| `open probes, the most allowed` | The whole team shares this limit, so one looping agent can block everyone | `rl_quota_refusals_total` shows how often. Look at the latest probes for a repeated requester, stop that agent, then revoke its probes. Pending ones expire after 15 minutes |
| `proposals in an hour` | One requester filed too many. Nobody else is affected | Find out why it loops. Raise the limit only if the work is real |

Set `RL_MAX_OPEN_PROBES` and `RL_MAX_PROPOSALS_PER_HOUR` to the same value on every replica.

## Workers disappear after a deployment
`SyncRejected` fires after five minutes. Look at `rl_api_requests_total{route="/v1/agent/sync"}` by `code`.

| Code | Meaning | Next step |
| --- | --- | --- |
| 401 | The token is not accepted | Is the service account in `principals.json`, with `role`, `tenant` and `service`? Is the token mounted with the audience `runtimelens`? |
| 403 | The account belongs to another service than the policy file names | Make the two agree |
| 422 | Often a service name with capitals, dots or spaces | Rename it in the policy file |
| 503 | The control plane cannot ask Kubernetes, or has no database | Its log says `token review failed`. `HTTPError 403` means the ClusterRoleBinding is missing |

## Slow arming or evidence
`ArmSlow` and `EvidenceSlow` mean that under 99% were done within 5 s in the last hour. `ApprovalUnanswered` means that a live worker has said nothing about a probe for over a minute.

| Look at | If | Then |
| --- | --- | --- |
| `rl_api_seconds` p99 for `/v1/agent/sync` | Above 0.1 s | The control plane or the database is overloaded: add a replica |
| `rl_api_requests_total` by `code` | Any 4xx or 5xx on sync | See [this section](#workers-disappear-after-a-deployment) |
| `rl_arm_excluded_total` | `waited` grows | Not slow: another probe held the function. `started_later`: a rollout |
| `rl_clock_skew_total` | Grows | A worker's clock is ahead. Then its evidence looks faster than it was. A clock that lags looks slow, and nothing counts that: compare the hosts with NTP |
| `rl_permits_total{outcome="granted"}` minus `rl_evidence_seconds_count` | Grows | Slots were burned: workers died or lost the network between the two calls. The histogram cannot show them |

## `evidence_conflict` in the worker list
A worker sent two different snapshots for one slot. The first is kept. This is a bug or a tampered worker: treat that pod as suspect, and find it through the audit entry of the same name.

## A field says `withheld`
The worker refused to send that one value. The rest of the snapshot is good.

| Reason | Meaning | Next step |
| --- | --- | --- |
| `not_present` | The path does not exist at that moment, or something on the way to it is `None` | Check the name against the deployed source, or capture the object before it |
| `computed_attribute` | It is a property, and reading it would run code | Allow the stored attribute behind it |
| `secret_pattern` | It looks like a token, key, email or card number | Use the `hash` action, or drop the field |
| `too_long`, `too_large` | Over the size limit | Use `length` |
| `not_storable`, `not_finite` | NUL, broken Unicode or infinity. PostgreSQL cannot store it | Often the bug itself: note it as a finding |
| `unsupported_type`, `no_length` | Not a plain value, or not text | Capture an attribute of it |
| `read_error` | Reading it raised an error | Check the type of the object that holds it |

## Breaker tripped
The callback used more than `max_overhead_ratio` of wall time. The function is hot. Move the probe to a caller that runs once per request. Do not raise the ratio during an incident.

## Is the SLO guard on?
Run `python rl.py show <probe_id>` and read `baseline_error_ratio`. A number, including `0.0`, means the guard compares against it. `null` means the guard is off for this probe, and only expiry or a person will stop it. Causes: no `RL_PROMETHEUS_URL`, Prometheus unreachable, or no checkout traffic in the five minutes before approval. Fix the cause, revoke and propose again.

`ProbeUnguarded` is the alert for such a probe. `SloGuardBlind` means that Prometheus does not answer a replica at all: `rl_slo_guard_up` is 0. Try `curl $RL_PROMETHEUS_URL/-/ready` from that replica. If Prometheus itself is down, no alert can arrive, so watch it from outside.

## Control plane down
Checkout is unaffected. New approvals and disclosures stop. Check `/readyz`: a 503 there with a healthy `/healthz` means PostgreSQL. Restore it, then propose again. Old probes stay closed.

## Housekeeping failed for one tenant
The log says `housekeeping failed: tenant=<id> <error>` every few seconds. That tenant's probes are not marked expired and its evidence is not purged, but workers still stop on their own clock. Other tenants are fine. `LockNotAvailable` means another session holds a row: find it in `pg_stat_activity`. A line without `tenant=` means the database is down.

## The API answers 500
The log line starts with `unhandled`, then the error type and stack. The message is left out on purpose, because a database error can quote captured values. A 422 with `value cannot be stored` is not an outage: the worker sent something PostgreSQL rejects.

## Not ready: the database has an older schema
`/readyz` answers 503 and names the version. The rollout stops there and the old replicas keep serving. Run the missing files from `control_plane/migrations` as the owner, in the order of their numbers. `LockNotAvailable` means a long transaction holds `worker`: nothing was changed, so run it again. Until then the new replica also logs `housekeeping failed: ... UndefinedColumn`. That is harmless, the old replicas do that work.

## Check the audit chain
`python rl.py audit` reads the whole chain and prints a `checkpoint`. Keep it **outside** the database. Next time start there: `python rl.py audit --from <seq>:<hash>`. An `audit_anchor` log line holds the same two values.

**`intact` with 0 entries proves nothing.** If someone deletes all entries and the head, the tenant looks new. Only a checkpoint shows it, so always give the last one you have.

A 503 from this command with a healthy `/readyz` means that the chain is too long to read in 2 s. Use a checkpoint.

Once a year, or when the tables grow, trim old history as the owner: `SELECT * FROM trim_history('90 days', '1 year');`. It returns a new checkpoint per tenant. **Keep it.** Older checkpoints and a check from the start report a break from then on, because those entries are gone.

## Audit chain broken
`python rl.py audit` reports `first_bad_seq`. Freeze database access, compare with the `audit_anchor` lines in the logs to find the last good head, and treat later entries as untrusted.

## A secret was captured
Revoke, delete the evidence rows, rotate the secret, remove the field from the policy, add its shape to `capture.py` with a test, and record who read it (`read_evidence` in the audit log).
