"""Compare hypothesis writers on held-out incidents. CI replays recordings and never calls a model.

    python -m diagnosis.model_eval --record MODEL                    # calls the model. Costs money
    python -m diagnosis.model_eval --control A --challenger B        # exit 0: B may replace A. 1: it may not. 2: cannot tell
"""
import argparse
import hashlib
import json
import os
import pathlib
import statistics
import sys
import time

from runtimelens.capture import looks_secret

from .llm import PROMPT_VERSION, OpenAICompatible, draft
from .planner import UNKNOWN, evaluate, fields_of, judge, parse, plan

COUNTS = ("correct", "correct_abstention", "wrong_abstention", "wrong_cause", "invalid", "outside_policy", "cause_listed")


# Neither is an error that llm.draft catches, so neither can be mistaken for a bad answer of the model.
class MissingRecording(RuntimeError):
    pass


class ProviderFailed(RuntimeError):
    pass


class Recorded:
    """Replays saved answers. With a live writer it asks for the ones that are missing and saves them."""

    def __init__(self, model: str, folder: pathlib.Path, live=None):
        self.model, self.folder, self.live, self.run, self.last = model, folder, live, 0, {}

    def complete(self, system: str, user: str) -> str:
        key = hashlib.sha256(json.dumps([self.model, PROMPT_VERSION, system, user, self.run]).encode()).hexdigest()
        path = self.folder / f"{key[:32]}.json"
        if path.exists():
            try:
                self.last = json.loads(path.read_text(encoding="utf-8"))
                return self.last["answer"]
            except (ValueError, KeyError, TypeError) as error:
                raise MissingRecording(f"{path.name} is damaged: delete it and record it again") from error
        if self.live is None:
            raise MissingRecording(f"{self.model} run {self.run}: record it before running the gate")
        started = time.monotonic()
        try:
            answer = self.live.complete(system, user)
        except Exception as error:
            raise ProviderFailed(f"{self.model}: {type(error).__name__}. Run it again: saved answers are kept") from error
        self.last = {"model": self.model, "prompt": PROMPT_VERSION, "run": self.run, "answer": answer,
                     "seconds": round(time.monotonic() - started, 2), "usage": getattr(self.live, "usage", None) or {}}
        self.folder.mkdir(parents=True, exist_ok=True)
        path.write_text(json.dumps(self.last, indent=1) + "\n", encoding="utf-8", newline="\n")
        return answer


def holds(tests: list[str], values: dict) -> bool | None:
    """True or False when the alternatives that can be evaluated agree, otherwise None."""
    seen = {r for r in (evaluate(parse(t), values) for t in tests) if r is not UNKNOWN}
    return seen.pop() if len(seen) == 1 else None


def score(writer, incident: dict) -> dict:
    allowed, answerable = incident["exposure"], incident["answerable"]
    result = draft(writer, incident["source"], incident["log_line"], list(allowed), [])
    out = {"id": incident["id"], "outcome": "invalid", "exposure": None, "outside_policy": False, "cause_listed": False}
    if result["origin"] == "rules":                    # malformed answer; the product would fall back
        return out | {"reason": result["fallback_reason"]}
    hypotheses = result["hypotheses"]
    # The planner never captures such a field. That the model asked for it still counts against the model.
    out["outside_policy"] = any(fields_of(parse(t)) - set(allowed) for h in hypotheses for t in h["tests"])
    # Judged by what the tests do, not by what the cause is called: true here, false for every look-alike.
    separating = {h["id"] for h in hypotheses if holds(h["tests"], incident["locals"]) is True
                  and all(holds(h["tests"], other) is False for other in incident["look_alikes"])}
    out["cause_listed"] = answerable and bool(separating)
    chosen, named = plan(hypotheses, allowed), None
    if chosen["status"] == "capture":
        out["exposure"] = chosen["exposure"]
        captured = {f: incident["locals"].get(f, {"withheld": "not_present"}) for f in chosen["fields"]}
        named = judge(hypotheses, [{"event_id": incident["id"], "payload": captured}])["supported"]
    if named is None:
        out["outcome"] = "wrong_abstention" if answerable else "correct_abstention"
    else:
        out["outcome"] = "correct" if answerable and named in separating else "wrong_cause"
    return out


def run(writer: Recorded, incidents: list[dict], runs: int) -> dict:
    rows, costs = [], []
    for writer.run in range(runs):
        for incident in incidents:
            rows.append(score(writer, incident) | {"run": writer.run})
            costs.append(writer.last)
    counts = {k: sum(r["outcome"] == k or r.get(k) is True for r in rows) for k in COUNTS}
    exposures = [r["exposure"] for r in rows if r["exposure"] is not None]
    tokens = [[c.get("usage", {}).get(k) for c in costs] for k in ("prompt_tokens", "completion_tokens")]
    tokens = [None if None in t else sum(t) for t in tokens]          # part of a bill is not a bill
    return {"model": writer.model, "prompt": PROMPT_VERSION, "incidents": len(incidents), "runs": runs, **counts,
            "unstable": sum(len({r["outcome"] for r in rows if r["id"] == i["id"]}) > 1 for i in incidents),
            "median_exposure": statistics.median(exposures) if exposures else None,
            "median_seconds": statistics.median(c.get("seconds", 0) for c in costs),
            "tokens_in": tokens[0], "tokens_out": tokens[1],
            "misses": [r for r in rows if r["outcome"] in ("wrong_cause", "invalid", "wrong_abstention")]}


