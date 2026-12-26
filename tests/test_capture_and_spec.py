import dataclasses
import decimal
import time

import pytest

from diagnosis.planner import judge
from runtimelens.capture import looks_secret, minimise, snapshot
from runtimelens.spec import new_keypair, sign_approval, verify_approval


class Trap:
    touched = False

    @property
    def total(self):
        Trap.touched = True

    def __repr__(self):
        Trap.touched = True
    __str__ = __repr__

    def __getattr__(self, name):
        Trap.touched = True

    def __eq__(self, other):
        Trap.touched = True


@dataclasses.dataclass(slots=True)
class Slotted:
    total: int


def snap(value, action="raw", path="x"):
    return snapshot({"x": value}, [path], {path: {"action": action}}, b"k")[path]


def test_never_runs_application_code():
    trap = Trap()
    assert snap(trap) == {"withheld": "unsupported_type"}
    assert snap(trap, path="x.total") == {"withheld": "computed_attribute"}
    assert snap(trap, path="x.missing") == {"withheld": "not_present"}
    assert Trap.touched is False


def test_never_runs_a_metaclass():
    """type(value) has a type as well, and that one can be the application's."""
    ran = []

    class Meta(type):
        def __getattr__(cls, name):
            ran.append(name)
            raise AttributeError(name)

    class Value(metaclass=Meta):
        pass

    class Lazy(metaclass=Meta):
        def __get__(self, owner, kind):
            ran.append("computed")

    class LazyChild(Lazy):
        pass

    class Order:
        lazy, lazy_child = Lazy(), LazyChild()

        def __init__(self):
            self.total = Value()
    assert snap(Order(), path="x.total") == {"withheld": "unsupported_type"}
    assert snap(Order(), path="x.lazy") == snap(Order(), path="x.lazy_child") == {"withheld": "computed_attribute"}
    assert ran == []


def test_a_path_through_none_is_a_gap_and_not_a_value():
    """order.total is not None when there is no order. Reported as a value, it supported a wrong cause."""
    path, tests = "order.total", [{"id": "wrong_total", "claim": "", "tests": ["order.total != 500"]}]
    for found, expected in (({"order": None}, {"withheld": "not_present"}), ({"order": {"total": None}}, None)):
        values = snapshot(found, [path], {path: {}}, b"k")
        assert values == {path: expected}
        status = judge(tests, [{"event_id": "e1", "payload": values}])["status"]
        assert status == ("insufficient" if expected else "supported")
    assert snap({"a": None}, path="x.a.b.c") == {"withheld": "not_present"}


def test_reads_plain_data():
    assert snap(Slotted(5), path="x.total") == 5
    assert snap({"a": {"b": "ok"}}, path="x.a.b") == "ok"
    assert snap(decimal.Decimal("1.50")) == {"decimal": "1.50"}
    assert snap(None) is None and snap(True) is True


@pytest.mark.parametrize("secret", [
    "eyJhbGciOiJIUzI1NiJ9.eyJzdWIiOiIx", "AKIAIOSFODNN7EXAMPLE", "-----BEGIN PRIVATE KEY-----",
    "ghp_" + "a" * 36, "sk-" + "b" * 24, "someone@example.com", "4111 1111 1111 1111"])
def test_secret_shapes_are_withheld(secret):
    assert looks_secret(secret) and snap(secret) == {"withheld": "secret_pattern"}


D = decimal.Decimal


@pytest.mark.parametrize("card", [
    4111111111111111, 4111111111111111.0, -4111111111111111.0, 378282246310005.0, D("4111111111111111"), D("4111111111111111.00"),
    D("4111111111111111.37"), D("-4111111111111111.00"), D("4.111111111111111E+15"), D("4000000000000010").normalize(),
    D("4000000000000000006"), D("4000000000000000006.0")], ids=repr)
def test_card_numbers_stored_as_a_number_are_withheld(card):
    assert snap(card) == {"withheld": "secret_pattern"}


