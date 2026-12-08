"""Bounded identity search across the existing record-owning sections."""
from dataclasses import dataclass

from morv.core.money import to_latin
from morv.core.text import norm_ar, scanner_fix
from morv.infra import users
from morv.infra.db.connection import read_snapshot

LIMIT_PER_KIND = 6
MAX_QUERY_LENGTH = 128


@dataclass(frozen=True)
class Hit:
    kind: str
    record_id: int
    title: str
    detail: str
    rank: int


@dataclass(frozen=True)
class _Source:
    tables: str
    display: str
    fields: tuple[tuple[str, str], ...]
    scope: str = "1"
    exact_only: tuple[tuple[str, str], ...] = ()


# These identity projections intentionally avoid financial aggregates and private profile fields.
_PARTY_FIELDS = (("r.name_norm", "name"), ("r.mobile", "phone"))
_SOURCES = {
    "customers": _Source("customers r", "r.name, r.mobile",
                         (*_PARTY_FIELDS, ("r.mobile2", "phone")), "r.active=1"),
    "suppliers": _Source("suppliers r", "r.name, r.mobile",
                         (*_PARTY_FIELDS, ("r.phone2", "phone")), "r.active=1"),
    "inventory": _Source(
        "items r LEFT JOIN item_attrs sz ON sz.item_id=r.id AND sz.field_key='size' "
        "LEFT JOIN item_attrs ah ON ah.item_id=r.id AND ah.field_key='ah'",
        "r.name, r.code || coalesce(' · ' || sz.value, ' · ' || ah.value, '')",
        (("r.name_norm", "name"), ("r.code", "compact"), ("r.barcode", "compact"),
         ("sz.value", "compact"), ("ah.value", "compact")), "r.active=1",
        (("r.code", "scan"), ("r.barcode", "scan"))),
    "sales": _Source("sales r LEFT JOIN customers c ON c.id=r.customer_id",
                     "r.number, coalesce(c.name, 'عميل نقدي')",
                     (("r.number", "code"), ("c.name_norm", "name"), ("c.mobile", "phone"))),
    "purchases": _Source("purchase_invoices r JOIN suppliers s ON s.id=r.supplier_id",
                         "r.number, s.name || ' · ' || r.supplier_invoice_no",
                         (("r.number", "code"), ("s.name_norm", "name"),
                          ("r.supplier_invoice_no", "code"))),
    "installments": _Source("installment_contracts r JOIN customers c ON c.id=r.customer_id",
                            "r.number, c.name",
                            (("r.number", "code"), ("c.name_norm", "name"), ("c.mobile", "phone"))),
}


def _allowed_kinds(con, by):
    if by is None:
        return ()
    try:
        current = users.get_user(con, by.id)
    except users.AuthError:
        return ()
    if not current.active:
        return ()
    perms = users.permissions(con, current)
    # Master-data pages are readable by active users, not just their editors.
    allowed = ["customers", "suppliers", "inventory"]
    if "sales.post" in perms:
        allowed.append("sales")
    if perms & {"purchases.post", "items.cost_view"}:
        allowed.append("purchases")
    if "installments.manage" in perms:
        allowed.append("installments")
    return tuple(allowed)


def _pattern(value):
    return value.replace("!", "!!").replace("%", "!%").replace("_", "!_")


def _parameters(query):
    code = to_latin(query).strip()
    compact = "".join(code.split())
    phone = "".join(ch for ch in code if ch.isascii() and ch.isdigit())
    if any(ch not in "0123456789+-() " for ch in code):
        phone = ""
    values = {"name": norm_ar(query), "code": code, "compact": compact,
              "phone": phone, "scan": scanner_fix(code)}
    params = dict(values)
    for key, value in values.items():
        escaped = _pattern(value)
        params[key + "_prefix"] = escaped + "%"
        params[key + "_part"] = "%" + escaped + "%"
    return params


def _condition(fields, suffix=""):
    op = "LIKE" if suffix else "= "
    escape = " ESCAPE '!'" if suffix else ""
    return " OR ".join(
        f"(:{key}<>'' AND {column} COLLATE NOCASE {op} :{key}{suffix}{escape})"
        for column, key in fields)


def _query(con, kind, params):
    source = _SOURCES[kind]
    exact = _condition(source.fields + source.exact_only)
    prefix = _condition(source.fields, "_prefix")
    partial = _condition(source.fields, "_part")
    rows = con.execute(
        f"SELECT r.id, {source.display}, CASE WHEN {exact} THEN 0 WHEN {prefix} THEN 1 ELSE 2 END "
        f"AS rank FROM {source.tables} WHERE ({source.scope}) AND (({partial}) OR ({exact})) "
        "ORDER BY rank, r.id DESC LIMIT :limit", {**params, "limit": LIMIT_PER_KIND})
    return tuple(Hit(kind, row_id, title, detail or "", rank) for row_id, title, detail, rank in rows)


def search(con, by, query: str) -> tuple[Hit, ...]:
    """Rank before limiting in SQL; return no record for blank or oversized input."""
    query = (query or "").strip()
    if not query or len(query) > MAX_QUERY_LENGTH:
        return ()
    params = _parameters(query)
    with read_snapshot(con):
        return tuple(hit for kind in _allowed_kinds(con, by) for hit in _query(con, kind, params))


def resolve(con, by, kind: str, record_id: int) -> Hit | None:
    """Recheck current access and existence by stable identity before navigation."""
    with read_snapshot(con):
        if kind not in _allowed_kinds(con, by):
            return None
        source = _SOURCES[kind]
        row = con.execute(
            f"SELECT r.id, {source.display} FROM {source.tables} WHERE ({source.scope}) AND r.id=?",
            (record_id,)).fetchone()
        return Hit(kind, row[0], row[1], row[2] or "", 0) if row else None
