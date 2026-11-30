"""P07 stage 5: read-only defective views, repair quote and permission-free totals."""
from morv.infra import defective_disposals as dd
from morv.infra import defective_view as dv
from morv.infra.defective_disposals import DefectiveError, RepairIn
from tests.defective_helpers import Stage1Base

DAY = "2026-11-15"


class ViewTest(Stage1Base):
    def setUp(self):
        super().setUp()
        self.writedown([self.layers[0]], 95000)
        sale, line = self.sell(4, "sale-v5-0001")
        self.defect(sale, line, 4, "ret-v5-0001")
        self.seg = self.con.execute("SELECT id FROM defective_stock").fetchone()[0]

    def classify(self, status):
        dd.classify(self.con, self.admin, request_key="cls-v5-" + status, segment_ids=[self.seg], status=status,
                    disposal_date=DAY, reason="فحص", reference="فحص-1")

    def test_totals_cover_all_open_segments_by_status(self):
        self.assertEqual(dv.totals(self.con), {"qty": 4, "value": 380000, "pending": 4, "cosmetic": 0, "safety": 0})
        self.classify("cosmetic")
        self.assertEqual(dv.totals(self.con), {"qty": 4, "value": 380000, "pending": 0, "cosmetic": 4, "safety": 0})

    def test_rows_filter_and_search(self):
        self.assertEqual(len(dv.rows(self.con)), 1)
        self.assertEqual(dv.rows(self.con, status="cosmetic"), [])
        row = dv.rows(self.con)[0]
        self.assertEqual((row[0], row[4], row[5], row[6]), (self.seg, 4, 380000, "pending"))
        self.assertEqual(len(dv.rows(self.con, query=row[2])), 1)
        self.assertEqual(len(dv.rows(self.con, query=row[8])), 1)
        self.assertEqual(dv.rows(self.con, query="لا يوجد-أبدا"), [])

    def test_repair_quote_matches_repair_posting(self):
        self.classify("cosmetic")
        quote = dd.repair_quote(self.con, RepairIn(self.seg, 1, 90000), DAY)
        self.assertEqual((quote[0], quote[3]), (95000, 90000))
        dd.repair(self.con, self.admin, request_key="rep-v5-0001", lines=[RepairIn(self.seg, 1, 90000)],
                  disposal_date=DAY, reason="إصلاح", reference="ع-1")
        self.assertEqual(dv.totals(self.con)["qty"], 3)

    def test_repair_quote_refuses_non_cosmetic(self):
        with self.assertRaisesRegex(DefectiveError, "التجميلي"):
            dd.repair_quote(self.con, RepairIn(self.seg, 1, 90000), DAY)

    def test_history_marks_reversed_documents(self):
        self.classify("cosmetic")
        before = dv.history(self.con)
        self.assertEqual((before[0][3], before[0][7], before[0][8]), ("classify", 0, 0))
        dd.reverse(self.con, self.admin, request_key="rev-v5-0001", disposal_id=before[0][0], reason="خطأ",
                   reverse_date=DAY)
        after = dv.history(self.con)
        self.assertEqual(len(after), 2)
        self.assertEqual(after[0][8], 1)
        self.assertEqual(after[1][7], 1)
        self.assertEqual(dv.origin(self.con, self.seg)["status"], "pending")
