"""Sales invoices and returns: list and preview; new invoices come from the POS."""
from PySide6.QtCore import Signal
from PySide6.QtWidgets import QDialog, QStackedWidget, QTabWidget

from morv.core.money import fmt
from morv.core.text import ltr
from morv.core.whatsapp import WhatsAppError
from morv.core import old_goods as old_rules
from morv.infra import users, old_goods, quantity_corrections, sale_returns, sale_view, warranties, whatsapp_returns
from morv.ui.listpage import ListPage
from morv.ui.notifications import notify
from morv.ui.sale_quantity_correction_dialog import SaleQuantityCorrectionDialog, SaleQuantityReversalDialog
from morv.ui.sale_return_dialog import SaleReturnDialog
from morv.ui.sales_presentation import PAYMENT_LABELS
from morv.ui.widgets import muted_icon

class SalesPage(ListPage):
    cache_column_widths = True
    stretch_column = 2   # العميل: the free-text customer name, not the fixed-format invoice number
    title = "فواتير البيع والمرتجعات"
    add_label = "فاتورة بيع جديدة"
    search_placeholder = "رقم الفاتورة، اسم العميل، أو الموبايل (F2)"
    columns = [
        ("الفاتورة", lambda r: ltr(r[1])),
        ("التاريخ", lambda r: ltr(r[3])),
        ("العميل", lambda r: r[2]),
        ("الدفع", lambda r: "، ".join(PAYMENT_LABELS.get(m, m) for m in r[5].split("، ")) if r[5] else "—"),
        ("الإجمالي", lambda r: ltr(fmt(r[4]))),
        ("المرتجع", lambda r: ltr(fmt(r[6])) if r[6] else "—"),
    ]

    def can_edit(self) -> bool:
        return self._open_new is not None and self.session.can("sales.post")

    def __init__(self, session, on_new=None):
        self._open_new = on_new
        if on_new is None:
            self.add_label = None
        super().__init__(session)

    def sync_access(self):
        self.warranty_btn.setEnabled(self.can_view())
        if self.add_btn is not None:
            self.add_btn.setEnabled(self.can_edit())

    def can_view(self, con=None) -> bool:
        return self.session.can_read("sales.post", con)

    def extra_actions(self) -> list:
        self.warranty_btn = self.header_feature_action("sale.warranty.search", "الضمان", self.open_warranties,
                                                       "fa6-shield-halved")
        return [self.warranty_btn]

    def open_warranties(self) -> None:
        from morv.ui.warranty_dialogs import WarrantySearchDialog
        if self.can_view():
            WarrantySearchDialog(self.session, self).exec()

    def register_warranty(self, sale_id: int) -> None:
        from morv.ui.warranty_dialogs import register_for_sale
        if register_for_sale(self, self.session, sale_id):
            notify(self, "تم تسجيل الضمان")

    def fetch(self, con, query, filter_key, offset):
        if not self.can_view(con):
            return []
        return sale_view.list_sales(con, query, offset=offset)

    def total(self) -> str:
        if not self.can_view():
            return "لا تملك صلاحية الاطلاع على فواتير البيع"
        return f"{sale_view.count(self.session.con)} فاتورة بيع · اضغط صفًا لمعاينته وعمل مرتجع منه"

    def build_preview(self, row_id: int) -> None:
        inv = sale_view.get_sale(self.session.con, row_id)
        self.heading(f"فاتورة {inv.number}", f"العميل: {inv.customer_name}")
        self.summary_metrics([
            ("الإجمالي", ltr(fmt(inv.total))),
            ("المرتجعات", ltr(fmt(inv.returned))),
            ("الصافي", ltr(fmt(inv.total - inv.returned))),
        ])
        self.summary_section("بيانات الفاتورة", "calendar")
        details = [("تاريخ الفاتورة", ltr(inv.sale_date))]
        if inv.vehicle_plate:
            details.append(("رقم اللوحة", ltr(inv.vehicle_plate)))
        if inv.odometer is not None:
            details.append(("قراءة العداد", ltr(str(inv.odometer))))
        if inv.invoice_discount:
            details.append(("خصم على الفاتورة", ltr(fmt(inv.invoice_discount))))
        if inv.tax_enabled:
            if inv.line_discount:
                details.append(("خصم الأصناف", ltr(fmt(inv.line_discount))))
            details.extend([
                ("أساس السعر", inv.tax_basis_label),
                ("الإجمالي قبل الضريبة", ltr(fmt(inv.value_before_tax))),
                ("ضريبة القيمة المضافة", ltr(fmt(inv.tax_total))),
            ])
        for label, value in (("الموبايل", inv.customer_mobile), ("عنوان العميل", inv.customer_address),
                             ("رقم العميل الضريبي", inv.customer_tax_id), ("الكاشير", inv.cashier_name),
                             ("وقت التسجيل", inv.recorded_at), ("ملاحظات", inv.notes)):
            if value:
                details.append((label, value))
        self.summary_details(details)
        self.summary_section("وسائل الدفع", "cash")
        self.summary_details([(PAYMENT_LABELS.get(p[0], p[0]), ltr(fmt(p[1]))) for p in inv.payments])
        received = old_goods.for_sale(self.session.con, row_id)
        if received:
            self.summary_section("القديم المستلم", "inventory")
            self.summary_details([(f"{old_rules.CATEGORIES[c]} · {d} × {ltr(str(q))}", ltr(fmt(v)))
                                  for c, d, q, v in received])
        self.summary_section("تفاصيل الأصناف", "tire")
        headers = ["الصنف", "الكمية", "سعر الوحدة", "الإجمالي"]
        if inv.tax_enabled:
            headers[2] = "سعر شامل" if inv.prices_tax_inclusive else "سعر غير شامل"
            headers.extend(["الخصم", "المعاملة الضريبية", "مبلغ الضريبة"])
        rows = []
        for ln in inv.lines:
            # The posted line is shown as recorded; a corrected line adds a marked, display-only row beneath it.
            row = (f"{ln.line_no}. {ln.item_name}", ltr(str(ln.qty)), ltr(fmt(ln.unit_price)), ltr(fmt(ln.net_total)))
            if inv.tax_enabled:
                row += (ltr(fmt(ln.line_discount + ln.invoice_share)), ln.tax_label, ltr(fmt(ln.tax_amount)))
            rows.append(row)
            if ln.added_qty:
                shown = ("بعد تصحيح الكمية (للعرض)", ltr(str(ln.effective_qty)), ltr(fmt(ln.corrected_unit_price)),
                         ltr(fmt(ln.net_total)))
                rows.append(shown + (("", "", "") if inv.tax_enabled else ()))
        self.summary_records(headers, rows)
        if inv.corrections:
            self.summary_section("تصحيحات الكمية", "alert")
            self.summary_table(
                ["المستند", "الصنف", "الكمية", "التاريخ", "الحالة"],
                [(ltr(c[1]), ltr(str(c[3])), ltr(f"{quantity_corrections.history_delta(c):+d}"), ltr(c[8]),
                  "عكس" if c[2] == "reversal" else ("معكوس" if c[10] else "فعّال")) for c in inv.corrections])
        if inv.returned:
            self.summary_section("المرتجعات", "alert")
            self.summary_table(
                ["المستند", "التاريخ", "الإجمالي"],
                [(ltr(r[0]), ltr(r[1]), ltr(fmt(r[2]))) for r in inv.returns])
            reasons = [(ltr(r[0]), r[3]) for r in inv.returns if r[3]]
            if reasons:
                self.summary_details(reasons)
        specs = [
            ("sale.preview", "معاينة الطباعة", lambda: self.preview_sale(inv), "fa6-eye"),
        ]
        if self.can_return():
            specs.append(("sale.return.create", "مرتجع من الفاتورة",
                          lambda: self.open_return(row_id), "fa6-boxes-stacked"))
        if self.session.can("sales.post") and any(
                ln.qty > ln.held for ln in warranties.battery_lines(self.session.con, row_id)):
            specs.append(("sale.warranty.record", "تسجيل الضمان",
                          lambda: self.register_warranty(row_id), "fa6-shield-halved"))
        if self.can_correct_quantity():
            kinds = quantity_corrections.sale_line_kinds(self.session.con, row_id)
            if any(kinds.get(ln.sale_line_id) in quantity_corrections.SUPPORTED_KINDS for ln in inv.lines):
                specs.append(("sale.qty_correction.create", "تصحيح كمية بيع",
                              lambda: self.correct_quantity(row_id), "fa6-pen"))
            if any(c[2] == "correction" and not c[10] for c in inv.corrections):   # c[10]: already reversed
                specs.append(("sale.qty_correction.reverse", "عكس تصحيح الكمية",
                              lambda: self.reverse_quantity_correction(row_id), "fa6-clock-rotate-left"))
        if inv.returns and self.session.can_read("sales.return"):
            specs.append(("sale.whatsapp.returns", "مرتجعات الفاتورة",
                          lambda: self.preview_returns(row_id), "fa6-clock"))
        self.record_feature_actions(specs, compact=True, spaced_icons=True)

    def preview_returns(self, sale_id):
        from morv.ui.whatsapp_return_dialogs import SaleReturnsWhatsAppDialog
        from morv.ui.widgets import info

        try:
            if not whatsapp_returns.local_sale_returns(
                    self.session.con, self.session.user, sale_id, limit=1):
                raise ValueError("لا توجد مرتجعات متاحة لهذه الفاتورة")
        except ValueError as error:
            info(self, "مرتجعات الفاتورة", str(error), error=True)
            return
        dlg = SaleReturnsWhatsAppDialog(self.session, sale_id, self)
        try:
            dlg.exec()
        finally:
            dlg.deleteLater()

    def preview_whatsapp(self, sale_id, *, parent=None):
        from morv.ui.whatsapp_documents import SaleWhatsAppPreview
        from morv.ui.widgets import info

        try:
            dialog = SaleWhatsAppPreview(self.session, sale_id, parent or self)
        except WhatsAppError as error:
            info(self, "واتساب", str(error), error=True)
            return
        dialog.exec()

    def _shop(self):
        from morv.infra import shop
        return shop.load(self.session.con)

    def preview_sale(self, inv) -> None:
        from morv.infra.db.connection import DatabaseFailure
        from morv.infra.whatsapp_documents import sale_recipient
        from morv.ui import printing
        from morv.infra.email_documents import Ref
        from morv.ui.widgets import info

        shop_data = self._shop()
        def review():
            if not self.can_view():
                raise ValueError("لا تملك صلاحية الاطلاع على فواتير البيع")
            if sale_view.get_sale(self.session.con, inv.id) != inv or self._shop() != shop_data:
                raise ValueError("تغير المستند أو بيانات المحل؛ أعد فتح المعاينة")

        try:
            review()
            dialog = printing.PrintPreview(self, shop_data, printing.sale_document(inv, shop_data),
                                           allow_export=True, review=review)
        except (ValueError, LookupError, DatabaseFailure, printing.PrintError) as error:
            info(self, "معاينة الفاتورة", str(error), error=True)
            return

        whatsapp_action = None
        if self.session.can("whatsapp.communicate"):
            try:
                sale_recipient(self.session.con, self.session.user, inv.id)
            except (WhatsAppError, DatabaseFailure):
                pass
            else:
                whatsapp_action = lambda: self.preview_whatsapp(inv.id, parent=dialog)
        printing.add_reviewed_sharing(dialog, self.session, review, email_ref=Ref("sale", inv.id),
                                     whatsapp_action=whatsapp_action)
        try:
            dialog.exec()
        finally:
            dialog.deleteLater()

    def can_return(self) -> bool:
        return self.session.can("sales.return")

    def open_return(self, sale_id: int) -> None:
        if not self.can_return():
            return
        con = self.session.con
        blocked = sale_returns.corrected_block(con, sale_id)
        if blocked:
            notify(self, "المرتجع موقوف", blocked, level="warning")
            return
        dlg = SaleReturnDialog(self.session, sale_view.get_sale(con, sale_id),
                               sale_view.returnable_lines(con, sale_id),
                               sale_view.refund_methods(con, sale_id), self)
        if dlg.exec() == QDialog.DialogCode.Accepted:
            self.reload(keep_id=sale_id)
            notify(self, "تم تسجيل مرتجع البيع بنجاح")

    def can_correct_quantity(self) -> bool:
        con = self.session.con
        return (self.session.can("sales.correct_quantity") and users.is_active_manager(con, self.session.user)
                and quantity_corrections.available(con))

    def correct_quantity(self, sale_id: int) -> None:
        dlg = SaleQuantityCorrectionDialog(self.session, sale_view.get_sale(self.session.con, sale_id), self)
        if dlg.exec() == QDialog.DialogCode.Accepted:
            self.reload(keep_id=sale_id)
            notify(self, "تم ترحيل تصحيح كمية البيع")

    def reverse_quantity_correction(self, sale_id: int) -> None:
        dlg = SaleQuantityReversalDialog(self.session, sale_view.get_sale(self.session.con, sale_id), self)
        if dlg.exec() == QDialog.DialogCode.Accepted:
            self.reload(keep_id=sale_id)
            notify(self, "تم عكس تصحيح كمية البيع")

    def open_dialog(self, row_id):
        if row_id is not None:
            self.show_preview_id(row_id)
        elif self.can_edit():
            self._open_new()


