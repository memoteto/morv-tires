"""Test purchase needs, sealed saving, live communication permissions and no financial effects."""
from dataclasses import replace
from datetime import date
import sqlite3
from unittest.mock import patch

from morv.core.email_policy import EmailError
from morv.core.whatsapp import WhatsAppError
from morv.infra import email_config, email_documents, items, purchase_requests as requests
from morv.infra import purchase_request_communication as communication
from morv.infra import sale_returns, shop, suppliers, users, whatsapp, whatsapp_consents, whatsapp_history
from morv.infra.sale_returns import ReturnLineIn
from tests.nrv_helpers import NrvBase
from tests.test_email_foundation import config


class PurchaseRequestTest(NrvBase):
    def setUp(self):
        super().setUp()
        self.empty = self.item("EMPTY")
        self.other = self.item("OTHER")
        self.con.execute("UPDATE items SET min_qty=10 WHERE id=?", (self.tire,))
        self.con.execute("UPDATE items SET min_qty=3 WHERE id=?", (self.empty,))
        self.day = date.today().isoformat()

    def save_request(self, **changes):
        args = dict(request_key="needs-test-0001", day=self.day, lines=((self.tire, 4), (self.empty, 3)))
        args.update(changes)
        return requests.save(self.con, self.admin, **args)

    def snapshot(self):
        tables = ("journal_entries", "journal_lines", "stock_lots", "stock_movements", "cost_layers",
                  "purchase_invoices", "purchase_lines", "suppliers", "items")
        return {table: self.con.execute(f"SELECT * FROM {table} ORDER BY id").fetchall() for table in tables}

    def test_shortage_and_defective_stock(self):
        self.assertEqual([(r[0], *r[3:]) for r in requests.needs(self.con, self.admin)],
                         [(self.tire, 6, 10, 4), (self.empty, 0, 3, 3)])
        sale, line = self.sell(1, "needs-sale-01")
        sale_returns.post_return(self.con, self.admin, request_key="needs-return-01", sale_id=sale.id,
                                 lines=[ReturnLineIn(line, 1, "defective")], reason="سبب وهمي",
                                 refund_method="cash", return_date="2026-11-12")
        self.assertEqual(requests.needs(self.con, self.admin, self.tire)[0][3:], (5, 10, 5))
        self.assertEqual(requests.needs(self.con, self.admin, self.other)[0][3:], (0, 0, 0))

    def test_save_optional_supplier_no_accounting_effect_and_replay(self):
        before = self.snapshot()
        rid = self.save_request(supplier_name="مورد غير مسجل")
        self.assertEqual(self.save_request(supplier_name="مورد غير مسجل"), rid)
        doc = requests.get(self.con, self.admin, rid)
        self.assertIsNone(doc.supplier_id)
        self.assertEqual(doc.supplier_name, "مورد غير مسجل")
        self.assertEqual([line.qty for line in doc.lines], [4, 3])
        self.assertEqual(requests.list_requests(self.con, self.admin)[0][0], rid)
        self.assertTrue(items.has_documents(self.con, self.tire))
        self.assertEqual(self.snapshot(), before)
        with self.assertRaises(requests.RequestError):
            self.save_request(supplier_name="")
        with self.assertRaises(sqlite3.IntegrityError):
            self.con.execute("UPDATE purchase_request_lines SET qty=1 WHERE revision_id=?", (doc.revision_id,))

    def test_revision_and_validation(self):
        rid = self.save_request(supplier_id=self.sup)
        old = requests.get(self.con, self.admin, rid)
        self.assertTrue(suppliers.has_documents(self.con, self.sup))
        self.assertEqual(self.save_request(request_key="needs-test-0002", request_id=rid,
                                          expected_revision=old.revision_id, lines=((self.other, 5),)), rid)
        new = requests.get(self.con, self.admin, rid)
        self.assertEqual(new.revision_no, 2)
        self.assertEqual(new.supplier_name, "")
        self.assertEqual(new.lines[0].item_id, self.other)
        with self.assertRaises(requests.RequestError):
            self.save_request(request_key="needs-test-0003", request_id=rid, expected_revision=old.revision_id)
        for lines in ((), ((self.tire, 0),), ((self.tire, True),), ((self.tire, 1), (self.tire, 2))):
            with self.assertRaises(requests.RequestError):
                self.save_request(request_key="invalid-lines", lines=lines)
        with patch.object(users, "audit", side_effect=RuntimeError("audit failed")):
            with self.assertRaises(RuntimeError):
                self.save_request(request_key="failed-audit")
        self.assertEqual(len(requests.list_requests(self.con, self.admin)), 1)

    def test_permissions(self):
        viewer = self.user("requestviewer", perms=(requests.VIEW,))
        self.assertTrue(requests.needs(self.con, viewer))
        with self.assertRaises(requests.RequestError):
            requests.save(self.con, viewer, request_key="viewer-001", day=self.day, lines=((self.tire, 1),))
        rid = self.save_request()
        users.set_permission(self.con, self.admin, viewer.id, requests.VIEW, False)
        with self.assertRaises(requests.RequestError):
            requests.get(self.con, viewer, rid)

    def test_recipient_binding_revision_and_revocation(self):
        supplier = suppliers.create(self.con, self.admin, suppliers.Supplier(
            None, "Supplier test", "01000000042", email="supplier@example.com", email_ok=True))
        shop.save_identity(self.con, self.admin, shop.Shop(name="Test Shop", phone="01000000099"))
        email_config.save(self.con, self.admin, config(), expected=email_config.load(self.con))
        base = whatsapp.load(self.con)
        whatsapp.save(self.con, self.admin, replace(base, enabled=True, enabled_types=("purchase_request",)),
                      expected=base)
        rid = self.save_request()
        doc = requests.get(self.con, self.admin, rid)
        with self.assertRaises(WhatsAppError):
            communication.recipients(self.con, self.admin, rid, doc.revision_id)
        grant = whatsapp_consents.grant(self.con, self.admin, "supplier", supplier.id, "purchase_request",
                                         "01000000042", confirmed=True, expected=None)
        data = communication.prepare(self.con, self.admin, rid, doc.revision_id, supplier.id, "01000000042")
        self.assertIn("TR-1", data.message)
        self.assertEqual(communication.recipients(self.con, self.admin, rid, doc.revision_id)[0].supplier_id, supplier.id)
        attempt = whatsapp_history.begin(self.con, self.admin, data)
        whatsapp_history.finish(self.con, self.admin, attempt, True)
        self.assertEqual(whatsapp_history.history(self.con, self.admin, "supplier", supplier.id)[0].kind,
                         "purchase_request")
        ref = email_documents.Ref("purchase_request", rid, doc.revision_id, supplier.id)
        preview = email_documents.prepare(self.con, self.admin, ref)
        self.assertEqual(preview.document, doc)
        self.assertEqual(preview.recipient, "supplier@example.com")
        self.assertIn(ref, [r for r, _ in email_documents.choices(self.con, self.admin, "purchase_request", rid)])
        whatsapp_consents.revoke(self.con, self.admin, "supplier", supplier.id, "purchase_request",
                                 "01000000042", expected=grant)
        with self.assertRaises(WhatsAppError):
            whatsapp_history.begin(self.con, self.admin, data)
        self.save_request(request_key="needs-test-0002", request_id=rid,
                          expected_revision=doc.revision_id, supplier_id=self.sup)
        with self.assertRaises(EmailError):
            email_documents.prepare(self.con, self.admin, ref)
        current = requests.get(self.con, self.admin, rid)
        with self.assertRaises(EmailError):
            email_documents.prepare(self.con, self.admin,
                                    email_documents.Ref("purchase_request", rid, current.revision_id, supplier.id))
