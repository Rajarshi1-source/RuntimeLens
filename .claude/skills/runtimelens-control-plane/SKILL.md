---
name: runtimelens-control-plane
description: Build or change the RuntimeLens control plane, meaning control_plane/app.py, runtimelens/spec.py and the rl.py operator CLI. Use for any RuntimeLens work on FastAPI endpoints, proposals, Ed25519 signed approvals, two-person review, roles and tokens, replacing lab tokens with OIDC or Kubernetes service account tokens, probe states, per-tenant quotas, revocation, housekeeping, API errors and status codes, the threat model, or the security-and-API contract. Also use when a RuntimeLens approval returns 422, 409 or bad_signature, when adding or changing a field in the probe spec, when someone asks what a compromised RuntimeLens server or a prompt-injected agent could do, or why there are signatures on top of RBAC. Trigger even if the user just says "add an endpoint" while working in this repository. Pair with runtimelens-postgres-store for the SQL behind an endpoint, runtimelens-agent-escrow for the worker side and runtimelens-mcp-diagnosis for agent tools.
---

# RuntimeLens control plane

A stateless FastAPI service. It stores, relays and records. **It decides nothing that a worker cannot check for itself.** Source of truth: `control_plane/app.py`, `runtimelens/spec.py`, `rl.py`, plan sections 5 to 7 and 14.

Read `references/security-and-api.md` for the full endpoint contract, payloads, role matrix and threat model before adding or changing an endpoint.

## Three trust boundaries

| Boundary | Enforced by |
| --- | --- |
| The agent cannot approve | Role check, no MCP tool, and it has no reviewer key |
| The control plane cannot arm | Workers verify the reviewer's signature themselves |
| The worker cannot exceed its policy | Allowlist file deployed with the application |

Before merging, ask: *if this server were hostile, would the change let it read more memory?* If yes, the check belongs in the worker.

## Signed approvals

```text
approval = Ed25519(reviewer_key, canonical({sha256(spec), reviewer, expires_at}))
```

- `canonical` is JSON with sorted keys, no spaces, ASCII only. Both sides must use this one function.
- The private key stays on the reviewer's machine. Never accept it in a request, log it or mount it in a container.
- The server verifies too, but only to give a quick error. The worker's check is the one that counts.
- Requester and reviewer must differ. This is checked in `verify_approval` and by a database constraint.

**RBAC protects against people using the API. The signature protects against the API.**

**After regenerating keys** (`rl.py init` into a new folder), restart the control plane *and* the workers. Both read their key files once, at start. Until then the server answers 422 `bad_signature`, or the server accepts and workers report `refused:bad_signature`.

### Changing the spec

Any new field alters the hash, so old signatures stop verifying. That is intended. In one change:

1. Add it to `SPEC_KEYS`, the `Proposal` model and the CLI approval display. **A reviewer must see everything they sign.**
2. Make the worker enforce it. A signed field nobody enforces is a false promise.
3. Add it to `test_signature_binds_every_field_of_the_scope`.
4. Roll out: workers that know both versions first, then the control plane. `set(spec) != SPEC_KEYS` refuses unknown shapes, so an old worker safely refuses new probes.

## Adding an endpoint

- Pick the principal with `Operator`, `Investigator`, `Reviewer` or `Workload`. Never read a role from the body.
- Take the tenant from the principal, never from the request.
- Derive models from `Strict`, which rejects unknown fields. Bound every string, list and number.
- Put SQL in `store.py`, in one short transaction, with an `audit` call for anything a person decides or reads.
- Declare handlers with `def`, not `async def`. psycopg is used synchronously, and an `async def` handler would block the event loop.
- Add `Cache-Control: no-store` to anything that returns evidence.

| Status | Use |
| --- | --- |
| 401 / 403 | Unknown token / wrong role |
| 409 | Valid, but the state does not allow it. Raise `Conflict` |
| 422 | Malformed, outside policy, or a bad signature |
| 429 | Over a quota, with `Retry-After` and the wait in the text |
| 503 | Store unavailable, or Kubernetes did not answer a token review. Fail closed. Never a 4xx, because a worker gives up on those |

`/healthz` must never touch the database, or a database outage restarts every replica. `/readyz` must.

## States

`pending` to `active`, `expired` or `revoked`. `active` to `exhausted`, `expired` or `revoked`. **Nothing returns to `active`.** A rerun needs a new signature. Stopping is easy for everyone and starting is hard, so investigators may revoke as well.

## Quotas (built in v0.2.6, `Store._check_quota`)

Two limits: 20 pending plus active probes per tenant, and 30 proposals per requester and hour. The trap is a race: two proposals both count 4 and both insert. Count and insert in one transaction **behind a lock**; see `runtimelens-postgres-store`.

- **A cap is not a rate limit.** Pending proposals expire after 15 minutes, so a cap of 20 still allows 80 an hour. To stop noise, add a limit per requester per hour as well.
- The cap is shared: one looping agent can block its whole team. Say so in the runbook.
- Put the wait in `detail` as well as `Retry-After`. The MCP server and CLI show only the body.
- Do not tell an agent to revoke something to make room. The open probes may belong to its teammates.
- Count refusals in a metric, not in the audit chain, or the looping agent grows the chain.
- Use the same value on every replica. Old replicas do not enforce it during a rollout.

## Replacing the lab shortcuts

| Lab | Real | Watch for |
| --- | --- | --- |
| Static operator tokens | OIDC | Map groups to roles on the server. The reviewer's signing key is still separate from login |
| One shared workload token | **Built** in v0.2.6: `control_plane/identity.py`, `RL_WORKLOAD_AUTH=kubernetes` | Check the audience in the **answer**. `Principal.process` mixes the pod id into `boot_id`, so use it for every value that names a worker process |
| Plain HTTP | Mutual TLS | Signatures do not replace it: evidence still needs privacy |

Keep `Principal` as the only thing handlers see, so these changes stay inside `allow()`.

## Remaining risk, stated honestly

A compromised control plane can deny service, hide a revocation until the signed expiry, grant extra slots up to each worker's own cap, and read stored evidence. Short TTLs and one-hour retention limit all four. Do not claim it "can do nothing".

> **Interview line.** "I asked what happens if my own server is the attacker. RBAC has no answer to that. A signature checked inside the workload does."

## Done when

`tests/test_control_plane.py` and `tests/test_capture_and_spec.py` pass, a wrong-role test exists for each new endpoint, and `test_compromised_control_plane_cannot_arm` still passes.
