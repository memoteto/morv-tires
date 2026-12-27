"""Turns a saved document into a printed page and sends it to the shop's printer."""
from datetime import datetime
from tempfile import TemporaryDirectory
from threading import Event
from time import monotonic

from PySide6.QtCore import QEvent, QEventLoop, QRectF, QSizeF, Qt, QTimer, QIODevice, QSaveFile, Signal, Slot, QSignalBlocker
from PySide6.QtGui import QImage, QPainter, QPixmap
from PySide6.QtPrintSupport import QPrinter, QPrinterInfo
from PySide6.QtWidgets import (QComboBox, QFileDialog, QGridLayout, QHBoxLayout, QLabel, QMenu, QProgressBar, QPushButton, QScrollArea,
                               QSizePolicy, QWidget)
from shiboken6 import isValid
from pathlib import Path

from morv.core.money import fmt
from morv.core.whatsapp import WhatsAppError
from morv.infra.whatsapp_attachments import temporary_pdf
from morv.infra.db.connection import DatabaseFailure
from morv.ui.widgets import icon_button, menu_button, muted, primary_button, space_button_icon
from morv.infra.installment_view import METHOD_LABELS
from morv.infra.installment_clauses import clause_text
from morv.ui import icons, print_doc, report_export, theme, tokens, workers
from morv.ui.modal import Modal
from morv.ui.sales_presentation import PRINT_PAYMENT_LABELS

class PrintError(RuntimeError):
    """No printer on this device, or the page could not be sent to it."""


# Small vouchers remain immediate. Large reports use the same renderer off the GUI thread.
_REPORT_BACKGROUND_ROWS = 1000


class _ReportRenderBusy(Modal):
    commit_requested = Signal(object)

    def __init__(self, parent):
        super().__init__("تجهيز المستند", parent, size="small")
        self.close_btn.hide()
        self.setWindowModality(Qt.WindowModality.ApplicationModal)
        self.body.addWidget(muted("جارٍ تجهيز التقرير كاملًا. يرجى الانتظار حتى اكتمال العملية."))
        progress = QProgressBar()
        progress.setRange(0, 0)
        progress.setTextVisible(False)
        self.body.addWidget(progress)
        self.commit_requested.connect(self._authorize_commit, Qt.ConnectionType.QueuedConnection)

    @Slot(object)
    def _authorize_commit(self, request):
        review, cancelled, ready, errors = request
        try:
            if cancelled.is_set():
                raise PrintError("توقف تجهيز المستند")
            review()
        except Exception as error:
            errors.append(error)
        finally:
            ready.set()

    def reject(self):
        # Do not imply cancellation of a print job or a file currently being rendered.
        pass

    def closeEvent(self, event):
        event.ignore()


def render_report(owner, table, work, *, authorize=None, commit_authorize=False):
    """Keep the event loop responsive without allowing overlapping document actions.

    Only report data and exclusively owned paint devices enter work(). SQL,
    widgets, authorization and final publication remain on the GUI thread.
    A print task may request one more live authorization immediately before
    opening its paint device, after all potentially slow layout work.
    """
    if commit_authorize and authorize is None:
        raise ValueError("print commit requires authorization")
    if workers.SYNC or len(table.rows) < _REPORT_BACKGROUND_ROWS:
        if authorize is not None:
            authorize()
        return work(authorize) if commit_authorize else work()
    theme.load_bundled_fonts()
    while owner is not None and not owner.isVisible():
        owner = owner.parentWidget()
    busy = _ReportRenderBusy(owner)
    loop = QEventLoop()
    busy.destroyed.connect(loop.quit)
    result = []
    cancelled = Event()

    def authorize_commit():
        ready, errors = Event(), []
        if cancelled.is_set():
            raise PrintError("توقف تجهيز المستند")
        busy.commit_requested.emit((authorize, cancelled, ready, errors))
        # Fail closed even if an external shutdown waits for the worker before
        # the nested GUI event loop has returned.
        deadline = monotonic() + 10
        while not ready.wait(0.05):
            if cancelled.is_set() or monotonic() >= deadline:
                cancelled.set()
                raise PrintError("تعذر إعادة التحقق من صلاحية الطباعة")
        if cancelled.is_set():
            raise PrintError("توقف تجهيز المستند")
        if errors:
            raise errors[0]

    def done(value, error):
        result.append((value, error))
        loop.quit()

    try:
        busy.show()
        if authorize is not None:
            authorize()
        if not isValid(busy):
            raise PrintError("توقف تجهيز المستند")
        task = (lambda: work(authorize_commit)) if commit_authorize else work
        workers.run_task(task, done, busy)
        if not result:
            loop.exec()
        if not result:
            # Release a pending authorization before joining the worker.
            # Its queued GUI callback cannot run once the event loop stops.
            cancelled.set()
            workers.wait_all()
            raise PrintError("لم يكتمل تجهيز المستند")
        value, error = result[0]
        if error:
            raise PrintError(error)
        return value
    finally:
        cancelled.set()
        if isValid(busy):
            busy.hide()
            busy.deleteLater()


def internal_sharing_status(session):
    """Check only channel settings; final document authorization still runs on every action."""
    from morv.core.email_policy import EmailError
    from morv.core.whatsapp_policy import require_enabled
    from morv.infra import email_config, internal_recipients, shop, users, whatsapp

    con, actor = session.con, session.user
    channels, reasons = [], []
    try:
        if not users.is_active_manager(con, actor):
            return (), "مشاركة المستندات الداخلية للمدير فقط"
        if not shop.load(con).name.strip():
            return (), "أكمل اسم المحل قبل الإرسال"
        for channel, label in (("email", "البريد الإلكتروني"), ("whatsapp", "واتساب")):
            try:
                internal_recipients.current(con, actor, channel)
                if channel == "email":
                    if not email_config.load(con).enabled:
                        raise EmailError("البريد الإلكتروني غير مفعّل")
                else:
                    require_enabled(whatsapp.load(con), "internal_document")
            except (ValueError, EmailError, WhatsAppError) as error:
                reasons.append(f"{label}: {error}")
            else:
                channels.append(label)
    except DatabaseFailure:
        return (), "تعذّر التحقق من إعدادات الإرسال"
    return tuple(channels), " · ".join(reasons)


