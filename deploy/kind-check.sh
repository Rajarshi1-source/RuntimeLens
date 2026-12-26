#!/usr/bin/env bash
# What only a cluster can show: every replica is scraped, the network policies are enforced, and workers are known by their pod.
# Run after kind-up.sh. tests/smoke.sh covers everything else, here and in Compose.
set -euo pipefail
k="kubectl --context kind-lens -n runtimelens"
up() { $k exec deploy/prometheus -- promtool query instant http://127.0.0.1:9090 'count(up == 1)' | sed -n 's/.*=> \([0-9]*\) .*/\1/p'; }
reach() { $k exec "deploy/$1" -- python -c "import socket; socket.create_connection(('$2', $3), 3)" >/dev/null 2>&1; }
running() { $k get pods -l 'app in (control-plane, checkout)' --field-selector status.phase=Running -o name | wc -l; }
# A new connection: scrapes reuse old ones, which outlive a deleted policy.
$k exec deploy/prometheus -- wget -q -T 3 -O /dev/null http://control-plane:8080/healthz \
  || { echo "Prometheus cannot reach the control plane" >&2; exit 1; }
for _ in $(seq 60); do pods=$(running); seen=$(up); [ "$seen" = "$pods" ] && break; sleep 1; done
[ "$seen" = "$pods" ] || { echo "Prometheus reaches ${seen:-0} of $pods pods" >&2; exit 1; }
reach control-plane db 5432 || { echo "the control plane cannot reach the database" >&2; exit 1; }
reach checkout control-plane 8080 || { echo "checkout cannot reach the control plane" >&2; exit 1; }
if reach checkout db 5432; then echo "checkout can reach the database: the policy is not enforced" >&2; exit 1; fi
if reach checkout prometheus 9090; then echo "checkout can reach Prometheus: the policy is not enforced" >&2; exit 1; fi
# Identity. Ask from inside a checkout pod, because the network policy lets nobody else in.
sync() { $k exec -i deploy/checkout -- python -c "
import json, sys, urllib.error, urllib.request, uuid
token = sys.stdin.read().strip() or open('/var/run/secrets/runtimelens/token').read().strip()
body = {'boot_id': str(uuid.uuid4()), 'service': '$1', 'release': 'check', 'python': '3', 'targets': [], 'states': {}, 'counters': {}}
ask = urllib.request.Request('http://control-plane:8080/v1/agent/sync', json.dumps(body).encode(),
                             {'Authorization': 'Bearer ' + token, 'Content-Type': 'application/json'})
try: print(urllib.request.urlopen(ask, timeout=5).status)
except urllib.error.HTTPError as error: print(error.code)"; }
expect() { [ "$2" = "$3" ] || { echo "$1: expected $3, got $2" >&2; exit 1; }; }
expect "the pod's own token" "$(sync checkout </dev/null)" 200
expect "the pod's own token for another service" "$(sync billing </dev/null)" 403
expect "the shared lab token" "$(sed -n 's/^RL_WORKLOAD_TOKEN=//p' .rl/lab.env | sync checkout)" 401
expect "a token made by hand, for no pod" "$($k create token checkout --audience runtimelens | sync checkout)" 401
expect "a token for the Kubernetes API" "$($k create token checkout | sync checkout)" 401
as="--as system:serviceaccount:runtimelens:control-plane"
expect "control plane may review tokens" "$($k auth can-i create tokenreviews.authentication.k8s.io $as 2>/dev/null || true)" yes
for what in "get secrets" "list pods" "create subjectaccessreviews.authorization.k8s.io" "create serviceaccounts/token"; do
  expect "control plane may $what" "$($k auth can-i $what $as 2>/dev/null || true)" no
done
echo "cluster check passed: $pods pods scraped, policies enforced, workers known by their pod"
