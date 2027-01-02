"""The wide invoice report keeps names readable across filter changes and never splits printed figures."""
import os
import unittest

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from PySide6.QtWidgets import QApplication

from morv.infra import reports
from morv.ui import report_export, reports_page, workers
from morv.ui.session import Session
from tests import test_tradein_report as base


class InvoiceReportScreenTest(unittest.TestCase):
    setUpClass = classmethod(lambda cls: setattr(cls, "app", QApplication.instance() or QApplication([])))
    setUp, tearDown = base.InvoiceProfitabilityTest.setUp, base.InvoiceProfitabilityTest.tearDown
    post, mixed_book = base.InvoiceProfitabilityTest.post, base.InvoiceProfitabilityTest.mixed_book
    trade_in_id = base.InvoiceProfitabilityTest.trade_in_id

    def test_the_name_column_keeps_its_floor_after_switching_filters(self):
        self.mixed_book()
        sync, workers.SYNC = workers.SYNC, True
        page = reports_page.ReportsPage(Session(self.con, self.admin))
        try:
            page.resize(900, 600)
            page.show()
            page.from_edit.setText("2026-11-01")
            page.to_edit.setText("2026-11-30")
            page.set_filter(reports_page.CUSTOM)
            page.report_combo.setCurrentIndex(page.report_combo.findData("tradein_profitability"))
            for choice in ("all", "without", "all", "with"):
                page.account_combo.setCurrentIndex(page.account_combo.findData(choice))
                for _ in range(20):
                    self.app.processEvents()
                width = page.view.horizontalHeader().sectionSize(page.table.stretch)
                if len(page.table.headers) > reports_page.WIDE_REPORT_COLUMNS:          # the floor is for wide grids
                    self.assertGreaterEqual(width, reports_page.WIDE_REPORT_NAME_WIDTH, choice)
        finally:
            workers.SYNC = sync
            page.close()
            page.deleteLater()

    def test_only_a_very_wide_printed_grid_forbids_breaking_a_figure(self):
        self.mixed_book()
        build = lambda choice: reports.build(self.con, "tradein_profitability", "2026-11-01", "2026-11-30", choice)
        self.assertIn("white-space:nowrap", report_export.table_html(build("all")))
        self.assertNotIn("white-space:nowrap", report_export.table_html(build("without")))


class ReportHeadlineTest(unittest.TestCase):
    def head(self, subtitle, key="trial"):
        return reports.headline(reports.Table(key, "عنوان", subtitle, ("أ",), (reports.TEXT,), ()))

    def test_explanations_go_while_the_period_and_warnings_stay(self):
        self.assertEqual(self.head("من 2026-01-01 إلى 2026-01-31 · القيمة دون الضريبة · يطابق الدفتر"),
                         "من 2026-01-01 إلى 2026-01-31")
        for alert in ("تحذير: الدفتر 1310 = 5.00", "لا يطابق الدفتر: الفرق 5.00", "غير متوازن: الفرق 5.00"):
            self.assertEqual(self.head(f"حتى 2026-01-31 · {alert}"), f"حتى 2026-01-31 · {alert}")

    def test_a_document_outside_the_report_catalogue_keeps_its_whole_text(self):
        self.assertEqual(self.head("شروط العرض · التسليم خلال أسبوع", key="rfq"), "شروط العرض · التسليم خلال أسبوع")
