"""Final reversals batch: supplier-return gap end to end, opening reversal of stopped parties, new reversals."""
import os
import shutil
import tempfile
import sqlite3
import unittest
import unittest.mock
from datetime import date, timedelta
from pathlib import Path

from morv.core import eir
from morv.infra import (customer_receipts, inventory, items, opening_balances, purchase_returns, purchase_view, reports,
                        supplier_statement, treasury, users)
from morv.infra.db.bootstrap import open_main_db
from morv.core.old_goods import TradeIn
from morv.infra.items import Item
from morv.infra.opening_balances import OpeningLine
from morv.infra.purchase_returns import ReturnLine
from tests.test_opening_balances import OpeningBase
from tests.test_purchasing import Base


class SupplierReturnGapEndToEndTest(Base):
    def line_id(self):
        return self.con.execute("SELECT max(id) FROM purchase_lines").fetchone()[0]

    def test_a_two_invoice_return_gap_is_one_unallocated_figure_the_ledger_views_agree_on(self):
        a = self.buy(self.tire, 3, 100000)
        la = self.line_id()
        b = self.buy(self.tire, 4, 100000)
        lb = self.line_id()
        r = purchase_returns.post_return(
            self.con, self.admin, request_key="fin-ret-0001", supplier_id=self.sup,
            lines=[ReturnLine(la, 1), ReturnLine(lb, 2)], reason="عيب", return_date="2026-11-10",
            settlement_amount=270000, settlement_reason="خصم متفق عليه")
        owed = treasury.supplier_owed(self.con, self.sup)
        self.assertEqual(owed, a.total + b.total - 270000)
        va, vb = (purchase_view.get_invoice(self.con, i.id) for i in (a, b))
        # book values with the document's gap named once, never split between the two invoices
        self.assertEqual((va.returned, vb.returned, va.unallocated_difference, vb.unallocated_difference),
                         (100000, 200000, -30000, -30000))
        self.assertEqual((va.total - va.returned) + (vb.total - vb.returned) - va.unallocated_difference, owed)
        self.assertEqual(supplier_statement.statement(self.con, self.sup, "2026-11-01", "2026-11-30").closing, owed)
        rows = reports.purchase_returns(self.con, "2026-11-01", "2026-11-30").rows
        self.assertEqual([c for k, c in rows if k == "total"][-1][4:7], (270000, 300000, -30000))
        purchase_returns.reverse_return(self.con, self.admin, request_key="fin-rev-0001", return_id=r.id, reason="رفض")
        va, vb = (purchase_view.get_invoice(self.con, i.id) for i in (a, b))
        self.assertEqual((va.returned, vb.returned, va.unallocated_difference, vb.unallocated_difference),
                         (0, 0, 0, 0))
        self.assertEqual(treasury.supplier_owed(self.con, self.sup), a.total + b.total)


class OpeningReversalOfStoppedPartiesTest(OpeningBase):
    def test_reversal_is_not_blocked_by_parties_or_items_stopped_after_posting(self):
        tire = self.con.execute(
            "INSERT INTO items (kind, code, name, name_norm, price_retail, price_wholesale, price_super) "
            "VALUES ('tire','TR-1','TR-1','tr-1',50000,50000,50000) RETURNING id").fetchone()[0]
        lines = [ln for ln in self.lines() if not (ln.kind == "partner_capital" and ln.partner_id == self.p1.id)]
        lines += [OpeningLine("partner_capital", 250000 + 300000, partner_id=self.p1.id),
                  OpeningLine("inventory", item_id=tire, qty=10, unit_cost=30000, dot="2024")]
        doc = self.post(lines)
        self.con.execute("UPDATE customers SET active=0")
        self.con.execute("UPDATE suppliers SET active=0")
        self.con.execute("UPDATE partners SET active=0")
        self.con.execute("UPDATE items SET active=0")
        opening_balances.reverse_opening(self.con, self.admin, request_key="fin-orev-0001", opening_id=doc.id,
                                         reason="تصحيح قبل التشغيل")
        for code in ("1110", "1310", "1410", "2110", "3500", self.p1.capital_account, self.p2.account):
            self.assertEqual(self.bal(code), 0, code)
        self.assertEqual((customer_receipts.customer_balance(self.con, self.cust),
                          treasury.supplier_owed(self.con, self.sup), inventory.on_hand(self.con, tire)), (0, 0, 0))
        self.assertIsNone(opening_balances.current(self.con))


