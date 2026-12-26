"""Phase 3 workbench: you rebuild the core, this blanks it, judges it with the original tests and keeps the proof.

    python -m rebuild                 where you are
    python -m rebuild start 3.1       blank the functions of a step, on a rebuild/* branch
    python -m rebuild check 3.1       run the original tests on your version
    python -m rebuild broken 3.1      save a failing run, after you broke your version on purpose

See rebuild/README.md for the order of work and the questions.
"""
import ast
import contextlib
import datetime
import os
import pathlib
import platform
import re
import secrets
import subprocess
import sys

ROOT = pathlib.Path(__file__).resolve().parent.parent
RUNS = ROOT / "rebuild" / "runs"
KIT = ROOT / ".claude/skills/RuntimeLens_starter_code.md"
ENGINE, CAPTURE, STORE, E2E = (f"tests/test_{n}.py" for n in ("engine", "capture_and_spec", "control_plane", "end_to_end"))
V021, V022, DRILLS, POLLING, QUOTA = (f"tests/test_{n}.py" for n in (
    "regressions_v021", "regressions_v022", "failure_drills", "adaptive_polling", "tenant_quota"))

# names: what `start` blanks. None means the whole file. kit: the part to type first.
STEPS = {
    "3.1": dict(file="runtimelens/engine.py", kit=1, names=["Engine.start", "Engine.arm", "Engine.disarm", "Engine._switch",
                "Engine._on_line", "Engine._on_return", "_raise_lines"], tests=[
                    f"{ENGINE}::{t}" for t in ("test_captures_locals_at_the_raise", "test_return_and_line_events",
                    "test_policy_is_a_ceiling", "test_a_line_disabled_by_one_probe_works_for_the_next",
                    "test_never_imports_a_module_to_find_a_target", "test_equal_code_in_two_files_is_two_targets")]),
    "3.2": dict(file="runtimelens/engine.py", kit=2, names=["Engine._index", "Engine.enter", "Engine.exit", "Engine._observe",
                "Engine._charge", "Engine.sweep"], tests=[ENGINE]),
    "3.3": dict(file="runtimelens/capture.py", kit=3, names=["_step", "read", "minimise", "snapshot"], tests=[
                    CAPTURE, f"{V022}::test_d01_huge_string_does_not_stall_the_request", f"{V022}::test_d01b_huge_string_hash",
                    f"{V022}::test_d08_one_unreadable_field_does_not_lose_the_rest"]),
    "3.4": dict(file="runtimelens/spec.py", kit=4, names=["canonical", "spec_hash", "sign_approval", "verify_approval"],
                tests=[CAPTURE, f"{E2E}::test_compromised_control_plane_cannot_arm"], db=True),
    "3.5": dict(file="control_plane/schema.sql", kit=5, names=["grant_slot"], tests=[STORE], db=True),
    "3.6": dict(file="runtimelens/agent.py", kit=6, names=["Agent._commit"], db=True, tests=[
                    f"{E2E}::test_one_user_across_a_fleet", f"{E2E}::test_first_occurrence_is_captured_on_any_worker",
                    f"{V022}::test_d04_kill_switch_stops_disclosure", f"{V022}::test_d04b_kill_switch_between_permit_and_upload",
                    f"{DRILLS}::test_worker_killed_after_a_grant_burns_the_slot", f"{DRILLS}::test_hung_uploads_do_not_starve_sync"]),
    "3.7": dict(file="runtimelens/agent.py", names=["Agent._pace", "Agent._sync_if_due"], tests=[
                    f"{POLLING}::{t}" for t in ("test_slow_when_idle_fast_when_armed_slow_again", "test_a_waiting_probe_is_not_idle",
                    "test_idle_interval_never_outlasts_the_lease", "test_an_idle_fleet_polls_four_times_less_and_arms_inside_the_slo",
                    "test_a_finished_probe_is_reported_at_the_fast_pace")] + [
                    "tests/test_slo_metrics.py::test_a_worker_says_armed_at_once"] + [
                    f"{DRILLS}::{t}" for t in ("test_a_fleet_returns_spread_out_and_inside_its_lease",
                    "test_backoff_stays_long_once_the_lease_is_gone", "test_hung_uploads_do_not_starve_sync")]),
    "3.8": dict(file="control_plane/store.py", names=["Store._check_quota"], tests=[QUOTA], db=True),
    "engine": dict(file="runtimelens/engine.py", names=None, tests=[ENGINE], hide="Probe",
                   note="A test replaces runtimelens.engine.snapshot, so import snapshot from .capture by name."),
    "capture": dict(file="runtimelens/capture.py", names=None, tests=[CAPTURE, V022], db=True),
    "spec": dict(file="runtimelens/spec.py", names=None, tests=[CAPTURE, STORE], db=True),
    "all": dict(file=None, names=[], tests=[ENGINE, CAPTURE, STORE, V021, V022, POLLING, QUOTA], db=True),
}
# What to break, the test that must notice, and one that must still pass: a syntax error is not a finding.
BREAKS = {
    "3.1": ("hook PY_RETURN for a raise probe", f"{ENGINE}::test_captures_locals_at_the_raise", f"{ENGINE}::test_return_and_line_events"),
    "3.2": ("remove the ContextVar check", f"{ENGINE}::test_no_cross_user_capture_with_overlapping_requests",
            f"{ENGINE}::test_entry_gating_leaves_bystanders_uninstrumented"),
    "3.3a": ("read with getattr", f"{CAPTURE}::test_never_runs_application_code", f"{CAPTURE}::test_reads_plain_data"),
    "3.3b": ("scan for secrets before checking the length", f"{V022}::test_d01_huge_string_does_not_stall_the_request",
             f"{CAPTURE}::test_reads_plain_data"),
    "3.4": ("let the server change hit_cap", f"{CAPTURE}::test_signature_binds_every_field_of_the_scope",
            f"{CAPTURE}::test_wrong_people_cannot_approve"),
    "3.5": ("SELECT, then UPDATE", f"{STORE}::test_100_workers_race_for_3_slots", f"{STORE}::test_evidence_needs_a_matching_permit"),
    "3.6": ("raise after the slot was granted", f"{E2E}::test_first_occurrence_is_captured_on_any_worker",
            f"{E2E}::test_revoke_and_kill_switch"),
    # Not the test for a finished probe: since v0.2.7 REPORT_S covers for that part of the pace, so it stays green.
    "3.7": ("go idle as soon as nothing is armed", f"{POLLING}::test_a_waiting_probe_is_not_idle",
            f"{POLLING}::test_idle_interval_never_outlasts_the_lease"),
    "3.8": ("remove the lock", f"{QUOTA}::test_a_second_proposal_waits_until_the_first_is_committed",
            f"{QUOTA}::test_finished_probes_free_the_quota"),
}


