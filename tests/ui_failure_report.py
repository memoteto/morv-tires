"""Capture synthetic Qt test failure evidence before the failing widgets are destroyed."""
import json
import os
import platform
from pathlib import Path


def capture_inventory_field_failure(failure, tab, field_key, text, test_id):
    target = os.getenv("MORV_UI_FAILURE_DIR")
    if not target:
        return
    try:
        folder = Path(target)
        folder.mkdir(parents=True, exist_ok=True)
        screenshot = folder / "inventory-field.png"
        report = {
            "test": test_id,
            "screen": "Inventory / custom fields",
            "schema_version": 1,
            "commit": os.getenv("GITHUB_SHA"),
            "run_id": os.getenv("GITHUB_RUN_ID"),
            "run_attempt": os.getenv("GITHUB_RUN_ATTEMPT"),
            "platform": platform.platform(),
            "failure": f"{type(failure).__name__}: {failure}",
        }
        try:
            report.update(_inventory_field_metrics(tab, field_key, text))
        except Exception as error:
            report["metrics_error"] = str(error)
        try:
            image_saved = tab.grab().save(str(screenshot))
            if not image_saved:
                failure.add_note("Qt did not save the inventory failure screenshot.")
        except Exception as error:
            image_saved = False
            failure.add_note(f"Inventory failure screenshot unavailable: {error}")
        report["screenshot"] = screenshot.name if image_saved else None
        field = report.get("field")
        if field is not None:
            try:
                detail = folder / "inventory-field-focused.png"
                if _save_field_detail(tab, field["row"], detail):
                    report["focused_screenshot"] = detail.name
            except Exception as error:
                failure.add_note(f"Focused inventory failure screenshot unavailable: {error}")
        (folder / "inventory-field.json").write_text(
            json.dumps(report, ensure_ascii=False, indent=2) + "\n", encoding="utf-8",
        )
    except Exception as error:
        failure.add_note(f"Inventory failure report unavailable: {error}")


def _inventory_field_metrics(tab, field_key, text):
    from PySide6.QtCore import QRect, Qt, qVersion
    from PySide6.QtGui import QFontInfo, QFontMetrics
    from PySide6.QtWidgets import QApplication, QStyle, QStyleOptionViewItem

    table = tab.table
    app = QApplication.instance()
    result = {
        "qt_version": qVersion(),
        "qt_platform": app.platformName(),
        "viewport_width": table.viewport().width(),
        "column_widths": [table.columnWidth(col) for col in range(table.columnCount())],
        "word_wrap": table.wordWrap(),
        "horizontal_scroll_visible": table.horizontalScrollBar().isVisible(),
        "layout_direction": table.layoutDirection().name,
        "text_elide_mode": table.textElideMode().name,
        "style": table.style().metaObject().className(),
        "stylesheet_length": len(app.styleSheet()),
        "resize_timer_active": tab.columns.timer.isActive(),
    }
    for row in range(table.rowCount()):
        item = table.item(row, 0)
        if item is None or item.data(Qt.ItemDataRole.UserRole) != field_key:
            continue
        index = table.model().index(row, 0)
        option = QStyleOptionViewItem()
        table.initViewItemOption(option)
        option.rect = table.visualRect(index)
        option.text = item.text()
        option.features |= QStyleOptionViewItem.ViewItemFeature.HasDisplay
        if table.wordWrap():
            option.features |= QStyleOptionViewItem.ViewItemFeature.WrapText
        font_role = item.data(Qt.ItemDataRole.FontRole)
        if font_role is not None:
            option.font = font_role.resolve(option.font)
        area = table.style().subElementRect(QStyle.SubElement.SE_ItemViewItemText, option, table)
        metrics = QFontMetrics(option.font)
        wrapped = metrics.boundingRect(
            QRect(0, 0, max(1, area.width()), 10000), Qt.TextFlag.TextWordWrap.value, text,
        )
        result["field"] = {
            "row": row,
            "row_height": table.rowHeight(row),
            "qt_row_hint": table.sizeHintForRow(row),
            "cell_rect": option.rect.getRect(),
            "style_text_rect": area.getRect(),
            "font": option.font.toString(),
            "resolved_font_family": QFontInfo(option.font).family(),
            "unwrapped_text_width": metrics.horizontalAdvance(text),
            "font_line_height": metrics.height(),
            "estimated_wrapped_text_height": wrapped.height(),
            "synthetic_text": text,
        }
        break
    else:
        result["field"] = None
    return result


