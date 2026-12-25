"""Service-owned policy: the ceiling on what any probe may ever read.

It ships with the application (ConfigMap or image), not with the control plane, so a compromised
control plane cannot widen it.
"""
import hashlib
import json
import os
import sys
import types

ACTIONS = ("raw", "hash", "length")


class Policy:
    def __init__(self, raw: dict):
        self.raw = raw
        self.tenant = raw["tenant"]
        self.service = raw["service"]
        self.release = os.getenv("RL_RELEASE") or raw["release"]
        self.subject_header = raw.get("subject_header", "x-subject")
        self.subject_salt = raw["subject_salt"]
        self.reviewers = raw["reviewers"]              # name -> Ed25519 public key
        self.max_ttl_s = min(int(raw.get("max_ttl_s", 600)), 3600)
        self.max_hits = min(int(raw.get("max_hits", 5)), 20)
        self.max_overhead_ratio = float(raw.get("max_overhead_ratio", 0.005))
        self.lease_s = float(raw.get("lease_s", 15))
        self.targets = raw["targets"]                  # "module:qualname" -> {"fields": {...}}
        for target in self.targets.values():
            for rule in target["fields"].values():
                if rule.get("action", "raw") not in ACTIONS or rule.get("exposure", 1) < 0:
                    raise ValueError("invalid field rule in policy")

    @classmethod
    def load(cls, path: str) -> "Policy":
        with open(path, encoding="utf-8") as handle:
            return cls(json.load(handle))

    def fields(self, target: str) -> dict:
        return self.targets[target]["fields"]


def resolve_code(target: str) -> types.CodeType:
    """Find a loaded function's code object without calling or importing anything.

    Importing would run module code in production, and a second copy of a module that is already
    loaded under another name (such as __main__) would be instrumented but never called.
    """
    module_name, _, qualname = target.partition(":")
    owner = sys.modules[module_name]                   # KeyError: not loaded under that name
    for part in qualname.split("."):
        owner = vars(owner)[part]
    while not isinstance(owner, types.FunctionType):
        owner = owner.__func__ if isinstance(owner, (staticmethod, classmethod)) else owner.__wrapped__
    while hasattr(owner, "__wrapped__"):
        owner = owner.__wrapped__
    return owner.__code__


def _constant(value) -> str:
    """Stable text for a constant. Nested functions count; set order depends on hash seeds, so sort it."""
    if isinstance(value, types.CodeType):
        return "code:" + fingerprint(value)
    if isinstance(value, frozenset):
        return "set:" + ",".join(sorted(map(_constant, value)))
    if isinstance(value, tuple):
        return "tuple:(" + ",".join(map(_constant, value)) + ")"
    return f"{type(value).__name__}:{value!r}"


def _line_shape(code) -> list[str]:
    """Line numbers relative to the def line, because a line probe addresses code by offset."""
    return [str(n - code.co_firstlineno) for *_, n in code.co_lines() if n is not None]


def fingerprint(code: types.CodeType) -> str:
    """Identity of the compiled function. A changed body or a different Python minor never matches.
    Default argument values are not part of the code object, so they are not covered."""
    parts = [f"{sys.version_info[0]}.{sys.version_info[1]}", code.co_qualname, code.co_code.hex(),
             code.co_exceptiontable.hex(), *map(_constant, code.co_consts), *_line_shape(code),
             repr((code.co_argcount, code.co_posonlyargcount, code.co_kwonlyargcount, code.co_flags,
                   code.co_names, code.co_varnames, code.co_freevars, code.co_cellvars))]
    return hashlib.sha256("\0".join(parts).encode()).hexdigest()
