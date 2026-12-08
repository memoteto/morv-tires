"""Branded saved quote preview and explicit, consent-checked image sharing."""
from contextlib import contextmanager
from dataclasses import replace
from pathlib import Path

from PySide6.QtWidgets import QFileDialog

from morv.core.money import fmt
from morv.core.whatsapp import WhatsAppError
from morv.infra import sale_quotes, shop, whatsapp_quote
from morv.infra.whatsapp_attachments import temporary_pdf
from morv.ui import print_doc, printing
from morv.ui.modal import info
from morv.ui.whatsapp_documents import _AttachmentWhatsAppPreview, _save_pdf
from morv.ui.widgets import icon_button


def quote_document(quote, *, historical=False):
    totals = quote["totals"]
    tax = totals["tax_enabled"]
    lines = []
    for saved in quote["lines"]:
        entry, item, amounts = saved["input"], saved["item"], saved["amounts"]
        detail = [entry["specifications"]]
        reference = item.get("price_reference")
        if reference and reference["dot"]:
            detail.append("مرجع السعر DOT " + reference["dot"])
        discount = entry["line_discount"] + amounts["invoice_share"]
        if discount and not tax:
            detail.append("خصم " + fmt(discount) + " ج.م")
        lines.append(print_doc.Line(item["name"], " · ".join(x for x in detail if x),
                                    str(entry["qty"]), entry["unit_price"], amounts["payable"],
                                    discount=discount if tax else None,
                                    tax_amount=amounts["tax_amount"] if tax else None))
    info = [("العميل", quote["customer"]["name"]), ("صالح حتى", quote["expires"]),
            ("الإصدار", str(quote["revision_no"]))]
    if tax:
        info.append(("الأسعار", "شاملة الضريبة" if totals["prices_tax_inclusive"] else "غير شاملة الضريبة"))
    inactive = {"cancelled": "ملغى", "expired": "منتهي الصلاحية", "rejected": "مرفوض"}
    if historical:
        info.append(("نسخة", "إصدار سابق"))
    if quote["state"] in inactive:
        info.append(("الحالة", inactive[quote["state"]]))
    if quote["location"] != "active":
        info.append(("موضع العرض", {"archive": "مؤرشف", "trash": "في المحذوفات"}[quote["location"]]))
    amounts = [("الإجمالي قبل الخصم", fmt(totals["subtotal"])),
               ("الخصم", fmt(totals["line_discount"] + totals["invoice_discount"]))]
    if tax:
        amounts += [("الإجمالي قبل الضريبة", fmt(totals["total"] - totals["tax_total"])),
                    ("ضريبة القيمة المضافة", fmt(totals["tax_total"]))]
    amounts.append(("الإجمالي النهائي", fmt(totals["total"]) + " ج.م"))
    return print_doc.Document("عرض سعر", quote["number"], quote["issued"], info=info, lines=lines,
                              totals=amounts, remarks=quote["notes"], contact_in_header=True,
                              note="عرض سعر فقط، وليس فاتورة أو حجزًا للمخزون.")


def _identity(con):
    return replace(shop.load(con), paper="a4", show_policy=False)


def _filename(quote):
    return f"{quote['number']}-R{quote['revision_no']}"


def _write_image(image, destination):
    printing.write_document_image(image, destination)


def _destination(parent, quote, suffix):
    path, _ = QFileDialog.getSaveFileName(
        parent, "حفظ عرض السعر", _filename(quote) + suffix,
        "PNG (*.png)" if suffix == ".png" else "PDF (*.pdf)")
    if path and Path(path).suffix.lower() != suffix:
        raise printing.PrintError("اختر امتداد الملف الصحيح")
    return path


def _export(identity, doc, image, path):
    if image is not None:
        _write_image(image, path)
    else:
        with temporary_pdf(doc.number, lambda file: print_doc.write_pdf(identity, doc, file, "a4")) as file:
            _save_pdf(file, path)


