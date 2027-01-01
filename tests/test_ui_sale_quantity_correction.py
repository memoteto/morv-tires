"""Sale quantity correction UI: the action shows for managers with a linkable shortage, and the dialog posts."""
from unittest import mock

from PySide6.QtWidgets import QDialog

from morv.core.sales_rules import Payment
from morv.infra import purchasing, quantity_corrections, sale_view, sales, stock_adjustments, users
from morv.infra.sales import SaleLineIn
from morv.infra.stock_adjustments import AdjustLine
from tests.qt_app import own_widget, require_qt
from tests.test_ui_pos_customer_lookup import PosFixture


@require_qt()
class SaleQuantityCorrectionUiTest(PosFixture):
    def test_review_fold_preserves_link_and_day_without_another_issue(self):
        from morv.ui.sale_quantity_correction_dialog import SaleQuantityCorrectionDialog
        self.shortage()
        dlg = own_widget(self, SaleQuantityCorrectionDialog(self.session, sale_view.get_sale(self.con, self.sale.id)))
        dlg.advanced.setChecked(True)
        dlg.adjustment.setCurrentIndex(1)
        dlg.posting.setText("2026-11-12")
        dlg.advanced.setChecked(False)
        self.assertTrue(dlg.linked())
        self.assertEqual(dlg.posting.text(), "2026-11-12")
        self.assertFalse(dlg.qty.isEnabled())
        dlg.reason.setText("تسوية موجودة")
        dlg.confirm.setChecked(True)
        with mock.patch("morv.ui.sale_quantity_correction_dialog.ask", return_value=True) as ask:
            dlg.save()
        self.assertIn("دون حركة مخزون", ask.call_args.args[2])
        self.assertEqual(self.con.execute("SELECT path, posting_date FROM quantity_corrections").fetchone(),
                         ("adjustment_link", "2026-11-12"))
        self.assertEqual(self.con.execute("SELECT count(*) FROM stock_issues").fetchone()[0], 1)

    def test_review_recover_from_a_short_dot_lot(self):
        from morv.ui.sale_quantity_correction_dialog import SaleQuantityCorrectionDialog
        sup = self.con.execute("SELECT id FROM suppliers").fetchone()[0]
        purchasing.post_invoice(self.con, self.session.user, request_key="ui-extra-lot", supplier_id=sup,
                                supplier_invoice_no="S-2", invoice_date="2026-11-01",
                                lines=[purchasing.PurchaseLine(self.item, 1, 110000, "2124")])
        lot = self.con.execute("SELECT id FROM stock_lots WHERE dot='2124'").fetchone()[0]
        dlg = own_widget(self, SaleQuantityCorrectionDialog(self.session, sale_view.get_sale(self.con, self.sale.id)))
        dlg.advanced.setChecked(True)
        dlg.qty.setValue(3)
        with mock.patch("morv.ui.sale_quantity_correction_dialog.dot_pick_dialog.pick_lot",
                        side_effect=[(lot, "اختيار دفعة"), (None, None)]):
            dlg._pick_dot()
            self.assertFalse(dlg.save_btn.isEnabled())
            self.assertFalse(dlg.dot_widget.isHidden())
            dlg._pick_dot()
        self.assertTrue(dlg.save_btn.isEnabled())
        dlg.posting.setText("2026-11-13")
        dlg.qty.setValue(2)
        self.assertEqual(dlg.posting.text(), "2026-11-13")

    def setUp(self):
        super().setUp()
        con, admin = self.con, self.session.user
        con.execute("INSERT INTO suppliers (name, name_norm, mobile) VALUES ('مورد وهمي','مورد وهمي','01000000001')")
        sup = con.execute("SELECT id FROM suppliers").fetchone()[0]
        self.item = con.execute(
            "INSERT INTO items (kind, code, name, name_norm, price_retail, price_wholesale, price_super) "
            "VALUES ('tire','TR-UI','TR-UI','tr-ui',100,100,100) RETURNING id").fetchone()[0]
        purchasing.post_invoice(con, admin, request_key="ui-buy-0001", supplier_id=sup, supplier_invoice_no="S-1",
                                invoice_date="2026-11-01", lines=[purchasing.PurchaseLine(self.item, 2, 100000, "2024")])
        self.sale = sales.post_sale(con, admin, request_key="ui-sale-0001", customer_id=None,
                                    lines=[SaleLineIn(self.item, 1, 300000)],
                                    payments=[Payment("cash", 300000, received=300000)], sale_date="2026-11-10")
        self.cashier = users.create_user(con, admin, "cash1", "كاشير", "Cash12345", "cashier")

    def shortage(self):
        stock_adjustments.post_adjustment(self.con, self.session.user, request_key="ui-adj-0001",
                                          adjust_date="2026-11-11", reason="جرد",
                                          lines=[AdjustLine(self.item, "loss", 1)])

    def actions(self, session):
        from tools.record_action_checks import record_actions
        from morv.ui.sales_page import SalesPage
        page = own_widget(self, SalesPage(session))
        page.show()
        page.show_preview_id(self.sale.id)
        return set(record_actions(page))

    def test_action_appears_for_a_manager_without_needing_a_prior_adjustment(self):
        from morv.ui.session import Session
        self.assertIn("تصحيح كمية بيع", self.actions(self.session))   # no stock-count shortage needed first
        users.set_permission(self.con, self.session.user, self.cashier.id, "sales.correct_quantity", True)
        self.assertNotIn("تصحيح كمية بيع", self.actions(Session(self.con, self.cashier)))

    def test_dialog_defaults_to_a_direct_correction_with_no_change_until_the_quantity_is_edited(self):
        from morv.ui.sale_quantity_correction_dialog import SaleQuantityCorrectionDialog
        dlg = own_widget(self, SaleQuantityCorrectionDialog(self.session, sale_view.get_sale(self.con, self.sale.id)))
        dlg.show()
        self.assertEqual(dlg.qty.value(), 1)                        # prefilled with the current quantity
        self.assertFalse(dlg.save_btn.isEnabled())                  # no change yet, nothing to confirm
        dlg.qty.setValue(2)                                         # one more unit than currently sold
        self.assertTrue(dlg.save_btn.isEnabled())
        self.assertEqual(dlg.direction.findChild(type(dlg.reason)).text(), "زيادة")
        self.assertTrue(dlg.impact.findChild(type(dlg.reason)).text())
        self.assertIn("1410", dlg.entry.text())
        self.assertNotIn("1140", dlg.entry.text())
        dlg.save()
        self.assertEqual(self.con.execute("SELECT count(*) FROM quantity_corrections").fetchone()[0], 0)
        dlg.reason.setText("الكمية الفعلية إطاران")
        dlg.save()
        self.assertEqual(self.con.execute("SELECT count(*) FROM quantity_corrections").fetchone()[0], 0)
        dlg.confirm.setChecked(True)
        if not dlg.period_confirm.isHidden():
            dlg.period_confirm.setChecked(True)
        with mock.patch("morv.ui.sale_quantity_correction_dialog.ask", return_value=True):
            dlg.save()
        self.assertEqual(dlg.result(), QDialog.DialogCode.Accepted)
        self.assertEqual(self.con.execute("SELECT count(*) FROM quantity_corrections").fetchone()[0], 1)
        self.assertEqual(sale_view.get_sale(self.con, self.sale.id).lines[0].effective_qty, 2)
        self.assertTrue(quantity_corrections.available(self.con))

    def test_dot_pick_is_offered_only_for_a_direct_increase_and_posts_against_the_chosen_lot(self):
        from morv.ui.sale_quantity_correction_dialog import SaleQuantityCorrectionDialog
        sup = self.con.execute("SELECT id FROM suppliers").fetchone()[0]
        purchasing.post_invoice(self.con, self.session.user, request_key="ui-buy-0002", supplier_id=sup,
                                supplier_invoice_no="S-2", invoice_date="2026-11-01",
                                lines=[purchasing.PurchaseLine(self.item, 2, 110000, "2124")])
        newer_lot = self.con.execute("SELECT id FROM stock_lots WHERE item_id=? AND dot='2124'",
                                     (self.item,)).fetchone()[0]
        users.set_permission(self.con, self.session.user, self.session.user.id, "stock.pick_lot", True)
        dlg = own_widget(self, SaleQuantityCorrectionDialog(self.session, sale_view.get_sale(self.con, self.sale.id)))
        dlg.show()
        dlg.advanced.setChecked(True)
        self.assertFalse(dlg.dot_widget.isVisible())                # qty unchanged yet: no direction to pick for
        dlg.qty.setValue(2)                                         # now an increase
        self.assertTrue(dlg.dot_widget.isVisible())
        with mock.patch("morv.ui.sale_quantity_correction_dialog.dot_pick_dialog.pick_lot",
                        return_value=(newer_lot, "دفعة أقرب لتاريخ الانتهاء")):
            dlg._pick_dot()
        self.assertIn("2124", dlg.dot_label.text())
        dlg.reason.setText("الكمية الفعلية إطاران")
        dlg.confirm.setChecked(True)
        if not dlg.period_confirm.isHidden():
            dlg.period_confirm.setChecked(True)
        with mock.patch("morv.ui.sale_quantity_correction_dialog.ask", return_value=True):
            dlg.save()
        self.assertEqual(dlg.result(), QDialog.DialogCode.Accepted)
        move = self.con.execute("SELECT lot_id, picked_non_oldest FROM stock_movements WHERE kind='issue' "
                                "ORDER BY id DESC LIMIT 1").fetchone()
        self.assertEqual(move, (newer_lot, 1))

    def test_the_adjustment_link_is_offered_only_in_advanced_details_and_only_when_a_shortage_exists(self):
        from morv.ui.sale_quantity_correction_dialog import SaleQuantityCorrectionDialog
        dlg = own_widget(self, SaleQuantityCorrectionDialog(self.session, sale_view.get_sale(self.con, self.sale.id)))
        dlg.show()
        self.assertFalse(dlg.adjustment_row.isVisible())            # no shortage yet, so no link shown at all
        dlg.advanced.setChecked(True)
        self.assertFalse(dlg.adjustment_row.isVisible())            # still none to link to
        self.shortage()
        dlg.load_candidates()
        self.assertTrue(dlg.adjustment_row.isVisible())             # now offered, since advanced is open
        self.assertFalse(dlg.linked())                              # but not used unless the manager picks it
        dlg.adjustment.setCurrentIndex(1)                           # index 0 is the no-link placeholder
        self.assertTrue(dlg.linked())
        self.assertTrue(dlg.save_btn.isEnabled())
        dlg.confirm.setChecked(True)
        dlg.period_confirm.setChecked(True)
        dlg.reason.setText("الكمية الفعلية إطاران")
        with mock.patch("morv.ui.sale_quantity_correction_dialog.ask", return_value=True):
            dlg.save()
        self.assertEqual(sale_view.get_sale(self.con, self.sale.id).lines[0].effective_qty, 2)
        row = self.con.execute("SELECT path FROM quantity_corrections").fetchone()
        self.assertEqual(row[0], "adjustment_link")

    def test_the_confirmation_resets_when_the_quantity_changes(self):
        from morv.ui.sale_quantity_correction_dialog import SaleQuantityCorrectionDialog
        dlg = own_widget(self, SaleQuantityCorrectionDialog(self.session, sale_view.get_sale(self.con, self.sale.id)))
        dlg.show()
        dlg.qty.setValue(2)
        dlg.confirm.setChecked(True)
        dlg.refresh()
        self.assertFalse(dlg.confirm.isChecked())

    def test_a_stale_save_rereads_the_preview_and_clears_the_confirmation(self):
        from morv.ui.sale_quantity_correction_dialog import SaleQuantityCorrectionDialog
        dlg = own_widget(self, SaleQuantityCorrectionDialog(self.session, sale_view.get_sale(self.con, self.sale.id)))
        dlg.show()
        dlg.qty.setValue(2)
        dlg.reason.setText("الكمية الفعلية إطاران")
        dlg.confirm.setChecked(True)
        if not dlg.period_confirm.isHidden():
            dlg.period_confirm.setChecked(True)
        stale = type(dlg._preview)(**{**vars(dlg._preview), "amount": dlg._preview.amount + 1})
        dlg._preview = stale
        with mock.patch("morv.ui.sale_quantity_correction_dialog.ask", return_value=True):
            dlg.save()
        self.assertFalse(dlg.confirm.isChecked())
        self.assertTrue(dlg.save_btn.isEnabled())
        self.assertEqual(self.con.execute("SELECT count(*) FROM quantity_corrections").fetchone()[0], 0)

    def test_the_reversal_dialog_needs_its_own_confirmation_and_shows_the_remaining_quantity(self):
        from morv.ui.sale_quantity_correction_dialog import SaleQuantityReversalDialog
        self.shortage()
        quantity_corrections.post_correction(
            self.con, self.session.user, request_key="ui-sqc-00001", sale_line_id=self._line(), reason="سبب",
            adjustment_line_id=self.con.execute("SELECT id FROM stock_adjustment_lines").fetchone()[0],
            confirmed_same_sale=True, expected_amount=100000, expected_qty=1, expected_effective_before=1,
            posting_date="2026-12-30", period_effect_confirmed=True)
        dlg = own_widget(self, SaleQuantityReversalDialog(self.session, sale_view.get_sale(self.con, self.sale.id)))
        dlg.show()
        self.assertIn("1", dlg.remaining.text())
        dlg.reason.setText("ارتباط خاطئ")
        dlg.save()
        self.assertEqual(self.con.execute("SELECT count(*) FROM quantity_corrections").fetchone()[0], 1)
        dlg.confirm.setChecked(True)
        dlg.refresh()
        self.assertFalse(dlg.confirm.isChecked())
        dlg.confirm.setChecked(True)
        if not dlg.period_confirm.isHidden():                        # today may fall outside the fixture's month
            dlg.period_confirm.setChecked(True)
        with mock.patch("morv.ui.sale_quantity_correction_dialog.ask", return_value=True):
            dlg.save()
        self.assertEqual(self.con.execute("SELECT count(*) FROM quantity_corrections").fetchone()[0], 2)

    def test_a_period_effect_needs_its_own_confirmation_and_the_reversal_follows_the_remaining_quantity(self):
        from morv.ui.sale_quantity_correction_dialog import SaleQuantityCorrectionDialog, SaleQuantityReversalDialog
        dlg = own_widget(self, SaleQuantityCorrectionDialog(self.session, sale_view.get_sale(self.con, self.sale.id)))
        dlg.show()
        dlg.qty.setValue(2)                                         # the fixture sale is in November 2026
        self.assertTrue(dlg._preview.period_differs)
        self.assertFalse(dlg.period_confirm.isHidden())
        dlg.reason.setText("الكمية الفعلية إطاران")
        dlg.confirm.setChecked(True)
        with mock.patch("morv.ui.sale_quantity_correction_dialog.ask", return_value=True) as asked:
            dlg.save()
        asked.assert_not_called()
        self.assertEqual(self.con.execute("SELECT count(*) FROM quantity_corrections").fetchone()[0], 0)
        dlg.period_confirm.setChecked(True)
        with mock.patch("morv.ui.sale_quantity_correction_dialog.ask", return_value=True):
            dlg.save()
        self.assertEqual(self.con.execute("SELECT count(*) FROM quantity_corrections").fetchone()[0], 1)
        rev = own_widget(self, SaleQuantityReversalDialog(self.session, sale_view.get_sale(self.con, self.sale.id)))
        rev.show()
        self.assertIn("1", rev.confirm.text())                      # the confirmation names the remaining quantity
        self.assertLessEqual(rev.scroll.widget().minimumSizeHint().width(), rev.scroll.viewport().width())
        rev.confirm.setChecked(True)
        rev.period_confirm.setChecked(True)
        rev.posting.setText(rev.posting.text())
        rev.refresh(keep_day=True)
        self.assertFalse(rev.confirm.isChecked())
        self.assertFalse(rev.period_confirm.isChecked())

    def test_no_period_confirmation_is_clipped_sideways(self):
        from morv.ui.sale_quantity_correction_dialog import SaleQuantityCorrectionDialog
        dlg = own_widget(self, SaleQuantityCorrectionDialog(self.session, sale_view.get_sale(self.con, self.sale.id)))
        dlg.show()
        dlg.qty.setValue(2)
        self.assertFalse(dlg.period_confirm.isHidden())
        self.assertLessEqual(dlg.scroll.widget().minimumSizeHint().width(), dlg.scroll.viewport().width())
        self.assertNotIn("2026-11 و2026-11", dlg.period_confirm.text())

    def test_a_missing_confirmation_is_scrolled_into_view_and_a_failed_save_keeps_the_chosen_day(self):
        from morv.ui.sale_quantity_correction_dialog import SaleQuantityCorrectionDialog
        self.shortage()
        dlg = own_widget(self, SaleQuantityCorrectionDialog(self.session, sale_view.get_sale(self.con, self.sale.id)))
        dlg.show()
        day = dlg.posting.text()
        dlg.reason.setText("سبب")
        dlg.save()
        self.assertTrue(dlg.notice.isVisibleTo(dlg))
        self.assertEqual(dlg.posting.text(), day)

    def _line(self):
        return self.con.execute("SELECT id FROM sale_lines").fetchone()[0]

    def test_the_posting_day_is_asked_only_when_today_is_in_another_month(self):
        from datetime import date, timedelta
        from morv.ui import sale_quantity_correction_dialog as d
        from morv.ui.sale_quantity_correction_dialog import SaleQuantityCorrectionDialog
        self.assertFalse(d._needs_posting_day(date.today().isoformat()))
        self.assertTrue(d._needs_posting_day("2020-01-05"))
        this_month = date.today().isoformat()
        earlier = (date.today().replace(day=1) - timedelta(days=5)).isoformat()
        self.assertTrue(d._needs_posting_day(earlier, this_month))   # one document in an earlier month is enough
        self.assertTrue(d._needs_posting_day(this_month, earlier))
        self.assertFalse(d._needs_posting_day(this_month, this_month))
        dlg = own_widget(self, SaleQuantityCorrectionDialog(self.session, sale_view.get_sale(self.con, self.sale.id)))
        dlg.show()
        dlg.qty.setValue(2)                                         # the fixture sale is in November 2026
        self.assertEqual(dlg.posting_field.isVisible(), d._needs_posting_day("2026-11-10"))
        if dlg.posting_field.isVisible():
            self.assertEqual(dlg.posting_day(), date.today().isoformat())
            self.assertIn(date.today().isoformat(), dlg.entry.text())
        dlg.reason.setText("الكمية الفعلية إطاران")
        dlg.confirm.setChecked(True)
        dlg.period_confirm.setChecked(True)
        with mock.patch("morv.ui.sale_quantity_correction_dialog.ask", return_value=True):
            dlg.save()
        posted = self.con.execute("SELECT posting_date FROM quantity_corrections").fetchone()[0]
        self.assertEqual(posted, date.today().isoformat())

    def test_preview_shows_posting_date_and_active_status_not_reason_misread_as_reversed(self):
        # c[7] is the linked adjustment's own number (often None), c[8] is posting_date, c[10] is the
        # reversed flag; the preview table must read those columns, not c[7]/c[9] (reason, always truthy).
        from morv.ui.sales_page import SalesPage
        self.shortage()
        quantity_corrections.post_correction(
            self.con, self.session.user, request_key="ui-sqc-status-01", sale_line_id=self._line(), reason="سبب",
            adjustment_line_id=self.con.execute("SELECT id FROM stock_adjustment_lines").fetchone()[0],
            confirmed_same_sale=True, expected_amount=100000, expected_qty=1, expected_effective_before=1,
            posting_date="2026-12-30", period_effect_confirmed=True)
        page = own_widget(self, SalesPage(self.session))
        page.show()
        captured = {}
        original = page.summary_table

        def spy(headers, rows, **kw):
            if headers and headers[0] == "المستند":
                captured["rows"] = rows
            return original(headers, rows, **kw)

        with mock.patch.object(page, "summary_table", side_effect=spy):
            page.show_preview_id(self.sale.id)
        self.assertEqual(len(captured.get("rows", [])), 1)
        _doc, _line_no, _qty, date_shown, status = captured["rows"][0]
        self.assertIn("2026-12-30", date_shown)
        self.assertEqual(status, "فعّال")
