"""Runs the scheduled backup on a connection of its own, so no connection ever crosses a thread."""
import threading
import time

from morv.infra import backup, backup_auto, paths
from morv.infra.db.connection import open_db
from morv.infra.license_gate import LicenseGate
from morv.infra.logs import log

CLOSING_LIMIT_SECONDS = 30      # Longest the window waits for the backup due at closing


def run_scheduled_alone(username: str | None = None, *, license_gate: LicenseGate | None = None,
                        closing: bool = False, settled=None) -> list[str]:
    con = open_db(paths.db_path(), license_gate=license_gate)
    try:
        return backup.run_scheduled(con, username, closing=closing, settled=settled)
    finally:
        con.close()


def run_auto_alone(username: str | None = None, *, license_gate: LicenseGate | None = None) -> list[str]:
    """The work-time copy on a connection of its own, off the window's thread."""
    con = open_db(paths.db_path(), license_gate=license_gate)
    try:
        return backup_auto.run_if_due(con, username)
    finally:
        con.close()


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
