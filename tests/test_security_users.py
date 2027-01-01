"""Password, recovery-key, user, login and audit-trail tests."""
import os
import shutil
import tempfile
import unittest
from datetime import datetime, timedelta
from pathlib import Path

from morv.core import security
from morv.infra import users
from morv.infra.db.bootstrap import open_main_db


class SecurityTest(unittest.TestCase):
    def test_password_hash_roundtrip(self):
        h1, h2 = security.hash_password("Secret123"), security.hash_password("Secret123")
        self.assertNotEqual(h1, h2)
        self.assertTrue(security.verify_password("Secret123", h1))
        self.assertFalse(security.verify_password("secret123", h1))
        self.assertFalse(security.verify_password("Secret123", "garbage"))
        with self.assertRaises(ValueError):
            security.hash_password("short")

    def test_recovery_key_format(self):
        k = security.new_recovery_key()
        parts = k.split("-")
        self.assertEqual(len(parts), 6)
        self.assertTrue(all(len(p) == 4 for p in parts))
        self.assertFalse(any(c in k for c in "0O1I"))
        self.assertEqual(security.normalize_recovery_key(k.lower().replace("-", " ")), k)
        self.assertEqual(security.normalize_recovery_key(k.replace("A", "a")), k)
        with self.assertRaises(ValueError):
            security.normalize_recovery_key("ABCD-1234")

    def test_backup_password_policy(self):
        self.assertIsNotNone(security.check_backup_password("short1"))
        self.assertIsNotNone(security.check_backup_password("onlylettersxx"))
        self.assertIsNone(security.check_backup_password("Morv-Tires-2026"))

    def test_strength(self):
        self.assertEqual(security.password_strength(""), 0)
        self.assertEqual(security.password_strength("abcdefgh"), 2)
        self.assertEqual(security.password_strength("abcdefgh1234"), 4)


