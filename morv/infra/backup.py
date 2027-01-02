"""Backup engine: encrypted copies, retention, USB, restore test and real restore."""
import errno
import hashlib
import hmac
import json
import os
import re
import shutil
import sqlite3
import stat
import tempfile
import threading
import time
from contextlib import closing
from dataclasses import dataclass, replace
from datetime import datetime, timedelta
from pathlib import Path
from uuid import uuid4

from morv import APP_ID
from morv.core import security
from morv.core.licensing import LicenseError
from morv.core.text import ltr
from morv.infra import instance_lock, keystore, paths, private_files, settings, vault
from morv.infra import users as users_db
from morv.infra.db import migrator
from morv.infra.db.connection import (UnsafeDatabase, inspection, require_shop,
                                     _license_maintenance, db_path, license_readonly, open_db, open_reader,
                                     read_snapshot, require_connection_write, resolve_license_gate, transaction)
from morv.infra.license_gate import LicenseGate
from morv.infra.logs import log
from morv.infra.users import User, audit

KINDS = ("manual", "daily", "pre_migration", "safety")
AUTO = "auto"            # Taken while the shop works; a file kind only, so it needs no row in backup_runs
KIND_LABELS = {"manual": "يدوية", "daily": "يومية", "pre_migration": "قبل تحديث البرنامج", "safety": "أمان قبل الاستعادة",
               AUTO: "تلقائية أثناء العمل"}
KEEP_AUTO = 8
KEEP_DAILY = 14
KEEP_MONTHLY = 12
KEEP_OTHER = 5
KEEP_SAFETY = 20          # A restore-safety copy may be the only holder of the work a restore replaced
PROOF_CANDIDATES = 3      # How many old backups to try when proving the device key against an unmarked keyring
_RELINK_HINT = "أعد ربط الجهاز بكلمة مرور النسخ من الإعدادات ← النسخ الاحتياطي"
_BUSY = "قاعدة البيانات مفتوحة في نافذة أو برنامج آخر؛ أغلقه ثم أعد المحاولة"
_SAFETY_UNVERIFIED = "تعذّر التحقق من نسخة الأمان التي حُفظت قبل الاستعادة؛ بقيت للفحص في مجلد النسخ"
_RESTORE_DISK_FULL = "لا توجد مساحة كافية على القرص لإتمام الاستعادة؛ لم يتغيّر شيء في بياناتك"
_OTHER_SHOP = ("هذه النسخة تخص محلًّا آخر أو جهازًا بمفتاح مختلف، فلم تُستعد ولم يتغيّر شيء في بياناتك. "
               "اختر نسخة هذا المحل")
IDENTITY_UNMATCHED = ("تحذير: تعذّر التأكد أن هذه النسخة تخص هذا المحل، لأن مفتاح الجهاز مفقود وبيانات المحل الحالية "
                      "لا يمكن قراءتها. كلمة المرور صحيحة لكن لا دليل آخر على المحل. "
                      "لا تتابع إلا إن كنت متأكدًا أنها نسخة هذا المحل؛ يُحفظ الملف التالف كما هو")
RESTORE_HELD = ("تعذّر الوصول إلى ملف البيانات أو سجله لأن برنامجًا آخر يستخدمه (كمضاد الفيروسات أو نسخة أخرى "
                "من البرنامج)؛ أغلقه ثم أعد المحاولة. لم يتغيّر شيء في بياناتك")
SWAP_PENDING = ("تعذّر إكمال آخر خطوة من الاستعادة الآن وبياناتك محفوظة؛ أغلق ما يحتجز الملفات وأعد تشغيل "
                "البرنامج فيُكمل ما بقي تلقائيًا")
PLAIN_REFUSED = ("الاستعادة قبل الدخول تقبل النسخ المشفّرة (.mtb) فقط، لأن النسخة غير المشفّرة لا يمكن التحقق "
                  "أنها من هذا المحل. اختر نسخة مشفّرة؛ لم يتغيّر شيء في بياناتك")
_NOT_DAMAGED = "قاعدة بيانات المحل سليمة؛ لا حاجة للاستعادة قبل الدخول"
_ASIDE = ".restore-aside"
_INTENT = ".restore-intent"
_INTENT_UNREADABLE = "تعذّر إكمال استعادة انقطعت أو التراجع عنها؛ لم تُفتح القاعدة. أبلغ الدعم الفني"
RESTORE_TEST_DAYS = 7
STALE_DAYS = 2
OFF_DEVICE_STALE_DAYS = 7      # RPO for the copy that survives losing the machine
OFF_DEVICE_LOST_DAYS = 14      # past this the shop counts as having no off-device copy at all
_NAME = re.compile(r"^morv_tires_(\d{8})_(\d{6})_\d+_([a-z_]+)\.(db|mtb)$")
_TEMP_NAME = re.compile(
    r"^morv_tires_\d{8}_\d{6}_\d+_[a-z_]+\.(?:db|mtb)\.(?:snapshot(?:-wal|-shm|-journal)?|part(?:\.part)?)$")
CLOSING_FAILED = "لم تكتمل نسخة الإغلاق؛ النسخة السابقة باقية سليمة"
CLOSING_DISK_FULL = "لا توجد مساحة كافية لنسخة الإغلاق؛ النسخة السابقة باقية سليمة"
CLOSING_LATE = "تأخّرت نسخة الإغلاق ولم تكتمل؛ النسخة السابقة باقية سليمة"
_USB_FAILED = "فشل آخر نسخ إلى الفلاشة؛ تأكد من الفلاشة ومن المساحة"
_CLOSING_FAILED_AT = "backup.closing_failed_at"     # Set while a closing copy awaits its retry; empty once one worked
AUTO_MARK = "backup.auto_mark"             # Ledger/audit position the newest copy of any kind already holds
AUTO_ATTEMPT = "backup.auto_attempt_at"    # Last try by the work-time backup; a failed one is retried after the interval
AUTO_ERROR = "backup.auto_error"           # Why the last work-time copy failed; empty once one worked
AUTO_ERROR_AT = "backup.auto_error_at"     # When that failure happened; kept apart from the last success
AUTO_LAST = "backup.auto_last"             # JSON of the last work-time copy that was written and read back whole
_STATUS_KEYS = ("backup.last_ok_at", "backup.last_daily_at", "backup.last_usb_at", "backup.last_test_at",
                _CLOSING_FAILED_AT, AUTO_MARK, AUTO_ATTEMPT, AUTO_ERROR, AUTO_ERROR_AT, AUTO_LAST)
_RESTORE_TEST_FILES = frozenset(
    {"test.db", "test.db.part", "test.db-wal", "test.db-shm", "test.db-journal"})
_run_lock = threading.RLock()      # One backup at a time in this process; a work-time copy never queues behind another
_in_flight: set[Path] = set()      # Claimed temp paths; one process holds the data folder, so the rest are dead
_usb_copying = threading.Event()   # Set while this process copies to the flash: a cut-off then leaves it unfinished
_TS = "%Y-%m-%d %H:%M:%S"


class BackupError(RuntimeError):
    """Making, checking or restoring a backup failed."""


class UnsoundSnapshot(BackupError):
    """The copied database failed its integrity check."""


class BackupCancelled(BackupError):
    """The work-time copy was told to stop (restore, logout or closing); nothing was published."""


class RestoreRecordError(BackupError):
    """The restore completed but its audit row could not be written."""


@dataclass
class BackupResult:
    ok: bool
    path: Path | None
    size_bytes: int
    sha256: str
    detail: str


@dataclass
class BackupInfo:
    path: Path
    at: datetime
    kind: str
    encrypted: bool
    size_bytes: int


def _now_s() -> str:
    return datetime.now().strftime(_TS)


def _sha256(path: Path) -> str:
    h = hashlib.sha256()
    with open(path, "rb") as f:
        for chunk in iter(lambda: f.read(1 << 20), b""):
            h.update(chunk)
    return h.hexdigest()


# ---------- Background copies: one registry, so nothing is swapped or restored beside a live one ----------

COPY_RUNNING = "نسخة احتياطية ما زالت تُكتب؛ انتظر انتهاءها ثم أعد المحاولة"
_background: list[threading.Thread] = []
_background_lock = threading.Lock()


def register_background(thread: threading.Thread) -> None:
    """A thread that holds a connection to the data or a half-written copy, until it ends."""
    with _background_lock:
        _background[:] = [t for t in _background if t.is_alive()]
        _background.append(thread)


def background_running() -> bool:
    """True while a registered background copy still lives and so holds the data or a part file."""
    with _background_lock:
        _background[:] = [t for t in _background if t.is_alive()]
        return bool(_background)


def wait_background(seconds: float) -> bool:
    """Waits up to `seconds` for every registered copy to end; False when one still runs."""
    deadline = time.monotonic() + seconds
    with _background_lock:
        threads = list(_background)
    for t in threads:
        t.join(max(0.0, deadline - time.monotonic()))
    return not background_running()


# What a work-time copy was last proven to be: (path, size, mtime) -> (checked at, whole). It spares the window
# a full read on every refresh; a copy is read again after RECHECK_SECONDS or when the file changes.
RECHECK_SECONDS = 1800
_proven: dict[tuple, tuple[float, bool]] = {}


def _stamp(path: Path) -> tuple:
    st = path.stat()
    return str(path), st.st_size, st.st_mtime_ns


def _remember_whole(path: Path, whole: bool) -> None:
    try:
        key = _stamp(path)
    except OSError:
        return
    if len(_proven) > 64:
        _proven.clear()
    _proven[key] = (time.monotonic(), whole)


def _proven_whole(path: Path, check) -> bool:
    """The cached verdict for this exact file state, else `check()` once and keep it."""
    try:
        key = _stamp(path)
    except OSError:
        return False
    hit = _proven.get(key)
    if hit is not None and time.monotonic() - hit[0] < RECHECK_SECONDS:
        return hit[1]
    try:
        whole = bool(check())
    except (OSError, vault.VaultError):
        return False                       # Unreadable just now (a lock, a scan): not remembered, looked at again
    _remember_whole(path, whole)
    return whole


