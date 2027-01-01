"""Suggested purchase list: session-only edits and an optional, confirmed purchase request."""
import uuid

from PySide6.QtCore import Qt
from PySide6.QtGui import QBrush, QColor
from PySide6.QtWidgets import QComboBox, QFrame, QHBoxLayout, QPushButton, QScrollArea, QSpinBox, QWidget

from morv.core import item_kinds, reorder_plan
from morv.core.money import fmt
from morv.core.text import ltr
from morv.infra import item_quick, items, purchase_requests as requests, reorder_list, supplier_offers, users
from morv.infra.db.connection import DatabaseFailure
from morv.ui import theme
from morv.ui.adaptive_layout import AdaptiveFields
from morv.ui.document_table import DocumentEditor, DocumentTableDialog
from morv.ui.modal import Confirm
from morv.ui.purchase_request_dialog import Preset, PurchaseRequestDialog
from morv.ui.reorder_supply_dialog import SupplyDialog
from morv.ui.table_model import TupleModel
from morv.ui.widgets import field, muted

UNKNOWN = "غير معروف"
CUSTOM = -1
MAX_OFFER_LINES = 3
ALL_TEXT = {"priority": "كل الأولويات", "kind": "كل الأنواع", "brand": "كل الماركات", "supplier": "كل الموردين",
            "move": "كل الحركات"}
SORT_RISK, SORT_CODE = 0, 1
HEIGHT_LINES = MAX_OFFER_LINES + 3
R_ITEM, R_ON_HAND, R_MIN, R_SOLD, R_QTY, R_REASON, R_OFFER, R_SOURCE = 2, 3, 4, 5, 6, 7, 8, 9
C_ON_HAND, C_MIN, C_QTY, C_REASON, C_OFFER = 2, 3, 5, 6, 7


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
             + ("" if o.lead_days is None else f" · توريد {ltr(o.lead_days)} يومًا")
             for o in row.offers[:MAX_OFFER_LINES]]
    if len(row.offers) > MAX_OFFER_LINES:
        lines.append(f"و{ltr(len(row.offers) - MAX_OFFER_LINES)} عروض أخرى سارية")
    return lines


def priority_reason(row) -> str:
    """The priority word first, then the reason, so the cell starts with Arabic and reads right to left."""
    label = reorder_plan.PRIORITY_TEXT.get(row[R_SOURCE].priority, "")
    return f"{label} — {row[R_REASON]}" if label else row[R_REASON]


