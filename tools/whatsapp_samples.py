"""Capture the full and quick party forms with their shared WhatsApp checkbox."""
from PySide6.QtCore import QPoint, QRect

from morv.infra import customers, suppliers, whatsapp_consents
from morv.ui.customers_page import CustomerDialog
from morv.ui.pos_page import QuickCustomerDialog
from morv.ui.purchases_page import _NewSupplierDialog
from morv.ui.suppliers_page import SupplierDialog


def _party(session, kind, name, phone, alternate):
    con, by = session.con, session.user
    table = "customers" if kind == "customer" else "suppliers"
    row = con.execute(f"SELECT id FROM {table} WHERE mobile=?", (phone,)).fetchone()
    if kind == "customer":
        if row:
            return customers.get(con, row[0])
        return customers.create(con, by, customers.Customer(None, name, phone, alternate),
                                whatsapp_consent=True)
    if row:
        return suppliers.get(con, row[0])
    return suppliers.create(con, by, suppliers.Supplier(None, name, phone, alternate))


def capture_consent_dialogs(win, session, app, out, tag, report, screen_h, capture):
    from tools.ui_audit import _settle

    _capture_quick(win, session, app, out, tag, report, screen_h, capture, _settle)

    for cls, kind, name, phone, alternate in (
            (CustomerDialog, "customer", "عميل تجريبي", "01099997771", "01199997771"),
            (SupplierDialog, "supplier", "مورد تجريبي", "01599997772", "01199997772")):
        party = _party(session, kind, name, phone, alternate)
        state = whatsapp_consents.card_state(session.con, session.user, kind, party.id)
        dlg = cls(session, party, win)
        try:
            dlg.show()
            if dlg.wa.isChecked() != state.checked:
                raise RuntimeError(f"audit: unexpected card consent for {kind}")
            for expanded in (False, True):
                dlg.more.setChecked(expanded)
                _settle(app)
                dlg.scroll.ensureWidgetVisible(dlg.wa)
                _settle(app)
                suffix = "expanded" if expanded else "folded"
                capture(dlg, app, out, f"dlg_whatsapp_card_{kind}_{suffix}_{tag}", report,
                        dialog=True, screen_h=screen_h)
                if (not dlg.footer.isVisible() or not dlg.wa.isVisibleTo(dlg)
                        or dlg.scroll.horizontalScrollBar().maximum()
                        or not dlg.screen().availableGeometry().contains(dlg.frameGeometry())
                        or not dlg.scroll.viewport().rect().contains(
                            QRect(dlg.wa.mapTo(dlg.scroll.viewport(), QPoint()), dlg.wa.size()))):
                    raise RuntimeError(f"audit: consent card clipped at {tag}")
        finally:
            dlg.close()
            dlg.deleteLater()


def _capture_quick(win, session, app, out, tag, report, screen_h, capture, settle):
    for kind, make in (
            ("customer", lambda: QuickCustomerDialog(session, "01099997773", win)),
            ("supplier", lambda: _NewSupplierDialog("مورد تجريبي", "01099997774", session, win))):
        dlg = make()
        try:
            dlg.show()
            if dlg.wa.isChecked():
                raise RuntimeError(f"audit: quick {kind} consent is not opt-in")
            for checked in (False, True):
                if checked:
                    dlg.wa.click()
                settle(app)
                dlg.scroll.ensureWidgetVisible(dlg.wa)
                settle(app)
                state = "checked" if checked else "unchecked"
                capture(dlg, app, out, f"dlg_whatsapp_quick_{kind}_{state}_{tag}", report,
                        dialog=True, screen_h=screen_h)
                if (not dlg.footer.isVisible() or not dlg.wa.isVisibleTo(dlg)
                        or dlg.scroll.horizontalScrollBar().maximum()
                        or not dlg.screen().availableGeometry().contains(dlg.frameGeometry())
                        or not dlg.scroll.viewport().rect().contains(
                            QRect(dlg.wa.mapTo(dlg.scroll.viewport(), QPoint()), dlg.wa.size()))):
                    raise RuntimeError(f"audit: quick consent clipped at {tag}")
        finally:
            dlg.close()
            dlg.deleteLater()