def reviewed_sharing_entries(dialog, session, review, *, email_ref=None, whatsapp_ref=None, whatsapp_action=None):
    from morv.core.email_policy import EmailError
    from morv.infra import (email_documents, internal_documents, shared_documents, whatsapp_receipts,
                            whatsapp_returns, whatsapp_shared_documents)
    from morv.ui.email_documents import open_ref
    from morv.ui.whatsapp_documents import open_receipt_whatsapp, open_return_whatsapp, open_shared_whatsapp

    def checked(action):
        try:
            review()
        except (ValueError, LookupError, DatabaseFailure, PrintError) as error:
            dialog.notice.show_message(str(error))
            return
        action()

    entries = []
    if email_ref is not None and session.can("email.communicate"):
        try:
            if email_ref.kind in shared_documents.ACCOUNT_MODES:
                email_documents.prepare(session.con, session.user, email_ref, check_only=True)
            else:
                email_documents.prepare(session.con, session.user, email_ref)
        except (EmailError, DatabaseFailure):
            pass
        else:
            def email():
                if session.can("email.communicate"):
                    checked(lambda: open_ref(dialog, session, email_ref))
                else:
                    dialog.notice.show_message("لم تعد صلاحية الإرسال متاحة")
            entries.append(("البريد الإلكتروني", email, True, "fa6-envelope"))

    if (whatsapp_ref is None and email_ref is not None
            and (email_ref.kind in shared_documents.KINDS or email_ref.kind in internal_documents.KINDS)
            and session.can("whatsapp.communicate")):
        try:
            scope_kwargs = ({"account_scope": email_ref.account_scope} if email_ref.account_scope is not None else {})
            if email_ref.report_scope is not None:
                scope_kwargs["report_scope"] = email_ref.report_scope
            target = whatsapp_shared_documents.recipient(session.con, session.user, email_ref.kind, email_ref.id,
                                                         **scope_kwargs)
        except (WhatsAppError, DatabaseFailure):
            pass
        else:
            whatsapp_action = lambda: open_shared_whatsapp(
                dialog, session, email_ref.kind, email_ref.id, target.party_id, **scope_kwargs)

    if whatsapp_ref is not None and session.can("whatsapp.communicate"):
        kind, identity, party_id = whatsapp_ref
        receipt = kind in ("customer_receipt", "installment_receipt")
        if kind in shared_documents.KINDS:
            recipient = whatsapp_shared_documents.recipient
            opener = open_shared_whatsapp
        elif receipt:
            recipient = whatsapp_receipts.receipt_recipient
            opener = open_receipt_whatsapp
        else:
            recipient = whatsapp_returns.return_recipient
            opener = open_return_whatsapp
        try:
            target = recipient(session.con, session.user, kind, identity)
        except (WhatsAppError, DatabaseFailure):
            pass
        else:
            owner = target.customer_id if receipt else target.party_id
            if owner == party_id:
                whatsapp_action = lambda: opener(dialog, session, kind, identity, party_id)

    if (whatsapp_action is None and email_ref is not None
            and email_ref.kind in ("customer_statement", "supplier_statement")
            and session.can("whatsapp.communicate")):
        from morv.ui.whatsapp_documents import can_preview_statement, open_statement_whatsapp

        party = email_ref.kind.removesuffix("_statement")
        if can_preview_statement(session, party, email_ref.id):
            whatsapp_action = lambda: open_statement_whatsapp(
                dialog, session, party, email_ref.id, period=(email_ref.start, email_ref.end))

    if (whatsapp_action is None and email_ref is not None and email_ref.kind == "sale"
            and session.can("whatsapp.communicate")):
        from morv.infra.whatsapp_documents import sale_recipient
        from morv.ui.whatsapp_documents import SaleWhatsAppPreview

        try:
            sale_recipient(session.con, session.user, email_ref.id)
        except (WhatsAppError, DatabaseFailure):
            pass
        else:
            def whatsapp_action():
                try:
                    preview = SaleWhatsAppPreview(session, email_ref.id, dialog)
                except WhatsAppError as error:
                    dialog.notice.show_message(str(error))
                    return
                try:
                    preview.exec()
                finally:
                    preview.deleteLater()

    if whatsapp_action is not None and session.can("whatsapp.communicate"):
        def whatsapp():
            if session.can("whatsapp.communicate"):
                checked(whatsapp_action)
            else:
                dialog.notice.show_message("لم تعد صلاحية الإرسال متاحة")
        entries.append(("واتساب", whatsapp, True, "fa6-whatsapp"))

    return entries


def add_reviewed_sharing(dialog, session, review, *, email_ref=None, whatsapp_ref=None, whatsapp_action=None):
    entries = reviewed_sharing_entries(dialog, session, review, email_ref=email_ref,
                                       whatsapp_ref=whatsapp_ref, whatsapp_action=whatsapp_action)
    return dialog.add_document_menu("إرسال", "fa6-share-nodes", entries)


def reviewed_snapshot(load):
    doc, identity = load()

    def review():
        if load() != (doc, identity):
            raise ValueError("تغير المستند أو بيانات المحل؛ أعد فتح المستند")

    return doc, identity, review


def open_reviewed_document(parent, session, load, *, email_ref=None, whatsapp_ref=None, link=None):
    """Preview a document; link is (label, callback) for a button that opens a related document."""
    from morv.infra.reports import Table

    try:
        doc, identity, review = reviewed_snapshot(load)
        if isinstance(doc, Table):
            dialog = ReportPreview(parent, doc, identity, datetime.now().strftime("%Y-%m-%d %H:%M"),
                                   session.user.display_name, review=review)
        else:
            dialog = PrintPreview(parent, identity, doc, allow_export=True, review=review)
    except (ValueError, LookupError, DatabaseFailure, PrintError) as error:
        notice = getattr(parent, "notice", None)
        if notice is not None:
            notice.show_message(str(error))
        else:
            from morv.ui.widgets import info
            info(parent, "معاينة المستند", str(error), error=True)
        return
    try:
        add_reviewed_sharing(dialog, session, review, email_ref=email_ref, whatsapp_ref=whatsapp_ref)
        if link is not None:
            button = QPushButton(link[0])
            button.clicked.connect(link[1])
            dialog.add_footer_widget(button)
        dialog.exec()
    finally:
        dialog.deleteLater()


def shape_for(shop) -> print_doc.Shape:
    return print_doc.SHAPES.get(shop.paper, print_doc.SHAPES["a4"])


