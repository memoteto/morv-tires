"""Review posted installment receipts and use authorized print or communication actions."""
from PySide6.QtCore import Qt
from PySide6.QtGui import QBrush, QColor
from PySide6.QtWidgets import QTabBar

from morv.core.money import fmt
from morv.core.text import ltr
from morv.infra import installment_view, shop
from morv.infra.db.connection import read_snapshot
from morv.ui import print_doc, printing, theme
from morv.infra.email_documents import Ref
from morv.ui.document_table import PagedDocumentTableDialog
from morv.ui.table_model import TupleModel
from morv.ui.widgets import icon_button, muted


class _StatementModel(TupleModel):
    def data(self, index, role=Qt.ItemDataRole.DisplayRole):
        if index.isValid() and index.column() == 5 and role == Qt.ItemDataRole.ForegroundRole:
            key = {"ok": "success", "danger": "danger", "warn": "warn"}.get(self.rows[index.row()].tone)
            if key:
                return QBrush(QColor(theme.current_colors()[key]))
        return super().data(index, role)


class InstallmentReceiptsDialog(PagedDocumentTableDialog):
    def __init__(self, session, contract_id, parent=None):
        super().__init__("كشف حساب العقد", parent)
        self.session, self.contract_id, self.offset = session, contract_id, 0
        view = installment_view.collection_view(session.con, contract_id)
        self.body.addWidget(muted(f"{view.customer_name} · {ltr(view.number)}"))
        self.tabs = QTabBar()
        self.tabs.addTab("الأقساط وحالة السداد")
        self.tabs.addTab("التحصيلات")
        self.tabs.setExpanding(False)
        self.tabs.setCurrentIndex(1)
        self.body.addWidget(self.tabs)
        self.count = muted("")
        self.body.addWidget(self.count)
        metrics = self.add_document_metrics((
            ("إجمالي الأقساط", ltr(fmt(sum(r.amount for r in view.rows)))),
            ("المحصّل", ltr(fmt(view.paid_total))),
            ("المتبقي", ltr(fmt(view.remaining_total))),
        ))
        metrics["إجمالي الأقساط"].setToolTip("إجمالي الأقساط بعد التسويات والمرتجعات")
        self.model = TupleModel([
            ("رقم الإيصال", lambda doc: ltr(doc.number)), ("التاريخ والوقت", self.receipt_date),
            ("المبلغ المحصّل", lambda doc: ltr(fmt(doc.amount))),
            ("طريقة الدفع", lambda doc: installment_view.METHOD_LABELS[doc.method]),
        ])
        self.view = self.read_only_table(self.model, self.body, {0: 2, 1: 2, 2: 2, 3: 1},
                                         multiline_rows=True)
        self.statement_model = _StatementModel([
            ("القسط", lambda row: ltr(str(row.no))),
            ("الاستحقاق", lambda row: ltr(row.due_date)),
            ("المبلغ", lambda row: ltr(fmt(row.amount))),
            ("المسدّد", lambda row: ltr(fmt(row.paid))),
            ("المتبقي", lambda row: ltr(fmt(row.remaining))),
            ("الحالة", lambda row: row.status),
        ])
        self.statement_model.reset_rows(view.rows)
        self.statement_view = self.read_only_table(self.statement_model, self.body,
                                                   {0: 1, 1: 2, 2: 2, 3: 2, 4: 2, 5: 2})
        self.statement_button = icon_button("طباعة كشف الحساب", "fa6-print")
        self.statement_button.clicked.connect(self.print_statement)
        self.print_button = icon_button("معاينة الإيصال", "fa6-print")
        self.print_button.clicked.connect(self.print_selected)
        self.add_page_footer(self.print_button, extra_actions=(self.statement_button,), compact=True)
        self.tabs.currentChanged.connect(self.change_tab)
        self.reload()
        self.change_tab(self.tabs.currentIndex())

    @staticmethod
    def receipt_date(doc):
        day = ltr(doc.day)
        if not doc.at:
            return day
        if doc.at[:10] == doc.day:
            return day + " " + ltr(doc.at[11:])
        return day + "\n" + "سُجل: " + ltr(doc.at)

    def change_tab(self, index):
        receipts = index == 1
        for widget in (self.view, self.print_button):
            widget.setVisible(receipts)
        self.statement_view.setVisible(not receipts)
        self.statement_button.setVisible(not receipts)
        multiple = receipts and (self.offset > 0 or self.next.isEnabled())
        self.previous.setVisible(multiple)
        self.next.setVisible(multiple)
        self.count.setVisible(receipts and (multiple or not self.model.rows))
        if self.isVisible():
            active = self.view if receipts else self.statement_view
            active.columns.reflow()
            self._fit_history_content()

    def print_statement(self):
        def load():
            with read_snapshot(self.session.con):
                if not self.session.can_read("installments.manage"):
                    raise ValueError("لا تملك صلاحية الاطلاع على العقد")
                view = installment_view.collection_view(self.session.con, self.contract_id)
                return printing.installment_statement_document(view), print_doc.a4_identity(shop.load(self.session.con))

        printing.open_reviewed_document(self, self.session, load)

    def update_selection(self, *_args):
        self.print_button.setEnabled(self.selected() is not None and self.session.can_read("installments.manage"))

    def print_selected(self):
        record = self.selected()
        if record is None or self.tabs.currentIndex() != 1:
            return

        def load():
            with read_snapshot(self.session.con):
                try:
                    fresh = installment_view.payment_receipt(self.session.con, self.session.user, record.id)
                except installment_view.ReceiptError as error:
                    raise ValueError(str(error)) from error
                return printing.receipt_document(fresh), print_doc.receipt_identity(shop.load(self.session.con))

        printing.open_reviewed_document(self, self.session, load,
            email_ref=Ref(record.kind, record.id), whatsapp_ref=(record.kind, record.id, record.customer_id))

    def reload(self):
        self.view.clearSelection()
        self.model.reset_rows([])
        self.notice.show_message("")
        try:
            records = installment_view.payment_receipts(
                self.session.con, self.session.user, self.contract_id, offset=self.offset)
        except installment_view.ReceiptError as error:
            self.notice.show_message(str(error))
            records = ()
        self.set_page_records(records, "لا توجد إيصالات متاحة")
        self.count.setVisible(self.tabs.currentIndex() == 1 and
                              (self.offset > 0 or self.next.isEnabled() or not records))
