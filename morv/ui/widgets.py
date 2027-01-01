"""Small shared UI pieces, so screens stay consistent."""
import re

from PySide6.QtCore import QDate, QEvent, QLocale, QModelIndex, QObject, QRect, QSize, Qt, QTimer, Signal
from PySide6.QtGui import QColor, QIcon, QPainter, QPixmap, QPalette, QStandardItem, QStandardItemModel, QTextCharFormat
from PySide6.QtWidgets import (QApplication, QCalendarWidget, QCompleter, QDateEdit, QFormLayout, QFrame, QGridLayout, QHBoxLayout, QLabel, QLayout, QLineEdit,
                               QMenu, QPlainTextEdit, QPushButton, QSizePolicy, QStyle, QStyledItemDelegate, QStyleOptionViewItem, QTableView, QToolButton, QVBoxLayout,
                               QWidget)

from morv.core.money import to_latin
from morv.core.text import ltr
from morv.ui import icons, tokens
from morv.ui.tokens import DARK, LIGHT


class ScrollSettler(QObject):
    """Drop the horizontal bar Qt keeps although the columns fit; a real overflow keeps its bar."""

    def __init__(self, table):
        super().__init__(table)
        table.horizontalScrollBar().rangeChanged.connect(self.settle)
        table.horizontalHeader().sectionResized.connect(self.settle)

    def settle(self, *_args) -> None:
        table = self.parent()
        bar = table.horizontalScrollBar()
        if bar.maximum() and table.horizontalHeader().length() <= table.viewport().width():
            bar.setRange(0, 0)


def card(title: str | None = None, *, compact: bool = False) -> tuple[QFrame, QVBoxLayout]:
    box = QFrame()
    box.setObjectName("card")
    lay = QVBoxLayout(box)
    if compact:
        x = tokens.LAYOUT["compact_card_padding_x"]
        y = tokens.LAYOUT["compact_card_padding_y"]
        lay.setContentsMargins(x, y, x, y)
        lay.setSpacing(tokens.LAYOUT["compact_card_spacing"])
    else:
        lay.setContentsMargins(18, 16, 18, 16)
        lay.setSpacing(12)
    if title:
        head = QLabel(title)
        head.setObjectName("cardTitle")
        lay.addWidget(head)
    return box, lay


ICON_MUTED = tokens.ICON_MUTED
ICON_PRIMARY = tokens.ICON_PRIMARY


class InvoiceTotal(QPushButton):
    """Invoice total whose size follows its content rather than button text."""

    def __init__(self, caption, on_click=None, *, compact=False):
        super().__init__()
        self.setObjectName("totalBox")
        layout = QHBoxLayout(self)
        x = tokens.LAYOUT["compact_card_padding_x"] if compact else 16
        y = tokens.LAYOUT["compact_card_padding_y"] if compact else 16
        layout.setContentsMargins(x, y, x, y)

        label = QLabel(caption)
        label.setObjectName("totalLabel")
        self.caption = label

        self.value = QLabel()
        self.value.setObjectName("totalValue")

        layout.addWidget(label)
        layout.addStretch(1)
        layout.addWidget(self.value)

        for child in (label, self.value):
            child.setAttribute(
                Qt.WidgetAttribute.WA_TransparentForMouseEvents)

        if on_click is None:
            self.setEnabled(False)
        else:
            self.clicked.connect(on_click)

    def sizeHint(self):
        hint = super().sizeHint()
        layout = self.layout()
        return hint.expandedTo(layout.sizeHint()) if layout else hint

    def minimumSizeHint(self):
        hint = super().minimumSizeHint()
        layout = self.layout()
        return hint.expandedTo(layout.minimumSize()) if layout else hint

    def event(self, event):
        result = super().event(event)
        if event.type() in (
                QEvent.Type.LayoutRequest,
                QEvent.Type.FontChange,
                QEvent.Type.StyleChange):
            self.updateGeometry()
        return result


