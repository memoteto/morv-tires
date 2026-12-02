"""Diagnostic for PR 272: real confirmation dialog on a VAT purchase, cancel posts nothing (never merge)."""
import base64
import sys
import unittest

from tests import test_ui_purchases as base
from tests.qt_app import require_qt


@require_qt()
class DiagConfirm(unittest.TestCase):
    setUp = base.PurchasesUiTest.setUp
    dialog = base.PurchasesUiTest.dialog
    add_row = base.PurchasesUiTest.add_row
    invoices = base.PurchasesUiTest.invoices
    _configure_supplier_vat = base.PurchasesUiTest._configure_supplier_vat
    _confirm_vat = base.PurchasesUiTest._confirm_vat
    movements = base.PurchasesUiTest.movements
    item = base.PurchasesUiTest.item
    destroy_on_cleanup = base.PurchasesUiTest.destroy_on_cleanup
    page = base.PurchasesUiTest.page

    def emit(self, name, widget):
        data = widget.grab().toImage()
        from PySide6.QtCore import QBuffer, QByteArray, QIODevice
        raw = QByteArray()
        buf = QBuffer(raw)
        buf.open(QIODevice.OpenModeFlag.WriteOnly)
        data.save(buf, "PNG")
        print(f"DIAGIMG {name} {base64.b64encode(bytes(raw)).decode()}", file=sys.stderr, flush=True)

    def scenario(self, size):
        from unittest import mock

        from morv.ui import modal
        self._configure_supplier_vat("registered")
        dlg = self.dialog()
        dlg.resize(*size)
        dlg.show()
        self.add_row(dlg, self.battery, 2, "100")
        self._confirm_vat(dlg, True)
        dlg.inv_no.setText("S-1")
        dlg.pay_method.setCurrentIndex(dlg.pay_method.findData("1110"))
        dlg.paid.setText("50")
        self.emit(f"summary_{size[0]}", dlg)
        seen = {}

        def grab_ask(parent, title, text, danger=False):
            box = modal.Confirm(title, text, parent, danger)
            box.show()
            self.emit(f"confirm_{size[0]}", box)
            seen["text"] = text
            box.close()
            return False

        with mock.patch("morv.ui.purchases_page.ask", grab_ask):
            dlg.post()
        print(f"DIAG272 size={size} notice={dlg.notice.text()!r} warning={seen.get('text')!r} "
              f"invoices={self.invoices()} movements={self.movements()} posted={dlg.posted}", file=sys.stderr, flush=True)
        self.assertIn("text", seen)
        self.assertEqual((dlg.posted, self.invoices(), self.movements()), (None, 0, []))

    def test_small(self):
        self.scenario((1366, 768))

    def test_large(self):
        self.scenario((1920, 1080))
