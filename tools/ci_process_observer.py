"""Observe shard termination independently without converting a failed child into success."""
import argparse
import hashlib
import importlib.metadata
import json
import os
import platform
import subprocess
import sys
import tempfile
import time
from pathlib import Path

CHECKPOINT_ENV = "MORV_TEST_CHECKPOINT_FILE"
STAGES = ["shard_started", "tests_finished", "manifest_written", "before_exit"]
ROOT = Path(__file__).resolve().parent.parent


def checkpoint(stage, **details):
    target = os.environ.get(CHECKPOINT_ENV)
    if target:
        entry = {"stage": stage, "pid": os.getpid(), "monotonic_ns": time.monotonic_ns(), **details}
        with Path(target).open("a", encoding="utf-8") as stream:
            stream.write(json.dumps(entry) + "\n")
            stream.flush()
            os.fsync(stream.fileno())


def _read_checkpoints(path):
    entries = []
    if path.is_file():
        for line in path.read_text(encoding="utf-8").splitlines():
            try:
                entries.append(json.loads(line))
            except json.JSONDecodeError:
                return entries, False
    return entries, True


def _manifest_evidence(path):
    if not path.is_file():
        return {"present": False}
    raw = path.read_bytes()
    evidence = {"present": True, "sha256": hashlib.sha256(raw).hexdigest()}
    try:
        data = json.loads(raw)
        evidence.update(success=data["success"], selected_count=len(data["selected_ids"]),
                        started_count=len(data["started_ids"]))
    except (ValueError, TypeError, KeyError):
        evidence["invalid"] = True
    return evidence


def _environment():
    packages = {}
    for name in ("PySide6-Essentials", "shiboken6", "cryptography", "openpyxl", "Pillow"):
        try:
            packages[name] = importlib.metadata.version(name)
        except importlib.metadata.PackageNotFoundError:
            packages[name] = None
    keys = ("GITHUB_SHA", "GITHUB_RUN_ID", "GITHUB_RUN_ATTEMPT", "RUNNER_OS",
            "RUNNER_ARCH", "ImageOS", "ImageVersion", "QT_QPA_PLATFORM")
    return {"python": platform.python_version(), "platform": platform.platform(),
            "packages": packages, "ci": {key: os.getenv(key) for key in keys}}


def _summary(returncode, pid, entries, complete, manifest):
    stages = [entry.get("stage") for entry in entries]
    valid = complete and stages == STAGES and all(entry.get("pid") == pid for entry in entries)
    requested = entries[-1].get("requested_exit") if entries and stages[-1] == "before_exit" else None
    expected = 0 if manifest.get("success") is True else 1
    if not valid:
        classification = "missing-or-invalid-checkpoints"
    elif requested != returncode:
        classification = "requested-observed-mismatch"
    elif manifest.get("success") not in (True, False) or manifest.get("invalid"):
        classification = "invalid-manifest"
    elif requested != expected or entries[1].get("success") is not manifest["success"]:
        classification = "manifest-exit-mismatch"
    else:
        classification = "consistent"
    # Preserve ordinary child failures; map native codes that cannot be returned portably to failure.
    exit_code = returncode if 0 < returncode <= 125 else 1
    if returncode == 0 and classification == "consistent":
        exit_code = 0
    return {"child_pid": pid, "child_returncode": returncode, "requested_exit": requested,
            "classification": classification, "observer_exit": exit_code,
            "checkpoints_complete": valid, "manifest": manifest}


def observe(command, evidence, manifest, *, stall_seconds=None, timeout=None, sample_seconds=None,
            shard=None, ui_root=None):
    evidence.mkdir(parents=True, exist_ok=True)
    folder = Path(tempfile.mkdtemp(prefix="shard-", dir=evidence))
    trace = folder / "checkpoints.jsonl"
    if manifest.exists():
        raise FileExistsError("Refusing to use an existing shard manifest")
    env = dict(os.environ, **{CHECKPOINT_ENV: str(trace.resolve())})
    if stall_seconds is not None:
        if stall_seconds <= 0 or timeout is None or timeout <= stall_seconds:
            raise ValueError("Require 0 < stall_seconds < timeout")
        env.update(MORV_TEST_WATCHDOG_DIR=str(folder.resolve()),
                   MORV_TEST_STALL_SECONDS=str(stall_seconds))
    else:
        env.pop("MORV_TEST_WATCHDOG_DIR", None)
        env.pop("MORV_TEST_STALL_SECONDS", None)
    sampler = None
    if sample_seconds is not None:
        from tools.ci_resource_sampler import ResourceSampler

        sampler = ResourceSampler(folder, sample_seconds, timeout)
    started = time.monotonic_ns()
    environment = _environment()
    (folder / "environment.json").write_text(json.dumps(environment, indent=2), encoding="utf-8")
    timed_out = False
    with subprocess.Popen(command, env=env, stdin=subprocess.DEVNULL) as child:
        pid = child.pid
        try:
            returncode = (child.wait(timeout=timeout) if sampler is None else sampler.wait(child))
        except subprocess.TimeoutExpired:
            timed_out = True
            child.kill()
            returncode = child.wait()
    entries, complete = _read_checkpoints(trace)
    summary = _summary(returncode, pid, entries, complete, _manifest_evidence(manifest))
    if stall_seconds is not None:
        from tools.ci_test_watchdog import collect_watchdog_evidence

        summary["watchdog"] = collect_watchdog_evidence(folder, timed_out, returncode)
    if sampler is not None:
        summary["resources"] = sampler.summary()
    if timed_out:
        summary.update(classification="observer-timeout", observer_exit=1)
    summary.update(schema_version=1, observer_pid=os.getpid(), elapsed_ns=time.monotonic_ns() - started)
    (folder / "process.json").write_text(json.dumps(summary, indent=2), encoding="utf-8")
    print("MORV_PROCESS " + json.dumps(summary), flush=True)
    if shard is not None:
        try:
            from tools.ci_diagnostic_report import write_report

            write_report(folder, manifest, summary, environment, shard, ui_root)
        except Exception as error:
            # Report generation is separate from the existing fail-closed exit gate.
            print("MORV_DIAGNOSTIC_UNAVAILABLE " + type(error).__name__, file=sys.stderr, flush=True)
    return summary["observer_exit"]


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--platform", choices=("ubuntu-latest", "windows-latest"), required=True)
    parser.add_argument("--count", type=int, required=True)
    parser.add_argument("--index", type=int, required=True)
    parser.add_argument("--report", type=Path, required=True)
    parser.add_argument("--evidence", type=Path, required=True)
    parser.add_argument("--stall-seconds", type=int, default=120)
    parser.add_argument("--timeout", type=int, default=1800)
    parser.add_argument("--sample-seconds", type=float, default=5)
    args = parser.parse_args()
    sys.path.insert(0, str(ROOT))
    command = [sys.executable, str(ROOT / "tools" / "ci_shards.py"), "run",
               "--platform", args.platform, "--count", str(args.count), "--index", str(args.index),
               "--report", str(args.report.resolve())]
    return observe(command, args.evidence, args.report,
                   stall_seconds=args.stall_seconds, timeout=args.timeout,
                   sample_seconds=args.sample_seconds,
                   shard={"platform": args.platform, "index": args.index, "count": args.count},
                   ui_root=os.getenv("MORV_UI_FAILURE_DIR"))


if __name__ == "__main__":
    sys.exit(main())
