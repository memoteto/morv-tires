"""Sales quotations list and internal preview using the central ListPage."""
from PySide6.QtWidgets import QDialog

from morv.core.money import fmt
from morv.core.text import ltr
from morv.infra import sale_quotes
from morv.ui.listpage import ListPage
from morv.ui.notifications import notify

STATE_LABELS = {
    "draft": "مسودة", "sent": "بانتظار الرد", "accepted": "مقبول",
    "rejected": "مرفوض", "expired": "منتهي", "cancelled": "ملغى",
}


class SaleQuotesPage(ListPage):
    title = "عروض أسعار المبيعات"
    add_label = "عرض سعر جديد"
    search_placeholder = "رقم العرض أو اسم العميل"
    filters_as_dropdown = True
    filters = [("all", "كل الحالات"), *STATE_LABELS.items()]
    columns = [
        ("رقم العرض", lambda r: ltr(r[1])),
        ("العميل", lambda r: r[2]),
        ("تاريخ العرض", lambda r: ltr(r[3])),
        ("صالح حتى", lambda r: ltr(r[4])),
        ("الإجمالي", lambda r: ltr(fmt(r[5]))),
        ("الحالة", lambda r: STATE_LABELS[r[8]]),
    ]

    def can_view(self, con=None):
        return self.session.can("sales.quote.view", con)

    def can_edit(self):
        return self.can_view() and self.session.can("sales.quote.manage")

    def fetch(self, con, query, filter_key, offset):
        if not self.can_view(con):
            return []
        return sale_quotes.list_quotes(con, self.session.user, query=query,
                                       state=filter_key or "all", offset=offset)

    def refresh(self):
        self.add_btn.setEnabled(self.can_edit())
        if not self.can_view():
            self.hide_preview()
            self.model.reset_rows([])
        super().refresh()

    def total(self):
        if not self.can_view():
            return "لا تملك صلاحية الاطلاع على عروض الأسعار"
        return "عروض أسعار المبيعات · اختر عرضًا لمعاينته"

    def _on_fetch_done(self, rows, err, keep_id, gen):
        if not self.can_view():
            self.hide_preview()
            rows, err, keep_id = [], "", None
        super()._on_fetch_done(rows, err, keep_id, gen)

    def build_preview(self, row_id):
        try:
            quote = sale_quotes.get_quote(self.session.con, self.session.user, row_id)
        except sale_quotes.QuoteError as error:
            self.summary_note(str(error))
            return
        totals = quote["totals"]
        self.heading(f"عرض {quote['number']}", quote["customer"]["name"])
        self.summary_metrics([
            ("الإجمالي", ltr(fmt(totals["total"]))),
            ("الحالة", STATE_LABELS[quote["state"]]),
        ])
        self.summary_section("بيانات العرض", "calendar")
        details = [("تاريخ العرض", ltr(quote["issued"])), ("صالح حتى", ltr(quote["expires"])),
                   ("الإصدار", ltr(str(quote["revision_no"])))]
        if quote["notes"]:
            details.append(("ملاحظات", quote["notes"]))
        if quote["reason"]:
            details.append(("سبب التعديل", quote["reason"]))
        self.summary_details(details)
        self.summary_section("الأصناف والخدمات", "tire")
        headers = ["الصنف", "الكمية", "السعر", "الخصم", "الإجمالي"]
        rows = []
        for line in quote["lines"]:
            entry, item, amounts = line["input"], line["item"], line["amounts"]
            name = item["name"]
            if entry["specifications"]:
                name += " · " + entry["specifications"]
            if item.get("price_reference"):
                name += " · DOT " + (item["price_reference"]["dot"] or "—")
            row = (name, ltr(str(entry["qty"])), ltr(fmt(entry["unit_price"])),
                   ltr(fmt(entry["line_discount"] + amounts["invoice_share"])),
                   ltr(fmt(amounts["payable"])))
            rows.append(row + ((ltr(fmt(amounts["tax_amount"])),) if totals["tax_enabled"] else ()))
        if totals["tax_enabled"]:
            headers[2] = "سعر شامل" if totals["prices_tax_inclusive"] else "سعر غير شامل"
            headers.append("الضريبة")
        self.summary_records(headers, rows)
        self.summary_section("ملخص العرض", "sales")
        details = [("الإجمالي قبل الخصم", ltr(fmt(totals["subtotal"]))),
                   ("الخصم", ltr(fmt(totals["line_discount"] + totals["invoice_discount"])))]
        if totals["tax_enabled"]:
            details += [("الإجمالي قبل الضريبة", ltr(fmt(totals["total"] - totals["tax_total"]))),
                        ("ضريبة القيمة المضافة", ltr(fmt(totals["tax_total"])))]
        details.append(("الإجمالي النهائي", ltr(fmt(totals["total"]))))
        self.summary_details(details)
        from morv.ui.sale_quote_actions import STATE_ACTIONS, QuoteHistoryDialog, QuoteStateDialog
        from morv.ui.sale_quote_documents import open_document

        revision = quote["revision_id"]
        menu = [("sale.quote.history", "سجل العرض",
                 lambda: self._show_history(QuoteHistoryDialog, row_id), True)]
        if self.can_edit() and quote["state"] != "cancelled":
            label = "تجديد العرض" if quote["expired"] else "تعديل العرض"
            menu.insert(0, ("sale.quote.edit", label, lambda: self.open_dialog(row_id), True))
            for target in sale_quotes.allowed_states(quote["state"]):
                if target == "cancelled" and not self.session.can("sales.quote.cancel"):
                    continue
                menu.append(("sale.quote." + target, STATE_ACTIONS[target],
                             lambda state=target: self._change_state(QuoteStateDialog, quote, state), True))
        self.record_feature_actions(
            [("sale.quote.document", "معاينة العرض",
              lambda: open_document(self, self.session, row_id, revision), "fa6-eye")],
            more=("إجراءات العرض", "fa6-chevron-left", menu))

    def _show_history(self, dialog_class, row_id):
        from morv.ui.modal import info
        try:
            dlg = dialog_class(self.session, row_id, self)
        except sale_quotes.QuoteError as error:
            info(self, "عرض السعر", str(error), error=True)
            return
        try:
            dlg.exec()
        finally:
            dlg.deleteLater()

    def _change_state(self, dialog_class, quote, state):
        if not self.can_edit():
            return
        dlg = dialog_class(self.session, quote, state, self)
        try:
            if dlg.exec() == QDialog.DialogCode.Accepted:
                self.open_filter("all")
                self.reload(keep_id=quote["quote_id"])
                notify(self, "تم تحديث حالة العرض")
        finally:
            dlg.deleteLater()

    def open_dialog(self, row_id):
        if not self.can_edit():
            return
        from morv.ui.sale_quote_dialog import SaleQuoteDialog
        from morv.ui.modal import info

        try:
            quote = (sale_quotes.get_quote(self.session.con, self.session.user, row_id)
                     if row_id is not None else None)
            if quote is not None and quote["state"] == "cancelled":
                self.show_preview_id(row_id)
                return
            dlg = SaleQuoteDialog(self.session, quote, self)
        except sale_quotes.QuoteError as error:
            info(self, "عرض السعر", str(error), error=True)
            return
        try:
            if dlg.exec() == QDialog.DialogCode.Accepted and dlg.saved is not None:
                self.open_filter("all")
                self.reload(keep_id=dlg.saved.quote_id)
                notify(self, "تم حفظ عرض السعر", f"SQ-{dlg.saved.quote_id:06d}")
        finally:
            dlg.deleteLater()
