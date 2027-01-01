"""Main window shell: collapsible sidebar, top bar and the page area."""
import sys
import time

from PySide6.QtCore import QEvent, QSignalBlocker, QSize, Qt, QTimer
from PySide6.QtGui import QGuiApplication, QKeySequence, QPixmap, QShortcut
from PySide6.QtWidgets import (QApplication, QHBoxLayout, QLabel, QListWidget,
                               QListWidgetItem, QMainWindow, QStackedWidget, QToolButton,
                               QVBoxLayout, QWidget)

from morv import APP_NAME, VERSION
from morv.core import security
from morv.infra import backup, backup_auto, backup_status, business_alerts, dashboard_view, global_search, settings
from morv.infra.logs import log
from morv.ui import icons, theme, workers
from morv.ui.alert_center import AlertCenter, NotificationBell
from morv.ui.alert_feed import feed_for
from morv.ui.customers_page import CustomersPage
from morv.ui.dashboard_page import DashboardPage, kpi_destination
from morv.ui.global_search import GlobalSearchDialog
from morv.ui.modal import info
from morv.ui.installments_page import InstallmentsPage
from morv.ui.inventory_page import InventoryPage
from morv.ui.purchases_page import PurchasesPage
from morv.ui.reorder_list_dialog import open_reorder_list
from morv.ui.sales_page import SalesWorkspace
from morv.ui.session_panel import SessionPanel
from morv.ui.settings_page import SettingsPage
from morv.ui.shell_placeholder import placeholder
from morv.ui.suppliers_page import SuppliersPage
from morv.infra.backup_job import AUTO_STOP_LIMIT_SECONDS, AutoBackup
from morv.infra.backup_job import ClosingBackup as BackupRunner     # The window-closing tests replace this name
from morv.ui.reports_page import CUSTOM, ReportsPage
from morv.ui.treasury_page import TreasuryPage
from morv.ui.widgets import confirm_discard_invoice

AUTO_ERROR_WAIT_SECONDS = 300     # A copy that ended in an error is tried again only after this long
AUTO_BACKUP_TICK_MS = 30_000     # How often the window asks whether a work-time backup is due
SIDE_WIDE = 244     # sidebar width when open
SIDE_NARROW = 72    # sidebar width when collapsed to icons
# Keep the approved logo height; POS is now owned by the sales workspace.
LOGO_HEIGHT = 52

# (key, label, icon, the phase that builds the page), in sidebar order.
# A flat list, no groups or separators, by the owner's decision.
# - Sales owns the invoice and return list, quotes and full-page POS.
# - Purchases holds the invoice and its list; purchase returns wait for the next release.
# - Stock has tabs: items, DOT lots, stocktake.
# - Settings holds backup.
# Phase numbers as in the plan document; 0 means built.
NAV = [
    ("home", "الرئيسية", "home", 0),
    ("sales", "المبيعات", "sales", 4),
    ("purchases", "المشتريات", "purchases", 3),
    ("inventory", "المخزون", "inventory", 0),
    ("customers", "العملاء", "customers", 0),
    ("suppliers", "الموردون", "suppliers", 0),
    ("installments", "التقسيط", "installments", 5),
    ("treasury", "الخزينة", "treasury", 6),
    ("reports", "التقارير", "reports", 6),
    ("settings", "الإعدادات", "settings", 0),
]


