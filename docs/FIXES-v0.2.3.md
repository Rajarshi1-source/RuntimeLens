# RuntimeLens v0.2.3 fixes

Found and fixed while building Phase 2 of the [detailed plan](../RuntimeLens_Detailed_Implementation_Plan.md).

| Defect | Was | Now |
| --- | --- | --- |
| D-16 | **The SLO guard was off for healthy services.** With no 5xx yet, its query returned nothing, so the approval stored no baseline and the guard ignored that probe for its whole life | No errors reads as 0. No traffic still reads as unknown |
| D-16 | The same query shape left the API error panel empty on a healthy system | Same fix in `ops/rules.yml` and the dashboard |
| D-11 | Kubernetes had no Prometheus, so the guard was off there too | `deploy/k8s-observe` adds it. `deploy/kind-up.sh` deploys it |
| D-05, second half | Every Kubernetes rollout claimed release `v2.4.1` | The release and the image tag are the image's own id |

`GET /v1/probes/{id}` and `rl.py show` now return `baseline_error_ratio`. `null` means the guard is off for that probe.

## Upgrading

1. Only the control plane changed. Workers can be upgraded later.
2. Probes approved before the upgrade keep the baseline they have. To protect one that shows `null`, revoke it and propose again.
3. On Kubernetes the release name changes, so approvals signed for `v2.4.1` no longer match. That is correct.
4. For the CLI, the tests and the MCP server, install `requirements-dev.txt`. `requirements.txt` now holds only what the image needs.
