"""Shared invoice item lookup and keyboard selection."""
import re

from PySide6.QtCore import QPoint, Qt, QTimer
from PySide6.QtWidgets import (
    QBoxLayout, QDialog, QFrame, QGridLayout, QHBoxLayout, QLabel, QLineEdit,
    QComboBox, QPushButton, QScrollArea, QSizePolicy, QVBoxLayout, QWidget,
)

from morv.core.money import fmt
from morv.core.text import ltr, norm_ar
from morv.infra import inventory, items
from morv.ui import icons
from morv.ui.inventory_page import ItemDialog
from morv.ui.invoice_lines import wrapping_line_label
from morv.ui.widgets import ICON_MUTED, chip, muted, trail_icon

CATALOG_LIMIT = 24
KIND_ICON = {"tire": "tire", "battery": "battery", "service": "service"}


def _extra_spec(name, spec):
    if not spec:
        return ""
    # A full token match tolerates spaces, digit variants and letter case.
    pattern = r"\s*".join(re.escape(ch) for ch in norm_ar(spec) if not ch.isspace())
    return "" if re.search(r"(?<![a-z0-9])" + pattern + r"(?![a-z0-9])", norm_ar(name)) else spec


class _ItemPopup(QFrame):
    """Floating list that appears under the item search field."""

    def __init__(self, parent=None, *, inline=False):
        super().__init__(parent)
        self.inline = inline
        self.setObjectName("card")
        if not inline:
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
        self._layout = (QGridLayout if inline else QVBoxLayout)(self._content)
        self._tile_columns = 2
        if inline:
            self.setSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Ignored)
            self._layout.setAlignment(Qt.AlignmentFlag.AlignTop)
        self._scroll.setWidget(self._content)
        outer.addWidget(self._scroll)
        self._layout.setContentsMargins(6, 6, 6, 6)
        self._layout.setSpacing(2)
        self._result_count = 0
        self.selected = -1

    def clear_results(self):
        while self._layout.count():
            item = self._layout.takeAt(0)
            if item.widget():
                item.widget().hide()
                item.widget().deleteLater()
        self.selected = -1
        self._result_count = 0

    def show_results(self, rows, on_pick, on_new, query: str, *, sale_price=None, balances=None, dots=None) -> None:
        self.clear_results()
        price_labels, stock_labels = [], []
        visible = rows[:CATALOG_LIMIT] if self.inline else rows[:8]
        for i, row in enumerate(visible):
            item_id, kind, _code, name = row[0], row[1], row[2], row[3]
            spec = _extra_spec(name, row[4])
            if self.inline:
                price = sale_price(*row[5:8]) if sale_price is not None else None
                btn = self._tile(name, row[4], kind, price, (balances or {}).get(item_id),
                                 (dots or {}).get(item_id, ()))
                btn.clicked.connect(lambda _, iid=item_id, ik=kind, iname=name: on_pick(iid, ik, iname))
                self._layout.addWidget(btn, i // self._tile_columns, i % self._tile_columns)
                continue
            btn = QPushButton()
            btn.setFlat(True)
            btn.setSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Fixed)
            btn.setFixedHeight(50)
            btn.setObjectName("itemResult")
            btn.setCheckable(True)
            inner = QHBoxLayout(btn)
            inner.setContentsMargins(8, 4, 8, 4)
            ic = QLabel()
            ic.setPixmap(icons.icon(KIND_ICON.get(kind, "inventory"), ICON_MUTED, 18).pixmap(18, 18))
            name_lbl = wrapping_line_label(name)
            name_lbl.setObjectName("cardTitle")
            name_lbl.setTextFormat(Qt.TextFormat.PlainText)
            name_lbl.setToolTip(name)
            inner.addWidget(ic, 0, Qt.AlignmentFlag.AlignVCenter)
            inner.addWidget(name_lbl, 1)
            if spec:
                spec_lbl = muted(ltr(spec))
                spec_lbl.setWordWrap(False)
                inner.addWidget(spec_lbl, 0, Qt.AlignmentFlag.AlignVCenter)
            if sale_price is not None:
                price = chip(f"{ltr(fmt(sale_price(*row[5:8])))} ج.م")
                price.setAlignment(Qt.AlignmentFlag.AlignCenter)
                price_labels.append(price)
                stock = QLabel()
                stock.setAlignment(Qt.AlignmentFlag.AlignCenter)
                if kind in ("tire", "battery"):
                    qty = balances.get(item_id, 0)
                    stock.setText(f"متوفر: {ltr(qty)}")
                    stock.setObjectName("pillDanger" if qty <= 0 else
                                        "pillWarn" if qty < row[8] else "pillOk")
                    stock.setToolTip("الرصيد الفعلي قبل اعتماد الفاتورة")
                stock_labels.append(stock)
                inner.addWidget(stock, 0, Qt.AlignmentFlag.AlignVCenter)
                inner.addWidget(price, 0, Qt.AlignmentFlag.AlignVCenter)
            btn.clicked.connect(lambda _, iid=item_id, ik=kind, iname=name: on_pick(iid, ik, iname))
            self._layout.addWidget(btn)
        for labels in (price_labels, stock_labels):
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
        if self.inline and not visible:
            self._layout.addWidget(muted("لا توجد أصناف مطابقة"), 0, 0, 1, self._tile_columns)
        elif self.inline and len(rows) > CATALOG_LIMIT:
            self._layout.addWidget(muted("أول ٢٤ صنفًا · ضيّق النتائج بالتصنيف أو البحث"),
                                   (len(visible) + self._tile_columns - 1) // self._tile_columns, 0, 1, self._tile_columns)
        self.selected = -1
        self._result_count = len(visible)
        if self.inline:
            self._content.setMinimumHeight(self._layout.sizeHint().height())
            self._scroll.verticalScrollBar().setValue(0)

    def resizeEvent(self, event):
        super().resizeEvent(event)
        if not self.inline:
            return
        columns = 4 if event.size().width() >= 620 else 1 if event.size().width() < 280 else 2
        if columns == self._tile_columns:
            return
        self._tile_columns = columns
        widgets = []
        while self._layout.count():
            widgets.append(self._layout.takeAt(0).widget())
        for i, widget in enumerate(widgets):
            if i < self._result_count:
                self._layout.addWidget(widget, i // columns, i % columns)
            else:
                self._layout.addWidget(widget, (i + columns - 1) // columns, 0, 1, columns)
        self._content.setMinimumHeight(self._layout.sizeHint().height())

    def _tile(self, name, spec, kind, price, qty, dots):
        button = QPushButton()
        button.setObjectName("invoiceCatalogTile")
        button.setAccessibleName(name)
        button.setCheckable(True)
        button.setSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Fixed)
        button.setFixedHeight(91)
        box = QVBoxLayout(button)
        box.setContentsMargins(7, 4, 7, 4)
        box.setSpacing(0)
        display_name = re.sub(re.escape(spec), "", name, flags=re.IGNORECASE).strip() if spec else name
        title = wrapping_line_label(display_name or name)
        title.setObjectName("cardTitle")
        title.setTextFormat(Qt.TextFormat.PlainText)
        title.setMinimumWidth(0)
        title.setSizePolicy(QSizePolicy.Policy.Ignored, QSizePolicy.Policy.Preferred)
        title.setMaximumHeight(title.fontMetrics().lineSpacing() * 2 + 3)
        box.addWidget(title, 1)
        spec_text = spec
        if spec_text:
            label = muted(ltr(spec_text))
            label.setSizePolicy(QSizePolicy.Policy.Ignored, QSizePolicy.Policy.Preferred)
            box.addWidget(label)
        if price is not None:
            line = f"{ltr(fmt(price))} ج.م"
            if qty is not None:
                line += f" · متاح {ltr(qty)}"
            label = QLabel(line)
            label.setObjectName("cardTitle")
            label.setSizePolicy(QSizePolicy.Policy.Ignored, QSizePolicy.Policy.Preferred)
            box.addWidget(label)
        if kind == "tire":
            if price is None:
                dot_text = "DOT عند الاستلام"
            else:
                codes = " / ".join(dots[:2])
                if len(dots) > 2:
                    codes += f" +{len(dots) - 2}"
                dot_text = "DOT " + (ltr(codes) if codes else "—")
            box.addWidget(muted(dot_text))
        button.setToolTip("\n".join(x for x in (name, spec_text, "DOT: " + "، ".join(dots) if dots else "") if x))
        return button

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


class _InvoiceCatalogArea(QWidget):
    """Search rail and invoice lines share the available viewport, never the payment footer."""

    def __init__(self, catalog, line_table):
        super().__init__()
        self.catalog = catalog
        self.rail_width = 232 if line_table.purchase else 346
        self.parts = QBoxLayout(QBoxLayout.Direction.TopToBottom, self)
        self.parts.setContentsMargins(0, 0, 0, 0)
        self.parts.setSpacing(8)
        self.parts.addWidget(catalog)
        self.parts.addWidget(line_table, 1)

    def resizeEvent(self, event):
        super().resizeEvent(event)
        wide = event.size().width() >= 1010
        direction = QBoxLayout.Direction.LeftToRight if wide else QBoxLayout.Direction.TopToBottom
        if self.parts.direction() != direction:
            self.parts.setDirection(direction)
        self.catalog.setMinimumWidth(self.rail_width if wide else 0)
        self.catalog.setMaximumWidth(self.rail_width if wide else 16777215)
        self.catalog.setMinimumHeight(0 if wide else 102)
        self.catalog.setMaximumHeight(16777215 if wide else 106)


class ItemSearch(QLineEdit):
    def __init__(self, form, kinds, icon_size=16, *, sale_price=None, on_pick=None, allow_new=True):
        super().__init__(form)
        self.form = form
        self.on_pick = on_pick
        self.allow_new = allow_new
        self.kinds = kinds
        self.sale_price = sale_price
        self._browse_kind = None
        self.inline_results = None
        self.setPlaceholderText("اسم الصنف، الكود، المقاس أو امسح الباركود")
        self.addAction(icons.icon("search", ICON_MUTED, icon_size),
                       QLineEdit.ActionPosition.LeadingPosition)
        trail_icon(self, "barcode")
        self.popup = _ItemPopup(self)
        self.popup.hide()
        self.timer = QTimer(self, singleShot=True, interval=200)
        self.timer.timeout.connect(self.search)
        self.close_timer = QTimer(self, singleShot=True, interval=150)
        self.close_timer.timeout.connect(self.popup.hide)
        self.textChanged.connect(self._changed)

    def invoice_controls(self, categories, line_table, *, on_new=False, count=None):
        host = QWidget()
        layout = QVBoxLayout(host)
        layout.setContentsMargins(0, 0, 0, 0)
        layout.setSpacing(4)
        row = QHBoxLayout()
        self.setMaximumWidth(340)
        row.addWidget(self, 2)
        self.category = QComboBox()
        for label, kind in categories:
            self.category.addItem(label, kind)
        self.category.currentIndexChanged.connect(self._select_invoice_category)
        row.addWidget(self.category)
        self.browse_toggle = QPushButton("الأصناف ▾")
        self.browse_toggle.setCheckable(True)
        self.browse_toggle.toggled.connect(self._browse_toggled)
        row.addWidget(self.browse_toggle)
        if on_new:
            new = QPushButton("صنف جديد")
            new.clicked.connect(self.new_item)
            row.addWidget(new)
        row.addStretch(1)
        if count is not None:
            row.addWidget(count)
        layout.addLayout(row)
        self.inline_results = _ItemPopup(host, inline=True)
        self.inline_results.hide()
        layout.addWidget(_InvoiceCatalogArea(self.inline_results, line_table), 1)
        self.browse_toggle.setChecked(not line_table.purchase)
        return host

    def selected_kinds(self):
        return (self._browse_kind,) if self._browse_kind else self.kinds()

    def select_category(self, kind):
        self.category.setCurrentIndex(self.category.findData(kind))

    def _select_invoice_category(self, *_):
        self._browse_kind = self.category.currentData()
        if self.text().strip():
            self.search()
        elif self.browse_toggle.isChecked():
            self.refresh_browse()

    def _browse_toggled(self, visible):
        if visible:
            self.refresh_browse()
        else:
            self.inline_results.hide()
            self.inline_results.clear_results()
            if self.text().strip():
                self.search()

    def refresh_browse(self):
        if self.inline_results is None or not self.browse_toggle.isChecked():
            return
        self.close_results()
        query = self.text().strip()
        con = self.form.session.con
        rows = [row for kind in self.selected_kinds() for row in items.search(con, query, kind=kind)]
        balances = self._balances(rows)
        if self.sale_price is not None and not query:
            rows = [row for row in rows if row[1] == "service" or balances.get(row[0], 0) > 0]
        dots = inventory.available_dots(con, (row[0] for row in rows[:CATALOG_LIMIT]
                                              if row[1] == "tire")) if self.sale_price is not None else {}
        self.inline_results.show_results(rows, self.pick, None, query, sale_price=self.sale_price,
                                         balances=balances, dots=dots)
        self.inline_results.show()

    def _balances(self, rows):
        if self.sale_price is None:
            return {}
        return inventory.on_hand_many(self.form.session.con,
                                      (row[0] for row in rows if row[1] in ("tire", "battery")))

    def _changed(self, text):
        self.close_results()
        if text.strip() or (self.inline_results is not None and self.browse_toggle.isChecked()):
            self.timer.start()

    def close_results(self):
        self.timer.stop()
        self.close_timer.stop()
        self.popup.hide()

    def search(self):
        if self.inline_results is not None and self.browse_toggle.isChecked():
            self.refresh_browse()
            return
        self.close_results()
        query = self.text().strip()
        if not query:
            return
        rows = []
        for kind in self.selected_kinds():
            rows.extend(items.search(self.form.session.con, query,
                                     kind=kind, limit=8 - len(rows)))
            if len(rows) == 8:
                break
        balances = self._balances(rows)
        self.popup.show_results(rows, self.pick, self.new_item if self.allow_new else None, query,
                                sale_price=self.sale_price, balances=balances)
        if not rows and not self.allow_new:
            return
        self.popup.place_below_or_above(self)

    def pick(self, item_id, kind, name):
        if self.inline_results is None or not self.browse_toggle.isChecked():
            self.clear()
        self.close_results()
        selected = self.inline_results.selected if self.inline_results is not None else -1
        if selected >= 0:
            self.inline_results._layout.itemAt(selected).widget().setChecked(False)
            self.inline_results.selected = -1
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
        results = self.inline_results if (self.inline_results is not None and
                                          self.browse_toggle.isChecked()) else self.popup
        key = event.key()
        if key == Qt.Key.Key_Escape:
            self.close_results()
        elif key in (Qt.Key.Key_Down, Qt.Key.Key_Up):
            if self.timer.isActive() or not results.isVisible():
                self.search()
            results.move_selection(1 if key == Qt.Key.Key_Down else -1)
        elif key in (Qt.Key.Key_Return, Qt.Key.Key_Enter):
            query = self.text().strip()
            if query:
                item = items.by_barcode(self.form.session.con, query, unique=True)
                if item and item.kind in self.selected_kinds():
                    self.clear()
                    self.pick(item.id, item.kind, item.name)
                    self.refresh_browse()
                    event.accept()
                    return
            if self.timer.isActive():
                self.search()
            if results.isVisible() and results.choose():
                event.accept()
                return
            if query:
                self.search()
        else:
            return super().keyPressEvent(event)
        event.accept()

    def focusOutEvent(self, event):
        self.timer.stop()
        self.close_timer.start()
        super().focusOutEvent(event)

    def focusInEvent(self, event):
        self.close_timer.stop()
        super().focusInEvent(event)

    def hideEvent(self, event):
        self.close_results()
        super().hideEvent(event)
