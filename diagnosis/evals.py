"""CI quality gate. Real captures from the demo function, five fault families, known answers.

    python -m diagnosis.evals            # prints the report, exits 1 on a quality regression

Baseline "first_guess" names stale_cache for every negative price: the tempting answer in the original
incident. It shows what the abstaining judge is worth; it is not a model benchmark.
"""
import json
import random
import sys

from demo.checkout import RATE, RULE_CAP, Order, User, calculate_discount
from runtimelens.capture import snapshot

from .planner import judge, plan

EXPOSURE = {"order.total": 2, "order.currency": 1, "discount": 2, "final_price": 2, "rule_cap": 1, "cached_rev": 1,
            "active_rev": 1, "cached_currency": 1, "user.tier": 3, "user.email": 9}
PACK = "diagnosis/checkout_pack.json"
EXPECTED = {"stale_cache": "stale_cache", "bad_rule": "bad_rule", "currency_mismatch": "currency_mismatch",
            "cause_not_on_the_list": None, "two_faults_at_once": None}


def incident(family: str, rng: random.Random):
    """Inputs that make checkout fail for exactly the named reason."""
    active, total = rng.randint(2, 9), rng.randint(150, 900)
    entry = {"rev": active, "amount": total + rng.randint(1, 500), "currency": "INR"}
    if family in ("stale_cache", "two_faults_at_once"):
        entry["rev"] = active - rng.randint(1, active - 1) if active > 1 else 0
    if family in ("currency_mismatch", "two_faults_at_once"):
        entry.update(currency="USD", amount=rng.randint(total // RATE[("USD", "INR")] + 1, RULE_CAP))
    if family == "cause_not_on_the_list":              # legitimate discount, order below it
        entry["amount"] = rng.randint(20, RULE_CAP)
        total = rng.randint(1, entry["amount"] - 1)
    return User("u", "PREMIUM", "u@example.com"), Order(total, "INR"), {"u": entry}, active


def locals_at_failure(arguments) -> dict:
    try:
        calculate_discount(*arguments)
    except ValueError as error:
        frame = error.__traceback__.tb_next.tb_frame
        return dict(frame.f_locals)
    raise AssertionError("fixture did not fail")


def run(seed=7, per_family=40) -> dict:
    with open(PACK, encoding="utf-8") as handle:
        pack = json.load(handle)
    rng = random.Random(seed)
    chosen = plan(pack, EXPOSURE)
    score = {name: {"correct": 0, "wrong_cause": 0, "abstained": 0} for name in ("planner", "first_guess")}
    for family, truth in EXPECTED.items():
        for _ in range(per_family):
            seen = snapshot(locals_at_failure(incident(family, rng)), chosen["fields"],
                            {f: {} for f in EXPOSURE}, b"eval")
            answers = {"planner": judge(pack, [{"event_id": "e", "payload": seen}])["supported"],
                       "first_guess": "stale_cache"}
            for name, answer in answers.items():
                score[name]["correct"] += answer == truth
                score[name]["wrong_cause"] += answer is not None and answer != truth
                score[name]["abstained"] += answer is None
    return {"cases": per_family * len(EXPECTED), "seed": seed, "fields_captured": chosen["fields"],
            "exposure": chosen["exposure"], "capture_everything_exposure": chosen["capture_everything_exposure"], **score}


def passes(report: dict) -> bool:
    result = report["planner"]
    return result["wrong_cause"] == 0 and result["correct"] / report["cases"] >= 0.95


if __name__ == "__main__":
    report = run()
    print(json.dumps(report, indent=2))
    sys.exit(0 if passes(report) else 1)
