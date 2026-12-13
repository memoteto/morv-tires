"""List and preview saved purchase requests using the shared list page."""
from morv.core.text import ltr
from morv.core.whatsapp import WhatsAppError
from morv.infra import purchase_requests as requests
from morv.infra.db.connection import DatabaseFailure
from morv.ui import printing, purchase_request_documents as documents
from morv.ui.listpage import ListPage
from morv.ui.purchase_request_dialog import PurchaseRequestDialog
from morv.ui.widgets import info


class PurchaseRequestsPage(ListPage):
    cache_column_widths = True
    title = "طلبات الشراء"
    add_label = "طلب شراء جديد"
    search_placeholder = "رقم الطلب أو المورد أو التاريخ"
    empty_message = "لا توجد طلبات شراء محفوظة"
    columns = [
        ("رقم الطلب", lambda row: ltr(row[1])),
        ("التاريخ", lambda row: ltr(row[2])),
        ("المورد", lambda row: row[3] or "—"),
        ("الأصناف", lambda row: ltr(row[4])),
    ]

    def can_edit(self):
        return self.session.can(requests.VIEW) and self.session.can(requests.MANAGE)

    def fetch(self, con, query, filter_key, offset):
        return requests.list_requests(con, self.session.user, query, offset)

    def total(self):
        return f"{len(self.model.rows)} طلب"

    def refresh(self):
        self.add_btn.setEnabled(self.can_edit())
        super().refresh()

    def build_preview(self, row_id):
        try:
            request = requests.get(self.session.con, self.session.user, row_id)
        except (requests.RequestError, DatabaseFailure) as error:
            self.summary_note(str(error))
            return
        self.heading("طلب شراء", ltr(request.number))
        details = [("التاريخ", ltr(request.day))]
        if request.supplier_name:
            details.append(("المورد", request.supplier_name))
        self.summary_details(details)
        self.summary_table(["الصنف", "المطلوب"], [(line.name, ltr(line.qty)) for line in request.lines])
        if request.notes:
            self.summary_details([("ملاحظات", request.notes)])
        self.record_feature_actions([
            ("purchase.request.edit", "تعديل", lambda: self.open_dialog(row_id), "edit", self.can_edit()),
            ("purchase.request.print", "طباعة", lambda: self.perform(documents.open_print, request), "printer"),
            ("purchase.request.whatsapp", "واتساب", lambda: self.perform(documents.open_whatsapp, request),
             "fa6-whatsapp", self.session.can("whatsapp.communicate")),
            ("purchase.request.email", "البريد", lambda: self.email(request), "fa6-envelope",
             self.session.can("email.communicate")),
        ], more=("تحميل", "fa6-download", [
            ("purchase.request.pdf", "PDF", lambda: self.perform(documents.download, request, "pdf"), True, "fa6-file-pdf"),
            ("purchase.request.xlsx", "Excel", lambda: self.perform(documents.download, request, "xlsx"), True, "fa6-file-excel"),
            ("purchase.request.png", "صورة PNG", lambda: self.perform(documents.download, request, "png"), True, "fa6-image"),
        ]), compact=True, spaced_icons=True)

    def perform(self, action, request, *args):
        try:
            action(self, self.session, request, *args)
        except (requests.RequestError, DatabaseFailure, printing.PrintError, WhatsAppError, OSError) as error:
            info(self, "طلب الشراء", str(error), error=True)

    def email(self, request):
        from morv.ui.email_documents import open_documents
        open_documents(self, self.session, "purchase_request", request.id, revision=request.revision_id)

    def open_dialog(self, row_id):
        if not self.can_edit():
            return
        try:
            original = requests.get(self.session.con, self.session.user, row_id) if row_id is not None else None
            dialog = PurchaseRequestDialog(self.session, original, self)
        except (requests.RequestError, DatabaseFailure) as error:
            info(self, "طلب الشراء", str(error), error=True)
            return
        try:
            dialog.exec()
            saved = dialog.saved
        finally:
            dialog.deleteLater()
        if saved is not None:
            self.reload(keep_id=saved)
