"""Treasury UI: new-movement dialog, reverse action on the preview, and the partners settings tab."""
import os
import shutil
import tempfile
import unittest
from pathlib import Path

from tests.qt_app import get_app, require_qt


@require_qt()
class TreasuryMovementsUiTest(unittest.TestCase):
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
        admin = users.create_user(self.con, None, "admin", "المدير", "Admin12345", "manager")
        cashier = users.create_user(self.con, admin, "karim", "كريم", "Karim12345", "cashier")
        self.session = Session(self.con, admin)
        self.cashier_session = Session(self.con, cashier)
        self.app = get_app()
        from unittest import mock
        patcher = mock.patch("morv.ui.treasury_dialogs.ask", side_effect=AssertionError("unexpected confirmation"))
        patcher.start()
        self.addCleanup(patcher.stop)
        shown = mock.patch("morv.ui.guidance_dialog.show_guidance", side_effect=AssertionError("unexpected dialog"))
        shown.start()
        self.addCleanup(shown.stop)
        # Seed cash so no insufficient-balance warning opens a blocking confirmation dialog in tests
        from morv.infra import ledger
        from morv.infra.db.connection import transaction
        with transaction(self.con):
            ledger.post_entry(self.con, admin, "2026-11-01", "sale", 1, "فاتورة بيع 1",
                              [("1110", 100000, 0), ("4110", 0, 100000)])

    def page(self, session=None):
        from morv.ui.treasury_page import TreasuryPage
        from morv.ui.widgets import dispose
        page = TreasuryPage(session or self.session)
        self.addCleanup(dispose, page, self.app)
        return page

    def test_every_source_that_reaches_the_cash_accounts_has_an_arabic_type(self):
        from morv.infra import ledger
        from morv.infra.db.connection import transaction
        sources = ("old_goods_sale", "customer_deposit", "opening_balance", "purchase_return")
        with transaction(self.con):
            for number, source in enumerate(sources, start=1):
                ledger.post_entry(self.con, self.session.user, "2026-11-02", source, number, "قيد وهمي",
                                  [("1110", 1000, 0), ("4110", 0, 1000)])
        page = self.page()
        shown = {row[4]: page.columns[3][1](row) for row in page.model.rows}
        for source in sources:
            self.assertFalse(shown[source].isascii(), f"{source} is shown as {shown[source]!r}")

    def test_the_movement_dialog_offers_every_active_supplier_not_only_the_first_300(self):
        from morv.infra.db.connection import transaction
        from morv.ui.treasury_dialogs import MovementDialog
        from morv.ui.widgets import dispose
        with transaction(self.con):
            self.con.executemany("INSERT INTO suppliers (name, name_norm, mobile) VALUES (?, ?, ?)",
                                 [(f"مورد {n:03d}", f"مورد {n:03d}", f"010{n:08d}") for n in range(305)])
        dlg = MovementDialog(self.session)
        self.addCleanup(dispose, dlg, self.app)
        self.assertEqual(dlg.supplier.count(), 305)

    def test_personal_claims_register_and_repay_from_treasury(self):
        from morv.infra import ledger, treasury
        from morv.ui.personal_funding_dialogs import PersonalClaimsDialog, PersonalCreditorDialog, PersonalRepaymentDialog
        from morv.ui.widgets import dispose
        self.assertIsNotNone(self.page().claims_btn)
        self.assertIsNone(self.page(self.cashier_session).claims_btn)
        register = PersonalCreditorDialog(self.session)
        self.addCleanup(dispose, register, self.app)
        register.name.setText("مسؤول اختبار")
        register.save()
        person = register.saved
        self.assertIsNotNone(person)
        treasury.post_movement(self.con, self.session.user, request_key="person-ui-expense-1", kind="expense",
                               amount=100100, memo="تمويل اختبار", money_account="1110", other_account="5210",
                               funding=treasury.SupplementalFunding(100, creditor_id=person))
        claims = PersonalClaimsDialog(self.session)
        self.addCleanup(dispose, claims, self.app)
        self.assertFalse(claims.repay_btn.isEnabled())
        self.assertEqual(claims.balance.objectName(), "totalValue")
        self.assertTrue(claims.footer.isAncestorOf(claims.history_btn))
        self.assertTrue(all(not button.icon().isNull() for button in
                            (claims.add_btn, claims.repay_btn, claims.direct_btn, claims.history_btn)))
        claims.person.setCurrentIndex(claims.person.findData(person))
        self.assertTrue(claims.repay_btn.isEnabled())
        self.assertIn("1.00", claims.balance.text())
        from morv.infra.db.connection import transaction
        with transaction(self.con):
            ledger.post_entry(self.con, self.session.user, "2026-11-02", "sale", 2, "رصيد اختبار",
                              [("1110", 100, 0), ("4110", 0, 100)])
        repay = PersonalRepaymentDialog(self.session, person, "مسؤول اختبار", 100)
        self.addCleanup(dispose, repay, self.app)
        repay.account.setCurrentIndex(repay.account.findData("1110"))
        repay.amount.setText("1.00")
        repay.memo.setText("رد فعلي")
        repay.save()
        self.assertIsNotNone(repay.saved)
        claims.reload(person)
        self.assertFalse(claims.repay_btn.isEnabled())
        self.assertEqual(treasury.personal_claims(self.con, self.session.user), [(person, "مسؤول اختبار", 0)])

    def test_payment_dialogs_offer_a_stopped_supplier_only_while_a_balance_is_owed(self):
        from morv.infra import purchasing, suppliers, treasury
        from morv.infra.purchasing import PurchaseLine
        from morv.ui.personal_funding_dialogs import PersonalSupplierPaymentDialog
        from morv.ui.treasury_dialogs import MovementDialog
        from morv.ui.widgets import dispose
        user = self.session.user
        owed = suppliers.create(self.con, user, suppliers.Supplier(None, "مورد عليه رصيد", "01000000002"))
        clear = suppliers.create(self.con, user, suppliers.Supplier(None, "مورد بلا رصيد", "01000000003"))
        item = self.con.execute(
            "INSERT INTO items (kind, code, name, name_norm, price_retail, price_wholesale, price_super) "
            "VALUES ('tire','TR-9','إطار','اطار',1,1,1) RETURNING id").fetchone()[0]
        purchasing.post_invoice(self.con, user, request_key="stopped-buy-0001", supplier_id=owed.id,
                                supplier_invoice_no="S-1", invoice_date="2026-11-01",
                                lines=[PurchaseLine(item, 1, 10000, "2324")])
        for supplier in (owed, clear):
            suppliers.set_active(self.con, user, supplier.id, False)
        dlg = MovementDialog(self.session)
        self.addCleanup(dispose, dlg, self.app)
        self.assertEqual([dlg.supplier.itemText(i) for i in range(dlg.supplier.count())], ["مورد عليه رصيد (موقوف)"])
        person = treasury.add_personal_creditor(self.con, user, "مسؤول اختبار")
        direct = PersonalSupplierPaymentDialog(self.session, person, "مسؤول اختبار")
        self.addCleanup(dispose, direct, self.app)
        self.assertEqual([r[0] for r in direct.supplier.lookup("مورد", 8)], [owed.id])

    def test_personal_direct_supplier_payment_requires_actual_payment_and_selected_supplier(self):
        from morv.infra import ledger, suppliers, treasury
        from morv.ui.personal_funding_dialogs import PersonalClaimsDialog, PersonalSupplierPaymentDialog
        from morv.ui.widgets import dispose
        from unittest import mock
        supplier = suppliers.create(self.con, self.session.user, suppliers.Supplier(None, "مورد اختبار", "01000000001"))
        person = treasury.add_personal_creditor(self.con, self.session.user, "مسؤول اختبار")
        claims = PersonalClaimsDialog(self.session)
        self.addCleanup(dispose, claims, self.app)
        self.assertFalse(claims.direct_btn.isEnabled())
        claims.person.setCurrentIndex(claims.person.findData(person))
        self.assertTrue(claims.direct_btn.isEnabled())
        dialog = PersonalSupplierPaymentDialog(self.session, person, "مسؤول اختبار")
        self.addCleanup(dispose, dialog, self.app)
        dialog.pick_supplier((supplier.id, supplier.name, supplier.mobile))
        dialog.amount.setText("10.00")
        dialog.memo.setText("إيصال فعلي")
        cash = ledger.account_balance(self.con, "1110")
        dialog.save()
        self.assertIsNone(dialog.saved)
        dialog.actual.setChecked(True)
        dialog.supplier.setText("غير محدد")
        dialog.save()
        self.assertIsNone(dialog.saved)
        dialog.pick_supplier((supplier.id, supplier.name, supplier.mobile))
        with mock.patch("morv.ui.personal_funding_dialogs.ask", return_value=True):
            dialog.save()
        self.assertIsNotNone(dialog.saved)
        self.assertEqual(ledger.account_balance(self.con, "1110"), cash)
        self.assertEqual(treasury.supplier_owed(self.con, supplier.id), -1000)
        self.assertEqual(treasury.personal_claims(self.con, self.session.user), [(person, "مسؤول اختبار", 1000)])

    def test_financial_difference_states_use_shared_theme_colours(self):
        from PySide6.QtGui import QColor, QPalette
        from morv.core.money import fmt
        from morv.infra import ledger
        from morv.infra.db.connection import transaction
        from morv.ui import theme, tokens
        from morv.ui.reconciliation_dialogs import ReconciliationDialog
        from morv.ui.treasury_dialogs import CloseDialog, SafeCountDialog
        from morv.ui.widgets import dispose

        with transaction(self.con):
            ledger.post_entry(self.con, self.session.user, "2026-11-02", "treasury_movement", 901, "اختبار",
                              [("1130", 1000, 0), ("1210", 1000, 0), ("1110", 0, 2000)])
        self.addCleanup(theme.apply, self.app)
        for dark, palette in ((False, tokens.LIGHT), (True, tokens.DARK)):
            theme.apply(self.app, dark)
            for factory in (CloseDialog, SafeCountDialog, ReconciliationDialog):
                dlg = factory(self.session)
                self.addCleanup(dispose, dlg, self.app)
                dlg.show()
                book = dlg._shown_book if factory is ReconciliationDialog else dlg._book
                field = dlg.statement if factory is ReconciliationDialog else dlg.counted
                for delta, tone, colour in ((0, "success", "success"), (100, "warn", "warn"),
                                            (-100, "danger", "danger")):
                    field.setText(fmt(book + delta).replace(",", ""))
                    self.app.processEvents()
                    self.assertEqual(dlg.diff_label.property("financialTone"), tone)
                    self.assertEqual(dlg.diff_label.palette().color(QPalette.ColorRole.WindowText),
                                     QColor(palette[colour]))
                field.setText("")
                self.app.processEvents()
                self.assertEqual(dlg.diff_label.property("financialTone"), "neutral")
                dlg.close()

    def test_bank_reconciliation_dialog_shows_difference_and_saves(self):
        from morv.infra import bank_reconciliation, ledger
        from morv.infra.db.connection import transaction
        from morv.ui.reconciliation_dialogs import ReconciliationDialog
        from morv.ui.widgets import dispose
        with transaction(self.con):
            ledger.post_entry(self.con, self.session.user, "2026-11-02", "sale", 2, "فاتورة بيع 2",
                              [("1210", 30000, 0), ("4110", 0, 30000)])
        dlg = ReconciliationDialog(self.session)
        self.addCleanup(dispose, dlg, self.app)
        dlg.statement.setText("290")
        self.assertIn("أقل", dlg.diff_label.text())
        dlg.save()
        self.assertIsNone(dlg.saved)
        dlg.memo.setText("رسوم بنكية")
        dlg.save()
        self.assertEqual(dlg.saved.difference, -1000)
        self.assertEqual(len(bank_reconciliation.history(self.con, "1210")), 1)
        self.assertIsNone(self.page(self.cashier_session).bank_btn)

    def test_alert_reconciliation_never_targets_a_later_record(self):
        from unittest.mock import patch

        from morv.infra import bank_reconciliation as br, ledger
        from morv.infra.db.connection import transaction
        from morv.ui.reconciliation_dialogs import ReconciliationDialog
        from morv.ui.widgets import dispose

        user = self.session.user
        with transaction(self.con):
            ledger.post_entry(self.con, user, "2026-10-01", "test", 901, "قيد اختبار",
                              [("1210", 30000, 0), ("4110", 0, 30000)])
        earlier = br.reconcile(self.con, user, request_key="scope-bank-old", account="1210",
                               statement_date="2026-10-31", statement_balance=29000,
                               expected_program=30000, memo="فرق اختبار")
        later = br.reconcile(self.con, user, request_key="scope-bank-new", account="1210",
                             statement_date="2026-11-30", statement_balance=30000, expected_program=30000)
        before = tuple(self.con.iterdump())
        dlg = ReconciliationDialog(self.session, review_through="2026-10-31")
        self.addCleanup(dispose, dlg, self.app)
        self.assertEqual(dlg.account.count(), 1)
        self.assertEqual(dlg.account.currentData(), "1210")
        self.assertEqual(dlg._last[0], earlier.id)
        self.assertIn(earlier.number, dlg.last_note.text())
        self.assertNotIn(later.number, dlg.last_note.text())
        self.assertFalse(dlg.cancel_btn.isEnabled())
        with patch("morv.ui.reconciliation_dialogs.CancelReconciliationDialog") as cancel:
            dlg.cancel_last()
            cancel.assert_not_called()
        dlg.date.setText("2026-11-30")
        dlg.save()
        self.assertIsNone(dlg.saved)
        self.assertEqual(tuple(self.con.iterdump()), before)
        direct = ReconciliationDialog(self.session)
        self.addCleanup(dispose, direct, self.app)
        self.assertEqual(direct._last[0], later.id)

    def test_bank_fee_checkbox_books_the_shortfall_and_saves_a_matching_record(self):
        from morv.infra import ledger
        from morv.infra.db.connection import transaction
        from morv.ui.reconciliation_dialogs import ReconciliationDialog
        from morv.ui.widgets import dispose
        with transaction(self.con):
            ledger.post_entry(self.con, self.session.user, "2026-11-02", "sale", 3, "فاتورة بيع 3",
                              [("1210", 30000, 0), ("4110", 0, 30000)])
        dlg = ReconciliationDialog(self.session)
        self.addCleanup(dispose, dlg, self.app)
        self.assertTrue(dlg.fee_box.isHidden())
        dlg.statement.setText("290")
        self.assertFalse(dlg.fee_box.isHidden())
        dlg.fee_box.setChecked(True)
        dlg.save()
        self.assertEqual(dlg.saved.difference, 0)
        self.assertEqual(ledger.account_balance(self.con, "5260"), 1000)

    def test_bank_fee_tick_does_not_carry_over_to_another_account_or_date(self):
        from morv.infra import ledger
        from morv.infra.db.connection import transaction
        from morv.ui.reconciliation_dialogs import ReconciliationDialog
        from morv.ui.widgets import dispose
        with transaction(self.con):
            ledger.post_entry(self.con, self.session.user, "2026-11-02", "sale", 3, "فاتورة بيع 3",
                              [("1210", 30000, 0), ("4110", 0, 30000)])
            ledger.post_entry(self.con, self.session.user, "2026-11-03", "sale", 4, "فاتورة بيع 4",
                              [("1220", 5000000, 0), ("4110", 0, 5000000)])
        dlg = ReconciliationDialog(self.session)
        self.addCleanup(dispose, dlg, self.app)
        dlg.account.setCurrentIndex(dlg.account.findData("1210"))
        dlg.statement.setText("290")
        dlg.fee_box.setChecked(True)
        dlg.account.setCurrentIndex(dlg.account.findData("1220"))
        self.assertFalse(dlg.fee_box.isChecked(), "the tick was for the other account's shortfall")
        dlg.save()
        self.assertIsNone(dlg.saved)
        self.assertEqual(ledger.account_balance(self.con, "5260"), 0)
        dlg.account.setCurrentIndex(dlg.account.findData("1210"))
        dlg.fee_box.setChecked(True)
        dlg.date.setText("2026-11-03")
        self.assertFalse(dlg.fee_box.isChecked(), "a new date is a new shortfall to decide on")

    def test_bank_preview_remains_consistent_and_rejects_stale_saves(self):
        from morv.core.money import fmt
        from morv.core.text import ltr
        from morv.infra import ledger
        from morv.infra.db.connection import transaction
        from morv.ui.reconciliation_dialogs import ReconciliationDialog
        from morv.ui.widgets import dispose
        with transaction(self.con):
            ledger.post_entry(self.con, self.session.user, "2026-11-02", "sale", 2, "فاتورة بيع 2",
                              [("1210", 30000, 0), ("4110", 0, 30000)])
        dlg = ReconciliationDialog(self.session)
        self.addCleanup(dispose, dlg, self.app)
        dlg.statement.setText("290")
        dlg.fee_box.setChecked(True)
        self.assertEqual(dlg.program.text(), ltr(fmt(30000)))
        with transaction(self.con):
            ledger.post_entry(self.con, self.session.user, "2026-11-02", "sale", 3, "فاتورة بيع 3",
                              [("1210", 2000, 0), ("4110", 0, 2000)])
        dlg.statement.setText("280")
        self.assertEqual(dlg.program.text(), ltr(fmt(30000)))
        self.assertEqual(dlg.diff_label.text(), f"{ltr(fmt(-2000))} (الكشف أقل من البرنامج)")
        before = tuple(self.con.iterdump())
        for fee in (True, False):
            with self.subTest(fee=fee):
                dlg.fee_box.setChecked(fee)
                dlg.memo.setText("فرق اختبار")
                dlg.save()
                self.assertIsNone(dlg.saved)
                self.assertEqual(tuple(self.con.iterdump()), before)
                self.assertFalse(self.con.in_transaction)
        # A reopened dialog displays the new balance and saves only that preview.
        fresh = ReconciliationDialog(self.session)
        self.addCleanup(dispose, fresh, self.app)
        fresh.statement.setText("280")
        self.assertEqual(fresh.program.text(), ltr(fmt(32000)))
        self.assertEqual(fresh.diff_label.text(), f"{ltr(fmt(-4000))} (الكشف أقل من البرنامج)")
        fresh.fee_box.setChecked(True)
        fresh.save()
        self.assertIsNotNone(fresh.saved)
        self.assertEqual(ledger.account_balance(self.con, "5260"), 4000)

    def test_cashier_cannot_add_movements(self):
        self.assertFalse(self.page(self.cashier_session).can_edit())
        self.assertTrue(self.page().can_edit())

    def test_expense_dialog_posts_and_the_page_lists_it(self):
        from morv.ui.treasury_dialogs import MovementDialog
        from morv.ui.widgets import dispose
        dlg = MovementDialog(self.session)
        self.addCleanup(dispose, dlg, self.app)
        dlg.kind.setCurrentIndex(dlg.kind.findData("expense"))
        dlg.other.setCurrentIndex(0)
        dlg.amount.setText("50")
        dlg.memo.setText("كهرباء")
        dlg.save()
        self.assertIsNotNone(dlg.saved)
        page = self.page()
        self.assertEqual(len(page.model.rows), 2)

    def test_vat_settlement_and_payment_use_the_existing_dialog_and_separate_filter(self):
        from morv.infra import ledger, treasury, treasury_view
        from morv.infra.db.connection import transaction
        from morv.ui.treasury_dialogs import MovementDialog, ReverseDialog
        from morv.ui.widgets import dispose
        with transaction(self.con):
            ledger.post_entry(self.con, self.session.user, "2026-11-02", "purchase_invoice", 7001, "اختبار",
                              [("1520", 9000, 0), ("2110", 0, 9000)])
            ledger.post_entry(self.con, self.session.user, "2026-11-03", "sale", 7002, "اختبار",
                              [("1110", 14000, 0), ("2350", 0, 14000)])
        cash = ledger.account_balance(self.con, "1110")
        dlg = MovementDialog(self.session)
        self.addCleanup(dispose, dlg, self.app)
        dlg.kind.setCurrentIndex(dlg.kind.findData("vat_settlement"))
        dlg.vat_period.setText("2026-11-03")
        self.assertTrue(dlg.money.isHidden())
        self.assertTrue(dlg.amount.isReadOnly())
        self.assertEqual(dlg.amount.text(), "90.00")
        self.assertTrue(dlg.save_btn.isEnabled())
        self.assertIn("لا حركة نقدية", dlg.vat_after.text())
        dlg.memo.setText("تسوية اختبار")
        dlg.save()
        self.assertIsNotNone(dlg.saved)
        self.assertEqual(ledger.account_balance(self.con, "1110"), cash)
        self.assertEqual(ledger.account_balance(self.con, "1520"), 0)
        page = self.page()
        page.set_filter(treasury_view.VAT_SETTLEMENT_FILTER)
        self.assertEqual(len(page.model.rows), 1)
        row = page.model.rows[0]
        self.assertEqual(row[2], "2350")
        page.show_preview_id(row[0])
        self.assertEqual(treasury.movement_vat_period(self.con, dlg.saved.id), "2026-11-03")
        payment = MovementDialog(self.session)
        self.addCleanup(dispose, payment, self.app)
        payment.kind.setCurrentIndex(payment.kind.findData("vat_payment"))
        payment.vat_period.setText("2026-11-03")
        self.assertFalse(payment.money.isHidden())
        self.assertFalse(payment.amount.isReadOnly())
        self.assertEqual(payment.amount.text(), "50.00")
        self.assertFalse(payment.save_btn.isEnabled())
        payment.memo.setText("سداد اختبار")
        payment.reference.setText("TEST-RECEIPT")
        payment.amount.setText("50.01")
        self.assertFalse(payment.save_btn.isEnabled())
        payment.amount.setText("20")
        self.assertTrue(payment.save_btn.isEnabled())
        payment.save()
        self.assertIsNotNone(payment.saved)
        self.assertEqual(ledger.account_balance(self.con, "1110"), cash - 2000)
        self.assertEqual(ledger.account_balance(self.con, "2350"), -3000)
        self.assertEqual(len(treasury_view.movements(self.con, treasury_view.VAT_SETTLEMENT_FILTER)), 1)
        self.assertEqual(len(treasury_view.movements(self.con, "all")), 3)
        rev = ReverseDialog(self.session, dlg.saved.id)
        self.addCleanup(dispose, rev, self.app)
        rev.memo.setText("تصحيح التسوية")
        rev.save()
        self.assertIsNotNone(rev.saved)
        self.assertEqual(treasury_view.count(self.con, treasury_view.VAT_SETTLEMENT_FILTER), 2)
        self.assertEqual(ledger.account_balance(self.con, "1110"), cash - 2000)

    def test_vat_dialog_requires_new_preview_after_balances_change(self):
        from morv.infra import ledger
        from morv.infra.db.connection import transaction
        from morv.ui.treasury_dialogs import MovementDialog
        from morv.ui.widgets import dispose
        with transaction(self.con):
            ledger.post_entry(self.con, self.session.user, "2026-11-02", "purchase_invoice", 7001, "اختبار",
                              [("1520", 9000, 0), ("2110", 0, 9000)])
            ledger.post_entry(self.con, self.session.user, "2026-11-03", "sale", 7002, "اختبار",
                              [("1110", 14000, 0), ("2350", 0, 14000)])
        dlg = MovementDialog(self.session)
        self.addCleanup(dispose, dlg, self.app)
        dlg.kind.setCurrentIndex(dlg.kind.findData("vat_settlement"))
        dlg.vat_period.setText("2026-11-03")
        dlg.memo.setText("تسوية اختبار")
        with transaction(self.con):
            ledger.post_entry(self.con, self.session.user, "2026-11-03", "purchase_invoice", 7003, "اختبار",
                              [("1520", 1000, 0), ("2110", 0, 1000)])
        dlg.save()
        self.assertIsNone(dlg.saved)
        self.assertEqual(dlg.amount.text(), "100.00")
        self.assertEqual(ledger.account_balance(self.con, "1520"), 10000)
        dlg.save()
        self.assertIsNotNone(dlg.saved)

    def test_partner_kind_without_partners_is_refused_with_a_hint(self):
        from morv.ui.treasury_dialogs import MovementDialog
        from morv.ui.widgets import dispose
        dlg = MovementDialog(self.session)
        self.addCleanup(dispose, dlg, self.app)
        dlg.kind.setCurrentIndex(dlg.kind.findData("partner_withdrawal"))
        dlg.amount.setText("10")
        dlg.memo.setText("سحب")
        dlg.save()
        self.assertIsNone(dlg.saved)

    def test_reverse_dialog_reverses_and_preview_hides_the_action_afterwards(self):
        from morv.infra import treasury
        from morv.ui.treasury_dialogs import ReverseDialog
        from morv.ui.widgets import dispose
        treasury.add_partner(self.con, self.session.user, "أحمد")
        pid = treasury.list_partners(self.con)[0][0]
        posted = treasury.post_movement(self.con, self.session.user, request_key="k-ui-reverse-1",
                                        kind="partner_capital", amount=10000, memo="رأس مال",
                                        money_account="1110", partner_id=pid)
        dlg = ReverseDialog(self.session, posted.id)
        self.addCleanup(dispose, dlg, self.app)
        dlg.memo.setText("خطأ في الإدخال")
        dlg.save()
        self.assertIsNotNone(dlg.saved)
        page = self.page()
        self.assertEqual(len(page.model.rows), 3)

    def test_partners_tab_adds_and_stops_a_partner(self):
        from morv.ui.partners_tab import NewPartnerDialog, PartnersTab
        from morv.ui.widgets import dispose
        tab = PartnersTab(self.session)
        self.addCleanup(dispose, tab, self.app)
        dlg = NewPartnerDialog(self.session)
        self.addCleanup(dispose, dlg, self.app)
        dlg.name.setText("محمد")
        dlg.save()
        tab.reload(dlg.created.id)
        self.assertEqual(tab.model.rowCount(), 1)
        tab.toggle_active()
        self.assertEqual(tab.model.index(0, 3).data(), "موقوف")
        self.assertEqual(tab.active_btn.text(), "تفعيل الشريك")
        tab.toggle_active()
        self.assertEqual(tab.model.index(0, 3).data(), "نشط")
        self.assertEqual(tab.active_btn.text(), "إيقاف الشريك")

    def test_vat_and_supplier_figures_need_the_view_right_but_the_dialog_still_works(self):
        from unittest import mock
        from morv.infra import ledger, users
        from morv.infra.db.connection import transaction
        from morv.ui.treasury_dialogs import MovementDialog
        from morv.ui.widgets import dispose
        with transaction(self.con):
            ledger.post_entry(self.con, self.session.user, "2026-11-02", "purchase_invoice", 7001, "اختبار",
                              [("1520", 9000, 0), ("2110", 0, 9000)])
            ledger.post_entry(self.con, self.session.user, "2026-11-03", "sale", 7002, "اختبار",
                              [("1110", 14000, 0), ("2350", 0, 14000)])
        self.con.execute("INSERT INTO suppliers (name, name_norm, mobile) VALUES ('مورد وهمي','مورد وهمي','01000000001')")
        users.set_permission(self.con, self.session.user, self.cashier_session.user.id, "treasury.manage", True)
        self.assertFalse(users.has_permission(self.con, self.cashier_session.user, "treasury.view"))

        def opened(session):
            dlg = MovementDialog(session)
            self.addCleanup(dispose, dlg, self.app)
            dlg.kind.setCurrentIndex(dlg.kind.findData("vat_settlement"))
            dlg.vat_period.setText("2026-11-03")
            vat = [dlg.vat_info.text(), dlg.vat_after.text()]
            dlg.kind.setCurrentIndex(dlg.kind.findData("supplier_payment"))
            dlg.supplier.setCurrentIndex(0)
            with mock.patch("morv.ui.treasury_dialogs.treasury.supplier_owed", return_value=987600):
                dlg._party_info()
            return dlg, vat, dlg.supplier_info.text()

        dlg, vat, supplier = opened(self.cashier_session)
        self.assertEqual(vat[0], "")
        for figure in ("90.00", "140.00", "50.00"):
            self.assertNotIn(figure, " ".join(vat))
        self.assertNotIn("9,876.00", supplier)
        dlg.kind.setCurrentIndex(dlg.kind.findData("vat_settlement"))
        dlg.vat_period.setText("2026-11-03")
        self.assertTrue(dlg.save_btn.isEnabled())
        self.assertEqual(dlg.amount.text(), "90.00")             # the settlement amount is the operation itself
        dlg.memo.setText("تسوية اختبار")
        dlg.save()
        self.assertIsNotNone(dlg.saved)
        _dlg, vat, supplier = opened(self.session)
        self.assertIn("50.00", vat[0])                           # balances after the settlement just posted
        self.assertIn("9,876.00", supplier)

    def test_managing_without_the_view_right_shows_no_balances(self):
        from morv.core.money import fmt
        from morv.infra import treasury, treasury_view, users
        from morv.ui.partners_tab import PartnersTab
        from morv.ui.treasury_dialogs import MovementDialog
        from morv.ui.widgets import dispose
        admin = self.session.user
        treasury.add_partner(self.con, admin, "شريك وهمي")
        pid = treasury.list_partners(self.con)[0][0]
        treasury.post_movement(self.con, admin, request_key="k-hide-balances-1", kind="partner_deposit",
                               amount=1234500, memo="إيداع", money_account="1110", partner_id=pid)
        cash = fmt(dict(treasury_view.balances(self.con))["1110"])
        partner = fmt(treasury.partner_balance(self.con, pid))
        users.set_permission(self.con, admin, self.cashier_session.user.id, "treasury.manage", True)
        self.assertFalse(users.has_permission(self.con, self.cashier_session.user, "treasury.view"))

        def screens(session):
            dlg = MovementDialog(session)
            self.addCleanup(dispose, dlg, self.app)
            dlg.kind.setCurrentIndex(dlg.kind.findData("partner_deposit"))
            dlg._party_info()
            tab = PartnersTab(session)
            self.addCleanup(dispose, tab, self.app)
            texts = [dlg.money.itemText(i) for i in range(dlg.money.count())] + [dlg.partner_info.text()]
            texts += [str(tab.model.data(tab.model.index(0, c))) for c in range(tab.model.columnCount())]
            return texts + [tab.balance_label.text()]

        hidden = screens(self.cashier_session)
        for figure in (cash, partner):
            self.assertEqual([t for t in hidden if figure in t], [], f"{figure} shown without treasury.view")
        shown = screens(self.session)
        for figure in (cash, partner):
            self.assertTrue([t for t in shown if figure in t], f"{figure} hidden from a treasury viewer")

    def test_settings_shows_partners_tab_only_to_treasury_managers(self):
        from morv.ui.settings_page import SettingsPage
        from morv.ui.widgets import dispose
        page = SettingsPage(self.session)
        self.addCleanup(dispose, page, self.app)
        titles = [page.title_for(key) for key in page.destinations]
        self.assertIn("الشركاء", titles)
        other = SettingsPage(self.cashier_session)
        self.addCleanup(dispose, other, self.app)
        self.assertNotIn("الشركاء", [other.title_for(key) for key in other.destinations])

    def test_close_dialog_closes_the_till_and_the_page_shows_the_note(self):
        from morv.core.text import ltr
        from morv.ui.treasury_dialogs import CloseDialog
        from morv.ui.widgets import dispose
        dlg = CloseDialog(self.session)
        self.addCleanup(dispose, dlg, self.app)
        dlg.counted.setText("1000")
        self.assertIn("مطابق", dlg.diff_label.text())
        dlg.save()
        self.assertIsNotNone(dlg.saved)
        page = self.page()
        self.assertIn(ltr(dlg.date.text()), page.close_note.text())
        again = CloseDialog(self.session)
        self.addCleanup(dispose, again, self.app)
        self.assertTrue(again.cancel_btn.isVisibleTo(again))

    def test_difference_needs_a_reason_and_cashier_has_no_close_button(self):
        from unittest import mock

        from morv.ui.treasury_dialogs import CloseDialog
        from morv.ui.widgets import dispose
        dlg = CloseDialog(self.session)
        self.addCleanup(dispose, dlg, self.app)
        dlg.counted.setText("900")
        with mock.patch("morv.ui.treasury_dialogs.ask", return_value=True):
            dlg.save()
        self.assertIsNone(dlg.saved)
        self.assertIsNone(self.page(self.cashier_session).close_btn)
        self.assertIsNotNone(self.page().close_btn)

    def test_close_dialog_hands_over_the_surplus_to_a_bank(self):
        from morv.infra import ledger
        from morv.ui.treasury_dialogs import CloseDialog
        from morv.ui.widgets import dispose
        dlg = CloseDialog(self.session)
        self.addCleanup(dispose, dlg, self.app)
        dlg.counted.setText("1000")
        dlg.hand_check.setChecked(True)
        dlg.hand_to.setCurrentIndex(dlg.hand_to.findData("bank:1210"))
        dlg.keep.setText("100")
        dlg.save()
        self.assertIsNotNone(dlg.saved)
        self.assertEqual(ledger.account_balance(self.con, "1110"), 10_000)
        self.assertEqual(ledger.account_balance(self.con, "1210"), 90_000)

    def test_close_dialog_partner_handover_asks_before_overdrawing(self):
        from unittest import mock

        from morv.infra import ledger, treasury
        from morv.ui.treasury_dialogs import CloseDialog
        from morv.ui.widgets import dispose
        partner = treasury.add_partner(self.con, self.session.user, "أحمد")
        dlg = CloseDialog(self.session)
        self.addCleanup(dispose, dlg, self.app)
        dlg.counted.setText("1000")
        dlg.hand_check.setChecked(True)
        dlg.hand_to.setCurrentIndex(dlg.hand_to.findData(f"partner:{partner.id}"))
        with mock.patch("morv.ui.treasury_dialogs.ask", return_value=False):
            dlg.save()
        self.assertIsNone(dlg.saved)
        self.assertEqual(ledger.account_balance(self.con, "1110"), 100_000)
        with mock.patch("morv.ui.treasury_dialogs.ask", return_value=True):
            dlg.save()
        self.assertIsNotNone(dlg.saved)
        self.assertEqual(ledger.account_balance(self.con, "1110"), 0)

    def test_safe_count_dialog_counts_and_cashier_has_no_button(self):
        from morv.infra import ledger
        from morv.infra.db.connection import transaction
        from morv.ui.treasury_dialogs import SafeCountDialog
        from morv.ui.widgets import dispose
        with transaction(self.con):
            ledger.post_entry(self.con, self.session.user, "2026-11-02", "treasury_movement", 77, "تسليم",
                              [("1130", 5000, 0), ("1110", 0, 5000)])
        dlg = SafeCountDialog(self.session)
        self.addCleanup(dispose, dlg, self.app)
        dlg.counted.setText("50")
        self.assertIn("مطابق", dlg.diff_label.text())
        dlg.save()
        self.assertIsNotNone(dlg.saved)
        self.assertIsNone(self.page(self.cashier_session).safe_btn)
        page = self.page()
        self.assertIn("آخر جرد للخزنة", page.close_note.text())
