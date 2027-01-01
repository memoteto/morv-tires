"""Shared live name and mobile lookup for invoice parties."""
from PySide6.QtCore import QPoint, QSize, Qt, QTimer, QSignalBlocker
from PySide6.QtGui import QFont, QFontMetrics, QPalette
from PySide6.QtWidgets import (QButtonGroup, QDialog, QFrame, QGridLayout, QHBoxLayout, QLabel, QLineEdit,
                               QPushButton, QStackedWidget, QStyle, QStylePainter, QVBoxLayout, QWidget)

from morv.core.money import to_latin
from morv.core.text import ltr, norm_ar
from morv.core.whatsapp import WhatsAppError
from morv.infra import customers, suppliers as sup_infra
from morv.ui import icons
from morv.ui.modal import Modal
from morv.ui.purchase_vat import SupplierVatFields
from morv.ui.whatsapp_consent_field import ConsentCheckBox
from morv.ui.widgets import (ICON_MUTED, SEARCH_RESULTS, PopupEscape, PressTracking, field, inline_field, kbd, ltr_edit,
                             more_results_hint, muted)


def phone_query(text):
    return to_latin(text).replace(" ", "").replace("-", "")


class PartyPopup(PressTracking, QFrame):
    def __init__(self, parent):
        super().__init__(parent)
        self.setObjectName("card")
        self.setWindowFlags(Qt.WindowType.ToolTip)
        self.setAttribute(Qt.WidgetAttribute.WA_ShowWithoutActivating, True)
        self._layout = QVBoxLayout(self)
        self._layout.setContentsMargins(6, 6, 6, 6)
        self._layout.setSpacing(2)
        self.buttons = []
        self.selected = -1

    def show_results(self, rows, pick, new, cash, *, cash_label="عميل نقدي"):
        while self._layout.count():
            widget = self._layout.takeAt(0).widget()
            widget.hide()
            widget.deleteLater()
        self.buttons = []
        self.selected = -1
        self.pressing = False
        for row in rows[:SEARCH_RESULTS]:
            button = self._button("", lambda _checked=False, r=row: pick(r))
            layout = QHBoxLayout(button)
            layout.setContentsMargins(8, 4, 8, 4)
            name = QLabel(row[1])
            name.setObjectName("cardTitle")
            phone = muted(ltr(row[2] or ""))
            phone.setWordWrap(False)
            for label in (name, phone):
                label.setAttribute(Qt.WidgetAttribute.WA_TransparentForMouseEvents)
                layout.addWidget(label)
            layout.addStretch(1)
        if len(rows) > SEARCH_RESULTS:
            self._layout.addWidget(more_results_hint())
        if cash is not None:
            self._button(cash_label, cash)
        if new is not None:
            text, callback = new
            button = self._button(text, callback)
            button.setObjectName("primary")
        self.adjustSize()

    def _button(self, text, callback):
        button = QPushButton(text)
        button.setObjectName("itemResult")
        button.setFlat(True)
        button.setCheckable(True)
        button.setMinimumHeight(44)
        button.setFocusPolicy(Qt.FocusPolicy.NoFocus)
        button.clicked.connect(callback)
        self.track_press(button)
        self._layout.addWidget(button)
        self.buttons.append(button)
        return button

    def move_selection(self, step):
        count = len(self.buttons)
        if not count:
            return
        self.selected = ((0 if step > 0 else count - 1) if self.selected < 0
                         else (self.selected + step) % count)
        for i, button in enumerate(self.buttons):
            button.setChecked(i == self.selected)

    def choose(self):
        if not 0 <= self.selected < len(self.buttons):
            return False
        self.buttons[self.selected].click()
        return True


