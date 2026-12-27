"""Light read-only item card for the invoice screens, opened by F1 or Ctrl+I without taking focus."""
from PySide6.QtCore import QEvent, QObject, QPoint, QRect, Qt
from PySide6.QtGui import QKeySequence, QShortcut
from PySide6.QtWidgets import (QApplication, QFrame, QMenu, QGridLayout, QHBoxLayout, QLabel, QScrollArea, QVBoxLayout,
                               QWidget)

from morv.core.money import fmt
from morv.core.text import ltr
from morv.infra import item_quick, items
from morv.ui.sales_presentation import TIER_SHORT
from morv.ui.widgets import field_label, muted

SHORTCUTS = ("F1", "Ctrl+I")
WIDTH = 400
MAX_LOTS = 6
START = Qt.AlignmentFlag.AlignRight | Qt.AlignmentFlag.AlignAbsolute   # the reading start of an RTL column
_MODIFIER_KEYS = (Qt.Key.Key_Shift, Qt.Key.Key_Control, Qt.Key.Key_Alt, Qt.Key.Key_Meta, Qt.Key.Key_AltGr)


def _money(piasters: int) -> str:
    """Amount and currency joined by a no-break space, so the symbol never wraps away from the number."""
    return f"{ltr(fmt(piasters))}\u00a0ج.م"


def _text(text: str, *, name: str | None = None, wrap: bool = True) -> QLabel:
    label = QLabel(text)
    label.setWordWrap(wrap)
    label.setTextFormat(Qt.TextFormat.PlainText)
    if name:
        label.setObjectName(name)
    return label


def _cell(text: str, *, name: str | None = None, align=Qt.AlignmentFlag.AlignCenter) -> QLabel:
    label = _text(text, name=name, wrap=False)
    label.setAlignment(align | Qt.AlignmentFlag.AlignVCenter)
    return label


def _sale_line(sale: item_quick.QuickSale) -> str:
    return f"{ltr(sale.date)} · {ltr(sale.qty)} × {_money(sale.unit_price)}"


def _purchase_line(purchase: item_quick.QuickPurchase) -> str:
    return f"{ltr(purchase.date)} · {ltr(purchase.qty)} × {_money(purchase.unit_cost)}"


