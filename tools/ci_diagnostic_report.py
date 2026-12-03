"""Combine existing shard diagnostics into a bounded, machine-readable evidence report."""
import hashlib
import json
from itertools import chain, islice
from pathlib import Path

MAX_UI_REPORTS = 50
MAX_UI_BYTES = 256 * 1024
MAX_MANIFEST_BYTES = 4 * 1024 * 1024


def _read_object(path, limit):
    with path.open("rb") as stream:
        raw = stream.read(limit + 1)
    if len(raw) > limit:
        raise ValueError("Evidence exceeds read limit")
    data = json.loads(raw)
    if not isinstance(data, dict):
        raise ValueError("Expected JSON object")
    return raw, data


def _outcomes(manifest, process, shard):
    recorded = process["manifest"]
    if not recorded.get("present"):
        return {"status": "missing"}
    try:
        raw, data = _read_object(manifest, MAX_MANIFEST_BYTES)
        if hashlib.sha256(raw).hexdigest() != recorded.get("sha256"):
            return {"status": "digest-mismatch"}
        if any(data.get(key) != shard[key] for key in ("platform", "index", "count")):
            return {"status": "shard-mismatch"}
        outcomes = data.get("outcomes")
        if not isinstance(outcomes, dict):
            return {"status": "not-recorded"}
        return {"status": "recorded", "counts": outcomes}
    except (OSError, ValueError):
        return {"status": "unreadable"}


def _ui_evidence(ui_root, ci):
    if not ui_root:
        return {"status": "not-configured", "reports": []}
    root = Path(ui_root)
    if not root.is_dir():
        return {"status": "no-report-found", "reports": []}
    identity = {"commit": ci.get("GITHUB_SHA"), "run_id": ci.get("GITHUB_RUN_ID"),
                "run_attempt": ci.get("GITHUB_RUN_ATTEMPT")}
    paths = chain(root.glob("inventory-field.json"), root.glob("*/failure.json"))
    candidates = list(islice(paths, MAX_UI_REPORTS + 1))
    reports = []
    for path in candidates[:MAX_UI_REPORTS]:
        entry = {"path": path.relative_to(root).as_posix()}
        try:
            if path.is_symlink() or path.parent.is_symlink():
                raise ValueError("Symbolic link")
            _, data = _read_object(path, MAX_UI_BYTES)
            if any(value is not None and data.get(key) != value
                   for key, value in identity.items()):
                entry["status"] = "identity-mismatch"
            else:
                entry.update(status="indexed" if all(identity.values()) else "local-unverified",
                             test=data.get("test"), failure_type=data.get("failure_type"),
                             capture_status=data.get("capture_status"),
                             capture_error=data.get("capture_error"))
                screenshots = [data.get("screenshot"), data.get("focused_screenshot")]
                windows = data.get("windows", [])
                if isinstance(windows, list):
                    screenshots.extend(w.get("screenshot") for w in windows[:4] if isinstance(w, dict))
                entry["screenshots"] = [
                    (path.parent / name).relative_to(root).as_posix()
                    for name in screenshots
                    if isinstance(name, str) and name.endswith(".png")
                    and "/" not in name and "\\" not in name
                    and not (path.parent / name).is_symlink()
                    and (path.parent / name).is_file()]
        except (OSError, ValueError):
            entry["status"] = "unreadable"
        reports.append(entry)
    return {"status": "indexed" if reports else "no-report-found", "reports": reports,
            "truncated": len(candidates) > MAX_UI_REPORTS}


def build_report(folder, manifest, process, environment, shard, ui_root=None):
    ci = environment.get("ci", {})
    outcome = ("observer-reported-success" if process["observer_exit"] == 0
               else "observer-reported-failure")
    artifacts = {"process": f"process-evidence-{shard['platform']}-{shard['index']}"
                 f"-attempt-{ci.get('GITHUB_RUN_ATTEMPT')}",
                 "ui": f"ui-failure-{shard['platform']}-{shard['index']}",
                 "manifest": f"test-manifest-{shard['platform']}-{shard['index']}"}
    if not ci.get("GITHUB_RUN_ATTEMPT"):
        artifacts = {}
    evidence = {name: (folder / name).is_file() for name in (
        "process.json", "environment.json", "checkpoints.jsonl", "progress.json", "progress.jsonl",
        "thread-stacks.log", "resources.jsonl")}
    return {"schema_version": 1, "scope": "single-shard-observer", "shard": shard,
            "outcome": outcome, "process": process, "environment": environment,
            "test_outcomes": _outcomes(manifest, process, shard),
            "ui_evidence": _ui_evidence(ui_root, ci), "local_evidence": evidence,
            "expected_ci_artifact_names": artifacts,
            "shell_exit": {"status": "not-yet-observed"},
            "root_cause": {"status": "not-determined"},
            "limits": ["Not a final workflow verdict; subsequent CI steps may fail.",
                       "UI absence is not proof of no UI fault.",
                       "CPU and memory are sampled direct-child values.",
                       "Raw evidence and CI logs remain authoritative."]}


def write_report(folder, manifest, process, environment, shard, ui_root=None):
    report = build_report(folder, manifest, process, environment, shard, ui_root)
    target = folder / "diagnostic.json"
    temporary = target.with_suffix(".tmp")
    temporary.write_text(json.dumps(report, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    temporary.replace(target)
    print("MORV_DIAGNOSTIC " + json.dumps({
        "shard": shard, "outcome": report["outcome"], "file": target.name,
        "classification": process["classification"],
        "test_outcomes": report["test_outcomes"]["status"],
        "ui_reports": len(report["ui_evidence"]["reports"]),
        "root_cause": "not-determined"}), flush=True)
    return report
