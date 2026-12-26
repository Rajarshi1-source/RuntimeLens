-- RuntimeLens schema, version 3. PostgreSQL 18. Run as the owner in an empty database; the service connects as rl_app.
-- An existing database gets the files in control_plane/migrations instead. Both ways must give the same result.
BEGIN;
CREATE TABLE schema_version (version int PRIMARY KEY, applied_at timestamptz NOT NULL DEFAULT now());
INSERT INTO schema_version VALUES (3);      -- /readyz refuses to serve on an older one, see store.SCHEMA
CREATE TABLE tenant (id text PRIMARY KEY);

CREATE TABLE worker (                       -- last contact from each application process
  tenant_id text NOT NULL REFERENCES tenant,
  boot_id uuid NOT NULL,
  service text NOT NULL,
  release text NOT NULL,
  python text NOT NULL,
  targets jsonb NOT NULL,
  counters jsonb NOT NULL,
  last_seen timestamptz NOT NULL DEFAULT now(),
  first_seen timestamptz DEFAULT now(),     -- a worker that started after an approval was not slow to arm it
  PRIMARY KEY (tenant_id, boot_id)
);
CREATE INDEX worker_live ON worker (tenant_id, service, last_seen);

CREATE TABLE probe (
  tenant_id text NOT NULL REFERENCES tenant,
  id uuid NOT NULL,
  service text NOT NULL,
  release text NOT NULL,
  spec jsonb NOT NULL,                      -- immutable once written
  spec_sha256 text NOT NULL,
  requester text NOT NULL,
  approval jsonb,
  state text NOT NULL DEFAULT 'pending'
    CHECK (state IN ('pending','active','exhausted','expired','revoked')),
  state_reason text,
  hit_cap smallint NOT NULL CHECK (hit_cap BETWEEN 1 AND 20),
  allocated smallint NOT NULL DEFAULT 0 CHECK (allocated BETWEEN 0 AND hit_cap),
  baseline_error_ratio double precision,
  created_at timestamptz NOT NULL DEFAULT now(),
  approved_at timestamptz,
  expires_at timestamptz NOT NULL,
  PRIMARY KEY (tenant_id, id),
  CHECK (state <> 'active' OR approval IS NOT NULL),
  CHECK (approval IS NULL OR approval->>'reviewer' <> requester)
);
CREATE INDEX probe_sync ON probe (tenant_id, service, release) WHERE state = 'active';
CREATE INDEX probe_due ON probe (tenant_id, expires_at) WHERE state IN ('pending','active');
CREATE INDEX probe_recent ON probe (tenant_id, created_at);              -- the hourly limit, and the list of latest probes

CREATE TABLE ack (                          -- what each worker says it did with each probe
  tenant_id text NOT NULL,
  probe_id uuid NOT NULL,
  boot_id uuid NOT NULL,
  state text NOT NULL,
  at timestamptz NOT NULL DEFAULT now(),
  PRIMARY KEY (tenant_id, probe_id, boot_id),
  FOREIGN KEY (tenant_id, probe_id) REFERENCES probe
);

CREATE TABLE permit (                       -- one row per disclosure slot, never recycled
  tenant_id text NOT NULL,
  probe_id uuid NOT NULL,
  slot smallint NOT NULL CHECK (slot >= 1),
  event_id uuid NOT NULL,
  boot_id uuid NOT NULL,
  granted_at timestamptz NOT NULL DEFAULT now(),
  PRIMARY KEY (tenant_id, probe_id, slot),
  UNIQUE (tenant_id, event_id),
  FOREIGN KEY (tenant_id, probe_id) REFERENCES probe
);

CREATE TABLE evidence (
  tenant_id text NOT NULL,
  probe_id uuid NOT NULL,
  slot smallint NOT NULL,
  event_id uuid NOT NULL,
  trace_id char(32) NOT NULL,
  captured_at timestamptz NOT NULL,
  payload jsonb NOT NULL CHECK (jsonb_typeof(payload) = 'object' AND octet_length(payload::text) <= 8192),
  purge_at timestamptz NOT NULL,
  PRIMARY KEY (tenant_id, probe_id, slot),
  UNIQUE (tenant_id, event_id),
  FOREIGN KEY (tenant_id, probe_id, slot) REFERENCES permit
);
CREATE INDEX evidence_trace ON evidence (tenant_id, trace_id);
CREATE INDEX evidence_purge ON evidence (tenant_id, purge_at);

CREATE TABLE audit_head (tenant_id text PRIMARY KEY REFERENCES tenant, seq bigint NOT NULL, hash text NOT NULL);
CREATE TABLE audit (                        -- hash chain: hash = sha256(prev_hash || canon)
  tenant_id text NOT NULL REFERENCES tenant,
  seq bigint NOT NULL,
  canon text NOT NULL,
  prev_hash text NOT NULL,
  hash text NOT NULL,
  PRIMARY KEY (tenant_id, seq)
);

