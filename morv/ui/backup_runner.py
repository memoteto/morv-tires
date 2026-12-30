"""Takes the scheduled backup in a worker thread so the window keeps painting while it runs."""
from PySide6.QtCore import QThread, Signal

from morv.infra import backup_job
from morv.infra.license_gate import LicenseGate


class BackupRunner(QThread):
    done = Signal(list)

    def __init__(self, username: str | None, parent=None, *, license_gate: LicenseGate | None = None):
        super().__init__(parent)
        self._username = username
        self._license_gate = license_gate
        self.lines: list[str] = []

    def run(self) -> None:
        try:
            self.lines = backup_job.run_scheduled_alone(self._username, license_gate=self._license_gate)
        except Exception as e:           # noqa: BLE001 - a worker must never take the program down
            self.lines = [f"تعذّر النسخ المجدول: {e}"]
        self.done.emit(self.lines)


class AutoBackupRunner(QThread):
    """The work-time copy: its own connection and thread, so the till never waits for it."""
    done = Signal(list)

    def __init__(self, username: str | None, parent=None, *, license_gate: LicenseGate | None = None):
        super().__init__(parent)
        self._username = username
        self._license_gate = license_gate
        self.lines: list[str] = []

    def run(self) -> None:
        try:
            self.lines = backup_job.run_auto_alone(self._username, license_gate=self._license_gate)
        except Exception as e:           # noqa: BLE001 - a worker must never take the program down
            self.lines = [f"تعذّرت النسخة التلقائية: {e}"]
        self.done.emit(self.lines)