class InvoiceFooter(QFrame):
    """Compact fixed controls: total above, approval actions side by side in one row (or all in one row)."""

    def __init__(self, *, pair_actions: bool = False):
        super().__init__()
        self.setObjectName("invoiceFooter")
        row = QGridLayout(self)
        row.setDefaultPositioning(1, Qt.Orientation.Horizontal)
        self._horizontal = False
        self._pair = pair_actions
        self._notice = None
        x = tokens.LAYOUT["compact_card_padding_x"]
        y = tokens.LAYOUT["compact_card_padding_y"]
        row.setContentsMargins(x, y, x, y)
        row.setSpacing(tokens.LAYOUT["compact_card_spacing"])
        row.setSizeConstraint(QLayout.SizeConstraint.SetNoConstraint)

    def add_action(self, button):
        button.setProperty("invoiceAction", True)
        layout = self.layout()
        layout.addWidget(button, layout.count(), 0)
        if self._pair:
            self._place(self._horizontal)

    def set_notice(self, notice):
        """Persistent messages dock under the actions: nothing above them moves or is covered."""
        self._notice = notice
        self.layout().addWidget(notice, self.layout().rowCount(), 0)
        notice.dock_single_line()
        notice._apply_wanted()                  # Joining a layout shows a widget: an empty message must stay hidden
        self._place(self._horizontal)

    def notice_room(self) -> int:
        """Height the docked message needs (with its gap) when it shows; 0 without one."""
        return self._notice.slot_height() + self.layout().spacing() if self._notice is not None else 0

    def notice_shown(self) -> bool:
        return self._notice is not None and not self._notice.isHidden()

    def reserve_notice(self, on: bool) -> None:
        """Hold the message slot open when the layout cannot grow, so a message never moves anything."""
        if self._notice is not None:
            self._notice.reserve(on)
            self.updateGeometry()

    def _widgets(self):
        layout = self.layout()
        return [w for w in (layout.itemAt(i).widget() for i in range(layout.count())) if w is not self._notice]

    @staticmethod
    def _width(widget):
        return max(widget.minimumWidth(), widget.minimumSizeHint().width(), widget.sizeHint().width())

    def _control_widths(self):
        return [self._width(w) for w in self._widgets() if w is not None and not w.isHidden()]

    def _place(self, horizontal):
        """Horizontal: one row. Vertical: each non-action on its own row, then the actions in one row."""
        layout = self.layout()
        widgets = [w for w in self._widgets() if w is not None]
        for widget in widgets:
            layout.removeWidget(widget)
        if self._notice is not None:
            layout.removeWidget(self._notice)
        if horizontal or not self._pair:
            for i, widget in enumerate(widgets):
                layout.addWidget(widget, 0 if horizontal else i, i if horizontal else 0)
        else:
            actions = [w for w in widgets if w.property("invoiceAction")]
            shown = [w for w in actions if not w.isHidden()]
            others = [w for w in widgets if w not in actions]
            span = max(1, len(shown))
            for row, widget in enumerate(others):
                layout.addWidget(widget, row, 0, 1, span)
            for column, widget in enumerate(shown):
                layout.addWidget(widget, len(others), column)
            for widget in actions:
                if widget not in shown:
                    layout.addWidget(widget, len(others) + 1, 0, 1, span)
        if self._notice is not None:
            layout.addWidget(self._notice, layout.rowCount(), 0, 1, max(1, layout.columnCount()))
        layout.invalidate()
        self.updateGeometry()

    def minimumSizeHint(self):
        margins = self.layout().contentsMargins()
        if self._pair and not self._horizontal:
            actions = [w for w in self._widgets() if w.property("invoiceAction") and not w.isHidden()]
            others = [w for w in self._widgets() if not w.property("invoiceAction") and not w.isHidden()]
            row = sum(self._width(w) for w in actions) + max(0, len(actions) - 1) * self.layout().spacing()
            width = max([row, *(self._width(w) for w in others)], default=0)
        else:
            width = max(self._control_widths(), default=0)
        return QSize(width + margins.left() + margins.right(), self.layout().minimumSize().height())

    def set_row_width(self, available):
        layout = self.layout()
        margins = layout.contentsMargins()
        widths = self._control_widths()
        needed = sum(widths) + max(0, len(widths) - 1) * layout.spacing() + margins.left() + margins.right()
        horizontal = available >= needed and len(widths) > 1
        if self._horizontal != horizontal:
            self._horizontal = horizontal
            self._place(horizontal)


def section_card(title: str | None, icon_name: str | None, *, compact=False) -> tuple:
    """Card with a header row: (card, body, header); no title or icon leaves the header to the caller."""
    box = QFrame()
    box.setObjectName("card")
    outer = QVBoxLayout(box)
    outer.setContentsMargins(0, 0, 0, 0)
    outer.setSpacing(0)
    head_w = QWidget()
    head_w.setObjectName("cardHead")
    head = QHBoxLayout(head_w)
    if compact:
        head.setContentsMargins(tokens.LAYOUT["compact_card_padding_x"], tokens.LAYOUT["compact_card_head_y"],
                                tokens.LAYOUT["compact_card_padding_x"], tokens.LAYOUT["compact_card_head_y"])
    else:
        head.setContentsMargins(18, 12, 18, 12)
    head.setSpacing(8)
    if icon_name:
        ic = QLabel()
        ic.setPixmap(icons.icon(icon_name, ICON_PRIMARY, 18).pixmap(18, 18))
        head.addWidget(ic)
    if title:
        t = QLabel(title)
        t.setObjectName("cardTitle")
        head.addWidget(t)
        head.addStretch(1)
    outer.addWidget(head_w)
    body = QVBoxLayout()
    if compact:
        x = tokens.LAYOUT["compact_card_padding_x"]
        y = tokens.LAYOUT["compact_card_padding_y"]
        body.setContentsMargins(x, y, x, y)
        body.setSpacing(tokens.LAYOUT["compact_card_spacing"])
    else:
        body.setContentsMargins(18, 14, 18, 16)
        body.setSpacing(12)
    outer.addLayout(body)
    return box, body, head


def field_label(text: str) -> QLabel:
    lbl = QLabel(text)
    lbl.setObjectName("fieldLabel")
    return lbl


def kv_row(label: str, value_widget: QWidget, *, pad: int = 4) -> QWidget:
    w = QWidget()
    h = QHBoxLayout(w)
    h.setContentsMargins(0, pad, 0, pad)
    h.addWidget(field_label(label))
    h.addStretch(1)
    h.addWidget(value_widget)
    return w


def chip(text: str) -> QLabel:
    lbl = QLabel(text)
    lbl.setObjectName("chip")
    return lbl


def kbd(key: str, on_primary: bool = False) -> QLabel:
    lbl = QLabel(ltr(key))
    lbl.setObjectName("kbdOnPrimary" if on_primary else "kbd")
    return lbl


