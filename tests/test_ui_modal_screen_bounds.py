"""Regression: default modals must fit the actual available screen near parent edges."""
import unittest

from tests.qt_app import assert_no_widget_leaks, get_app, own_widget, require_qt


@require_qt()
class ModalScreenBoundsTest(unittest.TestCase):
    def setUp(self):
        self.app = get_app()
        self.windows = []

    def tearDown(self):
        from PySide6.QtCore import QEvent

        for window in reversed(self.windows):
            window.close()
            window.deleteLater()
        self.app.sendPostedEvents(None, QEvent.Type.DeferredDelete)
        self.app.processEvents()

    def test_modal_size_limits_follow_parent_screen_not_primary(self):
        from unittest.mock import Mock

        from PySide6.QtCore import QRect
        from PySide6.QtGui import QGuiApplication
        from PySide6.QtWidgets import QWidget

        from morv.ui.modal import Modal

        primary = QGuiApplication.primaryScreen().availableGeometry()
        # Simulated secondary screen: different size and origin, no real second
        # display required in the offscreen CI environment.
        secondary = QRect(primary.right() + 1, primary.top(),
                          primary.width() - 120, primary.height() - 100)
        screen = Mock()
        screen.availableGeometry.return_value = secondary

        class ParentOnSecondary(QWidget):
            def screen(self):
                return screen

        parent = ParentOnSecondary()
        self.windows.append(parent)
        for table_mode in (False, True):
            with self.subTest(table_mode=table_mode):
                dialog = Modal("نموذج", parent, width=primary.width(),
                               table_mode=table_mode, height=primary.height())
                self.windows.append(dialog)
                self.assertEqual(dialog.width(), secondary.width() - 40)
                self.assertEqual(dialog.maximumHeight(), secondary.height() - 60)
                if table_mode:
                    self.assertEqual(dialog.height(), secondary.height() - 60)

    def test_default_form_stays_inside_screen_near_parent_edges(self):
        from PySide6.QtCore import Qt
        from PySide6.QtGui import QGuiApplication
        from PySide6.QtWidgets import QLabel, QWidget

        from morv.ui.modal import Modal

        available = QGuiApplication.primaryScreen().availableGeometry()
        parent = QWidget(None, Qt.WindowType.Window | Qt.WindowType.FramelessWindowHint)
        self.windows.append(parent)
        parent.setFixedSize(100, 100)
        parent.show()
        self.app.processEvents()
        for x, y in ((available.left(), available.top()),
                     (available.right() - 99, available.bottom() - 99)):
            with self.subTest(x=x, y=y):
                parent.move(x, y)
                self.app.processEvents()
                dialog = Modal("نموذج", parent, width=460)
                self.windows.append(dialog)
                for i in range(8):
                    dialog.body.addWidget(QLabel(f"حقل {i}"))
                dialog.add_footer("حفظ", dialog.accept)
                dialog.show()
                self.app.processEvents()
                # Verify the fixture really requires a clamp, not just a centered window.
                ideal = dialog.frameGeometry()
                ideal.moveCenter(parent.frameGeometry().center())
                self.assertFalse(available.contains(ideal), "fixture must exercise an edge")
                self.assertTrue(available.contains(dialog.frameGeometry()),
                                f"modal outside screen: {dialog.frameGeometry()} vs {available}")
                footer = dialog.footer
                self.assertTrue(footer.isVisibleTo(dialog))
                self.assertTrue(dialog.rect().contains(footer.geometry().translated(
                    footer.parentWidget().mapTo(dialog, footer.parentWidget().rect().topLeft()))))
                dialog.close()


