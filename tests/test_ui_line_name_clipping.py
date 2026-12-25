"""A wrapped invoice line name never loses the end of a line to its own clip, at any width."""
import unittest

from tests.qt_app import get_app, own_widget, require_qt

NAMES = (
    "إطار تجريبي Michelin Primacy 205/55R16",
    "إطار بريدجستون Turanza T005 215/60R16 95V",
    "بطارية Varta Blue Dynamic 70Ah",
)
ROOM = 30


def _dark_pixels(widget):
    from PySide6.QtGui import QImage
    image = QImage(widget.size(), QImage.Format.Format_Grayscale8)
    image.fill(255)
    widget.render(image)
    data, step, width = bytes(image.constBits()), image.bytesPerLine(), image.width()
    return sum(sum(map((128).__gt__, data[y * step:y * step + width])) for y in range(image.height()))


@require_qt()
class LineNameClippingTest(unittest.TestCase):
    def test_no_ink_is_lost_at_any_label_width(self):
        from PySide6.QtWidgets import QLabel
        from morv.ui import theme
        from morv.ui.invoice_lines import wrapping_line_label
        theme.apply(get_app())
        lost = []
        for name in NAMES:
            for width in range(120, 281):
                label = own_widget(self, wrapping_line_label(name))
                label.setFixedSize(width, 60)
                margins = label.contentsMargins()
                reference = own_widget(self, QLabel(name))
                reference.setWordWrap(True)
                reference.setContentsMargins(ROOM, 0, 0, 0)
                reference.setFixedSize(width - margins.left() - margins.right() + ROOM, 60)
                for widget in (label, reference):
                    widget.show()
                get_app().processEvents()
                if _dark_pixels(label) != _dark_pixels(reference):
                    lost.append((name, width))
                label.hide()
                reference.hide()
        self.assertEqual(lost, [], "text ink was cut off by the label edge at these widths")


if __name__ == "__main__":
    unittest.main()