def verify_db_file(path) -> tuple:
    p = Path(path)
    if not p.exists() or p.stat().st_size == 0:
        return False, "الملف غير موجود أو فارغ"
    try:
        with inspection(p) as con:
            check = con.execute("PRAGMA integrity_check").fetchone()[0]
            if check != "ok":
                return False, f"فحص السلامة فشل: {check}"
            row = con.execute("SELECT v FROM app_meta WHERE k='app_id'").fetchone()
            if not row or row[0] != APP_ID:
                return False, "ليست نسخة من قاعدة Morv Tires"
            broken = migrator.foreign_key_problems(con)
            if broken:
                where = "، ".join(sorted({str(r[0]) for r in broken})[:3])
                return False, f"علاقات مكسورة في {ltr(str(len(broken)))} سطرًا ({where})"
            try:
                migrator.pending(con)   # Refuses a file from a newer build, or one whose migrations were edited
            except migrator.MigrationError as e:
                return False, str(e)
            version = con.execute("SELECT max(version) FROM schema_migrations").fetchone()[0]
            tables = con.execute("SELECT count(*) FROM sqlite_master WHERE type='table'").fetchone()[0]
            return True, f"سليمة · ترقية {version} · {tables} جدول"
    except (OSError, UnsafeDatabase) as e:
        return False, str(e)
    except sqlite3.DatabaseError as e:
        return False, f"الملف تالف أو ليس قاعدة SQLite: {e}"


def dangling_audit_rows(con) -> int:
    """Old audit rows whose user is absent from the data: reported only, the trail is never rewritten."""
    return con.execute("SELECT count(*) FROM audit_log a WHERE a.user_id IS NOT NULL "
                       "AND NOT EXISTS (SELECT 1 FROM users u WHERE u.id = a.user_id)").fetchone()[0]


def _record(con, action, kind, started, result: BackupResult, username=None) -> None:
    with _license_maintenance(con, "backup_record"):
        _record_run(con, action, kind, started, result, username)


def _record_run(con, action, kind, started, result: BackupResult, username=None) -> None:
    has = con.execute("SELECT 1 FROM sqlite_master WHERE type='table' AND name='backup_runs'").fetchone()
    if not has:
        return
    cols = {r[1] for r in con.execute("PRAGMA table_info(backup_runs)")}
    if "username" in cols:
        con.execute(
            "INSERT INTO backup_runs (action, kind, started_at, finished_at, file_name, size_bytes, sha256, status, detail, username) "
            "VALUES (?,?,?,?,?,?,?,?,?,?)",
            (action, kind, started, _now_s(), result.path.name if result.path else None,
             result.size_bytes, result.sha256 or None, "ok" if result.ok else "failed", result.detail, username))
    else:
        # A database still below migration 0002, from a pre-upgrade backup
        con.execute(
            "INSERT INTO backup_runs (action, kind, started_at, finished_at, file_name, size_bytes, sha256, status, detail) "
            "VALUES (?,?,?,?,?,?,?,?,?)",
            (action, kind, started, _now_s(), result.path.name if result.path else None,
             result.size_bytes, result.sha256 or None, "ok" if result.ok else "failed", result.detail))


def _put_backup_status(con, key: str, value: str) -> None:
    if key not in _STATUS_KEYS:
        raise ValueError("not a backup status key")
    with _license_maintenance(con, "backup_setting"):
        settings.put(con, key, value)


def _require_key_change(con) -> None:
    try:
        require_connection_write(con)
    except LicenseError as e:
        raise BackupError(str(e)) from e


# ---------- Encryption: setup and keys ----------

def is_encryption_ready(con) -> bool:
    has = con.execute("SELECT 1 FROM sqlite_master WHERE type='table' AND name='settings'").fetchone()
    return bool(has) and bool(settings.get(con, "backup.keyring", ""))


def _keyring(con) -> dict:
    raw = settings.get(con, "backup.keyring", "")
    if not raw:
        raise BackupError("التشفير غير مُعدّ بعد")
    return json.loads(raw)


def _save_device_key(dek: bytes) -> str:
    try:
        scheme = keystore.save_dek(dek)
    except (OSError, keystore.KeystoreError) as e:
        raise BackupError(f"تعذّر حفظ مفتاح الجهاز: {e}") from e
    if keystore.load_dek() != dek:
        raise BackupError("حُفظ مفتاح الجهاز لكن قراءته لم تطابق ما كُتب")
    return scheme


def prepare_keyring(password: str, recovery_key: str) -> tuple[dict, str]:
    dek, ring = vault.new_keyring(password, recovery_key)
    return ring, _save_device_key(dek)


def store_keyring(con, ring: dict, scheme: str) -> None:
    settings.put(con, "backup.keyring", json.dumps(ring))
    settings.put(con, "backup.keystore_scheme", scheme)


def setup_encryption(con, password: str, recovery_key: str) -> None:
    _require_key_change(con)
    ring, scheme = prepare_keyring(password, recovery_key)
    with transaction(con):
        store_keyring(con, ring, scheme)


def device_dek(con) -> bytes | None:
    return keystore.load_dek()


def device_key_state(con) -> str:
    dek = keystore.load_dek()
    if dek is None:
        return "missing"
    m = vault.matches(_keyring(con), dek)
    return "unverified" if m is None else ("ok" if m else "mismatch")


def _prove_legacy_key(con, ring: dict, dek: bytes) -> bool:
    tried = 0
    for b in list_backups():
        if not b.encrypted or tried >= PROOF_CANDIDATES:
            continue
        try:
            their = vault.read_header(b.path)["keyring"]
        except vault.VaultError:
            continue
        if their["pw"]["wrapped"] != ring["pw"]["wrapped"] and their["rk"]["wrapped"] != ring["rk"]["wrapped"]:
            continue
        tried += 1
        if vault.opens_with(b.path, dek):
            with _license_maintenance(con, "backup_setting"):
                settings.put(con, "backup.keyring", json.dumps(vault.with_fingerprint(ring, dek)))
            return True
    return False


def _checked_device_dek(con) -> bytes:
    dek = device_dek(con)
    if dek is None:
        raise BackupError(f"مفتاح الجهاز مفقود. {_RELINK_HINT}")
    ring = _keyring(con)
    ok = vault.matches(ring, dek)
    if ok is None and not _prove_legacy_key(con, ring, dek):
        raise BackupError(f"تعذّر التأكد أن مفتاح الجهاز يخص هذه البيانات. {_RELINK_HINT}")
    if ok is False:
        raise BackupError(f"مفتاح الجهاز لا يخص هذه البيانات (ربما بعد استعادة نسخة من إعداد آخر). {_RELINK_HINT}")
    return dek


def relink_device(con, secret: str, *, by: User | None = None) -> None:
    """The audit line is written with the change when `by` is given; the restore wizard has no user."""
    _require_key_change(con)
    ring = _keyring(con)
    dek = vault.unlock(ring, secret)
    scheme = _save_device_key(dek)
    with transaction(con):
        store_keyring(con, vault.with_fingerprint(ring, dek), scheme)
        if by is not None:
            audit(con, by, "backup.relink")


def change_backup_password(con, current_secret: str, new_password: str, *, by: User | None = None) -> None:
    _require_key_change(con)
    ring = _keyring(con)
    dek = vault.unlock(ring, current_secret)
    scheme = _save_device_key(dek)
    with transaction(con):
        store_keyring(con, vault.rewrap_password(ring, dek, new_password), scheme)
        if by is not None:
            audit(con, by, "backup.password")


def regenerate_recovery_key(con, current_secret: str, new_recovery_key: str, *, by: User | None = None) -> None:
    _require_key_change(con)
    ring = _keyring(con)
    dek = vault.unlock(ring, current_secret)
    with transaction(con):
        settings.put(con, "backup.keyring", json.dumps(vault.rewrap_recovery(ring, dek, new_recovery_key)))
        if by is not None:
            audit(con, by, "backup.recovery_key")


# ---------- Making backups ----------

def _snapshot(con, dest: Path) -> None:
    private_files.prepare_database(dest)
    target = sqlite3.connect(dest)
    try:
        con.backup(target)
    finally:
        target.close()


def _check_cancel(cancel) -> None:
    if cancel is not None and cancel.is_set():
        raise BackupCancelled("أُوقفت النسخة التلقائية قبل اكتمالها؛ لم يُنشر منها شيء")


def _write_backup(con, kind, dest, key_material, cancel=None) -> BackupResult:
    stamp = datetime.now().strftime("%Y%m%d_%H%M%S_%f")
    encrypted = key_material is not None
    final = dest / f"morv_tires_{stamp}_{kind}{vault.EXT if encrypted else '.db'}"
    # Keep SQLite's plaintext and its possible sidecars on protected local storage.
    snapshot_dir = paths.backups_dir() if encrypted else dest
    if not encrypted and os.name == "nt":
        source = db_path(con)
        snapshot_dir = private_files.directory(Path(source).parent / "backups") if source else paths.backups_dir()
    tmp = snapshot_dir / f"{final.name}.snapshot"
    external_plain = not encrypted and snapshot_dir.resolve() != dest.resolve()
    part = vault.part_path(final)
    mine = {tmp.resolve(), part.resolve(), vault.part_path(part).resolve(), *(f.resolve() for f in _sidecars(tmp))}
    _in_flight.update(mine)
    try:
        _check_cancel(cancel)
        _snapshot(con, tmp)
        ok, detail = verify_db_file(tmp)
        if not ok:
            raise UnsoundSnapshot(detail)
        _check_cancel(cancel)
        if encrypted:
            dek, ring = key_material()
            vault.seal(tmp, part, dek, ring, {"kind": kind, "db_detail": detail})
            if not vault.opens_with(part, dek):     # Only a copy that reads back whole is ever published
                raise BackupError("تعذّر التحقق من النسخة المشفّرة بعد كتابتها")
            _check_cancel(cancel)                   # The last point to stop: past it the copy is published whole
            if kind == AUTO:
                _remember_order(final)              # First: no prune or crash may meet an unlisted copy
            part.replace(final)
            _fsync_dir(dest)
            detail += " · مشفّرة"
        elif external_plain:
            # Publish privately on the destination volume; do not copy SQLite sidecars there.
            private_files.copy_plain(tmp, part)
            _fsync(part)
            part.replace(final)
        else:
            tmp.replace(final)
        return BackupResult(True, final, final.stat().st_size, _sha256(final), detail)
    finally:
        _discard(tmp)
        _discard(part)
        _in_flight.difference_update(mine)


def _held(e: BaseException) -> bool:
    """A file another program holds open without sharing: Windows sharing violation, or no access."""
    return isinstance(e, PermissionError) or (
        isinstance(e, OSError) and (e.errno in (errno.EACCES, errno.EPERM, errno.EBUSY)
                                    or getattr(e, "winerror", None) in (5, 32, 33)))


def _disk_full(e: BaseException) -> bool:
    if isinstance(e, OSError):
        return e.errno in (errno.ENOSPC, errno.EDQUOT) or getattr(e, "winerror", None) in (39, 112)
    return isinstance(e, sqlite3.OperationalError) and "disk is full" in str(e).lower()


