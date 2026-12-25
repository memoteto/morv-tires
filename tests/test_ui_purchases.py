"""Offscreen purchases screen: list, preview, permissions and the invoice dialog."""
import os
import shutil
import tempfile
import unittest
from pathlib import Path

from tests.qt_app import assert_no_widget_leaks, capture_refusals, get_app, own_widget, refusal_text, require_qt


@require_qt()
class PurchasesUiTest(unittest.TestCase):
    def setUp(self):
        from morv.infra import users
        from morv.infra.db.bootstrap import open_main_db
        from morv.ui.session import Session
        self.tmp = Path(tempfile.mkdtemp())
        self.addCleanup(shutil.rmtree, self.tmp, True)
        os.environ["MORV_DATA_DIR"] = str(self.tmp)
        self.addCleanup(os.environ.pop, "MORV_DATA_DIR", None)
        self.con = open_main_db(self.tmp / "morv_tires.db")
        self.addCleanup(self.con.close)
        self.admin = users.create_user(self.con, None, "admin", "المدير", "Admin12345", "manager")
        self.cashier = users.create_user(self.con, self.admin, "karim", "كريم", "Karim12345", "cashier")
        self.session = Session(self.con, self.admin)
        self.cashier_session = Session(self.con, self.cashier)
        self.shown = capture_refusals(self)
        self.app = get_app()
        assert_no_widget_leaks(self)
        self.con.execute("INSERT INTO suppliers (name, name_norm, mobile) VALUES ('مورد وهمي','مورد وهمي','01000000001')")
        self.sup = self.con.execute("SELECT id FROM suppliers").fetchone()[0]
        self.tire = self.item("tire", "TR-1", "إطار وهمي")
        self.battery = self.item("battery", "BT-1", "بطارية وهمية")
        self.service = self.item("service", "SV-1", "خدمة وهمية")

    def item(self, kind, code, name):
        return self.con.execute(
            "INSERT INTO items (kind, code, name, name_norm, price_retail, price_wholesale, price_super) "
            "VALUES (?,?,?,?,100,100,100)", (kind, code, name, name)).lastrowid

    def destroy_on_cleanup(self, widget):
        return own_widget(self, widget)

    def dialog(self, session=None):
        stack = self.page(session)
        stack.open_form()
        f = stack.form_page
        # Pre-select the default supplier for tests that don't test supplier selection
        if f._supplier_id is None and self.sup:
            f._pick_supplier(self.sup, "مورد وهمي", "01000000001")
        return f

    def page(self, session=None):
        from morv.ui.purchases_page import PurchasesPage
        return self.destroy_on_cleanup(PurchasesPage(session or self.session))

    def add_row(self, dlg, item_id, qty=1, cost="", dot=""):
        # Bypass the live-search popup (headless test): add the row directly,
        # then fill in qty/cost/DOT the way the inline row fields would.
        row = self.con.execute("SELECT kind, name FROM items WHERE id=?", (item_id,)).fetchone()
        if not row:
            self.fail(f"الصنف {item_id} غير موجود في قاعدة البيانات")
        dlg._add_row(item_id, row[0], row[1])
        line = dlg._rows[-1]
        line["qty_spin"].setValue(qty)
        line["cost_edit"].setText(cost)
        line["dot_edit"].setText(dot)
        return line

    def invoices(self):
        return self.con.execute("SELECT count(*) FROM purchase_invoices").fetchone()[0]

    # ---------- Dialog ----------
    def test_compact_form_releases_summary_when_returning_to_list(self):
        from PySide6.QtCore import QEvent
        from shiboken6 import isValid

        page = self.page()
        page.resize(600, 600)
        page.open_form()
        page.show()
        self.app.processEvents()
        form = page.form_page
        workspace = form.invoice_layout
        self.assertEqual(workspace.columns, 1)
        panel = workspace._summary_panel
        self.assertIs(panel.parentWidget(), workspace)
        page.back_to_list()
        self.app.sendPostedEvents(None, QEvent.Type.DeferredDelete)
        self.app.processEvents()
        self.assertFalse(isValid(form))
        self.assertFalse(isValid(panel))

    def test_post_invoice_end_to_end(self):
        from morv.infra import inventory
        dlg = self.dialog()
        self.add_row(dlg, self.tire, 4, "1,000.50", "2324")
        self.add_row(dlg, self.battery, 2, "500")
        self.assertEqual(len(dlg._rows), 2)
        self.assertEqual(dlg._sub_total(), 4 * 100050 + 2 * 50000)
        self.assertIn("5,002.00", dlg._sub_lbl.text())   # 4,002.00 + 1,000.00
        dlg.inv_no.setText("S-100")
        dlg.inv_date.setText("2026-11-05")
        dlg.post()
        self.assertIsNotNone(dlg.posted)
        self.assertEqual(self.invoices(), 1)
        self.assertEqual(dlg.posted.total, 500200)
        self.assertEqual(self.con.execute("SELECT count(*) FROM stock_lots").fetchone()[0], 2)
        self.assertEqual(self.con.execute("SELECT dot FROM stock_lots WHERE item_id=?", (self.tire,)).fetchone()[0], "2324")
        self.assertEqual(inventory.on_hand(self.con, self.tire), 4)
        self.assertEqual(inventory.reconcile(self.con), [])

    def test_services_not_offered(self):
        # Services must not appear in item search results
        from morv.infra import items as items_infra
        rows_all = items_infra.search(self.session.con, "", kind="tire", limit=50)
        rows_all += items_infra.search(self.session.con, "", kind="battery", limit=50)
        ids = {r[0] for r in rows_all}
        self.assertIn(self.tire, ids)
        self.assertIn(self.battery, ids)
        self.assertNotIn(self.service, ids)
        # Battery-specific search
        rows_bt = items_infra.search(self.session.con, "BT-1", kind="battery", limit=50)
        self.assertEqual(len(rows_bt), 1)
        self.assertEqual(rows_bt[0][0], self.battery)

    def test_line_validation_messages(self):
        dlg = self.dialog()
        cases = [(self.tire, "100", "", "DOT"), (self.tire, "100", "9999", "DOT"), (self.tire, "1,50", "2324", "الفاصلة"),
                 (self.tire, "0", "2324", "أكبر من صفر"), (self.tire, "", "2324", "المبلغ"), (self.battery, "abc", "", "مبلغ")]
        for item_id, cost, dot, expect in cases:
            with self.subTest(cost=cost, dot=dot):
                row = self.add_row(dlg, item_id, 1, cost, dot)
                lines, err = dlg._validate_lines()
                self.assertIsNone(lines)
                self.assertIn(expect, err)
                dlg._remove_row(row)
        # No rows at all -> should fail
        self.assertEqual(len(dlg._rows), 0)
        lines, err = dlg._validate_lines()
        self.assertIsNone(lines)
        self.assertIn("سطرًا واحدًا", err)

    def test_header_validation_before_posting(self):
        dlg = self.dialog()
        dlg.inv_no.setText("S-1")
        dlg.post()
        self.assertIn("سطرًا واحدًا", dlg.notice.text())
        self.add_row(dlg, self.battery, 1, "10")
        dlg.inv_date.setText("2026-13-45")
        dlg.post()
        self.assertIn("لم تُرحَّل", refusal_text(dlg, self.shown))
        self.assertIsNone(dlg.posted)
        self.assertEqual(self.invoices(), 0)

    def test_supplier_invoice_no_is_optional(self):
        dlg = self.dialog()
        self.add_row(dlg, self.battery, 1, "10")
        dlg.inv_no.setText("   ")
        dlg.post()
        self.assertIsNotNone(dlg.posted)
        self.assertEqual(self.invoices(), 1)
        stored = self.con.execute("SELECT supplier_invoice_no FROM purchase_invoices WHERE id=?",
                                  (dlg.posted.id,)).fetchone()[0]
        self.assertTrue(stored.startswith("AUTO-"))

    def test_engine_rejection_is_shown_and_keeps_input(self):
        first = self.dialog()
        self.add_row(first, self.battery, 1, "10")
        first.inv_no.setText("S-1")
        first.post()
        self.assertEqual(self.invoices(), 1)
        second = self.dialog()
        self.add_row(second, self.battery, 3, "20")
        second.inv_no.setText("s-1")
        second.post()
        self.assertIsNone(second.posted)
        self.assertIn("نفس رقم فاتورة المورد", refusal_text(second, self.shown))
        self.assertEqual(self.invoices(), 1)
        self.assertEqual(len(second._rows), 1)
        self.assertTrue(second.post_btn.isEnabled())
        second.inv_no.setText("S-2")
        second.post()
        self.assertIsNotNone(second.posted)
        self.assertEqual(self.invoices(), 2)

    def test_double_post_does_not_duplicate(self):
        dlg = self.dialog()
        self.add_row(dlg, self.battery, 2, "10")
        dlg.inv_no.setText("S-1")
        dlg.post()
        first_id = dlg.posted.id
        dlg.post()
        self.assertEqual(dlg.posted.id, first_id)
        self.assertEqual(self.invoices(), 1)
        self.assertEqual(self.con.execute("SELECT count(*) FROM stock_lots").fetchone()[0], 1)

    def test_remove_line_updates_total(self):
        dlg = self.dialog()
        self.add_row(dlg, self.battery, 1, "10")
        row2 = self.add_row(dlg, self.battery, 2, "20")
        self.assertEqual(len(dlg._rows), 2)
        dlg._remove_row(row2)
        self.assertEqual(len(dlg._rows), 1)
        self.assertEqual(dlg._sub_total(), 1 * 1000)

    def test_no_active_suppliers_warns_and_blocks(self):
        self.con.execute("UPDATE suppliers SET active = 0")
        stack = self.page()
        stack.open_form()
        dlg = stack.form_page
        # No supplier selected (all disabled), verify warning
        self.assertIn("لا يوجد موردون", dlg.notice.text())
        self.add_row(dlg, self.battery, 1, "10")
        dlg.inv_no.setText("S-1")
        dlg.post()
        self.assertIn("اختر المورد", dlg.notice.text())
        self.assertEqual(self.invoices(), 0)

    def test_engine_permission_enforced_even_if_ui_bypassed(self):
        from morv.ui.purchases_page import PurchaseForm
        stack = self.page(self.cashier_session)
        stack.open_form()
        self.assertIsNone(stack.form_page)             # the page itself refuses without the right
        dlg = self.destroy_on_cleanup(PurchaseForm(self.cashier_session, stack))   # the bypass
        dlg._pick_supplier(self.sup, "مورد وهمي", "01000000001")
        self.add_row(dlg, self.battery, 1, "10")
        dlg.inv_no.setText("S-1")
        dlg.post()
        self.assertIn("صلاحية", refusal_text(dlg, self.shown))
        self.assertEqual(self.invoices(), 0)

    def _draft_back_button(self, form):
        from PySide6.QtWidgets import QPushButton
        return next(
            b for b in form.findChildren(QPushButton)
            if b.text() == "رجوع للقائمة"
        )

    def _draft_db_state(self):
        tables = (
            "purchase_invoices", "stock_lots",
            "stock_movements", "cost_layers",
            "journal_entries", "journal_lines",
        )
        return {
            t: self.con.execute(
                f"SELECT * FROM {t} ORDER BY rowid"
            ).fetchall()
            for t in tables
        }

    def test_draft_back_declined(self):
        from unittest.mock import patch

        f = self.dialog()
        self.add_row(f, self.tire, 4, "1000", "2324")
        f.inv_no.setText("QA-100")
        f.notes.setText("ملاحظة تجريبية")

        before = self._draft_db_state()
        key = f._request_key

        with patch("morv.ui.modal.ask", return_value=False) as confirm:
            self._draft_back_button(f).click()

        self.assertIs(f.stack.currentWidget(), f)
        self.assertEqual(f._request_key, key)
        self.assertEqual(f._supplier_id, self.sup)
        self.assertEqual(f.inv_no.text(), "QA-100")
        self.assertEqual(f.notes.text(), "ملاحظة تجريبية")
        self.assertEqual(len(f._rows), 1)
        self.assertEqual(f._rows[0]["qty_spin"].value(), 4)
        self.assertEqual(f._rows[0]["cost_edit"].text(), "1000")
        self.assertEqual(f._rows[0]["dot_edit"].text(), "2324")
        self.assertEqual(self._draft_db_state(), before)
        confirm.assert_called_once()

    def test_draft_back_confirmed(self):
        from unittest.mock import patch

        f = self.dialog()
        self.add_row(f, self.battery, 2, "500")
        f.inv_no.setText("QA-200")
        stack = f.stack
        before = self._draft_db_state()

        with patch("morv.ui.modal.ask", return_value=True) as confirm:
            self._draft_back_button(f).click()
            self.assertIs(stack.currentWidget(), stack.list_page)
            stack.open_form()

        self.assertEqual(stack.form_page._rows, [])
        self.assertEqual(stack.form_page.inv_no.text(), "")
        self.assertIsNone(stack.form_page.posted)
        self.assertEqual(self._draft_db_state(), before)
        confirm.assert_called_once()

    def test_draft_empty_back_without_confirmation(self):
        from unittest.mock import patch

        stack = self.page()
        stack.open_form()
        f = stack.form_page

        with patch("morv.ui.modal.ask", return_value=False) as confirm:
            self._draft_back_button(f).click()

        self.assertIs(stack.currentWidget(), stack.list_page)
        confirm.assert_not_called()

    def test_draft_replacement_declined(self):
        from unittest.mock import patch

        f = self.dialog()
        self.add_row(f, self.battery, 3, "500")
        stack = f.stack
        before = self._draft_db_state()
        key = f._request_key

        with patch("morv.ui.modal.ask", return_value=False) as confirm:
            stack.open_form()

        self.assertIs(stack.form_page, f)
        self.assertIs(stack.currentWidget(), f)
        self.assertEqual(f._request_key, key)
        self.assertEqual(len(f._rows), 1)
        self.assertEqual(self._draft_db_state(), before)
        confirm.assert_called_once()

    def test_draft_notes_only_are_protected(self):
        from unittest.mock import patch

        stack = self.page()
        stack.open_form()
        f = stack.form_page
        f.notes.setText("ملاحظة تجريبية")

        with patch("morv.ui.modal.ask", return_value=False) as confirm:
            self._draft_back_button(f).click()

        self.assertIs(stack.currentWidget(), f)
        self.assertEqual(f.notes.text(), "ملاحظة تجريبية")
        confirm.assert_called_once()

    # ---------- Full-page navigation (no modal) ----------
    def test_add_opens_full_page_and_post_returns_to_list(self):
        stack = self.page()
        self.assertIs(stack.currentWidget(), stack.list_page)
        stack.list_page.open_dialog(None)
        self.assertIs(stack.currentWidget(), stack.form_page)
        f = stack.form_page
        f._pick_supplier(self.sup, "مورد وهمي", "01000000001")
        self.add_row(f, self.battery, 1, "10")
        f.inv_no.setText("S-1")
        f.post()
        self.assertIsNotNone(stack.form_page.posted)
        self.assertIs(stack.currentWidget(), stack.list_page)
        self.assertEqual(stack.list_page.model.rowCount(), 1)

    # ---------- Page ----------
    def test_page_lists_and_previews_invoice(self):
        dlg = self.dialog()
        self.add_row(dlg, self.tire, 4, "1000", "2324")
        dlg.inv_no.setText("S-77")
        dlg.post()
        stack = self.page()
        page = stack.list_page
        self.assertEqual(page.model.rowCount(), 1)
        self.assertTrue(page.add_btn.isEnabled())
        self.assertIn("1 فاتورة", page.count_label.text())
        self.assertFalse(page.preview.isVisibleTo(page))
        page.show_preview(page.model.rows[0])
        self.assertTrue(page.preview.isVisibleTo(page))
        page.open_dialog(page.model.rows[0][0])      # opening an existing row previews it and opens no edit form
        self.assertTrue(page.preview.isVisibleTo(page))
        self.assertIs(stack.currentWidget(), page)   # previewing an existing invoice never leaves the list
        page.search.setText("S-77")
        page.reload()
        self.assertEqual(page.model.rowCount(), 1)
        page.search.setText("غير موجود")
        page.reload()
        self.assertEqual(page.model.rowCount(), 0)

    def test_a_return_with_zero_settlement_is_visible_in_list_and_preview(self):
        from PySide6.QtWidgets import QLabel
        from morv.infra import purchase_returns
        from morv.infra.purchase_returns import ReturnLine
        dlg = self.dialog()
        self.add_row(dlg, self.tire, 4, "500", "2324")
        dlg.inv_no.setText("S-88")
        dlg.post()
        line = self.con.execute("SELECT id FROM purchase_lines").fetchone()[0]
        purchase_returns.post_return(self.con, self.admin, request_key="ui-zero-ret-1", supplier_id=self.sup,
                                     lines=[ReturnLine(line, 4)], reason="مرتجع بلا اعتماد",
                                     settlement_amount=0, settlement_reason="لا اعتماد")
        page = self.page().list_page
        page.reload()
        row = page.model.rows[0]
        self.assertNotEqual(page.columns[5][1](row), "—")        # the column is the returned amount
        page.show_preview(row)
        texts = [x.text() for x in page.preview.findChildren(QLabel)]
        self.assertTrue(any("المرتجع" in t for t in texts))
        self.assertTrue(any("فرق التسوية" in t for t in texts))

    def test_cashier_cannot_post_or_view(self):
        dlg = self.dialog()
        self.add_row(dlg, self.battery, 1, "10")
        dlg.inv_no.setText("S-1")
        dlg.post()
        stack = self.page(self.cashier_session)
        page = stack.list_page
        self.assertFalse(page.add_btn.isEnabled())
        self.assertEqual(page.model.rowCount(), 0)
        self.assertIn("لا تملك صلاحية", page.count_label.text())
        page.open_dialog(None)       # opens no form; one would hang the test if it tried exec

    def test_new_supplier_dialog_saves_and_is_picked(self):
        from morv.ui.party_search import _NewSupplierDialog
        dlg = self.dialog()
        new_dlg = self.destroy_on_cleanup(
            _NewSupplierDialog(name_hint="مورد ثاني", mobile_hint="", session=self.session, parent=dlg))
        new_dlg.mobile_edit.setText("01099998888")
        new_dlg.save()
        self.assertIsNotNone(new_dlg.created)
        self.assertEqual(new_dlg.created.name, "مورد ثاني")
        dlg._pick_supplier(new_dlg.created.id, new_dlg.created.name, new_dlg.created.mobile)
        self.assertEqual(dlg._supplier_id, new_dlg.created.id)

    def test_new_item_dialog_saves_and_is_added_as_a_row(self):
        from morv.ui.inventory_page import ItemDialog
        dlg = self.dialog()
        new_dlg = self.destroy_on_cleanup(ItemDialog(self.session, None, parent=dlg))
        new_dlg.set_kind("service")        # service hides brand/model, so only name/code/price are needed
        new_dlg.widgets["name"].setText("خدمة سريعة وهمية")
        new_dlg.widgets["code"].setText("SVC-TEST-1")
        new_dlg.widgets["price_retail"].setText("100")
        new_dlg.save()
        self.assertIsNotNone(new_dlg.saved)
        self.assertEqual(new_dlg.saved.name, "خدمة سريعة وهمية")
        dlg._add_row(new_dlg.saved.id, new_dlg.saved.kind, new_dlg.saved.name)
        self.assertEqual(dlg._rows[-1]["item_id"], new_dlg.saved.id)
        self.assertEqual(dlg._rows[-1]["name"], "خدمة سريعة وهمية")


    def test_item_search_real_modal_releases_after_adding_new_item_to_invoice(self):
        from threading import get_ident
        from unittest.mock import patch
        from PySide6.QtCore import QTimer, Qt
        from shiboken6 import isValid
        from morv.ui.inventory_page import ItemDialog
        from tests.qt_app import wait_until

        form = self.dialog()
        form.show()
        original_exec = ItemDialog.exec
        opened, destroyed, errors, saved = [], [], [], []
        gui_thread = get_ident()
        invoices_before = self.invoices()

        def observe(dialog):
            opened.append(dialog)
            dialog.destroyed.connect(lambda: destroyed.append(get_ident()),
                                     Qt.ConnectionType.DirectConnection)

            def save():
                try:
                    dialog.set_kind("service")
                    dialog.widgets["name"].setText("Lifecycle service")
                    dialog.widgets["code"].setText("STAB01-INVOICE")
                    dialog.widgets["price_retail"].setText("100")
                    dialog.save()
                    self.assertIsNotNone(dialog.saved, dialog.notice.text())
                    saved.append(dialog.saved.id)
                except BaseException as error:
                    errors.append(error)
                    dialog.reject()

            QTimer.singleShot(0, dialog, save)
            return original_exec(dialog)

        with patch.object(ItemDialog, "exec", observe):
            form.item_search.new_item()
        if errors:
            raise errors[0]
        self.assertEqual(len(opened), 1)
        self.assertEqual(len(saved), 1)
        self.assertEqual(form._rows[-1]["item_id"], saved[0])
        self.assertEqual(form._rows[-1]["name"], "Lifecycle service")
        self.assertTrue(wait_until(lambda: not isValid(opened[0])))
        self.assertEqual(destroyed, [gui_thread])
        self.assertTrue(isValid(form))
        self.assertEqual(form.findChildren(ItemDialog), [])
        self.assertEqual(self.invoices(), invoices_before)

    def test_stepper_buttons_have_their_own_compact_style(self):
        # Regression: a plain QPushButton inherits 14px of horizontal padding
        # from the base QSS rule, which left no room for the glyph inside a
        # narrow fixed-width button and made it look blank.
        from PySide6.QtWidgets import QPushButton
        dlg = self.dialog()
        row = self.add_row(dlg, self.battery, 1, "10")
        row_w = row["widget"]
        # The amount/percent toggle buttons share the compact stepperBtn style too, so this
        # regression (the −/+ glyph buttons) filters to the quantity steppers by their glyph.
        steppers = [b for b in row_w.findChildren(QPushButton)
                    if b.objectName() == "stepperBtn" and b.text() in ("−", "+")]
        self.assertEqual(len(steppers), 2)

    def test_cost_note_hidden_until_there_is_something_to_say(self):
        dlg = self.dialog()
        self.add_row(dlg, self.battery, 1, "10")
        dlg.inv_no.setText("S-1")
        dlg.post()
        second = self.dialog()
        row2 = self.add_row(second, self.battery, 1, "")
        self.assertFalse(row2["cost_note"].isVisibleTo(second))
        row2["cost_edit"].setText("11")
        self.assertTrue(row2["cost_note"].isVisibleTo(second))
        self.assertTrue(row2["cost_note"].text())

    def test_cost_note_compares_against_last_purchase(self):
        dlg = self.dialog()
        self.add_row(dlg, self.battery, 1, "10")
        dlg.inv_no.setText("S-1")
        dlg.post()
        self.assertIsNotNone(dlg.posted)
        second = self.dialog()
        row = self.add_row(second, self.battery, 1, "11")   # 10% higher than last cost
        self.assertIn("أعلى من آخر شراء", row["cost_note"].text())
        row["cost_edit"].setText("9")   # 10% lower than last cost
        self.assertIn("أقل من آخر شراء", row["cost_note"].text())

    def _configure_supplier_vat(self, status, inclusive=False, deductible=None):
        from morv.infra import settings, suppliers
        supplier = suppliers.get(self.con, self.sup)
        supplier.vat_status = status
        supplier.vat_prices_inclusive = inclusive
        supplier.vat_deductible = deductible
        suppliers.update(self.con, self.admin, supplier)
        settings.put(self.con, "tax.enabled", "1")

    def test_supplier_without_vat_calculates_and_posts_zero_tax(self):
        from morv.infra import ledger
        self._configure_supplier_vat("unregistered")
        dlg = self.dialog()
        self.add_row(dlg, self.battery, 1, "5000")
        self.assertEqual(dlg._vat_mode, "none")
        self.assertIn("0.00", dlg.tax.text())
        self.assertIn("5,000.00", dlg._total_lbl.text())
        dlg.post()
        self.assertIsNotNone(dlg.posted)
        self.assertEqual(dlg.posted.total, 500000)
        self.assertEqual(ledger.account_balance(self.con, "1520"), 0)
        self.assertEqual(ledger.account_balance(self.con, "1410"), 500000)

    def _confirm_vat(self, dlg, eligible=True):
        if dlg._vat_details is None:
            dlg._edit_vat_details()
        editor = dlg._vat_details
        self.assertIsNotNone(editor)
        self.assertIs(editor.window(), dlg.window())
        for _, _, deduction in editor.editors:
            deduction.setCurrentIndex(deduction.findData(eligible))
        editor.apply_btn.click()
        self.assertIsNone(dlg._vat_details)

    def test_exclusive_supplier_tax_preview_and_posting_match(self):
        from PySide6.QtWidgets import QLabel
        from morv.infra import inventory, ledger, purchase_view, suppliers
        self._configure_supplier_vat("registered")
        dlg = self.dialog()
        self.add_row(dlg, self.battery, 1, "5000")
        self.assertIsInstance(dlg.tax, QLabel)
        self.assertIn("700.00", dlg.tax.text())
        self.assertIn("5,700.00", dlg._total_lbl.text())
        dlg.post()
        self.assertIsNone(dlg.posted)
        self.assertIn("قابلية خصم", refusal_text(dlg, self.shown))
        self._confirm_vat(dlg)
        dlg.post()
        self.assertIsNotNone(dlg.posted)
        self.assertEqual(dlg.posted.total, 570000)
        self.assertEqual(ledger.account_balance(self.con, "1520"), 70000)
        self.assertEqual(ledger.account_balance(self.con, "1410"), 500000)
        self.assertEqual(ledger.account_balance(self.con, "2110"), -570000)
        self.assertEqual(inventory.reconcile(self.con), [])
        supplier = suppliers.get(self.con, self.sup)
        supplier.vat_status = "unregistered"
        suppliers.update(self.con, self.admin, supplier)
        historical = purchase_view.get_invoice(self.con, dlg.posted.id)
        self.assertEqual((historical.total, historical.tax_total, historical.prices_tax_inclusive),
                         (570000, 70000, False))

    def test_inclusive_supplier_tax_extracted_not_added(self):
        from morv.infra import ledger
        self._configure_supplier_vat("registered", True)
        dlg = self.dialog()
        self.add_row(dlg, self.battery, 1, "5000")
        self.assertIn("614.04", dlg.tax.text())
        self.assertIn("5,000.00", dlg._total_lbl.text())
        self._confirm_vat(dlg)
        dlg.post()
        self.assertIsNotNone(dlg.posted)
        self.assertEqual(dlg.posted.total, 500000)
        self.assertEqual(ledger.account_balance(self.con, "1520"), 61404)
        self.assertEqual(ledger.account_balance(self.con, "1410"), 438596)

    def test_unknown_supplier_never_assumed_to_have_zero_tax(self):
        self._configure_supplier_vat("unknown")
        dlg = self.dialog()
        self.add_row(dlg, self.battery, 1, "5000")
        self.assertEqual(dlg.tax.text(), "—")
        self.assertEqual(dlg._total_lbl.text(), "—")
        dlg.post()
        self.assertIsNone(dlg.posted)
        self.assertEqual(self.invoices(), 0)
        self.assertIn("حدد حالة ضريبة المورد", refusal_text(dlg, self.shown))

    def test_supplier_switch_resets_tax_exceptions(self):
        from unittest.mock import patch

        from morv.infra import suppliers
        self._configure_supplier_vat("registered")
        dlg = self.dialog()
        row = self.add_row(dlg, self.battery, 1, "5000")
        self._confirm_vat(dlg, False)
        self.assertEqual(row["vat_override"], (1400, False))
        other = suppliers.create(self.con, self.admin, suppliers.Supplier(
            None, "مورد آخر", "01000000002", vat_status="unregistered"))
        with patch("morv.ui.purchases_page.ask", return_value=False):
            dlg._pick_supplier(other.id, other.name, other.mobile)
        self.assertEqual(dlg._supplier_id, self.sup)
        self.assertEqual(row["vat_override"], (1400, False))
        dlg._pick_supplier(self.sup, "", "")
        self.assertEqual(row["vat_override"], (1400, False))
        with patch("morv.ui.purchases_page.ask", return_value=True):
            dlg._pick_supplier(other.id, other.name, other.mobile)
        self.assertNotIn("vat_override", row)
        self.assertIn("0.00", dlg.tax.text())
        self.assertIn("5,000.00", dlg._total_lbl.text())

    def test_supplier_deduction_posts_without_opening_details(self):
        from morv.infra import ledger, suppliers

        self._configure_supplier_vat("registered", inclusive=True, deductible=True)
        dlg = self.dialog()
        self.add_row(dlg, self.battery, 1, "1140")
        self.assertEqual(dlg.vat_mode.currentData(), "inclusive")
        self.assertIn("1,140.00", dlg._total_lbl.text())
        self.assertIsNone(dlg._vat_details)
        dlg.post()
        self.assertIsNotNone(dlg.posted)
        self.assertEqual(dlg.posted.total, 114000)
        self.assertEqual(ledger.account_balance(self.con, "1520"), 14000)
        self.assertEqual(ledger.account_balance(self.con, "1410"), 100000)
        self.assertEqual(ledger.account_balance(self.con, "2110"), -114000)
        supplier = suppliers.get(self.con, self.sup)
        supplier.vat_deductible = False
        suppliers.update(self.con, self.admin, supplier)
        second = self.dialog()
        self.add_row(second, self.battery, 1, "1140")
        second.post()
        self.assertIsNotNone(second.posted)
        self.assertEqual(second.posted.total, 114000)
        self.assertEqual(ledger.account_balance(self.con, "1520"), 14000)
        self.assertEqual(ledger.account_balance(self.con, "1410"), 214000)
        self.assertEqual(ledger.account_balance(self.con, "2110"), -228000)

    def test_inline_mode_and_cancel_preserve_draft_payment_and_details(self):
        self._configure_supplier_vat("registered", inclusive=True, deductible=True)
        dlg = self.dialog()
        row = self.add_row(dlg, self.battery, 1, "1000")
        dlg.paid.setText("50.00")
        dlg.vat_mode.setCurrentIndex(dlg.vat_mode.findData("exclusive"))
        self.assertIn("1,140.00", dlg._total_lbl.text())
        self.assertEqual(dlg.paid.text(), "50.00")
        dlg._edit_vat_details()
        panel = dlg._vat_details
        self.assertTrue(panel.freight.isHidden())
        dlg.ship.setText("25")
        self.assertFalse(panel.freight.isHidden())
        panel.freight.setChecked(True)
        dlg.ship.clear()
        self.assertTrue(panel.freight.isHidden())
        panel.editors[0][2].setCurrentIndex(panel.editors[0][2].findData(False))
        dlg._close_vat_details()
        self.assertFalse(dlg._vat_freight)
        self.assertNotIn("vat_override", row)
        self.assertEqual(self.invoices(), 0)
        dlg.vat_mode.setCurrentIndex(dlg.vat_mode.findData("none"))
        self.assertIn("1,000.00", dlg._total_lbl.text())
        self.assertTrue(dlg.vat_details_btn.isHidden())

    def test_inline_exceptions_apply_by_live_row_and_do_not_change_supplier(self):
        from PySide6.QtWidgets import QPushButton

        from morv.infra import ledger, suppliers

        self._configure_supplier_vat("registered", inclusive=True, deductible=True)
        dlg = self.dialog()
        removed = self.add_row(dlg, self.tire, 1, "1140", "2324")
        target = self.add_row(dlg, self.battery, 1, "1140")
        dlg._edit_vat_details()
        editor = dlg._vat_details
        editor.editors[1][2].setCurrentIndex(editor.editors[1][2].findData(False))
        dlg._remove_row(removed)
        added = self.add_row(dlg, self.tire, 1, "1140", "2424")
        self.assertIs(editor.editors[0][0], target)
        self.assertIs(editor.editors[1][0], added)
        self.assertIs(editor.editors[0][2].currentData(), False)
        editor.bulk.setCurrentIndex(editor.bulk.findData(False))
        editor.bulk_controls.findChild(QPushButton).click()
        self.assertIs(editor.editors[1][2].currentData(), False)
        editor.editors[1][2].setCurrentIndex(editor.editors[1][2].findData(True))
        dlg.post()
        self.assertEqual(self.invoices(), 0)
        self.assertIs(dlg._vat_details, editor)
        editor.apply_btn.click()
        self.assertEqual(target["vat_override"], (1400, False))
        self.assertEqual(added["vat_override"], (1400, True))
        self.assertIs(suppliers.get(self.con, self.sup).vat_deductible, True)
        self.assertIn("2,280.00", dlg._total_lbl.text())
        dlg.post()
        self.assertIsNotNone(dlg.posted)
        self.assertEqual(dlg.posted.total, 228000)
        self.assertEqual(ledger.account_balance(self.con, "1520"), 14000)

    def test_inline_vat_focus_visible_in_both_scroll_areas(self):
        from PySide6.QtTest import QTest
        from morv.ui import theme

        self.addCleanup(self.app.setPalette, self.app.palette())
        self.addCleanup(self.app.setStyleSheet, self.app.styleSheet())
        self.addCleanup(self.app.setFont, self.app.font())
        self.addCleanup(self.app.setLayoutDirection, self.app.layoutDirection())
        theme.apply(self.app, False)

        self._configure_supplier_vat("registered")
        dlg = self.dialog()
        window = dlg.window()
        window.resize(1093, 614)
        for _ in range(5):
            self.add_row(dlg, self.battery, 1, "1000")
        window.show()
        window.activateWindow()
        dlg.extra_toggle.setChecked(True)
        QTest.qWait(100)
        dlg.vat_details_btn.click()
        panel = dlg._vat_details
        QTest.qWait(150)
        first = panel.editors[0][2]
        self.assertTrue(first.hasFocus())
        self.assertEqual(first.visibleRegion().boundingRect(), first.rect())
        for _, _, deduction in panel.editors:
            deduction.setCurrentIndex(deduction.findData(True))
        last = panel.editors[-1][1]
        last.setText("invalid")
        panel.apply_btn.click()
        QTest.qWait(150)
        self.assertTrue(last.hasFocus())
        self.assertEqual(last.visibleRegion().boundingRect(), last.rect())
        self.assertFalse(any("vat_override" in row for row in dlg._rows))
        self.assertEqual(self.invoices(), 0)

    def test_no_tax_clears_applied_freight_and_rate_exceptions(self):
        from unittest.mock import patch

        from morv.infra import ledger

        self._configure_supplier_vat("registered", deductible=True)
        dlg = self.dialog()
        row = self.add_row(dlg, self.battery, 1, "1000")
        dlg.ship.setText("100")
        dlg._edit_vat_details()
        panel = dlg._vat_details
        panel.freight.setChecked(True)
        panel.editors[0][1].setText("5")
        panel.apply_btn.click()
        self.assertTrue(dlg._vat_kwargs()["freight_taxable"])
        self.assertEqual(row["vat_override"], (500, True))
        self.assertIn("1,155.00", dlg._total_lbl.text())
        with patch("morv.ui.purchases_page.ask", return_value=True) as confirm:
            dlg.vat_mode.setCurrentIndex(dlg.vat_mode.findData("none"))
        confirm.assert_called_once()
        self.assertEqual(dlg.vat_mode.currentData(), "none")
        self.assertNotIn("vat_override", row)
        self.assertFalse(dlg._vat_freight)
        self.assertIn("1,100.00", dlg._total_lbl.text())
        dlg.vat_mode.setCurrentIndex(dlg.vat_mode.findData("exclusive"))
        self.assertEqual(dlg._line_vat(row), (1400, True))
        self.assertFalse(dlg._vat_kwargs()["freight_taxable"])
        self.assertIn("1,240.00", dlg._total_lbl.text())
        dlg.post()
        self.assertIsNotNone(dlg.posted)
        self.assertEqual(dlg.posted.total, 124000)
        self.assertEqual(ledger.account_balance(self.con, "1520"), 14000)

    def test_cancel_preserves_applied_purchase_vat_overrides_and_total(self):
        from unittest.mock import patch

        self._configure_supplier_vat("registered", deductible=True)
        dlg = self.dialog()
        row = self.add_row(dlg, self.battery, 1, "1000")
        dlg.ship.setText("100")
        dlg._edit_vat_details()
        panel = dlg._vat_details
        panel.freight.setChecked(True)
        panel.editors[0][1].setText("5")
        panel.apply_btn.click()
        old_mode = dlg.vat_mode.currentData()
        total = dlg._total_lbl.text()

        def reject(*_args):
            self.assertEqual(dlg.vat_mode.currentData(), old_mode)
            self.assertEqual(row["vat_override"], (500, True))
            self.assertTrue(dlg._vat_kwargs()["freight_taxable"])
            return False

        for mode in ("none", "unknown"):
            with self.subTest(mode=mode), patch("morv.ui.purchases_page.ask", side_effect=reject) as confirm:
                dlg.vat_mode.setCurrentIndex(dlg.vat_mode.findData(mode))
                confirm.assert_called_once()
                self.assertEqual(dlg.vat_mode.currentData(), old_mode)
                self.assertEqual(row["vat_override"], (500, True))
                self.assertTrue(dlg._vat_kwargs()["freight_taxable"])
                self.assertEqual(dlg._total_lbl.text(), total)
        self.assertEqual(self.invoices(), 0)

        with patch("morv.ui.purchases_page.ask", return_value=True) as confirm:
            dlg.vat_mode.setCurrentIndex(dlg.vat_mode.findData("unknown"))
        confirm.assert_called_once()
        self.assertEqual(dlg.vat_mode.currentData(), "unknown")
        self.assertNotIn("vat_override", row)
        self.assertFalse(dlg._vat_freight)
        self.assertEqual(dlg._total_lbl.text(), "—")
        self.assertEqual(self.invoices(), 0)

    def test_purchase_vat_mode_switch_only_confirms_when_discarding_overrides(self):
        from unittest.mock import patch

        self._configure_supplier_vat("registered", deductible=True)
        dlg = self.dialog()
        row = self.add_row(dlg, self.battery, 1, "1000")
        with patch("morv.ui.purchases_page.ask") as confirm:
            dlg.vat_mode.setCurrentIndex(dlg.vat_mode.findData("none"))
            dlg.vat_mode.setCurrentIndex(dlg.vat_mode.findData("inclusive"))
            self.assertEqual(dlg.vat_mode.currentData(), "inclusive")
            dlg._edit_vat_details()
            panel = dlg._vat_details
            panel.editors[0][1].setText("5")
            panel.apply_btn.click()
            dlg.vat_mode.setCurrentIndex(dlg.vat_mode.findData("exclusive"))
            self.assertEqual(dlg.vat_mode.currentData(), "exclusive")
            self.assertEqual(row["vat_override"], (500, True))
        confirm.assert_not_called()

    def test_supplier_folded_details_restore_compact_height(self):
        """A supplier opened expanded must shrink to the same size as a fresh folded form."""
        from PySide6.QtTest import QTest
        from morv.infra import suppliers
        from morv.ui import theme
        from morv.ui.suppliers_page import SupplierDialog

        old = (self.app.palette(), self.app.styleSheet(), self.app.font(), self.app.layoutDirection())
        self.addCleanup(self.app.setPalette, old[0])
        self.addCleanup(self.app.setStyleSheet, old[1])
        self.addCleanup(self.app.setFont, old[2])
        self.addCleanup(self.app.setLayoutDirection, old[3])
        theme.apply(self.app, False)
        supplier = suppliers.get(self.con, self.sup)
        supplier.vat_status = "registered"

        def settle():
            self.app.processEvents()
            QTest.qWait(100)
            self.app.processEvents()

        def measure(dlg):
            return dict(height=dlg.height(), width=dlg.width(),
                        minimum_scroll=dlg.scroll.minimumHeight(),
                        body_hint=dlg.scroll.widget().sizeHint().height(),
                        viewport=dlg.scroll.viewport().height(),
                        gaps=tuple(b.geometry().top() - a.geometry().bottom() - 1
                                   for a, b in ((dlg.name, dlg.mobile), (dlg.mobile, dlg.address),
                                                (dlg.address, dlg.notes))),
                        footer_visible=dlg.footer.isVisibleTo(dlg))

        compact = self.destroy_on_cleanup(SupplierDialog(self.session, supplier))
        compact.more.setChecked(False)
        compact.show()
        settle()
        baseline = measure(compact)
        compact.hide()

        dlg = self.destroy_on_cleanup(SupplierDialog(self.session, supplier))
        self.assertTrue(dlg.more.isChecked())
        dlg.show()
        settle()
        expanded = measure(dlg)
        self.assertGreater(expanded["body_hint"], baseline["body_hint"], (baseline, expanded))
        self.assertGreater(expanded["height"], baseline["height"], (baseline, expanded))
        for _ in range(2):
            dlg.more.setChecked(False)
            settle()
            folded = measure(dlg)
            self.assertTrue(dlg.more_box.isHidden())
            self.assertTrue(folded["footer_visible"])
            self.assertEqual(folded["width"], baseline["width"])
            self.assertEqual(folded["minimum_scroll"], baseline["minimum_scroll"])
            self.assertLessEqual(abs(folded["viewport"] - baseline["viewport"]), 4,
                                 f"SUPPLIER_FOLD_VIEWPORT baseline={baseline} folded={folded}")
            self.assertLessEqual(abs(folded["height"] - baseline["height"]), 4,
                                 f"SUPPLIER_FOLD_HEIGHT baseline={baseline} expanded={expanded} folded={folded}")
            self.assertTrue(all(abs(x - y) <= 4 for x, y in zip(folded["gaps"], baseline["gaps"], strict=True)),
                            f"SUPPLIER_FOLD_GAPS baseline={baseline} folded={folded}")
            dlg.more.setChecked(True)
            settle()
            reopened = measure(dlg)
            self.assertLessEqual(abs(reopened["height"] - expanded["height"]), 4,
                                 f"SUPPLIER_REOPEN_HEIGHT expanded={expanded} reopened={reopened}")
            self.assertTrue(reopened["footer_visible"])

    def test_supplier_vat_fields_match_central_form(self):
        from PySide6.QtCore import Qt
        from PySide6.QtWidgets import QLabel
        from morv.ui.widgets import Field
        from morv.infra import suppliers
        from morv.ui import theme
        from morv.ui.suppliers_page import SupplierDialog
        from tests.test_ui_invoice_summary_polish import contrast

        old = (self.app.palette(), self.app.styleSheet(), self.app.font(), self.app.layoutDirection())
        self.addCleanup(self.app.setPalette, old[0])
        self.addCleanup(self.app.setStyleSheet, old[1])
        self.addCleanup(self.app.setFont, old[2])
        self.addCleanup(self.app.setLayoutDirection, old[3])
        theme.apply(self.app, False)
        dlg = self.destroy_on_cleanup(SupplierDialog(self.session, suppliers.get(self.con, self.sup)))
        dlg.more.setChecked(True)
        dlg.show()
        self.app.processEvents()
        layout = dlg.more_box.layout()
        vat = dlg.vat_fields
        old_label = dlg.tax.parentWidget().findChild(QLabel, "fieldLabel")
        status_label = vat.status.parentWidget().findChild(QLabel, "fieldLabel")
        price_label = vat.prices.parentWidget().findChild(QLabel, "fieldLabel")
        self.assertEqual(status_label.text(), "القيمة المضافة")
        self.assertEqual(price_label.text(), "أساس السعر")
        self.assertTrue(vat.prices.parentWidget().isHidden())
        self.assertTrue(not price_label.isVisibleTo(dlg))
        vat.status.setCurrentIndex(vat.status.findData("registered"))
        self.app.processEvents()
        layout.activate()
        self.assertFalse(vat.prices.parentWidget().isHidden())
        self.assertFalse(not price_label.isVisibleTo(dlg))
        self.assertEqual(dlg.layoutDirection(), Qt.LayoutDirection.RightToLeft)
        for label, editor in ((status_label, vat.status), (price_label, vat.prices)):
            self.assertEqual(label.objectName(), old_label.objectName())
            self.assertEqual(label.font(), old_label.font())
            self.assertIsInstance(editor.parentWidget(), Field)
            self.assertLess(label.geometry().bottom(), editor.geometry().top())
            self.assertLessEqual(editor.width(), editor.parentWidget().width())
            self.assertEqual(label.palette().color(label.foregroundRole()),
                             old_label.palette().color(old_label.foregroundRole()))
            image = label.grab().toImage()
            bg = image.pixelColor(0, 0)
            self.assertGreaterEqual(contrast(label.palette().color(label.foregroundRole()), bg), 4.5)
        self.assertEqual(vat.prices.itemText(0), "غير شامل الضريبة")
        self.assertEqual(vat.prices.itemText(1), "شامل الضريبة")
        vat.status.setCurrentIndex(vat.status.findData("unregistered"))
        self.assertTrue(vat.prices.parentWidget().isHidden())
        self.assertTrue(not price_label.isVisibleTo(dlg))

    def test_full_and_quick_supplier_vat_defaults_are_saved(self):
        from morv.infra import suppliers
        from morv.ui.party_search import _NewSupplierDialog
        from morv.ui.suppliers_page import SupplierDialog

        full = self.destroy_on_cleanup(SupplierDialog(self.session, suppliers.get(self.con, self.sup)))
        full.vat_fields.status.setCurrentIndex(full.vat_fields.status.findData("registered"))
        full.vat_fields.prices.setCurrentIndex(full.vat_fields.prices.findData(True))
        full.vat_fields.deduction.setCurrentIndex(full.vat_fields.deduction.findData(False))
        full.save()
        self.assertIsNotNone(full.saved)
        self.assertEqual(suppliers.get(self.con, self.sup).vat_mode, "inclusive")
        self.assertIs(suppliers.get(self.con, self.sup).vat_deductible, False)
        quick = self.destroy_on_cleanup(_NewSupplierDialog("مورد سريع", "01000000002", self.session))
        quick.vat_fields.status.setCurrentIndex(quick.vat_fields.status.findData("registered"))
        self.assertIs(quick.vat_fields.prices.currentData(), True)
        quick.vat_fields.deduction.setCurrentIndex(quick.vat_fields.deduction.findData(True))
        quick.save()
        self.assertIsNotNone(quick.created)
        self.assertEqual(quick.created.vat_mode, "inclusive")
        self.assertIs(quick.created.vat_deductible, True)

    def test_discount_shipping_and_payment_enabled_tax_still_disabled(self):
        from morv.infra import treasury_view

        dlg = self.dialog()
        for enabled in (dlg.disc_edit, dlg.ship, dlg.freight_basis, dlg.paid, dlg.pay_method):
            self.assertTrue(enabled.isEnabled())
        self.assertFalse(dlg.tax.isEnabled())
        names = treasury_view.account_names(self.con, treasury_view.ACCOUNTS)
        self.assertEqual([dlg.pay_method.itemData(i) for i in range(dlg.pay_method.count())],
                         list(treasury_view.ACCOUNTS))
        self.assertEqual([dlg.pay_method.itemText(i) for i in range(dlg.pay_method.count())],
                         [names[code] for code in treasury_view.ACCOUNTS])

    def test_payment_fields_stay_locked_without_the_treasury_permission(self):
        from morv.infra import users
        from morv.ui.session import Session

        def session_with(username, *permissions):
            user = users.create_user(self.con, self.admin, username, username, "Buyer12345", "cashier")
            for permission in permissions:
                users.set_permission(self.con, self.admin, user.id, permission, True)
            return Session(self.con, user)

        locked = self.dialog(session_with("buyer1", "purchases.post"))
        for widget in (locked.paid, locked.pay_method):
            self.assertFalse(widget.isEnabled())
            self.assertIn("الخزينة", widget.toolTip())
        self.add_row(locked, self.battery, 2, "100")
        self.assertFalse(locked.total_box.isEnabled())
        locked.total_box.click()
        self.assertEqual(locked._paid_amount(), 0)
        open_form = self.dialog(session_with("buyer2", "purchases.post", "treasury.manage"))
        self.assertTrue(open_form.paid.isEnabled() and open_form.pay_method.isEnabled())

    def test_remaining_label_follows_the_paid_amount(self):
        dlg = self.dialog()
        self.add_row(dlg, self.battery, 2, "100")
        for text, parts in (("", ("يُضاف بالكامل لرصيد المورد", "200.00")), ("50", ("المتبقي لرصيد المورد", "150.00")),
                            ("200", ("مدفوعة بالكامل", "0.00")), ("300", ("يتجاوز إجمالي الفاتورة",)),
                            ("abc", ("المدفوع الآن غير صحيح",))):
            with self.subTest(paid=text):
                dlg.paid.setText(text)
                for part in parts:
                    self.assertIn(part, dlg._rem_lbl.text())

    def test_click_total_fills_exact_payment_and_keeps_account_without_posting(self):
        from PySide6.QtCore import Qt
        from PySide6.QtTest import QSignalSpy, QTest
        dlg = self.dialog()
        self.assertFalse(dlg.total_box.isEnabled())
        self.add_row(dlg, self.battery, 5, "1800")
        dlg.disc_edit.setText("100")
        dlg.ship.setText("10")
        dlg.pay_method.setCurrentIndex(dlg.pay_method.findData("1130"))
        dlg.paid.setText("3000")
        dlg.stack.resize(1366, 768)
        dlg.stack.show()
        self.app.processEvents()
        QTest.qWait(150)
        self.app.processEvents()
        before = self.con.total_changes
        point = dlg._total_lbl.geometry().center()
        self.assertTrue(dlg.total_box.isVisible())
        self.assertIs(dlg._total_lbl.parentWidget(), dlg.total_box)
        self.assertTrue(dlg.total_box.rect().contains(point))
        self.assertTrue(dlg.total_box.isEnabled())
        spy = QSignalSpy(dlg.total_box.clicked)
        QTest.mouseClick(dlg.total_box, Qt.MouseButton.LeftButton, pos=point)
        self.assertEqual(spy.count(), 1)
        self.assertEqual(dlg._paid_amount(), 891000)
        self.assertIn("مدفوعة بالكامل", dlg._rem_lbl.text())
        self.assertEqual(dlg.pay_method.currentData(), "1130")
        dlg.paid.clear()
        self.assertIn("8,910.00", dlg._rem_lbl.text())
        dlg.paid.setText("3000")
        self.assertIn("5,910.00", dlg._rem_lbl.text())
        self.assertEqual(self.con.total_changes, before)
        self.assertEqual((self.invoices(), self.movements()), (0, []))

    def test_click_total_uses_current_vat_total_and_refuses_invalid_preview(self):
        self._configure_supplier_vat("registered")
        dlg = self.dialog()
        row = self.add_row(dlg, self.battery, 1, "5000")
        self._confirm_vat(dlg)
        dlg.total_box.click()
        self.assertEqual(dlg._paid_amount(), 570000)
        row["cost_edit"].setText("abc")
        self.assertFalse(dlg.total_box.isEnabled())
        dlg.total_box.click()
        self.assertEqual(dlg._paid_amount(), 570000)
        row["cost_edit"].setText("6000")
        self.assertTrue(dlg.total_box.isEnabled())
        dlg.total_box.click()
        self.assertEqual(dlg._paid_amount(), 684000)
        self.assertEqual(self.invoices(), 0)

    def test_exact_payment_posts_full_invoice_without_supplier_balance(self):
        from morv.infra import treasury
        self.fund("1130")
        dlg = self.payment_dialog("0")
        dlg.total_box.click()
        self.assertEqual(dlg._paid_amount(), 20000)
        dlg.post()
        self.assertIsNotNone(dlg.posted)
        self.assertEqual(dlg.posted.total, 20000)
        self.assertEqual(treasury.supplier_owed(self.con, self.sup), 0)
        self.assertEqual(len(self.movements()), 1)
        self.assertEqual(self.movements()[0][1], 20000)

    def fund(self, account, amount=1_000_000):
        from morv.infra import treasury

        partner = treasury.add_partner(self.con, self.admin, "شريك وهمي")
        treasury.post_movement(self.con, self.admin, request_key=f"ui-fund-{account}", kind="partner_capital",
                               amount=amount, memo="تمويل اختبار", money_account=account, partner_id=partner.id)

    def payment_dialog(self, paid, account="1130"):
        dlg = self.dialog()
        self.add_row(dlg, self.battery, 2, "100")
        dlg.inv_no.setText("S-1")
        dlg.pay_method.setCurrentIndex(dlg.pay_method.findData(account))
        dlg.paid.setText(paid)
        return dlg

    def movements(self):
        return self.con.execute("SELECT kind, amount, credit_account, supplier_id, reference "
                                "FROM treasury_movements WHERE kind='supplier_payment'").fetchall()

    def test_paid_now_posts_the_invoice_and_the_supplier_payment_together(self):
        from morv.infra import treasury

        self.fund("1130")
        dlg = self.payment_dialog("50")
        dlg.post()
        self.assertIsNotNone(dlg.posted)
        number = self.con.execute("SELECT number FROM purchase_invoices WHERE id=?", (dlg.posted.id,)).fetchone()[0]
        self.assertEqual(self.movements(), [("supplier_payment", 5000, "1130", self.sup, number)])
        self.assertEqual(treasury.supplier_owed(self.con, self.sup), 15000)

    def test_paid_above_the_total_or_invalid_text_posts_nothing(self):
        self.fund("1130")
        for paid, expected in (("300", "لا يتجاوز"), ("abc", "المدفوع الآن")):
            with self.subTest(paid=paid):
                dlg = self.payment_dialog(paid)
                dlg.post()
                self.assertIsNone(dlg.posted)
                self.assertIn(expected, refusal_text(dlg, self.shown))
                self.assertEqual((self.invoices(), self.movements()), (0, []))

    def test_purchase_funding_selector_posts_invoice_and_both_movements(self):
        from unittest import mock
        from PySide6.QtWidgets import QDialog
        from morv.infra import ledger, treasury
        partner = treasury.add_partner(self.con, self.admin, "ممول الاختبار")
        dlg = self.payment_dialog("50")

        def select(dialog):
            dialog.source.setCurrentIndex(1)
            dialog.actual.setChecked(True)
            dialog.confirm_btn.click()
            return QDialog.DialogCode.Accepted

        with mock.patch("morv.ui.guidance_dialog.show_guidance", return_value=True), \
                mock.patch("morv.ui.funding_dialog.FundingDialog.exec", autospec=True, side_effect=select):
            dlg.post()
        self.assertIsNotNone(dlg.posted)
        self.assertEqual((self.invoices(), len(self.movements())), (1, 1))
        self.assertEqual(self.con.execute("SELECT count(*) FROM treasury_movements").fetchone()[0], 2)
        self.assertEqual(ledger.account_balance(self.con, "1130"), 0)
        self.assertEqual(treasury.partner_balance(self.con, partner.id), 5000)
        self.assertEqual(ledger.unbalanced_entries(self.con), [])

    def test_unfunded_account_refuses_and_only_actual_funding_allows_posting(self):
        from unittest import mock

        dlg = self.payment_dialog("50")
        with mock.patch("morv.ui.purchases_page.ask", return_value=False) as asked:
            dlg.post()
        asked.assert_not_called()
        self.assertEqual(len(self.shown), 1)
        detail = self.shown[0]
        self.assertEqual((detail.kind, detail.proceed_label), ("error", ""))
        self.assertEqual([f.value for f in detail.facts], ["0.00 ج.م", "50.00 ج.م", "50.00 ج.م"])
        self.assertEqual((dlg.posted, self.invoices(), self.movements()), (None, 0, []))
        self.assertTrue(dlg.post_btn.isEnabled())
        with mock.patch("morv.ui.purchases_page.ask", return_value=True) as asked:
            dlg.post()
        asked.assert_not_called()
        self.assertEqual((dlg.posted, self.invoices(), self.movements()), (None, 0, []))
        self.fund("1130", 5000)
        dlg.post()
        self.assertIsNotNone(dlg.posted)
        self.assertEqual((self.invoices(), len(self.movements())), (1, 1))
        from morv.infra import ledger
        self.assertEqual(ledger.account_balance(self.con, "1130"), 0)
        self.assertEqual(ledger.unbalanced_entries(self.con), [])

    def test_disabled_tax_field_never_affects_the_shown_or_posted_total(self):
        dlg = self.dialog()
        self.add_row(dlg, self.battery, 2, "100")
        # Force a value into the field that remains disabled (as a stray future edit
        # might) to prove the summary and the posted total ignore it completely.
        dlg.tax.setText("20")
        dlg._refresh_summary()
        self.assertIn("200.00", dlg._total_lbl.text())
        self.assertIn("200.00", dlg._rem_lbl.text())
        dlg.inv_no.setText("S-1")
        dlg.post()
        self.assertIsNotNone(dlg.posted)
        self.assertEqual(dlg.posted.total, 20000)
        stored_total = self.con.execute(
            "SELECT total FROM purchase_invoices WHERE id=?", (dlg.posted.id,)).fetchone()[0]
        self.assertEqual(stored_total, 20000)
        inv_debit = self.con.execute(
            "SELECT sum(debit) FROM journal_lines jl JOIN journal_entries je ON je.id = jl.entry_id "
            "WHERE je.source_type='purchase_invoice' AND je.source_id=? AND jl.account_code='1410'",
            (dlg.posted.id,)).fetchone()[0]
        sup_credit = self.con.execute(
            "SELECT sum(credit) FROM journal_lines jl JOIN journal_entries je ON je.id = jl.entry_id "
            "WHERE je.source_type='purchase_invoice' AND je.source_id=? AND jl.account_code='2110'",
            (dlg.posted.id,)).fetchone()[0]
        self.assertEqual(inv_debit, 20000)
        self.assertEqual(sup_credit, 20000)

    def test_summary_order_and_conditional_freight_basis(self):
        from PySide6.QtWidgets import QLabel

        self._configure_supplier_vat("unregistered")
        dlg = self.dialog()
        card_layout = dlg.tax_row.parentWidget().layout()
        body = card_layout.itemAt(1).layout()
        fields = [body.itemAt(i).widget() for i in range(5)]
        labels = [w.findChild(QLabel, "fieldLabel").text() for w in fields]
        self.assertEqual(labels, ["إجمالي الأصناف", "الضريبة", "الخصم",
                                  "نقل وتحميل", "توزيع الشحن"])
        self.assertIs(fields[-1], dlg.freight_basis_field)
        self.assertTrue(dlg.freight_basis_field.isHidden())
        for value in ("0", "0.00", "", "٠", "-1", "invalid"):
            dlg.ship.setText(value)
            self.assertTrue(dlg.freight_basis_field.isHidden(), value)
        for value in ("0.01", "100", "١٠٠", "1,234.50"):
            dlg.ship.setText(value)
            self.assertFalse(dlg.freight_basis_field.isHidden(), value)
        dlg.ship.clear()
        self.assertTrue(dlg.freight_basis_field.isHidden())

    def test_zero_freight_ignores_hidden_manual_shares_in_preview_and_post(self):
        self._configure_supplier_vat("unregistered")
        dlg = self.dialog()
        a = self.add_row(dlg, self.battery, 1, "1000")
        b = self.add_row(dlg, self.battery, 1, "1000")
        self.assertTrue(dlg._line_table.headers[6].isHidden())
        self.assertTrue(a["freight_row"].isHidden())
        self.assertTrue(b["freight_row"].isHidden())
        dlg.ship.setText("100")
        dlg.freight_basis.setCurrentIndex(dlg.freight_basis.findData("manual"))
        a["freight_edit"].setText("40")
        b["freight_edit"].setText("60")
        self.assertFalse(dlg.freight_basis_field.isHidden())
        self.assertIn("2,100.00", dlg._total_lbl.text())
        for zero in ("0.00", ""):
            dlg.ship.setText(zero)
            self.assertTrue(dlg.freight_basis_field.isHidden())
            self.assertEqual(dlg._freight_basis(), "qty")
            self.assertIn("2,000.00", dlg._total_lbl.text())
            self.assertTrue(dlg._line_table.headers[6].isHidden())
            for row in (a, b):
                self.assertTrue(row["freight_row"].isHidden())
                self.assertTrue(row["widget"]._invoice_freight_label.isHidden())
                self.assertTrue(row["freight_edit"].isHidden())
                self.assertFalse(row["freight_value"].isHidden())
                self.assertIn("0.00", row["freight_value"].text())
                self.assertIn("1,000.00", row["total_lbl"].text())
        dlg.ship.setText("100")
        self.assertEqual(dlg._freight_basis(), "manual")
        self.assertEqual([row["freight_edit"].text() for row in (a, b)], ["40", "60"])
        for width, compact in ((600, True), (1800, False)):
            dlg._line_table.set_discount_budget(width)
            self.assertEqual(dlg._line_table.compact_freight, compact)
            self.assertEqual(dlg._line_table.headers[6].isHidden(), compact)
            for row in (a, b):
                self.assertFalse(row["freight_row"].isHidden())
                self.assertEqual(row["widget"]._invoice_freight_label.isHidden(), not compact)
        self.assertIn("2,100.00", dlg._total_lbl.text())
        dlg.ship.setText("0")
        dlg.post()
        self.assertIsNotNone(dlg.posted)
        self.assertEqual(dlg.posted.total, 200000)
        stored = self.con.execute(
            "SELECT freight_amount, freight_basis FROM purchase_invoices WHERE id=?",
            (dlg.posted.id,)).fetchone()
        self.assertEqual(tuple(stored), (0, "qty"))
        shares = self.con.execute(
            "SELECT freight_share FROM purchase_lines WHERE invoice_id=? ORDER BY line_no",
            (dlg.posted.id,)).fetchall()
        self.assertEqual([row[0] for row in shares], [0, 0])

    def test_discount_and_freight_flow_through_the_form_to_the_engine(self):
        # End-to-end UI wiring: a discount and shipping entered in the form reach
        # purchasing.post_invoice and land in net_total, not just the engine tests.
        dlg = self.dialog()
        self.add_row(dlg, self.battery, 2, "100", "")
        dlg.disc_edit.setText("50")          # 5000 piasters off the 20000 gross
        dlg.ship.setText("30")               # 3000 piasters freight, default qty basis
        dlg.inv_no.setText("S-1")
        dlg.post()
        self.assertIsNotNone(dlg.posted)
        self.assertEqual(dlg.posted.total, 18000)      # 20000 - 5000 + 3000
        net = self.con.execute(
            "SELECT net_total FROM purchase_lines WHERE invoice_id=?", (dlg.posted.id,)).fetchone()[0]
        self.assertEqual(net, 18000)
        freight, discount = self.con.execute(
            "SELECT freight_amount, invoice_discount FROM purchase_invoices WHERE id=?",
            (dlg.posted.id,)).fetchone()
        self.assertEqual((freight, discount), (3000, 5000))

    def test_per_line_allocation_preview_matches_posting_in_all_freight_modes(self):
        from PySide6.QtWidgets import QLabel

        from morv.core.money import fmt
        from morv.infra import inventory

        dlg = self.dialog()
        self.add_row(dlg, self.battery, 2, "100", "")
        self.add_row(dlg, self.tire, 1, "200", "2324")
        a, b = dlg._rows
        a["disc_edit"].setText("50")
        dlg.disc_edit.setText("35")
        dlg.ship.setText("30")
        # After line discount: 150 and 200; invoice discount: 15 and 20.
        for basis, shares, totals in (
            ("qty", (2000, 1000), (15500, 19000)),
            ("value", (1286, 1714), (14786, 19714)),
            ("manual", (1000, 2000), (14500, 20000)),
        ):
            dlg.freight_basis.setCurrentIndex(dlg.freight_basis.findData(basis))
            if basis == "manual":
                a["freight_edit"].setText("10")
                b["freight_edit"].setText("20")
            for row, share, total in zip((a, b), shares, totals, strict=True):
                self.assertIn(fmt(share), row["freight_value"].text())
                self.assertIn(fmt(total), row["total_lbl"].text())
                tooltip = row["total_lbl"].toolTip()
                self.assertIn("حصة خصم الفاتورة", tooltip)
                self.assertIn("حصة الشحن", tooltip)
                self.assertIn(fmt(share), tooltip)
                self.assertIn("متوسط تكلفة الوحدة", tooltip)
                self.assertFalse(any("متوسط تكلفة الوحدة" in label.text()
                                     for label in row["widget"].findChildren(QLabel)))
            self.assertIn("345.00", dlg._total_lbl.text())
        self.assertFalse(any("الضريبة غير مفعّلة بعد" in label.text()
                             for label in dlg.findChildren(QLabel)))
        b["freight_edit"].setText("19")
        self.assertEqual(dlg._total_lbl.text(), "—")
        self.assertEqual(a["total_lbl"].toolTip(), "")
        self.assertEqual(a["total_lbl"].text(), "—")
        b["freight_edit"].setText("20")
        self.assertIn("345.00", dlg._total_lbl.text())
        dlg.inv_no.setText("PREVIEW-1")
        dlg.post()
        self.assertIsNotNone(dlg.posted)
        self.assertEqual(dlg.posted.total, 34500)
        rows = self.con.execute(
            "SELECT line_discount, invoice_share, freight_share, net_total FROM purchase_lines "
            "WHERE invoice_id=? ORDER BY line_no", (dlg.posted.id,)).fetchall()
        self.assertEqual(rows, [(5000, 1500, 1000, 14500), (0, 2000, 2000, 20000)])
        self.assertEqual(inventory.reconcile(self.con), [])

    def test_shell_uses_real_purchases_page(self):
        from morv.ui.purchases_page import PurchasesPage
        from morv.ui.shell import MainWindow
        w = self.destroy_on_cleanup(MainWindow(self.session, self.app))
        w.health_timer.stop()
        # Page is built on first navigation (lazy).
        w.go_key("purchases")
        self.assertIsInstance(w.pages["purchases"], PurchasesPage)
        self.assertEqual(w.title.text(), "المشتريات")


if __name__ == "__main__":
    unittest.main()