def deferred_button(label: str, icon_name: str | None = None) -> QPushButton:
    """A planned action not built yet: hidden until it works (owner decision), disabled as a safeguard."""
    b = QPushButton(label)
    if icon_name:
        b.setIcon(icons.icon(icon_name, ICON_MUTED, 16))
    b.setEnabled(False)
    b.setToolTip("قريبًا — غير مبني بعد")
    b.setVisible(False)
    return b


def muted_icon(name: str, size: int = 16) -> QIcon:
    """Fixed muted tint, which reads on both themes; only the shell retints its icons on a theme change."""
    return icons.icon(name, ICON_MUTED, size)


def trail_icon(edit: QLineEdit, name: str) -> None:
    edit.addAction(icons.icon(name, ICON_MUTED, 16), QLineEdit.ActionPosition.TrailingPosition)


def muted(text: str, *, plain: bool = False) -> QLabel:
    """Pass plain=True for stored text such as a party name, which must never be read as markup."""
    lbl = QLabel(text)
    lbl.setObjectName("muted")
    lbl.setWordWrap(True)
    if plain:
        lbl.setTextFormat(Qt.TextFormat.PlainText)
    return lbl


SEARCH_RESULTS = 8     # rows a suggestion list shows; one more is fetched to know whether it hides any


def more_results_hint() -> QLabel:
    label = muted("توجد نتائج أخرى؛ اكتب المزيد لتضييق البحث")
    label.setAlignment(Qt.AlignmentFlag.AlignCenter)
    return label


def kpi_tile(title: str, *, danger: bool = False, clickable: bool = False, sub: bool = True,
             initial: str = "—"):
    """One metric card; clickable=True makes it a checkable button (dashboard/treasury/installments)."""
    box = QPushButton() if clickable else QFrame()
    if clickable:
        box.setCheckable(True)
    box.setObjectName("kpiTile" if clickable else "card")
    inner = QVBoxLayout(box)
    inner.setContentsMargins(14, 10, 14, 10)
    inner.setSpacing(4)
    inner.addWidget(muted(title))
    value = QLabel(initial)
    value.setObjectName("cardTitleDanger" if danger else "cardTitle")
    value.setAlignment(Qt.AlignmentFlag.AlignRight | Qt.AlignmentFlag.AlignAbsolute
                       | Qt.AlignmentFlag.AlignVCenter)
    inner.addWidget(value)
    sub_lbl = muted("") if sub else None
    if sub_lbl is not None:
        inner.addWidget(sub_lbl)
    return box, value, sub_lbl


def form() -> QFormLayout:
    f = QFormLayout()
    f.setRowWrapPolicy(QFormLayout.RowWrapPolicy.WrapLongRows)
    f.setLabelAlignment(Qt.AlignmentFlag.AlignLeading | Qt.AlignmentFlag.AlignVCenter)
    f.setFormAlignment(Qt.AlignmentFlag.AlignLeading | Qt.AlignmentFlag.AlignTop)
    f.setSpacing(tokens.LAYOUT["form_row_gap"])
    return f


class Field(QWidget):
    """A shared field wrapper with an optional persistent validation message."""

    def __init__(self, control: QWidget):
        super().__init__()
        self.control = control
        self._error = None
        edited = getattr(control, "textEdited", None)
        if edited is not None:
            edited.connect(lambda _text: self.set_error(""))

    def set_error(self, message: str = "") -> None:
        """Show or clear a validation message below the input without changing its value."""
        if self._error is None:
            if not message:
                return
            self._error = QLabel()
            self._error.setObjectName("fieldError")
            self._error.setWordWrap(True)
            self._error.setTextFormat(Qt.TextFormat.PlainText)
            self._error.setAlignment(Qt.AlignmentFlag.AlignRight | Qt.AlignmentFlag.AlignAbsolute)
            self.layout().addWidget(self._error)
        self._error.setText(message)
        self._error.setVisible(bool(message))
        self.updateGeometry()


def field(title: str, widget: QWidget, locked: bool = False) -> Field:
    """A label above its input (the approved layout); locked marks a value changed only with permission."""
    w = Field(widget)
    v = QVBoxLayout(w)
    v.setContentsMargins(0, 0, 0, 0)
    v.setSpacing(tokens.LAYOUT["form_label_gap"])
    label = field_label(title)
    label.setWordWrap(True)
    if locked:
        h = QHBoxLayout()
        h.setSpacing(tokens.LAYOUT["form_permission_gap"])
        h.addWidget(label)
        ic = QLabel()
        ic.setPixmap(icons.icon("lock", ICON_MUTED, 13).pixmap(13, 13))
        h.addWidget(ic)
        h.addWidget(field_label("بصلاحية"))
        h.addStretch(1)
        v.addLayout(h)
    else:
        v.addWidget(label)
    v.addWidget(widget)
    return w


def inline_field(title: str, widget: QWidget, *, pad: int = 2, locked: bool = False) -> Field:
    """A label beside its input on one row like the summary's key-value rows; locked adds a key icon."""
    w = Field(widget)
    h = QHBoxLayout(w)
    h.setContentsMargins(0, pad, 0, pad)
    h.setSpacing(tokens.LAYOUT["form_permission_gap"])
    label = field_label(title)
    label.setWordWrap(False)
    h.addWidget(label)
    if locked:                                      # Changed only with permission; the tooltip says so
        key = QLabel()
        key.setPixmap(icons.icon("lock", ICON_MUTED, 13).pixmap(13, 13))
        key.setToolTip("يتغيّر بصلاحية")
        h.addWidget(key)
    h.addWidget(widget, 1)
    return w


