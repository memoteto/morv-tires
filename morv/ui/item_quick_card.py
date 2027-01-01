"""Light read-only item card for the invoice screens, opened by F1 or Ctrl+I without taking focus."""
from PySide6.QtCore import QEvent, QObject, QPoint, QRect, Qt
from PySide6.QtGui import QFontMetrics, QKeySequence, QShortcut
from PySide6.QtWidgets import (QApplication, QFrame, QMenu, QGridLayout, QHBoxLayout, QLabel, QScrollArea, QVBoxLayout,
                               QWidget)

from morv.core.money import fmt
from morv.core.text import ltr, norm_ar
from morv.infra import item_quick, items
from morv.ui.sales_presentation import TIER_SHORT
from morv.ui.widgets import field_label, muted

SHORTCUTS = ("F1", "Ctrl+I")
WIDTH = 400
PADDING = 14
GAP = 10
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


def _amount(piasters: int) -> str:
    return ltr(fmt(piasters))


def _divider() -> QFrame:
    line = QFrame()
    line.setObjectName("invoiceLineDivider")
    line.setFixedHeight(1)
    return line


def _fits(columns: list[list[str]]) -> bool:
    """True when every column at its widest text, with the gaps between them, fits the card's inner width."""
    metrics = QFontMetrics(QApplication.font())
    widest = [max(metrics.horizontalAdvance(text) for text in column) for column in columns]
    return sum(widest) + GAP * (len(columns) - 1) <= WIDTH - 2 * PADDING - 2


def _table(headers: list[str], rows: list[list[str]]) -> QWidget:
    """Compact table: muted header, one start alignment, a hairline between rows; stacked when too wide."""
    box = QWidget()
    grid = QGridLayout(box)
    grid.setContentsMargins(0, 0, 0, 0)
    grid.setHorizontalSpacing(GAP)
    grid.setVerticalSpacing(0)
    wide = _fits([[header, *(row[i] for row in rows)] for i, header in enumerate(headers)])
    if wide:
        for column, header in enumerate(headers):
            grid.addWidget(_cell(header, name="fieldLabel", align=START), 0, column)
            grid.setColumnStretch(column, 1)
        for number, row in enumerate(rows):
            grid.addWidget(_divider(), 2 * number + 1, 0, 1, len(headers))
            for column, text in enumerate(row):
                cell = _cell(text, align=START)
                cell.setContentsMargins(0, 1, 0, 1)
                grid.addWidget(cell, 2 * number + 2, column)
        return box
    line = 0                                    # Too wide for columns: each row becomes label-value lines
    for number, row in enumerate(rows):
        if number:
            grid.addWidget(_divider(), line, 0, 1, 2)
            line += 1
        for header, text in zip(headers, row, strict=True):
            grid.addWidget(_cell(header, name="fieldLabel", align=START), line, 0)
            grid.addWidget(_cell(text, align=START), line, 1)
            line += 1
    grid.setColumnStretch(1, 1)
    return box


def _facts(pairs: list[tuple[str, QWidget | str]]) -> QGridLayout:
    """Each label beside its value, two pairs to a line, so no value sits far from its name."""
    grid = QGridLayout()
    grid.setHorizontalSpacing(6)
    grid.setVerticalSpacing(4)
    for index, (label, value) in enumerate(pairs):
        line, side = divmod(index, 2)
        grid.addWidget(_text(label, name="fieldLabel", wrap=False), line, 3 * side)
        grid.addWidget(_text(value) if isinstance(value, str) else value, line, 3 * side + 1,
                       Qt.AlignmentFlag.AlignTop)
        grid.setColumnStretch(3 * side + 1, 1)
    grid.setColumnMinimumWidth(2, 8)
    return grid


def _section(title: str, body: QWidget | QGridLayout | QLabel, note: str = "") -> QWidget:
    box = QWidget()
    lay = QVBoxLayout(box)
    lay.setContentsMargins(0, 0, 0, 0)
    lay.setSpacing(3)
    head = QHBoxLayout()
    head.addWidget(field_label(title))
    if note:
        head.addWidget(muted(note))
    head.addStretch(1)
    lay.addLayout(head)
    lay.addWidget(body) if isinstance(body, QWidget) else lay.addLayout(body)
    return box


