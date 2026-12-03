"""RFQ comparison and approval dialog: best complete offer, bounded suggestion and manual quantities."""
from dataclasses import dataclass
from datetime import date
import uuid

from PySide6.QtCore import QAbstractTableModel, Qt
from PySide6.QtWidgets import QHBoxLayout, QLineEdit, QPushButton

from morv.core.money import fmt
from morv.core.rfq import RfqError
from morv.core.rfq_compare import Pick, build_plan, compare_offers, line_issues, offer_issues, search
from morv.core.text import ltr
from morv.infra import rfq, rfq_awards
from morv.infra.rfq_pricing import price_basket
from morv.ui.document_table import DocumentEditor, DocumentTableDialog
from morv.ui.table_model import TupleModel
from morv.ui.widgets import field, icon_button, muted, space_button_icon
from morv.ui.workers import run_async

METHOD_LABELS = {"best_complete": "أفضل عرض كامل", "suggestion": "اقتراح توزيع", "manual": "اختيار يدوي"}


@dataclass(frozen=True)
class Row:
    offer_index: int
    line_index: int
    supplier: str
    item: str
    available: int
    price: int | None
    note: str
    blocked: bool


class CompareModel(QAbstractTableModel):
    SUPPLIER, ITEM, AVAILABLE, PRICE, QTY, NOTE = range(6)
    HEADERS = ("المورد", "الصنف", "المتاح", "سعر الوحدة", "الكمية المعتمدة", "ملاحظات")

    def __init__(self, rows, parent=None):
        super().__init__(parent)
        self.rows = tuple(rows)
        self.quantities = [0] * len(self.rows)

    def rowCount(self, parent=None):
        return 0 if parent is not None and parent.isValid() else len(self.rows)

    def columnCount(self, parent=None):
        return 0 if parent is not None and parent.isValid() else len(self.HEADERS)

    def headerData(self, section, orientation, role=Qt.ItemDataRole.DisplayRole):
        if orientation == Qt.Orientation.Horizontal and role == Qt.ItemDataRole.DisplayRole:
            return self.HEADERS[section]
        return None

    def data(self, index, role=Qt.ItemDataRole.DisplayRole):
        if not index.isValid():
            return None
        row, col = self.rows[index.row()], index.column()
        qty = self.quantities[index.row()]
        if role == Qt.ItemDataRole.EditRole:
            return qty if col == self.QTY else None
        if role == Qt.ItemDataRole.TextAlignmentRole and col in (self.AVAILABLE, self.PRICE, self.QTY):
            return int(Qt.AlignmentFlag.AlignCenter)
        if role == Qt.ItemDataRole.ToolTipRole:
            return row.note or None
        if role != Qt.ItemDataRole.DisplayRole:
            return None
        return (row.supplier, row.item, ltr(str(row.available)), ltr(fmt(row.price)) if row.price else "—",
                ltr(str(qty)), row.note)[col]

    def flags(self, index):
        flags = Qt.ItemFlag.ItemIsEnabled | Qt.ItemFlag.ItemIsSelectable
        if index.isValid() and index.column() == self.QTY:
            row = self.rows[index.row()]
            if not row.blocked and row.available > 0:
                flags |= Qt.ItemFlag.ItemIsEditable
        return flags

    def setData(self, index, value, role=Qt.ItemDataRole.EditRole):
        if role != Qt.ItemDataRole.EditRole or not self.flags(index) & Qt.ItemFlag.ItemIsEditable:
            return False
        if type(value) is not int or not 0 <= value <= self.rows[index.row()].available:
            return False
        self.quantities[index.row()] = value
        self.dataChanged.emit(index, index, [])
        return True

    def load(self, picks):
        wanted = {(p.offer_index, p.line_index): p.qty for p in picks}
        self.quantities = [wanted.get((r.offer_index, r.line_index), 0) for r in self.rows]
        if self.rows:
            self.dataChanged.emit(self.index(0, self.QTY), self.index(len(self.rows) - 1, self.QTY), [])

    def picks(self):
        return [Pick(r.offer_index, r.line_index, q) for r, q in zip(self.rows, self.quantities, strict=True) if q]


class QuantityEditor(DocumentEditor):
    def createEditor(self, parent, option, index):
        self.active_editor = self.quantity_editor(parent, index.model().rows[index.row()].available)
        return self.active_editor

    def setEditorData(self, editor, index):
        editor.setValue(index.data(Qt.ItemDataRole.EditRole))

    def setModelData(self, editor, model, index):
        editor.interpretText()
        model.setData(index, editor.value())