class PartySearch(PopupEscape, QLineEdit):
    def __init__(self, parent, *, label, lookup, pick, new, can_new,
                 cash=None, unresolved=None, default_empty=False, cash_label="عميل نقدي"):
        super().__init__(parent)
        self.lookup = lookup
        self.pick = pick
        self.new = new
        self.can_new = can_new
        self.cash = cash
        self.default_empty = default_empty
        self.cash_label = cash_label
        self.unresolved = unresolved
        self.label = label
        self.selected_text = ""
        self.pending = False
        self.setPlaceholderText(f"اسم {label} أو رقم الموبايل")
        self.addAction(icons.icon("search", ICON_MUTED, 16),
                       QLineEdit.ActionPosition.LeadingPosition)
        self.popup = PartyPopup(self)
        self.popup.hide()
        self.timer = QTimer(self, singleShot=True, interval=200)
        self.timer.timeout.connect(self.search)
        self.close_timer = QTimer(self, singleShot=True, interval=150)
        self.close_timer.timeout.connect(self.close_unless_pressed)
        self.textChanged.connect(self._changed)

    def _changed(self, text):
        if self.default_empty and self.cash is not None and not text.strip():
            self.cash()
            return
        self.pending = True
        self.close_results()
        if self.isVisible():
            self.timer.start()

    def close_results(self):
        self.timer.stop()
        self.close_timer.stop()
        self.popup.hide()

    def commit_text(self, text):
        self.close_results()
        self.selected_text = text
        self.pending = False
        with QSignalBlocker(self):
            self.setText(text)

    def refresh_selected_text(self, text):
        """Update the committed name without discarding a pending replacement query."""
        if self.pending:
            self.selected_text = text
            self.close_results()
        elif self.selected_text != text or self.text() != text:
            self.commit_text(text)

    def open_search(self):
        self.setFocus()
        self.selectAll()
        self.search()

    def _query(self):
        return self.text().strip() if self.pending else ""

    def _pick(self, row):
        self.close_results()
        self.pick(row)

    def _new(self):
        query = self._query()
        self.close_results()
        if self.can_new():
            if query and self.lookup(query, 1):
                self.search()
                return
            self.new(query)

    def search(self):
        self.close_results()
        if not self.isVisible():
            return
        query = self._query()
        rows = self.lookup(query, SEARCH_RESULTS + 1)
        new = None
        if self.can_new() and (not query or not rows):
            label = f"إضافة {self.label.removeprefix('ال')} جديد"
            if query:
                label += " — " + query[:40] + ("…" if len(query) > 40 else "")
            new = (label, self._new)
        self.popup.show_results(rows, self._pick, new, self.cash, cash_label=self.cash_label)
        if not self.popup.buttons:
            return
        area = self.screen().availableGeometry()
        size = self.popup.sizeHint()
        width = min(area.width(), max(self.width(), size.width()))
        height = size.height()
        pos = self.mapToGlobal(QPoint(0, self.height()))
        x = max(area.left(), min(pos.x(), area.right() - width + 1))
        y = pos.y()
        if y + height > area.bottom() + 1:
            above = self.mapToGlobal(QPoint(0, 0)).y() - height
            y = max(area.top(), min(above, area.bottom() - height + 1))
        self.popup.resize(width, height)
        self.popup.move(x, y)
        self.popup.show()

    def accept_query(self):
        if self.popup.isVisible() and self.popup.choose():
            return
        query = self._query()
        if query == self.cash_label and self.cash is not None:
            self.cash()
            return
        if query:
            rows = self.lookup(query, 9)
            digits = phone_query(query)
            exact = [r for r in rows if
                     (digits.isascii() and digits.isdigit() and r[2] == digits)
                     or (not digits.isdigit() and norm_ar(r[1]) == norm_ar(query))]
            # Do not choose an arbitrary same-name match or a truncated result.
            if len(rows) < 9 and len(exact) == 1:
                self._pick(exact[0])
                return
            if self.unresolved is not None:
                self.unresolved(query, bool(rows))
        self.search()

    def mousePressEvent(self, event):
        super().mousePressEvent(event)
        if not self.text().strip() and event.button() == Qt.MouseButton.LeftButton:
            self.search()

    def keyPressEvent(self, event):
        key = event.key()
        if key == Qt.Key.Key_Escape:
            self.commit_text(self.selected_text)
        elif key in (Qt.Key.Key_Down, Qt.Key.Key_Up):
            if not self.popup.isVisible():
                self.search()
            self.popup.move_selection(1 if key == Qt.Key.Key_Down else -1)
        elif key in (Qt.Key.Key_Return, Qt.Key.Key_Enter):
            self.accept_query()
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


def party_field(search, shortcut=None, *, required=True, inline=False):
    """Identical field chrome with an optional keyboard hint; inline puts the label beside the box."""
    row = QWidget()
    layout = QHBoxLayout(row)
    layout.setContentsMargins(0, 0, 0, 0)
    layout.setSpacing(6)
    layout.addWidget(search, 1)
    if shortcut:
        layout.addWidget(kbd(shortcut))
    title = f"{search.label} *" if required else search.label
    return inline_field(title, row, pad=0) if inline else field(title, row)


