"""Runs the scheduled backup on a connection of its own, so no connection ever crosses a thread."""
import threading
import time
import weakref

from morv.infra import backup, backup_auto, paths
from morv.infra.db.connection import open_db
from morv.infra.license_gate import LicenseGate
from morv.infra.logs import log

CLOSING_LIMIT_SECONDS = 30      # Longest the window waits for the backup due at closing
AUTO_STOP_LIMIT_SECONDS = 60    # Longest a restore, logout or closing waits for a running work-time copy to stop


def run_scheduled_alone(username: str | None = None, *, license_gate: LicenseGate | None = None,
                        closing: bool = False, settled=None) -> list[str]:
    con = open_db(paths.db_path(), license_gate=license_gate)
    try:
        return backup.run_scheduled(con, username, closing=closing, settled=settled)
    finally:
        con.close()


def run_auto_alone(username: str | None = None, *, license_gate: LicenseGate | None = None,
                   cancel: threading.Event | None = None) -> list[str]:
    """The work-time copy on a connection of its own, off the window's thread.

    A connection that cannot be opened, or a status that cannot be written, is raised to the caller: the copy's
    own failures are recorded in the data, these cannot be, so the caller must show them.
    """
    con = open_db(paths.db_path(), license_gate=license_gate)
    try:
        return backup_auto.run_if_due(con, username, cancel=cancel)
    finally:
        con.close()


_jobs: "weakref.WeakSet[AutoBackup]" = weakref.WeakSet()


class AutoBackup:
    """One work-time copy on its own thread: told to stop and waited for, never open-endedly.

    The window, the restore and the closing all go through this one object, so none of them ever swaps, closes
    or restores while the copy still holds a connection to the data or a half-written file.
    """

    def __init__(self, username: str | None, *, license_gate: LicenseGate | None = None):
        self._username = username
        self._license_gate = license_gate
        self._cancel = threading.Event()
        self._done = threading.Event()
        self._thread = threading.Thread(target=self._run, name="auto-backup", daemon=True)
        self.lines: list[str] = []
        self.error: str | None = None       # What stopped it when the data could not record it (no connection...)
        self.cancelled = False
        _jobs.add(self)

    def start(self) -> None:
        backup.register_background(self._thread)       # Until it ends, no session starts and nothing is restored
        self._thread.start()

    def _run(self) -> None:
        try:
            self.lines = run_auto_alone(self._username, license_gate=self._license_gate, cancel=self._cancel)
        except Exception as e:              # noqa: BLE001 - a worker must never take the program down
            log.warning("النسخة التلقائية تعثرت خارج سجل النسخ", exc_info=True)
            self.error = str(e) or type(e).__name__
            self.lines = [f"تعذّرت النسخة التلقائية: {self.error}"]
        finally:
            self.cancelled = self._cancel.is_set()
            self._done.set()

    @property
    def running(self) -> bool:
        return self._thread.is_alive() and not self._done.is_set()

    def cancel(self) -> None:
        """Stops it at the next safe point, before anything is published."""
        self._cancel.set()

    def wait(self, seconds: float) -> bool:
        """True once the thread has ended and so holds no connection; False when the time ran out first."""
        if not self._thread.is_alive():
            return True
        self._thread.join(seconds)
        return not self._thread.is_alive()

    def stop(self, limit: float = AUTO_STOP_LIMIT_SECONDS) -> bool:
        """Cancels and waits up to `limit` seconds; False means still running, so nothing may be swapped."""
        self.cancel()
        return self.wait(limit)


def stop_all_background(limit: float = AUTO_STOP_LIMIT_SECONDS) -> bool:
    """Asks every running work-time copy to stop and waits up to `limit`; False means one still runs."""
    for job in list(_jobs):
        job.cancel()
    return backup.wait_background(limit)


def _note(write, license_gate: LicenseGate | None) -> None:
    try:
        con = open_db(paths.db_path(), license_gate=license_gate)
        try:
            write(con)
        finally:
            con.close()
    except Exception:                       # noqa: BLE001 - closing must go on even if the note cannot be written
        log.warning("تعذر تسجيل تعثر نسخة الإغلاق", exc_info=True)


def _note_failure(text: str, username: str | None, license_gate: LicenseGate | None) -> None:
    _note(lambda con: backup.record_closing_failure(con, text, username), license_gate)


class ClosingBackup:
    """The backup due at closing, on a thread of its own; waiting for it is bounded, never open-ended."""

    def __init__(self, username: str | None, *, license_gate: LicenseGate | None = None,
                 limit: float | None = None):
        self._username = username
        self._license_gate = license_gate
        self._limit = CLOSING_LIMIT_SECONDS if limit is None else limit
        self._began = 0.0
        self._done = threading.Event()
        self._settled = threading.Event()
        # A daemon thread cannot hold the program open: a job cut off at exit is the same as a killed one
        self._thread = threading.Thread(target=self._run, name="closing-backup", daemon=True)
        self.lines: list[str] = []
        self.timed_out = False

    def start(self) -> None:
        self._began = time.monotonic()
        backup.register_background(self._thread)       # The gate that blocks a new session or a swap sees it too
        self._thread.start()

    def _run(self) -> None:
        try:
            self.lines = run_scheduled_alone(self._username, license_gate=self._license_gate,
                                             closing=True, settled=self._settled)
        except Exception as e:              # noqa: BLE001 - a worker must never take the program down
            log.warning("نسخة الإغلاق تعثرت: %s", e, exc_info=True)
            if not self._settled.is_set():
                _note_failure(backup.CLOSING_FAILED, self._username, self._license_gate)
        finally:
            for line in self.lines:
                log.info("نسخ الإغلاق: %s", line)
            self._settled.set()
            self._done.set()

    def wait(self, seconds: float) -> bool:
        """True once the job is over or its time limit has run out; what is then unfinished goes on record."""
        if self._done.wait(seconds):
            return True
        if time.monotonic() - self._began < self._limit:
            return False
        if not self.timed_out:
            self.timed_out = True
            if not self._settled.is_set():
                _note_failure(backup.CLOSING_LATE, self._username, self._license_gate)
            elif backup.usb_copy_running():     # The daily is safe; the flash copy is what the cut-off leaves unfinished
                _note(lambda con: backup.record_usb_failure(con, self._username), self._license_gate)
        return True
