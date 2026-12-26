"""Control plane API. Stateless: run as many replicas as you like in front of one PostgreSQL."""
import asyncio
import hashlib
import json
import logging
import os
import re
import time
import traceback
import uuid
from contextlib import asynccontextmanager, suppress
from typing import Annotated, Literal

import psycopg
from fastapi import Depends, FastAPI, Header, HTTPException, Query, Request
from fastapi.exceptions import RequestValidationError
from fastapi.responses import JSONResponse, PlainTextResponse
from prometheus_client import CollectorRegistry, Counter, Gauge, Histogram, generate_latest
from psycopg_pool import PoolTimeout
from pydantic import BaseModel, ConfigDict, Field

from runtimelens.spec import spec_hash, verify_approval

from .identity import Unavailable, workload_reviewer
from .slo import SloGuard
from .store import GENESIS, SCHEMA, Conflict, EvidenceConflict, QuotaExceeded, Store

log = logging.getLogger("runtimelens")
RETENTION_S = int(os.getenv("RL_RETENTION_S", "3600"))
LIMITS = {"max_open": int(os.getenv("RL_MAX_OPEN_PROBES", "20")), "per_hour": int(os.getenv("RL_MAX_PROPOSALS_PER_HOUR", "30"))}
if min(LIMITS.values()) < 1:
    raise SystemExit("RL_MAX_OPEN_PROBES and RL_MAX_PROPOSALS_PER_HOUR must be at least 1")
ANCHORED: dict[str, str] = {}
registry = CollectorRegistry()
REQUESTS = Counter("rl_api_requests_total", "Control plane requests", ["route", "code"], registry=registry)
LATENCY = Histogram("rl_api_seconds", "Control plane latency", ["route"], registry=registry,
                    buckets=(.002, .005, .01, .025, .05, .1, .25, .5, 1, 2))
DECISIONS = Counter("rl_decisions_total", "Probe decisions", ["action"], registry=registry)
PERMITS = Counter("rl_permits_total", "Disclosure slot requests", ["outcome"], registry=registry)
REFUSED = Counter("rl_quota_refusals_total", "Proposals over a limit", ["tenant", "limit"], registry=registry)
CONFLICTS = Counter("rl_evidence_conflicts_total", "Second uploads with other content", ["tenant"], registry=registry)
# Both targets are 99% within 5 s, so 5 must be a bucket. No labels: then the series exist before the first event.
ARM = Histogram("rl_arm_seconds", "From the approval until a worker says armed", registry=registry,
                buckets=(.5, 1, 2, 3, 4, 5, 6, 8, 10, 15, 30, 60, 300))
NOT_ARM = Counter("rl_arm_excluded_total", "Armed, but not a measure of speed", ["reason"], registry=registry)
EVIDENCE = Histogram("rl_evidence_seconds", "From the capture until its evidence is stored", registry=registry,
                     buckets=(.05, .1, .25, .5, 1, 2, 3, 5, 10, 30, 60))
SKEW = Counter("rl_clock_skew_total", "Snapshots from the future, counted as 0 s", registry=registry)
GUARD_UP = Gauge("rl_slo_guard_up", "1 if Prometheus answered this replica's last check", registry=registry)
FLEET = Gauge("rl_fleet", "Fleet state from live workers", ["tenant", "what"], registry=registry)


def load_principals() -> dict:
    """sha256(token), or the name of a Kubernetes service account -> {tenant, name, role, service}.

    People still use static tokens. Replace those with OIDC outside the lab.
    """
    with open(os.environ["RL_PRINCIPALS"], encoding="utf-8") as handle:
        return json.load(handle)


async def housekeeping(app):
    while True:
        await asyncio.sleep(float(os.getenv("RL_HOUSEKEEP_S", "5")))
        try:
            await asyncio.to_thread(tidy, app.state.store, app.state.guard)
        except Exception as error:                     # keep trying; probes also expire locally
            log.warning("housekeeping failed: %s", type(error).__name__)


def tidy(store: Store, guard: SloGuard):
    guard, answers = guard.for_one_pass()              # ask Prometheus once per service and window
    GUARD_UP.set(answers)                              # each pass, because without probes nobody would notice
    for tenant in store.tenants():
        try:
            tidy_tenant(store, guard, tenant)
        except PoolTimeout:                            # no database: the other tenants would wait in vain
            raise
        except Exception as error:                     # one tenant's lock or bad row must not stop the rest
            log.warning("housekeeping failed: tenant=%s %s", tenant, type(error).__name__)