class LegacyCodeBarcodeTwinTest(unittest.TestCase):
    def setUp(self):
        self.dir = Path(tempfile.mkdtemp())
        os.environ["MORV_DATA_DIR"] = str(self.dir)
        self.con = open_main_db(self.dir / "i.db")
        self.admin = users.create_user(self.con, None, "admin", "المدير", "Admin12345", "manager")

    def tearDown(self):
        self.con.close()
        os.environ.pop("MORV_DATA_DIR", None)
        shutil.rmtree(self.dir, ignore_errors=True)

    def make(self, code, barcode="", name="صنف وهمي"):
        return items.create(self.con, self.admin,
                            Item(None, "accessory", code, name, barcode=barcode, brand="G", price_retail=10000))

    def test_a_legacy_code_barcode_twin_does_not_block_editing_other_fields(self):
        first = self.make("AB-100", barcode="6221234567890")
        second = self.make("OTHER-1", name="صنف ثان")
        # a twin that predates the cross check: the second item's code equals the first item's barcode
        self.con.execute("UPDATE items SET code='6221234567890' WHERE id=?", (second.id,))
        edited = items.get(self.con, second.id)
        edited.notes = "ملاحظة جديدة"
        edited.price_retail = 12000
        self.assertEqual(items.update(self.con, self.admin, edited).notes, "ملاحظة جديدة")
        # setting a value that creates a twin is still refused
        self.make("FOURTH-1", barcode="ZZ-9999", name="صنف رابع")
        third = self.make("THIRD-1", name="صنف ثالث")
        third.code = "ZZ-9999"
        with self.assertRaisesRegex(items.ItemError, "الكود مطابق لباركود الصنف"):
            items.update(self.con, self.admin, third)
        first_again = items.get(self.con, first.id)
        first_again.barcode = "THIRD-1"
        with self.assertRaisesRegex(items.ItemError, "الباركود مطابق لكود الصنف"):
            items.update(self.con, self.admin, first_again)


from morv.core.old_goods import OldGoodsError
from morv.infra import (cash_closing, dashboard_view, installment_report, installment_view, installments, interest_review,
                        ledger, old_goods, party_account, period_lock, profit, settings)
from morv.infra.installments import ContractError
from tests import test_defective_stage2b, test_installment_payments, test_old_goods


class _InstalmentBase(unittest.TestCase):
    PaymentTest = test_installment_payments.PaymentTest
    setUp, tearDown, pay, balance = PaymentTest.setUp, PaymentTest.tearDown, PaymentTest.pay, PaymentTest.balance

    def reverse(self, payment, key="rev-ip-0001", reason="خطأ في الإدخال", by=None):
        return installments.reverse_payment(self.con, by or self.admin, request_key=key, payment_id=payment.id,
                                            reason=reason)