class _ElidedSummary(QLabel):
    """Keep complete text while allowing a single-line summary to shrink."""
    def __init__(self):
        super().__init__()
        self.setObjectName("muted")
        self.setTextFormat(Qt.TextFormat.PlainText)
        self.setWordWrap(False)

    def minimumSizeHint(self):
        return QSize(0, super().minimumSizeHint().height())

    def setText(self, text):
        super().setText(text)
        self.setToolTip(text)

    def display_text(self):
        return self.fontMetrics().elidedText(
            self.text(), Qt.TextElideMode.ElideRight, max(0, self.contentsRect().width()))

    def paintEvent(self, event):
        displayed = self.display_text()
        if displayed == self.text():
            super().paintEvent(event)
            return
        QFrame.paintEvent(self, event)
        painter = QStylePainter(self)
        alignment = QStyle.visualAlignment(self.layoutDirection(), self.alignment())
        flags = int(alignment) | int(Qt.TextFlag.TextSingleLine)
        painter.drawItemText(self.contentsRect(), flags, self.palette(),
                             self.isEnabled(), displayed, QPalette.ColorRole.WindowText)
        painter.end()


class FoldableDetails(QWidget):
    """Own the detail grid, toggle and summary; hiding never resets a field."""
    def __init__(self, fields, title, summary, stretches=(3, 2, 2)):
        super().__init__()
        grid = QGridLayout(self)
        grid.setContentsMargins(0, 0, 0, 0)
        grid.setHorizontalSpacing(12)
        grid.setVerticalSpacing(12)
        for column, stretch in enumerate(stretches):
            grid.setColumnStretch(column, stretch)
        for column, (label, editor) in enumerate(fields):
            grid.addWidget(field(label, editor), 0, column)
            editor.textChanged.connect(self.refresh)
        self.summary_text = summary
        self.title = title
        self.marks_content = False
        self.summary = _ElidedSummary()
        self.toggle = QPushButton(title)
        self.toggle.setObjectName("link")
        self.toggle.setCheckable(True)
        self.toggle.toggled.connect(self.setVisible)
        self.hide()
        self.refresh()

    def add_detail_action(self, title, callback):
        """Secondary action inside the existing folded details, never a page action."""
        button = QPushButton(title)
        button.setObjectName("link")
        button.clicked.connect(callback)
        grid = self.layout()
        grid.addWidget(button, grid.rowCount(), 0, 1, grid.columnCount())
        return button

    def refresh(self, *_args):
        text = self.summary_text()
        self.summary.setText(text)
        if self.marks_content:           # as a tab, filled details show a dot and their summary on hover
            self.toggle.setText(f"{self.title} ●" if text else self.title)
            self.toggle.setToolTip(text)
            fit_tab(self.toggle)


def fit_tab(button: QPushButton) -> None:
    """A tab is as wide as its bold text plus the theme padding, so no letter is cut."""
    font = QFont(button.font())
    font.setWeight(QFont.Weight.DemiBold)
    button.setMinimumWidth(QFontMetrics(font).horizontalAdvance(button.text()) + 2 * 14 + 4)


class PartyTabs(QStackedWidget):
    """Header tabs over one stack: the party fields, then the folded details; switching clears nothing."""

    def __init__(self, head, primary_title: str, primary: QWidget, details: FoldableDetails):
        super().__init__()
        bar = QFrame()
        bar.setObjectName("segBar")
        row = QHBoxLayout(bar)
        row.setContentsMargins(4, 2, 4, 2)
        row.setSpacing(2)
        self.first = QPushButton(primary_title)
        fit_tab(self.first)
        self.first.setChecked(True)
        details.marks_content = True
        details.summary.setParent(details)       # the summary is only a tooltip here; keep it owned and unseen
        details.summary.hide()
        details.refresh()
        group = QButtonGroup(bar)
        for button in (self.first, details.toggle):
            button.setObjectName("tab")
            button.setCheckable(True)
            group.addButton(button)
            row.addWidget(button)
        self.first.setChecked(True)
        self.details = details
        self.addWidget(primary)
        self.addWidget(details)
        self.first.toggled.connect(lambda on: self.setCurrentIndex(0 if on else 1))
        head.addWidget(bar)
        head.addStretch(1)

    def show_details(self, on: bool) -> None:
        (self.details.toggle if on else self.first).setChecked(True)


