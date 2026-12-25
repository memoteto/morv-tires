"""Customers screen: searchable list, row preview, add and edit dialog."""
from PySide6.QtWidgets import (QComboBox, QDialog, QHBoxLayout, QLineEdit, QListWidget,
                               QPlainTextEdit, QPushButton, QSpinBox)

from morv.core.money import fmt, parse_money, MoneyError
from morv.core.text import ltr
from morv.core import validate
from morv.core.whatsapp import WhatsAppError
from morv.infra import customers, users
from morv.infra.customers import Customer, Vehicle
from morv.ui.adaptive_layout import AdaptiveFields
from morv.ui.listpage import ListPage
from morv.ui.notifications import notify
from morv.ui.modal import Modal, SectionedFormModal
from morv.ui.deposit_dialogs import DepositDialog
from morv.ui.receipt_dialogs import ReceiptDialog
from morv.ui.whatsapp_consent_field import ConsentCheckBox
from morv.ui.email_contact_field import EmailContactField
from morv.ui.whatsapp_history import can_view_history, open_history
from morv.ui.widgets import Notice, ask, field, ltr_edit, muted


class CustomersPage(ListPage):
    cache_column_widths = True
    title = "العملاء"
    add_label = "عميل جديد"
    search_placeholder = "الاسم، الموبايل، أو رقم اللوحة (F2)"
    filters = [("all", "الكل"), ("wholesale", "جملة"), ("super", "جملة الجملة"), ("inactive", "الموقوفون")]
    row_icon = staticmethod(lambda r: "user")
    columns = [
        ("العميل", lambda r: r[1]),
        ("الموبايل", lambda r: ltr(r[2])),
        ("فئة السعر", lambda r: customers.LEVELS[r[3]]),
        ("النوع", lambda r: customers.TYPES[r[4]]),
        ("المركبة", lambda r: r[5] or "—"),
        ("الحالة", lambda r: "نشط" if r[6] else "موقوف"),
    ]

    def can_edit(self) -> bool:
        return self.session.can("customers.manage")

    def fetch(self, con, query, filter_key, offset):
        level = filter_key if filter_key in ("wholesale", "super") else None
        return customers.search(con, query, level=level, only_inactive=filter_key == "inactive",
                                offset=offset)

    def total(self) -> str:
        return f"{customers.count(self.session.con)} عميل نشط · اضغط صفًا لمعاينته وكشف حسابه"

    def build_preview(self, row_id: int) -> None:
        c = customers.get(self.session.con, row_id)
        self.heading(c.name, f"{customers.TYPES[c.customer_type]} · {customers.LEVELS[c.price_level]}" + ("" if c.active else " · موقوف"))
        if c.notes:
            n = Notice()
            n.show_message(c.notes, "warn")
            self.preview_layout.addWidget(n)
        contact = [("الموبايل", ltr(c.mobile))]
        if c.mobile2:
            contact.append(("هاتف إضافي", ltr(c.mobile2)))
        if c.national_id:
            contact.append(("الرقم القومي", ltr(validate.mask_national_id(c.national_id))))
        contact.append(("العنوان", c.address))
        if c.work_place:
            contact.append(("جهة العمل", c.work_place))
        if c.email:
            contact.append(("البريد الإلكتروني", ltr(c.email)))
        self.summary_section("بيانات التواصل", "phone")
        self.summary_details(contact)
        self.summary_section("بيانات الائتمان", "cash")
        self.summary_details([
            ("حد الآجل", fmt(c.credit_limit) if c.credit_limit else "لا يُسمح بالآجل"),
            ("مدة الائتمان", f"{c.credit_days} يوم"),
        ])
        self.summary_section("المركبات", "car")
        if c.vehicles:
            self.summary_details([
                (v.title or "مركبة", " · ".join(x for x in
                 (v.plate, ltr(v.tire_front) if v.tire_front else "", v.battery) if x))
                for v in c.vehicles])
        else:
            self.summary_note("لا توجد مركبات مسجلة.")
        self.summary_section("تذكيرات الأقساط", "phone")
        self.summary_details([("السماح العام بالتذكير", "موافق" if c.whatsapp_ok else "لم يوافق")])
        self.summary_note("آخر زيارة ومواعيد الصيانة تظهر هنا في إصدار لاحق.")
        posts = self.session.can("receipts.post")
        specs = []
        if self.can_edit():
            specs.extend([
                ("customer.edit", "تعديل", lambda: self.open_dialog(c.id), "edit"),
                ("customer.toggle", "إيقاف" if c.active else "تفعيل", lambda: self.toggle_active(c), "fa6-lock"),
            ])
        statement = ("customer.statement.view", "حساب العميل", lambda: self.open_statement(c), "fa6-eye")
        if not specs:
            specs.append(statement)
        specs.extend([
            ("customer.receipt.create", "سند قبض", lambda: self.open_receipt(c), "fa6-file-pdf", posts),
            ("customer.deposit.create", "عربون", lambda: self.open_deposit(c), "fa6-file-pdf", posts),
        ])
        if self.can_edit():
            specs.append(statement)

        communication = []
        if can_view_history(self.session, "customer"):
            communication.append(("customer.whatsapp.history", "سجل التواصل",
                                  lambda: open_history(self, self.session, "customer", c.id, c.name),
                                  "fa6-clock-rotate-left"))
        self.record_feature_actions(specs + communication, compact=True, spaced_icons=True)

    def open_statement(self, c: Customer) -> None:
        self.open_documents(c)

    def open_receipt(self, c: Customer) -> None:
        dlg = ReceiptDialog(self.session, c.id, c.name, self)
        if dlg.exec() == QDialog.Accepted:
            self.reload(keep_id=c.id)
            notify(self, "تم تسجيل سند القبض بنجاح", c.name)

    def open_deposit(self, c: Customer) -> None:
        if DepositDialog(self.session, c.id, c.name, self).exec() == QDialog.Accepted:
            self.reload(keep_id=c.id)
            notify(self, "تم تسجيل عملية العربون بنجاح", c.name)

    def open_documents(self, c: Customer) -> None:
        from morv.ui.party_account_dialog import PartyAccountDialog

        dlg = PartyAccountDialog(self.session, "customer", c.id, c.name, self)
        try:
            dlg.exec()
            if dlg.changed:
                self.reload(keep_id=c.id)
        finally:
            dlg.deleteLater()

    def toggle_active(self, c: Customer) -> None:
        verb = "إيقاف" if c.active else "تفعيل"
        if ask(self, verb, f"{verb} العميل «{c.name}»؟" + (" لن يظهر في البيع." if c.active else ""), danger=c.active):
            customers.set_active(self.session.con, self.session.user, c.id, not c.active)
            self.reload(keep_id=c.id)
            notify(self, f"تم {verb} العميل", c.name)

    def open_dialog(self, row_id):
        if not self.can_edit():
            return
        dlg = CustomerDialog(self.session, customers.get(self.session.con, row_id) if row_id else None, self)
        if dlg.exec() == QDialog.DialogCode.Accepted:
            self.reload(keep_id=dlg.saved.id)
            notify(self, "تم حفظ بيانات العميل بنجاح")


