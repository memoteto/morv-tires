"""Capture the full and quick party forms with their shared WhatsApp checkbox."""
from PySide6.QtCore import QPoint, QRect

from morv.infra import customers, suppliers, whatsapp_consents
from morv.ui.customers_page import CustomerDialog
from morv.ui.party_search import QuickCustomerDialog
from morv.ui.party_search import _NewSupplierDialog
from morv.ui.suppliers_page import SupplierDialog
from tools.record_action_checks import check_compact_footer, record_actions, record_buttons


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
    from tools.sale_quote_samples import capture_quote_documents
    capture_quote_documents(win, session, app, out, tag, report, screen_h, capture, _settle)
    _capture_statements(win, session, app, out, tag, report, screen_h, capture, _settle)
    _capture_reminder(win, session, app, out, tag, report, screen_h, capture, _settle)
    _capture_receipts(win, session, app, out, tag, report, screen_h, capture, _settle)
    from tools.whatsapp_return_samples import capture_returns
    capture_returns(win, session, app, out, tag, report, screen_h, capture, _settle)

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
    from unittest.mock import patch

    from PySide6.QtWidgets import QPushButton

    from morv.infra import whatsapp
    from morv.ui.party_account_dialog import PartyAccountDialog, PartyStatementDialog
    from morv.ui.printing import ReportPreview
    from morv.ui.whatsapp_documents import StatementWhatsAppPreview
    from tools.record_action_checks import invoke_record_action

    def capture_party(kind, party, listing):
        actions = record_actions(listing)
        account_label = "حساب العميل" if kind == "customer" else "حساب المورد"
        labels = ("سجل التواصل", account_label)
        if (any(label not in actions or not actions[label].isEnabled() for label in labels)
                or "كشف حساب واتساب" in actions):
            raise RuntimeError(f"audit: incorrect party actions {kind} at {tag}")
        check_compact_footer(listing)
        capture(win, app, out, f"page_wa_party_actions_{kind}_{tag}", report)
        completed, errors = [], []

        def observe(callback):
            # Qt slot exceptions may be logged without failing the caller.
            def run(dialog):
                try:
                    callback(dialog)
                    completed.append(callback.__name__)
                except Exception as error:
                    errors.append(error)
                return 0
            return run

        def checked(expected):
            if errors:
                raise errors[0]
            if completed != expected:
                raise RuntimeError(f"audit: incomplete statement path {kind} at {tag}: {completed}")

        def contained(dialog, button):
            return (button.isVisibleTo(dialog) and button.isEnabled()
                    and dialog.footer.rect().contains(QRect(
                        button.mapTo(dialog.footer, QPoint()), button.size())))

        def inspect_statement(account):
            account.show()
            table = account.view
            mode = "1310" if kind == "customer" else "2110"
            account.mode_filter.setCurrentIndex(account.mode_filter.findData(mode))
            account.period_filter.setCurrentIndex(account.period_filter.findData("month"))
            settle(app)
            if account.view is not table or account._data is None or account._data.period is None:
                raise RuntimeError(f"audit: missing inline statement {kind} at {tag}")
            period = account._period()
            button = account.statement_button
            if not contained(account, button) or button.icon().isNull():
                raise RuntimeError(f"audit: statement entry clipped or unavailable {kind} at {tag}")
            capture(account, app, out, f"dlg_wa_party_statement_{kind}_{tag}", report,
                    dialog=True, screen_h=screen_h)

            def inspect_preview(preview):
                try:
                    preview.show()
                    settle(app)
                    send = [b for b in preview.footer.findChildren(QPushButton)
                            if b.text() == "إرسال" and b.isVisibleTo(preview)]
                    if (len(send) != 1 or not contained(preview, send[0])
                            or send[0].menu() is None or send[0].icon().isNull()):
                        raise RuntimeError(f"audit: central sharing unavailable or clipped {kind} at {tag}")
                    matches = [a for a in send[0].menu().actions() if a.text() == "واتساب"]
                    if (len(matches) != 1 or not matches[0].isEnabled()
                            or not matches[0].isVisible() or matches[0].icon().isNull()):
                        raise RuntimeError(f"audit: missing authorized WhatsApp action {kind} at {tag}")
                    capture(preview, app, out, f"dlg_wa_party_local_preview_{kind}_{tag}", report,
                            dialog=True, screen_h=screen_h)

                    def inspect_whatsapp(dlg):
                        try:
                            dlg.show()
                            dlg.phone.setCurrentIndex(1)
                            settle(app)
                            data = dlg.prepared
                            if (data is None or not dlg.message.toPlainText()
                                    or (data.kind, data.party_id) != (kind, party.id)
                                    or (data.date_from, data.date_to) != period
                                    or data.table != preview.table):
                                raise RuntimeError(f"audit: incorrect statement handoff {kind} at {tag}")
                            for action in (dlg.save_button, dlg.open_button):
                                if not contained(dlg, action):
                                    raise RuntimeError(f"audit: statement action clipped at {tag}")
                            capture(dlg, app, out, f"dlg_whatsapp_statement_{kind}_{tag}", report,
                                    dialog=True, screen_h=screen_h)
                            if (dlg.scroll.horizontalScrollBar().maximum()
                                    or not dlg.screen().availableGeometry().contains(dlg.frameGeometry())):
                                raise RuntimeError(f"audit: statement preview clipped at {tag}")
                            page = dlg._render_preview(data)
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

                    with patch.object(StatementWhatsAppPreview, "exec", observe(inspect_whatsapp)):
                        invoke_record_action(matches[0])
                    checked(["inspect_whatsapp"])
                finally:
                    preview.close()

            with patch.object(ReportPreview, "exec", observe(inspect_preview)):
                button.click()
            checked(["inspect_whatsapp", "inspect_preview"])

        def inspect_account(account):
            try:
                account.show()
                settle(app)
                if (account.party, account.party_id) != (kind, party.id):
                    raise RuntimeError(f"audit: incorrect account identity {kind} at {tag}")
                if account.selected() is not None or account.preview_button.isEnabled():
                    raise RuntimeError(f"audit: unexpected document selection {kind} at {tag}")
                button = account.statement_button
                if not contained(account, button) or button.icon().isNull():
                    raise RuntimeError(f"audit: account statement action clipped or unavailable {kind} at {tag}")
                capture(account, app, out, f"dlg_wa_party_account_{kind}_{tag}", report,
                        dialog=True, screen_h=screen_h)
                with patch.object(PartyStatementDialog, "exec") as obsolete:
                    observe(inspect_statement)(account)
                    if obsolete.called:
                        raise RuntimeError(f"audit: obsolete statement dialog opened {kind} at {tag}")
                checked(["inspect_whatsapp", "inspect_preview", "inspect_statement"])
            finally:
                account.close()

        with patch.object(PartyAccountDialog, "exec", observe(inspect_account)):
            invoke_record_action(actions[account_label])
        checked(["inspect_whatsapp", "inspect_preview", "inspect_statement", "inspect_account"])
        print(f"audit: verified central statement path {kind} at {tag}", flush=True)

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
            previous_nav = win.nav.currentRow()
            win.go_key(f"{kind}s")
            listing = win.pages[f"{kind}s"]
            try:
                settle(app)
                listing.show_preview_id(party.id)
                settle(app)
                capture_party(kind, party, listing)
            finally:
                listing.hide_preview()
                win.nav.setCurrentRow(previous_nav)
                settle(app)
    finally:
        whatsapp.save(con, by, original, expected=enabled)


