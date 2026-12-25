"""Probe specification, canonical hashing, and reviewer signatures.

The signature is what lets the data plane distrust the control plane: an agent arms a probe
only if a reviewer key it already trusts signed exactly this spec.
"""
import base64
import hashlib
import hmac
import json

from cryptography.exceptions import InvalidSignature
from cryptography.hazmat.primitives import serialization
from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey, Ed25519PublicKey

EVENTS = ("return", "raise", "line")
SPEC_KEYS = {"v", "probe_id", "tenant", "service", "release", "target", "fingerprint", "event",
             "line_offset", "subject_ref", "fields", "ttl_s", "hit_cap", "requester", "purpose"}


def canonical(obj) -> bytes:
    return json.dumps(obj, sort_keys=True, separators=(",", ":"), ensure_ascii=True).encode()


def spec_hash(spec: dict) -> str:
    return hashlib.sha256(canonical(spec)).hexdigest()


def subject_ref(salt: str, subject: str | bytes) -> str:
    """Pseudonym for a user. The raw identity never leaves the application process."""
    raw = subject.encode() if isinstance(subject, str) else subject
    return hmac.digest(salt.encode(), raw, "sha256").hex()[:24]


def new_keypair() -> tuple[str, str]:
    private = Ed25519PrivateKey.generate()
    raw = serialization.Encoding.Raw
    return (
        base64.b64encode(private.private_bytes(raw, serialization.PrivateFormat.Raw,
                                               serialization.NoEncryption())).decode(),
        base64.b64encode(private.public_key().public_bytes(raw, serialization.PublicFormat.Raw)).decode(),
    )


def sign_approval(private_b64: str, reviewer: str, spec: dict, expires_at: int) -> dict:
    body = {"spec_sha256": spec_hash(spec), "reviewer": reviewer, "expires_at": int(expires_at)}
    key = Ed25519PrivateKey.from_private_bytes(base64.b64decode(private_b64))
    return {**body, "signature": base64.b64encode(key.sign(canonical(body))).decode()}


def verify_approval(public_keys: dict, spec: dict, approval: dict, now: float) -> str | None:
    """Return None when valid, otherwise the reason for refusing."""
    try:
        body = {k: approval[k] for k in ("spec_sha256", "reviewer", "expires_at")}
        if set(spec) != SPEC_KEYS:
            return "malformed_spec"
        if body["spec_sha256"] != spec_hash(spec):
            return "spec_changed_after_approval"
        if body["reviewer"] == spec["requester"]:
            return "self_approval"
        if now >= body["expires_at"]:
            return "approval_expired"
        public = public_keys.get(body["reviewer"])
        if public is None:
            return "unknown_reviewer"
        Ed25519PublicKey.from_public_bytes(base64.b64decode(public)).verify(
            base64.b64decode(approval["signature"]), canonical(body))
        return None
    except InvalidSignature:
        return "bad_signature"
    except (KeyError, TypeError, ValueError):
        return "malformed_approval"
