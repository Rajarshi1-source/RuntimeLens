import dataclasses
import decimal
import time

import pytest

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


def test_card_number_stored_as_int_is_withheld():
    assert snap(4111111111111111) == {"withheld": "secret_pattern"}
    assert snap(500) == 500


def test_bounded_and_hashed():
    assert snap("x" * 65) == {"withheld": "too_long"} and snap(1 << 80) == {"withheld": "too_large"}
    assert minimise("a", "hash", b"1") == minimise("a", "hash", b"1") != minimise("a", "hash", b"2")
    assert snap("hello", "length") == {"length": 5}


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
