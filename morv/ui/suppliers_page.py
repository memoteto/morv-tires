"""Suppliers screen: list, preview and add or edit dialog."""
from PySide6.QtWidgets import (
    QComboBox, QDialog, QLineEdit, QPlainTextEdit, QSpinBox,
)

from morv.core.money import MoneyError, fmt, parse_money
from morv.core.text import ltr
from morv.core.whatsapp import WhatsAppError
from morv.infra import purchase_view, suppliers
from morv.infra.suppliers import Supplier
from morv.ui.adaptive_layout import AdaptiveFields
from morv.ui.listpage import ListPage
from morv.ui.notifications import notify
from morv.ui.modal import SectionedFormModal
from morv.ui.purchase_return_dialogs import PurchaseReturnDialog, SupplierReturnsDialog
from morv.ui.purchase_vat import SupplierVatFields
from morv.ui.whatsapp_consent_field import ConsentCheckBox
from morv.ui.email_contact_field import EmailContactField
from morv.ui.whatsapp_history import can_view_history, open_history
from morv.ui.widgets import ask, field, ltr_edit, muted


class SuppliersPage(ListPage):
    cache_column_widths = True
    title = "الموردون"
    add_label = "مورد جديد"
    search_placeholder = "اسم المورد أو الموبايل (F2)"
    filters = [("all", "الكل"), ("inactive", "الموقوفون")]
    row_icon = staticmethod(lambda r: "truck")
    columns = [
        ("المورد", lambda r: r[1]),
        ("الموبايل", lambda r: ltr(r[2])),
        ("العنوان", lambda r: r[7] or "—"),
        ("السداد", lambda r: f"آجل {r[5]} يومًا" if r[5] else "نقدي"),
        ("يورّد", lambda r: suppliers.SUPPLIES.get(r[6], "")),
        ("الحالة", lambda r: "نشط" if r[4] else "موقوف"),
    ]

    def can_edit(self) -> bool:
        return self.session.can("suppliers.manage")

    def fetch(self, con, query, filter_key, offset):
        return suppliers.search(con, query, include_inactive=filter_key == "inactive", offset=offset)

    def total(self) -> str:
        return f"{suppliers.count(self.session.con)} مورد نشط"

    def build_preview(self, row_id: int) -> None:
        s = suppliers.get(self.session.con, row_id)
        self.heading(s.name, suppliers.SUPPLIES[s.supplies] + ("" if s.active else " · موقوف"))
        contact = [("الموبايل", ltr(s.mobile)), ("جهة الاتصال", s.contact_person),
                   ("العنوان", s.address)]
        if s.phone2:
            contact.insert(1, ("هاتف إضافي", ltr(s.phone2)))
        if s.email:
            contact.append(("البريد الإلكتروني", ltr(s.email)))
        self.summary_section("بيانات التواصل", "phone")
        self.summary_details(contact)
        self.summary_section("بيانات السداد", "cash")
        payment = [("السداد", (f"آجل {s.payment_days} يومًا" if s.payment_days else "نقدي") +
                    f" · {suppliers.PAY_METHODS[s.pay_method]}")]
        if s.credit_limit:
            payment.append(("حد الائتمان لنا", ltr(fmt(s.credit_limit))))
        self.summary_details(payment)
        extra = []
        if s.commercial_reg:
            extra.append(("السجل التجاري", ltr(s.commercial_reg)))
        if s.vat_status != "unknown":
            extra.append(("القيمة المضافة", suppliers.VAT_STATUSES[s.vat_status]))
            if s.vat_status == "registered":
                extra.append(("أساس السعر", "شامل الضريبة" if s.vat_prices_inclusive else "غير شامل الضريبة"))
        if s.tax_id:
            extra.append(("الرقم الضريبي", ltr(s.tax_id)))
        if s.bank_info:
            extra.append(("بيانات التحويل", ltr(s.bank_info)))
        if s.notes:
            extra.append(("ملاحظات", s.notes))
        if extra:
            self.summary_section("بيانات إضافية", "truck")
            self.summary_details(extra)
        if self.session.can_read("purchases.post") or self.session.can("items.cost_view"):
            count, total = purchase_view.supplier_totals(self.session.con, s.id)
            self.summary_metrics([("فواتير الشراء", ltr(str(count))),
                                  ("إجمالي الفواتير", f"{ltr(fmt(total))} جنيه")])
        specs = []
        if self.can_edit():
            specs.extend([
                ("supplier.edit", "تعديل", lambda: self.open_dialog(s.id), "edit"),
                ("supplier.toggle", "إيقاف" if s.active else "تفعيل", lambda: self.toggle_active(s), "fa6-lock"),
            ])
        if self.session.can("purchases.post"):
            specs.extend([
                ("supplier.return.create", "إنشاء مرتجع شراء", lambda: self.open_return(s), "fa6-boxes-stacked"),
            ])
            if not self.session.can("reports.view"):
                specs.append(("supplier.return.history", "سجل مرتجعات الشراء",
                              lambda: self.open_returns(s), "fa6-clock"))
        if self.session.can("reports.view"):
            specs.append(("supplier.statement.view", "حساب المورد", lambda: self.open_account(s), "fa6-eye"))

        communication = []
        if can_view_history(self.session, "supplier"):
            communication.append(("supplier.whatsapp.history", "سجل التواصل",
                                  lambda: open_history(self, self.session, "supplier", s.id, s.name),
                                  "fa6-clock-rotate-left"))
        from morv.ui.email_documents import can_open, open_documents
        # Treasury permission does not grant access to the full supplier statement.
        if not self.session.can("reports.view"):
            if self.can_share_payments(s):
                communication.append(("supplier.payment.documents", "إرسال سند سداد",
                                      lambda: self.open_payment_documents(s), "fa6-share-nodes"))
            elif can_open(self.session, "supplier", s.id, kinds=("supplier_payment",)):
                communication.append(("supplier.email.documents", "إرسال سند سداد",
                                      lambda: open_documents(self, self.session, "supplier", s.id,
                                                             kinds=("supplier_payment",)), "fa6-envelope"))
        self.record_feature_actions(specs + communication, compact=True, spaced_icons=True)

    def can_share_payments(self, s: Supplier):
        from morv.infra import whatsapp_shared_documents
        from morv.infra.db.connection import DatabaseFailure

        if not self.session.can("whatsapp.communicate") or not self.session.can("treasury.manage"):
            return False
        try:
            return whatsapp_shared_documents.supplier_payments_available(self.session.con, self.session.user, s.id)
        except (WhatsAppError, DatabaseFailure):
            return False

    def open_payment_documents(self, s: Supplier):
        if not self.can_share_payments(s):
            return
        dialog = SupplierReturnsDialog(self.session, s.id, s.name, self, payments_only=True)
        try:
            dialog.exec()
        finally:
            dialog.deleteLater()

    def open_return(self, s: Supplier) -> None:
        dlg = PurchaseReturnDialog(self.session, s.id, s.name, self)
        if dlg.exec() == QDialog.DialogCode.Accepted:
            self.reload(keep_id=s.id)
            notify(self, "تم تسجيل مرتجع المشتريات بنجاح", s.name)

    def open_account(self, s: Supplier) -> None:
        if not self.session.can("reports.view"):
            return
        from morv.ui.party_account_dialog import PartyAccountDialog

        dialog = PartyAccountDialog(self.session, "supplier", s.id, s.name, self)
        try:
            dialog.exec()
            if dialog.changed:
                self.reload(keep_id=s.id)
        finally:
            dialog.deleteLater()

    def open_returns(self, s: Supplier) -> None:
        SupplierReturnsDialog(self.session, s.id, s.name, self).exec()
        self.reload(keep_id=s.id)

    def toggle_active(self, s: Supplier) -> None:
        verb = "إيقاف" if s.active else "تفعيل"
        if ask(self, verb, f"{verb} المورد «{s.name}»؟", danger=s.active):
            suppliers.set_active(self.session.con, self.session.user, s.id, not s.active)
            self.reload(keep_id=s.id)
            notify(self, f"تم {verb} المورد", s.name)

    def open_dialog(self, row_id):
        if not self.can_edit():
            return
        dlg = SupplierDialog(self.session, suppliers.get(self.session.con, row_id) if row_id else None, self)
        if dlg.exec() == QDialog.DialogCode.Accepted:
            self.reload(keep_id=dlg.saved.id)
            notify(self, "تم حفظ بيانات المورد بنجاح")


