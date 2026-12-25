# RuntimeLens skill set

Eight Claude skills aligned with Implementation Plan Rev 2 and MVP v0.2, in the same format as the KubeThrifty, HealOps, ChaosProof, TraceMap, BudgetGuard and IncidentPilot sets.

| Skill | Use it for | Reference file | Plan |
| --- | --- | --- | --- |
| `runtimelens-instrumentation-engine` | SDK: hooks, gating, safe capture, policy, attach | `pep768-attach.md` | 6.2, 6.5, 6.7 |
| `runtimelens-agent-escrow` | Worker agent: sync, escrow, lease, watchdog, kill switch | `failure-drills.md` | 6.3, 10, 11, 13 |
| `runtimelens-control-plane` | API, signed approvals, roles, threat model | `security-and-api.md` | 5, 7, 14 |
| `runtimelens-postgres-store` | Schema, slot races, isolation, audit chain, migrations | `schema-and-queries.md` | 8, 9 |
| `runtimelens-mcp-diagnosis` | MCP tools, hypotheses, planner, judge | `hypothesis-packs.md` | 7.3, 16 |
| `runtimelens-mlops-eval` | Eval gate, model comparison, recordings | `eval-harness.md` | 16 |
| `runtimelens-slo-performance` | SLOs, metrics, tracing, benchmarks, claims | `benchmark-protocol.md` | 4, 11, 15, 19 |
| `runtimelens-platform-delivery` | Docker, Kubernetes, CI, releases, versions | `release-and-versions.md` | 17, 18 |

`RuntimeLens_starter_code.md` is shared: a rebuild kit for weeks 2 to 6, and acceptance tests for two features you still have to build.

```mermaid
flowchart LR
  ENG[instrumentation-engine] -->|snapshot| AG[agent-escrow]
  AG <-->|sync, permits| CP[control-plane]
  CP --> PG[postgres-store]
  MCP[mcp-diagnosis] -->|proposals| CP
  MCP --> EV[mlops-eval]
  SLO[slo-performance] -.->|measures| ENG
  SLO -.->|guards| CP
  PD[platform-delivery] -.->|ships| CP
  PD -.->|ships| ENG
```

## Installing

Each `.skill` file is one skill with its reference file inside (`skill-name/SKILL.md`). Save it from its file card if your account allows, or upload it where you manage skills. The `.SKILL.md` copies are for reading and comparing.

## Four bugs found in v0.2

Writing the skills meant rereading v0.2 closely. `RuntimeLens-v0.2.1-fixes.zip` has complete corrected files and tests.

| Bug | Effect |
| --- | --- |
| The agent resent every finished probe on each poll; the API accepts 500 | After about 500 finished probes a worker could never arm again until restarted |
| `verify_audit` read head and rows separately | False tamper alarms while anything was being written |
| `verify_audit` accepted a missing head row | A deleted tail could look intact |
| `Decimal` was captured and compared as text | `Decimal("500") > Decimal("90")` was false, so the judge could rule out the true cause |

The skills describe how to tell whether each fix is present, so they work with either version.

## Evaluation

**Routing: which skill would Claude choose?** Fresh agents saw only names and descriptions, 33 installed skills in all, including your PRGraph and NaukriNearby sets.

| Message set | Right skill chosen | Stayed quiet when it should |
| --- | ---: | ---: |
| 52 written by the author of the skills | 36 of 36, three passes | 16 of 16 |
| 48 written blind, from the plan only | 29 of 30, then 30 of 30 after one fix | 17 of 18, three passes |

- The blind set found a real gap: nothing mentioned what a hypothesis condition may contain. That description was changed, then the set was rerun, so 30 of 30 is partly tuned.
- The remaining miss is a LinkedIn post that quotes an overhead number. Loading the performance skill there is arguably right.
- **This is not a true trigger rate.** The agents were asked to choose. In real use Claude may not look for a skill at all, especially for easy questions. The official optimiser needs a signed-in Claude Code, which was not available.

**Usefulness: does it help?** One fresh agent with the skill, one without, on the same task, one run each. The coding tasks were graded mainly with tests they never saw.

| Case | With | Without |
| --- | ---: | ---: |
| Build adaptive polling, repository open | 6 of 6 | 6 of 6 |
| Find why an old worker stops arming, repository open | 7 of 7 | 7 of 7 |
| Add a tenant quota, repository open | 5 of 5 | 5 of 5 |
| Eight questions in a new chat, no repository | **8 of 8** | 5 of 8 |

With the code and plan open, a strong model did as well without the skills. They earned their place where the project was not in view. Later wording changes to the skills were not rerun on these cases.

**To measure real triggering**, in a signed-in Claude Code, from the skill-creator folder. The routing files cover all eight skills, so first set `should_trigger` for the one you are testing:

```bash
python - <<'PY'
import json
skill = "runtimelens-agent-escrow"
rows = json.load(open("routing-eval-blind.json")) + json.load(open("routing-eval.json"))
json.dump([{"query": r["query"], "should_trigger": skill in r["expected_any_of"]} for r in rows], open("one.json", "w"))
PY
python -m scripts.run_loop --eval-set one.json --skill-path path/to/runtimelens-agent-escrow --model <model-id> --max-iterations 5 --verbose
```

## What was run

Every Python block marked `# file:`, the eval harness, the SQL queries, the quota, migration and restore recipes, the broken race and all four failure drills were run on CPython 3.14 and PostgreSQL 18.7. Not run: Docker, Compose, Kubernetes, GitHub Actions, Grafana, and any live language model.

Versions were rechecked on 24 December 2026. Only psycopg had moved (3.3.11).
