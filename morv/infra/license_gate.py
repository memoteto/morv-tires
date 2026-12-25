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


# Fixed infrastructure statements only; no business table is admitted.
MAINTENANCE_SCOPES = frozenset(("login", "password", "backup_record", "backup_setting", "backup_failure",
                                "preference"))


def _maintenance_authorize(scope, action, table, column, database, source) -> int:
    if action == sqlite3.SQLITE_TRANSACTION and table == "COMMIT":
        return sqlite3.SQLITE_OK
    if database != "main" or source is not None:
        return sqlite3.SQLITE_DENY
    allowed = False
    if scope in ("login", "password"):
        columns = {"failed_count", "locked_until"}
        columns |= {"last_login_at"} if scope == "login" else {"pw_hash", "must_change_pw"}
        allowed = ((action == sqlite3.SQLITE_UPDATE and table == "users" and column in columns)
                   or (action == sqlite3.SQLITE_INSERT and table == "audit_log"))
    elif scope == "backup_record":
        allowed = action == sqlite3.SQLITE_INSERT and table == "backup_runs"
    elif scope in ("backup_setting", "backup_failure", "preference"):
        allowed = table == "settings" and (action == sqlite3.SQLITE_INSERT or
                                           (action == sqlite3.SQLITE_UPDATE and column in ("value", "updated_at")))
        # A failed closing copy and its retry marker are one unit, so the run row may join the setting write
        allowed = allowed or (scope == "backup_failure" and action == sqlite3.SQLITE_INSERT and table == "backup_runs")
        # A preference change is audited with the setting; nothing else may be written to the trail here
        allowed = allowed or (scope == "preference" and action == sqlite3.SQLITE_INSERT and table == "audit_log")
    return sqlite3.SQLITE_OK if allowed else sqlite3.SQLITE_DENY


class LicenseGate:
    def __init__(self, store: LicenseStore):
        self._store = store
        self._lock = RLock()

    @property
    def device(self) -> str:
        return self._store.device

    def activate(self, token: str):
        with self._lock:
            return self._store.activate(token)

    def status(self):
        with self._lock:
            return self._store.check()

    def require_write(self) -> None:
        if self.status().state != "active":
            raise LicenseError("انتهت صلاحية الترخيص أو يلزم تصحيح ساعة الجهاز؛ البيانات للقراءة فقط")

    def can_write(self) -> bool:
        try:
            self.require_write()
        except (LicenseError, OSError):
            return False
        return True

    def authorize(self, action, first, second, database, source, *, maintenance=None) -> int:
        if action in _READ_ACTIONS:
            return sqlite3.SQLITE_OK
        if action == sqlite3.SQLITE_TRANSACTION and first in ("BEGIN", "ROLLBACK"):
            return sqlite3.SQLITE_OK
        if action == sqlite3.SQLITE_PRAGMA and (first in _READ_PRAGMAS or
                                                 (first in _READ_NO_ARGUMENT and second is None)):
            return sqlite3.SQLITE_OK
        if maintenance is not None:
            return _maintenance_authorize(maintenance, action, first, second, database, source)
        # File attachment is not needed by the live connection and can open an unguarded write path.
        if action in (sqlite3.SQLITE_ATTACH, sqlite3.SQLITE_DETACH, sqlite3.SQLITE_SAVEPOINT):
            return sqlite3.SQLITE_DENY
        try:
            self.require_write()
        except (LicenseError, OSError):
            return sqlite3.SQLITE_DENY
        return sqlite3.SQLITE_OK


@contextmanager
def owned_gate(trusted_public_key: bytes, *, wait: float = 0.0):
    """Keep a single runtime owner of activation state, independent of the shop folder."""
    path = license_state.state_path()
    try:
        path.parent.mkdir(parents=True, exist_ok=True, mode=0o700)
    except OSError as e:
        raise LicenseError("تعذّر فتح مجلد الترخيص") from e
    with instance_lock.scoped_lock(path.parent, "activation.lock", wait=wait) as acquired:
        if not acquired:
            raise LicenseError("نسخة أخرى من البرنامج تتحقق من الترخيص على هذا الجهاز")
        yield LicenseGate(LicenseStore(trusted_public_key, license_state.device_code(), path))
