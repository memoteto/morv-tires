"""Runs the scheduled backup on a connection of its own, so no connection ever crosses a thread."""
from morv.core.licensing import LicenseError
from morv.infra import backup, paths
from morv.infra.db.connection import open_db
from morv.infra.license_gate import LicenseGate


def run_scheduled_alone(username: str | None = None, *, license_gate: LicenseGate | None = None) -> list[str]:
    if license_gate is not None:
        try:
            license_gate.require_write()
        except LicenseError as e:
            return [f"لم يبدأ النسخ المجدول: {e}"]
    con = open_db(paths.db_path(), license_gate=license_gate)
    try:
        return backup.run_scheduled(con, username)
    finally:
        con.close()
