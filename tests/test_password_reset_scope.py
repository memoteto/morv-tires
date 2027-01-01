"""A user admin who is not a manager resets only the password of a user with no more rights."""
import os
import shutil
import tempfile
import unittest
from pathlib import Path

from morv.core import security
from morv.infra import users
from morv.infra.db.bootstrap import open_main_db

REFUSAL = "لا يمكن تعيين كلمة مرور لمستخدم صلاحياته أعلى من صلاحياتك"
MANAGER_SCOPE = "إدارة حسابات المديرين تتطلب مديرًا"
NEW_PASSWORD = "Reset-Pass-7788"
STRONG = ("treasury.manage", "treasury.view", "reports.view", "backup.restore", "settings.edit",
          "items.cost_view")


class _Shop(unittest.TestCase):
    def setUp(self):
        self.dir = Path(tempfile.mkdtemp())
        os.environ["MORV_DATA_DIR"] = str(self.dir)
        self.con = open_main_db(self.dir / "reset.db")
        self.admin = users.create_user(self.con, None, "admin", "المدير", "Admin12345", "manager")
        self.delegate = self.user("delegate", grant=("users.manage",))

    def tearDown(self):
        self.con.close()
        os.environ.pop("MORV_DATA_DIR", None)
        shutil.rmtree(self.dir, ignore_errors=True)

    def user(self, name, *, grant=(), revoke=(), caps=None, role="cashier", **options):
        made = users.create_user(self.con, self.admin, name, name, f"{name.title()}12345", role, **options)
        for perm in grant:
            users.set_permission(self.con, self.admin, made.id, perm, True, (caps or {}).get(perm))
        for perm in revoke:
            users.set_permission(self.con, self.admin, made.id, perm, False)
        return made

    def stored(self, user):
        return self.con.execute("SELECT pw_hash, must_change_pw, failed_count, locked_until FROM users "
                                "WHERE id=?", (user.id,)).fetchone()

    def password_lines(self):
        return [r for r in users.audit_rows(self.con, 1000) if r[3] == "user.password"]

    def reset(self, by, target):
        users.set_password(self.con, by, target.id, NEW_PASSWORD, must_change=True)

    def assert_allowed(self, by, target):
        self.reset(by, target)
        row = self.stored(target)
        self.assertTrue(security.verify_password(NEW_PASSWORD, row[0]))
        self.assertEqual(row[1], 1)
        lines = [r for r in self.password_lines() if r[5] == str(target.id)]
        self.assertEqual([(r[2], r[4]) for r in lines], [(by.username, "user")])
        self.assertNotIn(NEW_PASSWORD, lines[0][6])

    def assert_refused(self, by, target, message=REFUSAL):
        before = (self.stored(target), self.password_lines())
        with self.assertRaisesRegex(users.AuthError, message):
            self.reset(by, target)
        self.assertEqual((self.stored(target), self.password_lines()), before)
        self.assertFalse(self.con.in_transaction)

    def assert_password_never_logged(self):
        for row in self.con.execute("SELECT * FROM audit_log"):
            self.assertNotIn(NEW_PASSWORD, " ".join(str(value) for value in row))


