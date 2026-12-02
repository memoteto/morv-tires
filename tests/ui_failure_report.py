"""Capture the inventory field regression evidence before the failing widget is destroyed."""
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