def ro_field(title: str, text: str, is_ltr: bool = False) -> QWidget:
    """A field() for a locked display value, boxed like an input so it doesn't read as plain text."""
    e = ltr_edit() if is_ltr else QLineEdit()
    e.setText(text)
    e.setReadOnly(True)
    return field(title, e)


class _SubmitLineEdit(QLineEdit):
    def keyPressEvent(self, event):
        if event.key() in (Qt.Key.Key_Return, Qt.Key.Key_Enter):
            if self.hasAcceptableInput():
                self.returnPressed.emit()
            event.accept()
            return
        super().keyPressEvent(event)


class PressTracking:
    """Mixin for a suggestion list window: knows whether a mouse button is held down on one of its rows."""
    pressing = False

    def track_press(self, button) -> None:
        button.installEventFilter(self)

    def eventFilter(self, watched, event) -> bool:
        if event.type() == QEvent.Type.MouseButtonPress:
            self.pressing = True
        elif event.type() == QEvent.Type.MouseButtonRelease:
            self.pressing = False
        return super().eventFilter(watched, event)

    def hideEvent(self, event) -> None:
        self.pressing = False
        super().hideEvent(event)


class PopupEscape:
    """Mixin for a line edit with `popup` and `close_timer`: Esc closes an open list first."""

    def close_unless_pressed(self) -> None:
        """Focus leaving never hides the list under a held button: the click ends at its release."""
        if self.popup.pressing:
            self.close_timer.start()
            return
        self.popup.hide()

    def event(self, event):
        if (event.type() == QEvent.Type.ShortcutOverride and event.key() == Qt.Key.Key_Escape
                and self.popup.isVisible()):
            event.accept()                  # A window-level shortcut would otherwise take this Esc first
            return True
        return super().event(event)


def rtl_message_edit(text: str = "") -> QPlainTextEdit:
    edit = QPlainTextEdit()
    option = edit.document().defaultTextOption()
    option.setAlignment(Qt.AlignmentFlag.AlignRight | Qt.AlignmentFlag.AlignAbsolute)
    option.setTextDirection(Qt.LayoutDirection.RightToLeft)
    edit.document().setDefaultTextOption(option)
    edit.setPlainText(text)
    return edit


def ltr_edit(placeholder: str = "", *, submit=False) -> QLineEdit:
    e = _SubmitLineEdit() if submit else QLineEdit()
    e.setPlaceholderText(placeholder)
    # The value is Latin so the field alone runs LTR: field content, not layout
    e.setAlignment(Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignAbsolute)
    return e


WHOLE_NUMBER_MESSAGE = "الكمية عدد صحيح موجب بلا نقطة أو إشارة"
_WHOLE_DIGITS = re.compile(r"[0-9]+")


def whole_number(text: str) -> int:
    """A typed whole number; '1.5', '-3', '1_0' or any stray character is refused, never reshaped."""
    latin = to_latin(text).strip()
    if not _WHOLE_DIGITS.fullmatch(latin):
        raise ValueError(WHOLE_NUMBER_MESSAGE)
    return int(latin)


def int_edit(placeholder: str = "") -> QLineEdit:
    """Whole-number box: typing and pasting are never altered; invalid text is flagged and refused on read."""
    e = ltr_edit(placeholder)

    def flag(text: str) -> None:
        try:
            whole_number(text) if text.strip() else None
            message = ""
        except ValueError:
            message = WHOLE_NUMBER_MESSAGE
        e.setProperty("invalid", bool(message))
        e.style().unpolish(e)
        e.style().polish(e)
        holder = e.parentWidget()
        if hasattr(holder, "set_error"):
            holder.set_error(message)

    e.textChanged.connect(flag)
    return e


