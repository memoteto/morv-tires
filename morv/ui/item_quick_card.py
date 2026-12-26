"""Light read-only item card for the invoice screens, opened by F1 or Ctrl+I without taking focus."""
from PySide6.QtCore import QEvent, QPoint, QRect, Qt
from PySide6.QtGui import QKeySequence, QShortcut
from PySide6.QtWidgets import QApplication, QFrame, QLabel, QScrollArea, QVBoxLayout, QWidget

from morv.core import item_kinds
from morv.core.money import fmt
from morv.core.text import ltr
from morv.infra import item_quick, items
from morv.ui.sales_presentation import TIER_SHORT
from morv.ui.widgets import field_label, kv_row, muted

SHORTCUTS = ("F1", "Ctrl+I")
WIDTH = 400
MAX_LOTS = 6
_MODIFIER_KEYS = (Qt.Key.Key_Shift, Qt.Key.Key_Control, Qt.Key.Key_Alt, Qt.Key.Key_Meta, Qt.Key.Key_AltGr)


def _money(piasters: int) -> str:
    return f"{ltr(fmt(piasters))} ج.م"


def _text(text: str) -> QLabel:
    label = QLabel(text)
    label.setWordWrap(True)
    label.setTextFormat(Qt.TextFormat.PlainText)
    return label


def _lot_text(lot: item_quick.QuickLot) -> str:
    parts = [ltr(f"DOT {lot.dot}") if lot.dot else "دفعة", f"{ltr(lot.qty_on_hand)} قطعة", ltr(lot.ref_no)]
    if lot.unit_cost is not None:
        parts.append(f"تكلفة {_money(lot.unit_cost)}")
    if lot.own_prices:
        parts.append("سعر الدفعة: " + "، ".join(f"{TIER_SHORT[tier]} {_money(price)}"
                                                 for tier, price in lot.own_prices.items()))
    return " · ".join(parts)


def _sale_text(sale: item_quick.QuickSale) -> str:
    text = f"{ltr(sale.date)} · {ltr(sale.qty)} × {_money(sale.unit_price)}"
    return f"{text} · {sale.customer}" if sale.customer else text


def _purchase_text(purchase: item_quick.QuickPurchase) -> str:
    basis = f" ({purchase.basis})" if purchase.basis else ""
    return (f"{ltr(purchase.date)} · {purchase.supplier} · "
            f"{ltr(purchase.qty)} × {_money(purchase.unit_cost)}{basis}")