class MainWindow(QMainWindow):
    def __init__(self, session, app: QApplication):
        super().__init__()
        self.session = session
        self._closing = False
        self.startup_backup = None
        self.startup_timer = QTimer(self, singleShot=True)
        self.closing_copy_pending = False
        self._leave_confirmed = False
        con = session.con
        self.app = app
        self.dark = settings.get(con, "ui.theme", "light") == "dark"
        screen = QGuiApplication.primaryScreen().availableGeometry()
        # The sidebar starts collapsed on narrow screens, under 1200 logical pixels
        self.collapsed = settings.get(con, "ui.sidebar_collapsed", "1" if screen.width() < 1200 else "0") == "1"
        self.colors = self.apply_theme()
        self.setWindowTitle(APP_NAME)
        # No status bar: it spanned the window and cut the sidebar off at the bottom.
        # The version shows as a tooltip on the application name.
        # The minimum follows the screen, so the window fits small screens and high scaling
        self.setMinimumSize(min(1024, screen.width() - 40), min(640, screen.height() - 80))

        root = QWidget()
        row = QHBoxLayout(root)
        row.setContentsMargins(0, 0, 0, 0)
        row.setSpacing(0)
        row.addWidget(self._build_side())

        main = QWidget()
        col = QVBoxLayout(main)
        col.setContentsMargins(0, 0, 0, 0)
        col.setSpacing(0)
        col.addWidget(self._build_topbar())
        self.stack = QStackedWidget()
        self.pages = {}
        # Pages built on first navigation, not at startup. Only "home" is built immediately.
        self._builders = {"settings": SettingsPage, "customers": CustomersPage, "suppliers": SuppliersPage,
                          "inventory": InventoryPage, "purchases": PurchasesPage, "sales": SalesWorkspace,
                          "installments": InstallmentsPage,
                          "treasury": TreasuryPage, "reports": ReportsPage}
        for key, _title, _icon, phase in NAV:
            if key == "home":
                page = DashboardPage(session, on_navigate=self.dashboard_navigate)
            else:
                page = placeholder(phase)
            self.pages[key] = page
            self.stack.addWidget(page)
        col.addWidget(self.stack, 1)
        row.addWidget(main, 1)
        self.setCentralWidget(root)

        self.nav.currentRowChanged.connect(self.go)
        self.nav.itemClicked.connect(self._return_to_sales_list)
        self.nav.setCurrentRow(0)
        self._apply_collapse()
        self._refresh_icons()
        self._shortcuts()
        self._health_request = None
        self._due_request = None
        self._auto_job = None
        self._auto_retry_after = 0.0
        self._auto_failure = ""          # A failure the data could not record; shown on the indicator until a copy works
        self.refresh_health()
        self.health_timer = QTimer(self)
        self.health_timer.timeout.connect(self.refresh_health)
        self.health_timer.start(60_000)
        self.auto_backup_timer = QTimer(self)
        self.auto_backup_timer.timeout.connect(self.auto_backup_tick)
        self.auto_backup_timer.start(AUTO_BACKUP_TICK_MS)
        if session.license_gate is not None:
            self._license_timer = QTimer(self)
            self._license_timer.timeout.connect(self._sync_license_mode)
            self._license_timer.start(5_000)
        self.alert_feed = feed_for(self.session, self)
        self.alert_feed.changed.connect(self._alert_count_changed)
        self.alert_feed.refresh()

    @property
    def con(self):
        """A failed restore swaps the session's connection; a copy kept here would be closed."""
        return self.session.con

    # ---------- Building ----------
    def _logo_pixmap(self) -> QPixmap:
        ratio = self.devicePixelRatioF()
        logo = QPixmap(str(theme.ASSETS_DIR / "sidebar_logo.png"))
        logo = logo.scaledToHeight(round(LOGO_HEIGHT * ratio), Qt.TransformationMode.SmoothTransformation)
        logo.setDevicePixelRatio(ratio)
        return logo

    def _build_side(self) -> QWidget:
        self.side = QWidget()
        self.side.setObjectName("side")
        lay = QVBoxLayout(self.side)
        lay.setContentsMargins(0, 12, 0, 12)
        lay.setSpacing(8)
        top = QHBoxLayout()
        top.setContentsMargins(12, 0, 12, 0)
        self.side_toggle = QToolButton()
        self.side_toggle.setObjectName("sideToggle")
        self.side_toggle.setIconSize(QSize(20, 20))
        self.side_toggle.clicked.connect(self.toggle_sidebar)
        self.brand = QLabel()
        self.brand.setObjectName("brand")
        self.brand.setPixmap(self._logo_pixmap())
        self.brand.setToolTip(f"{APP_NAME} {VERSION}")
        top.addWidget(self.side_toggle, 0, Qt.AlignmentFlag.AlignVCenter)
        top.addWidget(self.brand, 1, Qt.AlignmentFlag.AlignVCenter)
        lay.addLayout(top)
        self.nav = QListWidget()
        self.nav.setObjectName("nav")
        self.nav.setIconSize(QSize(20, 20))
        self.nav.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        for key, title, _icon, _phase in NAV:
            item = QListWidgetItem(title)
            item.setData(Qt.ItemDataRole.UserRole, key)
            item.setToolTip(title)
            self.nav.addItem(item)
        lay.addWidget(self.nav, 1)
        u = self.session.user
        self.session_panel = SessionPanel(u.display_name, security.ROLES[u.role])
        self.session_panel.logout_button.setToolTip("تسجيل الخروج (Ctrl+L)")
        self.session_panel.logout_button.setAccessibleName("تسجيل الخروج")
        self.session_panel.logout_button.clicked.connect(self.logout)
        self.session_panel.theme_button.setAccessibleName("تبديل المظهر")
        self.session_panel.theme_button.clicked.connect(self.toggle_theme)
        self.session_panel.backup_led.clicked.connect(self.open_backup_from_led)
        lay.addWidget(self.session_panel)
        self._session_timer = QTimer(self, singleShot=True)
        self._session_timer.timeout.connect(self._fit_session)
        self.side.installEventFilter(self)
        return self.side

    def _build_topbar(self) -> QWidget:
        bar = QWidget()
        bar.setObjectName("topbar")
        bar.setFixedHeight(60)
        lay = QHBoxLayout(bar)
        lay.setContentsMargins(20, 0, 20, 0)
        lay.setSpacing(10)
        self.title = QLabel()
        self.title.setObjectName("pageTitle")
        self.alert_button = NotificationBell()
        self.alert_button.setObjectName("topButton")
        self.alert_button.setIconSize(QSize(18, 18))
        self.alert_button.setToolTip("مركز الإشعارات")
        self.alert_button.setAccessibleName("مركز الإشعارات")
        self.alert_button.clicked.connect(self.open_alert_center)
        self._topbar = bar
        self._topbar_layout = lay
        self._header_timer = QTimer(self)
        self._header_timer.setSingleShot(True)
        self._header_timer.timeout.connect(self._sync_page_header)
        bar.installEventFilter(self)
        self._detail_host = QWidget(bar)
        self._detail_layout = QHBoxLayout(self._detail_host)
        self._detail_layout.setContentsMargins(0, 0, 0, 0)
        self._detail_layout.setSpacing(0)
        self._external_header_page = None
        lay.addWidget(self.title, 1)
        lay.addWidget(self._detail_host, 1)
        self._detail_host.hide()
        self.search_button = QToolButton(bar)
        self.search_button.setObjectName("topButton")
        self.search_button.setIconSize(QSize(18, 18))
        self.search_button.setToolTip("البحث العام (Ctrl+K)")
        self.search_button.setAccessibleName("البحث العام")
        self.search_button.clicked.connect(self.open_global_search)
        self.license_button = None
        if self.session.license_gate is not None:
            self.license_button = QToolButton(bar)
            self.license_button.setObjectName("topButton")
            self.license_button.setIconSize(QSize(18, 18))
            self.license_button.setAccessibleName("الترخيص")
            self.license_button.clicked.connect(self.open_license)
            lay.addWidget(self.license_button)
        lay.addWidget(self.search_button)
        lay.addWidget(self.alert_button)
        return bar

    def _sync_license_mode(self) -> None:
        gate = self.session.license_gate
        title = APP_NAME + (" — بيانات وهمية" if self.session.trial_demo else "")
        if gate is not None:
            from morv.ui.license_dialog import license_summary
            message = license_summary(gate)
            self.license_button.setToolTip(message)
            self.license_button.setAccessibleName("الترخيص — " + message)
            title += " — " + message
        self.setWindowTitle(title)
        sales = self.pages.get("sales")
        if isinstance(sales, SalesWorkspace):
            sales.sync_access()

    def open_license(self) -> None:
        from PySide6.QtWidgets import QDialog

        from morv.ui.license_dialog import LicenseDialog
        from morv.ui.widgets import dispose

        gate = self.session.license_gate
        if gate is None:
            return
        was_readonly = self.session.readonly
        dlg = LicenseDialog(gate, self, allow_continue=False)
        try:
            renewed = dlg.exec() == QDialog.DialogCode.Accepted
        finally:
            dispose(dlg, self.app)
        self._sync_license_mode()
        if renewed and was_readonly:
            info(self, "الترخيص", "تم التفعيل. سجّل الدخول مجددًا لاستعادة جميع أدوات العمل.")
            self.logout()

    def _shortcuts(self) -> None:
        QShortcut(QKeySequence("Ctrl+B"), self, activated=self.toggle_sidebar)
        QShortcut(QKeySequence("Ctrl+D"), self, activated=self.toggle_theme)
        QShortcut(QKeySequence("Ctrl+L"), self, activated=self.logout)
        QShortcut(QKeySequence("Ctrl+Q"), self, activated=self.close)
        QShortcut(QKeySequence("Ctrl+K"), self, activated=self.open_global_search)

    def refresh_health(self) -> None:
        self._sync_license_mode()
        request = self._health_request = object()

        def ready(status, error):
            if self._closing or self._health_request is not request:
                return
            if error:
                status = backup_status.BackupStatus(None, (backup_status.UNKNOWN_TEXT,))
            self._show_backup_status(status)

        workers.run_async(backup_status.snapshot, ready, self, self.con)

    def _show_backup_status(self, status) -> None:
        lines = status.lines
        if self._auto_failure:                  # Shown on the indicator only: no dialog, so the cashier is not nagged
            head = f"حالة النسخ الاحتياطي: {backup_status.LEVEL_TEXT['danger']}"
            lines = (head, *lines[1:], f"آخر محاولة نسخ تلقائي فشلت: {self._auto_failure}")
            status = backup_status.BackupStatus("danger", lines)
        if not business_alerts.allowed(self.con, self.session.user, "backup"):
            lines = tuple(line for line in lines if not line.startswith("الإجراء المطلوب"))
        self.backup_led.set_state(status.level, lines, self.colors)

    @property
    def backup_led(self):
        return self.session_panel.backup_led

    def open_backup_from_led(self) -> None:
        if business_alerts.allowed(self.con, self.session.user, "backup"):
            self.open_backup()

    def _alert_count_changed(self):
        self.alert_button.set_count(len(self.alert_feed.alerts), bool(self.alert_feed.error),
                                   urgent=any(a.tone == 'bad' for a in self.alert_feed.alerts))

    def open_alert_center(self) -> None:
        dlg = AlertCenter(self.session, self)
        try:
            dlg.exec()
            key = dlg.selected_key
            alert = dlg.selected_alert
        finally:
            dlg.deleteLater()
        if not key or not business_alerts.can_open(self.con, self.session.user, key,
                                                  kind=alert.kind if alert else None):
            return
        if alert is not None:
            self.open_business_alert(alert)
        elif key == "settings":
            self.open_backup()
        else:
            self.go_key(key)

    def open_global_search(self):
        if QApplication.activeModalWidget() is not None:
            return
        dialog = GlobalSearchDialog(self.session, self, blocked=self._search_block_reason)
        if dialog.exec() and not self._open_search_hit(dialog.hit):
            info(self, "البحث العام", "تعذّر فتح السجل أو تغيرت صلاحية الاطلاع.", error=True)

    def _search_block_reason(self, kind):
        current = self.stack.currentWidget()
        sales = self.pages.get("sales")
        pos = sales.form_page if isinstance(sales, SalesWorkspace) else None
        if (pos is not None and ((current is sales and sales.currentWidget() is pos) or kind == "sales")
                and (pos._busy or pos.has_draft())):
            return "أكمل فاتورة البيع الحالية أو ألغها قبل الانتقال."
        purchases = self.pages.get("purchases")
        if isinstance(purchases, PurchasesPage) and (current is purchases or kind == "purchases"):
            form = purchases.form_page
            if form is not None and (form._busy or form.has_draft()):
                return "أكمل فاتورة الشراء الحالية أو ارجع إليها وألغها قبل الانتقال."
        installments = self.pages.get("installments")
        if (isinstance(installments, InstallmentsPage) and (current is installments or kind == "installments")
                and installments.currentWidget() is not installments.list_page):
            return "أكمل إجراء التقسيط أو ارجع إلى قائمة العقود قبل الانتقال."
        return ""

    def _open_search_hit(self, hit):
        if hit is None or self._search_block_reason(hit.kind):
            return False
        session = self.session

        def allowed():
            return global_search.resolve(session.con, session.user, hit.kind, hit.record_id) is not None

        if not allowed():
            return False
        self.go_key(hit.kind)
        page = self.pages[hit.kind]
        if isinstance(page, InventoryPage):
            page.tabs.setCurrentWidget(page.items_tab)
            page = page.items_tab
        elif isinstance(page, (PurchasesPage, InstallmentsPage)):
            page.setCurrentWidget(page.list_page)
            page = page.list_page
        page.open_search_record(hit.record_id, allowed)
        return True

    def open_business_alert(self, alert):
        """Navigate to an existing view or open a review dialog; never post an operation."""
        if (not business_alerts.allowed(self.con, self.session.user, alert.kind)
                or not business_alerts.can_open(self.con, self.session.user, alert.nav_key, kind=alert.kind)):
            return
        if self.session.readonly and alert.kind in ('interest', 'safe_count', 'cash_close', 'period_lock',
                                                    'pending_contract', 'bank_review'):
            return
        if alert.kind == 'backup':
            self.open_backup()
            return
        self.go_key(alert.nav_key)
        page = self.pages[alert.nav_key]
        if alert.kind in ('late', 'due_today', 'whatsapp_reminders'):
            page.setCurrentWidget(page.list_page)
            page.list_page.open_filter({'late': 'late', 'due_today': 'today',
                                        'whatsapp_reminders': 'reminders'}[alert.kind])
        elif alert.kind == 'pending_contract':
            page.setCurrentWidget(page.list_page)
            page.list_page.open_pending_contracts()
        elif alert.kind == 'bank_review':
            from morv.infra import interest_review
            page.reconcile_banks(review_through=alert.through or interest_review.default_through())
        elif alert.kind == 'suspended_review':
            with QSignalBlocker(page.report_combo):
                page.report_combo.setCurrentIndex(page.report_combo.findData('suspended'))
            page.open_filter('month')
        elif alert.kind == 'interest':
            page.setCurrentWidget(page.list_page)
            page.list_page.recognise_interest()
        elif alert.kind in ('safe_count', 'cash_close', 'period_lock'):
            getattr(page, {'safe_count': 'count_safe', 'cash_close': 'close_day',
                           'period_lock': 'lock_period'}[alert.kind])()
        elif alert.kind in ('old_dot', 'low_stock'):
            page.tabs.setCurrentIndex(1 if alert.kind == 'old_dot' else 2)
            if alert.kind == 'low_stock':
                page.stock_tab.open_filter('low')
                open_reorder_list(self.session, self)
            else:
                page.lots_tab.open_filter('old_dot')
        elif alert.kind in ('supplier_due', 'credit_due'):
            page.open_due_report('supplier_aging' if alert.kind == 'supplier_due' else 'credit_aging')

    def open_contract(self, sale_id: int) -> None:
        if self.session.readonly:
            return
        self.go_key("installments")
        self.pages["installments"].open_form_for_sale(sale_id)

    def open_backup(self) -> None:
        self.go_key("settings")
        self.pages["settings"].open_page("backup")

    def confirm_leave(self, *, restore: bool = False) -> bool:
        """One question for every unposted sale or purchase invoice; refused while one is posting."""
        sales, purchases = self.pages.get("sales"), self.pages.get("purchases")
        forms = [page.form_page for page in (sales, purchases)
                 if isinstance(page, (SalesWorkspace, PurchasesPage)) and page.form_page is not None]
        dirty = [form for form in forms if form.has_draft()]
        suspended = []

        def suspend() -> bool:
            for form in dirty:
                if form not in suspended and not form.drafts.suspend_for_cancel():
                    return False                    # forms already suspended stay so; a retry never saves them twice
                if form not in suspended:
                    suspended.append(form)
            return True

        allowed = not restore and bool(dirty) and all(form.drafts.allowed() for form in dirty)
        left = confirm_discard_invoice(self, dirty=bool(dirty), busy=any(form._busy for form in forms),
                                       restore=restore, suspend=suspend if allowed else None)
        if left and not restore:
            for form in forms:
                form.drafts.stop()
                if form not in suspended:
                    form.drafts.drop(parked=True)
        return left

    def auto_backup_tick(self) -> None:
        """The due check can verify an entire file, so it too runs on a reader thread."""
        job = self._auto_job
        if job is not None and job.running:
            return
        if self._closing or self.session.readonly:
            return
        if time.monotonic() < self._auto_retry_after:       # A job that ended in an error is not restarted at once
            return
        if self._due_request is not None:
            return
        request = self._due_request = object()

        def ready(reason, error):
            if self._due_request is not request:
                return
            self._due_request = None
            if error:
                log.warning("تعذّر فحص موعد النسخة التلقائية: %s", error)
                return
            if not reason or self._closing or self.session.readonly:
                return
            self._auto_job = AutoBackup(self.session.user.username, license_gate=self.session.license_gate)
            self._auto_job.start()
            QTimer.singleShot(1000, self._poll_auto_backup)

        workers.run_async(backup_auto.due, ready, self, self.con)

    def _poll_auto_backup(self) -> None:
        """Waits for the copy without blocking: the indicator is refreshed once, when it ends."""
        job = self._auto_job
        if job is None or self._closing or not self.auto_backup_timer.isActive():
            return                              # Stopped for a restore or closing: the connection may be gone
        if job.running:
            QTimer.singleShot(1000, self._poll_auto_backup)
            return
        if job.cancelled:
            return
        self._auto_failure = job.error or ""
        if job.error:
            self._auto_retry_after = time.monotonic() + AUTO_ERROR_WAIT_SECONDS
            try:                                # In the data too, so the settings card and a restart show it as well
                backup_auto.record_failure(self.con, job.error)
                self._auto_failure = ""
            except Exception:                   # noqa: BLE001 - the indicator still shows it from memory
                log.warning("تعذّر تسجيل فشل النسخة التلقائية في البيانات", exc_info=True)
        self.refresh_backup_views()

    def refresh_backup_views(self) -> None:
        self.refresh_health()
        page = self.pages.get("settings")
        if isinstance(page, SettingsPage) and page.destinations.get("backup") is not None:
            page.backup_tab.refresh()

    def stop_auto_backup(self, limit: float | None = None) -> bool:
        """Before a restore, logout or closing: no more ticks, and a running copy is stopped and waited for.

        False means the copy is still running after the limit: the caller must not swap, restore or close the data.
        The window keeps painting while it waits (the caller has disabled it, so nothing can re-enter).
        """
        self.auto_backup_timer.stop()
        self._due_request = self._health_request = None
        job = self._auto_job
        if job is None or not job.running:
            return True
        job.cancel()
        deadline = time.monotonic() + (AUTO_STOP_LIMIT_SECONDS if limit is None else limit)
        while not job.wait(0.05):
            if time.monotonic() >= deadline:
                return False
            QApplication.processEvents()
        return True

    def resume_auto_backup(self) -> None:
        if not self._closing:
            self.auto_backup_timer.start(AUTO_BACKUP_TICK_MS)

    def _ready_to_close(self) -> bool:
        if self._closing:
            return False
        # A draft confirmation dialog runs a nested event loop. Do not start a copy inside it.
        remaining = self.startup_timer.remainingTime()
        self.startup_timer.stop()
        auto_active = self.auto_backup_timer.isActive()
        self._closing = True
        accepted = False
        try:
            self.setEnabled(False)
            try:
                if not self.stop_auto_backup():
                    info(self, "النسخ الاحتياطي", "لا تزال النسخة قيد الكتابة. أعد محاولة الإغلاق بعد اكتمالها.")
                    return False
            finally:
                self.setEnabled(True)
            if self.startup_backup is not None and self.startup_backup.isRunning():
                self.setEnabled(False)
                try:
                    deadline = time.monotonic() + min(30, AUTO_STOP_LIMIT_SECONDS)
                    while not self.startup_backup.wait(50):
                        if time.monotonic() >= deadline:
                            info(self, "النسخ الاحتياطي", "لا تزال النسخة قيد الكتابة. أعد محاولة الإغلاق بعد اكتمالها.")
                            return False
                        QApplication.processEvents()
                finally:
                    self.setEnabled(True)
            accepted = self.confirm_leave()
            return accepted
        finally:
            self._closing = False
            if not accepted:
                if remaining >= 0:
                    self.startup_timer.start(remaining)
                if auto_active:
                    self.resume_auto_backup()

    def logout(self) -> None:
        if not self._ready_to_close():
            return
        self._leave_confirmed = True
        try:
            self.session.on_logout()
        finally:
            self._leave_confirmed = False

    def stop_session(self) -> None:
        from morv.ui.item_quick_card import ItemQuickCard

        self._closing = True
        self._morv_retired = True
        self.side.removeEventFilter(self)
        self._topbar.removeEventFilter(self)
        for card in self.findChildren(ItemQuickCard):
            card.detach_filters()
        for timer in self.findChildren(QTimer):
            if timer.thread() == self.thread():
                timer.stop()

    def closeEvent(self, event) -> None:
        if self._closing or (not self._leave_confirmed and not self._ready_to_close()):
            event.ignore()
            return
        self.stop_session()
        self.setEnabled(False)
        try:
            if backup.is_encryption_ready(self.con):
                self.backup_led.setToolTip("جارٍ النسخ الاحتياطي…")
                job = BackupRunner(self.session.user.username, license_gate=self.session.license_gate)
                job.start()
                while not job.wait(0.05):
                    QApplication.processEvents()
                self.closing_copy_pending = getattr(job, "timed_out", False) is True
        except Exception:  # Never unwind a Python exception through Qt's close callback.
            sys.excepthook(*sys.exc_info())
            try:
                backup.record_closing_failure(self.con, backup.CLOSING_FAILED, self.session.user.username)
            except Exception:
                log.exception("تعذّر تسجيل فشل نسخة الإغلاق")
        super().closeEvent(event)

    # ---------- Behaviour ----------
    def go(self, row: int) -> None:
        if row < 0:
            return
        key = NAV[row][0]
        first_visit = key in self._builders
        # Build the page on first visit if it was deferred.
        if first_visit:
            page = self._builders.pop(key)(self.session)
            self.pages[key] = page
            self.stack.insertWidget(row, page)
            old = self.stack.widget(row + 1)   # the placeholder is now one slot higher
            self.stack.removeWidget(old)
            old.deleteLater()
            # Wire up signals that require the real page.
            if key == "sales":
                page.contract_needed.connect(self.open_contract)
                page.currentChanged.connect(lambda _index: self._sync_page_header())
            elif key == "settings":
                page.header_changed.connect(self._sync_page_header)
            elif key == "purchases":
                page.currentChanged.connect(
                    lambda _index: self._sync_page_header())
        self.stack.setCurrentIndex(row)
        self.title.setText(NAV[row][1])
        # Other screens may have changed the data since this one was last shown; home refreshes itself.
        if not first_visit and key == "sales":
            self.pages[key].show_invoice_list()
        if not first_visit and hasattr(self.pages[key], "refresh"):
            self.pages[key].refresh()
        self._sync_page_header()
        if key == "settings" and hasattr(self, "session_panel"):
            self.refresh_health()

    def eventFilter(self, watched, event):
        if (watched is getattr(self, "side", None) and hasattr(self, "session_panel")
                and event.type() in (QEvent.Type.Resize, QEvent.Type.FontChange, QEvent.Type.StyleChange)):
            self._session_timer.start(0)
        if (watched is getattr(self, "_topbar", None) and hasattr(self, "stack")
                and event.type() in (QEvent.Type.Resize, QEvent.Type.LayoutRequest,
                                     QEvent.Type.FontChange, QEvent.Type.StyleChange)):
            if not self._header_timer.isActive():
                self._header_timer.start(0)
        return super().eventFilter(watched, event)

    def _detail_available_size(self) -> QSize:
        # Reserve the natural widths even while the detail host is hidden.
        layout = self._topbar_layout
        layout.activate()                       # Measure a laid-out bar, never the empty one of a just-shown window
        available = layout.contentsRect().size()
        widgets = (self.title, self.search_button, self.alert_button)
        if self.license_button is not None:
            widgets += (self.license_button,)
        reserved = sum(w.sizeHint().expandedTo(w.minimumSizeHint()).expandedTo(w.minimumSize()).width()
                       for w in widgets)
        return QSize(max(0, available.width() - reserved - len(widgets) * layout.spacing()),
                     available.height())

    def _sync_page_header(self):
        page = self.stack.currentWidget()
        detail = None
        if isinstance(page, SalesWorkspace) and page.form_page is not None and page.currentWidget() is page.form_page:
            detail = page.form_page.header_placement
        elif isinstance(page, SettingsPage) and page.current_key is not None:
            detail = page.header_placement
        elif isinstance(page, PurchasesPage) and page.form_page is page.currentWidget():
            detail = page.form_page.header_placement
        room = self._detail_available_size() if detail is not None else QSize()
        active = detail if detail is not None and detail.header_fits(room.width(), room.height()) else None
        if active is self._external_header_page:
            return
        focus = self.focusWidget()
        restore_focus = detail is not None and focus is not None and detail.header.isAncestorOf(focus)
        if self._external_header_page is not None:
            self._external_header_page.set_header_host()
        self._external_header_page = active
        self._detail_host.setVisible(active is not None)
        if active is not None:
            active.set_header_host(self._detail_layout)
        self._topbar_layout.setStretch(0, 0 if active is not None else 1)
        self._topbar_layout.activate()
        if restore_focus:
            focus.setFocus()

    def _return_to_sales_list(self, item):
        if NAV[self.nav.row(item)][0] == "sales":
            self.pages["sales"].show_invoice_list()

    def go_key(self, key: str) -> None:
        if key == "pos":  # Action route used by the dashboard, not a sidebar section.
            if self.session.can("sales.post"):
                self.go_key("sales")
                self.pages["sales"].open_form()
            return
        for i, entry in enumerate(NAV):
            if entry[0] == key:
                if key == "sales" and self.nav.currentRow() == i:
                    self.pages["sales"].show_invoice_list()
                self.nav.setCurrentRow(i)
                return
        raise KeyError(key)

    def dashboard_navigate(self, key: str) -> None:
        if key.startswith("kpi:"):
            destination = kpi_destination(self.session, key[4:])
            if destination is None:
                return
            if destination in ("daily_sales", "collections"):
                start, end = dashboard_view.period_range(self.pages["home"].period)
                self.go_key("reports")
                page = self.pages["reports"]
                with QSignalBlocker(page.report_combo):
                    page.report_combo.setCurrentIndex(page.report_combo.findData(destination))
                page.from_edit.setText(start)
                page.to_edit.setText(end)
                page.open_filter(CUSTOM)
            else:
                self.go_key(destination)
                page = self.pages[destination]
                if destination == "installments":
                    page.setCurrentWidget(page.list_page)
                    page.list_page.open_filter("all")
                else:
                    page.open_filter("all")
            return
        self.go_key(key)
        if key == "purchases" and not self.session.readonly:
            self.pages["purchases"].open_form()

    def apply_theme(self) -> dict:
        family = settings.get(self.con, "ui.font_family", theme.DEFAULT_FONT)
        size = theme.saved_font_size(settings.get(self.con, "ui.font_size"))
        return theme.apply(self.app, self.dark, family, size)

    def set_font(self, family: str, size: int) -> None:
        settings.put_preference(self.con, "ui.font_family", family, by=self.session.user)
        settings.put_preference(self.con, "ui.font_size", str(size), by=self.session.user)
        self.colors = self.apply_theme()
        self._refresh_icons()

    def toggle_theme(self) -> None:
        self.dark = not self.dark
        self.colors = self.apply_theme()
        settings.put_preference(self.con, "ui.theme", "dark" if self.dark else "light", by=self.session.user)
        self._refresh_icons()

    def toggle_sidebar(self) -> None:
        self.collapsed = not self.collapsed
        settings.put_preference(self.con, "ui.sidebar_collapsed", "1" if self.collapsed else "0", by=self.session.user)
        self._apply_collapse()
        self._refresh_icons()

    def _apply_collapse(self) -> None:
        self.side.setFixedWidth(SIDE_NARROW if self.collapsed else SIDE_WIDE)
        self.brand.setVisible(not self.collapsed)
        self._fit_session()
        for i, entry in enumerate(NAV):
            self.nav.item(i).setText("" if self.collapsed else entry[1])

    def _fit_session(self) -> None:
        """Use the compact session layout only when the measured sidebar room cannot hold the full one."""
        panel, lay = self.session_panel, self.side.layout()
        margins = lay.contentsMargins()
        chrome = margins.top() + margins.bottom() + lay.itemAt(0).sizeHint().height() + 2 * lay.spacing()
        rows = self.nav.sizeHintForRow(0) * self.nav.count()
        full = panel.height_for(self.collapsed, False)
        compact = self.side.height() < chrome + rows + full
        if (self.collapsed, compact) != (panel.collapsed, panel.compact):
            panel.set_layout(self.collapsed, compact)

    def _refresh_icons(self) -> None:
        c = self.colors
        for i, entry in enumerate(NAV):
            self.nav.item(i).setIcon(icons.icon(entry[2], c["side_text"]))
        # The arrow points where it will move: open to the left, collapse to the right
        self.side_toggle.setIcon(icons.icon("expand" if self.collapsed else "collapse", c["side_text"]))
        self.side_toggle.setToolTip("فتح الشريط" if self.collapsed else "طي الشريط")
        self.session_panel.set_icons(self.dark, c)
        self.session_panel.theme_button.setToolTip("الوضع الفاتح (Ctrl+D)" if self.dark else "الوضع الداكن (Ctrl+D)")
        self.alert_button.setIcon(icons.icon("fa6-bell", c["text"], 18))
        self.search_button.setIcon(icons.icon("fa6-magnifying-glass", c["text"], 18))
        if self.license_button is not None:
            self.license_button.setIcon(icons.icon("fa6-lock", c["text"], 18))
        self.backup_led.recolor(c)
