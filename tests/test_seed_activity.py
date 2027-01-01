"""Fake activity seeding is deterministic, ties to the ledger and refuses non-empty databases."""
import os
import sys
import tempfile
import unittest
from contextlib import closing
from pathlib import Path

from morv.infra import reports, users
from morv.infra.db.bootstrap import open_main_db

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
from tools.bench_reports import SCENARIOS, measure, seed_adjustments, seed_dimensions, seed_documents  # noqa: E402
from tools.seed_fake import seed_activity  # noqa: E402


def _seeded(tmp, name):
    os.environ["MORV_DATA_DIR"] = tmp
    con = open_main_db(Path(tmp) / name)
    admin = users.create_user(con, None, "admin", "المدير", "Admin12345", "manager")
    seed_activity(con, admin, 60, 40)
    return con, admin


class SeedActivityTest(unittest.TestCase):
    def tearDown(self):
        os.environ.pop("MORV_DATA_DIR", None)

    def test_same_seed_gives_identical_report_and_tied_totals(self):
        with tempfile.TemporaryDirectory() as tmp:
            with closing(_seeded(tmp, "a.db")[0]) as a, closing(_seeded(tmp, "b.db")[0]) as b:
                ta = reports.sales_profit(a, "2026-01-01", "2026-12-31")
                tb = reports.sales_profit(b, "2026-01-01", "2026-12-31")
                self.assertEqual(ta.rows, tb.rows)
                self.assertGreater(len(ta.rows), 1)
                self.assertIn("يطابق", reports.purchases(a, "2026-01-01", "2026-12-31").subtitle)

    def test_refuses_a_database_that_already_has_items(self):
        with tempfile.TemporaryDirectory() as tmp:
            con, admin = _seeded(tmp, "c.db")
            with closing(con), self.assertRaises(SystemExit):
                seed_activity(con, admin, 5, 5)

    def test_benchmark_measures_every_scenario_with_sql_inside_total(self):
        with tempfile.TemporaryDirectory() as tmp:
            con, admin = _seeded(tmp, "d.db")
            with closing(con):
                seed_documents(con, admin, 12)
                seed_dimensions(con, admin, 12)
                seed_adjustments(con, admin, 12)
                for name in SCENARIOS:
                    m = measure(con, name, 3)
                    self.assertLessEqual(m["sql_median_ms"], m["total_median_ms"] + 1, name)
                    self.assertGreater(m["rows"], 0, name)


class SeedFakeMainTest(unittest.TestCase):
    """The command line opens the default shop folder, so it must not touch a shop holding real data."""

    def setUp(self):
        import tools.seed_fake as seed_fake
        self.seed_fake = seed_fake
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        os.environ["MORV_DATA_DIR"] = self.tmp.name
        self.addCleanup(os.environ.pop, "MORV_DATA_DIR", None)
        os.environ.pop("MORV_SEED_THROWAWAY", None)

    def _shop(self, with_item=True):
        with closing(open_main_db()) as con:
            users.create_user(con, None, "owner", "المالك", "Owner12345", "manager")
            if with_item:
                con.execute("INSERT INTO items(kind,code,name,name_norm,price_retail,price_wholesale,price_super)"
                            " VALUES('tire','REAL-1','real','real',1,1,1)")
                con.commit()

    def _counts(self):
        with closing(open_main_db()) as con:
            return tuple(con.execute(f"SELECT COUNT(*) FROM {t}").fetchone()[0] for t in ("customers", "items"))

    def test_refuses_a_shop_with_a_user_and_an_item_and_adds_nothing(self):
        self._shop()
        with self.assertRaises(SystemExit):
            self.seed_fake.main(["5", "5", "5"])
        self.assertEqual((0, 1), self._counts())

    def test_refuses_a_shop_with_only_a_user(self):
        self._shop(with_item=False)
        with self.assertRaises(SystemExit):
            self.seed_fake.main(["5", "5", "5"])
        self.assertEqual((0, 0), self._counts())

    def test_the_throwaway_flag_allows_a_shop_with_data(self):
        self._shop()
        self.assertEqual(0, self.seed_fake.main(["--throwaway", "5", "5", "5"]))
        self.assertEqual((5, 6), self._counts())

    def test_the_throwaway_env_allows_a_shop_with_data(self):
        self._shop()
        os.environ["MORV_SEED_THROWAWAY"] = "1"
        self.addCleanup(os.environ.pop, "MORV_SEED_THROWAWAY", None)
        self.assertEqual(0, self.seed_fake.main(["5", "5", "5"]))
        self.assertEqual((5, 6), self._counts())


if __name__ == "__main__":
    unittest.main()
