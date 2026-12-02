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
    _capture_sale(win, session, app, out, tag, report, screen_h, capture, _settle)
    _capture_statements(win, session, app, out, tag, report, screen_h, capture, _settle)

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


def _capture_sale(win, session, app, out, tag, report, screen_h, capture, settle):
    from dataclasses import replace
    from datetime import date

    from morv.core.sales_rules import Payment
    from morv.infra import sales, whatsapp
    from morv.infra.sales import SaleLineIn
    from morv.ui.whatsapp_documents import SaleWhatsAppPreview

    con, by = session.con, session.user
    party = _party(session, "customer", "عميل تجريبي", "01099997771", "01199997771")
    row = con.execute("SELECT id FROM sales WHERE request_key=?", ("audit-wa-sale",)).fetchone()
    if row is None:
        item = con.execute(
            "INSERT INTO items(kind,code,name,name_norm,price_retail,price_wholesale,price_super) "
            "VALUES('service','AUDIT-WA','خدمة تجريبية','خدمة تجريبية',10000,10000,10000) RETURNING id"
        ).fetchone()[0]
        sale_id = sales.post_sale(con, by, request_key="audit-wa-sale", customer_id=party.id,
                                  lines=[SaleLineIn(item, 2, 10000)],
                                  payments=[Payment("cash", 20000, received=20000)],
                                  sale_date=date.today().isoformat()).id
    else:
        sale_id = row[0]
    original = whatsapp.load(con)
    templates = dict(original.templates, sale="{اسم_العميل} — فاتورة {رقم_الفاتورة}\nالإجمالي: {الإجمالي} جنيه.")
    enabled = replace(original, enabled=True, enabled_types=("sale",), templates=templates)
    whatsapp.save(con, by, enabled, expected=original)
    try:
        dlg = SaleWhatsAppPreview(session, sale_id, win)
        try:
            dlg.show()
            for state in ("choose", "message"):
                if state == "message":
                    dlg.phone.setCurrentIndex(1)
                    if not dlg.invoice_button.isEnabled() or not dlg.message.toPlainText():
                        raise RuntimeError("audit: missing authorized WhatsApp message")
                settle(app)
                for action in (dlg.save_button, dlg.open_button):
                    if (action.isEnabled() != (state == "message")
                            or not action.isVisibleTo(dlg)
                            or not dlg.footer.rect().contains(QRect(action.mapTo(dlg.footer, QPoint()), action.size()))):
                        raise RuntimeError(f"audit: WhatsApp action clipped or enabled incorrectly at {tag}")
                capture(dlg, app, out, f"dlg_whatsapp_sale_{state}_{tag}", report,
                        dialog=True, screen_h=screen_h)
                if (not dlg.footer.isVisible() or dlg.scroll.horizontalScrollBar().maximum()
                        or not dlg.screen().availableGeometry().contains(dlg.frameGeometry())):
                    raise RuntimeError(f"audit: WhatsApp sale preview clipped at {tag}")
        finally:
            dlg.close()
            dlg.deleteLater()
    finally:
        whatsapp.save(con, by, original, expected=enabled)


def _capture_statements(win, session, app, out, tag, report, screen_h, capture, settle):
    from dataclasses import replace

    from morv.infra import whatsapp
    from morv.ui.whatsapp_documents import StatementWhatsAppPreview

    con, by = session.con, session.user
    original = whatsapp.load(con)
    templates = dict(original.templates, customer_statement="{اسم_العميل} — {الرصيد} {حالة_الرصيد}",
                     supplier_statement="{اسم_المورد} — {الرصيد} {حالة_الرصيد}")
    enabled = replace(original, enabled=True, enabled_types=("customer_statement", "supplier_statement"),
                      templates=templates)
    whatsapp.save(con, by, enabled, expected=original)
    try:
        for kind, name, number, alternate in (
                ("customer", "عميل كشف تجريبي", "01099997775", "01199997775"),
                ("supplier", "مورد كشف تجريبي", "01599997776", "01199997776")):
            party = _party(session, kind, name, number, alternate)
            purpose = f"{kind}_statement"
            current = whatsapp_consents.status(con, by, kind, party.id, purpose, number)
            if current is None or not current.active:
                whatsapp_consents.grant(con, by, kind, party.id, purpose, number, confirmed=True, expected=current)
            dlg = StatementWhatsAppPreview(session, kind, party.id, win)
            try:
                dlg.show()
                dlg.phone.setCurrentIndex(1)
                settle(app)
                if dlg.prepared is None or not dlg.message.toPlainText():
                    raise RuntimeError(f"audit: statement preview not prepared for {kind}")
                for action in (dlg.save_button, dlg.open_button):
                    if (not action.isEnabled() or not action.isVisibleTo(dlg)
                            or not dlg.footer.rect().contains(QRect(action.mapTo(dlg.footer, QPoint()), action.size()))):
                        raise RuntimeError(f"audit: statement action clipped at {tag}")
                capture(dlg, app, out, f"dlg_whatsapp_statement_{kind}_{tag}", report,
                        dialog=True, screen_h=screen_h)
                if (dlg.scroll.horizontalScrollBar().maximum()
                        or not dlg.screen().availableGeometry().contains(dlg.frameGeometry())):
                    raise RuntimeError(f"audit: statement preview clipped at {tag}")
                page = dlg._render_preview(dlg.prepared)
                try:
                    page.show()
                    settle(app)
                    capture(page, app, out, f"dlg_whatsapp_statement_pdf_{kind}_{tag}", report,
                            dialog=True, screen_h=screen_h)
                finally:
                    page.close()
                    page.deleteLater()
            finally:
                dlg.close()
                dlg.deleteLater()
    finally:
        whatsapp.save(con, by, original, expected=enabled)
