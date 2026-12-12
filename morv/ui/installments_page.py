"""Instalments screen: the contract list, the new-contract form, and installment collection."""
import uuid
from datetime import date

from PySide6.QtCore import Qt, QTimer
from PySide6.QtWidgets import (QAbstractItemView, QCheckBox, QComboBox, QFrame, QGridLayout, QHBoxLayout, QHeaderView,
                               QLabel, QLineEdit, QPushButton, QScrollArea, QSpinBox, QStackedWidget, QTableView,
                               QVBoxLayout, QWidget)

from morv.core import installment_tax as tax_calc
from morv.core import installments as calc
from morv.core.money import MoneyError, fmt, parse_money
from morv.core.text import ltr
from morv.core.whatsapp import WhatsAppError
from morv.infra import installment_tax, installment_view, installments, tax_settings, whatsapp_reminders
from morv.infra.installments import ContractError, Guarantor
from morv.infra import installment_clauses, interest_review, interest_reversal
from morv.ui import summary_widgets, tokens
from morv.ui.adaptive_layout import AdaptiveFields, AdaptiveTableColumns, scroll_content
from morv.ui.installment_clause_dialog import ClauseControl
from morv.ui.interest_dialogs import InterestRecognitionDialog, ReverseInterestDialog
from morv.ui.listpage import PAGE, ListPage
from morv.ui.table_model import TupleModel
from morv.ui.notifications import notify
from morv.ui.workers import run_async
from morv.ui.widgets import (DateEdit, Notice, card, deferred_button, field, kpi_tile, ltr_edit, muted,
                              primary_button, ro_field)

DOWN_METHODS = (("cash", "نقدي"), ("card", "بطاقة / ماكينة POS"), ("transfer", "تحويل / محفظة"))
COLLECT_METHODS = (("cash", "نقدي"), ("card", "بطاقة / ماكينة POS"), ("transfer", "تحويل / محفظة"),
                   ("wallet", "محفظة"))
RELATIONS = ("قريب", "زميل عمل", "صديق", "أخرى")


class InstallmentsPage(QStackedWidget):
    def __init__(self, session, parent=None):
        super().__init__(parent)
        self.session = session
        self.list_page = ContractsPage(session, self)
        self.refresh = self.list_page.refresh
        self.form_page = None
        self.collect_page = None
        self.addWidget(self.list_page)

    def open_form(self, sale: tuple) -> None:
        if self.session.readonly:
            return
        if self.form_page is not None:
            self.removeWidget(self.form_page)
            self.form_page.deleteLater()
        self.form_page = ContractForm(self.session, sale, self)
        self.addWidget(self.form_page)
        self.setCurrentWidget(self.form_page)

    def open_form_for_sale(self, sale_id: int) -> None:
        try:
            sale = installment_view.invoice_for_contract(self.session.con, sale_id)
        except LookupError as e:
            self.setCurrentWidget(self.list_page)
            self.list_page.notice.show_message(str(e), "warn")
            return
        self.open_form(sale)

    def open_collect(self, contract_id: int) -> None:
        if self.session.readonly:
            return
        if self.collect_page is not None:
            self.removeWidget(self.collect_page)
            self.collect_page.deleteLater()
        self.collect_page = CollectPage(self.session, self, contract_id)
        self.addWidget(self.collect_page)
        self.setCurrentWidget(self.collect_page)

    def back_to_list(self, keep_id: int | None = None) -> None:
        self.setCurrentWidget(self.list_page)
        self.list_page.reload(keep_id=keep_id)
        self.list_page.refresh_interest_actions()


KPI_TILES = (("late", "متأخر"), ("today", "مستحق اليوم"), ("week", "خلال 7 أيام"), ("active", "المتبقي على العقود النشطة"))


