# Attaching with PEP 768

`sys.remote_exec(pid, path)` asks another CPython process to run a script at its next safe point. RuntimeLens uses it to add itself to a service that never installed the SDK.

## Preconditions

| Requirement | Detail |
| --- | --- |
| Python 3.14 or later on both sides | Same minor version. `attach.py` checks its own side only |
| ptrace rights | Same user, and either `kernel.yama.ptrace_scope=0`, a parent process, or `CAP_SYS_PTRACE` |
| Not disabled | `PYTHON_DISABLE_REMOTE_DEBUG=1`, `-X disable-remote-debug` or a build flag turns it off |
| Reachable files | The target must see the bootstrap path in its own mount namespace |
| `cryptography` importable | The agent verifies signatures inside the target process |

## Sequence, and why each step exists

1. Create a private directory and write `config` and `boot.py` with mode 0600, owned by the target's user. The config holds the workload token.
2. Call `sys.remote_exec`. It returns before the script runs.
3. The script starts a thread and returns. Imports take tens of milliseconds and would block the event loop if done on the serving thread.
4. The thread deletes the config, **appends** to `sys.path` so the app's own packages win, and starts the agent.
5. It replaces `app.middleware_stack` in one assignment. Starlette reads that attribute on each request, so requests see the old stack or the new one, never half of each.
6. It writes `attached`, `already attached` or `failed: ...` to a result file that the caller polls.

If you add a framework, step 5 is the part to rewrite: find the single attribute the server reads per request.

## Failures

| Symptom | Cause |
| --- | --- |
| `PermissionError` | ptrace rights. In CI, set `ptrace_scope` to 0 |
| `RuntimeError` about versions | Different minor version, or a pre-release against a final release |
| Timed out | The process is idle in a blocking call. Send it one request |
| `failed: ModuleNotFoundError: cryptography` | Not in the caller's site-packages, which are what gets appended |
| `failed: AttributeError` | `--app` names something that is not a Starlette application |

## Kubernetes: designed, not tested

Prefer `kubectl exec` into the same container, using that container's own Python. It shares the mount namespace and the user. An ephemeral debug container has its own filesystem, so both the bootstrap path and the interpreter lookup may fail. A pod with `capabilities: drop: [ALL]` blocks this where Yama is restrictive, and that is a good default. Do not weaken the pod security context for convenience.

## Is this a backdoor?

Anyone with ptrace rights on a process can already read its memory. Attach adds no new authority. The probe still needs a reviewer's signature, and the policy file still limits fields. Set `PYTHON_DISABLE_REMOTE_DEBUG=1` on services with regulated data.

## Test

`test_attach_to_a_process_that_never_installed_the_sdk` starts a plain app, sends constant health checks during the attach, and asserts the same PID captures afterwards. Measured on 23 December 2026: 0.09 to 0.10 s to attach; slowest health check during it 3.6 to 35.3 ms.
