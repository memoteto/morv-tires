"""Customer statement dialog: period, totals and the ledger movements of one customer."""
from PySide6.QtCore import QDate, QEvent, QObject, Qt
from PySide6.QtWidgets import (QAbstractItemView, QComboBox, QDateEdit, QFrame, QHBoxLayout,
                               QHeaderView, QLabel, QSizePolicy, QTableView, QVBoxLayout, QWidget)

from morv.core.money import MoneyError, fmt
from morv.core.text import ltr
from morv.ui import icons, tokens
from morv.ui.table_model import TupleModel
from morv.ui.modal import Modal
from morv.ui.widgets import field, muted, style_calendar


class _InputIndicator(QObject):
    def __init__(self, control, icon_name):
        super().__init__(control)
        self.label = QLabel(control)
        self.label.setFixedSize(16, 16)
        self.label.setPixmap(icons.icon(icon_name, "#9AA7BC", 16).pixmap(16, 16))
        self.label.setAttribute(Qt.WidgetAttribute.WA_TransparentForMouseEvents)
        control.installEventFilter(self)
        self._position(control)
        self.label.show()

    def _position(self, control):
        self.label.move(8, (control.height() - self.label.height()) // 2)
        self.label.raise_()

    def eventFilter(self, watched, event):
        if event.type() == QEvent.Type.Resize:
            self._position(watched)
        return False


class _StatementContent:
    def _init_statement(self, customer_name, load, *, kind="customer", mobile=""):
        self._kind, self._mobile = kind, mobile
        self._load = load
        self.statement = None
        self.body.setSpacing(10)

        identity = QVBoxLayout()
        identity.setSpacing(2)
        self.customer_name_label = QLabel(customer_name)
        self.customer_name_label.setObjectName("statementCustomerName")
        self.strip = muted("")
        identity.addWidget(self.customer_name_label, 0, Qt.AlignmentFlag.AlignLeading)
        identity.addWidget(self.strip, 0, Qt.AlignmentFlag.AlignLeading)
        self.body.addLayout(identity)

        filters = QHBoxLayout()
        filters.setSpacing(12)
        self.period_filter = QComboBox()
        for key, title in (("all", "جميع التواريخ"), ("today", "اليوم"), ("month", "هذا الشهر"),
                           ("previous", "الشهر السابق"), ("custom", "فترة مخصصة")):
            self.period_filter.addItem(title, key)
        self.period_filter.setMinimumWidth(185)
        self.period_filter.setObjectName("statementFilter")
        self.movement_filter = QComboBox()
        for key, title in (("all", "جميع الحركات"),
                           ("sale", "فواتير البيع الآجل" if kind == "customer" else "فواتير الشراء"),
                           ("return", "مرتجعات البيع" if kind == "customer" else "مرتجعات المورد"),
                           ("debit", "الحركات المدينة"), ("credit", "الحركات الدائنة")):
            self.movement_filter.addItem(title, key)
        self.movement_filter.setMinimumWidth(200)
        self.movement_filter.setObjectName("statementFilter")
        self._period_indicator = _InputIndicator(self.period_filter, "chevron_down")
        self._movement_indicator = _InputIndicator(self.movement_filter, "chevron_down")
        filters.addWidget(field("الفترة الزمنية", self.period_filter), 0, Qt.AlignmentFlag.AlignTop)
        filters.addWidget(field("نوع الحركة", self.movement_filter), 0, Qt.AlignmentFlag.AlignTop)

        self.date_controls = QWidget()
        dates = QHBoxLayout(self.date_controls)
        dates.setContentsMargins(0, 0, 0, 0)
        dates.setSpacing(12)
        today = QDate.currentDate()
        self.date_from = QDateEdit()
        self.date_to = QDateEdit()
        for edit in (self.date_from, self.date_to):
            edit.setObjectName("statementDate")
            edit.setCalendarPopup(True)
            edit.setDisplayFormat("dd/MM/yyyy")
            edit.setKeyboardTracking(False)
            edit.setMinimumWidth(155)
            edit.setMaximumWidth(185)
            edit.setAlignment(Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignAbsolute)
            _InputIndicator(edit, "calendar")
            calendar = edit.calendarWidget()
            calendar.setObjectName("statementCalendar")
            style_calendar(calendar)
        self.date_from.setDate(QDate(today.year(), today.month(), 1))
        self.date_to.setDate(today)
        dates.addWidget(field("من تاريخ", self.date_from))
        dates.addWidget(field("إلى تاريخ", self.date_to))
        filters.addWidget(self.date_controls, 0, Qt.AlignmentFlag.AlignTop)
        filters.addStretch(1)
        self.body.addLayout(filters)
        self.date_controls.hide()

        kpis = QHBoxLayout()
        kpis.setSpacing(10)
        self.kpi_debit, self.kpi_credit, self.kpi_balance = QLabel(), QLabel(), QLabel()
        debit_title, credit_title = (("إجمالي المستحق عليه", "إجمالي المسدد") if kind == "customer"
                                      else ("إجمالي الحركات المدينة", "إجمالي الحركات الدائنة"))
        for title, value in ((debit_title, self.kpi_debit), (credit_title, self.kpi_credit),
                             ("الرصيد المستحق", self.kpi_balance)):
            card = QFrame()
            card.setObjectName("statementKpiCard")
            col = QVBoxLayout(card)
            col.setContentsMargins(14, 10, 14, 10)
            col.setSpacing(4)
            value.setObjectName("statementKpiValue")
            caption = muted(title)
            if value is self.kpi_balance:
                self.balance_caption = caption
            col.addWidget(caption)
            col.addWidget(value)
            kpis.addWidget(card, 1)
        self.body.addLayout(kpis)

        opening_row = QHBoxLayout()
        self.opening_label = muted("")
        opening_row.addWidget(self.opening_label)
        opening_row.addStretch(1)
        self.order_filter = QComboBox()
        self.order_filter.addItem("الأحدث أولًا", "newest")
        self.order_filter.addItem("الأقدم أولًا", "oldest")
        self.order_filter.setAccessibleName("ترتيب حركات الحساب")
        opening_row.addWidget(self.order_filter)
        self.body.addLayout(opening_row)
        section_title = QLabel("حركات الحساب")
        section_title.setObjectName("statementSectionTitle")
        self.body.addWidget(section_title)

        self.model = TupleModel([
            ("التاريخ", lambda r: ltr(r[0])),
            ("المستند", lambda r: ltr(r[1])),
            ("البيان", lambda r: r[2]),
            ("مدين (عليه)" if kind == "customer" else "مدين", lambda r: ltr(fmt(r[3])) if r[3] else "—"),
            ("دائن (سدّد)" if kind == "customer" else "دائن", lambda r: ltr(fmt(r[4])) if r[4] else "—"),
            ("الرصيد", lambda r: ltr(fmt(r[5]))),
        ])
        self.view = QTableView()
        self.view.setModel(self.model)
        self.view.setSelectionBehavior(QAbstractItemView.SelectionBehavior.SelectRows)
        self.view.setEditTriggers(QAbstractItemView.EditTrigger.NoEditTriggers)
        self.view.setAlternatingRowColors(True)
        self.view.verticalHeader().setVisible(False)
        self.view.horizontalHeader().setSectionResizeMode(QHeaderView.ResizeMode.ResizeToContents)
        self.view.horizontalHeader().setSectionResizeMode(2, QHeaderView.ResizeMode.Stretch)
        self.view.setSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Expanding)

        self.empty_panel = QWidget(self.view.viewport())
        self.empty_panel.setObjectName("statementEmpty")
        self.empty_panel.setAttribute(Qt.WidgetAttribute.WA_TransparentForMouseEvents)
        empty_layout = QVBoxLayout(self.empty_panel)
        empty_layout.setContentsMargins(18, 18, 18, 18)
        empty_layout.setSpacing(10)
        empty_layout.addStretch(1)
        image = QLabel()
        image.setPixmap(icons.icon("sales", tokens.ICON_MUTED, 36).pixmap(36, 36))
        image.setAlignment(Qt.AlignmentFlag.AlignCenter)
        empty_layout.addWidget(image)
        self.empty_label = QLabel("لا توجد حركات خلال الفترة المحددة")
        self.empty_label.setObjectName("statementEmptyTitle")
        self.empty_label.setAlignment(Qt.AlignmentFlag.AlignCenter)
        empty_layout.addWidget(self.empty_label)
        hint = muted("يمكن تغيير الفترة أو نوع الحركة لعرض نتائج أخرى.")
        hint.setAlignment(Qt.AlignmentFlag.AlignCenter)
        empty_layout.addWidget(hint)
        empty_layout.addStretch(1)

        self.view.viewport().installEventFilter(self)
        self.empty_panel.setGeometry(self.view.viewport().rect())
        self.body.addWidget(self.view, 1)

        self.period_filter.currentIndexChanged.connect(self._period_changed)
        self.movement_filter.currentIndexChanged.connect(self._filter_rows)
        self.order_filter.currentIndexChanged.connect(self._filter_rows)
        self.date_from.dateChanged.connect(self._custom_date_changed)
        self.date_to.dateChanged.connect(self._custom_date_changed)
        self.reload()

    def _dates(self) -> tuple[str, str]:
        period = self.period_filter.currentData()
        today = QDate.currentDate()
        if period == "all":
            return ("", "") if self._kind == "customer" else ("0001-01-01", today.toString("yyyy-MM-dd"))
        if period == "today":
            day = today.toString("yyyy-MM-dd")
            return day, day
        if period == "month":
            return QDate(today.year(), today.month(), 1).toString("yyyy-MM-dd"), today.toString("yyyy-MM-dd")
        if period == "previous":
            start = QDate(today.year(), today.month(), 1).addMonths(-1)
            return start.toString("yyyy-MM-dd"), start.addMonths(1).addDays(-1).toString("yyyy-MM-dd")
        return self.date_from.date().toString("yyyy-MM-dd"), self.date_to.date().toString("yyyy-MM-dd")

    def _period_changed(self, _index: int) -> None:
        self.date_controls.setVisible(self.period_filter.currentData() == "custom")
        self.reload()

    def _custom_date_changed(self, _date: QDate) -> None:
        if self.period_filter.currentData() == "custom":
            self.reload()

    def _filter_rows(self, _index: int = 0) -> None:
        if self.statement is None:
            return
        kind = self.movement_filter.currentData()
        rows = self.statement.rows
        if kind == "sale":
            label = "فاتورة بيع آجلة" if self._kind == "customer" else "فاتورة شراء"
            rows = [r for r in rows if r.text == label]
        elif kind == "return":
            label = "مرتجع بيع" if self._kind == "customer" else "مرتجع مورد"
            rows = [r for r in rows if r.text == label]
        elif kind == "debit":
            rows = [r for r in rows if r.debit > 0]
        elif kind == "credit":
            rows = [r for r in rows if r.credit > 0]
        if self.order_filter.currentData() == "newest":
            rows = tuple(reversed(rows))  # balances were calculated in ledger order, never recalculate here
        self.model.reset_rows([(r.date, r.doc, r.text, r.debit, r.credit, r.balance) for r in rows])
        self.empty_panel.setVisible(not rows)

    def _statement_event(self, watched, event):
        if hasattr(self, "view") and watched is self.view.viewport() and event.type() == QEvent.Type.Resize:
            self.empty_panel.setGeometry(watched.rect())

    def reload(self) -> None:
        try:
            date_from, date_to = self._dates()
            statement = self._load(date_from, date_to)
        except (LookupError, MoneyError, ValueError) as e:
            self.notice.show_message(str(e))
            return
        self.statement = statement
        self.notice.show_message("")
        name = statement.customer_name if self._kind == "customer" else statement.supplier_name
        mobile = statement.mobile if self._kind == "customer" else self._mobile
        self.customer_name_label.setText(name)
        self.strip.setText(ltr(mobile) if mobile else "")
        self.kpi_debit.setText(f"{ltr(fmt(statement.debit_total))} جنيه")
        self.kpi_credit.setText(f"{ltr(fmt(statement.credit_total))} جنيه")
        if self._kind == "customer":
            caption = ("الرصيد غير المسدد" if statement.closing > 0 else
                       "رصيد مستحق للعميل" if statement.closing < 0 else "مسدد بالكامل")
        else:
            caption = ("مستحق للمورد" if statement.closing > 0 else
                       "مستحق للمحل" if statement.closing < 0 else "مسدد بالكامل")
        self.balance_caption.setText(caption)
        self.kpi_balance.setText(f"{ltr(fmt(statement.closing))} جنيه")
        self.opening_label.setText(f"رصيد أول المدة: {ltr(fmt(statement.opening))} جنيه")
        self._filter_rows()

