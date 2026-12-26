"""Choose the least revealing fields that can separate competing explanations, then judge them.

Anyone may propose hypotheses, including a coding agent. Only this deterministic code decides what a
piece of evidence supports, and it is allowed to answer "I cannot tell".
"""
import ast
import decimal
import itertools
import operator

UNKNOWN = object()
OPS = {ast.Eq: operator.eq, ast.NotEq: operator.ne, ast.Lt: operator.lt, ast.LtE: operator.le,
       ast.Gt: operator.gt, ast.GtE: operator.ge}
MATH = {ast.Add: operator.add, ast.Sub: operator.sub, ast.Mult: operator.mul}


class BadHypothesis(ValueError):
    pass


ALLOWED = "only field names, constants, + - *, comparisons, and/or are allowed, and None only next to == or !="


def _path(node) -> str:
    if isinstance(node, ast.Name):
        return node.id
    if isinstance(node, ast.Attribute):
        return f"{_path(node.value)}.{node.attr}"
    raise BadHypothesis(ALLOWED)


def parse(test: str) -> ast.expr:
    if not isinstance(test, str) or len(test) > 300:
        raise BadHypothesis("test must be a short string")
    try:
        tree = ast.parse(test, mode="eval").body
    except (SyntaxError, ValueError, RecursionError) as error:
        raise BadHypothesis("not an expression") from error
    fields_of(tree)                                    # walks the tree, rejecting anything unexpected
    if not isinstance(tree, (ast.Compare, ast.BoolOp)):
        raise BadHypothesis("a test must be a comparison")
    return tree


def _negative(node) -> bool:
    """-5, which Python parses as a minus and a 5. A minus before anything else stays refused."""
    return (isinstance(node, ast.UnaryOp) and isinstance(node.op, ast.USub) and isinstance(node.operand, ast.Constant)
            and type(node.operand.value) in (int, float))


def fields_of(node) -> frozenset:
    if isinstance(node, (ast.Name, ast.Attribute)):
        return frozenset({_path(node)})
    if isinstance(node, ast.Constant) and type(node.value) in (int, float, str, bool) or _negative(node):
        return frozenset()
    if isinstance(node, ast.BinOp) and type(node.op) in MATH:
        return fields_of(node.left) | fields_of(node.right)
    if isinstance(node, ast.Compare) and len(node.ops) == 1 and type(node.ops[0]) in OPS:
        sides = [node.left, node.comparators[0]]
        if type(node.ops[0]) in (ast.Eq, ast.NotEq):   # None has no order and no arithmetic
            sides = [s for s in sides if not (isinstance(s, ast.Constant) and s.value is None)]
        used = frozenset().union(*map(fields_of, sides))
        if not used:
            raise BadHypothesis("a comparison must use at least one field")      # 1 == 1 fits everything
        return used
    if isinstance(node, ast.BoolOp):
        if not all(isinstance(v, (ast.Compare, ast.BoolOp)) for v in node.values):
            raise BadHypothesis("and/or join comparisons: write flag == True, not a bare name")
        return frozenset().union(*map(fields_of, node.values))
    raise BadHypothesis(ALLOWED)


