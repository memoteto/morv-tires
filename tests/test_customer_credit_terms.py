"""Credit limit, credit days and price tier are set only by an active manager (engine level)."""
import os
import shutil
import tempfile
import unittest
from dataclasses import replace
from pathlib import Path

from morv.core import security
from morv.infra import customers, users
from morv.infra.customers import Customer, CustomerError
from morv.infra.db.bootstrap import open_main_db

DEFAULTS = {"credit_limit": 0, "credit_days": 0, "price_level": "retail"}
SET = {"credit_limit": 250_000, "credit_days": 30, "price_level": "wholesale"}
RAISED = {"credit_limit": 900_000, "credit_days": 60, "price_level": "super"}
LOWERED = {"credit_limit": 100_000, "credit_days": 15, "price_level": "wholesale"}
MANAGER_ONLY = "المدير"


class _Shop(unittest.TestCase):
    def setUp(self):
        self.dir = Path(tempfile.mkdtemp())
        os.environ["MORV_DATA_DIR"] = str(self.dir)
        self.con = open_main_db(self.dir / "credit.db")
        self.admin = users.create_user(self.con, None, "admin", "المدير", "Admin12345", "manager")
        self.cashier = users.create_user(self.con, self.admin, "cash1", "كاشير", "Cash12345", "cashier")
        self.seq = 0

    def tearDown(self):
        self.con.close()
        os.environ.pop("MORV_DATA_DIR", None)
        shutil.rmtree(self.dir, ignore_errors=True)

    def card(self, **terms) -> Customer:
        self.seq += 1
        return Customer(None, f"عميل وهمي {self.seq}", f"0100000{self.seq:04d}", **terms)

    def terms(self, customer_id: int) -> dict:
        stored = customers.get(self.con, customer_id)
        return {name: getattr(stored, name) for name in DEFAULTS}

    def snapshot(self):
        return (self.con.execute("SELECT count(*) FROM customers").fetchone()[0],
                users.audit_rows(self.con, 1000))

    def detail(self, action: str, customer_id: int) -> str:
        rows = [r for r in users.audit_rows(self.con, 1000) if r[3] == action and r[5] == str(customer_id)]
        return rows[0][6]


class ManagerTermsTest(_Shop):
    def test_manager_sets_and_changes_every_term_up_and_down(self):
        made = customers.create(self.con, self.admin, self.card(**SET))
        self.assertEqual(self.terms(made.id), SET)
        for step in (RAISED, LOWERED, DEFAULTS):
            with self.subTest(step=step):
                customers.update(self.con, self.admin, replace(customers.get(self.con, made.id), **step))
                self.assertEqual(self.terms(made.id), step)

    def test_manager_changes_each_term_alone(self):
        made = customers.create(self.con, self.admin, self.card(**SET))
        for name, value in (("credit_limit", 999), ("credit_days", 7), ("price_level", "super"),
                            ("credit_limit", 0), ("credit_days", 0), ("price_level", "retail")):
            with self.subTest(name=name, value=value):
                current = customers.get(self.con, made.id)
                customers.update(self.con, self.admin, replace(current, **{name: value}))
                self.assertEqual(self.terms(made.id)[name], value)


