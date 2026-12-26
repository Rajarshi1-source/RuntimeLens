"""Checks held-out incidents for format and fairness. It never judges a cause, and it calls no model.

    python evals/check_heldout.py [folder]          default: evals/heldout
"""
import ast
import json
import keyword
import math
import pathlib
import sys

KEYS = {"id", "author", "source", "log_line", "exposure", "locals", "look_alikes", "answerable"}
MINIMUM, HIDDEN_SHARE = 30, 1 / 3
MAX_SOURCE, MAX_LOG_LINE = 6000, 500                    # llm.draft cuts off the rest


def plain(value) -> bool:
    """What a real snapshot can hold: a scalar, a marked amount, or a hash."""
    if isinstance(value, dict):
        return len(value) == 1 and next(iter(value)) in ("decimal", "hash") and isinstance(next(iter(value.values())), str)
    return value is None or type(value) in (int, bool, str) or (type(value) is float and math.isfinite(value))


def named(field: str) -> bool:
    return all(part.isidentifier() and not keyword.iskeyword(part) for part in field.split("."))


def problems(case: dict, name: str) -> list[str]:
    if set(case) != KEYS:
        return [f"needs exactly these keys: {', '.join(sorted(KEYS))}"]
    found, mine, others, visible = [], case["locals"], case["look_alikes"], case["exposure"]
    if case["id"] != name:
        found.append("the id must be the file name")
    if not str(case["author"]).strip():
        found.append("author is empty")
    if type(case["answerable"]) is not bool:
        found.append("answerable must be true or false")
    try:
        ast.parse(case["source"])
        if len(case["source"]) > MAX_SOURCE or len(case["log_line"]) > MAX_LOG_LINE:
            found.append("source or log_line is longer than the model sees")
        if not case["log_line"].strip() or case["log_line"] not in case["source"]:
            found.append("log_line does not appear in the source, so nobody could connect them")
    except (SyntaxError, TypeError, ValueError, AttributeError):
        found.append("source is not valid Python")
    if not visible or not all(type(v) is int and v >= 0 for v in visible.values()):
        found.append("exposure needs a whole number from 0 for each field that the policy allows")
    if not others:
        return found + ["needs at least one look-alike: same symptom, other cause"]
    if any(set(o) != set(mine) for o in others):
        return found + ["every look-alike needs the same fields as locals"]
    if not all(map(named, mine)):
        found.append("a field is not a name such as total or order.total, so no test could use it")
    if not set(visible) <= set(mine):
        found.append("exposure names a field that locals does not have")
    if not all(plain(v) for row in (mine, *others) for v in row.values()):
        found.append('values must be numbers, text, true, false, null, {"decimal": "1.50"} or {"hash": "aa"}')
    differs = lambda other, names: any(mine.get(f) != other.get(f) for f in names)
    if not all(differs(o, mine) for o in others):
        found.append("a look-alike is identical to the incident")
    elif case["answerable"] is True and not all(differs(o, visible) for o in others):
        found.append("marked answerable, but one look-alike differs only in fields that the policy hides")
    elif case["answerable"] is False and all(differs(o, visible) for o in others):
        found.append("marked unanswerable, but the allowed fields already separate it from every look-alike")
    return found


def main(folder="evals/heldout") -> int:
    bad, cases = 0, []
    for path in sorted(pathlib.Path(folder).glob("*.json")):
        try:
            case = json.loads(path.read_text(encoding="utf-8"))
            why = problems(case, path.stem) if isinstance(case, dict) else ["is not a JSON object"]
        except (ValueError, TypeError, AttributeError) as error:
            case, why = None, [f"cannot be read: {type(error).__name__}"]
        bad += bool(why)
        cases += [case] * (not why)
        for reason in why:
            print(f"{path.name}: {reason}")
    hidden = sum(not c["answerable"] for c in cases)
    print(f"{len(cases)} good, {bad} to fix, {hidden} unanswerable, {len({c['source'] for c in cases})} different functions")
    if len(cases) < MINIMUM:
        print(f"Still needed: {MINIMUM - len(cases)} more")
    if hidden < len(cases) * HIDDEN_SHARE:
        print("At least a third should be unanswerable")
    return int(bad > 0 or len(cases) < MINIMUM or hidden < len(cases) * HIDDEN_SHARE)


if __name__ == "__main__":
    sys.exit(main(*sys.argv[1:]))
