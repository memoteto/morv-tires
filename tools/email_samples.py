"""Render the real email composer with fake data and no network or native credential access."""
import json
from dataclasses import replace
from datetime import date, timedelta
from unittest.mock import Mock, patch

from morv.core.email_policy import EmailConfig
from morv.infra import customers, email_config, email_credentials, email_documents, sale_quotes, settings, shop
from morv.infra.db.connection import transaction
from morv.ui import printing, workers
from morv.ui.email_documents import EmailComposeDialog
from morv.ui.widgets import dispose


def capture_email_composer(win, session, app, out, tag, report, screen_h, capture):
    con, by = session.con, session.user
    row = con.execute("SELECT id FROM customers WHERE mobile='01099997881'").fetchone()
    party_id = row[0] if row else customers.create(con, by, customers.Customer(
        None, "عميل بريد تجريبي", "01099997881", email="customer@example.com", email_ok=True)).id
    item = con.execute("SELECT id FROM items WHERE code='AUDIT-WA'").fetchone()[0]
    today = date.today()
    lines = (sale_quotes.QuoteLine(item, 1, 10000),)
    quote = sale_quotes.save_quote(con, by, request_key=f"audit-email-{tag}", issued=today.isoformat(),
                                   expires=(today + timedelta(days=7)).isoformat(),
                                   lines=lines, customer_id=party_id,
                                   expected_totals=sale_quotes.preview(con, by, lines))
    ref = email_documents.Ref("sale_quote", quote.quote_id, quote.revision_id)
    old = email_config.load(con)
    cfg = EmailConfig(enabled=True, host="smtp.example.com", username="shop@example.com",
                      sender="shop@example.com", sender_name="Morv Tires")
    identity_rows = con.execute("SELECT key,value,updated_at FROM settings WHERE key LIKE 'shop.%'").fetchall()
    email_config.save(con, by, cfg, expected=old)
    identity = shop.load(con)
    if not identity.name.strip():
        shop.save_identity(con, by, replace(identity, name="محل مورف التجريبي",
                                            phone=identity.phone or "01099997779"))

    def shot(dlg, state):
        name = f"dlg_email_{state}_{tag}"
        capture(dlg, app, out, name, report, dialog=True, screen_h=screen_h)
        entry = report["dialogs"][name]
        if entry["outside_screen"] or any(not button["in_scroll"] for button in entry["clipped_buttons"]):
            geometry = {
                **entry,
                "footer": list(dlg.footer.geometry().getRect()),
                "close_button": list(dlg.cancel_btn.geometry().getRect()),
                "scroll": list(dlg.scroll.geometry().getRect()),
                "minimum_height": dlg.minimumHeight(),
                "maximum_height": dlg.maximumHeight(),
                "scroll_minimum_height": dlg.scroll.minimumHeight(),
            }
            print(f"audit: email containment metrics: {name} {json.dumps(geometry, ensure_ascii=False)}",
                  flush=True)
            raise RuntimeError(f"audit: email outside screen or footer clipped: {name}")
        if dlg.scroll.horizontalScrollBar().maximum():
            raise RuntimeError(f"audit: email horizontal clipping: {name}")

    try:
        dlg = EmailComposeDialog(session, ref, win)
        try:
            dlg.show()
            if dlg.password_field.isHidden() or dlg.send_btn.isEnabled():
                raise RuntimeError("audit: email manual entry or preview gate missing")
            shot(dlg, "manual")
        finally:
            dispose(dlg, app)

        # A synthetic registration only; no OS secret store is opened in the audit.
        token = "audit-credential-token"
        with transaction(con):
            settings.put(con, email_config.CREDENTIAL_KEY, token)
        backend = Mock()
        backend.get_password.return_value = json.dumps(dict(
            token=token, account=list(email_config.account(cfg)), password="fake-audit-password"))
        dlg = EmailComposeDialog(session, ref, win)
        try:
            dlg.show()
            if not dlg.password_field.isHidden() or dlg.saved_hint.isHidden():
                raise RuntimeError("audit: saved email still exposes password entry")
            with patch.object(printing.PrintPreview, "exec", return_value=0):
                dlg.review_attachment()
            if not dlg.send_btn.isEnabled():
                raise RuntimeError("audit: email attachment review failed")
            shot(dlg, "saved")
            with patch.object(workers, "SYNC", True), patch.object(email_credentials, "_backend", return_value=backend), \
                    patch("morv.ui.email_documents.ask", return_value=True), patch("smtplib.SMTP") as smtp:
                smtp.return_value.send_message.return_value = {}
                dlg.send()
                smtp.return_value.send_message.assert_called_once()
            if not dlg.send_btn.isHidden() or dlg.cancel_btn.text() != "إغلاق":
                raise RuntimeError("audit: email completion action incorrect")
            shot(dlg, "sent")
        finally:
            dispose(dlg, app)
    finally:
        email_config.save(con, by, old, expected=cfg)
        with transaction(con):
            email_config.invalidate_credential(con)
            con.execute("DELETE FROM settings WHERE key LIKE 'shop.%'")
            con.executemany("INSERT INTO settings(key,value,updated_at) VALUES(?,?,?)", identity_rows)