def create_backup(con: sqlite3.Connection, kind: str = "manual", dest_dir=None, username: str | None = None,
                  plain: bool = False, *, closing: bool = False) -> BackupResult:
    if kind not in KINDS:
        raise BackupError(f"نوع نسخة غير معروف: {kind}")
    dest = Path(dest_dir) if dest_dir else paths.backups_dir()
    dest.mkdir(parents=True, exist_ok=True)
    started = _now_s()
    encrypted = is_encryption_ready(con) and not plain
    if not encrypted and license_readonly(con):
        raise BackupError("في وضع القراءة فقط يلزم إنشاء نسخة احتياطية مشفّرة")

    def keys():
        return _checked_device_dek(con), _keyring(con)

    mark = change_mark(con)               # Read before the copy starts: later changes still count as unsaved
    try:
        with _run_lock:
            result = _write_backup(con, kind, dest, keys if encrypted else None)
    except (sqlite3.Error, OSError, BackupError, vault.VaultError) as e:
        if closing:                      # At closing the user is told in plain words; the cause goes to the log
            log.warning("نسخة الإغلاق لم تكتمل: %s", e)
            shown = CLOSING_DISK_FULL if _disk_full(e) else CLOSING_FAILED
        else:
            shown = str(e)
        result = BackupResult(False, None, 0, "", shown)
        if closing:
            _record_closing_failure(con, kind, started, result, username)
        else:
            _record(con, "backup", kind, started, result, username)
        raise BackupError(shown if closing else f"فشلت النسخة الاحتياطية: {e}") from e
    _record(con, "backup", kind, started, result, username)
    if kind != "safety":
        _put_backup_status(con, "backup.last_ok_at", _now_s())
        if encrypted:                    # A plain copy is no baseline: the position is kept only by a sealed one
            _record_verified_position(con, mark)
    return result


def _record_verified_position(con, mark: str) -> None:
    _put_backup_status(con, AUTO_MARK, mark)
    _put_backup_status(con, AUTO_ERROR, "")
    _put_backup_status(con, AUTO_ERROR_AT, "")


def _work_state(con) -> str:
    """Saved work that leaves no entry or audit row: drafts (count, edits, newest) and warranty records."""
    parts = []
    for sql in ("SELECT count(*), coalesce(sum(version), 0), coalesce(max(id), 0) FROM document_drafts",
                "SELECT count(*), 0, coalesce(max(id), 0) FROM battery_warranties"):
        try:
            parts.append("/".join(str(v) for v in con.execute(sql).fetchone()))
        except sqlite3.Error:                  # A database older than the table has nothing of that kind
            parts.append("0/0/0")
    return ",".join(parts)


def change_mark(con) -> str:
    """Where the work stands as 'entry:audit:work': newest entry, newest audited change, saved drafts."""
    try:
        entry = con.execute("SELECT coalesce(max(id), 0) FROM journal_entries").fetchone()[0]
        audited = con.execute("SELECT coalesce(max(id), 0) FROM audit_log WHERE action NOT LIKE 'login%'").fetchone()[0]
    except sqlite3.Error:
        return "0:0:"
    return f"{entry}:{audited}:{_work_state(con)}"


def split_mark(mark: str) -> tuple[int, int, str] | None:
    """(entry, audit, work) of a stored mark; an old two-part mark counts as changed."""
    try:
        entry, audited, *rest = mark.split(":")
        return int(entry), int(audited), rest[0] if rest else "?"
    except ValueError:
        return None


LOW_SPACE = "مساحة القرص لا تكفي لنسخة احتياطية آمنة؛ أفرغ مساحة أو انقل النسخ إلى قرص آخر"
AUTO_BUSY = "نسخة أخرى تعمل الآن"

_AUTO_ORDER = "auto-order.json"     # Publication order of work-time copies, kept beside them so a restore keeps it


def failure_reason(e: BaseException) -> str:
    """Why a copy failed in the user's words; exception text and paths belong to the log only."""
    if _disk_full(e):
        return LOW_SPACE
    if isinstance(e, UnsoundSnapshot):           # Its detail can carry SQLite's own words
        return "النسخة لم تجتز فحص السلامة؛ التفاصيل في سجل البرنامج"
    if isinstance(e, (BackupError, vault.VaultError)):
        return str(e)
    if isinstance(e, PermissionError):
        return "لا توجد صلاحية للكتابة في مجلد النسخ الاحتياطية"
    if isinstance(e, sqlite3.Error):
        return "تعذّرت قراءة قاعدة البيانات"
    if isinstance(e, OSError):
        return "تعذّر الوصول إلى ملفات البرنامج أو مجلد النسخ الاحتياطية"
    return "خطأ غير متوقع؛ التفاصيل في سجل البرنامج"


def _auto_order(folder: Path) -> list[str]:
    """Raises when the list exists but cannot be read now: rewriting or pruning from nothing loses copies."""
    try:
        names = json.loads((folder / _AUTO_ORDER).read_text(encoding="utf-8"))
    except (FileNotFoundError, ValueError):
        return []
    return [n for n in names if isinstance(n, str)] if isinstance(names, list) else []


def _remember_order(path: Path) -> None:
    """Entered before the copy is published; raises, so a copy that cannot be ordered is not published."""
    names = [n for n in _auto_order(path.parent) if n != path.name and (path.parent / n).is_file()]
    tmp = path.parent / f"{_AUTO_ORDER}.tmp"
    tmp.write_text(json.dumps([*names, path.name]), encoding="utf-8")
    tmp.replace(path.parent / _AUTO_ORDER)


def _published_after(name: str, other: str) -> bool:
    try:
        order = _auto_order(paths.backups_dir())
    except OSError:
        order = []
    if name in order and other in order:
        return order.index(name) > order.index(other)
    return name > other


def _autos_newest_first(copies: list[BackupInfo], folder: Path, *, strict: bool = False) -> list[BackupInfo]:
    """Work-time copies by publication order, which a wrong device clock cannot reorder."""
    try:
        order = _auto_order(folder)
    except OSError:
        if strict:                  # Whoever deletes by this order must not guess it
            raise
        order = []
    place = {name: i for i, name in enumerate(order)}
    autos = [b for b in copies if b.kind == AUTO]               # Already newest first by the time in the name
    return sorted(autos, key=lambda b: place.get(b.path.name, -1), reverse=True)


def create_auto_backup(con: sqlite3.Connection, username: str | None = None, cancel=None) -> BackupResult:
    """One encrypted copy by SQLite's online backup; never beside another copy, never on a full disk.

    `cancel` is an Event the caller sets to stop it before anything is published (restore, logout, closing).
    """
    del username                       # Kept for symmetry with the other kinds; the copy is not tied to a person
    if not is_encryption_ready(con):
        raise BackupError("التشفير غير مُعدّ؛ لا نسخ تلقائي")
    if license_readonly(con):
        raise BackupError("وضع القراءة فقط؛ لا نسخ تلقائي")
    dest = paths.backups_dir()
    dest.mkdir(parents=True, exist_ok=True)
    source = db_path(con)
    size = sum(f.stat().st_size for f in [Path(source), *_sidecars(Path(source))] if f.exists()) if source else 0
    try:
        if shutil.disk_usage(dest).free < size * 3 + (16 << 20):     # the snapshot, the sealed copy, and some room
            raise BackupError(LOW_SPACE)
    except OSError as e:
        log.warning("تعذر فحص مساحة القرص", exc_info=True)
        raise BackupError(failure_reason(e)) from e
    if not _run_lock.acquire(blocking=False):
        raise BackupError(AUTO_BUSY)
    try:
        mark = change_mark(con)
        result = _write_backup(con, AUTO, dest, lambda: (_checked_device_dek(con), _keyring(con)), cancel)
    except BackupCancelled:
        raise
    except (sqlite3.Error, OSError, BackupError, vault.VaultError) as e:
        log.warning("تعذرت النسخة التلقائية", exc_info=True)
        raise BackupError(failure_reason(e)) from e
    finally:
        _run_lock.release()
    record = {"file": result.path.name, "size": result.size_bytes, "sha256": result.sha256, "at": _now_s(),
              "detail": result.detail, "verified": True}      # _write_backup read the sealed copy back before publishing
    _remember_whole(result.path, True)                  # Just sealed and read back: the window need not read it again
    _put_backup_status(con, AUTO_LAST, json.dumps(record, ensure_ascii=False))
    _put_backup_status(con, "backup.last_ok_at", record["at"])
    _record_verified_position(con, mark)
    return result


def auto_last(con) -> dict | None:
    """The record of the last work-time copy that succeeded; None when there is none or it is unreadable."""
    try:
        record = json.loads(settings.get(con, AUTO_LAST, "") or "null")
    except ValueError:
        return None
    return record if isinstance(record, dict) and record.get("file") else None


def auto_summary(con) -> list[str]:
    """Lines for the status card: the last good work-time copy and, apart from it, the last failed try."""
    lines = []
    last = auto_last(con)
    if last:
        word = "ناجحة" if auto_state(con)[0] != "danger" else "مسجّلة"
        lines.append(f"آخر نسخة تلقائية {word}: {ltr(str(last.get('at', ''))[:16])}")
    error = settings.get(con, AUTO_ERROR, "")
    if error:
        at = settings.get(con, AUTO_ERROR_AT, "")
        lines.append(f"آخر محاولة فاشلة: {ltr(at[:16]) if at else 'غير مسجّلة'} · {error}")
    return lines


def auto_state(con) -> tuple[str, str]:
    """('ok'|'none'|'danger', text): whether the newest work-time copy on disk is whole and as recorded.

    The recorded SHA-256 is compared with the file, so a damaged body is found even when its size and header
    are intact. The comparison (or, for a copy that is not the recorded one, the full read with the key) is
    made once per file state and kept, never on every refresh of the window.
    """
    last = auto_last(con)
    try:
        copies, _ = _scan(strict=True)
    except OSError:
        return "danger", "تعذّر فحص مجلد النسخ الاحتياطية؛ راجع الاتصال بالقرص وصلاحيات المجلد"
    newest = next(iter(_autos_newest_first(_not_future(copies), paths.backups_dir())), None)
    if last is None and newest is None:
        return "none", ""
    if last is not None and not (paths.backups_dir() / last["file"]).is_file():
        # Pruned by retention is fine only when a newer one stands in its place
        if newest is None or not _published_after(newest.path.name, last["file"]):
            return "danger", f"النسخة التلقائية الأخيرة {last['file']} مفقودة"
    if newest is not None:
        recorded = last is not None and newest.path.name == last["file"]
        if recorded and newest.size_bytes != last["size"]:
            return "danger", f"حجم النسخة التلقائية {last['file']} لا يطابق المسجّل"
        if recorded and last.get("sha256"):
            whole = _proven_whole(newest.path, lambda: _sha256(newest.path) == last["sha256"])
        else:
            dek = device_dek(con)
            if dek is None:
                return "danger", f"تعذّر فحص النسخة التلقائية دون مفتاح الجهاز. {_RELINK_HINT}"
            whole = _proven_whole(newest.path, lambda: _intact(newest, dek))
        if not whole:
            return "danger", f"أحدث نسخة تلقائية {newest.path.name} غير صالحة أو تالفة"
    return "ok", ""


