"""Read approved values from a frame without running application code, then minimise them.

No eval, no repr(), no str() on unknown objects, no properties, no __getattr__, no __eq__.
"""
import decimal
import hashlib
import hmac
import re
import types

MAX_TEXT = 64
MAX_HASHED = 4096                                      # bounds the work done on the customer's thread
_SECRET = re.compile(
    r"eyJ[A-Za-z0-9_-]{8,}\.|AKIA[0-9A-Z]{12,}|-----BEGIN|gh[pousr]_[A-Za-z0-9]{20,}"
    r"|\bsk-[A-Za-z0-9_-]{16,}|[^@\s]{1,64}@[^@\s]{1,255}\.[a-z]{2,}", re.I)
_MISSING = object()
_mro, _names = type.__dict__["__mro__"].__get__, type.__dict__["__dict__"].__get__      # past any metaclass


def _luhn(digits: str) -> bool:
    total = 0
    for i, char in enumerate(reversed(digits)):
        n = int(char)
        if i % 2:
            n = n * 2 - 9 if n > 4 else n * 2
        total += n
    return total % 10 == 0


def _digits(text: str) -> tuple:
    """A number as sign, digits and power of ten: 5, 5.0 and 5.00 are ("", "5", 0). It works on the text, because
    arithmetic on a Decimal rounds to the service's own context and sets flags there."""
    number, _, power = text.lower().partition("e")
    whole, _, part = number.lstrip("-").partition(".")
    digits = (whole + part).lstrip("0")
    kept = digits.rstrip("0")
    if not kept:
        return "", "0", 0                              # 0, -0 and 0E+15
    return "-" * number.startswith("-"), kept, int(power or 0) - len(part) + len(digits) - len(kept)


def _looks_like_card(text: str) -> bool:
    """The whole part only. With the cents, one ordinary amount in ten would pass the check digit."""
    _, digits, power = _digits(text)
    size = len(digits) + power
    return 13 <= size <= 19 and _luhn((digits + "0" * power)[:size])


def looks_secret(text: str) -> bool:
    digits = re.sub(r"[ -]", "", text)
    return bool(_SECRET.search(text)) or (digits.isdigit() and 13 <= len(digits) <= 19 and _luhn(digits))


def _encodable(text: str) -> bool:
    try:
        text.encode()
        return True
    except UnicodeEncodeError:
        return False


def _find(kind, name: str):
    """The first entry for a name in a class and its parents. A class is never compared or hashed: that runs its metaclass."""
    for base in _mro(kind):
        if name in _names(base):
            return _names(base)[name]
    return _MISSING


def _lookup(owner, name: str):
    """What inspect.getattr_static finds, without the calls into a metaclass that it makes."""
    kind = type(owner)
    if any(base is type for base in _mro(kind)):       # the owner is a class itself
        value = _find(owner, name)
        return _find(kind, name) if value is _MISSING else value
    value, holder, own = _find(kind, name), _find(kind, "__dict__"), _MISSING
    if type(holder) is types.GetSetDescriptorType or type(holder) is types.MemberDescriptorType:      # C-level, not a property
        own = dict.get(holder.__get__(owner), name, _MISSING)
    if own is _MISSING:
        return value
    data = _find(type(value), "__get__") is not _MISSING and any(
        _find(type(value), n) is not _MISSING for n in ("__set__", "__delete__"))
    return value if data else own                      # as Python does: only a data descriptor wins over the instance


def _step(owner, name: str):
    """One hop of a dotted path. Data only: a property or method is refused, never invoked."""
    if type(owner) is dict:
        return dict.get(owner, name, _MISSING)
    value = _lookup(owner, name)
    if type(value) is types.MemberDescriptorType:      # __slots__: a C-level read
        try:
            return value.__get__(owner)
        except AttributeError:
            return _MISSING
    if _find(type(value), "__get__") is not _MISSING:  # hasattr would ask the metaclass
        raise PermissionError("computed attribute")
    return value


def read(frame_locals, path: str):
    head, *rest = path.split(".")
    value = frame_locals[head] if head in frame_locals else _MISSING
    for name in rest:
        if value is _MISSING or value is None:         # no order, so no order.total: a gap, not a None
            return _MISSING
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
        if len(text) > (MAX_HASHED if action == "hash" else MAX_TEXT):
            return {"withheld": "too_long"}
        if action == "raw":
            return {"withheld": "secret_pattern"} if _looks_like_card(text) else {"decimal": text}
        if action == "length":
            return {"length": len(text)}
    if value is not None and not any(kind is known for known in (int, float, bool, str, decimal.Decimal)):      # "in" compares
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
        name = kind.__name__
        if kind in (int, float, decimal.Decimal):      # one name and one spelling per number, as the judge compares them
            exact = int(value) if kind is float and value.is_integer() else value
            name, value = "number", "{}{}e{}".format(*_digits(str(exact)))
        return {"hash": hmac.new(key, f"{name}:{value}".encode(), hashlib.sha256).hexdigest()[:16]}
    if kind is str and looks_secret(value) or kind in (int, float) and _looks_like_card(str(value)):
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
