"""Private, independent owner license history and consistent backups."""
import os
import sqlite3
import time
from contextlib import closing
from dataclasses import dataclass
from pathlib import Path
from uuid import uuid4

from morv.core.licensing import verify_token
from morv.infra.db.connection import transaction
from tools import license_owner

_APPLICATION_ID = 0x4D4C4D31


@dataclass(frozen=True)
class Issuance:
    customer: str
    phone: str
    device: str
    kind: str
    starts_at: int
    expires_at: int | None
    token: str
    public_key: str

    def state(self, now: int) -> str:
        if now < self.starts_at:
            return "not_started"
        if self.expires_at is None:
            return "permanent"
        return "expired" if now >= self.expires_at else "trial"


class OwnerHistory:
    def __init__(self, folder: Path):
        self.folder = license_owner._outside_repo(folder)
        self.folder.mkdir(mode=0o700, parents=True, exist_ok=True)
        if os.name == "posix" and self.folder.stat().st_mode & 0o077:
            raise ValueError("مجلد المالك يجب أن يكون خاصًا بصاحبه (700)")
        self.path = self.folder / "license_history.sqlite3"
        self.key_path = self.folder / "owner.pem"
        if self.path.is_symlink():
            raise ValueError("مسار سجل التراخيص غير صالح")
        try:
            fd = os.open(self.path, os.O_CREAT | os.O_EXCL | os.O_WRONLY, 0o600)
        except FileExistsError:
            with closing(self._connect()) as con:
                self._check(con)
        else:
            os.close(fd)
            try:
                with closing(self._connect()) as con, transaction(con):
                    con.execute(f"PRAGMA application_id={_APPLICATION_ID}")
                    con.execute("PRAGMA user_version=1")
                    con.execute("""
                        CREATE TABLE issuance (
                            seq INTEGER PRIMARY KEY,
                            customer TEXT NOT NULL, phone TEXT NOT NULL,
                            device TEXT NOT NULL, kind TEXT NOT NULL,
                            starts_at INTEGER NOT NULL, expires_at INTEGER,
                            token TEXT NOT NULL UNIQUE, public_key TEXT NOT NULL
                        )
                    """)
                    con.execute("CREATE INDEX issuance_device ON issuance(device, seq)")
            except BaseException:
                self.path.unlink(missing_ok=True)
                raise

    def _connect(self):
        if self.path.is_symlink() or not self.path.is_file():
            raise ValueError("مسار سجل التراخيص غير صالح")
        if os.name == "posix" and self.path.stat().st_mode & 0o077:
            raise ValueError("صلاحيات ملف سجل التراخيص غير آمنة")
        return sqlite3.connect(self.path.resolve().as_uri() + "?mode=rw", uri=True, isolation_level=None)

    def _check(self, con):
        if (con.execute("PRAGMA application_id").fetchone()[0] != _APPLICATION_ID
                or con.execute("PRAGMA user_version").fetchone()[0] != 1):
            raise ValueError("هذا الملف ليس سجل تراخيص المالك المعتمد")

    def history(self) -> list[Issuance]:
        with closing(self._connect()) as con:
            self._check(con)
            rows = con.execute("""
                SELECT customer, phone, device, kind, starts_at, expires_at, token, public_key
                FROM issuance ORDER BY seq DESC
            """).fetchall()
        return [Issuance(*row) for row in rows]

    def generate_key(self, password: str) -> bytes:
        if self.history():
            raise ValueError("السجل مرتبط بمفتاح سابق؛ استعد المفتاح الأصلي")
        return license_owner.generate_key(self.key_path, password)

    def public_key(self, password: str) -> bytes:
        key = license_owner.load_key(self.key_path, password)
        public = key.public_key().public_bytes_raw()
        rows = self.history()
        if rows and rows[0].public_key != public.hex():
            raise ValueError("المفتاح لا يطابق سجل التراخيص")
        return public

    def issue(self, password: str, customer: str, phone: str, device: str,
              days: int | None, *, now: int | None = None) -> Issuance:
        customer, phone, device = customer.strip(), phone.strip(), device.strip().lower()
        if not customer or len(customer) > 160 or len(phone) > 60:
            raise ValueError("أدخل اسم العميل بصورة صحيحة")
        key = license_owner.load_key(self.key_path, password)
        public = key.public_key().public_bytes_raw()
        now = int(time.time()) if now is None else now
        with closing(self._connect()) as con, transaction(con):
            self._check(con)
            existing = con.execute("SELECT public_key FROM issuance ORDER BY seq DESC LIMIT 1").fetchone()
            if existing and existing[0] != public.hex():
                raise ValueError("المفتاح لا يطابق سجل التراخيص")
            if days is not None and con.execute(
                "SELECT 1 FROM issuance WHERE device=? AND kind='permanent' LIMIT 1", (device,)
            ).fetchone():
                raise ValueError("لا يمكن استبدال ترخيص دائم بترخيص تجريبي")
            token = license_owner.issue_token(key, device, starts_at=now, days=days)
            decoded = verify_token(token, public, device)
            record = Issuance(customer, phone, device, decoded.kind, decoded.starts_at,
                              decoded.expires_at, token, public.hex())
            con.execute("""
                INSERT INTO issuance(customer, phone, device, kind, starts_at, expires_at, token, public_key)
                VALUES (?, ?, ?, ?, ?, ?, ?, ?)
            """, (record.customer, record.phone, record.device, record.kind, record.starts_at,
                  record.expires_at, record.token, record.public_key))
        return record

    def backup(self) -> Path:
        folder = self.folder / "backups"
        folder.mkdir(mode=0o700, exist_ok=True)
        if folder.is_symlink() or (os.name == "posix" and folder.stat().st_mode & 0o077):
            raise ValueError("مجلد النسخ الاحتياطية غير آمن")
        target = folder / f"licenses-{time.time_ns()}-{uuid4().hex[:8]}.sqlite3"
        fd = os.open(target, os.O_CREAT | os.O_EXCL | os.O_WRONLY, 0o600)
        os.close(fd)
        try:
            with closing(self._connect()) as source, closing(sqlite3.connect(target)) as dest:
                self._check(source)
                source.backup(dest)
                self._check(dest)
                if dest.execute("PRAGMA integrity_check").fetchall() != [("ok",)]:
                    raise ValueError("تعذر التحقق من سلامة النسخة")
        except BaseException:
            target.unlink(missing_ok=True)
            raise
        return target


def latest_by_device(rows: list[Issuance]) -> list[Issuance]:
    result = {}
    for row in rows:
        result.setdefault(row.device, row)
    return list(result.values())


def search_history(rows: list[Issuance], query: str) -> list[Issuance]:
    query = query.strip().casefold()
    return [row for row in rows if any(query in value.casefold()
                                      for value in (row.customer, row.phone, row.device))]
