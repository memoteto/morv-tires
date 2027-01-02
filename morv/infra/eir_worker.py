"""Background process that prepares EIR schedules into the cache file, and its parent-side controller."""
import atexit
import os
import subprocess
import sys
import time
from pathlib import Path

from morv.core import eir, eir_codec
from morv.infra import eir_cache, instance_lock, paths

FLAG = "--eir-prepare"
PARENT = "--parent="
ONCE = "--once"
BATCH = 20
POLL_SECONDS = 60
TRIM_EVERY = 24 * 3600


def _alive(pid: int) -> bool:
    if sys.platform.startswith("win"):
        import ctypes
        handle = ctypes.windll.kernel32.OpenProcess(0x00100000, False, pid)     # SYNCHRONIZE
        if not handle:
            return False
        try:
            return ctypes.windll.kernel32.WaitForSingleObject(handle, 0) == 0x102   # WAIT_TIMEOUT
        finally:
            ctypes.windll.kernel32.CloseHandle(handle)
    try:
        os.kill(pid, 0)
    except ProcessLookupError:
        return False
    except PermissionError:
        return True
    return True


def _lower_priority() -> None:
    try:
        if sys.platform.startswith("win"):
            import ctypes
            ctypes.windll.kernel32.SetPriorityClass(ctypes.windll.kernel32.GetCurrentProcess(), 0x4000)  # BELOW_NORMAL
        else:
            os.nice(10)
    except OSError:
        pass


def run(*, once: bool = False, parent: int | None = None, poll: float = POLL_SECONDS, batch: int = BATCH,
        db=None) -> int:
    """Prepare missing or damaged schedules for every contract, then only for contracts created later."""
    from morv.infra.db.connection import open_reader
    if not instance_lock.acquire(eir_cache.cache_dir(), name="eir-worker.lock"):
        return 0            # another worker already owns the cache
    _lower_priority()
    db = db or paths.db_path()
    if not Path(db).exists():
        return 0
    reader = open_reader(db)
    try:
        writer = _open_writer(parent, poll)
    except BaseException:
        reader.close()
        raise
    live: set[bytes] = set()
    skipped: set[int] = set()
    last_id, last_trim, recovered = 0, None, False
    try:
        while True:
            if parent is not None and not _alive(parent):
                return 0
            try:
                contracts = reader.execute("SELECT id, financed, contract_date FROM installment_contracts "
                                           "WHERE id > ? ORDER BY id LIMIT ?", (last_id, batch)).fetchall()
                if contracts:
                    _prepare(reader, writer, contracts, live, skipped, parent)
                    last_id = contracts[-1][0]
                    if eir_cache.over_caps(writer):
                        eir_cache.trim(writer, live)
                    continue
            except _Gone:
                return 0
            except eir_cache.sqlite3.Error as exc:
                if eir_cache.is_transient(exc) and not once:
                    time.sleep(min(poll, 5))      # the main database may be locked or mid-restore
                    continue
                if once or recovered or not _damaged(writer):
                    return 1
                recovered = True                  # a damaged cache file is set aside and rebuilt once
                writer.close()
                eir_cache.quarantine(eir_cache.cache_path())
                writer = _open_writer(parent, poll)
                live.clear()
                last_id = 0
                continue
            if last_trim is None or time.monotonic() - last_trim >= TRIM_EVERY:
                last_trim = time.monotonic()
                try:
                    eir_cache.trim(writer, live)
                except eir_cache.sqlite3.Error:
                    pass                      # cleanup is retried on the next cycle or start
            if once:
                return 0
            _sleep(poll, parent)
    finally:
        reader.close()
        writer.close()


class _Gone(Exception):
    pass


def _damaged(writer) -> bool:
    try:
        return writer.execute("PRAGMA quick_check").fetchone()[0] != "ok"
    except eir_cache.sqlite3.Error:
        return True


def _open_writer(parent, poll):
    while True:
        try:
            return eir_cache.open_writer()
        except eir_cache.sqlite3.Error as exc:
            if not eir_cache.is_transient(exc) or (parent is not None and not _alive(parent)):
                raise
            time.sleep(min(poll, 5))


def _sleep(seconds: float, parent) -> None:
    end = time.monotonic() + seconds
    while time.monotonic() < end:
        if parent is not None and not _alive(parent):
            return
        time.sleep(min(1.0, seconds))


def _prepare(reader, writer, contracts, live, skipped, parent) -> None:
    """Compute outside any write transaction, then store the whole batch in one short one."""
    fresh, seen = [], []
    for cid, financed, start in contracts:
        rows = reader.execute("SELECT due_date, amount FROM installment_rows WHERE contract_id = ? ORDER BY no",
                              (cid,)).fetchall()
        key = eir_codec.schedule_key(financed, start, rows)
        live.add(key)
        if eir_cache.valid(writer, key, financed, start, rows):
            seen.append(key)
            continue
        if parent is not None and not _alive(parent):
            raise _Gone
        try:
            item = eir_cache.entry(key, financed, start, rows)
        except eir.EirError:
            item = None
        if item is not None:
            fresh.append(item)
        else:
            skipped.add(cid)
    if fresh:
        eir_cache.store_many(writer, fresh)
    if seen:
        eir_cache.touch(writer, seen)


def main(argv: list[str]) -> int:
    parent = next((int(a[len(PARENT):]) for a in argv if a.startswith(PARENT) and a[len(PARENT):].isdigit()), None)
    try:
        return run(once=ONCE in argv, parent=parent)
    except Exception:       # noqa: BLE001 - a helper must end quietly; the next start tries again
        return 1


def _command() -> list[str]:
    return [sys.executable] if getattr(sys, "frozen", False) else [sys.executable, sys.argv[0]]


class Preparer:
    """Parent-side handle: starts the helper, and always stops it before the database changes hands."""

    def __init__(self, command: list[str] | None = None) -> None:
        self.command = command
        self.process: subprocess.Popen | None = None
        atexit.register(self.stop)

    @property
    def running(self) -> bool:
        return self.process is not None and self.process.poll() is None

    def start(self) -> bool:
        if self.running:
            return True
        args = [*(self.command or _command()), FLAG, f"{PARENT}{os.getpid()}"]
        flags = 0
        if sys.platform.startswith("win"):
            flags = subprocess.BELOW_NORMAL_PRIORITY_CLASS | subprocess.CREATE_NO_WINDOW
        try:
            self.process = subprocess.Popen(args, stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL,
                                            stderr=subprocess.DEVNULL, creationflags=flags)
        except OSError:
            self.process = None
            return False
        return True

    def stop(self, timeout: float = 5.0) -> None:
        process, self.process = self.process, None
        eir_cache.close_reads()
        if process is None or process.poll() is not None:
            return
        process.terminate()
        try:
            process.wait(timeout)
        except subprocess.TimeoutExpired:
            process.kill()
            process.wait()