class ContractsPage(ListPage):
    cache_column_widths = True
    title = "التقسيط والتحصيل"
    add_label = "عقد تقسيط جديد"
    search_placeholder = "اسم العميل أو رقم الموبايل (F2)"
    filters = [("all", "الكل"), ("reminders", "تذكيرات اليوم")]
    columns = [
        ("العميل", lambda r: r[2]),
        ("العقد", lambda r: ltr(r[1])),
        ("الاستحقاق", lambda r: ltr(r[4]) if r[4] else "—"),
        ("المطلوب الآن", lambda r: ltr(fmt(r[5])) if r[5] else "—"),
        ("الحالة", lambda r: r[6]),
        ("السداد", lambda r: r[7]),
        ("المتبقي على العقد", lambda r: ltr(fmt(r[8]))),
    ]

    def __init__(self, session, stack=None):
        self.stack = stack
        self.notice = Notice()
        self._kpis = None
        self._reminder_count = None
        self._kpi_values: dict[str, tuple] = {}
        self._kpi_buttons: dict[str, QPushButton] = {}
        super().__init__(session)       # Qt refuses attributes set before its own init
        self._interest_generation = 0
        self._interest_running = False
        self._interest_through = None
        self._interest_calendar = QTimer(self)
        self._interest_calendar.setInterval(60_000)
        self._interest_calendar.timeout.connect(self._check_interest_month)
        self._interest_calendar.start()
        self.refresh_interest_actions()

    def can_edit(self, con=None) -> bool:
        return self.session.can("installments.manage", con)

    def extra_header(self) -> QWidget:
        box = QWidget()
        col = QVBoxLayout(box)
        col.setContentsMargins(0, 0, 0, 0)
        col.setSpacing(10)
        col.addWidget(self.notice)
        grid = QGridLayout()
        grid.setSpacing(10)
        for i, (key, title) in enumerate(KPI_TILES):
            btn, value, sub = kpi_tile(title, clickable=True, initial="0")
            btn.clicked.connect(lambda _c=False, k=key: self._pick_kpi(k))
            self._kpi_values[key] = (value, sub)
            self._kpi_buttons[key] = btn
            grid.addWidget(btn, 0, i)
        col.addLayout(grid)
        return box

    def extra_actions(self) -> list:
        self.interest_btn = QPushButton("اعتراف بفوائد الأشهر المنتهية")
        self.interest_btn.clicked.connect(self.recognise_interest)
        self.reverse_interest_btn = QPushButton("عكس اعتراف بفائدة")
        self.reverse_interest_btn.clicked.connect(self.reverse_interest)
        # Never show before the layout owns the buttons, or before eligibility is known.
        self.interest_btn.hide()
        self.reverse_interest_btn.hide()
        return [self.interest_btn, self.reverse_interest_btn]

    def refresh(self) -> None:
        super().refresh()
        self.refresh_interest_actions()

    def _check_interest_month(self) -> None:
        if self.isVisible() and self._interest_through != interest_review.default_through():
            self.refresh_interest_actions()

    def refresh_interest_actions(self) -> None:
        """Refresh only on entry, relevant operations or a month change, not on every search."""
        self._interest_generation += 1
        self._interest_through = interest_review.default_through()
        self.interest_btn.hide()
        self.reverse_interest_btn.hide()
        if not self._interest_running:
            self._start_interest_check()

    def _start_interest_check(self) -> None:
        if not self.can_edit():
            return
        generation, through = self._interest_generation, self._interest_through
        self._interest_running = True

        def fetch(con):
            if not self.can_edit(con):
                return False, False
            return (interest_review.has_dialog_items(con, through),
                    interest_reversal.has_reversible(con))

        def deliver(result, error):
            self._interest_running = False
            if generation != self._interest_generation:
                self._start_interest_check()
                return
            if not self.can_edit():
                return
            if error:
                # Unknown is not empty: retain authorised access rather than hide work on a read failure.
                self.notice.show_message("تعذّر التحقق من حالة فوائد التقسيط؛ أعد فتح القسم للمراجعة.", "warn")
                result = True, True
            pending, reversible = result
            self.interest_btn.setVisible(pending)
            self.reverse_interest_btn.setVisible(reversible)

        run_async(fetch, deliver, self, self.session.con)

    def reverse_interest(self) -> None:
        if not self.session.can("installments.manage", self.session.con):
            self.notice.show_message("لا تملك صلاحية الاعتراف بفوائد التقسيط")
            return
        dlg = ReverseInterestDialog(self.session, self)
        accepted = dlg.exec()
        if accepted and dlg.saved:
            self.notice.show_message("")
            notify(self, "تم عكس الاعتراف", "الشهر جاهز للاعتراف من جديد")
        self.refresh_interest_actions()

    def recognise_interest(self) -> None:
        if not self.session.can("installments.manage", self.session.con):
            self.notice.show_message("لا تملك صلاحية الاعتراف بفوائد التقسيط")
            return
        dlg = InterestRecognitionDialog(self.session, self)
        accepted = dlg.exec()
        if accepted and dlg.saved:
            self.notice.show_message("")
            notify(self, "تم الاعتراف بالفوائد", f"رُحِّلت فوائد {dlg.saved.posted} شهر")
        # Even a partially successful batch may close with Rejected.
        self.refresh_interest_actions()

    def _pick_kpi(self, key: str) -> None:
        self.set_filter("all" if self.filter_key == key else key)

    def set_filter(self, key, **kwargs) -> None:
        for k, b in self._kpi_buttons.items():
            b.setChecked(k == key)
        super().set_filter(key, **kwargs)

    def fetch(self, con, query, filter_key, offset):
        if not self.session.can_read("installments.manage", con):
            return []
        if filter_key == "reminders":
            view = whatsapp_reminders.reminder_list_view(con, self.session.user, query=query,
                                                         limit=PAGE, offset=offset)
        else:
            view = installment_view.list_view(con, query=query, filter_key=filter_key or "all",
                                              limit=PAGE, offset=offset)
        rows = _RowsWithKpis(
            (r.contract_id, r.number, r.customer_name, r.customer_mobile, r.next_due, r.amount_now,
             r.status, r.progress_text, r.remaining_total, r.can_collect) for r in view.rows)
        rows.kpis = view.kpis
        rows.reminder_count = view.reminder_count
        return rows

    def on_loaded(self, rows: list) -> None:
        self._reminder_count = getattr(rows, "reminder_count", None)
        k = self._kpis = getattr(rows, "kpis", None)
        if k is None:
            return
        self._kpi_values["late"][0].setText(ltr(fmt(k.late_amount)))
        self._kpi_values["late"][1].setText(f"{k.late_count} عقدًا")
        self._kpi_values["today"][0].setText(ltr(fmt(k.today_amount)))
        self._kpi_values["today"][1].setText(f"{k.today_count} عقدًا")
        self._kpi_values["week"][0].setText(ltr(fmt(k.week_amount)))
        self._kpi_values["week"][1].setText(f"{k.week_count} عقدًا")
        self._kpi_values["active"][0].setText(ltr(fmt(k.active_amount)))
        self._kpi_values["active"][1].setText(f"{k.active_count} عقدًا")

    def total(self) -> str:
        if not self.session.can_read("installments.manage"):
            return "لا تملك صلاحية الاطلاع على عقود التقسيط"
        if self.filter_key == "reminders" and self._reminder_count is not None:
            return f"{ltr(str(self._reminder_count))} عقد للتذكير اليوم"
        waiting = len(installment_view.invoices_without_contract(self.session.con))
        text = f"{installment_view.count(self.session.con)} عقد تقسيط"
        return f"{text} · {waiting} فاتورة بلا عقد" if waiting else text

    def build_preview(self, row_id: int) -> None:
        c = installment_view.get_contract(self.session.con, row_id)
        self.heading(ltr(c.number), f"{c.customer_name} · {ltr(c.customer_mobile)}")
        paid = installment_view.collection_view(self.session.con, row_id)
        self.summary_metrics([
            ("إجمالي الأقساط", ltr(fmt(sum(r.amount for r in paid.rows)))),
            ("المحصّل", ltr(fmt(paid.paid_total))),
            ("المتبقي", ltr(fmt(paid.remaining_total))),
        ])
        self.summary_section("بيانات العقد", "calendar")
        details = [
            ("فاتورة البيع", ltr(c.sale_number)),
            ("تاريخ العقد", ltr(c.contract_date)),
            ("الثمن النقدي (قيمة البضاعة)", ltr(fmt(c.cash_price))),
            ("الدفعة المقدمة", ltr(fmt(c.down))),
            ("أصل المبلغ المموّل", ltr(fmt(c.financed))),
            ("إجمالي ثمن البيع بالتقسيط", ltr(fmt(c.contract_total))),
            (f"عائد التقسيط عن كامل المدة {ltr(f'{c.rate_bp / 100:g}%')}", ltr(fmt(c.markup))),
        ]
        if c.interest_tax:
            how = "موزعة على الأقساط" if c.tax_collection == "monthly" else "دُفعت عند التعاقد"
            details.append((f"ضريبة الفوائد ({how})", ltr(fmt(c.interest_tax))))
            details.append(("إجمالي ما سيدفعه العميل", ltr(fmt(c.customer_total))))
        if c.guarantor_name:
            details.append(("الضامن", c.guarantor_name))
        self.summary_details(details)
        primary = None
        if self.can_edit() and self.stack is not None:
            btn = primary_button("تحصيل قسط")
            btn.clicked.connect(lambda: self.stack.open_collect(row_id))
            try:
                whatsapp_reminders.reminder_recipient(self.session.con, self.session.user, row_id)
            except WhatsAppError:
                primary = btn
            else:
                self.record_feature_action("installment.whatsapp.reminder", "تذكير عبر واتساب",
                                           lambda: self.preview_whatsapp(row_id),
                                           "fa6-whatsapp", beside=btn, spaced_icon=True)
        specs = []
        if self.can_edit():
            specs.append(("installment.receipts.history", "كشف حساب العقد",
                          lambda: self.preview_receipts(row_id), "fa6-clock"))
        else:
            specs.append(("installment.statement.print", "كشف حساب العقد",
                          lambda: self.preview_statement(row_id), "fa6-file-pdf"))
        self.record_feature_actions(specs, more=("عرض المستند", "fa6-file-pdf", [
            ("installment.contract.print", "العقد فقط", lambda: self.preview_contract(row_id), True),
            ("installment.original_schedule.print", "جدول الأقساط الأصلي",
             lambda: self.preview_original_schedule(row_id), True),
            ("installment.bundle.print", "العقد مع جدول الأقساط الأصلي",
             lambda: self.preview_contract(row_id, combined=True), True),
        ]), primary=primary, spaced_icons=True)

    def _open_contract_document(self, contract_id, load, render, kind):
        from morv.infra import shop
        from morv.infra.db.connection import DatabaseFailure
        from morv.ui import print_doc, printing
        from morv.infra.email_documents import Ref
        from morv.ui.email_documents import add_email_ref, can_open, open_documents
        from morv.ui.whatsapp_documents import add_installment_whatsapp
        from morv.ui.widgets import info
        if not self.session.can_read("installments.manage"):
            return
        data = load(self.session.con, contract_id)
        identity = print_doc.a4_identity(shop.load(self.session.con))

        def review():
            if (not self.session.can_read("installments.manage")
                    or load(self.session.con, contract_id) != data
                    or print_doc.a4_identity(shop.load(self.session.con)) != identity):
                raise printing.PrintError("تغير المستند أو صلاحية عرضه؛ أعد فتحه")

        try:
            review()
            dialog = printing.PrintPreview(self, identity, render(data), allow_export=True, review=review)
        except (printing.PrintError, DatabaseFailure, ValueError, LookupError, OSError) as error:
            info(self, "المستند", str(error), error=True)
            return
        try:
            add_installment_whatsapp(dialog, self.session, kind, contract_id, review)
            add_email_ref(dialog, self.session, Ref(kind, contract_id), review)
            # Preserve access to the original schedule, reminders and other posted documents.
            if can_open(self.session, "installment_schedule", contract_id, exclude_kinds=(kind,)):
                def email_other():
                    review()
                    open_documents(dialog, self.session, "installment_schedule", contract_id,
                                   exclude_kinds=(kind,))
                dialog.add_send_action("مستندات أخرى بالبريد", email_other)
            dialog.exec()
        finally:
            dialog.deleteLater()

    def preview_statement(self, contract_id):
        from morv.ui import printing
        self._open_contract_document(contract_id, installment_view.collection_view,
                                     printing.installment_statement_document, "installment_schedule")

    def preview_contract(self, contract_id, *, combined=False):
        from morv.ui import printing
        self._open_contract_document(contract_id, installment_view.get_contract,
                                     lambda contract: printing.installment_contract_document(contract, combined=combined),
                                     "installment_bundle" if combined else "installment_contract")

    def preview_original_schedule(self, contract_id):
        from morv.ui import printing
        self._open_contract_document(contract_id, installment_view.get_contract,
                                      printing.installment_schedule_document, "installment_original_schedule")

    def preview_receipts(self, contract_id):
        from morv.ui.whatsapp_receipt_dialogs import InstallmentReceiptsDialog
        from morv.ui.widgets import info

        if not self.can_edit():
            info(self, "سجل التحصيلات", "لا تملك صلاحية عرض التحصيلات", error=True)
            return
        dialog = InstallmentReceiptsDialog(self.session, contract_id, self)
        try:
            dialog.exec()
        finally:
            dialog.deleteLater()

    def preview_whatsapp(self, contract_id):
        from morv.ui.whatsapp_reminder_dialog import ReminderWhatsAppPreview
        from morv.ui.widgets import info

        try:
            dialog = ReminderWhatsAppPreview(self.session, contract_id, self)
        except WhatsAppError as error:
            info(self, "واتساب", str(error), error=True)
            return
        dialog.exec()

    def open_dialog(self, row_id):
        if row_id is not None:
            self.show_preview_id(row_id)
            return
        if not self.can_edit() or self.stack is None:
            return
        waiting = installment_view.invoices_without_contract(self.session.con)
        if not waiting:
            notify(self, "لا توجد فاتورة بانتظار عقد تقسيط",
                   "رحّل فاتورة بوسيلة التقسيط أولًا من نقطة البيع.", level="info")
            return
        self.stack.open_form(waiting[0])


