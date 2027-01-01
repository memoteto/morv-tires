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


STORAGE_LABELS = {"active": "العروض", "archive": "الأرشيف", "trash": "المحذوفات"}
STORAGE_PERMISSIONS = {"archive": "sales.quote.archive", "trash": "sales.quote.delete",
                       "active": "sales.quote.restore"}


class SaleQuotesPage(ListPage):
    cache_column_widths = True
    stretch_column = 1   # العميل: the free-text customer name, not the fixed-format quote number
    title = "عروض أسعار المبيعات"
    add_label = "عرض سعر جديد"
    search_placeholder = "رقم العرض أو اسم العميل"
    filters_as_dropdown = True
    filters = [("all", "كل الحالات"), *STATE_LABELS.items(),
               ("archive", "الأرشيف"), ("trash", "المحذوفات")]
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
        location = filter_key if filter_key in ("archive", "trash") else "active"
        state = (filter_key or "all") if location == "active" else "all"
        return sale_quotes.list_quotes(con, self.session.user, query=query,
                                       state=state, location=location, offset=offset)

    def refresh(self):
        self.add_btn.setEnabled(self.can_edit())
        if not self.can_view():
            self.hide_preview()
            self.model.reset_rows([])
        super().refresh()

    def total(self):
        if not self.can_view():
            return "لا تملك صلاحية الاطلاع على عروض الأسعار"
        if self.filter_key in ("archive", "trash"):
            return STORAGE_LABELS[self.filter_key] + " · اختر عرضًا لمعاينته"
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
        if quote["location"] != "active":
            details.append(("موضع العرض", STORAGE_LABELS[quote["location"]]))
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
        from morv.ui.sale_quote_actions import (STATE_ACTIONS, STORAGE_ACTIONS, QuoteHistoryDialog,
                                                QuoteStateDialog, QuoteStorageDialog)
        from morv.ui.sale_quote_documents import open_document

        revision = quote["revision_id"]
        menu = [("sale.quote.history", "سجل الإصدارات والحالات",
                 lambda: self._show_history(QuoteHistoryDialog, row_id), True, "fa6-clock-rotate-left")]
        state_icons = {"sent": "fa6-envelope", "accepted": "fa6-check",
                       "rejected": "fa6-circle-exclamation", "cancelled": "fa6-lock"}
        storage_icons = {"trash": "fa6-trash-can", "archive": "fa6-boxes-stacked",
                         "active": "fa6-arrows-rotate"}
        if self.can_edit() and quote["location"] == "active" and quote["state"] != "cancelled":
            label = "تجديد عرض منتهي" if quote["expired"] else "تعديل عرض السعر"
            menu.insert(0, ("sale.quote.edit", label, lambda: self.open_dialog(row_id), True, "fa6-pen"))
            for target in sale_quotes.allowed_states(quote["state"]):
                if target == "cancelled" and not self.session.can("sales.quote.cancel"):
                    continue
                menu.append(("sale.quote." + target, STATE_ACTIONS[target],
                             lambda state=target: self._change_state(QuoteStateDialog, quote, state),
                             True, state_icons[target]))
        if self.can_edit():
            for target in sale_quotes.storage_actions(self.session.con, self.session.user, row_id):
                if self.session.can(STORAGE_PERMISSIONS[target]):
                    menu.append(("sale.quote.storage." + target, STORAGE_ACTIONS[target],
                                 lambda location=target: self._move_storage(QuoteStorageDialog, quote, location),
                                 True, storage_icons[target]))
        self.record_feature_actions(
            [("sale.quote.document", "معاينة العرض",
              lambda: open_document(self, self.session, row_id, revision), "fa6-eye")],
            more=("المزيد", "fa6-chevron-left", menu), compact=True, spaced_icons=True)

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

    def _move_storage(self, dialog_class, quote, location):
        if not self.can_edit() or not self.session.can(STORAGE_PERMISSIONS[location]):
            return
        dlg = dialog_class(self.session, quote, location, self)
        try:
            if dlg.exec() == QDialog.DialogCode.Accepted:
                self.hide_preview()
                self.open_filter("all" if location == "active" else location)
                notify(self, "تم نقل العرض" if location != "active" else "تم استعادة العرض")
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
            if quote is not None and (quote["state"] == "cancelled" or quote["location"] != "active"):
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
