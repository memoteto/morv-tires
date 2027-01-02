"""Open the live database at startup: safe open, migrations, pre-upgrade backup."""
from pathlib import Path

from morv.infra import backup, paths
from morv.infra.db.connection import open_db, resolve_license_gate
from morv.infra.db.migrator import migrate, pending
from morv.infra.license_gate import LicenseGate
from morv.infra.logs import log


def open_main_db(path: Path | None = None, *, license_gate: LicenseGate | None = None):
    p = Path(path) if path else paths.db_path()
    backup.recover_interrupted_restore(p)           # An interrupted swap is finished or undone before any open
    license_gate = resolve_license_gate(p, license_gate)
    con = open_db(p, create=True, license_gate=license_gate, owned_folder=path is None)
    folder = p.parent / "backups"
    try:
        if license_gate is not None and pending(con):
            license_gate.require_write()
        migrate(con, before_apply=lambda: _pre_migration_backup(con, folder))
        _discard_plain_copies(folder)
        return con
    except BaseException:
        con.close()
        raise


def _discard_plain_copies(folder: Path) -> None:
    """Unencrypted pre-upgrade copies, including older failed ones, go once an upgrade succeeds."""
    for copy in folder.glob("morv_tires_*_pre_migration.db"):
        copy.unlink(missing_ok=True)
        for side in folder.glob(copy.name + ".snapshot*"):   # sidecar files the snapshot leaves behind
            side.unlink(missing_ok=True)


def _pre_migration_backup(con, folder: Path) -> None:
    try:
        backup.create_backup(con, "pre_migration", folder)
    except backup.BackupError as e:
        log.warning("تعذّرت النسخة المشفّرة قبل الترقية (%s)؛ تُؤخذ نسخة محلية عادية", e)
        backup.create_backup(con, "pre_migration", folder, plain=True)
