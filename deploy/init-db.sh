#!/bin/sh
# Runs once in an empty lab database. Production: run schema.sql from a migration job as the owner.
set -eu
psql -v ON_ERROR_STOP=1 -U postgres -f /schema/schema.sql
psql -v ON_ERROR_STOP=1 -U postgres -v pw="$RL_DB_PASSWORD" <<'SQL'
ALTER ROLE rl_app PASSWORD :'pw';
INSERT INTO tenant VALUES ('demo');
SQL