class ReorderModel(TupleModel):
    """Rows: id, code, name, on hand, min, sold, qty, reason, offer text, source; edits stay here."""

    def __init__(self, offers_visible: bool):
        self.offers_shown = offers_visible
        center = Qt.AlignmentFlag.AlignCenter
        leading = Qt.AlignmentFlag.AlignLeading | Qt.AlignmentFlag.AlignVCenter
        columns = [
            ("", lambda r: ""), ("الصنف", lambda r: r[R_ITEM]),
            ("الرصيد", lambda r: UNKNOWN if r[R_ON_HAND] is None else ltr(r[R_ON_HAND])),
            ("حد الطلب", lambda r: ltr(r[R_MIN])), ("البيع في الفترة", lambda r: ltr(r[R_SOLD])),
            ("المقترح", lambda r: UNKNOWN if r[R_QTY] is None else ltr(r[R_QTY])), ("سبب الاقتراح", priority_reason),
        ]
        alignments = [center, leading, center, center, center, center, leading]
        if offers_visible:
            columns.append(("عروض سارية", lambda r: r[R_OFFER]))
            alignments.append(leading)
        super().__init__(columns, column_alignments=tuple(alignments))
        self.checked_ids, self.default_checked, self.edited_ids = set(), frozenset(), set()
        self.hidden_ids = set()                    # rows a filter hides: never selected, never saved

    def load(self, rows):
        self.checked_ids = {r[0] for r in rows if r[R_QTY]}
        self.default_checked = frozenset(self.checked_ids)
        self.edited_ids = set()
        self.reset_rows(rows)

    def discard_edits(self):
        """Back to the calculated quantities and ticks, for a user who agreed to drop their edits."""
        for position, row in enumerate(self.rows):
            source = row[R_SOURCE]
            default = source.qty if source.qty is not None else source.suggestion.qty
            self.rows[position] = (*row[:R_QTY], default, *row[R_QTY + 1:])
        self.checked_ids, self.edited_ids = set(self.default_checked), set()
        if self.rows:
            self.dataChanged.emit(self.index(0, 0), self.index(len(self.rows) - 1, self.columnCount() - 1))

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
            if (role == Qt.ItemDataRole.ToolTipRole and index.column() == C_OFFER and row[R_SOURCE].offers
                    and self.offers_shown):
                return "\n".join(offer_lines(row[R_SOURCE]))
            if role == Qt.ItemDataRole.ForegroundRole and index.column() == C_REASON:
                color = {reorder_plan.URGENT: "danger", reorder_plan.NEAR: "warn"}.get(row[R_SOURCE].priority)
                if color:
                    return QBrush(QColor(theme.current_colors()[color]))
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
        self.checked_ids = {r[0] for r in self.rows if r[R_QTY] and r[0] not in self.hidden_ids} if selected else set()
        if self.rows:
            self.dataChanged.emit(self.index(0, 0), self.index(len(self.rows) - 1, 0),
                                  [Qt.ItemDataRole.CheckStateRole])

    def selected_lines(self):
        return tuple((r[0], r[R_QTY]) for r in self.rows
                     if r[0] in self.checked_ids and r[R_QTY] and r[0] not in self.hidden_ids)

    def selected_names(self):
        return tuple((r[R_ITEM], r[R_QTY]) for r in self.rows
                     if r[0] in self.checked_ids and r[R_QTY] and r[0] not in self.hidden_ids)

    def suggested_changes(self):
        """Selected visible rows whose suggested minimum differs from the approved one: (id, name, seen, new)."""
        found = []
        for r in self.rows:
            suggested = r[R_SOURCE].suggested_min
            if (r[0] in self.checked_ids and r[0] not in self.hidden_ids and suggested is not None
                    and suggested != r[R_MIN]):
                found.append((r[0], r[R_ITEM], r[R_MIN], suggested))
        return tuple(found)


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
        self.priority_filter, self.kind_filter, self.brand_filter, self.supplier_filter = (
            QComboBox(), QComboBox(), QComboBox(), QComboBox())
        self.priority_filter.addItem(ALL_TEXT["priority"], "")
        for key in reorder_plan.PRIORITIES:
            self.priority_filter.addItem(reorder_plan.PRIORITY_TEXT[key], key)
        self.move_filter = QComboBox()
        self.move_filter.addItem(ALL_TEXT["move"], "")
        for key in (reorder_plan.FAST, reorder_plan.NORMAL_MOVE, reorder_plan.SLOW, reorder_plan.DEAD,
                    reorder_plan.MOVE_UNSURE):
            self.move_filter.addItem(reorder_plan.MOVE_TEXT[key], key)
        self.sort = QComboBox()
        self.sort.addItem("الأقرب نفادًا أولًا", SORT_RISK)
        self.sort.addItem("حسب الكود", SORT_CODE)
        offers_visible = session.can_see_cost() and reorder_list.can_see_offers(session.con, session.user)
        bar = QWidget()
        bar_row = QHBoxLayout(bar)
        bar_row.setContentsMargins(0, 0, 0, 0)
        for combo, name in ((self.priority_filter, "الأولوية"), (self.kind_filter, "النوع"),
                            (self.brand_filter, "الماركة"), (self.supplier_filter, "المورد"), (self.move_filter, "الحركة"),
                            (self.sort, "الترتيب")):
            combo.setAccessibleName(name)
            combo.setToolTip(name)
            bar_row.addWidget(combo, 1)                # always parented, so a later grant never makes a stray window
            if combo is self.supplier_filter and not offers_visible:
                combo.hide()
        self.body.addWidget(bar)
        self.summary = muted("")
        self.body.addWidget(self.summary)
        self.model = ReorderModel(offers_visible)
        self.earlier, self.end, self.period_note, self.result_note = {}, "", "", ""
        self.stale, self.parked, self.inputs, self.last_error = False, {}, "", ""
        self.settings, self.freshness, self.stock_mark, self.computed_at, self.stock_moved = "", "", 0, "", False
        self.offers_visible = offers_visible
        self.view = self.add_document_table(
            self.model, QuantityEditor, stretch_column=C_REASON, select_all=self.select_all,
            column_weights={1: 3, 2: 1, 3: 1, 4: 1, 5: 1, 6: 5, **({C_OFFER: 3} if self.model.columnCount() > C_OFFER else {})},
            empty_text="لا توجد أصناف تحت حد الطلب", multiline_rows=True)
        self.detail = muted("")
        self.detail.setTextFormat(Qt.TextFormat.PlainText)
        self.detail.setWordWrap(True)
        # Long details scroll inside a bounded area, so the table always keeps its rows on small screens.
        self.detail_area = QScrollArea()
        self.detail_area.setWidget(self.detail)
        self.detail_area.setWidgetResizable(True)
        self.detail_area.setFrameShape(QFrame.Shape.NoFrame)
        line = self.detail.fontMetrics().lineSpacing()
        self.detail_area.setMinimumHeight(line * 4)
        self.detail_area.setMaximumHeight(line * HEIGHT_LINES)
        self.body.addWidget(self.detail_area)
        if self.can_create:
            self.create_btn = self.add_footer("إنشاء طلب شراء", self.create_request, "إغلاق")
            self.create_btn.setAutoDefault(False)
        else:
            self.create_btn = None
            self.add_close_footer()
        self.approve_btn = QPushButton("اعتماد الحد المقترح")
        self.supply_btn = QPushButton("أيام التوريد والأمان")
        self.approve_btn.setAutoDefault(False)
        self.supply_btn.setAutoDefault(False)
        self.approve_btn.clicked.connect(self.approve_minimums)
        self.supply_btn.clicked.connect(self.edit_supply)
        self.can_approve = session.can("items.manage") and users.is_active_manager(session.con, session.user)
        self.approve_btn.setVisible(self.can_approve)
        self.supply_btn.setVisible(session.can("settings.edit") or session.can("items.manage"))
        self.compare_btn = QPushButton("مقارنة العروض")
        self.compare_btn.setAutoDefault(False)
        self.compare_btn.clicked.connect(self.compare_offers)
        self.compare_btn.setVisible(offers_visible)
        self.add_footer_widget(self.compare_btn, trailing=True)
        self.basket_btn = QPushButton("مقارنة السلة")
        self.basket_btn.setAutoDefault(False)
        self.basket_btn.setToolTip("مقارنة كل الأصناف المحددة في الطلب كسلة واحدة بالمحرك الاستشاري نفسه")
        self.basket_btn.clicked.connect(self.compare_basket)
        self.basket_btn.setVisible(offers_visible)
        self.add_footer_widget(self.basket_btn, trailing=True)
        self.refresh_btn = QPushButton("تحديث القائمة")
        self.refresh_btn.setAutoDefault(False)
        self.refresh_btn.clicked.connect(self.reload_keep_edits)
        self.refresh_btn.hide()
        self.add_footer_widget(self.refresh_btn, trailing=True)
        self.add_footer_widget(self.supply_btn, trailing=True)
        self.add_footer_widget(self.approve_btn, trailing=True)
        self._controls = self._control_state()
        for combo in (self.priority_filter, self.kind_filter, self.brand_filter, self.supplier_filter, self.move_filter):
            combo.currentIndexChanged.connect(self.apply_filters)
        self.sort.currentIndexChanged.connect(self.reload_keep_edits)
        self.period.currentIndexChanged.connect(self._period_changed)
        self.custom.valueChanged.connect(self._recalculate)
        self.cover.currentIndexChanged.connect(self._recalculate)
        self.view.selectionModel().currentChanged.connect(self.show_detail)
        self.view.selectionModel().currentChanged.connect(self.refresh_compare)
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
        if (self.model.has_edits() or self.parked) and not self.confirm(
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
        self.parked = {}                  # the user agreed to drop edits: a parked quantity must never come back
        self.model.discard_edits()        # ...and neither may a typed one, whatever the calculation does next
        self.notice.show_message("")
        self.reload()

    def select_all(self, selected):
        self.editor.finish()
        self.model.select_all(selected)

    def reload(self, *_args) -> bool:
        """Rebuild the list; on a failure the rows stay as they were but the list is marked stale."""
        self.editor.finish()
        self.last_error = ""
        if not self.refresh_permissions():
            self.last_error = "لم تعد تملك صلاحية قائمة الشراء المقترحة"
            return False
        days = self.custom.value() if self.period.currentData() == CUSTOM else self.period.currentData()
        try:
            result = reorder_list.build(self.session.con, self.session.user, days=days,
                                        cover_days=self.cover.currentData())
        except (reorder_list.ReorderListError, DatabaseFailure) as error:
            self.last_error = f"{error}"
            self.set_stale(True, self.last_error)
            return False
        self.set_stale(False)
        self.inputs, self.settings, self.stock_mark = result.inputs, result.settings, result.stock_mark
        self.computed_at, self.stock_moved = result.computed_at, False
        self.freshness = (f"المخزون محسوب عند {ltr(result.computed_at)}" +
                          (f" (آخر حركة مخزون {ltr(result.stock_as_of)})" if result.stock_as_of else ""))
        self.days, self.cover_days, self.end = result.days, result.cover_days, result.end
        ordered = sorted(result.rows, key=self._sort_key)
        self.model.load([(r.item_id, r.code, r.name, r.on_hand, r.min_qty, r.sold,
                          r.qty if r.qty is not None else r.suggestion.qty, r.reason,
                          offer_cell(r) if self.offers_visible else "", r) for r in ordered])
        try:
            self.earlier = requests.earlier_requests(self.session.con, self.session.user, [r.item_id for r in ordered])
        except (requests.RequestError, DatabaseFailure):
            self.earlier = {}
        self.result_note = "عروض الموردين مرجع للسعر فقط ولا تدخل في الرصيد" if self.offers_visible else ""
        self.period_note = f"البيع من {ltr(result.start)} إلى {ltr(result.end)}"
        self._fill_filters(ordered)
        self.apply_filters()
        self.view.columns.schedule()
        self.show_detail()
        return True

    def _sort_key(self, row):
        if self.sort.currentData() == SORT_CODE:
            return (row.code,)
        days_left = row.plan.days_left if row.plan is not None and row.plan.days_left is not None else None
        order = reorder_plan.PRIORITIES.index(row.priority) if row.priority in reorder_plan.PRIORITIES else 99
        return (order, days_left is None, days_left or 0, row.code)

    def refresh_permissions(self) -> bool:
        """Re-read what the user may do now; a right lost while the window is open takes effect at once.

        Returns False when even viewing the list is no longer allowed (the list is then emptied).
        """
        session = self.session
        if not reorder_list.can_view(session.con, session.user):
            self.can_create = self.can_approve = self.offers_visible = False
            for button in (self.approve_btn, self.supply_btn, self.compare_btn, self.basket_btn):
                button.setVisible(False)
            if self.create_btn is not None:
                self.create_btn.setEnabled(False)
            self.model.load([])
            self.set_stale(True, "لم تعد تملك صلاحية قائمة الشراء المقترحة")
            return False
        self.can_create = session.can(requests.MANAGE) and session.can(requests.VIEW)
        self.can_approve = session.can("items.manage") and users.is_active_manager(session.con, session.user)
        self.offers_visible = session.can_see_cost() and reorder_list.can_see_offers(session.con, session.user)
        self.model.offers_shown = self.offers_visible
        self.approve_btn.setVisible(self.can_approve)
        self.supply_btn.setVisible(session.can("settings.edit") or session.can("items.manage"))
        for button in (self.compare_btn, self.basket_btn):
            button.setVisible(self.offers_visible)
        self.supplier_filter.setVisible(self.offers_visible)
        if self.model.columnCount() > C_OFFER:
            self.view.setColumnHidden(C_OFFER, not self.offers_visible)
        if self.create_btn is not None:
            self.create_btn.setVisible(self.can_create)
        return True

    def check_current(self) -> bool:
        """False, and the list marked stale, when a minimum or supply setting changed in another session."""
        if self.stale:
            return False
        if not self.refresh_permissions():
            return False
        try:
            current = reorder_list.is_current(self.session.con, self.inputs)
        except DatabaseFailure as error:
            self.set_stale(True, f"تعذر التحقق من حداثة القائمة: {error}")
            return False
        if not current:
            self.set_stale(True, "تغيّر حد طلب أو إعداد توريد من جلسة أخرى بعد حساب القائمة")
            return False
        self.warn_if_stock_moved()
        return True

    def warn_if_stock_moved(self):
        """Advisory only: stock posted after the figures were read is named before a buying decision."""
        try:
            moved = reorder_list.stock_moved_since(self.session.con, self.stock_mark)
        except DatabaseFailure:
            return
        if moved and not self.stock_moved:
            self.stock_moved = True
            self.freshness += "؛ تغيّر المخزون بعد الحساب — حدّث القائمة قبل القرار"
            self.refresh_btn.setVisible(True)
            self.apply_filters()
            self.notice.show_message("تغيّر المخزون بعد حساب القائمة؛ الكميات المقترحة قد لا تعكس الرصيد الحالي. "
                                     "اضغط «تحديث القائمة» قبل القرار.", "warn")

    def set_stale(self, stale: bool, message: str = ""):
        """A list that could not be refreshed may show out-of-date needs, so nothing is created from it."""
        self.stale = stale
        text = f"{message}؛ القائمة غير محدّثة ولا يمكن إنشاء طلب منها حتى تُحدَّث" if stale else message
        self.notice.show_message(text)
        self.refresh_btn.setVisible(stale or self.stock_moved)
        self.refresh_create()

    def reload_keep_edits(self, *_args, failure_prefix: str = "") -> bool:
        """Rebuild keeping typed quantities and selections; an edited row that left the list is parked.

        A parked quantity comes back if the item returns, and the user is told which items left the list.
        On a failure the message is `failure_prefix` plus the real reason; success shows only its own notes.
        """
        self.editor.finish()
        quantities = {r[0]: (r[R_ITEM], r[R_QTY], r[0] in self.model.checked_ids)
                      for r in self.model.rows if r[0] in self.model.edited_ids}
        quantities.update(self.parked)
        checked, had = set(self.model.checked_ids), bool(self.model.rows)
        if not self.reload():
            if failure_prefix:
                self.set_stale(True, f"{failure_prefix}: {self.last_error}")
            return False
        if not had and not quantities:
            return True
        present = {r[0] for r in self.model.rows}
        for position, row in enumerate(self.model.rows):
            if row[0] in quantities:
                self.model.rows[position] = (*row[:R_QTY], quantities[row[0]][1], *row[R_QTY + 1:])
        # Selection is exactly what the user left: an edited row they unticked stays unticked; a parked row that
        # returns gets back the state it had when it left.
        restored = {i for i, (_n, _q, was) in quantities.items() if was and i in self.parked}
        self.model.checked_ids = {i for i in (checked | restored) if i in present}
        self.model.edited_ids = {i for i in quantities if i in present}
        self.parked = {i: v for i, v in quantities.items() if i not in present}
        if self.model.rows:
            self.model.dataChanged.emit(self.model.index(0, 0),
                                        self.model.index(len(self.model.rows) - 1, self.model.columnCount() - 1))
        self.refresh_create()
        lost = "؛ ".join(f"{name} ({ltr(qty)})" for name, qty, _was in self.parked.values())
        note = (f"خرجت من القائمة بعد إعادة الحساب أصناف كانت لها كمية معدلة ولم تُحفظ في أي طلب: {lost}. "
                "تعود كميتها إن عاد الصنف إلى القائمة." if lost else "")
        self.notice.show_message(note, "warn" if note else "error")
        return True

    def _fill_filters(self, rows):
        """Each filter lists what the current rows hold and keeps the user's choice while it still exists."""
        kinds = sorted({r.kind for r in rows if r.kind})
        brands = sorted({r.brand for r in rows if r.brand})
        suppliers = sorted({o.supplier for r in rows for o in r.offers})
        for combo, values, label, key in (
                (self.kind_filter, kinds, lambda v: item_kinds.LABELS.get(v, v), "kind"),
                (self.brand_filter, brands, str, "brand"), (self.supplier_filter, suppliers, str, "supplier")):
            keep = combo.currentData()
            combo.blockSignals(True)
            combo.clear()
            combo.addItem(ALL_TEXT[key], None)
            for value in values:
                combo.addItem(label(value), value)
            at = combo.findData(keep)
            combo.setCurrentIndex(at if at >= 0 else 0)
            combo.blockSignals(False)

    def row_matches(self, row) -> bool:
        source = row[R_SOURCE]
        return ((not self.priority_filter.currentData() or source.priority == self.priority_filter.currentData())
                and (not self.move_filter.currentData() or (source.movement is not None
                                                            and source.movement.kind == self.move_filter.currentData()))
                and (self.kind_filter.currentData() is None or source.kind == self.kind_filter.currentData())
                and (self.brand_filter.currentData() is None or source.brand == self.brand_filter.currentData())
                and (self.supplier_filter.currentData() is None
                     or any(o.supplier == self.supplier_filter.currentData() for o in source.offers)))

    def apply_filters(self, *_args):
        """Hide the rows a filter excludes; hidden rows keep their edits but are never selected or saved."""
        self.editor.finish()
        self.model.hidden_ids = {r[0] for r in self.model.rows if not self.row_matches(r)}
        for position, row in enumerate(self.model.rows):
            self.view.setRowHidden(position, row[0] in self.model.hidden_ids)
        shown = len(self.model.rows) - len(self.model.hidden_ids)
        counted = (f"{ltr(shown)} من {ltr(len(self.model.rows))} صنف" if self.model.hidden_ids
                   else f"{ltr(len(self.model.rows))} صنف في القائمة")
        self.summary.setText(" · ".join(part for part in (counted, self.period_note, self.freshness, self.result_note) if part))
        self.refresh_create()

    def show_detail(self, *_args):
        index = self.view.currentIndex()
        if not index.isValid():
            self.detail.setText("")
            return
        row = self.model.rows[index.row()]
        # The first line must start with Arabic: one paragraph takes its direction from its first strong letter.
        lines = [priority_reason(row), *self.movement_lines(row[R_SOURCE])]
        self.offers_visible = self.offers_visible and self.session.can_see_cost() \
            and reorder_list.can_see_offers(self.session.con, self.session.user)      # lost mid-session: gone now
        if self.offers_visible and row[R_SOURCE].offers:
            lines += ["العروض السارية اليوم:", *offer_lines(row[R_SOURCE])]
        if self.offers_visible:                                # the same right as the offers: it is cost data
            lines += self.last_purchase_lines(row[0])
        lines += self.earlier_lines(row[0])
        self.detail.setText("\n".join(lines))

    def movement_lines(self, source) -> list[str]:
        """Movement class and trend with their basis; a new item says so, and thin data is stated as thin."""
        move = source.movement
        if move is None:
            return []
        return [move.reason + (" · صنف جديد دخل خلال الفترة فتاريخه قصير" if move.new else "")]

    def last_purchase_lines(self, item_id) -> list[str]:
        try:
            last = item_quick.last_purchase(self.session.con, item_id)
        except DatabaseFailure:
            return []
        if last is None:
            return ["آخر شراء: لا توجد فاتورة شراء مرحّلة"]
        basis = last.basis or "بلا ضريبة"
        return [f"آخر شراء حتى {ltr(self.end)}: {ltr(last.number)} بتاريخ {ltr(last.date)} بكمية {ltr(last.qty)} "
                f"بسعر {money(last.unit_cost)} ({basis}) · {last.supplier}"]

    def earlier_lines(self, item_id) -> list[str]:
        found = self.earlier.get(item_id)
        if not found:
            return []
        last = found[0]
        supplier = f" · المورد {last.supplier}" if last.supplier else ""
        more = f" (و{ltr(len(found) - 1)} طلبات أخرى)" if len(found) > 1 else ""
        return [f"مدرج في طلب سابق {ltr(last.number)} بتاريخ {ltr(last.day)} بكمية {ltr(last.qty)}{supplier}{more}؛ "
                "التنفيذ غير مؤكد ولم يُخصم من الحاجة"]

    def refresh_create(self, *_args):
        if self.create_btn is not None:
            self.create_btn.setEnabled(bool(self.model.selected_lines()) and self.saved is None and not self.stale)
        self.approve_btn.setEnabled(bool(self.model.suggested_changes()) and not self.stale)
        self.refresh_compare()

    def confirm(self, text, yes_text="اعتماد") -> bool:
        dialog = Confirm("قائمة الشراء المقترحة", text, self, yes_text=yes_text)
        try:
            return dialog.exec() == Confirm.DialogCode.Accepted
        finally:
            dialog.deleteLater()

    def approve_minimums(self):
        """Set only `min_qty` of the selected visible rows to the suggested minimum, after a preview."""
        self.editor.finish()
        changes = self.model.suggested_changes()
        if self.stale or not self.check_current() or not changes or not self.can_approve:
            return
        too_big = [name for _i, name, _old, new in changes if new > items.MAX_MIN_QTY]
        if too_big:                  # never lower a suggestion silently to the card's limit
            self.notice.show_message(f"الحد المقترح يتجاوز الأقصى {ltr(items.MAX_MIN_QTY)} للأصناف: "
                                     + "؛ ".join(too_big) + "؛ عدّله من بطاقة الصنف ولم يُعتمد شيء")
            return
        body = "\n".join(f"• {name}: {ltr(old)} ← {ltr(new)}" for _i, name, old, new in changes)
        if not self.confirm(f"سيُعدَّل حد الطلب فقط للأصناف التالية ({ltr(len(changes))} صنف):\n{body}\n\n"
                            f"{self.freshness}.\nلن يتغير شيء آخر في بطاقة الصنف ولا في الرصيد أو الأسعار."):
            return
        try:
            reorder_list.approve_minimums(self.session.con, self.session.user,
                                          [(item_id, old, new) for item_id, _n, old, new in changes],
                                          settings=self.settings)
        except reorder_list.StaleListError as error:        # nothing was written: refresh, then say why
            refused = str(error)
            if self.reload_keep_edits(failure_prefix=f"{refused}، وتعذر تحديث القائمة"):
                self.notice.show_message(f"{refused}؛ حُدِّثت القائمة ولم يُحفظ شيء", "warn")
            return
        except (reorder_list.MinimumChangeError, DatabaseFailure) as error:
            self.notice.show_message(str(error))
            return
        done = f"تم اعتماد حد الطلب لـ {ltr(len(changes))} صنف"
        if not self.reload_keep_edits(failure_prefix=f"{done}، لكن تعذر تحديث القائمة"):
            return                       # the stale notice already carries the real reason
        parked = self.notice.text()
        self.notice.show_message(" ".join(part for part in (done + ".", parked) if part), "warn" if parked else "success")

    def refresh_compare(self, *_args):
        index = self.view.currentIndex()
        row = self.model.rows[index.row()] if index.isValid() and index.row() < len(self.model.rows) else None
        self.compare_btn.setEnabled(bool(row and row[R_SOURCE].offers) and not self.stale)
        self.basket_btn.setEnabled(bool(self.basket()) and not self.stale)

    def basket(self):
        """The ticked, visible lines that have a quantity: (item id, name, quantity, source row)."""
        return [(r[0], r[R_ITEM], r[R_QTY], r[R_SOURCE]) for r in self.model.rows
                if r[0] in self.model.checked_ids and r[R_QTY] and r[0] not in self.model.hidden_ids]

    @staticmethod
    def stockouts(sources):
        """Days until each item runs out; None where no trusted speed says, which is never read as a date."""
        return {s.item_id: s.stockout_days for s in sources}

    def compare_offers(self):
        """Open the existing advisory comparison for the selected item at this list's reference date.

        It is advisory only: no approval, reservation, invoice or ledger effect, and the quantity is editable there.
        """
        self.editor.finish()
        index = self.view.currentIndex()
        if not index.isValid() or not self.check_current() or not self.offers_visible:
            return
        row = self.model.rows[index.row()]
        found = self.eligible_offers([row[0]], "لهذا الصنف")
        if not found:
            return
        from morv.ui.rfq_decision import DecisionDialog
        dialog = DecisionDialog(self.session, found, self, advisory=True, reference_date=self.end,
                                item=dict(id=row[0], name=row[R_ITEM], qty=row[R_QTY] or None),
                                stockout_days=self.stockouts([row[R_SOURCE]]))
        try:
            dialog.exec()
        finally:
            dialog.deleteLater()

    def eligible_offers(self, item_ids, subject):
        """Offers fit for the advisory comparison at the list's date; excluded ones are named with the reason."""
        try:
            found, excluded = supplier_offers.comparison_offers(self.session.con, self.session.user, item_ids,
                                                                today=self.end)
        except (ValueError, DatabaseFailure) as error:
            self.notice.show_message(str(error))
            return []
        if excluded:
            self.notice.show_message("استُبعد من المقارنة: " + "؛ ".join(
                f"{e.supplier} (عرض {ltr(e.offer_id)}) — {e.reason}" for e in excluded), "warn")
        if not found:
            if not excluded:
                self.notice.show_message(f"لا توجد عروض سارية {subject} في تاريخ المرجع")
            return []
        return found

    def compare_basket(self):
        """Compare every ticked line as one basket in the existing advisory engine; nothing is written."""
        self.editor.finish()
        if not self.check_current() or not self.offers_visible:
            return
        lines = self.basket()
        if not lines:
            return
        found = self.eligible_offers([i for i, *_rest in lines], "لأصناف السلة")
        if not found:
            return
        from morv.ui.rfq_decision import DecisionDialog
        dialog = DecisionDialog(self.session, found, self, advisory=True, reference_date=self.end,
                                basket=[dict(id=i, name=n, qty=q) for i, n, q, _s in lines],
                                stockout_days=self.stockouts([s for *_x, s in lines]))
        try:
            dialog.exec()
        finally:
            dialog.deleteLater()

    def edit_supply(self):
        self.editor.finish()
        index = self.view.currentIndex()
        row = self.model.rows[index.row()] if index.isValid() else None
        dialog = SupplyDialog(self.session, (row[0], row[R_ITEM]) if row else None, self)
        try:
            changed = dialog.exec() == SupplyDialog.DialogCode.Accepted
        finally:
            dialog.deleteLater()
        if changed:
            self.reload_keep_edits()

    def create_request(self):
        """Hand the confirmed lines to the central request dialog; a cancel returns here with the edits kept."""
        self.editor.finish()
        if self._creating or self.saved is not None or not self.can_create:
            return
        if self.stale:
            self.notice.show_message("القائمة غير محدّثة؛ حدّثها قبل إنشاء الطلب")
            return
        if not self.check_current() or not self.can_create:
            return
        lines = self.model.selected_lines()
        if not lines:
            self.notice.show_message("حدد صنفًا واحدًا على الأقل بكمية مطلوبة")
            return
        if not self.confirm_items_available(lines):
            return
        self._creating = True
        try:
            note = (f"من قائمة الشراء المقترحة: بيع {self.days} يومًا وتغطية {self.cover_days} يومًا"
                    + (f"؛ المخزون محسوب عند {self.computed_at}" if self.computed_at else ""))
            dialog = PurchaseRequestDialog(self.session, parent=self, preset=Preset(
                lines, note, tuple((i, self.model_name(i)) for i, _q in lines)))
            opened_with = {row[0]: row[5] for row in dialog.model.rows}
            try:
                if dialog.exec() == PurchaseRequestDialog.DialogCode.Accepted:
                    self.saved = dialog.saved
                else:
                    self._take_back(dialog, {i for i, _q in lines}, opened_with)
            finally:
                dialog.deleteLater()
        finally:
            self._creating = False
        if self.saved is not None:
            self.accept()

    def confirm_items_available(self, lines) -> bool:
        """Every chosen item must still exist and be active; the affected ones are named, never skipped.

        The list is refreshed (their edits are parked, not lost) and the user reviews the selection again.
        """
        try:
            gone = [(i, name) for i, name in ((i, self.model_name(i)) for i, _q in lines)
                    if not requests.needs(self.session.con, self.session.user, i)]
        except (requests.RequestError, DatabaseFailure) as error:
            self.notice.show_message(f"تعذر التحقق من الأصناف المختارة: {error}")
            return False
        if not gone:
            return True
        names = "؛ ".join(name for _i, name in gone)
        refreshed = self.reload_keep_edits()
        reason = "" if refreshed else f" تعذر تحديث القائمة: {self.last_error}."
        self.notice.show_message(f"لم يعد متاحًا للطلب (غير موجود أو غير نشط): {names}. "
                                 f"راجع الاختيار ثم أنشئ الطلب من جديد.{reason}", "warn")
        return False

    def model_name(self, item_id) -> str:
        return next((r[R_ITEM] for r in self.model.rows if r[0] == item_id), str(item_id))

    def _take_back(self, dialog, preset_ids, opened_with):
        """After a cancel, the request dialog's quantities and ticks return to the list, each on its own.

        A typed quantity is kept even on an unticked row or a row that had none; an item removed there is unticked.
        The dialog's other shortage rows return only a quantity the user really changed there; ticks stay as they were.
        """
        taken = {row[0]: row[5] for row in dialog.model.rows}
        for position, row in enumerate(self.model.rows):
            item = row[0]
            if item in self.model.hidden_ids:
                continue
            if item not in preset_ids:
                if taken.get(item) and taken[item] != opened_with.get(item) and taken[item] != row[R_QTY]:
                    self.model.rows[position] = (*row[:R_QTY], taken[item], *row[R_QTY + 1:])
                    self.model.edited_ids.add(item)
                continue
            if item in taken and taken[item] and taken[item] != row[R_QTY]:
                self.model.rows[position] = (*row[:R_QTY], taken[item], *row[R_QTY + 1:])
                self.model.edited_ids.add(item)
            ticked = item in taken and item in dialog.model.checked_ids
            if ticked and self.model.rows[position][R_QTY]:
                self.model.checked_ids.add(item)
            else:
                self.model.checked_ids.discard(item)
        if self.model.rows:
            self.model.dataChanged.emit(self.model.index(0, 0),
                                        self.model.index(len(self.model.rows) - 1, self.model.columnCount() - 1))
        self.refresh_create()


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
