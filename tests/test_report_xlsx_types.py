"""Excel export keeps numbers, dates and percentages as real spreadsheet values, and codes as text."""
import datetime
import tempfile
import unittest
from pathlib import Path

from morv.infra.reports import CODE, DATE, MONEY, TEXT, Table
from tests.qt_app import require_qt


def table():
    rows = (("line", ("2026-11-05", "12", "TR-1", "0012", "85.7%", 150050, "x")),
            ("line", ("2026-11-06", "3", "TR-2", "0100", "5%", -200, "y")),
            ("grand", ("", "15", "", "", "", 149850, "")))
    return Table("t", "عنوان", "من 2026-11-01 إلى 2026-11-30", ("التاريخ", "الفواتير", "الكود", "رقم", "النسبة", "المبلغ", "ملاحظة"),
                 (DATE, CODE, CODE, CODE, CODE, MONEY, TEXT), rows, 6)


@require_qt()
class XlsxTypesTest(unittest.TestCase):
    def cells(self):
        from openpyxl import load_workbook
        from morv.ui import report_export
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "t.xlsx"
            report_export.export_xlsx(table(), str(path))
            workbook = load_workbook(path)
            try:
                sheet = workbook.active
                first = int(sheet.freeze_panes[1:])
                return [[(c.value, c.number_format, c.data_type) for c in sheet[first + i]] for i in range(3)]
            finally:
                workbook.close()

    def test_dates_counts_percentages_and_money_are_real_values_and_codes_stay_text(self):
        first, second, grand = self.cells()
        self.assertEqual((first[0][0], first[0][1]), (datetime.datetime(2026, 11, 5), "yyyy-mm-dd"))
        self.assertEqual((first[1][0], first[1][2]), (12, "n"))
        self.assertEqual((first[2][0], first[2][2]), ("TR-1", "s"))               # a mixed-looking code column is text
        self.assertEqual((first[3][0], first[3][2]), ("0012", "s"))               # a leading zero is part of the code
        self.assertEqual((first[4][0], first[4][1]), (0.857, "0.0%"))
        self.assertEqual((second[4][0], second[4][1]), (0.05, "0%"))
        self.assertEqual((first[5][0], first[5][1]), (1500.5, "#,##0.00;-#,##0.00;0.00"))
        self.assertEqual(second[5][0], -2.0)
        self.assertEqual((grand[1][0], grand[0][0], grand[4][0]), (15, None, None))

    def test_a_column_that_mixes_numbers_and_codes_is_never_half_converted(self):
        from morv.ui.report_export import _typed_column
        self.assertIsNone(_typed_column(["12", "TR-1"], CODE))
        self.assertIsNone(_typed_column(["1234567890"], CODE))                     # ten digits: a barcode, not a count
        self.assertEqual(_typed_column(["12", "", "7"], CODE), "whole")
        self.assertIsNone(_typed_column(["2026-11-05", "غير معروف"], DATE))


if __name__ == "__main__":
    unittest.main()