def sale_document(sale, shop) -> print_doc.Document:
    paid = " + ".join(PRINT_PAYMENT_LABELS.get(p[0], p[0]) for p in sale.payments)
    info = [("العميل", sale.customer_name)]
    for label, value in (
        ("الكاشير", sale.cashier_name),
        ("الموبايل", sale.customer_mobile),
        ("طريقة الدفع", paid or "—"),
        ("أسعار الأصناف", sale.tax_basis_label if sale.tax_enabled else ""),
        ("عنوان العميل", sale.customer_address),
        ("رقم العميل الضريبي", sale.customer_tax_id),
        ("المركبة", sale.vehicle_plate),
        ("قراءة العداد", str(sale.odometer) if sale.odometer is not None else ""),
    ):
        if value:
            info.append((label, value))
    date = sale.sale_date
    # Only attach the time when it belongs to the displayed invoice date.
    if sale.recorded_at.startswith(date + " "):
        date += " " + sale.recorded_at[len(date) + 1:len(date) + 6]
    on_account = sum(amount for method, amount, _r, _x in sale.payments if method in ("credit", "installment"))
    # Paid and remaining are essential and print even at zero; old goods only when received.
    payment_details = [("المبلغ المسدد", fmt(sale.total - sale.old_goods_value - on_account)),
                       ("المتبقي عند الفاتورة", fmt(on_account))]
    if sale.old_goods:
        # Old goods settle part of the due; the invoice total above is unchanged.
        payment_details.append(("قديم مستلم (من المستحق)", fmt(sale.old_goods_value)))
    for method, amount, received, reference in sale.payments:
        label = PRINT_PAYMENT_LABELS.get(method, method)
        if len(sale.payments) > 1 or sale.returned or sale.old_goods:
            payment_details.append((label, fmt(amount)))
        if method == "cash" and received is not None and received != amount:
            payment_details.append(("المستلم نقدًا", fmt(received)))
            if received > amount:
                payment_details.append(("الباقي للعميل", fmt(received - amount)))
        if reference:
            payment_details.append((f"مرجع {label}", reference))
    lines = []
    for line in sale.lines:
        detail = line.tax_label if sale.tax_enabled else ""
        if line.warranty_nos:
            numbers = "، ".join(f"{no} (مرتجع)" if no in line.warranty_returned else no
                                for no in line.warranty_nos)
            detail = f"{detail} · ضمان {numbers}" if detail else f"ضمان {numbers}"
        lines.append(print_doc.Line(
            line.item_name, detail, str(line.qty), line.unit_price,
            line.net_total if sale.tax_enabled else line.qty * line.unit_price,
            discount=line.line_discount + line.invoice_share if sale.tax_enabled else None,
            tax_amount=line.tax_amount if sale.tax_enabled else None))
    totals = [("الإجمالي قبل الخصم" if sale.tax_enabled else "الإجمالي", fmt(sale.subtotal))]
    discount = sale.line_discount + sale.invoice_discount
    if discount:
        totals.append(("الخصم", fmt(discount)))
    if sale.tax_enabled:
        totals.extend([
            ("الإجمالي قبل الضريبة", fmt(sale.value_before_tax)),
            ("ضريبة القيمة المضافة", fmt(sale.tax_total)),
        ])
    if sale.returned:
        if sale.tax_enabled:
            totals.append(("الإجمالي شامل القيمة المضافة", fmt(sale.total)))
        totals.append(("المرتجع", fmt(sale.returned)))
    caption = ("الصافي بعد المرتجع" if sale.returned else
               "الإجمالي شامل القيمة المضافة") if sale.tax_enabled else "الصافي"
    totals.append((caption, f"{fmt(sale.total - sale.returned)} ج.م"))
    return print_doc.Document(title="فاتورة بيع", number=sale.number, date=date,
                              info=info, lines=lines, totals=totals, remarks=sale.notes,
                              payment_details=payment_details, contact_in_header=True)


def receipt_document(receipt) -> print_doc.Document:
    info = [("العميل", receipt.customer_name), ("طريقة الدفع", METHOD_LABELS[receipt.method])]
    if receipt.contract_number:
        info.append(("رقم العقد", receipt.contract_number))
    reversal = receipt.kind == "installment_receipt_reversal"
    reversed_original = receipt.kind == "installment_receipt" and bool(receipt.reversal_number)
    if reversal:
        info += [("الإيصال الأصلي", receipt.original_number), ("سبب العكس", receipt.reason)]
    if reversed_original:
        info += [("الحالة", "معكوس"), ("مستند العكس", receipt.reversal_number)]
    title = {"customer_receipt": "سند قبض", "installment_receipt_reversal": "مستند عكس تحصيل قسط"}.get(
        receipt.kind, "إيصال تحصيل قسط (معكوس)" if reversed_original else "إيصال تحصيل قسط")
    note = ("عكس تحصيل بتاريخ العكس؛ الإيصال الأصلي يبقى كما صدر." if reversal
            else "إيصال معكوس: لا يُحتسب تحصيلًا فعالًا؛ انظر مستند العكس المذكور." if reversed_original
            else "إثبات تحصيل، وليس فاتورة ضريبية.")
    return print_doc.Document(
        title=title, number=receipt.number, date=receipt.day, info=info,
        totals=[("المبلغ المعكوس" if reversal else "المبلغ المحصّل (معكوس)" if reversed_original
                 else "المبلغ المحصّل", f"{fmt(receipt.amount)} ج.م")],
        payment_details=[(f"القسط {no} · {due}", fmt(amount)) for no, due, amount in receipt.allocations],
        note=note, contact_in_header=True)


def _cancellation_info(contract) -> list[tuple[str, str]]:
    if not contract.cancellation:
        return []
    number, day = contract.cancellation
    return [("حالة العقد", f"ملغى بمرتجع كامل {number} بتاريخ {day}")]


def installment_schedule_document(contract) -> print_doc.Document:
    monthly_tax = contract.tax_collection == "monthly"
    headers = ("م", "تاريخ الاستحقاق", "قيمة القسط", "أصل القسط", "عائد القسط")
    widths = (6, 22, 20, 17, 17, 18)
    if monthly_tax:
        headers += ("الضريبة",)
        widths = (6, 20, 17, 14, 14, 13, 16)
    headers += ("الرصيد المتبقي",)
    rows = tuple((str(r[0]), r[1], fmt(r[2] + r[6]), fmt(r[3]), fmt(r[4]),
                  *((fmt(r[6]),) if monthly_tax else ()),
                  fmt(r[5] + sum(later[6] for later in contract.rows[i + 1:])))
                 for i, r in enumerate(contract.rows))
    return print_doc.Document(
        title="جدول سداد الأقساط الشهرية", number=contract.number, date=contract.contract_date,
        info=[*_cancellation_info(contract), ("المشتري", contract.customer_name),
              ("فاتورة البيع", contract.sale_number), ("مدة التقسيط (شهر)", str(contract.months))],
        grid=print_doc.DocumentGrid(headers, widths, rows),
        totals=[("إجمالي الأقساط المجدولة", f"{fmt(contract.instalments_due)} ج.م")],
        note="هذا الجدول يوضح مواعيد الاستحقاق والأرصدة المجدولة الأصلية، وليس كشفًا بالمبالغ المحصلة.",
        contact_in_header=True)


def installment_statement_document(view):
    rows = tuple((str(r.no), r.due_date, fmt(r.amount), fmt(r.paid), fmt(r.remaining), r.status) for r in view.rows)
    return print_doc.Document(
        title="كشف حساب عقد التقسيط", number=view.number, date=datetime.now().date().isoformat(),
        info=[("المشتري", view.customer_name), ("فاتورة البيع", view.sale_number)],
        grid=print_doc.DocumentGrid(("م", "الاستحقاق", "المبلغ", "المسدد", "المتبقي", "الحالة"),
                                    (5, 20, 18, 18, 18, 21), rows),
        totals=[("إجمالي الأقساط بعد التسويات", f"{fmt(sum(r.amount for r in view.rows))} ج.م"),
                ("المحصّل من الأقساط", f"{fmt(view.paid_total)} ج.م"),
                ("المتبقي", f"{fmt(view.remaining_total)} ج.م")],
        note="كشف بحالة السداد الفعلية بعد التسويات، وليس جدول الاستحقاقات الأصلي.",
        contact_in_header=True)


