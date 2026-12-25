#!/usr/bin/env bash
# What only a cluster can show: every replica is scraped, and the network policies are enforced.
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
echo "cluster check passed: $pods pods scraped, policies enforced"
