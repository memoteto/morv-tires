"""Verify receipt snapshots, purpose isolation, payment allocation, migration and contact history."""
import json
import os
import sqlite3
import tempfile
import unittest
from contextlib import closing
from dataclasses import replace
from pathlib import Path
from unittest.mock import patch

from morv.core.money import fmt
from morv.core.sales_rules import Payment
from morv.core.whatsapp import WhatsAppError
from morv.infra import customer_receipts, installments, ledger, sales, settings, shop, users, whatsapp
from morv.infra import whatsapp_consents as consents
from morv.infra import whatsapp_history as history, whatsapp_receipts as receipts
from morv.infra.db.connection import open_db, read_snapshot
from morv.infra.db.migrator import applied, load_migrations, migrate
from morv.infra.sales import SaleLineIn
from tests import test_customer_receipts, test_whatsapp_settings
from tests.test_whatsapp_consents import seed_party
from tests.whatsapp_history_checks import assert_contact_additions


class ReceiptPreviewTest(unittest.TestCase):
    def setUp(self):
        self.f = test_customer_receipts.CustomerReceiptsTest()
        self.f.setUp()
        self.addCleanup(self.f.tearDown)
        self.con, self.admin = self.f.con, self.f.admin
        self.f.credit_sale(100000)
        self.doc = self.f.receipt(40000, method="transfer")
        shop.save_identity(self.con, self.admin, shop.Shop(name="Test Shop", phone="01000000099"))
        old = whatsapp.load(self.con)
        self.config = replace(old, enabled=True, enabled_types=("customer_receipt", "installment_receipt"))
        whatsapp.save(self.con, self.admin, self.config, expected=old)

    def grant(self, purpose="customer_receipt"):
        return consents.grant(self.con, self.admin, "customer", self.f.cust, purpose,
                              "01000000011", confirmed=True, expected=None)

    def preview(self, *, by=None, customer=None, phone="01000000011"):
        return receipts.prepare_receipt_preview(self.con, by or self.admin, "customer_receipt",
                                                self.doc.id, self.f.cust if customer is None else customer, phone)

    def test_receipt_is_read_only_and_bound_to_exact_posted_document(self):
        self.grant("sale")
        with self.assertRaises(WhatsAppError):
            self.preview()
        self.grant()
        before = tuple(self.con.iterdump())
        data = self.preview()
        self.assertEqual((data.document.number, data.document.amount, data.document.day, data.document.method),
                         (self.doc.number, 40000, "2026-02-10", "transfer"))
        self.assertEqual(receipts.receipt_recipient(self.con, self.admin, "customer_receipt", self.doc.id).phones,
                         ("+201000000011",))
        self.assertIn(fmt(40000), data.message)
        self.assertIn(self.doc.number, data.message)
        self.assertIn("تحويل", data.message)
        self.assertEqual(tuple(self.con.iterdump()), before)
        self.assertEqual(ledger.unbalanced_entries(self.con), [])
        for args in ({"customer": self.f.other}, {"customer": True}, {"phone": "01000000012"}):
            with self.subTest(args=args), self.assertRaises(WhatsAppError):
                self.preview(**args)

    def test_default_receipt_template_requires_real_shop_identity(self):
        self.grant()
        settings.put(self.con, "shop.name", "")
        before = tuple(self.con.iterdump())
        with self.assertRaisesRegex(WhatsAppError, "بلا قيمة"):
            self.preview()
        self.assertEqual(tuple(self.con.iterdump()), before)
        shop.save_identity(self.con, self.admin, shop.Shop(name="Test Shop", phone="01000000099"))
        self.assertIn("Test Shop", self.preview().message)

    def test_reversal_revocation_and_current_permissions_block_handoff(self):
        grant = self.grant()
        data = self.preview()
        clerk = self.f.clerk
        for permission in ("receipts.post", "whatsapp.communicate"):
            with self.assertRaises(WhatsAppError):
                self.preview(by=clerk)
            users.set_permission(self.con, self.admin, clerk.id, permission, True)
        self.assertEqual(self.preview(by=clerk), data)
        users.set_permission(self.con, self.admin, clerk.id, "receipts.post", False)
        with self.assertRaises(WhatsAppError):
            history.begin(self.con, clerk, data)
        consents.revoke(self.con, self.admin, "customer", self.f.cust, "customer_receipt",
                        "01000000011", expected=grant)
        before = tuple(self.con.iterdump())
        with self.assertRaises(WhatsAppError):
            history.begin(self.con, self.admin, data)
        self.assertEqual(tuple(self.con.iterdump()), before)
        withdrawn = consents.status(self.con, self.admin, "customer", self.f.cust,
                                    "customer_receipt", "01000000011")
        consents.grant(self.con, self.admin, "customer", self.f.cust, "customer_receipt",
                       "01000000011", confirmed=True, expected=withdrawn)
        customer_receipts.reverse_receipt(self.con, self.admin, request_key="wa-receipt-reverse",
                                          receipt_id=self.doc.id, reason="test reversal")
        with self.assertRaises(WhatsAppError):
            self.preview()
        with self.assertRaises(WhatsAppError):
            history.begin(self.con, self.admin, data)

    def test_contact_audit_is_the_only_write_and_never_infers_send(self):
        self.grant()
        data = self.preview()
        before = tuple(self.con.iterdump())
        attempt = history.begin(self.con, self.admin, data)
        history.finish(self.con, self.admin, attempt, True)
        contact = history.history(self.con, self.admin, "customer", self.f.cust)[0]
        self.assertEqual((contact.kind, contact.reference, contact.status),
                         ("customer_receipt", self.doc.number, "opened"))
        history.confirm(self.con, self.admin, attempt)
        assert_contact_additions(self, self.con, before, ("customer_receipt", "opened", "confirmed"))

    def test_old_config_gets_disabled_new_types_without_changing_saved_json(self):
        raw = json.loads(settings.get(self.con, "whatsapp.config.v1"))
        for kind in ("customer_receipt", "installment_receipt"):
            del raw["templates"][kind]
        raw["enabled_types"] = ["sale"]
        stored = json.dumps(raw, ensure_ascii=False)
        settings.put(self.con, "whatsapp.config.v1", stored)
        config = whatsapp.load(self.con)
        self.assertEqual(config.enabled_types, ("sale",))
        self.assertIn("customer_receipt", config.templates)
        self.assertIn("installment_receipt", config.templates)
        self.assertEqual(settings.get(self.con, "whatsapp.config.v1"), stored)


