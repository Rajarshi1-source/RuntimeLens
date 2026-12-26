"""PostgreSQL repository. One short transaction per operation, tenant set locally in each."""
import hashlib
import json
import math
import time
from contextlib import contextmanager
from typing import Literal

import psycopg
from psycopg.rows import dict_row
from psycopg.types.json import Jsonb
from psycopg_pool import ConnectionPool

GENESIS = "0" * 64
SCHEMA = 3                                             # what this code needs, see control_plane/migrations


class Conflict(Exception):
    """The request is valid but the current state does not allow it."""


class EvidenceConflict(Conflict):
    """A second upload for one slot with other content. The first copy stays."""


class QuotaExceeded(Exception):
    def __init__(self, limit: str, message: str, wait_s: float):
        self.limit, self.retry_s = limit, max(1, math.ceil(wait_s))
        super().__init__(f"{message} Retry in {self.retry_s} s, or ask your team which probe can be revoked.")


class Store:
    def __init__(self, dsn: str, max_size=8, max_open=20, per_hour=30):
        self.max_open, self.per_hour = max_open, per_hour
        self.pool = ConnectionPool(dsn, min_size=1, max_size=max_size, open=False, timeout=2,
                                   kwargs={"row_factory": dict_row, "options":
                                           "-c statement_timeout=2000 -c lock_timeout=1000"})

    def open(self):
        self.pool.open(wait=False)

    def close(self):
        self.pool.close()

    @contextmanager
    def tx(self, tenant: str):
        with self.pool.connection() as conn, conn.transaction():
            conn.execute("SELECT set_config('rl.tenant', %s, true)", (tenant,))
            yield conn

    def schema_version(self) -> int:
        try:
            with self.pool.connection() as conn:
                return conn.execute("SELECT max(version) AS v FROM schema_version").fetchone()["v"]
        except psycopg.errors.UndefinedTable:          # from before versions were recorded
            return 1

    def tenants(self) -> list[str]:
        with self.pool.connection() as conn:
            return [r["id"] for r in conn.execute("SELECT id FROM tenant ORDER BY id")]

    @staticmethod
    def audit(conn, tenant, actor, action, probe_id=None, **detail):
        head = conn.execute("SELECT seq, hash FROM audit_head WHERE tenant_id=%s FOR UPDATE", (tenant,)).fetchone()
        if head is None:
            conn.execute("INSERT INTO audit_head VALUES (%s,0,%s) ON CONFLICT DO NOTHING", (tenant, GENESIS))
            head = conn.execute("SELECT seq, hash FROM audit_head WHERE tenant_id=%s FOR UPDATE", (tenant,)).fetchone()
        seq = head["seq"] + 1
        canon = json.dumps({"seq": seq, "at": round(time.time(), 3), "actor": actor, "action": action,
                            "probe_id": probe_id and str(probe_id), "detail": detail}, sort_keys=True)
        digest = hashlib.sha256((head["hash"] + canon).encode()).hexdigest()
        conn.execute("INSERT INTO audit VALUES (%s,%s,%s,%s,%s)", (tenant, seq, canon, head["hash"], digest))
        conn.execute("UPDATE audit_head SET seq=%s, hash=%s WHERE tenant_id=%s", (seq, digest, tenant))

    def verify_audit(self, tenant, seq=0, digest=GENESIS) -> dict:
        """Recompute the chain, from the start or from a checkpoint that was kept outside this database.

        One statement, so rows and head come from the same snapshot and an append during verification cannot look
        like tampering. Entries before the checkpoint are not read. Without one, an emptied chain looks like a new tenant.
        """
        link = lambda row, before: hashlib.sha256((before + row["canon"]).encode()).hexdigest()
        with self.tx(tenant) as conn:
            rows = conn.execute(
                """SELECT a.seq, a.canon, a.prev_hash, a.hash, h.seq AS head_seq, h.hash AS head_hash,
                          (SELECT min(seq) FROM audit WHERE tenant_id=%(t)s) AS oldest
                   FROM (SELECT * FROM audit WHERE tenant_id=%(t)s AND seq>=%(seq)s) a
                   FULL JOIN (SELECT * FROM audit_head WHERE tenant_id=%(t)s) h USING (tenant_id)
                   ORDER BY a.seq""", {"t": tenant, "seq": seq}).fetchall()
        entries = [r for r in rows if r["seq"] is not None]        # a head without entries gives one empty row
        if seq:                                        # is the checkpoint what we were told?
            if entries and entries[0]["seq"] == seq:
                known = link(row := entries.pop(0), row["prev_hash"]) == digest
            else:                                      # trimmed. Then everything older must be gone as well
                known = bool(rows) and rows[0]["oldest"] in (None, seq + 1)
            if not known:
                return {"intact": False, "first_bad_seq": seq}
        previous, expected = digest, seq
        for row in entries:
            expected += 1
            if row["seq"] != expected or row["prev_hash"] != previous or row["hash"] != link(row, previous):
                return {"intact": False, "first_bad_seq": expected}
            previous = row["hash"]
        if rows and (rows[0]["head_seq"], rows[0]["head_hash"]) != (expected, previous):       # tail cut off, or head removed
            return {"intact": False, "first_bad_seq": expected + 1}
        return {"intact": True, "entries": expected - seq, "head": previous}

    # -- operators -------------------------------------------------------------------------------
    def _check_quota(self, conn, tenant, requester):
        """Counting reads other rows, which READ COMMITTED does not protect. So one proposal per tenant at a time.

        Each query finds the row that has to go before there is room again, which also says when that will be.
        """
        conn.execute("SELECT pg_advisory_xact_lock(hashtextextended('quota:' || %s, 0))", (tenant,))
        blocker = conn.execute(                        # expires_at, because housekeeping marks expired probes late
            """SELECT extract(epoch FROM expires_at-now())::float AS wait FROM probe
               WHERE tenant_id=%s AND state IN ('pending','active') AND expires_at>now()
               ORDER BY expires_at DESC OFFSET %s LIMIT 1""", (tenant, self.max_open - 1)).fetchone()
        if blocker:
            raise QuotaExceeded("open", f"This tenant has {self.max_open} open probes, the most allowed.", blocker["wait"])
        blocker = conn.execute(
            """SELECT extract(epoch FROM created_at+interval '1 hour'-now())::float AS wait FROM probe
               WHERE tenant_id=%s AND requester=%s AND created_at>now()-interval '1 hour'
               ORDER BY created_at DESC OFFSET %s LIMIT 1""", (tenant, requester, self.per_hour - 1)).fetchone()
        if blocker:
            raise QuotaExceeded("hourly", f"{requester} filed {self.per_hour} proposals in an hour, the most allowed.", blocker["wait"])

    def create(self, tenant, spec, digest):
        with self.tx(tenant) as conn:
            self._check_quota(conn, tenant, spec["requester"])
            conn.execute(
                """INSERT INTO probe (tenant_id,id,service,release,spec,spec_sha256,requester,hit_cap,expires_at)
                   VALUES (%s,%s,%s,%s,%s,%s,%s,%s, now()+interval '15 minutes')""",
                (tenant, spec["probe_id"], spec["service"], spec["release"], Jsonb(spec), digest,
                 spec["requester"], spec["hit_cap"]))
            self.audit(conn, tenant, spec["requester"], "propose", spec["probe_id"], spec_sha256=digest)

    def approve(self, tenant, probe_id, approval, baseline):
        with self.tx(tenant) as conn:
            row = conn.execute(
                """UPDATE probe SET state='active', approval=%s, approved_at=now(), baseline_error_ratio=%s,
                          expires_at=least(to_timestamp(%s), now()+make_interval(secs => (spec->>'ttl_s')::int))
                   WHERE tenant_id=%s AND id=%s AND state='pending' AND expires_at>now() RETURNING id""",
                (Jsonb(approval), baseline, approval["expires_at"], tenant, probe_id)).fetchone()
            if row is None:
                raise Conflict("not pending")
            self.audit(conn, tenant, approval["reviewer"], "approve", probe_id, spec_sha256=approval["spec_sha256"])

    def revoke(self, tenant, probe_id, actor, reason):
        with self.tx(tenant) as conn:
            row = conn.execute(
                """UPDATE probe SET state='revoked', state_reason=%s
                   WHERE tenant_id=%s AND id=%s AND state IN ('pending','active') RETURNING id""",
                (reason, tenant, probe_id)).fetchone()
            if row is None:
                raise Conflict("already finished")
            self.audit(conn, tenant, actor, "revoke", probe_id, reason=reason)

    def probe(self, tenant, probe_id) -> dict | None:
        with self.tx(tenant) as conn:
            row = conn.execute(
                """SELECT id::text, state, state_reason, spec, spec_sha256, approval, allocated, hit_cap,
                          created_at, approved_at, expires_at, baseline_error_ratio
                   FROM probe WHERE tenant_id=%s AND id=%s""",
                (tenant, probe_id)).fetchone()
            if row:
                row["workers"] = conn.execute(
                    """SELECT state, count(*) FROM ack WHERE tenant_id=%s AND probe_id=%s
                       GROUP BY state ORDER BY state""", (tenant, probe_id)).fetchall()
            return row

    def probes(self, tenant, limit=20):
        with self.tx(tenant) as conn:
            return conn.execute(
                """SELECT id::text, state, state_reason, allocated, hit_cap, spec->>'target' AS target, created_at
                   FROM probe WHERE tenant_id=%s ORDER BY created_at DESC LIMIT %s""", (tenant, limit)).fetchall()

    def evidence(self, tenant, probe_id, actor):
        with self.tx(tenant) as conn:
            rows = conn.execute(
                """SELECT event_id::text, slot, trace_id, captured_at, payload FROM evidence
                   WHERE tenant_id=%s AND probe_id=%s AND purge_at>now() ORDER BY slot""",
                (tenant, probe_id)).fetchall()
            self.audit(conn, tenant, actor, "read_evidence", probe_id, rows=len(rows))
            return rows

    def targets(self, tenant):
        """The newest release first. The previous one is still listed for 30 s after a rollout, without any workers."""
        with self.tx(tenant) as conn:
            return conn.execute(
                """SELECT service, release, python, count(*) AS workers, targets FROM worker
                   WHERE tenant_id=%s AND last_seen>now()-interval '30 seconds'
                   GROUP BY service, release, python, targets
                   ORDER BY service, max(first_seen) DESC, max(last_seen) DESC""", (tenant,)).fetchall()

    # -- agents ----------------------------------------------------------------------------------
    def sync(self, tenant, body, on_arm=lambda outcome, seconds: None) -> list[dict]:
        """on_arm hears about each probe this worker armed: how long after the approval, or why that does not count."""
        with self.tx(tenant) as conn:
            # A heartbeat every 15 s is enough for a fleet view that calls a worker live for 30 s. The check is
            # inside the INSERT because ON CONFLICT ... DO UPDATE ... WHERE writes a row lock even when it says no.
            conn.execute(
                """INSERT INTO worker (tenant_id,boot_id,service,release,python,targets,counters)
                   SELECT %(t)s,%(boot_id)s,%(service)s,%(release)s,%(python)s,%(targets)s,%(counters)s
                   WHERE NOT EXISTS (SELECT FROM worker WHERE tenant_id=%(t)s AND boot_id=%(boot_id)s
                     AND last_seen>now()-interval '15 seconds' AND counters=%(counters)s AND targets=%(targets)s)
                   ON CONFLICT (tenant_id,boot_id) DO UPDATE
                   SET counters=excluded.counters, targets=excluded.targets, last_seen=now()""",
                {**body, "t": tenant, "targets": Jsonb(body["targets"]), "counters": Jsonb(body["counters"])})
            arms = conn.execute(
                """WITH news AS (
                     INSERT INTO ack (tenant_id,probe_id,boot_id,state)
                     SELECT p.tenant_id, p.id, %(boot_id)s, n.state
                       FROM unnest(%(ids)s::uuid[], %(said)s::text[]) AS n(id, state)
                       JOIN probe p ON p.tenant_id=%(t)s AND p.id=n.id AND p.service=%(service)s
                     ON CONFLICT (tenant_id,probe_id,boot_id) DO UPDATE SET state=excluded.state, at=now()
                       WHERE ack.state<>excluded.state
                     RETURNING probe_id, state, old.state AS before)
                   SELECT CASE WHEN before IS NOT NULL THEN 'waited'
                               WHEN w.first_seen<=p.approved_at THEN 'counted' ELSE 'started_later' END AS outcome,
                          extract(epoch FROM now()-p.approved_at)::float AS seconds
                     FROM news JOIN probe p ON p.tenant_id=%(t)s AND p.id=probe_id
                     JOIN worker w ON w.tenant_id=%(t)s AND w.boot_id=%(boot_id)s
                    WHERE news.state='armed' AND p.approved_at IS NOT NULL""",
                {"t": tenant, "boot_id": body["boot_id"], "service": body["service"], "ids": list(body["states"]),
                 "said": list(body["states"].values())}).fetchall() if body["states"] else []
            offers = conn.execute(
                """SELECT spec, approval FROM probe WHERE tenant_id=%s AND service=%s AND release=%s
                   AND state='active' AND expires_at>now()""",
                (tenant, body["service"], body["release"])).fetchall()
        for arm in arms:                               # after the commit, so a retry is not counted twice
            on_arm(**arm)
        return offers

    def grant(self, tenant, probe_id, event_id, boot_id, service=None) -> int | None:
        """service: the one this caller may speak for. A probe never changes its service, so reading it first is safe."""
        with self.tx(tenant) as conn:
            if service and not conn.execute("SELECT FROM probe WHERE tenant_id=%s AND id=%s AND service=%s",
                                            (tenant, probe_id, service)).rowcount:
                return None
            slot = conn.execute("SELECT grant_slot(%s,%s,%s,%s) AS slot",
                                (tenant, probe_id, event_id, boot_id)).fetchone()["slot"]
            if slot is not None:
                self.audit(conn, tenant, "agent:" + str(boot_id)[:8], "grant", probe_id, slot=slot)
            return slot

    def add_evidence(self, tenant, body, retention_s) -> Literal["stored", "repeat"] | None:
        """None: the permit, the state or the fields do not match."""
        with self.tx(tenant) as conn:
            row = conn.execute(
                """SELECT p.spec->'fields' AS fields FROM permit g JOIN probe p
                     ON p.tenant_id=g.tenant_id AND p.id=g.probe_id
                   WHERE g.tenant_id=%s AND g.probe_id=%s AND g.slot=%s AND g.event_id=%s AND g.boot_id=%s
                     AND p.state IN ('active','exhausted') AND g.granted_at>now()-interval '60 seconds'
                   FOR SHARE OF p""",
                (tenant, body["probe_id"], body["slot"], body["event_id"], body["boot_id"])).fetchone()
            if row is None or set(body["values"]) != set(row["fields"]):
                return None
            stored = conn.execute(
                """INSERT INTO evidence VALUES (%s,%s,%s,%s,%s,to_timestamp(%s),%s,
                          now()+make_interval(secs => %s)) ON CONFLICT DO NOTHING""",
                (tenant, body["probe_id"], body["slot"], body["event_id"], body["trace_id"],
                 body["captured_at"], Jsonb(body["values"]), retention_s)).rowcount
            same = stored or conn.execute(
                "SELECT FROM evidence WHERE tenant_id=%s AND event_id=%s AND trace_id=%s AND payload=%s",
                (tenant, body["event_id"], body["trace_id"], Jsonb(body["values"]))).rowcount
            # Shown with the workers' answers, under the event's id. Audited once, or a loop would grow the chain.
            if not same and conn.execute(
                    "INSERT INTO ack (tenant_id,probe_id,boot_id,state) VALUES (%s,%s,%s,'evidence_conflict') ON CONFLICT DO NOTHING",
                    (tenant, body["probe_id"], body["event_id"])).rowcount:
                self.audit(conn, tenant, "agent:" + str(body["boot_id"])[:8], "evidence_conflict", body["probe_id"], slot=body["slot"])
        if not same:                                   # after the commit, or the record would be rolled back
            raise EvidenceConflict("other evidence is already stored for this slot")
        return "stored" if stored else "repeat"

    # -- housekeeping ----------------------------------------------------------------------------
    def housekeep(self, tenant) -> dict:
        with self.tx(tenant) as conn:
            expired = conn.execute(
                """UPDATE probe SET state='expired' WHERE tenant_id=%s AND state IN ('pending','active')
                   AND expires_at<=now() RETURNING id""", (tenant,)).fetchall()
            for row in expired:
                self.audit(conn, tenant, "system", "expire", row["id"])
            purged = conn.execute("DELETE FROM evidence WHERE tenant_id=%s AND purge_at<=now()", (tenant,)).rowcount
            if purged:
                self.audit(conn, tenant, "system", "purge", rows=purged)
            conn.execute("DELETE FROM worker WHERE tenant_id=%s AND last_seen<now()-interval '1 day'", (tenant,))
            active = conn.execute(
                """SELECT id::text, service, baseline_error_ratio AS baseline FROM probe
                   WHERE tenant_id=%s AND state='active'""", (tenant,)).fetchall()
            head = conn.execute("SELECT seq, hash FROM audit_head WHERE tenant_id=%s", (tenant,)).fetchone()
        return {"expired": len(expired), "purged": purged, "active": active, "audit_head": head}

    def gauges(self, tenant) -> dict:
        with self.tx(tenant) as conn:
            workers = conn.execute(
                """SELECT count(*) AS n, coalesce(sum((counters->>'capture_errors')::bigint),0) AS errors,
                          coalesce(sum((counters->>'escrow_destroyed')::bigint),0) AS destroyed,
                          coalesce(sum((counters->>'breaker_trips')::bigint),0) AS trips
                   FROM worker WHERE tenant_id=%s AND last_seen>now()-interval '30 seconds'""", (tenant,)).fetchone()
            probes = conn.execute(                     # unguarded: approved without a baseline, so the SLO guard ignores it
                """SELECT count(*) AS active, count(*) FILTER (WHERE baseline_error_ratio IS NULL) AS unguarded
                   FROM probe WHERE tenant_id=%s AND state='active'""", (tenant,)).fetchone()
            silent = conn.execute(                     # rl_arm_seconds knows only workers that armed. These never answered
                """SELECT count(*) AS unanswered FROM probe p
                   JOIN worker w ON w.tenant_id=p.tenant_id AND w.service=p.service AND w.release=p.release
                    AND w.first_seen<=p.approved_at AND w.last_seen>now()-interval '30 seconds'
                   WHERE p.tenant_id=%s AND p.state='active' AND p.approved_at<now()-interval '10 seconds'
                     AND NOT EXISTS (SELECT FROM ack a WHERE a.tenant_id=p.tenant_id AND a.probe_id=p.id AND a.boot_id=w.boot_id)""",
                (tenant,)).fetchone()
        return {**workers, **probes, **silent}
