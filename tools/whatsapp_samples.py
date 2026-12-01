"""Capture isolated, real WhatsApp consent dialog states in the central visual audit."""
from morv.infra import customers, suppliers, whatsapp_consents
from morv.ui.whatsapp_consent_dialog import WhatsAppConsentDialog


def _party(session, kind, name, phone, alternate):
    con, by = session.con, session.user
    table = "customers" if kind == "customer" else "suppliers"
    row = con.execute(f"SELECT id FROM {table} WHERE mobile=?", (phone,)).fetchone()
    if row:
        return row[0]
    if kind == "customer":
        return customers.create(con, by, customers.Customer(None, name, phone, alternate)).id
    return suppliers.create(con, by, suppliers.Supplier(None, name, phone, alternate)).id


def capture_consent_dialogs(win, session, app, out, tag, report, screen_h, capture):
    con, by = session.con, session.user
    customer = _party(session, "customer", "عميل تجريبي للموافقات", "01099997771", "01199997771")
    supplier = _party(session, "supplier", "مورد تجريبي للموافقات", "01599997772", "01199997772")
    for kind, party_id, purpose, phone in (
            ("customer", customer, "sale", "+201099997771"),
            ("supplier", supplier, "supplier_statement", "+201599997772")):
        key = kind, party_id, purpose, phone
        state = whatsapp_consents.status(con, by, *key)
        if state is None:
            state = whatsapp_consents.grant(con, by, *key, confirmed=True, expected=None)
        if kind == "supplier" and state.active:
            whatsapp_consents.revoke(con, by, *key, expected=state)
        dialog = WhatsAppConsentDialog(session, kind, party_id, win)
        try:
            dialog.show()
            dialog.phone.setCurrentIndex(dialog.phone.findData(phone))
            dialog.purpose.setCurrentIndex(dialog.purpose.findData(purpose))
            expected = "سحب الموافقة" if kind == "customer" else "تسجيل الموافقة"
            if not dialog.apply_btn.isEnabled() or dialog.apply_btn.text() != expected:
                raise RuntimeError(f"audit: wrong consent state for {kind}")
            capture(dialog, app, out, f"dlg_whatsapp_consent_{kind}_{tag}", report,
                    dialog=True, screen_h=screen_h)
            if (not dialog.footer.isVisible() or dialog.scroll.horizontalScrollBar().maximum()
                    or (screen_h >= 768 and dialog.scroll.verticalScrollBar().maximum())
                    or dialog.scroll.widget().minimumSizeHint().width() > dialog.scroll.viewport().width()
                    or not dialog.screen().availableGeometry().contains(dialog.frameGeometry())):
                raise RuntimeError(f"audit: consent dialog clipped at {tag}")
            if kind == "customer":
                dialog.purpose.setCurrentIndex(dialog.purpose.findData("customer_statement"))
                if not dialog.apply_btn.isEnabled() or dialog.apply_btn.text() != "تسجيل الموافقة":
                    raise RuntimeError("audit: missing ungranted consent state")
                capture(dialog, app, out, f"dlg_whatsapp_consent_ungranted_{tag}", report,
                        dialog=True, screen_h=screen_h)
        finally:
            dialog.close()
            dialog.deleteLater()
