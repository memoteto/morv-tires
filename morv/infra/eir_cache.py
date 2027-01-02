"""Persistent EIR schedule cache in its own SQLite file; any fault degrades to direct computation."""
import os
import sqlite3
import sys
import threading
from datetime import date, datetime, timedelta
from pathlib import Path

from morv.core import eir_codec
from morv.infra import paths, private_files
from morv.infra.db.connection import UnsafeDatabase, inspection, transaction

FILE = "eir.db"
MAX_ROWS = 50_000
MAX_BYTES = 128 * 1024 * 1024
STALE_DAYS = 30
KEEP_CORRUPT = 2
_SCHEMA = ("CREATE TABLE IF NOT EXISTS eir_schedules (k BLOB PRIMARY KEY, body BLOB NOT NULL, "
           "digest BLOB NOT NULL, used TEXT NOT NULL) WITHOUT ROWID")
_TRANSIENT = ("locked", "busy", "unable to open", "no such table", "readonly")


def cache_dir() -> Path:
    folder = paths.data_dir() / "cache"
    if private_files.inspect_existing(folder, directory=True) and (folder / FILE).exists():
        return folder
    return private_files.directory(folder)


def cache_path() -> Path:
    return cache_dir() / FILE


def _sidecars(path: Path) -> list[Path]:
    return [path, path.with_name(path.name + "-wal"), path.with_name(path.name + "-shm")]


def total_bytes(path: Path | None = None) -> int:
    """File, WAL, shared memory and quarantined copies: what the cache really occupies on disk."""
    path = path or cache_path()
    files = [f for f in _sidecars(path)] + list(path.parent.glob("eir.corrupt-*"))
    return sum(f.stat().st_size for f in files if f.exists())


def is_transient(error: sqlite3.Error) -> bool:
    return isinstance(error, sqlite3.OperationalError) and any(t in str(error).lower() for t in _TRANSIENT)


def _check_cache(path):
    private_files.inspect_database(path)
    if not path.exists() or not path.stat().st_size:
        return
    with inspection(path) as con:
        tables = con.execute("SELECT name FROM sqlite_master WHERE type='table'").fetchall()
        if tables != [("eir_schedules",)]:
            raise UnsafeDatabase("ملف ذاكرة التقسيط يخص قاعدة أخرى")


class Store:
    """Read-only side used by reports; it never writes, and a damaged file switches it off for the session."""

    def __init__(self, path: Path | None = None) -> None:
        self.path = Path(path) if path else cache_path()
        self.disabled = False
        self.rejected = 0
        self._local = threading.local()
        self._open: list[sqlite3.Connection] = []
        self._lock = threading.Lock()

    def _connection(self) -> sqlite3.Connection:
        con = getattr(self._local, "con", None)
        if con is None:
            _check_cache(self.path)
            con = sqlite3.connect(f"{self.path.resolve().as_uri()}?mode=ro", uri=True, check_same_thread=False)
            con.execute("PRAGMA query_only=ON")
            con.execute("PRAGMA busy_timeout=500")
            self._local.con = con
            with self._lock:
                self._open.append(con)
        return con

    def get(self, key):
        """The stored schedule for a `(financed, start, rows)` key, or None for a miss or any fault."""
        if self.disabled:
            return None
        try:
            if not self.path.exists():
                return None
            financed, start, rows = key
            row = self._connection().execute("SELECT body, digest FROM eir_schedules WHERE k = ?",
                                             (eir_codec.schedule_key(financed, start, rows),)).fetchone()
            if row is None:
                return None
            return eir_codec.decode(row[0], row[1], financed, start, rows)
        except eir_codec.CorruptSchedule:
            self.rejected += 1
        except sqlite3.Error as exc:
            if not is_transient(exc):
                self.disabled = True
                self.close()        # release the damaged file so the worker can set it aside (Windows locks it)
        except OSError:
            pass                      # an inaccessible cache is a temporary miss
        except Exception:       # noqa: BLE001 - whatever a damaged row or an odd key does, reports compute directly
            self.rejected += 1
        return None

    def close(self) -> None:
        with self._lock:
            connections, self._open = self._open, []
        for con in connections:
            try:
                con.close()
            except sqlite3.Error:
                pass
        self._local = threading.local()


def _stamp() -> str:
    return datetime.now().strftime("%Y%m%d_%H%M%S_%f")


def quarantine(path: Path) -> Path:
    """Set a damaged cache aside (the newest few are kept) so a fresh one can be built."""
    target = path.with_name(f"eir.corrupt-{_stamp()}.db")
    os.replace(path, target)
    for extra in _sidecars(path)[1:]:
        extra.unlink(missing_ok=True)
    for old in sorted(path.parent.glob("eir.corrupt-*"))[:-KEEP_CORRUPT]:
        old.unlink(missing_ok=True)
    return target


