-- Version 2 (v0.2.7 and v0.2.8) to version 3 (v0.2.9). Run as the owner, before the new control plane. Safe to repeat.
--   psql "$OWNER_DSN" -v ON_ERROR_STOP=1 -f control_plane/migrations/003_grant_slot.sql
-- Same signature and same rights, so replicas of v0.2.7 and v0.2.8 keep working on it, also after a rollback of the code.
BEGIN;
SET LOCAL lock_timeout = '1s';              -- fail and try again, instead of making grants wait
CREATE OR REPLACE FUNCTION grant_slot(t text, p uuid, e uuid, b uuid) RETURNS smallint LANGUAGE plpgsql AS $$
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
INSERT INTO schema_version VALUES (3) ON CONFLICT DO NOTHING;
COMMIT;
