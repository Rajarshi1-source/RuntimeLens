"""Checks on the scripts and files that set up, test and ship the lab."""
import json
import os
import pathlib
import subprocess
import sys

import pytest

import rl
from diagnosis import evals

ROOT = pathlib.Path(__file__).resolve().parent.parent


def test_init_on_windows_stops_before_writing_keys(tmp_path, monkeypatch):
    """It used to write the reviewer key, then crash, and the half-made folder blocked a retry."""
    monkeypatch.delattr(os, "getuid", raising=False)
    monkeypatch.setattr(rl, "HOME", str(tmp_path / "lab"))
    with pytest.raises(SystemExit, match="WSL2"):
        rl.init(None)
    assert not (tmp_path / "lab").exists()


def test_approve_waits_until_every_live_worker_has_answered(monkeypatch):
    """An idle worker needs up to 5 s. Without the wait, the README's next command reproduces the failure too early."""
    answers = iter([[], [{"state": "armed", "count": 1}], [{"state": "armed", "count": 2}]])
    fleet = [{"service": "checkout", "release": "v1", "workers": 2}, {"service": "checkout", "release": "v2", "workers": 5}]
    monkeypatch.setattr(rl, "call", lambda _role, _method, route: fleet if route == "/v1/targets"
                        else {"state": "active", "workers": next(answers)})
    done = rl.armed("p", {"service": "checkout", "release": "v1"})
    assert done == {"state": "active", "workers": [{"state": "armed", "count": 2}], "live_workers": 2}
    monkeypatch.setattr(rl, "call", lambda *_: [] if _[2] == "/v1/targets" else {"state": "active", "workers": []})
    assert rl.armed("p", {"service": "checkout", "release": "v1"}, seconds=0.1)["live_workers"] == 0      # says so, does not hang


@pytest.mark.skipif(os.name == "nt", reason="needs a POSIX shell")
def test_smoke_without_a_lab_stops_at_once(tmp_path):
    done = subprocess.run(["bash", str(ROOT / "tests/smoke.sh")], cwd=tmp_path, capture_output=True, text=True, timeout=5)
    assert done.returncode != 0
    assert "python rl.py init" in done.stderr and "Traceback" not in done.stderr


def test_the_gate_fails_on_a_planted_regression(tmp_path, monkeypatch):
    """A gate that cannot fail is decoration. Drop one condition from bad_rule, as a careless edit would."""
    assert evals.passes(evals.run())
    pack = json.loads((ROOT / evals.PACK).read_text(encoding="utf-8"))
    rule = next(h for h in pack if h["id"] == "bad_rule")
    assert "cached_rev == active_rev and " in rule["tests"][0]
    rule["tests"][0] = rule["tests"][0].replace("cached_rev == active_rev and ", "")
    (tmp_path / "pack.json").write_text(json.dumps(pack), encoding="utf-8")
    monkeypatch.setattr(evals, "PACK", str(tmp_path / "pack.json"))
    assert not evals.passes(evals.run())


def test_the_image_does_not_install_test_or_operator_tools():
    shipped = {line.split("==")[0].split("[")[0] for line in (ROOT / "requirements.txt").read_text().splitlines()
               if line and not line.startswith(("#", "-"))}
    assert not shipped & {"pytest", "mcp", "httpx"}
    # everything the two services import must still be there
    code = ("import sys; sys.modules.update(dict.fromkeys(['pytest', 'mcp', 'httpx']));"
            "import control_plane.app, demo.checkout, demo.otel, runtimelens.agent, runtimelens.attach")
    subprocess.run([sys.executable, "-c", code], cwd=ROOT, check=True, env={**os.environ, "PYTHONPATH": str(ROOT)})


def test_compose_restarts_the_database_like_the_services_that_need_it():
    """After a host restart the control plane came back and its database did not."""
    text = (ROOT / "docker-compose.yml").read_text(encoding="utf-8")
    database = text.split("\n  db:\n")[1].split("\n  control-plane:\n")[0]
    policy = "    restart: unless-stopped"
    assert policy in database.splitlines() and policy[2:] in text.split("\nx-checkout:")[0].splitlines()


def test_a_skipped_test_fails_the_run_when_skips_are_not_allowed(tmp_path):
    (tmp_path / "test_one.py").write_text("import pytest\ndef test_it(): pytest.skip('no server')\n")
    (tmp_path / "conftest.py").write_text((ROOT / "tests/conftest.py").read_text(encoding="utf-8"), encoding="utf-8")
    run = lambda **env: subprocess.run([sys.executable, "-m", "pytest", "-q", "-p", "no:cacheprovider", str(tmp_path)],
                                       cwd=tmp_path, env={**os.environ, "PYTHONPATH": str(ROOT), **env}, capture_output=True).returncode
    assert run() == 0
    assert run(RL_NO_SKIPS="1") == 1
