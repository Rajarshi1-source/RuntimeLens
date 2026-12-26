---
name: runtimelens-platform-delivery
description: Package, deploy and release RuntimeLens with Docker, Compose, kind, Kubernetes and GitHub Actions. Use for any RuntimeLens work on the Dockerfile, docker-compose.yml and its observe profile, manifests in deploy/k8s, probes, PodDisruptionBudget, NetworkPolicy, secrets and the .rl folder, kind-up.sh, the CI workflow, Trivy, Docker Hub, EC2 or GitHub Pages for the public replay, version pins and upgrades, canary rollout of the SDK, rollback, backup restore, or the README and live link for a resume. Also use when the first RuntimeLens CI run fails, a container cannot read its config, a pod restarts during a database outage, or attach fails on a runner, and when asked whether to expose the RuntimeLens control plane publicly, write a Helm chart, or build an operator and CRD. Trigger on "make CI green" or "deploy it" in this repository. Pair with runtimelens-slo-performance for dashboards and alerts and runtimelens-postgres-store for migrations.
---

# RuntimeLens platform and delivery

**Be clear about status.** Docker, Compose, kind and CI have run since 25 December 2026; `docs/EVIDENCE.md` has the details. The `release-replay` job and the EC2 switch are still *written, never run*. Source of truth: the files themselves, plan sections 17, 18 and 20.

Read `references/release-and-versions.md` for the version matrix, upgrade rules, release steps, first-run troubleshooting and the restore procedure.

## Layout

| Path | Purpose |
| --- | --- |
| `Dockerfile` | One non-root image, two commands: control plane and demo app |
| `docker-compose.yml` | PostgreSQL, control plane, two workers. `observe` adds Prometheus, Grafana, Loki, Tempo, Collector |
| `deploy/k8s/`, `deploy/k8s-observe/` | Kustomize base, and the overlay that adds Prometheus. `deploy/kind-up.sh` creates the cluster and secrets, and deploys the overlay |
| `deploy/kind-check.sh` | Only what a cluster can show: all pods scraped, network policies enforced |
| `requirements.txt`, `requirements-dev.txt` | The image, and everything else. A new import in `runtimelens`, `control_plane` or `demo` belongs in the first |
| `tests/telemetry.sh` | The tests that need real Prometheus, Loki and Tempo. A skip fails the run |
| `tests/smoke.sh` | The demo as a check. Compose and kind both run it |
| `.github/workflows/ci.yml` | `test` → `compose` and `kind`, `telemetry` beside them → manual `release-replay` |

One smoke script everywhere is deliberate. If you find yourself writing a Kubernetes-only check, ask what the smoke test is missing.

## Local start

```bash
python rl.py init     # writes .rl/, once
make up && make demo
```

On Windows use WSL2, keep the repository on the Linux filesystem, and run Docker from the same distribution. `rl.py init` stores the current uid in `lab.env`, and Compose runs containers as that uid. That is what lets them read files with mode 0600.

## Secrets

- `.rl/` is never committed and never copied into an image. It is in both ignore files.
- `reviewer.key` is **never** mounted, uploaded to CI, or put in a Kubernetes Secret. A reviewer key on the platform it authorises is worthless. CI creates a throwaway one with `rl.py init`.
- `policy.json` contains the subject salt, so it is a Secret, not a ConfigMap.
- `principals.json` holds token hashes and reviewer **public** keys only.

## Kubernetes choices

| Choice | Reason |
| --- | --- |
| Liveness `/healthz`, readiness `/readyz` | Only readiness needs the database. Swap them and a database outage becomes a restart loop |
| 2 replicas, `maxUnavailable: 0`, disruption budget 1 | Availability, not load. One core serves about 400 polls/s |
| `RL_RELEASE` per rollout | Workers refuse approvals for another release. `kind-up.sh` uses the image id, because a locally loaded image has no registry digest |
| Default service account token off everywhere but the control plane | It may create TokenReviews and nothing else. Workers get a projected token with the audience `runtimelens`, useless for the Kubernetes API |
| Read-only root, all capabilities dropped | Also blocks attach in many clusters, which is a good default |
| `/tmp` as `emptyDir` | The kill file lives there |
| NetworkPolicy | Only the control plane reaches the database. Needs a CNI that enforces it |

The checked-in database StatefulSet is for the lab. Use managed PostgreSQL for real data.

**Why no operator or CRD?** Approval needs a signature and a second person, and evidence must not sit in etcd. A `DebugProbe` resource could be a GitOps front end later. **Why no Helm yet?** There is one environment. Add a chart when a second needs different values.

## Rollouts

| Change | How | Back out |
| --- | --- | --- |
| Control plane | Rolling. Run the new file in `control_plane/migrations` first. Without it the new replicas stay unready | Previous digest |
| SDK in a service | 5%, 25%, 100%. Compare CPU and p99 with the old version | Unset `RL_MODE`, or create the kill file |
| Policy file | Reviewed like code. Read at start, so it needs a restart | Revert |
| Application | Any strategy. Old approvals never match the new release | |

## CI rules

- Pin actions by commit, with the version in a comment.
- `permissions: contents: read` at the top. Add more per job only.
- Pull requests must not reach release secrets. `release-replay` is manual, only on `main`, behind a protected environment.
- The attach test needs `ptrace_scope=0` on the runner. Keep that step; do not skip the test.
- Never retry a failing test to make it pass. Races are what this project is about.

## The public link

**Never expose the control plane, a probe endpoint or Grafana to the internet.** The public page is a static replay of synthetic data. The current link shows the v0.1 replay. Order of value for a résumé: green CI badge, two-minute recording of `make demo`, real Grafana screenshot, hosted replay.

GitHub Pages is free and enough. The EC2 job shows digest-pinned delivery with rollback, but costs money and an SSH key to look after.

> **Interview line.** "Liveness doesn't check the database, on purpose. Otherwise a database outage restarts every replica and I have two incidents."

## Done when

`make up && make demo` passes from a fresh clone, CI is green including kind, and `docs/EVIDENCE.md` moves those rows out of "Not run".