-- Tenant isolation is enforced twice: every query filters by tenant, and RLS backs it up.
DO $$
DECLARE rel text;
BEGIN
  FOREACH rel IN ARRAY ARRAY['worker','probe','ack','permit','evidence','audit','audit_head'] LOOP
    EXECUTE format('ALTER TABLE %I ENABLE ROW LEVEL SECURITY', rel);
    EXECUTE format('ALTER TABLE %I FORCE ROW LEVEL SECURITY', rel);
    EXECUTE format($p$CREATE POLICY scoped ON %I USING (tenant_id = current_setting('rl.tenant', true))
                      WITH CHECK (tenant_id = current_setting('rl.tenant', true))$p$, rel);
  END LOOP;
END $$;

-- Atomic slot allocation. The guarded UPDATE serialises competing workers on the probe row, so the
-- cap holds under READ COMMITTED. Asking again for the same event, also at the same moment, returns the same slot.
CREATE FUNCTION grant_slot(t text, p uuid, e uuid, b uuid) RETURNS smallint LANGUAGE plpgsql AS $$
DECLARE s smallint;
BEGIN
  -- One event at a time. The next statement has its own snapshot, so whoever waited here sees the permit.
  PERFORM pg_advisory_xact_lock(hashtextextended('event:' || t || ':' || e, 0));
  UPDATE probe SET allocated = allocated + 1,
                   state = CASE WHEN allocated + 1 >= hit_cap THEN 'exhausted' ELSE state END
   WHERE tenant_id = t AND id = p AND state = 'active'
     AND allocated < hit_cap AND expires_at > clock_timestamp()
     AND NOT EXISTS (SELECT FROM permit WHERE tenant_id = t AND event_id = e)
  RETURNING allocated INTO s;
  IF FOUND THEN
    INSERT INTO permit (tenant_id, probe_id, slot, event_id, boot_id) VALUES (t, p, s, e, b);
    RETURN s;
  END IF;
  SELECT slot INTO s FROM permit WHERE tenant_id = t AND probe_id = p AND event_id = e AND boot_id = b;
  RETURN s;
END $$;

-- History is trimmed by the owner, on purpose: a compromised control plane must not be able to delete its traces.
--   SELECT * FROM trim_history('90 days', '1 year');
-- Keep the checkpoint it returns. From then on it is the start of the chain: python rl.py audit --from <checkpoint>
CREATE OR REPLACE FUNCTION trim_history(keep_probes interval, keep_audit interval)
RETURNS TABLE (tenant text, probes bigint, entries bigint, checkpoint text) LANGUAGE plpgsql AS $$
#variable_conflict use_column
DECLARE t text; gone uuid[]; cut record;
BEGIN
  IF least(keep_probes, keep_audit) < interval '1 day' THEN
    RAISE EXCEPTION 'keep at least one day';
  END IF;
  FOR t IN SELECT id FROM tenant ORDER BY id LOOP
    PERFORM set_config('rl.tenant', t, true);
    gone := ARRAY(SELECT id FROM probe WHERE tenant_id = t AND state NOT IN ('pending','active') AND expires_at < now() - keep_probes);
    DELETE FROM evidence WHERE tenant_id = t AND probe_id = ANY (gone);
    DELETE FROM permit WHERE tenant_id = t AND probe_id = ANY (gone);
    DELETE FROM ack WHERE tenant_id = t AND probe_id = ANY (gone);
    DELETE FROM probe WHERE tenant_id = t AND id = ANY (gone);
    SELECT seq, seq || ':' || hash AS point INTO cut FROM audit
     WHERE tenant_id = t AND to_timestamp((canon::jsonb->>'at')::float8) < now() - keep_audit ORDER BY seq DESC LIMIT 1;
    DELETE FROM audit WHERE tenant_id = t AND seq <= cut.seq;
    GET DIAGNOSTICS entries = ROW_COUNT;
    tenant := t; probes := cardinality(gone); checkpoint := cut.point;
    RETURN NEXT;
  END LOOP;
END $$;
REVOKE ALL ON FUNCTION trim_history(interval, interval) FROM PUBLIC;

DO $$ BEGIN
  IF NOT EXISTS (SELECT FROM pg_roles WHERE rolname = 'rl_app') THEN
    CREATE ROLE rl_app LOGIN NOSUPERUSER NOBYPASSRLS;
  END IF;
END $$;
GRANT SELECT ON tenant, schema_version TO rl_app;
GRANT SELECT, INSERT, UPDATE ON worker, ack, audit_head TO rl_app;
GRANT DELETE ON worker TO rl_app;
GRANT SELECT, INSERT ON probe, permit, audit TO rl_app;
GRANT UPDATE (state, state_reason, approval, approved_at, expires_at, allocated, baseline_error_ratio) ON probe TO rl_app;
GRANT SELECT, INSERT, DELETE ON evidence TO rl_app;
REVOKE ALL ON FUNCTION grant_slot(text, uuid, uuid, uuid) FROM PUBLIC;
GRANT EXECUTE ON FUNCTION grant_slot(text, uuid, uuid, uuid) TO rl_app;
COMMIT;