def _repeated(spec: str, name: str) -> bool:
    """True when the item name already states the size or capacity, so the subtitle need not repeat it."""
    squeeze = lambda text: "".join(norm_ar(text).split())          # noqa: E731
    return bool(spec) and squeeze(spec) in squeeze(name)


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
        lay.setContentsMargins(PADDING, 8, PADDING, 8)
        lay.setSpacing(5)
        lay.addWidget(_text(data.name, name="cardTitle"))
        spec = "" if _repeated(data.spec, data.name) else data.spec
        lay.addWidget(muted(" · ".join(part for part in (ltr(data.code), ltr(spec) if spec else "") if part)))
        facts = self._facts(data)
        if facts is not None:
            lay.addLayout(facts)
        lay.addWidget(self._prices(data))
        if data.on_hand is not None and data.lots:
            for section in self._lots(data):
                lay.addWidget(section)
        lay.addWidget(self._last_sale(data))
        if data.cost_visible and data.on_hand is not None:
            lay.addWidget(self._last_purchase(data))
        lay.addStretch(1)
        return body

    @staticmethod
    def _facts(data: item_quick.QuickItem) -> QGridLayout | None:
        """Brand, brand country and manufacturing country stay apart; the stock sits beside its label."""
        pairs: list[tuple[str, QWidget | str]] = [
            (label, value) for label, value in (("الماركة", data.brand), ("بلد العلامة", data.brand_country),
                                                 ("بلد التصنيع", data.origin)) if value]
        if data.on_hand is not None:
            pill = _cell(ltr(data.on_hand), name="pillDanger" if data.on_hand <= 0 else
                         "pillWarn" if data.on_hand < data.min_qty else "pillOk")
            pill.setMinimumWidth(48)
            holder = QWidget()
            row = QHBoxLayout(holder)
            row.setContentsMargins(0, 0, 0, 0)
            row.addWidget(pill)
            row.addStretch(1)
            pairs.append(("الرصيد الفعلي", holder))
        return _facts(pairs) if pairs else None

    @staticmethod
    def _prices(data: item_quick.QuickItem) -> QWidget:
        tiers = list(data.tier_prices.items())
        table = _table([TIER_SHORT[tier] for tier, _price in tiers], [[_amount(price) for _tier, price in tiers]])
        return _section("أسعار البيع", table, "ج.م")

    @staticmethod
    def _lots(data: item_quick.QuickItem) -> list[QWidget]:
        """Batches in one table (DOT only when some batch has one) and batch-specific prices in a second."""
        lots = data.lots[:MAX_LOTS]
        has_dot = any(lot.dot for lot in lots)
        headers = ["DOT" if has_dot else "الدفعة", "الكمية"] + (["تكلفة الوحدة"] if data.cost_visible else [])
        rows = []
        for lot in lots:
            ident = ltr(lot.dot) if lot.dot else ("—" if has_dot else ltr(lot.ref_no))
            row = [ident, ltr(lot.qty_on_hand)]
            if data.cost_visible:
                row.append(_money(lot.unit_cost) if lot.unit_cost is not None else "—")
            rows.append(row)
        sections = [_section("الدفعات", _table(headers, rows),
                             f"و{ltr(len(data.lots) - MAX_LOTS)} دفعة أخرى" if len(data.lots) > MAX_LOTS else "")]
        own = [lot for lot in lots if lot.own_prices]
        if own:
            tiers = list(own[0].own_prices)
            table = _table([headers[0]] + [TIER_SHORT[tier] for tier in tiers],
                           [[ltr(lot.dot) if lot.dot else ltr(lot.ref_no)] + [_amount(lot.own_prices[tier]) for tier in tiers]
                            for lot in own])
            sections.append(_section("أسعار خاصة بالدفعات", table, "ج.م"))
        return sections

    @staticmethod
    def _deal(title: str, values: list[tuple[str, str]], party: tuple[str, str | None] | None) -> QWidget:
        """One past deal: its figures in a table, and the customer or supplier beside its label."""
        box = QWidget()
        lay = QVBoxLayout(box)
        lay.setContentsMargins(0, 0, 0, 0)
        lay.setSpacing(3)
        lay.addWidget(field_label(title))
        lay.addWidget(_table([label for label, _value in values], [[value for _label, value in values]]))
        if party is not None and party[1]:
            lay.addLayout(_facts([party]))
        return box

    def _last_sale(self, data: item_quick.QuickItem) -> QWidget:
        sale = data.last_sale
        if sale is None:
            return _section("آخر بيع", _text("لا يوجد بيع سابق"))
        values = [("التاريخ", ltr(sale.date)), ("الكمية", ltr(sale.qty)), ("سعر الوحدة", _money(sale.unit_price))]
        if sale.basis:
            values.append(("أساس الضريبة", sale.basis))
        return self._deal("آخر بيع", values, ("العميل", sale.customer))

    def _last_purchase(self, data: item_quick.QuickItem) -> QWidget:
        purchase = data.last_purchase
        if purchase is None:
            return _section("آخر شراء", _text("لا يوجد شراء سابق"))
        values = [("التاريخ", ltr(purchase.date)), ("الكمية", ltr(purchase.qty)),
                  ("سعر الوحدة", _money(purchase.unit_cost))]
        if purchase.basis:
            values.append(("أساس الضريبة", purchase.basis))
        return self._deal("آخر شراء", values, ("المورد", purchase.supplier))

    # ---------- Placement ----------

    def _place(self, anchor: QRect) -> None:
        screen = (self.search.screen() or QApplication.primaryScreen()).availableGeometry()
        margin = 8
        width = min(WIDTH, screen.width() - 2 * margin)
        content = self._scroll.widget()
        content.setFixedWidth(width - 2)
        wanted = content.layout().totalHeightForWidth(width - 2)
        height = min(wanted + 2, screen.height() - 2 * margin)
        if wanted + 2 > height:         # a vertical bar will show: its width comes out of the content, never past it
            inner = width - 2 - self._scroll.verticalScrollBar().sizeHint().width()
            content.setFixedWidth(inner)
            wanted = content.layout().totalHeightForWidth(inner)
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

    def detach_filters(self) -> None:
        app = QApplication.instance()
        app.removeEventFilter(self)
        app.removeEventFilter(self._right_click)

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
