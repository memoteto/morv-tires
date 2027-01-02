"""Reports screen: income statement rows by period, permission gate."""
import os
import shutil
import tempfile
import unittest
from pathlib import Path

from tests.qt_app import get_app, require_qt


@require_qt()
class ReportsPageTest(unittest.TestCase):
    def setUp(self):
        from datetime import date

        from morv.infra import ledger, users
        from morv.infra.db.bootstrap import open_main_db
        from morv.infra.db.connection import transaction
        from morv.ui.session import Session
        self.tmp = Path(tempfile.mkdtemp())
        os.environ["MORV_DATA_DIR"] = str(self.tmp)
        self.con = open_main_db(self.tmp / "morv_tires.db")
        self.addCleanup(shutil.rmtree, self.tmp, True)
        self.addCleanup(os.environ.pop, "MORV_DATA_DIR", None)
        self.addCleanup(self.con.close)
        admin = users.create_user(self.con, None, "admin", "المدير", "Admin12345", "manager")
        cashier = users.create_user(self.con, admin, "karim", "كريم", "Karim12345", "cashier")
        self.session, self.cashier_session = Session(self.con, admin), Session(self.con, cashier)
        self.app = get_app()
        with transaction(self.con):
            ledger.post_entry(self.con, admin, date.today().isoformat(), "sale", 1, "بيع",
                              [("1110", 100000, 0), ("4110", 0, 100000)])

    def page(self, session=None):
        from morv.ui.reports_page import ReportsPage
        from morv.ui.widgets import dispose
        page = ReportsPage(session or self.session)
        self.addCleanup(dispose, page, self.app)
        return page

    def test_report_picker_search_and_star_leave_the_loaded_table_alone(self):
        from PySide6.QtCore import Qt
        from PySide6.QtTest import QTest
        from morv.infra import reports
        page = self.page()
        page.show()
        page.search.setText("123")
        page._debounce.stop()
        picker = page.report_combo
        table = page.table
        picker.showPopup()
        self.app.processEvents()
        picker.query.setText("الاستاذ")
        self.assertEqual(picker.rows.rowCount(), 2)
        self.assertEqual(picker.rows.item(1).data(), "ledger")
        QTest.mouseClick(picker.results.viewport(), Qt.MouseButton.LeftButton,
                         pos=picker.results.visualRect(picker.rows.index(1, 1)).center())
        self.assertEqual(picker.rows.item(0).text(), "المفضلة")
        picker.query.clear()
        keys = [picker.rows.item(i).data() for i in range(picker.rows.rowCount())]
        self.assertCountEqual([key for key in keys if key], reports.KEYS)
        picker.query.setText("غير موجود إطلاقا")
        QTest.keyClick(picker.query, Qt.Key.Key_Return)
        QTest.keyClick(picker.query, Qt.Key.Key_Escape)
        self.assertIs(page.table, table)
        self.assertEqual(page.search.text(), "123")
        self.assertEqual(picker.currentData(), "income")
        QTest.keyClick(picker, Qt.Key.Key_Down)
        self.assertEqual(picker.currentData(), "income")
        picker.query.setText("الأستاذ")
        QTest.keyClick(picker.query, Qt.Key.Key_Return)
        self.assertEqual(picker.currentData(), "ledger")
        self.assertFalse(picker.popup.isVisible())

    def test_report_favorites_reopen_per_user_and_recheck_on_revocation(self):
        from morv.infra import settings, users
        from morv.infra.db.bootstrap import open_main_db
        from morv.ui.session import Session
        user = self.cashier_session.user
        for perm in ("reports.view", "items.cost_view"):
            users.set_permission(self.con, self.session.user, user.id, perm, True)
        picker = self.page(self.cashier_session).report_combo
        picker.showPopup()
        picker.query.setText("الأستاذ")
        picker._choose(picker.rows.index(1, 1))
        picker.hidePopup()
        self.assertEqual(settings.get(self.con, settings.report_favorites_key(self.session.user)), "")
        con = open_main_db(self.tmp / "morv_tires.db")
        self.addCleanup(con.close)
        page = self.page(Session(con, user))
        other = page.report_combo
        other.showPopup()
        self.assertEqual(other.rows.item(0).text(), "المفضلة")
        self.assertEqual(other.rows.item(1).data(), "ledger")
        users.set_permission(self.con, self.session.user, user.id, "items.cost_view", False)
        other._choose(other.rows.index(1, 0))
        self.assertNotEqual(other.currentData(), "ledger")
        self.assertNotIn("ledger", other.allowed)
        self.assertNotIn("bank_reconciliations", other.allowed)
        other.hidePopup()
        other.setCurrentIndex(other.findData("ledger"))
        self.assertEqual(page.account_combo.count(), 0)
        self.assertIsNone(page.table)
        users.set_permission(self.con, self.session.user, user.id, "items.cost_view", True)
        other.showPopup()
        other._choose(other.rows.index(1, 1))
        other.hidePopup()
        self.assertEqual(settings.get(con, settings.report_favorites_key(user)), "")

    def test_report_star_preserves_existing_choices_after_read_error(self):
        import sqlite3
        from unittest.mock import patch

        from PySide6.QtCore import Qt
        from PySide6.QtTest import QTest
        from morv.infra import settings
        actor = self.session.user
        key = settings.report_favorites_key(actor)
        settings.put_preference(self.con, key, "ledger", by=actor)
        with self.assertRaises(ValueError):
            settings.put_preference(self.con, key, "", by=self.cashier_session.user)
        picker = self.page().report_combo
        with patch.object(settings, "get", side_effect=sqlite3.OperationalError("busy")):
            picker.showPopup()
        picker.refresh_access()
        picker.query.setText("قائمة الدخل")
        QTest.keyClick(picker.query, Qt.Key.Key_Down)
        QTest.keyClick(picker.results, Qt.Key.Key_Space)
        self.assertEqual(settings.get(self.con, key), "income,ledger")
        picker.hidePopup()

    def test_report_group_survives_cost_permission_revocation(self):
        from morv.infra import users

        actor = self.cashier_session.user
        for permission in ("reports.view", "items.cost_view"):
            users.set_permission(self.con, self.session.user, actor.id, permission, True)
        page = self.page(self.cashier_session)
        page.report_combo.setCurrentIndex(page.report_combo.findData("sales_profit"))
        page.account_combo.setCurrentIndex(page.account_combo.findData("brand"))
        self.assertEqual(page.table.key, "sales_profit")
        users.set_permission(self.con, self.session.user, actor.id, "items.cost_view", False)
        page._check_access()
        self.assertEqual(page.account_combo.currentData(), "brand")
        self.assertFalse(page.account_combo.isHidden())
        page.reload()
        self.assertEqual(page.table.key, "sales_profit")
        self.assertNotIn("التكلفة", page.table.headers)
        self.assertEqual(page._loaded_scope.account, "brand")

    def test_report_parameters_follow_permissions_even_without_loaded_table(self):
        from morv.infra import users
        from morv.ui.reports_page import CUSTOM

        actor = self.cashier_session.user
        for permission in ("reports.view", "items.cost_view"):
            users.set_permission(self.con, self.session.user, actor.id, permission, True)
        page = self.page(self.cashier_session)
        page.report_combo.setCurrentIndex(page.report_combo.findData("ledger"))
        page.from_edit.setText("2026-12-31")
        page.to_edit.setText("2026-12-01")
        page.open_filter(CUSTOM)
        page.reload()
        self.assertIsNone(page.table)
        self.assertGreater(page.account_combo.count(), 0)
        users.set_permission(self.con, self.session.user, actor.id, "items.cost_view", False)
        page._check_access()
        self.assertEqual(page.account_combo.count(), 0)
        self.assertTrue(page.account_combo.isHidden())
        users.set_permission(self.con, self.session.user, actor.id, "items.cost_view", True)
        page._check_access()
        self.assertGreater(page.account_combo.count(), 0)
        self.assertFalse(page.account_combo.isHidden())

    def test_report_search_matches_the_text_the_screen_shows(self):
        page = self.page()
        page.report_combo.setCurrentIndex(page.report_combo.findData("journal"))

        def lines(query):
            page.search.setText(query)
            page._debounce.stop()
            page.reload()
            return sum(1 for row in page.model.rows if row[1] == "line")

        self.assertEqual(lines(""), 2)
        self.assertEqual(lines("1,000.00"), 2)
        self.assertEqual(lines("1000.00"), 2)
        self.assertEqual(lines("١٠٠٠"), 2)
        self.assertEqual(lines("100000"), 0)
        self.assertEqual(lines("اطارات"), 1)
        self.assertEqual(lines("الإطارات"), 1)
        self.assertEqual(lines("الصندوق"), 1)

    def test_a_wide_report_keeps_its_first_column_readable_without_a_horizontal_scroll(self):
        from PySide6.QtWidgets import QApplication
        page = self.page()
        page.resize(1020, 560)                                   # narrower than the eleven default-width columns
        page.show()
        page.report_combo.setCurrentIndex(page.report_combo.findData("daily_sales"))
        for _ in range(30):
            QApplication.processEvents()
        header = page.view.horizontalHeader()
        self.assertEqual(page.model.columnCount(), 11)
        self.assertEqual((page.model.columns[6][0], page.model.columns[-1][0]), ("بطاقة وتحويل\nومحفظة", "صافي القديم"))
        page._column_fit_key = None
        page._fit_columns()
        for _ in range(30):
            QApplication.processEvents()
        sizes = [header.sectionSize(i) for i in range(header.count())]
        self.assertGreaterEqual(sizes[0], 100, sizes)                   # the date column is never squeezed
        self.assertFalse(page.view.horizontalScrollBar().isVisible(), sizes)

    def test_a_filtered_report_says_its_totals_are_for_the_whole_report(self):
        page = self.page()
        page.report_combo.setCurrentIndex(page.report_combo.findData("journal"))
        note = "الإجماليات للتقرير كاملًا"
        self.assertNotIn(note, page.count_label.text())
        page.search.setText("الصندوق")
        page._debounce.stop()
        page.reload()
        self.assertIn(note, page.count_label.text())
        page.search.setText("")
        page._debounce.stop()
        page.reload()
        self.assertNotIn(note, page.count_label.text())

    def test_report_column_sizing_reuses_schema_and_preserves_native_fallback(self):
        from unittest.mock import patch
        from PySide6.QtWidgets import QHeaderView
        from morv.ui import theme
        from morv.ui.reports_page import ReportsPage
        from tests.qt_app import wait_until

        class AutomaticReports(ReportsPage):
            cache_column_widths = False

        class FallbackReports(ReportsPage):
            cache_sampled_column_widths = False

        self.addCleanup(theme.apply, self.app)
        theme.apply(self.app, False, theme.DEFAULT_FONT, 13)
        from morv.ui.widgets import dispose
        page = FallbackReports(self.session)
        self.addCleanup(dispose, page, self.app)
        reference = AutomaticReports(self.session)
        self.addCleanup(dispose, reference, self.app)
        for widget in (page, reference):
            widget.resize(1200, 600)
            widget.show()

        h = page.view.horizontalHeader()
        rh = reference.view.horizontalHeader()

        def geometry(widget):
            header = widget.view.horizontalHeader()
            return (tuple(header.sectionSize(i) for i in range(header.count())),
                    widget.view.viewport().width(), widget.view.horizontalScrollBar().maximum())

        def settled():
            stretch = page.table.stretch
            rh.setSectionResizeMode(stretch, QHeaderView.ResizeMode.Stretch)
            self.assertTrue(wait_until(lambda: not page._column_fit_timer.isActive()
                                       and page._column_fit_key ==
                                       (h.resizeContentsPrecision(), tuple(page.model.rows))
                                       and geometry(page) == geometry(reference)),
                            (geometry(page), geometry(reference)))
            self.assertEqual(page.table, reference.table)
            self.assertEqual(page.model.rows, reference.model.rows)
            self.assertEqual(h.sectionResizeMode(stretch), QHeaderView.ResizeMode.Stretch)
            precision = h.resizeContentsPrecision()
            automatic = precision >= 0 and page.model.rowCount() > precision
            for i in range(h.count()):
                if i != stretch:
                    expected = (QHeaderView.ResizeMode.ResizeToContents if automatic
                                else QHeaderView.ResizeMode.Fixed)
                    self.assertEqual(h.sectionResizeMode(i), expected)

        settled()
        with patch.object(page.view, "resizeColumnToContents",
                          wraps=page.view.resizeColumnToContents) as fit:
            page.hide()
            page.show()
            page.reload()
            settled()
            fit.assert_not_called()
            for widget in (page, reference):
                widget.compare_box.setChecked(True)
            settled()
            self.assertGreater(fit.call_count, 0)

            for widget in (page, reference):
                widget.compare_box.setChecked(False)
                widget.report_combo.setCurrentIndex(widget.report_combo.findData("ledger"))
            settled()
            self.assertNotEqual(page.table.stretch, 0)
            for query in ("no-such-line", ""):
                for widget in (page, reference):
                    widget.search.setText(query)
                    widget._debounce.stop()
                    widget.reload()
                settled()

            for widget in (page, reference):
                widget.resize(1000, 600)
            settled()
            fit.reset_mock()
            theme.apply(self.app, True, theme.DEFAULT_FONT, 18)
            settled()
            self.assertGreater(fit.call_count, 0)

            # A low sampling limit exercises the same fallback as a large report.
            h.setResizeContentsPrecision(1)
            rh.setResizeContentsPrecision(1)
            for widget in (page, reference):
                widget.reload()
            self.assertGreater(page.model.rowCount(), 1)
            settled()
            h.setResizeContentsPrecision(1000)
            rh.setResizeContentsPrecision(1000)
            for widget in (page, reference):
                widget.reload()
            settled()

        # Losing the table clears its schema, including when that report returns.
        page._drop_table("Unavailable")
        self.assertIsNone(page._column_schema)
        self.assertFalse(page.export_pdf_btn.isEnabled())
        page.reload()
        settled()

    def test_sampled_report_widths_are_reused_only_for_unchanged_context(self):
        from datetime import date

        from PySide6.QtWidgets import QHeaderView
        from morv.infra import ledger
        from morv.infra.db.connection import transaction
        from morv.ui import theme
        from morv.ui.reports_page import ReportsPage
        from morv.ui.widgets import dispose
        from tests.qt_app import wait_until

        class AutomaticReports(ReportsPage):
            cache_column_widths = False

        with transaction(self.con):
            for n in range(80):
                source = "test_" + ("W" * 32 if n == 79 else "short")
                ledger.post_entry(self.con, self.session.user, date.today().isoformat(),
                                  source, n + 2, "sample",
                                  [("1110", 100, 0), ("4110", 0, 100)])

        self.addCleanup(theme.apply, self.app)
        theme.apply(self.app, False, theme.DEFAULT_FONT, 13)
        page = self.page()
        reference = AutomaticReports(self.session)
        self.addCleanup(dispose, reference, self.app)
        for widget in (page, reference):
            widget.resize(1200, 600)
            widget.view.horizontalHeader().setResizeContentsPrecision(10)
            widget.report_combo.setCurrentIndex(widget.report_combo.findData("ledger"))
            widget.show()

        header = page.view.horizontalHeader()
        rh = reference.view.horizontalHeader()
        auto = QHeaderView.ResizeMode.ResizeToContents
        fixed = QHeaderView.ResizeMode.Fixed
        stretch = QHeaderView.ResizeMode.Stretch

        def geometry(widget):
            h = widget.view.horizontalHeader()
            return (tuple(h.sectionSize(i) for i in range(h.count())),
                    widget.view.viewport().size(), widget.view.horizontalScrollBar().maximum())

        def settled(mode):
            rh.setSectionResizeMode(reference.table.stretch, stretch)
            self.assertTrue(wait_until(lambda: not page._column_fit_timer.isActive()
                                       and geometry(page) == geometry(reference)),
                            (geometry(page), geometry(reference)))
            self.assertEqual(page.table, reference.table)
            self.assertEqual(page.model.rows, reference.model.rows)
            for i in range(header.count()):
                self.assertEqual(header.sectionResizeMode(i), stretch if i == page.table.stretch else mode)

        self.assertGreater(page.model.rowCount(), header.resizeContentsPrecision())
        settled(auto)
        initial_width = header.sectionSize(1)
        page.hide()
        self.assertEqual(header.sectionResizeMode(1), fixed)
        page.show()
        page.reload()
        settled(fixed)
        self.assertEqual(header.sectionSize(1), initial_width)

        # The wide document identifier is outside the first sampled window.
        for widget in (page, reference):
            widget.view.scrollToBottom()
        settled(auto)
        self.assertGreater(header.sectionSize(1), initial_width)

        for widget in (page, reference):
            widget.view.scrollToTop()
        settled(auto)
        page.hide()
        page.show()
        page.reload()
        settled(fixed)
        with transaction(self.con):
            ledger.post_entry(self.con, self.session.user, date.today().isoformat(),
                              "test_new", 100, "fresh",
                              [("1110", 100, 0), ("4110", 0, 100)])
        for widget in (page, reference):
            widget.reload()
        settled(auto)

        page.hide()
        page.show()
        page.reload()
        settled(fixed)
        for widget in (page, reference):
            widget.resize(1000, 600)
        settled(auto)

        page.hide()
        page.show()
        page.reload()
        settled(fixed)
        theme.apply(self.app, True, theme.DEFAULT_FONT, 18)
        settled(auto)

    def test_manager_sees_the_statement_ending_with_the_net_result(self):
        page = self.page()
        self.assertEqual(page.model.rows[-1][1], "grand")
        self.assertEqual(page.model.rows[-1][2][2], 100000)

    def test_partner_report_lists_partners_and_account_report_lists_accounts(self):
        page = self.page()
        page.report_combo.setCurrentIndex(page.report_combo.findData("ledger"))
        self.assertGreater(page.account_combo.count(), 10)
        page.report_combo.setCurrentIndex(page.report_combo.findData("partner"))
        self.assertEqual(page.account_combo.count(), 0)          # no partners in this fixture
        self.assertIn("شريكًا", page.count_label.text())
        page.report_combo.setCurrentIndex(page.report_combo.findData("ledger"))
        self.assertGreater(page.account_combo.count(), 10)

    def test_document_menu_actions_are_shared_and_preserve_callbacks(self):
        from PySide6.QtWidgets import QPushButton, QWidget
        from morv.ui import printing
        from morv.ui.widgets import dispose
        from tools.record_action_checks import inspect_document_popup

        owner = QWidget()
        self.addCleanup(dispose, owner, self.app)
        owner.footer = QWidget(owner)
        anchor = QPushButton(owner)
        hits = []
        entries = [("تحميل", lambda: hits.append("download"), True, "fa6-download"),
                   ("إرسال", lambda: hits.append("send"), False, "fa6-envelope")]
        button, actions = printing.document_menu(owner, "المستند", "fa6-eye", entries)

        def inspect(menu):
            self.assertEqual(menu.objectName(), button.menu().objectName())
            self.assertEqual([a.text() for a in menu.actions()], list(actions))
            for action in menu.actions():
                reference = actions[action.text()]
                self.assertEqual(action.isEnabled(), reference.isEnabled())
                self.assertTrue(action.isIconVisibleInMenu())
                self.assertFalse(action.icon().isNull())
            menu.actions()[0].trigger()
            menu.actions()[1].setEnabled(True)
            menu.actions()[1].trigger()

        owner.show()
        anchor.show()
        inspect_document_popup(lambda: printing.popup_document_entries(anchor, entries), inspect)
        actions["تحميل"].trigger()
        actions["إرسال"].setEnabled(True)
        actions["إرسال"].trigger()
        self.assertEqual(hits, ["download", "send", "download", "send"])
        actions["تحميل"].setVisible(False)
        actions["إرسال"].setVisible(False)
        self.assertTrue(button.isHidden())

    def test_unconfigured_share_has_reason_and_refreshes_without_blocking_exports(self):
        from dataclasses import replace
        from morv.infra import internal_recipients, shop, whatsapp
        from morv.ui import printing

        actor = self.session.user
        shop.save_identity(self.con, actor, shop.Shop(name="Test Shop", phone="01000000099"))
        page = self.page()
        self.assertFalse(page.share_report_btn.isEnabled())
        self.assertIn("مستلم داخلي", page.share_report_btn.toolTip())
        self.assertTrue(page.print_report_btn.isEnabled())
        self.assertTrue(page.export_pdf_btn.isEnabled())
        self.assertTrue(page.notice.isHidden())
        internal_recipients.save(self.con, actor, "Recipient", "", "01000000088",
                                 expected=internal_recipients.load(self.con), confirmed=True)
        page._sync_document_buttons()
        self.assertFalse(page.share_report_btn.isEnabled())
        self.assertIn("غير مفعّل", page.share_report_btn.toolTip())
        old = whatsapp.load(self.con)
        whatsapp.save(self.con, actor, replace(old, enabled=True, enabled_types=("internal_document",)), expected=old)
        page._sync_document_buttons()
        self.assertEqual(printing.internal_sharing_status(self.session)[0], ("واتساب",))
        self.assertTrue(page.share_report_btn.isEnabled())
        self.assertIn("واتساب", page.share_report_btn.toolTip())
        self.assertTrue(page.notice.isHidden())
        internal_recipients.save(self.con, actor, "", "", "", expected=internal_recipients.load(self.con),
                                 confirmed=True)
        page._sync_document_buttons()
        self.assertFalse(page.share_report_btn.isEnabled())
        self.assertTrue(page.export_csv_btn.isEnabled())

    def test_period_picker_moves_only_when_measured_header_fits(self):
        from datetime import date
        from PySide6.QtCore import QAbstractEventDispatcher, QEvent
        from PySide6.QtWidgets import QAbstractItemView, QHeaderView
        from morv.ui import tokens
        from morv.ui.reports_page import CUSTOM
        from tests.qt_app import wait_until
        from tools.ui_audit import _settle, _wait_for_events

        page = self.page()
        page.resize(1300, 650)
        page.show()
        _settle(self.app)
        self.assertTrue(page._period_in_header)
        self.assertIs(page.filter_combo.parentWidget(), page.report_combo.parentWidget())
        host = page.report_combo.parentWidget()
        header = page.view.horizontalHeader()
        scrollbar = page.view.horizontalScrollBar()
        dispatcher = QAbstractEventDispatcher.instance()
        self.assertIsNotNone(dispatcher)
        watched = {"view": page.view, "horizontal": header,
                   "vertical": page.view.verticalHeader(), "viewport": page.view.viewport(),
                   "header_viewport": header.viewport(), "scrollbar": scrollbar}
        ranges = []
        scrollbar.rangeChanged.connect(lambda low, high: ranges.append((low, high)))

        def native_timers():
            return {name: [(info.timerId, info.interval) for info in dispatcher.registeredTimers(widget)
                           if info.interval == 0]
                    for name, widget in watched.items()}

        def geometry():
            return dict(mode=page.view.horizontalScrollMode().name, viewport=page.view.viewport().width(),
                        maximum_viewport=page.view.maximumViewportSize().width(), columns=header.length(),
                        sections=tuple(header.sectionSize(i) for i in range(header.count())),
                        scroll=scrollbar.maximum(), value=scrollbar.value(), visible=scrollbar.isVisible(),
                        rows=page.model.rowCount(), joined=page._period_in_header,
                        fit_timer=page._column_fit_timer.isActive(), period_timer=page._period_timer.isActive())

        def settle_native(label):
            # The shared audit barrier observes QTimer children, not QBasicTimers registered on the view.
            # Capture the original observation and drain native layout work without waiting for a desired range.
            _settle(self.app)
            before_timers = native_timers()
            before = geometry()
            transitions_start = len(ranges)

            def idle():
                return (not any(native_timers().values()) and not page._column_fit_timer.isActive()
                        and not page._period_timer.isActive())

            _wait_for_events()
            self.app.sendPostedEvents(None, QEvent.Type.LayoutRequest)
            first_idle = wait_until(idle)
            _wait_for_events()
            self.app.sendPostedEvents(None, QEvent.Type.LayoutRequest)
            second_idle = wait_until(idle)
            after = geometry()
            print(f"REPORT_NATIVE_LAYOUT {label} before={before} timers={before_timers} "
                  f"after={after} remaining={native_timers()} ranges={ranges[transitions_start:]}",
                  flush=True)
            self.assertTrue(first_idle and second_idle, "native view/header timers did not settle")
            return after

        page.set_filter(CUSTOM)
        page.resize(1000, 650)
        settle_native("blank_custom")
        self.assertIs(page.filter_combo.parentWidget(), host)
        self.assertLessEqual(host.minimumSizeHint().width(), host.width())
        self.assertEqual(page.filter_combo.currentData(), CUSTOM)
        self.assertTrue(page.from_edit.isVisible())
        self.assertTrue(page.to_edit.isVisible())
        self.assertIsNone(page.table)
        self.assertEqual(page.model.rowCount(), 0)
        self.assertEqual(page.view.horizontalScrollMode(), QAbstractItemView.ScrollMode.ScrollPerItem)
        self.assertLessEqual(header.length(), page.view.viewport().width())
        self.assertEqual(scrollbar.maximum(), 0)
        self.assertFalse(scrollbar.isVisible())
        self.assertEqual(page.layout().contentsMargins().left(), tokens.LAYOUT["page_margin"])

        today = date.today().isoformat()
        page.from_edit.setText(today)
        page.to_edit.setText(today)
        page.reload()
        settle_native("valid_custom")
        self.assertIsNotNone(page.table)
        self.assertEqual(page._loaded_period, (today, today))
        self.assertFalse(scrollbar.isVisible())
        for width in (1300, 1000, 1300):
            page.resize(width, 650)
            settle_native(f"resize_{width}")
            self.assertIs(page.filter_combo.parentWidget(), host)
            self.assertEqual(page.filter_combo.currentData(), CUSTOM)
            self.assertFalse(scrollbar.isVisible())

        # Exercise real overflow with the original, unmodified native scrolling mode.
        stretch = page.table.stretch
        try:
            header.setSectionResizeMode(stretch, QHeaderView.ResizeMode.Fixed)
            header.resizeSection(stretch, page.view.viewport().width() + 120)
            settle_native("overflow_original")
            self.assertGreater(header.length(), page.view.viewport().width())
            self.assertTrue(scrollbar.isVisible())
            self.assertGreater(scrollbar.maximum(), 0)
            scrollbar.setValue(scrollbar.maximum())
            self.assertEqual(scrollbar.value(), scrollbar.maximum())
        finally:
            scrollbar.setValue(0)
            page._configure_column_sizing(stretch)
            settle_native("restored_original")
        self.assertLessEqual(header.length(), page.view.viewport().width())
        self.assertEqual(scrollbar.maximum(), 0)
        self.assertFalse(scrollbar.isVisible())
        self.assertEqual(page.view.horizontalScrollMode(), QAbstractItemView.ScrollMode.ScrollPerItem)
        # Repeat the empty-state transition at the width of the original Linux failure.
        page.resize(1000, 650)
        page.from_edit.clear()
        page.to_edit.clear()
        page.reload()
        settle_native("original_mode_blank_again")
        self.assertIsNone(page.table)
        self.assertEqual(page.model.rowCount(), 0)
        self.assertLessEqual(header.length(), page.view.viewport().width())
        self.assertEqual(scrollbar.maximum(), 0)
        self.assertFalse(scrollbar.isVisible())
        self.assertIs(page.filter_combo.parentWidget(), host)
        self.assertEqual(page.filter_combo.currentData(), CUSTOM)
        self.assertEqual(page.view.horizontalScrollMode(), QAbstractItemView.ScrollMode.ScrollPerItem)

    def test_direct_share_actions_capture_loaded_scope_and_refuse_search(self):
        from dataclasses import replace
        from unittest.mock import patch
        from morv.infra import email_config, internal_recipients, shop, whatsapp
        from tests.test_email_foundation import config

        actor = self.session.user
        shop.save_identity(self.con, actor, shop.Shop(name="Test Shop", phone="01000000099"))
        email_config.save(self.con, actor, config(), expected=email_config.load(self.con))
        old = whatsapp.load(self.con)
        whatsapp.save(self.con, actor, replace(old, enabled=True, enabled_types=("internal_document",)), expected=old)
        internal_recipients.save(self.con, actor, "Internal recipient", "internal@example.com", "01000000088",
                                 expected=internal_recipients.load(self.con), confirmed=True)
        page = self.page()
        self.assertTrue(page.share_report_btn.isEnabled())
        with patch("morv.ui.printing.popup_document_entries") as popup, \
                patch("morv.ui.email_documents.open_ref") as email, \
                patch("morv.ui.whatsapp_documents.open_shared_whatsapp") as wa:
            page.share_report()
            popup.assert_called_once()
            entries = popup.call_args.args[1]
            self.assertEqual({label for label, *_ in entries}, {"البريد الإلكتروني", "واتساب"})
            for _, callback, _, _ in entries:
                callback()
            ref = email.call_args.args[2]
            self.assertEqual(ref.kind, "internal_report")
            self.assertEqual(ref.report_scope, page._loaded_scope)
            self.assertEqual(wa.call_args.kwargs["report_scope"], ref.report_scope)
            popup.reset_mock()
            page.search.setText("test")
            page.share_report()
            popup.assert_not_called()
            self.assertIn("امسح البحث", page.notice.text())

    def test_report_picker_switches_tables_and_exports(self):
        import os
        from morv.infra.reports import KEYS as reports_keys
        self.con.execute(          # the item card needs one stocked item to open on
            "INSERT INTO items (kind, code, name, name_norm, price_retail, price_wholesale, price_super) "
            "VALUES ('tire','TR-1','إطار','اطار',100,100,100)")
        page = self.page()
        # the picker is grouped now: headers carry no data, and the reports keep the catalogue's order
        from morv.infra.reports import GROUPS
        combo = page.report_combo
        self.assertEqual([combo.itemData(i) for i in range(combo.count()) if combo.itemData(i)],
                         list(reports_keys))
        self.assertEqual([combo.itemText(i).strip() for i in range(combo.count()) if not combo.itemData(i)],
                         [group for group, _keys in GROUPS])
        for key in ("trial", "ledger", "sales_profit", "aging", "suspended", "daily_sales", "top_items",
                    "slow_moving", "journal", "suppliers", "income", "credit_aging", "stock_valuation",
                    "expenses", "collections", "purchases", "returns", "item_card", "supplier_aging", "vat"):
            page.report_combo.setCurrentIndex(page.report_combo.findData(key))
            self.assertEqual(page.table.key, key)
            self.assertEqual(page.model.columnCount(), len(page.table.headers))
        self.assertTrue(page.account_combo.isHidden())
        page.report_combo.setCurrentIndex(page.report_combo.findData("ledger"))
        self.assertFalse(page.account_combo.isHidden())
        for ext, fn in (("csv", page.export_csv_to), ("pdf", page.export_pdf_to)):
            path = os.path.join(self.tmp, f"r.{ext}")
            fn(path)
            self.assertGreater(os.path.getsize(path), 100)
        with open(os.path.join(self.tmp, "r.pdf"), "rb") as f:
            self.assertEqual(f.read(4), b"%PDF")

    def test_xlsx_exports_every_report_with_original_order_and_amounts(self):
        from datetime import date, datetime
        from decimal import Decimal
        from openpyxl import load_workbook
        from openpyxl.utils.cell import coordinate_from_string
        from morv.infra import reports, treasury
        from morv.ui import report_export
        treasury.add_partner(self.con, self.session.user, "شريك اختبار")
        self.con.execute(
            "INSERT INTO items (kind, code, name, name_norm, price_retail, price_wholesale, price_super) "
            "VALUES ('tire','TR-1','إطار','اطار',100,100,100)")
        page = self.page()
        for key in reports.KEYS:
            with self.subTest(key=key):
                page.report_combo.setCurrentIndex(page.report_combo.findData(key))
                self.assertEqual(page.table.key, key)
                path = self.tmp / f"{key}.xlsx"
                page.export_xlsx_to(str(path))
                workbook = load_workbook(path)
                try:
                    sheet = workbook.active
                    self.assertTrue(sheet.sheet_view.rightToLeft)
                    header = coordinate_from_string(sheet.freeze_panes)[1] - 1
                    self.assertEqual(tuple(c.value for c in sheet[header]), page.table.headers)
                    self.assertEqual(sheet.max_row, header + len(page.table.rows))
                    declared_types = reports.typed_columns(page.table)
                    for row, (_, values) in enumerate(page.table.rows, start=header + 1):
                        for col, (value, field) in enumerate(zip(values, page.table.kinds, strict=True), start=1):
                            cell = sheet.cell(row, col)
                            if field == reports.MONEY and type(value) is int:
                                self.assertEqual(Decimal(str(cell.value)) * 100, value)
                                self.assertEqual(cell.data_type, "n")
                            elif value is None or value == "":
                                self.assertIn(cell.value, (None, ""))
                            elif type(value) is int:
                                self.assertEqual(cell.value, value)
                            elif (declared := report_export._declared_cell(str(value).strip(), declared_types[col - 1])):
                                self.assertEqual(cell.value, declared[0])
                                self.assertEqual(cell.data_type, "n")
                            elif field == reports.DATE and report_export._date_cell(str(value)):
                                expected = report_export._date_cell(str(value))[0]
                                if type(expected) is date:
                                    expected = datetime.combine(expected, datetime.min.time())
                                self.assertEqual(cell.value, expected)
                            else:
                                self.assertEqual(cell.value, str(value))
                finally:
                    workbook.close()

    def test_every_declared_typed_column_names_a_real_report_and_header(self):
        from pathlib import Path
        from morv.infra import reports
        source = Path(reports.__file__).read_text(encoding="utf-8")
        body = source.split("TYPED_COLUMNS: dict", 1)[1].split("def typed_columns", 1)[0]
        scan = source.replace(body, "")
        for key, columns in reports.TYPED_COLUMNS.items():
            self.assertIn(key, reports.KEYS)
            for header, kind in columns.items():
                self.assertIn(kind, (reports.WHOLE, reports.PERCENT))
                self.assertIn(f'"{header}"', scan, f"{key}: {header}")

    def test_cash_count_history_picker_and_read_only_pdf(self):
        from datetime import date
        from morv.infra import cash_closing
        from morv.ui.reports_page import CUSTOM

        day = date.today().isoformat()
        closing = cash_closing.close_day(self.con, self.session.user, request_key="ui-closing-key",
                                         closing_date=day, counted=99_000, expected_book=100_000, memo="عجز")
        page = self.page()
        page.from_edit.setText(day)
        page.to_edit.setText(day)
        page.set_filter(CUSTOM)
        page.report_combo.setCurrentIndex(page.report_combo.findData("cash_count_history"))
        self.assertEqual(page.table.key, "cash_count_history")
        self.assertEqual(page.table.rows[0][1][:6], (day, closing.number, "ساري", 100_000, 99_000, -1000))
        self.assertFalse(page.can_edit())
        self.assertTrue(page.account_combo.isHidden())
        before = tuple(self.con.iterdump())
        path = self.tmp / "cash_count_history.pdf"
        page.export_pdf_to(str(path))
        self.assertEqual(path.read_bytes()[:4], b"%PDF")
        self.assertEqual(tuple(self.con.iterdump()), before)

    def test_vat_differences_picker_and_read_only_export(self):
        from datetime import date
        from morv.infra import ledger
        from morv.infra.db.connection import transaction
        from morv.ui.reports_page import CUSTOM
        day = date.today().isoformat()
        with transaction(self.con):
            entry = ledger.post_entry(self.con, self.session.user, day, "treasury_movement", 987654,
                                      "اختبار قيد غير مصنف", [("1520", 1000, 0), ("1110", 0, 1000)])
        page = self.page()
        page.from_edit.setText(day)
        page.to_edit.setText(day)
        page.set_filter(CUSTOM)
        page.report_combo.setCurrentIndex(page.report_combo.findData("vat_differences"))
        self.assertEqual(page.table.key, "vat_differences")
        self.assertEqual(page.table.rows, (
            ("line", (day, "treasury_movement#987654", str(entry), "1520", None, 1000, None)),))
        self.assertFalse(page.can_edit())
        before = tuple(self.con.iterdump())
        path = self.tmp / "vat_differences.pdf"
        page.export_pdf_to(str(path))
        self.assertEqual(path.read_bytes()[:4], b"%PDF")
        self.assertEqual(tuple(self.con.iterdump()), before)

    def test_xlsx_preserves_codes_signed_money_and_literal_text(self):
        from decimal import Decimal
        from openpyxl import load_workbook
        from xml.etree import ElementTree
        from zipfile import ZipFile
        from PySide6.QtGui import QColor, QImage
        from morv.infra import paths, reports
        from morv.infra.shop import Shop, LOGO_FILE
        from morv.ui import report_export, tokens
        image = QImage(64, 32, QImage.Format.Format_RGB32)
        image.fill(QColor("white"))
        self.assertTrue(image.save(str(paths.data_dir() / LOGO_FILE), "PNG"))
        table = reports.Table("test", "=title", "من 2026-11-01 إلى 2026-11-28 · ملاحظة",
                              ("البيان", "الكود", "المبلغ"), (reports.TEXT, reports.CODE, reports.MONEY),
                              (("line", ("=1+1", "00021", -20001)),
                               ("grand", ("@literal", "+012", 0))))
        shop = Shop(name="محل اختبار", phone="01000000000", tax_registered=True, tax_id="123-456-789")
        path = self.tmp / "sample.xlsx"
        report_export.export_xlsx(table, str(path), shop=shop, operator="المدير")
        workbook = load_workbook(path)
        try:
            sheet = workbook.active
            header = sheet[sheet.freeze_panes].row - 1
            title = next(cell for cell in sheet[1] if cell.value == "=title")
            self.assertGreater(title.column, 1)
            self.assertEqual(title.data_type, "s")
            self.assertEqual(title.alignment.horizontal, "left")
            self.assertEqual(sheet["A2"].value, "محل اختبار")
            self.assertEqual(sheet["A2"].alignment.horizontal, "right")
            self.assertEqual(sheet["A3"].value, "هاتف: 01000000000")
            self.assertEqual(sheet["A4"].value, "رقم التسجيل الضريبي: 123-456-789")
            self.assertEqual(sheet.cell(header + 1, 1).data_type, "s")
            self.assertEqual(sheet.cell(header + 1, 1).value, "=1+1")
            self.assertEqual(sheet.cell(header + 1, 2).value, "00021")
            self.assertEqual(sheet.cell(header + 2, 2).value, "+012")
            amount = sheet.cell(header + 1, 3)
            self.assertEqual(Decimal(str(amount.value)), Decimal("-200.01"))
            self.assertEqual(amount.number_format, "#,##0.00;-#,##0.00;0.00")
            self.assertEqual(sheet.cell(header + 2, 3).value, 0)
            self.assertEqual(sheet.cell(header + 2, 3).fill.fgColor.rgb[-6:], tokens.LIGHT["primary_soft"][1:])
            # Inspect the real OOXML drawing instead of the optional Pillow reader.
            with ZipFile(path) as archive:
                drawing = ElementTree.fromstring(archive.read("xl/drawings/drawing1.xml"))
                ns = {"x": "http://schemas.openxmlformats.org/drawingml/2006/spreadsheetDrawing"}
                anchors = drawing.findall("x:oneCellAnchor", ns)
                self.assertEqual(len(anchors), 1)
                self.assertEqual(anchors[0].findtext("x:from/x:col", namespaces=ns), "0")
                self.assertEqual(anchors[0].findtext("x:from/x:row", namespaces=ns), "0")
                self.assertEqual(len(anchors[0].findall("x:pic", ns)), 1)
                extent = anchors[0].find("x:ext", ns)
                self.assertEqual((extent.get("cx"), extent.get("cy")), (str(36 * 9525), str(18 * 9525)))
                media = [name for name in archive.namelist() if name.startswith("xl/media/")]
                self.assertEqual(len(media), 1)
                relations = ElementTree.fromstring(archive.read("xl/drawings/_rels/drawing1.xml.rels"))
                self.assertEqual(len(relations), 1)
                self.assertEqual(relations[0].get("Target").lstrip("/"), media[0])
                self.assertEqual(media[0], "xl/media/image1.png")
                payload = archive.read(media[0])
                self.assertEqual(payload, (paths.data_dir() / LOGO_FILE).read_bytes())
                decoded = QImage.fromData(payload)
                self.assertEqual(decoded.size(), image.size())
                self.assertEqual(decoded.pixelColor(0, 0), QColor("white"))
            self.assertIn("المدير", sheet.oddFooter.right.text)
            self.assertEqual(sheet.oddFooter.left.text, "صفحة &P من &N")
        finally:
            workbook.close()

    def test_xlsx_logo_jpeg_and_empty_or_disabled_logo(self):
        from zipfile import ZipFile
        from PySide6.QtGui import QColor, QImage
        from morv.infra import paths, reports
        from morv.infra.shop import Shop, LOGO_FILE
        from morv.ui import report_export

        path = paths.data_dir() / LOGO_FILE
        image = QImage(40, 80, QImage.Format.Format_RGB32)
        image.fill(QColor("red"))
        table = reports.Table("test", "تقرير", "", ("البيان", "المبلغ"),
                              (reports.TEXT, reports.MONEY), (("line", ("اختبار", 100)),))
        for case in ("jpeg", "bmp", "disabled", "invalid", "missing"):
            with self.subTest(case=case):
                if case in ("jpeg", "disabled"):
                    self.assertTrue(image.save(str(path), "JPEG"))
                elif case == "bmp":
                    self.assertTrue(image.save(str(path), "BMP"))
                elif case == "invalid":
                    path.write_bytes(b"not an image")
                else:
                    path.unlink(missing_ok=True)
                target = self.tmp / f"{case}.xlsx"
                report_export.export_xlsx(table, str(target), shop=Shop(show_logo=case != "disabled"))
                with ZipFile(target) as archive:
                    media = [name for name in archive.namelist() if name.startswith("xl/media/")]
                    self.assertEqual(len(media), int(case in ("jpeg", "bmp")))
                    if media:
                        payload = archive.read(media[0])
                        self.assertEqual(media[0], "xl/media/image1.jpeg" if case == "jpeg"
                                         else "xl/media/image1.png")
                        if case == "jpeg":
                            self.assertEqual(payload, path.read_bytes())
                        decoded = QImage.fromData(payload)
                        self.assertEqual(decoded.size(), image.size())
                        self.assertGreater(decoded.pixelColor(0, 0).red(), 240)

    def test_spreadsheet_dialog_defaults_to_xlsx_and_retains_csv(self):
        from unittest.mock import patch
        page = self.page()
        for name, selected, method in (("report", "Excel (*.xlsx)", "export_xlsx_to"),
                                       ("report", "CSV (*.csv)", "export_csv_to")):
            with patch("morv.ui.reports_page.QFileDialog.getSaveFileName", return_value=(name, selected)) as dialog:
                with patch.object(page, method) as export:
                    page.export_csv()
                self.assertTrue(dialog.call_args.args[2].endswith(".xlsx"))
                export.assert_called_once_with(name + (".xlsx" if method == "export_xlsx_to" else ".csv"))

    def test_report_header_tracks_the_loaded_report(self):
        from morv.infra import reports
        page = self.page()
        for key in ("vat", "income", "trial"):
            with self.subTest(key=key):
                page.report_combo.setCurrentIndex(page.report_combo.findData(key))
                self.assertEqual(page.table.key, key)
                self.assertEqual(page.count_label.text(), page.total())
                self.assertIn(page.table.title, page.count_label.text())
                self.assertIn(reports.headline(page.table), page.count_label.text())

    def test_switching_reports_closes_old_preview_even_with_matching_row_ids(self):
        page = self.page()
        page.resize(900, 550)
        page.show()
        self.app.processEvents()
        page.show_preview_id(page.model.rows[0][0])
        self.assertFalse(page.preview.isHidden())
        page.report_combo.setCurrentIndex(page.report_combo.findData("vat"))
        self.assertEqual(page.table.key, "vat")
        self.assertIsNone(page.current_id)
        self.assertTrue(page.preview.isHidden())
        self.assertFalse(page.list_panel.isHidden())
        page.show_preview_id(page.model.rows[1][0])
        self.assertEqual(page.preview_title.text(), "ضريبة المبيعات")
        page.report_combo.setCurrentIndex(page.report_combo.findData("income"))
        self.assertTrue(page.preview.isHidden())
        self.assertIsNone(page.current_id)
        self.assertFalse(page.list_panel.isHidden())

    def test_vat_report_uses_the_existing_picker_and_export(self):
        page = self.page()
        page.report_combo.setCurrentIndex(page.report_combo.findData("vat"))
        self.assertEqual(page.table.key, "vat")
        self.assertTrue(page.account_combo.isHidden())
        self.assertTrue(page.compare_box.isHidden())
        for ext, fn in (("csv", page.export_csv_to), ("pdf", page.export_pdf_to)):
            path = self.tmp / f"vat.{ext}"
            fn(str(path))
            self.assertGreater(path.stat().st_size, 100)
        self.assertIn("صافي ضريبة الفترة", (self.tmp / "vat.csv").read_text(encoding="utf-8-sig"))
        self.assertEqual((self.tmp / "vat.pdf").read_bytes()[:4], b"%PDF")

    def test_pdf_header_is_a_visible_paragraph_with_ltr_dates(self):
        from morv.ui.report_export import table_html
        page = self.page()
        html = table_html(page.table)
        self.assertNotIn("<h2>", html)
        self.assertIn("font-size:16pt", html)
        self.assertIn("<span dir='ltr'>", html)
        self.assertNotIn("تاريخ ووقت الطباعة", html)

    def test_report_row_styles_follow_theme_and_leave_detail_rows_plain(self):
        from PySide6.QtCore import Qt
        from morv.ui import theme, tokens
        page = self.page()
        page.report_combo.setCurrentIndex(page.report_combo.findData("vat"))
        previous = self.app.palette()
        try:
            for colors in (tokens.LIGHT, tokens.DARK):
                self.app.setPalette(theme.palette(colors))
                for row, (_, kind, _) in enumerate(page.model.rows):
                    index = page.model.index(row, 0)
                    font = page.model.data(index, Qt.ItemDataRole.FontRole)
                    brush = page.model.data(index, Qt.ItemDataRole.BackgroundRole)
                    if kind == "line":
                        self.assertIsNone(font)
                        self.assertIsNone(brush)
                    else:
                        self.assertTrue(font.bold())
                        self.assertEqual(brush.color().name(), colors[tokens.REPORT_ROW_BACKGROUND[kind]].lower())
        finally:
            self.app.setPalette(previous)

    def test_pdf_columns_and_signed_values_follow_reading_order(self):
        from PySide6.QtGui import QTextDocument
        from morv.infra.reports import CODE, DATE, MONEY, TEXT, Table
        from morv.ui.report_export import table_html
        table = Table("test", "تقرير", "من 2026-11-01 إلى 2026-11-28",
                      ("البيان", "المستند", "التاريخ", "المبلغ"), (TEXT, CODE, DATE, MONEY),
                      (("grand", ("اختبار", "INV-123", "2026-11-01", -20000)),))
        doc = QTextDocument()
        from morv.infra.shop import Shop
        doc.setHtml(table_html(table, shop=Shop(name="محل اختبار")))
        doc.setTextWidth(800)
        doc.documentLayout().documentSize()
        head, frame = doc.rootFrame().childFrames()
        title = head.cellAt(0, 0).firstCursorPosition().block()
        identity = head.cellAt(0, 1).firstCursorPosition().block()
        self.assertEqual(title.text(), table.title)
        self.assertEqual(identity.text(), "محل اختبار")
        self.assertLess(doc.documentLayout().blockBoundingRect(title).x(),
                        doc.documentLayout().blockBoundingRect(identity).x())
        self.assertEqual(frame.columns(), len(table.headers))
        blocks = [frame.cellAt(0, col).firstCursorPosition().block() for col in range(4)]
        self.assertEqual([block.text() for block in blocks], list(reversed(table.headers)))
        xs = [doc.documentLayout().blockBoundingRect(block).x() for block in blocks]
        self.assertEqual(xs, sorted(set(xs)))
        cells = [frame.cellAt(1, col).firstCursorPosition().block() for col in range(4)]
        for block, expected in zip(cells, ("-200.00", "2026-11-01", "INV-123", "اختبار"), strict=True):
            self.assertEqual(block.text().strip("\u202a\u202c"), expected)
        amount = cells[0]
        line = amount.layout().lineAt(0)
        sign = amount.text().index("-")
        self.assertLess(line.cursorToX(sign)[0], line.cursorToX(sign + 1)[0])
        self.assertIn("محل اختبار", doc.toPlainText())
        self.assertNotIn("تاريخ ووقت الطباعة", doc.toPlainText())

    def test_report_pdf_receives_the_configured_shop_name(self):
        from unittest.mock import patch
        from morv.infra import settings
        settings.put(self.con, "shop.name", "محل اختبار")
        page = self.page()
        target = self.tmp / "configured-shop.pdf"
        target.write_bytes(b"previous")
        rendered = b"%PDF-test"

        def render(table, path, **kwargs):
            self.assertEqual(target.read_bytes(), b"previous")
            self.assertNotEqual(Path(path), target)
            self.assertEqual(Path(path).parent, target.parent)
            self.assertEqual(Path(path).suffix, ".part")
            Path(path).write_bytes(rendered)

        with patch("morv.ui.report_export.export_pdf", side_effect=render) as export:
            page.export_pdf_to(str(target))
        from morv.infra import shop
        part = export.call_args.args[1]
        export.assert_called_once_with(page.table, part, shop=shop.load(self.con),
                                       operator=self.session.user.display_name)
        self.assertEqual(target.read_bytes(), rendered)
        self.assertFalse(Path(part).exists())

    def test_pdf_compact_identity_and_fixed_footer_on_every_page(self):
        from dataclasses import replace
        from PySide6.QtGui import QColor
        from morv.infra.shop import Shop
        from morv.ui import report_export, tokens
        page = self.page()
        page.report_combo.setCurrentIndex(page.report_combo.findData("vat"))
        table = page.table
        shop = Shop(name="محل اختبار", phone="01000000000", activity="نشاط اختباري",
                    address="عنوان اختباري", tax_registered=True, tax_id="123-456-789",
                    commercial_register="987654")
        html = report_export.table_html(table, shop=shop)
        for value in ("محل اختبار", "01000000000", "123-456-789", "رقم التسجيل الضريبي", "ضريبة القيمة المضافة"):
            self.assertIn(value, html)
        for value in ("نشاط اختباري", "عنوان اختباري", "987654", "تاريخ ووقت الطباعة"):
            self.assertNotIn(value, html)
        self.assertNotIn("123-456-789", report_export.table_html(table, shop=replace(shop, tax_registered=False)))
        self.assertIn("تاريخ ووقت الطباعة", report_export._footer_html("2026-11-28 19:45", "المدير", 2, 3))
        self.assertIn("المدير", report_export._footer_html("2026-11-28 19:45", "المدير", 2, 3))
        rect = report_export._page_layout(table).paintRectPixels(96)
        long_table = replace(table, rows=table.rows * 12)
        body, body_h, footer_h = report_export._page_documents(
            long_table, shop, "2026-11-28 19:45", "المدير", rect.width(), rect.height())
        self.assertGreater(body.pageCount(), 1)
        self.assertAlmostEqual(body_h + footer_h + 10, rect.height())
        self.assertEqual(body.rootFrame().childFrames()[-1].format().headerRowCount(), 1)
        y = round(rect.height() - footer_h - 5)
        for t, index in ((table, 0), (long_table, 0), (long_table, body.pageCount() - 1)):
            with self.subTest(page=index, rows=len(t.rows)):
                image = report_export.preview_image(t, shop=shop, printed_at="2026-11-28 19:45",
                                                    operator="المدير", page_index=index)
                self.assertEqual(image.pixelColor(rect.width() // 2, y), QColor(tokens.LIGHT["border_strong"]))

    def test_large_report_layout_parts_keep_every_row_and_global_page_numbering(self):
        from tempfile import TemporaryDirectory
        from unittest.mock import patch

        from PySide6.QtGui import QColor
        from morv.infra.reports import CODE, MONEY, TEXT, Table
        from morv.infra.shop import Shop
        from morv.ui import report_export, tokens

        table = Table("journal", "دفتر اليومية", "من 2026-11-01 إلى 2026-11-28",
                      ("البيان", "المرجع", "المبلغ"), (TEXT, CODE, MONEY),
                      tuple(("head" if i % 3 == 0 else "line", (f"بند {i}", f"R-{i:05}", i))
                            for i in range(2 * report_export._LAYOUT_ROWS + 17))
                      + (("grand", ("الإجمالي", "TOTAL", 123456)),), 0)
        parts = tuple(report_export._report_parts(table))
        self.assertGreater(len(parts), 2)
        self.assertTrue(all(0 < len(part.rows) <= report_export._LAYOUT_ROWS for part in parts))
        self.assertEqual(tuple(row for part in parts for row in part.rows), table.rows)
        self.assertTrue(all(part.headers == table.headers and part.kinds == table.kinds for part in parts))
        self.assertTrue(all(part.rows[0][0] == "head" for part in parts))
        self.assertEqual(parts[-1].rows[-1], table.rows[-1])
        branding = Shop(name="محل اختبار")
        stamp = "2026-11-28 19:45"
        rect = report_export._page_layout(table).paintRectPixels(report_export._DPI)
        with patch.object(report_export, "_page_documents", wraps=report_export._page_documents) as layout:
            layouts = list(report_export._layout_parts(table, branding, stamp, "مدير", rect.width(), rect.height()))
            layout_calls = layout.call_count
        actual_parts = tuple(laid.table for laid in layouts)
        self.assertEqual(tuple(row for part in actual_parts for row in part.rows), table.rows)
        self.assertTrue(all(0 < len(part.rows) <= report_export._LAYOUT_ROWS for part in actual_parts))
        self.assertTrue(all(part.rows[0][0] == "head" for part in actual_parts))
        self.assertEqual(actual_parts[-1].rows[-1], table.rows[-1])
        positions = [report_export._column_geometry(laid.body)[0] for laid in layouts]
        self.assertTrue(all(laid.columns and laid.columns == layouts[0].columns for laid in layouts))
        self.assertTrue(all(abs(a-b) <= 2 for pos in positions for a, b in zip(pos, positions[0], strict=True)),
                        positions)
        for index, laid in enumerate(layouts):
            part, body = laid.table, laid.body
            grid = body.rootFrame().childFrames()[-1]
            self.assertEqual(grid.rows(), len(part.rows) + 1)
            self.assertEqual(grid.columns(), len(table.headers))
            self.assertEqual(grid.format().headerRowCount(), 1)
            text = body.toPlainText()
            self.assertEqual(table.title in text, index == 0)
            for _, cells in part.rows:
                self.assertIn(cells[1], text)
        pages = sum(laid.pages for laid in layouts)
        self.assertEqual(report_export.preview_page_count(table, shop=branding, printed_at=stamp,
                                                         operator="مدير"), pages)
        prepared = []
        with TemporaryDirectory() as folder, patch.object(
                report_export, "_footer_html", wraps=report_export._footer_html) as footer, patch.object(
                report_export, "_page_documents", wraps=report_export._page_documents) as layout:
            path = Path(folder) / "complete.pdf"
            report_export.export_pdf(table, str(path), shop=branding, printed_at=stamp, operator="مدير",
                                     on_preview=prepared.append)
            numbered = [(call.args[2], call.args[3]) for call in footer.call_args_list
                        if call.args[2] != 999999]
            self.assertEqual(numbered, [(1, pages)] + [(i, pages) for i in range(1, pages + 1)])
            self.assertTrue(path.read_bytes().startswith(b"%PDF-"))
            self.assertEqual(layout.call_count, layout_calls)
            self.assertEqual(len(prepared), 1)
            count, render = prepared[0]
            self.assertEqual(count, pages)
            self.assertFalse(render(0).isNull())
            self.assertEqual(layout.call_count, layout_calls)
            self.assertFalse(render(pages - 1).isNull())
            self.assertEqual(layout.call_count, layout_calls + 1)
        with patch.object(report_export, "_footer_html", wraps=report_export._footer_html) as footer:
            image = report_export.preview_image(table, shop=branding, printed_at=stamp,
                                                operator="مدير", page_index=pages - 1)
            self.assertFalse(image.isNull())
            self.assertEqual([(call.args[2], call.args[3]) for call in footer.call_args_list
                              if call.args[2] != 999999], [(pages, pages)])
            y = round(rect.height() - layouts[-1].footer_height - 5)
            self.assertEqual(image.pixelColor(rect.width() // 2, y), QColor(tokens.LIGHT["border_strong"]))

    def test_report_layout_failure_does_not_open_a_print_job(self):
        from tempfile import TemporaryDirectory
        from unittest.mock import patch
        from PySide6.QtPrintSupport import QPrinter
        from morv.infra.shop import Shop
        from morv.ui import report_export

        page = self.journal_page()
        with TemporaryDirectory() as folder:
            printer = QPrinter()
            printer.setOutputFormat(QPrinter.OutputFormat.PdfFormat)
            printer.setOutputFileName(str(Path(folder) / "failed.pdf"))
            with patch.object(report_export, "_page_documents", side_effect=OSError("layout failure")), \
                    patch.object(report_export, "QPainter") as painter:
                with self.assertRaisesRegex(OSError, "layout failure"):
                    report_export.paint_device(page.table, printer, shop=Shop(), printed_at="2026-11-28 19:45")
                painter.assert_not_called()

    def test_slow_moving_offers_day_thresholds_and_journal_exports_everything(self):
        import os
        page = self.page()
        page.report_combo.setCurrentIndex(page.report_combo.findData("slow_moving"))
        self.assertEqual([page.account_combo.itemData(i) for i in range(page.account_combo.count())],
                         ["30", "60", "90", "180", "365"])
        self.assertEqual(page.account_combo.currentData(), "90")
        page.report_combo.setCurrentIndex(page.report_combo.findData("journal"))
        path = os.path.join(self.tmp, "journal.csv")
        page.export_csv_to(path)
        self.assertGreater(os.path.getsize(path), 50)

    def journal_page(self):
        page = self.page()
        page.report_combo.setCurrentIndex(page.report_combo.findData("journal"))
        return page

    def test_journal_csv_is_streamed_and_equals_the_full_table_export(self):
        from morv.infra import reports
        page = self.journal_page()
        start, end = page._range(page.filter_key, page._params[2], page._params[3])
        reports.to_csv(reports.journal(self.con, start, end, full=True), os.path.join(self.tmp, "ref.csv"))
        page.export_csv_to(os.path.join(self.tmp, "out.csv"))
        with open(os.path.join(self.tmp, "ref.csv"), "rb") as ref, open(os.path.join(self.tmp, "out.csv"), "rb") as out:
            self.assertEqual(out.read(), ref.read())

    def test_journal_pdf_and_xlsx_receive_the_full_table_not_the_screen_cut(self):
        from unittest.mock import patch

        from morv.infra import reports
        page = self.journal_page()
        for name in ("export_pdf", "export_xlsx"):
            with self.subTest(name=name):
                with patch.object(reports, "JOURNAL_LIMIT", 0), patch(f"morv.ui.report_export.{name}") as export:
                    getattr(page, f"{name}_to")("unused")
                table = export.call_args.args[0]
                self.assertNotIn("عُرضت أول", table.subtitle)
                self.assertEqual(len([r for r in table.rows if r[0] == "head"]), 1)

    def test_failed_export_is_reported_and_buttons_come_back(self):
        from unittest.mock import patch
        page = self.journal_page()
        with patch("morv.infra.reports.journal_csv", side_effect=OSError("disk full")):
            page.export_csv_to(os.path.join(self.tmp, "out.csv"))
        self.assertIn("تعذّر التصدير", page.count_label.text())
        self.assertIn("disk full", page.count_label.text())
        self.assertTrue(page.export_csv_btn.isEnabled())
        self.assertTrue(page.export_pdf_btn.isEnabled())

    def test_refresh_during_an_export_keeps_the_export_buttons_off_and_blocks_a_second_export(self):
        from unittest.mock import patch
        page = self.journal_page()
        pending = []
        with patch("morv.ui.reports_page.run_async", side_effect=lambda w, d, o, c: pending.append(d)) as run:
            page.export_csv_to(os.path.join(self.tmp, "a.csv"))
            self.assertFalse(page.export_csv_btn.isEnabled())
            page.refresh()                                   # a reload lands while the export is still running
            self.assertFalse(page.export_csv_btn.isEnabled())
            self.assertFalse(page.export_pdf_btn.isEnabled())
            page.export_csv_to(os.path.join(self.tmp, "b.csv"))
            self.assertEqual(run.call_count, 1)
        pending[0](None, "")
        self.assertTrue(page.export_csv_btn.isEnabled())
        self.assertTrue(page.export_pdf_btn.isEnabled())

    def test_compare_checkbox_adds_the_previous_period_columns_for_income_only(self):
        page = self.page()
        self.assertFalse(page.compare_box.isHidden())
        page.compare_box.setChecked(True)
        self.assertEqual(page.model.columnCount(), 6)
        page.report_combo.setCurrentIndex(page.report_combo.findData("trial"))
        self.assertTrue(page.compare_box.isHidden())
        self.assertEqual(page.model.columnCount(), 4)

    def test_custom_period_shows_dates_and_reports_bad_input_inline(self):
        page = self.page()
        page.set_filter("custom")
        self.assertFalse(page.from_edit.isHidden())
        page.from_edit.setText("2026-02-01")
        page.to_edit.setText("2026-01-01")
        page.reload()
        self.assertIn("بعد", page.count_label.text())
        page.to_edit.setText("2026-12-31")
        page.reload()
        self.assertIsNotNone(page.table)

    def test_period_filter_is_a_dropdown_that_switches_the_statement(self):
        page = self.page()
        self.assertIsNotNone(page.filter_combo)
        self.assertEqual(page.filter_buttons, {})
        page.filter_combo.setCurrentIndex(page.filter_combo.findData("last_year"))
        self.assertEqual(page.filter_key, "last_year")
        page.set_filter("month")
        self.assertEqual(page.filter_combo.currentData(), "month")

    def test_cashier_sees_nothing(self):
        self.assertEqual(self.page(self.cashier_session).model.rows, [])

    def test_lock_dialog_separates_blockers_and_nonblocking_warnings(self):
        from unittest import mock
        from morv.ui.period_dialogs import PeriodLockDialog
        from morv.ui.widgets import dispose

        with mock.patch("morv.infra.period_lock.blockers", return_value=["مانع اختبار"]), \
                mock.patch("morv.infra.period_lock.warnings", return_value=["تنبيه اختبار"]):
            dlg = PeriodLockDialog(self.session)
        self.addCleanup(dispose, dlg, self.app)
        self.assertEqual(dlg.blockers.text(), "مانع اختبار")
        self.assertEqual(dlg.warnings.text(), "تنبيه اختبار")
        self.assertEqual(dlg.blockers.objectName(), "noticeError")
        self.assertEqual(dlg.warnings.objectName(), "noticeWarn")
        self.assertFalse(dlg.blocker_heading.isHidden())
        self.assertFalse(dlg.warning_heading.isHidden())
        dlg._show_checks([], ["تنبيه مستقل"])
        self.assertTrue(dlg.blocker_heading.isHidden())
        self.assertTrue(dlg.blockers.isHidden())
        self.assertFalse(dlg.warnings.isHidden())
        dlg._show_checks([], [])
        self.assertTrue(dlg.warning_heading.isHidden())
        self.assertTrue(dlg.warnings.isHidden())

    def test_lock_dialog_locks_and_reports_page_shows_it(self):
        from morv.infra import ledger
        from morv.ui.period_dialogs import PeriodLockDialog
        from morv.ui.widgets import dispose
        from morv.ui.treasury_page import TreasuryPage
        treasury = TreasuryPage(self.session)
        self.addCleanup(dispose, treasury, self.app)
        self.assertIsNotNone(treasury.lock_btn, "the period lock lives in the treasury now")
        self.assertFalse(self.page().can_edit(), "a report line must not open a financial dialog")
        dlg = PeriodLockDialog(self.session)
        self.addCleanup(dispose, dlg, self.app)
        dlg.save()
        self.assertIsNotNone(dlg.saved)
        self.assertEqual(ledger.locked_through(self.con), dlg.through.text())
        self.assertIn("مقفلة حتى", self.page().total())


@require_qt()
class ProfitUiTest(unittest.TestCase):
    def setUp(self):
        from datetime import date, timedelta

        from morv.infra import cash_closing, ledger, period_lock, treasury, users
        from morv.infra.db.bootstrap import open_main_db
        from morv.infra.db.connection import transaction
        from morv.ui.session import Session
        self.tmp = Path(tempfile.mkdtemp())
        os.environ["MORV_DATA_DIR"] = str(self.tmp)
        self.con = open_main_db(self.tmp / "morv_tires.db")
        self.addCleanup(shutil.rmtree, self.tmp, True)
        self.addCleanup(os.environ.pop, "MORV_DATA_DIR", None)
        self.addCleanup(self.con.close)
        admin = users.create_user(self.con, None, "admin", "المدير", "Admin12345", "manager")
        cashier = users.create_user(self.con, admin, "karim", "كريم", "Karim12345", "cashier")
        self.session, self.cashier_session = Session(self.con, admin), Session(self.con, cashier)
        self.app = get_app()
        self.a = treasury.add_partner(self.con, admin, "أحمد").id
        self.b = treasury.add_partner(self.con, admin, "بهاء").id
        old = (date.today() - timedelta(days=8)).isoformat()
        through = (date.today() - timedelta(days=6)).isoformat()
        with transaction(self.con):
            ledger.post_entry(self.con, admin, old, "sale", 1, "بيع", [("1110", 100000, 0), ("4110", 0, 100000)])
        cash_closing.close_day(self.con, admin, request_key="ui-close-0001", closing_date=old, counted=100000,
                               expected_book=100000)
        period_lock.lock_period(self.con, admin, request_key="ui-lock-0001", through_date=through)
        self.old = old

    def test_share_dialog_distribution_dialog_and_permissions(self):
        from morv.infra import ledger, profit, treasury
        from morv.ui.partners_tab import PartnersTab
        from morv.ui.profit_dialogs import DistributionDialog, ShareSetDialog
        from morv.ui.widgets import dispose
        sd = ShareSetDialog(self.session)
        self.addCleanup(dispose, sd, self.app)
        sd.edits[self.a].setText("60")
        sd.edits[self.b].setText("40")
        sd.date.setText(self.old)
        sd.memo.setText("محضر")
        sd.save()
        self.assertIsNotNone(sd.saved)
        dd = DistributionDialog(self.session)
        self.addCleanup(dispose, dd, self.app)
        self.assertIsNotNone(dd._preview)
        self.assertFalse(dd.submit_btn.isEnabled())
        dd.memo.setText("توزيع")
        self.assertTrue(dd.submit_btn.isEnabled())
        dd.amount.setText("0")
        self.assertFalse(dd.submit_btn.isEnabled())
        dd.amount.setText("1001")
        self.assertFalse(dd.submit_btn.isEnabled())
        dd.amount.setText("1000")
        self.assertTrue(dd.submit_btn.isEnabled())
        from unittest import mock
        with mock.patch("morv.infra.ledger.locked_through", return_value=None):
            dd.through.clear()
            self.assertIsNone(dd._preview)
            self.assertFalse(dd.submit_btn.isEnabled())
            self.assertIn("اقفل الفترة أولًا", dd.info.text())
        dd.through.setText(ledger.locked_through(self.con))
        self.assertTrue(dd.submit_btn.isEnabled())
        with mock.patch("morv.ui.profit_dialogs.ask", return_value=True):
            dd.save()
        self.assertIsNotNone(dd.saved)
        self.assertEqual(treasury.partner_balance(self.con, self.a), 60000)
        self.assertEqual(profit.latest_distribution(self.con)[3], 100000)
        from morv.ui.treasury_page import TreasuryPage
        page = TreasuryPage(self.session)
        self.addCleanup(dispose, page, self.app)
        self.assertIsNotNone(page.distribute_btn)
        other = TreasuryPage(self.cashier_session)
        self.addCleanup(dispose, other, self.app)
        self.assertIsNone(other.distribute_btn)
        tab = PartnersTab(self.session)
        self.addCleanup(dispose, tab, self.app)
        tab.reserve_edit.setText("5")
        tab.save_reserve()
        self.assertEqual(profit.reserve_bp(self.con), 500)

    def test_distribution_dialog_reviews_and_posts_a_document_for_each_set_of_shares(self):
        from unittest import mock

        from morv.core.text import ltr
        from morv.infra import profit, treasury
        from morv.ui.profit_dialogs import DistributionDialog
        from morv.ui.widgets import dispose
        first, change = self.loss_then_new_shares(20000, 5000)       # 800.00 by 60/40, then 50.00 by 50/50
        dd = DistributionDialog(self.session)
        self.addCleanup(dispose, dd, self.app)
        for shown in ("المستند 1", "المستند 2", ltr(first), ltr(change), ltr("800.00"), ltr("50.00")):
            self.assertIn(shown, dd.info.text())
        self.assertEqual(dd.share_model.rows, [("أحمد", "60%", "480.00", "1"), ("بهاء", "40%", "320.00", "1"),
                                               ("أحمد", "50%", "25.00", "2"), ("بهاء", "50%", "25.00", "2")])
        self.assertEqual((dd.amount.text(), dd.amount.isReadOnly()), ("850.00", True))
        dd.memo.setText("توزيع")
        self.assertTrue(dd.submit_btn.isEnabled())
        with mock.patch("morv.ui.profit_dialogs.ask", return_value=False):
            dd.save()
        self.assertIsNone(profit.latest_distribution(self.con))      # nothing is posted before the confirmation
        with mock.patch("morv.ui.profit_dialogs.ask", return_value=True) as ask:
            dd.save()
        self.assertIn("مستندا توزيع", ask.call_args.args[2])
        self.assertEqual(len(dd.saved), 2)
        self.assertEqual(treasury.partner_balance(self.con, self.a), 50500)
        self.assertEqual(treasury.partner_balance(self.con, self.b), 34500)

    def test_distribution_dialog_takes_one_document_when_nothing_was_earned_after_the_change(self):
        from datetime import date, timedelta
        from unittest import mock

        from morv.core.text import ltr
        from morv.infra import profit
        from morv.ui.profit_dialogs import DistributionDialog
        from morv.ui.widgets import dispose
        by = self.session.user
        profit.set_shares(self.con, by, request_key="ui-share-0001", effective_from=self.old,
                          shares=[(self.a, 6000), (self.b, 4000)], memo="محضر")
        change = (date.fromisoformat(self.old) + timedelta(days=1)).isoformat()
        profit.set_shares(self.con, by, request_key="ui-share-0002", effective_from=change,
                          shares=[(self.a, 5000), (self.b, 5000)], memo="محضر")
        dd = DistributionDialog(self.session)
        self.addCleanup(dispose, dd, self.app)
        self.assertEqual([p.through_date for p in dd._plan], [self.old])
        self.assertNotIn(ltr(change), dd.info.text())
        self.assertEqual([row[1] for row in dd.share_model.rows], ["60%", "40%"])
        dd.memo.setText("توزيع")
        self.assertTrue(dd.submit_btn.isEnabled())
        with mock.patch("morv.ui.profit_dialogs.ask", return_value=True):
            dd.save()
        self.assertEqual(profit.latest_distribution(self.con)[2:4], (self.old, 100000))

    def loss_then_new_shares(self, loss, gain):
        """60/40 earned 1,000.00, then `loss`; 50/50 earned `gain`. Returns the last old day and the first new one."""
        from datetime import date, timedelta

        from morv.infra import ledger, period_lock, profit
        from morv.infra.db.connection import transaction
        by = self.session.user
        profit.set_shares(self.con, by, request_key="ui-share-0001", effective_from=self.old,
                          shares=[(self.a, 6000), (self.b, 4000)], memo="محضر")
        first = (date.fromisoformat(self.old) + timedelta(days=1)).isoformat()
        change = (date.fromisoformat(self.old) + timedelta(days=2)).isoformat()
        profit.set_shares(self.con, by, request_key="ui-share-0002", effective_from=change,
                          shares=[(self.a, 5000), (self.b, 5000)], memo="محضر")
        period_lock.unlock_period(self.con, by, request_key="ui-unlock-0001",
                                  lock_id=period_lock.latest_lock(self.con)[0], memo="تصحيح")
        with transaction(self.con):
            ledger.post_entry(self.con, by, first, "test", 91, "خسارة", [("5210", loss, 0), ("2110", 0, loss)])
            ledger.post_entry(self.con, by, change, "test", 92, "ربح", [("1310", gain, 0), ("4110", 0, gain)])
        period_lock.lock_period(self.con, by, request_key="ui-lock-0002", through_date=change)
        return first, change

    def test_distribution_dialog_names_the_shares_that_earned_the_whole_profit(self):
        from morv.core.text import ltr
        from morv.ui.profit_dialogs import DistributionDialog
        from morv.ui.widgets import dispose
        first, change = self.loss_then_new_shares(100000, 5000)      # nothing is left under the old shares
        dd = DistributionDialog(self.session)
        self.addCleanup(dispose, dd, self.app)
        self.assertEqual((dd._preview.max_amount, dd._preview.shares_from), (5000, change))
        self.assertIn(f"السارية من {ltr(change)}", dd.info.text())
        self.assertEqual([row[1] for row in dd.share_model.rows], ["50%", "50%"])

    def test_distribution_dialog_refuses_where_the_old_rule_only_warned(self):
        from unittest import mock

        from morv.core.text import ltr
        from morv.infra import profit
        from morv.ui.profit_dialogs import DistributionDialog
        from morv.ui.widgets import dispose
        first, change = self.loss_then_new_shares(110000, 15000)     # 100.00 of loss is left under the old shares
        dd = DistributionDialog(self.session)
        self.addCleanup(dispose, dd, self.app)
        self.assertIsNone(dd._preview)               # the old rule warned here and offered 5,000.00 by the old shares
        self.assertFalse(dd.submit_btn.isEnabled())
        self.assertIn(ltr(change), dd.info.text())
        self.assertIn(ltr(first), dd.info.text())
        dd.memo.setText("توزيع")
        dd.amount.setText("5000")
        self.assertFalse(dd.submit_btn.isEnabled())
        with mock.patch("morv.ui.profit_dialogs.ask", return_value=True):
            dd.save()
        self.assertIsNone(dd.saved)
        self.assertIsNone(profit.latest_distribution(self.con))