class InstallmentReceiptTest(unittest.TestCase):
    def setUp(self):
        self.f = test_whatsapp_settings.WhatsAppSettingsTest()
        self.addCleanup(self.f.doCleanups)
        self.f.setUp()
        self.con, self.admin = self.f.con, self.f.admin
        self.cid = self.f.customer("11", False)
        self.contract = self.f.contract(self.cid)
        self.payment = installments.collect_payment(self.con, self.admin, request_key="wa-installment-pay",
                                                    contract_id=self.contract, amount=230000, method="card")
        shop.save_identity(self.con, self.admin, shop.Shop(name="Test Shop", phone="01000000099"))
        old = whatsapp.load(self.con)
        whatsapp.save(self.con, self.admin, replace(old, enabled=True, enabled_types=("installment_receipt",)),
                      expected=old)
        consents.grant(self.con, self.admin, "customer", self.cid, "installment_receipt",
                       "01100000011", confirmed=True, expected=None)

    def preview(self):
        return receipts.prepare_receipt_preview(self.con, self.admin, "installment_receipt",
                                                self.payment.id, self.cid, "01100000011")

    def test_receipt_uses_posted_payment_and_actual_multiple_allocations(self):
        before = tuple(self.con.iterdump())
        data = self.preview()
        doc = data.document
        self.assertEqual(doc.amount, self.payment.amount)
        self.assertEqual(doc.at, self.con.execute("SELECT at FROM installment_payments WHERE id=?",
                                                  (doc.id,)).fetchone()[0])
        self.assertEqual(doc.number, self.payment.number)
        self.assertGreater(len(doc.allocations), 1)
        self.assertEqual(sum(row[2] for row in doc.allocations), doc.amount)
        self.assertIn(doc.contract_number, data.message)
        self.assertIn(fmt(doc.amount), data.message)
        self.assertEqual(receipts.installment_receipts(self.con, self.admin, self.contract), (doc,))
        self.assertEqual(receipts.installment_receipts(self.con, self.admin, self.contract, offset=1), ())
        self.assertEqual(tuple(self.con.iterdump()), before)
        self.assertEqual(ledger.unbalanced_entries(self.con), [])
        attempt = history.begin(self.con, self.admin, data)
        history.finish(self.con, self.admin, attempt, False)
        self.assertEqual(history.history(self.con, self.admin, "customer", self.cid)[0].status, "failed")
        assert_contact_additions(self, self.con, before, ("installment_receipt", "failed"))

    def test_internal_history_survives_disabled_whatsapp_and_revocation(self):
        from morv.infra import installment_view

        grant = consents.status(self.con, self.admin, "customer", self.cid, "installment_receipt", "01100000011")
        consents.revoke(self.con, self.admin, "customer", self.cid, "installment_receipt",
                        "01100000011", expected=grant)
        config = whatsapp.load(self.con)
        whatsapp.save(self.con, self.admin, replace(config, enabled=False), expected=config)
        before = tuple(self.con.iterdump())
        doc, = installment_view.payment_receipts(self.con, self.admin, self.contract)
        self.assertEqual(doc.id, self.payment.id)
        self.assertEqual(doc.amount, self.payment.amount)
        self.assertEqual(sum(r[2] for r in doc.allocations), doc.amount)
        self.assertEqual(installment_view.payment_receipt(self.con, self.admin, doc.id), doc)
        self.assertEqual(installment_view.payment_receipts(self.con, self.admin, self.contract, offset=1), ())
        with self.assertRaises(WhatsAppError):
            receipts.installment_receipts(self.con, self.admin, self.contract)
        with self.assertRaises(installment_view.ReceiptError):
            installment_view.payment_receipts(self.con, None, self.contract)
        self.assertEqual(tuple(self.con.iterdump()), before)

    def test_contract_register_scope_is_read_only_and_orders_before_paging(self):
        from morv.infra import installment_view, shared_documents

        view = installment_view.collection_view(self.con, self.contract)
        before = tuple(self.con.iterdump())
        scope = shared_documents.AccountScope(oldest=True)
        owner, number, table = shared_documents.resolve(
            self.con, "installment_schedule", self.contract, by=self.admin, account_scope=scope)
        self.assertEqual((owner, number), (self.cid, view.number))
        expected = tuple(str(row.no) for row in sorted(view.rows, key=lambda row: (row.due_date, row.no)))
        self.assertEqual(tuple(cells[0] for kind, cells in table.rows if kind == "line"), expected)
        _, _, reversed_table = shared_documents.resolve(
            self.con, "installment_schedule", self.contract, by=self.admin,
            account_scope=shared_documents.AccountScope(oldest=False))
        self.assertEqual(tuple(cells[0] for kind, cells in reversed_table.rows if kind == "line"),
                         expected[::-1])
        row = view.rows[0]
        _, _, filtered = shared_documents.resolve(
            self.con, "installment_schedule", self.contract, by=self.admin,
            account_scope=shared_documents.AccountScope(start=row.due_date, end=row.due_date, oldest=True))
        self.assertEqual(tuple(cells[1] for kind, cells in filtered.rows if kind == "line"),
                         tuple(r.due_date for r in view.rows if r.due_date == row.due_date))
        self.assertEqual(installment_view.payment_receipts(
            self.con, self.admin, self.contract, oldest=True, limit=1)[0].id, self.payment.id)
        with self.assertRaises(ValueError):
            shared_documents.resolve(self.con, "installment_schedule", self.contract,
                                     by=self.admin, account_scope=shared_documents.AccountScope(kind="invalid"))
        self.assertEqual(tuple(self.con.iterdump()), before)

    def test_future_due_range_does_not_relax_posted_payment_dates(self):
        from datetime import date, timedelta
        from morv.infra import installment_view, party_ledger, shared_documents

        view = installment_view.collection_view(self.con, self.contract)
        future = view.rows[-1].due_date
        self.assertGreater(future, date.today().isoformat())
        before = tuple(self.con.iterdump())
        scope = shared_documents.AccountScope(start=future, end=future, oldest=True)
        self.assertEqual(shared_documents.installment_statement_rows(view, scope), (view.rows[-1],))
        for start, end in (("invalid", future), (future, "2020-01-01")):
            with self.subTest(start=start, end=end), self.assertRaises(ValueError):
                shared_documents.installment_statement_rows(
                    view, shared_documents.AccountScope(start=start, end=end))
        tomorrow = (date.today() + timedelta(days=1)).isoformat()
        with self.assertRaises(ledger.LedgerError):
            ledger.valid_date(tomorrow)
        with self.assertRaises(ledger.LedgerError):
            party_ledger._dates("", tomorrow)
        with self.assertRaises(ValueError):
            installment_view.payment_receipts(self.con, self.admin, self.contract, end=tomorrow)
        with self.assertRaises(installments.ContractError):
            installments.collect_payment(self.con, self.admin, request_key="future-pay-refused",
                contract_id=self.contract, amount=1, method="cash", payment_date=tomorrow)
        self.assertEqual(tuple(self.con.iterdump()), before)

    def test_receipt_search_matches_displayed_arabic_payment_methods(self):
        from morv.infra import installment_view

        payments = {"card": self.payment}
        for method in ("cash", "transfer", "wallet"):
            payments[method] = installments.collect_payment(
                self.con, self.admin, request_key=f"arabic-search-{method}",
                contract_id=self.contract, amount=100, method=method)
        repeat = installments.collect_payment(self.con, self.admin,
            request_key="arabic-search-repeat-cash", contract_id=self.contract, amount=100, method="cash")
        other = self.f.contract(self.f.customer("22", False))
        installments.collect_payment(self.con, self.admin, request_key="arabic-search-other-contract",
            contract_id=other, amount=100, method="cash")
        before = tuple(self.con.iterdump())

        def find(query, **kwargs):
            return tuple(r.id for r in installment_view.payment_receipts(
                self.con, self.admin, self.contract, query=query, **kwargs))

        for method, label in installment_view.METHOD_LABELS.items():
            expected = (repeat.id, payments[method].id) if method == "cash" else (payments[method].id,)
            with self.subTest(method=method, label=label):
                self.assertEqual(find(label), expected)
                self.assertEqual(find(method), expected)
        for query in ("نقدا", "نقد", "  نقدًا  "):
            self.assertEqual(find(query), (repeat.id, payments["cash"].id))
            self.assertEqual(find(query, oldest=True, limit=1), (payments["cash"].id,))
            self.assertEqual(find(query, oldest=True, offset=1, limit=1), (repeat.id,))
        self.assertEqual(find("بطاقه"), (payments["card"].id,))
        self.assertEqual(find("الكترونية"), (payments["wallet"].id,))
        self.assertEqual(find("تحويل"), (payments["transfer"].id,))
        self.assertEqual(find(self.payment.number), (self.payment.id,))
        self.assertEqual(find("طريقة غير موجودة"), ())
        self.assertEqual(find("' OR 1=1 --"), ())
        day = self.con.execute("SELECT payment_date FROM installment_payments WHERE id=?",
                               (self.payment.id,)).fetchone()[0]
        self.assertEqual(find("نقد", start=day, end=day), (repeat.id, payments["cash"].id))
        with self.assertRaises(installment_view.ReceiptError):
            installment_view.payment_receipts(self.con, None, self.contract, query="نقد")
        self.assertEqual(tuple(self.con.iterdump()), before)
        self.assertEqual(ledger.unbalanced_entries(self.con), [])

    def test_real_receipt_page_and_full_read_measurements(self):
        from time import perf_counter
        from morv.infra import installment_view

        # Use posted, allocated payments rather than mocked receipt rows.
        for i in range(104):
            installments.collect_payment(self.con, self.admin, request_key=f"measure-receipt-{i}",
                contract_id=self.contract, amount=100, method="cash")
        expected = tuple(row[0] for row in self.con.execute(
            "SELECT id FROM installment_payments WHERE contract_id=? ORDER BY payment_date,id",
            (self.contract,)))
        self.assertEqual(len(expected), 105)
        before = tuple(self.con.iterdump())
        for oldest in (True, False):
            statements = []
            self.con.set_trace_callback(statements.append)
            start = perf_counter()
            try:
                first = installment_view.payment_receipts(self.con, self.admin, self.contract,
                    oldest=oldest, limit=100)
                first_ms = (perf_counter() - start) * 1000
                first_queries = len(statements)
                last = installment_view.payment_receipts(self.con, self.admin, self.contract,
                    oldest=oldest, offset=100, limit=100)
                full_ms = (perf_counter() - start) * 1000
            finally:
                self.con.set_trace_callback(None)
            actual = first + last
            self.assertEqual(len(first), 100)
            self.assertEqual(len(last), 5)
            self.assertEqual(tuple(r.id for r in actual), expected if oldest else expected[::-1])
            self.assertTrue(all(sum(a[2] for a in r.allocations) == r.amount for r in actual))
            print(f"MORV-455-RECEIPTS oldest={oldest} first_ms={first_ms:.2f} "
                  f"full_ms={full_ms:.2f} first_sql={first_queries} full_sql={len(statements)}", flush=True)
        self.assertEqual(tuple(self.con.iterdump()), before)
        self.assertEqual(ledger.unbalanced_entries(self.con), [])

    def test_reminder_flags_do_not_substitute_for_receipt_consent(self):
        grant = consents.status(self.con, self.admin, "customer", self.cid, "installment_receipt", "01100000011")
        consents.revoke(self.con, self.admin, "customer", self.cid, "installment_receipt",
                        "01100000011", expected=grant)
        with self.assertRaises(WhatsAppError):
            self.preview()
        with self.assertRaises(WhatsAppError):
            receipts.installment_receipts(self.con, self.admin, self.contract)


