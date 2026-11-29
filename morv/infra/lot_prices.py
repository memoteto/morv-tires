"""Optional per-batch sale prices that fall back to the item's prices; never touches cost or FIFO."""
import sqlite3

from morv.infra.db.connection import transaction
from morv.infra.users import audit, require

_COLUMNS = {"retail": "price_retail", "wholesale": "price_wholesale", "super": "price_super"}


class LotPriceError(Exception):
    pass


def get(con: sqlite3.Connection, lot_id: int) -> tuple:
    """The batch's own (retail, wholesale, super) prices; None where it follows the item."""
    row = con.execute("SELECT price_retail, price_wholesale, price_super FROM stock_lot_prices WHERE lot_id=?",
                      (lot_id,)).fetchone()
    return tuple(row) if row else (None, None, None)


def base_prices(con: sqlite3.Connection, lot_id: int) -> tuple:
    """The item prices a batch falls back to."""
    return tuple(con.execute("SELECT i.price_retail, i.price_wholesale, i.price_super FROM stock_lots l "
                             "JOIN items i ON i.id = l.item_id WHERE l.id=?", (lot_id,)).fetchone())


def effective(con: sqlite3.Connection, item_id: int, lot_id: int | None) -> tuple | None:
    """(retail, wholesale, super) a sale of this batch uses; None when the item does not exist."""
    item = con.execute("SELECT price_retail, price_wholesale, price_super FROM items WHERE id=?",
                       (item_id,)).fetchone()
    if item is None:
        return None
    own = get(con, lot_id) if lot_id is not None else (None, None, None)
    return tuple(mine if mine is not None else base for mine, base in zip(own, item, strict=True))


def tier_price(con: sqlite3.Connection, item_id: int, lot_id: int | None, tier: str) -> int:
    prices = effective(con, item_id, lot_id)
    return prices[list(_COLUMNS).index(tier)] if prices else 0


def allowed_prices(con: sqlite3.Connection, item_id: int, lot_ids) -> set | None:
    """Prices a line may use without the override permission: valid for every batch it takes from."""
    found = [effective(con, item_id, lot) for lot in (lot_ids or (None,))]
    sets = [set(prices) for prices in found if prices]
    return set.intersection(*sets) if sets else None


def set_prices(con: sqlite3.Connection, by, lot_id: int, retail: int | None, wholesale: int | None,
               super_price: int | None) -> None:
    """Empty prices follow the item; all three empty removes the batch's own prices."""
    prices = (retail, wholesale, super_price)
    for value in prices:
        if value is not None and (type(value) is not int or value <= 0):
            raise LotPriceError("سعر الدفعة عدد موجب أو يُترك فارغًا")
    with transaction(con):
        require(con, by, "items.prices", LotPriceError)
        if not con.execute("SELECT 1 FROM stock_lots WHERE id=?", (lot_id,)).fetchone():
            raise LotPriceError("الدفعة غير موجودة")
        if all(value is None for value in prices):
            con.execute("DELETE FROM stock_lot_prices WHERE lot_id=?", (lot_id,))
        else:
            con.execute(
                "INSERT INTO stock_lot_prices (lot_id, price_retail, price_wholesale, price_super, user_id) "
                "VALUES (?,?,?,?,?) ON CONFLICT(lot_id) DO UPDATE SET price_retail=excluded.price_retail, "
                "price_wholesale=excluded.price_wholesale, price_super=excluded.price_super, "
                "user_id=excluded.user_id, updated_at=strftime('%Y-%m-%d %H:%M:%S', 'now', 'localtime')",
                (lot_id, *prices, by.id))
        audit(con, by, "lot.prices", "stock_lot", lot_id, " · ".join(str(v) if v else "-" for v in prices))
