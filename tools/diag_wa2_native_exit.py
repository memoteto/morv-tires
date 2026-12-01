"""Observe native termination of the exact CI #949 Windows shard without changing its runner."""
import hashlib
import importlib.metadata
import json
import os
from pathlib import Path
import re
import shutil
import subprocess
import sys

ROOT = Path(__file__).resolve().parent.parent
OUT = ROOT / "wa2-exit-evidence"
EXPECTED = "281922ae60db81cf996f0f661b49527040b4161fe367bd5ed5491466ddd744e5"
ALL_IDS = "bc2df4b89fe8f8633b856ea17b573d5e4d331d59b78db8a702eeea24059f2ac2"
COMMANDS = """\
.symfix
sxe -c ".lastevent; q" epr
bu ucrtbase!_exit ".echo WA2_CRT_EXIT; r rcx; k 16; g"
bu ntdll!RtlExitUserProcess ".echo WA2_RTL_EXIT; r rcx; k 16; g"
bu KERNELBASE!TerminateProcess ".echo WA2_TERMINATE; r rcx; r rdx; k 16; g"
bu ntdll!NtTerminateProcess ".echo WA2_NT_TERMINATE; r rcx; r rdx; k 16; g"
g
"""


def digest(ids):
    return hashlib.sha256("\n".join(ids).encode("utf-8")).hexdigest()


def save(name, values):
    (OUT / name).write_text(json.dumps(values, indent=2), encoding="utf-8")
    print(json.dumps(values), flush=True)


def find_debugger():
    direct = shutil.which("cdb.exe")
    if direct:
        return Path(direct)
    kits = Path(os.environ.get("ProgramFiles(x86)", r"C:\Program Files (x86)")) / "Windows Kits"
    choices = sorted(kits.glob("*/Debuggers/x64/cdb.exe"))
    if not choices:
        raise RuntimeError("No installed x64 CDB; native diagnostic unavailable, no substitute result")
    return choices[-1]


def trace(cdb, label, args, timeout):
    log = OUT / f"{label}-native.log"
    console = OUT / f"{label}-console.log"
    command = [str(cdb), "-hd", "-logo", str(log), "-cf", str(OUT / "commands.txt"),
               sys.executable, *args]
    print(f"Native diagnostic {label}: {command!r}", flush=True)
    with console.open("wb") as stream:
        completed = subprocess.run(command, cwd=ROOT, stdin=subprocess.DEVNULL,
                                   stdout=stream, stderr=subprocess.STDOUT,
                                   timeout=timeout, check=False)
    raw = log.read_bytes() if log.is_file() else b""
    text = raw.decode("utf-8", errors="replace")
    exits = re.findall(r"(?im)^\s*Last event:.*?Exit process .*?\bcode\s+(0x[0-9a-f]+|[0-9a-f]+)\b", text)
    markers = re.findall(r"(?m)^\s*(WA2_(?:CRT_EXIT|RTL_EXIT|TERMINATE|NT_TERMINATE))\s*$", text)
    observed = {"label": label, "debugger_returncode": completed.returncode,
                "target_exit_events": [int(code, 16) for code in exits],
                "termination_markers": markers}
    save(f"{label}-observed.json", observed)
    return observed


def main():
    OUT.mkdir(exist_ok=False)
    versions = {p: importlib.metadata.version(p) for p in
                ("PySide6-Essentials", "shiboken6", "cryptography", "openpyxl", "Pillow",
                 "cffi", "et-xmlfile", "pycparser")}
    save("environment.json", {"python": sys.version, "executable": sys.executable,
                             "image": os.environ.get("ImageVersion"), "packages": versions})
    expected = {"PySide6-Essentials": "6.12.0", "shiboken6": "6.12.0", "cryptography": "50.0.2",
                "openpyxl": "3.1.5", "Pillow": "13.0.0", "cffi": "2.1.1",
                "et-xmlfile": "2.0.0", "pycparser": "3.12"}
    if os.name != "nt" or sys.maxsize <= 2**32 or sys.version_info[:3] != (3, 12, 10) or versions != expected:
        raise RuntimeError("Replay environment differs from CI #949")
    cdb = find_debugger()
    (OUT / "commands.txt").write_text(COMMANDS, encoding="ascii")
    for code in (0, 1):
        control = trace(cdb, f"calibrate-{code}", ["-c", f"import os; os._exit({code})"], 120)
        if control["target_exit_events"] != [code] or not control["termination_markers"]:
            raise RuntimeError("Native monitor calibration failed; do not interpret the shard trace")
    report = OUT / "shard-report.json"
    result = trace(cdb, "shard-6", [str(ROOT / "tools" / "ci_shards.py"), "run", "--platform",
                                   "windows-latest", "--count", "10", "--index", "6",
                                   "--report", str(report)], 720)
    data = json.loads(report.read_text(encoding="utf-8")) if report.is_file() else {}
    selected = data.get("selected_ids", [])
    started = data.get("started_ids", [])
    exact = ((data.get("platform"), data.get("count"), data.get("index")) == ("windows-latest", 10, 6)
             and len(selected) == len(started) == 158 and selected == started
             and digest(selected) == EXPECTED and digest(data.get("all_ids", [])) == ALL_IDS)
    summary = {**result, "exact_replay": exact, "manifest_success": data.get("success"),
               "selected_count": len(selected), "started_count": len(started),
               "selected_digest": digest(selected), "started_digest": digest(started),
               "all_digest": digest(data.get("all_ids", []))}
    save("summary.json", summary)
    # A successful diagnostic replay does not waive the failing original CI gate.
    return 0 if exact and data.get("success") is True and result["target_exit_events"] == [0] else 1


if __name__ == "__main__":
    sys.exit(main())