class ContractForm(QWidget):
    def __init__(self, session, sale, stack, parent=None):
        super().__init__(parent)
        self.session = session
        self.sale = sale
        self.stack = stack
        self.posted = None
        self._busy = False
        self._request_key = uuid.uuid4().hex
        self._terms = None
        self._itax = None
        self.clauses = installment_clauses.load(session.con)

        self.buyer_nid = installment_view.buyer_national_id(session.con, sale[0])
        outer = QVBoxLayout(self)
        outer.setContentsMargins(16, 12, 16, 12)
        outer.setSpacing(tokens.LAYOUT["pane_gap"])
        self.notice = Notice()
        outer.addWidget(self._header())
        outer.addWidget(self.notice)
        inner = QWidget()
        root = QVBoxLayout(inner)
        root.setContentsMargins(0, 0, 0, 0)
        root.setSpacing(tokens.LAYOUT["pane_gap"])
        primary = QWidget()
        primary.setLayout(self._left())
        summary = QWidget()
        summary.setLayout(self._right())
        root.addWidget(AdaptiveFields((primary, summary), minimum_width=0, column_weights=(3, 2)))
        root.addWidget(self._schedule(), 1)
        self.form_scroll = scroll_content(inner)
        outer.addWidget(self.form_scroll, 1)
        footer = QHBoxLayout()
        footer.addStretch(1)
        footer.addWidget(self.post_btn)
        outer.addLayout(footer)
        self.recompute()

    def _header(self) -> QFrame:
        w = QFrame()
        h = QHBoxLayout(w)
        h.setContentsMargins(0, 0, 0, 0)
        title = QLabel("عقد بيع بالتقسيط")
        title.setObjectName("cardTitle")
        back = QPushButton("رجوع للقائمة")
        back.clicked.connect(lambda: self.stack.back_to_list())
        h.addWidget(title)
        h.addWidget(muted(f"من فاتورة البيع {ltr(self.sale[1])}"))
        h.addStretch(1)
        h.addWidget(back)
        return w

    def _left(self) -> QVBoxLayout:
        col = QVBoxLayout()
        col.setSpacing(12)

        client_box, client_lay = card("بيانات المشتري والضامن", compact=True)
        self.national_id = ltr_edit("14 رقمًا")
        self.national_id.setText(self.buyer_nid)
        self.national_id.setReadOnly(bool(self.buyer_nid))
        client_lay.addWidget(AdaptiveFields((
            ro_field("المشتري", self.sale[2]),
            ro_field("الموبايل", ltr(self.sale[5]), is_ltr=True),
            field("الرقم القومي *", self.national_id),
        ), max_columns=3, minimum_width=132))

        self.has_guarantor = QCheckBox("إضافة ضامن (اختياري)")
        self.has_guarantor.toggled.connect(self._toggle_guarantor)
        client_lay.addWidget(self.has_guarantor)
        self.guarantor = QFrame()
        g = QGridLayout()
        g.setSpacing(10)
        self.g_name = QLineEdit()
        self.g_mobile = ltr_edit("01xxxxxxxxx")
        self.g_nid = ltr_edit("14 رقمًا")
        self.g_relation = QComboBox()
        self.g_relation.addItems(RELATIONS)
        g.addWidget(field("اسم الضامن", self.g_name), 0, 0)
        g.addWidget(field("موبايل الضامن", self.g_mobile), 0, 1)
        g.addWidget(field("الرقم القومي للضامن", self.g_nid), 1, 0)
        g.addWidget(field("الصلة بالعميل", self.g_relation), 1, 1)
        gl = QVBoxLayout(self.guarantor)
        gl.setContentsMargins(0, 0, 0, 0)
        gl.addLayout(g)
        self.guarantor.setVisible(False)
        client_lay.addWidget(self.guarantor)
        col.addWidget(client_box)

        terms_box, terms_lay = card("شروط التقسيط", compact=True)
        self.contract_date = DateEdit()
        self.contract_date.setText(max(date.today().isoformat(), self.sale[3]))
        self.rate = ltr_edit("مثال: 15")
        self.rate.setText("15")
        self.rate.textChanged.connect(self.recompute)
        self.down = ltr_edit("0.00")
        self.down.setText("0.00")
        self.down.textChanged.connect(self.recompute)
        self.months = QSpinBox()
        self.months.setRange(calc.MIN_MONTHS, calc.MAX_MONTHS)
        self.months.setValue(10)
        self.months.valueChanged.connect(self.recompute)
        self.first_due = DateEdit(allow_future=True)
        self.first_due.setText(calc.add_months(self.contract_date.text(), 1))
        self.first_due.textChanged.connect(self.recompute)
        self.down_method = QComboBox()
        for key, label in DOWN_METHODS:
            self.down_method.addItem(label, key)
        self.down_field = field("طريقة السداد عند التعاقد" if self._tax_is_active()
                                else "طريقة سداد المقدم", self.down_method)
        self.rate.setMaximumWidth(160)
        self.down.setMaximumWidth(160)
        self.months.setMaximumWidth(100)
        self.first_due.setMaximumWidth(160)
        self.contract_date.setMaximumWidth(160)
        fields = [
            ro_field("الثمن النقدي (قيمة البضاعة)", f"{ltr(fmt(self.sale[4]))} جنيه", is_ltr=True),
            field("تاريخ العقد", self.contract_date),
            field("نسبة عائد التقسيط (%)", self.rate),
            field("الدفعة المقدمة", self.down),
            field("مدة التقسيط (شهر)", self.months),
            field("استحقاق أول قسط", self.first_due),
            self.down_field,
        ]
        terms_lay.addWidget(muted("نسبة العائد عن كامل مدة التقسيط، وليست نسبة سنوية."))
        self.tax_collection = QComboBox(self)
        self.tax_collection.addItem("تُحصَّل كاملة عند التعاقد (الافتراضي)", tax_calc.UPFRONT)
        self.tax_collection.addItem("موزعة على الأقساط الشهرية", tax_calc.MONTHLY)
        if self._tax_is_active():
            fields.append(field("طريقة تحصيل ضريبة الفوائد", self.tax_collection))
            self.tax_collection.currentIndexChanged.connect(self.recompute)
        else:
            self.tax_collection.hide()
        terms_lay.addWidget(AdaptiveFields(fields, max_columns=3, minimum_width=150))
        col.addWidget(terms_box)
        col.addStretch(1)
        return col

    def _schedule(self):
        sched_box, sched_lay = card("جدول سداد الأقساط الشهرية", compact=True)
        self.model = TupleModel([
            ("م", lambda r: ltr(str(r[0]))),
            ("تاريخ الاستحقاق", lambda r: ltr(r[1])),
            ("قيمة القسط", lambda r: ltr(fmt(r[2]))),
            ("أصل القسط", lambda r: ltr(fmt(r[3]))),
            ("عائد القسط", lambda r: ltr(fmt(r[4]))),
            *([("منها ضريبة", lambda r: ltr(fmt(r[6])) if r[6] else "—")] if self._tax_is_active() else []),
            ("الرصيد المتبقي", lambda r: ltr(fmt(r[5]))),
        ])
        self.view = QTableView()
        self.view.setModel(self.model)
        self.view.setSelectionBehavior(QAbstractItemView.SelectionBehavior.SelectRows)
        self.view.setEditTriggers(QAbstractItemView.EditTrigger.NoEditTriggers)
        self.view.setAlternatingRowColors(True)
        self.view.verticalHeader().setVisible(False)
        self.schedule_columns = AdaptiveTableColumns(
            self.view, {i: 1 for i in range(1, self.model.columnCount())}, {},
            multiline_rows=False, compact_columns={0: None})
        self.view.setShowGrid(False)
        self.view.verticalHeader().setDefaultSectionSize(tokens.LAYOUT["summary_table_row_height"])
        summary_widgets.fit_table_rows(self.view)
        sched_lay.addWidget(self.view)
        self.diff_hint = muted("فرق القروش يُجمع في القسط الأخير.")
        sched_lay.addWidget(self.diff_hint)
        return sched_box

    def _right(self) -> QVBoxLayout:
        col = QVBoxLayout()
        col.setSpacing(12)
        summary_card, inner = card("ملخص العقد", compact=True)
        self.monthly_label = QLabel()
        self.monthly_label.setObjectName("cardTitle")
        inner.addWidget(self.monthly_label)
        grid = QGridLayout()
        self.summary = {}
        for row, key in enumerate(("الثمن النقدي (قيمة البضاعة)", "الدفعة المقدمة", "أصل المبلغ المموّل", "إجمالي عائد التقسيط",
                                   "العائد الشهري", "إجمالي الأقساط", "إجمالي ثمن البيع بالتقسيط")):
            value = QLabel()
            self.summary[key] = value
            grid.addWidget(muted(key), row, 0)
            grid.addWidget(value, row, 1, alignment=Qt.AlignmentFlag.AlignLeading)
        self.tax_title = muted("ضريبة الفوائد (تُدفع عند التعاقد)")
        self.tax_value = QLabel()
        grid.addWidget(self.tax_title, 7, 0)
        grid.addWidget(self.tax_value, 7, 1, alignment=Qt.AlignmentFlag.AlignLeading)
        self.signing_title = muted("المطلوب تحصيله عند التعاقد")
        self.signing_value = QLabel()
        self.total_title = muted("إجمالي ما سيدفعه العميل")
        self.total_value = QLabel()
        for row, (title, value) in enumerate(((self.signing_title, self.signing_value),
                                              (self.total_title, self.total_value)), 8):
            grid.addWidget(title, row, 0)
            grid.addWidget(value, row, 1, alignment=Qt.AlignmentFlag.AlignLeading)
        self._tax_widgets = (self.tax_title, self.tax_value, self.signing_title, self.signing_value,
                             self.total_title, self.total_value)
        for widget in self._tax_widgets:
            widget.hide()
        inner.addLayout(grid)
        col.addWidget(summary_card)

        conditions, body = card("الشروط التعاقدية", compact=True)
        self.clause_control = ClauseControl("مراجعة البنود", lambda: self.clauses, self._set_clauses, self)
        body.addWidget(self.clause_control)
        col.addWidget(conditions)
        self.post_btn = primary_button("اعتماد العقد")
        self.post_btn.clicked.connect(self.post)
        col.addStretch(1)
        return col

    def _set_clauses(self, clauses):
        self.clauses = clauses

    def _collection(self) -> str:
        return self.tax_collection.currentData() or tax_calc.UPFRONT

    def _tax_is_active(self) -> bool:
        return tax_settings.installment_tax_active(self.session.con)

    def _toggle_guarantor(self, on: bool) -> None:
        self.guarantor.setVisible(on)

    def _rate_bp(self) -> int:
        text = (self.rate.text() or "").strip()
        try:
            return parse_money(text)      # a percentage with two decimals is basis points
        except MoneyError as e:
            raise ValueError("نسبة عائد التقسيط غير صالحة") from e

    def recompute(self, *_args) -> None:
        self._terms = None
        self._itax = None
        try:
            terms = calc.plan(self.sale[4], parse_money(self.down.text() or "0"), self._rate_bp(),
                              self.months.value(), self.first_due.text().strip())
        except (calc.InstalmentError, MoneyError, ValueError) as e:
            self.model.reset_rows([])
            summary_widgets.fit_table_rows(self.view)
            self._show_summary(None)
            self.notice.show_message(str(e), "warn")
            self.post_btn.setEnabled(False)
            return
        try:
            self._itax = installment_tax.quote(
                self.session.con, sale_id=self.sale[0], sale_date=self.sale[3],
                financed=terms.financed, gross=terms.cash_price, markup=terms.markup, months=terms.months)
        except tax_calc.InterestTaxError as e:
            self._itax = None
            self._show_summary(terms)
            self.notice.show_message(str(e), "warn")
            self.post_btn.setEnabled(False)
            return
        self._terms = terms
        needs_tax = bool(self._itax and self._itax.tax and self._collection() == tax_calc.UPFRONT)
        self.down_field.setVisible(bool(terms.down or needs_tax))
        self.notice.show_message("")
        self.post_btn.setEnabled(True)
        shares = (tax_calc.split_monthly(self._itax.tax, terms.months)
                  if self._itax and self._collection() == tax_calc.MONTHLY else (0,) * terms.months)
        self.model.reset_rows([(r.no, r.due_date, r.amount + s, r.principal, r.markup,
                                r.balance_after + sum(shares[i + 1:]), s)
                               for i, (r, s) in enumerate(zip(terms.rows, shares, strict=True))])
        summary_widgets.fit_table_rows(self.view)
        self.schedule_columns.schedule()
        self._show_summary(terms)

    def _show_summary(self, terms) -> None:
        if terms is None:
            self.monthly_label.setText("—")
            for label in self.summary.values():
                label.setText("—")
            self._itax = None
        for widget in self._tax_widgets:
            widget.setVisible(self._itax is not None)
        monthly = terms.monthly if terms else 0
        if self._itax is not None and terms is not None:
            collection = self._collection()
            signing, total = tax_calc.customer_figures(terms.down, self._itax.tax, terms.contract_total, collection)
            if collection == tax_calc.MONTHLY:
                monthly += self._itax.tax // terms.months
            self.tax_title.setText("ضريبة الفوائد (تُقيَّد كاملة عند التعاقد)")
            self.tax_value.setText(f"{ltr(fmt(self._itax.tax))} جنيه")
            self.signing_value.setText(f"{ltr(fmt(signing))} جنيه")
            self.total_value.setText(f"{ltr(fmt(total))} جنيه")
        if terms is None:
            return
        self.monthly_label.setText(f"القسط الشهري: {ltr(fmt(monthly))} جنيه × {ltr(str(terms.months))}")
        shown = {
            "الثمن النقدي (قيمة البضاعة)": terms.cash_price,
            "الدفعة المقدمة": terms.down,
            "أصل المبلغ المموّل": terms.financed,
            "إجمالي عائد التقسيط": terms.markup,
            "العائد الشهري": terms.markup // terms.months,
            "إجمالي الأقساط": terms.instalments_total + (
                self._itax.tax if self._itax and self._collection() == tax_calc.MONTHLY else 0),
            "إجمالي ثمن البيع بالتقسيط": terms.contract_total,
        }
        for key, value in shown.items():
            self.summary[key].setText(f"{ltr(fmt(value))} جنيه")

    def post(self) -> None:
        if self._busy or self._terms is None:
            return
        if not self.national_id.text().strip():
            self.notice.show_message("الرقم القومي مطلوب لاعتماد العقد")
            self.form_scroll.ensureWidgetVisible(self.national_id)
            self.national_id.setFocus()
            return
        self._busy = True
        self.post_btn.setEnabled(False)
        g = Guarantor(self.g_name.text(), self.g_mobile.text(), self.g_nid.text(),
                      self.g_relation.currentText()) if self.has_guarantor.isChecked() else None
        try:
            self.posted = installments.post_contract(
                self.session.con, self.session.user, request_key=self._request_key, sale_id=self.sale[0],
                down=self._terms.down, rate_bp=self._terms.rate_bp, months=self._terms.months,
                first_due=self.first_due.text().strip(), national_id=self.national_id.text(),
                down_method=self.down_method.currentData() if self._terms.down else None,
                contract_date=self.contract_date.text().strip(), guarantor=g,
                tax_method=(self.down_method.currentData() if self._itax and self._itax.tax
                            and self._collection() == tax_calc.UPFRONT else None),
                tax_collection=self._collection(),
                expected_tax=self._itax.tax if self._itax else None, clauses=self.clauses)
        except ContractError as e:
            self.notice.show_message(f"لم يُعتمد العقد: {e}")
        except Exception as e:      # the engine is atomic, so nothing half-written remains
            self.notice.show_message(f"تعذّر الاعتماد ولم يُحفظ شيء ({type(e).__name__}).")
        else:
            self.stack.back_to_list(keep_id=self.posted.id)
            notify(self.stack, "تم اعتماد عقد التقسيط بنجاح")
        finally:
            self._busy = False
            self.post_btn.setEnabled(True)


