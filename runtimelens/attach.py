"""Attach to a Python 3.14+ process that never installed RuntimeLens. No restart (PEP 768).

    python -m runtimelens.attach --pid 1234 --app demo.checkout:app --policy policy.json --url http://cp:8080

The caller needs ptrace rights on the target and the same Python minor version. The workload token
is read from RL_WORKLOAD_TOKEN and written to a 0600 file that the target deletes after reading.
In Kubernetes set RL_WORKLOAD_TOKEN_FILE instead: a path that the target can read, and keeps reading.
"""
import argparse
import json
import os
import sys
import tempfile

BOOTSTRAP = """
import json, os, sys, threading
def _runtimelens_boot(path={config!r}):
    with open(path) as handle:
        cfg = json.load(handle)
    os.unlink(path)
    try:
        sys.path.extend(p for p in cfg["sys_path"] if p not in sys.path)
        from runtimelens.agent import start
        from runtimelens.middleware import LensMiddleware
        module, _, name = cfg["app"].partition(":")
        app = getattr(sys.modules.get(module) or sys.modules["__main__"], name)
        if getattr(app, "_runtimelens", None):
            result = "already attached"
        else:
            agent = start(cfg["policy"], cfg["url"], cfg["token"], token_file=cfg["token_file"])
            if app.middleware_stack is None:
                app.middleware_stack = app.build_middleware_stack()
            app.middleware_stack = LensMiddleware(app.middleware_stack, agent.engine)
            app._runtimelens = agent
            result = "attached"
    except BaseException as error:
        result = "failed: " + type(error).__name__ + ": " + str(error)
    with open(cfg["result"], "w") as handle:
        handle.write(result)
# Imports happen on a helper thread so that the serving thread is not blocked by them.
threading.Thread(target=_runtimelens_boot, name="runtimelens-boot", daemon=True).start()
"""


def attach(pid: int, app: str, policy: str, url: str, token="", wait_s=15.0, token_file="") -> str:
    import time
    if sys.version_info < (3, 14):
        raise RuntimeError("attach needs Python 3.14 or newer on both sides; use instrument() instead")
    folder = tempfile.mkdtemp(prefix="rl-attach-")
    owner = os.stat(f"/proc/{pid}")
    if os.geteuid() == 0:
        os.chown(folder, owner.st_uid, owner.st_gid)
    package_root = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
    site = [p for p in sys.path if p.endswith("site-packages")]
    result = os.path.join(folder, "result")
    files = {"config": json.dumps({"app": app, "policy": os.path.abspath(policy), "url": url, "token": token, "token_file": token_file,
                                   "sys_path": [package_root, *site], "result": result})}
    files["boot.py"] = BOOTSTRAP.format(config=os.path.join(folder, "config"))
    for name, text in files.items():
        path = os.path.join(folder, name)
        with open(os.open(path, os.O_CREAT | os.O_EXCL | os.O_WRONLY, 0o600), "w") as handle:
            handle.write(text)
        if os.geteuid() == 0:
            os.chown(path, owner.st_uid, owner.st_gid)
    sys.remote_exec(pid, os.path.join(folder, "boot.py"))
    deadline = time.monotonic() + wait_s
    try:
        while time.monotonic() < deadline:             # runs at the target's next safe point
            if os.path.exists(result) and os.path.getsize(result):
                with open(result) as handle:
                    return handle.read()
            time.sleep(0.05)
        return "timed out: the target may be idle in a blocking call; send it a request"
    finally:
        for name in ("config", "boot.py", "result"):
            if os.path.exists(os.path.join(folder, name)):
                os.unlink(os.path.join(folder, name))
        os.rmdir(folder)


def main():
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--pid", type=int, required=True)
    for name in ("app", "policy", "url"):
        parser.add_argument("--" + name, required=True)
    args = parser.parse_args()
    token_file = os.getenv("RL_WORKLOAD_TOKEN_FILE", "")
    outcome = attach(args.pid, args.app, args.policy, args.url, "" if token_file else os.environ["RL_WORKLOAD_TOKEN"], token_file=token_file)
    print(outcome)
    sys.exit(0 if outcome.endswith("attached") else 1)


if __name__ == "__main__":
    main()
