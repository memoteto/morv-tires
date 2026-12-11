"""Select the ledger period once and reuse the safe statement projection for each channel."""
from datetime import date, datetime

from PySide6.QtWidgets import QDialog, QTabWidget

from morv.core.email_policy import EmailError
from morv.core.whatsapp import WhatsAppError
from morv.infra import (customer_statement, customers, email_documents, shop, statement_document,
                        supplier_statement, suppliers, whatsapp_receipts)
from morv.infra.reports import Table
from morv.infra.db.connection import DatabaseFailure
from morv.ui import print_doc, printing, report_export
from morv.ui.customer_statement_dialog import PartyStatementDialog
from morv.ui.deposit_dialogs import CustomerDocumentsDialog, DepositDialog
from morv.ui.document_table import HistoryDialog, HistoryRecord
from morv.ui.email_documents import can_open, open_documents, open_ref
from morv.ui.modal import Modal, info
from morv.ui.receipt_dialogs import ReceiptDialog
from morv.ui.whatsapp_documents import can_preview_statement, open_receipt_whatsapp, open_statement_whatsapp
from morv.ui.widgets import icon_button, menu_button, space_button_icon


def can_open_party_documents(session, kind, identity):
    # Preserve the old customer account and receipt-history read access.
    return (kind == "customer" or session.can_read("reports.view")
            or session.can_read("treasury.manage") or can_open(session, kind, identity))


def _party(session, kind, identity):
    return (customers if kind == "customer" else suppliers).get(session.con, identity)


def show_statement(parent, session, kind, identity, start, end):
    def load():
        if not session.can_read("reports.view"):
            raise printing.PrintError("لا تملك صلاحية عرض كشف الحساب")
        party = _party(session, kind, identity)
        return statement_document.build(session.con, kind, identity, party.name, start, end)[4]

    table = load()
    branding = shop.load(session.con)

    def review():
        if load() != table or shop.load(session.con) != branding:
            raise printing.PrintError("تغير كشف الحساب أو بيانات المحل؛ أعد فتح المستند")

    dialog = printing.ReportPreview(parent, table, branding, datetime.now().strftime("%Y-%m-%d %H:%M"),
        session.user.display_name, allow_export=True, allow_print=True, review=review,
        filename=f"{kind}-{identity}-{start}-{end}")
    try:
        if not session.readonly and not session.trial_demo:
            if can_preview_statement(session, kind, identity):
                def share():
                    review()
                    open_statement_whatsapp(dialog, session, kind, identity, period=(start, end))
                dialog.add_send_action("واتساب", share)
            ref = email_documents.Ref(f"{kind}_statement", identity, start=start, end=end)
            try:
                email_documents.prepare(session.con, session.user, ref)
            except (EmailError, DatabaseFailure):
                pass
            else:
                def email():
                    review()
                    open_ref(dialog, session, ref)
                dialog.add_send_action("البريد", email)
        dialog.exec()
    finally:
        dialog.deleteLater()


class SupplierPaymentHistory(HistoryDialog):
    """Posted supplier payment history; reversal remains in Treasury."""

    def __init__(self, session, identity, name, parent):
        self.session, self.identity = session, identity
        super().__init__(name, parent, headings=("الرقم", "التاريخ", "النوع", "المبلغ", "الحالة"),
                         money_columns=(3,), reverse_text="عكس المستند", embedded=True)
        self.footer.hide()
        self.reload_records(self._records, session.con, empty_text="لا توجد سندات سداد لهذا المورد.")

    def _records(self, con):
        if not self.session.can_read("treasury.manage", con):
            return []
        rows = con.execute(
            "SELECT m.id,m.number,m.movement_date,m.kind,m.amount,m.memo,"
            "EXISTS(SELECT 1 FROM treasury_movements r WHERE r.reverses_id=m.id) "
            "FROM treasury_movements m WHERE m.supplier_id=? AND "
            "(m.kind='supplier_payment' OR (m.kind='reversal' AND EXISTS("
            "SELECT 1 FROM treasury_movements o WHERE o.id=m.reverses_id AND o.kind='supplier_payment'))) "
            "ORDER BY m.movement_date DESC,m.id DESC", (self.identity,))
        return [HistoryRecord(("supplier_payment", identity),
                              (number, day, "سند سداد" if kind == "supplier_payment" else "عكس سند سداد",
                               amount, "معكوس" if reversed_ else "مرحّل"), False, memo or "")
                for identity, number, day, kind, amount, memo, reversed_ in rows]

    def _selected(self):
        super()._selected()
        self.reverse_btn.hide()

    def reverse_selected(self):
        pass


