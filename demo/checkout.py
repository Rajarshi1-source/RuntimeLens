"""The production app under investigation. It knows nothing about RuntimeLens unless RL_MODE=sdk.
Traces and logs go out over OTLP when OTEL_EXPORTER_OTLP_ENDPOINT is set.

Three customers get the same HTTP 500 and the same log line, for three different reasons.
"""
import hashlib
import hmac
import json
import os
import sys
import time
from dataclasses import dataclass

from fastapi import FastAPI, Header, Request
from fastapi.responses import JSONResponse, PlainTextResponse
from prometheus_client import CollectorRegistry, Counter, Histogram, generate_latest

SERVICE = "checkout"
ACTIVE_REV = 2
RULE_CAP = 100
# Stands in for a per-customer discount cache such as Redis.
CACHE = {
    "user-7842": {"rev": 1, "amount": 750, "currency": "INR"},     # stale: policy moved to rev 2
    "user-9001": {"rev": 2, "amount": 750, "currency": "INR"},     # fresh, but the rule itself is wrong
    "user-5555": {"rev": 2, "amount": 90, "currency": "USD"},      # cached in another currency
}
DEFAULT = {"rev": 2, "amount": 50, "currency": "INR"}
RATE = {("USD", "INR"): 85, ("INR", "INR"): 1}

registry = CollectorRegistry()
REQUESTS = Counter("http_requests_total", "Requests", ["service", "code"], registry=registry)
LATENCY = Histogram("http_request_seconds", "Latency", ["service"], registry=registry)


@dataclass
class User:
    id: str
    tier: str
    email: str


@dataclass
class Order:
    total: int
    currency: str


def calculate_discount(user, order, cache, active_rev):
    entry = cache.get(user.id, DEFAULT)
    cached_rev = entry["rev"]
    cached_currency = entry["currency"]
    rule_cap = RULE_CAP
    discount = entry["amount"] * RATE[(cached_currency, order.currency)]
    final_price = order.total - discount
    if final_price < 0:
        raise ValueError("Invalid order price")
    return final_price


app = FastAPI(title="checkout")
tracer = logger = None
if os.getenv("OTEL_EXPORTER_OTLP_ENDPOINT"):
    from demo.otel import configure
    tracer, logger = configure(SERVICE)


@app.middleware("http")
async def observe(request: Request, call_next):
    started = time.perf_counter()
    if tracer and request.url.path.startswith("/api/"):
        from demo.otel import server_span
        with server_span(tracer, request) as span:
            response = await call_next(request)
            span.set_attribute("http.response.status_code", response.status_code)
    else:
        response = await call_next(request)
    if request.url.path != "/metrics":
        REQUESTS.labels(SERVICE, response.status_code).inc()
        LATENCY.labels(SERVICE).observe(time.perf_counter() - started)
    return response


@app.post("/api/checkout")
async def checkout(x_subject: str = Header("guest"), traceparent: str = Header("")):
    user = User(x_subject, "PREMIUM", f"{x_subject}@example.com")
    order = Order(500, "INR")
    try:
        price = calculate_discount(user, order, CACHE, ACTIVE_REV)
        return {"status": "accepted", "price": price}
    except ValueError as error:
        ref = hmac.new(os.getenv("RL_SUBJECT_SALT", "").encode(), x_subject.encode("latin-1"), hashlib.sha256).hexdigest()[:24]
        print(json.dumps({"level": "ERROR", "message": str(error), "path": "/api/checkout", "status": 500,
                          "subject_ref": ref, "trace_id": traceparent[3:35]}), file=sys.stderr, flush=True)
        if logger:
            logger.error(str(error), extra={"subject_ref": ref, "path": "/api/checkout"})
        return JSONResponse({"status": "rejected"}, 500)


@app.post("/lab/fail")
async def fail():
    """Raises the service error ratio, for the SLO guard exercise."""
    return JSONResponse({"status": "failed"}, 500)


@app.get("/healthz")
async def healthz():
    return {"ok": True}


@app.get("/metrics")
async def metrics():
    return PlainTextResponse(generate_latest(registry), media_type="text/plain; version=0.0.4")


if os.getenv("RL_MODE") == "sdk":
    from runtimelens.agent import instrument
    token_file = os.getenv("RL_WORKLOAD_TOKEN_FILE", "")                   # Kubernetes
    app.state.lens = instrument(app, os.environ["RL_POLICY"], os.environ["RL_URL"], "" if token_file else os.environ["RL_WORKLOAD_TOKEN"],
                                token_file=token_file, gate=os.getenv("RL_GATE", "1") == "1")
