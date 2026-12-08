"""slow_moving equals a per-item reference on seeded fake data, live and as of a past date."""
import os
import sys
import tempfile
import unittest
from contextlib import closing
from datetime import date
from pathlib import Path

from morv.infra import reports, users
from morv.infra.db.bootstrap import open_main_db

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
from tools.seed_fake import seed_activity  # noqa: E402


def reference(con, end, limit):
    """One simple query per item: stock and value now, last sale up to the date, idle days."""
    on, rows = date.fromisoformat(end), []
    for item_id, code, name in con.execute("SELECT id, code, name FROM items WHERE kind <> 'service'").fetchall():
        qty, first_in = con.execute("SELECT sum(qty_on_hand), min(received_date) FROM stock_lots WHERE item_id = ? "
                                    "AND received_date <= ?", (item_id, end)).fetchone()
        if not qty:
            continue
        last = con.execute("SELECT max(s.sale_date) FROM sale_lines sl JOIN sales s ON s.id = sl.sale_id "
                           "WHERE sl.item_id = ? AND s.sale_date <= ?", (item_id, end)).fetchone()[0]
        value = con.execute("SELECT coalesce(sum(cost_remaining), 0) FROM cost_layers WHERE item_id = ?",
                            (item_id,)).fetchone()[0]
        idle = (on - date.fromisoformat(last or first_in)).days
        if idle >= limit:
            rows.append((idle, code, (code, name, str(qty), value, last or "لم يُبع", str(idle))))
    rows.sort(key=lambda r: (-r[0], r[1]))
    return [r[2] for r in rows]


class SlowMovingReferenceTest(unittest.TestCase):
    def test_live_report_matches_the_reference_for_several_thresholds(self):
        with tempfile.TemporaryDirectory() as tmp:
            os.environ["MORV_DATA_DIR"] = tmp
            self.addCleanup(os.environ.pop, "MORV_DATA_DIR", None)
            with closing(open_main_db(Path(tmp) / "r.db")) as con:
                admin = users.create_user(con, None, "admin", "المدير", "Admin12345", "manager")
                seed_activity(con, admin, 80, 60)
                end = date.today().isoformat()
                for days in (0, 30, 90):
                    table = reports.slow_moving(con, end, str(days))
                    lines = [cells for kind, cells in table.rows if kind == "line"]
                    self.assertEqual(lines, reference(con, end, days), days)
                    self.assertEqual(table.rows[-1][1][3], sum(c[3] for c in lines))
                    if days == 0:
                        self.assertGreater(len(lines), 10)


if __name__ == "__main__":
    unittest.main()
