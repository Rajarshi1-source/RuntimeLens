# RuntimeLens v0.2.10

Reading an attribute could still run application code on the customer's thread. This was found while fixing v0.2.9, and left open there. Tests are in `tests/test_capture_and_spec.py`.

| Area | Was | Now |
| --- | --- | --- |
| Looking up an attribute | `inspect.getattr_static` ran `__eq__`, `__hash__` and `__getattribute__` of a metaclass, if the class of the owner has one that defines them | Our own lookup, `_lookup`. It reads the class dictionaries in order and never compares or hashes a class |
| Checking the type of a value | `kind not in (int, float, ...)` compared the application's class, which ran its metaclass `__eq__` | Compared by identity |

What is captured does not change. A test compares `_lookup` with `inspect.getattr_static` for 22 kinds of owner, among them slots, enums, modules, named tuples, classes and instances with their own dictionary type, and every name in their classes.

## Upgrading

Only the SDK changed, so it reaches a service when its process restarts. No migration.

## Known limit

In a captured `dict`, a key can be an object of the application with its own `__eq__`. If its hash equals the hash of the name we look for, Python calls that `__eq__`. Avoiding it means walking through all keys on the customer's thread, which is worse for a large dictionary. Seen on 3.14 with a key made for the purpose.