class CustomerDialog(SectionedFormModal):
    release_on_close = True

    def __init__(self, session, c: Customer | None, parent=None):
        super().__init__("تعديل عميل" if c else "عميل جديد", parent, basic_icon="user",
                         details_title="بيانات التقسيط والآجل")
        self.session = session
        self.c = c
        self.saved = None
        self.vehicles: list[Vehicle] = list(c.vehicles) if c else []
        lay = self.basic_fields
        self.name = QLineEdit(c.name if c else "")
        self.name.setPlaceholderText("الاسم ثلاثي على الأقل")
        self.mobile = ltr_edit("01xxxxxxxxx")
        self.mobile.setText(c.mobile if c else "")
        self.mobile2 = ltr_edit("01xxxxxxxxx")
        self.mobile2.setText(c.mobile2 if c else "")
        self.level = QComboBox()
        for k, v in customers.LEVELS.items():
            self.level.addItem(v, k)
        self.terms_editable = users.is_active_manager(session.con, session.user)
        self.level.setEnabled(self.terms_editable)
        self.ctype = QComboBox()
        for k, v in customers.TYPES.items():
            self.ctype.addItem(v, k)
        if c:
            self.level.setCurrentIndex(list(customers.LEVELS).index(c.price_level))
            self.ctype.setCurrentIndex(list(customers.TYPES).index(c.customer_type))
        self.address = QLineEdit(c.address if c else "")
        self.notes = QPlainTextEdit(c.notes if c else "")
        self.notes.setPlaceholderText("تظهر للكاشير عند اختيار العميل في الفاتورة")
        self.notes.setFixedHeight(64)
        lay.addWidget(AdaptiveFields([
            field("اسم العميل *", self.name), field("رقم الموبايل *", self.mobile),
            field("فئة السعر", self.level, locked=not self.level.isEnabled()), field("نوع العميل", self.ctype),
        ]))
        self.wa = ConsentCheckBox(session, "customer", c, self.mobile, self.mobile2)
        lay.addWidget(self.wa)
        self.email_contact = EmailContactField(c)
        lay.addWidget(self.email_contact)
        lay.addWidget(field("العنوان", self.address))
        lay.addWidget(field("ملاحظات", self.notes))

        vh = QHBoxLayout()
        vh.addWidget(muted("المركبات"), 1)
        add_v = QPushButton("إضافة مركبة")
        add_v.clicked.connect(self.add_vehicle)
        rm_v = QPushButton("حذف المختارة")
        rm_v.clicked.connect(self.remove_vehicle)
        vh.addWidget(add_v)
        vh.addWidget(rm_v)
        lay.addLayout(vh)
        self.vlist = QListWidget()
        self.vlist.setFixedHeight(80)
        lay.addWidget(self.vlist)
        self._refresh_vehicles()

        mf = self.detail_fields
        self.national_id = ltr_edit("14 رقمًا")
        self.national_id.setText(c.national_id if c else "")
        self.work = QLineEdit(c.work_place if c else "")
        self.limit = ltr_edit("0 = لا يُسمح بالآجل")
        self.limit.setText(fmt(c.credit_limit) if c and c.credit_limit else "")
        self.days = QSpinBox()
        self.days.setRange(0, max(365, c.credit_days if c else 0))
        self.days.setValue(c.credit_days if c else 0)
        self.limit.setEnabled(self.terms_editable)
        self.days.setEnabled(self.terms_editable)
        self.tax = ltr_edit("للشركات فقط")
        self.tax.setText(c.tax_id if c else "")
        mf.addWidget(field("الرقم القومي", self.national_id))
        hint = muted("إلزامي عند إنشاء عقد تقسيط، ويُعرض مخفيًا بعد الحفظ")
        hint.setWordWrap(True)
        mf.addWidget(hint)
        self.limit_field = field("حد البيع الآجل", self.limit, locked=not self.terms_editable)
        self.limit.textChanged.connect(lambda: self.limit_field.set_error())
        mf.addWidget(AdaptiveFields([
            field("جهة العمل", self.work), field("هاتف إضافي", self.mobile2),
            self.limit_field, field("مدة السداد (أيام)", self.days, locked=not self.terms_editable),
        ]))
        mf.addWidget(field("الرقم الضريبي / السجل", self.tax))
        self.finish_sections(expanded=c and any((c.national_id, c.work_place, c.mobile2, c.credit_limit,
                                                 c.tax_id)))
        self._phone_warning = ""
        self.mobile2.editingFinished.connect(self._warn_second_phone)
        self._warn_second_phone()

        self.add_footer("حفظ", self.save)
        self.name.setFocus()

    def _warn_second_phone(self) -> None:
        names = customers.second_phone_clash(self.session.con, self.mobile2.text(), self.c.id if self.c else None)
        warning = ("الهاتف الإضافي مسجّل لعميل آخر: " + "، ".join(names) + "؛ يمكنك الحفظ مع ذلك") if names else ""
        if warning or self.notice.text() == self._phone_warning:
            self.notice.show_message(warning, "warn")
        self._phone_warning = warning

    def _refresh_vehicles(self) -> None:
        self.vlist.clear()
        for v in self.vehicles:
            self.vlist.addItem(" · ".join(x for x in (v.title, v.plate, ltr(v.tire_front) if v.tire_front else "") if x) or "مركبة")

    def add_vehicle(self) -> None:
        dlg = VehicleDialog(self)
        if dlg.exec() == QDialog.DialogCode.Accepted:
            self.vehicles.append(dlg.vehicle)
            self._refresh_vehicles()

    def remove_vehicle(self) -> None:
        i = self.vlist.currentRow()
        if i >= 0:
            del self.vehicles[i]
            self._refresh_vehicles()

    def save(self) -> None:
        # A locked box may not show the stored value (the days box stops at 365), so it is not read
        stored = self.c or Customer(None, "", "")
        limit, days, level = stored.credit_limit, stored.credit_days, stored.price_level
        if self.terms_editable:
            try:
                limit = parse_money(self.limit.text()) if self.limit.text().strip() else 0
            except MoneyError as e:
                self.more.setChecked(True)
                self.notice.show_message("")
                self.limit_field.set_error(f"حد الآجل: {e}")
                self.scroll.ensureWidgetVisible(self.limit_field)
                return
            days, level = self.days.value(), self.level.currentData()
        self.limit_field.set_error()
        c = Customer(self.c.id if self.c else None, self.name.text(), self.mobile.text(), self.mobile2.text(),
                     self.national_id.text(), self.ctype.currentData(), level, limit,
                     days, self.address.text(), self.work.text(), self.tax.text(),
                     self.notes.toPlainText(), bool(self.c and self.c.whatsapp_ok),
                     True, self.vehicles)
        c.email, c.email_ok = self.email_contact.values()
        try:
            options = {**self.wa.save_options(), **self.email_contact.save_options()}
            self.saved = (customers.update if self.c else customers.create)(
                self.session.con, self.session.user, c, **options)
        except (customers.CustomerError, WhatsAppError) as e:
            self.notice.show_message(str(e))
            return
        self.accept()


