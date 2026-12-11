"""Turns a saved document into a printed page and sends it to the shop's printer."""
from datetime import datetime
from tempfile import TemporaryDirectory
from zipfile import ZipFile

from PySide6.QtCore import QEvent, QRectF, QSizeF, Qt, QTimer, QIODevice, QSaveFile
from PySide6.QtGui import QImage, QPainter, QPixmap
from PySide6.QtPrintSupport import QPrinter, QPrinterInfo
from PySide6.QtWidgets import QFileDialog, QHBoxLayout, QLabel, QScrollArea, QWidget
from pathlib import Path

from morv.core.money import fmt
from morv.core.whatsapp import WhatsAppError
from morv.infra.whatsapp_attachments import temporary_pdf
from morv.ui.widgets import icon_button, menu_button, space_button_icon
from morv.infra.db.connection import DatabaseFailure
from morv.infra.installment_view import METHOD_LABELS
from morv.infra.installment_clauses import clause_text
from morv.ui import print_doc, report_export, tokens
from morv.ui.modal import Modal
from morv.ui.sales_presentation import PRINT_PAYMENT_LABELS

class PrintError(RuntimeError):
    """No printer on this device, or the page could not be sent to it."""


def shape_for(shop) -> print_doc.Shape:
    return print_doc.SHAPES.get(shop.paper, print_doc.SHAPES["a4"])