class InvoiceCounters(QWidget):
    """Item and piece counts of an invoice, the same two chips on the sale and purchase screens."""

    def __init__(self):
        super().__init__()
        row = QHBoxLayout(self)
        row.setContentsMargins(0, 0, 0, 0)
        row.setSpacing(6)
        self.items = QLabel()
        self.pieces = QLabel()
        for label, tip in ((self.items, "عدد الأصناف في الفاتورة"), (self.pieces, "عدد القطع في الفاتورة")):
            label.setObjectName("chip")
            label.setToolTip(tip)
            row.addWidget(label)
        self.set_counts(0, 0)

    def set_counts(self, items: int, pieces: int) -> None:
        self.items.setText(f"{ltr(str(items))} {'صنف' if items == 1 else 'أصناف'}")
        self.pieces.setText(f"{ltr(str(pieces))} {'قطعة' if pieces == 1 else 'قطع'}")


class PartyInfoStrip(QFrame):
    """Shared selected-party status with the invoice counters at its end."""
    def __init__(self, counters: InvoiceCounters):
        super().__init__()
        self.setObjectName("infoStrip")
        layout = QHBoxLayout(self)
        layout.setContentsMargins(12, 6, 12, 6)
        layout.setSpacing(8)
        self.kind = QLabel()
        self.stats = muted("")
        self.stats.setWordWrap(False)
        layout.addWidget(self.kind)
        layout.addWidget(self.stats)
        layout.addStretch(1)
        layout.addWidget(counters)

    def set_info(self, status, *, registered=False, mobile="", description=""):
        self.kind.setText(status)
        self.kind.setObjectName("pillOk" if registered else "chip")
        self.stats.setText(" · ".join(part for part in (ltr(mobile) if mobile else "", description) if part))
        self.kind.style().unpolish(self.kind)
        self.kind.style().polish(self.kind)


class QuickPartyDialog(Modal):
    """Shared quick-create layout; subclasses supply only entity persistence."""
    def __init__(self, session, label, name_hint, mobile_hint, error_type, *,
                 consent_kind, optional=False, parent=None):
        super().__init__(f"{label.removeprefix('ال')} جديد", parent, size="medium")
        self.session = session
        self.created = None
        self.error_type = error_type
        self.name_edit = QLineEdit()
        self.name_edit.setPlaceholderText(f"اسم {label}")
        self.name_edit.setText(name_hint)
        self.mobile_edit = ltr_edit("01xxxxxxxxx")
        self.mobile_edit.setText(mobile_hint)
        self.body.addWidget(field(f"اسم {label} *", self.name_edit))
        self.body.addWidget(field("رقم الموبايل *", self.mobile_edit))
        self.wa = ConsentCheckBox(session, consent_kind, None, self.mobile_edit)
        self.body.addWidget(self.wa)
        if optional:
            self.addr_edit = QLineEdit()
            self.addr_edit.setPlaceholderText("العنوان")
            self.notes_edit = QLineEdit()
            self.notes_edit.setPlaceholderText("ملاحظات")
            self.body.addWidget(field("العنوان", self.addr_edit))
            self.body.addWidget(field("ملاحظات", self.notes_edit))
            self.body.addWidget(muted("باقي بيانات المورد تُكمل لاحقًا من شاشة الموردين."))
        self.add_footer(f"حفظ واختيار {label}", self.save)

    def save(self):
        try:
            self.created = self._create_party(self.name_edit.text().strip(), self.mobile_edit.text().strip())
        except (self.error_type, WhatsAppError) as error:
            self.notice.show_message(str(error))
            return
        self.accept()


class QuickCustomerDialog(QuickPartyDialog):
    def __init__(self, session, query, parent=None):
        digits = phone_query(query)
        super().__init__(session, "العميل", "" if digits.isdigit() else query,
                         digits if digits.isdigit() else "", customers.CustomerError,
                         consent_kind="customer", parent=parent)

    def _create_party(self, name, mobile):
        return customers.create(self.session.con, self.session.user,
                                customers.Customer(None, name, mobile), **self.wa.save_options())


class _NewSupplierDialog(QuickPartyDialog):
    def __init__(self, name_hint: str, mobile_hint: str, session, parent=None):
        super().__init__(session, "المورد", name_hint, mobile_hint, sup_infra.SupplierError,
                         consent_kind="supplier", optional=True, parent=parent)
        self.tax_id = ltr_edit("")
        self.body.addWidget(field("رقم التسجيل الضريبي", self.tax_id))
        self.vat_fields = SupplierVatFields(self.body)

    def _create_party(self, name, mobile):
        return sup_infra.create(self.session.con, self.session.user,
                                sup_infra.Supplier(id=None, name=name, mobile=mobile,
                                                   address=self.addr_edit.text().strip(),
                                                   notes=self.notes_edit.text().strip(),
                                                   tax_id=self.tax_id.text().strip(),
                                                   **self.vat_fields.values()),
                                **self.wa.save_options())


