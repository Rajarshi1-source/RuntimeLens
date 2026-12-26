---
name: runtimelens-postgres-store
description: Design, change, query or debug the RuntimeLens PostgreSQL 18 layer, meaning control_plane/schema.sql and control_plane/store.py. Use for any RuntimeLens work on the grant_slot function and races for capture slots, probe, permit, evidence and audit tables, row-level security and the rl_app role, the hash-chained audit log, indexes and EXPLAIN plans, retention and purging, schema migrations, tenant quotas under concurrency, connection pooling, or operational SQL such as "which workers refused this probe". Also use to explain why PostgreSQL and not TimescaleDB, MongoDB, Cassandra, Cosmos DB, Redis or Kafka for this project, to do the week 4 exercise of breaking and re-deriving the slot grant, or when the RuntimeLens audit check says the chain is broken. Trigger even if the user only says "the capture limit is wrong" or "write the migration" in this repository. Pair with runtimelens-control-plane for the endpoints and runtimelens-agent-escrow for why slots are never returned.
---

# RuntimeLens PostgreSQL store

One hard transaction drives every choice here: *grant slot 3 of 3 only if the probe is active, unexpired and approved, record who got it, and chain the audit entry, all or nothing, while 100 workers race.*

Source of truth: `control_plane/schema.sql`, `control_plane/store.py`, plan section 8. Read `references/schema-and-queries.md` for table details, tested operational queries, the migration recipe and the quota recipe.

## Rules that keep it correct

**Put the check and the change in one statement.** `grant_slot` is a guarded `UPDATE`. A competing transaction waits for the row lock, then PostgreSQL re-evaluates the `WHERE` clause against the new version. `SELECT` followed by `UPDATE` reads a stale count, and two workers both get slot 3.

READ COMMITTED is enough *because* the condition is on the row being updated. A rule that counts **other** rows, such as a quota, gets no such protection: take a lock first.

**Slots are never reused.** A burned slot is safe under-reporting. A recycled one could disclose a fourth snapshot.

**Set the tenant inside every transaction.** `Store.tx(tenant)` runs `set_config('rl.tenant', ..., true)`. The `true` makes it local, so a pooled connection cannot carry one tenant into the next request. Always go through `tx`.

**Filter by tenant anyway.** Row-level security is the backstop for a forgotten `WHERE`, not a reason to leave it out.

**Lock order: event (advisory), probe, permit, audit head.** `grant_slot` locks the event first, so the same event asked for twice at once gives one slot and not a `UniqueViolation`. That lock does not protect the cap: the guarded `UPDATE` does. `audit` takes the head row `FOR UPDATE`, so call it last. Locking in another order can deadlock with a grant.

**Keep transactions short.** `statement_timeout` is 2 s and `lock_timeout` 1 s. Never make a network call inside `tx`.

## The service role

`rl_app` does not own the tables and has no `BYPASSRLS`. It cannot update `spec`, and cannot update or delete audit rows. Consequences that surprise people:

- A new table needs its own grants, `ENABLE` **and** `FORCE ROW LEVEL SECURITY`, and the `scoped` policy.
- A new column on `probe` needs a column-level `UPDATE` grant if the service changes it later.
- `SELECT ... FOR UPDATE` needs `UPDATE` rights. `rl_app` has none on `tenant`, so you cannot lock that row. Use an advisory lock.
- Superusers ignore row-level security. Tests that connect as `postgres` prove nothing about isolation.

## Audit chain

`hash = sha256(prev_hash + canon)`, where `canon` is the exact stored JSON text. Verify against `canon`, never a re-serialised copy: key order or number formatting would break it.

### Known v0.2 defects: check before relying on it

1. `verify_audit` read the head and the rows in two statements. Under READ COMMITTED each sees its own snapshot, so an append in between looked like tampering. In a tight loop against a busy writer, 188 of 1,518 checks gave a false alarm.
2. It treated a missing head row as intact, which hides a deleted tail.

If `verify_audit` runs two `SELECT`s, it still has both. The fix is one statement with a `FULL JOIN`. Both are fixed. The lesson carries over: **two reads that must agree belong in one statement or a REPEATABLE READ transaction.**

A chain shows tampering; it does not prevent it. Someone who can rewrite every row and the head can forge a new chain, so head hashes are also logged outside the database.

**An empty chain is `intact`.** Delete all rows and the head, and the tenant looks new. Only a checkpoint kept outside shows it: `rl.py audit --from <seq>:<hash>`. A checkpoint also keeps the check short, because the whole chain must be read in 2 s.

All of a tenant's audited actions queue on one `audit_head` row. That is fine at human rates. If grants become frequent, shard the chain by service.

## Changing the schema

Two control plane versions run together during a rollout, so:

1. **Expand:** add nullable columns, tables or indexes. Old code must still work.
2. **Deploy** code that writes both shapes and reads the new one.
3. **Contract** one release later.

`CREATE INDEX CONCURRENTLY` cannot run in a transaction. Set a short `lock_timeout` on any `ALTER TABLE` so it fails instead of blocking every poll. 

Since v0.2.7 there are two ways to the same schema, and a test compares the result:

- `schema.sql` is the whole current schema, for an empty database.
- `control_plane/migrations/NNN_*.sql` changes an existing one. Make it safe to repeat. Raise the version in both, and `SCHEMA` in `store.py`. `/readyz` answers 503 on an older schema, so a rollout stops while the old replicas serve.

Before you change either, freeze the current `schema.sql` as `tests/schema_vN.sql`, so the upgrade is tested from the real thing.

## Tests that prove something

| Claim | Test shape |
| --- | --- |
| The cap holds | 100 real connections released by a barrier, not a loop |
| Isolation holds | Connect as `rl_app`, omit the `WHERE` on purpose |
| Pooling is safe | Reuse one connection for two tenants |
| Retries are safe | Same event twice gives one slot |
| Tampering shows | Change a row as the owner, then verify |

Break the SQL on purpose once and watch the race test fail. A race test that passes on broken code is common and worthless. Ours was one until Phase 3: the `CHECK` and the primary key raised, and the test's retry loop hid it. It now retries only on `OperationalError`.

## Why PostgreSQL, and why not

| Option | Why not here |
| --- | --- |
| TimescaleDB | Evidence is a few rows per investigation. Prometheus already holds the time series |
| MongoDB | Transactions exist, but every rule spans three entities, so checks move into application code |
| Cassandra | A strict counter needs lightweight transactions, its slow path. Our write volume is tiny |
| Cosmos DB | Tied to one cloud; transactions stop at a logical partition |
| Redis for slots | A counter lost in a failover breaks the limit |
| Kafka for evidence | Replayable logs are the wrong home for values that must be deleted |

> **Interview line.** "The database choice took one sentence: I need a transaction that spans a counter, a permit and an audit entry while a hundred workers race. Everything else followed."

## Done when

`tests/test_control_plane.py` passes on real PostgreSQL 18, any new table has a cross-tenant test as `rl_app`, and `EXPLAIN` shows an index on whatever runs on each poll.
