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


class PartyStatementDialog(Modal):
    def __init__(self, customer_name, load, parent=None, *, kind="customer", embedded=False):
        super().__init__("كشف حساب العميل" if kind == "customer" else "كشف حساب المورد",
                         parent, size="table", embedded=embedded)
        self.kind = kind
        self.title_label.setContentsMargins(0, 0, 18, 0)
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
        for key, title in (("all", "جميع الحركات"), ("sale", "فواتير البيع الآجل" if kind == "customer" else "فواتير الشراء"),
                           ("return", "مرتجعات البيع" if kind == "customer" else "مرتجعات المورد"), ("debit", "الحركات المدينة"),
                           ("credit", "الحركات الدائنة")):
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
                                     else ("إجمالي المدين", "إجمالي الدائن"))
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

        if not embedded:
            self.add_close_footer()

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
            return "", ""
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
            label = "فاتورة بيع آجلة" if self.kind == "customer" else "فاتورة شراء"
            rows = [r for r in rows if r.text == label]
        elif kind == "return":
            label = "مرتجع بيع" if self.kind == "customer" else "مرتجع مورد"
            rows = [r for r in rows if r.text == label]
        elif kind == "debit":
            rows = [r for r in rows if r.debit > 0]
        elif kind == "credit":
            rows = [r for r in rows if r.credit > 0]
        if self.order_filter.currentData() == "newest":
            rows = tuple(reversed(rows))  # balances were calculated in ledger order, never recalculate here
        self.model.reset_rows([(r.date, r.doc, r.text, r.debit, r.credit, r.balance) for r in rows])
        self.empty_panel.setVisible(not rows)

    def eventFilter(self, watched, event):
        if watched is self.view.viewport() and event.type() == QEvent.Type.Resize:
            self.empty_panel.setGeometry(watched.rect())
        return super().eventFilter(watched, event)

    def reload(self) -> None:
        try:
            date_from, date_to = self._dates()
            statement = self._load(date_from, date_to)
        except (LookupError, MoneyError, ValueError) as e:
            self.notice.show_message(str(e))
            return
        self.statement = statement
        self.notice.show_message("")
        self.customer_name_label.setText(statement.customer_name if self.kind == "customer" else statement.supplier_name)
        mobile = getattr(statement, "mobile", "")
        self.strip.setText(ltr(mobile) if mobile else "")
        self.kpi_debit.setText(f"{ltr(fmt(statement.debit_total))} جنيه")
        self.kpi_credit.setText(f"{ltr(fmt(statement.credit_total))} جنيه")
        if self.kind == "customer":
            caption = ("الرصيد غير المسدد" if statement.closing > 0 else
                       "رصيد مستحق للعميل" if statement.closing < 0 else "مسدد بالكامل")
        else:
            caption = ("مستحق للمورد" if statement.closing > 0 else
                       "مستحق للمحل" if statement.closing < 0 else "مسدد بالكامل")
        self.balance_caption.setText(caption)
        self.kpi_balance.setText(f"{ltr(fmt(statement.closing))} جنيه")
        self.opening_label.setText(f"رصيد أول المدة: {ltr(fmt(statement.opening))} جنيه")
        self._filter_rows()


class CustomerStatementDialog(PartyStatementDialog):
    """Compatibility entry point for the existing customer statement."""
