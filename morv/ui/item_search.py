"""Shared invoice item lookup and keyboard selection."""
import re
from itertools import zip_longest

from PySide6.QtCore import QEvent, QPoint, Qt, QTimer
from PySide6.QtWidgets import (
    QComboBox, QDialog, QFrame, QGridLayout, QHBoxLayout, QLabel, QLineEdit,
    QPushButton, QScrollArea, QSizePolicy, QVBoxLayout, QWidget,
)

from morv.core.money import fmt
from morv.core.text import ltr, norm_ar
from morv.infra import inventory, items
from morv.ui import icons
from morv.ui.inventory_page import ItemDialog
from morv.ui.invoice_lines import wrapping_line_label
from morv.ui.widgets import ICON_MUTED, chip, icon_button, muted, trail_icon

KIND_ICON = {"tire": "tire", "battery": "battery", "service": "service"}


def _extra_spec(name, spec):
    if not spec:
        return ""
    # A full token match tolerates spaces, digit variants and letter case.
    pattern = r"\s*".join(re.escape(ch) for ch in norm_ar(spec) if not ch.isspace())
    return "" if re.search(r"(?<![a-z0-9])" + pattern + r"(?![a-z0-9])", norm_ar(name)) else spec


class _CatalogueLabel(QLabel):
    def __init__(self, text):
        super().__init__(text)
        self._full_text = text
        self.setTextFormat(Qt.TextFormat.PlainText)
        self.setSizePolicy(QSizePolicy.Policy.Ignored, QSizePolicy.Policy.Preferred)
        self.setAccessibleName(text)
        self.setToolTip(text)

    def resizeEvent(self, event):
        super().resizeEvent(event)
        self.setText(self.fontMetrics().elidedText(self._full_text, Qt.TextElideMode.ElideRight,
                                                   self.contentsRect().width()))