def _deal(title: str, line: str, party: str | None, extra: str = "") -> QWidget:
    """One past deal: its title and figures on a clear line, the (possibly long) party name below it."""
    box = QWidget()
    lay = QVBoxLayout(box)
    lay.setContentsMargins(0, 0, 0, 0)
    lay.setSpacing(1)
    head = QHBoxLayout()
    head.addWidget(field_label(title))
    if extra:
        head.addWidget(muted(extra))
    head.addStretch(1)
    lay.addLayout(head)
    lay.addWidget(_text(line, wrap=False))
    if party:
        lay.addWidget(_text(party))
    return box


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
        self._right_click = _RightClick(self)
        QApplication.instance().installEventFilter(self._right_click)   # Right click on a line or result: same card
        self.hide()

    def context_menu(self, watched, event) -> bool:
        if event.type() != QEvent.Type.ContextMenu or not isinstance(watched, QWidget):
            return False
        popup = self.search.popup
        # The result list is its own window, so isAncestorOf (which stops at windows) cannot tell it from other popups.
        in_popup = popup.isVisible() and (watched is popup or popup.isAncestorOf(watched))
        if not in_popup and not (self.page.isVisible() and (watched is self.page or self.page.isAncestorOf(watched))):
            return False
        if in_popup:
            button = watched
            while button is not None and button is not popup and button.property("item_id") is None:
                button = button.parentWidget()
            item_id = button.property("item_id") if button is not None and button is not popup else None
            anchor = popup.frameGeometry()
        else:
            hit = next((r for r in self.rows() if r["widget"] is watched or r["widget"].isAncestorOf(watched)), None)
            if hit is None:
                return False
            item_id, anchor = hit["item_id"], QRect(hit["widget"].mapToGlobal(QPoint(0, 0)), hit["widget"].size())
        if not item_id:
            return False
        menu = QMenu(watched)
        menu.addAction("بطاقة الصنف السريعة (F1)", lambda: self.open(item_id, anchor))
        _run_menu(menu, event.globalPos())
        return True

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
        lay.setSpacing(8)
        lay.addWidget(_text(data.name, name="cardTitle"))
        lay.addWidget(muted(" · ".join(part for part in (ltr(data.code), ltr(data.spec) if data.spec else "")
                                       if part)))
        origin = self._origin(data)
        if origin is not None:
            lay.addLayout(origin)
        if data.on_hand is not None:
            self._add_stock(lay, data)
        lay.addLayout(self._prices(data))
        if data.on_hand is not None and data.lots:
            lay.addLayout(self._lots(data))
        lay.addWidget(_deal("آخر بيع", _sale_line(data.last_sale) if data.last_sale else "لا يوجد بيع سابق",
                            data.last_sale.customer if data.last_sale else None))
        if data.cost_visible and data.on_hand is not None:
            purchase = data.last_purchase
            lay.addWidget(_deal("سعر آخر شراء", _purchase_line(purchase) if purchase else "لا يوجد شراء سابق",
                                purchase.supplier if purchase else None, purchase.basis if purchase else ""))
        lay.addStretch(1)
        return body

    @staticmethod
    def _origin(data: item_quick.QuickItem) -> QGridLayout | None:
        """Brand, the brand's country and the country of manufacture, each under its own label."""
        facts = [(label, value) for label, value in (("الماركة", data.brand), ("بلد العلامة", data.brand_country),
                                                      ("بلد التصنيع", data.origin)) if value]
        if not facts:
            return None
        grid = QGridLayout()
        grid.setHorizontalSpacing(12)
        grid.setVerticalSpacing(1)
        for column, (label, value) in enumerate(facts):
            grid.addWidget(_cell(label, name="fieldLabel", align=START), 0, column)
            grid.addWidget(_cell(value, align=START), 1, column)
            grid.setColumnStretch(column, 1)
        return grid

    @staticmethod
    def _add_stock(lay: QVBoxLayout, data: item_quick.QuickItem) -> None:
        row = QHBoxLayout()
        row.addWidget(field_label("الرصيد الفعلي"))
        row.addStretch(1)
        pill = _cell(ltr(data.on_hand), name="pillDanger" if data.on_hand <= 0 else
                     "pillWarn" if data.on_hand < data.min_qty else "pillOk")
        pill.setMinimumWidth(56)
        row.addWidget(pill)
        lay.addLayout(row)

    @staticmethod
    def _prices(data: item_quick.QuickItem) -> QGridLayout:
        grid = QGridLayout()
        grid.setHorizontalSpacing(12)
        grid.setVerticalSpacing(1)
        for column, (tier, price) in enumerate(data.tier_prices.items()):
            grid.addWidget(_cell(TIER_SHORT[tier], name="fieldLabel", align=START), 0, column)
            amount = _cell(_money(price), align=START)
            amount.setObjectName("cardTitle")
            grid.addWidget(amount, 1, column)
        return grid

    @staticmethod
    def _lots(data: item_quick.QuickItem) -> QGridLayout:
        """Small batch table: DOT, quantity and, only for a reader who may see cost, the batch's unit cost."""
        grid = QGridLayout()
        grid.setHorizontalSpacing(12)
        grid.setVerticalSpacing(2)
        headers = ["DOT", "الكمية"] + (["تكلفة الدفعة"] if data.cost_visible else [])
        for column, title in enumerate(headers):
            head = _cell(title, name="fieldLabel", align=START)
            grid.addWidget(head, 0, column)
            grid.setColumnStretch(column, 1)
        for row, lot in enumerate(data.lots[:MAX_LOTS], start=1):
            cells = [ltr(lot.dot) if lot.dot else "—", ltr(lot.qty_on_hand)]
            if data.cost_visible:
                cells.append(_money(lot.unit_cost) if lot.unit_cost is not None else "—")
            for column, text in enumerate(cells):
                grid.addWidget(_cell(text, align=START), row, column)
            if lot.own_prices:
                grid.addWidget(muted("سعر الدفعة: " + "، ".join(f"{TIER_SHORT[tier]} {_money(price)}"
                                                                for tier, price in lot.own_prices.items())),
                               row, len(headers))
        if len(data.lots) > MAX_LOTS:
            grid.addWidget(muted(f"و{ltr(len(data.lots) - MAX_LOTS)} دفعة أخرى"), MAX_LOTS + 1, 0, 1, len(headers))
        return grid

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


def _run_menu(menu: QMenu, pos) -> None:
    menu.exec(pos)


class _RightClick(QObject):
    """Always-on filter forwarding right clicks to the card."""

    def __init__(self, card):
        super().__init__(card)
        self.card = card

    def eventFilter(self, watched, event) -> bool:
        return self.card.context_menu(watched, event)


def install(page, search, rows) -> ItemQuickCard:
    """Hook for an invoice page: `rows` returns its current line dicts (widget and item_id)."""
    return ItemQuickCard(page, search, rows)