class CollectPage(QWidget):
    def __init__(self, session, stack, contract_id, parent=None):
        super().__init__(parent)
        self.session = session
        self.stack = stack
        self.contract_id = contract_id
        self._busy = False
        self._request_key = uuid.uuid4().hex
        self.view_data: installment_view.CollectionView | None = None

        # The stats row + schedule table are taller than the default window; scroll rather than overlap.
        scroll = QScrollArea(self)
        scroll.setWidgetResizable(True)
        scroll.setFrameShape(QFrame.Shape.NoFrame)
        inner = QWidget()
        scroll.setWidget(inner)
        outer = QVBoxLayout(self)
        outer.setContentsMargins(0, 0, 0, 0)
        outer.addWidget(scroll)

        root = QVBoxLayout(inner)
        root.setContentsMargins(16, 12, 16, 12)
        root.setSpacing(12)
        root.addWidget(self._header())
        self.notice = Notice()
        root.addWidget(self.notice)
        body = QHBoxLayout()
        body.setSpacing(14)
        body.addLayout(self._left(), 3)
        body.addLayout(self._right(), 2)
        content = QWidget()
        content.setLayout(body)
        root.addWidget(content, 1)
        self.reload()

    def _header(self) -> QFrame:
        w = QFrame()
        h = QHBoxLayout(w)
        h.setContentsMargins(0, 0, 0, 0)
        title = QLabel("تحصيل قسط")
        title.setObjectName("cardTitle")
        back = QPushButton("رجوع للقائمة")
        back.clicked.connect(lambda: self.stack.back_to_list(keep_id=self.contract_id))
        for label in ("كشف حساب العميل", "تسوية مبكرة للعقد"):
            b = deferred_button(label)
            h.addWidget(b)
        h.addWidget(title)
        h.addStretch(1)
        h.addWidget(back)
        return w

    def _left(self) -> QVBoxLayout:
        col = QVBoxLayout()
        col.setSpacing(12)
        self.contract_title = muted("")
        col.addWidget(self.contract_title)

        stats = QGridLayout()
        self.stat_labels = {}
        for i, key in enumerate(("القسط الشهري", "المسدد", "المتبقي على العقد", "متأخر")):
            box = QFrame()
            box.setObjectName("card")
            inner = QVBoxLayout(box)
            inner.setContentsMargins(12, 10, 12, 10)
            inner.addWidget(muted(key))
            value = QLabel()
            value.setObjectName("cardTitle")
            inner.addWidget(value)
            self.stat_labels[key] = value
            stats.addWidget(box, 0, i)
        col.addLayout(stats)

        col.addWidget(muted("أقساط العقد"))
        self.model = TupleModel([
            ("م", lambda r: ltr(str(r[0]))),
            ("الاستحقاق", lambda r: ltr(r[1])),
            ("قيمة القسط", lambda r: ltr(fmt(r[2]))),
            ("المسدد", lambda r: ltr(fmt(r[3])) if r[3] else "—"),
            ("المتبقي منه", lambda r: ltr(fmt(r[4])) if r[4] else "—"),
            ("الحالة", lambda r: r[5]),
        ])
        self.table = QTableView()
        self.table.setModel(self.model)
        self.table.setSelectionBehavior(QAbstractItemView.SelectionBehavior.SelectRows)
        self.table.setEditTriggers(QAbstractItemView.EditTrigger.NoEditTriggers)
        self.table.setAlternatingRowColors(True)
        self.table.verticalHeader().setVisible(False)
        self.table.horizontalHeader().setSectionResizeMode(QHeaderView.ResizeMode.ResizeToContents)
        self.table.horizontalHeader().setSectionResizeMode(1, QHeaderView.ResizeMode.Stretch)
        self.table.setMinimumHeight(260)
        col.addWidget(self.table, 1)
        col.addWidget(muted("يُوزَّع التحصيل تلقائيًا من أقدم قسط."))
        return col

    def _right(self) -> QVBoxLayout:
        col = QVBoxLayout()
        col.setSpacing(12)
        box, inner = card("التحصيل")

        presets = QHBoxLayout()
        for label, pick in (("قسط واحد", self._preset_one), ("كل المتأخر", self._preset_overdue),
                            ("كل المتبقي", self._preset_full)):
            b = QPushButton(label)
            b.clicked.connect(pick)
            presets.addWidget(b)
        inner.addLayout(presets)

        self.amount = ltr_edit("0.00")
        self.amount.textChanged.connect(self._recompute)
        inner.addWidget(field("المبلغ المستلم *", self.amount))
        self.method = QComboBox()
        for key, label in COLLECT_METHODS:
            self.method.addItem(label, key)
        inner.addWidget(field("طريقة الدفع", self.method))

        inner.addWidget(muted("التوزيع على الأقساط"))
        self.alloc_box = QVBoxLayout()
        inner.addLayout(self.alloc_box)

        self.after_label = QLabel()
        self.after_label.setObjectName("cardTitle")
        inner.addWidget(self.after_label)
        self.next_due_label = muted("")
        inner.addWidget(self.next_due_label)

        self.collect_btn = primary_button("تحصيل")
        self.collect_btn.clicked.connect(self.collect)
        inner.addWidget(self.collect_btn)
        self.print_btn = QPushButton("تحصيل وطباعة الإيصال")
        self.print_btn.clicked.connect(lambda: self.collect(print_after=True))
        inner.addWidget(self.print_btn)
        col.addWidget(box)
        col.addStretch(1)
        return col

    # ---------- Data ----------

    def reload(self) -> None:
        self.view_data = installment_view.collection_view(self.session.con, self.contract_id)
        v = self.view_data
        self.contract_title.setText(f"عقد {ltr(v.number)} · {v.customer_name} · فاتورة {ltr(v.sale_number)}")
        self.stat_labels["القسط الشهري"].setText(ltr(fmt(v.monthly)))
        self.stat_labels["المسدد"].setText(ltr(fmt(v.paid_total)))
        self.stat_labels["المتبقي على العقد"].setText(ltr(fmt(v.remaining_total)))
        self.stat_labels["متأخر"].setText(
            f"{ltr(fmt(v.overdue_amount))} ({v.overdue_count})" if v.overdue_count else "—")
        self.model.reset_rows([(r.no, r.due_date, r.amount, r.paid, r.remaining, r.status) for r in v.rows])
        default = v.overdue_amount if v.overdue_count else (v.next_due[1] if v.next_due else 0)
        self.amount.setText(fmt(default) if default else "")
        self._recompute()

    def _preset_one(self) -> None:
        if self.view_data and self.view_data.next_due:
            self.amount.setText(fmt(self.view_data.next_due[1]))

    def _preset_overdue(self) -> None:
        if self.view_data and self.view_data.overdue_count:
            self.amount.setText(fmt(self.view_data.overdue_amount))

    def _preset_full(self) -> None:
        if self.view_data:
            self.amount.setText(fmt(self.view_data.remaining_total))

    def _recompute(self, *_args) -> None:
        while self.alloc_box.count():
            item = self.alloc_box.takeAt(0)
            if item.widget():
                item.widget().deleteLater()
        if self.view_data is None:
            return
        try:
            amount = parse_money(self.amount.text() or "0")
        except MoneyError:
            amount = -1
        over = amount > self.view_data.remaining_total
        valid = amount > 0 and not over
        self.collect_btn.setEnabled(valid and not self._busy)
        self.print_btn.setEnabled(valid and not self._busy)
        if over:
            self.notice.show_message(
                f"المبلغ أكبر من المتبقي على العقد ({ltr(fmt(self.view_data.remaining_total))})", "warn")
        else:
            self.notice.show_message("")
        left = amount if valid else 0
        for r in self.view_data.rows:
            if left <= 0 or r.remaining <= 0:
                continue
            take = min(left, r.remaining)
            left -= take
            tail = " — كامل" if take == r.remaining else f" — جزئي، يتبقى {ltr(fmt(r.remaining - take))}"
            row = QHBoxLayout()
            row.addWidget(muted(f"القسط {r.no} ({ltr(r.due_date)}){tail}"))
            row.addStretch(1)
            row.addWidget(QLabel(ltr(fmt(take))))
            self.alloc_box.addLayout(row)
        after = self.view_data.remaining_total - (amount if valid else 0)
        self.after_label.setText(f"بعد التحصيل يتبقى: {ltr(fmt(after))}")
        self.next_due_label.setText(
            f"القسط القادم: {ltr(self.view_data.next_due[0])} · {ltr(fmt(self.view_data.next_due[1]))}"
            if self.view_data.next_due else "القسط القادم: لا يوجد — العقد مسدَّد بالكامل")

    def collect(self, _checked=False, *, print_after=False) -> None:
        if self._busy or self.view_data is None:
            return
        try:
            amount = parse_money(self.amount.text() or "0")
        except MoneyError as e:
            self.notice.show_message(str(e))
            return
        self._busy = True
        self.collect_btn.setEnabled(False)
        self.print_btn.setEnabled(False)
        try:
            payment = installments.collect_payment(
                self.session.con, self.session.user, request_key=self._request_key, contract_id=self.contract_id,
                amount=amount, method=self.method.currentData())
        except ContractError as e:
            self.notice.show_message(f"لم يُحصَّل القسط: {e}")
        except Exception as e:      # the engine is atomic, so nothing half-written remains
            self.notice.show_message(f"تعذّر التحصيل ولم يُحفظ شيء ({type(e).__name__}).")
        else:
            self._request_key = uuid.uuid4().hex   # a fresh key for the next collection on this screen
            self.notice.show_message("")
            self.reload()
            notify(self, "تم التحصيل بنجاح")
            if print_after:
                from morv.infra import shop
                from morv.ui import print_doc, printing
                try:
                    receipt = installment_view.payment_receipt(self.session.con, self.session.user, payment.id)
                    printing.PrintPreview(self, print_doc.receipt_identity(shop.load(self.session.con)),
                                          printing.receipt_document(receipt), allow_export=True).exec()
                except (installment_view.ReceiptError, printing.PrintError) as error:
                    self.notice.show_message(f"تم التحصيل؛ تعذرت معاينة الإيصال: {error}")
        finally:
            self._busy = False
            self._recompute()


class _RowsWithKpis(list):
    """Rows plus the KPI totals computed in the same read, so both come from one snapshot."""
    kpis = None
