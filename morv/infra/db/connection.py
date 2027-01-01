"""Safe database opening and the one transaction helper."""
import sqlite3
from contextlib import contextmanager
from pathlib import Path

from morv import APP_ID
from morv.core.licensing import LicenseError
from morv.infra import private_files
from morv.infra.license_gate import MAINTENANCE_SCOPES, LicenseGate

FORBIDDEN_NAMES = {"tire_shop_live.db"}


# sqlite3 raises this on a closed connection; renamed here so the UI need not import sqlite3
ClosedDatabase = sqlite3.ProgrammingError
DatabaseFailure = sqlite3.Error


class UnsafeDatabase(RuntimeError):
    """A database file that is not this program's: always refused."""


class NestedTransaction(RuntimeError):
    """A transaction inside an open one: a bug, caught before it corrupts data."""


_live_license: tuple[Path, LicenseGate] | None = None


@contextmanager
def bind_live_license(path, gate: LicenseGate | None):
    """Keep the same gate for every writer of the owned shop, including worker threads."""
    global _live_license
    if gate is None:
        yield
        return
    if _live_license is not None:
        raise LicenseError("حماية قاعدة المحل مفعّلة بالفعل")
    _live_license = (Path(path).resolve(), gate)
    try:
        yield
    finally:
        _live_license = None


def resolve_license_gate(path, gate: LicenseGate | None = None) -> LicenseGate | None:
    bound = _live_license
    if bound is not None and Path(path).resolve() == bound[0]:
        if gate is not None and gate is not bound[1]:
            raise LicenseError("لا يمكن تبديل حماية قاعدة المحل أثناء التشغيل")
        return bound[1]
    return gate


class _LicensedConnection(sqlite3.Connection):
    def install_gate(self, gate: LicenseGate) -> None:
        self._license_gate = gate
        self._maintenance = None
        self.set_authorizer(self._authorize)

    def _authorize(self, action, first, second, database, source):
        return self._license_gate.authorize(action, first, second, database, source,
                                            maintenance=self._maintenance)


def connection_gate(con) -> LicenseGate | None:
    if isinstance(con, _LicensedConnection):
        return con._license_gate
    if _live_license is not None:
        path = db_path(con)
        if path:
            return resolve_license_gate(path)
    return None


def license_readonly(con) -> bool:
    gate = connection_gate(con)
    return gate is not None and not gate.can_write()


def require_connection_write(con) -> None:
    gate = connection_gate(con)
    if gate is not None:
        gate.require_write()


@contextmanager
def _license_maintenance(con, scope: str):
    """Never admit a maintenance transaction containing earlier business writes."""
    if scope not in MAINTENANCE_SCOPES:
        raise ValueError("unknown license maintenance operation")
    if not isinstance(con, _LicensedConnection):
        yield
        return
    if con.in_transaction or con._maintenance is not None:
        raise NestedTransaction("لا يمكن تنفيذ صيانة الترخيص داخل معاملة مفتوحة")
    con._maintenance = scope
    try:
        yield
    finally:
        try:
            if con.in_transaction:
                con.rollback()
                raise NestedTransaction("لم تكتمل معاملة الصيانة")
        finally:
            con._maintenance = None


@contextmanager
def transaction(con: sqlite3.Connection):
    if con.in_transaction:
        raise NestedTransaction("معاملة داخل معاملة: استدعِ الدالة من خارج transaction()")
    con.execute("BEGIN IMMEDIATE")
    try:
        yield con
        con.execute("COMMIT")
    except BaseException:
        if con.in_transaction:
            con.execute("ROLLBACK")
        raise


@contextmanager
def read_snapshot(con: sqlite3.Connection):
    """One consistent view for several reads on a reader connection; WAL keeps writers unblocked."""
    if con.in_transaction:
        raise NestedTransaction("لقطة قراءة داخل معاملة: استدعِ الدالة من خارج transaction()")
    con.execute("BEGIN")
    try:
        yield con
    finally:
        if con.in_transaction:
            con.execute("ROLLBACK")


def _apply_pragmas(con: sqlite3.Connection) -> None:
    con.execute("PRAGMA journal_mode=WAL")
    con.execute("PRAGMA synchronous=FULL")
    con.execute("PRAGMA foreign_keys=ON")
    con.execute("PRAGMA recursive_triggers=ON")   # without it INSERT OR REPLACE skips the delete guards
    con.execute("PRAGMA temp_store=MEMORY")
    con.execute("PRAGMA cache_size=-16000")   # about 16 MB of cache
    con.execute("PRAGMA busy_timeout=3000")


def read_app_id(path: Path):
    ro = sqlite3.connect(f"file:{Path(path).as_posix()}?mode=ro", uri=True)
    try:
        row = ro.execute("SELECT v FROM app_meta WHERE k='app_id'").fetchone()
        return row[0] if row else None
    except sqlite3.DatabaseError:
        return None
    finally:
        ro.close()


def _is_empty(path: Path) -> bool:
    ro = sqlite3.connect(f"file:{Path(path).as_posix()}?mode=ro", uri=True)
    try:
        return ro.execute("SELECT count(*) FROM sqlite_master").fetchone()[0] == 0
    except sqlite3.DatabaseError:
        return False      # Corrupt, or not SQLite: never treated as empty, never touched
    finally:
        ro.close()


def open_db(path, create: bool = False, *, license_gate: LicenseGate | None = None) -> sqlite3.Connection:
    p = Path(path)
    license_gate = resolve_license_gate(p, license_gate)
    if p.name.lower() in FORBIDDEN_NAMES:
        raise UnsafeDatabase(f"رفض فتح قاعدة البرنامج القديم: {p}")
    exists = p.exists() and p.stat().st_size > 0
    if not exists and not create:
        raise FileNotFoundError(p)
    # A file with no tables is a creation that failed before; only create may finish it
    if exists and read_app_id(p) != APP_ID and not (create and _is_empty(p)):
        raise UnsafeDatabase(f"هذه ليست قاعدة Morv Tires، تم الرفض: {p}")
    if license_gate is not None and not exists:
        license_gate.require_write()
    options = ({"cached_statements": 0, "factory": _LicensedConnection}
               if license_gate is not None else {})
    # Keep the foreign-database and license guards ahead of any permission change.
    private_files.prepare_database(p)
    con = sqlite3.connect(p, isolation_level=None, **options)
    try:
        _apply_pragmas(con)
        if license_gate is not None:
            # Authorization happens at prepare time, so guarded statements must never be cached.
            con.install_gate(license_gate)
        return con
    except BaseException:
        con.close()
        raise


def db_path(con: sqlite3.Connection) -> str:
    """File behind an open connection, or an empty string for an in-memory database."""
    return con.execute("PRAGMA database_list").fetchone()[2] or ""


def open_reader(path) -> sqlite3.Connection:
    """Short-lived read-only connection for one background fetch; the caller closes it."""
    p = Path(path)
    if p.name.lower() in FORBIDDEN_NAMES:
        raise UnsafeDatabase(f"رفض فتح قاعدة البرنامج القديم: {p}")
    con = sqlite3.connect(f"{p.resolve().as_uri()}?mode=ro", uri=True)
    con.execute("PRAGMA query_only=ON")
    con.execute("PRAGMA busy_timeout=3000")
    return con
