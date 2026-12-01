"""Temporary process-exit evidence for the Windows shards in PR 243 only."""
import json
import os
import subprocess
import sys

_CHILD = "MORV_PR243_EXIT_CHILD"


def enabled():
    return (os.name == "nt" and os.environ.get("GITHUB_ACTIONS") == "true"
            and os.environ.get("GITHUB_REF") == "refs/pull/243/merge")


def child():
    return enabled() and os.environ.get(_CHILD) == "1"


def record(stage, **values):
    payload = json.dumps({"stage": stage, "pid": os.getpid(), **values}, ensure_ascii=True)
    os.write(2, ("MORV_EXIT " + payload + "\n").encode("ascii"))


def checkpoint(stage, **values):
    if child():
        record(stage, **values)


def observe(command, env, label):
    with subprocess.Popen(command, env=env) as process:
        record("process_started", label=label, child_pid=process.pid)
        code = process.wait()
        record("process_exited", label=label, child_pid=process.pid, returncode=code,
               windows_status=f"0x{code & 0xffffffff:08x}")
    return code


def signed_status(code):
    value = code & 0xffffffff
    return value if value < 2**31 else value - 2**32


def run_observed(command):
    env = dict(os.environ, **{_CHILD: "1", "PYTHONFAULTHANDLER": "1"})
    for expected in (0, 1):
        actual = observe([sys.executable, "-c", f"import os; os._exit({expected})"], env,
                         f"calibration-{expected}")
        if actual != expected:
            raise RuntimeError(f"Exit observation calibration failed: {actual} != {expected}")
    code = observe(command, env, "shard")
    record("observer_exit_requested", returncode=code, argument=signed_status(code))
    # Preserve the native status even if Python would otherwise run shutdown hooks.
    os._exit(signed_status(code))
