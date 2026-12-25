#!/usr/bin/env bash
# The five-minute demo as a check. Expects a running stack: control plane on 8080, checkout on $CHECKOUT.
#   LOGS="docker compose logs checkout-a"   also check that the reference in the log matches the CLI
#   SLO_GUARD=1                             Prometheus is running, so an approval must record a baseline
set -euo pipefail
unset PYTHONUNBUFFERED                  # with it, grep -q can close a pipe early and pipefail calls that a failure
CHECKOUT="${CHECKOUT:-http://127.0.0.1:8001}"
stop() { echo "smoke test: $*" >&2; exit 1; }
buy() { curl -s -o /dev/null -w '%{http_code}' -X POST -H "x-subject: $1" "$CHECKOUT/api/checkout"; }
propose() { python rl.py propose "$1" --also order.total | sed -n 's/.*"probe_id": "\([^"]*\)".*/\1/p' | head -1; }
[ -f "${RL_HOME:-.rl}/tokens.json" ] || stop "no lab here. Run 'python rl.py init' first, from the repository root"
for _ in $(seq 60); do python rl.py targets 2>/dev/null | grep -q fingerprint && live=1 && break; sleep 1; done
[ -n "${live:-}" ] || stop "no live checkout worker after 60 s. Is the stack running?"
[ "$(buy user-7842)" = 500 ] && [ "$(buy guest)" = 200 ]
id=$(propose user-7842)
python rl.py approve "$id" --yes >/dev/null
for _ in $(seq 20); do python rl.py show "$id" | grep -q '"armed"' && break; sleep 0.5; done
[ "$(buy guest)" = 200 ]
for _ in $(seq 10); do buy user-7842 >/dev/null; sleep 0.3; done
verdict=$(python rl.py diagnose "$id"); echo "$verdict" >&2; grep -q '"supported": "stale_cache"' <<<"$verdict"
python rl.py export-test "$id" | grep -q "def test_checkout"
python rl.py audit | grep -q '"intact": true'
if [ -n "${LOGS:-}" ]; then
  logs=$($LOGS); ref=$(python rl.py ref user-7842)
  grep -q "\"subject_ref\": \"$ref\"" <<<"$logs" || stop "the log does not contain subject_ref $ref. Is RL_SUBJECT_SALT the policy's salt?"
else
  echo "LOGS is not set, so the log reference was not checked" >&2
fi
if [ -n "${SLO_GUARD:-}" ]; then
  for _ in $(seq 15); do buy guest >/dev/null; sleep 1; done      # Prometheus needs two scrapes with traffic
  id=$(propose user-7842); python rl.py approve "$id" --yes >/dev/null
  shown=$(python rl.py show "$id"); python rl.py revoke "$id" >/dev/null
  grep -q '"baseline_error_ratio": [0-9]' <<<"$shown" || stop "no error-ratio baseline, so the SLO guard is blind"
fi
echo "smoke test passed"