@pytest.mark.parametrize("amount", [
    500, 1299.0, 0.1, 0.4111111111111111, 1e300, 5e-324, 41111111111111.5, -0.0, D("1299.00"), D("0.4111111111111111"),
    D("411111111111.1111"), D("0E+15"), D("1E+1000000"), D("4111111111111112.00"), D("-12.50")], ids=repr)
def test_ordinary_amounts_stay_visible(amount):
    assert snap(amount) == ({"decimal": str(amount)} if type(amount) is D else amount)


def test_bounded_and_hashed():
    assert snap("x" * 65) == {"withheld": "too_long"} and snap(1 << 80) == {"withheld": "too_large"}
    assert minimise("a", "hash", b"1") == minimise("a", "hash", b"1") != minimise("a", "hash", b"2")
    assert snap("hello", "length") == {"length": 5}


@pytest.mark.parametrize("same", [
    (5, 5.0, D("5"), D("5.00"), D("0.5E+1"), D("5." + "0" * 80)), (0, 0.0, -0.0, D("0"), D("-0.00"), D("0E+9")),
    (1200, 1200.0, D("1.2E+3"), D("1200.00")), (-1.5, D("-1.50")), (0.1, D("0.1"), D("0.10")),     # as the judge compares raw values
    (1e-7, D("0.0000001")), (2 ** 62, float(2 ** 62), D(2 ** 62)), (1e22, D("1E+22"))], ids=str)
def test_the_same_number_has_the_same_hash(same):
    assert len({snap(n, "hash")["hash"] for n in same}) == 1


def test_different_things_have_different_hashes():
    values = [5, -5, 50, 0.5, 0, 1, True, False, "5", "5.0", "1", "0", "True", "", None, D("5.000000000000000000000000000000001"), 0.1 + 0.2, 0.3]
    assert len({snap(v, "hash")["hash"] for v in values}) == len(values)


def test_hashing_an_amount_ignores_the_decimal_context_of_the_service():
    """normalize() rounds to the service's precision and sets its flags. 1234.5 and 1230 were then one amount."""
    with decimal.localcontext(decimal.Context(prec=3, capitals=0, traps=[decimal.Inexact, decimal.Rounded])) as context:
        hashes = [snap(D(n), "hash") for n in ("1234.5", "1230", "1.23E+3")]
        assert snap(D("1234.5")) == {"decimal": "1234.5"} and snap(D("4.111111111111111E+15")) == {"withheld": "secret_pattern"}
        assert not any(context.flags.values())
    assert hashes[0] != hashes[1] == hashes[2] and "hash" in hashes[0]
    assert hashes == [snap(D(n), "hash") for n in ("1234.5", "1230", "1.23E+3")]
    huge = time.perf_counter()
    assert "hash" in snap(D("1E+1000000"), "hash") and time.perf_counter() - huge < 0.05     # never written out


def test_signature_binds_every_field_of_the_scope(lab):
    spec = lab.spec()
    approval, keys, now = lab.sign(spec), {"asha": lab.public}, time.time()
    assert verify_approval(keys, spec, approval, now) is None
    for field, value in {"fields": ["user.email"], "hit_cap": 20, "ttl_s": 600, "subject_ref": "f" * 24,
                         "target": "a:b", "release": "v2", "tenant": "other"}.items():
        assert verify_approval(keys, {**spec, field: value}, approval, now) == "spec_changed_after_approval"
    assert verify_approval(keys, spec, approval, now + 61) == "approval_expired"
    assert verify_approval(keys, spec, {**approval, "expires_at": approval["expires_at"] + 999}, now) == "bad_signature"


def test_wrong_people_cannot_approve(lab):
    spec, now = lab.spec(), time.time()
    assert verify_approval({}, spec, lab.sign(spec), now) == "unknown_reviewer"
    stranger, _ = new_keypair()
    forged = sign_approval(stranger, "asha", spec, int(now) + 60)
    assert verify_approval({"asha": lab.public}, spec, forged, now) == "bad_signature"
    own = lab.sign(spec, reviewer="ravi")
    assert verify_approval({"ravi": lab.public}, spec, own, now) == "self_approval"
