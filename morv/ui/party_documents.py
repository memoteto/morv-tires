"""Select the ledger period once and reuse the safe statement projection for each channel."""
from datetime import datetime

from PySide6.QtCore import QDate
from PySide6.QtWidgets import QHBoxLayout

from morv.core.email_policy import EmailError
from morv.infra import customers, email_documents, shop, statement_document, suppliers
from morv.infra.db.connection import DatabaseFailure
from morv.ui import printing
from morv.ui.email_documents import can_open, open_documents, open_ref
from morv.ui.modal import Modal, info
from morv.ui.whatsapp_documents import can_preview_statement, open_statement_whatsapp
from morv.ui.widgets import DateEdit, field, icon_button, muted, space_button_icon


def can_open_party_documents(session, kind, identity):
    return session.can_read("reports.view") or can_open(session, kind, identity)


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
                dialog.add_document_action("واتساب", "fa6-whatsapp", share)
            ref = email_documents.Ref(f"{kind}_statement", identity, start=start, end=end)
            try:
                email_documents.prepare(session.con, session.user, ref)
            except (EmailError, DatabaseFailure):
                pass
            else:
                def email():
                    review()
                    open_ref(dialog, session, ref)
                dialog.add_document_action("البريد", "fa6-envelope", email)
        dialog.exec()
    finally:
        dialog.deleteLater()


class PartyDocumentsDialog(Modal):
    def __init__(self, session, kind, identity, parent=None):
        super().__init__("مستندات الحساب", parent, size="small")
        self.session, self.kind, self.identity = session, kind, identity
        self.body.addWidget(muted(_party(session, kind, identity).name))
        today = QDate.currentDate()
        self.start, self.end = DateEdit(), DateEdit()
        self.start.setDate(QDate(today.year(), today.month(), 1))
        self.end.setDate(today)
        row = QHBoxLayout()
        row.addWidget(field("من تاريخ", self.start))
        row.addWidget(field("إلى تاريخ", self.end))
        self.body.addLayout(row)
        view = icon_button("عرض كشف الحساب", "fa6-file-pdf")
        space_button_icon(view)
        view.clicked.connect(self.preview)
        self.add_footer_widget(view)
        if can_open(session, kind, identity, exclude_kinds=(f"{kind}_statement",)):
            other = icon_button("مستندات أخرى", "fa6-envelope")
            space_button_icon(other)
            other.clicked.connect(lambda: open_documents(self, session, kind, identity,
                                                          exclude_kinds=(f"{kind}_statement",)))
            self.add_footer_widget(other)
        self.add_close_footer()

    def preview(self):
        try:
            show_statement(self, self.session, self.kind, self.identity,
                           self.start.date().toString("yyyy-MM-dd"), self.end.date().toString("yyyy-MM-dd"))
        except (printing.PrintError, DatabaseFailure, ValueError, LookupError, OSError) as error:
            self.notice.show_message(str(error))


def open_party_documents(parent, session, kind, identity):
    if not session.can_read("reports.view"):
        if can_open(session, kind, identity):
            open_documents(parent, session, kind, identity)
        return
    try:
        dialog = PartyDocumentsDialog(session, kind, identity, parent)
    except (DatabaseFailure, ValueError, LookupError, OSError) as error:
        info(parent, "المستند", str(error), error=True)
        return
    try:
        dialog.exec()
    finally:
        dialog.deleteLater()
