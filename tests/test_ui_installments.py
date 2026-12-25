"""Offscreen instalments screen: the list, the contract form, its live schedule and its refusals."""
import os
import shutil
import tempfile
import unicodedata
import unittest
from pathlib import Path

from morv.core.money import fmt
from tests.qt_app import capture_refusals, get_app, require_qt

NID = "29001011201234"


@require_qt()
class InstallmentsUiTest(unittest.TestCase):
    def setUp(self):
        from morv.core.sales_rules import Payment
        from morv.infra import sales, users
        from morv.infra.db.bootstrap import open_main_db
        from morv.infra.sales import SaleLineIn
        from morv.ui.session import Session
        self.tmp = Path(tempfile.mkdtemp())
        os.environ["MORV_DATA_DIR"] = str(self.tmp)
        self.con = open_main_db(self.tmp / "morv_tires.db")
        self.admin = users.create_user(self.con, None, "admin", "المدير", "Admin12345", "manager")
        self.session = Session(self.con, self.admin)
        self.app = get_app()
        item = self.con.execute(
            "INSERT INTO items (kind, code, name, name_norm, price_retail, price_wholesale, price_super) "
            "VALUES ('service','SV-1','خدمة','خدمه',1200000,1200000,1200000) RETURNING id").fetchone()[0]
        self.cust = self.con.execute(
            "INSERT INTO customers (name, name_norm, mobile, credit_limit) "
            "VALUES ('عميل وهمي','عميل وهمي','01000000011',100000000) RETURNING id").fetchone()[0]
        self.sale = sales.post_sale(self.con, self.admin, request_key="ui-ic-sale-1", customer_id=self.cust,
                                    lines=[SaleLineIn(item, 1, 1200000)],
                                    payments=[Payment("installment", 1200000)], sale_date="2026-11-10")

    def tearDown(self):
        self.con.close()
        os.environ.pop("MORV_DATA_DIR", None)
        shutil.rmtree(self.tmp, ignore_errors=True)

    def page(self):
        from morv.ui.installments_page import InstallmentsPage
        p = InstallmentsPage(self.session)
        self.addCleanup(p.deleteLater)
        return p

    def test_dialog_previews_and_empty_interest_actions_are_hidden(self):
        from morv.ui.interest_dialogs import InterestRecognitionDialog
        dlg = InterestRecognitionDialog(self.session, None, through="2026-11-30")
        self.addCleanup(dlg.deleteLater)
        self.assertIsNone(dlg.saved)
        self.assertEqual(self.con.execute("SELECT count(*) FROM interest_recognitions").fetchone()[0], 0)
        page = self.page().list_page
        self.assertTrue(page.interest_btn.isHidden())
        self.assertTrue(page.reverse_interest_btn.isHidden())

    def test_interest_actions_follow_recognition_and_reversal_without_reopening_page(self):
        from morv.core.sales_rules import Payment
        from unittest.mock import patch
        from morv.infra import installments, interest_review, sales
        from morv.infra.sales import SaleLineIn
        from morv.ui.interest_dialogs import InterestRecognitionDialog, ReverseInterestDialog
        empty = ReverseInterestDialog(self.session)
        self.addCleanup(empty.deleteLater)
        self.assertEqual(empty.model.rowCount(), 0)
        item = self.con.execute("SELECT id FROM items").fetchone()[0]
        old = sales.post_sale(self.con, self.admin, request_key="ui-ic-sale-2", customer_id=self.cust,
                              lines=[SaleLineIn(item, 1, 1200000)], payments=[Payment("installment", 1200000)],
                              sale_date="2025-07-10")
        contract = installments.post_contract(
            self.con, self.admin, request_key="ui-ic-contract-2", sale_id=old.id, down=200000, rate_bp=1500, months=10,
            first_due="2025-08-13", national_id="29001011201234", down_method="cash", contract_date="2025-07-13")
        from PySide6.QtCore import QItemSelectionModel
        from PySide6.QtWidgets import QDialog
        with patch.object(interest_review, "default_through", return_value="2025-07-31"):
            page = self.page().list_page
            self.assertTrue(page.interest_btn.isEnabled())
            self.assertFalse(page.interest_btn.isHidden())
            self.assertTrue(page.reverse_interest_btn.isHidden())

            def recognise(dialog):
                self.assertEqual(len(dialog.items), 1)
                self.assertEqual(dialog.items[0].contract_id, contract.id)
                dialog.save()
                self.assertEqual(dialog.saved.posted, 1)
                return QDialog.DialogCode.Accepted

            with patch.object(InterestRecognitionDialog, "exec", autospec=True, side_effect=recognise):
                page.interest_btn.click()
            self.assertTrue(page.interest_btn.isHidden())
            self.assertFalse(page.reverse_interest_btn.isHidden())
            self.assertTrue(page.reverse_interest_btn.isEnabled())

            # A search with no matching records does not hide a globally available action.
            with patch.object(interest_review, "has_dialog_items",
                              side_effect=AssertionError("search must not rerun review")):
                page.search.setText("غير موجود")
                page.reload()
                self.assertFalse(page.reverse_interest_btn.isHidden())

            def reverse(dialog):
                self.assertEqual(dialog.model.rowCount(), 1)
                self.assertFalse(dialog.reverse_btn.isEnabled())
                dialog.view.selectionModel().select(dialog.proxy.index(0, 0),
                    QItemSelectionModel.SelectionFlag.ClearAndSelect | QItemSelectionModel.SelectionFlag.Rows)
                self.assertTrue(dialog.reverse_btn.isEnabled())
                dialog.reason.setText("تاريخ خاطئ")
                dialog.save()
                self.assertIsNotNone(dialog.saved)
                return QDialog.DialogCode.Accepted

            with patch.object(ReverseInterestDialog, "exec", autospec=True, side_effect=reverse):
                page.reverse_interest_btn.click()
            self.assertEqual(self.con.execute("SELECT count(*) FROM active_interest_recognitions").fetchone()[0], 0)
            self.assertTrue(page.reverse_interest_btn.isHidden())
            self.assertFalse(page.interest_btn.isHidden())

            with patch.object(page, "can_edit", return_value=False):
                page.refresh_interest_actions()
                self.assertTrue(page.interest_btn.isHidden())
                self.assertTrue(page.reverse_interest_btn.isHidden())

    def test_a_month_inside_a_locked_period_is_shown_with_the_reason_and_cannot_be_reversed(self):
        from PySide6.QtCore import QItemSelectionModel
        from morv.core.sales_rules import Payment
        from morv.infra import (cash_closing, installments, interest_recognition, interest_reversal, period_lock,
                                sales)
        from morv.infra.sales import SaleLineIn
        from morv.ui.interest_dialogs import ReverseInterestDialog
        item = self.con.execute("SELECT id FROM items").fetchone()[0]
        for n in (1, 2):
            old = sales.post_sale(self.con, self.admin, request_key=f"ui-lk-sale-{n}", customer_id=self.cust,
                                  lines=[SaleLineIn(item, 1, 1200000)], payments=[Payment("installment", 1200000)],
                                  sale_date="2025-07-10")
            contract = installments.post_contract(
                self.con, self.admin, request_key=f"ui-lk-contract-{n}", sale_id=old.id, down=200000, rate_bp=1500,
                months=10, first_due="2025-08-13", national_id=NID, down_method="cash", contract_date="2025-07-13")
            interest_recognition.recognise_month(self.con, self.admin, contract_id=contract.id, period="2025-07",
                                                 entry_date="2025-07-31")
        book = cash_closing.book_snapshot(self.con)[1]
        cash_closing.close_day(self.con, self.admin, request_key="ui-lk-close-1", closing_date="2025-07-31",
                               counted=book, expected_book=book)
        period_lock.lock_period(self.con, self.admin, request_key="ui-lk-lock-01", through_date="2025-07-31")
        interest_recognition.recognise_month(self.con, self.admin, contract_id=contract.id, period="2025-08",
                                             entry_date="2025-08-31")       # the second contract has an open month
        dialog = ReverseInterestDialog(self.session)
        self.addCleanup(dialog.deleteLater)
        records = {r.cells[1]: r for r in dialog.model.rows}
        self.assertEqual({month: r.reversible for month, r in records.items()}, {"2025-07": False, "2025-08": True})
        with self.assertRaises(interest_reversal.ReversalError) as refused:
            interest_reversal.reverse(self.con, self.admin, request_key="ui-lk-reverse", reason="سبب وهمي",
                                      recognition_id=records["2025-07"].key)
        for row in range(dialog.proxy.rowCount()):
            dialog.view.selectionModel().select(
                dialog.proxy.index(row, 0),
                QItemSelectionModel.SelectionFlag.ClearAndSelect | QItemSelectionModel.SelectionFlag.Rows)
            open_month = dialog.selected_record().cells[1] == "2025-08"
            self.assertEqual(dialog.reverse_btn.isEnabled(), open_month)
            self.assertEqual(dialog.detail.toPlainText(), "" if open_month else str(refused.exception))

    def opened_form(self):
        p = self.page()
        p.list_page.open_dialog(None)
        return p, p.form_page

    def test_pending_contract_selection_opens_chosen_invoice_not_first(self):
        from unittest.mock import patch
        from PySide6.QtCore import Qt
        from PySide6.QtTest import QTest
        from PySide6.QtWidgets import QPushButton, QTableView
        from morv.core.sales_rules import Payment
        from morv.infra import sales
        from morv.infra.sales import SaleLineIn
        from morv.ui.document_table import DocumentTableDialog

        item = self.con.execute("SELECT id FROM items").fetchone()[0]
        sales.post_sale(self.con, self.admin, request_key="ui-ic-waiting-2", customer_id=self.cust,
                        lines=[SaleLineIn(item, 1, 1200000)], payments=[Payment("installment", 1200000)],
                        sale_date="2026-11-11")
        page = self.page()
        before = tuple(self.con.iterdump())

        def select(dialog):
            dialog.show()
            self.app.processEvents()
            table = dialog.findChild(QTableView, "summaryTable")
            self.assertEqual(table.model().rowCount(), 2)
            button = next(b for b in dialog.findChildren(QPushButton) if b.text() == "استكمال العقد")
            self.assertFalse(button.isEnabled())
            index = table.model().index(1, 0)
            table.scrollTo(index)
            self.app.processEvents()
            rect = table.visualRect(index)
            self.assertTrue(table.viewport().rect().contains(rect.center()))
            QTest.mouseClick(table.viewport(), Qt.MouseButton.LeftButton, pos=rect.center())
            self.assertEqual([i.row() for i in table.selectionModel().selectedRows()], [1])
            self.assertTrue(button.isEnabled())
            QTest.mouseClick(button, Qt.MouseButton.LeftButton)
            return dialog.result()

        with patch.object(DocumentTableDialog, "exec", select):
            page.list_page.open_pending_contracts()
        self.assertEqual(page.form_page.sale[0], self.sale.id)
        self.assertEqual(tuple(self.con.iterdump()), before)

    def test_list_counts_invoices_waiting_for_a_contract(self):
        p = self.page()
        self.assertIn("فاتورة بلا عقد", p.list_page.total())

    def test_no_waiting_invoice_uses_a_nonblocking_central_notification(self):
        from unittest.mock import patch

        from morv.ui import theme
        from morv.ui.installments_page import InstallmentsPage
        from morv.ui.notifications import Toast
        from tests.qt_app import own_widget

        self.addCleanup(theme.apply, self.app)
        theme.apply(self.app)
        page = own_widget(self, InstallmentsPage(self.session))
        page.resize(1100, 600)
        page.show()
        self.app.processEvents()
        with patch("morv.ui.installments_page.installment_view.invoices_without_contract",
                   return_value=[]):
            page.list_page.open_dialog(None)
        toast = page.findChild(Toast, "centralToast")
        self.assertIsNotNone(toast)
        self.assertTrue(toast.isVisible())
        self.assertEqual(toast.property("toastLevel"), "info")
        self.assertIn("عقد تقسيط", toast.title.text())
        self.assertIn("نقطة البيع", toast.details.text())
        self.assertTrue(page.list_page.notice.isHidden())
        self.assertIs(page.currentWidget(), page.list_page)
        self.assertIsNone(page.form_page)
        self.assertEqual(self.con.execute("SELECT count(*) FROM installment_contracts").fetchone()[0], 0)
        page.close()

    def test_workspace_geometry_against_measured_baseline(self):
        from PySide6.QtTest import QTest
        from PySide6.QtWidgets import QScrollArea
        from morv.infra import settings
        from morv.ui import theme
        from morv.ui.shell import MainWindow
        from morv.ui.widgets import dispose

        theme.load_bundled_fonts()
        try:
            for collapsed in ("1", "0"):
                settings.put(self.con, "ui.sidebar_collapsed", collapsed)
                win = MainWindow(self.session, self.app)
                try:
                    win.health_timer.stop()
                    win.alert_feed.timer.stop()
                    win.show()
                    win.go_key("installments")
                    page = win.pages["installments"]
                    page.open_form_for_sale(self.sale.id)
                    form = page.form_page
                    for dark in (False, True):
                        theme.apply(self.app, dark=dark)
                        for width, height in ((1093, 614), (1366, 768), (1920, 1080)):
                            win.resize(width, height)
                            for _ in range(10):
                                self.app.processEvents()
                                QTest.qWait(0)
                            scroll = form.findChild(QScrollArea)
                            measured = (width, height, dark, collapsed, form.view.viewport().width(),
                                        form.view.horizontalHeader().length(),
                                        scroll.verticalScrollBar().maximum(), form.rate.width(),
                                        form.months.width(), form.clause_control.button.width())
                            print("MORV-440-AFTER", measured, flush=True)
                            with self.subTest(measured=measured):
                                self.assertEqual(form.view.horizontalScrollBar().maximum(), 0)
                                self.assertEqual(scroll.horizontalScrollBar().maximum(), 0)
                                self.assertLessEqual(form.rate.width(), 160)
                                self.assertLessEqual(form.months.width(), 100)
                                self.assertTrue(form.post_btn.isVisibleTo(form))
                                self.assertFalse(scroll.widget().isAncestorOf(form.post_btn))
                                self.assertLess(form.clause_control.button.width(), form.clause_control.width())
                                self.assertEqual(form.view.verticalScrollBar().maximum(), 0)
                                self.assertGreaterEqual(form.view.viewport().height(),
                                                        form.view.verticalHeader().length())
                                self.assertEqual(len([s for s in form.findChildren(QScrollArea)
                                                      if s.isVisible()]), 1)
                                if width == 1366:
                                    self.assertGreater(form.view.viewport().width(), 687)
                finally:
                    dispose(win, self.app)
        finally:
            theme.apply(self.app)

    def test_shared_editor_preserves_title_and_order(self):
        from PySide6.QtWidgets import QPushButton
        from morv.infra import installment_clauses
        from morv.ui.installment_clause_dialog import ClauseDialog, ClauseTextDialog
        from morv.ui.widgets import dispose

        original = installment_clauses.ClauseSet("شروط تجريبية", ("أول", "ثان", "ثالث"))
        saved = []
        dialog = ClauseDialog(None, original, saved.append)
        editor = ClauseTextDialog(dialog)
        try:
            # Native window positioning must remain independent of clause ordering.
            # The former ClauseDialog.move(step) raised TypeError here and in Modal.showEvent.
            dialog.move(dialog.x(), dialog.y())
            dialog.show()
            self.app.processEvents()
            self.assertTrue(dialog.isVisible())
            self.assertEqual(dialog.values, list(original.clauses))
            editor.editor.setPlainText(" ")
            editor.finish()
            self.assertFalse(hasattr(editor, "value"))
            editor.editor.setPlainText("نص جديد")
            editor.finish()
            self.assertEqual(editor.value, "نص جديد")
            dialog.heading.setText("عنوان مخصص")
            buttons = {button.text(): button for button in dialog.findChildren(QPushButton)}
            buttons["لأسفل"].click()
            self.assertEqual(dialog.values, ["ثان", "أول", "ثالث"])
            buttons["لأعلى"].click()
            self.assertEqual(dialog.values, list(original.clauses))
            buttons["لأسفل"].click()
            buttons["حذف"].click()
            self.assertEqual(dialog.values, ["ثان", "ثالث"])
            self.assertEqual(saved, [])
            dialog.finish()
            self.assertEqual(saved, [installment_clauses.ClauseSet("عنوان مخصص", ("ثان", "ثالث"))])
            self.assertEqual(original.clauses, ("أول", "ثان", "ثالث"))
        finally:
            dispose(editor, self.app)
            dispose(dialog, self.app)

    def test_customer_identity_is_loaded_without_duplicate_inputs(self):
        self.con.execute("UPDATE customers SET national_id=?, address=?, work_place=? WHERE id=?",
                         (NID, "عنوان تجريبي", "جهة تجريبية", self.cust))
        _page, form = self.opened_form()
        self.assertEqual(form.national_id.text(), NID)
        self.assertTrue(form.national_id.isReadOnly())
        self.assertFalse(any(hasattr(form, name) for name in ("address", "work_place", "whatsapp_ok")))
        form.post()
        self.assertIsNotNone(form.posted)
        self.assertEqual(self.con.execute(
            "SELECT national_id,address,work_place FROM installment_contracts WHERE id=?",
            (form.posted.id,)).fetchone(), (NID, "عنوان تجريبي", "جهة تجريبية"))

    def test_form_opens_with_a_live_schedule(self):
        p, f = self.opened_form()
        self.assertIsNotNone(f)
        self.assertIs(p.currentWidget(), f)
        self.assertEqual(len(f.model.rows), 10)
        self.assertEqual(f._terms.markup, 180000)

    def test_schedule_follows_the_terms(self):
        _p, f = self.opened_form()
        f.down.setText("2000.00")
        f.months.setValue(10)
        f.rate.setText("15")
        self.assertEqual(len(f.model.rows), 10)
        self.assertEqual(f._terms.monthly, 115000)
        self.assertEqual(f._terms.contract_total, 1350000)

    def enable_interest_tax(self):
        from dataclasses import replace
        from morv.infra import tax_settings
        base = replace(tax_settings.load(self.con), enabled=True, installment_enabled=True,
                       reference_rate_bp=1000, reference_date="2026-11-01")
        tax_settings.save(self.con, self.admin, base, "إعداد اختبار")

    def test_tax_collection_choice_is_absent_while_the_tax_is_off(self):
        _p, f = self.opened_form()
        self.assertIsNone(f._itax)
        self.assertTrue(f.tax_value.isHidden() and f.signing_value.isHidden())
        self.assertNotIn("منها ضريبة", [c[0] for c in f.model.columns])

    def test_inactive_tax_selector_is_destroyed_with_the_form(self):
        from shiboken6 import isValid, ownedByPython
        from morv.ui.installments_page import InstallmentsPage
        from morv.ui.widgets import dispose

        page = InstallmentsPage(self.session)
        try:
            page.list_page.open_dialog(None)
            form = page.form_page
            selector = form.tax_collection
            self.assertTrue(selector.isHidden())
            self.assertFalse(selector.isVisibleTo(form))
            owned = form.isAncestorOf(selector) and not ownedByPython(selector)
            standalone = selector.isWindow()
        finally:
            dispose(page, self.app)
        self.assertFalse(isValid(form))
        self.assertFalse(isValid(selector), "Inactive tax selector outlived its form")
        self.assertTrue(owned)
        self.assertFalse(standalone)

    def test_tax_collection_choice_changes_the_figures_and_is_stored_in_the_contract(self):
        self.enable_interest_tax()
        _p, f = self.opened_form()
        f.down.setText("2000.00")
        self.assertEqual(f._itax.tax, 9333)           # 150000 interest - 83333 reference = 66667 taxable, at 14%
        self.assertTrue(f.isAncestorOf(f.tax_collection))
        self.assertFalse(f.tax_collection.isWindow())
        self.assertTrue(f.tax_collection.isVisibleTo(f))
        self.assertEqual(f.tax_collection.currentData(), "upfront")
        upfront_signing = f.signing_value.text()
        f.tax_collection.setCurrentIndex(f.tax_collection.findData("monthly"))
        self.assertNotEqual(f.signing_value.text(), upfront_signing)
        self.assertEqual(sum(r[6] for r in f.model.rows), f._itax.tax)
        f.national_id.setText(NID)
        f.post()
        self.assertIsNotNone(f.posted)
        self.assertEqual(self.con.execute("SELECT tax_collection, tax_pay_method FROM installment_contracts"
                                          ).fetchone(), ("monthly", None))

    def test_monthly_tax_totals_and_remaining_column_match_the_schedule(self):
        self.enable_interest_tax()
        _p, f = self.opened_form()
        f.down.setText("2000.00")
        f.tax_collection.setCurrentIndex(f.tax_collection.findData("monthly"))
        rows, tax = f.model.rows, f._itax.tax
        self.assertEqual(sum(r[2] for r in rows), f._terms.instalments_total + tax)       # shown instalments
        for i, r in enumerate(rows):
            self.assertEqual(r[5], sum(x[2] for x in rows[i + 1:]))                       # remaining after paying
        shown = f.summary["إجمالي الأقساط"].text()
        self.assertIn(fmt(f._terms.instalments_total + tax), "".join(ch for ch in shown if unicodedata.category(ch) != "Cf"))
        f.national_id.setText(NID)
        f.post()
        from morv.infra import installment_view
        cid = self.con.execute("SELECT id FROM installment_contracts").fetchone()[0]
        view = installment_view.get_contract(self.con, cid)
        self.assertEqual(view.instalments_due, sum(r[2] for r in rows))
        self.assertEqual(view.customer_total, f._terms.contract_total + tax)

    def test_bad_terms_block_approval_without_crashing(self):
        _p, f = self.opened_form()
        f.down.setText("20000.00")
        self.assertIsNone(f._terms)
        self.assertFalse(f.post_btn.isEnabled())
        self.assertEqual(len(f.model.rows), 0)

    def test_posting_returns_to_the_list_and_counts_the_contract(self):
        p, f = self.opened_form()
        f.down.setText("2000.00")
        f.national_id.setText(NID)
        f.post()
        self.assertIsNotNone(f.posted)
        self.assertIs(p.currentWidget(), p.list_page)
        self.assertEqual(self.con.execute("SELECT count(*) FROM installment_contracts").fetchone()[0], 1)
        self.assertNotIn("فاتورة بلا عقد", p.list_page.total())

    def test_contract_summary_and_original_schedule_bundle_are_distinct(self):
        from PySide6.QtWidgets import QTableView
        from morv.ui.tokens import LAYOUT
        p, f = self.opened_form()
        f.down.setText("2000.00")
        f.national_id.setText(NID)
        f.post()
        self.assertIsNotNone(f.posted)
        row_id = p.list_page.model.rows[0][0]
        p.list_page.show_preview_id(row_id)
        listing = p.list_page
        self.assertIsNone(listing.preview_body.findChild(QTableView, "summaryTable"))
        self.assertFalse(listing.fit_preview_to_columns)
        p.show()
        for width in (1170, 1340):
            p.resize(width, 700)
            for _ in range(12):
                self.app.processEvents()
            available = listing.width() - 2 * LAYOUT["page_margin"]
            expected = min(LAYOUT["preview_max"],
                           max(LAYOUT["preview_min"], available * LAYOUT["preview_share_pct"] // 100),
                           max(LAYOUT["preview_min"], available - LAYOUT["list_min"] - LAYOUT["pane_gap"]))
            self.assertFalse(listing.list_panel.isHidden())
            self.assertEqual(listing.preview.width(), expected)
            self.assertEqual(listing.preview_scroll.horizontalScrollBar().maximum(), 0)
            print(f"MORV-440-PREVIEW width={listing.width()} preview={listing.preview.width()} "
                  f"list={listing.list_panel.width()}", flush=True)

        from unittest.mock import patch
        from morv.infra import installment_view
        view = installment_view.get_contract(self.con, row_id)
        before = tuple(self.con.iterdump())
        from tools.record_action_checks import record_actions, record_buttons
        buttons = record_buttons(p.list_page)
        self.assertEqual([button.text() for button in buttons], ["تحصيل قسط", "المزيد"])
        self.assertIs(buttons[0].parentWidget(), buttons[1].parentWidget())
        menu = {a.text(): a for a in buttons[1].menu().actions()}
        self.assertEqual(set(menu), {"كشف حساب العقد", "مستندات العقد"})
        self.assertIn("كشف حساب العقد", record_actions(p.list_page))
        from morv.ui import icons, printing, print_doc, tokens
        expected = icons.icon("fa6-file-pdf", tokens.ICON_MUTED, 18)
        self.assertEqual(menu["مستندات العقد"].icon().pixmap(18, 18).toImage(),
                         expected.pixmap(18, 18).toImage())

        def inspect(dialog):
            self.assertEqual(dialog.source.count(), 3)
            self.assertEqual(dialog.kind, "installment_contract")
            self.assertEqual((dialog.shop.paper, dialog.doc.title, dialog.doc.number),
                             ("a4", "عقد بيع بالتقسيط", view.number))
            self.assertIsNone(dialog.doc.grid)
            self.assertIsNone(dialog.doc.appendix)
            self.assertIn("توقيع المشتري", print_doc.body_html(dialog.shop, dialog.doc, print_doc.SHAPES["a4"]))
            stale = dialog._review_document
            dialog.source.setCurrentIndex(dialog.source.findData("installment_bundle"))
            self.assertEqual(dialog.kind, "installment_bundle")
            schedule = dialog.doc.appendix
            self.assertEqual(len(schedule.grid.rows), 10)
            self.assertEqual(tuple(r[1] for r in schedule.grid.rows), tuple(r[1] for r in view.rows))
            self.assertEqual(tuple(r[2] for r in schedule.grid.rows),
                             tuple(fmt(r[2] + r[6]) for r in view.rows))
            with self.assertRaises(ValueError):
                stale()
            with patch("morv.ui.printing.send") as send:
                dialog.print_btn.click()
                send.assert_called_once_with(dialog.shop, dialog.doc)
            dialog.source.setCurrentIndex(dialog.source.findData("installment_original_schedule"))
            self.assertEqual(dialog.kind, "installment_original_schedule")
            self.assertEqual(dialog.doc.title, "جدول سداد الأقساط الشهرية")
            self.assertEqual(tuple(r[1] for r in dialog.doc.grid.rows), tuple(r[1] for r in view.rows))
            self.assertEqual(tuple(r[2] for r in dialog.doc.grid.rows),
                             tuple(fmt(r[2] + r[6]) for r in view.rows))
            self.assertTrue(dialog.save_button.isEnabled())
            self.assertEqual(dialog.image_action.isEnabled(), dialog.page_count == 1)
            dialog._review_document()
            self.assertEqual(dialog.page_index, 0)
            return 0

        with patch.object(printing.ReviewedDocumentVariants, "exec", autospec=True,
                          side_effect=inspect) as opened:
            menu["مستندات العقد"].trigger()
            opened.assert_called_once()
        with patch("morv.ui.printing.PrintPreview") as preview:
            listing.preview_statement(row_id)
            self.assertEqual(preview.call_args.args[2].title, "كشف حساب عقد التقسيط")
            self.assertIsNotNone(preview.call_args.kwargs["review"])
        self.assertEqual(tuple(self.con.iterdump()), before)

    def test_settled_contract_keeps_documents_but_not_collection_action(self):
        from morv.infra import installment_view, installments
        from tools.record_action_checks import record_actions, record_buttons

        p, form = self.opened_form()
        form.down.setText("2000.00")
        form.national_id.setText(NID)
        form.post()
        self.assertIsNotNone(form.posted)
        cid = form.posted.id
        listing = p.list_page
        listing.show_preview_id(cid)
        self.assertIn("تحصيل قسط", record_actions(listing))
        remaining = installment_view.collection_view(self.con, cid).remaining_total
        installments.collect_payment(self.con, self.admin, request_key="settle-summary-action",
                                     contract_id=cid, amount=remaining, method="cash")
        self.assertEqual(installment_view.collection_view(self.con, cid).remaining_total, 0)
        before = tuple(self.con.iterdump())
        listing.reload(keep_id=cid)
        listing.show_preview_id(cid)
        actions = record_actions(listing)
        self.assertNotIn("تحصيل قسط", actions)
        self.assertEqual([b.text() for b in record_buttons(listing)], ["كشف حساب العقد", "مستندات العقد"])
        self.assertEqual(set(actions), {"كشف حساب العقد", "مستندات العقد"})
        self.assertFalse(actions["مستندات العقد"].icon().isNull())
        self.assertEqual(tuple(self.con.iterdump()), before)

    def test_collection_rebuild_and_payment_mouse_access(self):
        """Exercise repeated amount edits and actual payment hit targets without posting."""
        from PySide6.QtCore import QEvent, QPoint, QRect, Qt
        from PySide6.QtTest import QTest
        from PySide6.QtWidgets import QLabel
        from tests.qt_app import wait_until

        p, form = self.opened_form()
        form.down.setText("2000.00")
        form.national_id.setText(NID)
        form.post()
        self.assertIsNotNone(form.posted)
        p.setLayoutDirection(Qt.LayoutDirection.RightToLeft)
        p.open_collect(form.posted.id)
        page = p.collect_page
        p.show()
        self.addCleanup(p.hide)
        rows = [r for r in page.view_data.rows if r.remaining > 0]
        self.assertGreaterEqual(len(rows), 2)
        amounts = (rows[0].remaining, rows[0].remaining + rows[1].remaining,
                   max(1, rows[0].remaining // 2))
        before = tuple(self.con.iterdump())
        failures = []
        activated = []
        page.method.activated.connect(activated.append)

        for width in (1100, 1366):
            p.resize(width, 700)
            self.app.processEvents()
            for amount in amounts * 2:
                page.amount.setText(fmt(amount))
                self.app.sendPostedEvents(None, QEvent.Type.DeferredDelete)
                self.app.processEvents()
                left, expected = amount, 0
                for row in rows:
                    if left <= 0:
                        break
                    expected += 1
                    left -= min(left, row.remaining)
                captions = [label for label in page.findChildren(QLabel)
                            if label.isVisibleTo(page) and label.text().startswith("القسط ")
                            and " — " in label.text() and "(" in label.text()]
                method_rect = QRect(page.method.mapTo(page, QPoint()), page.method.size())
                overlaps = [label.text() for label in captions
                            if QRect(label.mapTo(page, QPoint()), label.size()).intersects(method_rect)]
                print("collection geometry:", p.size().toTuple(), amount,
                      "expected rows", expected, "visible captions", len(captions),
                      "payment rect", method_rect.getRect(), "overlaps", overlaps, flush=True)
                if len(captions) != expected or overlaps:
                    failures.append(("allocation", width, amount, expected, len(captions), overlaps))

            for method in ("cash", "card", "transfer", "wallet"):
                centre = page.method.mapTo(page, page.method.rect().center())
                hit = page.childAt(centre)
                reachable = hit is page.method or (hit is not None and page.method.isAncestorOf(hit))
                print("payment hit:", width, method,
                      type(hit).__name__ if hit else None, reachable, flush=True)
                if not reachable:
                    failures.append(("hit", width, method, type(hit).__name__ if hit else None))
                    continue
                QTest.mouseClick(hit, Qt.MouseButton.LeftButton,
                                 pos=hit.mapFrom(page, centre))
                view = page.method.view()
                try:
                    if not wait_until(view.isVisible, timeout_ms=1000):
                        failures.append(("popup", width, method))
                        continue
                    index = page.method.model().index(page.method.findData(method), 0)
                    view.scrollTo(index)
                    # Qt blocks popup mouse releases during its double-click interval
                    # after opening. Allow that guard to expire before choosing a row.
                    QTest.qWait(self.app.doubleClickInterval() + 100)
                    target = view.visualRect(index).center()
                    self.assertEqual(view.indexAt(target), index)
                    QTest.mouseMove(view.viewport(), target)
                    self.app.processEvents()
                    activated.clear()
                    QTest.mouseClick(view.viewport(), Qt.MouseButton.LeftButton, pos=target)
                    selected = wait_until(lambda method=method, view=view: page.method.currentData() == method
                                          and bool(activated) and not view.isVisible(), timeout_ms=1000)
                    print("payment selected:", width, method, page.method.currentData(),
                          "activated", activated, flush=True)
                    if not selected or activated != [index.row()]:
                        failures.append(("selection", width, method, page.method.currentData(), activated[:]))
                finally:
                    page.method.hidePopup()
        self.assertEqual(tuple(self.con.iterdump()), before, "Preview changed stored data")
        self.assertEqual(failures, [], str(failures))

    def test_collection_compact_controls_and_payment_accounts(self):
        from unittest.mock import patch

        from PySide6.QtCore import QPoint, QRect, Qt
        from PySide6.QtWidgets import QPushButton
        from morv.core.text import ltr
        from morv.infra import installment_view
        from morv.ui.receipt_dialogs import METHOD_LABELS

        p, form = self.opened_form()
        form.down.setText("2000.00")
        form.national_id.setText(NID)
        form.post()
        self.assertIsNotNone(form.posted)
        cid = form.posted.id
        p.setLayoutDirection(Qt.LayoutDirection.RightToLeft)
        p.open_collect(cid)
        page = p.collect_page
        p.show()
        self.addCleanup(p.hide)
        rows = [row for row in page.view_data.rows if row.remaining > 0]
        self.assertGreaterEqual(len(rows), 2)
        self.assertEqual(page.amount.text(), fmt(rows[0].remaining))
        self.assertNotIn("قسط واحد", [b.text() for b in page.findChildren(QPushButton)])
        self.assertNotIn("كل المتأخر", [b.text() for b in page.findChildren(QPushButton)])
        self.assertNotIn("كل المتبقي", [b.text() for b in page.findChildren(QPushButton)])
        self.assertEqual({page.method.itemData(i): page.method.itemText(i)
                          for i in range(page.method.count())}, METHOD_LABELS)

        for width in (1100, 1366):
            p.resize(width, 700)
            self.app.processEvents()
            collect = QRect(page.collect_btn.mapTo(page, QPoint()), page.collect_btn.size())
            printed = QRect(page.print_btn.mapTo(page, QPoint()), page.print_btn.size())
            self.assertTrue(page.collect_btn.isVisibleTo(page))
            self.assertTrue(page.print_btn.isVisibleTo(page))
            self.assertGreater(collect.left(), printed.right())
            self.assertLessEqual(max(collect.top(), printed.top()), min(collect.bottom(), printed.bottom()))
            print("collection actions:", width, collect.getRect(), printed.getRect(), flush=True)

        page.amount.setText(fmt(rows[0].remaining))
        self.assertIn(ltr(rows[1].due_date), page.next_due_label.text())
        self.assertEqual(page.next_due_value.text(), ltr(fmt(rows[1].remaining)))
        page.amount.setText(fmt(page.view_data.remaining_total))
        self.assertEqual(page.next_due_label.text(), "بعد التحصيل: لا توجد أقساط متبقية")
        page.amount.setText(fmt(page.view_data.remaining_total + 1))
        self.assertFalse(page.collect_btn.isEnabled())
        self.assertFalse(page.print_btn.isEnabled())
        self.assertEqual(self.con.execute("SELECT count(*) FROM installment_payments WHERE contract_id=?",
                                          (cid,)).fetchone()[0], 0)

        # The mouse-access regression separately exercises real popup clicks.
        # Here verify that the selected method is persisted and books the existing account.
        with patch("morv.ui.installments_page.notify"):
            for method, account in (("cash", "1110"), ("card", "1220"),
                                    ("transfer", "1210"), ("wallet", "1230")):
                page.amount.setText("1.00")
                page.method.setCurrentIndex(page.method.findData(method))
                self.assertTrue(page.collect_btn.isEnabled())
                page.collect_btn.click()
                payment = self.con.execute(
                    "SELECT id,method,amount,journal_entry_id FROM installment_payments "
                    "WHERE contract_id=? ORDER BY id DESC LIMIT 1", (cid,)).fetchone()
                self.assertIsNotNone(payment)
                self.assertEqual(tuple(payment[1:3]), (method, 100))
                lines = self.con.execute(
                    "SELECT account_code,debit,credit FROM journal_lines WHERE entry_id=?",
                    (payment[3],)).fetchall()
                self.assertEqual({tuple(line) for line in lines},
                                 {(account, 100, 0), ("1320", 0, 100)})
                self.assertEqual(self.con.execute(
                    "SELECT sum(amount) FROM installment_payment_lines WHERE payment_id=?",
                    (payment[0],)).fetchone()[0], 100)
        self.assertEqual(installment_view.collection_view(self.con, cid).paid_total, 400)
        self.assertEqual(self.con.execute("SELECT count(*) FROM installment_payments WHERE contract_id=?",
                                          (cid,)).fetchone()[0], 4)

    def test_double_click_on_collect_posts_one_payment(self):
        from unittest.mock import patch
        from PySide6.QtCore import Qt
        from PySide6.QtTest import QTest

        p, form = self.opened_form()
        form.down.setText("2000.00")
        form.national_id.setText(NID)
        form.post()
        cid = form.posted.id
        p.open_collect(cid)
        page = p.collect_page
        p.show()
        self.addCleanup(p.hide)
        left = Qt.MouseButton.LeftButton
        with patch("morv.ui.installments_page.notify"):
            QTest.mousePress(page.collect_btn, left)
            QTest.mouseRelease(page.collect_btn, left)
            QTest.mouseDClick(page.collect_btn, left)      # the second press of one physical double click
            QTest.mouseRelease(page.collect_btn, left)
            self.app.processEvents()
        self.assertEqual(self.con.execute("SELECT count(*) FROM installment_payments WHERE contract_id=?",
                                          (cid,)).fetchone()[0], 1)
        self.assertEqual(page.amount.text(), "")
        self.assertFalse(page.collect_btn.isEnabled())

    def test_committed_collection_with_failed_refresh_cannot_be_repeated(self):
        import sqlite3
        from unittest.mock import patch
        from PySide6.QtCore import Qt
        from PySide6.QtTest import QTest
        from morv.infra import installment_view

        p, form = self.opened_form()
        form.down.setText("2000.00")
        form.national_id.setText(NID)
        form.post()
        self.assertIsNotNone(form.posted)
        cid = form.posted.id
        p.open_collect(cid)
        page = p.collect_page
        p.show()
        self.addCleanup(p.hide)
        first = page.view_data.next_due[1]
        before = page.view_data.remaining_total
        left = Qt.MouseButton.LeftButton
        real_view = installment_view.collection_view
        refresh_failed = False

        def refresh(*args, **kwargs):
            nonlocal refresh_failed
            if not refresh_failed:
                refresh_failed = True
                raise sqlite3.OperationalError("database is locked")
            return real_view(*args, **kwargs)

        with patch("morv.ui.installments_page.notify"), patch.object(
                installment_view, "collection_view", side_effect=refresh):
            QTest.mousePress(page.collect_btn, left)
            QTest.mouseRelease(page.collect_btn, left)
            QTest.mouseDClick(page.collect_btn, left)
            QTest.mouseRelease(page.collect_btn, left)
            self.app.processEvents()

        def posted():
            return [tuple(row) for row in self.con.execute(
                "SELECT id, amount, journal_entry_id FROM installment_payments WHERE contract_id=? ORDER BY id",
                (cid,))]

        rows = posted()
        self.assertEqual([row[1] for row in rows], [first])
        self.assertIsNone(page.view_data)
        self.assertEqual(page.amount.text(), "")
        self.assertIn("تم التحصيل", page.notice.text())
        self.assertIn("تعذّر تحديث الرصيد", page.notice.text())
        self.assertFalse(page.collect_btn.isEnabled())
        self.assertFalse(page.print_btn.isEnabled())
        page.amount.setText("100.00")
        self.assertFalse(page.collect_btn.isEnabled())
        self.assertFalse(page.print_btn.isEnabled())
        page.collect()
        QTest.mouseClick(page.print_btn, left)
        self.assertEqual(posted(), rows)

        # Reopen via the normal screen route; an intentional new payment must still work.
        p.back_to_list(keep_id=cid)
        p.open_collect(cid)
        page = p.collect_page
        self.assertEqual(page.view_data.remaining_total, before - first)
        page.amount.setText("100.00")
        self.assertTrue(page.collect_btn.isEnabled())
        with patch("morv.ui.installments_page.notify"):
            QTest.mouseClick(page.collect_btn, left)
        self.assertEqual([row[1] for row in posted()], [first, 10000])
        self.assertEqual(page.view_data.remaining_total, before - first - 10000)
        for payment_id, amount, journal_id in posted():
            lines = self.con.execute(
                "SELECT account_code,debit,credit FROM journal_lines WHERE entry_id=?", (journal_id,))
            self.assertEqual({tuple(line) for line in lines}, {("1110", amount, 0), ("1320", 0, amount)})
            self.assertEqual(self.con.execute(
                "SELECT sum(amount) FROM installment_payment_lines WHERE payment_id=?", (payment_id,)).fetchone()[0],
                amount)

    def test_collection_financial_rows_share_aligned_columns(self):
        from PySide6.QtCore import QEvent, QPoint, QRect, Qt
        from PySide6.QtWidgets import QLabel
        from morv.core.text import ltr
        from morv.ui import theme

        self.addCleanup(theme.apply, self.app)
        p, form = self.opened_form()
        form.down.setText("2000.00")
        form.national_id.setText(NID)
        form.post()
        self.assertIsNotNone(form.posted)
        p.setLayoutDirection(Qt.LayoutDirection.RightToLeft)
        p.open_collect(form.posted.id)
        page = p.collect_page
        p.show()
        self.addCleanup(p.hide)
        rows = [row for row in page.view_data.rows if row.remaining > 0]
        self.assertGreaterEqual(len(rows), 2)
        first, second = rows[:2]
        partial = first.remaining // 2
        before = tuple(self.con.iterdump())

        for dark in (False, True):
            theme.apply(self.app, dark=dark)
            for width in (1100, 1366):
                p.resize(width, 700)
                for amount, count in ((partial, 1), (first.remaining + second.remaining, 2)):
                    page.amount.setText(fmt(amount))
                    self.app.sendPostedEvents(None, QEvent.Type.DeferredDelete)
                    self.app.processEvents()
                    self.assertEqual(page.alloc_box.count(), 1)
                    group = page.alloc_box.itemAt(0).widget()
                    grid = group.layout()
                    self.assertEqual(grid.rowCount(), count + 2)
                    labels = [label.text() for label in page.findChildren(QLabel)
                              if label.isVisibleTo(page)]
                    self.assertNotIn("التحصيل", labels)
                    self.assertNotIn("التوزيع على الأقساط", labels)
                    self.assertEqual(page.after_label.text(), "المتبقي بعد التحصيل")
                    self.assertEqual(page.after_value.text(),
                                     ltr(fmt(page.view_data.remaining_total - amount)))
                    if count == 1:
                        self.assertIn("جزئي", grid.itemAtPosition(0, 0).widget().text())
                        self.assertEqual(page.next_due_value.text(), ltr(fmt(first.remaining - partial)))
                    else:
                        self.assertEqual(grid.itemAtPosition(1, 1).widget().text(), ltr(fmt(second.remaining)))
                    amounts_x = []
                    captions_x = []
                    for i in range(grid.rowCount()):
                        caption = grid.itemAtPosition(i, 0).widget()
                        value = grid.itemAtPosition(i, 1).widget()
                        cr = QRect(caption.mapTo(page, QPoint()), caption.size())
                        vr = QRect(value.mapTo(page, QPoint()), value.size())
                        self.assertTrue(caption.wordWrap())
                        self.assertTrue(caption.alignment() & Qt.AlignmentFlag.AlignRight)
                        self.assertTrue(value.alignment() & Qt.AlignmentFlag.AlignRight)
                        self.assertGreater(cr.left(), vr.right())
                        self.assertGreaterEqual(vr.width(), value.fontMetrics().horizontalAdvance(value.text()))
                        self.assertGreaterEqual(cr.height(), caption.heightForWidth(cr.width()))
                        self.assertFalse(cr.intersects(vr))
                        captions_x.append(cr.right())
                        amounts_x.append(vr.right())
                    self.assertEqual(len(set(captions_x)), 1)
                    self.assertEqual(len(set(amounts_x)), 1)
                    print("collection financial columns:", dark, width, amount, captions_x, amounts_x,
                          flush=True)
        self.assertEqual(tuple(self.con.iterdump()), before)

    def test_collect_and_print_uses_the_posted_receipt_without_reposting(self):
        from unittest.mock import patch
        from morv.infra import installment_view
        from morv.ui.installments_page import CollectPage
        p, form = self.opened_form()
        form.national_id.setText(NID)
        form.post()
        contract_id = form.posted.id
        page = CollectPage(self.session, p, contract_id)
        self.addCleanup(page.deleteLater)
        page.amount.setText("500.00")
        with patch("morv.ui.printing.PrintPreview") as preview:
            page.print_btn.click()
            preview.assert_called_once()
            receipt, = installment_view.payment_receipts(self.con, self.admin, contract_id)
            doc = preview.call_args.args[2]
            self.assertEqual(doc.number, receipt.number)
            self.assertEqual(receipt.amount, 50000)
            self.assertEqual(sum(r[2] for r in receipt.allocations), 50000)
            self.assertTrue(preview.call_args.kwargs["allow_export"])
        self.assertEqual(installment_view.collection_view(self.con, contract_id).paid_total, 50000)
        self.assertEqual(len(installment_view.payment_receipts(self.con, self.admin, contract_id)), 1)

    def test_missing_national_id_is_refused_by_the_engine(self):
        _p, f = self.opened_form()
        f.down.setText("2000.00")
        f.post()
        self.assertIsNone(f.posted)
        self.assertEqual(self.con.execute("SELECT count(*) FROM installment_contracts").fetchone()[0], 0)

    def test_guarantor_fields_appear_only_when_asked(self):
        _p, f = self.opened_form()
        self.assertFalse(f.guarantor.isVisibleTo(f))
        f.has_guarantor.setChecked(True)
        self.assertTrue(f.guarantor.isVisibleTo(f))


if __name__ == "__main__":
    unittest.main()


@require_qt()
class PosToContractTest(unittest.TestCase):
    def setUp(self):
        self.shown = capture_refusals(self)
        from morv.infra import users
        from morv.infra.db.bootstrap import open_main_db
        from morv.ui.session import Session
        self.tmp = Path(tempfile.mkdtemp())
        os.environ["MORV_DATA_DIR"] = str(self.tmp)
        self.con = open_main_db(self.tmp / "morv_tires.db")
        self.admin = users.create_user(self.con, None, "admin", "المدير", "Admin12345", "manager")
        self.session = Session(self.con, self.admin)
        self.app = get_app()
        self.con.execute(
            "INSERT INTO items (kind, code, name, name_norm, price_retail, price_wholesale, price_super) "
            "VALUES ('service','SV-1','خدمة','خدمه',1200000,1200000,1200000)")
        self.con.execute(
            "INSERT INTO customers (name, name_norm, mobile, credit_limit) "
            "VALUES ('عميل وهمي','عميل وهمي','01000000011',100000000)")

    def tearDown(self):
        self.con.close()
        os.environ.pop("MORV_DATA_DIR", None)
        shutil.rmtree(self.tmp, ignore_errors=True)

    def pos(self):
        from morv.ui.pos_page import PosPage
        p = PosPage(self.session)
        self.addCleanup(p.deleteLater)
        return p

    def test_instalment_method_is_offered_and_hides_the_cash_box(self):
        p = self.pos()
        idx = p.pay1_method.findData("installment")
        self.assertGreaterEqual(idx, 0)
        p.pay1_method.setCurrentIndex(idx)
        self.assertFalse(p.pay_box.isVisibleTo(p))
        self.assertFalse(p.split_btn.isVisibleTo(p))
        self.assertTrue(p.instalment_hint.isVisibleTo(p))

    def _service_item_id(self):
        return self.con.execute("SELECT id FROM items WHERE code='SV-1'").fetchone()[0]

    def test_posting_on_instalments_asks_for_a_contract(self):
        p = self.pos()
        seen = []
        p.contract_needed.connect(seen.append)
        p.customer.setText("01000000011")
        p.customer.accept_query()
        self.assertIsNotNone(p._customer[0])
        p._add_row(self._service_item_id(), "service", "خدمة")
        p.pay1_method.setCurrentIndex(p.pay1_method.findData("installment"))
        p.post()
        self.assertIsNotNone(p.posted)
        self.assertEqual(len(seen), 1)
        row = self.con.execute("SELECT method, amount FROM sale_payments").fetchone()
        self.assertEqual(row, ("installment", 1200000))

    def test_instalment_sale_without_a_customer_is_refused(self):
        p = self.pos()
        p._add_row(self._service_item_id(), "service", "خدمة")
        p.pay1_method.setCurrentIndex(p.pay1_method.findData("installment"))
        p.post()
        self.assertIsNone(p.posted)
        self.assertEqual(self.con.execute("SELECT count(*) FROM sales").fetchone()[0], 0)