def shared_document(kind, data):
    from morv.infra import customer_deposits
    from morv.infra.reports import Table

    if isinstance(data, Table):
        return data
    if kind == "installment_schedule":
        return installment_statement_document(data)
    if kind == "installment_original_schedule":
        return installment_schedule_document(data)
    if kind in ("installment_contract", "installment_bundle"):
        return installment_contract_document(data, combined=kind == "installment_bundle")
    if kind == "customer_deposit":
        doc = print_doc.Document(customer_deposits.LABELS[data.kind], data.number, data.day,
            info=[("العميل", data.name), ("طريقة الدفع", METHOD_LABELS[data.method] if data.method else "—")],
            totals=[("المبلغ", f"{fmt(data.amount)} ج.م")],
            note="بيان مستند مرحّل، وليس فاتورة ضريبية.", contact_in_header=True)
        doc.remarks = data.notes or ""
        return doc
    raise ValueError("نوع المستند غير مدعوم")


def open_installment_statement(parent, session, contract_id):
    from morv.infra import installment_view, shop
    from morv.infra.db.connection import read_snapshot
    from morv.infra.email_documents import Ref

    def load():
        with read_snapshot(session.con):
            if not session.can_read("installments.manage"):
                raise ValueError("لا تملك صلاحية الاطلاع على العقد")
            view = installment_view.collection_view(session.con, contract_id)
            return installment_statement_document(view), print_doc.a4_identity(shop.load(session.con))

    open_reviewed_document(parent, session, load, email_ref=Ref("installment_schedule", contract_id))


def installment_contract_document(contract, *, combined=False) -> print_doc.Document:
    buyer = (("الاسم", contract.customer_name), ("الرقم القومي", contract.national_id),
             ("الموبايل", contract.customer_mobile), ("العنوان", contract.address),
             ("جهة العمل", contract.work_place))
    guarantor = (("الاسم", contract.guarantor_name), ("الرقم القومي", contract.guarantor_nid),
                 ("الموبايل", contract.guarantor_mobile), ("الصلة", contract.guarantor_relation))
    info = [*_cancellation_info(contract), ("فاتورة البيع", contract.sale_number),
            ("مدة التقسيط", f"{contract.months} شهر"),
            ("العائد عن كامل المدة", f"{contract.rate_bp // 100}.{contract.rate_bp % 100:02d}%")]
    if contract.rows:
        first = contract.rows[0]
        info.extend([("أول استحقاق", first[1]),
                     ("القسط الشهري", f"{fmt(first[2] + first[6])} ج.م")])
    totals = [("الثمن النقدي (قيمة البضاعة)", f"{fmt(contract.cash_price)} ج.م"),
              ("الدفعة المقدمة", f"{fmt(contract.down)} ج.م"),
              ("إجمالي عائد التقسيط", f"{fmt(contract.markup)} ج.م")]
    if contract.interest_tax:
        totals.append(("ضريبة الفوائد", f"{fmt(contract.interest_tax)} ج.م"))
        method = "موزعة على الأقساط" if contract.tax_collection == "monthly" else "عند التعاقد"
        info.append(("تحصيل ضريبة الفوائد", method))
    totals.extend([("إجمالي الأقساط", f"{fmt(contract.instalments_due)} ج.م"),
                   ("الثمن الإجمالي", f"{fmt(contract.contract_total)} ج.م")])
    if contract.interest_tax:
        totals.append(("إجمالي ما سيدفعه العميل", f"{fmt(contract.customer_total)} ج.م"))
    clauses = None if contract.clauses is None else tuple(clause_text(text) for text in contract.clauses)
    agreement = print_doc.Agreement(buyer, guarantor if contract.guarantor_name else (),
                                    contract.clause_title, clauses, seller=contract.seller,
                                    legacy_seller=contract.id != 0 and contract.seller is None)
    return print_doc.Document(title="عقد بيع بالتقسيط", number=contract.number, date=contract.contract_date,
                              info=[(label, value) for label, value in info if value],
                              totals=totals, agreement=agreement, contact_in_header=True,
                              appendix=installment_schedule_document(contract) if combined else None)


def sample_installment_contract(clauses):
    from morv.core.installments import plan
    from morv.infra.installment_view import ContractView

    terms = plan(200000, 0, 1500, 10, "2027-01-10")
    return ContractView(
        id=0, number="IC-DEMO", sale_number="SI-DEMO", customer_name="مشتري تجريبي",
        customer_mobile="01000000011", contract_date="2026-12-10", cash_price=terms.cash_price,
        down=terms.down, financed=terms.financed, rate_bp=terms.rate_bp, markup=terms.markup,
        months=terms.months, instalments_total=terms.instalments_total, contract_total=terms.contract_total,
        national_id="29001011201234", address="عنوان تجريبي", work_place="", whatsapp_ok=0, guarantor_name="",
        rows=tuple((r.no, r.due_date, r.amount, r.principal, r.markup, r.balance_after, 0) for r in terms.rows),
        clauses=clauses.clauses, clause_title=clauses.title)


def printer_for(shop) -> QPrinter:
    chosen = QPrinterInfo.printerInfo(shop.printer) if shop.printer else QPrinterInfo.defaultPrinter()
    if chosen.isNull():
        raise PrintError("لا توجد طابعة مثبتة على هذا الجهاز؛ اخترها من الإعدادات ← المحل")
    return QPrinter(chosen, QPrinter.PrinterMode.HighResolution)


def send(shop, doc: print_doc.Document) -> str:
    printer = printer_for(shop)
    try:
        print_doc.to_printer(shop, doc, printer, shape_for(shop))
    except Exception as e:      # noqa: BLE001 - a printer failure must reach the user, not the log alone
        raise PrintError(f"تعذّرت الطباعة: {e}") from e
    return printer.printerName()


def _document_menu_actions(menu, entries):
    """One native action construction path for page and preview document menus."""
    menu.setObjectName("compactRecordMenu")
    actions = {}
    for label, callback, enabled, name in entries:
        action = menu.addAction(label)
        action.setIcon(icons.icon(name, tokens.ICON_MUTED, 18))
        action.setIconVisibleInMenu(True)
        action.setEnabled(enabled)
        action.triggered.connect(lambda _checked=False, run=callback: run())
        actions[label] = action
    return actions


def popup_document_entries(button, entries):
    """Use the same action labels and icons in a direct page action menu."""
    menu = QMenu(button)
    _document_menu_actions(menu, entries)
    try:
        menu.exec(button.mapToGlobal(button.rect().bottomLeft()))
    finally:
        menu.deleteLater()


def document_menu(owner, title, icon, entries, *, on_change=None):
    """Build the same native document action menu for previews and account windows."""
    if not entries:
        return None, {}
    button = menu_button(title, [], icon, compact_record=True)
    button.setParent(owner.footer)
    space_button_icon(button, padding=tokens.LAYOUT["compact_record_icon_padding"])
    actions = _document_menu_actions(button.menu(), entries)

    def sync():
        button.setVisible(any(action.isVisible() for action in actions.values()))
        button.setEnabled(any(action.isVisible() and action.isEnabled() for action in actions.values()))
        if on_change is not None:
            on_change()

    for action in actions.values():
        action.changed.connect(sync)
    sync()
    return button, actions


