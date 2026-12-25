# RuntimeLens: Implementation Plan, Rev 2

**Open-source, AI-assisted production debugging for Python on Kubernetes.** Rajarshi Basu · Junior SRE and Platform Engineer portfolio · verified 23 December 2026 · replaces the 21 December plan and its separate Q&A

> A checkout fails for one customer. The log does not say why. Capture the few values that decide between competing explanations, from that customer's next request, under a human signature, while everyone else is unaffected.

**Status labels.** **Tested** means it ran and an automated test covers it (section 19). **Written** means the file is in the repository but has not run. **Designed** means it exists only in this plan. Use the same words in an interview.

## Contents

1. [Verdict and coverage audit](#1-verdict-and-coverage-audit) · 2. [Defects in Rev 1](#2-defects-in-rev-1) · 3. [Market and differentiators](#3-market-and-differentiators) · 4. [Requirements and SLOs](#4-requirements-and-slos) · 5. [High-level design](#5-high-level-design) · 6. [Low-level design](#6-low-level-design) · 7. [API and MCP](#7-api-and-mcp) · 8. [Database](#8-database) · 9. [Cache and messaging](#9-cache-and-messaging) · 10. [Consistency and availability](#10-consistency-and-availability) · 11. [Scaling](#11-scaling) · 12. [Design patterns](#12-design-patterns) · 13. [Resilience](#13-resilience-and-mitigation) · 14. [Security](#14-security) · 15. [Observability](#15-observability) · 16. [AI and MLOps](#16-ai-layer-and-mlops-wrapper) · 17. [Docker, Kubernetes, delivery](#17-docker-kubernetes-and-delivery) · 18. [Versions](#18-version-matrix) · 19. [Evidence](#19-evidence) · 20. [MVP and roadmap](#20-mvp-blueprint-and-roadmap) · 21. [Interview prep](#21-interview-preparation) · 22. [Limits](#22-limits-and-next-work) · 23. [Sources](#23-sources)

---

## 1. Verdict and coverage audit

Rev 1 was honest and well organised, but its MVP could not debug the bug in your own brief, and most of the five résumé bullets had no code behind them. Rev 2 keeps the idea, rebuilds the MVP as v0.2, and changes four design decisions: how probes are switched on, who is trusted, what the fleet limit counts, and when the SLO guard acts.

| You asked for | Rev 1 | Rev 2 | Where |
| --- | --- | --- | --- |
| Runtime SDK, conditional, request-scoped | One hard-coded function, five integers, returns only | Any allowlisted function; return, raise or line; nested fields. **Tested** | 6 |
| Probe control plane: version targeting, expiry, rate limits, bounded snapshots, isolation | In memory, one process | PostgreSQL, two or more replicas. **Tested** as processes; Kubernetes **Written** | 5, 8 |
| OpenTelemetry, Prometheus, Grafana, Loki | Payload construction tested | One trace ID followed through Loki, Tempo and evidence with real binaries. **Tested**. Grafana **Written** | 15 |
| MCP propose and analyse, approval controlled | Two tools | Seven tools, no approve tool, signed approvals. **Tested** over stdio | 7 |
| Allowlist, redaction, RBAC, audit | Allowlist and two tokens | Plus hashing, secret patterns, row-level security, hash-chained audit. **Tested** | 14 |
| k6 benchmarks | Script only | Run and published, including runs that disagree. **Tested** | 19 |
| Database choice, database design | Schema not connected to anything | Schema in use, race-tested. **Tested** | 8 |
| Redis, Kafka, ZooKeeper, RabbitMQ choice | Present | Kept, with a measured trigger for change | 9, 11 |
| HLD, LLD, architecture, design patterns | Partial | Complete | 5, 6, 12 |
| Resilience, mitigation, availability, consistency | Present | Now with a test per claim | 10, 13 |
| Docker, Kubernetes, CI/CD, deployment strategies | One replica | Compose, Kubernetes manifests, CI. **Written**, statically validated | 17 |
| DevOps/MLOps wrapper, eval harness gating CI | 40 rule cases | 200 cases through real captures, gate exits non-zero on regression. **Tested** | 16 |
| Exact versions; is GPT-5 right | Several pins stale | Rechecked. GPT-5 is shut down | 16, 18 |
| README, diagram, setup, dashboard, scaling decision, live link | Present | Updated. Live link is still the v0.1 replay | 11, 17 |
| Interview prep | Separate PDF | Rewritten for v0.2 | 21 |

---

## 2. Defects in Rev 1

Ranked by how badly each would hurt in an interview.

| # | Defect | How it was found | Fix |
| --- | --- | --- | --- |
| 1 | **It misses the bug in the brief.** v0.1 hooks `PY_RETURN`. The brief's function does `raise ValueError`, which never returns normally. | Ran v0.1 against that function: zero samples | `raise` probes hook the raise line, where every local is still present |
| 2 | It could only ever debug its own toy function and five hard-coded names | Reading `lens.py` | A service-owned policy file lists functions and fields |
| 3 | While a probe is armed, every caller pays for the condition check (71 ns became 381 ns in v0.1's own benchmark) | Rev 1 benchmark | Entry gating (6.2) |
| 4 | Approval was a bearer token. Whoever controlled the server could arm anything | Threat modelling | Ed25519 signature over the exact scope, checked in the worker (6.4) |
| 5 | The fleet cap was described as an unavoidable trade: three permits can miss the pod that sees the rare failure | Design review | Escrow: limit disclosure, not observation (6.3) |
| 6 | "SLO-aware shutdown" would switch off debugging during the incident you are debugging | Design review | Compare with the error ratio at approval time (13.2) |
| 7 | Fleet-wide capture budgets were listed as a differentiator. Lightrun already documents a per-snapshot hit limit that applies regardless of agent count | Market review | Claim removed. The new claim is about losing rare events, not about having a cap |
| 8 | An outbox table with no consumer | Reading the schema | Removed. Workers poll, and the poll is the delivery |
| 9 | Audit was the last 100 events in memory | Reading `lens.py` | Append-only, hash-chained table, head hash logged outside the database |
| 10 | k6 1.8.3 and MCP SDK 1.29.0 were each a major version behind | Git tags and PyPI | 2.4.0 and 2.4.1 (section 18) |
| 11 | The code fingerprint hashed `marshal` output, which Rev 1 itself warned can vary by build path | Rev 1 text | Hash of bytecode, constants and names, without file paths |

---

## 3. Market and differentiators

### 3.1 What exists

Read on 23 December 2026 from vendor pages. "Not found" means not on the pages I read. It does not prove the feature is missing, so do not say "nobody does this" in an interview.

| Tool | Already strong at | Gap relevant here |
| --- | --- | --- |
| HyperProbe (commercial, YC S26) | Probes driven by coding agents over MCP, Python via `sys.monitoring`, hit and time limits, in-process redaction, suspends slow probes, self-hosting | Not presented as open source. Second-person approval not found. Asked about ranking competing hypotheses, the founder said it tests hypotheses but can be wrong |
| Datadog Live Debugger (commercial) | Seven languages, sessions, audit trail, permissions, redaction, MCP and test generation in the Cursor extension | Tied to its platform. Second-person approval and SLO-linked shutdown not found on the page read |
| Lightrun (commercial) | Mature snapshots, agent quotas, hit limits per agent and per snapshot, RBAC, blocklists, MCP, AI SRE | RBAC needs the Enterprise plan |
| DEEP (Intergral) | Open-source Python client | AGPL-3.0. `settrace` based. Last commit on the default branch: November 2024 |
| Sidekick | Open-source live debugger for Java, Python, Node.js | Main repository's last commit: June 2023 |
| Google Snapshot Debugger | Open-source snapshots | Archived |

**The opening:** the commercial tools are good and moving fast. The open-source Python options are dormant. RuntimeLens can be the maintained, permissively licensed, inspectable option with a stricter safety model. It will not beat Datadog on breadth, and saying so makes the rest credible.

### 3.2 Six differentiators

| # | Feature | Why it is interesting | Proof |
| --- | --- | --- | --- |
| **D1** | **Entry gating.** The request middleware knows the subject before the handler runs, so the hook is on only while a matching request is in flight | Turns a cost paid on every call into one paid by the matching request | 114.0 ns per bystander call against 113.7 with no SDK, and 820.7 when always on |
| **D2** | **Escrowed capture.** A match is copied into process memory at once and leaves only if a fleet-wide slot is granted | A strict fleet limit without missing the one rare failure | 1 failure across 6 workers was captured; 60 matches across 4 workers disclosed exactly 3 |
| **D3** | **Zero-trust arming.** Workers verify a reviewer's signature and their own policy, and treat the control plane as a courier | A breach of the debugging server cannot become a breach of production memory | A hostile server sent five forged probes; all refused |
| **D4** | **Attach with no prior install.** PEP 768 `sys.remote_exec` on Python 3.14 | Removes the first redeploy, the usual footnote on "no redeploy" | Attached in about 0.1 s, same PID, then captured |
| **D5** | **Least-revealing evidence planner with abstention.** Hypotheses go in; the cheapest set of fields that separates them comes out, or a refusal | Privacy becomes an optimisation target, and "I cannot tell" is a valid answer | 7 exposure points instead of 23; 0 wrong causes in 200 cases, 80 correct abstentions |
| **D6** | **Regression-aware SLO guard.** Acts on error ratio relative to the approval-time baseline, in two windows | Keeps debugging available during the incident | Ignored a steady 10% error ratio, revoked at 50% |

Supporting feature: `rl.py export-test` turns a snapshot into a failing local test. It answers "won't reproduce on my laptop" directly. Datadog demonstrates something similar, so present it as useful, not unique.

### 3.3 Ahead, level, behind

| Dimension | Honest position |
| --- | --- |
| Verifiable trust model, open code, reproducible numbers | Ahead of what I could verify publicly |
| MCP workflow, limits, redaction | Level in kind, not in maturity |
| Languages, IDE plugins, UI, scale, support, compliance | Far behind |

Do not claim it is faster than a commercial tool. HyperProbe's founder quotes latency deltas of 4 to 9 ms for Python under load, on its own workload. That number and ours were measured differently and cannot be compared.

> **Soundbite.** "I didn't try to out-feature Datadog. I asked what would make me comfortable letting an AI agent near production memory, and built that part properly."

---

## 4. Requirements and SLOs

**Functional.** Target by service, release, function fingerprint and pseudonymous subject. Capture allowlisted values at a return, a raise or a line. Require approval from a second person. Expire automatically. Correlate with traces and logs. Diagnose with citations or abstain.

**Non-functional, in priority order.** When two conflict, the higher one wins.

1. **Never change the outcome of a customer request.** Losing evidence is acceptable.
2. **Never capture outside the signed scope.**
3. Keep bystander overhead small, and measure it.
4. Fail closed: no control plane, no new authority.
5. Deliver evidence quickly.

| SLI | Target | Notes |
| --- | --- | --- |
| Control plane availability | 99.9% over 30 days | Share of requests not answered with 5xx. Budget: 43.2 minutes, or 1,000 failures per million |
| Arm latency | 99% within 5 s of approval | Poll interval is 1 s ± 20% |
| Evidence latency | 99% within 5 s of capture | |
| Bystander p99 increase | Under 5% | **Not shown yet.** Three HTTP runs disagreed (section 19) |
| Scope violations | 0 | No error budget. One violation stops all capture |

The availability and latency rows are targets. Only 30 days of real operation could show they are met.

**Out of scope for v0.2.** Other languages, generators, background jobs, free-threaded Python, automatic fixes, a web UI.

---

## 5. High-level design

```mermaid
flowchart TB
  subgraph Laptop["Reviewer's machine: holds the signing key"]
    CLI["rl.py CLI"]
  end
  subgraph AgentBox["Coding agent"]
    MCP["mcp_server.py, investigator token"]
  end
  subgraph Control["Control plane: decides nothing the worker cannot check"]
    API1["FastAPI replica 1"]
    API2["FastAPI replica 2"]
    HK["Housekeeping and SLO guard, in each replica"]
  end
  PG[("PostgreSQL 18: probes, permits, evidence, audit")]
  subgraph Data["Data plane: N application processes"]
    GATE["ASGI middleware: subject and entry gate"]
    ENG["Engine: sys.monitoring"]
    ESC["Escrow queue, 32"]
    AGT["Agent thread"]
    DOG["Watchdog thread: expiry, lease, kill switch"]
    POL["Policy file: allowlist and reviewer public keys"]
  end
  subgraph Telemetry
    PROM["Prometheus"]
    COL["OTel Collector"]
    LOKI["Loki"]
    TEMPO["Tempo"]
    GRAF["Grafana"]
  end
  MCP -->|propose, read, diagnose| API1
  CLI -->|signed approval| API2
  API1 --> PG
  API2 --> PG
  HK --> PG
  AGT <-->|sync, permit, evidence| API1
  GATE --> ENG --> ESC --> AGT
  POL --> AGT
  POL --> ENG
  DOG --> ENG
  PROM -->|error ratio| HK
  Data --> COL
  COL --> LOKI
  COL --> TEMPO
  PROM --> GRAF
  LOKI --> GRAF
  TEMPO --> GRAF
```

| Plane | Job | If it fails |
| --- | --- | --- |
| Control | Store proposals, relay signed approvals, allocate slots, keep the audit chain | No new probes or evidence. Running probes stop at the lease. Checkout is unaffected |
| Data | Match, capture, minimise, verify | Capture stops. The request continues |
| Evidence | Keep minimised snapshots for one hour by default | Diagnosis waits |
| Telemetry | Show where to look, and whether probing hurts | Investigation is slower. The SLO guard cannot act, so expiry is the backstop |

**Three trust boundaries.** The agent cannot approve. The control plane cannot arm. The worker cannot exceed the policy file it was deployed with.

**Why pull, not push?** Workers call out, so no application pod needs an inbound debug port, and a worker that cannot reach the control plane loses its lease by itself.

**Why in-process, not eBPF or a sidecar?** Python locals live in interpreter frames. eBPF can see the C functions of CPython but would have to parse interpreter structures that change between versions. In-process code reads them through a supported API. The cost is sharing a process with the customer request, which is why sections 6 and 13 are mostly about limits.

---

## 6. Low-level design

### 6.1 One investigation, end to end

```mermaid
sequenceDiagram
  participant A as Coding agent (MCP)
  participant C as Control plane
  participant P as PostgreSQL
  participant H as Reviewer CLI
  participant W as Worker
  A->>C: plan_fields(hypotheses)
  A->>C: propose_probe(target, subject_ref, fields)
  C->>P: insert pending probe and audit entry
  H->>C: fetch spec, show it to the human
  H->>H: sign sha256(spec), reviewer, expiry
  H->>C: approval
  C->>P: pending to active, record baseline error ratio
  W->>C: sync (every second)
  C-->>W: spec and approval
  W->>W: verify signature, tenant, release, fingerprint, policy
  Note over W: Matching request enters. Hook on. It raises. Copy values. Hook off.
  W->>C: request a slot for event e1
  C->>P: guarded UPDATE, insert permit
  alt slot granted
    W->>C: evidence for e1
  else none left
    W->>W: destroy the copy
  end
  A->>C: diagnose(hypotheses)
  C-->>A: evidence rows, judged in mcp_server.py, cited by event id
```

### 6.2 Engine and entry gating (`engine.py`)

`sys.monitoring` (PEP 669) can enable events for one code object. Rev 1 enabled them for the life of the probe, so every caller ran the Python callback only to be told "not you".

```python
def enter(self, subject_ref, trace_id):
    matched = self.by_subject.get(subject_ref, ()) if self.by_subject else ()
    token = _scope.set((subject_ref, trace_id, set()) if matched else None)
    if matched and self.gate:
        with self.lock:
            for probe in matched:
                probe.inflight += 1
                if probe.inflight == 1 and probe.spec["probe_id"] in self.probes:
                    self._switch(probe, True)      # set_local_events on this code object only
    return token, matched
```

`exit` does the reverse. Three details matter:

- **The gate is an optimisation, not the security check.** While a matching request is in flight, an overlapping stranger can also hit the hook. The callback therefore still checks a `ContextVar`. The test overlaps 500 requests, 499 of them from another user failing on the same line, and only the right one is captured.
- **Line events.** The callback returns `DISABLE` for every line except the target, so other lines stop costing anything. Switching the event off and on again re-enables them, which a test covers.
- **Raise lines** are found by scanning the bytecode for `RAISE_VARARGS`. Python 3.15 makes `PY_UNWIND` usable per code object, which would also catch exceptions raised deeper in the stack. That is a good first upgrade.

**Order inside the callback:** subject check, one snapshot per request, deadline and cap and rate, then the frame. Any exception is caught and counted, so the request keeps its original result.

**Overhead breaker.** The callback adds up its own time. Above 0.5% of wall time since arming, the probe disarms itself.

### 6.3 Escrow: what exactly is limited

| Design | Fleet limit | Rare failure on an unlucky pod |
| --- | --- | --- |
| Cap per process | Broken: 3 × 100 pods = 300 | Captured |
| Permit before reading (Rev 1) | Exact | **Missed** if that pod holds no permit |
| **Escrow, permit before disclosure (Rev 2)** | Exact for what leaves the process | **Captured** |

The trade is explicit. Up to `hit_cap` snapshots per process may be *read* into a bounded queue. No more than `hit_cap` across the fleet ever *leave*. The rest are destroyed. If policy forbids even a local read without a permit, Rev 1's strict mode is still the right one. It is **Designed**, not implemented.

If a worker dies between the grant and the upload, the slot is burned. The system under-reports and never over-discloses.

### 6.4 Signed approvals (`spec.py`)

```text
spec     = {probe_id, tenant, service, release, target, fingerprint, event, line_offset,
            subject_ref, fields, ttl_s, hit_cap, requester, purpose, v}
approval = Ed25519(reviewer_key, canonical({sha256(spec), reviewer, expires_at}))
```

The worker refuses when any of these fail: hash, signature, known reviewer, reviewer differs from requester, expiry, tenant and service, release, code fingerprint, field allowlist, hit and time limits, and single use of the probe ID.

**Why sign when there is already RBAC?** RBAC protects against people using the API. The signature protects against the API itself. The reviewer's private key never reaches the server.

### 6.5 Safe capture (`capture.py`)

Reading `order.total` the obvious way can run application code, because `total` may be a property. RuntimeLens uses `inspect.getattr_static`, reads `__slots__` through the C descriptor, and refuses anything computed. Only `int`, `float`, `bool`, `str`, `Decimal` and `None` come out. Each policy field has an action:

| Action | Output | Use |
| --- | --- | --- |
| `raw` | The value, unless it looks like a secret or is over 64 characters | Prices, revisions |
| `hash` | HMAC with a random key that dies with the probe | "Are these two emails equal?" without seeing either |
| `length` | String length | Truncation bugs |

A withheld value is recorded as `{"withheld": reason}`, so a gap is never mistaken for an empty value.

### 6.6 Probe states

```mermaid
stateDiagram-v2
  [*] --> pending: propose
  pending --> active: signed approval
  pending --> expired: 15 min
  pending --> revoked
  active --> exhausted: last slot granted
  active --> expired: signed expiry
  active --> revoked: human or SLO guard
  exhausted --> [*]
  expired --> [*]
  revoked --> [*]
```

No state leads back to `active`. Every rerun needs a new signature.

### 6.7 Attach (`attach.py`)

1. Write a bootstrap script and a config to a new directory, mode 0600, owned by the target's user.
2. `sys.remote_exec(pid, script)`. CPython runs it at the target's next safe point.
3. The script starts a helper thread and returns immediately. Imports happen on that thread, not on the serving one.
4. The thread deletes the config, starts the agent, and wraps Starlette's `middleware_stack` in one attribute assignment.

**Kubernetes caveats.** The caller needs ptrace rights: same user, and often `CAP_SYS_PTRACE` or a relaxed Yama setting. Caller and target need the same Python minor version. Running it through `kubectl exec` in the same container avoids mount namespace problems. This path has been tested between local processes only, not in a cluster. `PYTHON_DISABLE_REMOTE_DEBUG=1` turns the interpreter side off, and is a sensible default for services holding regulated data.

### 6.8 Module map

| Path | Responsibility |
| --- | --- |
| `runtimelens/` | SDK, under 800 lines. Its only dependency is `cryptography` |
| `control_plane/` | `app.py` HTTP, `store.py` SQL, `slo.py` guard, `schema.sql` |
| `diagnosis/` | `planner.py` planner and judge, `llm.py` optional model adapter, `evals.py` CI gate |
| `mcp_server.py`, `rl.py` | The agent's interface, the human's interface |
| `demo/checkout.py` | The app with three different causes of one error |

---

## 7. API and MCP

### 7.1 Choice of protocol

| Interface | Choice | Why not the alternative |
| --- | --- | --- |
| Operators and workers | REST with JSON, OpenAPI from FastAPI | **gRPC**: streaming would cut arm latency, but adds a compiled dependency inside customer processes. Reconsider when polling dominates load. **GraphQL**: no varied read patterns. **WebSocket**: long-lived state per worker makes rolling updates harder |
| Coding agents | MCP over stdio | **Custom plugin per agent**: more code, less reach. **Remote MCP over HTTP**: the right next step for teams, needs OAuth first |

### 7.2 Endpoints

| Method and path | Role | Notes |
| --- | --- | --- |
| `GET /v1/targets` | investigator, reviewer | Live releases, fingerprints, permitted fields |
| `POST /v1/proposals` | investigator | 201. 409 if no live worker runs that code, 422 if a field is outside the policy |
| `GET /v1/probes`, `/v1/probes/{id}` | investigator, reviewer | Includes each worker's reported state |
| `POST /v1/probes/{id}/approval` | reviewer | 422 for a bad signature, 409 if not pending |
| `POST /v1/probes/{id}/revoke` | investigator, reviewer | Stopping is always easy |
| `GET /v1/probes/{id}/evidence` | investigator, reviewer | The read itself is audited |
| `GET /v1/audit/verify` | reviewer | Recomputes the chain |
| `POST /v1/agent/sync` | workload | Heartbeat, state report and desired state in one call |
| `POST /v1/agent/permits`, `/evidence` | workload | Safe to retry with the same `event_id` |
| `GET /healthz`, `/readyz`, `/metrics` | open | Liveness ignores the database; readiness needs it |

### 7.3 MCP tools

`list_targets`, `plan_fields`, `propose_probe`, `get_probe`, `get_evidence`, `diagnose`, `revoke_probe`.

There is deliberately no `approve`, no shell, no free-form query and no `eval`. Hypothesis tests such as `cached_rev != active_rev` are parsed with `ast` and walked by our own evaluator, which accepts only names, constants, `+ - *`, comparisons and `and`/`or`.

> **Soundbite.** "The strongest guardrail on an agent is a tool that does not exist."

---

## 8. Database

### 8.1 Choice: PostgreSQL 18

The hard operation is this: *grant slot 3 of 3 only if the probe is active, unexpired and approved, record who got it, and chain the audit entry, all or nothing, while 100 workers race.* That is a small relational transaction.

| Database | Why not |
| --- | --- |
| **PostgreSQL 18** | **Chosen.** Row locks for the race, `CHECK` and foreign keys for invariants, row-level security for tenants, `jsonb` for flexible snapshots |
| TimescaleDB | Good for high-rate time series. Evidence is a few rows per investigation, and Prometheus already holds the time series. As an extension, it can be added later without a migration to another engine |
| MongoDB | Has multi-document transactions, but every rule spans probe, permit and evidence, so we would rebuild foreign keys and checks in code |
| Cassandra | Built for huge, predictable writes. A strict counter needs lightweight transactions, the slow path. Our write volume is tiny |
| Azure Cosmos DB | Managed global distribution, tied to one cloud, with transactions limited to a logical partition. No need for multi-region writes |
| "NoSQL" in general | A family, not a choice. None of them makes this transaction simpler |

### 8.2 Entities

```mermaid
erDiagram
  TENANT ||--o{ WORKER : runs
  TENANT ||--o{ PROBE : owns
  PROBE ||--o{ ACK : "reported by workers"
  PROBE ||--o{ PERMIT : "allocates 1..hit_cap"
  PERMIT ||--o| EVIDENCE : discloses
  TENANT ||--|| AUDIT_HEAD : has
  TENANT ||--o{ AUDIT : chains
  PROBE {
    text tenant_id PK
    uuid id PK
    jsonb spec "immutable"
    text spec_sha256
    jsonb approval "signature"
    text state
    smallint hit_cap
    smallint allocated
    float baseline_error_ratio
    timestamptz expires_at
  }
  PERMIT {
    text tenant_id PK
    uuid probe_id PK
    smallint slot PK
    uuid event_id UK
    uuid boot_id
  }
  EVIDENCE {
    uuid event_id UK
    char trace_id
    jsonb payload "max 8 KiB"
    timestamptz purge_at
  }
  AUDIT {
    bigint seq PK
    text canon
    text prev_hash
    text hash
  }
```

### 8.3 The important statement

```sql
UPDATE probe SET allocated = allocated + 1,
                 state = CASE WHEN allocated + 1 >= hit_cap THEN 'exhausted' ELSE state END
 WHERE tenant_id = t AND id = p AND state = 'active'
   AND allocated < hit_cap AND expires_at > clock_timestamp()
   AND NOT EXISTS (SELECT FROM permit WHERE tenant_id = t AND event_id = e)
RETURNING allocated INTO s;
```

**Why this is safe under READ COMMITTED.** A competing `UPDATE` waits for the row lock, then re-evaluates `allocated < hit_cap` against the new row version. No `SERIALIZABLE`, no retry loop for the cap. A retry with the same `event_id` finds its existing permit and gets the same slot back.

### 8.4 Indexes, integrity and retention

| Index | Serves |
| --- | --- |
| `probe_sync (tenant_id, service, release) WHERE state='active'` | Worker polls. Partial, so it stays tiny |
| `probe_due (tenant_id, expires_at) WHERE state IN ('pending','active')` | Expiry sweep |
| `evidence_trace (tenant_id, trace_id)` | From a trace to its snapshot |
| `evidence_purge (tenant_id, purge_at)` | Retention |
| `worker_live (tenant_id, service, last_seen)` | Fleet view |

- `CHECK (approval->>'reviewer' <> requester)` and `CHECK (state <> 'active' OR approval IS NOT NULL)` hold even if the API has a bug.
- The service role is not the owner, has no `BYPASSRLS`, cannot update `spec`, and cannot update or delete audit rows.
- Row-level security is forced on all seven tenant tables. With no tenant set, queries return nothing.
- Evidence is deleted after `RL_RETENTION_S`, one hour by default. Backups keep deleted rows until they age out, so backup retention is part of the privacy promise.

---

## 9. Cache and messaging

**Decision: none in v0.2.** Each worker keeps its probes in process memory, which is faster than any network cache and disappears when it should.

| Technology | Good at | Why not now | Add it when |
| --- | --- | --- | --- |
| In-process memory | Policy, active probes, escrow | **Chosen** | |
| Redis or Valkey | Shared short-lived data | Slots need a durable, transactional record. Losing a counter on failover would break the limit | Sync reads dominate the database: cache the active-probe list for 1 s. First choice for a cache |
| RabbitMQ | Work queues with acknowledgements | No background work leaves the process | Snapshots need slow post-processing |
| Kafka | Replayable streams, several consumers | Replayability is a liability for sensitive values that must be deleted | An audit stream feeds several systems. Send audit entries, never evidence |
| ZooKeeper | Coordination | Kafka itself moved to KRaft in 4.0. PostgreSQL row locks cover our coordination | Never here |

> **Soundbite.** "Best choice between Redis, Kafka, RabbitMQ and ZooKeeper? For this load, none, and I can tell you the number that would change my mind."

---

## 10. Consistency and availability

| Data | Model | During a partition |
| --- | --- | --- |
| Approvals, slots, audit | Strong, single writer | Unavailable. No new authority |
| Which probes are active, as seen by workers | Eventually consistent, about 1 s | Old view until the lease, 15 s by default |
| Revocation | Next poll, normally about 1 s | Bounded by the lease. A hostile control plane could hide it until the signed expiry |
| Evidence delivery | At most once per slot, duplicates ignored | Three attempts, then destroyed |
| Checkout itself | Independent of all of the above | Keeps serving |

In CAP terms the control plane picks consistency and the application picks availability. They can differ because **no customer request ever waits for a RuntimeLens network call.**

**Not exactly-once.** The same event may be sent twice; the unique `event_id` makes the second a no-op. A granted slot may never be used.

**Targets for a pilot (Designed).** Two API replicas in different zones, managed PostgreSQL with synchronous failover, recovery time 30 minutes, recovery point 5 minutes. After restoring a backup, revoke every pending and active probe first, because the backup may predate a revocation.

---

## 11. Scaling

### 11.1 Measured capacity

One control plane replica on one core, 500 distinct workers, PostgreSQL and k6 sharing the second core:

| Polls per second | p50 | p95 | p99 |
| ---: | ---: | ---: | ---: |
| 200 | 2.1 ms | 3.3 ms | 9.1 ms |
| 400 | 1.9 ms | 3.6 ms | 6.8 ms |
| 500 | 2.0 ms | 5.6 ms | 39.7 ms |
| 600 | 2.7 ms | 72.9 ms | 121.3 ms |
| 800 | 71.1 ms | 106.7 ms | 118.0 ms |

Plan for **400 polls per second per core**, just below the knee.

### 11.2 The documented scaling decision

> **ADR-001. Lengthen the poll interval before adding a cache.**
> **Context.** 2,000 workers polling every second is 2,000 requests/s, about five replica-cores, and each poll writes a heartbeat row.
> **Options.** (a) More replicas: linear cost, and the database becomes the limit. (b) Redis for the active list: another system to run, and the heartbeat write remains. (c) Poll every 5 s when no probe is active for the service, every 1 s when one is.
> **Decision.** (c). Idle load falls to 400 requests/s, one core.
> **Consequence.** Arming can take up to 6 s on an idle fleet, against a 5 s target, so the target must be relaxed for the first probe or the idle interval set to 4 s. Revocation stays at about 1 s, because polling is already fast while a probe is active.
> **Status.** Designed. v0.2 polls every second.

### 11.3 Growth path

| Workers | Change |
| ---: | --- |
| up to 400 | Two replicas, for availability rather than load |
| 2,000 | Adaptive polling. Write heartbeats every 15 s instead of on each poll |
| 10,000 | Cache the active list per replica for 1 s. Partition `evidence` and `audit` by day |
| 50,000 | Regional control planes. Replace polling with a stream and periodic reconciliation. Slots stay with one writer per tenant |

**Known contention point.** Audit entries for one tenant serialise on a single `audit_head` row. That is fine for human-rate decisions and is the first thing to shard, by service, if grants ever become frequent.

**Evidence volume.** 1,000 probes a day × 3 snapshots × 8 KiB is at most 23.4 MiB a day before indexes. Storage is not the problem here.

---

## 12. Design patterns

| Pattern | Where | Problem it solves |
| --- | --- | --- |
| Control plane and data plane | Whole system | Customer traffic survives a control plane outage |
| Reconciliation loop | `Agent._sync` | Workers converge on desired state after any missed message, like a kubelet |
| Lease | `lease_s` in the watchdog | A cut-off worker stops by itself |
| Two-phase commit, simplified | Escrow, permit, evidence | Exact limit without losing rare events |
| Capability token | Signed approval | Authority travels with the request, not the network path |
| Policy as a ceiling | `policy.json` | Local rules beat remote instructions |
| Circuit breaker | Overhead breaker | A hot probe disables itself |
| Bulkhead | Bounded escrow, separate agent and watchdog threads | A slow collector cannot consume the app |
| Idempotency key | `event_id` | Safe retries |
| Repository | `store.py` | SQL and tenant scoping in one place |
| Ports and adapters | `HypothesisWriter` | Any model vendor, or none |
| Hash chain | `audit` | Tampering is evident |

---

## 13. Resilience and mitigation

### 13.1 Failure matrix

| Failure | Behaviour | Status |
| --- | --- | --- |
| Control plane down | Checkout serves; probes stop at the lease; a new approval works after recovery without restarting workers | Tested, process killed under traffic |
| Control plane hangs | Watchdog thread still enforces expiry, lease and kill switch | Tested |
| Database down | `/readyz` 503, `/healthz` 200, API returns 503, no new authority | Tested |
| Capture code throws | Original result kept, error counted | Tested |
| Escrow full | Snapshot dropped, request unaffected | By design; not separately tested |
| Hot function | Breaker disarms at 0.5% of wall time | Tested |
| Service regresses while probed | SLO guard revokes | Tested with Prometheus |
| Prometheus down | Guard has no reading and does nothing; expiry still applies | By design; not separately tested |
| Canary on another release | Never arms an approval for the old one | Tested |
| Retry storm after an outage | Exponential backoff to half the lease, ± 20% jitter | By design; not load tested |
| Worker killed after a grant | Slot burned, no over-disclosure | By design; not separately tested |
| Model unavailable or wrong | Falls back to the rule pack | Tested with fakes |

Turning the four "not separately tested" rows into tests is an excellent first contribution of your own.

### 13.2 The SLO guard

A naive guard says "error budget burning, stop all probes", which blinds you exactly when you need sight. This one records the error ratio at approval and revokes only when **both** a short and a long window exceed `max(2 × baseline, baseline + 1 point)`. The default windows are 1 and 5 minutes.

It detects coincidence, not cause: an unrelated regression also revokes the probe. That is the right direction to be wrong in, because proposing again costs a minute.

---

## 14. Security

The complete table is in `SECURITY.md`. The summary an interviewer will push on:

| Question | Answer |
| --- | --- |
| Agent goes rogue or is prompt-injected | It can propose, read and revoke. It cannot approve or widen the policy |
| Control plane is compromised | Forged and altered probes are refused in the worker. Remaining risk: denial of service, late revocation, extra slots up to each worker's own cap, stored evidence |
| Secret in an allowed field | Pattern check withholds common shapes. Patterns miss things, so field review is the real control |
| Tenant isolation | Tenant filter in each query, row-level security behind it, tenant inside the signature |
| Who watches the watcher | Reads are audited; the chain is tamper-evident; heads are logged outside the database |

**Lab shortcuts to replace.** Static tokens become OIDC for people and projected service account tokens for workloads. Plain HTTP becomes mutual TLS. One shared workload token becomes per-pod identity. The subject header must be set by the gateway after authentication.

---

## 15. Observability

| Signal | Tool | Question it answers |
| --- | --- | --- |
| Metric | Prometheus | Is something wrong, and is my probe making it worse? |
| Log | Loki | Which user, when, what message? Carries `subject_ref` and trace ID |
| Trace | Tempo | Which service and span? |
| **Snapshot** | RuntimeLens | **What values did the code hold?** |

**The path that was tested.** Find the error in Loki, copy its pseudonymous `subject_ref` into a probe, open the trace in Tempo, see the `runtimelens.snapshot` event with an event ID, and fetch that evidence. The test asserts that captured field names and the raw user ID appear in neither Loki nor Tempo.

**Cardinality.** No user, trace or probe ID is a metric label. In Loki, the subject and trace IDs are structured metadata, not stream labels.

**Alerts** (`ops/rules.yml`, checked with promtool): 14.4× burn over 1 hour and 5 minutes, 6× over 6 hours and 30 minutes, breaker tripped, capture errors. Both burn alerts link to a runbook.

**Burn-rate arithmetic.** A 99.9% target allows 0.1% errors. 1.44% errors is 14.4× and spends 2% of a 30-day budget in one hour.

---

## 16. AI layer and MLOps wrapper

### 16.1 Should you use GPT-5?

**No. It no longer exists as an API model.** OpenAI's deprecation page lists `gpt-5`, `gpt-5-mini` and `gpt-5-nano` with a shutdown date of 11 December 2026.

| Model | Price per 1M tokens, input / output | Position on 23 December 2026 |
| --- | --- | --- |
| `gpt-5` | | Shut down |
| `gpt-5.4-mini` | $0.75 / $4.50 | Your portfolio baseline. Its model page shows no deprecation notice. Keep as the control |
| `gpt-6-luna` | $0.10 / $0.50 | Challenger. 7.5× cheaper on input, 9× on output |
| `gpt-6.2-sol` | Check the pricing page | OpenAI's suggested replacement for `gpt-5`. More than this task needs |

**Recommendation.** Do not name a model in code. `diagnosis/llm.py` reads `RL_LLM_BASE_URL` and `RL_LLM_MODEL` and refuses to start without them. Start with `gpt-6-luna`, run it against `gpt-5.4-mini` on the same cases, and keep whichever passes the gate. This differs from your GPT-5.4-mini standard, so it is your call. Cost should not decide it: at roughly 6,000 tokens in and 1,000 out, one investigation costs about $0.009 on mini and $0.001 on Luna.

### 16.2 What the model may do

| Step | Who |
| --- | --- |
| Write hypotheses from source and a log line | Model or human |
| Reject malformed or dangerous tests | Code |
| Choose the fields to capture | Code (planner) |
| Approve | Human, with a key |
| Decide what the evidence supports | Code (judge) |
| Explain it in words | Model, citing event IDs |

Most users need no API key: their coding agent, connected through MCP, is the model.

### 16.3 Planner and judge

Each hypothesis lists tests that are true only if it is the cause. The planner chooses one test per hypothesis so the union of required fields has the lowest total exposure. It is an exact search, small enough at 8 hypotheses × 4 tests. If policy hides a needed field, it returns `undecidable_under_policy` rather than a weaker plan.

The judge uses three-valued logic and returns `supported`, `ambiguous`, `none_fit` or `insufficient`. **`supported` means the only surviving explanation on the list, not proof of cause.**

### 16.4 Eval gate

`python -m diagnosis.evals` runs the demo function 200 times across five fault families, captures real locals with the production capture code, and judges them.

| | Correct | Wrong cause named | Abstained |
| --- | ---: | ---: | ---: |
| Planner and judge | 200 | 0 | 80 |
| Always answer "stale cache" | 40 | 160 | 0 |

The 80 abstentions are correct: 40 cases have a cause missing from the list and 40 have two at once. CI fails if any wrong cause is named or accuracy drops below 95%.

**What this does not show.** The fault generator and the rule pack were written together, so 200 out of 200 proves the pipeline works, not that it is clever. It is a regression gate. To evaluate a model, hold out incidents written by someone else and score valid hypothesis lists, true cause included, exposure requested, latency and cost, three runs each.

### 16.5 Lifecycle

Prompt version is recorded in each result's `origin`. A model or prompt change is a pull request that must pass the gate. Start in shadow mode next to the rule pack. Roll back by changing one environment variable. Watch the fallback rate as the drift signal. There is no training, so no GPU, feature store or model registry.

---

## 17. Docker, Kubernetes and delivery

### 17.1 Containers

One non-root image with a read-only filesystem and no Linux capabilities, used with two commands. Compose runs PostgreSQL, the control plane and two checkout workers, with Prometheus, Grafana, Loki, Tempo and the Collector behind an `observe` profile. The reviewer key is never mounted anywhere. **Written.**

### 17.2 Kubernetes

| Object | Setting | Reason |
| --- | --- | --- |
| Control plane Deployment | 2 replicas, `maxUnavailable: 0`, disruption budget of 1 | Rolling updates and node drains keep the API up |
| Probes | Liveness `/healthz`, readiness `/readyz` | A database outage must not cause a restart loop |
| Checkout Deployment | 3 replicas, `RL_RELEASE` set per rollout | Version-aware targeting |
| NetworkPolicy | Only the control plane reaches the database | Blast radius |
| Database | StatefulSet, lab only | Use a managed service for real data |

There is no privileged DaemonSet and no Kubernetes API access. **Why not an operator and a CRD?** Approval needs a signature and a second person, and evidence must not sit in etcd. A `DebugProbe` resource would add a GitOps-friendly front end later without replacing the API.

### 17.3 Pipeline

```mermaid
flowchart LR
  PR["Pull request"] --> T["Tests on 3.12, 3.13, 3.14 with PostgreSQL"]
  T --> E["Diagnosis gate"]
  E --> C["Compose: real demo script, Trivy scan"]
  E --> K["kind: same demo script"]
  C --> R["Manual, protected: publish replay to Docker Hub"]
  K --> R
  R --> S["EC2 switches digest, rolls back if the health check fails"]
```

Actions are pinned by commit. **Written**: it has never run, so expect to fix something on the first push.

### 17.4 Deployment strategies

| Change | Strategy | Rollback |
| --- | --- | --- |
| Control plane | Rolling. Expand the schema first, contract one release later | Previous digest. The schema is still compatible |
| SDK in a service | Canary 5%, 25%, 100%. Compare p99 and CPU with the old version | Unset `RL_MODE`, or `RL_KILL_FILE` for instant disarm |
| Policy file | Same review as code | Revert. Workers read it at start |
| Your application | Any. Old approvals never match the new release | |

### 17.5 The public link

**Never expose a live control plane or probe endpoint to the internet.** The public page is a static replay of synthetic data. The link in your files, `https://runtimelens-checkout-lab-7d2.basu2589.chatgpt.site`, shows the v0.1 replay. It still illustrates two causes of one symptom, but it is not v0.2. Before you apply anywhere:

1. Push the repository and let CI go green. The badge is worth more than a demo page.
2. Add a two-minute recording of `make demo` to the README.
3. Host `replay/` on GitHub Pages, or through the EC2 job if you want to show delivery. EC2 may cost money.
4. Take one real Grafana screenshot with `make observe` during the demo.

---

## 18. Version matrix

Checked against Git tags and PyPI on 23 December 2026. "Ran" means this exact version ran in section 19.

| Component | Rev 1 | Rev 2 | Ran | Reason |
| --- | --- | --- | --- | --- |
| CPython | 3.12.16 | **3.14.11** | 3.14.6, 3.13.18, 3.12.3 | PEP 768 attach. Your other projects already use 3.14 |
| FastAPI | 0.141.1 | 0.168.4 | Yes | Current |
| Pydantic / Uvicorn / httpx | 2.13.4 / 0.52.1 / 0.28.1 | 2.14.4 / 0.58.0 / 0.29.0 | Yes | Current |
| MCP Python SDK | 1.29.0 | **2.4.1** | Yes | New major version. `FastMCP` is replaced by `MCPServer` |
| cryptography | | 51.0.1 | Yes | Ed25519 |
| psycopg | 3.3.4 | 3.3.10 | Yes | Current |
| PostgreSQL | 18.7 | 18.7 | Yes | 19.0 is out. Wait for a few patch releases |
| Prometheus | 3.17.0 | 3.17.0 | Yes | Current |
| Loki / Tempo | 3.7.10 / 3.1.2 | 3.7.11 / 3.1.2 | Yes | Current |
| OTel Collector / Python SDK | 0.167.0 / 1.46.1 | 0.167.0 / 1.46.2 | Yes | The Collector's `batch` processor is deprecated, so it is not used |
| k6 | 1.8.3 | **2.4.0** | Yes | New major version, as in ChaosProof |
| Grafana | 13.4.0 | 13.4.1 | No | Current |
| Kubernetes / kind | 1.37.4 / 0.33.0 | 1.37 / 0.33.0 | No | 1.38.0 is out. Stay one minor version behind |
| Docker Compose | 5.8.1 | 5.8.1 | Config check only | |
| Trivy action | | 0.36.0 | No | Image scan in CI |

**Why not Python 3.15?** 3.15.3 is available and its per-function `PY_UNWIND` is attractive. Attach needs matching minor versions on both sides, and most services will be on 3.14 for a while. Add 3.15 to the CI matrix next.

---

## 19. Evidence

Everything here ran on 23 December 2026 in a two-core Linux container. Raw files are in `benchmarks/results/`, and the full table is in `docs/EVIDENCE.md`.

- **66 tests pass** on CPython 3.14.6. On 3.13.18 and 3.12.3, 64 pass and 2 skip.
- They use real PostgreSQL, Prometheus, Loki, Tempo, Collector, MCP client and separate server processes.
- `tests/smoke.sh`, the script CI runs in Compose and kind, passes against local processes.

### Overhead per call of the target function

| Condition (CPython 3.14.6) | Median | Compared with no SDK |
| --- | ---: | ---: |
| No SDK | 113.7 ns | |
| SDK idle | 113.8 ns | within noise |
| Armed, bystander, entry gating | 114.0 ns | within noise |
| Armed, bystander, always on | 820.7 ns | 7.2× |
| Whole matching path, four fields | 12.4 µs p50, 36.6 µs p99 | paid by the matching request |

### Overhead per request

The full ASGI app called in process, so there is no network noise. CPU microseconds per request, median of 10 fresh processes.

| Condition | One core | Two cores |
| --- | ---: | ---: |
| No SDK | 167.6 | 166.0 |
| SDK idle | 169.4 (+1.1%) | 170.2 (+2.5%) |
| Armed, bystander, entry gating | 176.3 (+5.2%) | 179.7 (+8.3%) |
| Armed, bystander, always on | 175.7 (+4.9%) | 177.9 (+7.2%) |

Two things to say plainly. **Per request, gating does not help here**, because this function runs once per request and the saving is 0.7 µs. At 1,000 calls per request always-on would add about 0.7 ms, and that is where gating earns its place. **The percentages are high because the request is tiny.** Over real HTTP the same app used roughly 660 to 710 µs of CPU per request, so 9 to 14 µs is about 1 to 2%.

### The overhead that was not the hook

This is the best story in the project, because the first answer was wrong.

1. The first k6 run showed the service *faster* with the SDK than without. That is noise, but it was tempting to call it "no overhead".
2. A second, quieter run showed the SDK costing 2.5% to 7.7% more CPU. The microbenchmark said the hook was free, so something else was paying.
3. The in-process benchmark removed the network and showed about 16 µs per request with the SDK merely idle.
4. Ablation ruled out imports, garbage collection, `sys.monitoring` and the middleware. What remained was a **background thread that wakes up**. A bare thread waiting on a queue with a 0.25 s timeout cost about 9 µs per request.
5. Pinning the process to one core made nearly all of it disappear, so it is a cross-core effect, not the agent's own CPU time. The exact mechanism is unproven.
6. Fixes: the watchdog sleeps unless a probe is armed, the agent wakes only to poll, and the middleware returns early for bystanders. Idle cost on two cores fell from about 16 µs to 4 µs, armed from about 29 µs to 14 µs.

**Three HTTP runs at 300 requests/s, medians, six runs per condition:**

| Condition | CPU per request, runs 1 / 2 / 3 | p99, runs 1 / 2 / 3 |
| --- | --- | --- |
| No SDK | 662 / 707 / 685 µs | 1.26 / 1.22 / 1.12 ms |
| SDK idle | 583 / 724 / 684 µs | 0.91 / 1.31 / 1.20 ms |
| Armed, gated | 641 / 761 / 697 µs | 1.07 / 1.34 / 1.21 ms |
| Armed, always on | 642 / 744 / 717 µs | 1.11 / 1.37 / 1.14 ms |

The p99 target of under 5% is **not demonstrated**: the runs disagree in sign. Runs 1 and 2 predate the thread fix, and run 3 predates only the middleware shortcut. Settling it needs a dedicated load generator and more runs, which is week 6 work.

> **Soundbite.** "My microbenchmark said zero and it was right about the hook. The real cost was a thread waking up on another core. I only found it because I didn't believe a result I liked."

### Not run

Docker images, Compose, kind, GitHub Actions, Grafana, any language model, attach inside Kubernetes, and a long soak test.

---

## 20. MVP blueprint and roadmap

### 20.1 The MVP is one sentence

*Capture a value that was never logged, from one user's next failing request, in a running service, under a second person's approval, without a restart.* v0.2 does this. Everything else supports or limits it.

### 20.2 Eight weeks to make it yours

The code exists, so the schedule is about ownership. If you cannot rebuild a part from a blank file, do not put it on your résumé.

| Week | Build or rebuild | You are done when |
| --- | --- | --- |
| 1 | Run tests and demo. Push to GitHub and fix CI | Badge is green, including kind |
| 2 | Rewrite `engine.py` from scratch without looking | `test_engine.py` passes on your version |
| 3 | Rewrite `capture.py` and `spec.py` | You can explain why `getattr` is dangerous, with a demo |
| 4 | Re-derive `grant_slot`. Break it on purpose with `SELECT` then `UPDATE` | You have a failing race test and can explain it |
| 5 | Add the four missing failure tests from 13.1 | Failure matrix has no "not separately tested" |
| 6 | Implement ADR-001, adaptive polling | Before and after capacity table |
| 7 | OIDC login or projected service account tokens; Grafana screenshots; recording | One lab shortcut removed |
| 8 | Write-up, threat model review by a friend, three mock interviews | Someone else runs the demo from the README alone |

**Stretch goals, in order:** `PY_UNWIND` on 3.15, model evaluation on held-out incidents, attach in Kubernetes, a Django adapter.

### 20.3 What sets a fresher apart

| Item | State |
| --- | --- |
| README with diagram and setup | Done |
| Screenshots | v0.1 replay images only. Take new ones in week 7 |
| CI/CD | Written. Green in week 1 |
| Compose and dashboard | Written |
| Documented scaling decision | ADR-001, with measurements |
| Live link | v0.1 replay. Rehost in week 1 |
| Published failures and inconclusive results | Done, and rarer than all of the above |

---

## 21. Interview preparation

### 21.1 Thirty seconds

"One customer's checkout fails and the log doesn't say why. RuntimeLens lets a coding agent propose which variables to capture, but a human has to sign that exact scope, and the application checks the signature itself. On that customer's next request it grabs the values, and everyone else runs uninstrumented code. Then it tells me which explanation fits, or that it can't tell. I can also turn the snapshot into a failing test on my laptop."

### 21.2 Five-minute demo

| Time | Show | Say |
| --- | --- | --- |
| 0:00 | `user-7842` gets 500, `guest` gets 200, the log line | "99.999% of customers are fine. The dashboard is green." |
| 0:45 | `rl.py propose user-7842 --also order.total` | "It planned six fields, exposure 7 out of 23, and never asked for the email. I added the order total myself so I can export a test." |
| 1:30 | `rl.py approve`, read the scope aloud | "This key is on my laptop. The server cannot do this step." |
| 2:15 | Fail again, then `diagnose` | "Stale cache fits, the other two are refuted, citing this event." |
| 3:00 | Revoke, then the same steps with `user-9001` | "Same error, same log, same negative price. Different cause." |
| 4:00 | `export-test`, run it, watch it fail | "The bug that would not reproduce on my laptop now does." |
| 4:30 | The overhead investigation in section 19 | Offer it before they ask |

### 21.3 Résumé

Use after week 4, when you can defend each line.

> **RuntimeLens: AI-Assisted Production Debugging Platform** · Python, FastAPI, PostgreSQL, OpenTelemetry, Prometheus, Loki, MCP
> - Built a CPython instrumentation SDK that captures unlogged variables from one user's live request without redeploying; with a probe armed, calls for other users measured 114.0 ns against 113.7 ns with no SDK.
> - Designed a control plane with release-aware targeting, leases and fleet-wide capture limits; 100 concurrent claims for 3 slots granted exactly 3.
> - Secured AI-proposed probes with Ed25519 approvals verified inside the workload, field allowlisting, row-level security and a tamper-evident audit log.
> - Correlated snapshots with Tempo traces and Loki logs by trace ID, and built an MCP workflow whose CI gate fails on any wrong root cause across 200 synthetic incidents.

Add "Kubernetes" and "Docker" once CI is green. Never write "production", "zero overhead" or "better than Datadog".

### 21.4 Questions and answers

**The idea**

1. **Why not just add a log line and redeploy?** Sometimes that is right. It costs a deployment per guess, logs everyone, and the redeploy can clear the state that caused the bug. A probe is one user, a few minutes, and leaves nothing behind.
2. **Existing tools do this. Why build it?** They do, and well. The open-source Python ones are dormant, and I wanted to work on the trust question: what must be true before an AI agent may touch production memory?
3. **What if the failure never recurs?** Then there is no snapshot. I would say so, check history and telemetry, and add permanent logging if it matters.
4. **How do you find the failing user without storing who they are?** The log carries an HMAC of the user ID. The probe targets that pseudonym. The raw ID stays inside the application.

**Python internals**

5. **How does it read a local variable without changing the code?** `sys.monitoring` fires a callback at a line or return for one code object. The callback reads the caller's frame.
6. **Why not `sys.settrace`?** It is per thread, fires far more broadly, and conflicts with debuggers. `sys.monitoring` scopes to one function and lets me disable individual locations.
7. **Why hook the raise line?** A function that raises never returns normally, so a return hook misses it. My first version had exactly that bug.
8. **What is entry gating?** The middleware knows the user before the handler runs, so I switch the hook on when they enter and off when the last one leaves.
9. **Then why still check inside the callback?** Requests overlap. While hers is in flight, someone else can hit the hook. The gate is for speed; the `ContextVar` is for correctness.
10. **How can reading an attribute be dangerous?** It might be a property that runs a query or takes a lock. I use `inspect.getattr_static` and refuse anything computed.
11. **How does attach work, and is it a backdoor?** `sys.remote_exec` asks CPython to run a script at a safe point. It needs ptrace rights, so anyone who can use it could already read the process. You can disable it with an environment variable.
12. **What about free-threaded Python?** Unsupported. Several structures rely on the GIL, and I have not audited them.

**Distributed systems**

13. **Three captures, 100 pods. How many snapshots?** A per-pod limit gives 300. Mine releases 3. Each pod may briefly hold copies that are then destroyed.
14. **Why not hand out three permits in advance?** The one pod that sees the rare failure may not have one. I moved the limit from reading to disclosing.
15. **When would escrow be wrong?** When policy says even an in-memory copy needs permission. Then you accept missing rare events.
16. **Why is one `UPDATE` enough?** The second transaction blocks on the row, then PostgreSQL re-checks the `WHERE` against the new version. `SELECT` followed by `UPDATE` would race.
17. **Exactly once?** No. At-least-once sending with an idempotency key, so at most one row per event, and some slots may be wasted.
18. **The network partitions. What happens?** Checkout continues. Workers disarm after 15 s without contact. Nothing new can be approved. After healing, old probes stay closed.
19. **How fast is revocation?** About a second normally, up to the lease in a partition. For instant, use the kill file.
20. **Clocks disagree. Does that matter?** The signed expiry uses wall time, checked once; the countdown is monotonic. A worker with a slow clock could hold a probe too long, but never past the signed duration.

**SRE**

21. **What are your SLOs?** 99.9% availability for the control API; 99% of approvals armed within 5 s; and zero scope violations, which gets no error budget, because you do not budget for leaking data.
22. **Explain the 14.4 burn rate.** At 14.4 times the allowed error rate, one hour spends 2% of a 30-day budget. I require a 1-hour and a 5-minute window so it pages quickly and stops quickly.
23. **Why not stop probes whenever the budget burns?** That removes debugging during the incident. I compare with the error ratio when the probe was approved.
24. **Liveness and readiness?** Readiness checks the database; liveness does not. Otherwise a database outage would restart every replica and add a second incident.
25. **What did load testing show?** The control plane's knee is near 500 polls/s per core. On the application side I first believed the overhead was zero, because one noisy HTTP run said so. A second run disagreed. The cost turned out to be a waking background thread, not the hook, and I fixed most of it.
26. **What pages you at 3 a.m.?** Budget burn on the control plane. A tripped breaker is a ticket: it already protected the customer.

**Security and AI**

27. **RBAC exists, so why signatures?** RBAC trusts the server to enforce it. The signature removes the server from the trusted set. I tested with a hostile one.
28. **What can a compromised control plane still do?** Refuse service, hide a revocation until expiry, over-grant up to each worker's own cap, and expose stored evidence. That is why retention is an hour.
29. **How do you stop prompt injection?** I assume it succeeds. The agent has no approve tool, fields are allowlisted, tests are parsed and never evaluated, and the verdict is computed by code.
30. **Your eval is 100%. Suspicious?** Yes. I wrote the faults and the rules together, so it is a regression gate, not a measure of intelligence. Held-out incidents by someone else are next.
31. **Which model?** None by default. It is an environment variable behind an adapter, and a challenger has to pass the gate. GPT-5 itself was shut down in December.
32. **Does `supported` mean proven?** No. It is the only listed explanation that survived. I confirm by changing one thing in staging and running the generated test.

**Ownership**

33. **What was the hardest bug?** Use one you personally hit in weeks 1 to 6. Three real ones from this build that you can reproduce: the kill switch shared a thread with network calls, so a hung server could delay it; the SDK imported a second copy of a module that was already loaded under another name, so the probe armed and never fired; and the thread wake-up cost in section 19.
34. **What would you do differently?** Start with the failure in the brief. Rev 1 had tests and a benchmark before anyone checked it could capture that error.
35. **Did you use AI to build it?** Say yes, and what you rebuilt, broke and changed yourself. Then offer to modify it live.

### 21.5 Large-company system design round

If asked to "design a production debugger for 50,000 hosts", draw section 5, then go to the growth path in 11.3. Volunteer three things: separate the limit on reading from the limit on disclosing, assume the control plane is compromised, and state which side of CAP each half takes. Expect the follow-up "what if one tenant is noisy?" Quotas per tenant are not implemented; propose limits on active probes and proposal rate.

This project complements data structures and algorithms practice. It does not replace it, and it does not guarantee an offer.

---

## 22. Limits and next work

| Limit | Consequence |
| --- | --- |
| Starlette and FastAPI over HTTP | No Django, Celery or gRPC scope |
| One active probe per function | A second reports `waiting:target_busy` until the first ends |
| Plain and `async def` functions | Generators are untested |
| Exceptions raised in a callee are not caught at the caller's frame | Target the callee, or add `PY_UNWIND` on 3.15 |
| Static tokens, one per service | Any worker can speak as another worker of the same service |
| Audit anchors go to logs only | Ship them to storage the database admin cannot edit |
| No per-tenant quotas | A noisy agent can file many proposals |
| Name not cleared | Check trademark, PyPI and GitHub before publishing a package |

---

## 23. Sources

Product capabilities are vendor statements. Performance numbers for RuntimeLens are from this repository only.

**Runtime.** [sys.monitoring](https://docs.python.org/3/library/sys.monitoring.html) · [Remote debugging attachment protocol](https://docs.python.org/3/howto/remote_debugging.html) · [PEP 768](https://peps.python.org/pep-0768/) · [PEP 669](https://peps.python.org/pep-0669/)

**Market.** [HyperProbe](https://www.hyperprobe.co/) and its [launch discussion](https://news.ycombinator.com/item?id=49185389) · [Datadog Live Debugger](https://docs.datadoghq.com/tracing/live_debugger/) and [Cursor extension](https://www.datadoghq.com/blog/datadog-cursor-extension/) · [Lightrun snapshot limits](https://docs.lightrun.com/manage-snapshot-hit-counts/), [RBAC](https://docs.lightrun.com/rbac/overview) and [data security](https://docs.lightrun.com/datasecurity/overview/) · [DEEP client](https://github.com/intergral/deep-python-client) · [Sidekick](https://github.com/runsidekick/sidekick) · [Snapshot Debugger](https://github.com/GoogleCloudPlatform/snapshot-debugger)

**Models.** [OpenAI deprecations](https://developers.openai.com/api/docs/deprecations) · [gpt-5.4-mini](https://developers.openai.com/api/docs/models/gpt-5.4-mini) · [OpenAI pricing](https://developers.openai.com/api/docs/pricing)

**Carried over from Rev 1, not rechecked.** [SRE Workbook: alerting on SLOs](https://sre.google/workbook/alerting-on-slos/) · [Loki label cardinality](https://grafana.com/docs/loki/latest/get-started/labels/cardinality/) · [PostgreSQL transaction isolation](https://www.postgresql.org/docs/18/transaction-iso.html) · [Kafka 4.0 and KRaft](https://kafka.apache.org/blog/2025/03/18/apache-kafka-4.0.0-release-announcement/)