class UsersTest(unittest.TestCase):
    def setUp(self):
        self.dir = Path(tempfile.mkdtemp())
        os.environ["MORV_DATA_DIR"] = str(self.dir)
        self.con = open_main_db(self.dir / "u.db")
        self.admin = users.create_user(self.con, None, "admin", "المدير", "Admin12345", "manager")

    def tearDown(self):
        self.con.close()
        os.environ.pop("MORV_DATA_DIR", None)
        shutil.rmtree(self.dir, ignore_errors=True)

    def test_create_and_login(self):
        u = users.login(self.con, "admin", "Admin12345")
        self.assertTrue(u.is_manager)
        with self.assertRaises(users.AuthError):
            users.login(self.con, "admin", "wrong")
        with self.assertRaises(users.AuthError):
            users.login(self.con, "nobody", "x")
        actions = [r[3] for r in users.audit_rows(self.con)]
        self.assertEqual(actions[:3], ["login.failed", "login.failed", "login.ok"])
        self.assertIn("user.create", actions)

    def test_audit_filters_apply_before_pagination_and_keep_history(self):
        cashier = users.create_user(self.con, self.admin, "cashier", "Cashier", "Cashier12345", "cashier")
        for i in range(205):
            self.con.execute(
                "INSERT INTO audit_log(at,username,action,entity,entity_id,detail) VALUES (?,?,?,?,?,?)",
                ("2026-11-10 23:59:59", "cashier", "sale.post", "sale", str(i), f"SI-{i:06d} literal%"))
        for i in range(210):
            users.audit(self.con, self.admin, "purchase.post", "purchase_invoice", i, f"PI-{i:06d}")
        self.con.execute(
            "INSERT INTO audit_log(at,action,entity_id,detail) VALUES "
            "('2026-11-11 00:00:00','unknown.audit','reference-only','literal%')")
        before = users.audit_rows(self.con, 1000)
        filters = dict(username=cashier.username, action="sale.post", start="2026-11-10", end="2026-11-10",
                       query="literal%")
        first = users.audit_rows(self.con, 200, **filters)
        second = users.audit_rows(self.con, 200, before_id=first[-1][0], **filters)
        self.assertEqual((len(first), len(second)), (200, 5))
        self.assertEqual([r[5] for r in first + second], [str(i) for i in reversed(range(205))])
        self.assertEqual(users.audit_rows(self.con, query="si-000003", **{k: v for k, v in filters.items()
                                                                        if k != "query"})[0][5], "3")
        self.assertEqual(len(users.audit_rows(self.con, query="reference-only", action="unknown.audit")), 1)
        self.assertEqual(users.audit_rows(self.con, query="literal_"), [])
        self.assertEqual(len(users.audit_rows(self.con, username="", action="unknown.audit")), 1)
        self.assertEqual(users.audit_rows(self.con, action="unknown.audit", end="2026-11-10"), [])
        names, actions = users.audit_filter_choices(self.con)
        self.assertIn("cashier", names)
        self.assertIn("", names)
        self.assertIn("unknown.audit", actions)
        with self.assertRaises(ValueError):
            users.audit_rows(self.con, start="2026-11-11", end="2026-11-10")
        with self.assertRaises(ValueError):
            users.audit_rows(self.con, start="invalid")
        self.assertEqual(users.audit_rows(self.con, 1000), before)

    def test_lockout_after_five_failures(self):
        for _ in range(4):
            with self.assertRaises(users.AuthError):
                users.login(self.con, "admin", "bad")
        with self.assertRaisesRegex(users.AuthError, "إيقاف الدخول"):
            users.login(self.con, "admin", "bad")
        with self.assertRaisesRegex(users.AuthError, "موقوف مؤقتًا"):
            users.login(self.con, "admin", "Admin12345")
        future = datetime.now() + timedelta(minutes=security.LOCK_MINUTES + 1)
        users._now = lambda: future
        try:
            self.assertEqual(users.login(self.con, "admin", "Admin12345").username, "admin")
        finally:
            users._now = datetime.now

    def test_failed_login_does_not_reveal_whether_the_user_exists(self):
        with self.assertRaises(users.AuthError) as unknown:
            users.login(self.con, "nobody", "bad-password-1")
        with self.assertRaises(users.AuthError) as known:
            users.login(self.con, "admin", "bad-password-1")
        self.assertEqual(str(unknown.exception), str(known.exception))

    def test_unknown_login_name_is_not_written_to_the_audit_trail(self):
        typed = "Secret-Pass-9"                       # a password typed into the username field
        with self.assertRaises(users.AuthError):
            users.login(self.con, typed, "whatever")
        details = " ".join(r[6] or "" for r in users.audit_rows(self.con, 100))
        self.assertNotIn(typed, details)
        self.assertEqual(users.audit_rows(self.con, 100, action="login.failed")[0][2], None)

    def test_duplicate_username_and_validation(self):
        with self.assertRaisesRegex(users.AuthError, "مستخدم من قبل"):
            users.create_user(self.con, self.admin, "ADMIN", "آخر", "Pass12345", "cashier")
        with self.assertRaises(users.AuthError):
            users.create_user(self.con, self.admin, "ab", "قصير", "Pass12345", "cashier")
        with self.assertRaises(users.AuthError):
            users.create_user(self.con, self.admin, "karim", "كريم", "short", "cashier")
        self.assertEqual(users.count_users(self.con), 1)

    def test_last_manager_protected(self):
        with self.assertRaisesRegex(users.AuthError, "مدير واحد"):
            users.set_role(self.con, self.admin, self.admin.id, "cashier")
        with self.assertRaisesRegex(users.AuthError, "حسابك الحالي"):
            users.set_active(self.con, self.admin, self.admin.id, False)
        second = users.create_user(self.con, self.admin, "boss2", "مدير ثانٍ", "Boss123456", "manager")
        users.set_active(self.con, second, self.admin.id, False)   # now another manager is active
        with self.assertRaisesRegex(users.AuthError, "صلاحية"):
            users.set_active(self.con, self.admin, second.id, False)
        delegate = users.create_user(self.con, second, "delegate", "Delegate", "Delegate123", "cashier")
        users.set_permission(self.con, second, delegate.id, "users.manage", True)
        with self.assertRaisesRegex(users.AuthError, "مدير واحد"):
            users.set_active(self.con, delegate, second.id, False)
        with self.assertRaisesRegex(users.AuthError, "مدير واحد"):
            users.set_role(self.con, delegate, second.id, "cashier")
        self.assertTrue(users.get_user(self.con, second.id).active)
        self.assertEqual(users.get_user(self.con, second.id).role, "manager")

    def test_permissions(self):
        c = users.create_user(self.con, self.admin, "karim", "كريم", "Karim12345", "cashier")
        self.assertEqual(users.permissions(self.con, self.admin), set(security.PERMISSIONS))
        self.assertEqual(users.permissions(self.con, c), {"customers.manage", "sales.post", "purchases.rfq.view",
                                                          "purchases.rfq.approve", "sales.quote.view", "sales.quote.manage",
                                                          "sales.trade_in"})
        users.set_permission(self.con, self.admin, c.id, "backup.restore", True)
        self.assertTrue(users.has_permission(self.con, c, "backup.restore"))
        users.set_permission(self.con, self.admin, c.id, "backup.restore", False)
        self.assertFalse(users.has_permission(self.con, c, "backup.restore"))
        with self.assertRaises(users.AuthError):
            users.set_permission(self.con, self.admin, c.id, "sale.void", True)

    def test_session_permission_grant_and_revoke(self):
        from morv.ui.session import Session

        cashier = users.create_user(self.con, self.admin, "cashier", "Cashier", "Cash12345", "cashier")
        session = Session(self.con, cashier)
        users.set_permission(self.con, self.admin, cashier.id, "items.manage", True)
        self.assertTrue(session.can("items.manage"))
        users.set_permission(self.con, self.admin, cashier.id, "items.manage", False)
        self.assertFalse(session.can("items.manage"))

    def test_promoted_session_uses_current_role_and_limit(self):
        from morv.ui.session import Session

        cashier = users.create_user(self.con, self.admin, "cashier", "Cashier", "Cash12345", "cashier")
        session = Session(self.con, cashier)
        users.set_role(self.con, self.admin, cashier.id, "manager")
        self.assertEqual(users.get_user(self.con, cashier.id).role, "manager")
        self.assertEqual(users.permissions(self.con, session.user), set(security.PERMISSIONS))
        self.assertIsNone(users.permission_limit(self.con, session.user, "sales.discount"))

    def test_demoted_session_uses_current_role_and_limit(self):
        from morv.ui.session import Session

        manager = users.create_user(self.con, self.admin, "manager2", "Manager", "Boss12345", "manager")
        session = Session(self.con, manager)
        users.set_role(self.con, self.admin, manager.id, "cashier")
        self.assertEqual(users.get_user(self.con, manager.id).role, "cashier")
        with self.subTest(check="effective permissions"):
            self.assertEqual(users.permissions(self.con, session.user), security.ROLE_DEFAULTS["cashier"])
            self.assertFalse(session.can("users.manage"))
        with self.subTest(check="discount limit"):
            self.assertEqual(users.permission_limit(self.con, session.user, "sales.discount"), 0)

    def test_demoted_manager_write_is_refused_without_changes(self):
        manager = users.create_user(self.con, self.admin, "manager2", "Manager", "Boss12345", "manager")
        cashier = users.create_user(self.con, self.admin, "cashier", "Cashier", "Cash12345", "cashier")
        users.set_role(self.con, self.admin, manager.id, "cashier")
        before = users.permissions(self.con, cashier)
        audit_before = users.audit_rows(self.con)
        with self.subTest(check="authorization"), self.assertRaises(users.AuthError):
            users.set_permission(self.con, manager, cashier.id, "items.manage", True)
        with self.subTest(check="target unchanged"):
            self.assertEqual(users.permissions(self.con, cashier), before)
            self.assertEqual(users.audit_rows(self.con), audit_before)

    def test_inactive_account_has_no_effective_permissions(self):
        from morv.ui.session import Session

        for role in ("cashier", "manager"):
            with self.subTest(role=role):
                user = users.create_user(self.con, self.admin, role + "2", role, "Test12345", role)
                session = Session(self.con, user)
                original = users.permissions(self.con, user)
                users.set_active(self.con, self.admin, user.id, False)
                self.assertFalse(users.get_user(self.con, user.id).active)
                with self.subTest(check="permissions"):
                    self.assertEqual(users.permissions(self.con, session.user), set())
                    self.assertFalse(session.can("sales.post"))
                with self.subTest(check="limit"):
                    self.assertEqual(users.permission_limit(self.con, session.user, "sales.discount"), 0)
                users.set_active(self.con, self.admin, user.id, True)
                self.assertEqual(users.permissions(self.con, session.user), original)

    def test_missing_account_has_no_effective_permissions(self):
        from dataclasses import replace

        missing = replace(self.admin, id=-1)
        with self.subTest(check="permission"):
            self.assertFalse(users.has_permission(self.con, missing, "users.manage"))
        with self.subTest(check="limit"):
            self.assertEqual(users.permission_limit(self.con, missing, "sales.discount"), 0)
        with self.subTest(check="require"), self.assertRaises(users.AuthError):
            users.require(self.con, missing, "users.manage")

    def test_inactive_user_cannot_change_own_password(self):
        cashier = users.create_user(self.con, self.admin, "cashier", "Cashier", "Cash12345", "cashier")
        users.set_active(self.con, self.admin, cashier.id, False)
        before = users.audit_rows(self.con)
        with self.subTest(check="password change"), self.assertRaises(users.AuthError):
            users.change_own_password(self.con, cashier, "Cash12345", "NewPass12345")
        with self.subTest(check="audit unchanged"):
            self.assertEqual(users.audit_rows(self.con), before)
        users.set_active(self.con, self.admin, cashier.id, True)
        self.assertEqual(users.login(self.con, "cashier", "Cash12345").id, cashier.id)

    def test_inactive_configuration_is_preserved(self):
        cashier = users.create_user(self.con, self.admin, "cashier", "Cashier", "Cash12345", "cashier")
        users.set_permission(self.con, self.admin, cashier.id, "sales.discount", True, 5)
        before = users.permissions(self.con, cashier)
        users.set_active(self.con, self.admin, cashier.id, False)
        self.assertEqual(users.permissions(self.con, cashier), set())
        self.assertEqual(users.configured_permissions(self.con, cashier), before)
        self.assertEqual(users.configured_permission_limit(self.con, cashier, "sales.discount"), 5)
        self.assertEqual(users.permission_limit(self.con, cashier, "sales.discount"), 0)
        users.set_active(self.con, self.admin, cashier.id, True)
        self.assertEqual(users.permissions(self.con, cashier), before)
        self.assertEqual(users.permission_limit(self.con, cashier, "sales.discount"), 5)

    def test_manager_check_reads_current_role_and_activity(self):
        manager = users.create_user(self.con, self.admin, "manager2", "Manager", "Boss12345", "manager")
        self.assertTrue(users.is_active_manager(self.con, manager))
        users.set_role(self.con, self.admin, manager.id, "cashier")
        self.assertFalse(users.is_active_manager(self.con, manager))
        users.set_role(self.con, self.admin, manager.id, "manager")
        users.set_active(self.con, self.admin, manager.id, False)
        self.assertFalse(users.is_active_manager(self.con, manager))
        self.assertEqual(users.configured_permissions(self.con, manager), set(security.PERMISSIONS))
        self.assertIsNone(users.configured_permission_limit(self.con, manager, "sales.discount"))

    def test_password_change(self):
        with self.assertRaises(users.AuthError):
            users.change_own_password(self.con, self.admin, "wrong", "NewPass12345")
        with self.assertRaisesRegex(users.AuthError, "تختلف"):   # found in the owner's testing
            users.change_own_password(self.con, self.admin, "Admin12345", "Admin12345")
        users.change_own_password(self.con, self.admin, "Admin12345", "NewPass12345")
        self.assertEqual(users.login(self.con, "admin", "NewPass12345").id, self.admin.id)
        c = users.create_user(self.con, self.admin, "karim", "كريم", "Karim12345", "cashier")
        users.set_password(self.con, self.admin, c.id, "Temp123456", must_change=True)
        self.assertTrue(users.login(self.con, "karim", "Temp123456").must_change_pw)


