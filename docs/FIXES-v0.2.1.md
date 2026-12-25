# RuntimeLens v0.2.1 fixes

Complete files. Copy them over the same paths in v0.2, then run `python -m pytest`.

| File | Change |
| --- | --- |
| `runtimelens/agent.py` | Sends only probe states that changed since the last accepted sync, 200 at most |
| `control_plane/store.py` | Verifies the audit chain in one statement; a missing head row counts as damage |
| `runtimelens/capture.py`, `diagnosis/planner.py`, `control_plane/app.py` | `Decimal` travels as `{"decimal": "500.00"}` and is compared as a number. Text is never ordered |
| `tests/test_capture_and_spec.py` | One assertion updated for the new shape |
| `tests/test_regressions_v021.py` | New. 12 of its 15 tests fail on v0.2 |

**Deploy the control plane before the workers.** An older control plane rejects the new decimal shape and that snapshot is destroyed. Workers load the agent fix only when they restart.

Tested on 24 December 2026: full suite 80 passed, 1 skipped (the log and trace correlation test, which needs Loki and Tempo running) on CPython 3.14.6. On 3.13 and 3.12 the regression, capture, diagnosis and engine tests pass.
