#!/usr/bin/env bash
# The five-minute demo as a check. Expects a running stack: control plane on 8080, checkout on $CHECKOUT.
set -euo pipefail
CHECKOUT="${CHECKOUT:-http://127.0.0.1:8001}"
buy() { curl -s -o /dev/null -w '%{http_code}' -X POST -H "x-subject: $1" "$CHECKOUT/api/checkout"; }
for _ in $(seq 60); do python rl.py targets | grep -q fingerprint && break; sleep 1; done
[ "$(buy user-7842)" = 500 ] && [ "$(buy guest)" = 200 ]
id=$(python rl.py propose user-7842 --also order.total | sed -n 's/.*"probe_id": "\([^"]*\)".*/\1/p' | head -1)
python rl.py approve "$id" --yes >/dev/null
for _ in $(seq 20); do python rl.py show "$id" | grep -q '"armed"' && break; sleep 0.5; done
[ "$(buy guest)" = 200 ]
for _ in $(seq 10); do buy user-7842 >/dev/null; sleep 0.3; done
verdict=$(python rl.py diagnose "$id"); echo "$verdict" >&2; grep -q '"supported": "stale_cache"' <<<"$verdict"
python rl.py export-test "$id" | grep -q "def test_checkout"
python rl.py audit | grep -q '"intact": true'
echo "smoke test passed"
