# RuntimeLens v0.2.6

Phase 6 of the [detailed plan](../RuntimeLens_Detailed_Implementation_Plan.md): limits on proposals, and workers that prove who they are. Tests are in `tests/test_tenant_quota.py`, `tests/test_workload_identity.py` and `tests/test_control_plane.py`.

| Area | Was | Now |
| --- | --- | --- |
| Open probes | No limit | 20 pending plus active per tenant (`RL_MAX_OPEN_PROBES`). Over it: 429 with the wait, in the header and in the text |
| Proposals | No limit | 30 per requester and hour (`RL_MAX_PROPOSALS_PER_HOUR`) |
| Workers in Kubernetes | All shared one static token, so any worker could speak as another | Each pod has its own short-lived token. The control plane asks Kubernetes whose it is, and accepts only that service and that pod's own `boot_id` |
| Service names | Any text up to 80 characters, formatted into a Prometheus query | Lower case letters, digits, `-` and `_`, starting with a letter or digit |
| Second upload with other content | Ignored without a word | The first copy stays. The second gets a 409, one audit entry, a count in `rl_evidence_conflicts_total`, and shows as `evidence_conflict` in `rl.py show` |
| Worker reports | Accepted for any probe of the tenant | Only for probes of the worker's own service |

## Upgrading

1. **Set `RL_WORKLOAD_AUTH` on the control plane.** It does not start without it. Use `kubernetes` in a cluster and `static` in the Compose lab. There is no default, so the lab shortcut cannot stay on by accident.
2. **Kubernetes:** apply the new manifests. They add two service accounts and one ClusterRole that allows `create` on `tokenreviews` and nothing else. Name each service account in `principals.json`, with its tenant and service:
   `"system:serviceaccount:<namespace>:<account>": {"tenant": "demo", "name": "checkout", "role": "workload", "service": "checkout"}`.
   For the kind lab, move your old `.rl/` away and run `python rl.py init` again.
3. During that rollout, workers with the old token are refused and drop their probes when the lease ends. Customers notice nothing. Propose again afterwards.
4. **Existing databases** need one index. Without it the hourly limit still works, but it reads the whole `probe` table. Run it as the owner:
   `CREATE INDEX CONCURRENTLY IF NOT EXISTS probe_recent ON probe (tenant_id, created_at);`
5. A service with capital letters, spaces or dots in its name gets a 422 on every poll. Rename it in the policy file first.
6. Use the same limits on every replica. An old replica does not enforce them during a rollout.
