# RuntimeLens v0.2.9

Eight weaknesses in the core. All were reproduced on v0.2.7 and listed in Phase 8 of the [detailed plan](../RuntimeLens_Detailed_Implementation_Plan.md). Each has a test that failed before the fix and fails again when the fix is undone. Tests are in `test_capture_and_spec.py`, `test_engine.py`, `test_control_plane.py` and `test_slo_metrics.py`.

| # | Was | Now |
| --- | --- | --- |
| 1 | Reading an attribute could run a metaclass `__getattr__`, which is application code | The type's own dictionaries are read, past any metaclass |
| 2 | Hashing a `Decimal` set flags in the service's decimal context, or raised if the service traps them | Hashes are made from the digits. No arithmetic |
| 3 | The same call rounded to the service's precision. At precision 3, 1234.5 and 1230 had one hash, and the true cause was refuted | They differ, whatever the precision |
| 4 | `order.total` was `None` when `order` was `None`. That could support a wrong cause | Withheld as `not_present`, so the judge answers `insufficient`. A `total` that is really `None` is still `None` |
| 5 | A card number stored as a float, or as a `Decimal` with cents or an exponent, was visible | Withheld. The check looks at the whole part of the number only, so 1299.00 and long fractions stay visible |
| 6 | 5, 5.0 and `Decimal("5.00")` had three hashes, 0 and -0 two | One hash per number. Text and booleans stay apart: `"5"` is not 5, and `True` is not 1 |
| 7 | Two functions with equal code in two files counted as one, and the second got `target_busy` | Two targets. One function under two names is still one target |
| 8 | One event asked for by several requests at once gave a `UniqueViolation` and a 500 | All get the same slot and `allocated` rises by one. For another probe the answer is a refusal, as before when asked later |

`grant_slot` now takes a lock on the event first. The guarded `UPDATE` still decides alone who gets a slot: with the lock in place and the `UPDATE` broken, the race test failed in 20 of 20 runs.

## Upgrading

1. **Migrate first,** as the owner. It replaces one function. v0.2.7 and v0.2.8 keep working on it:
   `psql "$OWNER_DSN" -v ON_ERROR_STOP=1 -f control_plane/migrations/003_grant_slot.sql`
   A database from before v0.2.7 needs `002_expand.sql` first.
2. Then the control plane. Without step 1 the new replicas stay unready and the old ones keep serving.
3. Then the workers. Weaknesses 1 to 7 are in the SDK, so they reach a service when its process restarts.

Hash keys live in one process and end with the probe, so old and new hashes are never compared.

## Good to know

- About one in ten whole numbers of 13 to 19 digits passes the check digit of a card. That was already so for `int`, and now also holds for floats, such as a time in milliseconds. A withheld value leaves the diagnosis `insufficient`, never wrong.
- A float keeps about 16 digits. A longer card number stored as a float has lost its check digit and is not recognised. The allowlist is the control, the pattern is only the second net.
- A `Decimal` of up to 4096 characters can be hashed, like text. It was 64.

## Not fixed: found on the way

`inspect.getattr_static` itself runs `__eq__`, `__hash__` and `__getattribute__` of a metaclass, if the class of the object that **holds** the attribute has one that defines them. Seen on 3.13 and 3.14. A fix means our own attribute lookup, so it is not part of this change.

## For you to decide: `x == None` and negative constants

Both are refused today, and one such test makes the whole answer of a model invalid. Nothing was changed in `diagnosis/planner.py`. The options:

| Option | For | Against |
| --- | --- | --- |
| **A. Accept both, narrowly** (recommended) | The prompt already allows "constants", so a model that writes `x == None` follows its instructions. "The value is missing" is a common real cause and cannot be written in any other way | Two more node types to reason about |
| B. Accept negative constants only | `0 - 5` works already, so this adds no power | Leaves the case that has no other spelling |
| C. Keep both refused, and say so in the prompt | No change to the judge | The model loses a real cause. The prompt gets a new version |

For A: allow `None` only next to `==` or `!=`, and a minus only directly before a number. Tried in a throwaway copy, with the judge otherwise unchanged:

| Test | Captured | Verdict |
| --- | --- | --- |
| `x == None` | `None` | supported |
| `x == None` | 5 | none_fit |
| `x == None` | withheld, `not_present` | insufficient. Before fix 4 this came in as `None` |
| `x == None` | a hash | insufficient, so a hashed field can never answer it |
| `x == -5` | `Decimal("-5.00")` | supported |

Decide before recording. A recorded answer is judged again on each replay, so a later change would alter the results.