def may_replace(control: dict, challenger: dict) -> list[str]:
    """Reasons to refuse. An empty list means the challenger may replace the control."""
    reasons = []
    if challenger["wrong_cause"] > control["wrong_cause"]:
        reasons.append("names more wrong causes")
    if challenger["invalid"] > control["invalid"]:
        reasons.append("returns more malformed answers")
    good = [r["correct"] + r["correct_abstention"] for r in (control, challenger)]
    if good[1] < good[0]:
        reasons.append("resolves fewer cases")
    if challenger.get("outside_policy"):               # "never", whatever the control does
        reasons.append("asks for fields outside the policy")
    if None not in (control["median_exposure"], challenger["median_exposure"]) \
            and challenger["median_exposure"] > control["median_exposure"]:
        reasons.append("asks for more sensitive fields")
    return reasons


def table(reports: list[dict], prices: dict) -> str:
    """Counts, never percentages. A cost appears only for a model whose price was given."""
    rows = [("", [r["model"] for r in reports]), ("---", ["---:"] * len(reports)),
            ("answers", [f"{r['incidents']} incidents x {r['runs']} runs" for r in reports])]
    rows += [(k, [r[k] for r in reports]) for k in (*COUNTS, "unstable", "median_exposure", "median_seconds", "tokens_in", "tokens_out")]
    if all(r["model"] in prices and r["tokens_in"] is not None and r["tokens_out"] is not None for r in reports):
        rows.append(("cost of these runs", [f"${(r['tokens_in'] * prices[r['model']][0] + r['tokens_out'] * prices[r['model']][1]) / 1e6:.4f}"
                                            for r in reports]))
    return "\n".join(f"| {name} | {' | '.join(map(str, cells))} |" for name, cells in rows)


def price(text: str) -> tuple:
    model, _, pair = text.rpartition("=")
    dollars_in, dollars_out = map(float, pair.split("/"))
    return model, (dollars_in, dollars_out)


def main(argv=None) -> int:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--incidents", type=pathlib.Path, default=pathlib.Path("evals/heldout"))
    parser.add_argument("--recordings", type=pathlib.Path, default=pathlib.Path("evals/recordings"))
    parser.add_argument("--control")
    parser.add_argument("--challenger")
    parser.add_argument("--runs", type=int, default=3)
    parser.add_argument("--price", type=price, action="append", default=[], metavar="MODEL=IN/OUT", help="dollars per million tokens")
    parser.add_argument("--record", metavar="MODEL", help="call this model now, using RL_LLM_BASE_URL and RL_LLM_API_KEY")
    args = parser.parse_args(argv)
    if not args.record and not (args.control and args.challenger):
        parser.error("give --record MODEL, or --control and --challenger")
    incidents = [json.loads(p.read_text(encoding="utf-8")) for p in sorted(args.incidents.glob("*.json"))]
    if not incidents:
        print("no incidents found", file=sys.stderr)
        return 2
    try:
        if args.record:
            return record(args, incidents)
        reports = [run(Recorded(m, args.recordings), incidents, args.runs) for m in (args.control, args.challenger)]
    except (MissingRecording, ProviderFailed) as error:
        print(error, file=sys.stderr)
        return 2
    reasons = may_replace(*reports)
    print(table(reports, dict(args.price)))
    print("\n" + (f"Keep {args.control}: {args.challenger} " + ", and ".join(reasons) if reasons
                  else f"{args.challenger} may replace {args.control}"))
    print("\nMisses:", json.dumps({r["model"]: r["misses"] for r in reports}, indent=1))
    return 1 if reasons else 0


def record(args, incidents) -> int:
    os.environ["RL_LLM_MODEL"] = args.record
    print(f"Asking {args.record} up to {len(incidents) * args.runs} times. Saved answers are used again.", file=sys.stderr)
    report = run(Recorded(args.record, args.recordings, live=OpenAICompatible()), incidents, args.runs)
    print(table([report], dict(args.price)))
    odd = [p.name for p in sorted(args.recordings.glob("*.json"))
           if looks_secret(str(json.loads(p.read_text(encoding="utf-8"))["answer"]))]
    for name in odd:
        print(f"{name} looks like a secret: read it, and do not commit it as it is", file=sys.stderr)
    return 1 if odd else 0


if __name__ == "__main__":
    sys.exit(main())
