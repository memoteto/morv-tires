"""Suggested purchase list: session-only edits and an optional, confirmed purchase request."""
import uuid
from datetime import date

from PySide6.QtCore import Qt
from PySide6.QtGui import QBrush, QColor
from PySide6.QtWidgets import QComboBox, QHBoxLayout, QSpinBox, QWidget

from morv.core import reorder_plan
from morv.core.money import fmt
from morv.core.text import ltr
from morv.infra import purchase_requests as requests, reorder_list
from morv.infra.db.connection import DatabaseFailure
from morv.ui import theme
from morv.ui.adaptive_layout import AdaptiveFields
from morv.ui.document_table import DocumentEditor, DocumentTableDialog
from morv.ui.modal import Confirm
from morv.ui.table_model import TupleModel
from morv.ui.widgets import field, muted

UNKNOWN = "غير معروف"
CUSTOM = -1
MAX_OFFER_LINES = 3
R_ITEM, R_ON_HAND, R_MIN, R_SOLD, R_QTY, R_REASON, R_OFFER, R_SOURCE = 2, 3, 4, 5, 6, 7, 8, 9
C_ON_HAND, C_QTY, C_REASON, C_OFFER = 2, 5, 6, 7


def money(price: int | None) -> str:
    return "بلا سعر" if price is None else ltr(fmt(price)) + " ج.م"


def offer_cell(row) -> str:
    offers = row.offers
    if not offers:
        return "لا عروض سارية"
    if len({o.basis for o in offers}) > 1:                    # prices on different tax bases are not comparable
        return f"{ltr(len(offers))} عروض بأسس سعر مختلفة (انظر التفاصيل)"
    best = offers[0]
    more = f" (+{ltr(len(offers) - 1)})" if len(offers) > 1 else ""
    return f"{money(best.unit_price)} ({best.basis}) · {best.supplier}{more}"


def offer_lines(row) -> list[str]:
    lines = [f"{o.supplier} · {money(o.unit_price)} ({o.basis}) · ساري حتى {ltr(o.expires_on)}"
             for o in row.offers[:MAX_OFFER_LINES]]
    if len(row.offers) > MAX_OFFER_LINES:
        lines.append(f"و{ltr(len(row.offers) - MAX_OFFER_LINES)} عروض أخرى سارية")
    return lines


class ReorderModel(TupleModel):
    """Rows: id, code, name, on hand, min, sold, qty, reason, offer text, source; edits stay here."""

    def __init__(self, offers_visible: bool):
        center = Qt.AlignmentFlag.AlignCenter
        leading = Qt.AlignmentFlag.AlignLeading | Qt.AlignmentFlag.AlignVCenter
        columns = [
            ("", lambda r: ""), ("الصنف", lambda r: r[R_ITEM]),
            ("الرصيد", lambda r: UNKNOWN if r[R_ON_HAND] is None else ltr(r[R_ON_HAND])),
            ("حد الطلب", lambda r: ltr(r[R_MIN])), ("البيع في الفترة", lambda r: ltr(r[R_SOLD])),
            ("المقترح", lambda r: UNKNOWN if r[R_QTY] is None else ltr(r[R_QTY])), ("سبب الاقتراح", lambda r: r[R_REASON]),
        ]
        alignments = [center, leading, center, center, center, center, leading]
        if offers_visible:
            columns.append(("عروض سارية", lambda r: r[R_OFFER]))
            alignments.append(leading)
        super().__init__(columns, column_alignments=tuple(alignments))
        self.checked_ids, self.default_checked, self.edited_ids = set(), frozenset(), set()

    def load(self, rows):
        self.checked_ids = {r[0] for r in rows if r[R_QTY]}
        self.default_checked = frozenset(self.checked_ids)
        self.edited_ids = set()
        self.reset_rows(rows)

    def has_edits(self) -> bool:
        """True when the user changed a quantity or the selection since the list was last calculated."""
        return bool(self.edited_ids) or self.checked_ids != self.default_checked

    def flags(self, index):
        flags = super().flags(index)
        if index.isValid() and index.column() == C_QTY:
            flags |= Qt.ItemFlag.ItemIsEditable
        return flags

    def data(self, index, role=Qt.ItemDataRole.DisplayRole):
        if index.isValid():
            row = self.rows[index.row()]
            if role == Qt.ItemDataRole.EditRole and index.column() == C_QTY:
                return row[R_QTY] or 0
            if role == Qt.ItemDataRole.ToolTipRole and index.column() == C_QTY:
                return "اضغط لتعديل الكمية؛ التعديل لهذه الجلسة فقط"
            if role == Qt.ItemDataRole.ToolTipRole and index.column() == C_OFFER and row[R_SOURCE].offers:
                return "\n".join(offer_lines(row[R_SOURCE]))
            if role == Qt.ItemDataRole.ForegroundRole and index.column() == C_ON_HAND and row[R_ON_HAND] is not None:
                if row[R_ON_HAND] <= 0:
                    return QBrush(QColor(theme.current_colors()["danger"]))
        return super().data(index, role)

    def setData(self, index, value, role=Qt.ItemDataRole.EditRole):
        if not index.isValid():
            return False
        row = self.rows[index.row()]
        if index.column() == C_QTY and role == Qt.ItemDataRole.EditRole:
            if type(value) is not int or not 1 <= value <= requests.MAX_QTY:
                return False
            self.rows[index.row()] = (*row[:R_QTY], value, *row[R_QTY + 1:])
            self.checked_ids.add(row[0])
            self.edited_ids.add(row[0])
            self.dataChanged.emit(self.index(index.row(), 0), index)
            return True
        if index.column() == 0 and role == Qt.ItemDataRole.CheckStateRole and not row[R_QTY]:
            return False      # a row without a quantity cannot be selected
        return super().setData(index, value, role)

    def select_all(self, selected):
        self.checked_ids = {r[0] for r in self.rows if r[R_QTY]} if selected else set()
        if self.rows:
            self.dataChanged.emit(self.index(0, 0), self.index(len(self.rows) - 1, 0),
                                  [Qt.ItemDataRole.CheckStateRole])

    def selected_lines(self):
        return tuple((r[0], r[R_QTY]) for r in self.rows if r[0] in self.checked_ids and r[R_QTY])

    def selected_names(self):
        return tuple((r[R_ITEM], r[R_QTY]) for r in self.rows if r[0] in self.checked_ids and r[R_QTY])