class SupplierDialog(SectionedFormModal):
    def __init__(self, session, s: Supplier | None, parent=None):
        super().__init__("تعديل مورد" if s else "مورد جديد", parent, basic_icon="truck")
        self.session, self.s, self.saved = session, s, None
        self.name = QLineEdit(s.name if s else "")
        self.name.setPlaceholderText("مثال: الشركة المتحدة لتجارة الإطارات")
        self.mobile = ltr_edit("01xxxxxxxxx")
        self.mobile.setText(s.mobile if s else "")
        self.phone2 = ltr_edit("02xxxxxxxx")
        self.phone2.setText(s.phone2 if s else "")
        self.address = QLineEdit(s.address if s else "")
        self.address.setPlaceholderText("المدينة — المنطقة")
        self.notes = QPlainTextEdit(s.notes if s else "")
        self.notes.setPlaceholderText("أي معلومة تفيد عند التعامل مع المورد")
        self.notes.setFixedHeight(64)
        self.basic_fields.addWidget(field("اسم المورد *", self.name))
        self.basic_fields.addWidget(field("رقم الموبايل *", self.mobile))
        self.wa = ConsentCheckBox(session, "supplier", s, self.mobile, self.phone2)
        self.basic_fields.addWidget(self.wa)
        self.email_contact = EmailContactField(s)
        self.basic_fields.addWidget(self.email_contact)
        self.basic_fields.addWidget(field("العنوان", self.address))
        self.basic_fields.addWidget(field("ملاحظات", self.notes))

        mf = self.detail_fields
        self.contact = QLineEdit(s.contact_person if s else "")
        self.contact.setPlaceholderText("مثال: أ/ مصطفى")
        self.days = QSpinBox()
        self.days.setRange(0, 365)
        self.days.setValue(s.payment_days if s else 0)
        self.limit = ltr_edit("0.00")
        self.limit.setText(fmt(s.credit_limit) if s and s.credit_limit else "")
        self.supplies = QComboBox()
        for k, v in suppliers.SUPPLIES.items():
            self.supplies.addItem(v, k)
        self.pay = QComboBox()
        for k, v in suppliers.PAY_METHODS.items():
            self.pay.addItem(v, k)
        if s:
            self.supplies.setCurrentIndex(list(suppliers.SUPPLIES).index(s.supplies))
            self.pay.setCurrentIndex(list(suppliers.PAY_METHODS).index(s.pay_method))
        self.creg = ltr_edit("")
        self.creg.setText(s.commercial_reg if s else "")
        self.tax = ltr_edit("")
        self.tax.setText(s.tax_id if s else "")
        self.bank = ltr_edit("اسم البنك ورقم الحساب أو رقم المحفظة")
        self.bank.setText(s.bank_info if s else "")
        mf.addWidget(AdaptiveFields([
            field("اسم المسؤول / المندوب", self.contact), field("هاتف إضافي", self.phone2),
            field("مدة السداد (أيام)", self.days),
            field("حد الائتمان الممنوح لنا", self.limit),
            field("نوع التوريد", self.supplies), field("طريقة السداد المفضلة", self.pay),
            field("السجل التجاري", self.creg), field("رقم التسجيل الضريبي", self.tax),
        ]))
        hint = muted("تُستخدم مدة السداد في تقرير أعمار ديون الموردين.")
        hint.setWordWrap(True)
        mf.addWidget(hint)
        self.vat_fields = SupplierVatFields(mf, s, side_by_side=True,
                                            trailing_field=field("بيانات التحويل", self.bank))
        self.finish_sections(expanded=s and any((
            s.contact_person, s.phone2, s.payment_days, s.credit_limit, s.commercial_reg, s.tax_id, s.bank_info,
            s.vat_status != "unknown", s.supplies != "both", s.pay_method != "cash")))
        self.vat_fields.status.currentIndexChanged.connect(self.request_content_fit)
        self.add_footer("حفظ", self.save)
        self.name.setFocus()

    def save(self) -> None:
        try:
            limit = parse_money(self.limit.text()) if self.limit.text().strip() else 0
        except MoneyError as e:
            self.notice.show_message(f"حد الائتمان: {e}")
            return
        s = Supplier(self.s.id if self.s else None, self.name.text(), self.mobile.text(), self.phone2.text(),
                     self.contact.text(), self.address.text(), self.tax.text(), self.notes.toPlainText(), True,
                     self.days.value(), limit, self.supplies.currentData(), self.pay.currentData(),
                     self.creg.text(), self.bank.text(), **self.vat_fields.values())
        s.email, s.email_ok = self.email_contact.values()
        try:
            options = {**self.wa.save_options(), **self.email_contact.save_options()}
            self.saved = (suppliers.update if self.s else suppliers.create)(
                self.session.con, self.session.user, s, **options)
        except (suppliers.SupplierError, WhatsAppError) as e:
            self.notice.show_message(str(e))
            return
        self.accept()
