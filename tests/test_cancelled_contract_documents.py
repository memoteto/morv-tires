"""A contract cancelled by a full return says so on its documents and in the customer account."""
import shutil
import tempfile
import unittest
from pathlib import Path

from morv.core.sales_rules import Payment
from morv.infra import installment_view, installments, party_account, sale_returns, sales, users
from morv.infra.db.bootstrap import open_main_db
from morv.infra.sale_returns import ReturnLineIn
from morv.infra.sales import SaleLineIn
from tests.qt_app import get_app, require_qt

RETURN_DAY = "2025-07-20"


@require_qt()
class CancelledContractDocumentsTest(unittest.TestCase):
    def setUp(self):
        get_app()
        self.folder = Path(tempfile.mkdtemp(prefix="morv_cancelled_contract_"))
        self.addCleanup(shutil.rmtree, self.folder, True)
        self.con = open_main_db(self.folder / "synthetic.db")
        self.addCleanup(self.con.close)
        self.manager = users.create_user(self.con, None, "docs_admin", "مدير اختبار", "Admin12345", "manager")
        self.customer = self.con.execute(
            "INSERT INTO customers (name,name_norm,mobile,credit_limit) "
            "VALUES ('عميل وهمي','عميل وهمي','01000000099',100000000) RETURNING id").fetchone()[0]
        self.service = self.con.execute(
            "INSERT INTO items (kind,code,name,name_norm,price_retail,price_wholesale,price_super) "
            "VALUES ('service','DOC-SVC','خدمة','خدمه',40000,40000,40000) RETURNING id").fetchone()[0]
        self.live, _ = self.contract("live")
        self.cancelled, self.returned = self.contract("cancelled", cancel=True)

    def contract(self, tag, cancel=False):
        sale = sales.post_sale(
            self.con, self.manager, request_key=f"docs-sale-{tag}-0001", customer_id=self.customer,
            lines=[SaleLineIn(self.service, 1, 40000)], payments=[Payment("installment", 40000)],
            sale_date="2025-07-10")
        contract = installments.post_contract(
            self.con, self.manager, request_key=f"docs-contract-{tag}-0001", sale_id=sale.id, down=0, rate_bp=1500,
            months=4, first_due="2025-08-13", national_id="29001011201234", down_method=None,
            contract_date="2025-07-13")
        if not cancel:
            return contract, None
        line = self.con.execute("SELECT id FROM sale_lines WHERE sale_id=?", (sale.id,)).fetchone()[0]
        posted = sale_returns.post_return(
            self.con, self.manager, request_key=f"docs-return-{tag}-0001", sale_id=sale.id,
            lines=[ReturnLineIn(line, 1, "sound")], reason="عيب في الصنف", return_date=RETURN_DAY)
        return contract, posted

    def documents(self, contract_id):
        from morv.ui import print_doc, printing
        view = installment_view.get_contract(self.con, contract_id)
        contract = printing.installment_contract_document(view)
        schedule = printing.installment_schedule_document(view)
        bundle = printing.installment_contract_document(view, combined=True)
        return view, (contract, schedule, bundle.appendix), (
            print_doc.body_html(_shop(), contract, print_doc.SHAPES["a4"]),
            print_doc.body_html(_shop(), schedule, print_doc.SHAPES["a4"]))

    def test_documents_of_a_cancelled_contract_name_the_full_return(self):
        view, docs, pages = self.documents(self.cancelled.id)
        for doc in docs:
            self.assertIn("حالة العقد", dict(doc.info))
            status = dict(doc.info)["حالة العقد"]
            self.assertIn("ملغى بمرتجع كامل", status)
            self.assertIn(self.returned.number, status)
            self.assertIn(RETURN_DAY, status)
        for html in pages:
            self.assertIn("ملغى بمرتجع كامل", html)
        self.assertEqual(view.cancellation, (self.returned.number, RETURN_DAY))

    def test_documents_of_a_live_contract_are_unchanged(self):
        view, docs, pages = self.documents(self.live.id)
        for doc in docs:
            self.assertNotIn("حالة العقد", dict(doc.info))
        for html in pages:
            self.assertNotIn("ملغى", html)
        self.assertIsNone(view.cancellation)

    def test_customer_account_shows_the_cancelled_contract_as_cancelled(self):
        records = party_account.page(self.con, self.manager, "customer", self.customer).records
        states = {r.id: r.state for r in records if r.kind == "installment_contract"}
        self.assertEqual(states, {self.live.id: "معتمد", self.cancelled.id: "ملغى بمرتجع كامل"})


def _shop():
    from morv.infra.shop import Shop
    return Shop(name="محل وهمي", phone="01000000000", paper="a4")


if __name__ == "__main__":
    unittest.main()
