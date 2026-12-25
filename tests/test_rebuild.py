"""The Phase 3 workbench must blank what it says, keep the rest, and never overwrite uncommitted work."""
import ast
import re

import pytest

from rebuild import __main__ as bench

STEPS = [s for s, info in bench.STEPS.items() if info["names"]]


@pytest.mark.parametrize("step", STEPS)
def test_blanking_removes_only_the_step(step):
    info = bench.STEPS[step]
    text = (bench.ROOT / info["file"]).read_text(encoding="utf-8")
    after = bench.blank(text, info["names"], step)
    assert after.count(f"rebuild {step}") == len(info["names"])
    if info["file"].endswith(".sql"):
        assert "allocated + 1" not in after and "GRANT EXECUTE ON FUNCTION grant_slot" in after
        return
    before, now = bench.functions(text), bench.functions(after)
    assert before.keys() == now.keys()
    changed = {n for n in before if ast.dump(before[n]) != ast.dump(now[n])}
    assert changed == set(info["names"])


@pytest.mark.parametrize("step", ["engine", "capture", "spec"])
def test_the_blank_file_round_gives_names_but_no_code(step):
    left = bench.contract((bench.ROOT / bench.STEPS[step]["file"]).read_text(encoding="utf-8"), step)
    ast.parse(left)
    assert not re.search(r"^\s*(def|return|if|for|try|import|from)\b", left, re.M)


def test_every_named_test_exists():
    named = [t for info in bench.STEPS.values() for t in info["tests"]] + [t for b in bench.BREAKS.values() for t in b[1:]]
    for node in named:
        file, _, name = node.partition("::")
        assert f"def {name}(" in (bench.ROOT / file).read_text(encoding="utf-8") if name else (bench.ROOT / file).exists()


@pytest.mark.parametrize("branch,dirty,why", [("main", "", "git switch -c rebuild/"), ("rebuild/core", " M x", "uncommitted")])
def test_start_refuses_to_overwrite_work(monkeypatch, branch, dirty, why):
    monkeypatch.setattr(bench, "git", lambda *a: branch if a[0] == "branch" else dirty)
    file = bench.ROOT / bench.STEPS["3.1"]["file"]
    before = file.read_bytes()
    with pytest.raises(SystemExit, match=why):
        bench.start("3.1")
    assert file.read_bytes() == before