class InstalmentCollectionReversalTest(_InstalmentBase):
    def paid_total(self):
        return sum(r[0] for r in self.con.execute("SELECT sum(amount) FROM installment_line_events GROUP BY row_id"))

    def test_the_reversal_undoes_the_collection_without_touching_the_receipt(self):
        first = self.pay()
        receipt = tuple(self.con.execute("SELECT * FROM installment_payments WHERE id=?", (first.id,)).fetchone())
        cash, receivable = self.balance("1110"), self.balance("1320")
        done = self.reverse(first)
        self.assertEqual((self.balance("1110"), self.balance("1320")), (cash - first.amount, receivable + first.amount))
        self.assertEqual(tuple(self.con.execute("SELECT * FROM installment_payments WHERE id=?", (first.id,)).fetchone()),
                         receipt)
        self.assertEqual(sum(r[4] for r in installments.remaining_rows(self.con, self.contract.id)),
                         sum(r[2] for r in self.rows) + self.con.execute(
                             "SELECT coalesce(sum(tax), 0) FROM installment_rows WHERE contract_id=?",
                             (self.contract.id,)).fetchone()[0])
        view = installment_view.collection_view(self.con, self.contract.id, "2026-11-14")
        self.assertEqual(sum(r.paid for r in view.rows), 0)
        self.assertEqual(self.paid_total(), 0)
        self.assertTrue(done.number.startswith("IPR-"))
        self.assertEqual(ledger.unbalanced_entries(self.con), [])
        with self.assertRaises(sqlite3.DatabaseError):
            self.con.execute("DELETE FROM installment_payment_reversals")

    def test_a_second_reversal_a_changed_replay_and_a_missing_right_are_refused(self):
        first = self.pay()
        self.reverse(first)
        with self.assertRaisesRegex(ContractError, "معكوس سابقًا"):
            self.reverse(first, key="rev-ip-0002")
        self.assertTrue(self.reverse(first).replayed)
        with self.assertRaisesRegex(ContractError, "بمحتوى مختلف"):
            self.reverse(first, reason="سبب آخر")
        second = self.pay(payment_date=date.today().isoformat())
        with self.assertRaisesRegex(ContractError, "صلاحية"):
            self.reverse(second, key="rev-ip-0003", by=self.cashier)
        with self.assertRaisesRegex(ContractError, "سبب"):
            self.reverse(second, key="rev-ip-0004", reason=" ")
        with self.assertRaisesRegex(ContractError, "غير موجود"):
            installments.reverse_payment(self.con, self.admin, request_key="rev-ip-0005", payment_id=999,
                                         reason="خطأ")

    def test_an_earlier_collection_can_be_reversed_while_a_later_one_stays(self):
        first = self.pay()
        second = self.pay(amount=self.rows[1][2], payment_date="2026-11-20")
        self.reverse(first)
        left = {r[1]: r[4] for r in installments.remaining_rows(self.con, self.contract.id)}
        self.assertIn(1, left)
        self.assertNotIn(2, left)
        self.assertEqual(second.amount, self.rows[1][2])

    def test_a_collection_whose_cash_has_left_the_drawer_is_refused_and_writes_nothing(self):
        first = self.pay()
        expense = self.con.execute("SELECT code FROM accounts WHERE code LIKE '5%' AND postable=1 ORDER BY code LIMIT 1").fetchone()[0]
        self.con.execute("BEGIN")
        ledger.post_entry(self.con, self.admin, "2026-11-15", "treasury_movement", 990, "سحب وهمي",
                          [(expense, self.balance("1110"), 0), ("1110", 0, self.balance("1110"))])
        self.con.execute("COMMIT")
        before = self.con.execute("SELECT count(*) FROM journal_entries").fetchone()[0]
        with self.assertRaisesRegex(ContractError, "رصيد الحساب"):
            self.reverse(first)
        self.assertEqual(self.con.execute("SELECT count(*) FROM journal_entries").fetchone()[0], before)
        self.assertEqual(self.con.execute("SELECT count(*) FROM installment_payment_reversals").fetchone()[0], 0)

    def test_reports_and_the_account_follow_the_reversal_on_its_own_date(self):
        first = self.pay()
        today = date.today().isoformat()
        self.reverse(first)
        aging = reports.installment_aging
        self.assertLess(aging(self.con, "2026-11-30").rows[-1][1][-1], aging(self.con, today).rows[-1][1][-1])
        collections = reports.collections(self.con, "2026-11-01", today)
        self.assertIn("يطابق الدفتر", collections.subtitle)
        by_day = {row[0]: row[2] for kind, row in collections.rows if kind == "line"}
        self.assertEqual((by_day["2026-11-14"], by_day[today]), (first.amount, -first.amount))
        efficiency = installment_report.efficiency(self.con, "2026-11-01", today)
        self.assertEqual(efficiency.all_paid, 0)
        self.assertIn("يطابق الدفتر", reports.installment_efficiency(self.con, "2026-11-01", today).subtitle)
        page = party_account.page(self.con, self.admin, "customer", self.cust)
        self.assertEqual(page.metrics[1], self.balance("1320"))
        kinds = {r.kind: r for r in page.records}
        self.assertTrue(kinds["installment_receipt"].reversed)
        self.assertEqual(kinds["installment_receipt_reversal"].variant, "reversal")
        self.assertEqual(customer_receipts.installment_balance(self.con, self.cust), self.balance("1320"))

    def test_a_recollection_dated_before_the_reversal_is_refused_and_reports_never_double_count(self):
        first = self.pay()
        today = date.today().isoformat()
        self.reverse(first)
        before = self.con.execute("SELECT count(*) FROM installment_payments").fetchone()[0]
        with self.assertRaisesRegex(ContractError, "يسبق تاريخ عكس تحصيل سابق"):
            self.pay(amount=first.amount, payment_date="2026-11-20")
        self.assertEqual(self.con.execute("SELECT count(*) FROM installment_payments").fetchone()[0], before)
        again = self.pay(amount=first.amount, payment_date=today)
        self.assertEqual(again.amount, first.amount)
        for end in ("2026-11-30", today):
            paid = sum(row[2] for kind, row in reports.collections(self.con, "2026-11-01", end).rows if kind == "line")
            self.assertEqual(paid, first.amount)
        self.assertEqual(sum(r.paid for r in installment_view.collection_view(self.con, self.contract.id,
                                                                              "2026-11-30").rows), first.amount)

    def test_a_reversed_receipt_is_not_offered_for_sending(self):
        first = self.pay()
        self.pay()
        self.reverse(first)
        listed = installment_view.payment_receipts(self.con, self.admin, self.contract.id)
        self.assertEqual([r.id for r in listed], [first.id + 1])


