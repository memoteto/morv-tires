"""Migration 0072 preserves legacy contracts and gates the new clause feature."""
import sqlite3
import unittest

from morv.core.sales_rules import Payment
from morv.infra import installment_clauses, installment_view, installments, ledger, shop
from morv.infra.db.migrator import current_version, migrate
from morv.infra.sales import SaleLineIn
from tests.test_sale_output_vat import _Fixture


class ContractClausesMigrationTest(_Fixture, unittest.TestCase):
    version = 71

    def test_existing_json_formats_do_not_invent_seller_identity(self):
        clauses = installment_clauses.ClauseSet(clauses=("بند",))
        for raw in (installment_clauses.encode(clauses), '["بند"]'):
            self.assertEqual(installment_clauses.decode(raw), clauses)
            self.assertIsNone(installment_clauses.decode_seller(raw))
        raw = installment_clauses.encode_contract(clauses, shop.Shop())
        self.assertEqual(installment_clauses.decode(raw), clauses)
        self.assertEqual(installment_clauses.decode_seller(raw), shop.identity_snapshot(shop.Shop()))

    def test_upgrade_preserves_existing_contract_and_rejects_unstorable_clauses(self):
        sale = self.post("clauses-old-sale", [SaleLineIn(self.service, 1, 100000)],
                         [Payment("installment", 100000)], customer_id=self.customer)
        args = dict(request_key="clauses-old-contract", sale_id=sale.id, down=20000, rate_bp=1000,
                    months=2, first_due="2026-12-10", national_id="29001011201234",
                    down_method="cash", contract_date="2026-11-10")
        self.assertEqual(current_version(self.con), 71)
        self.assertFalse(installment_clauses.supported(self.con))
        self.assertNotIn("contract_clauses", {r[1] for r in self.con.execute(
            "PRAGMA table_info(installment_contracts)")})
        before = tuple(self.con.iterdump())
        with self.assertRaises(installments.ContractError):
            installments.post_contract(self.con, self.admin, **args, clauses=installment_clauses.ClauseSet(clauses=("بند",)))
        with self.assertRaises(installment_clauses.ClauseError):
            installment_clauses.save(self.con, self.admin, installment_clauses.ClauseSet(clauses=("بند",)))
        self.assertEqual(tuple(self.con.iterdump()), before)
        old = installments.post_contract(self.con, self.admin, **args)
        view = installment_view.get_contract(self.con, old.id)
        self.assertIsNone(view.clauses)
        self.assertTrue(installments.post_contract(self.con, self.admin, **args).replayed)
        columns = ",".join(r[1] for r in self.con.execute("PRAGMA table_info(installment_contracts)"))
        tables = ("installment_rows", "journal_entries", "journal_lines")
        original = self.snapshot(tables)
        original_contract = self.con.execute(f"SELECT {columns} FROM installment_contracts").fetchall()
        balances = {code: self.balance(code) for code in ("1110", "1320", "2410")}
        self.assertEqual(migrate(self.con, self.migrations[:72]), [72])
        self.assertEqual(current_version(self.con), 72)
        self.assertTrue(installment_clauses.supported(self.con))
        self.assertEqual(self.snapshot(tables), original)
        self.assertEqual(self.con.execute(f"SELECT {columns} FROM installment_contracts").fetchall(),
                         original_contract)
        self.assertEqual({code: self.balance(code) for code in balances}, balances)
        self.assertEqual(installment_view.get_contract(self.con, old.id), view)
        self.assertTrue(installments.post_contract(self.con, self.admin, **args).replayed)
        with self.assertRaises(installments.ContractError):
            installments.post_contract(self.con, self.admin, **args, clauses=installment_clauses.ClauseSet())
        self.assertEqual(migrate(self.con, self.migrations[:72]), [])
        installment_clauses.save(self.con, self.admin, installment_clauses.ClauseSet("عنوان جديد", ("بند جديد",)))
        identity = shop.Shop(name="اسم تجاري", phone="01000000000", legal_kind="individual",
                             owner_name="صاحب المحل وقت العقد", commercial_register="123")
        shop.save_identity(self.con, self.admin, identity)
        sale = self.post("clauses-new-sale", [SaleLineIn(self.service, 1, 100000)],
                         [Payment("installment", 100000)], customer_id=self.customer)
        new = installments.post_contract(self.con, self.admin, **dict(
            args, request_key="clauses-new-contract", sale_id=sale.id))
        self.assertEqual(installment_view.get_contract(self.con, new.id).clauses, ("بند جديد",))
        self.assertEqual(installment_view.get_contract(self.con, new.id).clause_title, "عنوان جديد")
        saved = installment_view.get_contract(self.con, new.id)
        self.assertEqual(saved.seller, shop.identity_snapshot(shop.load(self.con)))
        shop.save_identity(self.con, self.admin, shop.Shop(name="اسم جديد", phone="01000000001"))
        self.assertEqual(installment_view.get_contract(self.con, new.id), saved)
        self.assertIsNone(view.seller)
        self.assertTrue(installments.post_contract(self.con, self.admin, **dict(
            args, request_key="clauses-new-contract", sale_id=sale.id)).replayed)
        self.assertEqual(installment_view.get_contract(self.con, old.id), view)
        with self.assertRaises(sqlite3.IntegrityError):
            self.con.execute("UPDATE installment_contracts SET contract_clauses='[]' WHERE id=?", (new.id,))
        self.assertEqual(ledger.unbalanced_entries(self.con), [])
        self.assertEqual(self.con.execute("PRAGMA foreign_key_check").fetchall(), [])
        self.assertEqual(self.con.execute("PRAGMA integrity_check").fetchone()[0], "ok")
