"""Quotes the interest VAT of a contract from the saved tax settings, or None when the feature is off."""
import sqlite3

from morv.core import installment_tax as calc
from morv.infra import tax_settings


def quote(con: sqlite3.Connection, *, sale_id: int, sale_date: str, financed: int, gross: int, markup: int,
          months: int) -> calc.InterestTax | None:
    """Refuses when the reference rate is missing or not yet in force on the sale date (art. 10 item 6)."""
    if not tax_settings.installment_tax_active(con):
        return None
    cfg = tax_settings.load(con)
    goods_tax = con.execute("SELECT tax_total FROM sales WHERE id=?", (sale_id,)).fetchone()[0] or 0
    if cfg.reference_rate_bp is None or not cfg.reference_date:
        raise calc.InterestTaxError("بيانات سعر الائتمان والخصم غير مكتملة؛ لا يُعتمد عقد خاضع للضريبة")
    if sale_date < cfg.reference_date:
        raise calc.InterestTaxError("تاريخ البيع قبل تاريخ سريان سعر الائتمان والخصم المحفوظ")
    return calc.compute(cfg.installment_base, financed, gross, goods_tax, markup, months,
                        cfg.reference_rate_bp, cfg.rate_bp)
