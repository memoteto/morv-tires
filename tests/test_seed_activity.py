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


if __name__ == "__main__":
    unittest.main()
