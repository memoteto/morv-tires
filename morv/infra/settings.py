"""Read and write the settings table."""
import sqlite3

from morv.infra.db.connection import _license_maintenance, transaction
from morv.infra.users import audit


def get(con: sqlite3.Connection, key: str, default: str = "") -> str:
    row = con.execute("SELECT value FROM settings WHERE key=?", (key,)).fetchone()
    return row[0] if row else default


def put(con: sqlite3.Connection, key: str, value: str) -> None:
    con.execute(
        "INSERT INTO settings (key, value) VALUES (?, ?) "
        "ON CONFLICT(key) DO UPDATE SET value=excluded.value, "
        "updated_at=strftime('%Y-%m-%d %H:%M:%S','now','localtime')",
        (key, str(value)))

_UI_PREFERENCES = frozenset(("ui.font_family", "ui.font_size", "ui.theme", "ui.sidebar_collapsed"))


def report_favorites_key(user) -> str:
    return f"ui.report_favorites.{user.id}"


def put_preference(con, key: str, value: str, by=None) -> None:
    """With `by`, a changed value is audited (name, old, new) in the same transaction; no change, no line."""
    if key not in _UI_PREFERENCES and (by is None or key != report_favorites_key(by)):
        raise ValueError("not a UI preference")
    with _license_maintenance(con, "preference"):
        if by is None:
            put(con, key, value)
            return
        with transaction(con):
            old = get(con, key, "-")
            if old == str(value):
                return
            put(con, key, value)
            audit(con, by, "ui.preference", detail=f"{key} {old} → {value}")
