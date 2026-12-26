"""Private unposted working copies of sale and purchase invoices; never stock, entries or numbers."""
import json
import sqlite3
from dataclasses import dataclass

from morv.infra.db.connection import transaction
from morv.infra.users import audit, has_permission

PERMISSION = {"sale": "sales.post", "purchase": "purchases.post"}
MAX_PER_KIND = 50
MAX_PAYLOAD = 2_000_000


class DraftError(ValueError):
    pass


class DraftConflict(DraftError):
    """The stored draft is newer than the copy the caller saved from."""


@dataclass(frozen=True)
class Draft:
    id: int
    kind: str
    title: str
    payload: dict
    version: int
    updated_at: str


@dataclass(frozen=True)
class DraftInfo:
    id: int
    title: str
    version: int
    updated_at: str


def _allowed(con, by, kind: str) -> None:
    if kind not in PERMISSION:
        raise DraftError("نوع المسودة غير معروف")
    if by is None or not has_permission(con, by, PERMISSION[kind]):
        raise DraftError("لا تملك صلاحية مسودات هذا المستند")


def _json(payload) -> str:
    if not isinstance(payload, dict) or type(payload.get("schema")) is not int:
        raise DraftError("محتوى المسودة غير صالح")
    try:
        text = json.dumps(payload, ensure_ascii=False, sort_keys=True, separators=(",", ":"))
    except (TypeError, ValueError):
        raise DraftError("محتوى المسودة غير صالح") from None
    if len(text) > MAX_PAYLOAD:
        raise DraftError("المسودة أكبر من الحد المسموح")
    return text


def _own(con, by, draft_id: int, kind: str | None = None) -> tuple:
    row = con.execute("SELECT id, kind, owner_id, title, payload, version, updated_at FROM document_drafts WHERE id=?",
                      (draft_id,)).fetchone()
    if not row or row[2] != by.id or (kind and row[1] != kind):
        raise DraftError("المسودة غير موجودة")
    _allowed(con, by, row[1])
    return row


def save(con: sqlite3.Connection, by, *, kind: str, payload: dict, title: str = "", request_key: str | None = None,
         draft_id: int | None = None, expected_version: int | None = None) -> DraftInfo:
    """Create a draft once per request_key, or replace one the caller owns if nobody saved it since."""
    _allowed(con, by, kind)
    text, title = _json(payload), (title or "").strip()[:200]
    with transaction(con):
        if draft_id is None:
            if not isinstance(request_key, str) or len(request_key) < 8:
                raise DraftError("مفتاح الطلب مطلوب (8 أحرف على الأقل)")
            old = con.execute("SELECT id, kind, payload, title, version, updated_at FROM document_drafts "
                              "WHERE owner_id=? AND request_key=?", (by.id, request_key)).fetchone()
            if old:
                if (old[1], old[2]) != (kind, text):
                    raise DraftConflict("مفتاح الطلب سبق استخدامه لمسودة مختلفة")
                return DraftInfo(old[0], old[3], old[4], old[5])
            if con.execute("SELECT count(*) FROM document_drafts WHERE owner_id=? AND kind=?",
                           (by.id, kind)).fetchone()[0] >= MAX_PER_KIND:
                raise DraftError("بلغ عدد المسودات الحد الأقصى؛ احذف مسودة قديمة")
            new = con.execute("INSERT INTO document_drafts (kind, owner_id, title, payload, request_key) "
                              "VALUES (?,?,?,?,?)", (kind, by.id, title, text, request_key)).lastrowid
            audit(con, by, "draft.create", "document_drafts", new, kind)
            return DraftInfo(new, title, 1, _stamp(con, new))
        row = _own(con, by, draft_id, kind)
        if expected_version != row[5]:
            raise DraftConflict("تغيّرت المسودة من نافذة أخرى؛ أعد فتحها")
        con.execute("UPDATE document_drafts SET title=?, payload=?, version=version+1, "
                    "updated_at=strftime('%Y-%m-%d %H:%M:%S','now','localtime') WHERE id=?", (title, text, draft_id))
        return DraftInfo(draft_id, title, row[5] + 1, _stamp(con, draft_id))


def _stamp(con, draft_id: int) -> str:
    return con.execute("SELECT updated_at FROM document_drafts WHERE id=?", (draft_id,)).fetchone()[0]


def list_mine(con: sqlite3.Connection, by, kind: str) -> list[DraftInfo]:
    _allowed(con, by, kind)
    return [DraftInfo(*r) for r in con.execute(
        "SELECT id, title, version, updated_at FROM document_drafts WHERE owner_id=? AND kind=? "
        "ORDER BY updated_at DESC, id DESC", (by.id, kind))]


def load(con: sqlite3.Connection, by, draft_id: int, kind: str) -> Draft:
    row = _own(con, by, draft_id, kind)
    return Draft(row[0], row[1], row[3], json.loads(row[4]), row[5], row[6])


def delete(con: sqlite3.Connection, by, draft_id: int, kind: str, expected_version: int) -> None:
    """Remove a draft only at the version the caller last saw, so a newer save is never deleted."""
    if type(expected_version) is not int:
        raise DraftError("رقم إصدار المسودة مطلوب للحذف")
    with transaction(con):
        row = _own(con, by, draft_id, kind)
        if expected_version != row[5]:
            raise DraftConflict("تغيّرت المسودة من نافذة أخرى؛ أعد فتحها")
        con.execute("DELETE FROM document_drafts WHERE id=? AND version=?", (draft_id, expected_version))
        audit(con, by, "draft.delete", "document_drafts", draft_id, kind)