def open_writer(path: Path | None = None) -> sqlite3.Connection:
    """Writer connection for the worker process; a corrupt file is quarantined, a busy one raises."""
    path = Path(path) if path else cache_path()
    for attempt in (1, 2):
        fresh = not path.exists()
        try:
            _check_cache(path)
        except sqlite3.DatabaseError as error:
            if (getattr(error, "sqlite_errorcode", 0) & 255) not in (sqlite3.SQLITE_CORRUPT, sqlite3.SQLITE_NOTADB):
                raise
            quarantine(path)
            continue
        private_files.prepare_database(path)
        con = sqlite3.connect(path, isolation_level=None, timeout=5)
        try:
            if fresh:
                con.execute("PRAGMA auto_vacuum=INCREMENTAL")
            con.execute("PRAGMA journal_mode=WAL")
            con.execute("PRAGMA synchronous=NORMAL")
            con.execute(_SCHEMA)
            if con.execute("PRAGMA user_version").fetchone()[0] != eir_codec.VERSION:
                with transaction(con):
                    con.execute("DELETE FROM eir_schedules")
                    con.execute(f"PRAGMA user_version={int(eir_codec.VERSION)}")
            if not sys.platform.startswith("win"):
                path.chmod(0o600)
            return con
        except sqlite3.Error as exc:
            con.close()
            if (getattr(exc, "sqlite_errorcode", 0) & 255) not in (sqlite3.SQLITE_CORRUPT, sqlite3.SQLITE_NOTADB) or attempt == 2:
                raise
            quarantine(path)
    raise AssertionError("unreachable")


def entry(key: bytes, financed: int, start: str, rows):
    """Row to store for one computed schedule, or None when it does not encode within bounds."""
    from morv.core import eir
    schedule = eir.calculate(financed, start, rows)
    body, digest = eir_codec.encode(schedule)
    return (key, body, digest) if len(body) <= eir_codec.MAX_BODY else None


def valid(con: sqlite3.Connection, key: bytes, financed: int, start: str, rows) -> bool:
    row = con.execute("SELECT body, digest FROM eir_schedules WHERE k = ?", (key,)).fetchone()
    if row is None:
        return False
    try:
        eir_codec.decode(row[0], row[1], financed, start, rows)
    except eir_codec.CorruptSchedule:
        return False
    return True


def store_many(con: sqlite3.Connection, items, today: str | None = None) -> None:
    today = today or date.today().isoformat()
    with transaction(con):
        con.executemany("INSERT OR REPLACE INTO eir_schedules (k, body, digest, used) VALUES (?, ?, ?, ?)",
                        [(k, b, d, today) for k, b, d in items])


def touch(con: sqlite3.Connection, keys, today: str | None = None) -> None:
    today = today or date.today().isoformat()
    with transaction(con):
        con.executemany("UPDATE eir_schedules SET used = ? WHERE k = ? AND used <> ?", [(today, k, today) for k in keys])


def over_caps(con: sqlite3.Connection, path: Path | None = None) -> bool:
    return (con.execute("SELECT count(*) FROM eir_schedules").fetchone()[0] > MAX_ROWS
            or total_bytes(path) > MAX_BYTES)


def trim(con: sqlite3.Connection, live: set[bytes], today: str | None = None, *,
         max_rows: int | None = None, max_bytes: int | None = None, path: Path | None = None) -> int:
    """Drop old unused entries, then the oldest until both the row and the byte caps hold."""
    max_rows = MAX_ROWS if max_rows is None else max_rows
    max_bytes = MAX_BYTES if max_bytes is None else max_bytes
    today_day = date.fromisoformat(today) if today else date.today()
    cutoff = (today_day - timedelta(days=STALE_DAYS)).isoformat()
    doomed = [k for (k,) in con.execute("SELECT k FROM eir_schedules WHERE used < ?", (cutoff,)) if k not in live]
    removed = _delete(con, doomed)
    count = con.execute("SELECT count(*) FROM eir_schedules").fetchone()[0]
    if count > max_rows:
        stale = [k for (k,) in con.execute("SELECT k FROM eir_schedules ORDER BY used LIMIT ?", (count - max_rows,))]
        removed += _delete(con, stale)
    path = Path(path) if path else cache_path()
    con.execute("PRAGMA wal_checkpoint(TRUNCATE)")
    for copy in sorted(path.parent.glob("eir.corrupt-*")):      # diagnostics go before live entries
        if total_bytes(path) <= max_bytes:
            break
        copy.unlink(missing_ok=True)
    while total_bytes(path) > max_bytes:
        oldest = [k for (k,) in con.execute("SELECT k FROM eir_schedules ORDER BY used LIMIT 1000")]
        if not oldest:
            break
        removed += _delete(con, oldest)
        con.execute("PRAGMA incremental_vacuum").fetchall()      # steps only when drained
        con.execute("PRAGMA wal_checkpoint(TRUNCATE)")
    con.execute("PRAGMA incremental_vacuum").fetchall()      # steps only when drained
    con.execute("PRAGMA wal_checkpoint(TRUNCATE)")
    return removed


def _delete(con: sqlite3.Connection, keys) -> int:
    for i in range(0, len(keys), 500):
        with transaction(con):
            con.executemany("DELETE FROM eir_schedules WHERE k = ?", [(k,) for k in keys[i:i + 500]])
    return len(keys)


STORE: Store | None = None


def enable() -> None:
    """Let report reads consult the cache file; harmless when it does not exist yet."""
    from morv.infra import schedule_cache
    global STORE
    if STORE is None:
        try:
            STORE = Store()
        except OSError:
            # An unavailable optional cache must not prevent login.
            pass
    schedule_cache.SHARED.store = STORE


def disable() -> None:
    from morv.infra import schedule_cache
    global STORE
    schedule_cache.SHARED.store = None
    if STORE is not None:
        STORE.close()
        STORE = None


def close_reads() -> None:
    """Close report-side connections to the cache file (they reopen on demand)."""
    if STORE is not None:
        STORE.close()