class _ContainsCompleter(QCompleter):
    def __init__(self, values, normalize, parent, value_key=None):
        super().__init__(QStandardItemModel(parent), parent)
        self._normalize = normalize
        self._value_key = value_key or normalize      # a value may be found by more text than the typed form
        self.set_values(values)
        self.setCompletionRole(Qt.ItemDataRole.UserRole)
        self.setFilterMode(Qt.MatchFlag.MatchContains)
        self.setCompletionMode(QCompleter.CompletionMode.PopupCompletion)
        self.setCaseSensitivity(Qt.CaseSensitivity.CaseInsensitive)
        self.setMaxVisibleItems(10)

    def set_values(self, values) -> None:
        model = self.model()
        model.clear()
        for value in values:
            item = QStandardItem(value)
            item.setData(self._value_key(value), Qt.ItemDataRole.UserRole)
            model.appendRow(item)

    def splitPath(self, path):
        return [self._normalize(path)]

    def pathFromIndex(self, index):
        return index.data(Qt.ItemDataRole.DisplayRole) or ""

    def use_source(self, source, on_pick, *, page=50, delay=120, empty_text="لا توجد نتائج") -> None:
        """Offer values asked of `source(text, offset, limit, deliver)` instead of a fixed list.

        The source may call `deliver(rows)` at once or later; rows are (badge, key, label, detail). An answer
        for older text is dropped, more rows load when the list is scrolled to its end, and a choice calls
        `on_pick(key, label, badge)`.
        """
        self._source, self._on_pick, self._page, self._empty_text = source, on_pick, page, empty_text
        self._generation, self._loaded, self._exhausted, self._loading = 0, 0, True, False
        self._timer = QTimer(self)
        self._timer.setSingleShot(True)
        self._timer.setInterval(delay)
        self._timer.timeout.connect(self.reload)
        self.setCompletionMode(QCompleter.CompletionMode.UnfilteredPopupCompletion)      # the source already chose
        self.setMaxVisibleItems(8)
        self.popup().setItemDelegate(_SuggestionDelegate(self.popup()))
        self.popup().verticalScrollBar().valueChanged.connect(self._scrolled)
        self.parent().textEdited.connect(self._typed)
        self.activated[QModelIndex].connect(self._chosen)

    def _typed(self, text) -> None:
        self._generation += 1      # whatever is still on its way was asked for older text
        if text.strip():
            self._timer.start()
            return
        self._timer.stop()
        self.model().clear()
        self.popup().hide()

    def reload(self) -> None:
        """Ask the source again for the text now in the box, from the first row."""
        self._generation += 1
        self._loaded, self._exhausted, self._loading = 0, False, False
        self._more(replace=True)

    def load_more(self) -> None:
        if not self._exhausted and not self._loading:
            self._more(replace=False)

    def _more(self, *, replace) -> None:
        text = self.parent().text()
        if not text.strip():
            return
        generation, self._loading = self._generation, True

        def deliver(rows):
            if generation != self._generation:
                return
            self._loading = False
            self._show(list(rows), replace)

        self._source(text, self._loaded, self._page, deliver)

    def _show(self, rows, replace) -> None:
        model, bar = self.model(), self.popup().verticalScrollBar()
        position = bar.value()
        if replace:
            model.clear()
        for badge, key, label, detail in rows:
            item = QStandardItem(label)
            item.setData(label, Qt.ItemDataRole.UserRole)
            item.setData((key, badge), _PAYLOAD)
            item.setData(detail, _DETAIL)
            item.setData(badge, _BADGE)
            model.appendRow(item)
        self._loaded += len(rows)
        self._exhausted = len(rows) < self._page
        if model.rowCount() == 0:
            empty = QStandardItem(self._empty_text)
            empty.setFlags(Qt.ItemFlag.NoItemFlags)      # shown, never choosable
            model.appendRow(empty)
        if replace:
            self.setCompletionPrefix(self.parent().text())
            self.complete()
        else:
            bar.setValue(position)      # new rows below must not move the list

    def _scrolled(self, value) -> None:
        top = self.popup().verticalScrollBar().maximum()
        if top > 0 and value >= top:
            self.load_more()

    def _chosen(self, index) -> None:
        payload = index.data(_PAYLOAD)
        if payload is not None:
            self._on_pick(payload[0], index.data(Qt.ItemDataRole.DisplayRole), payload[1])


_PAYLOAD, _DETAIL, _BADGE = (Qt.ItemDataRole.UserRole + n for n in (1, 2, 3))


class _SuggestionDelegate(QStyledItemDelegate):
    """Suggestion row: value, then a detail line, with its kind at the trailing edge."""

    def sizeHint(self, option, index):
        return QSize(option.rect.width(), option.fontMetrics.height() * 2 + 10)

    def paint(self, painter, option, index):
        plain = QStyleOptionViewItem(option)
        self.initStyleOption(plain, index)
        plain.text = ""
        QApplication.style().drawControl(QStyle.ControlElement.CE_ItemViewItem, plain, painter, option.widget)
        selected = bool(option.state & QStyle.StateFlag.State_Selected)
        enabled = QPalette.ColorGroup.Active if option.state & QStyle.StateFlag.State_Enabled else QPalette.ColorGroup.Disabled
        text = option.palette.color(enabled, QPalette.ColorRole.HighlightedText if selected else QPalette.ColorRole.Text)
        muted = QColor(text)
        muted.setAlpha(150)
        metrics = option.fontMetrics
        rect = option.rect.adjusted(10, 3, -10, -3)
        badge = index.data(_BADGE) or ""
        room = rect.width() - (metrics.horizontalAdvance(badge) + 12 if badge else 0)
        lead = Qt.AlignmentFlag.AlignLeading | Qt.AlignmentFlag.AlignVCenter
        painter.save()
        painter.setPen(text)
        painter.drawText(QRect(rect.x(), rect.y(), room, metrics.height()), lead,
                         metrics.elidedText(index.data(Qt.ItemDataRole.DisplayRole) or "", Qt.TextElideMode.ElideRight, room))
        painter.setPen(muted)
        if badge:
            painter.drawText(QRect(rect.x(), rect.y(), rect.width(), metrics.height()),
                             Qt.AlignmentFlag.AlignTrailing | Qt.AlignmentFlag.AlignVCenter, badge)
        painter.drawText(QRect(rect.x(), rect.y() + metrics.height() + 2, rect.width(), metrics.height()), lead,
                         metrics.elidedText(index.data(_DETAIL) or "", Qt.TextElideMode.ElideRight, rect.width()))
        painter.restore()


def search_completer(parent, values, normalize, value_key=None):
    return _ContainsCompleter(values, normalize, parent, value_key)


def suggest_completer(edit, source, on_pick, **options) -> _ContainsCompleter:
    """Attach live suggestions to a line edit; see `_ContainsCompleter.use_source`."""
    completer = _ContainsCompleter([], str, edit)
    completer.use_source(source, on_pick, **options)
    edit.setCompleter(completer)
    return completer


def searchable_edit(values, normalize, placeholder="", *, ltr=True, value_key=None) -> QLineEdit:
    edit = ltr_edit(placeholder) if ltr else QLineEdit()
    edit.setPlaceholderText(placeholder)
    completer = search_completer(edit, values, normalize, value_key)
    edit.setCompleter(completer)
    action = edit.addAction(icons.icon("search", ICON_MUTED, 18), QLineEdit.ActionPosition.TrailingPosition)

    def show_all():
        edit.setFocus()
        completer.setCompletionPrefix("")
        completer.complete()

    action.triggered.connect(show_all)
    return edit


