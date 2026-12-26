"""A draft suspended before midnight and resumed after it: dates, stock, entries and no duplicate posting."""
import unittest
from datetime import datetime
from unittest import mock

from morv.infra import drafts, inventory, sales
from morv.ui import pos_page, purchases_page  # noqa: F401 - loaded first so the simulated clock reaches them
from tests.draft_fixture import PurchaseFixture, ledger_rows, posted_signature
from tests.qt_app import require_qt
from tests.sim_clock import SimClock

EVENING = datetime(2026, 12, 25, 23, 50)
MORNING = datetime(2026, 12, 26, 0, 20)
DAY1, DAY2 = "2026-12-25", "2026-12-26"


@require_qt()
class MidnightResumeTest(PurchaseFixture):
    def setUp(self):
        super().setUp()
        self.clock = self.enterContext(SimClock(EVENING))

    def sell(self, page, tire=2):
        self.add(page, "tire", tire)
        self.add(page, "service", 1)
        page.pay1_received.setText("9999.00")

    def sale_dates(self):
        return {
            "sale": self.con.execute("SELECT sale_date FROM sales").fetchall(),
            "entries": self.con.execute("SELECT DISTINCT entry_date FROM journal_entries "
                                        "WHERE source_type IN ('sale','stock_issue')").fetchall(),
        }

    def test_a_sale_suspended_before_midnight_posts_dated_on_the_day_it_is_approved(self):
        page = self.page()
        self.sell(page)
        before = ledger_rows(self.con)
        self.assertTrue(page.drafts.suspend())
        self.assertEqual(ledger_rows(self.con), before)
        self.clock.set(MORNING)
        restarted = self.page()
        self.assertIn("00:20", restarted.sale_date.text())
        self.assertTrue(restarted.drafts.resume(restarted.drafts.others()[0].id))
        self.reviews.assert_not_called()
        restarted.post()
        self.assertIsNotNone(restarted.posted, restarted.notice.text())
        self.assertEqual(self.sale_dates(), {"sale": [(DAY2,)], "entries": [(DAY2,)]})
        self.assertEqual(self.con.execute("SELECT count(*) FROM sales").fetchone()[0], 1)
        self.assertEqual(drafts.list_mine(self.con, self.admin, "sale"), [])
        self.assertEqual(inventory.reconcile(self.con), [])

    def test_the_resumed_sale_equals_the_same_sale_made_without_a_draft(self):
        baseline = self.clone_db()
        from morv.ui.pos_page import PosPage
        from morv.ui.session import Session
        from morv.ui.widgets import dispose
        from morv.infra import users
        self.clock.set(MORNING)
        other = PosPage(Session(baseline, users.get_user(baseline, self.admin.id)))
        self.addCleanup(dispose, other, self.app)
        other.show()
        self.sell(other)
        other.post()
        self.assertIsNotNone(other.posted, other.notice.text())
        expected = posted_signature(baseline)

        self.clock.set(EVENING)
        page = self.page()
        self.sell(page)
        page.drafts.suspend()
        self.clock.set(MORNING)
        restarted = self.page()
        restarted.drafts.resume(restarted.drafts.others()[0].id)
        restarted.post()
        self.assertEqual(posted_signature(self.con), expected)

    def test_a_sale_posted_just_before_midnight_whose_draft_survived_is_never_posted_again(self):
        page = self.page()
        self.sell(page, 1)
        page.drafts.autosave()
        draft = drafts.list_mine(self.con, self.admin, "sale")[0]
        key = page._request_key
        self.clock.set(datetime(2026, 12, 25, 23, 59, 58))
        with mock.patch("morv.infra.drafts.delete", side_effect=OSError("disk gone")):
            page.post()
        self.assertIsNotNone(page.posted, page.notice.text())
        posted, rows = posted_signature(self.con), ledger_rows(self.con)
        self.clock.set(MORNING)
        restarted = self.page()
        with mock.patch("morv.ui.draft_ui.ask", return_value=False):
            self.assertFalse(restarted.drafts.resume(draft.id))
        self.assertEqual((posted_signature(self.con), ledger_rows(self.con)), (posted, rows))
        self.assertEqual(restarted._rows, [])
        # the engine, asked again with the same key the next day, refuses instead of posting twice
        with self.assertRaises(sales.SaleError):
            sales.post_sale(self.con, self.admin, request_key=key, customer_id=None,
                            lines=[sales.SaleLineIn(self.ids["tire"], 1, 150000)],
                            payments=[sales.Payment("cash", 150000, 150000, None)], sale_date=DAY2)
        self.assertEqual(self.con.execute("SELECT count(*) FROM sales").fetchone()[0], 1)

    def test_a_purchase_suspended_before_midnight_keeps_its_invoice_date_and_is_received_today(self):
        page = self.purchases_page()
        form = page.form_page
        self.fill_purchase(form, paid=False)
        self.assertEqual(form.inv_date.text(), DAY1)
        self.assertTrue(form.drafts.suspend())
        self.clock.set(MORNING)
        restarted = self.purchases_page()
        text = self.resume_first(restarted.form_page.drafts)
        self.assertIn("تاريخ الاستلام", text)
        restarted.form_page.post()
        self.assertIsNotNone(restarted.form_page.posted, restarted.form_page.notice.text())
        self.assertEqual(self.con.execute("SELECT invoice_date, received_date FROM purchase_invoices "
                                          "WHERE number = ?", (restarted.form_page.posted.number,)).fetchone(),
                         (DAY1, DAY2))
        self.assertEqual(self.con.execute("SELECT DISTINCT received_date FROM stock_lots "
                                          "WHERE id > 3").fetchall(), [(DAY2,)])
        self.assertEqual(self.con.execute("SELECT entry_date FROM journal_entries "
                                          "WHERE source_type='purchase_invoice' ORDER BY id DESC LIMIT 1").fetchone(),
                         (DAY2,))
        self.assertEqual(drafts.list_mine(self.con, self.admin, "purchase"), [])
        self.assertEqual(inventory.reconcile(self.con), [])

    def test_a_form_left_open_overnight_is_received_on_the_day_the_draft_is_resumed(self):
        page = self.purchases_page()
        form = page.form_page
        self.fill_purchase(form, paid=False)
        form.drafts.suspend()
        old_form = page.form_page          # the new empty form the suspension opened, stamped the evening before
        self.assertEqual(old_form._received_date, DAY1)
        self.clock.set(MORNING)
        old_form.drafts.resume(old_form.drafts.others()[0].id)
        resumed = page.form_page
        self.assertEqual(resumed._received_date, DAY2)
        self.assertIn(DAY2, resumed.recv_date.text())
        resumed.post()
        self.assertIsNotNone(resumed.posted, resumed.notice.text())
        self.assertEqual(self.con.execute("SELECT received_date FROM purchase_invoices "
                                          "ORDER BY id DESC LIMIT 1").fetchone(), (DAY2,))

    def resume_first(self, flow):
        self.assertTrue(flow.resume(flow.others()[0].id))
        return " | ".join(self.reviews.call_args.args[1]) if self.reviews.called else ""


if __name__ == "__main__":
    unittest.main()