def git(*args) -> str:
    return subprocess.run(["git", *args], cwd=ROOT, capture_output=True, text=True, encoding="utf-8", check=True).stdout.strip()


def base() -> str:
    return git("merge-base", "HEAD", "origin/main" if git("branch", "-r", "--list", "origin/main") else "main")


def original(file: str) -> str:
    return git("show", f"{base()}:{file}") + "\n"


# -- finding and blanking functions --------------------------------------------------------------
def functions(text: str) -> dict:
    found = {}
    for node in ast.parse(text).body:
        if isinstance(node, ast.FunctionDef):
            found[node.name] = node
        elif isinstance(node, ast.ClassDef):
            found |= {f"{node.name}.{n.name}": n for n in node.body if isinstance(n, ast.FunctionDef)}
    return found


SLOT = re.compile(r"(?:^--[^\n]*\n)*^(CREATE FUNCTION grant_slot\([^\n]*\n)(.*?)^END \$\$;\n", re.S | re.M)


def blank(text: str, names: list, step: str) -> str:
    """Keep the signature and docstring, drop the body. Comments that give the answer away go too."""
    if names == ["grant_slot"]:
        return SLOT.sub(lambda m: f"{m[1]}BEGIN\n  RAISE EXCEPTION 'rebuild {step}';\nEND $$;\n", text, count=1)
    lines, found = text.splitlines(), functions(text)
    for node in sorted((found[n] for n in names), key=lambda n: -n.lineno):
        first = node.body[0]
        docstring = isinstance(first, ast.Expr) and isinstance(first.value, ast.Constant) and len(node.body) > 1
        start = first.end_lineno if docstring else first.lineno - 1
        lines[start:node.end_lineno] = [" " * first.col_offset + f'raise NotImplementedError("rebuild {step}")']
    return "\n".join(lines) + "\n"


