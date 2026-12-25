"""Read approved values from a frame without running application code, then minimise them.

No eval, no repr(), no str() on unknown objects, no properties, no __getattr__, no __eq__.
"""
import decimal
import hashlib
import hmac
import inspect
import re
import types

MAX_TEXT = 64
MAX_HASHED = 4096                                      # bounds the work done on the customer's thread
_SECRET = re.compile(
    r"eyJ[A-Za-z0-9_-]{8,}\.|AKIA[0-9A-Z]{12,}|-----BEGIN|gh[pousr]_[A-Za-z0-9]{20,}"
    r"|\bsk-[A-Za-z0-9_-]{16,}|[^@\s]{1,64}@[^@\s]{1,255}\.[a-z]{2,}", re.I)
_MISSING = object()


def _luhn(digits: str) -> bool:
    total = 0
    for i, char in enumerate(reversed(digits)):
        n = int(char)
        if i % 2:
            n = n * 2 - 9 if n > 4 else n * 2
        total += n
    return total % 10 == 0


def looks_secret(text: str) -> bool:
    digits = re.sub(r"[ -]", "", text)
    return bool(_SECRET.search(text)) or (digits.isdigit() and 13 <= len(digits) <= 19 and _luhn(digits))


def _encodable(text: str) -> bool:
    try:
        text.encode()
        return True
    except UnicodeEncodeError:
        return False


def _step(owner, name: str):
    """One hop of a dotted path. Data only: a property or method is refused, never invoked."""
    if type(owner) is dict:
        return dict.get(owner, name, _MISSING)
    try:
        value = inspect.getattr_static(owner, name)
    except AttributeError:
        return _MISSING
    if type(value) is types.MemberDescriptorType:      # __slots__: a C-level read
        try:
            return value.__get__(owner)
        except AttributeError:
            return _MISSING
    if hasattr(type(value), "__get__"):
        raise PermissionError("computed attribute")
    return value


def read(frame_locals, path: str):
    head, *rest = path.split(".")
    value = frame_locals[head] if head in frame_locals else _MISSING
    for name in rest:
        if value is _MISSING or value is None:
            break
        value = _step(value, name)
    return value


def minimise(value, action: str, key: bytes):
    """Turn a live object into a small JSON scalar, or a reason why it was withheld."""
    if value is _MISSING:
        return {"withheld": "not_present"}
    kind = type(value)
    if kind is decimal.Decimal:                        # marked, so the judge compares numbers, not text
        if not value.is_finite():
            return {"withheld": "not_finite"}
        text = str(value)
        if action == "hash":
            text = format(value.normalize(), "f")      # 5.0 and 5.00 are the same amount
        if len(text) > MAX_TEXT:
            return {"withheld": "too_long"}
        if action == "raw":
            return {"withheld": "secret_pattern"} if looks_secret(text) else {"decimal": text}
        value, kind = text, str
    if value is not None and kind not in (int, float, bool, str):
        return {"withheld": "unsupported_type"}
    if kind is int and value.bit_length() > 63:
        return {"withheld": "too_large"}
    if action == "length":
        return {"length": len(value)} if kind is str else {"withheld": "no_length"}
    if kind is str and len(value) > (MAX_HASHED if action == "hash" else MAX_TEXT):
        return {"withheld": "too_long"}               # before any scan: a 1 MB regex stalls the request
    if kind is str and ("\x00" in value or not _encodable(value)):
        return {"withheld": "not_storable"}           # PostgreSQL jsonb rejects NUL and lone surrogates
    if kind is float and value in (float("inf"), float("-inf")):
        return {"withheld": "not_finite"}
    if action == "hash":                               # equality without disclosure, per-probe key
        return {"hash": hmac.new(key, f"{kind.__name__}:{value}".encode(), hashlib.sha256).hexdigest()[:16]}
    if kind in (str, int) and looks_secret(str(value)):
        return {"withheld": "secret_pattern"}
    if kind is float and value != value:
        return "NaN"
    return value


def snapshot(frame_locals, fields, rules: dict, key: bytes) -> dict:
    out = {}
    for path in fields:
        try:
            out[path] = minimise(read(frame_locals, path), rules[path].get("action", "raw"), key)
        except PermissionError:
            out[path] = {"withheld": "computed_attribute"}
        except Exception:                              # one bad field must not cost the others
            out[path] = {"withheld": "read_error"}
    return out
