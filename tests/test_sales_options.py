"""Sales option defaults, persistence, live permissions, and atomic validation."""
import os
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from morv.infra import sales_options as options, users
from morv.infra.db.bootstrap import open_main_db


class SalesOptionsTest(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        env = patch.dict(os.environ, {"MORV_DATA_DIR": self.tmp.name})
        env.start()
        self.addCleanup(env.stop)
        self.con = open_main_db(Path(self.tmp.name) / "options.db")
        self.addCleanup(self.con.close)
        self.admin = users.create_user(self.con, None, "admin", "Admin", "Admin12345", "manager")

    def save(self, by=None, **kwargs):
        data = {"payment_methods": ("wallet", "cash"), "price_tiers": ("wholesale",)}
        data.update(kwargs)
        return options.save(self.con, by or self.admin, **data)

    def test_default_and_canonical_persistence(self):
        self.assertEqual(options.load(self.con), options.SalesOptions())
        result = self.save()
        self.assertEqual(result.payment_methods, ("cash", "wallet"))
        self.assertEqual(result.choose_tier("retail"), "wholesale")
        self.assertTrue(result.can_split)
        self.assertEqual(options.load(self.con), result)
        self.assertEqual(self.con.execute("SELECT count(*) FROM audit_log WHERE action='sales.settings.change'").fetchone()[0], 1)
        self.save()
        self.assertEqual(self.con.execute("SELECT count(*) FROM audit_log WHERE action='sales.settings.change'").fetchone()[0], 1)

    def test_empty_unknown_and_revoked_permission_are_refused(self):
        for data in ({"payment_methods": ()}, {"price_tiers": ()}, {"payment_methods": ("bad",)},
                     {"price_tiers": ("bad",)}):
            with self.subTest(data=data), self.assertRaises(options.SalesOptionsError):
                self.save(**data)
        cashier = users.create_user(self.con, self.admin, "cashier", "Cashier", "Cash12345", "cashier")
        users.set_permission(self.con, self.admin, cashier.id, "settings.edit", True)
        users.set_permission(self.con, self.admin, cashier.id, "settings.edit", False)
        with self.assertRaises(options.SalesOptionsError):
            self.save(by=cashier)
        self.assertEqual(options.load(self.con), options.SalesOptions())

    def test_rollback_when_audit_fails_and_installment_is_never_split(self):
        with patch("morv.infra.sales_options.users.audit", side_effect=RuntimeError("audit failed")):
            with self.assertRaises(RuntimeError):
                self.save()
        self.assertEqual(options.load(self.con), options.SalesOptions())
        result = self.save(payment_methods=("installment", "credit"))
        self.assertFalse(result.can_split)
