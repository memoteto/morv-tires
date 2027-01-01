"""Purchase invoice plus immediate supplier payment: one atomic posting with its accounting and refusals."""
import unittest
from datetime import date
from unittest import mock

from morv.infra import ledger, period_lock, purchase_returns, purchasing, supplier_statement, treasury, users
from morv.infra.purchase_payment import post_invoice_with_payment
from morv.infra.purchase_returns import ReturnLine
from morv.infra.purchasing import PurchaseError, PurchaseLine
from tests.test_purchasing import Base

TOTAL = 30000


class PurchasePaymentTest(Base):
    def request(self, **kw):
        self.n += 1
        args = dict(request_key=f"key-{self.n:06d}", supplier_id=self.sup, supplier_invoice_no=f"S-{self.n}",
                    invoice_date="2026-11-01", lines=[PurchaseLine(self.tire, 3, 10000, "2324")])
        args.update(kw)
        return purchasing.PurchaseRequest(**args)

    def fund(self, account="1130", amount=1_000_000, movement_date=None):
        partner = treasury.add_partner(self.con, self.admin, "شريك وهمي")
        treasury.post_movement(self.con, self.admin, request_key=f"fund-{account}-{self.n:06d}",
                               kind="partner_capital", amount=amount, memo="تمويل اختبار", money_account=account,
                               partner_id=partner.id, movement_date=movement_date)

    def snapshot(self):
        return {t: self.con.execute(f"SELECT count(*) FROM {t}").fetchone()[0]
                for t in ("purchase_invoices", "treasury_movements", "journal_entries", "journal_lines",
                          "stock_lots", "cost_layers")}

    def lines_of(self, entry_id):
        return sorted(self.con.execute(
            "SELECT account_code, debit, credit FROM journal_lines WHERE entry_id=?", (entry_id,)).fetchall())

    def buyer(self, *permissions):
        user = users.create_user(self.con, self.admin, "buyer", "مشتري", "Buyer12345", "cashier")
        for permission in permissions:
            users.set_permission(self.con, self.admin, user.id, permission, True)
        return user

    def test_supplier_payment_documents_keep_posted_identity_and_reversal(self):
        self.fund()
        req = self.request()
        done = post_invoice_with_payment(self.con, self.admin, req, paid=TOTAL, money_account="1130")
        rows = supplier_statement.payment_documents(self.con, self.sup, date.today().isoformat())
        self.assertEqual(len(rows), 1)
        self.assertEqual((rows[0][0], rows[0][1], rows[0][5]), ("supplier_payment", done.payment.id, TOTAL))
        reversed_ = treasury.reverse_movement(self.con, self.admin, request_key="reverse-payment-doc",
                                             movement_id=done.payment.id, memo="اختبار العكس")
        rows = supplier_statement.payment_documents(self.con, self.sup, date.today().isoformat())
        states = {(row[0], row[1]): row[6] for row in rows}
        self.assertEqual(states, {("supplier_payment", done.payment.id): "معكوس",
                                  ("payment_reversal", reversed_.id): "مستند عكس"})
        selected = supplier_statement.payment_documents(self.con, self.sup, date.today().isoformat(),
            document_key=("supplier_payment", done.payment.id))
        self.assertEqual(len(selected), 1)
        self.assertEqual(selected[0][5], TOTAL)
        self.assertReconciled()

    def test_personal_funding_purchase_posts_claim_and_stock_atomically(self):
        person = treasury.add_personal_creditor(self.con, self.admin, "مسؤول")
        req = self.request()
        funding = treasury.SupplementalFunding(TOTAL, creditor_id=person)
        before = self.snapshot()
        with mock.patch.object(treasury, "_personal_post_locked", side_effect=treasury.TreasuryError("fixture")), \
                self.assertRaises(PurchaseError):
            post_invoice_with_payment(self.con, self.admin, req, paid=TOTAL, money_account="1130", funding=funding)
        self.assertEqual(self.snapshot(), before)
        done = post_invoice_with_payment(self.con, self.admin, req, paid=TOTAL, money_account="1130", funding=funding)
        self.assertIsNotNone(done.payment.personal_funding_id)
        replay = post_invoice_with_payment(self.con, self.admin, req, paid=TOTAL, money_account="1130", funding=funding)
        self.assertEqual(done.payment.personal_funding_id, replay.payment.personal_funding_id)
        self.assertEqual(treasury.personal_claims(self.con, self.admin), [(person, "مسؤول", TOTAL)])
        self.assertEqual(treasury.supplier_owed(self.con, self.sup), 0)
        self.assertEqual(ledger.account_balance(self.con, "1130"), 0)
        self.assertEqual(ledger.account_balance(self.con, "2360"), -TOTAL)
        self.assertReconciled()

    def test_supplementary_funding_posts_purchase_and_payment_atomically_and_replays(self):
        partner = treasury.add_partner(self.con, self.admin, "ممول")
        req = self.request()
        funding = treasury.SupplementalFunding(TOTAL, partner_id=partner.id)
        done = post_invoice_with_payment(self.con, self.admin, req, paid=TOTAL,
                                         money_account="1130", funding=funding)
        before = self.snapshot()
        replay = post_invoice_with_payment(self.con, self.admin, req, paid=TOTAL,
                                           money_account="1130", funding=funding)
        self.assertEqual((replay.payment.id, replay.payment.funding_id, replay.payment.replayed),
                         (done.payment.id, done.payment.funding_id, True))
        self.assertEqual(self.snapshot(), before)
        self.assertEqual(ledger.account_balance(self.con, "1130"), 0)
        self.assertEqual(treasury.partner_balance(self.con, partner.id), TOTAL)
        self.assertEqual(treasury.supplier_owed(self.con, self.sup), 0)
        self.assertEqual(ledger.unbalanced_entries(self.con), [])
        self.assertReconciled()
        with self.assertRaises(PurchaseError):
            post_invoice_with_payment(self.con, self.admin, req, paid=TOTAL, money_account="1130")
        self.assertEqual(self.snapshot(), before)

    def test_invalid_supplementary_funding_rolls_back_purchase_and_stock(self):
        req = self.request()
        before = self.snapshot()
        with self.assertRaises(PurchaseError):
            post_invoice_with_payment(self.con, self.admin, req, paid=TOTAL, money_account="1130",
                                      funding=treasury.SupplementalFunding(TOTAL, source_account="1210"),
                                      confirmed=True)
        self.assertEqual(self.snapshot(), before)
        self.assertEqual(ledger.account_balance(self.con, "1210"), 0)
        self.assertEqual(ledger.account_balance(self.con, "1130"), 0)

    def test_full_payment_posts_invoice_and_payment_with_the_supplier_balance_cleared(self):
        self.fund()
        done = post_invoice_with_payment(self.con, self.admin, self.request(), paid=TOTAL, money_account="1130")
        self.assertEqual((done.invoice.total, done.payment.amount, done.payment.replayed), (TOTAL, TOTAL, False))
        invoice_entry, movement = self.con.execute(
            "SELECT i.journal_entry_id, m.journal_entry_id FROM purchase_invoices i, treasury_movements m "
            "WHERE i.id=? AND m.id=?", (done.invoice.id, done.payment.id)).fetchone()
        self.assertEqual(self.lines_of(invoice_entry), [("1410", TOTAL, 0), ("2110", 0, TOTAL)])
        self.assertEqual(self.lines_of(movement), [("1130", 0, TOTAL), ("2110", TOTAL, 0)])
        self.assertEqual(treasury.supplier_owed(self.con, self.sup), 0)
        self.assertEqual(ledger.account_balance(self.con, "2110"), 0)
        self.assertReconciled()

    def test_partial_payment_leaves_the_rest_owed(self):
        self.fund("1210")
        post_invoice_with_payment(self.con, self.admin, self.request(), paid=12000, money_account="1210")
        self.assertEqual(treasury.supplier_owed(self.con, self.sup), TOTAL - 12000)

    def test_movement_carries_today_the_invoice_number_and_the_supplier(self):
        self.fund()
        done = post_invoice_with_payment(self.con, self.admin, self.request(), paid=5000, money_account="1130")
        row = self.con.execute("SELECT kind, movement_date, reference, supplier_id, memo FROM treasury_movements "
                               "WHERE id=?", (done.payment.id,)).fetchone()
        self.assertEqual(row[:4], ("supplier_payment", date.today().isoformat(), done.invoice.number, self.sup))
        self.assertIn(done.invoice.number, row[4])

    def test_zero_paid_is_exactly_the_normal_invoice(self):
        before = self.snapshot()
        done = post_invoice_with_payment(self.con, self.admin, self.request())
        after = self.snapshot()
        self.assertIsNone(done.payment)
        self.assertEqual(after["treasury_movements"], before["treasury_movements"])
        self.assertEqual(after["purchase_invoices"], before["purchase_invoices"] + 1)

    def test_paid_above_the_total_is_refused_and_nothing_is_written(self):
        self.fund()
        before = self.snapshot()
        with self.assertRaises(PurchaseError):
            post_invoice_with_payment(self.con, self.admin, self.request(), paid=TOTAL + 1, money_account="1130")
        self.assertEqual(self.snapshot(), before)

    def test_invalid_amounts_and_accounts_are_refused_and_nothing_is_written(self):
        self.fund()
        before = self.snapshot()
        for paid, account in ((-1, "1130"), (10.5, "1130"), (True, "1130"), (1000, None), (1000, "5240"),
                              (1000, "2110")):
            with self.subTest(paid=paid, account=account), self.assertRaises(PurchaseError):
                post_invoice_with_payment(self.con, self.admin, self.request(), paid=paid, money_account=account)
            self.assertEqual(self.snapshot(), before)

    def test_missing_treasury_permission_refuses_and_rolls_the_invoice_back(self):
        self.fund()
        buyer = self.buyer("purchases.post")
        self.assertFalse(users.has_permission(self.con, buyer, "treasury.manage"))
        before = self.snapshot()
        with self.assertRaises(PurchaseError):
            post_invoice_with_payment(self.con, buyer, self.request(), paid=1000, money_account="1130")
        self.assertEqual(self.snapshot(), before)
        post_invoice_with_payment(self.con, buyer, self.request())

    def test_missing_purchase_permission_refuses_before_any_write(self):
        buyer = self.buyer("treasury.manage")
        before = self.snapshot()
        with self.assertRaises(PurchaseError):
            post_invoice_with_payment(self.con, buyer, self.request(), paid=1000, money_account="1130")
        self.assertEqual(self.snapshot(), before)

    def test_unfunded_safe_payment_rolls_back_invoice_even_with_confirmation(self):
        before = self.snapshot()
        req = self.request()
        for confirmed in (False, True):
            with self.assertRaisesRegex(PurchaseError, "لا يكفي"):
                post_invoice_with_payment(self.con, self.admin, req, paid=1000,
                                          money_account="1130", confirmed=confirmed)
            self.assertEqual(self.snapshot(), before)
        self.assertEqual(ledger.account_balance(self.con, "1130"), 0)
        self.fund()
        done = post_invoice_with_payment(self.con, self.admin, req, paid=1000, money_account="1130")
        self.assertEqual(done.payment.amount, 1000)
        self.assertEqual(ledger.unbalanced_entries(self.con), [])

    def test_a_failure_after_the_invoice_posts_rolls_the_invoice_back(self):
        self.fund()
        before = self.snapshot()
        with mock.patch.object(treasury, "_post_locked", side_effect=RuntimeError("boom")), \
                self.assertRaises(RuntimeError):
            post_invoice_with_payment(self.con, self.admin, self.request(), paid=1000, money_account="1130")
        self.assertEqual(self.snapshot(), before)
        self.assertFalse(self.con.in_transaction)

    def test_replay_returns_the_same_documents_without_a_second_payment(self):
        self.fund()
        req = self.request()
        first = post_invoice_with_payment(self.con, self.admin, req, paid=7000, money_account="1130")
        again = post_invoice_with_payment(self.con, self.admin, req, paid=7000, money_account="1130")
        self.assertTrue(again.invoice.replayed and again.payment.replayed)
        self.assertEqual((again.invoice.id, again.payment.id), (first.invoice.id, first.payment.id))
        self.assertEqual(self.con.execute("SELECT count(*) FROM treasury_movements WHERE supplier_id=?",
                                          (self.sup,)).fetchone()[0], 1)

    def test_replay_with_a_different_payment_is_refused(self):
        self.fund()
        req = self.request()
        post_invoice_with_payment(self.con, self.admin, req, paid=7000, money_account="1130")
        before = self.snapshot()
        for paid, account in ((8000, "1130"), (7000, "1210"), (0, None)):
            with self.subTest(paid=paid), self.assertRaises(PurchaseError):
                post_invoice_with_payment(self.con, self.admin, req, paid=paid, money_account=account)
            self.assertEqual(self.snapshot(), before)

    def test_replay_of_an_unpaid_invoice_cannot_add_a_payment_later(self):
        self.fund()
        req = self.request()
        post_invoice_with_payment(self.con, self.admin, req)
        before = self.snapshot()
        with self.assertRaises(PurchaseError):
            post_invoice_with_payment(self.con, self.admin, req, paid=1000, money_account="1130")
        self.assertEqual(self.snapshot(), before)

    def test_replay_on_a_later_day_keeps_the_original_payment_date(self):
        from morv.infra import purchase_payment

        class Day(date):
            current = "2026-11-20"

            @classmethod
            def today(cls):
                return cls.fromisoformat(cls.current)

        self.fund(movement_date="2026-11-01")
        req = self.request()
        with mock.patch.object(purchase_payment, "date", Day):
            first = post_invoice_with_payment(self.con, self.admin, req, paid=7000, money_account="1130")
            Day.current = "2026-11-25"
            again = post_invoice_with_payment(self.con, self.admin, req, paid=7000, money_account="1130")
        self.assertEqual((again.payment.id, again.payment.replayed), (first.payment.id, True))
        self.assertEqual(self.con.execute("SELECT movement_date FROM treasury_movements WHERE id=?",
                                          (first.payment.id,)).fetchone()[0], "2026-11-20")


    def lock_through(self, day):
        period_lock.lock_period(self.con, self.admin, request_key=f"lock-{day}", through_date=day)

    def test_a_closed_period_refuses_invoice_and_payment_and_writes_nothing(self):
        self.fund()
        self.lock_through("2026-11-05")
        before = self.snapshot()
        for paid in (0, 1000):
            with self.subTest(paid=paid), self.assertRaises(PurchaseError) as caught:
                post_invoice_with_payment(self.con, self.admin, self.request(), paid=paid, money_account="1130")
            self.assertIn("مقفل", str(caught.exception))
            self.assertEqual(self.snapshot(), before)

    def test_a_payment_dated_inside_a_closed_period_is_refused_even_when_the_invoice_is_open(self):
        from morv.infra import purchase_payment

        class Day(date):
            @classmethod
            def today(cls):
                return cls.fromisoformat("2026-11-04")

        self.fund()
        self.lock_through("2026-11-05")
        before = self.snapshot()
        with mock.patch.object(purchase_payment, "date", Day), self.assertRaises(PurchaseError) as caught:
            post_invoice_with_payment(self.con, self.admin, self.request(invoice_date="2026-11-20"), paid=1000,
                                      money_account="1130")
        self.assertIn("مقفلة", str(caught.exception))
        self.assertEqual(self.snapshot(), before)

    def statement(self):
        return supplier_statement.statement(self.con, self.sup, "2026-11-01", date.today().isoformat())

    def test_wa9_statement_shows_the_invoice_the_payment_and_the_remaining_balance(self):
        self.fund()
        done = post_invoice_with_payment(self.con, self.admin, self.request(), paid=12000, money_account="1130")
        st = self.statement()
        invoice_row, payment_row = st.rows
        self.assertEqual((invoice_row.text, invoice_row.credit, invoice_row.debit), ("فاتورة شراء", TOTAL, 0))
        self.assertEqual((payment_row.doc, payment_row.text, payment_row.debit),
                         (done.payment.number, "سداد مورد", 12000))
        self.assertEqual((st.debit_total, st.credit_total, st.closing), (12000, TOTAL, TOTAL - 12000))
        self.assertEqual(st.closing, treasury.supplier_owed(self.con, self.sup))
        self.assertEqual(st.closing, -ledger.account_balance(self.con, "2110"))

    def test_wa9_statement_follows_a_supplier_return_and_a_payment_reversal(self):
        self.fund()
        done = post_invoice_with_payment(self.con, self.admin, self.request(), paid=12000, money_account="1130")
        line = self.con.execute("SELECT id FROM purchase_lines WHERE invoice_id=?", (done.invoice.id,)).fetchone()[0]
        purchase_returns.post_return(self.con, self.admin, request_key="return-0001", supplier_id=self.sup,
                                     lines=[ReturnLine(line, 1)], reason="مرتجع وهمي", return_date="2026-11-03")
        st = self.statement()
        returned = [r for r in st.rows if r.text == "مرتجع مورد"]
        self.assertEqual([(r.debit, r.credit) for r in returned], [(10000, 0)])
        self.assertEqual(st.closing, TOTAL - 12000 - 10000)
        treasury.reverse_movement(self.con, self.admin, request_key="rev-pay-0001", movement_id=done.payment.id,
                                  memo="عكس دفعة وهمية")
        st = self.statement()
        self.assertEqual((st.rows[-1].text, st.rows[-1].credit), ("عكس سداد مورد", 12000))
        self.assertEqual(st.closing, TOTAL - 10000)
        self.assertEqual(st.closing, treasury.supplier_owed(self.con, self.sup))
        self.assertEqual(st.closing, -ledger.account_balance(self.con, "2110"))
        self.assertEqual(ledger.unbalanced_entries(self.con), [])
        self.assertReconciled()

    def test_a_replay_after_the_payment_date_was_closed_is_refused_and_never_duplicates(self):
        from morv.infra import purchase_payment

        class Day(date):
            @classmethod
            def today(cls):
                return cls.fromisoformat("2026-11-03")

        self.fund(movement_date="2026-11-01")
        req = self.request()
        with mock.patch.object(purchase_payment, "date", Day):
            post_invoice_with_payment(self.con, self.admin, req, paid=7000, money_account="1130")
        self.lock_through("2026-11-05")
        before = self.snapshot()
        with self.assertRaises(PurchaseError):
            post_invoice_with_payment(self.con, self.admin, req, paid=7000, money_account="1130")
        self.assertEqual(self.snapshot(), before)


if __name__ == "__main__":
    unittest.main()