def tidy_tenant(store: Store, guard: SloGuard, tenant: str):
    result = store.housekeep(tenant)                   # idempotent, so replicas may overlap
    for probe in result["active"]:
        if guard.regressed(probe["service"], probe["baseline"]):
            with suppress(Conflict):
                store.revoke(tenant, probe["id"], "slo-guard", "error_ratio_regressed")
                DECISIONS.labels("slo_revoke").inc()
    for name, value in store.gauges(tenant).items():
        FLEET.labels(tenant, name).set(value)
    head = result["audit_head"]
    if head and ANCHORED.get(tenant) != head["hash"]:  # anchor the chain outside the database
        ANCHORED[tenant] = head["hash"]
        log.info("audit_anchor tenant=%s seq=%s hash=%s", tenant, head["seq"], head["hash"])


@asynccontextmanager
async def lifespan(app):
    logging.basicConfig(level=logging.INFO, format="%(message)s")
    logging.getLogger("psycopg.pool").setLevel(logging.ERROR)
    app.state.principals = load_principals()
    app.state.reviewer = workload_reviewer()
    app.state.store = Store(os.environ["RL_DSN"], **LIMITS)
    app.state.store.open()
    app.state.guard = SloGuard()
    task = asyncio.create_task(housekeeping(app))
    yield
    task.cancel()
    with suppress(asyncio.CancelledError):
        await task
    app.state.store.close()


app = FastAPI(title="RuntimeLens control plane", version="0.2.10", lifespan=lifespan)


@app.middleware("http")
async def measure(request: Request, call_next):
    started = time.perf_counter()
    try:
        response = await call_next(request)
    except (psycopg.OperationalError, PoolTimeout):    # fail closed: no database, no new authority
        response = JSONResponse({"detail": "store unavailable"}, 503, headers={"Retry-After": "2"})
    except Exception as error:                         # a bug must still burn the error budget
        # Type and frames only: a database message can quote the row, and the row holds captured values.
        log.error("unhandled %s\n%s", type(error).__name__, "".join(traceback.format_tb(error.__traceback__)))
        response = JSONResponse({"detail": "internal error"}, 500)
    route = getattr(request.scope.get("route"), "path", "unmatched")
    REQUESTS.labels(route, response.status_code).inc()
    LATENCY.labels(route).observe(time.perf_counter() - started)
    return response


class Principal(BaseModel):
    tenant: str
    name: str
    role: Literal["investigator", "reviewer", "workload"]
    service: str | None = None                         # a workload may speak only for this one
    pod: uuid.UUID | None = None

    def process(self, boot_id: uuid.UUID) -> uuid.UUID:
        """A worker chooses its boot_id, so mix in the pod that the cluster vouched for. Then it can reach only rows,
        permits and evidence of its own pod, whatever it sends."""
        return uuid.uuid5(self.pod, str(boot_id)) if self.pod else boot_id


def pod_owner(state, token: str) -> dict | None:
    try:
        owner = state.reviewer.review(token)
    except Unavailable:                                # 503 and not 401: a worker gives up on a 4xx
        raise HTTPException(503, "cannot check the token now", headers={"Retry-After": "2"}) from None
    found = owner and state.principals.get(owner[0])
    if not found or found["role"] != "workload" or not found.get("service"):
        return None
    return {**found, "pod": owner[1]}


def allow(*roles):
    def check(request: Request, authorization: Annotated[str, Header()] = "") -> Principal:
        state, token = request.app.state, authorization.removeprefix("Bearer ")
        found = state.principals.get(hashlib.sha256(token.encode()).hexdigest())
        if state.reviewer and (found is None or found["role"] == "workload"):      # the shared lab token is worth nothing here
            found = pod_owner(state, token) if "workload" in roles else None
        if found is None:
            raise HTTPException(401, "unknown principal")
        if found["role"] not in roles:
            raise HTTPException(403, "role not allowed")
        return Principal(**found)
    return Depends(check)


Operator = Annotated[Principal, allow("investigator", "reviewer")]
Investigator = Annotated[Principal, allow("investigator")]
Reviewer = Annotated[Principal, allow("reviewer")]
Workload = Annotated[Principal, allow("workload")]


class Strict(BaseModel):
    model_config = ConfigDict(extra="forbid")


SERVICE = "^[a-z0-9][a-z0-9_-]{0,79}$"                  # it is formatted into a PromQL query in slo.py


