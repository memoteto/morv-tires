"""Dialog that sets the optional sale prices of one stock batch; empty fields follow the item."""
from morv.core.money import MoneyError, fmt, parse_money
from morv.infra import lot_prices
from morv.ui.modal import Modal
from morv.ui.widgets import field, ltr_edit, muted

_TIERS = (("قطاعي", "price_retail"), ("جملة", "price_wholesale"), ("جملة الجملة", "price_super"))


class LotPriceDialog(Modal):
    def __init__(self, session, lot_id: int, parent=None):
        super().__init__("أسعار بيع الدفعة", parent, size="small")
        self.session, self.lot_id = session, lot_id
        item = lot_prices.base_prices(session.con, lot_id)
        own = lot_prices.get(session.con, lot_id)
        self.body.addWidget(muted("اترك الحقل فارغًا ليتبع سعر الصنف. لا يتغير سعر أي فاتورة سابقة، "
                                  "ولا تتأثر تكلفة الشراء أو FIFO."))
        self.edits = []
        for (title, _column), base, mine in zip(_TIERS, item, own, strict=True):
            edit = ltr_edit(f"سعر الصنف {fmt(base)}")
            edit.setText(f"{mine // 100}.{mine % 100:02d}" if mine else "")
            self.edits.append(edit)
            self.body.addWidget(field(title, edit))
        self.add_footer("حفظ الأسعار", self.save, "إلغاء")

    def save(self) -> None:
        try:
            prices = [parse_money(e.text()) if e.text().strip() else None for e in self.edits]
            lot_prices.set_prices(self.session.con, self.session.user, self.lot_id, *prices)
        except (MoneyError, lot_prices.LotPriceError) as e:
            self.notice.show_message(str(e))
            return
        self.accept()