def arabic_latin_locale() -> QLocale:
    """Arabic day and month names with Latin digits, which Egypt's own Arabic locale does not give."""
    for name in ("ar_LY", "ar_TN", "ar_DZ", "ar_MA"):
        loc = QLocale(name)
        if loc.language() == QLocale.Language.Arabic and loc.zeroDigit() == "0" and loc.monthName(5) == "مايو":
            loc.setNumberOptions(QLocale.NumberOption.OmitGroupSeparator)      # a year reads 2026, not 2.026
            return loc
    return QLocale(QLocale.Language.Arabic, QLocale.Territory.Egypt)


def style_calendar(cal: QCalendarWidget) -> None:
    """One calendar look for every date field: Arabic names, Latin digits, Friday and Saturday weekend."""
    cal.setLocale(arabic_latin_locale())
    cal.setFirstDayOfWeek(Qt.DayOfWeek.Saturday)
    cal.setFixedSize(316, 272)
    cal.setVerticalHeaderFormat(QCalendarWidget.VerticalHeaderFormat.NoVerticalHeader)
    cal.setHorizontalHeaderFormat(QCalendarWidget.HorizontalHeaderFormat.ShortDayNames)
    cal.setGridVisible(False)
    view = cal.findChild(QTableView)
    if view is not None:      # the hidden header's text-based minimum pushed four day columns out of view
        view.horizontalHeader().setMinimumSectionSize(1)
        view.verticalHeader().setMinimumSectionSize(1)
    header = QTextCharFormat()
    header.setFontPointSize(8)      # Arabic day names are full words; this keeps the longest uncut in 316px
    cal.setHeaderTextFormat(header)
    dark = cal.palette().color(QPalette.ColorRole.Window).lightness() < 128
    weekend, plain = QTextCharFormat(), QTextCharFormat()
    weekend.setForeground(QColor((DARK if dark else LIGHT)["danger"]))
    plain.setForeground(cal.palette().color(QPalette.ColorRole.Text))
    for day in Qt.DayOfWeek:
        cal.setWeekdayTextFormat(day, weekend if day in (Qt.DayOfWeek.Friday, Qt.DayOfWeek.Saturday) else plain)


class DateEdit(QDateEdit):
    """Calendar date field speaking ISO text like the line edit it replaced; engines still validate it."""

    textChanged = Signal(str)
    _BLANK = QDate(2000, 1, 1)      # the 'no date' value of an optional field, shown as an empty box

    def __init__(self, optional: bool = False, allow_future: bool = False):
        super().__init__()
        self.setObjectName("dateEdit")
        self.setLocale(QLocale.c())
        self.optional = optional
        self._raw: str | None = None
        self.setCalendarPopup(True)
        self._apply_format()
        self.setAlignment(Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignAbsolute)
        self.setMinimumDate(self._BLANK)
        if not allow_future:      # posting engines refuse future dates, so the calendar offers none
            self.setMaximumDate(QDate.currentDate())
        if optional:
            self.setSpecialValueText(" ")
        # No step buttons: invisible ones still caught clicks and moved the year (an empty field became 2001)
        self.setButtonSymbols(QDateEdit.ButtonSymbols.NoButtons)
        cal = self.calendarWidget()
        cal.setObjectName("dateCalendar")
        style_calendar(cal)
        cal.installEventFilter(self)
        self.setDate(self._BLANK if optional else QDate.currentDate())
        self.dateChanged.connect(self._changed)

    def _apply_format(self) -> None:
        """Qt lays a date's sections out by direction, so RTL needs the mirrored format to show 2026-11-21."""
        self.setDisplayFormat("dd-MM-yyyy" if self.isRightToLeft() else "yyyy-MM-dd")

    def changeEvent(self, e) -> None:
        super().changeEvent(e)
        if e.type() == QEvent.Type.LayoutDirectionChange:
            self._apply_format()

    def eventFilter(self, obj, e) -> bool:
        # A blank optional field would open its calendar on the 'no date' value (January 2000)
        if obj is self.calendarWidget() and e.type() == QEvent.Type.Show and self.text() == "":
            today = QDate.currentDate()
            obj.setCurrentPage(today.year(), today.month())
        return super().eventFilter(obj, e)

    def keyPressEvent(self, e) -> None:
        # Qt keeps the last valid date when the text is wiped, so an optional field could never be emptied
        edit = self.lineEdit()
        if (self.optional and e.key() in (Qt.Key.Key_Delete, Qt.Key.Key_Backspace)
                and edit.hasSelectedText() and edit.selectedText() == edit.text()):
            self.setDate(self._BLANK)
            e.accept()
            return
        super().keyPressEvent(e)

    def stepBy(self, steps: int) -> None:
        if self.text() == "":      # arrows or the wheel on an empty field start from today, not year 2000
            self.setDate(QDate.currentDate())
            return
        super().stepBy(steps)

    def _changed(self, _day) -> None:
        self._raw = None
        self.textChanged.emit(self.text())

    def text(self) -> str:
        if self._raw is not None:
            return self._raw
        if self.optional and self.date() == self._BLANK:
            return ""
        return self.date().toString(Qt.DateFormat.ISODate)

    def setText(self, value: str) -> None:
        """An invalid or out-of-range value is kept as typed, so the engine reports it as before."""
        value = (value or "").strip()
        day = QDate.fromString(value, Qt.DateFormat.ISODate)
        had_raw, self._raw = self._raw is not None, None
        if not value and self.optional:
            self.setDate(self._BLANK)
        elif day.isValid() and self.minimumDate() <= day <= self.maximumDate():
            self.setDate(day)
        else:
            self._raw = value
            self.textChanged.emit(value)
            return
        if had_raw:      # leaving a kept raw value changes the text even when the date did not move
            self.textChanged.emit(self.text())

    def clear(self) -> None:
        self.setText("")


