"""Shadow mode: a model writes hypotheses next to the rule pack. They are logged and never used.

    python rl.py propose USER --shadow             # adds a line to .rl/shadow.jsonl
    python -m diagnosis.shadow .rl/shadow.jsonl    # exit 0: two clean weeks. 1: not yet. 2: nothing logged
"""
import datetime
import json
import sys
import time

from .llm import PROMPT_VERSION, draft
from .planner import fields_of, parse, plan

DAYS, RECENT, FEW = 14, 7, 3                           # up to two bad answers a week are chance, not a trend


def observe(writer, model: str, source: str, log_line: str, allowed: dict, rules: dict, path) -> None:
    """Runs after the probe was filed. Whatever goes wrong here, the investigation goes on."""
    try:
        started = time.monotonic()
        result = draft(writer, source, log_line, list(allowed), [])
        row = {"at": datetime.datetime.now(datetime.UTC).isoformat(timespec="seconds"), "model": model, "prompt": PROMPT_VERSION,
               **result, "seconds": round(time.monotonic() - started, 2), "rules": rules, "outside_policy": []}
        if result["origin"] != "rules":
            asked = frozenset().union(*(fields_of(parse(t)) for h in result["hypotheses"] for t in h["tests"]))
            chosen = plan(result["hypotheses"], allowed)
            row |= {"outside_policy": sorted(asked - set(allowed)), "status": chosen["status"],
                    "fields": chosen["fields"], "exposure": chosen.get("exposure")}
        with open(path, "a", encoding="utf-8") as handle:
            handle.write(json.dumps(row) + "\n")
    except Exception as error:
        print(f"shadow: nothing logged ({type(error).__name__})", file=sys.stderr)


def day(row) -> datetime.datetime:
    return datetime.datetime.fromisoformat(row["at"])


def reasons_to_wait(rows: list[dict]) -> list[str]:
    """For one model and prompt. The rules are in Rev 2, section 16.5, and in the eval skill."""
    rows, reasons = sorted(rows, key=day), []
    days = (day(rows[-1]) - day(rows[0])).days
    if days < DAYS:
        reasons.append(f"{days} of {DAYS} days")
    if outside := sum(bool(r["outside_policy"]) for r in rows):
        reasons.append(f"asked for fields outside the policy {outside} times")
    if refused := sum(r.get("fallback_reason") == "BadHypothesis" for r in rows):
        reasons.append(f"refused by the validator {refused} times")
    start = day(rows[-1]) - datetime.timedelta(days=RECENT)
    parts = [r for r in rows if day(r) <= start], [r for r in rows if day(r) > start]
    before, now = (sum(r["origin"] == "rules" for r in part) for part in parts)
    if parts[0] and now >= FEW and now * len(parts[0]) >= 2 * before * len(parts[1]):
        reasons.append(f"fallback rate at least doubled: {now} of {len(parts[1])} this week, {before} of {len(parts[0])} before")
    return reasons


def main(argv=None) -> int:
    path, rows, unreadable = (argv or sys.argv[1:] or [".rl/shadow.jsonl"])[0], [], 0
    try:
        with open(path, encoding="utf-8") as handle:
            for line in handle:
                try:
                    rows.append(json.loads(line))
                except ValueError:                     # cut off by a crash
                    unreadable += 1
    except OSError:
        pass
    if not rows:
        print(f"nothing logged in {path}", file=sys.stderr)
        return 2
    print("| model | prompt | asked | fallbacks | same fields as the rules | wait because |\n| --- | --- | ---: | ---: | ---: | --- |")
    waiting = False
    for model, prompt in sorted({(r["model"], r["prompt"]) for r in rows}):
        mine = [r for r in rows if (r["model"], r["prompt"]) == (model, prompt)]
        why = reasons_to_wait(mine)
        waiting |= bool(why)
        same = sum("fields" in r and r["fields"] == r["rules"].get("fields") for r in mine)
        print(f"| {model} | {prompt} | {len(mine)} | {sum(r['origin'] == 'rules' for r in mine)} | {same} | {'; '.join(why)} |")
    if unreadable:
        print(f"{unreadable} unreadable lines were skipped")
    return int(waiting)


if __name__ == "__main__":
    sys.exit(main())