class _ItemPopup(QFrame):
    """Floating list that appears under the item search field."""

    def __init__(self, parent=None, *, docked=False):
        super().__init__(parent)
        self.docked = docked
        self.selected = -1
        self.setObjectName("card")
        if not docked:
            self.setWindowFlags(Qt.WindowType.ToolTip)
            self.setAttribute(Qt.WidgetAttribute.WA_ShowWithoutActivating, True)
        outer = QVBoxLayout(self)
        outer.setContentsMargins(0, 0, 0, 0)
        self._scroll = QScrollArea()
        self._scroll.setWidgetResizable(True)
        self._scroll.setFrameShape(QFrame.Shape.NoFrame)
        self._scroll.setFocusPolicy(Qt.FocusPolicy.NoFocus)
        self._scroll.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        self._content = QWidget()
        self._layout = (QGridLayout if docked else QVBoxLayout)(self._content)
        if docked:
            self._layout.setAlignment(Qt.AlignmentFlag.AlignTop)
            self._columns = 1
            self._dense = True
        self._scroll.setWidget(self._content)
        outer.addWidget(self._scroll)
        self._layout.setContentsMargins(*(2, 2, 2, 2) if docked else (6, 6, 6, 6))
        self._layout.setSpacing(2)
        self._result_count = 0


    def _size_catalogue_card(self, card):
        card.setProperty("catalogueDensity", "dense" if self._dense else "regular")
        card.style().unpolish(card)
        card.style().polish(card)
        card.setFixedHeight(68 if self._dense else 103)

    def set_catalogue_columns(self, columns, *, dense):
        if not self.docked or (self._columns == columns and self._dense == dense):
            return
        self._columns = columns
        self._dense = dense
        widgets = []
        while self._layout.count():
            widgets.append(self._layout.takeAt(0).widget())
        for index, widget in enumerate(widgets):
            self._layout.addWidget(widget, index // columns, index % columns)
            if index < self._result_count:
                self._size_catalogue_card(widget)
        for col in range(3):
            self._layout.setColumnStretch(col, int(col < columns))

    def show_results(self, rows, on_pick, on_new, query: str, *, sale_price=None, balances=None,
                     models=None, dots=None, tier=None) -> None:
        while self._layout.count():
            item = self._layout.takeAt(0)
            if item.widget():
                item.widget().hide()
                item.widget().deleteLater()
        price_labels, stock_labels = [], []
        limit = 12 if self.docked else 8
        for index, row in enumerate(rows[:limit]):
            item_id, kind, _code, name = row[0], row[1], row[2], row[3]
            spec = _extra_spec(name, row[4])
            btn = QPushButton()
            btn.setFlat(True)
            btn.setSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Fixed)
            btn.setFixedHeight(50)
            btn.setObjectName("itemResult")
            btn.setCheckable(True)
            inner = (QVBoxLayout if self.docked else QHBoxLayout)(btn)
            if self.docked:
                self._size_catalogue_card(btn)
                inner.setSpacing(0)
            inner.setContentsMargins(6, 1, 6, 1) if self.docked else inner.setContentsMargins(8, 4, 8, 4)
            ic = QLabel()
            ic.setPixmap(icons.icon(KIND_ICON.get(kind, "inventory"), ICON_MUTED, 18).pixmap(18, 18))
            name_lbl = _CatalogueLabel(name) if self.docked else wrapping_line_label(name)
            name_lbl.setObjectName("cardTitle")
            name_lbl.setTextFormat(Qt.TextFormat.PlainText)
            name_lbl.setToolTip(name)
            if self.docked:
                btn.setAccessibleName(f"أضف إلى الفاتورة: {name}")
                btn.setToolTip(f"اضغط لإضافة «{name}» إلى الفاتورة")
                title = QHBoxLayout()
                title.addWidget(ic)
                title.addWidget(name_lbl, 1)
                title.addWidget(muted("+"))
                inner.addLayout(title)
            else:
                inner.addWidget(ic, 0, Qt.AlignmentFlag.AlignVCenter)
                inner.addWidget(name_lbl, 1)
            if self.docked:
                model = _extra_spec(name, (models or {}).get(item_id, ""))
                options = (dots or {}).get(item_id, ())
                details = QHBoxLayout()
                details.setSpacing(8)
                label = _CatalogueLabel(" · ".join(ltr(v) for v in (row[4], model) if v))
                label.setObjectName("muted")
                details.addWidget(label, 1)
                if options:
                    dot_text = " / ".join(ltr(d) for d in options[:2])
                    note = muted(f"DOT: {dot_text}" + (" …" if len(options) > 2 else ""))
                    note.setToolTip(" / ".join(ltr(d) for d in options) + " · الدفعة تُختار من سطر الفاتورة")
                    details.addWidget(note)
                inner.addLayout(details)
            elif spec:
                spec_lbl = muted(ltr(spec))
                spec_lbl.setWordWrap(False)
                inner.addWidget(spec_lbl, 0, Qt.AlignmentFlag.AlignVCenter)
            if sale_price is not None:
                tier_text = f"{tier}: " if tier else ""
                price = chip(f"{tier_text}{ltr(fmt(sale_price(*row[5:8])))} ج.م")
                price.setAlignment(Qt.AlignmentFlag.AlignCenter)
                price_labels.append(price)
                stock = QLabel()
                stock.setAlignment(Qt.AlignmentFlag.AlignCenter)
                if kind in ("tire", "battery"):
                    qty = balances.get(item_id, 0)
                    caption = "رصيد فعلي" if self.docked else "متوفر"
                    stock.setText(f"{caption}: {ltr(qty)}")
                    stock.setObjectName("pillDanger" if qty <= 0 else
                                        "pillWarn" if qty < row[8] else "pillOk")
                    stock.setToolTip("الرصيد الفعلي بالمخزون قبل احتساب سطور الفاتورة الحالية")
                stock_labels.append(stock)
                shown = QHBoxLayout() if self.docked else inner
                if self.docked:
                    shown.setSpacing(6)
                shown.addWidget(stock, 0, Qt.AlignmentFlag.AlignVCenter)
                shown.addWidget(price, 0, Qt.AlignmentFlag.AlignVCenter)
                if self.docked:
                    inner.addLayout(shown)
            elif self.docked:
                qty = (balances or {}).get(item_id, 0)
                inner.addWidget(muted(f"بالمخزون قبل الاستلام: {ltr(qty)}"))
            btn.clicked.connect(lambda _, iid=item_id, ik=kind, iname=name: on_pick(iid, ik, iname))
            if self.docked:
                self._layout.addWidget(btn, index // self._columns, index % self._columns)
            else:
                self._layout.addWidget(btn)
        for labels in (() if self.docked else (price_labels, stock_labels)):
            for label in labels:
                label.ensurePolished()
            width = max((label.sizeHint().width() for label in labels), default=0)
            for label in labels:
                label.setFixedWidth(width)
        if on_new is not None:
            new_btn = QPushButton(f"+ صنف جديد سريع: {query}" if query else "+ صنف جديد سريع")
            new_btn.setObjectName("primary")
            new_btn.setFlat(True)
            new_btn.setFixedHeight(38)
            new_btn.clicked.connect(on_new)
            self._layout.addWidget(new_btn)
        if self.docked:
            if not rows:
                self._layout.addWidget(muted("لا توجد أصناف مطابقة."), 0, 0)
            elif len(rows) > limit:
                self._layout.addWidget(muted("أول 12 نتيجة؛ استخدم البحث أو التصنيف للمزيد."),
                                       (limit + self._columns - 1) // self._columns, 0, 1, self._columns)
        self.selected = -1
        self._result_count = min(limit, len(rows))

    def _row_metrics(self, button):
        inner = button.layout()
        name = inner.itemAt(1).widget()
        margins = inner.contentsMargins()
        others = [inner.itemAt(i).widget() for i in range(inner.count()) if i != 1]
        for widget in (name, *others):
            widget.ensurePolished()
        reserved = (margins.left() + margins.right()
                    + max(0, inner.spacing()) * (inner.count() - 1)
                    + sum(max(w.minimumWidth(), w.sizeHint().width()) for w in others))
        natural = name.fontMetrics().horizontalAdvance(name.text()) + 4
        return name, reserved, natural, margins.top() + margins.bottom()

    def _size_rows(self, metrics, row_width):
        for button, (name, reserved, _, padding) in metrics:
            name_width = max(1, row_width - reserved - 4)
            button.setFixedHeight(max(50, name.heightForWidth(name_width) + padding + 4))
        self._layout.invalidate()
        return self._layout.sizeHint().height()

    def place_below_or_above(self, field):
        self.winId()
        native = self.windowHandle().frameMargins()
        self._place(field, native)
        self.show()
        # Some platforms only know the final frame extents after mapping the window.
        actual = self.windowHandle().frameMargins()
        if actual != native or not field.screen().availableGeometry().contains(self.frameGeometry()):
            self._place(field, actual)
        self._scroll.verticalScrollBar().setValue(0)

    def _place(self, field, native):
        screen = field.screen().availableGeometry()
        anchor = field.mapToGlobal(QPoint(0, 0))
        native_w = native.left() + native.right()
        native_h = native.top() + native.bottom()
        max_width = max(1, screen.width() - native_w)
        margins = self._layout.contentsMargins()
        frame = self.contentsMargins()
        inset = margins.left() + margins.right() + frame.left() + frame.right() + 4
        metrics = [(self._layout.itemAt(i).widget(),
                    self._row_metrics(self._layout.itemAt(i).widget()))
                   for i in range(self._result_count)]
        wanted = max((reserved + natural for _, (_, reserved, natural, _) in metrics), default=0)
        width = min(max(field.width(), wanted + inset), max_width)
        height = self._size_rows(metrics, width - inset)
        vertical_inset = frame.top() + frame.bottom() + 4
        top = max(screen.top(), min(anchor.y(), screen.bottom() + 1))
        bottom = max(screen.top(), min(anchor.y() + field.height(), screen.bottom() + 1))
        above, below = top - screen.top(), screen.bottom() + 1 - bottom
        use_below = height + vertical_inset + native_h <= below or below >= above
        available = max(1, (below if use_below else above) - native_h)
        if height + vertical_inset > available:
            bar_width = self._scroll.verticalScrollBar().sizeHint().width()
            width = min(max(width, wanted + inset + bar_width), max_width)
            height = self._size_rows(metrics, width - inset - bar_width)
        self._content.setMinimumHeight(height)
        popup_height = min(height + vertical_inset, available)
        outer_width = width + native_w
        outer_height = popup_height + native_h
        x = max(screen.left(), min(anchor.x() + field.width() - outer_width,
                                   screen.right() + 1 - outer_width))
        y = bottom if use_below else top - outer_height
        y = max(screen.top(), min(y, screen.bottom() + 1 - outer_height))
        self.resize(width, popup_height)
        self.move(x, y)

    def reset_selection(self):
        if self.selected >= 0:
            self._layout.itemAt(self.selected).widget().setChecked(False)
            self.selected = -1

    def move_selection(self, step):
        count = self._result_count
        if count <= 0:
            return
        self.selected = (
            (0 if step > 0 else count - 1)
            if self.selected < 0 else (self.selected + step) % count
        )
        for index in range(count):
            self._layout.itemAt(index).widget().setChecked(
                index == self.selected)
        self._scroll.ensureWidgetVisible(self._layout.itemAt(self.selected).widget(), 0, 0)

    def choose(self):
        if self.selected < 0:
            return False
        self._layout.itemAt(self.selected).widget().click()
        return True


class _InvoiceCatalogue(QWidget):
    def __init__(self, parent, table):
        super().__init__(parent)
        self.panel = _ItemPopup(self, docked=True)
        self.panel.hide()
        self.table = table
        self.grid = QGridLayout(self)
        self.grid.setContentsMargins(0, 0, 0, 0)
        self.grid.setSpacing(6)
        self.grid.addWidget(table, 1, 0)
        self.grid.setRowStretch(1, 1)
        self._wide = None

    def arrange(self):
        # Keep the line editor's measured minimum before allocating a separate rail.
        wide = not self.panel.isHidden() and self.width() >= self.table.minimumSizeHint().width() + 286
        self.panel.set_catalogue_columns(1 if wide else max(1, min(3, self.width() // 205)), dense=not wide)
        if self._wide == wide:
            return
        self._wide = wide
        self.grid.removeWidget(self.panel)
        self.grid.removeWidget(self.table)
        self.panel.setMinimumWidth(268 if wide else 0)
        self.panel.setMaximumWidth(268 if wide else 16777215)
        self.panel.setFixedHeight(265 if wide else 76)
        self.grid.setColumnStretch(0, 0 if wide else 1)
        self.grid.setColumnStretch(1, 1 if wide else 0)
        self.grid.addWidget(self.panel, 1 if wide else 0, 0)
        self.grid.addWidget(self.table, 1, 1 if wide else 0)

    def resizeEvent(self, event):
        super().resizeEvent(event)
        self.arrange()


class ItemSearch(QLineEdit):
    def __init__(self, form, kinds, icon_size=16, *, sale_price=None, on_pick=None, allow_new=True):
        super().__init__(form)
        self.form = form
        self.on_pick = on_pick
        self.allow_new = allow_new
        self.kinds = kinds
        self.sale_price = sale_price
        self.catalogue = None
        self._picked_query = None
        self.setPlaceholderText("اسم الصنف، الكود، المقاس أو امسح الباركود")
        self.addAction(icons.icon("search", ICON_MUTED, icon_size),
                       QLineEdit.ActionPosition.LeadingPosition)
        trail_icon(self, "barcode")
        self.popup = _ItemPopup(self)
        self.popup.selected = -1
        self.popup.hide()
        self.timer = QTimer(self, singleShot=True, interval=200)
        self.timer.timeout.connect(self.search)
        self.close_timer = QTimer(self, singleShot=True, interval=150)
        self.close_timer.timeout.connect(self.popup.hide)
        self.textChanged.connect(self._changed)

    def invoice_catalogue(self, controls, table, *, categories=(), tier=None):
        button = icon_button("الأصناف", "inventory")
        button.setCheckable(True)
        controls.addWidget(button)
        self.catalogue_toggle = button
        self.catalogue_tier = tier
        self.catalogue_kind = None
        self.catalogue_categories = None
        if categories:
            category = self.catalogue_categories = QComboBox()
            category.setAccessibleName("تصنيف الأصناف")
            category.addItem("الكل", None)
            for label, kind in categories:
                category.addItem(label, kind)
            category.currentIndexChanged.connect(lambda _: self._select_catalogue_kind(category.currentData()))
            controls.addWidget(category)
        self.catalogue_area = _InvoiceCatalogue(self.form, table)
        self.catalogue = self.catalogue_area.panel
        self.catalogue_new_item = None
        if self.allow_new:
            self.catalogue_new_item = icon_button("صنف جديد", "plus")
            self.catalogue_new_item.setAccessibleName("إنشاء صنف جديد وإضافته للفاتورة")
            policy = self.catalogue_new_item.sizePolicy()
            policy.setRetainSizeWhenHidden(True)
            self.catalogue_new_item.setSizePolicy(policy)
            self.catalogue_new_item.clicked.connect(self.new_item)
            controls.addWidget(self.catalogue_new_item)
            self.popup.installEventFilter(self)
        button.toggled.connect(self._toggle_catalogue)
        button.setChecked(True)
        return self.catalogue_area

    def set_catalogue_kind(self, kind):
        category = self.catalogue_categories
        if category is not None:
            index = category.findData(kind)
            if index >= 0:
                category.setCurrentIndex(index)

    def _select_catalogue_kind(self, kind):
        self.catalogue_kind = kind
        if self.text().strip() or self._catalogue_open():
            self.search()

    def eventFilter(self, watched, event):
        if watched is getattr(self, "popup", None) and hasattr(self, "catalogue_new_item"):
            if event.type() in (QEvent.Type.Show, QEvent.Type.Hide):
                self.catalogue_new_item.setVisible(event.type() == QEvent.Type.Hide)
        return super().eventFilter(watched, event)

    def _kinds(self):
        kind = getattr(self, "catalogue_kind", None)
        return (kind,) if kind else self.kinds()

    def _catalogue_open(self):
        return self.catalogue is not None and self.catalogue_toggle.isChecked()

    def _toggle_catalogue(self, visible):
        self.close_results()
        self.catalogue.setVisible(visible)
        self.catalogue_area.arrange()
        if visible:
            self.search()

    def _changed(self, text):
        self._picked_query = None
        self.close_results()
        if self._catalogue_open():
            self.catalogue.reset_selection()
            self.catalogue.setEnabled(False)
        if text.strip() or self._catalogue_open():
            self.timer.start()

    def close_results(self):
        self.timer.stop()
        self.close_timer.stop()
        self.popup.hide()

    def refresh_results(self):
        if self._catalogue_open() or self.popup.isVisible():
            self.search()

    def search(self):
        self.close_results()
        query = self.text().strip()
        docked = self._catalogue_open()
        if not query and not docked:
            return
        con = self.form.session.con
        rows = []
        if docked:
            groups = [items.search(con, query, kind=kind, limit=13) for kind in self._kinds()]
            rows = [row for group in zip_longest(*groups) for row in group if row is not None][:13]
        else:
            for kind in self._kinds():
                rows.extend(items.search(con, query, kind=kind, limit=8 - len(rows)))
                if len(rows) == 8:
                    break
        shown = rows[:12] if docked else rows
        stock_ids = [row[0] for row in shown if row[1] in ("tire", "battery")]
        balances = inventory.on_hand_many(con, stock_ids) if docked or self.sale_price is not None else {}
        models = items.catalogue_models(con, [row[0] for row in shown]) if docked else None
        dots = inventory.catalogue_dots(con, stock_ids) if docked and self.sale_price is not None else None
        tier = self.catalogue_tier() if docked and self.catalogue_tier else None
        surface = self.catalogue if docked else self.popup
        on_new = self.new_item if self.allow_new and not docked else None
        surface.show_results(rows, self.pick, on_new, query,
                             sale_price=self.sale_price, balances=balances, models=models, dots=dots, tier=tier)
        if docked:
            surface.setEnabled(True)
        elif rows or self.allow_new:
            self.popup.place_below_or_above(self)

    def pick(self, item_id, kind, name):
        docked = self._catalogue_open()
        if not docked:
            self.clear()
        self.close_results()
        if docked:
            self.catalogue.reset_selection()
            self._picked_query = self.text().strip()
            self.selectAll()
        if self.on_pick is None:
            self.form._add_row(item_id, kind, name)
            self.setFocus()
        else:
            self.on_pick(item_id, kind, name)

    def new_item(self):
        self.close_results()
        dlg = ItemDialog(self.form.session, None, parent=self.form)
        if dlg.exec() == QDialog.DialogCode.Accepted and dlg.saved:
            self.pick(dlg.saved.id, dlg.saved.kind, dlg.saved.name)

    def keyPressEvent(self, event):
        key = event.key()
        if key == Qt.Key.Key_Escape:
            if self._catalogue_open() and not self.catalogue.isEnabled():
                self.search()
            else:
                self.close_results()
            if self._catalogue_open():
                self.catalogue.reset_selection()
        elif key in (Qt.Key.Key_Down, Qt.Key.Key_Up):
            if self._catalogue_open():
                if self.timer.isActive() or not self.catalogue.isEnabled():
                    self.search()
                self.catalogue.move_selection(1 if key == Qt.Key.Key_Down else -1)
            else:
                if not self.popup.isVisible():
                    self.search()
                self.popup.move_selection(1 if key == Qt.Key.Key_Down else -1)
        elif key in (Qt.Key.Key_Return, Qt.Key.Key_Enter):
            if (self._catalogue_open() and self.catalogue.isEnabled()
                    and not self.timer.isActive() and self.catalogue.choose()):
                return
            if self.popup.isVisible() and self.popup.choose():
                return
            query = self.text().strip()
            if query and (not self._catalogue_open() or query != self._picked_query):
                item = items.by_barcode(self.form.session.con, query, unique=True)
                if item and item.kind in self._kinds():
                    self.pick(item.id, item.kind, item.name)
                else:
                    self.search()
        else:
            return super().keyPressEvent(event)
        event.accept()

    def focusOutEvent(self, event):
        if self._catalogue_open():
            if self.timer.isActive():
                self.search()
        else:
            self.timer.stop()
            self.close_timer.start()
        super().focusOutEvent(event)

    def focusInEvent(self, event):
        self.close_timer.stop()
        super().focusInEvent(event)

    def hideEvent(self, event):
        self.close_results()
        super().hideEvent(event)