class VehicleDialog(Modal):
    def __init__(self, parent=None):
        super().__init__("مركبة", parent, size="small")
        self.vehicle = None
        lay = self.body
        self.make = QLineEdit()
        self.make.setPlaceholderText("تويوتا")
        self.model = QLineEdit()
        self.model.setPlaceholderText("كورولا")
        self.year = ltr_edit("2019")
        self.plate = QLineEdit()
        self.plate.setPlaceholderText("ق س ط 4826")
        self.tire_f = ltr_edit("205/55R16")
        self.tire_r = ltr_edit("نفس الأمامي")
        self.battery = ltr_edit("70Ah")
        self.odo = ltr_edit("84500")
        lay.addWidget(AdaptiveFields([
            field("الماركة", self.make), field("الموديل", self.model),
            field("السنة", self.year), field("رقم اللوحة", self.plate),
            field("مقاس الإطار الأمامي", self.tire_f), field("مقاس الإطار الخلفي", self.tire_r),
            field("مقاس البطارية", self.battery), field("آخر عداد كم", self.odo),
        ]))
        self.add_footer("إضافة مركبة", self.go)

    def go(self) -> None:
        if not any((self.make.text().strip(), self.model.text().strip(), self.plate.text().strip())):
            self.notice.show_message("اكتب الماركة أو الموديل أو رقم اللوحة على الأقل")
            return
        year = validate.to_latin(self.year.text().strip())
        odo = validate.to_latin(self.odo.text().strip()).replace(",", "")
        if (year and not year.isdigit()) or (odo and not odo.isdigit()):
            self.notice.show_message("السنة والعداد أرقام فقط")
            return
        try:
            customers.check_vehicle_year(int(year) if year else None)
        except customers.CustomerError as e:
            self.notice.show_message(str(e))
            return
        self.vehicle = Vehicle(self.make.text(), self.model.text(), int(year) if year else None, self.plate.text(),
                               self.tire_f.text(), self.tire_r.text(), self.battery.text(), int(odo) if odo else None)
        self.accept()