class PasswordEdit(QWidget):
    def __init__(self, placeholder: str = ""):
        super().__init__()
        lay = QHBoxLayout(self)
        lay.setContentsMargins(0, 0, 0, 0)
        lay.setSpacing(6)
        self.edit = ltr_edit(placeholder)
        self.edit.setEchoMode(QLineEdit.EchoMode.Password)
        self.toggle = QToolButton()
        self.toggle.setObjectName("topButton")
        self.toggle.setCheckable(True)
        self.toggle.setToolTip("إظهار كلمة المرور")
        self.toggle.toggled.connect(self._flip)
        lay.addWidget(self.edit, 1)
        lay.addWidget(self.toggle)
        self.set_icon_color("#566173")

    def set_icon_color(self, color: str) -> None:
        self._color = color
        self._flip(self.toggle.isChecked())

    def _flip(self, show: bool) -> None:
        self.edit.setEchoMode(QLineEdit.EchoMode.Normal if show else QLineEdit.EchoMode.Password)
        self.toggle.setIcon(icons.icon("eye_off" if show else "eye", self._color, 18))
        self.toggle.setToolTip("إخفاء كلمة المرور" if show else "إظهار كلمة المرور")

    def text(self) -> str:
        return self.edit.text()

    def setText(self, value: str) -> None:
        self.edit.setText(value)

    def clear(self) -> None:
        self.edit.clear()


def set_financial_difference(label: QLabel, difference: int | None, text: str) -> None:
    """Shared financial state colours; an invalid value clears any previous state."""
    tone = ("neutral" if difference is None else "danger" if difference < 0
            else "warn" if difference > 0 else "success")
    label.setProperty("financialTone", tone)
    label.style().unpolish(label)
    label.style().polish(label)
    label.setText(text)


class Notice(QLabel):
    """A persistent message; docked under invoice actions it is one fixed line with a details dialog."""

    def __init__(self):
        super().__init__()
        self.setWordWrap(True)
        self.setObjectName("noticeError")
        self._wanted = False
        self._single = False
        self._full = ""
        self.hide()

    def dock_single_line(self) -> None:
        self._single = True
        self.setWordWrap(False)
        self.setCursor(Qt.CursorShape.PointingHandCursor)
        self.setSizePolicy(QSizePolicy.Policy.Ignored, QSizePolicy.Policy.Fixed)
        self._fit_height()

    def _fit_height(self) -> None:
        """One line of the current font and theme padding: measured, never a fixed pixel count."""
        probe = QLabel("ا" if not self._full else "ا")
        probe.setObjectName(self.objectName())
        probe.ensurePolished()
        self.setFixedHeight(max(probe.sizeHint().height(), self.fontMetrics().height() + 2))
        probe.deleteLater()

    def slot_height(self) -> int:
        return self.height() if self._single else 0

    def reserve(self, on: bool) -> None:
        """Keep the slot while hidden, so showing a message moves nothing."""
        policy = self.sizePolicy()
        if policy.retainSizeWhenHidden() != on:
            policy.setRetainSizeWhenHidden(on)
            self.setSizePolicy(policy)
            if self.parentWidget() is not None and self.parentWidget().layout() is not None:
                self.parentWidget().layout().invalidate()

    def text(self) -> str:
        """The whole message, even while a docked one shows an elided line."""
        return self._full if self._single else super().text()

    def is_elided(self) -> bool:
        return self._single and bool(self._full) and QLabel.text(self) != self._full

    def show_message(self, text: str, level: str = "error") -> None:
        self.setObjectName({"error": "noticeError", "success": "noticeSuccess", "warn": "noticeWarn"}[level])
        self.style().unpolish(self)
        self.style().polish(self)
        self._full = text
        self._wanted = bool(text)
        self._show_text()
        self._apply_wanted()

    def _show_text(self) -> None:
        if self._single and self._full:
            self.setText(self.fontMetrics().elidedText(self._full, Qt.TextElideMode.ElideRight,
                                                       max(0, self.width() - 26)))
            self.setToolTip(self._full)
        else:
            self.setText(self._full)
            self.setToolTip("")

    def show_details(self) -> None:
        if self._full:
            from morv.ui import modal
            modal.Message("تفاصيل الرسالة", self._full, self.window(),
                          error=self.objectName() == "noticeError").exec()

    def mouseReleaseEvent(self, event) -> None:
        super().mouseReleaseEvent(event)
        if self.is_elided() and event.button() == Qt.MouseButton.LeftButton:
            self.show_details()

    def resizeEvent(self, event) -> None:
        super().resizeEvent(event)
        if self._single and self._full:
            self._show_text()

    def changeEvent(self, event) -> None:
        super().changeEvent(event)
        if self._single and event.type() in (QEvent.Type.FontChange, QEvent.Type.StyleChange):
            self._fit_height()

    def _apply_wanted(self) -> None:
        # A parentless widget turned visible is a native top-level window, which flashes a title bar on screen
        self.setVisible(self._wanted and self.parentWidget() is not None)

    def event(self, e) -> bool:
        if e.type() == QEvent.Type.ParentChange:
            self._apply_wanted()            # Callers set the message first, then add the notice to a layout
        return super().event(e)


