#!/usr/bin/env bash
# The alert rules, and the tests that need real Prometheus, Loki, Tempo and the Collector. CI and a laptop run this same script.
# Needs Docker, requirements-dev.txt and the two test DSNs. Versions come from docker-compose.yml.
set -euo pipefail
cd "$(dirname "$0")/.."
: "${RL_TEST_OWNER_DSN:?set the test DSNs, see README}" "${RL_TEST_APP_DSN:?set the test DSNs, see README}"
export RL_UID=0 RL_WORKLOAD_TOKEN="" RL_SUBJECT_SALT="" RL_DB_PASSWORD="" RL_GRAFANA_PASSWORD=""     # unused by these services
stack() { docker compose -p rl-telemetry -f docker-compose.yml -f tests/telemetry.compose.yml --profile observe "$@"; }
work=$(mktemp -d)
finish() { code=$?; [ $code = 0 ] || stack logs --tail 40; stack down -v >/dev/null 2>&1; rm -rf "$work"; exit $code; }
trap finish EXIT

prometheus=$(stack config --images prometheus)
promtool() { docker run --rm --entrypoint promtool -v "$PWD/ops/prometheus.yml:/etc/prometheus/prometheus.yml:ro" \
  -v "$PWD/ops/rules.yml:/etc/prometheus/rules.yml:ro" -v "$PWD/tests/rules_test.yml:/rules_test.yml:ro" "$prometheus" "$@"; }
promtool check config /etc/prometheus/prometheus.yml
promtool test rules /rules_test.yml
box=$(docker create "$prometheus"); docker cp "$box:/bin/prometheus" "$work/prometheus"; docker rm -v "$box" >/dev/null

stack up -d loki tempo collector
for url in http://127.0.0.1:3100/ready http://127.0.0.1:3200/ready; do
  curl -sf --retry 90 --retry-delay 1 --retry-all-errors -o /dev/null "$url" || { echo "$url is not ready" >&2; exit 1; }
done
RL_NO_SKIPS=1 RL_CORRELATION=1 RL_PROMETHEUS_BIN="$work/prometheus" \
  python -m pytest -v tests/test_correlation.py tests/test_end_to_end.py::test_slo_guard_with_real_prometheus