class _PagedPreview(Modal):
    def __init__(self, parent, title, pages, render_page, *, roll=False, print_action=None, first_image=None):
        super().__init__(title, parent, size="print_preview")
        self._render_page = render_page
        self._roll = roll
        self.page_index = 0
        self.page_count = pages
        self._source = QPixmap()
        self._fit_key = None
        self.page = QLabel()
        self.page.setAlignment(Qt.AlignmentFlag.AlignCenter)
        self.preview_area = QScrollArea()
        self.preview_area.setWidgetResizable(False)
        # The rendered pixmap must not feed its size back into the dialog's chrome hint.
        self.preview_area.setSizePolicy(QSizePolicy.Policy.Ignored, QSizePolicy.Policy.Ignored)
        self.preview_area.setAlignment(Qt.AlignmentFlag.AlignCenter)
        self.preview_area.setWidget(self.page)
        self.preview_area.viewport().installEventFilter(self)
        self.body.addWidget(self.preview_area, 1)
        # One central footer, with document actions and page controls kept separate.
        self._actions = QWidget()
        self._action_layout = QHBoxLayout(self._actions)
        self._action_layout.setContentsMargins(0, 0, 0, 0)
        self._action_layout.addStretch(1)
        self._navigation = QWidget()
        self._navigation_layout = QHBoxLayout(self._navigation)
        self._navigation_layout.setContentsMargins(0, 0, 0, 0)
        self._navigation_layout.addStretch(1)
        self.footer_layout.takeAt(0)
        self._footer_grid = QGridLayout()
        self._footer_grid.setContentsMargins(0, 0, 0, 0)
        self._footer_grid.setSpacing(tokens.LAYOUT["summary_gap"])
        self._footer_grid.setColumnStretch(0, 1)
        self._footer_grid.addWidget(self._actions, 0, 0)
        self._footer_grid.addWidget(self._navigation, 0, 1)
        self.footer_layout.addLayout(self._footer_grid)
        self._footer_stacked = False
        self.footer.show()
        self.print_btn = QPushButton("طباعة")
        self.print_btn.setObjectName("primary")
        if print_action is not None:
            self.print_btn.clicked.connect(print_action)
        else:
            self.print_btn.hide()
        self.zoom_btn = icon_button("تكبير", "fa6-expand")
        self.zoom_btn.setCheckable(True)
        self.zoom_btn.toggled.connect(self._zoom_changed)
        self.previous_btn = QPushButton("السابقة")
        self.next_btn = QPushButton("التالية")
        self.page_number = QLabel()
        self.previous_btn.clicked.connect(lambda: self._show_page(self.page_index - 1))
        self.next_btn.clicked.connect(lambda: self._show_page(self.page_index + 1))
        for control in (self.previous_btn, self.page_number, self.next_btn):
            control.setVisible(self.page_count > 1)
        self.add_footer_widget(self.print_btn)
        for control in (self.zoom_btn, self.previous_btn, self.page_number, self.next_btn):
            self._navigation_layout.addWidget(control)
        self._fit_timer = QTimer(self, singleShot=True, interval=0)
        self._fit_timer.timeout.connect(self._fit_page)
        self._window_timer = QTimer(self, singleShot=True, interval=0)
        self._window_timer.timeout.connect(self._fit_window)
        self._show_page(0, image=first_image)

    def add_footer_widget(self, w, *, trailing=False):
        # Preserve the existing subclass API and action order.
        if trailing:
            self._action_layout.addWidget(w)
        else:
            self._action_layout.insertWidget(self._action_layout.count() - 1, w)
        if self.isVisible() and hasattr(self, "_window_timer"):
            self._window_timer.start()

    def add_document_menu(self, title, icon, entries):
        def refit():
            if self.isVisible():
                self._window_timer.start()

        button, actions = document_menu(self, title, icon, entries, on_change=refit)
        if button is not None:
            self.add_footer_widget(button)
        return button, actions

    def _zoom_changed(self, checked):
        self.zoom_btn.setIcon(icons.icon("fa6-compress" if checked else "fa6-expand", tokens.ICON_MUTED, 18))
        self._fit_window()
        self._fit_page()

    def _fit_window(self):
        if not self.isVisible() or self._source.isNull():
            return
        available = self.screen().availableGeometry()
        limits = tokens.LAYOUT
        max_w = max(1, min(limits["print_preview_width"], available.width() - limits["modal_screen_margin_x"]))
        max_h = max(1, min(limits["print_preview_height"], available.height() - limits["modal_screen_margin_y"]))
        zoomed = self.zoom_btn.isChecked()
        self.zoom_btn.setText("ملاءمة الصفحة" if zoomed else "تكبير")
        self._action_layout.invalidate()
        self._navigation_layout.invalidate()
        actions_w = self._action_layout.sizeHint().width()
        navigation_w = self._navigation_layout.sizeHint().width()
        margins = self.footer_layout.contentsMargins()
        footer_w = actions_w + navigation_w + self._footer_grid.spacing() + margins.left() + margins.right()
        stacked = footer_w > max_w
        if stacked != self._footer_stacked:
            self._footer_grid.removeWidget(self._actions)
            self._footer_grid.removeWidget(self._navigation)
            self._footer_grid.addWidget(self._actions, 0, 0, 1, 2 if stacked else 1)
            if stacked:
                self._footer_grid.addWidget(self._navigation, 1, 0, 1, 2)
            else:
                self._footer_grid.addWidget(self._navigation, 0, 1)
            self._footer_stacked = stacked
        self._actions.updateGeometry()
        self._navigation.updateGeometry()
        self._footer_grid.invalidate()
        self.footer_layout.invalidate()
        self.footer.updateGeometry()
        self.body.invalidate()
        self.body.parentWidget().updateGeometry()
        frame = self.header.parentWidget()
        frame.layout().invalidate()
        frame.updateGeometry()
        self.layout().invalidate()
        # Measure layout hints excluding the ignored preview, never the previous
        # window/viewport geometry (which may still reflect the old footer or zoom).
        chrome_w = self.body.contentsMargins().left() + self.body.contentsMargins().right()
        chrome_w += frame.contentsMargins().left() + frame.contentsMargins().right()
        chrome_w += 2 * self.preview_area.frameWidth() + 2
        chrome_h = self.layout().sizeHint().height() + 2 * self.preview_area.frameWidth() + 2
        source_w, source_h = self._source.width(), self._source.height()
        if zoomed:
            wanted_w, wanted_h = max_w, max_h
        else:
            fit_w = min(max(1, max_w - chrome_w),
                        max(1, max(1, max_h - chrome_h) * source_w // source_h))
            if self._roll:
                fit_w = min(max(1, max_w - chrome_w), max(fit_w, min(source_w, 320)))
            minimum_w = self.layout().minimumSize().width()
            wanted_w = min(max_w, max(minimum_w, fit_w + chrome_w))
            wanted_h = min(max_h, chrome_h + (fit_w * source_h + source_w - 1) // source_w)
        self.set_table_content_size(wanted_w, wanted_h)
        self._fit_timer.start()

    def _screen_changed(self, screen):
        super()._screen_changed(screen)
        if hasattr(self, "_window_timer") and self.isVisible():
            self._window_timer.start()

    def _show_page(self, index, *, image=None):
        if not 0 <= index < self.page_count:
            return
        try:
            source = QPixmap.fromImage(self._render_page(index) if image is None else image)
        except PrintError as error:
            if self._source.isNull():
                raise
            self.notice.show_message(str(error))
            return
        self.page_index = index
        self._source = source
        self.page_number.setText(f"{index + 1} / {self.page_count}")
        self.previous_btn.setEnabled(index > 0)
        self.next_btn.setEnabled(index + 1 < self.page_count)
        self._fit_page()
        self.preview_area.verticalScrollBar().setValue(0)
        if self.isVisible():
            self._window_timer.start()

    def replace_pages(self, pages, render):
        image = render(0)
        if image.isNull():
            raise PrintError("تعذر تجهيز معاينة المستند")
        self._render_page, self.page_count = render, pages
        for control in (self.previous_btn, self.page_number, self.next_btn):
            control.setVisible(pages > 1)
        self._show_page(0, image=image)

    def _fit_page(self, *_args):
        if self._source.isNull():
            return
        size = self.preview_area.viewport().size()
        width, height = max(1, size.width() - 2), max(1, size.height() - 2)
        fit_width = min(width, max(1, height * self._source.width() // self._source.height()))
        zoomed = self.zoom_btn.isChecked()
        if zoomed:
            target = min(width, 560) if self._roll else width
        elif self._roll:
            # Fit short receipts; keep long ones legible rather than shrink to a strip.
            target = min(width, max(fit_width, min(self._source.width(), 320)))
        else:
            target = fit_width
        self.zoom_btn.setText("ملاءمة الصفحة" if zoomed else "تكبير")
        key = (self._source.cacheKey(), target)
        if key != self._fit_key:
            pix = self._source.scaledToWidth(target, Qt.TransformationMode.SmoothTransformation)
            self.page.setPixmap(pix)
            self.page.setFixedSize(pix.size())
            self._fit_key = key

    def eventFilter(self, watched, event):
        if (hasattr(self, "_fit_timer") and watched is self.preview_area.viewport()
                and event.type() == QEvent.Type.Resize):
            self._fit_timer.start()
        return super().eventFilter(watched, event)

    def showEvent(self, event):
        super().showEvent(event)
        self._window_timer.start()
        self._fit_timer.start()

def save_pdf_file(source: Path, destination: str):
    target = QSaveFile(destination)
    target.setDirectWriteFallback(False)
    if not target.open(QIODevice.OpenModeFlag.WriteOnly):
        raise PrintError("تعذر فتح مسار حفظ المستند")
    try:
        with source.open("rb") as stream:
            while chunk := stream.read(65536):
                if target.write(chunk) != len(chunk):
                    raise PrintError("تعذر حفظ المستند كاملًا")
        if not target.commit():
            raise PrintError("تعذر حفظ ملف المستند")
    except OSError as error:
        raise PrintError("تعذر قراءة ملف المستند المؤقت") from error
    finally:
        if target.isOpen():
            target.cancelWriting()


def write_document_image(image, destination):
    target = QSaveFile(destination)
    target.setDirectWriteFallback(False)
    if not target.open(QIODevice.OpenModeFlag.WriteOnly):
        raise PrintError("تعذر فتح مسار حفظ الصورة")
    try:
        if not image.save(target, "PNG") or not target.commit():
            raise PrintError("تعذر حفظ الصورة")
    finally:
        if target.isOpen():
            target.cancelWriting()



def export_report_image(table, destination, *, shop, operator=""):
    printed_at = datetime.now().strftime("%Y-%m-%d %H:%M")
    if report_export.preview_page_count(table, shop=shop, printed_at=printed_at, operator=operator) != 1:
        raise PrintError("المستند متعدد الصفحات؛ احفظ PDF حتى لا تفقد أي صفحة")
    image = report_export.preview_image(table, shop=shop, printed_at=printed_at, operator=operator)
    write_document_image(image, destination)


def compact_document_image(shop, doc, *, width=1440):
    """Render a bounded full-width document without sheet whitespace, or request PDF for long ones."""
    shape = print_doc.SHAPES["a4"]
    content_width, _ = print_doc.content_px(shape)
    text = print_doc.render(shop, doc, shape)
    text.setPageSize(QSizeF(content_width, -1))
    height = text.size().height()
    margin = shape.margin_mm * 96 / 25.4
    scale = width / (content_width + 2 * margin)
    image_height = int((height + 2 * margin) * scale + 1)
    if image_height > width * 3:
        return None
    image = QImage(width, image_height, QImage.Format.Format_RGB32)
    if image.isNull():
        raise PrintError("تعذر تجهيز صورة المستند")
    image.fill(0xFFFFFFFF)
    painter = QPainter(image)
    try:
        painter.scale(scale, scale)
        painter.translate(margin, margin)
        text.drawContents(painter, QRectF(0, 0, content_width, height))
    finally:
        painter.end()
    return image


def document_preview_spec(shop, doc, image=None):
    if image is not None:
        return 1, lambda _index: image
    shape = print_doc.SHAPES["a4"]
    return (print_doc.preview_page_count(shop, doc, shape),
            lambda index: print_doc.preview_image(shop, doc, shape, page_index=index))


class PrintPreview(_PagedPreview):
    close_after_print = True

    def __init__(self, parent, shop, doc: print_doc.Document, *, allow_export=False, review=None):
        self.shop, self.doc = shop, doc
        self._review_document = review
        self.printed = False
        self.shape = shape_for(shop)
        super().__init__(parent, f"معاينة الطباعة · {doc.title} {doc.number}",
                         print_doc.preview_page_count(shop, doc, self.shape),
                         lambda index: print_doc.preview_image(shop, doc, self.shape, page_index=index),
                         roll=self.shape.roll, print_action=self._print)
        if allow_export:
            self.download_button, actions = self.add_document_menu("تحميل", "fa6-download", [
                ("حفظ PDF", self.save_pdf, True, "fa6-file-pdf"),
                ("حفظ صورة", self.save_image, self.page_count == 1, "fa6-image"),
            ])
            self.save_button = actions["حفظ PDF"]
            self.image_action = actions["حفظ صورة"]
            self._sync_image_action()

    def _sync_image_action(self):
        if hasattr(self, "image_action"):
            single = self.page_count == 1
            self.image_action.setEnabled(single)
            self.image_action.setToolTip("" if single else "المستند متعدد الصفحات؛ احفظ PDF")

    def replace_document(self, identity, doc, review):
        """Render the new first page before replacing any output reference."""
        shape = shape_for(identity)
        if shape.key != self.shape.key:
            raise PrintError("حجم ورق المستند لا يطابق المعاينة")
        pages = print_doc.preview_page_count(identity, doc, shape)
        self.replace_pages(pages, lambda index: print_doc.preview_image(identity, doc, shape, page_index=index))
        self.shop, self.doc, self._review_document = identity, doc, review
        self.title_label.setText(f"معاينة الطباعة · {doc.title} {doc.number}")
        self._sync_image_action()

    def _review_current(self):
        if self._review_document is not None:
            self._review_document()

    def save_image(self):
        try:
            self._review_current()
        except (ValueError, LookupError, DatabaseFailure) as error:
            self.notice.show_message(str(error))
            return
        if self.page_count != 1:
            self.notice.show_message("المستند متعدد الصفحات؛ احفظ PDF حتى لا تفقد أي صفحة")
            return
        destination, _ = QFileDialog.getSaveFileName(self, "حفظ صورة المستند", self.doc.number + ".png", "PNG (*.png)")
        if not destination:
            return
        if Path(destination).suffix.lower() != ".png":
            self.notice.show_message("اختر اسم ملف ينتهي بـ PNG")
            return
        try:
            self._review_current()
            image = self._render_page(0)
            self._review_current()
            write_document_image(image, destination)
        except (ValueError, LookupError, DatabaseFailure, PrintError, OSError) as error:
            self.notice.show_message(str(error))
            return
        self.notice.show_message("تم حفظ المستند", "success")

    def save_pdf(self):
        try:
            self._review_current()
        except (ValueError, LookupError, DatabaseFailure) as error:
            self.notice.show_message(str(error))
            return
        destination, _ = QFileDialog.getSaveFileName(self, "حفظ المستند", self.doc.number + ".pdf", "PDF (*.pdf)")
        if not destination:
            return
        if Path(destination).suffix.lower() != ".pdf":
            self.notice.show_message("اختر اسم ملف ينتهي بـ PDF")
            return
        try:
            self._review_current()
            with temporary_pdf(self.doc.number, lambda path: print_doc.write_pdf(
                    self.shop, self.doc, path, self.shape.key)) as source:
                self._review_current()
                save_pdf_file(source, destination)
        except (ValueError, LookupError, DatabaseFailure, PrintError, WhatsAppError, OSError) as error:
            self.notice.show_message(str(error))
            return
        self.notice.show_message("تم حفظ المستند", "success")

    def _print(self) -> None:
        try:
            self._review_current()
            send(self.shop, self.doc)
        except (ValueError, LookupError, DatabaseFailure, PrintError) as e:
            self.notice.show_message(str(e))
            return
        self.printed = True
        if self.close_after_print:
            self.accept()
        else:
            self.notice.show_message("أُرسل المستند إلى الطابعة", "success")


class ReviewedDocumentVariants(PrintPreview):
    """One central preview; actions are bound to the active, reviewed document."""

    close_after_print = False

    def __init__(self, parent, session, choices, initial):
        self.session, self.choices = session, dict(choices)
        self.kind = initial
        self._active_review = None
        doc, identity, review = self._prepare(initial)
        super().__init__(parent, identity, doc, allow_export=True, review=review)
        self._active_review = review
        self.source = QComboBox(self)
        for kind, (label, _load, _ref) in self.choices.items():
            self.source.addItem(label, kind)
        self.source.setCurrentIndex(self.source.findData(initial))
        self.body.insertWidget(0, self.source)
        self.source.currentIndexChanged.connect(self._source_changed)
        self.share_button = None
        self._refresh_variant_sharing()

    def _prepare(self, kind):
        _label, load, _ref = self.choices[kind]
        doc, identity, review = reviewed_snapshot(load)

        def checked():
            if self._active_review is not checked or self.kind != kind:
                raise ValueError("تغير اختيار المستند؛ أعد تنفيذ الإجراء")
            review()

        return doc, identity, checked

    def _source_changed(self, _index):
        kind = self.source.currentData()
        if kind == self.kind:
            return
        try:
            doc, identity, review = self._prepare(kind)
            self.replace_document(identity, doc, review)
        except (ValueError, LookupError, DatabaseFailure, PrintError, OSError) as error:
            with QSignalBlocker(self.source):
                self.source.setCurrentIndex(self.source.findData(self.kind))
            self.notice.show_message(str(error))
            return
        self.kind, self._active_review = kind, review
        self._refresh_variant_sharing()
        self.notice.show_message("")

    def _refresh_variant_sharing(self):
        if self.share_button is not None:
            self._action_layout.removeWidget(self.share_button)
            self.share_button.hide()
            self.share_button.deleteLater()
        self.share_button, self.share_actions = add_reviewed_sharing(
            self, self.session, self._active_review, email_ref=self.choices[self.kind][2])


def open_installment_documents(parent, session, contract_id, *, initial="installment_contract", validate=None):
    """Open the same three variants from the contract list or the party register."""
    from morv.infra import installment_view, shop
    from morv.infra.db.connection import read_snapshot
    from morv.infra.email_documents import Ref

    def load(kind):
        with read_snapshot(session.con):
            if not session.can_read("installments.manage"):
                raise ValueError("لا تملك صلاحية الاطلاع على العقد")
            if validate is not None:
                validate()
            contract = installment_view.get_contract(session.con, contract_id)
            return shared_document(kind, contract), print_doc.a4_identity(shop.load(session.con))

    choices = [(kind, (label, lambda kind=kind: load(kind), Ref(kind, contract_id))) for kind, label in (
        ("installment_contract", "العقد فقط"),
        ("installment_original_schedule", "جدول الأقساط الأصلي فقط"),
        ("installment_bundle", "العقد والجدول معًا"),
    )]
    try:
        dialog = ReviewedDocumentVariants(parent, session, choices, initial)
    except (ValueError, LookupError, DatabaseFailure, PrintError, OSError) as error:
        from morv.ui.widgets import info
        info(parent, "مستندات العقد", str(error), error=True)
        return
    try:
        dialog.exec()
    finally:
        dialog.deleteLater()


def report_spec(table, shop, printed_at, operator):
    return report_export.preview_spec(table, shop=shop, printed_at=printed_at, operator=operator)


def report_download_entries(save, *, single_page):
    return [
        ("PDF", lambda: save("pdf"), True, "fa6-file-pdf"),
        ("Excel", lambda: save("xlsx"), True, "fa6-file-excel"),
        ("صورة PNG", lambda: save("png"), single_page, "fa6-image"),
    ]


class ReviewedReportActions:
    """Execute reviewed report actions without requiring or closing a preview window."""

    def __init__(self, owner, table, shop, printed_at, operator, review, *, presentation=None):
        self.owner, self.table, self.shop = owner, table, shop
        self.printed_at, self.operator, self._review_document = printed_at, operator, review
        self._presentation = presentation

    def _spec(self):
        if self._presentation is None:
            self._presentation = render_report(self.owner, self.table,
                lambda: report_spec(self.table, self.shop, self.printed_at, self.operator))
        return self._presentation

    @property
    def page_count(self):
        return self._spec()[0]

    def _render_page(self, index):
        render = self._spec()[1]
        return render_report(self.owner, self.table, lambda: render(index))

    def save_document(self, kind):
        if self._review_document is None or kind not in ("pdf", "xlsx", "png"):
            return
        try:
            self._review_document()
            if kind == "png" and self.page_count != 1:
                raise PrintError("المستند متعدد الصفحات؛ احفظ PDF حتى لا تفقد أي صفحة")
            destination, _ = QFileDialog.getSaveFileName(self.owner, "حفظ المستند", f"{self.table.key}.{kind}",
                {"pdf": "PDF (*.pdf)", "xlsx": "Excel (*.xlsx)", "png": "PNG (*.png)"}[kind])
            if not destination:
                return
            if Path(destination).suffix.lower() != "." + kind:
                raise PrintError("اختر امتداد الملف الصحيح")
            self._review_document()
            if kind == "png":
                image = self._render_page(0)
                self._review_document()
                write_document_image(image, destination)
            elif kind == "xlsx":
                with TemporaryDirectory(prefix="morv-report-") as folder:
                    source = Path(folder) / "document.xlsx"
                    report_export.export_xlsx(self.table, str(source), shop=self.shop, operator=self.operator)
                    self._review_document()
                    save_pdf_file(source, destination)
            else:
                with temporary_pdf(self.table.key, lambda path: render_report(
                        self.owner, self.table, lambda: report_export.export_pdf(
                            self.table, path, shop=self.shop, operator=self.operator,
                            printed_at=self.printed_at))) as source:
                    self._review_document()
                    save_pdf_file(source, destination)
        except (ValueError, LookupError, DatabaseFailure, PrintError, WhatsAppError, OSError) as error:
            self.owner.notice.show_message(str(error))
            return
        self.owner.notice.show_message("تم حفظ المستند", "success")

    def print_document(self):
        if self._review_document is None:
            return
        try:
            self._review_document()
            printer = printer_for(self.shop)

            def paint(authorize_commit):
                # The printer is used exclusively by this task until it returns.
                report_export.paint_device(self.table, printer, shop=self.shop,
                                           printed_at=self.printed_at, operator=self.operator,
                                           before_paint=authorize_commit)
                if printer.printerState() in (QPrinter.PrinterState.Error, QPrinter.PrinterState.Aborted):
                    raise PrintError("تعذر إكمال الطباعة")

            render_report(self.owner, self.table, paint, authorize=self._review_document,
                          commit_authorize=True)
        except (ValueError, LookupError, DatabaseFailure, PrintError, OSError) as error:
            self.owner.notice.show_message(str(error))
            return
        return True


def reviewed_report_actions(owner, load, operator=""):
    table, identity, review = reviewed_snapshot(load)
    return ReviewedReportActions(owner, table, identity, datetime.now().strftime("%Y-%m-%d %H:%M"),
                                 operator, review)


class AccountReportActionsMixin:
    """Shared account footer and reviewed output; each register supplies its own data context."""

    def init_account_actions(self):
        self.print_button = primary_button("طباعة", "fa6-print", readable_disabled_icon=True)
        self.print_button.clicked.connect(self.print_statement)
        self.download_button, self.download_actions = document_menu(
            self, "تحميل", "fa6-download", report_download_entries(self.save_statement, single_page=False))
        self.download_button.menu().aboutToShow.connect(self._refresh_download_options)
        self.send_button, self.send_actions = None, {}

    def statement_report_actions(self):
        load, _ref = self._statement_context()
        return reviewed_report_actions(self, load, self.session.user.display_name)

    def _enable_statement_actions(self, enabled):
        self.print_button.setEnabled(enabled)
        self.download_button.setEnabled(enabled)
        if self.send_button is not None:
            self.send_button.setEnabled(enabled)

    def _refresh_download_options(self):
        image = self.download_actions["صورة PNG"]
        try:
            single_page = self.statement_report_actions().page_count == 1
        except (ValueError, LookupError, DatabaseFailure, PrintError) as error:
            self.notice.show_message(str(error))
            single_page = False
        image.setEnabled(single_page)
        image.setToolTip("" if single_page else "المستند متعدد الصفحات؛ احفظ PDF")

    def save_statement(self, kind):
        try:
            self.statement_report_actions().save_document(kind)
        except (ValueError, LookupError, DatabaseFailure, PrintError) as error:
            self.notice.show_message(str(error))

    def print_statement(self):
        try:
            if self.statement_report_actions().print_document():
                self.notify("أُرسل المستند إلى الطابعة")
        except (ValueError, LookupError, DatabaseFailure, PrintError) as error:
            self.notice.show_message(str(error))

    def _refresh_sharing(self):
        if self.send_button is not None:
            self.footer_layout.removeWidget(self.send_button)
            self.send_button.hide()
            self.send_button.deleteLater()
        self.send_button, self.send_actions = None, {}
        load, ref = self._statement_context()
        if ref is None:
            return
        entries = reviewed_sharing_entries(self, self.session, load, email_ref=ref)
        self.send_button, self.send_actions = document_menu(self, "إرسال", "fa6-share-nodes", entries)
        if self.send_button is not None:
            self.footer_layout.insertWidget(self.footer_layout.indexOf(self.download_button) + 1, self.send_button)


class ReportPreview(_PagedPreview):
    _report_spec = staticmethod(report_spec)

    def __init__(self, parent, table, shop, printed_at, operator="", *, review=None, presentation=None):
        spec = self._report_spec
        if presentation is None:
            presentation = render_report(parent, table, lambda: spec(table, shop, printed_at, operator))
        pages, raw_render = presentation
        if review is not None:
            review()

        def render(index):
            try:
                image = render_report(self, table, lambda: raw_render(index), authorize=review)
                if review is not None:
                    review()
                return image
            except (ValueError, LookupError, DatabaseFailure, OSError) as error:
                raise PrintError(str(error)) from error

        # The prepared first page is already drawn, so constructing the dialog
        # need not launch another task or lay out the report again.
        super().__init__(parent, table.title, pages, render,
                         print_action=self._print if review is not None else None, first_image=raw_render(0))
        self.table, self.shop, self.operator = table, shop, operator
        self.printed_at = printed_at
        self._review_document = review
        self._report_actions = ReviewedReportActions(self, table, shop, printed_at, operator, review,
                                                     presentation=(pages, raw_render))
        if review is not None:
            _, actions = self.add_document_menu("تحميل", "fa6-download",
                                                report_download_entries(self.save_document, single_page=pages == 1))
            if pages != 1:
                actions["صورة PNG"].setToolTip("المستند متعدد الصفحات؛ احفظ PDF")

    def save_document(self, kind):
        self._report_actions.save_document(kind)

    def _print(self):
        if self._report_actions.print_document():
            self.accept()