def signature(node) -> str:
    return f"{node.name}({ast.unparse(node.args)})" + (f" -> {ast.unparse(node.returns)}" if node.returns else "")


def contract(text: str, step: str) -> str:
    """For the whole-file round: what the rest of the code expects, and nothing else."""
    out, constants = [f'"""Rebuild of {STEPS[step]["file"]}. The rest of the code expects:', ""], []
    for node in ast.parse(text).body:
        if isinstance(node, ast.FunctionDef) and not node.name.startswith("_"):
            out.append(signature(node))
        elif isinstance(node, ast.ClassDef) and node.name != STEPS[step].get("hide"):
            out.append(f"class {node.name}")
            for part in node.body:
                if isinstance(part, ast.FunctionDef) and (not part.name.startswith("_") or part.name == "__init__"):
                    out.append("    " + signature(part))
                elif isinstance(part, ast.Assign):
                    out.append(f"    {ast.unparse(part)}")
            kept = {t.attr for t in ast.walk(node) if isinstance(t, ast.Attribute) and isinstance(t.ctx, ast.Store)
                    and ast.unparse(t.value) == "self" and not t.attr.startswith("_")}
            out.append(f"    attributes: {', '.join(sorted(kept))}")
        elif isinstance(node, ast.Assign) and ast.unparse(node.targets[0]).isupper() and not ast.unparse(node).startswith("_"):
            constants.append(ast.unparse(node))
    note = STEPS[step].get("note")
    return "\n".join(out + (["", note] if note else []) + ['"""', *constants]) + "\n"


def untouched(step: str) -> bool:
    """True while the step still holds the original code, so a restored file cannot pass as a rebuild."""
    info = STEPS[step]
    now, was = (ROOT / info["file"]).read_text(encoding="utf-8"), original(info["file"])
    if info["names"] is None:
        return ast.dump(ast.parse(now)) == ast.dump(ast.parse(was))
    if info["names"] == ["grant_slot"]:
        body = lambda text: (m := SLOT.search(text)) and re.sub(r"\s+", " ", m[2])
        return body(now) == body(was)
    mine, theirs = functions(now), functions(was)
    return all(n in mine and n in theirs and ast.dump(mine[n]) == ast.dump(theirs[n]) for n in info["names"])


# -- running the tests ---------------------------------------------------------------------------
@contextlib.contextmanager
def database(needed: bool):
    """A throwaway database with your schema.sql, so a changed grant_slot is always the one under test."""
    if not needed:                                     # an empty DSN stops the fixtures from using yours
        yield {"RL_TEST_OWNER_DSN": "", "RL_TEST_APP_DSN": ""}
        return
    import psycopg
    from psycopg.conninfo import make_conninfo
    dsns = {k: os.getenv(k) for k in ("RL_TEST_OWNER_DSN", "RL_TEST_APP_DSN")}
    if not all(dsns.values()):
        sys.exit("This step needs PostgreSQL. Set RL_TEST_OWNER_DSN and RL_TEST_APP_DSN, see rebuild/README.md.")
    name = "rebuild_" + secrets.token_hex(4)
    with psycopg.connect(dsns["RL_TEST_OWNER_DSN"], autocommit=True) as server:
        server.execute(f"CREATE DATABASE {name}")
        try:
            here = {k: make_conninfo(v, dbname=name) for k, v in dsns.items()}
            try:
                with psycopg.connect(here["RL_TEST_OWNER_DSN"], autocommit=True) as conn:
                    conn.execute((ROOT / "control_plane/schema.sql").read_text(encoding="utf-8"))
            except psycopg.Error as error:
                sys.exit(f"control_plane/schema.sql does not load: {error}")
            yield here | {"KIT_DSN": here["RL_TEST_OWNER_DSN"]}
        finally:
            server.execute(f"DROP DATABASE {name} WITH (FORCE)")


def pytest(tests: list, env: dict):
    command = [sys.executable, "-m", "pytest", "-q", "-rfE", "--tb=short", *tests]
    done = subprocess.run(command, cwd=ROOT, env={**os.environ, "RL_NO_SKIPS": "1", **env}, text=True, encoding="utf-8",
                          stdout=subprocess.PIPE, stderr=subprocess.STDOUT)
    return done.returncode, done.stdout


