"""Branded saved quote preview and explicit, consent-checked image sharing."""
from dataclasses import replace
from pathlib import Path

from PySide6.QtCore import QIODevice, QSaveFile, Qt, QUrl
from PySide6.QtGui import QDesktopServices
from PySide6.QtWidgets import QFileDialog, QComboBox

from morv.core.money import fmt
from morv.core.text import ltr
from morv.core.whatsapp import WhatsAppError, chat_url
from morv.infra import sale_quotes, shop, whatsapp_quote
from morv.infra.whatsapp_attachments import temporary_pdf
from morv.ui import print_doc, printing
from morv.ui.modal import Modal, info
from morv.ui.whatsapp_documents import _save_pdf
from morv.ui.whatsapp_history import handoff
from morv.ui.widgets import document_detail, field, icon_button, muted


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
    target = QSaveFile(destination)
    target.setDirectWriteFallback(False)
    if not target.open(QIODevice.OpenModeFlag.WriteOnly):
        raise printing.PrintError("تعذر فتح مسار حفظ الصورة")
    try:
        if not image.save(target, "PNG") or not target.commit():
            raise printing.PrintError("تعذر حفظ الصورة")
    finally:
        if target.isOpen():
            target.cancelWriting()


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
        if self.image is not None:
            pdf = icon_button("حفظ PDF", "fa6-download")
            pdf.clicked.connect(lambda: self.save_document(pdf=True))
            self.add_footer_widget(pdf)
        if (not historical and quote["state"] in ("draft", "sent", "accepted") and not quote["expired"]
                and quote["customer_id"] is not None and session.can("whatsapp.communicate")):
            button = icon_button("واتساب", "fa6-whatsapp")
            button.clicked.connect(self.share)
            self.add_footer_widget(button)

    def _review(self):
        current = sale_quotes.get_quote(self.session.con, self.session.user, self.quote["quote_id"],
                                        revision_id=self.quote["revision_id"] if self.historical else None)
        if current != self.quote or _identity(self.session.con) != self.identity:
            raise sale_quotes.QuoteError("تغير العرض أو بيانات المحل؛ أعد فتح المعاينة")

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


class QuoteShareDialog(Modal):
    def __init__(self, session, quote, parent=None, *, identity=None):
        super().__init__("مشاركة العرض عبر واتساب", parent, size="small")
        self.session, self.quote = session, quote
        self.identity = identity if identity is not None else _identity(session.con)
        recipient = whatsapp_quote.recipient(session.con, session.user, quote["quote_id"], quote["revision_id"])
        self.prepared = None
        self.phone = QComboBox()
        self.phone.addItem("اختر رقم العميل", None)
        for number in recipient.phones:
            self.phone.addItem(ltr(number), number)
        self.body.addWidget(field("رقم واتساب", self.phone))
        self.message = document_detail()
        option = self.message.document().defaultTextOption()
        option.setTextDirection(Qt.LayoutDirection.RightToLeft)
        self.message.document().setDefaultTextOption(option)
        self.body.addWidget(field("الرسالة", self.message))
        self.body.addWidget(muted("أرفق الملف المحفوظ في المحادثة، ثم أرسله من واتساب."))
        self.save_btn = self.add_footer("حفظ وفتح واتساب", self.share)
        self.phone.currentIndexChanged.connect(self.refresh)
        self.refresh()

    def refresh(self, *_):
        self.prepared = None
        self.message.clear()
        self.save_btn.setEnabled(False)
        self.notice.show_message("")
        if self.phone.currentData() is None:
            return
        try:
            data = whatsapp_quote.prepare(self.session.con, self.session.user, self.quote["quote_id"],
                                          self.quote["revision_id"], self.phone.currentData())
        except WhatsAppError as error:
            self.notice.show_message(str(error))
            return
        if data.quote != self.quote or replace(data.shop, paper="a4", show_policy=False) != self.identity:
            self.notice.show_message("تغير العرض أو بيانات المحل؛ أعد فتح المعاينة")
            return
        self.prepared = data
        self.message.setPlainText(data.message)
        self.save_btn.setEnabled(True)

    def share(self):
        expected = self.prepared
        self.refresh()
        if self.prepared is None:
            return
        if self.prepared != expected:
            self.notice.show_message("تغيرت بيانات المشاركة؛ راجع الرسالة ثم أعد المحاولة")
            return
        data = self.prepared
        identity = replace(data.shop, paper="a4", show_policy=False)
        doc = quote_document(data.quote)
        try:
            image = printing.compact_document_image(identity, doc)
            path = _destination(self, data.quote, ".png" if image is not None else ".pdf")
            if not path:
                return
            self.refresh()
            if self.prepared != data:
                raise WhatsAppError("تغيرت بيانات المشاركة؛ راجع الرسالة ثم أعد المحاولة")
            _export(identity, doc, image, path)
            url = QUrl.fromEncoded(chat_url(data.phone, data.message).encode("ascii"))
        except (WhatsAppError, printing.PrintError, OSError) as error:
            self.notice.show_message(str(error))
            return
        handoff(self.session, data, lambda: QDesktopServices.openUrl(url), self.notice,
                "تم حفظ الملف وطلب فتح المحادثة. أرفقه وأرسله يدويًا.")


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