def prune_auto(dest_dir=None) -> list[Path]:
    """Removes work-time copies beyond the newest KEEP_AUTO; other kinds, manual ones included, stay."""
    removed = []
    folder = Path(dest_dir) if dest_dir else paths.backups_dir()
    try:
        ordered = _autos_newest_first(_not_future(list_backups(dest_dir)), folder, strict=True)
    except OSError:
        log.warning("تعذرت قراءة ترتيب النسخ التلقائية؛ لم يُحذف منها شيء", exc_info=True)
        return removed
    for b in ordered[KEEP_AUTO:]:
        try:
            b.path.unlink(missing_ok=True)
        except OSError:                   # Held open on Windows: the next run tries again
            log.warning("تعذر حذف نسخة تلقائية قديمة: %s", b.path.name)
            continue
        removed.append(b.path)
    return removed


def _record_closing_failure(con, kind, started, result: BackupResult, username=None) -> None:
    """Marker first and committed alone, then the row: a cut at any step still leaves the retry."""
    _put_backup_status(con, _CLOSING_FAILED_AT, _now_s())
    _record(con, "backup", kind, started, result, username)


def record_closing_failure(con, text: str = CLOSING_FAILED, username: str | None = None) -> None:
    """Records an unfinished closing backup: the health check shows it and the next start retries."""
    _record_closing_failure(con, "daily", _now_s(), BackupResult(False, None, 0, "", text), username)


def export_encrypted_readonly(source, dest_dir, secret: str) -> BackupResult:
    """Export with the existing backup secret without changing the shop or its audit metadata."""
    if not isinstance(secret, str) or not secret:
        raise BackupError("أدخل كلمة مرور النسخ الاحتياطي أو مفتاح الاسترداد")
    try:
        with closing(open_reader(source)) as con, read_snapshot(con):
            ring = _keyring(con)
            dek = vault.unlock(ring, secret)
            if vault.matches(ring, dek) is False:
                raise BackupError("مفتاح النسخة لا يخص هذه البيانات")
            dest = Path(dest_dir)
            dest.mkdir(parents=True, exist_ok=True)
            return _write_backup(con, "manual", dest, lambda: (dek, ring))
    except (OSError, sqlite3.Error, vault.VaultError, BackupError) as e:
        raise BackupError(f"تعذّر تصدير النسخة المشفّرة: {e}") from e


def backup_with_secret(con, secret: str, username: str | None = None) -> BackupResult:
    started = _now_s()
    mark = change_mark(con)
    try:
        result = export_encrypted_readonly(db_path(con), paths.backups_dir(), secret)
    except BackupError as e:
        _record(con, "backup", "manual", started, BackupResult(False, None, 0, "", str(e)), username)
        raise
    _record(con, "backup", "manual", started, result, username)
    _put_backup_status(con, "backup.last_ok_at", _now_s())
    _record_verified_position(con, mark)
    return result


# ---------- Listing and retention ----------

def _scan(dest_dir=None, *, strict=False) -> tuple[list[BackupInfo], list[Path]]:
    """Reads a backup folder once: its dated copies, and files named like one but with no real date."""
    dest = Path(dest_dir) if dest_dir else paths.backups_dir()
    found, odd = [], []
    try:
        names = sorted(dest.iterdir())
    except OSError:
        if strict:
            raise
        return found, odd
    for p in names:
        m = _NAME.match(p.name)
        if not m:
            continue
        try:
            at = datetime.strptime(m.group(1) + m.group(2), "%Y%m%d%H%M%S")
            found.append(BackupInfo(p, at, m.group(3), m.group(4) == "mtb", p.stat().st_size))
        except ValueError:                  # Month 13 and the like: never ranked, pruned, renamed or deleted
            odd.append(p)
        except OSError:                     # Gone or unreadable since the listing: left alone
            if strict and m.group(3) == AUTO:
                raise
            continue
    found.sort(key=lambda b: (b.at, b.path.name), reverse=True)   # The name carries microseconds: later wins a tie
    return found, odd


def list_backups(dest_dir=None) -> list[BackupInfo]:
    return _scan(dest_dir)[0]


def invalid_named_backups(dest_dir=None) -> list[Path]:
    return _scan(dest_dir)[1]


def _not_future(backups: list[BackupInfo]) -> list[BackupInfo]:
    """A backup dated after now comes from a clock that ran ahead: never the newest, never pruned."""
    now = datetime.now()
    return [b for b in backups if b.at <= now]


def _newest_backup(dest_dir=None) -> BackupInfo | None:
    recent = _not_future(list_backups(dest_dir))
    return next((b for b in recent if b.kind in ("daily", "manual", AUTO)), None)


def newest_restorable(con, dest_dir=None) -> BackupInfo | None:
    """The newest encrypted copy that still reads back whole, work-time copies included.

    Retention is untouched: this only chooses which copy to hand on (flash copy, restore test).
    """
    dek = device_dek(con)
    if dek is None:
        return None
    for b in _not_future(list_backups(dest_dir)):
        if b.kind in ("daily", "manual", AUTO) and b.encrypted and _intact(b, dek):
            return b
    return None


def sweep_leftovers(dest_dir=None) -> list[Path]:
    """Removes abandoned snapshot and part files; a claimed one is spared whatever its age."""
    dest = Path(dest_dir) if dest_dir else paths.backups_dir()
    removed = []
    for p in sorted(dest.iterdir()) if dest.exists() else []:
        if not _TEMP_NAME.match(p.name) or p.resolve() in _in_flight:
            continue
        try:
            p.unlink()
        except OSError:                     # Still open, as a live writer keeps it on Windows: try again next run
            continue
        removed.append(p)
    return removed


def _intact(b: BackupInfo, dek: bytes | None) -> bool:
    """Whether a copy still reads back whole: the full check when the key is at hand, else its header."""
    try:
        if not b.encrypted:
            return verify_db_file(b.path)[0]
        if dek is not None:
            return vault.opens_with(b.path, dek)
        vault.read_header(b.path)
        return b.size_bytes > 0
    except (OSError, vault.VaultError):
        return False


def _safety_to_keep(backups: list[BackupInfo], dek: bytes | None) -> set[Path]:
    """The newest KEEP_SAFETY safety copies, those newer than all other backups, and the last good one."""
    safety = [b for b in backups if b.kind == "safety"]          # Newest first
    keep = {b.path for b in safety[:max(KEEP_SAFETY, 1)]}        # The newest one stays whatever the cap
    other = next((b for b in backups if b.kind != "safety"), None)
    keep.update(b.path for b in safety if other is None or b.at > other.at)
    if any(b.path not in keep for b in safety):                  # Only then can the cap cost the last good copy
        good = next((b for b in safety if _intact(b, dek)), None)
        if good is not None:
            keep.add(good.path)
    return keep


def prune(dest_dir=None, dek: bytes | None = None) -> list[Path]:
    backups = _not_future(list_backups(dest_dir))
    keep = set()
    daily = [b for b in backups if b.kind == "daily"]
    days = sorted({b.at.date() for b in daily}, reverse=True)[:KEEP_DAILY]   # A day may hold two copies
    keep.update(b.path for b in daily if b.at.date() in days)
    months = {}
    for b in daily:                       # Newest first, so a month's first appearance is its last backup
        months.setdefault(b.at.strftime("%Y-%m"), b)
    for key in sorted(months, reverse=True)[:KEEP_MONTHLY]:
        keep.add(months[key].path)
    keep.update(_safety_to_keep(backups, dek))
    folder = Path(dest_dir) if dest_dir else paths.backups_dir()
    try:
        keep.update(b.path for b in _autos_newest_first(backups, folder, strict=True)[:KEEP_AUTO])
    except OSError:                       # Unknown order: every work-time copy stays until it can be read
        keep.update(b.path for b in backups if b.kind == AUTO)
    for kind in KINDS:
        if kind not in ("daily", "safety"):
            keep.update([b.path for b in backups if b.kind == kind][:KEEP_OTHER])
    removed = []
    for b in backups:
        if b.path in keep:
            continue
        try:
            b.path.unlink(missing_ok=True)
        except OSError:                   # Held open on Windows: the next run tries again
            log.warning("تعذر حذف نسخة قديمة: %s", b.path.name)
            continue
        removed.append(b.path)
    return removed


# ---------- USB drive ----------

def usb_dir(con) -> Path | None:
    v = settings.get(con, "backup.usb_dir", "")
    return Path(v) if v else None


def set_usb_dir(con, by: User | None, folder: str) -> None:
    with transaction(con):
        settings.put(con, "backup.usb_dir", folder)
        audit(con, by, "settings.usb", None, None, folder)


def same_drive_as_data(folder) -> bool:
    try:
        a = Path(folder).resolve()
        b = paths.data_dir().resolve()
    except OSError:
        return False
    if a.drive or b.drive:                 # Windows: compare the drive letter
        return a.drive.upper() == b.drive.upper()
    while not a.exists() and a.parent != a:   # The folder may not exist yet, so walk up to the nearest one that does
        a = a.parent
    try:                                   # Linux: compare the device
        return a.stat().st_dev == b.stat().st_dev
    except OSError:
        return False


def usb_available(con) -> bool:
    d = usb_dir(con)
    return bool(d) and d.exists()