class Proposal(Strict):
    service: str = Field(pattern=SERVICE)
    release: str = Field(max_length=120)
    target: str = Field(max_length=200)
    fingerprint: str = Field(pattern="^[0-9a-f]{64}$")
    event: Literal["return", "raise", "line"]
    line_offset: int | None = Field(default=None, ge=0, le=5000)
    subject_ref: str = Field(pattern="^[0-9a-f]{24}$")
    fields: list[Annotated[str, Field(max_length=120)]] = Field(min_length=1, max_length=12)
    ttl_s: int = Field(default=300, ge=5, le=3600)
    hit_cap: int = Field(default=3, ge=1, le=20)
    purpose: str = Field(min_length=8, max_length=300)


class Approval(Strict):
    spec_sha256: str
    reviewer: str
    expires_at: int
    signature: str = Field(max_length=200)


class Revoke(Strict):
    reason: str = Field(default="operator", max_length=100)


class Sync(Strict):
    boot_id: uuid.UUID
    service: str = Field(pattern=SERVICE)
    release: str = Field(max_length=120)
    python: str = Field(max_length=40)
    targets: list[dict] = Field(max_length=100)
    states: dict[uuid.UUID, Annotated[str, Field(max_length=60)]] = Field(max_length=500)
    counters: dict[str, int] = Field(max_length=40)


class PermitRequest(Strict):
    probe_id: uuid.UUID
    event_id: uuid.UUID
    boot_id: uuid.UUID


class Evidence(PermitRequest):
    slot: int = Field(ge=1, le=20)
    trace_id: str = Field(pattern="^[0-9a-f]{32}$")
    captured_at: float = Field(allow_inf_nan=False)   # infinity would spoil the sum of rl_evidence_seconds
    values: dict[str, dict[str, str | int] | bool | int | float | str | None] = Field(max_length=12)


@app.get("/healthz")
def healthz():
    return {"ok": True}                                # liveness never depends on the database


@app.get("/readyz")
def readyz(request: Request):
    version = request.app.state.store.schema_version()
    if version < SCHEMA:                               # so a rollout stops here, and the old replicas keep serving
        problem = f"the database has schema version {version}, this release needs {SCHEMA}: apply control_plane/migrations"
        log.error("not ready: %s", problem)
        raise HTTPException(503, problem)
    return {"ready": True}


@app.get("/metrics")
def metrics():
    return PlainTextResponse(generate_latest(registry), media_type="text/plain; version=0.0.4")


@app.get("/v1/targets")
def targets(request: Request, who: Operator):
    return request.app.state.store.targets(who.tenant)


@app.post("/v1/proposals", status_code=201)
def propose(request: Request, body: Proposal, who: Investigator):
    if (body.event == "line") != (body.line_offset is not None):
        raise HTTPException(422, "line_offset belongs to line probes only")
    live = [t for row in request.app.state.store.targets(who.tenant)
            if (row["service"], row["release"]) == (body.service, body.release) for t in row["targets"]]
    match = next((t for t in live if t["target"] == body.target and t.get("fingerprint") == body.fingerprint), None)
    if match is None:
        raise HTTPException(409, "no live worker runs that code")
    if not set(body.fields) <= set(match["fields"]):
        raise HTTPException(422, "field outside the service policy")
    spec = {"v": 1, "probe_id": str(uuid.uuid4()), "tenant": who.tenant, "requester": who.name,
            **body.model_dump(), "fields": sorted(set(body.fields))}
    try:
        request.app.state.store.create(who.tenant, spec, spec_hash(spec))
    except QuotaExceeded as error:                     # a metric, not an audit entry: a loop would grow the chain
        REFUSED.labels(who.tenant, error.limit).inc()
        raise HTTPException(429, str(error), headers={"Retry-After": str(error.retry_s)}) from None
    DECISIONS.labels("propose").inc()
    return {"probe_id": spec["probe_id"], "state": "pending", "spec": spec, "spec_sha256": spec_hash(spec)}


@app.get("/v1/probes")
def probes(request: Request, who: Operator):
    return request.app.state.store.probes(who.tenant)


@app.get("/v1/probes/{probe_id}")
def probe(request: Request, probe_id: uuid.UUID, who: Operator):
    row = request.app.state.store.probe(who.tenant, probe_id)
    if row is None:
        raise HTTPException(404, "not found")
    return row


