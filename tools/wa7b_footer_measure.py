"""Measure actual sale footer ownership and event delivery on the failed WA7b source."""
import json
import time
import unittest

from PySide6.QtCore import QEvent, QObject
from PySide6.QtWidgets import QPushButton
from morv.infra import users
from morv.ui.sales_page import SalesPage
from tests.qt_app import own_widget, wait_until
from tests.test_ui_whatsapp_sale_preview import SaleWhatsAppPreviewTest


class Trace(QObject):
    def __init__(self):
        super().__init__()
        self.events = []

    def eventFilter(self, obj, event):
        if event.type() in (QEvent.Type.Show, QEvent.Type.Hide, QEvent.Type.ShowToParent,
                            QEvent.Type.HideToParent, QEvent.Type.ParentChange):
            self.events.append([obj.text(), event.type().name])
        return False


def measure(case):
    f = case.fixture
    page = own_widget(case, SalesPage(case.session))
    trace = Trace()
    page.show()
    prints = {"طباعة", "معاينة الطباعة"}

    def active_buttons():
        return [button for _grid, buttons in page._action_groups for button in buttons]

    def snapshot(tag):
        active = active_buttons()
        all_buttons = page.preview_footer.findChildren(QPushButton)
        result = {
            "tag": tag, "sale_id": page.current_id,
            "sales": users.has_permission(f.con, f.cashier, "sales.post"),
            "communication": users.has_permission(f.con, f.cashier, "whatsapp.communicate"),
            "footer_visible": page.preview_footer.isVisible(),
            "footer_rows": page.preview_footer_layout.count(),
            "buttons": [{"text": b.text(), "active": b in active,
                         "hidden": b.isHidden(), "visible": b.isVisible(),
                         "relative_visible": b.isVisibleTo(page.preview_footer),
                         "parent_hidden": b.parentWidget().isHidden(),
                         "parent_visible": b.parentWidget().isVisible(),
                         "rect": list(b.geometry().getRect())} for b in all_buttons],
            "active_labels": [b.text() for b in active],
            "events": list(trace.events),
        }
        print("MEASUREMENT " + json.dumps(result, ensure_ascii=False), flush=True)
        return result

    def visible_active():
        return {b.text() for b in active_buttons() if b.isVisibleTo(page.preview_footer)}

    for sale, expected in ((f.sale, True), (f.other_sale, False), (f.anonymous, False)):
        page.show_preview_id(sale.id)
        case.assertEqual(any(b.text() == "معاينة واتساب" and b.isVisibleTo(page.preview_footer)
                             for b in page.preview_footer.findChildren(QPushButton)), expected)
        snapshot("original-sequence")

    users.set_permission(f.con, f.admin, f.cashier.id, "whatsapp.communicate", False)
    page.show_preview_id(f.sale.id)
    for button in active_buttons():
        button.installEventFilter(trace)
    immediate = snapshot("revoked-before-event-loop")
    case.assertEqual(set(immediate["active_labels"]), prints)
    case.assertTrue(immediate["sales"])
    case.assertFalse(immediate["communication"])
    start = time.perf_counter()
    completed = wait_until(lambda: visible_active() == prints)
    elapsed = (time.perf_counter() - start) * 1000
    print(f"EVENT_WAIT completed={completed} elapsed_ms={elapsed:.2f}", flush=True)
    snapshot("revoked-after-event-loop")
    case.assertTrue(completed, "Current print buttons did not become visible")
    case.assertEqual(visible_active(), prints)
    case.assertNotIn("معاينة واتساب", visible_active())

    # Repeat a rebuild with unchanged permission, isolating layout timing from revocation.
    page.show_preview_id(f.sale.id)
    snapshot("same-permission-rebuild-immediate")
    case.assertTrue(wait_until(lambda: visible_active() == prints))
    snapshot("same-permission-rebuild-settled")
    users.set_permission(f.con, f.admin, f.cashier.id, "whatsapp.communicate", True)
    page.show_preview_id(f.sale.id)
    case.assertTrue(wait_until(lambda: visible_active() == prints | {"معاينة واتساب"}))
    snapshot("granted-again-settled")


if __name__ == "__main__":
    baseline = SaleWhatsAppPreviewTest("test_record_action_only_appears_for_eligible_sale")
    result = unittest.TextTestRunner(verbosity=2).run(baseline)
    print(f"BASELINE failures={len(result.failures)} errors={len(result.errors)}", flush=True)
    if result.errors:
        raise SystemExit(2)
    for _test, failure in result.failures:
        if "'طباعة' not found in set()" not in failure:
            raise SystemExit(3)

    case = SaleWhatsAppPreviewTest("test_record_action_only_appears_for_eligible_sale")
    try:
        case.setUp()
        measure(case)
    finally:
        case.doCleanups()
