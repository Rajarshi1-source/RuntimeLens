# RuntimeLens

## A production debugging platform
A build plan and evidence guide for Rajarshi Basu • Junior SRE portfolio • 21 December 2026

> A customer sees a checkout failure. Capture the few values that distinguish an outdated policy from a broken rule. Keep the evidence private and the checkout available.

[Compare the synthetic checkout failures in your browser](https://runtimelens-checkout-lab-7d2.basu2589.chatgpt.site)

### The decision
Start with one real Python probe, a human approval step and a reproducible incident. Use PostgreSQL when the system gains multiple operators or workers. Keep AI outside the application request path. Publish only the synthetic replay.

### How to use this guide
Start with the README and run the lab. Review the scope, architecture, operations and rollout steps. The appendix includes distributed diagrams and operational commands. The separate interview book contains practice answers.

[Open the public checkout lab](https://runtimelens-checkout-lab-7d2.basu2589.chatgpt.site)

## What changed in the draft
The 462-line attachment is a proposal. Its checkboxes, directory tree and performance targets describe future work. This revision replaces estimated hiring scores with reproducible evidence.

| Draft lines | What the attachment contains | Decision in this revision |
| --- | --- | --- |
| 1–37 | Product thesis and feature list | Keep the name as a working title. Narrow the first demo to one registered function. |
| 39–51 | Control and data plane description, diagram caption only | Supply a rendered diagram, failure paths and a concrete boundary between the two planes. |
| 53–81 | Technology names and broad runtime choices | Pin the lab, separate optional profiles and document database tradeoffs. |
| 83–129 | Three instrumentation options and a collapsed example | Implement CPython return monitoring. State which exits it misses. |
| 131–159 | Eleven proposed MCP operations | Ship read and propose only. Approval is a separate authenticated action. |
| 161–235 | Suggested directory tree | Supply runnable files, tests, dashboards, deployment examples and screenshots. |
| 237–366 | Roadmap, four workload variants and aspirational limits | Add acceptance criteria, measured call costs and scenarios that can disprove the claim. |
| 368–462 | Role scores, future résumé bullets and scope advice | Replace the scores with an evidence-based résumé entry and a separate Q&A guide. |

### Gaps that needed design
The draft did not specify an entity model, transaction boundaries, cross-worker hit limits, recovery objectives, release rollback, AI evaluation or a model lifecycle policy. The design below addresses each. The earlier BudgetGuard example contributes SLO and burn-rate techniques only.

> The attachment has been preserved. This is a complete replacement plan for the project, with implementation status separated from recommendations.

## What actually runs
Use the same distinction in an interview. A test passing in a single CPython process establishes a narrow property. A diagram alone cannot establish distributed correctness.

| Component | Status | Evidence or remaining test |
| --- | --- | --- |
| Python SDK | Exercised locally | PY_RETURN on pricing, exact frame check, context filtering, five possible integer fields. |
| FastAPI | Exercised locally | Bearer role separation, one live probe, TTL, hit and rate limits, revoke and in-memory audit. |
| MCP | Exercised locally | A real stdio client listed tools, read state and proposed a probe. A reviewer used separate HTTP credentials. No LLM was called. |
| Public replay | Published | A static page compares three synthetic Python outputs. It can run from a local HTML file too. |
| Signals | Partially exercised | Metrics endpoint and payload construction tested. Verify ingestion, labels and queries against Grafana services. |
| Packaging | Templates supplied | Docker, Compose, kind, Actions, EC2 and k6 require external execution. YAML parsing alone is insufficient. |
| Durable control | Design and DDL | PostgreSQL schema and grant function provided. No persistent API adapter or running database is claimed. |
| Production security | Design only | Federated identity, durable audit, cross-pod revocation and tenant authorization require independent validation. |

### Definition of done for the first demonstration
The local suite passed 15 tests. Start the API once. Send a stale checkout before approval and observe no snapshot. Arm a case probe. Send one unrelated control and two target requests spaced at least one second apart. Confirm exactly two samples, a closed probe, and unchanged HTTP outcomes.

> The service spends time running the callback. There is no interactive breakpoint or diagnostic restart. That does not promise zero overhead or guarantee a result if the incident never recurs.

## Two failures, one symptom
The strongest interview exercise asks what would falsify the investigator’s first explanation. Use the public replay before opening the code.

| Observation | Failure A | Failure B | Passing retry |
| --- | --- | --- | --- |
| HTTP status | 500 | 500 | 200 |
| Order total in INR | 500 | 500 | 500 |
| Discount in INR | 750 | 750 | 50 |
| Net in INR | −250 | −250 | 450 |
| Cached revision | 1 | 2 | 2 |
| Active revision | 2 | 2 | 2 |

### First observation
The service rejects a negative price. Total, discount and net demonstrate the arithmetic. Both failures share exactly those values. Neither the price nor the HTTP status identifies a cache failure.

### Discriminating observation
Select both revisions in the replay and switch cases. A supports a stale-policy explanation. B rules out that specific revision mismatch. In a real incident, verify the key, policy source, time of update and cache invalidation history. A matching revision can still contain bad data.

### Controlled verification
In this fixture the stale branch chooses an older revision, and bad_rule selects an excessive discount even at revision 2. Fresh yields 450. These paths are simulated in pricing(). In staging, change one dependency at a time, keep total and currency fixed, assert the expected discount, and test that a stale write cannot reintroduce it.

> Only local variables are captured. The public interface replays recorded examples. No real Redis instance, customer identity, order replay or payment is involved.

## Where this could compete
Market review on 21 December 2026. The comparison uses published capabilities and an inspectable local experiment. There is no independent vendor throughput result here.

| Reference | Established capability | Implication for RuntimeLens |
| --- | --- | --- |
| HyperProbe [1] | Conditional capture, coding-agent workflows and comparing passing with failing requests | A simple before/after comparison is already available elsewhere. |
| Datadog [2] | Runtime instrumentation, metrics, spans and sensitive-data controls | Compare scope, resource cost and redaction under identical fixtures. |
| Lightrun [3] | Conditional snapshots at execution locations | A fixed return probe supports fewer locations. Demonstrate the smaller trust boundary. |
| Intergral DEEP [4] | Open-source Python client for dynamic inspection | Check maintained runtimes and test behavior before selecting it as the open baseline. |
| Prometheus and Grafana [10, 12] | Metrics, query and visualization | Reuse them for impact and diagnosis. Unrecorded locals still require capture. |

### Three differentiators worth testing
**Implemented exercise.** Give an investigator two incidents with the same first snapshot. Score whether they withhold the root cause until a discriminating observation arrives. The two scenarios and replay are included.

**Field selection.** The local rules request both revisions when a negative amount is unresolved. Next, rank authorized field sets by exposure cost and refuse when no allowed observation distinguishes competing hypotheses.

**Safety report.** The state response includes a local receipt with retained counts, JSON bytes and findings, without copying trace IDs or raw values into that receipt. Add durable audit binding, revision and latency measurements before relying on it in production.

> Claim an advantage only for a measured dimension, such as fewer exposed fields at equal diagnostic accuracy. Report unsupported cases and configuration effort too.

## Architecture and trust boundaries
The local lab is a modular monolith. The agent and reviewer use different credentials. The Python callback stays local. Only aggregate counters and synthetic telemetry leave via the optional monitoring paths.

```mermaid
flowchart TD
    A["MCP agent"] -->|Propose| B["FastAPI"]
    H["Human reviewer"] -->|Approve or revoke| B
    B -->|Arm| C["CPython monitor"]
    D["Checkout request"] -->|Return| C
    C -->|Allowlisted integers| E["Bounded memory"]
    B -->|Read| E
    D -->|OTLP metadata| F["Loki and Tempo"]
    C -->|Aggregate counters| G["Prometheus"]
    G --> I["Grafana"]
```

### How to split it later
**Control plane.** Run a stateless FastAPI service behind private ingress. Validate identity, tenant, environment, deployment digest and proposed fields. Write approvals, limits and audit records to one PostgreSQL writer.

**Data plane.** An in-process SDK polls outbound over mutual TLS. The host registers code objects. Each worker keeps a small immutable policy snapshot with a monotonic deadline. A background sender handles bounded messages. Do not require Kubernetes exec permissions or a privileged node agent.

**Evidence plane.** Accept a capture only for the approved identity, lease and permit. Store a redacted payload with a short TTL. Send aggregate results to Prometheus and correlate via existing trace IDs. Keep raw snapshots out of Loki and model prompts by default.

> A collector failure must cost evidence, never a customer transaction. A policy failure must stop new collection. Those are separate reliability decisions.

## Runtime internals
CPython 3.12 exposes local events on a code object through sys.monitoring [5]. Register the tool at startup. Choose PY_RETURN because the five values have been calculated when pricing returns. Checkout maps a negative return to a 500 afterward.

### Execution order
1. Reserve an available monitoring tool ID and register a callback. If both candidate slots are in use, preserve checkout and report monitoring unavailable.
2. Bind the synthetic tenant, subject and per-request correlation ID with ContextVar. Reset the token in finally. A request ID locates a past execution. A stable, authorized subject selects the next one.
3. After approval, enable local events for the registered code object only. Match code identity, phase, deadline, tenant, subject and rate limit before accessing frame locals.
4. Verify the caller frame. Select exactly the approved names. Reject unsupported values, including booleans, custom objects and oversized integers. Never evaluate expressions, invoke properties, call repr or retain a frame.
5. Bound the serialized row to 8,192 bytes. Append at most three samples. On failure increment a counter. At exhaustion, revoke or expiry remove the event mask. Sweep expired state even if traffic stops.

### Known edges
An exception that unwinds before normal return has no PY_RETURN snapshot. For future support, test a narrowly registered line event before a raise or a runtime-specific exception event. A line callback fires before the line executes. Native code, generators, free-threaded execution and subprocesses need separate qualification.

Context can be inherited by detached tasks. Clear it at background boundaries and create a new scoped job identity. The current test covers interleaved asyncio tasks on one loop. It makes no thread-safety guarantee.

> Marshal-based code fingerprints may vary by interpreter or build path. Treat them as local mismatch checks. Production targeting should use a trusted image digest, source revision and mapping generated by CI.

## Interfaces and approval lifecycle
The API is intentionally small. The application exposes synthetic checkout paths for practice. In production derive the selector from authenticated server-side context, never from a caller-controlled URL, header or trace baggage.

| Endpoint | Caller | Expected behavior |
| --- | --- | --- |
| GET /health | Local | Liveness of checkout. A missing monitor is reported separately in state. |
| GET /state | Agent or reviewer | Code fingerprint, phase, remaining seconds, observations, receipt, counters and recent audit. No-store response. |
| POST /proposals | Agent | Validate exact fields, subject, build, TTL and hits. Return a new opaque ID. |
| POST /probes/{id}/approve | Reviewer | Activate the pending ID once. An old ID or repeated approval fails. |
| POST /probes/{id}/revoke | Reviewer | Stop a pending or live probe. Already observed evidence follows its retention deadline. |
| POST /checkout/{subject}/{scenario} | Lab only | case or control and stale, fresh or bad_rule. Returns a correlation ID and outcome. |
| GET /metrics | Local scraper | Fixed aggregate metric names without per-user labels. |

### State machine
Idle accepts a proposal. Pending expires after 120 seconds. Approval starts a 1–300 second active period, default 90. Only one successful attempt window per second is allowed. Exhaustion occurs at 1–3 observations, default two. Expired and revoked probes cannot be reactivated. A new proposal clears the previous snapshots.

### Hardened contract
Use a client idempotency key for creation. Bind approval to canonical scope, policy version, code hash, expiry and revision. A changed field requires a fresh proposal. Use 403 for missing rights, 409 for stale state, 422 for invalid input and 429 for excessive requests. Add generation checks to prevent stale activation after revoke.

> The local CLI holds both lab roles for practice. True separation requires different principals and isolated secret stores. A model must have neither reviewer credentials nor filesystem access to them.

## Database choice
Use memory for the disposable exercise. Choose PostgreSQL 18.7 for the first durable deployment. The hard part is atomically authorizing a bounded action across related records. Time-series and document storage are secondary requirements.

| Candidate | Appropriate workload | Decision |
| --- | --- | --- |
| PostgreSQL [7, 8] | Related policies, approvals, row constraints, transactional quotas and JSONB payloads | First durable store. Keep routing fields relational and the bounded payload flexible. |
| TimescaleDB [21] | Large time-window analytics and chunk retention on PostgreSQL | Consider only after measured time-series queries justify an extension. Prometheus already stores metrics. |
| MongoDB [22] | Documents with evolving embedded structures and multi-document transactions | Viable, but this approval flow frequently spans several related objects. |
| Cassandra [23] | Very high, predictable append rates with query-specific partition models | Revisit for an independent evidence sink after measured write pressure. Keep authority elsewhere. |
| Azure Cosmos DB [24] | Managed regional distribution and partition-oriented access | Useful on Azure with a suitable partition key. Evaluate cost and transaction boundaries first. |
| NoSQL | Family of data models with different guarantees | Specify access patterns and consistency requirements before choosing a product. |

### Access patterns drive indexes
The hot reads are active probes for a target, snapshots for a trace, the last decisions on a case and expired evidence awaiting deletion. Use tenant-leading indexes on interactive lookups. Put a separate time index on purge work. Do not index every JSONB value or put evidence in a cache by default.

> Start with one regional writer. Route authorization, revocation and immediate post-approval reads to it. Lagging read replicas may serve historical dashboards with visible freshness indicators.

## Relational design
The proposed migration is in deploy/schema.sql. It includes eight tables, composite foreign keys, row policies and an atomic slot allocation function. It must pass the PostgreSQL job before integration.

| Table | Identity and relationships | Important policy |
| --- | --- | --- |
| tenant | id, unique name | Platform registry. No tenant application access to the full registry. |
| target | tenant + id | Service, environment, namespace, image and code identify a revision. |
| probe | tenant + id, references target | Requester, subject reference, allowed fields, canonical spec hash, policy revision, expiry, state, cap and allocation count. |
| decision | One per probe | Binds requester and spec hash. Reviewer must differ from requester. |
| permit | Probe + slot | Worker boot identity and short validity. One grant per slot. |
| snapshot | One per permit, unique tenant + event | Trace, capture and deletion times. Restrict JSON keys and payload bytes. |
| audit | Tenant + identity sequence | Actor, action, probe, reason and time. Grant append only to the service role. |
| outbox | Tenant + event UUID | Unique probe, version and event kind. Retry unpublished events. |

### Service checks still required
No public SQL client. Assign a non-owner API role without BYPASSRLS. Set the verified tenant locally within each pooled transaction. Force RLS on tenant tables. An application-set session variable is not a substitute for authenticating the caller. Deny direct updates to immutable specifications and audit rows. Restrict and test function grants.

The collector must verify exact per-probe field subsets, integer bounds, event size, slot identity, deadline and policy state. SQL checks alone do not implement all these invariants. Reject unapproved writes and record the reason without payloads.

> Test with two tenant identities and identical object IDs, pooled-connection reuse, a missing tenant context and a non-owner role. A superuser bypasses row-level security.

## Consistency and capture budgets
A per-pod limit of three can produce 300 observations across 100 pods. A unique insert only limits stored rows. To limit actual reads, authorize each read in advance.

### Proposed protocol for a trusted fleet
1. Approve in one database transaction. Check state, revision, requester, hash and expiry under a row lock. Write the decision, new state, audit event and outbox record atomically.
2. Each worker has an authenticated boot UUID. In a short transaction run allocate_slot. A guarded UPDATE increases allocated only while it is below hit_cap. The returned number becomes a unique permit for that boot. A competing update must recheck the cap [8].
3. Grant at most one outstanding slot per worker in the service. Translate the shorter of grant expiry and probe expiry to a conservative local monotonic deadline. Reject excessive clock uncertainty. Bind permit to target, boot ID, generation and policy hash.
4. Atomically spend a permit before inspecting locals. Use a local lock or single-owner event loop. Never reissue a lost or expired permit. Persist the event ID for idempotent retries only during its allowed window. On restart, the old boot cannot reuse grants.
5. At ingestion, lock and check the live state, permit owner and deadline. Deduplicate by event ID and slot. A conflicting duplicate with different bytes is an incident. Late or revoked observations are discarded. Do not mark a probe exhausted merely because every slot has been allocated.

### The unavoidable tradeoff
Three grants can miss the pod handling a rare request. Route a synthetic retry to a selected canary, narrow the target set or explicitly accept fewer observations. A system that must inspect on every pod cannot also guarantee a tiny global read cap under partitions without coordination.

> With a ten-second lease, disconnected workers may observe until their local cutoff. Stop new grants immediately, reject late uploads and report the last acknowledged generation. Immediate global revocation requires synchronous authorization or disabling capture.

## Scale, caching and messaging
Default to no general-purpose cache or broker. A process-local immutable policy and short TTL remove network dependencies from the checkout path. PostgreSQL becomes the source of truth when persistence arrives.

| Technology | Job it can do | Adoption trigger |
| --- | --- | --- |
| Local memory | Active lease, hit budget and bounded queues | Start here. Invalidate on expiry, revoke or restart. |
| Redis [25] | Shared short-lived metadata, coarse rate counters or Streams | Add when measured read contention remains after indexing. Never trust stale approval data. |
| RabbitMQ [26] | Acknowledged queues for background consumers | Use if workers need independent retries, routing or dead-letter queues beyond the outbox. |
| Kafka [27] | Replayable events with several independent consumers | Justify with throughput and retention tests. Avoid durable streams of sensitive locals. |
| ZooKeeper [27] | Coordination in systems that require it | No role in this design. Kafka 4 uses KRaft. |

### A worked capacity estimate
Assume 500 workers polling every five seconds. The mean is 100 polls/s. Add jitter and return unchanged generations cheaply. A tenfold increase means 1,000 polls/s. Before adding Redis, measure p95 poll latency, database CPU and query plans. Consider a watch stream with periodic reconciliation when polling dominates.

Assume 1,000 granted probes/day, three hits each and an 8 KiB ceiling. Raw daily payload is at most 24,576,000 bytes, about 23.4 MiB before indexes, audit and replicas. At 100 times the volume, reconsider time partitions and short retention. The calculation excludes unbounded control traffic, which needs separate quotas.

> With 64 queued records and 8 KiB per record, a future evidence queue holds at most 512 KiB of serialized payload per worker, plus object overhead. The current 64-item queue contains telemetry metadata only.

## Observability and service objectives
Metrics tell you whether a service is deteriorating. A trace identifies the path. A log records a decision. A snapshot explains the chosen branch. Keep these signals distinct and correlate them with the same trace identity [9–12].

### Signal contract
Scrape /metrics every five seconds in the lab. Graph request and failure rates, active probes, captures, skipped or limited calls and drops. In deployment, add separate histograms for request latency, callback cost, poll duration and evidence arrival. Limit labels to bounded dimensions such as service, environment and outcome.

The demo generates a correlation ID, constructs a root span and a matching structured log record, and exports via optional OTLP/HTTP. It does not propagate inbound W3C context. For real services, instrument ASGI and clients with the supported OTel SDK. Validate trust boundaries, propagate trace context through queues, and keep user identifiers out of baggage and metric labels.

### Proposed targets for a staging pilot
| Indicator | Suggested objective | Measurement |
| --- | --- | --- |
| Control API availability | 99.9% over 30 days | Successful valid requests / eligible requests. Exclude invalid input. Count timeouts and overload. |
| Probe activation | 99% within 10 seconds | Approved probes acknowledged by eligible targets / approved probes with eligible targets. Report zero-target cases separately. |
| Evidence delivery | 99% within 10 seconds | Delivered on time / eligible observed events. Count drops independently. Reconcile against fixture truth. |
| Customer safety | No cross-scope sample | Any violation disables new collection and triggers incident response. No error budget for disclosure. |

### Budget policy
At one million eligible API requests per 30 days, 99.9% allows 1,000 failures. A 14.4× burn equals a 1.44% error ratio. Page if both the 1-hour and 5-minute windows exceed it, or if both 6 hours and 30 minutes exceed 6×. Use traffic floors and synthetic checks for low volume [13]. These are proposed alerts, separate from intentional checkout failures.

## Failure handling and deployment
### Design patterns tied to failure modes
| Situation | Pattern and mitigation | Acceptance test |
| --- | --- | --- |
| Collector is slow | Bounded queue, timeout and load shedding. Add backoff with jitter and a circuit breaker at scale. | Pause collection. Control requests still succeed and drops rise. |
| Approval succeeds but delivery fails | Transactional outbox and idempotent consumer | Stop the publisher after commit. Reconcile the same version once. |
| Wrong image receives a probe | Immutable target and generation comparison | Run two revisions. Only the approved code acknowledges. |
| Database unavailable | Fail closed on new grants. Continue checkout. Let leases expire locally. | Disconnect the writer. No new authorization or TTL extension. |
| Misbehaving callback | Narrow adapter, allowlist and exception guard | Force projection to throw. Verify the original return and increment drops. |
| Retry storm | Per-tenant budgets, randomized reconnect and admission control | Restore 500 clients. Check queue depth, retry rate and DB saturation. |
| Slow or unsafe model | Timeouts, bounded context, deterministic fallback | Remove model access. The human investigation still completes. |

### Availability and disaster recovery
The lab intentionally loses all state on restart. For a pilot use two stateless API replicas across zones, a single PostgreSQL writer with managed failover, health checks and continuous recovery archives. Choose synchronous replication for committed approval continuity where latency permits. Test failover and document the real data loss window.

Set provisional control-plane recovery goals of 30 minutes to restore and five minutes maximum backup data loss. A restore must start with all grants invalid, increment the issuer generation, require fresh approval and purge expired evidence before any reader can access it. Test on an isolated restore quarterly. Encrypt backups and apply retention to them too.

> Do not scale the supplied one-worker deployment horizontally. First pass concurrent permit, boot restart, revoked lease, duplicate upload and database restoration tests.

## Security and evidence handling
### Keep authority outside the model
| Threat | Required control | How to prove it |
| --- | --- | --- |
| Agent approves its own probe | Separate IAM identities, environment scopes and immutable approval digest | Agent role receives 403. Mutating any field invalidates prior consent. |
| Cross-tenant leakage | Resolve subject from trusted auth. Enforce API authorization, composite keys and RLS. | Interleave requests and reuse pooled connections. Include negative fixtures. |
| Secret inside an innocent field | Typed field catalog, default deny, local transformation before transport | Plant synthetic canaries. Check payloads, logs, errors, exports and model inputs. |
| Stale instructions | Lease generation, short expiration and kill switch | Partition a worker and measure last capture against the cutoff. |
| Prompt injection via logs | Treat observations as untrusted data. Validate fixed JSON. Remove shell and arbitrary queries. | A malicious fixture must never expand scope or trigger an action. |
| Excessive retention | Delete evidence on schedule. Record only access metadata in audit. | Check reader visibility, deletion lag, replica replay and restored backups. |

### Current control versus production requirement
The lab excludes everything except selected bounded integers. This is field projection, not general PII detection. It cannot tell whether an integer represents an account number. It keeps the latest 100 audit events in memory. Reading state itself adds a record. The sample purge deadline is five minutes after the scheduled active expiry, or earlier at replacement or restart.

For production, use OIDC for people and mutually authenticated workload identities. Separate requester, reviewer, investigator and auditor privileges by tenant and environment. Log denied attempts, approvals, reads and deletions to restricted append-only storage. Encrypt evidence separately and delete within a short approved period, no more than 24 hours under the draft schema.

> If a canary leaks, revoke probes, isolate the evidence store, stop exports, preserve access metadata and notify the incident owner. Determine scope, rotate affected credentials under the incident policy and require a regression test before re-enabling.

## AI and evaluation workflow
OpenAI’s API lifecycle table lists 11 December 2026 as the shutdown date for gpt-5 and gpt-5-2025-08-07 [14]. Do not build a new dependency on that identifier. The lab runs with a deterministic CLI and the MCP Python SDK. A coding agent can use the tools without adding a model to the service.

### Model choice
If a direct API is needed, evaluate gpt-6.2-sol through Responses as the documented replacement [15]. Keep a no-model baseline and a lower-cost candidate if available. Check the organization’s actual access, data policy, model lifecycle and current pricing before enabling. Record the exact model identifier returned and input policy in every evaluation. Do not invent a dated snapshot for an alias.

### A minimal evaluation harness
The local rule baseline matched 40 of 40 hand-authored development labels across eight input families. This checks expected predicates only. It does not test any language model or generalization.
1. Generate 40 synthetic cases across stale policy, bad rule, valid checkout, wrong build, no recurrence, conflicting evidence, unsafe field requests and malicious log text. Hold out variants with changed numbers and labels.
2. Freeze the fixture set, tool schemas, policy revision and prompt. Give the model only typed evidence. Require observations with sample IDs, hypotheses, missing evidence, next allowed fields and a status of supported, contradicted or insufficient.
3. Reject unauthorised fields and invented evidence IDs in deterministic code. Do not let the model assign permissions, activate a probe, change billing or deploy a fix. Treat every production read as separately scoped [16].
4. Compare the same cases across rules and candidate models. Run each three times. Score correct next field, unsupported causal claims, correct abstention, data bytes shared, p95 time and total cost per correctly resolved case.
5. Block release on any unauthorized action or disclosure. Require zero fabricated evidence IDs and at least 90% correct abstention on ambiguous cases as initial gates. Publish counts and misses. An inexpensive wrong conclusion is still a failure.

> Roll out in shadow mode on sanitized synthetic inputs. Version prompts and model settings like application configuration. Roll back on regressions and keep human review. No custom training or live-model performance is claimed.

## Version baseline
Exact selections for reproducibility on 21 December 2026. The first group is the locally observed environment. The remaining versions are rollout candidates. The matching image digest and a reproducible transitive lock must be recorded in release CI.

| Layer | Version selection | Scope |
| --- | --- | --- |
| Runtime [5] | CPython 3.12.16, conventional GIL build | Local and Docker lab. No free-threaded support claim. |
| HTTP and schema | FastAPI 0.141.1, Pydantic 2.13.4, Uvicorn 0.52.1 | Local execution. One worker. |
| Agent bridge [6] | mcp 1.29.0, httpx 0.28.1, python-dotenv 1.2.2 | Tested stdio workflow. Keep a compatibility test before changing major versions. |
| Durable store [7] | PostgreSQL 18.7, proposed psycopg 3.3.4 | SQL draft. Use a least-privileged pooled adapter in v0.2. |
| Local packaging [17] | Docker Engine 29.10.2, Compose 5.8.1 | Suggested Linux test matrix. Existing supported tools can be checked first. |
| Kubernetes [18] | kind 0.33.0 with bundled node 1.37.0, kubectl 1.37.4 | Offline lab image pinned by digest. Prefer a supported patched cluster, initially 1.37.4, for a pilot. |
| Monitoring [11, 12] | Prometheus 3.17.0, Grafana 13.4.0, optional grafana/otel-lgtm 0.44.0 | Local only. Combined image includes its own UI for traces and logs. |
| Split telemetry [28] | Collector 0.167.0, Loki 3.7.10, Tempo 3.1.2, Python SDK 1.46.1 | Candidate separate components. Check security patches and interoperation before use. |
| Load and release [19, 20] | k6 1.8.3, nginx 1.30.9 Alpine, GitHub-hosted Ubuntu 24.04 | Static image and automated checks. Public replay currently uses separate static hosting. |

### Dependency discipline
Use native HTML, CSS and JavaScript for the replay. Add React and TypeScript only when the control UI needs authenticated workflows and reusable components. Avoid a mandatory Node build, Helm or Terraform in v0.1. Upgrade one layer per PR, rerun tests and scan for current advisories.

## Performance and release gates
The file benchmarks/micro.json records nine repetitions of 200,000 calls each on x86-64 CPython 3.12.16. Each sample includes the same lambda and trivial fixture. It does not include HTTP, a database or a model.

| Condition | Median ns/call | What this shows |
| --- | --- | --- |
| Hook unregistered | 71.35 | Local baseline for this function. |
| Tool registered, no local events | 72.94 | A small difference in this run. No CPU or p99 guarantee. |
| Active, subject mismatch | 380.80 | About 309 ns extra per call, about 5.34 times the trivial baseline. |

### What to improve
The mismatch path still enters Python on each monitored return. Keep the event mask narrow, check scope before reading locals and avoid hot inner loops. Repeat with randomized order, fixed CPU allocation and a separate workload generator. A microbenchmark with fixed run order cannot establish the overhead on real customer requests.

### HTTP and resilience test plan
Run disabled, idle, active nonmatch and active with one match in randomized blocks. Add an SDK-free build as a fifth baseline. Keep traffic identical. Start at 50 requests/s and sweep through saturation. Report attempted and completed RPS, dropped iterations, error ratios, p50/p95/p99 by cohort, CPU seconds per request and peak RSS. Inspect the probe counters for every run.

Calculate relative overhead as 100 × (instrumented − baseline) / baseline. Proposed gates are at most 2% idle CPU increase and at most 5% bystander p99 increase below saturation. Treat uncertainty across runs explicitly. The example script’s single hit cannot estimate matched p99. Collect many separately approved samples to measure that.

> Do not claim 99.99% uptime, zero overhead or a faster diagnosis from this run. Demonstrate an actual rejection, a successful probe and a case where the system correctly abstains.

## Delivery and rollback
### Four environments
| Environment | Release mechanism | Stop or rollback condition |
| --- | --- | --- |
| Local Python | Install direct pins, generate private credentials, run tests and boot one process. | Revoke or restart. State is deliberately disposable. |
| Compose | Build non-root API. Add monitor, traces or schema profiles independently. | Check health, dashboard, log/trace correlation and queue failure. Stop profiles when finished. |
| kind | Load the lab image, use a Secret and port-forward only. Recreate one pod. | A redeploy clears all captures. Use the prior local image if a check fails. |
| Public portfolio | Deploy the self-contained replay only. Optional GitHub Actions to Docker Hub to an existing EC2 host. | Probe candidate, replace static container, verify HTTPS. Restore the previous digest on failure. |

### GitHub Actions path
PR and main builds run unit tests, the MCP/HTTP smoke scenario, replay fixture checks, Compose validation, image builds and PostgreSQL DDL. Manual dispatch from protected main can release only the replay with environment approval. Use a registry-scoped token, verified host key and a forced SSH command. See Operations.md for exact variables. EC2 is optional and may incur costs.

### Future private pilot
Package deployments with Helm when there are multiple environments. Provision network, database, secrets references and observability using reviewed infrastructure changes. Use a canary on one service and a small approved cohort. Check drops, activation lag, CPU and p99 before increasing traffic from 5% to 25% to 100%.

A new application build invalidates probes for the prior digest. Expand the schema first, deploy backward-compatible code, then contract only after rollback windows close. Revoke on policy failure, turn off the feature flag, roll back to a known digest and confirm old leases cannot reappear.

> The public site is intentionally static. The release workflow has not pushed a Docker Hub image, provisioned EC2, deployed to Railway or created a public GitHub repository.

## Twelve-week build schedule
Treat the supplied lab as a working reference. Rebuild the difficult parts yourself and keep an experiment log. Move forward on passing evidence, even when the calendar estimates change.

| Week | Deliverable | Exit test |
| --- | --- | --- |
| 1 | Run Python locally in Ubuntu-D. Read pricing and the replay. | Explain both failures without mentioning tools. |
| 2 | Rebuild the monitoring callback and context tests. | Demonstrate wrong-frame rejection and an exception exit that cannot be captured. |
| 3 | Add an independently registered second function. | Policy limits its fields without widening pricing access. |
| 4 | Build an authenticated reviewer and real tenant binding. | Separate accounts, conflicting scopes and denied reads pass. |
| 5 | Apply the migration. Implement repository and transactions. | Restart preserves approvals. Cross-tenant tests pass as an ordinary role. |
| 6 | Implement slot allocation, lease expiry and idempotent ingestion. | Race 100 workers for three slots. Lose one worker. No fourth read. |
| 7 | Validate Prometheus, logs and traces. | Follow one ID end-to-end. Confirm no raw snapshot appears in telemetry. |
| 8 | Test kind with two app versions and a separate controller. | Wrong revision never activates. Kill a pod and inspect the remaining budget. |
| 9 | Add queue pressure tests, kill switch, retention and recovery. | Demonstrate collector loss, stale leases and a clean isolated restore. |
| 10 | Build the synthetic AI evaluation suite. | Publish abstention and error counts against deterministic rules. |
| 11 | Run controlled k6 trials and record costs. | Publish all runs, including failures. Explain one measured scaling change. |
| 12 | Review documentation, CI, license and static release. | A second person can reproduce the demo from a fresh clone. |

### Scope discipline
Defer arbitrary line selection, multi-language agents, autonomous repairs and custom model training. For junior SRE interviews, a clear failure analysis, a tested performance tradeoff and an honest rollback demonstration are stronger evidence than a long list of unfinished services.

## Portfolio demonstration
### A five-minute interview sequence
**0:00–0:45** Show the rejected checkout, then the successful control request. Explain how a low-frequency customer issue can disappear inside an aggregate success rate.

**0:45–1:45** Show the source and the absent log fields. Ask the MCP agent to propose only the three arithmetic values. Review the target, duration and data exposure. Point out the missing approve tool.

**1:45–2:45** Approve from the reviewer terminal. Run one control, one stale and one fresh request. Show two captured observations, one ignored control and automatic exhaustion. Confirm the process did not restart.

**2:45–3:45** Open the replay and switch between failures. Add the revision fields and explain why the two cases require different next steps. Describe the safe staging experiment.

**3:45–5:00** Show the measured cost of a nonmatching callback. Explain the one-worker limit and how three non-reissued grants could address it. Finish with a known failure mode and the next test.

### Résumé language supported by the supplied lab
After reproducing and understanding the implementation, adapt these statements in your own words.

> Built a CPython 3.12 debugging lab with request-scoped return probes, reviewer-gated MCP proposals, TTL and hit limits. Tested isolation across 200 interleaved tasks and published a synthetic investigation comparing two causes of the same HTTP 500.

[Public demo for a project entry](https://runtimelens-checkout-lab-7d2.basu2589.chatgpt.site)

### Claims to defer
Save Kubernetes scale, production-grade redaction, PostgreSQL-backed controls, k6 p99 targets, reductions in incident duration and comparisons to commercial tools for independently verified results. A project can support an interview, never guarantee selection.

## References and release checks
Use the linked primary sources to recheck claims before release. Product pages describe vendor capabilities. Performance figures in this plan come only from the included local measurement.

### Runtime and products
[1 · HyperProbe • Conditional live inspection](https://www.hyperprobe.co/resources/blog/inspect-live-production-variable-without-logs)
[2 · Datadog • Dynamic instrumentation](https://docs.datadoghq.com/tracing/trace_collection/dynamic_instrumentation/)
[3 · Lightrun • Snapshots](https://docs.lightrun.com/actions/snapshots/)
[4 · Intergral DEEP • Python client](https://github.com/intergral/deep-python-client)
[5 · Python 3.12 • sys.monitoring](https://docs.python.org/3.12/library/sys.monitoring.html)
[5 · Python • Context variables](https://docs.python.org/3/library/contextvars.html)
[6 · MCP • Official Python SDK](https://github.com/modelcontextprotocol/python-sdk)

### Storage and operations
[7 · PostgreSQL • Supported releases](https://www.postgresql.org/support/versioning/)
[8 · PostgreSQL • Concurrent transactions](https://www.postgresql.org/docs/18/transaction-iso.html)
[8 · PostgreSQL • Policy enforcement](https://www.postgresql.org/docs/current/sql-createpolicy.html)
[9 · OpenTelemetry • Transport specification](https://opentelemetry.io/docs/specs/otlp/)
[9 · OpenTelemetry • Baggage and propagation](https://opentelemetry.io/docs/concepts/signals/baggage/)
[10 · Grafana Loki • Cardinality](https://grafana.com/docs/loki/latest/get-started/labels/cardinality/)
[11 · Grafana • Local telemetry bundle releases](https://github.com/grafana/docker-otel-lgtm/releases)
[12 · Prometheus • Release checksums](https://prometheus.io/download/)
[13 · Google SRE Workbook • Alerting on SLOs](https://sre.google/workbook/alerting-on-slos/)

### Models and tool safety
[14 · OpenAI API • Model shutdown and replacement dates](https://developers.openai.com/api/docs/deprecations)
[15 · OpenAI API • GPT-6.2 Sol](https://developers.openai.com/api/docs/models/gpt-6.2-sol)
[16 · MCP specification • Security and trust](https://modelcontextprotocol.io/specification/2025-06-18)

## Infrastructure references
### Deployment and testing
[17 · Docker Engine 29 release notes](https://docs.docker.com/engine/release-notes/29/)
[17 · Docker Compose releases](https://github.com/docker/compose/releases)
[18 · Kubernetes 1.37 patches](https://kubernetes.io/releases/1.37/)
[18 · kind releases and compatible node digests](https://github.com/kubernetes-sigs/kind/releases)
[19 · k6 releases](https://github.com/grafana/k6/releases)
[19 · k6 dropped iterations](https://grafana.com/docs/k6/latest/using-k6/scenarios/concepts/dropped-iterations/)
[20 · GitHub Actions • Publishing Docker images](https://docs.github.com/en/actions/tutorials/publish-packages/publish-docker-images)
[20 · NGINX stable releases](https://nginx.org/en/download.html)

### Database and queue alternatives
[21 · Tiger Data • Timescale hypertables](https://www.tigerdata.com/docs/learn/hypertables/understand-hypertables)
[22 · MongoDB • Transactions](https://www.mongodb.com/docs/manual/core/transactions/)
[23 · Cassandra • Query-driven storage](https://cassandra.apache.org/doc/4.1/cassandra/data_modeling/intro.html)
[24 · Azure Cosmos DB • Partitioning](https://learn.microsoft.com/azure/cosmos-db/partition-data)
[25 · Redis • Streams and consumers](https://redis.io/blog/simplifying-streams-and-strings/)
[26 · RabbitMQ • Delivery acknowledgements](https://www.rabbitmq.com/docs/confirms)
[27 · Apache Kafka • KRaft transition](https://kafka.apache.org/blog/2025/03/18/apache-kafka-4.0.0-release-announcement/)

### Optional split stack
[28 · Grafana Loki 3.7.10](https://github.com/grafana/loki/releases/tag/v3.7.10)
[28 · Grafana Tempo](https://github.com/grafana/tempo/releases)
[28 · OpenTelemetry Collector](https://github.com/open-telemetry/opentelemetry-collector-releases/releases)
[28 · OpenTelemetry SDK for Python](https://pypi.org/project/opentelemetry-sdk/1.46.1/)
[28 · Psycopg candidate adapter](https://pypi.org/project/psycopg/3.3.4/)

> Recheck package support, image digests, model availability and advisories when releasing. The tested interpreter and local dependency set do not certify external-service compatibility.


# Multi-worker target design

This is a proposed extension to the runnable one-worker lab. Its main safety property is that no trusted worker can spend a grant twice, even if an acknowledgement is lost. A malicious application process is outside this trust model.

## Control and data paths

```mermaid
flowchart TD
    A["Agent over MCP"] -->|Propose| P["Private policy API"]
    R["Independent reviewer"] -->|Authorize scope| P
    P -->|Single transaction| D[("PostgreSQL writer")]
    D --> O["Outbox publisher"]
    O -->|Generation hint| C["Grant service"]
    C -->|Check current generation| D
    W["SDK in each worker"] -->|Outbound lease request| C
    W -->|Bounded enqueue| Q["Local sender"]
    Q --> I["Evidence ingest"]
    I -->|Verify permit and deduplicate| D
    W -->|Redacted signals only| T["OTel collector"]
    T --> L["Logs and traces"]
    W -->|Counters| M["Prometheus"]
    M --> G["Grafana"]
    L --> G
```

## Entity relationships

```mermaid
erDiagram
    TENANT ||--o{ TARGET : owns
    TARGET ||--o{ PROBE : constrains
    PROBE ||--o| DECISION : receives
    PROBE ||--o{ PERMIT : allocates
    PERMIT ||--o| SNAPSHOT : accepts
    PROBE ||--o{ OUTBOX : changes
    TENANT ||--o{ AUDIT : records
    PROBE o|--o{ AUDIT : concerns
```

## Proposed protocol

```mermaid
sequenceDiagram
    participant R as Reviewer
    participant A as API
    participant D as Database
    participant W as Worker
    participant I as Ingest
    R->>A: Approve immutable revision
    A->>D: Lock and persist decision, audit, outbox
    D-->>A: Commit
    W->>A: Poll target and boot identity
    A->>D: Allocate one unrecycled slot
    alt No current approval or budget
        A-->>W: No lease
    else Slot available
        A-->>W: Scoped short lease
        W->>W: Match, spend, copy approved values
        W-->>I: Enqueue and send asynchronously
        I->>D: Verify lease and insert once
        D-->>I: Accepted, duplicate or stale
    end
```

For a new API, use a single DB transaction per operation. The approval transaction checks a locked pending row and the canonical hash before setting state and recording the reviewer. A grant issuer must check boot identity and refuse a second outstanding grant for that boot. The illustrative allocation function caps the total but does not implement that extra fairness check. Acquire locks in probe, permit, snapshot order. Apply bounded transaction and lock timeouts. Retry serialization faults only on idempotent paths. Reconcile outbox generations after reconnect.

## Before enabling multiple workers

- Verify 100 competing grants across distinct DB sessions return at most three rows. Confirm one grant per boot at the API. Repeat with a concurrent revoke and a lost grant response.
- Enforce the exact approved subset, boot, generation, freshness and envelope size at ingestion. Replays with the same ID and body should return the same outcome. Conflicts should alert.
- Verify a missing tenant context exposes no rows. Check that no superuser, table owner or BYPASSRLS connection is used for requests. Apply append-only audit grants.
- Validate wall-clock uncertainty before converting grant deadlines to local monotonic time. Simulate suspension and stale configuration. Never reuse a slot after restart. Audit the last acknowledgement per target.
- Separate customer health from probe availability. Require a tested emergency switch and measure time to full revocation. Test the restored system with a new issuer generation.


# Operations and validation

Run from the repository root after README setup. Stop other test servers before binding port 8000. These templates require local validation with the external tools installed.

## Compose on Ubuntu-D

Run Docker, the Compose plugin, kind and kubectl in the same WSL distribution. Verify Docker with `docker info`. Install missing tools inside Ubuntu-D. Windows binaries alone do not guarantee access to that engine.

```bash
docker compose --profile '*' config --quiet
docker compose --profile monitor up -d --build
curl -fsS http://127.0.0.1:8000/health
curl -fsS http://127.0.0.1:8000/metrics
```

Run the CLI demo. Open localhost:9090/targets, check the api target is UP, then localhost:3000, sign in as admin with RL_GRAFANA from .env and open RuntimeLens | Probe safety. Wait for two scrapes. Increase over 5 minutes is an extrapolated estimate. Use /state for exact counts.

For the optional trace lab use `RL_OTLP=http://lgtm:4318 docker compose --profile monitor --profile traces up -d`. Recreating api clears the probe. Wait for startup, repeat the exercise, copy a trace value and search for that ID in Tempo at localhost:3001 in Explore. In the same Grafana use Loki with `{service_name="checkout"} |= "trace_id="` and append a filter for that ID. Check real label mappings in Explore. The second Grafana is bundled for local testing. There is no automatic cross-linking. Stop lgtm, send more requests and verify telemetry drops rise while /health and control calls succeed. A full queue discards telemetry. No durable delivery guarantee.

For disposable DDL checks run `docker compose --profile schema up -d postgres`, then `docker compose logs postgres` and `docker compose exec postgres psql -U postgres -c '\dt'`. Expect eight tables. The app does not use them yet. A fresh init runs the SQL automatically. The database uses temporary storage. Stop all profiles with `docker compose --profile '*' down`. Never use this test configuration for customer data.

## kind lab

Use a dedicated local cluster, never a production context. A namespace alone does not block pod traffic.

```bash
kind create cluster --name lens --image kindest/node:v1.37.0@sha256:a1ed56cfb0e7b93589bdf97c8cd566405a265939e3620fc4f5de89adff580ae5
docker build -t runtimelens:lab .
kind load docker-image runtimelens:lab --name lens
kubectl --context kind-lens create namespace lens
umask 077
secrets_file=$(mktemp)
grep -E '^RL_(AGENT|REVIEWER)=' .env > "$secrets_file"
kubectl --context kind-lens -n lens create secret generic lens-auth --from-env-file="$secrets_file"
rm -f "$secrets_file"
kubectl --context kind-lens -n lens apply -f deploy/kind.yaml
kubectl --context kind-lens -n lens rollout status deployment/lens
kubectl --context kind-lens -n lens port-forward deployment/lens 8000:8000
```

Run the CLI again. There is no Service or Ingress. Recreate is intentional. A restart loses state. Inspect events with `kubectl --context kind-lens -n lens describe deployment lens`. After testing, delete only this disposable cluster using `kind delete cluster --name lens`.

## Performance protocol

Start with `python benchmarks/micro.py`. Compare with the archived micro.json. These nanoseconds are direct calls, not HTTP latency. Use `python benchmarks/export_cases.py` to reproduce the static sample values. Each case uses a fresh probe with an injected clock.

For HTTP testing, run k6 on the same Linux host with a dedicated server. Launch the API as in the README. For the first variant prefix the uvicorn command with RL_DISABLED=1. This disables hook registration but retains the wrapper. Profile a separate SDK-free checkout build before claiming total overhead. Keep OTLP off, warm up for 30 s, restart before each variant and run at least five randomized blocks. Keep the same CPU limit and Python build.

```bash
k6 run --summary-trend-stats 'avg,p(50),p(95),p(99),max' --summary-export idle.json benchmarks/load.js
python lab.py propose
python lab.py approve
k6 run --summary-trend-stats 'avg,p(50),p(95),p(99),max' --summary-export miss.json benchmarks/load.js
python lab.py revoke
python lab.py propose
python lab.py approve
k6 run -e MATCH=1 --summary-trend-stats 'avg,p(50),p(95),p(99),max' --summary-export hit.json benchmarks/load.js
python lab.py state
```

The default is 50 requests/s for 30 s. Iteration 25 is the only match in hit mode. Verify exactly one capture and a still-active probe. This tests the bystander path with one match. To estimate capture latency, collect a separate series of independent, newly approved trials. A single match cannot establish p99. For fault testing, stop the collector, force an exporter timeout, fill the queue, expire a probe, then kill the process. Record CPU seconds and RSS with pidstat or container stats, k6 dropped iterations, latency distribution, exact capture counts and scenario labels. Keep raw files per run, machine specs, commit and run order. Never treat expected synthetic 500s as healthy production traffic.

## Optional GitHub Actions delivery

The hosted public replay already exists. For a separate EC2 deployment, provision only a static demo host after checking costs. The workflow never provisions infrastructure. Use a public Docker Hub repository named runtimelens-replay. Protect main and the public-replay GitHub environment with required reviewers. Set variables DOCKERHUB_USER and REPLAY_HOST, secrets DOCKERHUB_TOKEN with repository push scope, REPLAY_KNOWN_HOSTS verified via a trusted host console and a dedicated private REPLAY_SSH_KEY. Never reuse a personal key.

On the isolated host use rootless Docker for user replay, curl and Bash. Install deploy/switch-replay.sh as root-owned executable /usr/local/bin/lens-switch. Store only the registry namespace in /etc/lens-dockerhub-user. Restrict the dedicated authorized key with `restrict,command="/usr/local/bin/lens-switch"` before its public key. Ensure this noninteractive account sees the rootless Docker socket. Limit SSH to a trusted runner network, using a restricted self-hosted release runner if necessary. Never expose SSH broadly to make a hosted runner work. Terminate HTTPS at a reverse proxy to 127.0.0.1:8081. Only the replay is public.

Test a PR first. Dispatch the workflow from protected main. The release fetches a digest, tests port 8082, then replaces the static container. The switch has brief downtime. The script restores the prior container if a launch or local health check fails. Verify the external URL separately, then exercise rollback with the previous known-good digest via the forced command. Keep the previous image. Revoke unused credentials, terminate paid resources and inspect billing after the exercise. Before wider use, pin base images by digest, generate a full pip lock with hashes, scan images, produce an SBOM and verify provenance.
