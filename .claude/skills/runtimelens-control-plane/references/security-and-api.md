# RuntimeLens security and API contract

Matches v0.2. Contents: [Identities](#identities) · [Role matrix](#role-matrix) · [Operator endpoints](#operator-endpoints) · [Worker endpoints](#worker-endpoints) · [Probe spec](#probe-spec) · [Refusal reasons](#refusal-reasons) · [Policy file](#policy-file) · [Threat model](#threat-model) · [Hardening list](#hardening-list)

## Identities

`RL_PRINCIPALS` points to a JSON file keyed by `sha256(token)`:

```json
{"<sha256 of token>": {"tenant": "demo", "name": "reviewer-asha", "role": "reviewer", "public_key": "<base64 Ed25519>"}}
```

Only reviewers have `public_key`. Workers hold their **own** copy of trusted reviewer keys in `policy.json`. The two copies are independent on purpose: changing the server's copy does not make a worker trust a new key.

Send `Authorization: Bearer <token>`.

## Role matrix

| Action | investigator | reviewer | workload |
| --- | --- | --- | --- |
| List targets, list and read probes | Yes | Yes | |
| Propose | Yes | | |
| Approve | | Yes, not their own proposal | |
| Revoke | Yes | Yes | |
| Read evidence (audited) | Yes | Yes | |
| Verify audit chain | | Yes | |
| Sync, permits, evidence upload | | | Yes |

## Operator endpoints

### `GET /v1/targets`
Workers seen in the last 30 s, grouped: `service`, `release`, `python`, `workers`, `targets[]`. Each target has `target`, `fingerprint`, `raise_offsets`, and `fields` with `exposure` and `action`; or `target` and `error` if it is not loaded.

### `POST /v1/proposals` → 201

| Field | Rule |
| --- | --- |
| `service`, `release` | Up to 80 and 120 characters. Must match a live worker |
| `target`, `fingerprint` | Must match what that worker reported |
| `event` | `return`, `raise` or `line` |
| `line_offset` | Required for `line`, forbidden otherwise. Offset from the `def` line |
| `subject_ref` | 24 hex characters, HMAC of the user id |
| `fields` | 1 to 12, inside the policy |
| `ttl_s` | 5 to 3600, default 300. The worker's policy may be stricter |
| `hit_cap` | 1 to 20, default 3. Same note |
| `purpose` | 8 to 300 characters |

Returns `probe_id`, `state`, `spec`, `spec_sha256`. Errors: 409 no live worker runs that code; 422 field outside policy, or an unknown field in the body. A pending proposal expires after 15 minutes.

### `GET /v1/probes`, `GET /v1/probes/{id}`
The second adds `workers`: how many processes report each state.

### `POST /v1/probes/{id}/approval`
Body: `spec_sha256`, `reviewer`, `expires_at` (Unix seconds), `signature` (base64). 403 if `reviewer` is not the caller, 422 with a reason if verification fails, 409 if not pending. Records the baseline error ratio for the SLO guard.

### `POST /v1/probes/{id}/revoke`
Body: `{"reason": "..."}`, optional. 409 if already finished.

### `GET /v1/probes/{id}/evidence`
Rows: `event_id`, `slot`, `trace_id`, `captured_at`, `payload`. Sent with `Cache-Control: no-store`. Every call adds a `read_evidence` audit entry.

### `GET /v1/audit/verify`
`{"intact": true, "entries": n, "head": "<hash>"}` or `{"intact": false, "first_bad_seq": n}`.

### `GET /healthz`, `/readyz`, `/metrics`
No authentication. Liveness ignores the database, readiness needs it. Restrict all three at the network layer.

## Worker endpoints

### `POST /v1/agent/sync`

```json
{"boot_id": "uuid", "service": "checkout", "release": "v2.4.1", "python": "3.14.6",
 "targets": [], "states": {"<probe uuid>": "armed"}, "counters": {"captured": 1}}
```

Limits: 100 targets, 500 states, 40 counters. Returns `{"probes": [{"spec": {}, "approval": {}}]}` with active, unexpired probes for that service and release.

### `POST /v1/agent/permits` → 201
`probe_id`, `event_id`, `boot_id` → `{"slot": 1}`. 409 when no slot is left or the probe is not active. The same `event_id` and `boot_id` always return the same slot.

### `POST /v1/agent/evidence` → 201
Adds `slot`, `trace_id` (32 hex), `captured_at`, `values`. 409 unless the permit belongs to this worker, is under 60 s old, the probe is active or exhausted, and the keys equal the approved fields exactly. 422 above 8 KiB or with an unknown wrapper key. A repeat is accepted and stored once.

Value shapes: a JSON scalar, `{"withheld": reason}`, `{"hash": hex}` or `{"length": n}`. v0.2.1 adds `{"decimal": "500.00"}` for amounts. Deploy the control plane before the workers: an older one answers 422 to the new shape and the snapshot is destroyed.

## Probe spec

```text
v, probe_id, tenant, requester, service, release, target, fingerprint, event, line_offset,
subject_ref, fields (sorted, unique), ttl_s, hit_cap, purpose
```

`spec_sha256 = sha256(canonical(spec))`. The approval signs `{spec_sha256, reviewer, expires_at}`.

## Refusal reasons

| Reason | Stage | Meaning |
| --- | --- | --- |
| `malformed_spec`, `malformed_approval` | Signature | Wrong keys or types |
| `spec_changed_after_approval` | Signature | Hash mismatch. **Investigate** |
| `bad_signature`, `unknown_reviewer` | Signature | **Investigate** |
| `self_approval`, `approval_expired` | Signature | |
| `wrong_service`, `wrong_release` | Agent | Offered to the wrong workload |
| `target_not_in_policy`, `field_not_in_policy`, `limit_exceeds_policy` | Policy | The local file is stricter |
| `code_mismatch`, `no_such_line` | Engine | The function changed |
| `already_used` | Engine | Probe ids are single use |
| `waiting:target_busy`, `waiting:target_not_loaded`, `waiting:monitoring_unavailable` | Engine | Retried on each sync |

## Policy file

```json
{"tenant": "demo", "service": "checkout", "release": "v2.4.1",
 "subject_header": "x-subject", "subject_salt": "<secret>",
 "reviewers": {"reviewer-asha": "<base64 public key>"},
 "max_ttl_s": 600, "max_hits": 5, "max_overhead_ratio": 0.005, "lease_s": 15,
 "targets": {"demo.checkout:calculate_discount": {"fields": {
   "order.total": {"exposure": 2},
   "user.email": {"exposure": 9, "action": "hash"}}}}}
```

`RL_RELEASE` overrides `release`. Hard ceilings in code: TTL 3600 s, 20 hits. The file contains the salt, so treat it as a secret. Review it like code: it is the real limit on what can be read.

## Threat model

| Attacker | Stopped by | Can still |
| --- | --- | --- |
| Coding agent, or text injected into it | No approve tool, 403 on approval, policy allowlist | File noisy proposals, read evidence it may see, revoke |
| Agent that can read `.rl/` | Nothing | Sign as the reviewer. Keep keys off the agent's machine or account |
| Compromised control plane or database | Worker-side signature and policy checks | Deny service, delay revocation to expiry, over-grant up to each worker's cap, read stored evidence |
| Insider | Two people, audited reads | Collude |
| Database administrator | Hash chain, head hashes logged elsewhere | Rewrite entries newer than the last exported head |
| Client faking a subject | The gateway must overwrite the header | Trigger capture of their own request |
| Shell in the pod | Out of scope | Read process memory anyway |

Assume prompt injection succeeds, then check that the outcome is still acceptable.

## Hardening list

1. OIDC for people, projected service account tokens for workloads, mutual TLS.
2. Quotas on pending plus active probes and on proposal rate.
3. Restrict `service` to a safe character set. It is formatted into a PromQL query in `slo.py`, and today only a worker token can introduce a new name.
4. Alert on a second evidence upload whose content differs. Today it is ignored silently.
5. Ship audit heads to storage the database administrator cannot change.
6. Bind `boot_id` to a pod identity.