@require_qt()
class ModalDefaultsTest(unittest.TestCase):
    def setUp(self):
        self.app = get_app()
        assert_no_widget_leaks(self)

    def settle(self):
        for _ in range(8):
            self.app.processEvents()

    def test_semantic_sizes_inherit_screen_limits_and_table_contract(self):
        from morv.ui.modal import Modal
        from morv.ui.tokens import LAYOUT

        for size, width in (("small", 460), ("medium", 600), ("large", 900),
                            ("table", LAYOUT["document_dialog_width"])):
            with self.subTest(size=size):
                dlg = own_widget(self, Modal("نموذج", size=size))
                screen = dlg.screen().availableGeometry()
                self.assertEqual(dlg.width(), min(width, screen.width() - 40))
                self.assertEqual(dlg.table_mode, size == "table")
                self.assertEqual(dlg.scroll is None, size == "table")

    def test_new_form_refits_visible_content_without_local_handlers(self):
        from PySide6.QtCore import Qt
        from PySide6.QtWidgets import QLabel, QWidget
        from morv.ui.modal import Modal

        self.addCleanup(self.app.setLayoutDirection, self.app.layoutDirection())
        self.app.setLayoutDirection(Qt.LayoutDirection.RightToLeft)
        dlg = own_widget(self, Modal("نموذج جديد"))
        dlg.body.addWidget(QLabel("تفاصيل"))
        details = QWidget()
        details.setMinimumHeight(1000)
        dlg.body.addWidget(details)
        details.hide()
        save = dlg.add_footer("حفظ", dlg.accept)
        dlg.show()
        self.settle()
        compact = dlg.height()
        self.assertEqual(dlg.scroll.verticalScrollBar().maximum(), 0)

        details.show()
        self.settle()
        self.assertGreater(dlg.height(), compact)
        self.assertGreater(dlg.scroll.verticalScrollBar().maximum(), 0)
        self.assertTrue(dlg.screen().availableGeometry().contains(dlg.frameGeometry()))
        self.assertFalse(dlg.scroll.isAncestorOf(save))
        cancel = dlg.footer_layout.itemAt(1).widget()
        self.assertGreater(save.x(), cancel.x())
        footer_before = dlg.footer.mapTo(dlg, dlg.footer.rect().topLeft())
        dlg.scroll.verticalScrollBar().setValue(dlg.scroll.verticalScrollBar().maximum())
        self.settle()
        self.assertEqual(dlg.footer.mapTo(dlg, dlg.footer.rect().topLeft()), footer_before)
        details.hide()
        self.settle()
        self.assertEqual(dlg.height(), compact)
        self.assertEqual(dlg.scroll.verticalScrollBar().maximum(), 0)

    def test_screen_change_reapplies_bounds_to_a_visible_form(self):
        from unittest.mock import Mock, patch
        from PySide6.QtCore import QRect
        from PySide6.QtWidgets import QLabel
        from morv.ui.modal import Modal

        dlg = own_widget(self, Modal("نموذج", size="large"))
        for _ in range(40):
            dlg.body.addWidget(QLabel("حقل"))
        dlg.add_footer("حفظ", dlg.accept)
        dlg.show()
        self.settle()
        available = QRect(-900, 0, 720, 540)
        screen = Mock()
        screen.availableGeometry.return_value = available
        with patch.object(dlg, "screen", return_value=screen):
            dlg._screen_changed(screen)
            self.settle()
            self.assertEqual(dlg.width(), 680)
            self.assertLessEqual(dlg.height(), 480)
            self.assertTrue(available.contains(dlg.frameGeometry()))
            self.assertTrue(dlg.footer.isVisibleTo(dlg))

    def test_notice_only_growth_keeps_large_form_inside_screen(self):
        from PySide6.QtCore import QPoint, QRect
        from PySide6.QtWidgets import QWidget

        from morv.ui.modal import Modal
        from tests.qt_app import wait_until
        from tools.ui_audit import _settle

        dlg = own_widget(self, Modal("نموذج طويل"))
        body = QWidget()
        body.setMinimumHeight(dlg.maximumHeight() * 2)
        dlg.body.addWidget(body)
        save = dlg.add_footer("حفظ", dlg.accept)
        dlg.show()
        _settle(self.app)
        available = dlg.screen().availableGeometry()

        def geometry():
            return (dlg.frameGeometry().getRect(), dlg.minimumHeight(),
                    dlg.maximumHeight(), dlg.scroll.minimumHeight(),
                    dlg.scroll.geometry().getRect(), dlg.footer.geometry().getRect())

        def fits():
            return (dlg.minimumHeight() <= dlg.maximumHeight()
                    and dlg.height() <= dlg.maximumHeight()
                    and available.contains(dlg.frameGeometry())
                    and dlg.footer.isVisibleTo(dlg)
                    and dlg.rect().contains(QRect(dlg.footer.mapTo(dlg, QPoint()),
                                                  dlg.footer.size()))
                    and save.isEnabled() and save.isVisibleTo(dlg)
                    and dlg.footer.rect().contains(QRect(save.mapTo(dlg.footer, QPoint()),
                                                         save.size()))
                    and not dlg._content_fit_timer.isActive())

        self.assertTrue(wait_until(fits), f"invalid initial fixture: {geometry()}")
        self.assertEqual(dlg.height(), dlg.maximumHeight())
        self.assertGreater(dlg.scroll.verticalScrollBar().maximum(), 0)
        self.assertFalse(dlg.notice.isVisible())
        initial_height = dlg.height()

        # Unlike folding the scroll body, this changes only the fixed chrome.
        dlg.notice.show_message("تم الإرسال إلى خادم البريد بنجاح؛ الوصول غير مؤكد",
                                "success")
        _settle(self.app)
        self.assertTrue(dlg.notice.isVisibleTo(dlg))
        self.assertTrue(wait_until(fits), f"notice-only overflow: {geometry()}")
        self.assertGreater(dlg.scroll.verticalScrollBar().maximum(), 0)
        dlg.notice.show_message("")
        _settle(self.app)
        self.assertTrue(wait_until(fits), f"notice-clear overflow: {geometry()}")
        self.assertFalse(dlg.notice.isVisible())
        self.assertEqual(dlg.height(), initial_height)

    def test_content_fit_stops_when_the_form_is_idle(self):
        from PySide6.QtTest import QSignalSpy, QTest
        from PySide6.QtWidgets import QLabel
        from morv.ui.modal import Modal

        dlg = own_widget(self, Modal("نموذج ثابت"))
        dlg.body.addWidget(QLabel("تفاصيل"))
        dlg.add_footer("حفظ", dlg.accept)
        dlg.show()
        QTest.qWait(100)
        fits = QSignalSpy(dlg._content_fit_timer.timeout)
        QTest.qWait(100)
        self.assertEqual(fits.count(), 0, "content fitting must not reschedule itself at idle")


@require_qt()
class ModalShowMissingTest(unittest.TestCase):
    def test_a_missing_control_is_scrolled_into_view_after_the_notice_takes_its_room(self):
        import time

        from PySide6.QtWidgets import QCheckBox, QLabel

        from morv.ui.modal import Modal
        app = get_app()
        dlg = own_widget(self, Modal("نموذج طويل", None, size="small"))
        for _ in range(40):
            dlg.body.addWidget(QLabel("سطر"))
        last = QCheckBox("تأكيد في آخر النموذج")
        dlg.body.addWidget(last)
        dlg.show()
        app.processEvents()
        dlg.show_missing(last, "أكّد أولًا")
        deadline = time.monotonic() + 1
        while time.monotonic() < deadline:
            app.processEvents()
            time.sleep(0.01)
        bar = dlg.scroll.verticalScrollBar()
        self.assertGreater(bar.value(), 0)
        top = last.mapTo(dlg.scroll.viewport(), last.rect().topLeft()).y()
        self.assertTrue(0 <= top < dlg.scroll.viewport().height())          # the control is inside the viewport
        self.assertTrue(dlg.notice.isVisibleTo(dlg))