def _recorded_copy_state(con, action: str, folder: Path) -> tuple[str, str]:
    """Check the recorded successful copy by file metadata, not by reading the entire backup."""
    row = con.execute(
        "SELECT file_name, size_bytes FROM backup_runs WHERE action=? AND status='ok' "
        "AND kind IN ('daily','manual') ORDER BY id DESC LIMIT 1", (action,)).fetchone()
    if not row or not row[0] or not row[1] or row[1] <= 0:
        return "warn", "لا يوجد سجل كافٍ للتحقق من النسخة"
    match = _NAME.fullmatch(row[0])
    if not match or match.group(4) != "mtb":
        return "warn", "النسخة المسجّلة ليست نسخة مشفّرة معتمدة"
    try:
        info = (folder / row[0]).stat()
    except FileNotFoundError:
        return "danger", "النسخة المسجّلة غير موجودة في المجلد"
    except OSError:
        return "warn", "تعذّر الوصول إلى النسخة المسجّلة"
    if not stat.S_ISREG(info.st_mode) or info.st_size != row[1]:
        return "danger", "النسخة المسجّلة ليست ملفًا صالحًا أو تغيّر حجمها"
    return "ok", ""


def local_copy_state(con) -> tuple[str, str]:
    """Check local backup protection and accept a verified automatic replacement of a lost older copy."""
    level, message = auto_state(con)
    if level == "danger":
        return level, message
    normal = con.execute(
        "SELECT file_name, finished_at FROM backup_runs WHERE action='backup' AND status='ok' "
        "AND kind IN ('daily','manual') ORDER BY id DESC LIMIT 1").fetchone()
    automatic = auto_last(con)
    if level == "ok" and automatic:
        last_ok = settings.get(con, "backup.last_ok_at", "")
        if not normal or not normal[0]:
            return "ok", ""
        auto_is_last = automatic.get("at") == last_ok
        normal_is_last = normal[1] == last_ok
        if (auto_is_last and not normal_is_last) or (
                auto_is_last == normal_is_last and automatic["file"] > normal[0]):
            return "ok", ""
    return _recorded_copy_state(con, "backup", paths.backups_dir())


def usb_attempt_failed(con) -> bool:
    """The last flash copy attempt failed or was cut off: the copy shown on the flash is not the latest."""
    row = con.execute("SELECT status FROM backup_runs WHERE action='usb_copy' ORDER BY id DESC LIMIT 1").fetchone()
    return bool(row) and row[0] == "failed"


def usb_copy_running() -> bool:
    return _usb_copying.is_set()


def record_usb_failure(con, username: str | None = None) -> None:
    """Records a flash copy that did not finish: the health check shows it and the next start retries."""
    _record(con, "usb_copy", "manual", _now_s(), BackupResult(False, None, 0, "", _USB_FAILED), username)


def usb_content_time(con) -> datetime | None:
    """The verified source timestamp survives transport in the recorded filename."""
    row = con.execute("SELECT file_name FROM backup_runs WHERE action='usb_copy' AND status='ok' "
                      "ORDER BY id DESC LIMIT 1").fetchone()
    match = _NAME.fullmatch(row[0] or "") if row else None
    if not match:
        return None
    try:
        return datetime.strptime(match[1] + match[2], "%Y%m%d%H%M%S")
    except ValueError:
        return None


def off_device_state(con) -> tuple[str, str]:
    """No off-device copy is a standing gap, not a silent default: losing the disk would lose everything."""
    folder = usb_dir(con)
    if not folder:
        return "warn", "لا توجد نسخة خارج الجهاز؛ حدّد مجلد فلاشة أو قرص خارجي من الإعدادات"
    last = _parse(settings.get(con, "backup.last_usb_at", ""))
    if last is None:
        return "danger", "لم تُنقل أي نسخة خارج الجهاز بعد"
    if last > datetime.now():
        return "danger", "تاريخ آخر نسخة خارج الجهاز في المستقبل؛ راجع تاريخ الجهاز وساعته"
    source = usb_content_time(con)
    if source and source > datetime.now():
        return "danger", "تاريخ بيانات نسخة الفلاشة في المستقبل؛ راجع تاريخ الجهاز وساعته"
    days = (datetime.now() - min(last, source or last)).days
    if days >= OFF_DEVICE_LOST_DAYS:
        return "danger", f"آخر نسخة خارج الجهاز منذ {ltr(str(days))} يومًا"
    if not folder.is_dir():
        return "warn", "مجلد النسخ الخارجي غير متاح؛ تعذّر التحقق من النسخة"
    copy_state, copy_text = _recorded_copy_state(con, "usb_copy", folder)
    if copy_state != "ok":
        return copy_state, copy_text
    if usb_attempt_failed(con):
        return "warn", _USB_FAILED
    if days >= OFF_DEVICE_STALE_DAYS:
        return "warn", f"آخر نسخة خارج الجهاز منذ {ltr(str(days))} يومًا"
    if not source:
        return "warn", "تعذّر تحديد تاريخ بيانات نسخة الفلاشة"
    if same_drive_as_data(folder):
        return "warn", "مجلد النسخ الخارجي على قرص الجهاز نفسه، فيضيع معه"
    return "ok", ""


_USB_STAGE_LOCK = "usb-copy.lock"


def _usb_stage_records() -> Path:
    return paths.data_dir() / "usb-staging"


def _forget_usb_stage(record: Path) -> None:
    try:
        record.unlink(missing_ok=True)
        _fsync_dir(record.parent)
    except OSError:
        log.warning("تعذر حذف سجل ملف النسخ المؤقت: %s", record)


def _reserve_usb_stage(target: Path) -> tuple[Path, Path]:
    # Record ownership before creating the external file, so process death cannot hide it.
    records = _usb_stage_records()
    records.mkdir(exist_ok=True)
    token = uuid4().hex
    staged = target.with_name(f".{target.name}.{token}.part")
    record = records / f"{token}.json"
    with record.open("x", encoding="utf-8") as out:
        json.dump({"folder": str(target.parent.resolve()), "name": staged.name}, out)
        out.flush()
        os.fsync(out.fileno())
    _fsync_dir(records)
    try:
        with staged.open("xb"):
            pass
    except FileExistsError:
        _forget_usb_stage(record)
        raise
    return record, staged


def _remove_usb_stage(record: Path, staged: Path) -> bool:
    try:
        if not stat.S_ISREG(staged.lstat().st_mode):
            return False
        staged.unlink()
    except OSError:
        # Keep the record when a removable destination is absent or inaccessible.
        return False
    _forget_usb_stage(record)
    return True


def _sweep_usb_stages(con) -> list[Path]:
    folder = usb_dir(con)
    if not folder:
        return []
    removed = []
    try:
        if not folder.is_dir():
            return []
        with instance_lock.scoped_lock(paths.data_dir(), _USB_STAGE_LOCK) as locked:
            records = _usb_stage_records()
            if not locked or not records.is_dir():
                return []
            resolved = folder.resolve()
            for record in records.glob("*.json"):
                if not re.fullmatch(r"[0-9a-f]{32}", record.stem):
                    continue
                try:
                    if not stat.S_ISREG(record.lstat().st_mode):
                        continue
                    entry = json.loads(record.read_text(encoding="utf-8"))
                    if not isinstance(entry, dict) or entry.get("folder") != str(resolved):
                        continue
                    name = entry.get("name")
                    suffix = f".{record.stem}.part"
                    if not isinstance(name, str) or not name.startswith(".") or not name.endswith(suffix):
                        continue
                    match = _NAME.fullmatch(name[1:-len(suffix)])
                    if not match or match.group(4) != "mtb" or match.group(3) not in ("daily", "manual"):
                        continue
                    staged = resolved / name
                    if _remove_usb_stage(record, staged):
                        removed.append(staged)
                except (OSError, ValueError):
                    continue
    except OSError:
        log.warning("تعذر فحص ملفات النسخ الخارجية المؤقتة")
    return removed


def copy_to_usb(con, username: str | None = None, *, replace_same_day: bool = False) -> BackupResult:
    with instance_lock.scoped_lock(paths.data_dir(), _USB_STAGE_LOCK) as locked:
        if not locked:
            raise BackupError("هناك عملية نسخ خارجي جارية؛ أعد المحاولة لاحقًا")
        _usb_copying.set()
        try:
            return _copy_to_usb(con, username, replace_same_day)
        finally:
            _usb_copying.clear()


def _copy_to_usb(con, username: str | None = None, replace_same_day: bool = False) -> BackupResult:
    started = _now_s()
    d = usb_dir(con)
    newest = _newest_backup()
    latest = newest_restorable(con)
    record = staged = None
    published = False
    earlier = []
    try:
        if not d:
            raise BackupError("لم يُحدَّد مجلد الفلاشة في الإعدادات")
        if not d.exists():
            raise BackupError("الفلاشة غير موصولة")
        if latest is None:
            candidates = [b for b in _not_future(list_backups()) if b.kind in ("daily", "manual", AUTO)]
            if not candidates:
                raise BackupError("لا توجد نسخة محلية بعد")
            if not any(b.encrypted for b in candidates):
                raise BackupError("لا تُنقل نسخة غير مشفّرة إلى الفلاشة")
            if device_dek(con) is None:
                raise BackupError(f"مفتاح الجهاز مفقود. {_RELINK_HINT}")
            raise BackupError("تعذّر فتح أي نسخة مشفّرة سليمة؛ لم يتم النقل إلى الفلاشة")
        target = d / latest.path.name
        if target.exists() and target.samefile(latest.path):
            raise BackupError("مجلد النسخ الخارجي هو مجلد النسخة المحلية نفسها")
        if replace_same_day and latest.kind == "daily":     # At closing the day's flash copy is replaced, not added to
            earlier = [b for b in _todays_dailies(latest.at.date(), d)
                       if (b.at, b.path.name) < (latest.at, latest.path.name)]
        # Only a completely written and verified sibling may replace the published copy.
        record, staged = _reserve_usb_stage(target)
        shutil.copy2(latest.path, staged)
        _fsync(staged)
        digest = _sha256(staged)
        dek = device_dek(con)
        unreadable = dek is None or not vault.opens_with(staged, dek)
        if digest != _sha256(latest.path) or unreadable:
            raise BackupError("النسخ إلى الفلاشة لم يكتمل بسلامة")
        detail = f"نُسخت إلى الفلاشة بيانات {ltr(latest.at.strftime(_TS)[:16])}"
        if newest and (newest.at, newest.path.name) > (latest.at, latest.path.name):
            detail += " · تعذّر اعتماد أحدث ملف، فنُقلت نسخة سليمة أقدم"
        result = BackupResult(True, target, staged.stat().st_size, digest, detail)
        os.replace(staged, target)
        published = True
        _fsync_dir(d)
    except (OSError, BackupError) as e:
        result = BackupResult(False, latest.path if latest else None, 0, "", str(e))
        _record(con, "usb_copy", "manual", started, result, username)
        raise BackupError(str(e)) from e
    finally:
        if record is not None:
            if published:
                _forget_usb_stage(record)
            elif not _remove_usb_stage(record, staged):
                log.warning("تعذر حذف ملف النسخ المؤقت: %s", staged)
    _record(con, "usb_copy", "manual", started, result, username)
    _put_backup_status(con, "backup.last_usb_at", _now_s())
    ours = [b for b in earlier if dek is not None and vault.opens_with(b.path, dek)]   # Never a file of another shop
    _supersede(ours, result)
    return result


