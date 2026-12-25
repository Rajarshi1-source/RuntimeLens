#!/usr/bin/env bash
# Create the lab cluster and deploy. Needs docker, kind and kubectl. Run after `python rl.py init`.
set -euo pipefail
cd "$(dirname "$0")/.."
kind get clusters | grep -qx lens || kind create cluster --name lens
docker build -t runtimelens:lab .
kind load docker-image runtimelens:lab --name lens
k="kubectl --context kind-lens"
$k apply -f deploy/k8s/namespace.yaml
val() { sed -n "s/^$1=//p" .rl/lab.env; }
secret() { $k -n runtimelens create secret generic "$@" --dry-run=client -o yaml | $k apply -f -; }
secret rl-db --from-literal=password="$(val RL_DB_PASSWORD)"
secret rl-workload --from-literal=token="$(val RL_WORKLOAD_TOKEN)" --from-literal=salt="$(val RL_SUBJECT_SALT)"
secret rl-principals --from-file=principals.json=.rl/principals.json
secret rl-policy --from-file=policy.json=.rl/policy.json
cp control_plane/schema.sql deploy/init-db.sh deploy/k8s/
trap 'rm -f deploy/k8s/schema.sql deploy/k8s/init-db.sh' EXIT
$k apply -k deploy/k8s
for w in statefulset/db deployment/control-plane deployment/checkout; do $k -n runtimelens rollout status "$w" --timeout=180s; done
echo "Next: kubectl --context kind-lens -n runtimelens port-forward svc/control-plane 8080:8080"