if __name__ == "__main__":
    unittest.main()


class DelegatedUserAdminTest(unittest.TestCase):
    """A non-manager holding users.manage must not be able to become or control a manager."""

    def setUp(self):
        self.dir = Path(tempfile.mkdtemp())
        os.environ["MORV_DATA_DIR"] = str(self.dir)
        self.con = open_main_db(self.dir / "d.db")
        self.admin = users.create_user(self.con, None, "admin", "المدير", "Admin12345", "manager")
        self.delegate = users.create_user(self.con, self.admin, "delegate", "مفوض", "Delegate123", "cashier")
        users.set_permission(self.con, self.admin, self.delegate.id, "users.manage", True)
        self.victim = users.create_user(self.con, self.admin, "karim", "كريم", "Karim12345", "cashier")

    def tearDown(self):
        self.con.close()
        os.environ.pop("MORV_DATA_DIR", None)
        shutil.rmtree(self.dir, ignore_errors=True)

    def test_cannot_promote_self_or_others_to_manager(self):
        with self.assertRaises(users.AuthError):
            users.set_role(self.con, self.delegate, self.delegate.id, "manager")
        with self.assertRaises(users.AuthError):
            users.set_role(self.con, self.delegate, self.victim.id, "manager")
        with self.assertRaises(users.AuthError):
            users.create_user(self.con, self.delegate, "newboss", "مدير جديد", "Newboss1234", "manager")
        self.assertEqual(users.get_user(self.con, self.delegate.id).role, "cashier")

    def test_cannot_reset_manager_password_or_deactivate_manager(self):
        second = users.create_user(self.con, self.admin, "boss2", "مدير ثانٍ", "Boss123456", "manager")
        with self.assertRaises(users.AuthError):
            users.set_password(self.con, self.delegate, self.admin.id, "Attacker12345")
        with self.assertRaises(users.AuthError):
            users.set_active(self.con, self.delegate, second.id, False)
        with self.assertRaises(users.AuthError):
            users.set_role(self.con, self.delegate, second.id, "cashier")
        self.assertEqual(users.login(self.con, "admin", "Admin12345").id, self.admin.id)

    def test_cannot_grant_more_than_it_holds(self):
        with self.assertRaises(users.AuthError):
            users.set_permission(self.con, self.delegate, self.victim.id, "backup.restore", True)
        with self.assertRaises(users.AuthError):
            users.set_permission(self.con, self.delegate, self.delegate.id, "backup.restore", True)
        with self.assertRaises(users.AuthError):
            users.set_permission(self.con, self.delegate, self.victim.id, "users.manage", True)
        self.assertFalse(users.has_permission(self.con, self.victim, "backup.restore"))

    def test_create_scope(self):
        users.set_permission(self.con, self.admin, self.delegate.id, "sales.post", False)
        self.assertFalse(users.has_permission(self.con, self.delegate, "sales.post"))
        count = users.count_users(self.con)
        audit_before = users.audit_rows(self.con)
        with self.assertRaises(users.AuthError):
            users.create_user(self.con, self.delegate, "scope_test", "اختبار", "Scope12345", "cashier")
        self.assertEqual(users.count_users(self.con), count)
        self.assertEqual(users.audit_rows(self.con), audit_before)

    def test_role_scope(self):
        users.set_permission(self.con, self.admin, self.delegate.id, "sales.post", False)
        users.set_permission(self.con, self.admin, self.victim.id, "sales.post", False)
        self.assertFalse(users.has_permission(self.con, self.delegate, "sales.post"))
        before = users.configured_permissions(self.con, self.victim)
        audit_before = users.audit_rows(self.con)
        with self.assertRaises(users.AuthError):
            users.set_role(self.con, self.delegate, self.victim.id, "cashier")
        self.assertEqual(users.configured_permissions(self.con, self.victim), before)
        self.assertFalse(users.has_permission(self.con, self.victim, "sales.post"))
        self.assertEqual(users.audit_rows(self.con), audit_before)

    def test_role_reset_still_allowed_with_full_template(self):
        users.set_permission(self.con, self.admin, self.victim.id, "sales.post", False)
        users.set_role(self.con, self.delegate, self.victim.id, "cashier")
        self.assertEqual(users.permissions(self.con, self.victim), security.ROLE_DEFAULTS["cashier"])

    def test_can_still_manage_ordinary_users(self):
        users.set_permission(self.con, self.delegate, self.victim.id, "sales.post", False)
        users.set_password(self.con, self.delegate, self.victim.id, "Karim54321", must_change=True)
        users.set_active(self.con, self.delegate, self.victim.id, False)
        made = users.create_user(self.con, self.delegate, "sara", "سارة", "Sara123456", "cashier")
        self.assertEqual(made.role, "cashier")

    def test_manager_keeps_full_control(self):
        users.set_role(self.con, self.admin, self.victim.id, "manager")
        users.set_password(self.con, self.admin, self.victim.id, "Karim54321")
        users.set_permission(self.con, self.admin, self.delegate.id, "backup.restore", True)


