"""Observe the actual process exit after replaying the exact CI #936 Windows shard."""
import hashlib
import json
import os
import runpy
import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
EXPECTED = "481a5edcb1241082b53479d44fbf69525445b51cbd50e4ba6c8c0f57546913ad"
ALL_IDS = "c83088753d17c28281828c16b4fd8e2056dcb8a50740c9d9c66e42be26272132"


def digest(ids):
    return hashlib.sha256("\n".join(ids).encode("utf-8")).hexdigest()


def trace_exit(mode, args):
    original = os._exit

    def observed_exit(code):
        os.write(2, f"WA1_DIAG: entering original os._exit({code}), pid={os.getpid()}\n".encode())
        if mode == "inventory":
            from PySide6.QtWidgets import QApplication
            from shiboken6 import isValid

            app = QApplication.instance()
            if app is not None:
                widgets = [(type(w).__name__, w.objectName()) for w in app.allWidgets() if isValid(w)]
                os.write(2, f"WA1_DIAG: live widgets={widgets!r}\n".encode("utf-8", errors="backslashreplace"))
        original(code)

    os._exit = observed_exit
    sys.argv = [str(ROOT / "tools" / "ci_shards.py"), *args]
    runpy.run_path(sys.argv[0], run_name="__main__")


def parent(mode):
    folder = ROOT / "wa1-exit-diagnostic"
    folder.mkdir()
    report = folder / "shard-report.json"
    args = ["run", "--platform", "windows-latest", "--count", "10",
            "--index", "5", "--report", str(report)]
    cmd = [sys.executable, "-u", "-X", "faulthandler"]
    if mode == "control":
        cmd.extend([str(ROOT / "tools" / "ci_shards.py"), *args])
    else:
        cmd.extend([str(Path(__file__).resolve()), "child", mode, *args])
    print(f"WA1_DIAG: parent={os.getpid()}, mode={mode}, command={cmd!r}", flush=True)
    result = subprocess.run(cmd, cwd=ROOT, check=False)
    raw = result.returncode
    manifest = json.loads(report.read_text(encoding="utf-8")) if report.exists() else {}
    observed = {
        "mode": mode,
        "child_returncode": raw,
        "child_returncode_hex": f"0x{raw & 0xffffffff:08x}",
        "manifest_success": manifest.get("success"),
        "selected_count": len(manifest.get("selected_ids", [])),
        "started_count": len(manifest.get("started_ids", [])),
        "selected_digest": digest(manifest.get("selected_ids", [])),
        "started_digest": digest(manifest.get("started_ids", [])),
        "all_digest": digest(manifest.get("all_ids", [])),
    }
    observed["exact_replay"] = (
        observed["selected_count"] == observed["started_count"] == 166
        and observed["selected_digest"] == observed["started_digest"] == EXPECTED
        and observed["all_digest"] == ALL_IDS
        and (manifest.get("index"), manifest.get("count"), manifest.get("platform"))
        == (5, 10, "windows-latest")
    )
    (folder / "exit-probe.json").write_text(json.dumps(observed, indent=2), encoding="utf-8")
    print("WA1_DIAG:", json.dumps(observed), flush=True)
    return 0 if raw == 0 and manifest.get("success") is True and observed["exact_replay"] else 1


if __name__ == "__main__":
    if sys.argv[1] == "child":
        trace_exit(sys.argv[2], sys.argv[3:])
    else:
        sys.exit(parent(sys.argv[1]))
