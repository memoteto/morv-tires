"""Global search identity, ordering, literal input and live authorization on fake databases."""
import tempfile
import unittest
from datetime import date, timedelta
from pathlib import Path

from morv.core.sales_rules import Payment
from morv.core.text import norm_ar
from morv.infra import global_search, installments, purchasing, sales, users
from morv.infra.db.bootstrap import open_main_db
from morv.infra.db.connection import open_reader, transaction
from morv.infra.purchasing import PurchaseLine
from morv.infra.sales import SaleLineIn


class GlobalSearchTest(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.path = Path(self.tmp.name) / "morv_tires.db"
        self.con = open_main_db(self.path)
        self.addCleanup(self.con.close)
        self.admin = users.create_user(self.con, None, "admin", "المدير", "Admin12345", "manager")
        self.cashier = users.create_user(self.con, self.admin, "cash", "كاشير", "Cash12345", "cashier")
        self.customer = self.party("customers", "أحمد", "01000000001")
        self.supplier = self.party("suppliers", "شركة النور", "01000000002")
        self.tire = self.item("tire", "TR-100", "إطار تجريبي", "6221234567890")
        self.service = self.item("service", "SV-100", "خدمة وهمية")
        self.con.execute("INSERT INTO item_attrs(item_id,field_key,value) VALUES(?,'size','205/55R16')",
                         (self.tire,))

    def party(self, table, name, mobile):
        self.assertIn(table, ("customers", "suppliers"))
        return self.con.execute(
            f"INSERT INTO {table}(name,name_norm,mobile) VALUES(?,?,?)",
            (name, norm_ar(name), mobile)).lastrowid

    def item(self, kind, code, name, barcode=None):
        return self.con.execute(
            "INSERT INTO items(kind,code,barcode,name,name_norm,price_retail,price_wholesale,price_super) "
            "VALUES(?,?,?,?,?,1200000,1200000,1200000)",
            (kind, code, barcode, name, norm_ar(name))).lastrowid

    def hits(self, query, kind=None, by=None):
        rows = global_search.search(self.con, by or self.admin, query)
        return tuple(hit for hit in rows if kind is None or hit.kind == kind)

    def documents(self):
        today = date.today()
        buy = purchasing.post_invoice(
            self.con, self.admin, request_key="global-buy-001", supplier_id=self.supplier,
            supplier_invoice_no="SUP-XYZ-001", invoice_date=today.isoformat(),
            lines=[PurchaseLine(self.tire, 2, 100000, "2424")])
        self.con.execute("UPDATE customers SET credit_limit=100000000 WHERE id=?", (self.customer,))
        sale = sales.post_sale(
            self.con, self.admin, request_key="global-sale-001", customer_id=self.customer,
            lines=[SaleLineIn(self.service, 1, 1200000)],
            payments=[Payment("installment", 1200000)], sale_date=today.isoformat())
        contract = installments.post_contract(
            self.con, self.admin, request_key="global-contract-001", sale_id=sale.id,
            down=0, rate_bp=0, months=10, down_method=None,
            national_id="29001011201234", contract_date=today.isoformat(),
            first_due=(today + timedelta(days=30)).isoformat())
        return buy, sale, contract

    def test_arabic_names_phones_barcode_code_and_size(self):
        self.assertEqual(self.hits("أَحْمَد", "customers")[0].record_id, self.customer)
        self.assertEqual(self.hits("٠١٠٠٠٠٠٠٠٠١", "customers")[0].record_id, self.customer)
        self.assertEqual(self.hits("النور", "suppliers")[0].record_id, self.supplier)
        for query in ("6221234567890", "٦٢٢١٢٣٤٥٦٧٨٩٠", "tr-100", "205/55r16", "إطار"):
            self.assertEqual(self.hits(query, "inventory")[0].record_id, self.tire)

    def test_exact_matches_rank_before_prefix_and_partial_before_limit(self):
        with transaction(self.con):
            for i in range(30):
                self.party("customers", f"أحمد {i}", f"011{i:08d}")
        hits = self.hits("احمد", "customers")
        self.assertEqual(len(hits), global_search.LIMIT_PER_KIND)
        self.assertEqual((hits[0].record_id, hits[0].rank), (self.customer, 0))
        self.assertTrue(all(h.rank == 1 for h in hits[1:]))
        self.assertEqual(hits, self.hits("احمد", "customers"))
        exact_code = self.item("service", "ALPHA", "خدمة أولى")
        self.item("service", "ALPHA-2", "خدمة ثانية")
        self.item("service", "B-ALPHA", "خدمة ثالثة")
        hits = self.hits("alpha", "inventory")
        self.assertEqual(hits[0].record_id, exact_code)
        self.assertEqual([h.rank for h in hits], [0, 1, 2])

    def test_empty_wildcards_and_oversize_do_not_turn_into_unbounded_search(self):
        for query in ("", "   ", "%", "_", "' OR 1=1 --", "a" * 129):
            with self.subTest(query=query):
                self.assertEqual(self.hits(query), ())
        literal = self.item("service", "PCT%1", "خدمة ثالثة")
        self.assertEqual(self.hits("%", "inventory")[0].record_id, literal)

    def test_real_posted_documents_and_same_numeric_id_in_different_sections(self):
        buy, sale, contract = self.documents()
        for kind, doc, query in (
            ("purchases", buy, "SUP-XYZ-001"),
            ("sales", sale, sale.number),
            ("installments", contract, contract.number),
        ):
            hit = self.hits(query, kind)[0]
            self.assertEqual(hit.record_id, doc.id)
            self.assertEqual(hit.title, doc.number)
            self.assertEqual(global_search.resolve(self.con, self.admin, kind, doc.id).title, doc.number)
        self.assertEqual({h.kind for h in self.hits("احمد")}, {"customers", "sales", "installments"})

    def test_current_permissions_are_checked_before_search_and_again_before_opening(self):
        buy, sale, contract = self.documents()
        self.assertEqual(self.hits(buy.number, "purchases", self.cashier), ())
        self.assertEqual(self.hits(contract.number, "installments", self.cashier), ())
        sale_hit = self.hits(sale.number, "sales", self.cashier)[0]
        users.set_permission(self.con, self.admin, self.cashier.id, "sales.post", False)
        self.assertIsNone(global_search.resolve(self.con, self.cashier, sale_hit.kind, sale_hit.record_id))
        self.assertEqual(self.hits(sale.number, "sales", self.cashier), ())
        users.set_permission(self.con, self.admin, self.cashier.id, "items.cost_view", True)
        self.assertEqual(self.hits(buy.number, "purchases", self.cashier)[0].record_id, buy.id)
        users.set_permission(self.con, self.admin, self.cashier.id, "installments.manage", True)
        self.assertEqual(self.hits(contract.number, "installments", self.cashier)[0].record_id, contract.id)
        users.set_active(self.con, self.admin, self.cashier.id, False)
        self.assertEqual(global_search.search(self.con, self.cashier, "احمد"), ())
        self.assertIsNone(global_search.resolve(self.con, self.cashier, "customers", self.customer))

    def test_inactive_missing_and_unknown_records_are_not_opened(self):
        hit = self.hits("احمد", "customers")[0]
        self.con.execute("UPDATE customers SET active=0 WHERE id=?", (self.customer,))
        self.assertEqual(self.hits("احمد", "customers"), ())
        self.assertIsNone(global_search.resolve(self.con, self.admin, hit.kind, hit.record_id))
        self.assertIsNone(global_search.resolve(self.con, self.admin, "suppliers", 999999))
        self.assertIsNone(global_search.resolve(self.con, self.admin, "unknown", self.customer))

    def test_reader_returns_only_identity_and_does_not_change_database(self):
        self.documents()
        before = tuple(self.con.iterdump())
        reader = open_reader(self.path)
        try:
            hits = global_search.search(reader, self.admin, "احمد")
            self.assertTrue(hits)
            self.assertTrue(all(set(vars(hit)) == {"kind", "record_id", "title", "detail", "rank"}
                                for hit in hits))
            self.assertFalse(reader.in_transaction)
            self.assertIsNotNone(global_search.resolve(reader, self.admin, "customers", self.customer))
            self.assertFalse(reader.in_transaction)
        finally:
            reader.close()
        self.assertEqual(tuple(self.con.iterdump()), before)
        self.assertFalse(self.con.in_transaction)
