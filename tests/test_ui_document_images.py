"""Document image export never silently discards a page or publishes an incomplete file."""
import tempfile
import unittest
from pathlib import Path
from zipfile import ZipFile

from tests.qt_app import assert_no_widget_leaks, get_app, own_widget, require_qt


@require_qt()
class DocumentImagesTest(unittest.TestCase):
    def setUp(self):
        self.app = get_app()

    def test_preview_without_print_action_owns_hidden_button(self):
        from PySide6.QtGui import QImage
        from morv.ui import printing

        assert_no_widget_leaks(self)

        def render(_index):
            image = QImage(48, 32, QImage.Format.Format_RGB32)
            image.fill(0xFFFFFFFF)
            return image

        preview = own_widget(self, printing._PagedPreview(None, "معاينة", 1, render))
        self.assertTrue(preview.isAncestorOf(preview.print_btn))
        self.assertTrue(preview.print_btn.isHidden())

    def test_toolbar_and_send_menu_reuse_preview_geometry(self):
        from PySide6.QtCore import QPoint
        from PySide6.QtGui import QImage
        from PySide6.QtWidgets import QPushButton
        from morv.ui import printing
        from tests.qt_app import wait_until

        assert_no_widget_leaks(self)
        image = QImage(200, 300, QImage.Format.Format_RGB32)
        image.fill(0xFFFFFFFF)
        calls = []
        preview = own_widget(self, printing._PagedPreview(None, "معاينة", 2, lambda _: image))
        preview.show()
        self.assertTrue(wait_until(lambda: preview.zoom_btn.isVisible()))
        self.assertTrue(preview.close_btn.isVisible())
        self.assertNotIn("إغلاق", [b.text() for b in preview.findChildren(QPushButton)])
        self.assertGreater(preview.zoom_btn.mapTo(preview, QPoint()).y(),
                           preview.preview_area.mapTo(preview, QPoint()).y())
        self.assertIs(preview.zoom_btn.parentWidget(), preview.footer)
        self.assertFalse(preview.zoom_btn.icon().isNull())
        preview.next_btn.click()
        self.assertEqual(preview.page_index, 1)
        preview.previous_btn.click()
        self.assertEqual(preview.page_index, 0)
        preview.zoom_btn.click()
        self.assertTrue(preview.zoom_btn.isChecked())
        self.assertEqual(preview.zoom_btn.text(), "ملاءمة الصفحة")
        wa = preview.add_send_action("واتساب", lambda: calls.append("wa"))
        email = preview.add_send_action("البريد", lambda: calls.append("email"))
        self.assertEqual([a.text() for a in preview._send_button.menu().actions()], ["واتساب", "البريد"])
        wa.trigger()
        email.trigger()
        self.assertEqual(calls, ["wa", "email"])
        email.setVisible(False)
        wa.setVisible(False)
        self.assertTrue(preview._send_button.isHidden())

    def test_compact_width_tracks_page_shape_and_footer(self):
        from PySide6.QtCore import QPoint, QRect, Qt
        from PySide6.QtGui import QImage
        from morv.ui import printing

        for width, height, roll in ((420, 594, False), (594, 420, False), (180, 900, True)):
            with self.subTest(width=width, height=height, roll=roll):
                image = QImage(width, height, QImage.Format.Format_RGB32)
                image.fill(0xFFFFFFFF)
                preview = own_widget(self, printing._PagedPreview(None, "معاينة", 1, lambda _, image=image: image, roll=roll,
                                                                  print_action=lambda: None))
                preview.setLayoutDirection(Qt.LayoutDirection.RightToLeft)
                download = preview.add_download_actions([("PDF", lambda: None, True)])
                preview.add_send_action("واتساب", lambda: None)
                preview.show()
                for _ in range(10):
                    self.app.processEvents()
                self.assertTrue(preview.navigation.isHidden())
                compact = preview.width()
                self.assertLessEqual(compact, preview.screen().availableGeometry().width())
                if width < height:
                    self.assertLess(compact, 1100)
                self.assertLess(preview.zoom_btn.x(), preview._send_button.x())
                for button in (preview.zoom_btn, preview.print_btn, download, preview._send_button):
                    self.assertTrue(preview.footer.rect().contains(
                        QRect(button.mapTo(preview.footer, QPoint()), button.size())))
                preview.zoom_btn.click()
                for _ in range(10):
                    self.app.processEvents()
                self.assertGreaterEqual(preview.width(), compact)
                preview.zoom_btn.click()
                for _ in range(10):
                    self.app.processEvents()
                self.assertEqual(preview.width(), compact)
                preview.close()

    def test_png_and_numbered_archive_preserve_every_page(self):
        from PySide6.QtGui import QImage, QColor
        from morv.ui import printing

        def render(index):
            image = QImage(48, 32, QImage.Format.Format_RGB32)
            image.fill(QColor.fromRgb(index + 1, 50, 100))
            return image

        with tempfile.TemporaryDirectory() as folder:
            png = Path(folder) / "single.png"
            printing.write_preview_images(1, render, str(png))
            self.assertEqual(QImage(str(png)), render(0))
            archive = Path(folder) / "long.zip"
            printing.write_preview_images(3, render, str(archive))
            with ZipFile(archive) as bundle:
                self.assertEqual(bundle.namelist(), ["page-001.png", "page-002.png", "page-003.png"])
                for index, name in enumerate(bundle.namelist()):
                    self.assertEqual(QImage.fromData(bundle.read(name)), render(index))

    def test_failed_render_or_revocation_never_replaces_existing_archive(self):
        from PySide6.QtGui import QImage
        from morv.ui import printing

        def render(index):
            image = QImage(48, 32, QImage.Format.Format_RGB32)
            image.fill(0xFFFFFFFF)
            return image if index == 0 else QImage()

        with tempfile.TemporaryDirectory() as folder:
            archive = Path(folder) / "long.zip"
            archive.write_bytes(b"original")
            with self.assertRaises(printing.PrintError):
                printing.write_preview_images(2, render, str(archive))
            self.assertEqual(archive.read_bytes(), b"original")
            calls = []

            def review():
                calls.append(1)
                if len(calls) == 4:
                    raise ValueError("permission revoked")

            with self.assertRaisesRegex(ValueError, "permission revoked"):
                printing.write_preview_images(2, lambda _index: render(0), str(archive), review=review)
            self.assertEqual(archive.read_bytes(), b"original")
