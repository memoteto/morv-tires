"""Authorize live SQLite writes only while a signed license permits them."""
import sqlite3
from contextlib import contextmanager
from threading import RLock

from morv.core.licensing import LicenseError
from morv.infra import instance_lock, license_state
from morv.infra.license_state import LicenseStore

_READ_ACTIONS = frozenset((sqlite3.SQLITE_SELECT, sqlite3.SQLITE_READ, sqlite3.SQLITE_FUNCTION,
                           sqlite3.SQLITE_RECURSIVE))
_READ_PRAGMAS = frozenset(("table_info", "table_xinfo", "index_info", "index_xinfo",
                           "index_list", "foreign_key_list", "foreign_key_check",
                           "integrity_check", "quick_check"))
_READ_NO_ARGUMENT = frozenset(("database_list", "user_version", "schema_version",
                               "foreign_keys", "query_only", "journal_mode", "page_count",
                               "freelist_count", "data_version", "application_id"))


class LicenseGate:
    def __init__(self, store: LicenseStore):
        self._store = store
        self._lock = RLock()

    def activate(self, token: str):
        with self._lock:
            return self._store.activate(token)

    def status(self):
        with self._lock:
            return self._store.check()

    def require_write(self) -> None:
        if self.status().state != "active":
            raise LicenseError("انتهت صلاحية الترخيص أو يلزم تصحيح ساعة الجهاز؛ البيانات للقراءة فقط")

    def authorize(self, action, first, second, database, source) -> int:
        if action in _READ_ACTIONS:
            return sqlite3.SQLITE_OK
        if action == sqlite3.SQLITE_TRANSACTION and first in ("BEGIN", "ROLLBACK"):
            return sqlite3.SQLITE_OK
        if action == sqlite3.SQLITE_PRAGMA and (first in _READ_PRAGMAS or
                                                 (first in _READ_NO_ARGUMENT and second is None)):
            return sqlite3.SQLITE_OK
        # File attachment is not needed by the live connection and can open an unguarded write path.
        if action in (sqlite3.SQLITE_ATTACH, sqlite3.SQLITE_DETACH, sqlite3.SQLITE_SAVEPOINT):
            return sqlite3.SQLITE_DENY
        try:
            self.require_write()
        except (LicenseError, OSError):
            return sqlite3.SQLITE_DENY
        return sqlite3.SQLITE_OK


@contextmanager
def owned_gate(trusted_public_key: bytes):
    """Keep a single runtime owner of activation state, independent of the shop folder."""
    path = license_state.state_path()
    try:
        path.parent.mkdir(parents=True, exist_ok=True, mode=0o700)
    except OSError as e:
        raise LicenseError("تعذّر فتح مجلد الترخيص") from e
    with instance_lock.scoped_lock(path.parent, "activation.lock") as acquired:
        if not acquired:
            raise LicenseError("نسخة أخرى من البرنامج تتحقق من الترخيص على هذا الجهاز")
        yield LicenseGate(LicenseStore(trusted_public_key, license_state.device_code(), path))
