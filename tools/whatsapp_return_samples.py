"""Capture authorized return selection and PDF using independent posted document fixtures."""
from dataclasses import replace
from datetime import date

from PySide6.QtCore import QPoint, QRect, Qt
from PySide6.QtTest import QTest

from morv.core.sales_rules import Payment
from morv.infra import purchase_returns, purchasing, sale_returns, sales, shop, whatsapp, whatsapp_consents
from morv.infra.db.connection import transaction
from morv.infra.purchase_returns import ReturnLine
from morv.infra.purchasing import PurchaseLine
from morv.infra.sale_returns import ReturnLineIn
from morv.infra.sales import SaleLineIn
from morv.ui.purchase_return_dialogs import SupplierReturnsDialog
from morv.ui.whatsapp_documents import ReturnWhatsAppPreview
from morv.ui.whatsapp_return_dialogs import SaleReturnsWhatsAppDialog
from tools.whatsapp_samples import _party


def _fixtures(session):
    con, by = session.con, session.user
    day = date.today().isoformat()
    customer = _party(session, "customer", "عميل مرتجع تجريبي", "01099997781", "01199997781")
    supplier = _party(session, "supplier", "مورد مرتجع تجريبي", "01099997782", "01199997782")
    for kind, party, purpose in (("customer", customer, "sale_return"),
                                 ("supplier", supplier, "purchase_return")):
        current = whatsapp_consents.status(con, by, kind, party.id, purpose, party.mobile)
        if not current or not current.active:
            whatsapp_consents.grant(con, by, kind, party.id, purpose, party.mobile,
                                    confirmed=True, expected=current)
    row = con.execute("SELECT r.id,r.sale_id FROM sale_returns r WHERE request_key='audit-wa-sale-return'").fetchone()
    if row is None:
        item = con.execute("SELECT id FROM items WHERE code='AUDIT-WA'").fetchone()[0]
        lines = [SaleLineIn(item, 2, 10000)]
        amount = sales.compute_sale_totals(con, lines, prices_tax_inclusive=True).total
        sale = sales.post_sale(con, by, request_key="audit-wa-return-sale", customer_id=customer.id,
                               lines=lines, payments=[Payment("cash", amount, received=amount)], sale_date=day,
                               prices_tax_inclusive=True)
        line = con.execute("SELECT id FROM sale_lines WHERE sale_id=?", (sale.id,)).fetchone()[0]
        posted = sale_returns.post_return(con, by, request_key="audit-wa-sale-return", sale_id=sale.id,
                                          lines=[ReturnLineIn(line, 1)], reason="مرتجع تجريبي", return_date=day)
        row = (posted.id, sale.id)
    purchase = con.execute("SELECT id FROM purchase_returns WHERE request_key='audit-wa-purchase-return'").fetchone()
    if purchase is None:
        item = con.execute(
            "INSERT INTO items(kind,code,name,name_norm,price_retail,price_wholesale,price_super) "
            "VALUES('battery','AUDIT-WA-RETURN','بطارية تجريبية','بطارية تجريبية',20000,20000,20000) "
            "RETURNING id").fetchone()[0]
        invoice = purchasing.post_invoice(con, by, request_key="audit-wa-return-purchase", supplier_id=supplier.id,
                                          supplier_invoice_no="RETURN-DEMO", invoice_date=day,
                                          lines=[PurchaseLine(item, 2, 10000)])
        line = con.execute("SELECT id FROM purchase_lines WHERE invoice_id=?", (invoice.id,)).fetchone()[0]
        posted = purchase_returns.post_return(con, by, request_key="audit-wa-purchase-return", supplier_id=supplier.id,
                                              lines=[ReturnLine(line, 1)], reason="مرتجع تجريبي", return_date=day)
        purchase = (posted.id,)
    return customer, supplier, row[0], row[1], purchase[0]