class DelegateResetTest(_Shop):
    def test_equal_rights_user_can_be_reset(self):
        self.assert_allowed(self.delegate, self.user("equal"))

    def test_lower_rights_user_can_be_reset(self):
        self.assert_allowed(self.delegate, self.user("lower", revoke=("sales.post", "sales.quote.manage")))

    def test_user_with_no_permission_at_all_can_be_reset(self):
        bare = self.user("bare", revoke=tuple(security.role_permissions("cashier")))
        self.assertEqual(users.configured_permissions(self.con, bare), set())
        self.assert_allowed(self.delegate, bare)

    def test_higher_rights_user_is_refused(self):
        for perm in STRONG:
            with self.subTest(perm=perm):
                self.assert_refused(self.delegate, self.user(f"s{perm.replace('.', '_')}", grant=(perm,)))

    def test_every_audit_repro_right_together_is_refused(self):
        self.assert_refused(self.delegate, self.user("accountant", grant=STRONG))

    def test_higher_numeric_cap_is_refused(self):
        users.set_permission(self.con, self.admin, self.delegate.id, "sales.discount", True, 5)
        self.assert_refused(self.delegate, self.user("cap10", grant=("sales.discount",),
                                                      caps={"sales.discount": 10}))
        self.assert_refused(self.delegate, self.user("cap6", grant=("sales.discount",),
                                                      caps={"sales.discount": 6}))

    def test_equal_or_lower_numeric_cap_is_allowed(self):
        users.set_permission(self.con, self.admin, self.delegate.id, "sales.discount", True, 5)
        self.assert_allowed(self.delegate, self.user("cap5", grant=("sales.discount",),
                                                      caps={"sales.discount": 5}))
        self.assert_allowed(self.delegate, self.user("cap3", grant=("sales.discount",),
                                                      caps={"sales.discount": 3}))

    def test_cap_on_a_right_the_delegate_holds_without_a_cap_is_refused(self):
        users.set_permission(self.con, self.admin, self.delegate.id, "sales.discount", True)
        self.assert_refused(self.delegate, self.user("cap1", grant=("sales.discount",),
                                                      caps={"sales.discount": 1}))

    def test_user_holding_users_manage_is_refused(self):
        self.assert_refused(self.delegate, self.user("second_delegate", grant=("users.manage",)))

    def test_manager_target_is_refused_by_the_manager_scope(self):
        second = self.user("boss2", role="manager")
        self.assert_refused(self.delegate, self.admin, MANAGER_SCOPE)
        self.assert_refused(self.delegate, second, MANAGER_SCOPE)

    def test_delegate_changes_his_own_password_as_before(self):
        users.set_password(self.con, self.delegate, self.delegate.id, "Own-Pass-1234")
        users.change_own_password(self.con, self.delegate, "Own-Pass-1234", "Own-Pass-5678")
        self.assertEqual(users.login(self.con, "delegate", "Own-Pass-5678").id, self.delegate.id)
        lines = [r for r in self.password_lines() if r[5] == str(self.delegate.id)]
        self.assertEqual(len(lines), 2)

    def test_audit_never_holds_the_password(self):
        self.assert_allowed(self.delegate, self.user("equal"))
        self.assert_refused(self.delegate, self.user("strong", grant=("backup.restore",)))
        self.assert_password_never_logged()


class ManagerResetTest(_Shop):
    def test_manager_resets_anyone(self):
        targets = (self.user("plain"), self.user("strong", grant=STRONG),
                   self.user("also_delegate", grant=("users.manage",)), self.delegate,
                   self.user("boss2", role="manager"))
        for target in targets:
            with self.subTest(target=target.username):
                self.assert_allowed(self.admin, target)
        self.assert_password_never_logged()

    def test_manager_resets_himself(self):
        users.set_password(self.con, self.admin, self.admin.id, "Own-Pass-1234")
        self.assertEqual(users.login(self.con, "admin", "Own-Pass-1234").id, self.admin.id)


class ResetEdgeCaseTest(_Shop):
    def test_user_waiting_for_a_first_login_is_still_checked(self):
        self.assert_refused(self.delegate, self.user("fresh_strong", grant=STRONG, must_change_pw=True))
        self.assert_allowed(self.delegate, self.user("fresh_equal", must_change_pw=True))

    def test_inactive_user_is_still_checked(self):
        strong = self.user("idle_strong", grant=STRONG)
        equal = self.user("idle_equal")
        for target in (strong, equal):
            users.set_active(self.con, self.admin, target.id, False)
        self.assert_refused(self.delegate, strong)
        self.assert_allowed(self.delegate, equal)

    def test_refused_reset_does_not_clear_a_lockout(self):
        strong = self.user("locked_strong", grant=STRONG)
        self.con.execute("UPDATE users SET failed_count=3, locked_until='2099-01-01 00:00:00' WHERE id=?",
                         (strong.id,))
        self.assert_refused(self.delegate, strong)
        self.assertEqual(self.stored(strong)[2:], (3, "2099-01-01 00:00:00"))

    def test_a_manager_made_into_a_delegate_is_checked_against_the_database_not_the_session(self):
        second = self.user("boss2", role="manager")
        users.set_role(self.con, self.admin, second.id, "cashier")
        users.set_permission(self.con, self.admin, second.id, "users.manage", True)
        self.assertTrue(second.is_manager)
        self.assert_refused(second, self.user("strong", grant=STRONG))

    def test_delegate_cannot_take_over_a_stronger_account(self):
        strong = self.user("accountant", grant=STRONG)
        with self.assertRaisesRegex(users.AuthError, REFUSAL):
            self.reset(self.delegate, strong)
        with self.assertRaises(users.AuthError):
            users.login(self.con, "accountant", NEW_PASSWORD)
        self.assertEqual(users.login(self.con, "accountant", "Accountant12345").id, strong.id)
        self.assertFalse(users.has_permission(self.con, self.delegate, "treasury.manage"))


if __name__ == "__main__":
    unittest.main()