class OldGoodsSaleReversalTest(unittest.TestCase):
    OldGoodsTest = test_old_goods.OldGoodsTest
    setUp, tearDown, bal, sell = OldGoodsTest.setUp, OldGoodsTest.tearDown, OldGoodsTest.bal, OldGoodsTest.sell

    def resell(self, price=2500, key="og-sale-0001"):
        self.sell()
        held = old_goods.stock(self.con)[0]
        return held, old_goods.sell(self.con, self.admin, request_key=key, lines=[(held.id, 1, price)], method="cash",
                                    sale_date="2026-11-15")

    def test_the_reversal_mirrors_the_entry_and_puts_the_item_back_on_the_shelf(self):
        held, done = self.resell()
        stock_before_sale = (self.bal("1420"), old_goods.totals(self.con)["value"])
        self.assertEqual(old_goods.stock(self.con), [])
        cash = self.bal("1110")
        rev = old_goods.reverse_sale(self.con, self.admin, request_key="og-rev-0001", sale_id=done.id, reason="خطأ")
        self.assertEqual((self.bal("4150"), self.bal("5130"), self.bal("1420"), self.bal("1110")),
                         (0, 0, held.value, cash - done.total))
        shelf = old_goods.stock(self.con)
        self.assertEqual([(r.id, r.qty, r.value) for r in shelf], [(held.id, held.qty, held.value)])
        self.assertTrue(rev.number.startswith("OGR-"))
        self.assertEqual(stock_before_sale[0], 0)
        self.assertEqual(ledger.unbalanced_entries(self.con), [])
        with self.assertRaises(sqlite3.DatabaseError):
            self.con.execute("UPDATE old_goods_sale_reversals SET reason='x'")

    def test_a_second_reversal_and_a_changed_replay_are_refused_and_it_can_be_resold_once(self):
        held, done = self.resell()
        old_goods.reverse_sale(self.con, self.admin, request_key="og-rev-0001", sale_id=done.id, reason="خطأ")
        with self.assertRaisesRegex(OldGoodsError, "معكوس سابقًا"):
            old_goods.reverse_sale(self.con, self.admin, request_key="og-rev-0002", sale_id=done.id, reason="خطأ")
        self.assertTrue(old_goods.reverse_sale(self.con, self.admin, request_key="og-rev-0001", sale_id=done.id,
                                               reason="خطأ").replayed)
        with self.assertRaisesRegex(OldGoodsError, "بمحتوى مختلف"):
            old_goods.reverse_sale(self.con, self.admin, request_key="og-rev-0001", sale_id=done.id, reason="غيره")
        again = old_goods.sell(self.con, self.admin, request_key="og-sale-0009", lines=[(held.id, 1, 2600)],
                               method="cash", sale_date=date.today().isoformat())
        self.assertEqual((again.total, again.cost_total), (2600, held.value))
        self.assertEqual(old_goods.stock(self.con), [])

    def test_a_resale_dated_before_the_reversal_of_the_earlier_one_is_refused(self):
        held, done = self.resell()
        old_goods.reverse_sale(self.con, self.admin, request_key="og-rev-date1", sale_id=done.id, reason="خطأ")
        with self.assertRaisesRegex(OldGoodsError, "يسبق تاريخ عكس بيع سابق"):
            old_goods.sell(self.con, self.admin, request_key="og-sale-date1", lines=[(held.id, 1, 2600)],
                           method="cash", sale_date="2026-11-16")
        self.assertEqual(len(old_goods.stock(self.con)), 1)
        again = old_goods.sell(self.con, self.admin, request_key="og-sale-date2", lines=[(held.id, 1, 2600)],
                               method="cash", sale_date=date.today().isoformat())
        self.assertFalse(again.replayed)

    def test_rights_and_missing_documents_are_checked(self):
        _held, done = self.resell()
        with self.assertRaisesRegex(OldGoodsError, "صلاحية"):
            old_goods.reverse_sale(self.con, None, request_key="og-rev-0003", sale_id=done.id, reason="خطأ")
        with self.assertRaisesRegex(OldGoodsError, "غير موجود"):
            old_goods.reverse_sale(self.con, self.admin, request_key="og-rev-0004", sale_id=999, reason="خطأ")
        with self.assertRaisesRegex(OldGoodsError, "سبب"):
            old_goods.reverse_sale(self.con, self.admin, request_key="og-rev-0005", sale_id=done.id, reason="")

    def test_resale_after_a_reversal_leaves_the_stock_account_equal_to_the_stock_value(self):
        self.sell(trade=[TradeIn("battery", "بطاريات قديمة", 3, 1000)], cash=9000)
        held = old_goods.stock(self.con)[0]
        done = [old_goods.sell(self.con, self.admin, request_key=f"og-split-000{n}", lines=[(held.id, 1, 900)],
                               method="cash", sale_date="2026-11-15") for n in range(3)]
        self.assertEqual(sorted(d.cost_total for d in done), [333, 333, 334])
        old_goods.reverse_sale(self.con, self.admin, request_key="og-rev-split1", sale_id=done[0].id, reason="خطأ")
        old_goods.sell(self.con, self.admin, request_key="og-split-0009", lines=[(held.id, 1, 900)], method="cash",
                       sale_date=date.today().isoformat())
        self.assertEqual(old_goods.totals(self.con)["value"], 0)
        self.assertEqual(self.bal("1420"), 0)

    def test_repeated_resale_and_reversal_of_parts_never_makes_the_old_stock_negative(self):
        self.sell(trade=[TradeIn("battery", "بطاريات قديمة", 6, 2)], cash=9998)    # six units worth two piasters
        held = old_goods.stock(self.con)[0]
        today = date.today().isoformat()
        n = 0

        def sell_one():
            nonlocal n
            n += 1
            return old_goods.sell(self.con, self.admin, request_key=f"og-part-s{n:03d}", lines=[(held.id, 1, 900)],
                                  method="cash", sale_date=today)

        def reverse(sale):
            nonlocal n
            n += 1
            old_goods.reverse_sale(self.con, self.admin, request_key=f"og-part-r{n:03d}", sale_id=sale.id, reason="خطأ")

        a, b, c = sell_one(), sell_one(), sell_one()
        reverse(a)
        d = sell_one()
        reverse(b)
        e = sell_one()                         # three live sales of one piaster each used to take 3 of the 2 left
        self.assertLessEqual(sum(x.cost_total for x in (c, d, e)), 2)
        self.assertGreaterEqual(old_goods.totals(self.con)["value"], 0)
        self.assertEqual(self.bal("1420"), old_goods.totals(self.con)["value"])

    def test_the_old_item_can_be_given_back_to_the_customer_once_its_resale_is_reversed(self):
        held, done = self.resell()
        sale_id = self.con.execute("SELECT sale_id FROM sale_trade_ins WHERE id=?", (held.id,)).fetchone()[0]
        self.assertFalse(old_goods.return_choice(self.con, sale_id)[1])
        old_goods.reverse_sale(self.con, self.admin, request_key="og-rev-0006", sale_id=done.id, reason="خطأ")
        self.assertTrue(old_goods.return_choice(self.con, sale_id)[1])

    def test_vat_and_the_dashboard_follow_the_reversal(self):
        self.sell()
        settings.put(self.con, "tax.enabled", "1")
        held = old_goods.stock(self.con)[0]
        done = old_goods.sell(self.con, self.admin, request_key="og-sale-0003", lines=[(held.id, 1, 2280)],
                              method="cash", sale_date="2026-11-15")
        today = date.today().isoformat()
        old_goods.reverse_sale(self.con, self.admin, request_key="og-rev-0007", sale_id=done.id, reason="خطأ")
        self.assertEqual(self.bal("2350"), 0)
        table = reports.vat(self.con, "2026-11-01", today)
        lines = {row[0]: row[1] for kind, row in table.rows if kind == "line"}
        self.assertEqual(lines["ضريبة بيع القديم"], 0)
        self.assertNotIn("لا يطابق", table.subtitle)
        days = dashboard_view._sales_days(self.con, "2026-11-15", today)
        self.assertEqual((sum(v[0] for v in days.values()), sum(v[1] for v in days.values())), (0, 0))
        self.assertEqual(days["2026-11-15"], (2280, 1))