def save(name: str, title: str, diff: str, output: str):
    RUNS.mkdir(exist_ok=True)
    head = [title, f"{datetime.date.today()}, commit {git('rev-parse', '--short', 'HEAD')}, Python {platform.python_version()}"]
    (RUNS / name).write_text("\n".join([*head, "", diff, "", output]), encoding="utf-8", newline="\n")
    print(f"Saved rebuild/runs/{name}")


# -- commands ------------------------------------------------------------------------------------
def start(step: str):
    info = STEPS[step]
    if not info["file"]:
        sys.exit("Nothing to blank for 'all'. Use: python -m rebuild check all")
    if not git("branch", "--show-current").startswith("rebuild/"):
        sys.exit("Work on your own branch: git switch -c rebuild/core")
    if git("status", "--porcelain", "--", info["file"]):
        sys.exit(f"{info['file']} has uncommitted changes. Commit them first, or this would overwrite your work.")
    path = ROOT / info["file"]
    text = path.read_text(encoding="utf-8")
    path.write_text(contract(text, step) if info["names"] is None else blank(text, info["names"], step), encoding="utf-8", newline="\n")
    if part := info.get("kit"):
        source = re.search(rf"```python\n# file: (kit/test_part{part}\.py)\n(.*?)```", KIT.read_text(encoding="utf-8"), re.S)
        (ROOT / "kit").mkdir(exist_ok=True)
        if not (ROOT / source[1]).exists():
            (ROOT / source[1]).write_text(source[2], encoding="utf-8", newline="\n")
        module = re.search(r"^from (part\w+) import", source[2], re.M)[1]
        print(f"First type kit/{module}.py from the starter kit, part {part}. Its test is ready in {source[1]}.")
    print(f"Blanked in {info['file']}: {', '.join(info['names'] or ['the whole file'])}")
    print(f"Write it, then: python -m rebuild check {step}")


def check(step: str):
    info = STEPS[step]
    originals = [s for s in STEPS if s[0].isdigit() and untouched(s)] if step == "all" else [step] * untouched(step)
    if originals:
        sys.exit(f"Still the original code in: {', '.join(originals)}. Run: python -m rebuild start {originals[0]}")
    changed = git("diff", "--name-only", "--diff-filter=MD", base(), "--", "tests")
    kit = [f"kit/test_part{info['kit']}.py"] if "kit" in info else []
    with database(info.get("db", False)) as env:
        code, output = pytest(kit + info["tests"], env)
    print(output)
    if code:
        sys.exit(f"Not there yet: {step}")
    note = f"Changed tests: {changed}" if changed else "Tests unchanged since main"
    save(f"{step}-passed.txt", f"Step {step}: my version passes", note, output.strip().splitlines()[-1])


def broken(name: str):
    what, must_fail, must_pass = BREAKS[name]
    step = STEPS[name.rstrip("ab")]
    diff = git("diff", "HEAD", "--", step["file"])
    if not diff:
        sys.exit(f"Nothing is broken. Commit your passing version, then {what} in {step['file']}.")
    with database(step.get("db", False)) as env:
        fails, output = pytest([must_fail], env)
        still, other = pytest([must_pass], env)
    print(output)
    if still:
        sys.exit(f"{must_pass} fails as well, so this is not the break we want. Look for a typo:\n{other}")
    if fails != 1 or "\nFAILED " not in output:
        sys.exit(f"{must_fail} still passes. Does your change really {what}?")
    save(f"{name}-broken.txt", f"Break {name}: {what}", diff, output)
    print(f"Say why it failed before you undo it: git restore {step['file']}")


def status():
    for step in STEPS:
        breaks = [b for b in BREAKS if b.rstrip("ab") == step]
        mark = lambda name: "saved" if (RUNS / name).exists() else "open"
        state = "" if step == "all" else "original" if untouched(step) else "yours or in progress"
        print(f"{step:8} passed: {mark(step + '-passed.txt'):6}", *(f"break {b}: {mark(b + '-broken.txt'):6}" for b in breaks), state)


def main(args):
    commands = {"start": (start, STEPS), "check": (check, STEPS), "broken": (broken, BREAKS)}
    if not args:
        return status()
    if len(args) != 2 or args[0] not in commands or args[1] not in commands[args[0]][1]:
        sys.exit(__doc__ + "\nSteps: " + ", ".join(STEPS) + "\nBreaks: " + ", ".join(BREAKS))
    commands[args[0]][0](args[1])


if __name__ == "__main__":
    main(sys.argv[1:])