def _audit_contract(con, by, party, prefix):
    """A real posted contract owned by one audit scenario; repeated themes reuse it."""
    from datetime import date, timedelta

    from morv.core.sales_rules import Payment
    from morv.infra import installments, sales
    from morv.infra.sales import SaleLineIn

    existing = con.execute("SELECT id,customer_id FROM installment_contracts WHERE request_key=?",
                           (f"{prefix}-contract",)).fetchone()
    if existing is not None:
        if existing[1] != party.id:
            raise RuntimeError("audit: contract fixture owner changed")
        return existing[0]
    today = date.today()
    item = con.execute("SELECT id FROM items WHERE code='AUDIT-WA'").fetchone()[0]
    con.execute("UPDATE customers SET credit_limit=max(credit_limit, 100000) WHERE id=?", (party.id,))
    sale = sales.post_sale(con, by, request_key=f"{prefix}-sale", customer_id=party.id,
                          lines=[SaleLineIn(item, 2, 10000)], payments=[Payment("installment", 20000)],
                          sale_date=today.isoformat())
    return installments.post_contract(
        con, by, request_key=f"{prefix}-contract", sale_id=sale.id, down=5000, rate_bp=1500,
        months=2, first_due=(today + timedelta(days=30)).isoformat(), national_id="29001011201234",
        down_method="cash", contract_date=today.isoformat()).id


