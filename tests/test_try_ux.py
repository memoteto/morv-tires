"""The trial launcher seeds only an empty throwaway directory, with data the guidance dialogs need."""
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


if __name__ == "__main__":
    unittest.main()
