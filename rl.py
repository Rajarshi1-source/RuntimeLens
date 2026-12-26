"""Operator CLI. `python rl.py init` creates a local lab; the reviewer key stays on this machine."""
import argparse
import ast
import decimal
import hashlib
import json
import os
import pathlib
import secrets
import sys
import time
import uuid

import httpx

from diagnosis.planner import judge, plan
from runtimelens.spec import new_keypair, sign_approval, spec_hash, subject_ref

HOME = os.getenv("RL_HOME", ".rl")
TARGET = "demo.checkout:calculate_discount"
FIELDS = {                                             # exposure: higher means more sensitive
    "order.total": {"exposure": 2}, "order.currency": {"exposure": 1}, "discount": {"exposure": 2},
    "final_price": {"exposure": 2}, "rule_cap": {"exposure": 1}, "cached_rev": {"exposure": 1},
    "active_rev": {"exposure": 1}, "cached_currency": {"exposure": 1}, "user.tier": {"exposure": 3},
    "user.email": {"exposure": 9, "action": "hash"},
}


def path(name):
    return os.path.join(HOME, name)


def save(name, data, mode=0o600):
    with open(os.open(path(name), os.O_CREAT | os.O_EXCL | os.O_WRONLY, mode), "w") as handle:
        handle.write(data if isinstance(data, str) else json.dumps(data, indent=2))


def load(name):
    with open(path(name), encoding="utf-8") as handle:
        return json.load(handle)


def init(_):
    if not hasattr(os, "getuid"):                     # before any key is written
        sys.exit("The lab needs Linux user ids and file modes. Run this in WSL2, on the Linux filesystem.")
    os.makedirs(HOME, mode=0o700)
    private, public = new_keypair()
    tokens = {role: secrets.token_urlsafe(32) for role in ("investigator", "reviewer", "workload")}
    names = {"investigator": "agent-ravi", "reviewer": "reviewer-asha", "workload": "checkout"}
    principals = {hashlib.sha256(t.encode()).hexdigest(): {"tenant": "demo", "name": names[r], "role": r}
                  for r, t in tokens.items()}
    next(p for p in principals.values() if p["role"] == "reviewer")["public_key"] = public
    # In Kubernetes a worker is known by its service account. deploy/k8s creates this one.
    principals["system:serviceaccount:runtimelens:checkout"] = {"tenant": "demo", "name": "checkout", "role": "workload",
                                                                "service": "checkout"}
    salt = secrets.token_hex(16)
    save("principals.json", principals)
    save("reviewer.key", private)
    save("tokens.json", tokens)
    save("policy.json", {"tenant": "demo", "service": "checkout", "release": "v2.4.1", "subject_header": "x-subject",
                         "subject_salt": salt, "reviewers": {names["reviewer"]: public}, "max_ttl_s": 600,
                         "max_hits": 5, "max_overhead_ratio": 0.005, "lease_s": 15,
                         "targets": {TARGET: {"fields": FIELDS}}})
    save("lab.env", "".join(f"{k}={v}\n" for k, v in {
        "RL_WORKLOAD_TOKEN": tokens["workload"], "RL_SUBJECT_SALT": salt,
        "RL_UID": os.getuid(), "RL_DB_PASSWORD": secrets.token_hex(16), "RL_GRAFANA_PASSWORD": secrets.token_hex(12)}.items()))
    print(f"Created {HOME}/. Keep it out of Git. Only reviewer.key can authorise a probe.")


def call(role, method, route, **kwargs):
    reply = httpx.request(method, os.getenv("RL_URL", "http://127.0.0.1:8080") + route, timeout=5, trust_env=False,
                          headers={"Authorization": "Bearer " + load("tokens.json")[role]}, **kwargs)
    if reply.status_code >= 400:
        sys.exit(f"{reply.status_code}: {reply.text}")
    return reply.json()


def show(data):
    print(json.dumps(data, indent=2, default=str))


def pack(args):
    with open(args.hypotheses, encoding="utf-8") as handle:
        return json.load(handle)


def live_target():
    for row in call("investigator", "GET", "/v1/targets"):
        for item in row["targets"]:
            if item["target"] == TARGET:
                return row, item
    sys.exit("No live checkout worker. Start or attach one first.")


def source_of(target: str) -> str:
    """The function as it is in this checkout. Not imported, only read."""
    module, _, name = target.partition(":")
    text = pathlib.Path(__file__).with_name(module.split(".")[0]).joinpath(*module.split(".")[1:]).with_suffix(".py").read_text(encoding="utf-8")
    return next(ast.get_source_segment(text, n) for n in ast.parse(text).body
                if isinstance(n, (ast.FunctionDef, ast.AsyncFunctionDef)) and n.name == name)


def propose(args):
    if args.shadow:                                    # asked for, so a missing setting is said before anything is filed
        from diagnosis import llm, shadow
        try:
            writer = llm.OpenAICompatible()
        except KeyError as missing:
            sys.exit(f"--shadow needs {missing}")
    row, item = live_target()
    allowed = {f: r["exposure"] for f, r in item["fields"].items()}
    chosen = plan(pack(args), allowed)
    if chosen["status"] != "capture":
        sys.exit(json.dumps(chosen))
    chosen["fields"] = sorted({*chosen["fields"], *args.also})
    print("plan:", json.dumps(chosen))
    ref = subject_ref(load("policy.json")["subject_salt"], args.user)
    show(call("investigator", "POST", "/v1/proposals", json={
        "service": row["service"], "release": row["release"], "target": TARGET, "fingerprint": item["fingerprint"],
        "event": "raise", "subject_ref": ref, "fields": chosen["fields"], "ttl_s": args.ttl, "hit_cap": args.hits,
        "purpose": args.purpose}))
    if args.shadow:                                    # last: a slow or broken provider cannot hold the probe up
        shadow.observe(writer, writer.model, source_of(TARGET), args.log_line, allowed,
                       {k: chosen[k] for k in ("fields", "exposure")}, path("shadow.jsonl"))


