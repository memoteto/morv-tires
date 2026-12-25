"""Check shared document identity, permission, consent, history and channel equivalence."""
import unittest
from dataclasses import replace
from datetime import date, timedelta

from morv.core.sales_rules import Payment
from morv.core.whatsapp import WhatsAppError
from morv.infra import customer_deposits, customers, email_documents, installments, purchasing, sales, treasury
from morv.infra import shared_documents, users, whatsapp, whatsapp_consents, whatsapp_history, whatsapp_shared_documents
from morv.infra import email_delivery, party_ledger
from tests.qt_app import require_qt
from tests.test_email_delivery import DeliveryFixture


class SharedDocumentCommunicationTest(DeliveryFixture, unittest.TestCase):
    def setUp(self):
        super().setUp()
        self.c = customers.update(self.con, self.admin, replace(self.c, credit_limit=100000))
        sale = sales.post_sale(self.con, self.admin, request_key="shared-doc-contract-sale", customer_id=self.c.id,
                               sale_date=self.today, lines=[sales.SaleLineIn(self.item, 4, 10000)],
                               payments=[Payment("installment", 40000)])
        self.contract = installments.post_contract(
            self.con, self.admin, request_key="shared-doc-contract", sale_id=sale.id,
            down=0, rate_bp=1500, months=4, first_due=(date.today() + timedelta(days=30)).isoformat(),
            national_id="29001011201234", contract_date=self.today)
        sales.post_sale(self.con, self.admin, request_key="shared-doc-credit-sale", customer_id=self.c.id,
                        sale_date=self.today, lines=[sales.SaleLineIn(self.item, 1, 10000)],
                        payments=[Payment("credit", 10000)])
        self.deposits = []
        for kind, amount, method in (("deposit", 5000, "cash"), ("refund", 1000, "cash"), ("apply", 1000, None)):
            self.deposits.append(customer_deposits.post_document(
                self.con, self.admin, request_key=f"shared-doc-{kind}", customer_id=self.c.id,
                kind=kind, amount=amount, method=method, doc_date=self.today))
        supplier = self.suppliers[0]
        self.purchase = purchasing.post_invoice(self.con, self.admin, request_key="shared-doc-purchase",
                                supplier_id=supplier.id, supplier_invoice_no="SD-P",
                                invoice_date=self.today, lines=[purchasing.PurchaseLine(self.battery, 2, 20000)])
        self.payment = treasury.post_movement(self.con, self.admin, request_key="shared-doc-payment",
            kind="supplier_payment", amount=5000, memo="Test payment",
            money_account="1110", supplier_id=supplier.id, movement_date=self.today)
        creditor = treasury.add_personal_creditor(self.con, self.admin, "Test creditor")
        self.direct = treasury.pay_supplier_personal(
            self.con, self.admin, request_key="shared-doc-direct", creditor_id=creditor,
            supplier_id=supplier.id, amount=1000, memo="Test direct payment", confirmed=True)
        old = whatsapp.load(self.con)
        whatsapp.save(self.con, self.admin, replace(old, enabled=True, enabled_types=tuple(shared_documents.KINDS)),
                      expected=old)

    def grant(self, kind, party):
        return whatsapp_consents.grant(self.con, self.admin, shared_documents.KINDS[kind][0], party.id,
                                        kind, party.mobile, confirmed=True, expected=None)

    def prepare(self, kind, identity, party, by=None):
        return whatsapp_shared_documents.prepare(self.con, by or self.admin, kind, identity, party.id, party.mobile)

    def test_all_new_types_are_exact_and_do_not_change_financial_data(self):
        cases = [(kind, self.contract.id, self.c) for kind in (
            "installment_contract", "installment_original_schedule", "installment_bundle", "installment_schedule")]
        cases.extend(("customer_deposit", doc.id, self.c) for doc in self.deposits)
        cases.append(("supplier_payment", self.payment.id, self.suppliers[0]))
        cases.append(("supplier_direct", self.direct.id, self.suppliers[0]))
        cases.append(("purchase_invoice", self.purchase.id, self.suppliers[0]))
        granted = set()
        for kind, identity, party in cases:
            with self.subTest(kind=kind, identity=identity):
                email = email_documents.prepare(self.con, self.admin, email_documents.Ref(kind, identity))
                if kind not in granted:
                    with self.assertRaises(WhatsAppError):
                        self.prepare(kind, identity, party)
                    self.grant(kind, party)
                    granted.add(kind)
                before = self.snapshot()
                data = self.prepare(kind, identity, party)
                self.assertEqual((data.party_id, data.number, data.document),
                                 (email.party_id, email.number, email.document))
                self.assertEqual(whatsapp_shared_documents.recipient(
                    self.con, self.admin, kind, identity).party_id, party.id)
                with self.assertRaises(WhatsAppError):
                    whatsapp_shared_documents.prepare(self.con, self.admin, kind, identity,
                                                      party.id + 1, party.mobile)
                attempt = whatsapp_history.begin(self.con, self.admin, data)
                whatsapp_history.finish(self.con, self.admin, attempt, True)
                whatsapp_history.confirm(self.con, self.admin, attempt)
                contacts = whatsapp_history.history(self.con, self.admin, shared_documents.KINDS[kind][0], party.id)
                self.assertEqual((contacts[0].kind, contacts[0].reference, contacts[0].status),
                                 (kind, data.number, "confirmed"))
                self.assertEqual(self.snapshot(), before)

    def test_stale_schedule_revocation_and_independent_permissions(self):
        kind = "installment_schedule"
        grant = self.grant(kind, self.c)
        data = self.prepare(kind, self.contract.id, self.c)
        installments.collect_payment(self.con, self.admin, request_key="shared-doc-collection",
                                     contract_id=self.contract.id, amount=1000, method="cash")
        before = self.snapshot()
        with self.assertRaises(WhatsAppError):
            whatsapp_history.begin(self.con, self.admin, data)
        self.assertEqual(self.snapshot(), before)
        whatsapp_consents.revoke(self.con, self.admin, "customer", self.c.id, kind,
                                 self.c.mobile, expected=grant)
        with self.assertRaises(WhatsAppError):
            self.prepare(kind, self.contract.id, self.c)
        self.assertEqual(email_documents.prepare(self.con, self.admin,
                         email_documents.Ref(kind, self.contract.id)).party_id, self.c.id)
        supplier = self.suppliers[0]
        self.grant("supplier_payment", supplier)
        for permission in ("treasury.manage", "whatsapp.communicate"):
            users.set_permission(self.con, self.admin, self.cashier.id, permission, True)
        users.set_permission(self.con, self.admin, self.cashier.id, "reports.view", False)
        self.assertTrue(whatsapp_shared_documents.supplier_payments_available(
            self.con, self.cashier, supplier.id))
        self.assertEqual(self.prepare("supplier_payment", self.payment.id, supplier, self.cashier).party_id,
                         supplier.id)
        users.set_permission(self.con, self.admin, self.cashier.id, "treasury.manage", False)
        with self.assertRaises(WhatsAppError):
            self.prepare("supplier_payment", self.payment.id, supplier, self.cashier)

    @require_qt()
    def test_real_preview_and_pdf_in_both_themes_without_external_delivery(self):
        from morv.ui import theme
        from morv.ui.email_documents import _render
        from morv.ui.printing import shared_document
        from morv.ui.session import Session
        from morv.ui.whatsapp_documents import SharedDocumentWhatsAppPreview
        from morv.ui.widgets import dispose
        from tests.qt_app import get_app
        from tools.ui_audit import _settle

        app = get_app()
        self.addCleanup(theme.apply, app)
        session = Session(self.con, self.admin)
        cases = [(kind, self.contract.id, self.c) for kind in (
            "installment_contract", "installment_original_schedule", "installment_bundle", "installment_schedule")]
        cases.extend((("customer_deposit", self.deposits[0].id, self.c),
                      ("supplier_payment", self.payment.id, self.suppliers[0]),
                      ("supplier_direct", self.direct.id, self.suppliers[0]),
                      ("purchase_invoice", self.purchase.id, self.suppliers[0])))
        for kind, _, party in cases:
            self.grant(kind, party)
        for dark in (False, True):
            theme.apply(app, dark=dark)
            for kind, identity, party in cases:
                with self.subTest(dark=dark, kind=kind):
                    dlg = SharedDocumentWhatsAppPreview(session, kind, identity, party.id)
                    try:
                        dlg.show()
                        dlg.phone.setCurrentIndex(1)
                        _settle(app)
                        self.assertTrue(dlg.invoice_button.isEnabled())
                        self.assertTrue(dlg.save_button.isEnabled())
                        self.assertTrue(dlg.open_button.isEnabled())
                        data = dlg.prepared
                        self.assertIsNotNone(data)
                        email = email_documents.prepare(self.con, self.admin, email_documents.Ref(kind, identity))
                        self.assertEqual(shared_document(kind, data.document), _render(email))
                        preview = dlg._render_preview(data)
                        try:
                            preview.show()
                            _settle(app)
                            self.assertFalse(preview.page.pixmap().isNull())
                            self.assertTrue(preview.screen().availableGeometry().contains(preview.frameGeometry()))
                        finally:
                            dispose(preview, app)
                        with dlg._attachment(data) as (prepared, path):
                            self.assertEqual(prepared, data)
                            self.assertTrue(path.read_bytes().startswith(b"%PDF-"))
                        self.assertFalse(path.exists())
                    finally:
                        dispose(dlg, app)

    def test_contract_statement_scope_matches_both_channels_and_stale_scope_is_refused(self):
        from morv.infra import installment_view

        identity = self.contract.id
        kind = "installment_schedule"
        view = installment_view.collection_view(self.con, identity)
        self.grant(kind, self.c)
        for scope in (shared_documents.AccountScope(oldest=True),
                      shared_documents.AccountScope(oldest=False),
                      shared_documents.AccountScope(start=view.rows[0].due_date,
                                                    end=view.rows[0].due_date, oldest=True)):
            ref = email_documents.Ref(kind, identity, account_scope=scope)
            before = self.snapshot()
            local = shared_documents.installment_statement_table(view, scope)
            email = email_documents.prepare(self.con, self.admin, ref)
            wa = whatsapp_shared_documents.prepare(self.con, self.admin, kind, identity,
                self.c.id, self.c.mobile, account_scope=scope)
            self.assertEqual(local, email.document)
            self.assertEqual(local, wa.document)
            self.assertEqual(email.party_id, self.c.id)
            self.assertEqual(self.snapshot(), before)
            with self.assertRaises(WhatsAppError):
                whatsapp_shared_documents.prepare(self.con, self.admin, kind, identity,
                    self.c.id + 1, self.c.mobile, account_scope=scope)
        scope = shared_documents.AccountScope(oldest=False)
        old = whatsapp_shared_documents.prepare(self.con, self.admin, kind, identity,
            self.c.id, self.c.mobile, account_scope=scope)
        installments.collect_payment(self.con, self.admin, request_key="scoped-contract-collection",
                                     contract_id=identity, amount=1000, method="cash")
        before = self.snapshot()
        with self.assertRaises(WhatsAppError):
            whatsapp_history.begin(self.con, self.admin, old)
        self.assertEqual(self.snapshot(), before)

    @require_qt()
    def test_future_contract_filter_real_outputs_and_nonshrinking_geometry(self):
        from decimal import Decimal
        from pathlib import Path
        from tempfile import TemporaryDirectory
        from time import perf_counter
        from unittest.mock import patch

        from openpyxl import load_workbook
        from openpyxl.utils.cell import coordinate_from_string
        from PySide6.QtCore import QDate
        from PySide6.QtPrintSupport import QPrinter
        from morv.infra import installment_view, reports
        from morv.ui import printing, report_export, theme
        from morv.ui.email_documents import _make_pdf, _render
        from morv.ui.session import Session
        from morv.ui.whatsapp_documents import SharedDocumentWhatsAppPreview
        from morv.ui.whatsapp_receipt_dialogs import InstallmentReceiptsDialog
        from tests.qt_app import get_app, own_widget
        from tools.ui_audit import _settle

        app = get_app()
        self.addCleanup(theme.apply, app)
        session = Session(self.con, self.admin)
        kind, identity = "installment_schedule", self.contract.id
        self.grant(kind, self.c)
        view = installment_view.collection_view(self.con, identity)
        before = self.snapshot()
        for dark in (False, True):
            theme.apply(app, dark=dark)
            with self.subTest(dark=dark), TemporaryDirectory() as folder:
                start = perf_counter()
                dlg = own_widget(self, InstallmentReceiptsDialog(session, identity))
                dlg.show()
                _settle(app)
                open_ms = (perf_counter() - start) * 1000
                initial = dlg.size()
                self.assertTrue(dlg.screen().availableGeometry().contains(dlg.frameGeometry()))
                self.assertGreater(dlg.date_to.maximumDate(), QDate.currentDate())
                dlg.date_from.setText(view.rows[0].due_date)
                dlg.date_to.setText(view.rows[-1].due_date)
                dlg.period_filter.setCurrentIndex(dlg.period_filter.findData("custom"))
                _settle(app)
                dlg.statement_view.horizontalHeader().sectionClicked.emit(1)
                _settle(app)
                self.assertEqual(tuple(r.due_date for r in dlg.statement_model.rows),
                                 tuple(r.due_date for r in view.rows))
                load, ref = dlg._statement_context()
                expected, _ = load()
                email = email_documents.prepare(self.con, self.admin, ref)
                wa = whatsapp_shared_documents.prepare(self.con, self.admin, kind, identity,
                    self.c.id, self.c.mobile, account_scope=ref.account_scope)
                self.assertEqual(expected, email.document)
                self.assertEqual(expected, wa.document)
                self.assertEqual(_render(email), expected)
                self.assertTrue(_make_pdf(email, expected).startswith(b"%PDF"))
                wa_dlg = own_widget(self, SharedDocumentWhatsAppPreview(session, kind, identity,
                    self.c.id, account_scope=ref.account_scope))
                wa_dlg.phone.setCurrentIndex(1)
                with wa_dlg._attachment(wa_dlg.prepared) as (prepared, path):
                    self.assertEqual(prepared.document, expected)
                    self.assertTrue(path.read_bytes().startswith(b"%PDF"))
                wa_dlg.close()

                saved, printed, workbook_path = (Path(folder) / name for name in
                    ("saved.pdf", "printed.pdf", "saved.xlsx"))
                printer = QPrinter()
                printer.setOutputFormat(QPrinter.OutputFormat.PdfFormat)
                printer.setOutputFileName(str(printed))
                with patch.object(printing.ReportPreview, "exec") as obsolete, patch(
                        "morv.ui.printing.QFileDialog.getSaveFileName", return_value=(str(saved), "PDF")), patch(
                        "morv.ui.report_export.export_pdf", wraps=report_export.export_pdf) as export, patch(
                        "morv.ui.printing.printer_for", return_value=printer), patch(
                        "morv.ui.report_export.paint_device", wraps=report_export.paint_device) as paint:
                    dlg.download_actions["PDF"].trigger()
                    export.assert_called_once()
                    self.assertEqual(export.call_args.args[0], expected)
                    paint.reset_mock()
                    dlg.print_button.click()
                    paint.assert_called_once()
                    self.assertEqual(paint.call_args.args[0], expected)
                    obsolete.assert_not_called()
                self.assertTrue(saved.read_bytes().startswith(b"%PDF"))
                self.assertTrue(printed.read_bytes().startswith(b"%PDF"))
                with patch("morv.ui.printing.QFileDialog.getSaveFileName",
                           return_value=(str(workbook_path), "Excel")):
                    dlg.download_actions["Excel"].trigger()
                workbook = load_workbook(workbook_path)
                try:
                    sheet = workbook.active
                    header = coordinate_from_string(sheet.freeze_panes)[1] - 1
                    self.assertEqual(tuple(c.value for c in sheet[header]), expected.headers)
                    self.assertEqual(sheet.max_row, header + len(expected.rows))
                    modes = [report_export._typed_column([cells[i] for _, cells in expected.rows], field)
                             for i, field in enumerate(expected.kinds)]
                    for row, (_, values) in enumerate(expected.rows, start=header + 1):
                        for col, (value, field) in enumerate(zip(values, expected.kinds, strict=True), start=1):
                            cell = sheet.cell(row, col)
                            if field == reports.MONEY and type(value) is int:
                                self.assertEqual(Decimal(str(cell.value)) * 100, value)
                            elif value in (None, ""):
                                self.assertIn(cell.value, (None, ""))
                            elif modes[col - 1]:
                                typed = report_export._typed_value(value, modes[col - 1])[0]
                                self.assertEqual(cell.value, typed if type(typed) is int else cell.value)
                                self.assertNotIsInstance(cell.value, str)
                            else:
                                self.assertEqual(cell.value, str(value))
                finally:
                    workbook.close()
                dlg.tabs.setCurrentIndex(1)
                _settle(app)
                self.assertEqual(dlg.date_to.maximumDate(), QDate.currentDate())
                self.assertEqual(dlg.period_filter.currentData(), "all")
                self.assertIsNotNone(dlg._data)
                self.assertGreaterEqual(dlg.height(), initial.height())
                self.assertEqual(dlg.width(), initial.width())
                self.assertTrue(dlg.screen().availableGeometry().contains(dlg.frameGeometry()))
                print(f"MORV-455-ACCOUNT dark={dark} open_ms={open_ms:.2f} "
                      f"initial={initial.width()}x{initial.height()} "
                      f"receipts={dlg.width()}x{dlg.height()}", flush=True)
                dlg.tabs.setCurrentIndex(0)
                _settle(app)
                self.assertGreater(dlg.date_to.maximumDate(), QDate.currentDate())
                dlg.close()
        self.assertEqual(self.snapshot(), before)

    @require_qt()
    def test_contract_selector_rebinds_both_communication_channels(self):
        from unittest.mock import patch
        from morv.ui import printing
        from morv.ui.email_documents import _render
        from morv.ui.session import Session
        from tests.qt_app import get_app

        get_app()
        session = Session(self.con, self.admin)
        kinds = ("installment_contract", "installment_original_schedule", "installment_bundle")
        for kind in kinds:
            self.grant(kind, self.c)
        before = self.snapshot()

        def inspect(dialog):
            stale = dialog._review_document
            for kind in kinds:
                dialog.source.setCurrentIndex(dialog.source.findData(kind))
                self.assertEqual(dialog.kind, kind)
                self.assertEqual(set(dialog.share_actions), {"البريد الإلكتروني", "واتساب"})
                expected = email_documents.prepare(self.con, self.admin,
                    email_documents.Ref(kind, self.contract.id))
                self.assertEqual(dialog.doc, _render(expected))
                with patch("morv.ui.email_documents.open_ref") as mail, patch(
                        "morv.ui.whatsapp_documents.open_shared_whatsapp") as wa:
                    # Refresh the menu while patched so its captured callbacks use the spies.
                    dialog._refresh_variant_sharing()
                    dialog.share_actions["البريد الإلكتروني"].trigger()
                    dialog.share_actions["واتساب"].trigger()
                    mail.assert_called_once_with(dialog, session, expected.ref)
                    wa.assert_called_once_with(dialog, session, kind, self.contract.id, self.c.id)
            with self.assertRaises(ValueError):
                stale()
            return 0

        with patch.object(printing.ReviewedDocumentVariants, "exec", autospec=True,
                          side_effect=inspect) as opened:
            printing.open_installment_documents(None, session, self.contract.id)
            opened.assert_called_once()
        self.assertEqual(self.snapshot(), before)

    def test_scoped_account_documents_share_exact_reports_and_revalidate(self):
        from morv.core.email_policy import EmailError

        supplier = self.suppliers[0]
        number, = self.con.execute("SELECT number FROM sales WHERE customer_id=? ORDER BY id LIMIT 1",
                                   (self.c.id,)).fetchone()
        cases = (
            ("customer_operations", self.c, shared_documents.AccountScope(
                start=self.today, end=self.today, kind="sale", query=number, oldest=True)),
            ("supplier_operations", supplier, shared_documents.AccountScope(
                start=self.today, end=self.today, kind="purchase_invoice", oldest=True)),
            ("customer_installment_statement", self.c, shared_documents.AccountScope(
                start=self.today, end=self.today)),
            ("customer_deposit_statement", self.c, shared_documents.AccountScope(
                start=self.today, end=self.today)),
        )
        for kind, party, scope in cases:
            with self.subTest(kind=kind):
                party_kind = shared_documents.KINDS[kind][0]
                ref = email_documents.Ref(kind, party.id, account_scope=scope)
                with self.assertRaises(EmailError):
                    email_documents.prepare(self.con, self.admin, email_documents.Ref(kind, party.id))
                with self.assertRaises(WhatsAppError):
                    whatsapp_shared_documents.recipient(self.con, self.admin, kind, party.id, account_scope=scope)
                grant = self.grant(kind, party)
                before = self.snapshot()
                email = email_documents.prepare(self.con, self.admin, ref)
                wa = whatsapp_shared_documents.prepare(self.con, self.admin, kind, party.id, party.id,
                                                       party.mobile, account_scope=scope)
                expected = party_ledger.report(self.con, self.admin, party_kind, party.id,
                    mode=shared_documents.ACCOUNT_MODES[kind], start=scope.start, end=scope.end,
                    kind=scope.kind, query=scope.query, oldest=scope.oldest)
                self.assertTrue(expected.rows)
                self.assertEqual(email.document, expected)
                self.assertEqual(wa.document, expected)
                self.assertEqual(wa.account_scope, scope)
                changed = replace(email, ref=replace(ref, account_scope=replace(scope, end="")))
                self.assertNotEqual(email_delivery._key(email), email_delivery._key(changed))
                attempt = whatsapp_history.begin(self.con, self.admin, wa)
                whatsapp_history.finish(self.con, self.admin, attempt, True)
                self.assertEqual(self.snapshot(), before)
                whatsapp_consents.revoke(self.con, self.admin, party_kind, party.id, kind,
                                         party.mobile, expected=grant)
                with self.assertRaises(WhatsAppError):
                    whatsapp_history.begin(self.con, self.admin, wa)
                self.assertEqual(email_documents.prepare(self.con, self.admin, ref).document, expected)

    def test_legacy_email_key_unchanged_when_scope_is_absent(self):
        import json
        from dataclasses import asdict
        from hashlib import sha256

        preview = email_documents.prepare(self.con, self.admin,
                                          email_documents.Ref("purchase_invoice", self.purchase.id))
        reference = asdict(preview.ref)
        reference.pop("account_scope")
        reference.pop("report_scope")
        old = json.dumps([reference, preview.party_kind, preview.party_id, preview.recipient],
                         ensure_ascii=False, sort_keys=True)
        self.assertEqual(email_delivery._key(preview), sha256(old.encode("utf-8")).hexdigest())

    @require_qt()
    def test_supplier_voucher_local_review_matches_both_channels_and_treasury_source(self):
        from unittest.mock import patch
        from morv.ui.purchase_return_dialogs import open_supplier_payment_document
        from morv.ui.session import Session
        from morv.ui.treasury_page import TreasuryPage
        from morv.ui.widgets import dispose
        from tests.qt_app import get_app

        supplier = self.suppliers[0]
        self.grant("supplier_payment", supplier)
        before = self.snapshot()
        session = Session(self.con, self.admin)
        ref = email_documents.Ref("supplier_payment", self.payment.id)
        email = email_documents.prepare(self.con, self.admin, ref)
        wa = self.prepare("supplier_payment", self.payment.id, supplier)
        app = get_app()
        page = TreasuryPage(session)
        self.addCleanup(dispose, page, app)
        row_id, = self.con.execute(
            "SELECT l.id FROM journal_lines l JOIN treasury_movements m ON m.journal_entry_id=l.entry_id "
            "WHERE m.id=? AND l.account_code='1110'", (self.payment.id,)).fetchone()
        page.show_preview_id(row_id)
        button = next(button for _, buttons in page._action_groups for button in buttons
                      if button.text() == "سند سداد المورد")
        with patch("morv.ui.printing.open_reviewed_document") as opened:
            button.click()
            opened.assert_called_once()
            parent, actor_session, load = opened.call_args.args
            self.assertIs(parent, page)
            self.assertIs(actor_session, session)
            local, _ = load()
            self.assertEqual(local, email.document)
            self.assertEqual(local, wa.document)
            self.assertEqual(opened.call_args.kwargs["email_ref"], ref)
            self.assertEqual(opened.call_args.kwargs["whatsapp_ref"],
                             ("supplier_payment", self.payment.id, supplier.id))
        with patch("morv.ui.printing.open_reviewed_document") as opened:
            open_supplier_payment_document(page, session, self.suppliers[1].id,
                                           "supplier_payment", self.payment.id)
            with self.assertRaises(ValueError):
                opened.call_args.args[2]()
        self.assertEqual(self.snapshot(), before)

    def test_direct_payment_refuses_reversal_and_live_permission_loss(self):
        from morv.core.email_policy import EmailError

        supplier = self.suppliers[0]
        self.grant("supplier_direct", supplier)
        data = self.prepare("supplier_direct", self.direct.id, supplier)
        ref = email_documents.Ref("supplier_direct", self.direct.id)
        self.assertEqual(data.document, email_documents.prepare(self.con, self.admin, ref).document)
        for permission in ("treasury.manage", "email.communicate", "whatsapp.communicate"):
            users.set_permission(self.con, self.admin, self.cashier.id, permission, True)
        users.set_permission(self.con, self.admin, self.cashier.id, "treasury.view", False)
        with self.assertRaises(WhatsAppError):
            self.prepare("supplier_direct", self.direct.id, supplier, self.cashier)
        with self.assertRaises(EmailError):
            email_documents.prepare(self.con, self.cashier, ref)
        reversed_doc = treasury.reverse_personal(self.con, self.admin, request_key="reverse-direct-voucher",
                                                  document_id=self.direct.id, memo="Correction")
        for identity in (self.direct.id, reversed_doc.id):
            with self.assertRaises(WhatsAppError):
                self.prepare("supplier_direct", identity, supplier)
            with self.assertRaises(EmailError):
                email_documents.prepare(self.con, self.admin, email_documents.Ref("supplier_direct", identity))
        with self.assertRaises(WhatsAppError):
            whatsapp_history.begin(self.con, self.admin, data)
