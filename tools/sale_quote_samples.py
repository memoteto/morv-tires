"""Capture real saved sales quotes and their central WhatsApp workflow with fake data."""

QUOTE_CAPTURE_STATES = ("document", "historical", "history", "state", "wa_choose", "wa_message",
                        "wa_long", "document_long", "storage_trash", "storage_archive",
                        "storage_restore", "storage_hidden")


def capture_quote_documents(win, session, app, out, tag, report, screen_h, capture, settle):
    from dataclasses import replace
    from datetime import date, timedelta
    from PySide6.QtCore import QPoint, QRect
    from PySide6.QtGui import QImage

    from morv.core.whatsapp import WhatsAppError
    from morv.infra import sale_quotes, shop, whatsapp, whatsapp_quote
    from morv.infra.db.connection import transaction
    from morv.ui.sale_quote_actions import QuoteHistoryDialog, QuoteStateDialog, QuoteStorageDialog
    from morv.ui import printing
    from morv.ui.sale_quote_documents import QuoteDocumentPreview, QuoteShareDialog
    from morv.ui.widgets import dispose

    con, by = session.con, session.user
    customer = con.execute("SELECT id FROM customers WHERE mobile='01099997771'").fetchone()[0]
    item = con.execute("SELECT id FROM items WHERE code='AUDIT-WA'").fetchone()[0]
    day = date.today()
    issued, expires = day.isoformat(), (day + timedelta(days=7)).isoformat()
    line = sale_quotes.QuoteLine(item, 2, 10000, specifications="مواصفات 205/60R16")
    before = {table: con.execute(f"SELECT * FROM {table}").fetchall() for table in
              ("sales", "sale_lines", "sale_payments", "journal_entries", "journal_lines",
               "stock_issues", "stock_lots")}
    original = whatsapp.load(con)
    enabled = replace(original, enabled=True, enabled_types=("sale_quote",))

    def save(key, lines, **revision):
        return sale_quotes.save_quote(con, by, request_key=f"audit-sq-{tag}-{key}", issued=issued,
                                      expires=expires, lines=lines, customer_id=customer,
                                      expected_totals=sale_quotes.preview(con, by, lines), **revision)

    def shot(dlg, state):
        settle(app)
        name = f"dlg_sale_quote_{state}_{tag}"
        capture(dlg, app, out, name, report, dialog=True, screen_h=screen_h)
        entry = report["dialogs"][name]
        if entry["outside_screen"] or any(not b["in_scroll"] for b in entry["clipped_buttons"]):
            raise RuntimeError(f"audit: quote dialog outside screen or unreachable button: {name}")
        return entry

    saved_identity = con.execute(
        "SELECT key,value,updated_at FROM settings WHERE key LIKE 'shop.%'").fetchall()
    whatsapp.save(con, by, enabled, expected=original)
    try:
        first = save("first", (line,))
        sale_quotes.set_state(con, by, quote_id=first.quote_id, expected_revision=first.revision_id,
                              request_key=f"audit-sq-{tag}-sent", state="sent", reason="إرسال تجريبي")
        latest = save("revised", (line,), quote_id=first.quote_id, expected_revision=first.revision_id,
                      reason="تحديث العرض")
        quote = sale_quotes.get_quote(con, by, latest.quote_id)
        historical = sale_quotes.get_quote(con, by, first.quote_id, revision_id=first.revision_id)
        long_saved = save("long", (line,) * 300)
        long_quote = sale_quotes.get_quote(con, by, long_saved.quote_id)

        identity = shop.load(con)
        recipient = whatsapp_quote.recipient(con, by, quote["quote_id"], quote["revision_id"])
        print(f"audit: quote identity {tag}: name_present={bool(identity.name.strip())}; "
              f"phone_present={bool(identity.phone.strip())}", flush=True)
        if not identity.name.strip():
            try:
                whatsapp_quote.prepare(con, by, quote["quote_id"], quote["revision_id"], recipient.phones[0])
            except WhatsAppError as error:
                print(f"audit: quote preview before fixture correction {tag}: {error}", flush=True)
                if "بلا قيمة" not in str(error):
                    raise
            else:
                raise RuntimeError("audit: missing shop name did not reproduce quote message refusal")
            shop.save_identity(con, by, replace(identity, name="محل مورف التجريبي",
                                                phone=identity.phone or "01099997779"))
        prepared = whatsapp_quote.prepare(con, by, quote["quote_id"], quote["revision_id"], recipient.phones[0])
        if not prepared.message.strip():
            raise RuntimeError("audit: quote fixture still has no message")
        print(f"audit: quote fixture message prepared {tag}", flush=True)

        for data, state, old in ((quote, "document", False), (historical, "historical", True),
                                 (long_quote, "document_long", False)):
            dlg = QuoteDocumentPreview(session, data, win, historical=old)
            try:
                dlg.show()
                entry = shot(dlg, state)
                entry["document_pages"] = dlg.page_count
                if state == "document":
                    if dlg.image is None or dlg.image.isNull():
                        raise RuntimeError("audit: short quote has no image")
                    path = out / f"sale_quote_export_{tag}.png"
                    printing.write_document_image(dlg.image, str(path))
                    loaded = QImage(str(path))
                    if loaded.isNull() or loaded.size() != dlg.image.size():
                        raise RuntimeError("audit: quote image cannot be decoded")
                    if not any(loaded.pixelColor(x, y).value() < 240
                               for x in range(0, loaded.width(), 8) for y in range(0, loaded.height(), 8)):
                        raise RuntimeError("audit: blank quote image")
                    entry["export_png"] = {"width": loaded.width(), "height": loaded.height(),
                                           "bytes": path.stat().st_size}
                elif state == "document_long" and (dlg.image is not None or dlg.page_count <= 1):
                    raise RuntimeError("audit: long quote must use multi-page PDF")
            finally:
                dispose(dlg, app)

        dlg = QuoteHistoryDialog(session, quote["quote_id"], win)
        try:
            dlg.show()
            if dlg.model.rowCount() != 2:
                raise RuntimeError("audit: expected two quote revisions")
            shot(dlg, "history")
        finally:
            dispose(dlg, app)

        dlg = QuoteStateDialog(session, quote, "sent", win)
        try:
            dlg.show()
            shot(dlg, "state")
        finally:
            dispose(dlg, app)

        for data, states in ((quote, ("wa_choose", "wa_message")), (long_quote, ("wa_long",))):
            dlg = QuoteShareDialog(session, data, win)
            try:
                dlg.show()
                for state in states:
                    selected = state != "wa_choose"
                    if selected:
                        dlg.phone.setCurrentIndex(1)
                    settle(app)
                    entry = shot(dlg, state)
                    entry["whatsapp_prepared"] = dlg.prepared is not None
                    entry["whatsapp_notice"] = dlg.notice.text()
                    entry["whatsapp_actions"] = []
                    for action, active in ((dlg.save_button, selected), (dlg.open_button, selected),
                                           (dlg.image_button, state == "wa_message")):
                        rect = QRect(action.mapTo(dlg.footer, QPoint()), action.size())
                        evidence = {"text": action.text(), "enabled": action.isEnabled(), "expected": active,
                                    "visible": action.isVisibleTo(dlg), "rect": list(rect.getRect()),
                                    "footer": list(dlg.footer.rect().getRect()),
                                    "fits": dlg.footer.rect().contains(rect)}
                        entry["whatsapp_actions"].append(evidence)
                        print(f"audit: quote WhatsApp {tag}/{state}: {evidence}; "
                              f"prepared={dlg.prepared is not None}; notice={dlg.notice.text()}", flush=True)
                        if evidence["enabled"] != active or not evidence["visible"] or not evidence["fits"]:
                            raise RuntimeError(f"audit: quote WhatsApp action gate or clipping at {tag}/{state}: "
                                               f"{evidence}; notice={dlg.notice.text()}")
                    if selected and not dlg.message.toPlainText():
                        raise RuntimeError(f"audit: quote WhatsApp message missing: {dlg.notice.text()}")
                    if dlg.scroll.horizontalScrollBar().maximum():
                        raise RuntimeError(f"audit: quote WhatsApp horizontal overflow at {tag}/{state}")
            finally:
                dispose(dlg, app)
        disposable = save("storage", (line,))
        draft = sale_quotes.get_quote(con, by, disposable.quote_id)

        def moved(data, target):
            sale_quotes.move_quote(
                con, by, quote_id=data["quote_id"], expected_revision=data["revision_id"],
                expected_state=data["state"], expected_storage_event=data["storage_event_id"],
                request_key=f"audit-sq-{tag}-storage-{target}", location=target, reason="اختبار الأرشفة")
            return sale_quotes.get_quote(con, by, data["quote_id"])

        def capture_move(data, target, name):
            dialog = QuoteStorageDialog(session, data, target, win)
            try:
                dialog.show()
                shot(dialog, name)
                if not dialog.save_btn.isVisibleTo(dialog):
                    raise RuntimeError(f"audit: storage confirm unreachable at {tag}/{name}")
            finally:
                dispose(dialog, app)

        capture_move(draft, "trash", "storage_trash")
        hidden = moved(draft, "trash")
        capture_move(hidden, "active", "storage_restore")
        dlg = QuoteDocumentPreview(session, hidden, win)
        try:
            dlg.show()
            shot(dlg, "storage_hidden")
            if dlg.save_btn.isEnabled():
                raise RuntimeError("audit: hidden quote export must be disabled")
        finally:
            dispose(dlg, app)
        restored = moved(hidden, "active")
        sale_quotes.set_state(con, by, quote_id=restored["quote_id"], expected_revision=restored["revision_id"],
                              request_key=f"audit-sq-{tag}-storage-cancel", state="cancelled", reason="اختبار")
        cancelled = sale_quotes.get_quote(con, by, disposable.quote_id)
        capture_move(cancelled, "archive", "storage_archive")
        moved(cancelled, "archive")

        after = {table: con.execute(f"SELECT * FROM {table}").fetchall() for table in before}
        if before != after:
            raise RuntimeError("audit: quote workflow changed financial or stock records")
    finally:
        with transaction(con):
            con.execute("DELETE FROM settings WHERE key LIKE 'shop.%'")
            con.executemany("INSERT INTO settings(key,value,updated_at) VALUES(?,?,?)", saved_identity)
        whatsapp.save(con, by, original, expected=enabled)