class PartyDocumentsDialog(Modal):
    """The active account tab determines the document and its available operations."""

    def __init__(self, session, kind, identity, parent=None):
        party = _party(session, kind, identity)
        super().__init__(f"حساب {'العميل' if kind == 'customer' else 'المورد'} — {party.name}", parent, size="table")
        self.session, self.kind, self.identity = session, kind, identity
        self.changed = False
        self.tabs = QTabWidget()
        self.body.addWidget(self.tabs, 1)
        self.statement_panel = self.history_panel = None
        if kind == "customer" or session.can_read("reports.view"):
            self.statement_panel = PartyStatementDialog(party.name, self._load_statement, self.tabs,
                                                        kind=kind, embedded=True)
            self.tabs.addTab(self.statement_panel, "كشف الحساب")
        if kind == "customer":
            self.history_panel = CustomerDocumentsDialog(session, identity, party.name, self.tabs, embedded=True)
        elif session.can_read("treasury.manage"):
            self.history_panel = SupplierPaymentHistory(session, identity, party.name, self.tabs)
        if self.history_panel is not None:
            self.tabs.addTab(self.history_panel, "سجل السندات")
        self.preview_button = icon_button("عرض المستند", "fa6-eye")
        self.preview_button.clicked.connect(lambda: self._run(self.preview))
        self.download_button = menu_button("تحميل", [
            ("PDF", lambda: self._run(lambda: self.download(False)), True),
            ("PNG (صور الصفحات)", lambda: self._run(lambda: self.download(True)), True),
        ], "fa6-download")
        self.send_button = menu_button("إرسال", [
            ("واتساب", lambda: self._run(lambda: self.share("whatsapp")), True),
            ("البريد", lambda: self._run(lambda: self.share("email")), True),
        ], "fa6-share-nodes")
        for button in (self.preview_button, self.download_button, self.send_button):
            space_button_icon(button)
            self.add_footer_widget(button)
        self.post_button = None
        if kind == "customer":
            self.post_button = menu_button("سندات", [
                ("سند قبض", lambda: self._run(lambda: self.post(ReceiptDialog)), session.can("receipts.post")),
                ("عربون", lambda: self._run(lambda: self.post(DepositDialog)), session.can("receipts.post")),
            ])
            self.add_footer_widget(self.post_button, trailing=True)
        self.tabs.currentChanged.connect(self._tab_changed)
        if self.statement_panel is not None:
            panel = self.statement_panel
            panel.period_filter.currentIndexChanged.connect(self._sync_actions)
            panel.movement_filter.currentIndexChanged.connect(self._sync_actions)
            panel.date_from.dateChanged.connect(self._sync_actions)
            panel.date_to.dateChanged.connect(self._sync_actions)
        if self.history_panel is not None:
            self.history_panel.view.selectionModel().selectionChanged.connect(self._sync_actions)
        self._sync_actions()

    def _period(self, start, end):
        today = date.today().isoformat()
        if not start:
            start = self.session.con.execute(
                "SELECT min(entry_date) FROM journal_entries WHERE status='posted' AND entry_date<=?", (today,)
            ).fetchone()[0] or today
        return start, end or today

    def _load_statement(self, start, end):
        if self.kind == "customer":
            return customer_statement.statement(self.session.con, self.identity, start, end)
        if not self.session.can_read("reports.view"):
            raise ValueError("لا تملك صلاحية عرض كشف الحساب")
        return supplier_statement.statement(self.session.con, self.identity, *self._period(start, end))

    def _tab_changed(self, *_args):
        if self.statement_panel is not None and self.tabs.currentWidget() is self.statement_panel:
            self.statement_panel.reload()
        self._sync_actions()

    def _target(self):
        if self.statement_panel is not None and self.tabs.currentWidget() is self.statement_panel:
            if not self.session.can_read("reports.view"):
                raise printing.PrintError("لا تملك صلاحية تصدير كشف الحساب")
            if self.statement_panel.movement_filter.currentData() != "all":
                raise printing.PrintError("اختر جميع الحركات لعرض أو تصدير كشف الفترة كاملًا")
            start, end = self._period(*self.statement_panel._dates())
            return email_documents.Ref(f"{self.kind}_statement", self.identity, start=start, end=end)
        history = self.history_panel
        record = history.selected_record() if history is not None and not history._loading else None
        if record is None:
            raise printing.PrintError("حدد سندًا أولًا")
        if self.kind == "customer" and record.key[0] == "receipt":
            return email_documents.Ref("customer_receipt", record.key[1])
        if self.kind == "supplier" and record.key[0] == "supplier_payment":
            return email_documents.Ref("supplier_payment", record.key[1])
        raise printing.PrintError("لا يوجد تصميم مستند معتمد لهذا السجل")

    def _snapshot(self, ref):
        con, by = self.session.con, self.session.user
        if ref.kind.endswith("_statement"):
            if not self.session.can_read("reports.view"):
                raise printing.PrintError("لا تملك صلاحية تصدير كشف الحساب")
            party = _party(self.session, self.kind, self.identity)
            document = statement_document.build(con, self.kind, self.identity, party.name, ref.start, ref.end)[4]
            branding = shop.load(con)
            filename = f"{self.kind}-{self.identity}-{ref.start}-{ref.end}"
        elif ref.kind == "customer_receipt":
            if not self.session.can_read("receipts.post"):
                raise printing.PrintError("لا تملك صلاحية عرض السند")
            receipt = whatsapp_receipts._document(con, ref.kind, ref.id, by=by)
            if receipt.customer_id != self.identity:
                raise printing.PrintError("السند لا يخص العميل المحدد")
            document = printing.receipt_document(receipt)
            branding = print_doc.a4_identity(shop.load(con))
            filename = receipt.number
        else:
            if not self.session.can_read("treasury.manage"):
                raise printing.PrintError("لا تملك صلاحية عرض السند")
            owner, filename, document = email_documents._payment(con, ref.id)
            if owner != self.identity:
                raise printing.PrintError("السند لا يخص المورد المحدد")
            branding = shop.load(con)
        return document, branding, filename

    def _context(self):
        ref = self._target()
        snapshot = self._snapshot(ref)

        def review():
            if self._target() != ref or self._snapshot(ref) != snapshot:
                raise printing.PrintError("تغير المستند أو صلاحية عرضه؛ أعد اختياره")

        return ref, *snapshot, review

    def _channels(self, ref):
        if self.session.readonly or self.session.trial_demo:
            return False, False
        whatsapp = False
        if ref.kind.endswith("_statement"):
            whatsapp = can_preview_statement(self.session, self.kind, self.identity)
        elif ref.kind == "customer_receipt":
            try:
                recipient = whatsapp_receipts.receipt_recipient(self.session.con, self.session.user, ref.kind, ref.id)
                whatsapp = recipient.customer_id == self.identity
            except WhatsAppError:
                pass
        try:
            email_documents.prepare(self.session.con, self.session.user, ref)
        except (EmailError, DatabaseFailure, ValueError, LookupError):
            email = False
        else:
            email = True
        return whatsapp, email

    def _sync_actions(self, *_args):
        try:
            ref, *_rest = self._context()
            channels = self._channels(ref)
            available, message = True, ""
        except (printing.PrintError, DatabaseFailure, ValueError, LookupError, OSError) as error:
            available, message, channels = False, str(error), (False, False)
        for button in (self.preview_button, self.download_button):
            button.setEnabled(available)
            button.setToolTip(message)
        for action, allowed in zip(self.send_button.menu().actions(), channels, strict=True):
            action.setVisible(allowed)
        self.send_button.setVisible(any(channels))
        if self.post_button is not None:
            for action in self.post_button.menu().actions():
                action.setEnabled(self.session.can("receipts.post"))

    def _run(self, callback):
        try:
            callback()
        except (printing.PrintError, DatabaseFailure, ValueError, LookupError, OSError) as error:
            self.notice.show_message(str(error))
            self._sync_actions()

    def _share_ref(self, parent, ref, channel, review):
        review()
        wa, email = self._channels(ref)
        if channel == "email" and email:
            open_ref(parent, self.session, ref)
        elif channel == "whatsapp" and wa:
            if ref.kind.endswith("_statement"):
                open_statement_whatsapp(parent, self.session, self.kind, self.identity, period=(ref.start, ref.end))
            else:
                open_receipt_whatsapp(parent, self.session, ref.kind, ref.id, self.identity)
        else:
            raise printing.PrintError("لم تعد قناة الإرسال متاحة")

    def share(self, channel):
        ref, _, _, _, review = self._context()
        self._share_ref(self, ref, channel, review)

    def preview(self):
        ref, document, branding, filename, review = self._context()
        review()
        wa, email = self._channels(ref)
        if isinstance(document, Table):
            dialog = printing.ReportPreview(self, document, branding, datetime.now().strftime("%Y-%m-%d %H:%M"),
                self.session.user.display_name, allow_export=True, allow_print=True, review=review, filename=filename)
        else:
            dialog = printing.PrintPreview(self, branding, document, allow_export=True, review=review)
        try:
            if wa:
                dialog.add_send_action("واتساب", lambda: self._share_ref(dialog, ref, "whatsapp", review))
            if email:
                dialog.add_send_action("البريد", lambda: self._share_ref(dialog, ref, "email", review))
            dialog.exec()
        finally:
            dialog.deleteLater()

    def download(self, images):
        _, document, branding, filename, review = self._context()
        review()
        if isinstance(document, Table):
            printed_at = datetime.now().strftime("%Y-%m-%d %H:%M")
            operator = self.session.user.display_name
            if images:
                pages, render = printing.ReportPreview._report_spec(document, branding, printed_at, operator)
            else:
                printing.save_rendered_pdf(self, filename, lambda path: report_export.export_pdf(
                    document, path, shop=branding, printed_at=printed_at, operator=operator), review)
                return
        else:
            shape = printing.shape_for(branding)
            if images:
                pages, render = printing.document_preview_spec(branding, document)
            else:
                printing.save_rendered_pdf(self, filename, lambda path: print_doc.write_pdf(
                    branding, document, path, shape.key), review)
                return
        printing.save_rendered_images(self, filename, pages, render, review)

    def post(self, factory):
        if self.kind != "customer" or not self.session.can("receipts.post"):
            raise printing.PrintError("لا تملك صلاحية تسجيل السند")
        dialog = factory(self.session, self.identity, _party(self.session, self.kind, self.identity).name, self)
        try:
            if dialog.exec() == QDialog.DialogCode.Accepted:
                self.changed = True
                self.history_panel._fill()
                self.statement_panel.reload()
                self._sync_actions()
        finally:
            dialog.deleteLater()


def open_party_documents(parent, session, kind, identity):
    if not can_open_party_documents(session, kind, identity):
        return False
    if kind == "supplier" and not (session.can_read("reports.view") or session.can_read("treasury.manage")):
        if can_open(session, kind, identity):
            open_documents(parent, session, kind, identity)
        return False
    try:
        dialog = PartyDocumentsDialog(session, kind, identity, parent)
    except (DatabaseFailure, ValueError, LookupError, OSError, printing.PrintError) as error:
        info(parent, "الحساب", str(error), error=True)
        return False
    try:
        dialog.exec()
        return dialog.changed or bool(getattr(dialog.history_panel, "changed", False))
    finally:
        dialog.deleteLater()
