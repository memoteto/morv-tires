"""Safe database opening and the one transaction helper."""
import os
import shutil
import sqlite3
import tempfile
import threading
import weakref
from contextlib import closing, contextmanager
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


_connections = weakref.WeakSet()
_connections_lock = threading.RLock()


class _ShopConnection(sqlite3.Connection):
    def track(self, path):
        self.file_id = _file_id(path)
        with _connections_lock:
            _connections.add(self)
        return self

    def close(self):
        super().close()
        with _connections_lock:
            _connections.discard(self)


class _LicensedConnection(_ShopConnection):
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


def _file_id(path):
    info = path.stat()
    return info.st_dev, info.st_ino, path.resolve()


def _opened(path):
    key = _file_id(path)
    with _connections_lock:
        return any(con.file_id == key for con in _connections)


def _stamp(path):
    try:
        info = path.lstat()
    except FileNotFoundError:
        return None
    return info.st_dev, info.st_ino, info.st_size, info.st_mtime_ns, info.st_ctime_ns


def _check_path(path):
    if path.name.lower() in FORBIDDEN_NAMES:
        raise UnsafeDatabase(f"رفض فتح قاعدة البرنامج القديم: {path}")
    private_files.inspect_database(path)


def _readonly(path, **options):
    _check_path(path)
    return sqlite3.connect(path.absolute().as_uri() + "?mode=ro", uri=True, **options)


@contextmanager
def inspection(path):
    """Probe an unadmitted file on a private copy including recovery data, never its SHM."""
    path = Path(path)
    _check_path(path)
    if _opened(path):
        # Never open or close raw file descriptors beside an active POSIX SQLite connection.
        with closing(_readonly(path)) as con:
            yield con
        return
    main, wal, _, journal = private_files.database_files(path)
    sources = main, wal, journal
    with tempfile.TemporaryDirectory(prefix="morv-inspect-") as folder:
        target = private_files.directory(folder) / "probe.db"
        destinations = private_files.database_files(target)
        for _ in range(3):
            before = tuple(map(_stamp, sources))
            if before[0] is None:
                raise FileNotFoundError(path)
            try:
                for src, dst, stamp in zip(sources, (target, destinations[1], destinations[3]), before, strict=True):
                    if stamp is None:
                        dst.unlink(missing_ok=True)
                        continue
                    private_files.inspect_existing(src)
                    with src.open("rb") as inp, private_files.open_output(dst) as out:
                        if not os.path.samestat(src.lstat(), os.fstat(inp.fileno())) or _stamp(src) != stamp:
                            raise sqlite3.OperationalError("database changed during inspection")
                        shutil.copyfileobj(inp, out, 1024 * 1024)
            except FileNotFoundError:
                continue
            if before == tuple(map(_stamp, sources)):
                break
        else:
            raise sqlite3.OperationalError("database busy during inspection")
        # A hot rollback journal can require recovery on the disposable copy.
        with closing(sqlite3.connect(target, isolation_level=None)) as con:
            con.execute("PRAGMA query_only=ON")
            yield con
        if before != tuple(map(_stamp, sources)):
            raise sqlite3.OperationalError("database changed during inspection")


def _identity(con):
    row = con.execute("SELECT type FROM sqlite_master WHERE name='app_meta'").fetchone()
    if row != ("table",):
        return None, not con.execute("SELECT 1 FROM sqlite_master LIMIT 1").fetchone()
    try:
        row = con.execute("SELECT v FROM app_meta WHERE k='app_id'").fetchone()
    except sqlite3.OperationalError as error:
        if "no such column" not in str(error).lower():
            raise
        return None, False
    return (row[0] if row else None), False


def read_app_id(path: Path):
    with inspection(path) as con:
        return _identity(con)[0]


def _is_empty(path: Path) -> bool:
    with inspection(path) as con:
        return _identity(con)[1]


def require_shop(path, *, create=False):
    with inspection(path) as con:
        app, empty = _identity(con)
    if app != APP_ID and not (create and empty):
        raise UnsafeDatabase(f"هذه ليست قاعدة Morv Tires، تم الرفض: {path}")
    return not empty


def open_db(path, create: bool = False, *, license_gate: LicenseGate | None = None,
            owned_folder=False) -> sqlite3.Connection:
    p = Path(path)
    _check_path(p)
    license_gate = resolve_license_gate(p, license_gate)
    exists = p.exists() and p.stat().st_size > 0
    if not exists and not create:
        raise FileNotFoundError(p)
    established = exists and require_shop(p, create=create)
    if license_gate is not None and not established:
        license_gate.require_write()
    options = ({"cached_statements": 0, "factory": _LicensedConnection}
               if license_gate is not None else {"factory": _ShopConnection})
    if owned_folder:
        private_files.directory(p.parent)
    private_files.prepare_database(p)
    con = sqlite3.connect(p, isolation_level=None, **options)
    try:
        _apply_pragmas(con)
        if license_gate is not None:
            # Authorization happens at prepare time, so guarded statements must never be cached.
            con.install_gate(license_gate)
        return con.track(p)
    except BaseException:
        con.close()
        raise


def db_path(con: sqlite3.Connection) -> str:
    """File behind an open connection, or an empty string for an in-memory database."""
    return con.execute("PRAGMA database_list").fetchone()[2] or ""


def open_reader(path) -> sqlite3.Connection:
    """Short-lived read-only connection for one background fetch; the caller closes it."""
    p = Path(path)
    _check_path(p)
    if not _opened(p):
        require_shop(p)
    con = _readonly(p, factory=_ShopConnection)
    try:
        con.execute("PRAGMA query_only=ON")
        con.execute("PRAGMA busy_timeout=3000")
        return con.track(p)
    except BaseException:
        con.close()
        raise
