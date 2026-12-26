# RuntimeLens

**See the values one failing request actually had, in a live Python service, without redeploying or pausing it.**

A checkout fails for one customer. The log says `Invalid order price` and nothing else. RuntimeLens lets a coding agent propose which values to capture, makes a human sign that exact scope, captures the customer's next failure, and says which explanation the evidence supports, or that it cannot tell.

- **Bystanders run uninstrumented code.** The hook is on only while a matching request is in flight. [Measured cost](docs/EVIDENCE.md#overhead): 5 to 8% CPU while a probe is armed, on a very small request. The idle cost was below the 3 to 4% that the setup can detect.
- **The control plane is not trusted.** Workers arm a probe only if a reviewer's Ed25519 signature covers exactly that scope.
- **Rare failures are not lost to the fleet limit.** A match is held in process and leaves only when a fleet-wide slot is granted.
- **It can attach to a process that never installed it.** Python 3.14 and PEP 768, no restart.
- **It is allowed to say "insufficient".** Verdicts come from deterministic code and cite event ids.

Status: a tested lab, not a production release. [What was tested](docs/EVIDENCE.md) · [Threat model](SECURITY.md) · [Runbooks](docs/RUNBOOKS.md) · [Implementation plan](RuntimeLens_Implementation_Plan_REV2.md) · [Build order](RuntimeLens_Detailed_Implementation_Plan.md) · [Choosing a model](evals/README.md) · [Rebuild it yourself](rebuild/README.md)

```mermaid
flowchart LR
  Agent["Coding agent"] -->|"MCP: propose, read, diagnose"| CP
  Human["Reviewer CLI, holds the key"] -->|signed approval| CP["Control plane, 2+ replicas"]
  CP <--> PG[("PostgreSQL 18")]
  subgraph Pod["Checkout process, one of many"]
    MW["Middleware: entry gate"] --> F["Target function"]
    F -.->|sys.monitoring| ENG["Engine"]
    ENG -->|snapshot| ESC["Escrow, 32 slots"]
    ESC --> AG["Agent thread, verifies signatures"]
  end
  AG <-->|"poll, permit, evidence"| CP
  Prom["Prometheus"] -->|error ratio| CP
  Pod -->|"traces and logs, ids only"| OT["Collector, Loki, Tempo"]
```

## Run it

You need Docker with Compose and Python 3.12 or newer. On Windows use WSL2 and keep the repository on the Linux filesystem.

```bash
python3 -m venv .venv && source .venv/bin/activate
pip install -r requirements-dev.txt
python rl.py init      # keys, tokens and policy in .rl/, never committed
make up                # PostgreSQL, control plane, two checkout workers
make demo              # the whole investigation as a check
```

By hand:

```bash
curl -i -X POST -H 'x-subject: user-7842' localhost:8001/api/checkout   # 500, and the log explains nothing
python rl.py propose user-7842 --also order.total    # plans the least revealing fields, files a proposal
python rl.py approve <probe_id>                      # shows the scope, signs it with your key, waits for the workers
curl -X POST -H 'x-subject: user-7842' localhost:8001/api/checkout
python rl.py diagnose <probe_id>                     # stale_cache, citing the snapshot
python rl.py export-test <probe_id> > tests/test_regression.py   # production bug, now failing on your laptop
```

Try `user-9001` and `user-5555`. The status and log line look the same, but the cause differs each time. One function holds one probe at a time, so run `python rl.py revoke <probe_id>` before the next one, or propose with `--hits 1`.

`make observe` adds Prometheus, Grafana (localhost:3000), Loki, Tempo and the Collector. `make demo-observe` runs the demo again and checks through Grafana that every panel has data. Log in as `admin` with `RL_GRAFANA_PASSWORD` from `.rl/lab.env`. `make kind` deploys to a local Kubernetes cluster, with Prometheus.

![Grafana during a few minutes of synthetic traffic, with several probes](docs/grafana-observe.png)

*A real run on 26 December 2026 with two workers and synthetic users.* The failing request of one of them [in Tempo](docs/tempo-trace.png): the span names the probe and the snapshot, and no captured value.

## Connect a coding agent

Configure a stdio MCP server that runs `python mcp_server.py` from this directory with `RL_URL` and `RL_TOKEN` (the `investigator` value in `.rl/tokens.json`). There is no approve tool. Do not give the agent access to `.rl/`: an agent that can read `reviewer.key` can approve its own probes.

## Attach without a restart

```bash
RL_WORKLOAD_TOKEN=... python -m runtimelens.attach --pid <pid> --app demo.checkout:app \
  --policy .rl/policy.json --url http://127.0.0.1:8080
```

Both sides need the same Python 3.14 minor version, and the caller needs ptrace rights on the target. In Kubernetes set `RL_WORKLOAD_TOKEN_FILE` instead of the token. Set `PYTHON_DISABLE_REMOTE_DEBUG=1` on services where nobody should ever do this.

## Test it

```bash
psql "$RL_TEST_OWNER_DSN" -f control_plane/schema.sql   # once, in an empty database
RL_TEST_OWNER_DSN=postgresql://postgres@... RL_TEST_APP_DSN=postgresql://rl_app@... python -m pytest
```

Without the two DSNs the unit tests run and the rest skip. For a database from an older release, run the files in `control_plane/migrations` instead. `make telemetry` runs the tests that need real Prometheus, Loki, Tempo and the Collector. It uses the same two DSNs and starts the servers in Docker.

## Limits

CPython with the GIL, Starlette or FastAPI over HTTP, one probe per function, plain functions that return or raise. Not covered: generators, background jobs, native code, free-threaded builds. A failure that never happens again leaves nothing to capture.

Apache-2.0. The name is a working title and has not been cleared.
