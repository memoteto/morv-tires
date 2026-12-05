"""The shared EIR memo changes only speed: reviews equal the uncached ones in every state, refusals included."""
import shutil
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from morv.core import eir
from morv.core.sales_rules import Payment
from morv.infra import installments, interest_recognition, interest_review, ledger, sales, users
from morv.infra.db.bootstrap import open_main_db
from morv.infra.db.connection import transaction
from morv.infra.sales import SaleLineIn
from morv.infra.schedule_cache import SHARED, ScheduleCache

R = interest_review
THROUGH = ("2025-06-30", "2025-07-31", "2025-08-31", "2025-10-31", "2025-12-31", "2026-06-30")


class ReviewCacheEquivalenceTest(unittest.TestCase):
    def setUp(self):
        self.folder = Path(tempfile.mkdtemp(prefix="morv_rcache_"))
        self.con = open_main_db(self.folder / "test.db")
        self.addCleanup(shutil.rmtree, self.folder, True)
        self.addCleanup(self.con.close)
        SHARED.clear()
        self.admin = users.create_user(self.con, None, "rc_admin", "مدير وهمي", "Admin12345", "manager")
        self.customer = self.con.execute(
            "INSERT INTO customers (name,name_norm,mobile,credit_limit) VALUES ('عميل وهمي','عميل وهمي','01000000051',0) "
            "RETURNING id").fetchone()[0]
        self.service = self.con.execute(
            "INSERT INTO items (kind,code,name,name_norm,price_retail,price_wholesale,price_super) "
            "VALUES ('service','RC-SVC','خدمة وهمية','خدمه وهميه',1200000,1200000,1200000) RETURNING id").fetchone()[0]
        self.n = 0
        self.contracts = [self.contract(rate) for rate in (1500, 1500, 2400, 0 + 600)]

    def contract(self, rate):
        self.n += 1
        sale = sales.post_sale(self.con, self.admin, request_key=f"rc-sale-{self.n:04d}", customer_id=self.customer,
                               lines=[SaleLineIn(self.service, 1, 1200000)], payments=[Payment("installment", 1200000)],
                               sale_date="2025-07-10")
        return installments.post_contract(
            self.con, self.admin, request_key=f"rc-contract-{self.n:04d}", sale_id=sale.id, down=200000 + 1000 * self.n,
            rate_bp=rate, months=6 + self.n, first_due="2025-08-13", national_id="29001011201234", down_method="cash",
            contract_date="2025-07-13")

    def recognise(self, contract, period, day):
        return interest_recognition.recognise_month(self.con, self.admin, contract_id=contract.id, period=period,
                                                    entry_date=day)

    def assert_same(self):
        for through in THROUGH:
            with self.subTest(through=through):
                SHARED.clear()
                expected = R.review(self.con, through, schedule_cache={})       # the old behaviour: nothing shared
                cold = R.review(self.con, through)
                with patch.object(eir, "calculate", wraps=eir.calculate) as calculate:
                    warm = R.review(self.con, through)
                    self.assertEqual(calculate.call_count, 0)
                self.assertEqual(cold, expected)
                self.assertEqual(warm, expected)

    def test_nothing_recognised(self):
        self.assert_same()

    def test_partly_recognised_misdated_and_reversed_months(self):
        self.recognise(self.contracts[0], "2025-07", "2025-07-31")
        self.recognise(self.contracts[0], "2025-08", "2025-09-02")          # dated after its month
        self.recognise(self.contracts[1], "2025-07", "2025-07-31")
        from morv.infra import interest_reversal
        rec = self.con.execute("SELECT id FROM interest_recognitions WHERE contract_id=?",
                               (self.contracts[1].id,)).fetchone()[0]
        interest_reversal.reverse(self.con, self.admin, request_key="rc-reverse-0001", recognition_id=rec, reason="اختبار")
        self.assert_same()

    def test_a_returned_sale_is_still_refused_with_its_reason(self):
        sale_id, entry = self.con.execute("SELECT id, journal_entry_id FROM sales ORDER BY id LIMIT 1").fetchone()
        self.con.execute(
            "INSERT INTO sale_returns (number, request_key, payload_hash, sale_id, return_date, total, cost_total, reason, "
            "refund_method, journal_entry_id) VALUES ('RC-RET-1','rc-return-test','legacy',?,?,0,0,'synthetic','installment',?)",
            (sale_id, "2025-07-20", entry))
        self.assert_same()
        blocked = [i for i in R.review(self.con, "2025-12-31") if i.status == R.BLOCKED]
        self.assertEqual(len(blocked), 1)
        self.assertIn("مرتجع", blocked[0].reason)

    def test_a_changed_schedule_fingerprint_still_stops_recognition(self):
        contract = self.contracts[2]
        monthly = {m.period: m.interest for m in eir.calculate(
            self.con.execute("SELECT financed FROM installment_contracts WHERE id=?", (contract.id,)).fetchone()[0],
            "2025-07-13", self.con.execute("SELECT due_date, amount FROM installment_rows WHERE contract_id=? ORDER BY no",
                                           (contract.id,)).fetchall()).months}
        with transaction(self.con):
            entry = ledger.post_entry(self.con, self.admin, "2025-07-31", "interest_recognition", 900, "اختبار بصمة",
                                      [("2410", monthly["2025-07"], 0), (interest_recognition.INCOME_ACCOUNT, 0, monthly["2025-07"])])
            self.con.execute(
                "INSERT INTO interest_recognitions (id, contract_id, period, entry_date, amount, annual_rate, schedule_hash, "
                "journal_entry_id, user_id) VALUES (900, ?, '2025-07', '2025-07-31', ?, '0.1', ?, ?, ?)",
                (contract.id, monthly["2025-07"], "0" * 64, entry, self.admin.id))
        self.assert_same()
        reasons = [i.reason for i in R.review(self.con, "2025-12-31") if i.status == R.BLOCKED]
        self.assertTrue(any("جدول الفوائد تغيّر" in r for r in reasons), reasons)

    def test_a_cached_schedule_never_hides_a_later_ledger_change(self):
        R.review(self.con, "2025-12-31")                                   # warms the memo
        before = [i for i in R.review(self.con, "2025-12-31") if i.contract_id == self.contracts[0].id]
        self.recognise(self.contracts[0], "2025-07", "2025-07-31")         # the ledger moves; the schedule does not
        after = [i for i in R.review(self.con, "2025-12-31") if i.contract_id == self.contracts[0].id]
        self.assertEqual(len(after), len(before) - 1)
        self.assertNotIn("2025-07", [i.period for i in after])

    def test_concurrent_reviews_on_one_small_shared_memo_equal_the_serial_result(self):
        import threading
        expected = R.review(self.con, "2025-12-31", schedule_cache={})
        shared, results, errors = ScheduleCache(limit=2), [], []          # smaller than the contract count: constant eviction

        def run():
            con = open_main_db(self.folder / "test.db")
            try:
                for _ in range(3):
                    results.append(R.review(con, "2025-12-31", schedule_cache=shared))
            except BaseException as exc:                                  # noqa: BLE001 - surfaced by the assertion below
                errors.append(repr(exc))
            finally:
                con.close()

        threads = [threading.Thread(target=run) for _ in range(4)]
        for t in threads:
            t.start()
        for t in threads:
            t.join(120)
        self.assertEqual(errors, [])
        self.assertEqual(len(results), 12)
        self.assertTrue(all(r == expected for r in results))