class QuoteDocumentPreview(printing._PagedPreview):
    def __init__(self, session, quote, parent=None, *, historical=False):
        self.session, self.quote, self.historical = session, quote, historical
        self.identity = _identity(session.con)
        self.doc = quote_document(quote, historical=historical)
        self.image = printing.compact_document_image(self.identity, self.doc)
        shape = print_doc.SHAPES["a4"]
        if self.image is None:
            count = print_doc.preview_page_count(self.identity, self.doc, shape)
            render = lambda index: print_doc.preview_image(self.identity, self.doc, shape, page_index=index)
        else:
            count = 1
            render = lambda _index: self.image
        super().__init__(parent, f"معاينة عرض السعر · {quote['number']}", count, render)
        self.save_btn = icon_button("حفظ صورة" if self.image is not None else "حفظ PDF", "fa6-download")
        self.save_btn.clicked.connect(self.save_document)
        self.add_footer_widget(self.save_btn)
        active = quote["location"] == "active"
        self.save_btn.setEnabled(active)
        if not active:
            self.save_btn.setToolTip("استعد العرض قبل حفظ نسخة منه")
        if self.image is not None:
            pdf = icon_button("حفظ PDF", "fa6-download")
            pdf.clicked.connect(lambda: self.save_document(pdf=True))
            pdf.setEnabled(active)
            if not active:
                pdf.setToolTip("استعد العرض قبل حفظ نسخة منه")
            self.add_footer_widget(pdf)
        if (active and not historical and quote["state"] in ("draft", "sent", "accepted") and not quote["expired"]
                and quote["customer_id"] is not None and session.can("whatsapp.communicate")):
            button = icon_button("واتساب", "fa6-whatsapp")
            button.clicked.connect(self.share)
            self.add_footer_widget(button)
        from morv.ui.email_documents import can_open
        if active and not historical and can_open(session, "sale_quote", quote["quote_id"]):
            email = icon_button("البريد الإلكتروني", "fa6-envelope")
            email.clicked.connect(self.share_email)
            self.add_footer_widget(email)
        if not active:
            self.notice.show_message("عرض محفوظ للمعاينة فقط؛ استعده قبل التصدير أو المشاركة", "warn")

    def _review(self):
        current = sale_quotes.get_quote(self.session.con, self.session.user, self.quote["quote_id"],
                                        revision_id=self.quote["revision_id"] if self.historical else None)
        if current["location"] != "active":
            raise sale_quotes.QuoteError("استعد العرض قبل التصدير أو المشاركة")
        if current != self.quote or _identity(self.session.con) != self.identity:
            raise sale_quotes.QuoteError("تغير العرض أو بيانات المحل؛ أعد فتح المعاينة")

    def share_email(self):
        from morv.infra.email_documents import Ref
        from morv.ui.email_documents import open_ref

        try:
            self._review()
        except sale_quotes.QuoteError as error:
            self.notice.show_message(str(error))
            return
        open_ref(self, self.session, Ref("sale_quote", self.quote["quote_id"], self.quote["revision_id"]))

    def save_document(self, _checked=False, *, pdf=False):
        try:
            self._review()
            image = None if pdf else self.image
            destination = _destination(self, self.quote, ".png" if image is not None else ".pdf")
            if not destination:
                return
            self._review()
            _export(self.identity, self.doc, image, destination)
        except (sale_quotes.QuoteError, WhatsAppError, printing.PrintError, OSError) as error:
            self.notice.show_message(str(error))
        else:
            self.notice.show_message("تم حفظ العرض", "success")

    def share(self):
        try:
            self._review()
            dlg = QuoteShareDialog(self.session, self.quote, self, identity=self.identity)
        except (sale_quotes.QuoteError, WhatsAppError, printing.PrintError) as error:
            self.notice.show_message(str(error))
            return
        try:
            dlg.exec()
        finally:
            dlg.deleteLater()


class QuoteShareDialog(_AttachmentWhatsAppPreview):
    """Use the shared WhatsApp workflow; adapt only the quotation document."""
    def __init__(self, session, quote, parent=None, *, identity=None):
        self.quote = quote
        self.identity = identity if identity is not None else _identity(session.con)
        recipient = whatsapp_quote.recipient(session.con, session.user, quote["quote_id"], quote["revision_id"])
        self._image_supported = printing.compact_document_image(self.identity, quote_document(quote)) is not None
        super().__init__(session, recipient, "معاينة واتساب — عرض سعر", "عرض السعر", parent)

    def _extra_attachment_actions(self):
        self.image_button = icon_button("حفظ صورة", "fa6-download")
        self.image_button.clicked.connect(self.save_image)
        if not self._image_supported:
            self.image_button.setToolTip("العرض طويل؛ احفظ PDF بدلًا من الصورة.")
        return (self.image_button,)

    def refresh_preview(self, *_args):
        super().refresh_preview()
        if not self._image_supported:
            self.image_button.setEnabled(False)
            if self.prepared is not None:
                self.notice.show_message("العرض طويل؛ احفظ PDF بدلًا من الصورة.", "warn")

    def _prepare(self, selected):
        data = whatsapp_quote.prepare(self.session.con, self.session.user, self.quote["quote_id"],
                                      self.quote["revision_id"], selected)
        if data.quote != self.quote or replace(data.shop, paper="a4", show_policy=False) != self.identity:
            raise WhatsAppError("تغير العرض أو بيانات المحل؛ أعد فتح المعاينة")
        return data

    def _render_preview(self, data):
        dlg = printing.PrintPreview(self, self.identity, quote_document(data.quote))
        dlg.print_btn.hide()
        return dlg

    def _filename(self, data):
        return _filename(data.quote)

    @contextmanager
    def _attachment(self, data):
        prepared = self._prepare(data.phone)
        doc = quote_document(prepared.quote)
        try:
            with temporary_pdf(doc.number, lambda path: print_doc.write_pdf(self.identity, doc, path, "a4")) as path:
                yield prepared, path
        except (printing.PrintError, OSError) as error:
            raise WhatsAppError(str(error)) from error

    def save_image(self):
        if not self._image_supported:
            self.notice.show_message("العرض طويل؛ احفظ PDF بدلًا من الصورة.", "warn")
            return
        self._save_document(".png", self._write_image_attachment)

    def _write_image_attachment(self, data, destination):
        try:
            image = printing.compact_document_image(self.identity, quote_document(data.quote))
            if image is None:
                raise WhatsAppError("العرض طويل؛ احفظ PDF بدلًا من الصورة.")
            if self._reviewed_preview(data) is None:
                return False
            _write_image(image, destination)
        except (printing.PrintError, OSError) as error:
            raise WhatsAppError(str(error)) from error
        return True


def open_document(parent, session, quote_id, revision_id, *, historical=False):
    try:
        quote = sale_quotes.get_quote(session.con, session.user, quote_id,
                                      revision_id=revision_id if historical else None)
        if quote["revision_id"] != revision_id:
            raise sale_quotes.QuoteError("تغير إصدار العرض؛ أعد فتحه")
        dlg = QuoteDocumentPreview(session, quote, parent, historical=historical)
    except (sale_quotes.QuoteError, printing.PrintError) as error:
        info(parent, "عرض السعر", str(error), error=True)
        return
    try:
        dlg.exec()
    finally:
        dlg.deleteLater()