def sale_document(sale, shop) -> print_doc.Document:
    paid = " + ".join(PRINT_PAYMENT_LABELS.get(p[0], p[0]) for p in sale.payments)
    info = [("العميل", sale.customer_name)]
    for label, value in (
        ("الكاشير", sale.cashier_name),
        ("الموبايل", sale.customer_mobile),
        ("طريقة الدفع", paid or "—"),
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
    payment_details = []
    for method, amount, received, reference in sale.payments:
        label = PRINT_PAYMENT_LABELS.get(method, method)
        if len(sale.payments) > 1 or sale.returned:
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
        lines.append(print_doc.Line(
            line.item_name, detail, str(line.qty), line.unit_price, line.net_total,
            discount=line.line_discount + line.invoice_share if sale.tax_enabled else None,
            tax_amount=line.tax_amount if sale.tax_enabled else None))
    totals = [("الإجمالي قبل الخصم" if sale.tax_enabled else "الإجمالي", fmt(sale.subtotal))]
    discount = sale.line_discount + sale.invoice_discount
    if discount or sale.tax_enabled:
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
    return print_doc.Document(
        title="سند قبض" if receipt.kind == "customer_receipt" else "إيصال تحصيل قسط",
        number=receipt.number, date=receipt.day, info=info,
        totals=[("المبلغ المحصّل", f"{fmt(receipt.amount)} ج.م")],
        payment_details=[(f"القسط {no} · {due}", fmt(amount)) for no, due, amount in receipt.allocations],
        note="إثبات تحصيل، وليس فاتورة ضريبية.", contact_in_header=True)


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
        info=[("المشتري", contract.customer_name), ("فاتورة البيع", contract.sale_number),
              ("مدة التقسيط (شهر)", str(contract.months))],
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


def installment_contract_document(contract, *, combined=False) -> print_doc.Document:
    buyer = (("الاسم", contract.customer_name), ("الرقم القومي", contract.national_id),
             ("الموبايل", contract.customer_mobile), ("العنوان", contract.address),
             ("جهة العمل", contract.work_place))
    guarantor = (("الاسم", contract.guarantor_name), ("الرقم القومي", contract.guarantor_nid),
                 ("الموبايل", contract.guarantor_mobile), ("الصلة", contract.guarantor_relation))
    info = [("فاتورة البيع", contract.sale_number),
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


class _PagedPreview(Modal):
    def __init__(self, parent, title, pages, render_page, *, roll=False, print_action=None):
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
        self.preview_area.setAlignment(Qt.AlignmentFlag.AlignCenter)
        self.preview_area.setWidget(self.page)
        self.preview_area.viewport().installEventFilter(self)
        self.body.addWidget(self.preview_area, 1)
        self.navigation = QWidget()
        row = QHBoxLayout(self.navigation)
        row.setContentsMargins(0, 0, 0, 0)
        self._send_button = None
        self.print_btn = icon_button("طباعة", "fa6-print")
        # Even a hidden, unsupported action must belong to this dialog.
        self.print_btn.setParent(self)
        self.print_btn.setObjectName("primary")
        if print_action is not None:
            self.print_btn.clicked.connect(print_action)
        else:
            self.print_btn.hide()
        self.zoom_btn = icon_button("تكبير", "fa6-magnifying-glass")
        space_button_icon(self.zoom_btn)
        self.zoom_btn.setCheckable(True)
        self.zoom_btn.toggled.connect(self._fit_page)
        self.add_footer_widget(self.zoom_btn, trailing=True)
        self.previous_btn = icon_button("السابقة", "fa6-chevron-right")
        self.next_btn = icon_button("التالية", "fa6-chevron-left")
        for control in (self.previous_btn, self.next_btn):
            space_button_icon(control)
        self.page_number = QLabel()
        self.previous_btn.clicked.connect(lambda: self._show_page(self.page_index - 1))
        self.next_btn.clicked.connect(lambda: self._show_page(self.page_index + 1))
        for control in (self.previous_btn, self.page_number, self.next_btn, self.navigation):
            control.setVisible(self.page_count > 1)
        if print_action is not None:
            space_button_icon(self.print_btn)
            self.add_footer_widget(self.print_btn)
        row.addStretch(1)
        row.addWidget(self.previous_btn)
        row.addWidget(self.page_number)
        row.addWidget(self.next_btn)
        row.addStretch(1)
        self.body.insertWidget(0, self.navigation)
        self._fit_timer = QTimer(self, singleShot=True, interval=0)
        self._fit_timer.timeout.connect(self._fit_page)
        self.footer.installEventFilter(self)
        self._show_page(0)

    def add_footer_widget(self, w, *, trailing=False):
        # Keep the original Modal action order on the right of its stretch;
        # zoom belongs to the opposite side, including actions added later.
        if trailing:
            super().add_footer_widget(w, trailing=True)
        else:
            index = next(i for i in range(self.footer_layout.count())
                         if self.footer_layout.itemAt(i).spacerItem() is not None)
            self.footer_layout.insertWidget(index, w)
            self.footer.show()

    def _size_for_page(self):
        """Fit the window to the paper and actual action/header minimum widths."""
        if not self.isVisible():
            return
        available = self.screen().availableGeometry()
        limit = max(1, available.width() - tokens.LAYOUT["modal_screen_margin_x"])
        margins = self.body.contentsMargins()
        chrome = margins.left() + margins.right() + 2 * self.preview_area.frameWidth() + 2
        # The maximum viewport height is independent of scrollbars from the previous zoom.
        height = max(1, self.preview_area.maximumViewportSize().height() - 2)
        paper = max(1, height * self._source.width() // self._source.height())
        if self._roll:
            paper = max(paper, min(self._source.width(), 320))
        if self.zoom_btn.isChecked():
            paper = 560 if self._roll else max(paper, tokens.LAYOUT["print_preview_width"] - chrome)
        self.footer_layout.activate()
        minimum = max(self.footer_layout.minimumSize().width(),
                      self.header.layout().minimumSize().width(),
                      self.body.minimumSize().width())
        width = min(limit, max(minimum, paper + chrome))
        self.set_table_content_size(width, tokens.LAYOUT["print_preview_height"])

    def add_document_action(self, caption, icon, callback, *, enabled=True):
        button = icon_button(caption, icon)
        space_button_icon(button)
        button.setEnabled(enabled)
        button.clicked.connect(lambda _checked=False: self._run_document_action(callback))
        self.add_footer_widget(button)
        return button

    def add_document_menu(self, caption, icon, entries, *, enabled=True):
        """The caller supplies authorised document operations, never inferred permissions."""
        button = menu_button(caption, [(label, lambda fn=callback: self._run_document_action(fn), allowed)
                                        for label, callback, allowed in entries], icon)
        space_button_icon(button)
        button.setEnabled(enabled)
        self.add_footer_widget(button)
        return button

    def add_download_actions(self, entries, *, enabled=True):
        return self.add_document_menu("تحميل", "fa6-download", entries, enabled=enabled)

    def _send_menu(self):
        if self._send_button is None:
            self._send_button = self.add_document_menu("إرسال", "fa6-share-nodes", [])
        return self._send_button.menu()

    def _sync_send_button(self):
        self._send_button.setVisible(any(action.isVisible() for action in self._send_button.menu().actions()))

    def add_send_action(self, caption, callback, *, enabled=True):
        action = self._send_menu().addAction(caption)
        action.setEnabled(enabled)
        action.triggered.connect(lambda _checked=False: self._run_document_action(callback))
        action.changed.connect(self._sync_send_button)
        self._sync_send_button()
        return action

    def add_whatsapp_actions(self, entries):
        if len(entries) == 1:
            _label, callback, enabled = entries[0]
            return self.add_send_action("واتساب", callback, enabled=enabled)
        if entries:
            menu = self._send_menu().addMenu("واتساب")
            for label, callback, enabled in entries:
                action = menu.addAction(label)
                action.setEnabled(enabled)
                action.triggered.connect(lambda _checked=False, fn=callback: self._run_document_action(fn))
            self._sync_send_button()
            return menu.menuAction()
        return None

    def _run_document_action(self, callback):
        try:
            callback()
        except (PrintError, ValueError, LookupError, DatabaseFailure, WhatsAppError, OSError) as error:
            self.notice.show_message(str(error))

    def save_preview_images(self, filename, review=lambda: None):
        """Save the reviewed presentation, not the scaled on-screen pixmap."""
        review()
        pages, render = self.page_count, self._render_page

        def reviewed_presentation():
            if self.page_count != pages or self._render_page is not render:
                raise PrintError("تغير المستند المعروض؛ أعد اختيار التحميل")
            review()

        save_rendered_images(self, filename, pages, render, reviewed_presentation)

    def _show_page(self, index, *, image=None):
        if not 0 <= index < self.page_count:
            return
        self.page_index = index
        self._source = QPixmap.fromImage(self._render_page(index) if image is None else image)
        self.page_number.setText(f"{index + 1} / {self.page_count}")
        self.previous_btn.setEnabled(index > 0)
        self.next_btn.setEnabled(index + 1 < self.page_count)
        self._fit_page()
        self.preview_area.verticalScrollBar().setValue(0)

    def replace_pages(self, pages, render):
        image = render(0)
        if image.isNull():
            raise PrintError("تعذر تجهيز معاينة المستند")
        self._render_page, self.page_count = render, pages
        for control in (self.previous_btn, self.page_number, self.next_btn, self.navigation):
            control.setVisible(pages > 1)
        self._show_page(0, image=image)

    def _fit_page(self, *_args):
        if self._source.isNull():
            return
        zoomed = self.zoom_btn.isChecked()
        self.zoom_btn.setText("ملاءمة الصفحة" if zoomed else "تكبير")
        self._size_for_page()
        size = self.preview_area.viewport().size()
        width, height = max(1, size.width() - 2), max(1, size.height() - 2)
        fit_width = min(width, max(1, height * self._source.width() // self._source.height()))
        if zoomed:
            target = min(width, 560) if self._roll else width
        elif self._roll:
            # Fit short receipts; keep long ones legible rather than shrink to a strip.
            target = min(width, max(fit_width, min(self._source.width(), 320)))
        else:
            target = fit_width
        key = (self._source.cacheKey(), target)
        if key != self._fit_key:
            pix = self._source.scaledToWidth(target, Qt.TransformationMode.SmoothTransformation)
            self.page.setPixmap(pix)
            self.page.setFixedSize(pix.size())
            self._fit_key = key

    def eventFilter(self, watched, event):
        if hasattr(self, "_fit_timer") and (
                (watched is self.preview_area.viewport() and event.type() == QEvent.Type.Resize)
                or (watched is self.footer and event.type() == QEvent.Type.LayoutRequest)):
            self._fit_timer.start()
        return super().eventFilter(watched, event)

    def showEvent(self, event):
        super().showEvent(event)
        self._fit_timer.start()

def save_rendered_images(parent, filename, pages, render, review):
    review()
    suffix = ".png" if pages == 1 else ".zip"
    destination, _ = QFileDialog.getSaveFileName(
        parent, "حفظ صور المستند", filename + suffix,
        "PNG (*.png)" if suffix == ".png" else "صور PNG مرقمة (*.zip)")
    if not destination:
        return
    review()
    write_preview_images(pages, render, destination, review=review)
    parent.notice.show_message("تم حفظ جميع صفحات المستند", "success")


def save_rendered_pdf(parent, filename, writer, review):
    review()
    path, _ = QFileDialog.getSaveFileName(parent, "حفظ المستند", filename + ".pdf", "PDF (*.pdf)")
    if not path:
        return
    if Path(path).suffix.lower() != ".pdf":
        raise PrintError("اختر اسم ملف ينتهي بـ PDF")
    review()
    with temporary_pdf(filename, writer) as source:
        review()
        save_pdf_file(source, path)
    parent.notice.show_message("تم حفظ المستند", "success")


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



def write_preview_images(pages, render, destination, *, review=lambda: None):
    """Publish one PNG or one ZIP atomically; stage one full page at a time."""
    if pages < 1:
        raise PrintError("لا توجد صفحات للتصدير")
    suffix = ".png" if pages == 1 else ".zip"
    if Path(destination).suffix.lower() != suffix:
        raise PrintError("اختر امتداد الملف الصحيح: " + suffix)
    review()
    if pages == 1:
        image = render(0)
        if image.isNull():
            raise PrintError("تعذر تجهيز صورة المستند")
        review()
        write_document_image(image, destination)
        return
    with TemporaryDirectory(prefix="morv-document-images-") as folder:
        archive = Path(folder) / "pages.zip"
        page_file = Path(folder) / "page.png"
        digits = max(3, len(str(pages)))
        with ZipFile(archive, "w") as bundle:
            for index in range(pages):
                review()
                image = render(index)
                if image.isNull():
                    raise PrintError("تعذر تجهيز إحدى صفحات المستند")
                write_document_image(image, str(page_file))
                bundle.write(page_file, f"page-{index + 1:0{digits}d}.png")
                page_file.unlink()
                del image
        review()
        save_pdf_file(archive, destination)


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
    def __init__(self, parent, shop, doc: print_doc.Document, *, allow_export=False, review=None,
                 downloads=(), whatsapp=None, email=None):
        self.shop, self.doc = shop, doc
        self._review_document = review or (lambda: None)
        self.printed = False
        self.shape = shape_for(shop)
        super().__init__(parent, f"معاينة الطباعة · {doc.title} {doc.number}",
                         print_doc.preview_page_count(shop, doc, self.shape),
                         lambda index: print_doc.preview_image(shop, doc, self.shape, page_index=index),
                         roll=self.shape.roll, print_action=self._print)
        if allow_export:
            self.save_button = self.add_download_actions([
                ("PDF", self.save_pdf, True),
                ("صورة PNG" if self.page_count == 1 else "صور PNG (ZIP)",
                 lambda: self.save_preview_images(self.doc.number, self._review_document), True),
                *downloads,
            ])
        if whatsapp is not None:
            self.add_send_action("واتساب", whatsapp)
        if email is not None:
            self.add_send_action("البريد", email)

    def save_pdf(self):
        try:
            save_rendered_pdf(self, self.doc.number, lambda path: print_doc.write_pdf(
                self.shop, self.doc, path, self.shape.key), self._review_document)
        except (PrintError, WhatsAppError, ValueError, LookupError, DatabaseFailure, OSError) as error:
            self.notice.show_message(str(error))

    def _print(self) -> None:
        try:
            self._review_document()
            send(self.shop, self.doc)
        except (PrintError, ValueError, LookupError, DatabaseFailure, OSError) as e:
            self.notice.show_message(str(e))
            return
        self.printed = True
        self.accept()


class ReportPreview(_PagedPreview):
    def __init__(self, parent, table, shop, printed_at, operator="", *, allow_export=False,
                 review=None, filename="document", downloads=(), whatsapp=None, email=None,
                 allow_print=False):
        self.table, self.shop = table, shop
        self.printed_at, self.operator = printed_at, operator
        self.filename = filename
        self._review_document = review or (lambda: None)
        pages, render = self._report_spec(table, shop, printed_at, operator)
        super().__init__(parent, table.title, pages, render,
                         print_action=self._print if allow_print else None)
        if allow_export:
            self.add_download_actions([
                ("PDF", self.save_pdf, True),
                ("صورة PNG" if pages == 1 else "صور PNG (ZIP)",
                 lambda: self.save_preview_images(filename, self._review_document), True),
                *downloads,
            ])
        if whatsapp is not None:
            self.add_send_action("واتساب", whatsapp)
        if email is not None:
            self.add_send_action("البريد", email)

    def save_pdf(self):
        save_rendered_pdf(self, self.filename, lambda target: report_export.export_pdf(
            self.table, target, shop=self.shop, operator=self.operator,
            printed_at=self.printed_at), self._review_document)

    def _print(self):
        try:
            self._review_document()
            printer = printer_for(self.shop)
            report_export.to_printer(self.table, printer, shop=self.shop,
                                     printed_at=self.printed_at, operator=self.operator)
        except (PrintError, ValueError, LookupError, DatabaseFailure, OSError) as error:
            self.notice.show_message(str(error))
            return
        self.accept()

    @staticmethod
    def _report_spec(table, shop, printed_at, operator):
        pages = report_export.preview_page_count(table, shop=shop, printed_at=printed_at, operator=operator)
        return pages, lambda index: report_export.preview_image(
            table, shop=shop, printed_at=printed_at, operator=operator, page_index=index)