class DefectiveReturnListNameTest(test_defective_stage2b.Base):
    def test_the_supplier_return_list_names_the_item_as_the_purchase_line_did(self):
        before = purchase_returns.returnable_defective(self.con, self.sup)[0][2]
        self.con.execute("UPDATE items SET name = 'اسم جديد بعد الترحيل'")
        after = purchase_returns.returnable_defective(self.con, self.sup)[0][2]
        self.assertEqual(after, before)
        self.assertNotEqual(after, "اسم جديد بعد الترحيل")


class _LockedBase:
    """Closes the till and locks the ledger through a day, with interest recognised first."""

    def lock_through(self, day, key):
        interest_review.post_ready(self.con, self.admin, interest_review.review(self.con, day))
        book = cash_closing.book_snapshot(self.con)[1]
        cash_closing.close_day(self.con, self.admin, request_key=f"close-{key}", closing_date=day, counted=book,
                               expected_book=book)
        return period_lock.lock_period(self.con, self.admin, request_key=f"lock-{key}", through_date=day)

    def ledger_through(self, day):
        return self.con.execute(
            "SELECT e.id, e.entry_date, e.source_type, l.account_code, l.debit, l.credit FROM journal_entries e "
            "JOIN journal_lines l ON l.entry_id = e.id WHERE e.entry_date <= ? ORDER BY e.id, l.line_no", (day,)).fetchall()

    def counts(self, *tables):
        return [self.con.execute(f"SELECT count(*) FROM {t}").fetchone()[0] for t in ("journal_entries", *tables)]