def approve(args):
    probe = call("reviewer", "GET", f"/v1/probes/{args.probe}")
    show(probe["spec"])
    if not args.yes and input("Sign exactly this scope? Type approve: ") != "approve":
        sys.exit("Not signed.")
    with open(path("reviewer.key"), encoding="utf-8") as handle:
        signed = sign_approval(handle.read(), "reviewer-asha", probe["spec"], int(time.time()) + probe["spec"]["ttl_s"])
    assert signed["spec_sha256"] == spec_hash(probe["spec"])
    call("reviewer", "POST", f"/v1/probes/{args.probe}/approval", json=signed)
    show(armed(args.probe, probe["spec"]))


def armed(probe_id, spec, seconds=6) -> dict:
    """An idle worker polls every 4 s, so a failure repeated at once would be missed. Wait until all have answered."""
    deadline = time.monotonic() + seconds
    while True:
        live = sum(t["workers"] for t in call("reviewer", "GET", "/v1/targets")
                   if (t["service"], t["release"]) == (spec["service"], spec["release"]))
        row = call("reviewer", "GET", f"/v1/probes/{probe_id}")
        answered = sum(w["count"] for w in row["workers"])
        if 0 < live <= answered or time.monotonic() > deadline:
            return {"state": row["state"], "workers": row["workers"], "live_workers": live}
        time.sleep(0.25)


def diagnose(args):
    show(judge(pack(args), call("investigator", "GET", f"/v1/probes/{args.probe}/evidence")))


def literal(value) -> str | None:
    """Python source for a captured scalar, or None. Evidence is data: only repr() of known types is emitted."""
    if type(value) in (int, float, bool, str):
        return repr(value)
    if type(value) is dict and set(value) == {"decimal"}:
        return f"Decimal({str(decimal.Decimal(value['decimal']))!r})"
    return None


def export_test(args):
    """Turn one approved snapshot into a local reproduction. Works for the demo target's inputs."""
    rows = call("investigator", "GET", f"/v1/probes/{args.probe}/evidence")
    needed = {"order.total", "order.currency", "cached_rev", "active_rev", "cached_currency", "discount"}
    row = next((r for r in rows if all(literal(r["payload"].get(f)) for f in needed)), None)
    if row is None:
        sys.exit("Not reproducible from this evidence. Fields needed: " + ", ".join(sorted(needed)))
    v = {f: literal(row["payload"][f]) for f in needed}
    print(f'''"""Regression test generated from evidence {uuid.UUID(row["event_id"])}. Review before committing."""
from decimal import Decimal  # noqa: F401

from demo.checkout import RATE, Order, User, calculate_discount


def test_checkout_does_not_reject_valid_order():
    rate = RATE[({v["cached_currency"]}, {v["order.currency"]})]
    cache = {{"captured": {{"rev": {v["cached_rev"]}, "amount": {v["discount"]} // rate, "currency": {v["cached_currency"]}}}}}
    price = calculate_discount(User("captured", "", ""), Order({v["order.total"]}, {v["order.currency"]}), cache, {v["active_rev"]})
    assert price >= 0''')


def audit(args):
    seq, _, digest = (args.point or "").partition(":")
    found = call("reviewer", "GET", "/v1/audit/verify", params={"seq": seq, "hash": digest} if args.point else None)
    if found["intact"]:                                # keep it outside the database, and start there next time
        found["checkpoint"] = f"{int(seq or 0) + found['entries']}:{found['head']}"
    show(found)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    sub = parser.add_subparsers(required=True)
    def add(name, function, *positional):
        p = sub.add_parser(name)
        p.set_defaults(run=function)
        for item in positional:
            p.add_argument(item)
        return p
    add("init", init)
    p = add("propose", propose, "user")
    p.add_argument("--hits", type=int, default=3)
    p.add_argument("--ttl", type=int, default=300)
    p.add_argument("--also", nargs="*", default=[], help="extra fields, e.g. order.total for export-test")
    p.add_argument("--purpose", default="Checkout 500 for one customer")
    p.add_argument("--hypotheses", default="diagnosis/checkout_pack.json")
    p.add_argument("--shadow", action="store_true", help="also ask the model in RL_LLM_MODEL. Its answer is only logged")
    p.add_argument("--log-line", default="Invalid order price", help="what the model is told about the failure")
    add("approve", approve, "probe").add_argument("--yes", action="store_true")
    add("diagnose", diagnose, "probe").add_argument("--hypotheses", default="diagnosis/checkout_pack.json")
    add("export-test", export_test, "probe")
    add("ref", lambda a: print(subject_ref(load("policy.json")["subject_salt"], a.user)), "user")
    add("targets", lambda a: show(call("investigator", "GET", "/v1/targets")))
    add("probes", lambda a: show(call("investigator", "GET", "/v1/probes")))
    add("show", lambda a: show(call("investigator", "GET", f"/v1/probes/{a.probe}")), "probe")
    add("evidence", lambda a: show(call("investigator", "GET", f"/v1/probes/{a.probe}/evidence")), "probe")
    add("revoke", lambda a: show(call("reviewer", "POST", f"/v1/probes/{a.probe}/revoke", json={})), "probe")
    add("audit", audit).add_argument("--from", dest="point", metavar="SEQ:HASH", help="a checkpoint from an audit_anchor log line")
    args = parser.parse_args()
    args.run(args)


if __name__ == "__main__":
    main()
