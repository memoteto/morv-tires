"""Opening balances screen: line builder with review and balance check, status tab, reversal."""
import uuid
from datetime import date

from PySide6.QtWidgets import (QComboBox, QDialog, QLabel, QLineEdit,
                               QVBoxLayout, QWidget)

from morv.core.money import MoneyError, fmt, parse_money
from morv.core.text import ltr
from morv.infra import internal_documents, ledger, opening_balances
from morv.infra.opening_balances import OpeningError, OpeningLine
from morv.ui.adaptive_layout import AdaptiveCards, AdaptiveFields
from morv.ui.document_table import DocumentDraftDialog
from morv.ui.modal import Modal
from morv.ui.tokens import LAYOUT
from morv.ui.widgets import (int_edit, whole_number, DateEdit, Notice, action_row, card, danger_button, field, icon_button, ltr_edit, muted,
                             primary_button, section_card)

TYPES = [("account", "نقدية أو بنك أو أصل أو التزام"), ("customer", "رصيد عميل"), ("supplier", "رصيد مورد"),
         ("partner_capital", "رأس مال شريك"), ("partner_current", "جاري شريك (الموجب له، والسالب عليه)"),
         ("retained", "أرباح مرحّلة"), ("inventory", "مخزون (دفعة بتكلفتها وDOT)")]
SIDE_TEXT = {"asset": "أصل", "liability": "التزام", "equity": "حقوق ملكية"}