class CollectionReversalUnderLockTest(_LockedBase, _InstalmentBase):
    def share_profit(self, through):
        a = treasury.add_partner(self.con, self.admin, "الشريك الأول").id
        b = treasury.add_partner(self.con, self.admin, "الشريك الثاني").id
        profit.set_shares(self.con, self.admin, request_key="shares-0001", effective_from="2026-11-01",
                          shares=[(a, 5000), (b, 5000)], memo="محضر وهمي")

    def test_the_reversal_posts_today_beyond_the_lock_and_no_locked_or_distributed_figure_moves(self):
        first = self.pay()
        yesterday = (date.today() - timedelta(days=1)).isoformat()
        self.share_profit(yesterday)
        self.lock_through(yesterday, "0001")
        preview = profit.preview(self.con, yesterday)
        profit.distribute(self.con, self.admin, request_key="dist-0001", through_date=yesterday,
                          amount=preview.max_amount, memo="توزيع وهمي")
        distributed = self.con.execute("SELECT * FROM profit_distributions").fetchall()
        self.assertTrue(distributed)
        locked, recognised = self.ledger_through(yesterday), self.con.execute("SELECT * FROM interest_recognitions").fetchall()
        done = self.reverse(first)
        entry = self.con.execute("SELECT entry_date FROM journal_entries WHERE source_type='installment_payment_reversal' "
                                 "AND source_id=?", (done.id,)).fetchone()[0]
        self.assertEqual(entry, date.today().isoformat())
        self.assertEqual(self.ledger_through(yesterday), locked)
        self.assertEqual(self.con.execute("SELECT * FROM interest_recognitions").fetchall(), recognised)
        self.assertEqual(self.con.execute("SELECT * FROM profit_distributions").fetchall(), distributed)

    def test_a_lock_can_never_cover_today_so_a_reversal_dated_today_always_lands_outside_it(self):
        self.pay()
        with self.assertRaisesRegex(period_lock.LockError, "يوم سابق"):
            self.lock_through(date.today().isoformat(), "0002")


