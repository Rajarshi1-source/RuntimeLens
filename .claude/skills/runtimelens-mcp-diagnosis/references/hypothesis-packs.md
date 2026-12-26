# Hypothesis packs

A pack is a reviewed JSON list for one kind of failure. It is the fallback when no model is available and the baseline a model must beat.

```json
[
  {"id": "stale_cache",
   "claim": "The cached discount was computed under an older policy revision",
   "tests": ["cached_rev != active_rev"]}
]
```

`id` is unique, `claim` is one plain sentence, and `tests` holds 1 to 4 alternatives. Every field must be in the target's policy.

## Building one

1. Write the symptom as an expression. It must **not** appear as a hypothesis test.
2. List what each input depends on: cache, config, flag, currency, clock, tenant, upstream reply.
3. For each cause, find the observation that is true only then.
4. Add guards so causes do not overlap. `bad_rule` first requires the revisions and currencies to match.
5. For each pair ask: is there a snapshot where both are true? If it is realistic, `ambiguous` is the right answer. If not, tighten a test.
6. Check which locals exist at the line you hook. A value computed after the raise is not there.

## Examples from other domains

| Failure | Hypothesis | Test | Needs |
| --- | --- | --- | --- |
| Token rejected | Clock skew | `now_s + max_skew_s < issued_at_s` | Three integers |
| Token rejected | Wrong audience | `token_aud != expected_aud` | Hash both |
| Duplicate charge | Key reused with another body | `stored_key == request_key and stored_body_hash != request_body_hash` | Hash all four |
| Missing row | Read from a lagging replica | `replica_lsn < required_lsn` | Two integers |
| Wrong page size | Flag read as text | `page_size == "20"` | One field |
| Order without a price | Price service gave no answer | `price == None` | One field, not hashed: a hash cannot be compared with `None` |

Fields such as `token_aud` must already be local variables. RuntimeLens does not compute them.

## Exposure scores

Relative weights that the service owner sets in the policy.

| Score | Kind |
| --- | --- |
| 1 | Revisions, flags, enum-like codes |
| 2 | Amounts, quantities |
| 3 | Plan or tier, coarse attributes of a person |
| 6 to 8 | Free text, internal identifiers |
| 9 | Direct identifiers. Also set `action: hash` |

Only the order and rough ratios matter. The planner minimises the sum, so two fields at 1 beat one at 3.

## Review checklist

- [ ] No test restates the symptom.
- [ ] No test is always true, such as `a == a` or `a > b or a <= b`. The planner rejects only tests that use no field.
- [ ] Each cause has a snapshot where only it is true, and that snapshot is a unit test.
- [ ] A snapshot with an unlisted cause returns `none_fit`.
- [ ] Removing any one field returns `insufficient`, not a wrong answer.
- [ ] Amounts are tested with the type production uses. `Decimal` and `int` behave differently in v0.2.
- [ ] `plan` never selects a direct identifier.
- [ ] A new fault family is added to `diagnosis/evals.py`.
