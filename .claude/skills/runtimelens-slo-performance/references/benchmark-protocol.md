# Benchmark protocol

## Before

1. Write the question and the smallest difference that would change a decision.
2. Estimate noise first: run the *same* condition twice as if it were two. If those differ by 5%, this setup cannot detect 3%.
3. Fix the machine, Python build, worker count and CPU pinning. Record them.
4. Include a true baseline with the SDK not imported, not just disabled.

## During

- **Randomise the order** of conditions. Run in blocks, not all of A then all of B, or warm-up and neighbours look like an effect.
- **Fresh process per sample.** Specialisation, caches and heap layout carry over otherwise.
- Pin the load generator and the server to different cores (`taskset`). Repeat once unpinned, because pinning can hide cross-core costs. It did here.
- Keep errors out: checks must pass and `dropped_iterations` must be 0, or latency describes a different load.
- Confirm the condition was real. For "armed", assert the probe is active with `allocated == 0` at the end.
- Do not edit the code while a benchmark runs. Each block starts a new process and would pick up the change.

## After

- Report median and spread, never the best run. Publish every run, including those that disagree.
- Do not stop as soon as the numbers look good. Decide the run count first.
- If microbenchmark and request-level results disagree, both may be right. Find the missing cost.

## Commands

```bash
python benchmarks/micro.py                              # about 30 s
taskset -c 0 python benchmarks/asgi_bench.py            # several minutes, one core
python benchmarks/asgi_bench.py                         # again, all cores
RL_TEST_OWNER_DSN=... RL_TEST_APP_DSN=... K6=k6 python benchmarks/http_bench.py
k6 run -e URL=http://127.0.0.1:8080 -e TOKEN=... -e STAGES='[{"target":400,"duration":"15s"}]' benchmarks/sync.js
```

Run them from the repository root with `PYTHONPATH=.`.

## Finding a hidden cost by ablation

This is how the thread cost was found. Copy the method.

1. Reproduce the difference in the quietest setup you have.
2. List every part the SDK adds: imports, monitoring registration, middleware, agent thread, watchdog.
3. Measure the baseline plus **one** part at a time, each in a fresh process, in random order, at least seven times.
4. When a part shows a cost, reduce it to the smallest reproduction. Here: a bare thread waiting on a queue with a 0.25 s timeout.
5. Change the environment to test the explanation. Pinning to one core removed nearly all of the cost, so it was a cross-core effect.
6. Say what remains unexplained. The exact mechanism here is still unproven.

| Part added | CPU µs per request |
| --- | ---: |
| None | 169 |
| Bare thread, 0.25 s queue timeout | 178 |
| Full agent, before the fix | 189 |
| Full agent, pinned to one core | 170 (baseline there: 168) |

These come from an investigation run and are not in `benchmarks/results/`. Treat them as an illustration of the method.

## Settling the HTTP question

Needs a separate load machine, at least 20 runs per condition, a longer duration, and a confidence interval for the difference in p99. Until then the honest answer is "not established".
