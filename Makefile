.PHONY: init test eval telemetry up observe demo demo-observe down kind bench
COMPOSE = docker compose --env-file .rl/lab.env
LOGS = LOGS="$(COMPOSE) logs --no-color checkout-a"
init: ; python rl.py init
test: ; python -m pytest
eval: ; python -m diagnosis.evals
telemetry: ; tests/telemetry.sh
up: ; $(COMPOSE) up -d --build --wait
observe: ; OTEL_EXPORTER_OTLP_ENDPOINT=http://collector:4318 RL_PROMETHEUS_URL=http://prometheus:9090 $(COMPOSE) --profile observe up -d --build --wait
demo: ; $(LOGS) tests/smoke.sh
demo-observe: ; SLO_GUARD=1 $(LOGS) tests/smoke.sh && python tests/observe_check.py
down: ; $(COMPOSE) --profile observe down
kind: ; deploy/kind-up.sh
bench: ; python benchmarks/micro.py && python benchmarks/http_bench.py
