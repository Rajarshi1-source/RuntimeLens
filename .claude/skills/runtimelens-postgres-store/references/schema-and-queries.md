# RuntimeLens schema and queries

PostgreSQL 18.7, schema v0.2. Contents: [Tables](#tables) · [grant_slot](#grant_slot) · [The race, broken on purpose](#the-race-broken-on-purpose) · [Operational queries](#operational-queries) · [Checking plans](#checking-plans) · [Migration recipe](#migration-recipe) · [Tenant quota recipe](#tenant-quota-recipe) · [Retention and sizing](#retention-and-sizing)

`schema.sql` in the repository is the DDL. This file explains it and adds queries. Every SQL block below was run against v0.2.

## Tables

| Table | Key | Holds | Rules worth knowing |
| --- | --- | --- | --- |
| `tenant` | `id` | Registry | `rl_app` may only read it. No row-level security |
| `worker` | tenant, `boot_id` | Last contact of each process | `targets` and `counters` are jsonb. Deleted after a day |
| `probe` | tenant, `id` | Spec, approval, state, slot count | `spec` cannot be updated by the service. Active requires an approval. Reviewer differs from requester |
| `ack` | tenant, probe, `boot_id` | What each worker reports | Written only when the state changes |
| `permit` | tenant, probe, `slot` | One disclosure right | Unique `event_id` makes retries safe. Never deleted |
| `evidence` | tenant, probe, `slot` | The snapshot | Foreign key to `permit`. Payload up to 8 KiB. `purge_at` |
| `audit_head` | tenant | Last sequence and hash | Locked for each append |
| `audit` | tenant, `seq` | Chain entries | Insert and select only for the service |

States: `pending`, `active`, `exhausted`, `expired`, `revoked`.

To run these by hand, connect as `rl_app` and set the tenant first. Without it you get no rows, which is row-level security working:

```sql
BEGIN;
SELECT set_config('rl.tenant', 'demo', true);
SELECT count(*) FROM probe;
COMMIT;
```

## grant_slot

```sql
PERFORM pg_advisory_xact_lock(hashtextextended('event:' || t || ':' || e, 0));
UPDATE probe SET allocated = allocated + 1,
                 state = CASE WHEN allocated + 1 >= hit_cap THEN 'exhausted' ELSE state END
 WHERE tenant_id = t AND id = p AND state = 'active'
   AND allocated < hit_cap AND expires_at > clock_timestamp()
   AND NOT EXISTS (SELECT FROM permit WHERE tenant_id = t AND event_id = e)
RETURNING allocated INTO s;
```

- `clock_timestamp()`, not `now()`. `now()` is fixed when the transaction starts, so a transaction that waited for a lock could grant on an expired probe.
- `NOT EXISTS` makes a retry fall through to the lookup that returns the original slot.
- Two copies of the *same* event racing could both pass `NOT EXISTS`, because the second one's snapshot is older than the permit. Until v0.2.8 the unique constraint stopped it with a 500. The advisory lock makes it wait, and the next statement has a new snapshot. Locking and checking in one statement would not work.

## The race, broken on purpose

Week 4 of the plan. This version passes every single-threaded test:

```sql
CREATE FUNCTION grant_slot_broken(t text, p uuid, e uuid, b uuid) RETURNS smallint LANGUAGE plpgsql AS $$
DECLARE s smallint;
BEGIN
  SELECT allocated + 1 INTO s FROM probe
   WHERE tenant_id = t AND id = p AND state = 'active' AND allocated < hit_cap;
  IF NOT FOUND THEN RETURN NULL; END IF;
  PERFORM pg_sleep(0.01);                      -- widen the window so the bug shows
  UPDATE probe SET allocated = s WHERE tenant_id = t AND id = p;
  RETURN s;
END $$;
```

Run 100 concurrent calls with `hit_cap = 3` and far more than three return a slot. In the real schema the `permit` primary key would catch most duplicates as errors, which is why constraints are worth having even when you trust the code. Three ways to fix it:

| Fix | Verdict |
| --- | --- |
| Guarded `UPDATE` | **Used.** One statement, no retry loop |
| `SELECT ... FOR UPDATE` first | Correct, one more round trip |
| `SERIALIZABLE` | Correct, but callers must retry serialisation failures |

## Operational queries

Which workers refused or are waiting on a probe, and why:

```sql
SELECT a.state, count(*) AS workers, max(w.last_seen) AS last_seen
  FROM ack a LEFT JOIN worker w USING (tenant_id, boot_id)
 WHERE a.tenant_id = 'demo' AND a.probe_id = '00000000-0000-0000-0000-000000000001'
 GROUP BY a.state ORDER BY workers DESC;
```

Live workers running code different from the most common build of the same target:

```sql
WITH seen AS (
  SELECT w.boot_id, w.service, w.release, t->>'target' AS target, t->>'fingerprint' AS fp
    FROM worker w, jsonb_array_elements(w.targets) t
   WHERE w.tenant_id = 'demo' AND w.last_seen > now() - interval '30 seconds'
), common AS (
  SELECT DISTINCT ON (service, target) service, target, fp
    FROM seen GROUP BY service, target, fp ORDER BY service, target, count(*) DESC
)
SELECT s.* FROM seen s JOIN common c USING (service, target) WHERE s.fp IS DISTINCT FROM c.fp;
```

Human approval time, and how probes ended, over the last week:

```sql
SELECT state, count(*),
       percentile_cont(0.5) WITHIN GROUP (ORDER BY approved_at - created_at) AS median_wait_for_approval,
       round(avg(allocated::numeric / hit_cap), 2) AS share_of_slots_used
  FROM probe WHERE tenant_id = 'demo' AND created_at > now() - interval '7 days'
 GROUP BY state ORDER BY count(*) DESC;
```

Burned slots, granted but never delivered:

```sql
SELECT p.probe_id, p.slot, p.boot_id, p.granted_at
  FROM permit p LEFT JOIN evidence e USING (tenant_id, probe_id, slot)
 WHERE p.tenant_id = 'demo' AND e.slot IS NULL
   AND p.granted_at BETWEEN now() - interval '50 minutes' AND now() - interval '1 minute';
```

The window matters. Evidence is purged after an hour by default, so older permits always look burned.

From a trace to its snapshot:

```sql
SELECT probe_id, slot, captured_at, payload FROM evidence
 WHERE tenant_id = 'demo' AND trace_id = repeat('a', 32) AND purge_at > now();
```

Who read which evidence:

```sql
SELECT seq, to_timestamp((canon::jsonb->>'at')::float8) AS at, canon::jsonb->>'actor' AS actor,
       canon::jsonb->>'probe_id' AS probe_id
  FROM audit WHERE tenant_id = 'demo' AND canon::jsonb->>'action' = 'read_evidence'
 ORDER BY seq DESC LIMIT 50;
```

Reading the table directly is not itself audited. Give people the API, not SQL.

## Checking plans

The poll query runs once per worker per interval, so it is the one to watch:

```sql
EXPLAIN (ANALYZE, BUFFERS)
SELECT spec, approval FROM probe
 WHERE tenant_id = 'demo' AND service = 'checkout' AND release = 'v2.4.1'
   AND state = 'active' AND expires_at > now();
```

With thousands of finished probes, expect a partial index and never a sequential scan. Which one depends on the data: with few unfinished probes PostgreSQL may pick `probe_due`, and with many it picks `probe_sync`. Both stay small because finished probes leave them. On a near-empty table a sequential scan is correct and says nothing about production.

## Migration recipe

`002_expand.sql` in the repository is the first real one. Adding an optional ticket reference, as an example:

```sql
-- 003_ticket.sql
SET lock_timeout = '1s';
ALTER TABLE probe ADD COLUMN ticket text CHECK (length(ticket) <= 80);
-- No grant needed: rl_app has table-level INSERT, and never updates this column.
```

Then deploy code that writes it. Make it `NOT NULL` one release later, once no old replica is running. If a reviewer must see the value, it belongs in the signed spec instead, which is a different change: see `runtimelens-control-plane`.

## Tenant quota recipe

Built in v0.2.6 as `Store._check_quota`. Counting and inserting without a lock lets concurrent proposals all pass. Inside the transaction that creates the probe, before the insert. The code reads the limit-th newest row instead of a count, because that row also tells how long to wait:

```sql
SELECT pg_advisory_xact_lock(hashtextextended('quota:' || current_setting('rl.tenant'), 0));
SELECT count(*) FROM probe
 WHERE tenant_id = current_setting('rl.tenant')
   AND state IN ('pending', 'active') AND expires_at > now();
```

- The lock is released at commit or rollback. Other tenants are not blocked.
- Filter on `expires_at`: housekeeping marks expired probes with a delay.
- Raise a specific exception and map it to 429 with `Retry-After`. Do not reuse the 409.
- Test with a barrier and real concurrent connections: 20 proposals against a limit of 5 must create exactly 5.

## Retention and sizing

| Data | Kept | Why |
| --- | --- | --- |
| `evidence` | `RL_RETENTION_S`, 1 hour | Minimise exposure |
| `worker` | 1 day | Fleet history |
| `probe`, `permit`, `ack` | Until the owner runs `trim_history`. Suggested: 90 days | Finished probes only |
| `audit` | The same function. Suggested: 1 year | Often has a legal minimum. Keep the checkpoint it returns: it is the new start of the chain |

`rl_app` may not delete history, on purpose. A compromised control plane must not be able to remove its traces.

Evidence is at most 1,000 probes × 3 × 8 KiB = 23.4 MiB a day before indexes. The faster-growing cost is `worker` updates, so watch dead tuples and autovacuum there. Since v0.2.5 a poll rewrites its row only when a counter or target changed, or after 15 s. The check sits inside the `INSERT ... SELECT`: `ON CONFLICT DO UPDATE ... WHERE` locks the row, which is a write, even when its condition says no.