class OpeningBalancesDialog(DocumentDraftDialog):
    def __init__(self, session, parent=None):
        super().__init__("الأرصدة الافتتاحية", parent)
        self.session, self.saved, self.previewed = session, None, False
        self._key = uuid.uuid4().hex
        self.lines: list[OpeningLine] = []
        self._draft_rows = []
        self._added_entry = None
        self.form.addWidget(muted("الأصول − الالتزامات = حقوق الملكية"))
        self.kind = QComboBox()
        for key, label in TYPES:
            self.kind.addItem(label, key)
        self.target = QComboBox()
        self.amount = ltr_edit("0.00")
        self.qty = int_edit("الكمية للمخزون")
        self.unit_cost = ltr_edit("تكلفة الوحدة للمخزون")
        self.dot = ltr_edit("DOT مثل 2024")
        self.date = DateEdit()
        self.date.setText(date.today().isoformat())
        self.note = QLineEdit()
        self.note.setPlaceholderText("ملاحظة (اختياري)")
        self.draft_fields([("تاريخ بدء التشغيل *", self.date), ("ملاحظة", self.note)])
        self.line_fields = self.draft_fields([
            ("النوع *", self.kind), ("الحساب أو الطرف", self.target), ("المبلغ", self.amount)])
        self.target_field = self.target.parentWidget()
        self.amount_field = self.amount.parentWidget()
        self.stock_fields = self.draft_fields([
            ("الكمية", self.qty), ("تكلفة الوحدة", self.unit_cost), ("DOT", self.dot)])
        self.finish_line_entry()
        self.add_draft_table([
            ("النوع", lambda r: r[0]), ("الحساب أو الطرف", lambda r: r[1]),
            ("التفاصيل", lambda r: r[2]), ("المبلغ", lambda r: r[3]),
        ])
        self.add_totals(["الأصول", "الالتزامات", "حقوق الملكية", "الفرق"])
        self.kind.currentIndexChanged.connect(self._fill_targets)
        for editor in (self.amount, self.qty, self.unit_cost, self.dot):
            editor.textChanged.connect(self._entry_edited)
        for combo in (self.kind, self.target):
            combo.currentIndexChanged.connect(self._entry_edited)
        self.undo_button = icon_button("حذف آخر سطر", "fa6-trash-can")
        self.undo_button.clicked.connect(self.remove_last)
        self.line_actions.addWidget(self.undo_button)
        self.line_actions.addStretch(1)
        self.post_btn = self.add_footer("اعتماد الأرصدة", self.save)
        self.post_btn.setEnabled(False)
        self.date.textChanged.connect(self._invalidate)
        self.note.textChanged.connect(self._invalidate)
        self._fill_targets()

    def _fill_targets(self) -> None:
        kind = self.kind.currentData()
        self.target.clear()
        for key, label in opening_balances.choices(self.session.con, kind):
            self.target.addItem(label, key)
        self.target_field.setVisible(kind != "retained")
        self.amount_field.setVisible(kind != "inventory")
        self.stock_fields.setVisible(kind == "inventory")

    def _invalidate(self) -> None:
        self.previewed = False
        self.post_btn.setEnabled(False)
        self.totals.hide()
        self.line_model.reset_rows(self._draft_rows)
        self.columns.schedule()
        self.summary.setText(f"أسطر الأرصدة: {len(self.lines)}" if self.lines else "لم تُضف أسطر بعد.")

    def _entry(self) -> tuple:
        """What the entry fields hold now: kind, target and the value fields that apply to the kind."""
        kind = self.kind.currentData()
        editors = (self.qty, self.unit_cost, self.dot) if kind == "inventory" else (self.amount,)
        return kind, self.target.currentData(), *(editor.text().strip() for editor in editors)

    def add_line(self) -> None:
        kind, key = self.kind.currentData(), self.target.currentData()
        if key is None and kind != "retained":
            self.notice.show_message("اختر الحساب أو الطرف")
            return
        for editor in (self.amount, self.qty, self.unit_cost):
            editor.parentWidget().set_error("")
        try:
            if kind == "inventory":
                try:
                    qty = whole_number(self.qty.text())
                except ValueError:
                    self.field_error(self.qty, "الكمية عدد صحيح")
                    return
                line = OpeningLine("inventory", item_id=key, qty=qty,
                                   unit_cost=parse_money(self.unit_cost.text()), dot=self.dot.text().strip() or None)
            else:
                amount = parse_money(self.amount.text())
                line = OpeningLine(kind, amount, account=key if kind == "account" else None,
                                   partner_id=key if kind.startswith("partner") else None,
                                   customer_id=key if kind == "customer" else None,
                                   supplier_id=key if kind == "supplier" else None)
        except MoneyError as e:
            self.field_error(self.unit_cost if kind == "inventory" else self.amount, str(e))
            return
        self.lines.append(line)
        self._added_entry = self._entry()
        amount = line.qty * line.unit_cost if kind == "inventory" else line.amount
        detail = (f"{line.qty} × {fmt(line.unit_cost)} · DOT {line.dot or '—'}"
                  if kind == "inventory" else "—")
        self._draft_rows.append((
            self.kind.currentText(), self.target.currentText() if key is not None else "أرباح مرحّلة",
            detail, ltr(fmt(amount)),
        ))
        self._invalidate()

    def remove_last(self) -> None:
        if self.lines:
            self.lines.pop()
            self._draft_rows.pop()
            self._invalidate()

    def _refuse_unadded_line(self) -> bool:
        """A line typed but never added would be left out of the review or the posting: stop and say so."""
        entry = self._entry()
        if not (self.lines and any(entry[2:]) and entry != self._added_entry):
            return False
        self._invalidate()
        self.notice.show_message("في الحقول سطر مكتوب لم يُضف إلى الأرصدة؛ اضغط «إضافة السطر» لتضمينه "
                                 "أو امسح قيمته ثم عاين")
        return True

    def _entry_edited(self, *_args) -> None:
        if self.previewed:
            self._invalidate()

    def review(self) -> None:
        if self._refuse_unadded_line():
            return
        if not self.lines:
            self.add_line()
        if not self.lines:
            return
        self._invalidate()
        try:
            view = opening_balances.preview(self.session.con, self.session.user, self.lines)
        except (OpeningError, ledger.LedgerError) as e:
            self.notice.show_message(str(e))
            return
        self.line_model.reset_rows([
            (SIDE_TEXT[p.side], row[1], row[2], ltr(fmt(p.line.amount)))
            for p, row in zip(view.planned, self._draft_rows, strict=True)
        ])
        self.columns.schedule()
        for label, amount in zip(self.total_labels,
                                 (view.assets, view.liabilities, view.equity, view.difference), strict=True):
            label.setText(ltr(fmt(amount)))
        self.totals.show()
        self.summary.setText("غير متوازن: راجع الفرق" if view.difference else "متوازن — جاهز للاعتماد")
        self.previewed = not view.difference
        self.post_btn.setEnabled(self.previewed)

    def save(self) -> None:
        if self._refuse_unadded_line():
            return
        if not self.previewed:
            self.notice.show_message("عاين القيود وتأكد من التوازن أولًا")
            return
        try:
            self.saved = opening_balances.post_opening(
                self.session.con, self.session.user, request_key=self._key, opening_date=self.date.text().strip(),
                lines=self.lines, note=self.note.text())
        except (OpeningError, ledger.LedgerError) as e:
            self.notice.show_message(str(e))
            return
        self.accept()