def _save_field_detail(tab, row, target):
    from PySide6.QtWidgets import QAbstractItemView

    table = tab.table
    scrollbar = table.verticalScrollBar()
    original_position = scrollbar.value()
    try:
        table.scrollToItem(table.item(row, 0), QAbstractItemView.ScrollHint.PositionAtTop)
        return tab.grab().save(str(target))
    finally:
        scrollbar.setValue(original_position)

def capture_ui_failure(target, test_id, error_type):
    import re
    import tempfile

    root = Path(target)
    root.mkdir(parents=True, exist_ok=True)
    prefix = re.sub(r"[^A-Za-z0-9_-]", "_", test_id)[-80:] + "-"
    folder = Path(tempfile.mkdtemp(prefix=prefix, dir=root))
    report = {
        "schema_version": 1,
        "test": test_id,
        "failure_type": error_type,
        "commit": os.getenv("GITHUB_SHA"),
        "run_id": os.getenv("GITHUB_RUN_ID"),
        "run_attempt": os.getenv("GITHUB_RUN_ATTEMPT"),
        "platform": platform.platform(),
        "windows": [],
    }
    try:
        _capture_visible_windows(folder, report)
    except Exception as error:
        report["capture_error"] = type(error).__name__
    (folder / "failure.json").write_text(
        json.dumps(report, ensure_ascii=False, indent=2) + "\n", encoding="utf-8",
    )


def _capture_visible_windows(folder, report):
    import sys

    if "PySide6.QtWidgets" not in sys.modules:
        report["capture_status"] = "qt-not-loaded"
        return
    from PySide6.QtCore import QThread, qVersion
    from PySide6.QtWidgets import QApplication, QWidget
    from shiboken6 import isValid

    app = QApplication.instance()
    if not isinstance(app, QApplication):
        report["capture_status"] = "no-application"
        return
    if QThread.currentThread() != app.thread():
        report["capture_status"] = "not-gui-thread"
        return
    report.update(qt_version=qVersion(), qt_platform=app.platformName(),
                  layout_direction=app.layoutDirection().name,
                  stylesheet_length=len(app.styleSheet()))
    active = app.activeWindow()
    windows = [w for w in app.topLevelWidgets()
               if isinstance(w, QWidget) and isValid(w) and w.isVisible()]
    windows.sort(key=lambda w: (w is not active, type(w).__name__))
    report["visible_window_count"] = len(windows)
    report["capture_status"] = "captured" if windows else "no-visible-windows"
    for index, window in enumerate(windows[:4]):
        entry = {"index": index, "class": type(window).__name__}
        report["windows"].append(entry)
        try:
            entry.update(_widget_metrics(window))
            entry.update(_table_metrics(window))
        except Exception as error:
            entry["metrics_error"] = type(error).__name__
        try:
            filename = f"window-{index}.png"
            # Do not process events, resize, scroll or show widgets to obtain evidence.
            if window.width() * window.height() <= 4_000_000 and window.grab().save(str(folder / filename)):
                entry["screenshot"] = filename
            else:
                entry["screenshot_error"] = "size-limit-or-save-failed"
        except Exception as error:
            entry["screenshot_error"] = type(error).__name__


def _widget_metrics(widget):
    from PySide6.QtGui import QFontInfo

    return {
        "geometry": widget.geometry().getRect(),
        "minimum_size": widget.minimumSize().toTuple(),
        "size_hint": widget.sizeHint().toTuple(),
        "layout_direction": widget.layoutDirection().name,
        "font_family": QFontInfo(widget.font()).family(),
    }


def _table_metrics(window):
    from PySide6.QtWidgets import QTableView
    from shiboken6 import isValid

    tables = [table for table in window.findChildren(QTableView)
              if isValid(table) and table.isVisible()]
    data = {"visible_table_count": len(tables), "tables": []}
    for table in tables[:12]:
        model = table.model()
        rows = model.rowCount() if model is not None else 0
        columns = model.columnCount() if model is not None else 0
        data["tables"].append({
            "class": type(table).__name__,
            "geometry": table.geometry().getRect(),
            "viewport_size": table.viewport().size().toTuple(),
            "rows": rows,
            "columns": columns,
            "column_widths": [table.columnWidth(i) for i in range(min(columns, 16))],
            "row_heights": [table.rowHeight(i) for i in range(min(rows, 8))],
            "horizontal_scroll_maximum": table.horizontalScrollBar().maximum(),
            "vertical_scroll_maximum": table.verticalScrollBar().maximum(),
            "word_wrap": table.wordWrap(),
        })
    return data