def _audit_receipt_payment(session):
    """Never collect against the separate reminder scenario."""
    from morv.infra import installments

    con, by = session.con, session.user
    party = _party(session, "customer", "عميل تحصيل تجريبي", "01099997780", "01199997780")
    contract_id = _audit_contract(con, by, party, "audit-wa-receipt-installment")
    existing = con.execute("SELECT id,contract_id FROM installment_payments WHERE request_key=?",
                           ("audit-wa-payment",)).fetchone()
    if existing:
        if existing[1] != contract_id:
            raise RuntimeError("audit: receipt payment belongs to a different fixture")
        return contract_id, party.id, existing[0]
    payment = installments.collect_payment(con, by, request_key="audit-wa-payment", contract_id=contract_id,
                                          amount=10000, method="cash")
    return contract_id, party.id, payment.id


def _capture_reminder(win, session, app, out, tag, report, screen_h, capture, settle):
    from dataclasses import replace
    from datetime import date

    from morv.infra import installment_view, whatsapp
    from morv.ui import tokens
    from morv.ui.whatsapp_reminder_dialog import ReminderWhatsAppPreview

    con, by = session.con, session.user
    party = _party(session, "customer", "عميل تذكير تجريبي", "01099997777", "01199997777")
    grant = whatsapp_consents.status(con, by, "customer", party.id, "installment_reminder", party.mobile)
    if grant is None or not grant.active:
        whatsapp_consents.grant(con, by, "customer", party.id, "installment_reminder", party.mobile,
                                confirmed=True, expected=grant)
    today = date.today()
    contract_id = _audit_contract(con, by, party, "audit-wa-reminder")
    row = installment_view.collection_view(con, contract_id).rows[0]
    print(f"audit: reminder fixture {tag}: contract={contract_id}; first_due={row.due_date}; "
          f"amount={row.amount}; paid={row.paid}; remaining={row.remaining}", flush=True)
    if row.remaining <= 0:
        raise RuntimeError(f"audit: reminder fixture unexpectedly settled at {tag}")
    original = whatsapp.load(con)
    templates = dict(original.templates, installment_reminder=(
        "مرحبًا {اسم_العميل}،\nتذكير بالقسط {رقم_القسط} من العقد {رقم_العقد}.\n"
        "الاستحقاق: {تاريخ_الاستحقاق}، المتبقي: {المبلغ_المستحق} جنيه."))
    enabled = replace(original, enabled=True, enabled_types=("installment_reminder",), templates=templates,
                      reminder_offsets=((today - date.fromisoformat(row.due_date)).days,))
    whatsapp.save(con, by, enabled, expected=original)
    previous_nav = win.nav.currentRow()
    try:
        from PySide6.QtWidgets import QPushButton

        from morv.ui.alert_center import AlertCenter

        center = AlertCenter(session, win)
        try:
            center.show()
            settle(app)
            actions = [b for b in center.rows.findChildren(QPushButton)
                       if b.accessibleName().startswith("تذكيرات واتساب اليوم") and b.isVisible()]
            if len(actions) != 1 or center.feed.error:
                raise RuntimeError(f"audit: missing or duplicate WhatsApp notification at {tag}")
            center.scroll.ensureWidgetVisible(actions[0])
            settle(app)
            if center.scroll.horizontalScrollBar().maximum():
                raise RuntimeError(f"audit: WhatsApp notification center clipped at {tag}")
            capture(center, app, out, f"dlg_whatsapp_reminder_alert_{tag}", report,
                    dialog=True, screen_h=screen_h)
        finally:
            center.close()
            center.deleteLater()
            settle(app)
        from morv.infra import whatsapp_history, whatsapp_reminders
        from morv.ui.whatsapp_history import WhatsAppHistoryDialog

        data = whatsapp_reminders.prepare_reminder_preview(con, by, contract_id, party.id, row.no, party.mobile)
        # This is a synthetic audit fixture, not a real SMTP attempt.
        import json

        from morv.infra import users
        from morv.infra.db.connection import transaction

        with transaction(con):
            users.audit(con, by, "email.send.begin", "email.delivery", "ui-audit-email",
                        json.dumps(dict(kind="installment_reminder", reference="TEST-1",
                                        party_kind="customer", party_id=party.id, domain="example.com",
                                        process="ui-audit", pdf_sha256="0" * 64,
                                        message_id="<ui-audit@example.com>")))
            email_attempt = con.execute("SELECT last_insert_rowid()").fetchone()[0]
            users.audit(con, by, "email.send.result", "email.attempt", email_attempt,
                        json.dumps(dict(status="accepted", kind="installment_reminder",
                                        reference="TEST-1", domain="example.com")))
        attempt = whatsapp_history.begin(con, by, data)
        whatsapp_history.finish(con, by, attempt, True)
        history = WhatsAppHistoryDialog(session, "customer", party.id, party.name, win)
        try:
            history.show()
            settle(app)
            from tests.whatsapp_history_checks import click_history_row, selection_evidence

            print(f"audit: history RTL selection {tag}: {selection_evidence(history)}", flush=True)
            if history.selected() is not None or history.confirm_button.isEnabled():
                raise RuntimeError(f"audit: history selected a row automatically at {tag}")
            click_history_row(history, 0)
            settle(app)
            selected = history.selected()
            if not history.confirm_button.isEnabled() or selected is None or selected.id != attempt:
                raise RuntimeError(f"audit: missing confirmation action at {tag}: {selection_evidence(history)}")
            capture(history, app, out, f"dlg_whatsapp_history_{tag}", report, dialog=True, screen_h=screen_h)
            if not any(row.channel == "email" and row.id == email_attempt for row in history.model.rows):
                raise RuntimeError(f"audit: email attempt missing from mixed history at {tag}")
            history.channel.setCurrentIndex(history.channel.findData("email"))
            settle(app)
            click_history_row(history, 0)
            settle(app)
            if history.selected() is None or history.selected().id != email_attempt or history.confirm_button.isEnabled():
                raise RuntimeError(f"audit: incorrect email selection at {tag}")
            capture(history, app, out, f"dlg_email_history_{tag}", report, dialog=True, screen_h=screen_h)
        finally:
            history.close()
            history.deleteLater()
            settle(app)
        win.go_key("installments")
        settle(app)
        page = win.pages["installments"]
        listing = page.list_page
        listing.hide_preview()
        listing.open_filter("reminders")
        settle(app)
        if not any(r[0] == contract_id for r in listing.model.rows):
            raise RuntimeError(f"audit: reminder filter missed eligible contract at {tag}")
        capture(win, app, out, f"page_installments_reminders_{tag}", report)
        listing.show_preview_id(contract_id)
        settle(app)
        actions = record_actions(listing)
        reminder = actions.get("تذكير عبر واتساب")
        if reminder is None or not reminder.isEnabled():
            raise RuntimeError(f"audit: reminder action missing at {tag}")
        collect, more = record_buttons(listing)
        if [collect.text(), more.text()] != ["تحصيل قسط", "المزيد"]:
            raise RuntimeError(f"audit: collect and more are not grouped at {tag}")
        check_compact_footer(listing)
        available = max(0, listing.preview.width() - 2 * tokens.LAYOUT["preview_padding"])
        needed = collect.sizeHint().width() + more.sizeHint().width() + 8
        grid = next(grid for grid, buttons in listing._action_groups if collect in buttons)
        print(f"audit: reminder row {tag}: available={available} needed={needed} "
              f"preview={listing.preview.geometry().getRect()} footer={listing.preview_footer.geometry().getRect()} "
              f"group={collect.parentWidget().geometry().getRect()} "
              f"grid={grid.geometry().getRect()} direction={collect.parentWidget().layoutDirection()} "
              f"origin={grid.originCorner()} spacing={grid.spacing()}", flush=True)
        for action in (collect, more):
            print(f"audit: action {action.text()}: rect={action.geometry().getRect()} "
                  f"hint={action.sizeHint().toTuple()} min_hint={action.minimumSizeHint().toTuple()} "
                  f"min={action.minimumSize().toTuple()} max={action.maximumSize().toTuple()} "
                  f"visible={action.isVisible()} slot={grid.getItemPosition(grid.indexOf(action))}", flush=True)
        capture(win, app, out, f"page_installments_reminder_action_diagnostic_{tag}", report)
        header = listing.view.horizontalHeader()
        print(f"audit: reminder table {tag}: viewport={listing.view.viewport().width()} "
              f"header={header.length()} horizontal_max={listing.view.horizontalScrollBar().maximum()}", flush=True)
        capture(win, app, out, f"page_installments_reminder_action_{tag}", report)
        dlg = ReminderWhatsAppPreview(session, contract_id, win)
        try:
            dlg.show()
            for state in ("choose", "message"):
                if state == "message":
                    dlg.row.setCurrentIndex(1)
                    dlg.phone.setCurrentIndex(1)
                    if dlg.prepared is None or not dlg.message.toPlainText():
                        raise RuntimeError(f"audit: reminder preview missing at {tag}")
                settle(app)
                if (dlg.open_button.isEnabled() != (state == "message")
                        or not dlg.open_button.isVisibleTo(dlg)
                        or not dlg.footer.rect().contains(
                            QRect(dlg.open_button.mapTo(dlg.footer, QPoint()), dlg.open_button.size()))
                        or dlg.scroll.horizontalScrollBar().maximum()
                        or not dlg.screen().availableGeometry().contains(dlg.frameGeometry())):
                    raise RuntimeError(f"audit: reminder preview clipped or invalid at {tag}")
                print(f"audit: reminder dialog {tag} {state}: window={dlg.width()}x{dlg.height()} "
                      f"message={dlg.message.width()}x{dlg.message.height()}", flush=True)
                capture(dlg, app, out, f"dlg_whatsapp_reminder_{state}_{tag}", report,
                        dialog=True, screen_h=screen_h)
        finally:
            dlg.close()
            dlg.deleteLater()
        listing.hide_preview()
        listing.set_filter("all")
        settle(app)
    finally:
        whatsapp.save(con, by, original, expected=enabled)
        win.nav.setCurrentRow(previous_nav)
        settle(app)