class ScheduleCacheTest(unittest.TestCase):
    def test_it_is_a_bounded_lru_that_keeps_recent_entries(self):
        cache = ScheduleCache(limit=3)
        for i in range(3):
            cache[("k", i)] = i
        self.assertEqual(cache[("k", 0)], 0)                                # touching 0 makes 1 the oldest
        cache[("k", 3)] = 3
        self.assertEqual(len(cache), 3)
        self.assertNotIn(("k", 1), cache)
        self.assertIn(("k", 0), cache)

    def test_a_hit_returns_the_same_immutable_schedule_object_and_counts(self):
        cache = ScheduleCache(limit=2)
        schedule = eir.calculate(100000, "2026-01-10", [("2026-02-10", 60000), ("2026-03-10", 60000)])
        cache[(1,)] = schedule
        self.assertIs(cache[(1,)], schedule)
        self.assertEqual((cache.hits, cache.misses), (1, 0))

    def test_the_default_limit_matches_the_measured_memory_budget(self):
        from morv.infra.schedule_cache import DEFAULT_LIMIT
        self.assertEqual(SHARED.limit, DEFAULT_LIMIT)

    def test_a_lookup_never_fails_when_another_thread_evicts_between_check_and_read(self):
        import threading
        cache = ScheduleCache(limit=3)
        errors, stop = [], threading.Event()

        def churn(seed):
            i = seed
            while not stop.is_set():
                cache[("k", i % 40)] = i
                i += 7

        def read():
            try:
                for i in range(20000):
                    key = ("k", i % 40)
                    value = cache.get(key)
                    if value is None:
                        cache[key] = i
                    self.assertLessEqual(len(cache), 3)
            except BaseException as exc:                      # noqa: BLE001 - surfaced by the assertion below
                errors.append(repr(exc))

        writers = [threading.Thread(target=churn, args=(n,)) for n in range(3)]
        readers = [threading.Thread(target=read) for _ in range(4)]
        for t in writers + readers:
            t.start()
        for t in readers:
            t.join(60)
        stop.set()
        for t in writers:
            t.join(10)
        self.assertEqual(errors, [])
        self.assertTrue(all(not t.is_alive() for t in writers + readers))

    def test_the_old_check_then_read_pattern_does_fail_under_the_same_eviction(self):
        cache = ScheduleCache(limit=1)
        cache[("a",)] = 1
        self.assertIn(("a",), cache)
        cache[("b",)] = 2                                         # evicts "a" between the check and the read
        with self.assertRaises(KeyError):
            cache[("a",)]


if __name__ == "__main__":
    unittest.main()