class ReceiptConsentUpgradeTest(unittest.TestCase):
    def test_upgrade_preserves_history_high_water_and_business_documents_without_new_grants(self):
        with tempfile.TemporaryDirectory() as folder, patch.dict(os.environ, {"MORV_DATA_DIR": folder}), \
                closing(open_db(Path(folder) / "up.db", create=True)) as con:
            migrations = load_migrations()
            self.assertEqual((migrations[59].version, migrations[59].name), (60, "whatsapp_receipts"))
            migrate(con, migrations[:59])
            admin = users.create_user(con, None, "admin", "Admin", "Admin12345", "manager")
            cid = seed_party(con, "customer", "11")
            supplier = seed_party(con, "supplier", "22")
            key = ("customer", cid, "sale", "01100000011")
            old = consents.grant(con, admin, *key, confirmed=True, expected=None)
            withdrawn = consents.revoke(con, admin, *key, expected=old)
            active = consents.grant(con, admin, *key, confirmed=True, expected=withdrawn)
            removed = consents.grant(con, admin, "supplier", supplier, "supplier_statement",
                                     "01100000011", confirmed=True, expected=None)
            con.execute("DELETE FROM whatsapp_consents WHERE id=?", (removed.id,))
            con.execute("UPDATE customers SET credit_limit=100000 WHERE id=?", (cid,))
            item = con.execute(
                "INSERT INTO items(kind,code,name,name_norm,price_retail,price_wholesale,price_super) "
                "VALUES('service','RC-TEST','Test','test',10000,10000,10000) RETURNING id").fetchone()[0]
            sales.post_sale(con, admin, request_key="wa-credit-migration", customer_id=cid,
                            lines=[SaleLineIn(item, 1, 10000)], payments=[Payment("credit", 10000)])
            customer_receipts.post_receipt(con, admin, request_key="wa-receipt-migration", customer_id=cid,
                                           amount=1000, method="cash")
            def business():
                return tuple(line for line in con.iterdump()
                             if not any(name in line for name in ("whatsapp_consents", "schema_migrations",
                                                                  "sqlite_sequence", "whatsapp_customer_consent",
                                                                  "whatsapp_supplier_consent")))
            before = business()
            grants = con.execute("SELECT * FROM whatsapp_consents ORDER BY id").fetchall()
            self.assertEqual(migrate(con, migrations[:60]), [60])
            self.assertEqual(con.execute("SELECT * FROM whatsapp_consents ORDER BY id").fetchall(), grants)
            self.assertEqual(business(), before)
            self.assertEqual(consents.status(con, admin, *key), active)
            for kind in ("customer_receipt", "installment_receipt"):
                with read_snapshot(con):
                    self.assertEqual(consents.consented_phones(con, "customer", cid, kind), ())
                with self.assertRaises(sqlite3.IntegrityError):
                    con.execute("INSERT INTO whatsapp_consents(supplier_id,phone,purpose,granted_by) VALUES(?,?,?,?)",
                                (supplier, "+201100000011", kind, admin.id))
                new = consents.grant(con, admin, "customer", cid, kind, "01100000011",
                                     confirmed=True, expected=None)
                self.assertGreater(new.id, removed.id)
            self.assertEqual(con.execute("PRAGMA foreign_key_check").fetchall(), [])
            self.assertEqual(applied(con), {mig.version: mig.checksum for mig in migrations[:60]})
            self.assertEqual(migrate(con, migrations[:60]), [])