def capture_returns(win, session, app, out, tag, report, screen_h, capture, settle):
    con, by = session.con, session.user
    customer, supplier, sale_return, sale_id, purchase_return = _fixtures(session)
    original = whatsapp.load(con)
    enabled = replace(original, enabled=True, enabled_types=("sale_return", "purchase_return"))
    saved_identity = con.execute("SELECT key,value,updated_at FROM settings WHERE key LIKE 'shop.%'").fetchall()
    previous_nav = win.nav.currentRow()
    whatsapp.save(con, by, enabled, expected=original)
    try:
        identity = shop.load(con)
        if not identity.name.strip():
            shop.save_identity(con, by, replace(identity, name="محل مورف التجريبي",
                                                phone=identity.phone or "01099997779"))
        win.go_key("sales")
        settle(app)
        workspace = win.pages["sales"]
        if workspace.quotes_page is not None:
            workspace.tabs.setCurrentWidget(workspace.quotes_page)
        listing = workspace.show_invoice_list()
        listing.show_preview_id(sale_id)
        settle(app)
        if workspace.tabs.currentWidget() is not listing or listing.current_id != sale_id:
            raise RuntimeError(f"audit: wrong sales record destination at {tag}")
        action = next((button for _, buttons in listing._action_groups for button in buttons
                       if button.text() == "عرض المستند"), None)
        if (action is None or not action.isVisible() or not action.isEnabled()
                or not listing.preview_footer.rect().contains(
                    QRect(action.mapTo(listing.preview_footer, QPoint()), action.size()))):
            raise RuntimeError(f"audit: return entry point missing or clipped at {tag}")
        capture(win, app, out, f"page_sales_return_action_{tag}", report)
        from unittest.mock import patch
        from PySide6.QtWidgets import QPushButton
        from morv.ui import printing

        verified = []

        def inspect_document(dialog):
            dialog.show()
            settle(app)
            buttons = {b.text(): b for b in dialog.footer.findChildren(QPushButton) if b.isVisible()}
            control = buttons.get("إرسال")
            if control is None or not control.isEnabled() or control.menu() is None:
                raise RuntimeError(f"audit: missing return communication inside document at {tag}")
            channels = [a for a in control.menu().actions() if a.isVisible() and a.isEnabled()]
            if [a.text() for a in channels] != ["واتساب"]:
                raise RuntimeError(f"audit: missing authorized WhatsApp return channel at {tag}")
            if not dialog.rect().contains(QRect(control.mapTo(dialog, QPoint()), control.size())):
                raise RuntimeError(f"audit: clipped return communication inside document at {tag}")
            capture(dialog, app, out, f"dlg_sales_return_document_{tag}", report, dialog=True, screen_h=screen_h)
            verified.append(True)
            dialog.hide()
            return 0

        with patch.object(printing.PrintPreview, "exec", inspect_document):
            action.click()
        if verified != [True]:
            raise RuntimeError(f"audit: sale document not reviewed at {tag}")
        listing.hide_preview()
        win.nav.setCurrentRow(previous_nav)
        settle(app)
        for kind, party, identity_id, make in (
                ("sale_return", customer, sale_return, lambda: SaleReturnsWhatsAppDialog(session, sale_id, win)),
                ("purchase_return", supplier, purchase_return,
                 lambda: SupplierReturnsDialog(session, supplier.id, supplier.name, win))):
            history = make()
            try:
                history.show()
                settle(app)
                index = history.view.model().index(0, 0)
                point = history.view.visualRect(index).center()
                if not index.isValid() or history.view.indexAt(point) != index:
                    raise RuntimeError(f"audit: return not selectable {kind} at {tag}")
                QTest.mouseClick(history.view.viewport(), Qt.MouseButton.LeftButton, pos=point)
                settle(app)
                if kind == "sale_return":
                    selected = history.selected()
                    actual = selected.id if selected else None
                    button = history.preview_button
                else:
                    selected = history.selected_record()
                    actual = selected.key if selected else None
                    button = history.wa_btn
                if actual != identity_id or button is None or not button.isVisible() or not button.isEnabled():
                    raise RuntimeError(f"audit: return selection failed {kind} at {tag}")
                capture(history, app, out, f"dlg_wa_{kind}_history_{tag}", report, dialog=True, screen_h=screen_h)
                dlg = ReturnWhatsAppPreview(session, kind, identity_id, party.id, win)
                try:
                    dlg.show()
                    dlg.phone.setCurrentIndex(1)
                    settle(app)
                    if dlg.prepared is None or dlg.prepared.document.id != identity_id:
                        raise RuntimeError(f"audit: return preview not prepared {kind} at {tag}: {dlg.notice.text()}")
                    for button in (dlg.save_button, dlg.open_button):
                        if (not button.isEnabled() or not button.isVisibleTo(dlg)
                                or not dlg.footer.rect().contains(
                                    QRect(button.mapTo(dlg.footer, QPoint()), button.size()))):
                            raise RuntimeError(f"audit: return footer clipped {kind} at {tag}")
                    capture(dlg, app, out, f"dlg_wa_{kind}_message_{tag}", report, dialog=True, screen_h=screen_h)
                    page = dlg._render_preview(dlg.prepared)
                    try:
                        page.show()
                        settle(app)
                        capture(page, app, out, f"dlg_wa_{kind}_pdf_{tag}", report, dialog=True, screen_h=screen_h)
                    finally:
                        page.close()
                        page.deleteLater()
                finally:
                    dlg.close()
                    dlg.deleteLater()
            finally:
                history.close()
                history.deleteLater()
                settle(app)
    finally:
        with transaction(con):
            con.execute("DELETE FROM settings WHERE key LIKE 'shop.%'")
            con.executemany("INSERT INTO settings(key,value,updated_at) VALUES(?,?,?)", saved_identity)
        whatsapp.save(con, by, original, expected=enabled)
        win.nav.setCurrentRow(previous_nav)
        settle(app)