def create_party_from_search(session, query, parent, *, kind):
    if kind == "customer":
        if not session.can("customers.manage"):
            return None
        dialog = QuickCustomerDialog(session, query, parent=parent)
    elif kind == "supplier":
        if not session.can("suppliers.manage"):
            return None
        digits = phone_query(query)
        dialog = _NewSupplierDialog("" if digits.isdigit() else query,
                                    digits if digits.isdigit() else "", session, parent)
    else:
        raise ValueError("Unknown party kind")
    try:
        if dialog.exec() == QDialog.DialogCode.Accepted and dialog.created:
            party = dialog.created
            if kind == "customer":
                return (party.id, party.name, party.mobile, party.price_level,
                        party.customer_type, "", party.active)
            return (party.id, party.name, party.mobile)
    finally:
        dialog.deleteLater()
    return None


class MultiPartySearch(QWidget):
    """Reuse party lookup while keeping a stable, independently checkable selection."""
    def __init__(self, parent, *, label, lookup, new=None, can_new=lambda: False):
        super().__init__(parent)
        from PySide6.QtGui import QStandardItemModel, QShortcut, QKeySequence
        from PySide6.QtWidgets import QSizePolicy
        from PySide6.QtWidgets import QListView
        self.model = QStandardItemModel(self)
        self.search = PartySearch(self, label=label, lookup=lookup, pick=self.add_party,
                                  new=new, can_new=lambda: new is not None and can_new())
        self.selection = QListView(self)
        self.selection.setModel(self.model)
        self.selection.setMaximumHeight(72)
        layout = QVBoxLayout(self)
        layout.setContentsMargins(0, 0, 0, 0)
        layout.setAlignment(Qt.AlignmentFlag.AlignTop)
        self.setSizePolicy(QSizePolicy.Policy.Expanding,QSizePolicy.Policy.Maximum)
        layout.addWidget(self.search)
        layout.addWidget(self.selection)
        self.count_label = muted("")
        row = QHBoxLayout()
        row.addWidget(self.count_label,1)
        from morv.ui.widgets import icon_button
        self.remove_button = icon_button("إزالة المحدد","fa6-trash-can")
        self.remove_button.clicked.connect(self.remove_selected)
        row.addWidget(self.remove_button)
        layout.addLayout(row)
        self.selection.selectionModel().currentChanged.connect(self._update_count)
        remove_shortcut = QShortcut(QKeySequence(Qt.Key.Key_Delete),self.selection,activated=self.remove_selected)
        remove_shortcut.setContext(Qt.ShortcutContext.WidgetShortcut)
        self.model.itemChanged.connect(self._update_count)
        self.model.rowsInserted.connect(self._update_count)
        self.model.rowsRemoved.connect(self._update_count)
        self._update_count()

    def _update_count(self, *_args):
        self.count_label.setText(f"الموردون المختارون: {len(self.selected_ids())}")
        self.count_label.setToolTip("أزل العلامة لاستبعاد المورد أو حدده واضغط إزالة / Delete")
        self.remove_button.setEnabled(self.selection.currentIndex().isValid())

    def remove_selected(self):
        index = self.selection.currentIndex()
        if index.isValid():
            self.model.removeRow(index.row())

    def add_party(self, row):
        from PySide6.QtGui import QStandardItem
        party_id, name, mobile = row[:3]
        for index in range(self.model.rowCount()):
            item = self.model.item(index)
            if item.data(Qt.ItemDataRole.UserRole) == party_id:
                item.setCheckState(Qt.CheckState.Checked)
                self.search.commit_text("")
                return
        item = QStandardItem(f"{name} · {ltr(mobile)}")
        item.setEditable(False)
        item.setCheckable(True)
        item.setData(party_id, Qt.ItemDataRole.UserRole)
        item.setCheckState(Qt.CheckState.Checked)
        self.model.appendRow(item)
        self.search.commit_text("")

    def selected_ids(self):
        return tuple(self.model.item(i).data(Qt.ItemDataRole.UserRole)
                     for i in range(self.model.rowCount())
                     if self.model.item(i).checkState() == Qt.CheckState.Checked)
