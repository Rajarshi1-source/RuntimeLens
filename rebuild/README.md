# Rebuild the core

Phase 3 of the [detailed plan](../RuntimeLens_Detailed_Implementation_Plan.md). The code already works. The aim is that **you** can write `engine.py`, `capture.py`, `spec.py`, `grant_slot` and the quota check from a blank file and defend every line. If you cannot, leave that part off your résumé (Rev 2, section 20.2).

**Rule for Claude and other assistants:** on a `rebuild/*` branch, do not write or paste any part of the answer. Ask questions, explain a concept with a different example, point at the failing assertion, and review finished code.

## Set up once

Use WSL2 with a clone on the Linux filesystem. On Ubuntu, `sudo apt install python3-venv` first if `venv` is missing.

```bash
python3 -m venv .venv && source .venv/bin/activate
pip install -r requirements-dev.txt
docker run -d --name rl-rebuild-pg -p 127.0.0.1:55432:5432 -e POSTGRES_HOST_AUTH_METHOD=trust postgres:18.7
export RL_TEST_OWNER_DSN=postgresql://postgres@127.0.0.1:55432/postgres
export RL_TEST_APP_DSN=postgresql://rl_app@127.0.0.1:55432/postgres
git switch -c rebuild/core
```

That database accepts any login. Keep it on loopback and use it for nothing else. The workbench creates a fresh database in it for every run.

## One step at a time

```bash
python -m rebuild                # where you are
python -m rebuild start 3.1      # blanks the step's functions, and sets up the starter kit test
python -m rebuild check 3.1      # your version against the original tests
git add -A && git commit         # commit it while it passes
python -m rebuild broken 3.1     # after you break it on purpose: saves the failing run
git restore runtimelens/engine.py
```

1. Type the small version from [the starter kit](../.claude/skills/RuntimeLens_starter_code.md) and run it.
2. Close the kit. Write the real functions.
3. Pass `check`. It refuses the original code, and notes any test you changed.
4. **Before** you break it, write down what you expect to happen. Then break it and compare.
5. Answer the questions aloud, without notes. If you get stuck, that is the next thing to study.

Stuck for more than 30 minutes? Read one failing assertion and its test, not the answer. When you pass, compare your version with `git diff origin/main -- <file>`: every difference is either a bug, a choice you can defend, or something you missed.

## Steps

| Step | You write | Break it | Questions |
| --- | --- | --- | --- |
| 3.1 | Arming and the event callbacks in `engine.py` | Hook `PY_RETURN` for a raise probe | Why did v0.1 capture nothing? When does a LINE event fire, before or after its line? What does returning `DISABLE` change for the next probe? |
| 3.2 | `enter`, `exit`, `_observe` and the breaker | Remove the `ContextVar` check | Why do strangers leak although the gate works? Read your failing run closely: did a stranger's value really get out? If not, what stopped it, and would you rely on that? |
| 3.3 | `capture.py` | a: read with `getattr`. b: scan for secrets before checking the length | Why is reading an attribute dangerous? Why does the order of checks matter? Why is "withheld" better than leaving the field out? |
| 3.4 | Hashing, signing and verifying in `spec.py` | Let the server change `hit_cap` | Which attack do role checks miss? Why must both sides serialise in exactly the same way? What can a hostile server still do? |
| 3.5 | `grant_slot` in `schema.sql` | `SELECT`, then `UPDATE` | Why is READ COMMITTED enough here, and not for a quota? What if the same event is asked for twice at the same moment? What does the second transaction see after it stops waiting? With the guard gone, what still holds the cap at three, and why is that not good enough? |
| 3.6 | `_commit` in `agent.py` | Raise after the slot was granted | Why is a burned slot never returned? Why must a retry reuse the event id? What else has to happen between two slow attempts? What does the customer notice? |
| 3.7 | `_pace` and `_sync_if_due` in `agent.py` | Go idle as soon as nothing is armed | Which three things make a worker busy? What goes wrong if you forget the second? If you forget the third, which line still covers for it, and when does it not? Why is the pace worked out after the poll and not before? Why is the wait capped at half the lease, and why is that still not enough? What did polling less often cost? |
| 3.8 | `_check_quota` in `store.py` | Remove the lock | Why does the row lock that protects a slot not protect a count? Why does the lock have to outlive the function that takes it? Why count by `expires_at` and not only by `state`? Which row says when to come back? |

3.4, 3.5, 3.6 and 3.8 need PostgreSQL. 3.7 and 3.8 have no starter kit part: write 3.7 from ADR-001 in Rev 2, section 11.2, and 3.8 from the contract in Phase 6, section 6.1 of the detailed plan.

## Then from a blank file

`python -m rebuild start engine`, then `capture` and `spec`. This empties the whole file and leaves only the names that other code uses. Allow a day for `engine`. Finish with:

```bash
python -m rebuild check all
```

## Done when

- [ ] `check all` passes, so `rebuild/runs/all-passed.txt` exists.
- [ ] All nine `*-broken.txt` files are saved, and you can explain each one.
- [ ] You can draw 3.2 and 3.5 on a whiteboard without notes, with someone asking "what if" questions.

Your branch does not have to be merged. The proof is that you can do it, and the saved runs.