class ComparisonActions:
    def _rows(self):
        rows = []
        for oi, offer in enumerate(self.data["offers"]):
            blocked = [i.reason for i in offer_issues(offer, self.today) if i.hard]
            for li, line in enumerate(offer.lines):
                need = self.needs.get(line.request_line_id)
                issues = line_issues(need, line, offer.terms) if need else []
                notes = [i.reason for i in issues]
                hard = bool(blocked) or any(i.hard for i in issues)
                item = self.names.get(line.request_line_id, "")
                if need and line.offered_item_id != need.item_id:
                    item += " — بديل"
                rows.append(Row(oi, li, offer.name, item, line.available_qty, line.unit_price,
                                " · ".join(blocked + notes), hard))
        return rows

    def _busy(self, on, text=""):
        self._cancel = False
        for button in (self.best_button, self.suggest_button, self.clear_button, self.approve_button):
            button.setEnabled(False)
        self.stop_button.setVisible(on)
        if on:
            self.note.setText(text)

    def _stop(self):
        self._cancel = True

    def _edited(self, *_):
        self.method = "manual"
        self._recompute()

    def _set_plan(self, picks, method, status="—"):
        self.model.dataChanged.disconnect(self._edited)
        self.model.load(picks)
        self.model.dataChanged.connect(self._edited)
        self.method = method
        self._recompute(status)

    def _recompute(self, status="—"):
        picks = self.model.picks()
        self.plan, self.error = None, ""
        if picks:
            try:
                self.plan = build_plan(self.data["needs"], self.data["offers"], picks, price_basket, self.today)
            except RfqError as error:
                self.error = str(error)
        plan = self.plan
        self.metrics["التكلفة الاقتصادية"].setText(ltr(fmt(plan.economic)) if plan else "—")
        self.metrics["المستحق"].setText(ltr(fmt(plan.payable)) if plan else "—")
        missing = sum(q for _, q in plan.shortfalls) if plan else 0
        self.metrics["التغطية"].setText("—" if not plan else "كاملة" if plan.complete else f"ناقص {missing} وحدة")
        self.metrics["حالة البحث"].setText(status if self.method != "manual" else METHOD_LABELS["manual"])
        lines = [self.error] if self.error else (list(plan.warnings) if plan else [])
        self.note.setText("\n".join(lines))
        self.approve_button.setEnabled(bool(plan) and self.session.can("purchases.rfq.approve"))
        self.clear_button.setEnabled(True)
        for button in (self.best_button, self.suggest_button):
            button.setEnabled(any(not r.blocked for r in self.model.rows))

    def run_best(self):
        self._busy(True, "جارٍ مقارنة العروض…")
        offers, needs, today = self.data["offers"], self.data["needs"], self.today
        run_async(lambda _con: compare_offers(needs, offers, price_basket, today,
                                              cancelled=lambda: self._cancel), self._best_done, self, self.session.con)

    def _best_done(self, ranked, error):
        self._busy(False)
        complete = [r for r in ranked or [] if r.plan and r.plan.complete]
        if error or not complete:
            self._set_plan([], "manual")
            self.note.setText(error or "لا يوجد عرض كامل صالح؛ جرّب الاقتراح أو الاختيار اليدوي.\n" + "\n".join(
                f"{self.data['offers'][r.offer_index].name}: {' · '.join(r.reasons)}" for r in ranked or [] if r.reasons))
            return
        best = complete[0]
        self._set_plan(best.plan.picks, "best_complete", "أفضل عرض كامل")
        ranking = " · ".join(f"{self.data['offers'][r.offer_index].name} {fmt(r.plan.economic)}" for r in complete)
        self.note.setText(f"الترتيب بالتكلفة الاقتصادية: {ranking}\n" + self.note.text())

    def run_suggestion(self):
        self._busy(True, "جارٍ البحث عن توزيع أرخص…")
        offers, needs, today = self.data["offers"], self.data["needs"], self.today
        run_async(lambda _con: search(needs, offers, price_basket, today, cancelled=lambda: self._cancel),
                  self._suggest_done, self, self.session.con)

    def _suggest_done(self, found, error):
        self._busy(False)
        if error or found is None or found.plan is None:
            self._set_plan([], "manual")
            self.note.setText(error or "لا يوجد توزيع كامل ممكن بين العروض الصالحة.")
            return
        status = "أمثل — فُحصت كل التوزيعات" if found.proven else f"أفضل ما عُثر عليه — غير مثبت ({found.examined} حالة)"
        self._set_plan(found.plan.picks, "suggestion", status)

    def approve(self):
        self.editor.finish()
        picks = [(self.data["offers"][p.offer_index].line_ids[p.line_index], p.qty) for p in self.model.picks()]
        signature = (self.method, tuple(picks), self.reason.text())
        if self._key is None or self._key[0] != signature:
            self._key = (signature, uuid.uuid4().hex)
        try:
            self.saved = rfq_awards.approve(
                self.session.con, self.session.user, request_id=self.request_id,
                expected_revision=self.data["revision_id"], expected_award=self.data["last_award_id"],
                request_key=self._key[1], method=self.method, picks=picks, reason=self.reason.text(),
                expected_quotes=getattr(self, "expected_quotes", None))
        except ValueError as error:
            self.notice.show_message(str(error))
            return
        self.accept()