class ReverseOpeningDialog(Modal):
    def __init__(self, session, opening_id: int, parent=None):
        super().__init__("عكس الأرصدة الافتتاحية", parent, size="small")
        self.session, self.opening_id, self.saved = session, opening_id, None
        self._key = uuid.uuid4().hex
        self.body.addWidget(muted("يُسجَّل مستند عكسي، ولا يُقبل إلا قبل بدء أي مستند آخر."))
        self.reason = QLineEdit()
        self.reason.setPlaceholderText("اكتب السبب")
        self.body.addWidget(field("سبب العكس *", self.reason))
        self.add_footer("عكس الأرصدة", self.save)

    def save(self) -> None:
        try:
            self.saved = opening_balances.reverse_opening(
                self.session.con, self.session.user, request_key=self._key, opening_id=self.opening_id,
                reason=self.reason.text())
        except (OpeningError, ledger.LedgerError) as e:
            self.notice.show_message(str(e))
            return
        self.accept()


class OpeningTab(QWidget):
    """Settings tab: whether an opening is live, and the buttons to enter or reverse it."""

    def __init__(self, session):
        super().__init__()
        self.session = session
        lay = QVBoxLayout(self)
        lay.setContentsMargins(0, 0, 0, 0)
        lay.setSpacing(LAYOUT["pane_gap"])
        status_card, inner = card("حالة الأرصدة الافتتاحية")
        self.status = QLabel()
        self.status.setWordWrap(True)
        self.status.setObjectName("cardTitle")
        inner.addWidget(self.status)
        self.document_labels = [QLabel("—") for _ in range(3)]
        self.document_fields = AdaptiveFields([
            field(title, label) for title, label in zip(
                ("رقم المستند", "تاريخ بدء التشغيل", "عدد الأسطر"), self.document_labels, strict=True)
        ])
        inner.addWidget(self.document_fields)
        self.document_btn = icon_button("مستند الأرصدة الافتتاحية", "fa6-eye")
        self.document_btn.clicked.connect(self.open_document)
        inner.addLayout(action_row(self.document_btn))
        lay.addWidget(status_card)
        entry, body, _ = section_card("إدخال الأرصدة", "cash")
        body.addWidget(muted("تسجيل الأصول والالتزامات وحقوق الملكية عند بدء التشغيل."))
        self.enter_btn = primary_button("إدخال الأرصدة الافتتاحية", "plus")
        self.enter_btn.clicked.connect(self.enter)
        body.addStretch(1)
        body.addLayout(action_row(self.enter_btn))
        reverse, body, _ = section_card("عكس الأرصدة", "reports")
        body.addWidget(muted("يُسمح بالعكس قبل وجود مستندات أخرى فقط."))
        self.reverse_btn = danger_button("عكس الأرصدة الافتتاحية")
        self.reverse_btn.clicked.connect(self.reverse)
        body.addStretch(1)
        body.addLayout(action_row(self.reverse_btn))
        self.actions = AdaptiveCards([entry, reverse], minimum_width=LAYOUT["settings_card_min"])
        lay.addWidget(self.actions, 1)
        note, inner = card()
        inner.addWidget(muted("الأصول − الالتزامات = حقوق الملكية"))
        lay.addWidget(note)
        self.notice = Notice()
        lay.addWidget(self.notice)
        self.refresh()

    def refresh(self) -> None:
        live = opening_balances.current(self.session.con)
        self.live_id = live[0] if live else None
        self.status.setText("مستند ساري" if live else "لم تُدخل أرصدة افتتاحية بعد.")
        self.document_fields.setVisible(live is not None)
        self.document_btn.setVisible(live is not None and self.session.can_read("opening.post")
                                     and self.session.can_read("items.cost_view"))
        for label, value in zip(self.document_labels, live[1:] if live else ("—", "—", "—"), strict=True):
            label.setText(ltr(str(value)))
        self.enter_btn.setEnabled(live is None)
        self.reverse_btn.setEnabled(live is not None)

    def open_document(self) -> None:
        from morv.infra import shop
        from morv.infra.db.connection import read_snapshot
        from morv.ui import print_doc, printing

        identity = self.live_id
        if identity is None:
            return

        def load():
            with read_snapshot(self.session.con):
                table = internal_documents.opening_voucher(self.session.con, self.session.user, identity)
                return table, print_doc.a4_identity(shop.load(self.session.con))

        from morv.infra.email_documents import Ref

        printing.open_reviewed_document(self, self.session, load, email_ref=Ref("opening_internal", identity))

    def enter(self) -> None:
        if OpeningBalancesDialog(self.session, self).exec() == QDialog.DialogCode.Accepted:
            self.refresh()

    def reverse(self) -> None:
        if self.live_id is not None and ReverseOpeningDialog(self.session, self.live_id, self).exec() \
                == QDialog.DialogCode.Accepted:
            self.refresh()
