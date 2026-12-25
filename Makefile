.PHONY: init test eval up observe demo down kind bench
init: ; python rl.py init
test: ; python -m pytest
eval: ; python -m diagnosis.evals
up: ; docker compose --env-file .rl/lab.env up -d --build --wait
observe: ; OTEL_EXPORTER_OTLP_ENDPOINT=http://collector:4318 RL_PROMETHEUS_URL=http://prometheus:9090 docker compose --env-file .rl/lab.env --profile observe up -d --build
demo: ; tests/smoke.sh
down: ; docker compose --env-file .rl/lab.env --profile observe down
kind: ; deploy/kind-up.sh
bench: ; python benchmarks/micro.py && python benchmarks/http_bench.py
