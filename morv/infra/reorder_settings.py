"""Supply days and safety days for the smart purchase plan: one general setting, optional per-item overrides."""
import sqlite3

from morv.core.reorder_plan import MAX_SETTING_DAYS
from morv.infra import settings, users
from morv.infra.db.connection import transaction

LEAD_KEY = "purchasing.lead_days"
SAFETY_KEY = "purchasing.safety_days"
SETTINGS_PERMISSION = "settings.edit"
ITEM_PERMISSION = "items.manage"


class ReorderSettingsError(ValueError):
    pass


def _days(value, label: str) -> int | None:
    """None means not set; zero is a real value. Anything else must be a whole number of days in range."""
    if value is None:
        return None
    if type(value) is not int or not 0 <= value <= MAX_SETTING_DAYS:
        raise ReorderSettingsError(f"{label}: عدد صحيح من 0 إلى {MAX_SETTING_DAYS} يومًا أو اتركه غير محدد")
    return value


def _stored(con, key: str) -> int | None:
    text = settings.get(con, key, "").strip()
    return int(text) if text.isdigit() else None


def general(con: sqlite3.Connection) -> tuple[int | None, int | None]:
    """(lead days, safety days) set by the manager; None while not set."""
    return _stored(con, LEAD_KEY), _stored(con, SAFETY_KEY)


def set_general(con, by, lead_days: int | None, safety_days: int | None) -> None:
    lead, safety = _days(lead_days, "مدة التوريد"), _days(safety_days, "أيام الأمان")
    with transaction(con):
        users.require(con, by, SETTINGS_PERMISSION, ReorderSettingsError)
        old = general(con)
        for key, value in ((LEAD_KEY, lead), (SAFETY_KEY, safety)):
            settings.put(con, key, "" if value is None else str(value))
        if old != (lead, safety):
            users.audit(con, by, "settings.reorder", "setting", "purchasing",
                        f"التوريد {_show(old[0])} → {_show(lead)} · الأمان {_show(old[1])} → {_show(safety)}")


def _show(value: int | None) -> str:
    return "غير محدد" if value is None else str(value)


def overrides(con: sqlite3.Connection) -> dict[int, tuple[int | None, int | None]]:
    """item id -> (lead days, safety days) for every item that overrides either, in one query."""
    return {i: (lead, safety) for i, lead, safety in con.execute(
        "SELECT item_id, lead_days, safety_days FROM item_reorder_settings")}


def set_item(con, by, item_id: int, lead_days: int | None, safety_days: int | None) -> None:
    """Override (or clear, with None) this item's supply and safety days; both None removes the row."""
    lead, safety = _days(lead_days, "مدة التوريد"), _days(safety_days, "أيام الأمان")
    with transaction(con):
        users.require(con, by, ITEM_PERMISSION, ReorderSettingsError)
        if con.execute("SELECT 1 FROM items WHERE id=?", (item_id,)).fetchone() is None:
            raise ReorderSettingsError("الصنف غير موجود")
        old = overrides(con).get(item_id, (None, None))
        if (lead, safety) == old:
            return
        if lead is None and safety is None:
            con.execute("DELETE FROM item_reorder_settings WHERE item_id=?", (item_id,))
        else:
            con.execute(
                "INSERT INTO item_reorder_settings (item_id, lead_days, safety_days, updated_by) VALUES (?,?,?,?) "
                "ON CONFLICT(item_id) DO UPDATE SET lead_days=excluded.lead_days, safety_days=excluded.safety_days, "
                "updated_by=excluded.updated_by, updated_at=strftime('%Y-%m-%d %H:%M:%S','now','localtime')",
                (item_id, lead, safety, by.id))
        users.audit(con, by, "item.reorder_settings", "item", item_id,
                    f"التوريد {_show(old[0])} → {_show(lead)} · الأمان {_show(old[1])} → {_show(safety)}")


def resolve(general_days: tuple[int | None, int | None], item: tuple[int | None, int | None] | None):
    """Each field: the item's own value when set, else the general one; the two never mix up unset and zero."""
    item = item or (None, None)
    return tuple(own if own is not None else base for own, base in zip(item, general_days, strict=True))
