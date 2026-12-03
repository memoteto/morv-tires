"""Check exact audit additions while preserving all other persisted data."""
from collections import Counter


def assert_contact_additions(test, con, before, actions):
    old, new = Counter(before), Counter(con.iterdump())
    test.assertFalse(old - new)
    added = list((new - old).elements())
    test.assertEqual(len(added), len(actions))
    test.assertTrue(all(line.startswith('INSERT INTO "audit_log"') for line in added), added)
    actual = con.execute("SELECT action FROM audit_log ORDER BY id DESC LIMIT ?", (len(actions),)).fetchall()
    test.assertEqual(tuple(row[0] for row in reversed(actual)), tuple("whatsapp.contact." + x for x in actions))



def selection_evidence(dialog):
    """Capture selection and actor state without modifying the product."""
    from PySide6.QtCore import Qt

    view = dialog.view
    selection = view.selectionModel()
    index = dialog.model.index(0, 0)
    row = dialog.selected()
    first = dialog.model.rows[0] if dialog.model.rows else None
    header = view.horizontalHeader()
    width = view.viewport().width()
    return {
        "direction": str(view.layoutDirection()), "viewport_width": width,
        "header_width": header.viewport().width(), "header_offset": header.offset(),
        "edge_column": header.logicalIndexAt(width), "inner_column": header.logicalIndexAt(width - 1),
        "visible": view.isVisible(), "enabled": view.isEnabled(),
        "rows": dialog.model.rowCount(), "columns": dialog.model.columnCount(),
        "first_valid": index.isValid(), "first_selectable": bool(index.flags() & Qt.ItemFlag.ItemIsSelectable),
        "selected_indexes": [(i.row(), i.column()) for i in selection.selectedIndexes()],
        "selected_rows": [i.row() for i in selection.selectedRows()],
        "current": (selection.currentIndex().row(), selection.currentIndex().column()),
        "first_status": first.status if first else None,
        "first_actor": repr(first.user_id) if first else None,
        "session_actor": repr(dialog.session.user.id),
        "selected_status": row.status if row else None,
        "selected_actor": repr(row.user_id) if row else None,
        "confirm_enabled": dialog.confirm_button.isEnabled(),
        "notice": dialog.notice.text(),
    }



def click_history_row(dialog, row):
    """Exercise the real viewport click; Qt selectRow probes outside the RTL header."""
    from PySide6.QtCore import Qt
    from PySide6.QtTest import QTest

    index = dialog.model.index(row, 0)
    view = dialog.view
    view.scrollTo(index)
    point = view.visualRect(index).center()
    if not view.viewport().rect().contains(point) or view.indexAt(point) != index:
        raise AssertionError(f"history row is not clickable: {selection_evidence(dialog)}")
    QTest.mouseClick(view.viewport(), Qt.MouseButton.LeftButton, pos=point)