# ---------- Restore test and real restore ----------

def _restore_test_prefix(source: str) -> str:
    """Names a restore test's scratch folder per shop and OS user, so a sweep never takes another's."""
    if not source:
        return "morv_restore_test_"
    identity = os.path.normcase(str(Path(source).resolve()))
    if os.name == "posix":
        identity = f"{os.getuid()}:{identity}"
    return f"morv_restore_test_{hashlib.sha256(identity.encode('utf-8')).hexdigest()[:16]}_"


def restore_test(con, backup_path, expected_sha256: str | None = None, *, secret: str | None = None,
                 username: str | None = None) -> BackupResult:
    started = _now_s()
    src = Path(backup_path)
    tmp = Path(tempfile.mkdtemp(prefix=_restore_test_prefix(db_path(con))))
    claimed = tmp.resolve()
    _in_flight.add(claimed)
    try:
        private_files.directory(tmp)
        if expected_sha256 and _sha256(src) != expected_sha256:
            raise BackupError("البصمة لا تطابق المسجّلة: النسخة تغيّرت أو تلفت")
        plain = tmp / "test.db"
        if src.suffix == vault.EXT:
            dek = None if secret else device_dek(con)
            if dek is None and not secret:
                raise BackupError("مفتاح الجهاز مفقود؛ أدخل كلمة مرور النسخ للاختبار")
            vault.open_vault(src, plain, dek=dek, secret=secret)
        else:
            private_files.copy_plain(src, plain, metadata=True)
        ok, detail = verify_db_file(plain)
        result = BackupResult(ok, src, src.stat().st_size, _sha256(src), detail)
    except (OSError, BackupError, vault.VaultError) as e:
        result = BackupResult(False, src, 0, "", str(e))
    finally:
        shutil.rmtree(tmp, ignore_errors=True)
        _in_flight.discard(claimed)
    _record(con, "restore_test", "manual", started, result, username)
    if result.ok:
        _put_backup_status(con, "backup.last_test_at", _now_s())
    return result


def _sidecars(db: Path) -> list[Path]:
    return [Path(str(db) + suffix) for suffix in ("-wal", "-shm", "-journal")]


def _discard(path: Path) -> None:
    for f in (path, vault.part_path(path), *_sidecars(path)):   # A killed restore leaves plaintext in the .part
        try:
            f.unlink(missing_ok=True)
        except OSError:
            pass


def _is_restore_scratch(folder: Path) -> bool:
    """A real folder of ours holding nothing but the files a restore test writes."""
    info = folder.lstat()
    reparse = getattr(info, "st_file_attributes", 0) & stat.FILE_ATTRIBUTE_REPARSE_POINT
    if not stat.S_ISDIR(info.st_mode) or reparse:
        return False
    if os.name == "posix" and info.st_uid != os.getuid():
        return False
    return all(f.name in _RESTORE_TEST_FILES and stat.S_ISREG(f.lstat().st_mode)
               for f in folder.iterdir())


def _sweep_restore_leftovers(con) -> list[Path]:
    """Removes the decrypted copies a killed restore or restore test left; claimed ones are spared."""
    source = db_path(con)
    if not source:
        return []
    staged = Path(source).with_name(Path(source).name + ".restore-new")
    removed = []
    asides = [f.with_name(f.name + _ASIDE) for f in _sidecars(Path(source))]
    for p in (staged, vault.part_path(staged), *_sidecars(staged), *asides):
        try:
            if p.resolve() in _in_flight:
                continue
            p.unlink()
        except OSError:                     # Absent, or still open on Windows: the next run retries
            continue
        removed.append(p)
    pattern = re.compile(re.escape(_restore_test_prefix(source)) + r"[a-z0-9_]{8}")
    try:
        folders = [p for p in Path(tempfile.gettempdir()).iterdir() if pattern.fullmatch(p.name)]
    except OSError:
        return removed
    for folder in folders:
        try:
            if folder.resolve() in _in_flight or not _is_restore_scratch(folder):
                continue
            for f in list(folder.iterdir()):
                f.unlink()
            folder.rmdir()
        except OSError:
            continue
        removed.append(folder)
    return removed


def _fsync(path: Path) -> None:
    with open(path, "rb+") as f:
        os.fsync(f.fileno())


def _fsync_dir(folder: Path) -> None:
    if os.name == "nt":
        return
    try:
        fd = os.open(folder, os.O_RDONLY)
        try:
            os.fsync(fd)
        finally:
            os.close(fd)
    except OSError:
        pass


def _settle_live_db(db: Path) -> bool:
    try:
        require_shop(db)
        con = sqlite3.connect(db.absolute().as_uri() + "?mode=rw", uri=True, timeout=2)
        try:
            busy = con.execute("PRAGMA wal_checkpoint(TRUNCATE)").fetchone()[0]
        finally:
            con.close()
    except sqlite3.OperationalError as e:
        if "locked" in str(e) or "busy" in str(e):
            raise BackupError(_BUSY) from e
        return False
    except sqlite3.DatabaseError:
        return False                      # Not a readable database: keep it as is, then replace it
    wal = _sidecars(db)[0]
    if busy or (wal.exists() and wal.stat().st_size > 0):
        raise BackupError(_BUSY)
    return True


def database_damage(db) -> str | None:
    """Why the shop database cannot be trusted; None when whole, absent, or another program's file."""
    path = Path(db)
    try:
        if not path.is_file() or path.stat().st_size == 0:
            return None
        with inspection(path) as con:
            check = con.execute("PRAGMA quick_check").fetchone()[0]
            if check != "ok":
                return f"فحص السلامة فشل: {check}"
            con.execute("SELECT v FROM app_meta WHERE k='app_id'").fetchone()
    except sqlite3.OperationalError as e:
        return None if _locked_or_foreign(e) else f"الملف تالف: {e}"
    except sqlite3.DatabaseError as e:
        return f"الملف تالف: {e}"
    except OSError as error:
        if _disk_full(error):
            raise BackupError(_RESTORE_DISK_FULL) from error
        return None
    except UnsafeDatabase:
        return None
    return None


def _locked_or_foreign(e: sqlite3.OperationalError) -> bool:
    """A busy file, or a database with no Morv tables, is not proof of damage."""
    text = str(e).lower()
    return any(word in text for word in ("locked", "busy", "no such table", "no such column", "unable to open", "disk i/o", "changed during inspection"))


def _discard_partial(path: Path) -> None:
    try:
        path.unlink(missing_ok=True)
    except OSError:
        pass


def _keep_damaged(db: Path, stamp: str) -> Path:
    """Copies the damaged files into backups and reads each back; one retry, then the restore stops."""
    sdir = private_files.directory(db.parent / "backups")
    for attempt in (stamp, datetime.now().strftime("%Y%m%d_%H%M%S_%f")):
        whole = True
        for f in (db, *_sidecars(db)):
            if not f.exists():
                continue
            out = sdir / f"damaged_{attempt}_{f.name}"
            try:
                private_files.copy_plain(f, out, metadata=True)
            except BaseException:                          # A half copy would only fill the disk further
                _discard_partial(out)
                raise
            whole = whole and _sha256(out) == _sha256(f)
        if whole:
            return sdir / f"damaged_{attempt}_{db.name}"
    raise BackupError(_SAFETY_UNVERIFIED)


def _protect_restored_consents(staged: Path) -> None:
    """Invalidate grants on the disposable staged file before it can become the live database."""
    with inspection(staged) as con:
        if not con.execute("SELECT 1 FROM sqlite_master WHERE type='table' AND name='whatsapp_consents'").fetchone():
            return
        if not con.execute("SELECT 1 FROM whatsapp_consents WHERE revoked_at IS NULL LIMIT 1").fetchone():
            return
    with closing(open_db(staged)) as con:
        if 57 not in migrator.applied(con):
            # Only advance as far as the reason constraint requires; the original backup is untouched.
            migrations = [mig for mig in migrator.load_migrations() if mig.version <= 57]
            if not migrations or (migrations[-1].version, migrations[-1].name) != (57, "whatsapp_restore_reason"):
                raise BackupError("ترقية حماية موافقات واتساب غير موجودة")
            try:
                migrator.migrate(con, migrations)
            except migrator.MigrationError as e:
                raise BackupError(f"تعذّرت حماية موافقات واتساب: {e}") from e
        with transaction(con):
            count = con.execute(
                "UPDATE whatsapp_consents SET revoked_at=strftime('%Y-%m-%dT%H:%M:%fZ','now'), "
                "reason='backup_restored' WHERE revoked_at IS NULL").rowcount
            audit(con, None, "whatsapp.consent.restore", "whatsapp_consents", detail=f"count={count}")
    # Never discard an uncheckpointed WAL containing the revocations.
    if not _settle_live_db(staged):
        raise BackupError("تعذّر تثبيت حماية موافقات واتساب في النسخة المستعادة")
    ok, detail = verify_db_file(staged)
    if not ok:
        raise BackupError(detail)


def _protect_restored_email(staged: Path) -> None:
    from morv.infra import email_config, email_contacts, internal_recipients

    with inspection(staged) as con:
        if 64 not in migrator.applied(con):
            return
        if (not settings.get(con, internal_recipients.KEY) and not email_config.credential_token(con)
                and not con.execute(
                "SELECT 1 FROM customers WHERE email_ok=1 UNION ALL "
                "SELECT 1 FROM suppliers WHERE email_ok=1 LIMIT 1").fetchone()):
            return
    with closing(open_db(staged)) as con:
        with transaction(con):
            email_contacts.revoke_restored(con)
            internal_recipients.revoke_restored(con)
            if email_config.invalidate_credential(con):
                audit(con, None, "email.credential.restore", detail="إبطال اعتماد البريد المستعاد")
    if not _settle_live_db(staged):
        raise BackupError("تعذر تثبيت حماية موافقات البريد في النسخة المستعادة")
    ok, detail = verify_db_file(staged)
    if not ok:
        raise BackupError(detail)


def _require_restore_license(license_gate: LicenseGate | None) -> None:
    if license_gate is not None:
        try:
            license_gate.require_write()
        except LicenseError as e:
            raise BackupError(str(e)) from e