class QuantityEditor(DocumentEditor):
    def __init__(self, parent):
        super().__init__(parent, consume_return=True, highlight_editable=True)

    def createEditor(self, parent, option, index):
        if index.column() != C_QTY:
            return None
        editor = self.quantity_editor(parent, requests.MAX_QTY)
        if index.model().rows[index.row()][R_QTY] is None:
            editor.setSpecialValueText(UNKNOWN)          # zero shows as unknown and is refused by the model
        self.active_editor = editor
        return editor


class ReorderListDialog(DocumentTableDialog):
    def __init__(self, session, parent=None):
        super().__init__("قائمة الشراء المقترحة", parent)
        self.session = session
        self.saved = None
        self.request_key = uuid.uuid4().hex
        self._creating = False
        self.days, self.cover_days = reorder_list.DEFAULT_DAYS, reorder_list.DEFAULT_COVER_DAYS
        self.can_create = session.can(requests.MANAGE) and session.can(requests.VIEW)
        self.period = QComboBox()
        for days in reorder_list.PERIODS:
            self.period.addItem(f"آخر {days} يومًا", days)
        self.period.addItem("مدة مخصصة", CUSTOM)
        self.custom = QSpinBox()
        self.custom.setRange(1, reorder_plan.MAX_DAYS)
        self.custom.setValue(reorder_list.DEFAULT_DAYS)
        self.custom.setSuffix(" يومًا")
        self.custom.setKeyboardTracking(False)
        self.custom.hide()
        holder = QWidget()
        row = QHBoxLayout(holder)
        row.setContentsMargins(0, 0, 0, 0)
        row.addWidget(self.period, 1)
        row.addWidget(self.custom)
        self.cover = QComboBox()
        for days in reorder_list.COVER_CHOICES:
            self.cover.addItem(f"{days} يومًا", days)
        self.cover.setCurrentIndex(reorder_list.COVER_CHOICES.index(reorder_list.DEFAULT_COVER_DAYS))
        self.body.addWidget(AdaptiveFields((field("فترة قياس سرعة البيع", holder),
                                            field("تغطية الشراء المطلوبة", self.cover))))
        self.summary = muted("")
        self.body.addWidget(self.summary)
        self.model = ReorderModel(session.can_see_cost() and reorder_list.can_see_offers(session.con, session.user))
        self.view = self.add_document_table(
            self.model, QuantityEditor, stretch_column=C_REASON, select_all=self.select_all,
            column_weights={1: 3, 2: 1, 3: 1, 4: 1, 5: 1, 6: 5, **({C_OFFER: 3} if self.model.columnCount() > C_OFFER else {})},
            empty_text="لا توجد أصناف تحت حد الطلب", multiline_rows=True)
        self.detail = muted("")
        self.detail.setTextFormat(Qt.TextFormat.PlainText)
        self.detail.setMinimumHeight(self.detail.fontMetrics().lineSpacing() * (MAX_OFFER_LINES + 2))
        self.body.addWidget(self.detail)
        if self.can_create:
            self.create_btn = self.add_footer("إنشاء طلب شراء", self.create_request, "إغلاق")
            self.create_btn.setAutoDefault(False)
        else:
            self.create_btn = None
            self.add_close_footer()
        self._controls = self._control_state()
        self.period.currentIndexChanged.connect(self._period_changed)
        self.custom.valueChanged.connect(self._recalculate)
        self.cover.currentIndexChanged.connect(self._recalculate)
        self.view.selectionModel().currentChanged.connect(self.show_detail)
        for signal in (self.model.dataChanged, self.model.modelReset):
            signal.connect(self.refresh_create)
        self.reload()

    def _period_changed(self, _index):
        self.custom.setVisible(self.period.currentData() == CUSTOM)
        self._recalculate()

    def _control_state(self):
        return self.period.currentIndex(), self.custom.value(), self.cover.currentIndex()

    def _recalculate(self, *_args):
        """A new period recalculates every quantity, so typed edits are never dropped without asking."""
        self.editor.finish()
        if self.model.has_edits() and not self.confirm(
                "تغيير فترة القياس أو التغطية يعيد حساب الكميات المقترحة ويلغي تعديلاتك واستثناءاتك في هذه "
                "الجلسة. هل تريد المتابعة؟", "إعادة الحساب"):
            period, custom, cover = self._controls
            widgets = (self.period, self.custom, self.cover)
            for widget in widgets:
                widget.blockSignals(True)
            self.period.setCurrentIndex(period)
            self.custom.setValue(custom)
            self.cover.setCurrentIndex(cover)
            for widget in widgets:
                widget.blockSignals(False)
            self.custom.setVisible(self.period.currentData() == CUSTOM)
            return
        self._controls = self._control_state()
        self.reload()

    def select_all(self, selected):
        self.editor.finish()
        self.model.select_all(selected)

    def reload(self, *_args):
        self.editor.finish()
        days = self.custom.value() if self.period.currentData() == CUSTOM else self.period.currentData()
        try:
            result = reorder_list.build(self.session.con, self.session.user, days=days,
                                        cover_days=self.cover.currentData())
        except (reorder_list.ReorderListError, DatabaseFailure) as error:
            self.notice.show_message(str(error))
            return
        self.notice.show_message("")
        self.days, self.cover_days = result.days, result.cover_days
        self.model.load([(r.item_id, r.code, r.name, r.on_hand, r.min_qty, r.sold, r.suggestion.qty, r.reason,
                          offer_cell(r) if result.offers_visible else "", r) for r in result.rows])
        note = "عروض الموردين مرجع للسعر فقط ولا تدخل في الرصيد" if result.offers_visible else ""
        self.summary.setText(" · ".join(part for part in (
            f"{ltr(len(result.rows))} صنف تحت حد الطلب", f"البيع من {ltr(result.start)} إلى {ltr(result.end)}", note) if part))
        self.view.columns.schedule()
        self.show_detail()

    def show_detail(self, *_args):
        index = self.view.currentIndex()
        if not index.isValid():
            self.detail.setText("")
            return
        row = self.model.rows[index.row()]
        # The first line must start with Arabic: one paragraph takes its direction from its first strong letter.
        lines = [row[R_REASON]]
        if row[R_SOURCE].offers:
            lines += ["العروض السارية اليوم:", *offer_lines(row[R_SOURCE])]
        self.detail.setText("\n".join(lines))

    def refresh_create(self, *_args):
        if self.create_btn is not None:
            self.create_btn.setEnabled(bool(self.model.selected_lines()) and self.saved is None)

    def preview_text(self, lines) -> str:
        body = "\n".join(f"• {name} — {ltr(qty)}" for name, qty in lines)
        return (f"سيُنشأ طلب شراء بالأصناف والكميات التالية ({ltr(len(lines))} صنف):\n{body}\n\n"
                "لن يُنشأ أمر شراء ولا فاتورة ولا قيد ولا حركة مخزون.")

    def confirm(self, text, yes_text="إنشاء الطلب") -> bool:
        dialog = Confirm("إنشاء طلب شراء" if yes_text == "إنشاء الطلب" else "قائمة الشراء المقترحة", text, self,
                         yes_text=yes_text)
        try:
            return dialog.exec() == Confirm.DialogCode.Accepted
        finally:
            dialog.deleteLater()

    def create_request(self):
        self.editor.finish()
        if self._creating or self.saved is not None or not self.can_create:
            return
        lines = self.model.selected_lines()
        if not lines:
            self.notice.show_message("حدد صنفًا واحدًا على الأقل بكمية مطلوبة")
            return
        self._creating = True
        try:
            if not self.confirm(self.preview_text(self.model.selected_names())):
                return
            self.saved = requests.save(
                self.session.con, self.session.user, request_key=self.request_key,
                day=date.today().isoformat(), lines=lines,
                notes=f"من قائمة الشراء المقترحة: بيع {self.days} يومًا وتغطية {self.cover_days} يومًا")
        except (requests.RequestError, DatabaseFailure) as error:
            self.notice.show_message(str(error))
            return
        finally:
            self._creating = False
        self.accept()


def open_reorder_list(session, parent=None):
    """Open the list for a permitted user and return the id of a request it created, else None."""
    if not reorder_list.can_view(session.con, session.user):
        return None
    dialog = ReorderListDialog(session, parent)
    try:
        dialog.exec()
        return dialog.saved
    finally:
        dialog.deleteLater()