class CashierTermsTest(_Shop):
    def test_cashier_creates_with_the_defaults(self):
        plain = customers.create(self.con, self.cashier, self.card())
        explicit = customers.create(self.con, self.cashier, self.card(**DEFAULTS))
        self.assertEqual(self.terms(plain.id), DEFAULTS)
        self.assertEqual(self.terms(explicit.id), DEFAULTS)

    def test_cashier_create_with_a_non_default_term_is_refused(self):
        for name, value in (*SET.items(), ("credit_limit", 1), ("credit_days", 1)):
            with self.subTest(name=name, value=value):
                before = self.snapshot()
                with self.assertRaisesRegex(CustomerError, MANAGER_ONLY):
                    customers.create(self.con, self.cashier, self.card(**{name: value}))
                self.assertEqual(self.snapshot(), before)

    def test_cashier_create_with_all_terms_changed_is_refused(self):
        before = self.snapshot()
        with self.assertRaisesRegex(CustomerError, MANAGER_ONLY):
            customers.create(self.con, self.cashier, self.card(**SET))
        self.assertEqual(self.snapshot(), before)

    def test_cashier_update_that_changes_a_term_is_refused(self):
        stored = customers.create(self.con, self.admin, self.card(**SET))
        attempts = (("credit_limit", 900_000), ("credit_limit", 0), ("credit_days", 60), ("credit_days", 0),
                    ("price_level", "super"), ("price_level", "retail"))
        for name, value in attempts:
            with self.subTest(name=name, value=value):
                before = self.snapshot()
                with self.assertRaisesRegex(CustomerError, MANAGER_ONLY):
                    customers.update(self.con, self.cashier, replace(stored, **{name: value}))
                self.assertEqual(self.terms(stored.id), SET)
                self.assertEqual(self.snapshot(), before)

    def test_cashier_update_that_keeps_the_terms_works(self):
        stored = customers.create(self.con, self.admin, self.card(**SET))
        changed = replace(customers.get(self.con, stored.id), address="عنوان وهمي", notes="ملاحظة وهمية")
        customers.update(self.con, self.cashier, changed)
        after = customers.get(self.con, stored.id)
        self.assertEqual((after.address, after.notes), ("عنوان وهمي", "ملاحظة وهمية"))
        self.assertEqual(self.terms(stored.id), SET)
        detail = self.detail("customer.update", stored.id)
        for label in ("فئة السعر", "مدة السداد", "حد الآجل"):
            self.assertNotIn(label, detail)

    def test_no_other_permission_unlocks_the_terms(self):
        trusted = users.create_user(self.con, self.admin, "trusted", "موثوق", "Trusted12345", "cashier")
        for perm in security.PERMISSIONS:
            users.set_permission(self.con, self.admin, trusted.id, perm, True)
        self.assertFalse(trusted.is_manager)
        stored = customers.create(self.con, self.admin, self.card(**SET))
        with self.assertRaisesRegex(CustomerError, MANAGER_ONLY):
            customers.create(self.con, trusted, self.card(**SET))
        with self.assertRaisesRegex(CustomerError, MANAGER_ONLY):
            customers.update(self.con, trusted, replace(stored, price_level="super"))
        self.assertEqual(self.terms(stored.id), SET)

    def test_a_manager_made_into_a_cashier_loses_the_right_even_with_a_stale_session_copy(self):
        second = users.create_user(self.con, self.admin, "boss2", "مدير ثانٍ", "Boss123456", "manager")
        stored = customers.create(self.con, second, self.card())
        users.set_role(self.con, self.admin, second.id, "cashier")
        self.assertTrue(second.is_manager)
        for who in (second, users.get_user(self.con, second.id)):
            with self.subTest(stale=who is second):
                with self.assertRaisesRegex(CustomerError, MANAGER_ONLY):
                    customers.update(self.con, who, replace(stored, credit_limit=5))
                with self.assertRaisesRegex(CustomerError, MANAGER_ONLY):
                    customers.create(self.con, who, self.card(price_level="super"))
        self.assertEqual(self.terms(stored.id), DEFAULTS)