def _require_restore_permission(db: Path, by: User | None) -> None:
    """A database that already has users is replaced only by an active user holding backup.restore."""
    if not _has_users(db):
        return
    with inspection(db) as con:
        allowed = by is not None and users_db.has_permission(con, by, "backup.restore")
    if not allowed:
        raise BackupError(f"لا تملك صلاحية: {security.PERMISSIONS['backup.restore']}")


def _record_restore(db: Path, by: User | None, src: Path, safety: Path | None) -> None:
    """Write the audit row into the restored database, the only place it can survive the swap."""
    if by is None:                                         # New device: the setup flow records it after migrating
        return
    detail = src.name + (f" (نسخة أمان: {safety.name})" if safety else "")
    try:
        con = open_db(db)
        try:
            known = con.execute("SELECT 1 FROM users WHERE id=? AND username=?", (by.id, by.username)).fetchone()
            actor = by if known else replace(by, id=None)       # a user missing from these data would leave a dangling id
            with transaction(con):
                users_db.audit(con, actor, "backup.restore", None, None, detail)
        finally:
            con.close()
    except (sqlite3.Error, UnsafeDatabase, OSError, LicenseError) as e:
        raise RestoreRecordError(f"استُعيدت البيانات لكن تعذّر تسجيل الاستعادة في سجل العمليات: {e}") from e


def _save_safety(db: Path, sdir: Path, stamp: str, encrypted: bool, dek, ring) -> tuple[Path, bool]:
    """Writes the safety copy of the live data and says whether it reads back as a faithful, usable copy."""
    if encrypted:
        safety = sdir / f"morv_tires_{stamp}_safety{vault.EXT}"
        vault.seal(db, safety, dek, ring, {"kind": "safety"})
        return safety, vault.opens_with(safety, dek)
    safety = sdir / f"morv_tires_{stamp}_safety.db"
    private_files.copy_plain(db, safety, metadata=True)
    return safety, _sha256(safety) == _sha256(db)           # The way back, even if the live data are themselves damaged


def _shop_fingerprint(db: Path) -> str | None:
    """The key fingerprint kept in the live data, when its settings can still be read."""
    try:
        with inspection(db) as con:
            raw = settings.get(con, "backup.keyring", "")
        return json.loads(raw).get("fp") if raw else None
    except (sqlite3.Error, ValueError, AttributeError, OSError):
        return None


class IdentityUnmatched(BackupError):
    """The secret is right but nothing left can prove the copy belongs to this shop: confirm to go on."""


def _require_same_shop(dek: bytes, db: Path, confirmed: bool = False) -> bool:
    """Refuses another shop's copy; False means the identity was unmatched and the user confirmed it."""
    device = keystore.load_dek()
    if device is not None:
        same = hmac.compare_digest(device, dek)
    else:
        known = _shop_fingerprint(db)
        if known is None:
            if not confirmed:
                raise IdentityUnmatched(IDENTITY_UNMATCHED)
            return False
        same = hmac.compare_digest(known, vault.fingerprint(dek))
    if not same:
        raise BackupError(_OTHER_SHOP)
    return True


def _record_recovery(staged: Path, src: Path, kept: Path, matched: bool = True) -> None:
    """The restore's audit row goes into the staged copy, so the swap carries it atomically."""
    detail = f"استعادة قاعدة تالفة قبل الدخول من {src.name} (نسخة الفحص: {kept.name})"
    if not matched:
        detail += " - لم تُطابَق هوية المحل وأكّد المستخدم المتابعة"
    with closing(open_db(staged)) as con:
        with transaction(con):
            users_db.audit(con, None, "backup.restore", None, None, detail)
    if not _settle_live_db(staged):
        raise BackupError("تعذّر تثبيت سجل الاستعادة في النسخة المستعادة")
    ok, why = verify_db_file(staged)
    if not ok:
        raise BackupError(why)


def _intent_path(db: Path) -> Path:
    return db.with_name(db.name + _INTENT)


def _write_intent(db: Path, digest: str, names: list[str]) -> None:
    """The durable note, written before any live file moves, that lets start-up finish or undo a swap."""
    marker = _intent_path(db)
    part = marker.with_name(marker.name + ".part")
    try:
        with private_files.open_output(part, "w", encoding="utf-8") as out:
            json.dump({"sha256": digest, "aside": names}, out)
            out.flush()
            os.fsync(out.fileno())
        os.replace(part, marker)
    except BaseException:
        _discard_partial(part)
        raise
    _fsync_dir(db.parent)


def _forget_intent(db: Path) -> None:
    _intent_path(db).unlink(missing_ok=True)
    _fsync_dir(db.parent)


def _finish_swap(db: Path) -> None:
    """After the swap: no log file of the old database may stay beside the new one, then the note goes."""
    for f in _sidecars(db):
        f.unlink(missing_ok=True)
        f.with_name(f.name + _ASIDE).unlink(missing_ok=True)
    _fsync_dir(db.parent)
    _forget_intent(db)


def _undo_swap(db: Path) -> None:
    for f in _sidecars(db):
        aside = f.with_name(f.name + _ASIDE)
        if aside.exists():
            os.replace(aside, f)               # The old log wins over anything created since
    _fsync_dir(db.parent)
    _discard(db.with_name(db.name + ".restore-new"))
    _forget_intent(db)


def recover_interrupted_restore(db) -> str | None:
    """Finishes or undoes a swap a stop interrupted; runs before anything opens the database."""
    db = Path(db)
    marker = _intent_path(db)
    if not marker.exists():
        return None
    try:
        private_files.inspect_existing(marker)
        private_files.inspect_database(db)
        private_files.inspect_database(db.with_name(db.name + ".restore-new"))
        for side in _sidecars(db):
            private_files.inspect_existing(side.with_name(side.name + _ASIDE))
        digest = json.loads(marker.read_text(encoding="utf-8"))["sha256"]
        if not isinstance(digest, str):
            raise ValueError("digest")
    except (OSError, ValueError, KeyError, TypeError) as e:
        raise BackupError(_INTENT_UNREADABLE) from e
    staged = db.with_name(db.name + ".restore-new")
    done = not staged.exists() and db.is_file() and _sha256(db) == digest
    try:
        if done:
            _finish_swap(db)
        else:
            _undo_swap(db)
    except OSError as e:
        raise BackupError(f"{_INTENT_UNREADABLE}: {e}") from e
    return "completed" if done else "rolled_back"


def _swap_in(db: Path, staged: Path) -> None:
    """Journals the swap, sets the log files aside, swaps the file in; a failure undoes or finishes it."""
    present = [f for f in _sidecars(db) if f.exists()]
    _write_intent(db, _sha256(staged), [f.name for f in present])
    swapped = False
    try:
        for f in present:
            os.replace(f, f.with_name(f.name + _ASIDE))
        _fsync_dir(db.parent)
        os.replace(staged, db)
        swapped = True
        _fsync_dir(db.parent)
    except BaseException:
        try:
            if swapped:
                _finish_swap(db)
            else:
                _undo_swap(db)
        except OSError as stuck:                 # The note stays, so the next start completes it
            raise BackupError(SWAP_PENDING) from stuck
        raise
    _finish_swap(db)


def restore_file(db_path, backup_path, secret: str | None = None, dek: bytes | None = None,
                 *, license_gate: LicenseGate | None = None, by: User | None = None,
                 recovery: bool = False, identity_confirmed: bool = False) -> Path | None:
    """recovery: a damaged live database, replaced on the typed secret alone and never settled."""
    license_gate = resolve_license_gate(db_path, license_gate)
    _require_restore_license(license_gate)
    if background_running():               # A live copy still holds the data or a part file: nothing is swapped
        raise BackupError(COPY_RUNNING)
    db = Path(db_path)
    recover_interrupted_restore(db)
    try:
        private_files.inspect_database(db)
        if db.exists() and db.stat().st_size:
            require_shop(db, create=True)
    except sqlite3.DatabaseError as error:
        # Only SQLite's explicit corruption codes can admit the damaged-file path.
        if (getattr(error, "sqlite_errorcode", 0) & 255) not in (sqlite3.SQLITE_CORRUPT, sqlite3.SQLITE_NOTADB):
            raise BackupError(_BUSY) from error
    except (UnsafeDatabase, OSError) as error:
        if _disk_full(error):
            raise BackupError(_RESTORE_DISK_FULL) from error
        raise BackupError(RESTORE_HELD if _held(error) else str(error)) from error
    if not recovery:
        _require_restore_permission(db, by)
    src = Path(backup_path)
    encrypted = src.suffix == vault.EXT
    if recovery and not encrypted:
        raise BackupError(PLAIN_REFUSED)
    staged = db.with_name(db.name + ".restore-new")
    mine = {p.resolve() for p in (staged, vault.part_path(staged), *_sidecars(staged),
                                  *(f.with_name(f.name + _ASIDE) for f in _sidecars(db)))}
    _in_flight.update(mine)
    stamp = datetime.now().strftime("%Y%m%d_%H%M%S_%f")
    safety = None
    try:
        _discard(staged)                                   # Leftovers of an interrupted attempt
        ring = None
        matched = True
        if encrypted:
            header = vault.open_vault(src, staged, dek=dek, secret=secret)
            ring = header["keyring"]
            if dek is None:
                dek = vault.unlock(ring, secret)
            if recovery:
                matched = _require_same_shop(dek, db, identity_confirmed)
        else:
            private_files.copy_plain(src, staged)
        ok, detail = verify_db_file(staged)
        if not ok:
            raise BackupError(detail)
        _protect_restored_consents(staged)
        _protect_restored_email(staged)
        for f in _sidecars(staged):
            f.unlink(missing_ok=True)
        # Admit the replacement before touching live files; once admitted, complete it atomically.
        _require_restore_license(license_gate)
        if recovery:
            if db.exists():
                safety = _keep_damaged(db, stamp)
                _record_recovery(staged, src, safety, matched)
                for f in _sidecars(staged):
                    f.unlink(missing_ok=True)
        elif db.exists():
            if not _settle_live_db(db):
                _keep_damaged(db, stamp)
            elif _has_users(db):                           # A database with no users is a new device: no safety copy needed
                sdir = private_files.directory(db.parent / "backups")
                safety, sealed = _save_safety(db, sdir, stamp, encrypted, dek, ring)
                if not sealed:                             # One fresh copy; both files stay for diagnosis
                    safety, sealed = _save_safety(db, sdir, datetime.now().strftime("%Y%m%d_%H%M%S_%f"),
                                                  encrypted, dek, ring)
                if not sealed:
                    raise BackupError(_SAFETY_UNVERIFIED)
        _fsync(staged)
        _swap_in(db, staged)
    except BaseException as e:
        _discard(staged)
        if _disk_full(e):
            raise BackupError(_RESTORE_DISK_FULL) from e
        if _held(e):
            raise BackupError(RESTORE_HELD) from e
        if isinstance(e, (OSError, sqlite3.Error)):
            raise BackupError(f"تعذّرت الاستعادة: {e}") from e
        raise
    finally:
        _in_flight.difference_update(mine)
    _fsync_dir(db.parent)
    if encrypted:
        try:
            _save_device_key(dek)
        except BackupError as e:
            log.warning("استُعيدت البيانات لكن تعذّر حفظ مفتاح الجهاز: %s", e)
    if not recovery:
        _record_restore(db, by, src, safety)               # Last: its failure is reported only after the restore is whole
    return safety