def evaluate(node, values: dict):
    """Three-valued logic: a missing or withheld field yields UNKNOWN, never a guess."""
    if isinstance(node, ast.Constant):
        return node.value
    if isinstance(node, ast.UnaryOp):                  # fields_of lets only a negative number through
        return -node.operand.value
    if isinstance(node, (ast.Name, ast.Attribute)):
        value = values.get(_path(node), UNKNOWN)
        if isinstance(value, dict) and "decimal" in value:
            return decimal.Decimal(value["decimal"])
        return UNKNOWN if isinstance(value, dict) and "hash" not in value else value
    if isinstance(node, ast.BoolOp):
        results = [evaluate(v, values) for v in node.values]
        decisive = isinstance(node.op, ast.Or)
        if any(r is decisive for r in results):
            return decisive
        return UNKNOWN if any(r is UNKNOWN for r in results) else not decisive
    right = node.right if isinstance(node, ast.BinOp) else node.comparators[0]
    a, b = evaluate(node.left, values), evaluate(right, values)
    if a is UNKNOWN or b is UNKNOWN:
        return UNKNOWN
    hashed = isinstance(a, dict) or isinstance(b, dict)
    numeric = all(type(x) in (int, float, decimal.Decimal) for x in (a, b))
    if numeric and decimal.Decimal in (type(a), type(b)):      # 0.1 the float means 0.1 the amount
        a, b = (decimal.Decimal(repr(x)) if type(x) is float else x for x in (a, b))
    if isinstance(node, ast.BinOp):
        return MATH[type(node.op)](a, b) if numeric else UNKNOWN
    if hashed and (type(node.ops[0]) not in (ast.Eq, ast.NotEq) or type(a) is not type(b)):
        return UNKNOWN                                 # hashes support equality between hashes only
    if type(node.ops[0]) not in (ast.Eq, ast.NotEq) and not numeric:
        return UNKNOWN                                 # "500" < "90" as text: never order non-numbers
    try:
        return OPS[type(node.ops[0])](a, b)
    except TypeError:
        return UNKNOWN


def load(hypotheses: list[dict]) -> dict:
    if not 1 <= len(hypotheses) <= 8 or len({h["id"] for h in hypotheses}) != len(hypotheses):
        raise BadHypothesis("supply 1 to 8 hypotheses with unique ids")
    out = {}
    for h in hypotheses:
        if not 1 <= len(h["tests"]) <= 4:
            raise BadHypothesis("each hypothesis needs 1 to 4 alternative tests")
        out[h["id"]] = [parse(t) for t in h["tests"]]
    return out


def plan(hypotheses: list[dict], allowed: dict[str, int], known=frozenset()) -> dict:
    """Pick one test per hypothesis so that the union of new fields has the least total exposure."""
    options, blocked = [], []
    for name, tests in load(hypotheses).items():
        usable = [fields_of(t) for t in tests if fields_of(t) <= set(allowed) | set(known)]
        if usable:
            options.append(usable)
        else:
            blocked.append(name)
    if blocked:
        return {"status": "undecidable_under_policy", "blocked": blocked, "fields": []}
    def cost(fields):
        return sum(allowed[f] for f in fields), len(fields), sorted(fields)
    best = min((frozenset().union(*combo) - set(known) for combo in itertools.product(*options)), key=cost)
    return {"status": "capture" if best else "ready", "fields": sorted(best), "exposure": cost(best)[0],
            "capture_everything_exposure": sum(allowed.values())}


def judge(hypotheses: list[dict], evidence: list[dict]) -> dict:
    """Every conclusion cites the event ids it rests on. "supported" means the only surviving
    explanation on the list, not proof of causation."""
    tests = load(hypotheses)
    if not evidence:
        return {"status": "insufficient", "supported": None, "findings": [], "reason": "no evidence"}
    findings = []
    for row in evidence:
        verdicts = {}
        for name, alternatives in tests.items():
            results = {r for r in (evaluate(t, row["payload"]) for t in alternatives) if r is not UNKNOWN}
            verdicts[name] = ("conflicting" if len(results) > 1 else "unknown" if not results
                              else "fits" if results == {True} else "refuted")
        findings.append({"event_id": row["event_id"], "verdicts": verdicts})
    def always(name, *states):
        return all(f["verdicts"][name] in states for f in findings)
    fits = [n for n in tests if always(n, "fits")]
    open_ = [n for n in tests if not always(n, "fits") and not any(f["verdicts"][n] == "refuted" for f in findings)]
    if open_:
        status = "insufficient"
    elif len(fits) == 1:
        status = "supported"
    else:
        status = "ambiguous" if fits else "none_fit"
    return {"status": status, "supported": fits[0] if status == "supported" else None,
            "still_open": open_, "findings": findings}
