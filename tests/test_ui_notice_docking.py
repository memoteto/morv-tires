"""A warning on an invoice screen never moves or covers anything, in sales and purchases, in both themes and sizes."""
import unittest
from unittest.mock import patch

from tests.qt_app import require_qt
from tests.test_ui_pos_customer_lookup import PosFixture

SIZES = ((1093, 614), (1366, 768), (1920, 1080))
SHORT = "تحذير قصير."
LONG = "تحذير تجريبي طويل يوضح سبب المنع ويبقى ظاهرًا حتى تتم معالجته من المستخدم قبل المتابعة. " * 6


@require_qt()
class NoticeDockingTest(PosFixture):
    def open_page(self, key, size):
        from morv.ui.shell import MainWindow
        win = MainWindow(self.session, self.app)
        win.health_timer.stop()
        win.resize(*size)
        win.show()
        if key == "sales":
            win.go_key("pos")
            page = win.pages["sales"].form_page
        else:
            win.go_key("purchases")
            win.pages["purchases"].open_form()
            page = win.pages["purchases"].form_page
        self.settle()
        return win, page

    def item(self, kind, code, name, price):
        from morv.core.text import norm_ar
        item_id = self.con.execute(
            "INSERT INTO items (kind, code, name, name_norm, price_retail, price_wholesale, price_super) "
            "VALUES (?,?,?,?,?,?,?)", (kind, code, name, norm_ar(name), price, price, price)).lastrowid
        return item_id

    def settle(self):
        for _ in range(4):
            self.app.processEvents()

    def snapshot(self, page):
        """Top-left of every visible widget under the page except the notice itself, in page coordinates."""
        from PySide6.QtCore import QPoint
        from PySide6.QtWidgets import QWidget
        found = {}
        for widget in page.findChildren(QWidget):
            if widget is page.notice or page.notice.isAncestorOf(widget) or not widget.isVisibleTo(page):
                continue
            found[widget] = widget.mapTo(page, QPoint(0, 0))
        return found

    def facts(self, page):
        from PySide6.QtWidgets import QAbstractScrollArea
        area = page.findChildren(QAbstractScrollArea)
        return {"scroll": [a.verticalScrollBar().value() for a in area],
                "notice": (page.notice.geometry().getRect(), page.notice.isVisibleTo(page)),
                "page": page.size().toTuple()}

    def check(self, key, size, dark, rows, clear=False):
        from morv.ui.widgets import dispose
        try:
            self.run_case(key, size, dark, rows, clear)
        finally:
            dispose(self.last_window, self.app)

    def run_case(self, key, size, dark, rows, clear):
        from PySide6.QtCore import QPoint, QRect
        from PySide6.QtWidgets import QAbstractButton, QComboBox, QLabel, QLineEdit, QWidget
        from morv.ui import theme
        theme.apply(self.app, dark=dark)
        self.last_window, page = self.open_page(key, size)
        for n in range(rows):
            code = f"NT-{key[0]}{size[0]}{int(dark)}{rows}{int(clear)}-{n}"
            item = self.item("tire", code, f"إطار اختبار {n}", 100000 + n)
            if key == "sales":
                page._add_row(item, "tire", f"إطار اختبار {n}", qty=1)
            else:
                page._add_row(item, "tire", f"إطار اختبار {n}")
        if clear:
            page.notice.show_message("")
        self.settle()
        before, before_facts = self.snapshot(page), self.facts(page)
        workspace = page.invoice_layout.size()
        slot = None
        for step, (text, level) in enumerate(((SHORT, "warn"), (LONG, "error"), (SHORT, "warn"), (LONG, "warn"))):
            page.notice.show_message(text, level)
            self.settle()
            after, after_facts = self.snapshot(page), self.facts(page)
            context = (f"{key} {size} dark={dark} rows={rows} clear={clear} step={step}\n"
                       f"before={before_facts}\nafter={after_facts}")
            self.assertTrue(page.notice.isVisibleTo(page), context)
            moved = {w.metaObject().className() + ":" + w.objectName(): (before[w].toTuple(), after[w].toTuple())
                     for w in before if w in after and before[w] != after[w]}
            self.assertEqual(moved, {}, "nothing moves when the message appears or changes length\n" + context)
            self.assertEqual(page.invoice_layout.size(), workspace, "the workspace keeps its size\n" + context)
            slot = page.notice.height() if slot is None else slot
            self.assertEqual(page.notice.height(), slot, "the message keeps one constant height\n" + context)
            box = QRect(page.notice.mapTo(page, QPoint(0, 0)), page.notice.size())
            self.assertTrue(QRect(QPoint(0, 0), page.size()).contains(box), "the whole message is inside the page\n" + context)
            for widget in page.findChildren(QWidget):
                if not isinstance(widget, (QAbstractButton, QLabel, QLineEdit, QComboBox)):
                    continue
                if (widget is page.notice or page.notice.isAncestorOf(widget) or widget.isAncestorOf(page.notice)
                        or not widget.isVisibleTo(page) or widget.visibleRegion().isEmpty()):
                    continue
                rect = QRect(widget.mapTo(page, QPoint(0, 0)), widget.size())
                self.assertFalse(rect.intersects(box),
                                 f"the message covers {widget.metaObject().className()} {widget.objectName()!r}\n" + context)
        self.assertTrue(page.notice.is_elided() and page.notice.toolTip() == LONG, "long text is elided with full tooltip")
        with patch("morv.ui.modal.Message") as dialog:
            page.notice.show_details()
        self.assertEqual(dialog.call_args.args[1], LONG, "the details dialog carries the whole message")
        page.notice.show_message("")
        self.settle()
        self.assertEqual(self.snapshot(page), before, "hiding it restores every position\n" + context)
        self.assertEqual(page.invoice_layout.size(), workspace)

    def test_sales_and_purchases_in_both_themes_and_every_size(self):
        for key in ("sales", "purchases"):
            for dark in (False, True):
                for size in SIZES:
                    for rows, clear in ((0, False), (3, False), (0, True), (3, True)):
                        with self.subTest(page=key, dark=dark, size=size, rows=rows, clear=clear):
                            self.check(key, size, dark, rows, clear)


if __name__ == "__main__":
    unittest.main()
