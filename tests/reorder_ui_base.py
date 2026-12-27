"""Shared fixture of the smart reorder list UI tests: two short items, supply settings and offer helpers."""
from datetime import date, timedelta
from unittest.mock import patch

from morv.infra import reorder_settings
from tests.nrv_helpers import NrvBase
from tests.qt_app import get_app, own_widget

TABLES = ("journal_entries", "journal_lines", "stock_lots", "stock_movements", "cost_layers", "purchase_invoices",
          "purchase_lines", "sales", "sale_lines", "sale_returns")


class SmartUiBase(NrvBase):
    def setUp(self):
        super().setUp()
        from morv.ui.session import Session
        self.app = get_app()
        self.session = Session(self.con, self.admin)
        self.b = self.item("B-1")
        self.buy(self.b, 20, 100000, "2024", "sm-buy-b", day="2026-09-01")
        self.c = self.item("C-1")
        self.buy(self.c, 50, 100000, "2024", "sm-buy-c", day="2026-09-01")
        self.sell(45, "sm-sale-c", day=(date.today() - timedelta(days=5)).isoformat(), item=self.c)
        self.con.execute("UPDATE items SET min_qty=30 WHERE id=?", (self.b,))
        self.con.execute("UPDATE items SET min_qty=10 WHERE id=?", (self.c,))
        self.con.execute("UPDATE items SET min_qty=0 WHERE id=?", (self.tire,))
        reorder_settings.set_general(self.con, self.admin, 10, 5)

    def dialog(self, session=None):
        from morv.ui.reorder_list_dialog import ReorderListDialog
        return own_widget(self, ReorderListDialog(session or self.session))

    def rows(self, dlg):
        return {r[0]: r for r in dlg.model.rows}

    def position(self, dlg, item_id):
        return [r[0] for r in dlg.model.rows].index(item_id)

    def snapshot(self):
        return {t: self.con.execute(f"SELECT * FROM {t} ORDER BY 1").fetchall() for t in TABLES}

    def minimum(self, item_id):
        return self.con.execute("SELECT min_qty FROM items WHERE id=?", (item_id,)).fetchone()[0]

    def limited_session(self, name, perms):
        from morv.ui.session import Session
        return Session(self.con, self.user(name, perms=perms))

    def request_run(self, action):
        from morv.ui.purchase_request_dialog import PurchaseRequestDialog
        opened = []

        def run(dialog):
            opened.append(dialog)
            action(dialog)
            return PurchaseRequestDialog.DialogCode.Accepted if dialog.saved else PurchaseRequestDialog.DialogCode.Rejected
        return opened, patch.object(PurchaseRequestDialog, "exec", autospec=True, side_effect=run)

    def offer(self, item_id, supplier, *, key, price, qty=10, lead=None, expires_in=10):
        from morv.core.rfq import QuoteLine, QuoteTerms
        from morv.infra import rfq
        today = date.today()
        rfq.save_quote(self.con, self.admin, request_key=key, rfq_revision_id=None, supplier_id=supplier,
                       reference=key.upper(), issued=today.isoformat(),
                       expires=(today + timedelta(days=expires_in)).isoformat(),
                       terms=QuoteTerms(price_mode="none", lead_days=lead),
                       lines=(QuoteLine(None, f"lot-{key}", qty, price, offered_item_id=item_id, conformity="match"),))

    def supplier(self, name):
        return self.con.execute("INSERT INTO suppliers (name, name_norm, mobile) VALUES (?, ?, ?) RETURNING id",
                                (name, name, f"0100{abs(hash(name)) % 10**7:07d}")).fetchone()[0]

    def timing_window(self, offers, *, stockout, qty=40):
        """Open the real advisory dialog on item C with the given offers; return it once it has calculated."""
        from morv.infra import supplier_offers
        from morv.ui.rfq_decision import DecisionDialog
        from tests.qt_app import wait_until
        self.timing_calls = getattr(self, "timing_calls", 0) + 1
        for index, (name, price, lead) in enumerate(offers):
            self.offer(self.c, self.supplier(name), key=f"timing-offer-{self.timing_calls}{index:03d}", price=price,
                       lead=lead, qty=100)
        today = date.today().isoformat()
        found = supplier_offers.offers_for_item(self.con, self.admin, self.c, today=today)
        window = own_widget(self, DecisionDialog(self.session, found, advisory=True, reference_date=today,
                                                 item=dict(id=self.c, name="C-1", qty=qty), stockout_days=stockout))
        window.show()
        self.assertTrue(wait_until(lambda: window.data is not None and window.ready_serial == window.serial))
        return window
