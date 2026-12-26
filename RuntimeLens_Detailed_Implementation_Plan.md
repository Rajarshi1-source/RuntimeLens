# RuntimeLens: Detailed Implementation Plan

**The build order for Rev 2, starting from what was verified on 25 December 2026.** Owner: Rajarshi Basu.

This plan implements [`RuntimeLens_Implementation_Plan_REV2.md`](RuntimeLens_Implementation_Plan_REV2.md), which stays the single source of truth for design, scope and claims. It adds what Rev 2 does not have: a check of the code, the defects that check found, and ordered tasks with acceptance checks. "§6.2" below means Rev 2, section 6.2. Nothing here comes from Rev 1.

**Status words, as in Rev 2.** **Tested**: it ran and an automated test covers it. **Written**: the file exists but has not run. **Designed**: only in a plan. One more is used here: **Ran once** means it was run by hand on 25 December 2026 with no automated check in CI yet.

## Contents

1. [Summary](#1-summary) · 2. [What is implemented today](#2-what-is-implemented-today) · 3. [Defects found](#3-defects-found) · 4. [Sources and rules](#4-sources-and-rules) · 5. [Target state](#5-target-state) · 6. [Phase map](#6-phase-map) · [Phase 0](#phase-0-turn-the-zips-into-a-source-tree) · [Phase 1](#phase-1-v022-hardening) · [Phase 2](#phase-2-green-ci-compose-and-kind) · [Phase 3](#phase-3-rebuild-the-core-from-memory) · [Phase 4](#phase-4-failure-drills) · [Phase 5](#phase-5-adaptive-polling-and-performance-evidence) · [Phase 6](#phase-6-quota-and-real-identity) · [Phase 7](#phase-7-observability-that-can-prove-the-slos) · [Phase 8](#phase-8-model-evaluation) · [Phase 9](#phase-9-release-replay-and-interview-readiness) · 7. [Test strategy](#7-test-strategy) · 8. [Risks](#8-risks) · 9. [Decisions](#9-decisions) · 10. [Proposed Rev 2 amendments](#10-proposed-rev-2-amendments) · 11. [Definition of done](#11-definition-of-done) · [Appendix A](#appendix-a-how-the-audit-was-run) · [Appendix B](#appendix-b-rev-2-coverage)

---

## 1. Summary

- **The repository contains no source code.** Every line of the MVP is inside zip files, so GitHub shows documents only and CI has never run. Fixing this is Phase 0.
- **The MVP inside the zips is real and works.** v0.2 with the v0.2.1 fixes passes its suite on CPython 3.12, 3.13 and 3.14 with PostgreSQL 18.7. Docker Compose, which Rev 2 lists as never run, built and passed the demo.
- **15 further defects were found.** All are reproduced or shown directly in the files. Two are urgent: a large string in a captured local stalls the customer's request, and `export-test` can run captured text as code on the reviewer's laptop.
- **All 15 are fixed**: 13 in v0.2.2 ([`docs/FIXES-v0.2.2.md`](docs/FIXES-v0.2.2.md)), D-12 in Phase 0 and D-11 in Phase 2. Phase 2 found and fixed one more, D-16 ([`docs/FIXES-v0.2.3.md`](docs/FIXES-v0.2.3.md)), and Phase 4 five more, D-17 to D-21 ([`docs/FIXES-v0.2.4.md`](docs/FIXES-v0.2.4.md)).
- **Not built yet:** OIDC for people and mutual TLS.
- **Not decided yet:** the default model. The comparison is built, but needs incidents by another person and paid recordings (Phase 8).

**Do these first, in this order:** Phase 0, Phase 1, Phase 2. Together they turn the zips into a public-ready repository with a CI badge. Everything after that can be reordered within the dependencies in [section 6](#6-phase-map).

---

## 2. What is implemented today

### 2.1 Repository contents

This is the state **before** Phase 0. Phases 0 to 2 have since fixed every row.

| Item | Finding |
| --- | --- |
| Source files tracked in Git | **None.** Only plans, zips and skills |
| `.github/workflows/ci.yml` | Inside `RuntimeLens-MVP-v0.2.zip`, so GitHub has never seen it. No workflow runs exist |
| v0.2.1 fixes | A separate zip, not merged with v0.2 |
| Skills | Eight `.skill` zip archives. Claude Code reads only `.claude/skills/<name>/SKILL.md`, so none was active. **Now installed as folders** |
| Rev 2 plan at the root and inside the v0.2 zip | Same content |
| GitHub repository | Private. A README badge and code are invisible to recruiters until it is public |
| Root `.gitignore` | Does not list `.rl/`, the folder that holds the reviewer's private key |

### 2.2 Test results, 25 December 2026

Run in containers built from the pinned images, `python:3.14.11-slim` and `postgres:18.7`, with every package in `requirements.txt` at its pinned version.

| Check | Result |
| --- | --- |
| v0.2.1 suite, CPython 3.14.11 | 79 passed, 2 skipped (no Prometheus binary, no Loki and Tempo) |
| v0.2.1 suite, CPython 3.13 and 3.12 images | 78 passed, 2 skipped on each, correlation test left out. The skips are attach, which needs 3.14, and the Prometheus test |
| v0.2.1 regression tests against plain v0.2 | 12 of 15 fail, as `FIXES.md` says |
| PEP 768 attach on the pinned 3.14.11 image | Passed. Rev 2 had tested 3.14.6 only |
| Diagnosis gate | 200 correct, 0 wrong causes, 80 abstentions, exposure 7 of 23 |
| Compose, base profile | Built, all four containers healthy, demo passed. **First run ever** |
| Database stopped under Compose | `/healthz` 200, `/readyz` 503, checkout 200. Ready again after restart |
| Starter kit parts 1 to 6 and the model evaluation harness tests | 21 passed |
| Acceptance tests for adaptive polling and tenant quota | 5 of 6 fail, so neither feature exists. The sixth passes only because nothing limits anyone |
| New defect tests against v0.2.1 | 20 fail, 2 guards pass |
| Everything, with the v0.2.2 patch applied | 101 passed, 2 skipped on 3.14. 100 passed, 3 skipped on 3.13 and 3.12. Compose demo passed again |

**Not run in this audit:** the `observe` profile, Grafana, kind, GitHub Actions, Trivy, benchmarks, any language model, the correlation test and the SLO guard test against real Prometheus. Rev 2 reports the last two as passing on 23 December. Rev 2's benchmark, market and price figures were not rechecked.

### 2.3 Feature status

| Rev 2 capability | § | Status | Remaining work |
| --- | --- | --- | --- |
| Return, raise and line probes; nested fields | 6.2 | Tested | None |
| Entry gating (D1) | 6.2 | Tested | None |
| Escrow and fleet limit (D2) | 6.3 | Tested | D-04 |
| Signed approvals (D3) | 6.4 | Tested | D-05, the fingerprint half of the promise |
| Safe capture and redaction | 6.5 | Tested, with gaps | D-01, D-02, D-08 |
| Attach (D4) | 6.7 | Tested on Linux | Kubernetes: Designed |
| Planner and judge (D5) | 16.3 | Tested, with gaps | D-06 |
| SLO guard (D6) | 13.2 | Tested on 23 December | D-11, D-14 |
| REST API and roles | 7.2 | Tested | OIDC for people |
| MCP tools, no approve tool | 7.3 | Tested over stdio | None |
| Schema, slot race, row-level security, audit chain | 8 | Tested | None. Migrations and `trim_history` came in Phase 7 |
| Trace and log correlation | 15 | Tested on 23 December | Run it in CI |
| Alerts | 15 | Tested | Phase 7, done. The two burn-rate alerts fired only in rule tests |
| Grafana dashboard | 15 | Tested | Phase 7, done |
| Diagnosis gate | 16.4 | Tested | None |
| Model comparison harness, shadow mode | 16 | Tested with a stand-in model | Phase 8: incidents, recordings, two weeks of shadow |
| Compose, base profile | 17.1 | Ran once | Run it in CI |
| Compose, `observe` profile | 17.1 | Written | Phase 2 |
| Kubernetes manifests | 17.2 | Written | D-10, D-11, Phase 2 |
| CI pipeline | 17.3 | Written | Phase 0, Phase 2 |
| Adaptive polling (ADR-001) | 11.2 | Tested | Phase 5, done |
| Tenant quota | 21.5, 22 | Tested | Phase 6, done |
| Workload identity | 14 | Tested | Phase 6, done |
| OIDC, mutual TLS | 14 | Designed | Not scheduled |
| Arm and evidence latency SLIs | 4 | Tested | Phase 7, done: measured, not "met" |
| Public replay of v0.2 | 17.5 | Shows v0.1 | Phase 9 |

---

## 3. Defects found

### 3.1 Already fixed in v0.2.1

Workers stopped arming after about 500 finished probes. The audit check gave false alarms during writes. A missing audit head read as intact. `Decimal` amounts were compared as text. All four are fixed and covered by `tests/test_regressions_v021.py`. **Never build on plain v0.2.**

### 3.2 New defects in v0.2.1

P0 breaks one of Rev 2's top two requirements or runs untrusted input. P1 gives a wrong or missing result. P2 is robustness.

| ID | P | Defect | Evidence | Fixed in v0.2.2 |
| --- | --- | --- | --- | --- |
| **D-01** | P0 | **A long string in a captured field stalls the customer's request.** `minimise` runs the secret regex over the whole value and checks the length afterwards. The callback holds the event loop, so every request in that process waits | One field: 64 ms at 100 KB, 491 ms at 1 MB, 2.6 s at 5 MB. The breaker acts only after the call returns | Yes |
| **D-07** | P0 | **`rl.py export-test` writes captured text into Python source without quoting it.** A crafted value in `cached_rev` runs when the reviewer runs the generated test. Separately, `Decimal` amounts from v0.2.1 produce a test that fails with `TypeError` | A captured string created a file on the reviewer's side | Yes |
| **D-02** | P1 | `Infinity`, a NUL byte or a lone surrogate is rejected by PostgreSQL `jsonb`. The API answers 500, the agent retries three times, the evidence is destroyed and the slot is burned | 3 values, each: slot allocated, 0 evidence rows | Yes |
| **D-03** | P1 | **Unexpected 500s are missing from `rl_api_requests_total`.** The middleware counts only responses it sees, so an exception escapes uncounted. The 99.9% SLO and both burn alerts cannot see a crash | Client got 500, metric had no 5xx series | Yes |
| **D-04** | P1 | **The kill switch stops arming but not disclosure.** Snapshots already in escrow are still sent after the kill file appears | Permit and evidence calls made while the file existed | Yes |
| **D-05** | P1 | **The fingerprint misses real code changes**: a changed lambda or generator expression, two swapped constants, a changed set member, or moved lines. A signed line probe can then hook a different line. The release check helps only if `RL_RELEASE` changes, and the manifest hardcodes `v2.4.1` | Four pairs of different functions, equal hashes | Yes |
| **D-06** | P1 | **The judge can be led to a wrong cause.** `1 == 1` uses no field and always fits, so it is reported as `supported` once the others are refuted. A bare name such as `flag and a != b` treats `0` as true | `supported: always` | Yes |
| **D-10** | P1 | **Kubernetes checkout has no `RL_SUBJECT_SALT`.** The logged `subject_ref` is then an HMAC with an empty key. It does not match any probe, and anyone can recompute it from a guessed user ID | Manifest and `demo/checkout.py` | Yes |
| **D-11** | P1 | Kubernetes has no Prometheus and no `RL_PROMETHEUS_URL`, so the SLO guard is silently off there | Manifest | v0.2.3 |
| **D-16** | P1 | **The SLO guard is off for any service that had no errors at approval.** The error ratio has no 5xx series to divide, so the baseline is stored as unknown and the probe is never revoked. The API error panel is empty for the same reason | Found in Phase 2 by the first Grafana run. Baseline `None` against a real Prometheus | v0.2.3 |
| **D-12** | P1 | The root `.gitignore` lacks `.rl/`. One `git add .` after `rl.py init` would commit the reviewer key and tokens | File content | Phase 0 |
| **D-14** | P1 | A slow Prometheus blocks housekeeping for 4 s per active probe, which delays expiry, purge and audit anchors | 16.0 s for 4 probes | Yes |
| **D-08** | P2 | One field that raises while being read loses the whole snapshot | `TypeError` from a slot descriptor on a class | Yes |
| **D-09** | P2 | Every poll recompiles the description of every target, on the application's interpreter | 290 µs per poll for one 9-line function | Yes |
| **D-13** | P2 | A non-ASCII user ID gives one pseudonym in the CLI and another in the worker, so the probe never matches | `josé` | Yes |
| **D-15** | P2 | `smoke.sh` pipes through `tee /dev/stderr`, which fails when standard error is a pipe the user cannot reopen | First Compose demo run failed here, although the product had worked | Yes |

Found in Phase 4, all fixed in v0.2.4:

| ID | P | Defect | Evidence |
| --- | --- | --- | --- |
| **D-17** | P1 | **An outage shorter than the lease ends probes.** Backoff is capped at half the lease before jitter, so the wait can be 9 s of a 15 s lease | After an 8 s outage, 34 of 100 workers had lost their lease |
| **D-18** | P1 | Uploads starve sync. Three slow attempts run with no poll between them | 13.4 s between polls at default settings. A 5 s lease was lost |
| **D-19** | P1 | One tenant's housekeeping error stops the loop for the tenants after it | A locked row in the first tenant |
| **D-20** | P2 | An invalid Prometheus reply raises, and an approval then answers 500 | Three kinds of reply |
| **D-21** | P2 | After a restart, Compose brings back every service except the database | Seen in Phase 2. Reproduced by killing the database process |

### 3.3 Weaknesses seen by reading, not reproduced

| Item | Where | Planned in |
| --- | --- | --- |
| On Windows, `rl.py init` writes the keys and then fails, because `os.getuid` does not exist there. The half-made `.rl/` blocks a retry | `rl.py:57` | Phase 2, done |
| CI skips the Prometheus and correlation tests because the binaries are absent, so two "Tested" claims are not protected | `ci.yml` | Phase 2, done |
| Uploads share the agent thread with sync. A hung control plane plus a full escrow can outlast the lease | `agent.py`, `_commit` | Phase 4, done: D-18 |
| One tenant's housekeeping error stops the loop for the tenants after it | `app.py`, `tidy` | Phase 4, done: D-19 |
| `closed`, `refused` and `reported` grow for the life of the process | `agent.py`, `engine.py` | Phase 5, done |
| Audit verification reads the whole chain under a 2 s timeout, and the chain is never trimmed | `store.py` | Phase 7, done: checkpoints and `trim_history` |
| Removing the audit rows **and** the head looks like a new tenant: `intact`, 0 entries. Only the exported anchors reveal it | `store.py` | Phase 7, done: `rl.py audit --from` |
| The production image also installs pytest, MCP and test tools | `Dockerfile` | Phase 2, done |
| After a host restart, Compose brings back the control plane and checkout but not the database, because only the app services have a restart policy. Seen in Phase 2 | `docker-compose.yml` | Phase 4, done: D-21 |

---

## 4. Sources and rules

### 4.1 Order of authority

1. **Rev 2 plan** for design, scope, decisions and claims.
2. **v0.2 with the v0.2.1 fixes** for code. Where they differ, v0.2.1 wins.
3. **The eight skills** for how to do the work.
4. **This plan** for order, defects and acceptance checks.

Rev 1, its PDF and `RuntimeLens-MVP.zip` are superseded. [`CLAUDE.md`](CLAUDE.md) states this for every Claude Code session in this repository and maps each file to its skill.

### 4.2 Which skill to load

| Phase | Skills |
| --- | --- |
| 0, 2, 9 | `runtimelens-platform-delivery` |
| 1 | `runtimelens-instrumentation-engine`, `runtimelens-control-plane`, `runtimelens-mcp-diagnosis` |
| 3 | `runtimelens-instrumentation-engine`, `runtimelens-postgres-store`, and [`RuntimeLens_starter_code.md`](.claude/skills/RuntimeLens_starter_code.md) |
| 4 | `runtimelens-agent-escrow`, with its `failure-drills.md` |
| 5 | `runtimelens-agent-escrow`, `runtimelens-slo-performance` |
| 6 | `runtimelens-control-plane`, `runtimelens-postgres-store` |
| 7 | `runtimelens-slo-performance`, `runtimelens-postgres-store` |
| 8 | `runtimelens-mlops-eval`, `runtimelens-mcp-diagnosis` |

### 4.3 Rules no task may break

These are §4's priorities and §5's trust boundaries, written as review questions.

| Ask of every pull request | If the answer is wrong |
| --- | --- |
| Can this change a customer's result, or make it wait? | Reject. Losing evidence is fine |
| Can this read outside the signed scope? | Reject |
| If the control plane were hostile, could this let it read more? | Move the check into the worker |
| Does this give the agent a way to approve? | Reject, even behind a confirmation |
| Does a safety limit now depend on a thread that does network calls? | Move it to the watchdog |
| Is captured or logged text executed, formatted into code, or obeyed? | Treat it as data |
| Does a test fail without the change? | Add one, and watch it fail |

---

## 5. Target state

### 5.1 Repository layout after Phase 0

```text
RuntimeLens/
├── CLAUDE.md                              rules and skill routing (added)
├── README.md  SECURITY.md  CONTRIBUTING.md  LICENSE
├── RuntimeLens_Implementation_Plan_REV2.md        source of truth, stays here
├── RuntimeLens_Detailed_Implementation_Plan.md    this file
├── .claude/skills/runtimelens-*/          eight active skills (added)
├── .github/workflows/ci.yml
├── runtimelens/                           SDK
├── control_plane/                         app, store, slo, schema.sql
├── diagnosis/                             planner, llm, evals, model_eval (Phase 8)
├── demo/  mcp_server.py  rl.py
├── tests/  benchmarks/  ops/  deploy/  docs/  replay/
├── evals/heldout/  evals/recordings/      Phase 8
└── archive/rev1/  archive/zips/           superseded files, kept for history
```

### 5.2 Architecture

No change to §5. Two additions are drawn with dashed lines: the metrics Phase 7 adds and the quota Phase 6 adds.

```mermaid
flowchart LR
  AG["Coding agent"] -->|MCP: propose, read| CP
  HU["Reviewer CLI, holds the key"] -->|signed approval| CP["Control plane, 2 replicas"]
  CP -.->|"quota check, Phase 6"| PG
  CP <--> PG[("PostgreSQL 18.7")]
  subgraph POD["Application process"]
    MW["Entry gate"] --> ENG["Engine"] --> ESC["Escrow, 32"] --> AGT["Agent thread"]
    WD["Watchdog: expiry, lease, kill switch"] --> ENG
  end
  AGT <-->|"sync, permit, evidence"| CP
  PROM["Prometheus"] -->|error ratio| CP
  CP -.->|"arm and evidence latency, Phase 7"| PROM
```

### 5.3 Versions

Use the pins in §18. Two updates from the 24 December recheck and this audit: psycopg 3.3.11 is available (3.3.10 is what has been tested), and CPython 3.14.11 has now run. Change one layer per pull request.

---

## 6. Phase map

```mermaid
flowchart LR
  P0["0 Source tree"] --> P1["1 Hardening"] --> P2["2 Green CI"]
  P2 --> P3["3 Rebuild core"]
  P2 --> P4["4 Failure drills"]
  P4 --> P5["5 Adaptive polling"]
  P2 --> P6["6 Quota, identity"]
  P2 --> P7["7 SLO metrics"]
  P2 --> P8["8 Model evaluation"]
  P5 --> P7
  P3 --> P9["9 Release, interview"]
  P5 --> P9
  P7 --> P9
```

| Phase | Outcome | §20.2 week | Who |
| --- | --- | --- | --- |
| 0 | Code visible in Git, secrets ignored | 1 | Claude can do it |
| 1 | v0.2.2, 13 defects closed | 1 | Claude can do it. Read every hunk |
| 2 | Green badge, kind included | 1 | Shared |
| 3 | You can write the core from a blank file | 2 to 4 | **You.** Doing it for you defeats the purpose |
| 4 | No "not separately tested" rows in §13.1 | 5 | You, with review |
| 5 | Adaptive polling, before and after capacity table | 6 | You build it; acceptance tests exist |
| 6 | Quota, and one lab shortcut removed | 6 to 7 | Shared |
| 7 | Every SLI has a metric; dashboard screenshots | 7 | Shared |
| 8 | Two models compared on held-out incidents | Stretch goal in §20.2 | Shared. Incidents must come from someone else |
| 9 | Recording, replay, résumé, mock interviews | 7 to 8 | You |

Phase 8 can wait without blocking the résumé. It is a stretch goal in Rev 2 because it needs incidents written by another person.

---

## Phase 0: turn the zips into a source tree

**Status: done on 25 December 2026** on branch `chore/import-v0.2.1`. Results are in [`docs/EVIDENCE.md`](docs/EVIDENCE.md).

**Goal.** A fresh clone contains runnable code, and `.rl/` cannot be committed.

**Work on a branch**, `chore/import-v0.2.1`. Work from WSL2 on the Linux filesystem (§17, platform skill). This machine has Docker inside the `Ubuntu-D` distribution and not on Windows.

| # | Task | Detail |
| --- | --- | --- |
| 0.1 | **Ignore secrets first** | Add `.rl/`, `*.egg-info/` and `reviewer.key` to the root `.gitignore`. Commit this alone, before any `rl.py init`. Closes D-12 |
| 0.2 | Import v0.2 | Unzip `RuntimeLens-MVP-v0.2.zip`. Move the contents of its inner `RuntimeLens/` folder to the repository root |
| 0.3 | Resolve three overlaps | Keep the root `.gitignore` from 0.1. Skip `docs/IMPLEMENTATION_PLAN_REV2.md`, because the root copy is the same text, and point the README link at the root file. Keep the root `.gitattributes`, and add `*.patch text eol=lf`. Add `archive` and `.claude` to `.dockerignore`, so they stay out of the build context |
| 0.4 | Overlay v0.2.1 | Unzip `RuntimeLens-v0.2.1-fixes.zip` elsewhere, then copy the **contents** of its `RuntimeLens-v0.2.1-fixes/` folder over the root. Unzipped in place, it creates a subfolder and changes nothing. Move `FIXES.md` to `docs/FIXES-v0.2.1.md` |
| 0.5 | **Set the executable bit** | See below. Windows has `core.fileMode=false`, so Git would store the scripts as 0644 and `make demo` in CI would fail with "Permission denied" |
| 0.6 | Fix the version | `0.2.1` in `pyproject.toml`, `runtimelens/__init__.py` and the `FastAPI(...)` call. All three still say 0.2.0 |
| 0.7 | Archive | `git mv` the four zips to `archive/zips/`, and the Rev 1 Markdown and PDF to `archive/rev1/`, with an `archive/README.md` that marks them superseded. The `.skill` files and loose reference copies can go to `archive/skills/`. Update the paths in `CLAUDE.md` |
| 0.8 | Commit in two steps | First plain v0.2, then the v0.2.1 overlay, so the four fixes are readable as a diff |

```bash
git add --chmod=+x deploy/init-db.sh deploy/kind-up.sh deploy/switch-replay.sh tests/smoke.sh
git ls-files -s '*.sh'        # every line must start with 100755
```

**Accept when**

- [x] `git ls-files | grep -c '\.py$'` is above 20 and `git ls-files -s '*.sh'` shows only `100755`.
- [x] `python rl.py init && git status --short` lists nothing under `.rl/`. Delete that test folder afterwards.
- [x] `tests/test_regressions_v021.py` exists and no `RuntimeLens-v0.2.1-fixes/` folder does. Check this before Phase 1: **the hardening patch also applies cleanly to plain v0.2**, so it will not warn you.
- [x] In a fresh clone, the suite gives 79 passed and 2 skipped on 3.14 with PostgreSQL 18.7. The attach test needs ptrace rights. In a container that means root with `SYS_PTRACE`; for a normal user the capability has no effect.
- [x] `git grep -nE 'BEGIN .*PRIVATE|gh[pousr]_|AKIA'` finds only the test fixtures, the patterns in `capture.py` and this line.

**Undo.** Delete the branch. Nothing outside the repository changes.

---

## Phase 1: v0.2.2 hardening

**Status: done on 25 December 2026** on branch `fix/v0.2.2-hardening`, in one commit per group. The prepared patch was reviewed first, and three gaps in it were closed: the kill switch between permit and upload, the exception table and signature in the fingerprint, and error messages that can quote captured values.

**Goal.** Close every P0 and P1 code defect before CI turns green around them.

**Do not merge it unread.** You must be able to defend each change, so read it commit by commit. To see the tests fail first, copy `tests/test_regressions_v022.py` onto v0.2.1. The output of that run is in `benchmarks/results/regressions-on-v0.2.1.txt`.

### 1.1 Capture (D-01, D-02, D-08), `capture.py`

- Check the length **before** any scan: 64 characters for raw values, 4,096 for hashed ones. Longer values become `{"withheld": "too_long"}`.
- Withhold what PostgreSQL cannot store: `not_storable` for NUL and lone surrogates, `not_finite` for infinities.
- Give each field its own error boundary: `read_error` for that field, and the rest survive.

**Behaviour change.** A long string that also contains a secret is now reported as `too_long` instead of `secret_pattern`. It is withheld either way.

### 1.2 Kill switch (D-04), `agent.py`

`_commit` checks the kill file before each attempt, and again between the permit and the upload, and destroys the copy if it exists. A request already on the wire cannot be recalled. Say that in the runbook.

### 1.3 Fingerprint (D-05), `policy.py`

```python
def _constant(value) -> str:
    """Stable text for a constant. Nested functions count; set order depends on hash seeds, so sort it."""
    if isinstance(value, types.CodeType):
        return "code:" + fingerprint(value)
    if isinstance(value, frozenset):
        return "set:" + ",".join(sorted(map(_constant, value)))
    if isinstance(value, tuple):
        return "tuple:(" + ",".join(map(_constant, value)) + ")"
    return f"{type(value).__name__}:{value!r}"
```

Constants keep their order. Line numbers relative to `def`, the exception table and the signature are included. Default argument values are not, because they live on the function and not in its code. Moving a comment inside the function now changes the fingerprint. That is right, because a line probe addresses code by line offset.

**Rollout.** Every fingerprint changes. Pending and active probes stop matching upgraded workers, and must be proposed again. During a mixed rollout, `rl.py targets` shows two groups for one release.

### 1.4 Diagnosis and CLI (D-06, D-07, D-13)

- `planner.py`: each comparison must use at least one field, and `and`/`or` may join only comparisons. **Still open:** `a == a` uses a field and is always true. Add it to the review checklist in the hypothesis-pack guide.
- `rl.py`: only `repr()` of a known scalar type, or a parsed `Decimal`, reaches the generated file. The event ID must parse as a UUID.
- `middleware.py` and `spec.py`: hash the raw header bytes, so the CLI, the worker and the log agree.

### 1.5 Control plane (D-03, D-14), `app.py`, `slo.py`

- Count unhandled exceptions as 500. Log the type and stack, not the message.
- Map PostgreSQL data errors to 422. The agent stops retrying on any 4xx.
- Ask Prometheus once per service and window in each pass, and stop at the first reading that settles the answer. The cost falls from 4 s per probe to 2 s per service when Prometheus hangs.

### 1.6 Agent cost, manifest and smoke test (D-09, D-10, D-15)

- Cache each target's description by code object.
- Pass the salt to the checkout pod through the `rl-workload` Secret.
- Replace `tee /dev/stderr` with a variable and `>&2`.

**Deployment order.** Control plane first, then workers, as with v0.2.1.

**Accept when**

- [x] 107 passed and 2 skipped on 3.14. On 3.12 and 3.13, 106 passed and 3 skipped. That is 6 more cases than first planned, for the three gaps above.
- [x] `tests/test_regressions_v022.py` gives 25 failures on v0.2.1 with CPython 3.14.
- [x] `make up && make demo` passes. So does the same demo on kind.
- [x] `SECURITY.md` and `RUNBOOKS.md` describe the kill switch and the new `withheld` reasons. The version is 0.2.2.

---

## Phase 2: green CI, Compose and kind

**Status: built on 25 December 2026** on branch `feat/phase-2-ci-and-telemetry` and merged as pull request 3. All jobs passed on GitHub on the first attempt. Results are in [`docs/EVIDENCE.md`](docs/EVIDENCE.md). Four things differ from the table below:

- **2.6** lives in `deploy/k8s-observe`, not `deploy/k8s/overlays/observe`. Kustomize rejects an overlay inside its own base as a cycle.
- **2.7** uses the image id, not the registry digest. An image loaded into kind has no registry digest. The id also changes whenever the code does.
- **2.10** became an automated check, `make demo-observe`, and it runs in CI. It found D-16 on its first run.
- **2.11** became possible once the repository was public. `main` requires `test` on three Pythons, `telemetry`, `compose` and `kind`, for the owner too. Renaming one of these jobs means updating that list.

**Goal.** Every "Written" delivery artefact has run, in public automation where possible.

### 2.1 First push

Push the Phase 1 branch and open a pull request. The three `test` jobs should pass, since the same images passed locally. Likely first failures are listed in the platform skill's `release-and-versions.md`. **Never retry a race test until it passes.** Fix the race.

### 2.2 Tasks

| # | Task | Detail |
| --- | --- | --- |
| 2.1 | `test` job | Runs the suite on 3.12, 3.13 and 3.14, and the diagnosis gate |
| 2.2 | **New `telemetry` job** | On 3.14, start Loki, Tempo, the Collector and Prometheus at the pinned versions. Run `test_correlation.py` and `test_slo_guard_with_real_prometheus`. Fail if either is skipped |
| 2.3 | `compose` job | Already passes by hand. If Trivy fails, move the base image; do not lower the severity |
| 2.4 | Split requirements | `requirements.txt` for the image, `requirements-dev.txt` for tests, MCP and benchmarks. Smaller image, fewer Trivy findings |
| 2.5 | `kind` job | First real run of the manifests. Then check the log reference: the `subject_ref` in the checkout pod's log must equal `rl.py ref user-7842`. Compose needs the same check. Give `smoke.sh` an optional variable that holds the log command, since the two platforms read logs differently |
| 2.6 | Prometheus in Kubernetes (D-11) | A small overlay, `deploy/k8s/overlays/observe`, with Prometheus, its scrape config and `RL_PROMETHEUS_URL`. Its NetworkPolicy must allow Prometheus to reach port 8080 of the control plane |
| 2.7 | Release identity (D-05, second half) | Have CI set `RL_RELEASE` to the image digest instead of the constant `v2.4.1`. The policy file's release is already overridden by that variable |
| 2.8 | `rl.py init` on Windows | Check the platform before creating anything, and exit with "run this in WSL2" |
| 2.9 | Smoke test fails fast | If `.rl/tokens.json` is missing, stop with one line. Today it prints 60 tracebacks over a minute |
| 2.10 | Observe profile | Run `make observe && make demo` once. Confirm that data arrives in Loki, Tempo and Grafana |
| 2.11 | Branch protection | Require `test`, `telemetry`, `compose` and `kind` on `main` |

**Accept when**

- [x] All jobs are green on `main`, and no test in the `telemetry` job is skipped.
- [x] A planted regression turns the pipeline red. `test_the_gate_fails_on_a_planted_regression` now does this on every run.
- [x] `docs/EVIDENCE.md` moves Docker, Compose, kind and Actions out of "Not run", each with a date and a link to the run.

**Résumé effect.** "Docker" may go on the résumé once the `compose` job is green, and "Kubernetes" once `kind` is green (§21.3). Not before.

---

## Phase 3: rebuild the core from memory

**Goal.** You can write `engine.py`, `capture.py`, `spec.py` and `grant_slot` from a blank file and explain each line. This is §20.2, weeks 2 to 4. **Do not delegate it.**

**Status: workbench ready on 25 December 2026. The rebuild itself is yours and has not started.** [`rebuild/README.md`](rebuild/README.md) has the steps, and `python -m rebuild` blanks a step, checks your version with the original tests and saves the failing runs.

Every break below was planted in the finished code first, to see whether a test notices. **3.5 did not**: the race test passed on `SELECT` then `UPDATE`, in two variants. The table constraints rejected the fourth slot, and the test retried that error away. It now counts those errors, and both variants fail in 15 of 15 runs.

Use the starter kit. For each part: type it, run it, break it, answer the "Explain it" question aloud, close the file, then rewrite the real module on a `rebuild/*` branch until the original tests pass.

| Step | Rebuild | Break it on purpose | Must be able to answer |
| --- | --- | --- | --- |
| 3.1 | Kit 1, then raise and line events | Hook `PY_RETURN` for a raising function | Why did v0.1 capture nothing? |
| 3.2 | Kit 2, then `enter`, `exit`, `_observe` | Remove the `ContextVar` check | Why do strangers leak although the gate works? |
| 3.3 | Kit 3, then `capture.py` | Use `getattr` on a property that counts its calls. Then move the length check after the regex | Why is reading an attribute dangerous? Why does the order of checks matter? |
| 3.4 | Kit 4, then `spec.py` | Let the server change `hit_cap` | Which attack do role checks miss? |
| 3.5 | Kit 5, then `grant_slot` | `SELECT`, then `UPDATE` | Why is READ COMMITTED enough here, and not for a quota? |
| 3.6 | Kit 6, then `_commit` | Raise after the slot was granted | Why is a burned slot never returned? |

**Accept when**

- [ ] `test_engine.py`, `test_capture_and_spec.py`, `test_control_plane.py` and both regression files pass on your versions.
- [ ] You have a saved failing run for each "Break it" column.
- [ ] You can do 3.2 and 3.5 on a whiteboard without notes.

---

## Phase 4: failure drills

**Status: built on 26 December 2026 as v0.2.4, tested locally.** All six drills are in `tests/test_failure_drills.py`, and each has been seen failing. They found five defects, D-17 to D-21. Two points differ from the table below:

- **4.2:** the drill needs Prometheus to be up at approval and to stop afterwards. With a dead URL from the start there is no baseline, so the guard returns before it asks anything.
- **4.3:** "none passes its lease" was false for any outage longer than about 6 s. The drill now uses 8 s and 12 s. My first fix helped at 8 s and made 12 s worse, which is why there are two.

**Goal.** §13.1 has no row marked "not separately tested". Setup, assertion and the usual false pass for each drill are in the agent skill's `failure-drills.md`.

| # | Drill | Assertion that matters | False pass to avoid |
| --- | --- | --- | --- |
| 4.1 | Escrow full | Every result unchanged; `captured == 1`, `escrow_dropped == 2` | Leaving the rate limit on |
| 4.2 | Prometheus down | Stays `active`, then becomes `expired`, never `revoked` | Leaving the URL empty, which is another branch |
| 4.3 | Retry storm | The busiest 100 ms holds a small share of the agents; none passes its lease | Starting agents one after another |
| 4.4 | Worker killed after a grant | `allocated == 1`, no evidence, and a second worker is refused at `hit_cap=1` | `terminate()` instead of `kill()` |

Then two from section 3.3:

| # | Drill | Work |
| --- | --- | --- |
| 4.5 | Uploads must not starve sync | Fill the escrow and hang `/permits`. Assert that sync still happens within the lease. If it does not, limit commits to one attempt between syncs. Do not add a thread before measuring: §19 shows that extra wake-ups cost CPU |
| 4.6 | One bad tenant | Make housekeeping fail for the first tenant. Assert the second still expires its probes. Move the `try` inside the loop |

**Accept when**

- [x] Each drill passes, on 3.12, 3.13 and 3.14.
- [x] Each has been seen failing once: `benchmarks/results/failure-drills.txt`.
- [ ] §13.1 says "Tested" for all rows. The tests are there. The Rev 2 text waits for your approval, see [section 10](#10-proposed-rev-2-amendments).

---

## Phase 5: adaptive polling and performance evidence

**Status: built on 26 December 2026 as v0.2.5, tested locally.** Tasks 5.1 to 5.6 are done; 5.7 is not. Decision and tables: [ADR-001](docs/ADR-001-adaptive-polling.md). Three things to know:

- **Rev 2's sizing does not hold on this laptop.** It expects 2,000 idle workers on one core. They now send about 500 polls/s, and one core kept up with 400.
- **Slower polling had two side effects:** `stop()` could wait 3.3 s for the next poll, and a failure reproduced right after `approve` was missed. Both are fixed.
- **5.7 needs a second machine.** HTTP p99 stays "not established".

**Goal.** Build ADR-001 (§11.2) and publish a before and after table.

### 5.1 Design

Contract, from the starter kit: `Agent(..., interval_s=1.0, idle_interval_s=5.0)`.

The agent is **busy**, and polls at the fast interval, while any of these holds:

1. a probe is armed;
2. a probe is waiting, for example `waiting:target_busy`;
3. a state change has not been reported yet.

```text
base  = interval_s if busy else idle_interval_s
wait  = min(base * 2 ** min(failures, 4), lease_s / 2) * uniform(0.8, 1.2)
```

- Work out `busy` **after** each sync, so the first sync after arming already uses the fast interval.
- The lease cap covers both intervals. Otherwise a short lease disarms healthy workers.
- Condition 3 needs the `reported` map from v0.2.1. Without it, a revoked probe shows as `armed` for up to 5 more seconds.

**Decide the target first.** Idle arm latency becomes about the idle interval plus 20%, up to 6 s, against a 5 s SLO. Either choose 4 s, or relax the SLO for the first probe. **Recommendation: 4 s.** The target stays valid, and 2,000 idle workers still fall from 2,000 to 500 requests/s. Record the choice in the ADR.

**This code is yours to write.** You chose on 26 December 2026 to have it built first and to rewrite it yourself as rebuild step 3.7. In an interview, say that you rebuilt it. The acceptance tests are in the starter kit, Part 7.

### 5.2 Tasks

| # | Task |
| --- | --- |
| 5.1 | Copy `acceptance/test_adaptive_polling.py` into `tests/`. See three failures |
| 5.2 | Implement. Check the waits in `smoke.sh` and the end-to-end tests that assume a 1 s poll |
| 5.3 | Write heartbeats every 15 s instead of on each poll (§11.3), or record why not. The fleet view treats a worker as live for 30 s, so stay well below that |
| 5.4 | Bound `closed`, `refused` and `reported`: drop an entry once its signed expiry has passed, because `verify_approval` then refuses it anyway. Test that a dropped probe cannot be armed again |
| 5.5 | Run `sync.js` before and after on the same machine. Commit the raw output |
| 5.6 | Rerun `micro.py` and `asgi_bench.py`. D-01 and D-09 changed the hot path, so the numbers in §19 describe older code |
| 5.7 | HTTP p99: a separate load machine, at least 20 runs per condition, and a confidence interval. Without that, keep saying "not established" |

**Accept when** the three polling tests and the full suite pass, the capacity table has before and after rows, and the ADR status reads "Implemented" with the interval you chose. **All met on 26 December 2026.**

---

## Phase 6: quota and real identity

**Status: built on 26 December 2026 as v0.2.6, tested locally, a real kind cluster included.** All tasks are done. Details: [FIXES-v0.2.6.md](docs/FIXES-v0.2.6.md). Three things differ from the text below:

- The query finds the probe that has to go before there is room, instead of counting. The same query then gives the wait for `Retry-After`.
- The boot id is mixed with the pod id on the server, so nothing about pods had to be stored.
- Row-level security already hides other tenants' probes from the count. The filter in the query is the second layer.

### 6.1 Tenant quota

**Contract.** At most `RL_MAX_OPEN_PROBES` pending plus active probes per tenant, 20 by default. Over the limit: 429 with `Retry-After`.

**The trap is a race.** Two proposals both count 4 and both insert. READ COMMITTED protects the updated row, and a count reads *other* rows, so take a lock first, inside the transaction that inserts:

```sql
SELECT pg_advisory_xact_lock(hashtextextended('quota:' || current_setting('rl.tenant'), 0));
SELECT count(*) FROM probe
 WHERE tenant_id = current_setting('rl.tenant')
   AND state IN ('pending', 'active') AND expires_at > now();
```

| # | Task |
| --- | --- |
| 6.1 | Add the acceptance test. See two failures. The third passes today for the wrong reason, so rerun it after the change |
| 6.2 | Add a `QuotaExceeded` exception, separate from `Conflict`, mapped to 429. Put the wait in `detail` too, because the CLI and MCP server show only the body |
| 6.3 | Count refusals in a metric, not in the audit chain |
| 6.4 | Add a limit per requester per hour. A cap alone still allows 80 proposals an hour, because pending ones expire after 15 minutes |
| 6.5 | Runbook entry: the cap is shared, so one looping agent can block its team |

### 6.2 Replace one lab shortcut

§20.2 asks for one. **Recommendation: workload identity first.** Any worker can currently speak as another worker, and the change stays inside `allow()` and the manifests.

| Option | Work | Watch for |
| --- | --- | --- |
| **A. Projected service account tokens** (recommended) | Mount a token with audience `runtimelens`. Verify it with TokenReview. Bind `boot_id` to the pod | The control plane would then need Kubernetes API access, which §17.2 says it does not have. Give it one ClusterRole that allows only `tokenreviews: create`, and amend §17.2 |
| B. OIDC for people | Map groups to roles on the server. The signing key stays separate from login | Needs an identity provider in the lab |

Keep `Principal` as the only thing handlers see. The static-token path stays for Compose, behind an explicit setting.

### 6.3 Smaller hardening

| Task | Reason |
| --- | --- |
| Restrict `service` to `^[a-z0-9][a-z0-9_-]{0,79}$` | It is formatted into a PromQL query in `slo.py` |
| Record a second evidence upload whose content differs | It is ignored silently today |

**Accept when** 20 concurrent proposals across two replicas against a limit of 5 give exactly 5 × 201 and 15 × 429, wrong-role tests exist for anything new, `test_compromised_control_plane_cannot_arm` still passes, and `SECURITY.md` is updated.

---

## Phase 7: observability that can prove the SLOs

**Goal.** Each SLI in §4 has a metric, an alert or a stated reason for having none.

**Status: built on 26 December 2026 as v0.2.7, tested locally, a real kind cluster included.** All tasks are done. Details: [FIXES-v0.2.7.md](docs/FIXES-v0.2.7.md). What differs from the text below, or was found on the way:

- **A worker now reports `armed` at once.** It used to wait for its next poll, so 7.1 would have shown about a second that nobody waited for.
- **A histogram cannot show who never answered.** `ApprovalUnanswered` was added for that, and `ProbeUnguarded` for an approval without a baseline.
- Workers that waited behind another probe are excluded from 7.1 as well, and counted.
- After a rollout `rl.py propose` could choose the old release. Found by running the smoke test right after an upgrade on kind.
- Bystander p99 has no metric, on purpose: production traffic has no version without the SDK to compare with. It needs a benchmark on a separate load machine.

| # | Task | Detail |
| --- | --- | --- |
| 7.1 | `rl_arm_seconds` histogram | Observe `now - approved_at` when a worker first reports `armed`. **Exclude** workers that started after the approval, or a rolling restart looks like slow arming. This needs `first_seen` on `worker` |
| 7.2 | `rl_evidence_seconds` histogram | Receipt time minus `captured_at`. Clocks differ between hosts, so clamp at zero and count negative values |
| 7.3 | First migration | `002_expand.sql` adds a nullable `worker.first_seen`, with `SET lock_timeout = '1s'`. Add a `schema_version` table. Old replicas must keep working |
| 7.4 | Alert on rejected syncs | `sum(rate(rl_api_requests_total{route="/v1/agent/sync",code=~"4.."}[5m])) > 0` for 5 minutes, severity ticket. The 500-state bug was invisible because alerts count only 5xx |
| 7.5 | Fix double counting | Dashboard: `sum(max by (tenant) (rl_fleet{what="n"}))`. Each replica exports the same fleet gauges |
| 7.6 | Alert if the guard is blind | Export whether the last Prometheus reading worked. A guard that is silently off is worse than none |
| 7.7 | Audit at scale | Add a verify-from-checkpoint mode. Document that an empty chain must be compared with the last `audit_anchor` line. Choose a retention period for `probe`, `permit`, `ack` and `audit` |
| 7.8 | Real screenshots | During `make demo`: one Grafana dashboard, one Tempo trace showing the span event |

**Never** put a user, subject, trace, probe or event ID in a metric label (§15).

**Accept when** `promtool check rules` passes, each new alert has been seen firing once, `EXPLAIN` still shows an index for the poll query, and the correlation test covers any new telemetry.

**Say it precisely.** These become *measured* SLIs. "Met" needs 30 days of operation.

---

## Phase 8: model evaluation

**Goal.** Decide on a default model with evidence.

**Status: tools built on 26 December 2026 as v0.2.8. The goal is not reached: no live model was called.** Details: [FIXES-v0.2.8.md](docs/FIXES-v0.2.8.md), instructions: [evals/README.md](evals/README.md).

| Task | Status | Who is next |
| --- | --- | --- |
| 8.1 harness, 8.4 gate | Tested. A planted bad challenger exits 1, a missing recording exits 2, no key is set | |
| 8.2 incidents | Designed. The [brief](evals/INCIDENT_AUTHOR_BRIEF.md) and the format checker are ready | **Another person**, not an AI: it may be the model under test |
| 8.3 record, 8.5 compare | Designed. Commands are ready | **You**, with your key |
| 8.6 shadow | The tool is Tested, the two weeks are Designed | **You**, after 8.5 |

The harness from the skill did not pass as it was. It counted a provider outage as a bad answer, could not see switching rule 3, and lacked the latency and cost that §16.4 asks for. The real run also showed that the adapter could never talk to a model without a key.

**The hypothesis language is settled, so recording can start.** Since v0.2.9 it accepts `x == None` and negative constants. Before that, one such test made a whole answer invalid. Because weakness 4 is fixed, `order.total == None` is not true when only `order` is missing. Details: [FIXES-v0.2.9.md](docs/FIXES-v0.2.9.md).

**Weaknesses found in the core, fixed in v0.2.9.** A second write-up of the core reported eight. All were reproduced on v0.2.7, where 12 of its 15 test cases fail. **Tested** since 26 December 2026, each with a test that fails without its fix: [FIXES-v0.2.9.md](docs/FIXES-v0.2.9.md). A leak of the same kind as weakness 1, in the standard library, was found on the way and is fixed in [v0.2.10](docs/FIXES-v0.2.10.md).

| # | Weakness |
| --- | --- |
| 1 | Capture can run a metaclass `__getattr__`, which is application code, on the customer's thread |
| 2 | Hashing a `Decimal` sets flags in the service's own decimal context |
| 3 | The same call rounds to the service's precision, so two different amounts can hash the same and the true cause is refuted |
| 4 | `order.total` is reported as `None` when `order` is `None`. That can support a wrong cause |
| 5 | A card number stored as a float, or as a `Decimal` with cents, is not withheld |
| 6 | Hashes include the type, so 5 and `Decimal("5.00")` differ |
| 7 | Two functions with equal code in two files count as one target |
| 8 | One event asked for twice at the same moment gives a 500 |

| # | Task | Detail |
| --- | --- | --- |
| 8.1 | Add the harness | Copy `diagnosis/model_eval.py` and `tests/test_model_eval.py` from the eval skill. Done, with the changes above |
| 8.2 | **Held-out incidents** | At least 30 in `evals/heldout/`, a third unanswerable, each with look-alikes. **Written by someone who has not read the prompt** |
| 8.3 | Record | Three runs per model. It costs money, so read a few recordings and scan them for secrets before committing |
| 8.4 | Gate | Replay recordings in CI without an API key. A missing recording is a failure |
| 8.5 | Compare | Control `gpt-5.4-mini`, challenger `gpt-6-luna`. Recheck prices and deprecations on that day |
| 8.6 | Shadow | Log the model's hypotheses next to the rule pack for two weeks. Watch the fallback rate |

**Switching rule.** The challenger wins only if it names no more wrong causes, resolves at least as many cases, never needs a field outside the policy, and asks for no higher median exposure.

D-06 raised the bar: a model that writes `1 == 1` now fails validation and falls back to the rules.

**Accept when** the comparison table shows counts for both models, CI passes without a key, and a planted bad challenger exits non-zero.

---

## Phase 9: release, replay and interview readiness

| # | Task | Done when |
| --- | --- | --- |
| 9.1 | **Make the repository public** | After the secret scan from Phase 0, over the full history. Your decision, and hard to reverse. The badge is worth little while it is private |
| 9.2 | Rebuild the replay for v0.2 | Three customers, one log line, three causes. Synthetic data only |
| 9.3 | Host it on GitHub Pages | §17.5: free and enough. EC2 only if you want to show digest-pinned rollback. **Never expose a live control plane, probe endpoint or Grafana** |
| 9.4 | Two-minute recording of `make demo` | Linked in the README |
| 9.5 | README | Passes the checklist in the platform skill. Someone else runs the demo from it alone |
| 9.6 | `docs/EVIDENCE.md` | Dated, with raw files and an honest "Not run" section |
| 9.7 | Clear the name | Trademark, PyPI and GitHub, before publishing a package |
| 9.8 | Interview preparation | §21, plus three mock interviews. Use the new stories below |

**New material for "what was the hardest bug?"** Reproduce it yourself first, then tell it:

- *The safety check was the outage.* The secret scan that protects customers could freeze them for 2.6 s, because it ran before the length check.
- *My SLO could not see a crash.* The middleware counted only the responses it saw, and an exception is not a response.
- *The kill switch stopped the wrong half.* It disarmed probes and kept sending what they had already captured.

**Accept when** §20.3 has no open row and every résumé line traces to a test or a file.

---

## 7. Test strategy

| Layer | Proves | Where it runs |
| --- | --- | --- |
| Unit | Capture safety, signatures, planner logic | All Pythons, every push |
| Concurrency | 100 claims for 3 slots; 500 overlapping requests; quota race | All Pythons, real PostgreSQL |
| Process | Outage, hang, hostile server, canary, attach, MCP | All Pythons; attach on 3.14 |
| Telemetry | One trace ID in four systems; SLO guard | 3.14, `telemetry` job |
| System | `smoke.sh`, the same script in Compose and kind | After `test` |
| Quality gate | No wrong cause in 200 cases; model replay | Every push |
| Performance | Overhead and capacity | By hand, raw output committed |

**Rules.** Connect as `rl_app`, never as a superuser, when testing isolation. Release threads with a barrier. Wait for a condition instead of sleeping. Check the customer's result in every failure test. See each new test fail once.

**Traceability for the top requirements**

| Requirement (§4) | Guarded by |
| --- | --- |
| Never change a customer's result | `test_capture_failure_never_reaches_the_request`, D-01 tests, drill 4.1 |
| Never capture outside the signed scope | `test_policy_is_a_ceiling`, `test_no_cross_user_capture_with_overlapping_requests`, `test_compromised_control_plane_cannot_arm`, D-05 tests |
| Small, measured overhead | `benchmarks/`, `test_overhead_breaker`, D-09 test |
| Fail closed | `test_control_plane_outage`, `test_fails_closed_without_a_database`, D-04 test |
| Deliver evidence quickly | Phase 7 histograms |

---

## 8. Risks

| Risk | Likelihood | Effect | Response |
| --- | --- | --- | --- |
| kind needs changes on its first run | High | Phase 2 takes longer | Manifests have never run. Compose passing removes image and config problems first |
| You cannot defend code you did not write | High | Fails the interview | Phase 3 comes before the résumé |
| The fingerprint change surprises someone | Medium | Pending probes stop matching | Release note, and propose again after the upgrade |
| Held-out incidents leak into the prompt | Medium | A meaningless score | Different author; retire any case you tune on |
| Overhead numbers are quoted from old code | Medium | A wrong claim | Rerun in 5.6 before quoting |
| A secret enters Git history | Low | Rotate keys, rewrite history | Phase 0.1 first; scan before going public |
| Scope grows (UI, Django, Helm) | Medium | Nothing finishes | §4 "Out of scope" stands until Phase 9 is done |

---

## 9. Decisions

| # | Decision | Status |
| --- | --- | --- |
| 1 | PostgreSQL 18, and no cache or broker | Settled in §8 and §9. Reopen only at the measured trigger |
| 2 | Escrow before disclosure, signed approvals, no approve tool | Settled |
| 3 | Default model | **Open, yours.** §16.1 recommends trying `gpt-6-luna` first and comparing it with `gpt-5.4-mini`. Until Phase 8 has data, `gpt-5.4-mini` stays the control and nothing switches. The tools for the comparison are ready since v0.2.8 |
| 4 | Idle poll interval, 4 s or 5 s | **4 s**, as recommended. See [ADR-001](docs/ADR-001-adaptive-polling.md) |
| 5 | First lab shortcut to remove | **Workload identity**, as recommended. Built in v0.2.6 |
| 6 | When to make the repository public | **Settled.** Public since 25 December 2026. The whole history, zips included, was scanned: no keys or tokens |
| 7 | Archive Rev 1 and the zips, or delete them | Recommended: archive. They show how the design changed |
| 8 | How long to keep history | **Open, yours.** Suggested: 90 days for probes, permits and answers, one year for the audit chain. Nothing is deleted until the owner runs `trim_history` |
| 9 | `x == None` and negative constants in hypotheses | **Settled on 27 December 2026: both are accepted,** `None` only next to `==` or `!=`. See [FIXES-v0.2.9.md](docs/FIXES-v0.2.9.md) |

None of these blocks Phases 0 to 2.

---

## 10. Proposed Rev 2 amendments

Rev 2 has **not** been edited. These lines are out of date or contradicted by a test. Apply them once you agree, with the phase named.

| § | Now says | Change to | After |
| --- | --- | --- | --- |
| 1, 18, 19, 20.3 | Compose is Written, checked for valid config only | Base profile ran on 25 December 2026: built, healthy, demo passed | Phase 2 |
| 2 (row 11), 6.4 | The fingerprint covers bytecode, constants and names | Also nested functions, constant order and line layout, from v0.2.2 (D-05). The `policy.py` comment "a changed body never matches" is only true from then on | Phase 1 |
| 6.5 | `Decimal` comes out as a scalar | It comes out as `{"decimal": "..."}`. Add the new `withheld` reasons | Phase 1 |
| 7.3 | The evaluator accepts only names, constants, `+ - *`, comparisons and `and`/`or` | Also a negative number, and `None` next to `==` or `!=` | v0.2.9 |
| 6.5, 21 | Attributes are read with `inspect.getattr_static` | With our own lookup, because `getattr_static` can run a metaclass | v0.2.10 |
| 6.5 | Nothing about gaps in a path, or about hashes of numbers | A path through `None` is `not_present`. Equal numbers have equal hashes, whatever their type | v0.2.9 |
| 6.8 | SDK is under 800 lines | About 830 lines after hardening | Phase 1 |
| 4, 15 | Arm and evidence latency are targets without a metric | Measured by `rl_arm_seconds` and `rl_evidence_seconds`, with alerts. Not "met" | Phase 7 |
| 8.4 | One schema file | Numbered migrations next to `schema.sql`, and `/readyz` refuses an older schema | Phase 7 |
| 8, 14 | History is kept without a limit | The owner may trim it. The service cannot. An empty audit chain proves nothing without a checkpoint | Phase 7 |
| 7.2 | No 429 | Quota response, and 409 for a second upload with other content. `service` accepts lower case letters, digits, `-` and `_` only | Phase 6 |
| 14 | One shared workload token | Pod tokens in Kubernetes. The shared token is left for the Compose lab, behind `RL_WORKLOAD_AUTH=static` | Phase 6 |
| 13.1 | Four rows "not separately tested" | Tested | Phase 4 |
| 13.1 | Retry storm: exponential backoff to half the lease, ± 20% jitter | Add: while the lease still runs, it also tries before the end, then at the normal pace (D-17) | Phase 4 |
| 13.1, 14 | Kill switch | It stops disclosure too. A request already sent cannot be recalled | Phase 1 |
| 4, 11.2 | Poll interval is 1 s ± 20%. ADR-001 is Designed, with 5 s when idle | 4 s when idle, 1 s when busy. Implemented, see `docs/ADR-001-adaptive-polling.md` | Phase 5 |
| 11.3 | Heartbeats every 15 s are planned for 2,000 workers | Every 15 s, or when a counter or target changes, from v0.2.5 | Phase 5 |
| 17.2 | No Kubernetes API access | One exception: the control plane may create TokenReviews, nothing else | Phase 6 |
| 22 | No tenant quota | 20 open probes per tenant, 30 proposals per requester and hour | Phase 6 |
| 17.1, 17.3 | Compose and the pipeline are Written, never run | Tested | Phase 2 |
| 16.4, 16.5 | The model evaluation and shadow mode are described only | Tools Tested with a stand-in model, see `evals/README.md`. No result for any real model yet | Phase 8 |
| 17.2 | No Prometheus in Kubernetes | `deploy/k8s-observe`, and the release is the image id | Phase 2 |
| 18 | psycopg 3.3.10 current; 3.14.11, Grafana and kind not run | 3.3.11 available; all three ran | Phase 2 |
| 19 | 66 tests | 107 passed and 2 skipped on 3.14 | Phase 1 |
| 21.4, question 33 | Three bugs | Add the ones you reproduce | Phase 9 |

---

## 11. Definition of done

**For every pull request**

- [ ] The matching skill was loaded and the review questions in 4.3 were answered.
- [ ] A test fails without the change.
- [ ] `python -m pytest` and `python -m diagnosis.evals` pass, and CI is green.
- [ ] Documents and status words match reality. New numbers link to a raw file.

**For the project**

- [ ] A stranger goes from clone to demo with the README alone.
- [ ] CI is green on three Pythons, telemetry, Compose and kind, with no unexplained skip.
- [ ] §13.1 has a test for every row, and every P0 and P1 in section 3.2 is closed.
- [ ] Adaptive polling, the quota and one real identity are in, with evidence.
- [ ] You rebuilt the core yourself and passed three mock interviews.
- [ ] Nothing claims "production", "zero overhead" or "better than Datadog".

---

## Appendix A: how the audit was run

| Step | Detail |
| --- | --- |
| Place | Docker 29.9.0 and Compose 5.6.0 in WSL2 (`Ubuntu-D`), 25 December 2026. Rev 2 pins Compose 5.8.1 |
| Tree | v0.2 zip with the v0.2.1 zip copied over it |
| Database | `postgres:18.7`, one database per parallel test group, schema from `control_plane/schema.sql` |
| Attach | Container given `SYS_PTRACE` |
| D-01 timing | One call per size, single run. Treat it as an order of magnitude, not a benchmark |
| Clean-up | All audit containers, volumes and built images were removed. The two pulled base images remain |

To repeat the defect check, copy `tests/test_regressions_v022.py` onto v0.2.1 and run it with the two DSNs set. On CPython 3.14, expect 25 failures and 3 passes.

## Appendix B: Rev 2 coverage

| Rev 2 section | Here |
| --- | --- |
| 1 to 3, verdict and market | Unchanged. Status updated in section 2 |
| 4, requirements and SLOs | 4.3, 7, Phase 7 |
| 5 and 6, design | 5, Phases 1 and 3 |
| 7, API and MCP | Phases 1 and 6 |
| 8, database | Phases 3, 6 and 7 |
| 9, cache and messaging | Decision 1 |
| 10, consistency | Phases 4 and 5 |
| 11, scaling | Phase 5 |
| 12, patterns | Unchanged |
| 13, resilience | Phase 4 |
| 14, security | Phases 1 and 6 |
| 15, observability | Phase 7 |
| 16, AI and MLOps | Phase 8 |
| 17 and 18, delivery and versions | Phases 0, 2 and 9 |
| 19, evidence | 2.2, tasks 5.5 to 5.7 |
| 20, roadmap | 6 |
| 21, interview | Phases 3 and 9 |
| 22, limits | 3.3, Phases 6 and 7. Django and `PY_UNWIND` stay stretch goals |