class ItemQuickCard(QFrame):
    """Floating card beside the search results or the current line; the invoice is never touched."""

    def __init__(self, page, search, rows):
        super().__init__(page)
        self.page, self.search, self.rows = page, search, rows
        self.setObjectName("card")
        self.setWindowFlags(Qt.WindowType.ToolTip)
        self.setAttribute(Qt.WidgetAttribute.WA_ShowWithoutActivating, True)
        outer = QVBoxLayout(self)
        outer.setContentsMargins(0, 0, 0, 0)
        self._scroll = QScrollArea()
        self._scroll.setWidgetResizable(True)
        self._scroll.setFrameShape(QFrame.Shape.NoFrame)
        self._scroll.setFocusPolicy(Qt.FocusPolicy.NoFocus)
        self._scroll.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        outer.addWidget(self._scroll)
        for key in SHORTCUTS:
            shortcut = QShortcut(QKeySequence(key), page, activated=self.toggle)
            shortcut.setContext(Qt.ShortcutContext.WindowShortcut)
            shortcut.setAutoRepeat(False)
        search.setToolTip("F1: بطاقة الصنف السريعة للنتيجة المحددة أو الصنف الحالي")
        self.hide()

    # ---------- Opening ----------

    def toggle(self) -> None:
        if self.isVisible():
            self.hide()
            return
        target = self._target()
        if target is not None:
            self.open(*target)

    def _target(self) -> tuple[int, QRect] | None:
        popup = self.search.popup
        if popup.isVisible():
            item_id = popup.highlighted_item_id()
            return (item_id, popup.frameGeometry()) if item_id else None
        focus = QApplication.focusWidget()
        for row in self.rows():
            widget = row["widget"]
            if focus is not None and (widget is focus or widget.isAncestorOf(focus)):
                return row["item_id"], QRect(widget.mapToGlobal(QPoint(0, 0)), widget.size())
        return None

    def open(self, item_id: int, anchor: QRect) -> None:
        session = self.search.form.session
        try:
            data = item_quick.load(session.con, item_id, show_cost=session.can_see_cost(),
                                   show_customer=session.can_read("sales.post"),
                                   tiers=item_quick.visible_tiers(session.con, session.user,
                                                                  getattr(self.search.form, "tier", None)))
        except items.ItemError:
            return
        self._scroll.setWidget(self._content(data))
        self.show()
        self._place(anchor)
        self._scroll.verticalScrollBar().setValue(0)

    # ---------- Content ----------

    def _content(self, data: item_quick.QuickItem) -> QWidget:
        body = QWidget()
        lay = QVBoxLayout(body)
        lay.setContentsMargins(14, 12, 14, 12)
        lay.setSpacing(4)
        title = _text(data.name)
        title.setObjectName("cardTitle")
        lay.addWidget(title)
        spec = " · ".join(part for part in (item_kinds.LABELS[data.kind], ltr(data.spec) if data.spec else "",
                                            ltr(data.code)) if part)
        lay.addWidget(muted(spec))
        for label, value in (("الماركة", data.brand), ("بلد العلامة", data.brand_country),
                             ("بلد التصنيع", data.origin)):
            if value:
                lay.addWidget(kv_row(label, _text(value), pad=1))
        if data.on_hand is not None:
            self._add_stock(lay, data)
        lay.addWidget(field_label("سعر البيع"))
        for tier, price in data.tier_prices.items():
            lay.addWidget(kv_row(TIER_SHORT[tier], _text(_money(price)), pad=1))
        lay.addWidget(field_label("آخر بيع"))
        lay.addWidget(_text(_sale_text(data.last_sale) if data.last_sale else "لا يوجد بيع سابق"))
        if data.cost_visible and data.on_hand is not None:
            lay.addWidget(field_label("آخر شراء"))
            lay.addWidget(_text(_purchase_text(data.last_purchase) if data.last_purchase else "لا يوجد شراء سابق"))
        lay.addStretch(1)
        return body

    @staticmethod
    def _add_stock(lay: QVBoxLayout, data: item_quick.QuickItem) -> None:
        pill = QLabel(ltr(data.on_hand))
        pill.setObjectName("pillDanger" if data.on_hand <= 0 else
                           "pillWarn" if data.on_hand < data.min_qty else "pillOk")
        lay.addWidget(kv_row("الرصيد الفعلي", pill, pad=2))
        for lot in data.lots[:MAX_LOTS]:
            lay.addWidget(_text(_lot_text(lot)))
        if len(data.lots) > MAX_LOTS:
            lay.addWidget(muted(f"و{ltr(len(data.lots) - MAX_LOTS)} دفعة أخرى"))

    # ---------- Placement ----------

    def _place(self, anchor: QRect) -> None:
        screen = (self.search.screen() or QApplication.primaryScreen()).availableGeometry()
        margin = 8
        width = min(WIDTH, screen.width() - 2 * margin)
        content = self._scroll.widget()
        content.setFixedWidth(width - 2)
        wanted = content.layout().totalHeightForWidth(width - 2)
        height = min(wanted + 2, screen.height() - 2 * margin)
        # Beside the list when it fits (the results stay readable), else below, else above, else clamped.
        for x, y in ((anchor.left() - width - margin, anchor.top()), (anchor.right() + margin, anchor.top()),
                     (anchor.right() - width + 1, anchor.bottom() + margin),
                     (anchor.right() - width + 1, anchor.top() - height - margin)):
            if QRect(x, y, width, height).intersected(screen) == QRect(x, y, width, height):
                break
        else:
            x, y = anchor.right() - width + 1, anchor.bottom() + margin
        x = max(screen.left() + margin, min(x, screen.right() + 1 - width - margin))
        y = max(screen.top() + margin, min(y, screen.bottom() + 1 - height - margin))
        self.setGeometry(x, y, width, height)

    # ---------- Closing ----------

    def showEvent(self, event) -> None:
        QApplication.instance().installEventFilter(self)
        super().showEvent(event)

    def hideEvent(self, event) -> None:
        QApplication.instance().removeEventFilter(self)
        super().hideEvent(event)

    def eventFilter(self, watched, event) -> bool:
        kind = event.type()
        if kind == QEvent.Type.KeyPress and event.key() not in _MODIFIER_KEYS:
            self.hide()
            return event.key() == Qt.Key.Key_Escape     # Esc only closes the card; the list stays
        if kind == QEvent.Type.ShortcutOverride and event.key() == Qt.Key.Key_Escape:
            event.accept()      # a window-level Esc shortcut must not take it before the card closes
        elif kind in (QEvent.Type.MouseButtonPress, QEvent.Type.ApplicationDeactivate, QEvent.Type.WindowDeactivate):
            self.hide()
        return False


def install(page, search, rows) -> ItemQuickCard:
    """Hook for an invoice page: `rows` returns its current line dicts (widget and item_id)."""
    return ItemQuickCard(page, search, rows)
