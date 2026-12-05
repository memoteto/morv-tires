"""The trial launcher refuses existing data and seeds reconciled fake business documents."""
import os
import tempfile
import unittest
from pathlib import Path

from morv.infra import ledger, setup, users
from morv.infra.db.bootstrap import open_main_db
from tools import try_ux


class TryUxTest(unittest.TestCase):
    def test_seeds_login_stock_cash_and_refuses_a_second_run(self):
        with tempfile.TemporaryDirectory() as tmp:
            self.addCleanup(os.environ.pop, "MORV_DATA_DIR", None)
            try_ux.prepare(Path(tmp))
            con = open_main_db(Path(tmp) / "morv_tires.db")
            try:
                self.assertTrue(setup.is_complete(con))
                self.assertEqual(ledger.account_balance(con, "1110"), 350_000)
                stock = dict(con.execute("SELECT i.code, sum(l.qty_on_hand) FROM stock_lots l "
                                         "JOIN items i ON i.id=l.item_id GROUP BY i.code").fetchall())
                self.assertEqual(stock, {"BT-TRY": 2, "TR-TRY": 4})
                self.assertEqual(users.count_users(con), 1)
            finally:
                con.close()
            with self.assertRaises(SystemExit):
                try_ux.prepare(Path(tmp))

    def test_refuses_a_nonempty_directory_before_opening_it(self):
        from unittest.mock import patch

        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp)
            marker = path / "untouched.txt"
            marker.write_text("do not modify", encoding="utf-8")
            with patch("morv.infra.db.bootstrap.open_main_db") as opened:
                with self.assertRaises(SystemExit):
                    try_ux.prepare(path)
                opened.assert_not_called()
            self.assertEqual(marker.read_text(encoding="utf-8"), "do not modify")
            self.assertEqual(list(path.iterdir()), [marker])

    def test_rich_demo_matches_documents_ledger_and_stock(self):
        from morv.infra import dashboard_view, global_search, inventory, reports
        from tools.bench_ux import measure

        with tempfile.TemporaryDirectory() as tmp:
            self.addCleanup(os.environ.pop, "MORV_DATA_DIR", None)
            try_ux.prepare(Path(tmp), activity=True)
            con = open_main_db(Path(tmp) / "morv_tires.db")
            try:
                from datetime import date
                day = date.today().isoformat()
                admin = users.list_users(con)[0]
                view = dashboard_view.get(con, today=day, by=admin, include_alerts=False)
                self.assertEqual((view.sales_total, view.sales_count), (100000, 2))
                self.assertEqual(view.sales_total, reports.daily_sales(con, day, day).rows[-1][1][4])
                self.assertEqual(view.collected_total, -20000)
                self.assertEqual(dict(view.pay_today),
                                 {"cash": -200000, "card": 100000, "transfer": 50000, "wallet": 30000})
                self.assertEqual(view.cash_balance, 770000)
                self.assertEqual((view.due_count, view.due_amount), (1, 40000))
                self.assertEqual(ledger.account_balance(con, "2340"), -30000)
                self.assertEqual(ledger.account_balance(con, "1310"), 150000)
                self.assertEqual(ledger.account_balance(con, "1320"), 160000)
                self.assertEqual(ledger.account_balance(con, "1410"), 600000)
                self.assertEqual(inventory.reconcile(con), [])
                self.assertEqual(ledger.unbalanced_entries(con), [])
                self.assertEqual(ledger.incomplete_entries(con), [])
                self.assertEqual(con.execute("SELECT count(*) FROM sales").fetchone()[0], 4)
                print("UX05 small fixture dashboard:", measure(lambda: dashboard_view.get(
                    con, today=day, by=admin, include_alerts=False), 20), flush=True)
                self.assertTrue(global_search.search(con, admin, "BT-TRY"))
                print("UX05 small fixture search:", measure(lambda: global_search.search(
                    con, admin, "BT-TRY"), 20), flush=True)
            finally:
                con.close()


if __name__ == "__main__":
    unittest.main()
