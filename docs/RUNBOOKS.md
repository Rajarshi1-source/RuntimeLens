# Runbooks

## Stop everything now
1. `python rl.py revoke <probe_id>`. Workers drop the probe at their next poll, normally within about a second.
2. Control plane unreachable: create `/tmp/runtimelens.kill` in the container (`RL_KILL_FILE`). A watchdog thread checks every 0.25 s and needs no network.
3. Do nothing: probes end at their signed expiry, and at the 15 s lease if workers cannot reach the control plane.

## No evidence
Run `python rl.py show <probe_id>` and read `workers`.

| Worker state | Meaning | Next step |
| --- | --- | --- |
| (none) | No live worker on that release | `python rl.py targets`, compare release and fingerprint |
| `armed` | Waiting. The failure has not recurred on a matching subject | Check the subject reference in the error log. Widen the TTL, not the fields |
| `waiting:target_busy` | Another probe holds this function | Revoke it, or wait for it to finish |
| `refused:code_mismatch` | The function changed since the proposal | Propose again against the current fingerprint |
| `refused:*` (other) | Local verification failed | Treat `bad_signature` or `spec_changed_after_approval` as a security incident |
| `overhead_breaker` | Too expensive | See below |
| `control_plane_lost` | Lease ran out | Fix the control plane, propose again |

If workers are armed and the failure did recur, check `escrow_destroyed`, `escrow_dropped` and `capture_errors` in the worker counters.

## Breaker tripped
The callback used more than `max_overhead_ratio` of wall time. The function is hot. Move the probe to a caller that runs once per request. Do not raise the ratio during an incident.

## Control plane down
Checkout is unaffected. New approvals and disclosures stop. Check `/readyz`: a 503 there with a healthy `/healthz` means PostgreSQL. Restore it, then propose again. Old probes stay closed.

## Audit chain broken
`python rl.py audit` reports `first_bad_seq`. Freeze database access, compare with the `audit_anchor` lines in the logs to find the last good head, and treat later entries as untrusted.

## A secret was captured
Revoke, delete the evidence rows, rotate the secret, remove the field from the policy, add its shape to `capture.py` with a test, and record who read it (`read_evidence` in the audit log).
