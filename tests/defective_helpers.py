"""Shared fixtures for the defective-stock tests: writedowns, defective returns and segment readers."""
from morv.infra import inventory_writedowns as nw
from morv.infra import sale_returns
from morv.infra.inventory_writedowns import LineIn
from morv.infra.sale_returns import ReturnLineIn
from tests.nrv_helpers import NrvBase


class Stage1Base(NrvBase):
    def writedown(self, layers, price, key="nw-def-0001", day="2026-11-05"):
        d = nw.prepare(self.con, self.admin, request_key=key, valuation_date=day, reason="هبوط السوق", basis="عروض",
                       lines=[LineIn(i, price, 0) for i in layers])
        nw.approve(self.con, self.admin, writedown_id=d.id)

    def defect(self, sale, line, qty, key, day="2026-11-12", condition="defective"):
        return sale_returns.post_return(self.con, self.admin, request_key=key, sale_id=sale.id,
                                        lines=[ReturnLineIn(line, qty, condition)], reason="سبب وهمي",
                                        refund_method="cash", return_date=day)

    def entry(self, source_type):
        return self.con.execute("SELECT l.account_code, l.debit, l.credit FROM journal_lines l JOIN journal_entries e "
                                "ON e.id = l.entry_id WHERE e.source_type=? ORDER BY e.id DESC, l.line_no",
                                (source_type,)).fetchall()

    def segments(self):
        return self.con.execute("SELECT return_line_id, segment_no, layer_id, qty_in, hist_in, base_in, "
                                "carried_remaining, status FROM defective_stock ORDER BY id").fetchall()
