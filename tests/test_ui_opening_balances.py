"""Opening balances screen: approval is blocked until the preview balances; tab follows the live document."""
import os
import shutil
import tempfile
import unittest
from pathlib import Path

from tests.qt_app import get_app, require_qt


@require_qt()
class OpeningBalancesUiTest(unittest.TestCase):
    def setUp(self):
        from morv.infra import users
        from morv.infra.db.bootstrap import open_main_db
        from morv.ui.session import Session
        self.tmp = Path(tempfile.mkdtemp())
        os.environ["MORV_DATA_DIR"] = str(self.tmp)
        self.con = open_main_db(self.tmp / "morv_tires.db")
        self.addCleanup(shutil.rmtree, self.tmp, True)
        self.addCleanup(os.environ.pop, "MORV_DATA_DIR", None)
        self.addCleanup(self.con.close)
        self.admin = users.create_user(self.con, None, "admin", "المدير", "Admin12345", "manager")
        self.session = Session(self.con, self.admin)
        self.app = get_app()

    def dialog(self):
        from morv.ui.opening_dialogs import OpeningBalancesDialog
        from morv.ui.widgets import dispose
        dlg = OpeningBalancesDialog(self.session)
        self.addCleanup(dispose, dlg, self.app)
        return dlg

    def add(self, dlg, kind, amount="", retained=False):
        dlg.kind.setCurrentIndex(dlg.kind.findData(kind))
        dlg.amount.setText(amount)
        dlg.add_line()

    def test_unbalanced_preview_keeps_approval_disabled(self):
        dlg = self.dialog()
        dlg.kind.setCurrentIndex(dlg.kind.findData("account"))
        dlg.amount.setText("5000")
        dlg.add_line()
        dlg.review()
        self.assertFalse(dlg.post_btn.isEnabled())
        self.assertIn("غير متوازن", dlg.summary.text())

    def test_balanced_lines_enable_approval_and_post(self):
        dlg = self.dialog()
        self.add(dlg, "account", "5000")
        self.add(dlg, "retained", "5000")
        dlg.review()
        self.assertTrue(dlg.post_btn.isEnabled())
        dlg.save()
        self.assertIsNotNone(dlg.saved)

    def test_editing_lines_after_review_disables_approval_again(self):
        dlg = self.dialog()
        self.add(dlg, "account", "5000")
        self.add(dlg, "retained", "5000")
        dlg.review()
        dlg.remove_last()
        self.assertFalse(dlg.post_btn.isEnabled())

    def test_a_typed_line_that_was_not_added_stops_the_review_and_withdraws_the_approval(self):
        dlg = self.dialog()
        self.add(dlg, "account", "5000")
        self.add(dlg, "retained", "5000")
        dlg.review()
        self.assertTrue(dlg.post_btn.isEnabled())
        dlg.kind.setCurrentIndex(dlg.kind.findData("retained"))
        dlg.amount.setText("700")                       # typed, the add button never pressed
        dlg.review()
        self.assertFalse(dlg.post_btn.isEnabled(), "the earlier approval must not stand")
        self.assertIn("إضافة السطر", dlg.notice.text())
        self.assertEqual(len(dlg.lines), 2)
        dlg.add_line()
        dlg.review()
        self.assertEqual(len(dlg.lines), 3)

    def test_a_line_typed_after_the_review_is_never_posted_silently_dropped(self):
        from unittest import mock
        from morv.infra import opening_balances
        dlg = self.dialog()
        self.add(dlg, "account", "5000")
        self.add(dlg, "retained", "5000")
        dlg.review()
        self.assertTrue(dlg.post_btn.isEnabled())
        dlg.kind.setCurrentIndex(dlg.kind.findData("retained"))
        dlg.amount.setText("700")                       # typed after the review, the add button never pressed
        self.assertFalse(dlg.post_btn.isEnabled(), "any edit after the review withdraws the approval")
        with mock.patch.object(opening_balances, "post_opening") as post:
            dlg.previewed = True                        # even a stale approval must not get through
            dlg.save()
        post.assert_not_called()
        self.assertIsNone(dlg.saved)
        self.assertIn("إضافة السطر", dlg.notice.text())
        self.assertEqual(len(dlg.lines), 2)

    def test_editing_the_entry_after_a_review_withdraws_the_approval(self):
        dlg = self.dialog()
        self.add(dlg, "account", "5000")
        self.add(dlg, "retained", "5000")
        dlg.review()
        self.assertTrue(dlg.post_btn.isEnabled())
        dlg.amount.setText("5001")
        self.assertFalse(dlg.post_btn.isEnabled())
        self.assertFalse(dlg.previewed)

    def test_review_is_unaffected_when_the_form_shows_the_last_added_line_or_is_empty(self):
        dlg = self.dialog()
        self.add(dlg, "account", "5000")
        self.add(dlg, "retained", "5000")
        dlg.review()
        self.assertTrue(dlg.post_btn.isEnabled())
        dlg.remove_last()
        dlg.review()                                    # the removed line still sits in the form on purpose
        self.assertEqual(dlg.notice.text(), "")
        dlg.amount.setText("")
        dlg.review()
        self.assertEqual(dlg.notice.text(), "")

    def test_tab_shows_live_document_and_enables_reversal(self):
        from morv.ui.opening_dialogs import OpeningTab
        from morv.ui.widgets import dispose
        tab = OpeningTab(self.session)
        self.addCleanup(dispose, tab, self.app)
        self.assertTrue(tab.enter_btn.isEnabled())
        self.assertFalse(tab.reverse_btn.isEnabled())
        dlg = self.dialog()
        self.add(dlg, "account", "5000")
        self.add(dlg, "retained", "5000")
        dlg.review()
        dlg.save()
        tab.refresh()
        self.assertFalse(tab.enter_btn.isEnabled())
        self.assertTrue(tab.reverse_btn.isEnabled())

    def test_internal_opening_voucher_matches_posted_lines_and_refuses_after_reversal(self):
        from unittest.mock import patch
        from morv.infra import internal_documents, opening_balances, users
        from morv.ui.opening_dialogs import OpeningTab
        from morv.ui.widgets import dispose

        tab = OpeningTab(self.session)
        self.addCleanup(dispose, tab, self.app)
        self.assertTrue(tab.document_btn.isHidden())
        dlg = self.dialog()
        self.add(dlg, "account", "5000")
        self.add(dlg, "retained", "5000")
        dlg.review()
        dlg.save()
        tab.refresh()
        self.assertFalse(tab.document_btn.isHidden())
        before = tuple(self.con.iterdump())
        with patch("morv.ui.printing.open_reviewed_document") as opened:
            tab.document_btn.click()
            opened.assert_called_once()
            load = opened.call_args.args[2]
            table, _ = load()
            self.assertEqual(table.rows[-1][1][-2:], (500000, 500000))
            self.assertEqual(len(table.rows), 3)
            from morv.infra.email_documents import Ref
            self.assertEqual(opened.call_args.kwargs, {"email_ref": Ref("opening_internal", dlg.saved.id)})
        self.assertEqual(tuple(self.con.iterdump()), before)
        clerk = users.create_user(self.con, self.admin, "voucherclerk", "Clerk", "Clerk12345", "cashier")
        users.set_permission(self.con, self.admin, clerk.id, "opening.post", True)
        users.set_permission(self.con, self.admin, clerk.id, "items.cost_view", False)
        with self.assertRaises(ValueError):
            internal_documents.opening_voucher(self.con, clerk, dlg.saved.id)
        opening_balances.reverse_opening(self.con, self.admin, request_key="reverse-voucher-opening",
                                         opening_id=dlg.saved.id, reason="Correction")
        with self.assertRaises(ValueError):
            load()
        tab.refresh()
        self.assertTrue(tab.document_btn.isHidden())

    def test_fields_follow_all_seven_line_kinds(self):
        dlg = self.dialog()
        for kind in ("account", "customer", "supplier", "partner_capital",
                     "partner_current", "retained", "inventory"):
            with self.subTest(kind=kind):
                dlg.kind.setCurrentIndex(dlg.kind.findData(kind))
                self.assertEqual(dlg.amount.isVisibleTo(dlg), kind != "inventory")
                for widget in (dlg.qty, dlg.unit_cost, dlg.dot):
                    self.assertEqual(widget.isVisibleTo(dlg), kind == "inventory")
                self.assertEqual(dlg.target.isVisibleTo(dlg), kind != "retained")

    def test_draft_table_review_totals_and_invalidation(self):
        from morv.core.text import ltr
        from morv.core.money import fmt
        from morv.infra import ledger

        dlg = self.dialog()
        self.add(dlg, "account", "5000")
        self.assertEqual(dlg.line_model.rowCount(), 1)
        self.assertEqual(dlg.line_model.index(0, 3).data(), ltr(fmt(500000)))
        self.add(dlg, "retained", "5000")
        dlg.review()
        self.assertEqual(dlg.line_model.rowCount(), 2)
        self.assertEqual([label.text() for label in dlg.total_labels],
                         [ltr(fmt(x)) for x in (500000, 0, 500000, 0)])
        self.assertTrue(dlg.post_btn.isEnabled())
        self.assertEqual(ledger.account_balance(self.con, "1110"), 0)
        dlg.remove_last()
        self.assertEqual(dlg.line_model.rowCount(), 1)
        self.assertTrue(dlg.totals.isHidden())
        self.assertFalse(dlg.post_btn.isEnabled())

    def test_many_draft_lines_remain_available_for_review(self):
        dlg = self.dialog()
        dlg.kind.setCurrentIndex(dlg.kind.findData("customer"))
        for i in range(30):
            name = f"Test customer {i}"
            cid = self.con.execute(
                "INSERT INTO customers (name, name_norm, mobile) VALUES (?,?,?) RETURNING id",
                (name, name.lower(), f"0100000{i:04d}")).fetchone()[0]
            dlg._fill_targets()
            dlg.target.setCurrentIndex(dlg.target.findData(cid))
            dlg.amount.setText("100")
            dlg.add_line()
        self.add(dlg, "retained", "3000")
        dlg.review()
        self.assertEqual(dlg.line_model.rowCount(), 31)
        self.assertTrue(dlg.post_btn.isEnabled())
        self.assertEqual(dlg.lines[-1].amount, 300000)

    def test_reverse_dialog_requires_reason_and_restores_zero(self):
        from morv.infra import ledger, opening_balances
        from morv.ui.opening_dialogs import ReverseOpeningDialog
        from morv.ui.widgets import dispose

        dlg = self.dialog()
        self.add(dlg, "account", "5000")
        self.add(dlg, "retained", "5000")
        dlg.review()
        dlg.save()
        rev = ReverseOpeningDialog(self.session, dlg.saved.id)
        self.addCleanup(dispose, rev, self.app)
        rev.save()
        self.assertIsNone(rev.saved)
        self.assertIsNotNone(opening_balances.current(self.con))
        rev.reason.setText("Test correction")
        rev.save()
        self.assertIsNotNone(rev.saved)
        self.assertIsNone(opening_balances.current(self.con))
        self.assertEqual(ledger.account_balance(self.con, "1110"), 0)
        self.assertEqual(ledger.account_balance(self.con, "3500"), 0)