def dispose(widget, app) -> None:
    """Destroy a window explicitly before the process exits, or Qt crashes on Windows."""
    from PySide6.QtCore import QEvent
    if widget is None:
        return
    from morv.ui.workers import wait_all
    wait_all()
    widget.deleteLater()
    app.sendPostedEvents(None, QEvent.Type.DeferredDelete)
    app.processEvents()


def activate_button(button: QPushButton | None) -> None:
    """Keyboard activation must respect the same available action as a mouse click."""
    if button is not None and button.isVisible() and button.isEnabled():
        button.click()


def primary_button(text: str, icon_name: str | None = None, *, readable_disabled_icon=False) -> QPushButton:
    b = QPushButton(text)
    b.setObjectName("primary")
    if icon_name:
        icon = icons.icon(icon_name, tokens.ICON_ON_PRIMARY, 18)
        if readable_disabled_icon:
            icon.addPixmap(icons.icon(icon_name, tokens.ICON_MUTED, 18).pixmap(18, 18),
                           QIcon.Mode.Disabled, QIcon.State.Off)
        b.setIcon(icon)
    return b


def danger_button(text: str, icon_name: str | None = None) -> QPushButton:
    b = QPushButton(text)
    b.setObjectName("danger")
    if icon_name:
        b.setIcon(icons.icon(icon_name, tokens.ICON_DANGER, 18))
    return b


def menu_button(text: str, entries: list, icon_name: str | None = None, *, compact_record=False) -> QPushButton:
    """One button for a group of actions; each entry is (label, callback, enabled) and opens as a menu."""
    b = QPushButton(text)
    if icon_name:
        b.setIcon(icons.icon(icon_name, ICON_MUTED, 18))
    menu = QMenu(b)
    if compact_record:
        menu.setObjectName("compactRecordMenu")
    for label, on_click, enabled in entries:
        action = menu.addAction(label)
        action.setEnabled(enabled)
        action.triggered.connect(lambda _checked=False, fn=on_click: fn())
    b.setMenu(menu)                 # the button owns the menu, so it lives as long as the button
    return b


def icon_button(text: str, icon_name: str, color: str = ICON_MUTED) -> QPushButton:
    b = QPushButton(text)
    b.setIcon(icons.icon(icon_name, color, 18))
    return b


def space_button_icon(button, padding=4):
    """Opt-in transparent icon padding; native button painting and glyph size remain unchanged."""
    if button.icon().isNull() or button.property("spacedIcon"):
        return
    size = button.iconSize()
    padded = QPixmap((size.width()+2*padding)*2,size.height()*2)
    padded.setDevicePixelRatio(2)
    padded.fill(Qt.GlobalColor.transparent)
    painter = QPainter(padded)
    button.icon().paint(painter,QRect(padding,0,size.width(),size.height()))
    painter.end()
    button.setIcon(QIcon(padded))
    button.setIconSize(QSize(size.width()+2*padding,size.height()))
    button.setProperty("spacedIcon",True)


def action_row(*buttons: QPushButton) -> QHBoxLayout:
    """Buttons at their natural width, packed to the start, so they never stretch across the page."""
    row = QHBoxLayout()
    row.setContentsMargins(0, 0, 0, 0)
    row.setSpacing(8)
    for b in buttons:
        row.addWidget(b)
    row.addStretch(1)
    return row


def ask(parent, title: str, text: str, danger: bool = False, alternative=None) -> bool:
    from morv.ui.modal import ask as _ask
    if alternative is None:
        return _ask(parent, title, text, danger)
    return _ask(parent, title, text, danger, alternative=alternative)


def confirm_discard_invoice(parent, *, dirty: bool, busy: bool, restore: bool = False, suspend=None) -> bool:
    """Protect unposted invoice data; `suspend` adds the choice to keep it as a draft instead."""
    if busy:
        if restore:
            info(parent, "استعادة نسخة", "هناك فاتورة قيد الترحيل الآن؛ انتظر حتى تكتمل ثم أعد المحاولة.", error=True)
        return False
    if not dirty:
        return True
    if restore:
        return ask(
            parent,
            "فواتير غير مرحّلة",
            "توجد فاتورة غير مرحّلة. الاستعادة تُغلق البرنامج وتُعيد تشغيله فتضيع مدخلاتها نهائيًا. "
            "هل تريد المتابعة؟",
            danger=True,
        )
    return ask(
        parent,
        "إلغاء الفاتورة",
        "توجد بيانات غير مرحلة. هل تريد إلغاء الفاتورة والتخلص من مدخلاتها؟",
        danger=True,
        **({} if suspend is None else {"alternative": ("تعليق بدل الإلغاء", suspend)}),
    )


def info(parent, title: str, text: str, error: bool = False) -> None:
    from morv.ui.modal import info as _info
    _info(parent, title, text, error)


def document_detail() -> QPlainTextEdit:
    """Keep long read-only explanations accessible without growing the document window."""
    edit = QPlainTextEdit()
    edit.setReadOnly(True)
    edit.setMaximumHeight(tokens.LAYOUT["document_detail_rows"] * edit.fontMetrics().lineSpacing() +
                          tokens.LAYOUT["document_detail_padding"])
    return edit