@app.post("/v1/probes/{probe_id}/approval")
def approve(request: Request, probe_id: uuid.UUID, body: Approval, who: Reviewer):
    state = request.app.state
    row = state.store.probe(who.tenant, probe_id)
    if row is None:
        raise HTTPException(404, "not found")
    keys = {p["name"]: p["public_key"] for p in state.principals.values() if p["role"] == "reviewer"
            and p["tenant"] == who.tenant}
    if body.reviewer != who.name:
        raise HTTPException(403, "signature belongs to someone else")
    if reason := verify_approval(keys, row["spec"], body.model_dump(), time.time()):
        raise HTTPException(422, reason)
    state.store.approve(who.tenant, probe_id, body.model_dump(), state.guard.baseline(row["spec"]["service"]))
    DECISIONS.labels("approve").inc()
    return {"state": "active"}


@app.post("/v1/probes/{probe_id}/revoke")
def revoke(request: Request, probe_id: uuid.UUID, body: Revoke, who: Operator):
    request.app.state.store.revoke(who.tenant, probe_id, who.name, body.reason)   # anyone may stop one
    DECISIONS.labels("revoke").inc()
    return {"state": "revoked"}


@app.get("/v1/probes/{probe_id}/evidence")
def evidence(request: Request, probe_id: uuid.UUID, who: Operator):
    return JSONResponse(json.loads(json.dumps(request.app.state.store.evidence(who.tenant, probe_id, who.name),
                                              default=str)), headers={"Cache-Control": "no-store"})


@app.get("/v1/audit/verify")
def audit_verify(request: Request, who: Reviewer, seq: Annotated[int, Query(ge=0, lt=2**63)] = 0,
                 hash: Annotated[str, Query(pattern="^[0-9a-f]{64}$")] = GENESIS):
    """seq and hash: a checkpoint from an audit_anchor log line. The chain is checked from there."""
    if (seq == 0) != (hash == GENESIS):
        raise HTTPException(422, "a checkpoint needs both seq and hash")
    return request.app.state.store.verify_audit(who.tenant, seq, hash)


@app.post("/v1/agent/sync")
def agent_sync(request: Request, body: Sync, who: Workload):
    if who.service and who.service != body.service:
        raise HTTPException(403, "this identity belongs to another service")
    data = {**body.model_dump(), "boot_id": who.process(body.boot_id)}
    return {"probes": request.app.state.store.sync(who.tenant, data, arm_seen)}


def arm_seen(outcome: str, seconds: float):
    if outcome == "counted":
        ARM.observe(seconds)
    else:
        NOT_ARM.labels(outcome).inc()


@app.post("/v1/agent/permits", status_code=201)
def agent_permit(request: Request, body: PermitRequest, who: Workload):
    slot = request.app.state.store.grant(who.tenant, body.probe_id, body.event_id, who.process(body.boot_id), who.service)
    PERMITS.labels("granted" if slot else "refused").inc()
    if slot is None:
        raise HTTPException(409, "no disclosure slot")
    return {"slot": slot}


@app.post("/v1/agent/evidence", status_code=201)
def agent_evidence(request: Request, body: Evidence, who: Workload):
    if len(json.dumps(body.values)) > 8192 or not all(
            re.fullmatch("withheld|hash|length|decimal", k) for v in body.values.values() if isinstance(v, dict) for k in v):
        raise HTTPException(422, "invalid evidence")
    data = {**body.model_dump(), "boot_id": who.process(body.boot_id)}
    try:
        outcome = request.app.state.store.add_evidence(who.tenant, data, RETENTION_S)
    except EvidenceConflict:
        CONFLICTS.labels(who.tenant).inc()
        raise
    if outcome is None:
        raise HTTPException(409, "permit, state or fields do not match")
    if outcome == "stored":                            # a retry is the same snapshot
        took = time.time() - body.captured_at          # two clocks. A worker that lags looks slow, one that is ahead looks fast
        SKEW.inc(took < 0)
        EVIDENCE.observe(max(0, took))
    return {"stored": True}


@app.exception_handler(RequestValidationError)
def malformed(_request, error):
    """FastAPI's own answer repeats the input. Infinity in it cannot be encoded, so the answer became a 500 and a retry."""
    return JSONResponse({"detail": [{k: e[k] for k in ("type", "loc", "msg")} for e in error.errors()]}, 422)


@app.exception_handler(psycopg.DataError)
def unstorable(_request, _error):
    return JSONResponse({"detail": "value cannot be stored"}, 422)      # 4xx, so the agent stops retrying


@app.exception_handler(Conflict)
def conflict(_request, error):
    return JSONResponse({"detail": str(error)}, 409)
