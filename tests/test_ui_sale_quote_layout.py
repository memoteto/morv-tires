"""Measure the real quote editor's scrolling and fixed controls with synthetic data."""
import json
import os
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from tests.qt_app import get_app, own_widget, require_qt


@require_qt()
class SaleQuoteLayoutTest(unittest.TestCase):
    def test_normal_quote_keeps_header_fixed_and_scrolls_only_rows(self):
        from PySide6.QtCore import QPoint, QRect
        from PySide6.QtWidgets import QScrollArea
        from morv.infra import settings, users
        from morv.infra.db.bootstrap import open_main_db
        from morv.ui import theme
        from morv.ui.adaptive_layout import InvoiceWorkspace
        from morv.ui.sale_quote_dialog import SaleQuoteDialog
        from morv.ui.session import Session
        from tools.try_ux import prepare
        from tools.ui_audit import _settle

        directory = tempfile.TemporaryDirectory(prefix="morv-quote-layout-")
        self.addCleanup(directory.cleanup)
        env = patch.dict(os.environ, {"MORV_DATA_DIR": directory.name})
        env.start()
        self.addCleanup(env.stop)
        path = Path(directory.name)
        prepare(path, activity=True)
        con = open_main_db(path / "morv_tires.db")
        self.addCleanup(con.close)
        settings.put(con, "tax.enabled", "1")
        settings.put(con, "tax.rate", "1400")
        app = get_app()
        theme.apply(app)
        self.addCleanup(theme.apply, app)
        dialog = own_widget(self, SaleQuoteDialog(Session(con, users.list_users(con)[0])))
        dialog.show()
        workspace = dialog.findChild(InvoiceWorkspace)
        self.assertIsNotNone(workspace)
        header = dialog.line_table.headers[0].parentWidget()
        tire = con.execute("SELECT id,kind,name FROM items WHERE code='TR-TRY'").fetchone()
        service = con.execute("SELECT id,kind,name FROM items WHERE code='SV-TRY'").fetchone()
        dialog._add_row(*tire)
        dialog._add_row(*service)
        self.assertIsNotNone(dialog._totals, dialog.notice.text())

        measurements = []
        problems = []
        captures = []
        failure_dir = os.environ.get("MORV_UI_FAILURE_DIR")

        def rect(widget):
            return QRect(widget.mapTo(dialog, QPoint()), widget.size())

        def area_info(area):
            return {
                "viewport": [area.viewport().width(), area.viewport().height()],
                "content": [area.widget().width(), area.widget().height()],
                "minimum": [area.widget().minimumWidth(), area.widget().minimumHeight()],
                "vertical": area.verticalScrollBar().maximum(),
                "horizontal": area.horizontalScrollBar().maximum(),
            }

        def measure(count, dark, width, height):
            theme.apply(app, dark=dark)
            dialog.setFixedSize(width, height)
            _settle(app)
            area = workspace.primary_area
            area.verticalScrollBar().setValue(0)
            area.horizontalScrollBar().setValue(0)
            inner_areas = dialog.line_table.findChildren(QScrollArea)
            for inner in inner_areas:
                inner.verticalScrollBar().setValue(0)
            _settle(app)
            row_area = next((a for a in inner_areas if a.verticalScrollBar().maximum()), None)
            controls = (dialog.customer, dialog.item_search, header)
            before = [list(rect(w).getRect()) for w in controls]
            tag = f"{count}-{width}x{height}-{'dark' if dark else 'light'}"
            info = {
                "case": tag, "dialog": [dialog.width(), dialog.height()],
                "columns": workspace.columns, "column_minima": list(workspace._column_minima()),
                "primary": area_info(area), "summary": area_info(workspace.summary_area),
                "table": list(rect(dialog.line_table).getRect()),
                "table_minimum": [dialog.line_table.minimumSizeHint().width(),
                                  dialog.line_table.minimumSizeHint().height()],
                "header_before": before,
                "rows": [list(rect(row["widget"]).getRect()) for row in dialog._rows],
                "rows_visible": [row["widget"].visibleRegion().contains(row["widget"].rect())
                                 for row in dialog._rows],
                "inner_areas": [area_info(a) for a in inner_areas],
                "save_visible": dialog.save_btn.visibleRegion().contains(dialog.save_btn.rect()),
            }
            if failure_dir:
                captures.append((tag + "-top", dialog.grab()))
            scrolling = row_area or area
            scrolling.verticalScrollBar().setValue(scrolling.verticalScrollBar().maximum())
            _settle(app)
            info["header_after"] = [list(rect(w).getRect()) for w in controls]
            info["scroll_value"] = scrolling.verticalScrollBar().value()
            if failure_dir and info["scroll_value"]:
                captures.append((tag + "-end", dialog.grab()))
            measurements.append(info)
            if (width, height) != (1120, 700):
                return
            if info["columns"] != 2:
                problems.append(tag + ": expected two panes")
            if info["primary"]["vertical"] or info["primary"]["horizontal"]:
                problems.append(tag + ": outer content scrolls")
            if not info["save_visible"]:
                problems.append(tag + ": save action clipped")
            if count == 2 and not all(info["rows_visible"]):
                problems.append(tag + ": two normal rows are not fully visible")
            if count > 2:
                if row_area is None or not info["scroll_value"]:
                    problems.append(tag + ": no independent rows scrolling")
                if info["header_before"] != info["header_after"]:
                    problems.append(tag + ": header or search moves with rows")

        for dark in (False, True):
            for width, height in ((1120, 700), (1053, 554)):
                measure(2, dark, width, height)
        for _ in range(10):
            dialog._add_row(*service)
        self.assertIsNotNone(dialog._totals, dialog.notice.text())
        for dark in (False, True):
            for width, height in ((1120, 700), (1053, 554)):
                measure(12, dark, width, height)

        if problems and failure_dir:
            out = Path(failure_dir) / "sale-quote-layout"
            out.mkdir(parents=True, exist_ok=True)
            for name, pixmap in captures:
                pixmap.save(str(out / (name + ".png")))
            (out / "measurements.json").write_text(
                json.dumps(measurements, indent=2), encoding="utf-8")
        self.assertFalse(problems, "\n".join(problems) + "\n" + json.dumps(measurements))