class CompareDialog(ComparisonActions, DocumentTableDialog):
    def __init__(self, session, request_id, parent=None):
        super().__init__("مقارنة العروض واعتماد الخطة", parent)
        self.session, self.request_id, self.saved = session, request_id, None
        self.today = date.today().isoformat()
        self.data = rfq_awards.load_inputs(session.con, session.user, request_id)
        names = {ln["id"]: ln["item_snapshot"]["name"]
                 for ln in rfq.get_request(session.con, session.user, request_id)["lines"]}
        self.needs = {n.request_line_id: n for n in self.data["needs"]}
        self.names = names
        self.award = next((a for a in rfq_awards.get_awards(session.con, session.user, request_id) if a["effective"]), None)
        self.method, self.plan, self.error, self._key, self._cancel = "manual", None, "", None, False
        self.metrics = self.add_document_metrics([("التكلفة الاقتصادية", "—"), ("المستحق", "—"),
                                                  ("التغطية", "—"), ("حالة البحث", "—")], columns=4)
        self.note = muted("")
        self.body.addWidget(self.note)
        if self.award:
            self._build_award_view()
        else:
            self._build_compare_view()
        for button in self.findChildren(QPushButton):
            space_button_icon(button)

    # ---- active approval: read-only lines and cancellation ----
    def _build_award_view(self):
        award = self.award
        self.metrics["التكلفة الاقتصادية"].setText(ltr(fmt(award["economic"])))
        self.metrics["المستحق"].setText(ltr(fmt(award["payable"])))
        self.metrics["التغطية"].setText("اعتماد ساري")
        self.metrics["حالة البحث"].setText(METHOD_LABELS[award["method"]])
        self.note.setText("هذا الطلب معتمد: لا مقارنة جديدة قبل إلغاء الاعتماد الساري. "
                          + (f"السبب: {award['reason']}" if award["reason"] else ""))
        model = TupleModel([("المورد", lambda r: r["supplier"]),
                            ("الصنف", lambda r: self.names.get(r["request_line_id"], "")),
                            ("المعتمد", lambda r: ltr(str(r["qty"]))), ("الملغى", lambda r: ltr(str(r["cancelled"]))),
                            ("المتبقي", lambda r: ltr(str(r["remaining"]))), ("التكلفة", lambda r: ltr(fmt(r["cost"])))])
        model.reset_rows(award["lines"])
        self.view = self.read_only_table(model, self.body, {0: 3, 1: 4, 2: 1, 3: 1, 4: 1, 5: 2})
        self.reason = QLineEdit()
        self.body.addWidget(field("سبب إلغاء الاعتماد — إلزامي", self.reason))
        self.cancel_button = self.add_footer("إلغاء الاعتماد", self.cancel_award, "إغلاق", danger=True)
        self.cancel_button.setEnabled(self.session.can("purchases.rfq.cancel"))

    def cancel_award(self):
        try:
            rfq_awards.cancel_award(self.session.con, self.session.user, award_id=self.award["id"],
                                    request_key=uuid.uuid4().hex, reason=self.reason.text())
        except ValueError as error:
            self.notice.show_message(str(error))
            return
        self.saved = True
        self.accept()

    # ---- comparison ----
    def _build_compare_view(self):
        toolbar = QHBoxLayout()
        self.best_button = icon_button("أفضل عرض كامل", "check")
        self.suggest_button = icon_button("اقتراح توزيع محدود", "fa6-magnifying-glass")
        self.stop_button = icon_button("إيقاف البحث", "close")
        self.clear_button = icon_button("تصفير", "close")
        self.stop_button.setVisible(False)
        for button in (self.best_button, self.suggest_button, self.stop_button, self.clear_button):
            toolbar.addWidget(button)
        toolbar.addStretch(1)
        self.body.addLayout(toolbar)
        self.model = CompareModel(self._rows())
        self.view = self.add_document_table(self.model, QuantityEditor, stretch_column=CompareModel.ITEM)
        self.reason = QLineEdit()
        self.body.addWidget(field("سبب الاعتماد — إلزامي عند الاختيار اليدوي أو النقص أو التنبيهات", self.reason))
        self.approve_button = self.add_footer("اعتماد الخطة", self.approve, "إغلاق")
        self.approve_button.setEnabled(False)
        self.best_button.clicked.connect(self.run_best)
        self.suggest_button.clicked.connect(self.run_suggestion)
        self.stop_button.clicked.connect(self._stop)
        self.clear_button.clicked.connect(lambda: self._set_plan([], "manual"))
        self.model.dataChanged.connect(self._edited)
        has_offers = any(not r.blocked for r in self.model.rows)
        for button in (self.best_button, self.suggest_button):
            button.setEnabled(has_offers)
        if not self.model.rows:
            self.note.setText("لا توجد عروض مسجلة لهذا الطلب بعد.")