def restore_damaged(db_path, backup_path, secret: str, *, license_gate: LicenseGate | None = None,
                    identity_confirmed: bool = False) -> Path:
    """Swaps a damaged shop database for a verified copy and returns the kept damaged copy."""
    if database_damage(db_path) is None:
        try:
            open(db_path, "rb").close()          # A file held without sharing cannot be diagnosed: not "healthy"
        except OSError as e:
            if _held(e):
                raise BackupError(RESTORE_HELD) from e
        raise BackupError(_NOT_DAMAGED)
    kept = restore_file(db_path, backup_path, secret=secret or None, license_gate=license_gate,
                        recovery=True, identity_confirmed=identity_confirmed)
    if kept is None:
        raise BackupError(_NOT_DAMAGED)
    return kept


def _has_users(db_path) -> bool:
    """False for a missing, user-less or genuinely corrupt file; a locked or unknown failure fails closed."""
    try:
        with inspection(db_path) as con:
            return con.execute("SELECT count(*) FROM users").fetchone()[0] > 0
    except FileNotFoundError:
        return False
    except OSError as e:
        raise BackupError(RESTORE_HELD if _held(e) else str(e)) from e
    except sqlite3.OperationalError as e:
        msg = str(e).lower()
        if "no such table" in msg or "malformed" in msg or "not a database" in msg:
            return False
        raise BackupError(_BUSY) from e
    except sqlite3.DatabaseError as error:
        if (getattr(error, "sqlite_errorcode", 0) & 255) in (sqlite3.SQLITE_CORRUPT, sqlite3.SQLITE_NOTADB):
            return False
        raise BackupError(_BUSY) from error


# ---------- Schedule and health ----------

def _parse(ts: str) -> datetime | None:
    return datetime.strptime(ts, _TS) if ts else None


def _parse_past(ts: str) -> datetime | None:
    """A stamp from a clock that ran ahead counts as no stamp, so it never looks like a recent backup."""
    when = _parse(ts)
    return when if when is not None and when <= datetime.now() else None


def _test_target(con) -> tuple[BackupInfo | None, str]:
    """Prefers the off-device copy: that is the one a shop restores from after losing the machine."""
    folder = usb_dir(con)
    if folder and folder.exists():
        off = newest_restorable(con, folder)
        if off:
            return off, "الفلاشة"
    return newest_restorable(con), "الجهاز"


def _todays_dailies(today, folder=None) -> list[BackupInfo]:
    return [b for b in _not_future(list_backups(folder)) if b.kind == "daily" and b.at.date() == today]


def _supersede(earlier: list[BackupInfo], result: BackupResult) -> None:
    """Drops the earlier dailies of the day once their verified replacement is published and whole."""
    try:
        if not result.path.is_file() or result.path.stat().st_size != result.size_bytes:
            return
    except OSError:
        return
    for old in earlier:
        if old.path == result.path:
            continue
        try:
            old.path.unlink()
        except OSError:                     # Held open on Windows: a second copy of the day is harmless
            log.warning("تعذر حذف نسخة اليوم المستبدلة: %s", old.path.name)


def _daily_step(con, username: str | None, closing: bool) -> list[str]:
    today = datetime.now().date()
    last = _parse_past(settings.get(con, "backup.last_daily_at", ""))
    first = last is None or last.date() < today
    retry = bool(settings.get(con, _CLOSING_FAILED_AT, ""))     # The morning copy does not make the day done
    if not first and not closing and not retry:
        return []
    earlier = [] if first else _todays_dailies(today)
    done = []
    try:
        if closing and not retry:
            # Committed before the copy starts: a program cut off anywhere inside it still retakes the copy
            try:
                _put_backup_status(con, _CLOSING_FAILED_AT, _now_s())
            except sqlite3.Error:
                log.warning("تعذر تسجيل علامة إعادة نسخة الإغلاق", exc_info=True)
        result = create_backup(con, "daily", username=username, closing=closing or retry)
        _put_backup_status(con, "backup.last_daily_at", _now_s())
        if closing or retry:
            _put_backup_status(con, _CLOSING_FAILED_AT, "")
        done.append("نسخة يومية" if first else "نسخة الإغلاق")
        _supersede(earlier, result)
        for p in prune(dek=device_dek(con)):
            done.append(f"حُذفت نسخة قديمة {p.name}")
    except BackupError as e:
        done.append(f"فشلت النسخة اليومية: {e}")
        if closing:
            _put_backup_status(con, _CLOSING_FAILED_AT, _now_s())
    return done


def run_scheduled(con, username: str | None = None, *, closing: bool = False, settled=None) -> list[str]:
    """Closing also takes a fresh daily and updates a connected flash; settled follows the daily."""
    done = []
    stray = sweep_leftovers() + _sweep_restore_leftovers(con) + _sweep_usb_stages(con)
    if stray:
        done.append(f"تنظيف ملفات مؤقتة من عملية متوقفة: {ltr(str(len(stray)))}")
    if not is_encryption_ready(con):
        if settled is not None:
            settled.set()
        return ["التشفير غير مُعدّ؛ لا نسخ تلقائي"]
    pending = bool(settings.get(con, _CLOSING_FAILED_AT, ""))
    done.extend(_daily_step(con, username, closing))
    retried = pending and not settings.get(con, _CLOSING_FAILED_AT, "")      # the closing copy was retaken just now
    if settled is not None:
        settled.set()               # Not on an unexpected error: the job must report that one
    today = datetime.now().date()
    last_usb = _parse_past(settings.get(con, "backup.last_usb_at", ""))
    if usb_available(con) and (closing or retried or last_usb is None or last_usb.date() < today
                               or usb_attempt_failed(con)):
        try:
            copy_to_usb(con, username, replace_same_day=closing or retried)
            done.append("نسخة على الفلاشة")
        except BackupError as e:
            done.append(f"فشل النسخ إلى الفلاشة: {e}")
    last_test = _parse_past(settings.get(con, "backup.last_test_at", ""))
    if last_test is None or (datetime.now() - last_test).days >= RESTORE_TEST_DAYS:
        latest, where = _test_target(con)
        if latest:
            r = restore_test(con, latest.path, username=username)
            done.append(f"اختبار استعادة من {where}: " + ("نجح" if r.ok else f"فشل: {r.detail}"))
    return done


def health(con) -> tuple[str, str]:
    if not is_encryption_ready(con):
        return "danger", "النسخ الاحتياطي غير مُعدّ"
    key_state = device_key_state(con)
    if key_state == "mismatch":
        return "danger", "مفتاح الجهاز لا يخص هذه البيانات؛ أعد ربط الجهاز من الإعدادات"
    last_run = con.execute("SELECT status, detail FROM backup_runs WHERE action='backup' AND kind IN ('daily','manual') "
                           "ORDER BY id DESC LIMIT 1").fetchone()
    if last_run and last_run[0] == "failed":
        return "danger", f"فشلت آخر نسخة احتياطية: {last_run[1]}"
    auto_error = settings.get(con, AUTO_ERROR, "")
    if auto_error:
        failed_at = settings.get(con, AUTO_ERROR_AT, "")
        return "danger", f"فشلت آخر محاولة نسخ تلقائي أثناء العمل{f' ({ltr(failed_at[:16])})' if failed_at else ''}: {auto_error}"
    local_state, local_text = local_copy_state(con)
    if local_state == "danger":
        return "danger", f"النسخة المحلية: {local_text}"
    last_ok = _parse(settings.get(con, "backup.last_ok_at", ""))
    if last_ok is None:
        return "danger", "لم تُؤخذ نسخة احتياطية بعد"
    if last_ok > datetime.now():
        return "danger", "تاريخ آخر نسخة مسجّلة في المستقبل؛ راجع تاريخ الجهاز وساعته"
    if datetime.now() - last_ok > timedelta(days=STALE_DAYS):
        return "danger", f"آخر نسخة احتياطية منذ {ltr(str((datetime.now() - last_ok).days))} أيام"
    off_state, off_text = off_device_state(con)
    if off_state == "danger":
        return "danger", off_text
    last_test = con.execute("SELECT status FROM backup_runs WHERE action='restore_test' "
                            "ORDER BY id DESC LIMIT 1").fetchone()
    if last_test and last_test[0] == "failed":
        return "danger", "فشل آخر اختبار استعادة؛ راجع النسخة وأعد الاختبار"
    odd = invalid_named_backups()
    note = ""                                                  # Told beside any other warning, never hidden by it
    if odd:
        more = f" (و{ltr(str(len(odd) - 1))} غيره)" if len(odd) > 1 else ""
        note = f"ملف نسخة باسم غير صالح: {ltr(odd[0].name)}{more}؛ لا يُحتسب ولم يُحذف"

    dangling = dangling_audit_rows(con)
    if dangling:
        note += (" · " if note else "") + (f"سجل العمليات فيه {ltr(str(dangling))} سطرًا لمستخدم غير موجود في البيانات؛ "
                                           "بقي كما كُتب ولا يمنع النسخ")

    def warned(level: str, text: str) -> tuple[str, str]:
        return level, f"{text} · {note}" if note else text

    if local_state != "ok":
        return warned(local_state, f"النسخة المحلية: {local_text}")
    if key_state == "missing":
        return warned("warn", "مفتاح الجهاز مفقود؛ أعد ربط الجهاز من الإعدادات")
    if off_state == "warn":
        return warned("warn", off_text)
    if not last_test:
        return warned("warn", "لم يُجرَ اختبار استعادة بعد")
    if note:
        return "warn", note
    return "ok", f"آخر نسخة مسجّلة {ltr(last_ok.strftime('%Y-%m-%d %H:%M'))}"