class ForcedPasswordChangeTest(unittest.TestCase):
    """A temporary password grants no permissions in the data layer until it has been changed."""

    def setUp(self):
        self.dir = Path(tempfile.mkdtemp())
        os.environ["MORV_DATA_DIR"] = str(self.dir)
        self.con = open_main_db(self.dir / "f.db")
        self.admin = users.create_user(self.con, None, "admin", "المدير", "Admin12345", "manager")
        self.cashier = users.create_user(self.con, self.admin, "karim", "كريم", "Karim12345", "cashier",
                                         must_change_pw=True)

    def tearDown(self):
        self.con.close()
        os.environ.pop("MORV_DATA_DIR", None)
        shutil.rmtree(self.dir, ignore_errors=True)

    def test_flagged_user_has_no_effective_permissions_until_the_password_is_changed(self):
        self.assertEqual(users.permissions(self.con, self.cashier), set())
        self.assertFalse(users.has_permission(self.con, self.cashier, "sales.post"))
        self.assertIn("sales.post", users.configured_permissions(self.con, self.cashier))
        users.change_own_password(self.con, self.cashier, "Karim12345", "Karim54321")
        self.assertIn("sales.post", users.permissions(self.con, self.cashier))

    def test_manager_flagged_by_reset_is_also_held_until_the_change(self):
        second = users.create_user(self.con, self.admin, "boss2", "مدير ثانٍ", "Boss123456", "manager")
        users.set_password(self.con, self.admin, second.id, "Temp1234567", must_change=True)
        self.assertEqual(users.permissions(self.con, second), set())