def _capture_receipts(win, session, app, out, tag, report, screen_h, capture, settle):
    from dataclasses import replace
    from datetime import date

    from PySide6.QtCore import Qt
    from PySide6.QtTest import QTest

    from morv.core.sales_rules import Payment
    from morv.infra import customer_receipts, installment_view, sales, shop, whatsapp, whatsapp_receipts
    from morv.core.whatsapp import WhatsAppError
    from morv.infra.db.connection import transaction
    from morv.infra.sales import SaleLineIn
    from morv.ui.deposit_dialogs import CustomerDocumentsDialog
    from morv.ui.whatsapp_documents import ReceiptWhatsAppPreview
    from morv.ui.whatsapp_receipt_dialogs import InstallmentReceiptsDialog

    con, by = session.con, session.user
    party = _party(session, "customer", "عميل قبض تجريبي", "01099997778", "01199997778")
    item = con.execute("SELECT id FROM items WHERE code='AUDIT-WA'").fetchone()[0]
    receipt = con.execute("SELECT id FROM customer_receipts WHERE request_key='audit-wa-receipt'").fetchone()
    if receipt is None:
        con.execute("UPDATE customers SET credit_limit=100000 WHERE id=?", (party.id,))
        sales.post_sale(con, by, request_key="audit-wa-credit", customer_id=party.id,
                        lines=[SaleLineIn(item, 2, 10000)], payments=[Payment("credit", 20000)],
                        sale_date=date.today().isoformat())
        receipt_id = customer_receipts.post_receipt(con, by, request_key="audit-wa-receipt", customer_id=party.id,
                                                    amount=10000, method="transfer").id
    else:
        receipt_id = receipt[0]
    reminder_contract = con.execute(
        "SELECT id FROM installment_contracts WHERE request_key='audit-wa-reminder-contract'").fetchone()[0]
    before_reminder = installment_view.collection_view(con, reminder_contract)
    contract_id, installment_customer, payment_id = _audit_receipt_payment(session)
    after_reminder = installment_view.collection_view(con, reminder_contract)
    if contract_id == reminder_contract or after_reminder != before_reminder:
        raise RuntimeError("audit: receipt scenario changed the reminder contract")
    print(f"audit: isolated receipt fixture {tag}: reminder={reminder_contract}; receipt={contract_id}; "
          f"reminder_first_remaining={after_reminder.rows[0].remaining}", flush=True)
    original = whatsapp.load(con)
    enabled = replace(original, enabled=True, enabled_types=("customer_receipt", "installment_receipt"))
    whatsapp.save(con, by, enabled, expected=original)
    saved_identity = con.execute(
        "SELECT key,value,updated_at FROM settings WHERE key LIKE 'shop.%'").fetchall()
    previous_nav = win.nav.currentRow()
    try:
        win.go_key("installments")
        settle(app)
        listing = win.pages["installments"].list_page
        listing.show_preview_id(contract_id)
        settle(app)
        action = record_actions(listing).get("كشف حساب العقد")
        if action is None or not action.isEnabled():
            raise RuntimeError(f"audit: receipt contract entry point missing at {tag}")
        check_compact_footer(listing)
        capture(win, app, out, f"page_installments_receipt_action_{tag}", report)
        listing.hide_preview()
        win.nav.setCurrentRow(previous_nav)
        settle(app)
        identity = shop.load(con)
        print(f"audit: receipt shop identity before {tag}: name_present={bool(identity.name.strip())}; "
              f"phone_present={bool(identity.phone.strip())}", flush=True)
        if not identity.name.strip():
            # Prove the incomplete synthetic fixture reproduces the refusal before filling it.
            recipient = whatsapp_receipts.receipt_recipient(con, by, "customer_receipt", receipt_id)
            try:
                whatsapp_receipts.prepare_receipt_preview(
                    con, by, "customer_receipt", receipt_id, party.id, recipient.phones[0])
            except WhatsAppError as error:
                print(f"audit: receipt preview before fixture correction {tag}: {error}", flush=True)
                if "بلا قيمة" not in str(error):
                    raise
            else:
                raise RuntimeError("audit: missing identity did not reproduce default receipt refusal")
            shop.save_identity(con, by, replace(identity, name="محل مورف التجريبي",
                                                phone=identity.phone or "01099997779"))
        for kind, identity, customer_id, history in (
                ("customer_receipt", receipt_id, party.id, CustomerDocumentsDialog(session, party.id, party.name, win)),
                ("installment_receipt", payment_id, installment_customer,
                 InstallmentReceiptsDialog(session, contract_id, win))):
            try:
                history.show()
                settle(app)
                index = history.view.model().index(0, 0)
                point = history.view.visualRect(index).center()
                if not index.isValid() or history.view.indexAt(point) != index:
                    raise RuntimeError(f"audit: receipt not selectable {kind} at {tag}")
                QTest.mouseClick(history.view.viewport(), Qt.MouseButton.LeftButton, pos=point)
                settle(app)
                selected = history.selected_record() if kind == "customer_receipt" else history.selected()
                button = history.document_button if kind == "customer_receipt" else history.print_button
                actual = selected.key[1] if kind == "customer_receipt" and selected else (
                    selected.id if selected else None)
                if actual != identity or button is None or not button.isEnabled() or not button.isVisible():
                    raise RuntimeError(f"audit: wrong receipt selection {kind} at {tag}")
                capture(history, app, out, f"dlg_wa_{kind}_history_{tag}", report,
                        dialog=True, screen_h=screen_h)
                dlg = ReceiptWhatsAppPreview(session, kind, identity, customer_id, win)
                try:
                    dlg.show()
                    dlg.phone.setCurrentIndex(1)
                    settle(app)
                    if dlg.prepared is None or dlg.prepared.document.id != identity:
                        raise RuntimeError(f"audit: receipt not prepared {kind} at {tag}: "
                                           f"selected={dlg.phone.currentData() is not None}; {dlg.notice.text()}")
                    for action in (dlg.save_button, dlg.open_button):
                        if (not action.isEnabled() or not action.isVisibleTo(dlg)
                                or not dlg.footer.rect().contains(
                                    QRect(action.mapTo(dlg.footer, QPoint()), action.size()))):
                            raise RuntimeError(f"audit: receipt action clipped {kind} at {tag}")
                    capture(dlg, app, out, f"dlg_wa_{kind}_message_{tag}", report,
                            dialog=True, screen_h=screen_h)
                    page = dlg._render_preview(dlg.prepared)
                    try:
                        page.show()
                        settle(app)
                        capture(page, app, out, f"dlg_wa_{kind}_pdf_{tag}", report,
                                dialog=True, screen_h=screen_h)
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
