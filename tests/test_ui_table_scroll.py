"""Every table drops the horizontal bar Qt keeps when its columns already fit, never a needed one."""
import ast
import unittest
from pathlib import Path

from tests.qt_app import get_app, own_widget, require_qt, wait_until

UI = Path(__file__).resolve().parent.parent / "morv" / "ui"
# dot_pick_dialog turns the horizontal bar off outright.
EXEMPT = {"dot_pick_dialog.py"}
TABLES = {"QTableView", "QTableWidget", "DocumentTableView"}


def _calls(node) -> set:
    return {n.func.id for n in ast.walk(node) if isinstance(n, ast.Call) and isinstance(n.func, ast.Name)}


class EveryTableSettlesTest(unittest.TestCase):
    def test_each_module_that_builds_a_table_attaches_the_central_settler(self):
        for path in sorted(UI.glob("*.py")):
            if path.name in EXEMPT:
                continue
            tree = ast.parse(path.read_text(encoding="utf-8"))
            built = sum(1 for n in ast.walk(tree) if isinstance(n, ast.Assign) and TABLES & _calls(n.value))
            settled = sum(1 for n in ast.walk(tree)
                          if isinstance(n, ast.Call) and getattr(n.func, "id", "") == "ScrollSettler")
            with self.subTest(module=path.name):
                self.assertGreaterEqual(settled, built, "a table is built without ScrollSettler")


@require_qt()
class ScrollSettlerTest(unittest.TestCase):
    def _table(self, column_width):
        from PySide6.QtWidgets import QTableWidget

        from morv.ui.widgets import ScrollSettler

        get_app()
        table = own_widget(self, QTableWidget(1, 3))
        ScrollSettler(table)
        for column in range(3):
            table.setColumnWidth(column, column_width)
        table.resize(600, 200)
        table.show()
        return table

    def test_a_stale_range_is_dropped_when_the_columns_fit(self):
        table = self._table(100)
        bar = table.horizontalScrollBar()
        bar.setRange(0, 2)
        self.assertTrue(wait_until(lambda: bar.maximum() == 0 and not bar.isVisible()))

    def test_a_real_overflow_keeps_its_bar(self):
        table = self._table(400)
        bar = table.horizontalScrollBar()
        self.assertTrue(wait_until(lambda: bar.isVisible() and bar.maximum() > 0))


if __name__ == "__main__":
    unittest.main()
