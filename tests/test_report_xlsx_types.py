"""Excel export: declared date, count and percentage columns become real numbers; codes are never sniffed."""
import datetime
import tempfile
import unittest
from pathlib import Path
from unittest import mock

from morv.infra import reports
from morv.infra.reports import CODE, DATE, MONEY, PERCENT, TEXT, WHOLE, Table
from tests.qt_app import require_qt


def table():
    rows = (("line", ("2026-11-05", "2026-11-05 10:30", "12", "0012", "01001234567", "6221031234567", "85.7%", 150050, "x")),
            ("line", ("غير محدد", "2026-11-06 10:30:15", "3", "0100", "TR-2", "123", "5%", -200, "y")),
            ("grand", ("", "", "15", "", "", "", "", 149850, "")))
    return Table("t", "عنوان", "من 2026-11-01 إلى 2026-11-30",
                 ("التاريخ", "الوقت", "العدد", "رقم", "الهاتف", "الباركود", "النسبة", "المبلغ", "ملاحظة"),
                 (DATE, DATE, CODE, CODE, CODE, CODE, CODE, MONEY, TEXT), rows, 8)


DECLARED = {"t": {"العدد": WHOLE, "النسبة": PERCENT}}


@require_qt()
class XlsxTypesTest(unittest.TestCase):
    def cells(self, declared=None, source=None):
        from openpyxl import load_workbook
        from morv.ui import report_export
        with tempfile.TemporaryDirectory() as tmp, mock.patch.dict(reports.TYPED_COLUMNS, declared or {}):
            path = Path(tmp) / "t.xlsx"
            report_export.export_xlsx(source or table(), str(path))
            workbook = load_workbook(path)
            try:
                sheet = workbook.active
                first = int(sheet.freeze_panes[1:])
                return [[(c.value, c.number_format, c.data_type) for c in sheet[first + i]] for i in range(3)]
            finally:
                workbook.close()

    def test_date_columns_hold_real_dates_even_beside_a_placeholder_and_a_timestamp(self):
        first, second, _grand = self.cells()
        self.assertEqual((first[0][0], first[0][1]), (datetime.datetime(2026, 11, 5), "yyyy-mm-dd"))
        self.assertEqual((first[1][0], first[1][1]), (datetime.datetime(2026, 11, 5, 10, 30), "yyyy-mm-dd hh:mm"))
        self.assertEqual((second[0][0], second[0][2]), ("غير محدد", "s"))                 # a placeholder stays text
        self.assertEqual((second[1][0], second[1][1]), (datetime.datetime(2026, 11, 6, 10, 30, 15),
                                                        "yyyy-mm-dd hh:mm:ss"))

    def test_undeclared_columns_are_never_converted_even_when_they_look_numeric(self):
        first, second, _grand = self.cells()
        for column, expected in ((2, "12"), (3, "0012"), (4, "01001234567"), (5, "6221031234567"), (6, "85.7%")):
            self.assertEqual((first[column][0], first[column][2]), (expected, "s"), column)
        self.assertEqual((second[2][0], second[3][0], second[4][0], second[5][0]), ("3", "0100", "TR-2", "123"))

    def test_declared_count_and_percentage_columns_become_numbers_and_the_rest_stay_text(self):
        first, second, grand = self.cells(DECLARED)
        self.assertEqual((first[2][0], first[2][1], first[2][2]), (12, "0", "n"))
        self.assertEqual((second[2][0], grand[2][0]), (3, 15))
        self.assertEqual((first[6][0], first[6][1], first[6][2]), (0.857, "0.0%", "n"))
        self.assertEqual(second[6][0], 0.05)
        for column, expected in ((3, "0012"), (4, "01001234567"), (5, "6221031234567")):    # codes beside them
            self.assertEqual((first[column][0], first[column][2]), (expected, "s"), column)
        self.assertEqual((second[3][0], second[4][0], second[5][0]), ("0100", "TR-2", "123"))
        self.assertIn(grand[6][0], (None, ""))                                               # an empty cell stays empty

    def test_a_declared_column_keeps_text_that_is_not_a_plain_number(self):
        rows = (("line", ("جديد", "-5")), ("line", ("1e3", "07")), ("line", ("12.5", "٣")))
        source = Table("t", "عنوان", "", ("النسبة", "العدد"), (CODE, CODE), rows, 0)
        cells = self.cells(DECLARED, source)
        self.assertEqual([c[0][0] for c in cells[:3]], ["جديد", "1e3", "12.5"])
        self.assertEqual([c[1][0] for c in cells[:3]], [-5, 7, "٣"])

    def test_money_stays_a_formatted_number(self):
        first, second, _grand = self.cells()
        self.assertEqual((first[7][0], first[7][1], first[7][2]), (1500.5, "#,##0.00;-#,##0.00;0.00", "n"))
        self.assertEqual(second[7][0], -2.0)


if __name__ == "__main__":
    unittest.main()
