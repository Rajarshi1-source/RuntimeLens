# Release and versions

## Version matrix

Checked against Git tags and PyPI on 24 December 2026.

| Component | Pin | Ran in tests | Note |
| --- | --- | --- | --- |
| CPython image | 3.14.11 | 3.14.6, 3.13.18, 3.12.3 | SDK supports 3.12+. Attach needs 3.14 |
| FastAPI / Pydantic / Uvicorn | 0.168.4 / 2.14.4 / 0.58.0 | Yes | |
| MCP Python SDK | 2.4.1 | Yes | 2.x replaced `FastMCP` with `MCPServer` |
| cryptography | 51.0.1 | Yes | Runs inside customer processes |
| psycopg | 3.3.10 | Yes | 3.3.11 is out |
| httpx / prometheus-client / pytest | 0.29.0 / 0.27.0 / 9.2.0 | Yes | |
| OpenTelemetry Python | 1.46.2 | Yes | |
| PostgreSQL | 18.7 | Yes | 19.0 is out. Wait for patch releases |
| Prometheus | 3.17.0 | Yes | |
| Loki / Tempo / Collector | 3.7.11 / 3.1.2 / 0.167.0 | Yes | Collector `batch` processor is deprecated and not used |
| k6 | 2.4.0 | Yes | |
| Grafana | 13.4.1 | Yes | |
| Kubernetes / kind | 1.37 / 0.33.0 | Yes | 1.38.0 is out. Stay one minor behind |
| Compose | 5.8.1 | 5.6.0 | |

Pins live in `requirements.txt`, `requirements-dev.txt`, `pyproject.toml`, `Dockerfile`, `docker-compose.yml`, `deploy/k8s/`, `deploy/k8s-observe/` and `ci.yml`. Change them together, then update plan section 18.

**Upgrade rules.** One layer per pull request. Major versions get a changelog read first. A CPython minor upgrade changes every code fingerprint, so all pending approvals stop matching; that is correct. Test `engine.py` on the new minor before anything else.

## First CI run: likely failures

None of these has been observed. They are where to look first.

| Symptom | Check |
| --- | --- |
| `rl_app` cannot log in | The `ALTER ROLE ... PASSWORD` step ran after `schema.sql` |
| `permission denied` on `/config/...` | Container uid against file owner. Compose uses `RL_UID`; Kubernetes uses `fsGroup` |
| Compose says run `rl.py init` | `RL_UID` is missing: `--env-file .rl/lab.env` was not passed |
| PostgreSQL never becomes healthy | `init.sh` needs Unix line endings. It runs only on an empty volume: `docker compose down -v` after a failed first start |
| Attach test: `PermissionError` | The `ptrace_scope` step |
| kind pods `ImagePullBackOff` | `kind load` ran, and the tag matches `kustomization.yaml` |
| Port-forward refused | Rollout not finished, or a NetworkPolicy in a CNI that also filters node traffic |
| Smoke test fails at random, or only on one machine | `PYTHONUNBUFFERED` is set. `grep -q` closes the pipe early and `pipefail` turns that into an error. Unset it, or save the output to a variable before `grep` |
| Trivy fails | A fixable CVE in the base image. Move the base image; do not lower the severity |

On Windows, `git config core.autocrlf input` before cloning avoids broken shell scripts.

## Releasing the replay

1. `main` is green, including `compose` and `kind`.
2. Run the workflow manually and approve the `public-replay` environment.
3. The job pushes to Docker Hub and sends the **digest** over SSH.
4. `switch-replay.sh` starts the new image on a spare port, checks it, swaps, and restores the old container if the check fails.
5. Open the public URL. Then roll back once on purpose with the previous digest, so that you know it works.

The SSH key is dedicated, limited to one forced command, and the host key is pinned.

## Restoring a backup

Designed, not tested. A backup may predate a revocation, so restored probes could come back to life.

1. Keep the control plane scaled to zero.
2. Restore into a new database.
3. As the owner, before any replica connects:

```sql
DO $$
DECLARE t text;
BEGIN
  FOR t IN SELECT id FROM tenant LOOP
    PERFORM set_config('rl.tenant', t, true);
    UPDATE probe SET state = 'revoked', state_reason = 'restored_from_backup'
     WHERE tenant_id = t AND state IN ('pending', 'active');
    DELETE FROM evidence WHERE tenant_id = t AND purge_at <= now();
  END LOOP;
END $$;
```

The loop matters. Row-level security is *forced*, so on managed PostgreSQL, where the owner is not a superuser, a plain `UPDATE` without a tenant changes nothing and reports no error.

4. Verify each tenant's audit chain and compare the head with the last `audit_anchor` log line. A lower `seq` shows how much was lost. Record it.
5. Start one replica, check `/readyz`, then scale up. Workers reconnect by themselves.

Step 3 changes no audit rows, so write an incident note. Backups keep deleted evidence until they age out: match their retention to your privacy promise.

## README checklist

- [ ] What it does in two sentences, without the word "revolutionary"
- [ ] Architecture diagram that renders on GitHub
- [ ] Five commands from clone to demo, tested by someone else
- [ ] A real screenshot and a two-minute recording
- [ ] Measured numbers with a link to raw files
- [ ] What was not tested
- [ ] Threat model and scaling decision linked