class CustomerStatementDialog(Modal, _StatementContent):
    def __init__(self, customer_name, load, parent=None):
        super().__init__("كشف حساب العميل", parent, size="table")
        self.title_label.setContentsMargins(0, 0, 18, 0)
        self._init_statement(customer_name, load)
        self.add_close_footer()

    def eventFilter(self, watched, event):
        self._statement_event(watched, event)
        return super().eventFilter(watched, event)


class PartyStatementPanel(QWidget, _StatementContent):
    def __init__(self, session, kind, party_id, name, notice, *, mobile=""):
        from morv.infra import customer_statement, supplier_statement

        super().__init__()
        self.notice = notice
        self.body = QVBoxLayout(self)
        self.body.setContentsMargins(0, 0, 0, 0)
        loader = customer_statement.statement if kind == "customer" else supplier_statement.statement
        self.session, self.party_id = session, party_id

        def load(start, end):
            if kind == "supplier" and not session.can("reports.view"):
                self.statement = None
                self.model.reset_rows([])
                for label in (self.kpi_debit, self.kpi_credit, self.kpi_balance, self.opening_label, self.strip):
                    label.clear()
                raise ValueError("لا تملك صلاحية عرض كشف الحساب")
            return loader(session.con, party_id, start, end)

        self._init_statement(name, load, kind=kind, mobile=mobile)

    def eventFilter(self, watched, event):
        self._statement_event(watched, event)
        return super().eventFilter(watched, event)

    def open_document(self):
        from datetime import date, datetime
        from morv.infra import shop, statement_document
        from morv.infra.db.connection import DatabaseFailure, read_snapshot
        from morv.ui import print_doc, printing

        data = self.statement
        if data is None or self._dates() != (data.date_from, data.date_to):
            self.notice.show_message("حدّد فترة صحيحة أولًا")
            return
        start = data.date_from
        if not start or start == "0001-01-01":
            start = min((row.date for row in data.rows), default=date.today().isoformat())
        end = data.date_to or date.today().isoformat()

        def load():
            with read_snapshot(self.session.con):
                if self._kind == "supplier" and not self.session.can("reports.view"):
                    raise ValueError("لا تملك صلاحية عرض كشف الحساب")
                name = data.customer_name if self._kind == "customer" else data.supplier_name
                _, _, current, _, table = statement_document.build(
                    self.session.con, self._kind, self.party_id, name, start, end)
                for attr in ("opening", "debit_total", "credit_total", "closing", "rows"):
                    if getattr(data, attr) != getattr(current, attr):
                        raise ValueError("تغير كشف الحساب؛ حدّث البيانات ثم أعد المعاينة")
                if name != (current.customer_name if self._kind == "customer" else current.supplier_name):
                    raise ValueError("تغير اسم صاحب الحساب؛ حدّث البيانات")
                return table, print_doc.a4_identity(shop.load(self.session.con))

        try:
            table, identity = load()

            def review():
                if load() != (table, identity):
                    raise ValueError("تغير المستند أو بيانات المحل؛ أعد فتح المعاينة")

            dialog = printing.ReportPreview(self, table, identity, datetime.now().strftime("%Y-%m-%d %H:%M"),
                                            self.session.user.display_name, review=review)
        except (ValueError, LookupError, DatabaseFailure, printing.PrintError) as error:
            self.notice.show_message(str(error))
            return
        from morv.core.email_policy import EmailError
        from morv.infra.email_documents import Ref, prepare
        from morv.ui.email_documents import open_ref
        from morv.ui.whatsapp_documents import can_preview_statement, open_statement_whatsapp

        def share(action):
            try:
                review()
            except (ValueError, LookupError, DatabaseFailure) as error:
                dialog.notice.show_message(str(error))
                return
            action()

        sharing = []
        if self.session.can("whatsapp.communicate") and can_preview_statement(
                self.session, self._kind, self.party_id):
            sharing.append(("واتساب", lambda: share(lambda: open_statement_whatsapp(
                dialog, self.session, self._kind, self.party_id, period=(start, end))), True, "fa6-whatsapp"))
        ref = Ref(f"{self._kind}_statement", self.party_id, start=start, end=end)
        if self.session.can("email.communicate"):
            try:
                prepare(self.session.con, self.session.user, ref)
            except (EmailError, DatabaseFailure):
                pass
            else:
                sharing.append(("البريد الإلكتروني", lambda: share(lambda: open_ref(
                    dialog, self.session, ref)), True, "fa6-envelope"))
        dialog.add_document_menu("إرسال", "fa6-share-nodes", sharing)
        try:
            dialog.exec()
        finally:
            dialog.deleteLater()
