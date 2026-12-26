#!/usr/bin/env bash
# Create the lab cluster and deploy. Needs docker, kind and kubectl. Run after `python rl.py init`.
set -euo pipefail
cd "$(dirname "$0")/.."
grep -q "system:serviceaccount:runtimelens:checkout" .rl/principals.json \
  || { echo "This .rl/ is from before v0.2.6 and does not name the checkout service account. Move it away and run 'python rl.py init' again" >&2; exit 1; }
kind get clusters | grep -qx lens || kind create cluster --name lens
docker build -t runtimelens:lab .
# The image's own id is both its tag and the release, so changed code always rolls the pods and an
# approval signed for the old code no longer matches.
release="sha-$(docker image inspect --format '{{.Id}}' runtimelens:lab | cut -d: -f2 | cut -c1-12)"
docker tag runtimelens:lab "runtimelens:$release"
kind load docker-image "runtimelens:$release" --name lens
k="kubectl --context kind-lens"
$k apply -f deploy/k8s/namespace.yaml
val() { sed -n "s/^$1=//p" .rl/lab.env; }
secret() { $k -n runtimelens create secret generic "$@" --dry-run=client -o yaml | $k apply -f -; }
secret rl-db --from-literal=password="$(val RL_DB_PASSWORD)"
secret rl-workload --from-literal=salt="$(val RL_SUBJECT_SALT)"
secret rl-principals --from-file=principals.json=.rl/principals.json
secret rl-policy --from-file=policy.json=.rl/policy.json
cp control_plane/schema.sql deploy/init-db.sh deploy/k8s/ && cp ops/rules.yml deploy/k8s-observe/
trap 'rm -f deploy/k8s/schema.sql deploy/k8s/init-db.sh deploy/k8s-observe/rules.yml' EXIT
manifests=$($k kustomize deploy/k8s-observe | sed "s|runtimelens:lab|runtimelens:$release|; s|value: lab\$|value: $release|")
[ "$(grep -c "$release" <<<"$manifests")" = 3 ] || { echo "release was not set in all three places" >&2; exit 1; }
$k apply -f - <<<"$manifests"
for w in statefulset/db deployment/control-plane deployment/checkout deployment/prometheus; do $k -n runtimelens rollout status "$w" --timeout=180s; done
echo "Next: kubectl --context kind-lens -n runtimelens port-forward svc/control-plane 8080:8080"
