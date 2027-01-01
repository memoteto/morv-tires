"""The trade-in valuation cap: who may change it, and that every change is audited."""
import os
import shutil
import tempfile
import unittest
from pathlib import Path

from morv.infra import users
from morv.infra.db.bootstrap import open_main_db
from morv.ui.audit_display import detail_text

PERM = "sales.trade_in"


class TradeInCapAuditTest(unittest.TestCase):
    def setUp(self):
        self.dir = Path(tempfile.mkdtemp())
        os.environ["MORV_DATA_DIR"] = str(self.dir)
        self.con = open_main_db(self.dir / "c.db")
        self.admin = users.create_user(self.con, None, "admin", "المدير", "Admin12345", "manager")
        self.cashier = users.create_user(self.con, self.admin, "cash1", "كاشير", "Cash12345", "cashier")
        self.other = users.create_user(self.con, self.admin, "cash2", "كاشير ثان", "Cash12345", "cashier")

    def tearDown(self):
        self.con.close()
        os.environ.pop("MORV_DATA_DIR", None)
        shutil.rmtree(self.dir, ignore_errors=True)

    def permission_audit(self):
        return [r[0] for r in self.con.execute(
            "SELECT detail FROM audit_log WHERE action='user.permission' AND entity_id=? ORDER BY id",
            (self.cashier.id,))]

    def test_a_cap_change_is_audited_with_the_old_and_the_new_value(self):
        users.set_permission(self.con, self.admin, self.cashier.id, PERM, True, 150000)
        users.set_permission(self.con, self.admin, self.cashier.id, PERM, True, 90000)
        last_two = self.permission_audit()[-2:]
        self.assertEqual(last_two, [f"{PERM}=1 · الحد 0 → 150000", f"{PERM}=1 · الحد 150000 → 90000"])
        row = self.con.execute("SELECT username FROM audit_log WHERE action='user.permission' "
                               "ORDER BY id DESC LIMIT 1").fetchone()
        self.assertEqual(row[0], "admin")
        self.assertEqual(users.permission_limit(self.con, self.cashier, PERM), 90000)

    def test_a_change_without_a_cap_change_keeps_the_plain_detail(self):
        users.set_permission(self.con, self.admin, self.cashier.id, "sales.post", False)
        self.assertEqual(self.permission_audit()[-1], "sales.post=0")

    def test_the_audit_screen_shows_the_cap_as_money_and_the_discount_as_percent(self):
        shown = detail_text("user.permission", f"{PERM}=1 · الحد 0 → 150000")
        self.assertTrue(shown.startswith("استلام القديم وتقييمه وبيعه: سماح · الحد: من "))
        self.assertIn("1,500.00", shown)
        self.assertTrue(shown.endswith("ج.م"))
        self.assertIn("٪", detail_text("user.permission", "sales.discount=1 · الحد 0 → 5"))
        self.assertEqual(detail_text("user.permission", f"{PERM}=0"), "استلام القديم وتقييمه وبيعه: منع")

    def test_the_audit_and_the_cap_are_one_transaction(self):
        before = self.permission_audit()
        with self.assertRaises(users.AuthError):
            users.set_permission(self.con, self.cashier, self.other.id, PERM, True, 100)
        self.assertEqual(self.permission_audit(), before)
        self.assertEqual(users.permission_limit(self.con, self.other, PERM), 0)

    def test_editing_the_cap_needs_the_right_to_manage_users(self):
        with self.assertRaises(users.AuthError):
            users.set_permission(self.con, self.cashier, self.other.id, PERM, True, 100)
        self.assertEqual(users.configured_permission_limit(self.con, self.other, PERM), 0)

    def test_a_manager_cap_cannot_be_set_and_stays_unlimited(self):
        self.assertIsNone(users.permission_limit(self.con, self.admin, PERM))