class CreditDaysCeilingTest(_Shop):
    def legacy(self, days=400):
        """A card that already holds more than the ceiling, as older data may."""
        made = customers.create(self.con, self.admin, self.card())
        self.con.execute("UPDATE customers SET credit_days=? WHERE id=?", (days, made.id))
        return customers.get(self.con, made.id)

    def test_create_above_the_ceiling_is_refused_and_the_ceiling_itself_is_allowed(self):
        before = self.snapshot()
        with self.assertRaisesRegex(CustomerError, "365"):
            customers.create(self.con, self.admin, self.card(credit_days=366))
        self.assertEqual(self.snapshot(), before)
        made = customers.create(self.con, self.admin, self.card(credit_days=365))
        self.assertEqual(self.terms(made.id)["credit_days"], 365)

    def test_update_to_a_value_above_the_ceiling_is_refused(self):
        made = customers.create(self.con, self.admin, self.card(credit_days=30))
        with self.assertRaisesRegex(CustomerError, "365"):
            customers.update(self.con, self.admin, replace(made, credit_days=366))
        self.assertEqual(self.terms(made.id)["credit_days"], 30)

    def test_stored_value_above_the_ceiling_is_kept_by_other_edits(self):
        stored = self.legacy()
        for who in (self.admin, self.cashier):
            with self.subTest(who=who.username):
                customers.update(self.con, who, replace(stored, address=f"عنوان {who.username}"))
                self.assertEqual(self.terms(stored.id)["credit_days"], 400)

    def test_lowering_is_allowed_and_raising_is_not(self):
        stored = self.legacy()
        with self.assertRaisesRegex(CustomerError, "365"):
            customers.update(self.con, self.admin, replace(stored, credit_days=401))
        self.assertEqual(self.terms(stored.id)["credit_days"], 400)
        customers.update(self.con, self.admin, replace(stored, credit_days=365))
        self.assertEqual(self.terms(stored.id)["credit_days"], 365)
        self.con.execute("UPDATE customers SET credit_days=400 WHERE id=?", (stored.id,))
        customers.update(self.con, self.admin, replace(customers.get(self.con, stored.id), credit_days=300))
        self.assertEqual(self.terms(stored.id)["credit_days"], 300)


class TermsAuditTest(_Shop):
    def test_update_audit_records_days_old_to_new_with_the_other_terms(self):
        made = customers.create(self.con, self.admin, self.card())
        customers.update(self.con, self.admin, replace(made, **SET))
        detail = self.detail("customer.update", made.id)
        self.assertIn("مدة السداد 0 → 30", detail)
        self.assertIn("حد الآجل 0 → 250000", detail)
        self.assertIn("قطاعي → جملة", detail)

    def test_update_audit_records_only_the_changed_days(self):
        made = customers.create(self.con, self.admin, self.card(**SET))
        customers.update(self.con, self.admin, replace(customers.get(self.con, made.id), credit_days=10))
        detail = self.detail("customer.update", made.id)
        self.assertIn("مدة السداد 30 → 10", detail)
        self.assertNotIn("حد الآجل", detail)
        self.assertNotIn("فئة السعر", detail)

    def test_update_audit_keeps_the_limit_as_the_last_part_for_the_display(self):
        made = customers.create(self.con, self.admin, self.card())
        customers.update(self.con, self.admin, replace(made, **SET))
        self.assertRegex(self.detail("customer.update", made.id), r"حد الآجل \d+ → \d+$")

    def test_create_audit_holds_no_terms_when_all_are_default(self):
        made = customers.create(self.con, self.cashier, self.card())
        self.assertEqual(self.detail("customer.create", made.id), f"{made.name} · {made.mobile}")

    def test_create_audit_records_only_the_non_default_terms(self):
        days_only = customers.create(self.con, self.admin, self.card(credit_days=30))
        detail = self.detail("customer.create", days_only.id)
        self.assertIn("مدة السداد 0 → 30", detail)
        self.assertNotIn("حد الآجل", detail)
        self.assertNotIn("فئة السعر", detail)
        every = customers.create(self.con, self.admin, self.card(**SET))
        detail = self.detail("customer.create", every.id)
        for part in ("فئة السعر قطاعي → جملة", "مدة السداد 0 → 30", "حد الآجل 0 → 250000"):
            self.assertIn(part, detail)
        self.assertRegex(detail, r"حد الآجل \d+ → \d+$")


if __name__ == "__main__":
    unittest.main()