class SalesWorkspace(QStackedWidget):
    """Own the invoice list, quotations and the full-page point of sale."""
    contract_needed = Signal(int)

    def __init__(self, session):
        super().__init__()
        self.session = session
        self.list_page = SalesPage(session, on_new=self.open_form)
        self.form_page = None
        self.quotes_page = None
        self.tabs = QTabWidget(self)
        self.tabs.addTab(self.list_page, muted_icon("sales"), "فواتير البيع والمرتجعات")
        self.tabs.currentChanged.connect(self._tab_changed)
        self.addWidget(self.tabs)
        self._sync_quotes_tab()

    def _sync_quotes_tab(self):
        allowed = self.session.can("sales.quote.view")
        if allowed and self.quotes_page is None:
            from morv.ui.sale_quotes_page import SaleQuotesPage
            self.quotes_page = SaleQuotesPage(self.session)
            self.tabs.addTab(self.quotes_page, muted_icon("sales"), "عروض الأسعار")
        elif not allowed and self.quotes_page is not None:
            page = self.quotes_page
            self.quotes_page = None
            self.tabs.removeTab(self.tabs.indexOf(page))
            page.hide()
            page.deleteLater()

    def _tab_changed(self, _index):
        self._sync_quotes_tab()
        self.tabs.currentWidget().refresh()

    def sync_access(self):
        self.list_page.sync_access()
        if (self.form_page is not None and self.currentWidget() is self.form_page
                and not self.session.can("sales.post") and not self.form_page._busy):
            self.show_invoice_list()

    def refresh(self):
        self.sync_access()
        self._sync_quotes_tab()
        if self.form_page is not None and self.currentWidget() is self.form_page:
            self.form_page.refresh()
        else:
            self.tabs.currentWidget().refresh()

    def open_form(self):
        """Both entry points resume the same unposted invoice; never create a second draft."""
        if not self.session.can("sales.post"):
            return False
        if self.form_page is None:
            from morv.ui.pos_page import PosPage
            self.form_page = PosPage(self.session, self)
            self.form_page.cancelled.connect(self.show_invoice_list)
            self.form_page.contract_needed.connect(self.contract_needed.emit)
            self.addWidget(self.form_page)
        elif not self.form_page._busy:
            self.form_page.refresh()
        self.setCurrentWidget(self.form_page)
        return True

    def show_invoice_list(self):
        """Return to posted invoices without discarding a hidden draft."""
        was_form = self.currentWidget() is self.form_page
        self.setCurrentWidget(self.tabs)
        self.tabs.setCurrentWidget(self.list_page)
        self.list_page.sync_access()
        if was_form:
            self.list_page.refresh()
        return self.list_page

    def open_filter(self, key):
        self.show_invoice_list().open_filter(key)

    def open_search_record(self, row_id, guard):
        """Global sales search still resolves the original posted invoices."""
        self.show_invoice_list().open_search_record(row_id, guard)