class OldGoodsSaleReversalUnderLockTest(_LockedBase, unittest.TestCase):
    OldGoodsTest = test_old_goods.OldGoodsTest
    setUp, tearDown, bal, sell = OldGoodsTest.setUp, OldGoodsTest.tearDown, OldGoodsTest.bal, OldGoodsTest.sell
    resell = OldGoodsSaleReversalTest.resell

    def test_the_reversal_posts_today_beyond_the_lock_and_leaves_the_locked_period_untouched(self):
        held, done = self.resell()
        yesterday = (date.today() - timedelta(days=1)).isoformat()
        self.lock_through(yesterday, "0003")
        locked = self.ledger_through(yesterday)
        value = old_goods.totals(self.con)["value"]
        rev = old_goods.reverse_sale(self.con, self.admin, request_key="og-rev-0002", sale_id=done.id, reason="خطأ")
        entry = self.con.execute("SELECT entry_date FROM journal_entries WHERE source_type=? AND source_id=?",
                                 ("old_goods_sale_reversal", rev.id)).fetchone()
        self.assertEqual(entry[0], date.today().isoformat())
        self.assertEqual(self.ledger_through(yesterday), locked)
        self.assertEqual(old_goods.totals(self.con)["value"], value + held.value)


class UnpriceableContractStaysBlockedTest(_InstalmentBase):
    def test_a_contract_whose_interest_cannot_be_computed_is_blocked_with_a_reason_and_never_posted(self):
        today = date.today().isoformat()
        with unittest.mock.patch.object(eir, "calculate", side_effect=eir.EirError("جدول لا يُحتسب")) as calculate:
            # A previous test may have cached this same schedule, bypassing the injected failure.
            items = interest_review.review(self.con, today, schedule_cache={})
            calculate.assert_called()
            blocked = [i for i in items if i.contract_id == self.contract.id]
            self.assertTrue(blocked)
            self.assertTrue(all(i.status == interest_review.BLOCKED and i.amount is None and i.reason
                                for i in blocked))
            result = interest_review.post_ready(self.con, self.admin, items)
        self.assertEqual(self.con.execute("SELECT count(*) FROM interest_recognitions").fetchone()[0], 0)
        self.assertEqual(result.posted, 0)
