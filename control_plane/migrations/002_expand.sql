-- Version 1 (up to v0.2.6) to version 2 (v0.2.7). Run as the owner, before the new control plane. Safe to repeat.
--   psql "$OWNER_DSN" -v ON_ERROR_STOP=1 -f control_plane/migrations/002_expand.sql
-- It only adds, so replicas of v0.2.6 keep working on it, also after a rollback of the code.
BEGIN;
SET LOCAL lock_timeout = '1s';              -- ALTER TABLE waits for running polls, and new polls wait for it. Fail, then try again
CREATE TABLE IF NOT EXISTS schema_version (version int PRIMARY KEY, applied_at timestamptz NOT NULL DEFAULT now());
GRANT SELECT ON schema_version TO rl_app;
-- Workers that already run get the time of this migration. No table rewrite: the default is computed once.
ALTER TABLE worker ADD COLUMN IF NOT EXISTS first_seen timestamptz DEFAULT now();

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
INSERT INTO schema_version VALUES (2) ON CONFLICT DO NOTHING;
COMMIT;
