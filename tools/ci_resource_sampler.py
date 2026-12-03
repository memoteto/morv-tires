"""Sample the observed CI child independently using bounded, platform-native resource counters."""
import json
import math
import os
import subprocess
import sys
import time
from pathlib import Path

MAX_SAMPLES = 400


def _linux_metrics(pid):
    raw = Path(f"/proc/{pid}/stat").read_text(encoding="utf-8")
    # The executable name may contain spaces and parentheses.
    fields = raw.rsplit(")", 1)[1].split()
    if fields[0] in ("Z", "X"):
        raise ProcessLookupError(pid)
    ticks = int(fields[11]) + int(fields[12])
    return (ticks * 1_000_000_000 // os.sysconf("SC_CLK_TCK"),
            int(fields[21]) * os.sysconf("SC_PAGE_SIZE"))


def _windows_metrics(pid):
    import ctypes
    from ctypes import wintypes

    class MemoryCounters(ctypes.Structure):
        _fields_ = [("cb", wintypes.DWORD), ("PageFaultCount", wintypes.DWORD)] + [
            (name, ctypes.c_size_t) for name in (
                "PeakWorkingSetSize", "WorkingSetSize", "QuotaPeakPagedPoolUsage",
                "QuotaPagedPoolUsage", "QuotaPeakNonPagedPoolUsage",
                "QuotaNonPagedPoolUsage", "PagefileUsage", "PeakPagefileUsage")]

    kernel = ctypes.WinDLL("kernel32", use_last_error=True)
    kernel.OpenProcess.argtypes = (wintypes.DWORD, wintypes.BOOL, wintypes.DWORD)
    kernel.OpenProcess.restype = wintypes.HANDLE
    kernel.CloseHandle.argtypes = (wintypes.HANDLE,)
    kernel.CloseHandle.restype = wintypes.BOOL
    kernel.GetProcessTimes.argtypes = (wintypes.HANDLE,) + (ctypes.POINTER(wintypes.FILETIME),) * 4
    kernel.GetProcessTimes.restype = wintypes.BOOL
    kernel.K32GetProcessMemoryInfo.argtypes = (
        wintypes.HANDLE, ctypes.POINTER(MemoryCounters), wintypes.DWORD)
    kernel.K32GetProcessMemoryInfo.restype = wintypes.BOOL
    # Query information and VM read rights, not process modification rights.
    handle = kernel.OpenProcess(0x0410, False, pid)
    if not handle:
        raise ctypes.WinError(ctypes.get_last_error())
    try:
        created, exited, system, user = (wintypes.FILETIME() for _ in range(4))
        if not kernel.GetProcessTimes(handle, *(ctypes.byref(x) for x in (created, exited, system, user))):
            raise ctypes.WinError(ctypes.get_last_error())
        memory = MemoryCounters()
        memory.cb = ctypes.sizeof(memory)
        if not kernel.K32GetProcessMemoryInfo(handle, ctypes.byref(memory), memory.cb):
            raise ctypes.WinError(ctypes.get_last_error())
        ticks = sum((x.dwHighDateTime << 32) | x.dwLowDateTime for x in (system, user))
        return ticks * 100, memory.WorkingSetSize
    finally:
        kernel.CloseHandle(handle)


def read_process_metrics(pid):
    if sys.platform == "linux":
        return _linux_metrics(pid)
    if sys.platform == "win32":
        return _windows_metrics(pid)
    raise OSError("Resource sampling unsupported on this platform")


def _last_progress(folder, pid):
    try:
        progress = json.loads((folder / "progress.json").read_text(encoding="utf-8"))
        if isinstance(progress, dict) and progress.get("pid") == pid:
            return {k: progress.get(k) for k in ("phase", "test", "monotonic_ns")}
    except (OSError, ValueError):
        pass
    return None


class ResourceSampler:
    def __init__(self, folder, interval, timeout):
        if (timeout is None or not math.isfinite(timeout) or not math.isfinite(interval)
                or not 0 < interval < timeout):
            raise ValueError("Require finite 0 < sample_seconds < timeout")
        self.folder = folder
        self.interval = interval
        self.timeout = timeout
        self.attempts = 0
        self.count = 0
        self.errors = 0
        self.last_error_type = None
        self.first = None
        self.last = None
        self.peak_rss = None
        self.peak_cpu = None
        self.limit_reached = False

    def sample(self, pid):
        self.attempts += 1
        try:
            cpu_ns, rss = read_process_metrics(pid)
            now = time.monotonic_ns()
            if cpu_ns < 0 or rss <= 0:
                raise ValueError("Invalid process counters")
            cpu_percent = None
            if self.last is not None:
                elapsed = now - self.last["monotonic_ns"]
                delta = cpu_ns - self.last["cpu_time_ns"]
                if elapsed > 0 and delta >= 0:
                    cpu_percent = round(100 * delta / elapsed, 2)
            record = {"pid": pid, "monotonic_ns": now, "cpu_time_ns": cpu_ns,
                      "rss_bytes": rss, "cpu_percent_one_core": cpu_percent,
                      "last_progress": _last_progress(self.folder, pid)}
            with (self.folder / "resources.jsonl").open("a", encoding="utf-8") as stream:
                stream.write(json.dumps(record) + "\n")
            if self.first is None:
                self.first = record
            self.last = record
            self.count += 1
            self.peak_rss = max(self.peak_rss or 0, rss)
            if cpu_percent is not None:
                self.peak_cpu = max(self.peak_cpu or 0, cpu_percent)
        except Exception as exc:
            # Optional performance evidence must not change a child's observed exit.
            self.errors += 1
            self.last_error_type = type(exc).__name__

    def wait(self, child):
        deadline = time.monotonic() + self.timeout
        while True:
            code = child.poll()
            if code is not None:
                return code
            remaining = deadline - time.monotonic()
            if remaining <= 0:
                return child.wait(timeout=0)
            if self.attempts >= MAX_SAMPLES:
                self.limit_reached = True
                return child.wait(timeout=remaining)
            self.sample(child.pid)
            remaining = max(0, deadline - time.monotonic())
            try:
                return child.wait(timeout=min(self.interval, remaining))
            except subprocess.TimeoutExpired:
                if time.monotonic() >= deadline:
                    raise

    def summary(self):
        status = "unavailable" if not self.count else "partial" if self.errors or self.limit_reached else "sampled"
        return {"status": status, "interval_seconds": self.interval,
                "scope": "observed-child-only", "platform": sys.platform,
                "sample_count": self.count, "attempt_count": self.attempts,
                "error_count": self.errors, "last_error_type": self.last_error_type,
                "sample_limit": MAX_SAMPLES, "limit_reached": self.limit_reached,
                "first_sample_ns": self.first["monotonic_ns"] if self.first else None,
                "last_sample_ns": self.last["monotonic_ns"] if self.last else None,
                "last_cpu_time_ns": self.last["cpu_time_ns"] if self.last else None,
                "sampled_peak_rss_bytes": self.peak_rss,
                "sampled_peak_cpu_percent_one_core": self.peak_cpu}
