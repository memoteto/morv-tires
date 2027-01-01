"""Purchases screen: invoice list and a full-page form matching the approved v1.0 design."""
import uuid
from dataclasses import replace
from datetime import date

from PySide6.QtCore import QSignalBlocker, Qt, Signal
from PySide6.QtGui import QKeySequence, QShortcut
from PySide6.QtWidgets import (
    QComboBox, QDialog, QFrame, QHBoxLayout,
    QLabel, QLineEdit, QPushButton,
    QSpinBox, QStackedWidget, QTabWidget, QVBoxLayout, QWidget,
)

from morv.core import item_kinds
from morv.core.guidance import UNEXPECTED_POST_FAILURE
from morv.ui.guidance_dialog import refuse
from morv.core import dot as dotmod
from morv.core.money import MoneyError, fmt, parse_money, percent_of
from morv.core.text import ltr
from morv.infra.logs import log
from morv.infra import (purchase_returns, purchase_view, purchasing, quantity_corrections, settings, suppliers,
                        treasury_view, users)
from morv.infra.purchase_payment import PurchaseFundingRequired, post_invoice_with_payment
from morv.infra.purchasing import FREIGHT_BASES, PurchaseError, PurchaseLine, PurchaseRequest
from morv.ui import guidance_dialog, icons
from morv.ui.funding_dialog import post_with_funding
from morv.ui.tokens import LAYOUT
from morv.ui.adaptive_layout import HeaderPlacement, InvoiceWorkspace
from morv.ui.invoice_lines import InvoiceLineTable, wrapping_line_label
from morv.ui.discount_input import amount_or_percent_row as _amount_or_percent_row
from morv.ui import draft_ui, item_quick_card, purchase_drafts
from morv.ui.item_search import ItemSearch, KIND_ICON
from morv.ui.party_search import (FoldableDetails, InvoiceCounters, PartyInfoStrip, PartySearch, PartyTabs,
                                  create_party_from_search, party_field)
from morv.ui.listpage import ListPage
from morv.ui.modal import ask
from morv.ui.notifications import notify, route_message
from morv.ui.qty_stepper import QtyStepper
from morv.ui.purchase_quantity_correction_dialog import (PurchaseQuantityCorrectionDialog,
                                                          PurchaseQuantityReversalDialog)
from morv.ui.purchase_return_dialogs import PurchaseReturnDialog, SupplierReturnsDialog
from morv.ui.purchase_vat import PurchaseVatDetails, VAT_MODES, invoice_vat_control
from morv.ui.widgets import (DateEdit, InvoiceFooter, InvoiceTotal, chip, confirm_discard_invoice, deferred_button, field, ICON_MUTED, inline_field, kv_row, ltr_edit, muted, muted_icon, Notice, primary_button, section_card)



class PurchasesPage(QWidget):
    currentChanged = Signal(int)

    def __init__(self, session, parent=None):
        super().__init__(parent)
        self.session = session
        self.list_page = PurchasesListPage(session, self)
        self.form_page = None
        self.invoice_stack = QStackedWidget(self)
        self.invoice_stack.currentChanged.connect(self.currentChanged.emit)
        self.invoice_stack.addWidget(self.list_page)
        self.tabs = QTabWidget(self)
        self.tabs.currentChanged.connect(self.currentChanged.emit)
        self.tabs.addTab(self.invoice_stack, muted_icon("purchases"), "فواتير الشراء")
        self.rfq_page = None
        self.requests_page = None
        self._lazy_tabs = {}
        if session.can("purchases.requests.view"):
            placeholder = QWidget()
            self._lazy_tabs[placeholder] = ("requests_page", "fa6-boxes-stacked", "طلبات الشراء")
            self.tabs.addTab(placeholder, muted_icon("fa6-boxes-stacked"), "طلبات الشراء")
        if session.can("purchases.rfq.view"):
            placeholder = QWidget()
            self._lazy_tabs[placeholder] = ("rfq_page", "fa6-truck", "عروض أسعار الموردين")
            self.tabs.addTab(placeholder, muted_icon("fa6-truck"), "عروض أسعار الموردين")
        self.tabs.currentChanged.connect(self._tab_changed)
        layout = QVBoxLayout(self)
        layout.setContentsMargins(0, 0, 0, 0)
        layout.addWidget(self.tabs)

    def _tab_changed(self, index):
        placeholder = self.tabs.widget(index)
        lazy = self._lazy_tabs.pop(placeholder, None)
        if lazy is None:
            return
        attr, icon, label = lazy
        if attr == "rfq_page":
            from morv.ui.rfq_page import RfqPage
            page = RfqPage(self.session)
        else:
            from morv.ui.purchase_requests_page import PurchaseRequestsPage
            page = PurchaseRequestsPage(self.session)
        setattr(self, attr, page)
        self.tabs.blockSignals(True)
        try:
            self.tabs.removeTab(index)
            self.tabs.insertTab(index, page, muted_icon(icon), label)
            self.tabs.setCurrentIndex(index)
        finally:
            self.tabs.blockSignals(False)
        placeholder.deleteLater()

    def refresh(self):
        page = self.list_page if self.tabs.currentIndex() == 0 else self.tabs.currentWidget()
        if page in (self.list_page, self.rfq_page, self.requests_page) and page is not None:
            page.refresh()

    def currentWidget(self):
        return self.invoice_stack.currentWidget() if self.tabs.currentIndex() == 0 else self.tabs.currentWidget()

    def setCurrentWidget(self, widget):
        self.tabs.setCurrentIndex(0)
        self.invoice_stack.setCurrentWidget(widget)

    def open_form(self) -> None:
        if not self.list_page.can_edit():
            return
        if self.form_page is not None:
            old = self.form_page
            if not confirm_discard_invoice(
                    old, dirty=old.has_draft(), busy=old._busy, suspend=old.drafts.suspender()):
                if not old._busy:
                    self.setCurrentWidget(old)
                return
            old.drafts.drop()
            self.invoice_stack.removeWidget(old)
            old.deleteLater()
        self.form_page = PurchaseForm(self.session, self)
        self.invoice_stack.addWidget(self.form_page)
        self.setCurrentWidget(self.form_page)

    def fresh_form(self, message: str = ""):
        """Replace the open form by a new empty one without asking; the caller has saved or finished the old."""
        old = self.form_page
        form = self.form_page = PurchaseForm(self.session, self)
        self.invoice_stack.addWidget(form)
        self.setCurrentWidget(form)
        if old is not None:
            old.drafts.stop()
            self.invoice_stack.removeWidget(old)
            old.deleteLater()
        if message:
            route_message(form.notice, message, "success")
        return form.drafts

    def back_to_list(self, keep_id: int | None = None) -> None:
        form = self.form_page
        posted = (
            form is not None and form.posted is not None
            and keep_id == form.posted.id
        )
        if form is not None and not posted:
            if not confirm_discard_invoice(
                    form, dirty=form.has_draft(), busy=form._busy, suspend=form.drafts.suspender()):
                return
            form.drafts.drop()
        self.setCurrentWidget(self.list_page)
        if form is not None and not posted:
            self.invoice_stack.removeWidget(form)
            self.form_page = None
            form.deleteLater()
        self.list_page.reload(keep_id=keep_id)


class PurchasesListPage(ListPage):
    cache_column_widths = True
    stretch_column = 2   # المورد: the free-text supplier name, not the fixed-format invoice number
    title = "المشتريات"
    add_label = "فاتورة شراء جديدة"
    search_placeholder = "رقم الفاتورة، المورد، أو رقم فاتورة المورد (F2)"
    columns = [
        ("الفاتورة", lambda r: ltr(r[1])),
        ("التاريخ", lambda r: ltr(r[4])),
        ("المورد", lambda r: r[2]),
        ("رقم فاتورة المورد", lambda r: ltr(r[3])),
        ("الإجمالي", lambda r: ltr(fmt(r[5]))),
        ("المرتجع", lambda r: ltr(fmt(r[7])) if r[7] else "—"),
    ]

    def __init__(self, session, stack=None):
        super().__init__(session)
        self.stack = stack

    def can_edit(self) -> bool:
        return self.session.can("purchases.post")

    def extra_actions(self) -> list:
        """A purchase return had no trace on this screen; it could only be found under its supplier."""
        self.returns_btn = None
        if not self.session.can("purchases.post"):
            return []
        self.returns_btn = QPushButton("مرتجعات الشراء")
        self.returns_btn.clicked.connect(self.open_returns)
        return [self.returns_btn]

    def open_returns(self) -> None:
        SupplierReturnsDialog(self.session, parent=self).exec()
        self.reload(keep_id=self.current_id)

    def can_view(self, con=None) -> bool:
        return self.session.can_see_cost(con)

    def fetch(self, con, query, filter_key, offset):
        if not self.can_view(con):
            return []
        return purchase_view.list_invoices(con, query, offset=offset)

    def total(self) -> str:
        if not self.can_view():
            return "لا تملك صلاحية الاطلاع على فواتير الشراء"
        return f"{purchase_view.count(self.session.con)} فاتورة شراء"

    def build_preview(self, row_id: int) -> None:
        inv = purchase_view.get_invoice(self.session.con, row_id)
        self.heading(f"فاتورة شراء {inv.number}", f"المورد: {inv.supplier_name}")
        self.summary_section("بيانات الفاتورة", "truck")
        details = [
            ("رقم فاتورة المورد", ltr(inv.supplier_invoice_no)),
            ("تاريخ الفاتورة", ltr(inv.invoice_date)),
            ("تاريخ الاستلام", ltr(inv.received_date)),
        ]
        if inv.notes:
            details.append(("ملاحظات", inv.notes))
        self.summary_details(details)
        metrics = [("إجمالي الفاتورة", ltr(fmt(inv.total)))]
        if inv.tax_total:
            metrics.append(("الضريبة", ltr(fmt(inv.tax_total))))
        if inv.invoice_discount:
            metrics.append(("خصم الفاتورة", ltr(fmt(inv.invoice_discount))))
        if inv.freight_amount:
            basis_label = {"qty": "كمية", "value": "قيمة", "manual": "يدوي"}[inv.freight_basis]
            metrics.append((f"نقل وتحميل (أساس {basis_label})", ltr(fmt(inv.freight_amount))))
        if inv.returned or inv.returned_book:
            metrics.append(("المرتجع", ltr(fmt(inv.returned_book))))
            if inv.settlement_difference:
                metrics.append(("فرق التسوية", ltr(fmt(inv.settlement_difference))))
            if inv.unallocated_difference:
                metrics.append(("فرق غير موزع (مرتجع متعدد الفواتير)", ltr(fmt(inv.unallocated_difference))))
            metrics.append(("الصافي", ltr(fmt(inv.total - inv.returned))))
        self.summary_metrics(metrics)
        self.summary_section("تفاصيل الأصناف", "tire")
        rows = []
        for ln in inv.lines:
            rows.append((f"{ln.line_no}. {ln.item_name}", ltr(str(ln.qty)), ltr(fmt(ln.unit_cost)),
                         ltr(fmt(ln.line_total)),
                         ltr(fmt(ln.net_total + (0 if inv.prices_tax_inclusive else ln.tax_amount))),
                         ltr(ln.dot) if ln.dot else ""))
            if ln.corrected_qty is not None:
                rows.append(("الكمية والتكلفة المخزنية بعد التصحيح", ltr(str(ln.corrected_qty)),
                             ltr(fmt(ln.corrected_unit_cost)), "", "", ""))
        self.summary_records(["الصنف", "الكمية", "تكلفة الوحدة", "الإجمالي قبل الخصم والشحن",
                              "الإجمالي" if inv.tax_total else "الصافي", "DOT"], rows)
        if inv.corrections:
            self.summary_section("تصحيحات الكمية", "alert")
            self.summary_table(
                ["المستند", "الصنف", "الكمية", "التاريخ", "الحالة"],
                [(ltr(c[1]), ltr(str(c[3])), ltr(f"{quantity_corrections.history_delta(c):+d}"), ltr(c[8]),
                  "عكس" if c[2] == "reversal" else ("معكوس" if c[10] else "فعّال")) for c in inv.corrections])
        specs = []
        if self.can_view():
            specs.append(("purchase.preview", "معاينة الفاتورة",
                          lambda: self.preview_invoice(row_id), "fa6-eye"))
        if self.session.can("purchases.post"):
            specs.append(("purchase.return.create", "إنشاء مرتجع شراء",
                          lambda: self.open_return(inv), "fa6-boxes-stacked"))
        if self.session.can_read("purchases.post") and purchase_returns.history(
                self.session.con, invoice_id=row_id):
            specs.append(("purchase.return.history", "مرتجعات الفاتورة",
                          lambda: self.preview_returns(row_id), "fa6-clock"))
        if self._can_correct_quantity():
            kinds = quantity_corrections.purchase_line_kinds(self.session.con, row_id)
            if any(kinds.get(ln.purchase_line_id) in quantity_corrections.SUPPORTED_KINDS for ln in inv.lines):
                specs.append(("purchase.qty_correction.create", "تصحيح كمية شراء",
                              lambda: self._correct_quantity(row_id), "fa6-pen"))
            if any(c[2] == "correction" and not c[10] for c in inv.corrections):
                specs.append(("purchase.qty_correction.reverse", "عكس تصحيح الكمية",
                              lambda: self._reverse_quantity_correction(row_id), "fa6-clock-rotate-left"))
        self.record_feature_actions(specs, compact=True, spaced_icons=True)

    def _can_correct_quantity(self) -> bool:
        con = self.session.con
        return (self.session.can("purchases.correct_quantity") and users.is_active_manager(con, self.session.user)
                and quantity_corrections.available(con))

    def _correct_quantity(self, invoice_id: int) -> None:
        dlg = PurchaseQuantityCorrectionDialog(self.session, purchase_view.get_invoice(self.session.con, invoice_id),
                                               self)
        if dlg.exec():
            notify(self, "تم ترحيل تصحيح كمية الشراء")
        self.build_preview(invoice_id)

    def _reverse_quantity_correction(self, invoice_id: int) -> None:
        dlg = PurchaseQuantityReversalDialog(self.session, purchase_view.get_invoice(self.session.con, invoice_id),
                                            self)
        if dlg.exec():
            notify(self, "تم عكس تصحيح كمية الشراء")
        self.build_preview(invoice_id)

    def preview_returns(self, invoice_id):
        if not self.session.can_read("purchases.post"):
            return
        dialog = SupplierReturnsDialog(self.session, parent=self, invoice_id=invoice_id)
        try:
            dialog.exec()
        finally:
            dialog.deleteLater()
        self.reload(keep_id=invoice_id)

    def preview_invoice(self, invoice_id):
        from datetime import datetime
        from morv.infra import shop
        from morv.infra.db.connection import DatabaseFailure, read_snapshot
        from morv.ui import print_doc, printing
        from morv.ui.widgets import info

        def load():
            with read_snapshot(self.session.con):
                if not self.can_view():
                    raise ValueError("لا تملك صلاحية الاطلاع على فواتير الشراء")
                _, _, table = purchase_view.invoice_document(self.session.con, invoice_id, include_returns=True)
                return table, print_doc.a4_identity(shop.load(self.session.con))

        try:
            table, identity = load()

            def review():
                if load() != (table, identity):
                    raise ValueError("تغير المستند أو بيانات المحل؛ أعد فتح المعاينة")

            dialog = printing.ReportPreview(self, table, identity,
                datetime.now().strftime("%Y-%m-%d %H:%M"), self.session.user.display_name, review=review)
        except (ValueError, LookupError, DatabaseFailure, printing.PrintError) as error:
            info(self, "معاينة الفاتورة", str(error), error=True)
            return
        from morv.infra.email_documents import Ref

        ref = Ref("purchase_invoice", invoice_id)
        printing.add_reviewed_sharing(dialog, self.session, review, email_ref=ref)
        try:
            dialog.exec()
        finally:
            dialog.deleteLater()

    def open_return(self, inv) -> None:
        if self.session.readonly:
            return
        dlg = PurchaseReturnDialog(self.session, inv.supplier_id, inv.supplier_name, self, invoice_id=inv.id)
        if dlg.exec() == QDialog.DialogCode.Accepted:
            self.reload(keep_id=inv.id)
            notify(self, "تم تسجيل مرتجع المشتريات بنجاح")

    def open_dialog(self, row_id):
        if row_id is not None:
            self.show_preview_id(row_id)
            return
        if not self.can_edit() or self.stack is None:
            return
        self.stack.open_form()


# ---------------------------------------------------------------------------
# Supplier search popup (live search, shown below the supplier field)
# ---------------------------------------------------------------------------

def _resolve_amount_or_percent(edit: QLineEdit, unit_btn: QPushButton, base: int) -> int | None:
    """None means the field could not be parsed; caller decides how to surface that."""
    text = edit.text().strip()
    if not text:
        return 0
    try:
        return percent_of(base, text) if unit_btn.isChecked() else parse_money(text)
    except MoneyError:
        return None


# ---------------------------------------------------------------------------
# Full-page purchase form
# ---------------------------------------------------------------------------

NO_SUPPLIERS_NOTICE = "لا يوجد موردون نشطون؛ أضف مورّدًا من شاشة الموردين أولًا."


class PurchaseForm(QWidget):
    def __init__(self, session, stack, parent=None):
        super().__init__(parent)
        self.session = session
        self.stack = stack
        self.posted = None
        self._busy = False
        self._request_key = uuid.uuid4().hex
        self._supplier_id: int | None = None
        self._supplier_name: str = ""
        self._supplier_mobile: str = ""
        self._vat_enabled = settings.get(session.con, "tax.enabled", "0") == "1"
        self._vat_mode = "unknown"
        self._vat_freight = False
        self._vat_deductible: bool | None = None
        self._vat_details = None
        self.drafts = draft_ui.DraftFlow(self, "purchase", purchase_drafts.hooks(self))

        root = QVBoxLayout(self)
        root.setContentsMargins(20, 14, 20, 14)
        root.setSpacing(12)

        self.notice = Notice()
        header = self._header()
        root.addWidget(header)
        self.header_placement = HeaderPlacement(header, root)

        # Shared adaptive invoice columns
        primary = QWidget()
        main_col = QVBoxLayout(primary)
        main_col.setContentsMargins(0, 0, 0, 0)
        main_col.setSpacing(LAYOUT["compact_card_gap"])

        # ---- Card 1: Supplier & invoice header ----
        box, body, head = section_card(None, "suppliers", compact=True)

        self.sup_search = PartySearch(
            self, label="المورد",
            lookup=lambda q, limit: suppliers.search(self.session.con, q, limit=limit),
            pick=lambda row: self._pick_supplier(*row[:3]),
            new=self._open_new_supplier_dialog,
            can_new=lambda: self.session.can("suppliers.manage"),
        )

        self._received_date = date.today().isoformat()
        entry_no_preview = purchasing.next_number_preview(self.session.con)
        self.entry_no = chip(entry_no_preview)
        self.entry_no.setToolTip("رقم الإدخال")
        self.recv_date = chip(ltr(self._received_date))
        self.recv_date.setToolTip("تاريخ الاستلام")
        self.inv_no = ltr_edit("كما في فاتورته")
        self.inv_date = DateEdit()
        self.inv_date.setText(date.today().isoformat())
        self.notes = QLineEdit()
        self.notes.setPlaceholderText("اختياري")

        self.extra_box = FoldableDetails(
            [("رقم فاتورة المورد", self.inv_no), ("تاريخ فاتورة المورد", self.inv_date),
             ("ملاحظة", self.notes)],
            "تفاصيل الفاتورة والملاحظة", self._extra_summary_text, stretches=(2, 2, 3))
        self.extra_toggle = self.extra_box.toggle
        self.extra_summary = self.extra_box.summary
        self.party_tabs = PartyTabs(head, "المورد والفاتورة", party_field(self.sup_search, inline=True), self.extra_box)
        head.addWidget(self.entry_no)
        head.addWidget(self.recv_date)
        self.counters = InvoiceCounters()
        self.party_info = PartyInfoStrip(self.counters)
        self.party_info.set_info("اختر المورد")
        body.addWidget(self.party_tabs)
        body.addWidget(self.party_info)
        main_col.addWidget(box)

        # ---- Card 2: Invoice lines ----
        # Item search takes the place of a title; picking a result adds it straight to the lines below
        ibox, ibody, ihead_w = section_card(None, None, compact=True)
        ihead_w.setSpacing(8)
        self.item_search = ItemSearch(self, lambda: item_kinds.STOCKED)
        self._item_popup = self.item_search.popup
        self._do_item_search = self.item_search.search
        self.quick_card = item_quick_card.install(self, self.item_search, lambda: self._rows)

        new_item_btn = QPushButton("صنف جديد")
        new_item_btn.clicked.connect(self.item_search.new_item)
        ihead_w.addWidget(self.item_search, 1)
        ihead_w.addWidget(new_item_btn)

        self._rows: list[dict] = []
        self._line_table = InvoiceLineTable(
            ("#", "الصنف", "الكمية", "تكلفة الوحدة", "DOT", "الخصم", "الشحن", "الإجمالي", ""),
            purchase=True)
        self._rows_container = self._line_table.rows
        ibody.addWidget(self._line_table, 1)

        self._empty_lbl = muted("ابحث عن صنف أو امسح الباركود أو أضف صنفًا جديدًا.")
        self._rows_container.addWidget(self._empty_lbl)
        # Trailing stretch absorbs leftover height so rows stay pinned at the
        # top of the card instead of stretching/centering when there are few.
        self._rows_container.addStretch(1)

        main_col.addWidget(ibox, 1)

        # ---- sumCol: summary card ----
        summary = QWidget()
        sum_col = QVBoxLayout(summary)
        sum_col.setContentsMargins(0, 0, 0, 0)
        sum_col.setSpacing(14)

        sbox, sbody, shead = section_card("ملخص فاتورة الشراء", "purchases", compact=True)
        self.vat_mode = invoice_vat_control()
        shead.addWidget(self.vat_mode)
        self.vat_mode.setVisible(self._vat_enabled)
        self.vat_mode.setEnabled(False)
        self.vat_mode.currentIndexChanged.connect(self._change_vat_mode)
        self.vat_details_btn = self.extra_box.add_detail_action("استثناءات الضريبة", self._edit_vat_details)
        self.extra_toggle.toggled.connect(self._cancel_hidden_vat_details)
        self.vat_status_note = muted("")
        self.vat_status_note.setWordWrap(True)
        sbody.setSpacing(LAYOUT["invoice_summary_spacing"])
        row_pad = LAYOUT["invoice_summary_row_pad"]

        self._sub_lbl = QLabel(ltr(fmt(0)))
        self._sub_lbl.setObjectName("cardTitle")
        self.sub_row = kv_row("إجمالي الأصناف", self._sub_lbl, pad=row_pad)
        sbody.addWidget(self.sub_row)
        self.sub_row.setVisible(False)

        # The tax amount remains read-only.
        self.tax = QLabel(ltr(fmt(0)))
        self.tax.setObjectName("cardTitle")
        self.tax.setEnabled(self._vat_enabled)
        self.tax_row = kv_row("الضريبة", self.tax, pad=row_pad)
        sbody.addWidget(self.tax_row)
        self.tax_row.setVisible(self._vat_enabled)

        # Invoice discount: amount-or-percent, same pattern as the per-line discount.
        disc_field, self.disc_edit, self.disc_unit_btn = _amount_or_percent_row()
        sbody.addWidget(inline_field("الخصم", disc_field))

        # Shipping amount + allocation basis (qty/value/manual, per P01).
        self.ship = ltr_edit("0.00")
        sbody.addWidget(inline_field("نقل وتحميل", self.ship))
        basis_labels = {"qty": "بالكمية", "value": "بالقيمة", "manual": "توزيع يدوي"}
        self.freight_basis = QComboBox()
        for basis in FREIGHT_BASES:
            self.freight_basis.addItem(basis_labels[basis], basis)
        self.freight_basis_field = field("توزيع الشحن", self.freight_basis)
        self.freight_basis_field.hide()
        sbody.addWidget(self.freight_basis_field)

        self.summary_footer = InvoiceFooter(pair_actions=True)
        self.summary_footer.set_notice(self.notice)      # warnings dock under the approval button
        footer = self.summary_footer.layout()
        self._preview_payable: int | None = None
        self.total_box = InvoiceTotal("إجمالي الفاتورة", self._fill_exact_payment, compact=True)
        self.total_box.setAccessibleName("تعبئة المدفوع الآن بإجمالي الفاتورة")
        self.total_box.setToolTip("اضغط لتعبئة المدفوع الآن بكامل إجمالي الفاتورة")
        self.total_box.setEnabled(False)
        self._total_lbl = self.total_box.value
        footer.addWidget(self.total_box)

        # Payment row
        self.paid = ltr_edit("0.00")
        self.pay_method = QComboBox()
        # Keeps the approved summary column width regardless of the account names.
        self.pay_method.setMinimumWidth(LAYOUT["invoice_payment_combo_min"])
        names = treasury_view.account_names(session.con, treasury_view.ACCOUNTS)
        for code in treasury_view.ACCOUNTS:
            self.pay_method.addItem(names.get(code, code), code)
        if not session.can("treasury.manage"):
            for locked in (self.paid, self.pay_method):
                locked.setEnabled(False)
                locked.setToolTip("الدفع عند الشراء يتطلب صلاحية الخزينة")
        sbody.addWidget(inline_field("مدفوع الآن", self.paid))
        sbody.addWidget(inline_field("طريقة الدفع", self.pay_method))

        self._rem_lbl = QLabel()
        self._rem_lbl.setObjectName("fieldLabel")
        sbody.addWidget(self._rem_lbl)
        sbody.addWidget(self.vat_status_note)

        # Main action
        self.post_btn = primary_button("اعتماد الاستلام وتحديث المخزون ⌨ F9")
        self.post_btn.clicked.connect(self.post)
        QShortcut(QKeySequence("F2"), self,
                  activated=self.item_search.setFocus)
        QShortcut(QKeySequence("F9"), self, activated=self.post)
        self.summary_footer.add_action(self.post_btn)

        # Deferred actions
        self.summary_footer.add_action(deferred_button("طباعة إذن الاستلام"))

        sbody.addStretch(1)

        self.vat_details_host = QVBoxLayout()
        main_col.insertLayout(1, self.vat_details_host)
        sum_col.addWidget(sbox)
        self.invoice_layout = InvoiceWorkspace(
            primary, summary, self.summary_footer, spacing=14, line_table=self._line_table)
        root.addWidget(self.invoice_layout, 1)

        self.disc_edit.textChanged.connect(self._on_row_changed)
        self.paid.textChanged.connect(self._on_row_changed)
        self.disc_unit_btn.toggled.connect(self._on_row_changed)
        self.ship.textChanged.connect(self._on_freight_basis_changed)
        self.freight_basis.currentIndexChanged.connect(self._on_freight_basis_changed)
        self._on_freight_basis_changed()
        if not suppliers.count(session.con):
            self.notice.show_message(NO_SUPPLIERS_NOTICE, "warn")
        self.drafts.refresh_badge()

    # ---------- Header ----------
    def _header(self) -> QFrame:
        w = QFrame()
        h = QHBoxLayout(w)
        h.setContentsMargins(0, 0, 0, 0)
        h.setSpacing(10)
        title = QLabel("فاتورة شراء / استلام بضاعة")
        title.setObjectName("pageTitle")
        h.addWidget(title)
        subtitle = QLabel("المخزن الرئيسي")
        subtitle.setObjectName("muted")
        h.addWidget(subtitle)
        draft_badge = QLabel("مسودة")
        draft_badge.setObjectName("pillWarn")
        h.addWidget(draft_badge)
        h.addStretch(1)
        h.addWidget(deferred_button("إرفاق صورة فاتورة المورد"))
        self.drafts.add_header_actions(h)
        back = QPushButton("رجوع للقائمة")
        back.clicked.connect(lambda: self.stack.back_to_list())
        h.addWidget(back)
        return w

    # ---------- Builder helpers ----------
    def _pick_supplier(self, sup_id: int, name: str, mobile: str) -> None:
        changed = self._supplier_id != sup_id
        if self._vat_enabled and changed:
            has_exceptions = self._vat_details is not None or self._has_applied_vat_overrides()
            if has_exceptions and not ask(
                self, "تغيير المورد", "سيُلغى تخصيص ضريبة هذه الفاتورة عند تغيير المورد. هل تريد المتابعة؟",
            ):
                self.sup_search.commit_text(self._supplier_name)
                return
            supplier = suppliers.get(self.session.con, sup_id)
            self._close_vat_details()
            self._set_vat_mode(supplier.vat_mode)
            self._vat_deductible = supplier.vat_deductible if supplier.vat_status == "registered" else None
            self._reset_vat_overrides()
        self._supplier_id = sup_id
        self._supplier_name = name
        self._supplier_mobile = mobile
        self.sup_search.commit_text(name)
        self.party_info.set_info("مورد مسجّل", registered=True, mobile=mobile)
        if self.notice.text() == NO_SUPPLIERS_NOTICE:
            self.notice.show_message("")
        if self._vat_enabled:
            if changed:
                self._refresh_vat_costs()
            self.extra_box.refresh()
            self._on_row_changed()

    def _extra_summary_text(self):
        parts = []
        if self.inv_no.text().strip():
            parts.append(f"رقم {ltr(self.inv_no.text().strip())}")
        if self.inv_date.text() != self._received_date:
            parts.append(ltr(self.inv_date.text()))
        if self.notes.text().strip():
            parts.append("ملاحظة")
        if self._vat_enabled:
            parts.append(VAT_MODES[self._vat_mode])
        return " · ".join(parts)

    def restamp_received(self) -> None:
        """Receive on the day the form is used again: a form left open overnight must not keep yesterday."""
        self._received_date = date.today().isoformat()
        self.recv_date.setText(ltr(self._received_date))
        self.recv_date.setToolTip("تاريخ الاستلام")

    def _last_cost_for_mode(self, item_id):
        if not self._vat_enabled:
            return purchasing.last_cost(self.session.con, item_id)
        if self._vat_mode == "unknown":
            return None
        return purchasing.last_cost(self.session.con, item_id,
                                    prices_tax_inclusive=self._vat_mode == "inclusive")

    def _refresh_vat_costs(self):
        for row in self._rows:
            row["last_cost"] = self._last_cost_for_mode(row["item_id"])

    def _default_vat_rate(self):
        try:
            rate = int(settings.get(self.session.con, "tax.rate", ""))
            return rate if rate >= 0 else None
        except ValueError:
            return None

    def _set_vat_mode(self, mode):
        self._vat_mode = mode
        with QSignalBlocker(self.vat_mode):
            self.vat_mode.setCurrentIndex(self.vat_mode.findData(mode))

    def _change_vat_mode(self, *_args):
        if self._vat_details is not None:
            self._set_vat_mode(self._vat_mode)
            self._vat_details.notice.show_message("اعتمد استثناءات الضريبة أو ألغها قبل تغيير المعاملة.", "warn")
            self._vat_details.apply_btn.setFocus()
            return
        mode = self.vat_mode.currentData()
        if mode not in ("inclusive", "exclusive") and self._has_applied_vat_overrides():
            self._set_vat_mode(self._vat_mode)
            if not ask(
                self, "تغيير معاملة الضريبة",
                "سيُلغى تخصيص ضريبة هذه الفاتورة عند تغيير المعاملة. هل تريد المتابعة؟",
            ):
                return
        self._set_vat_mode(mode)
        if mode not in ("inclusive", "exclusive"):
            self._reset_vat_overrides()
        self._refresh_vat_costs()
        self.extra_box.refresh()
        self._on_row_changed()

    def _has_applied_vat_overrides(self):
        return self._vat_freight or any("vat_override" in row for row in self._rows)

    def _reset_vat_overrides(self):
        self._vat_freight = False
        for row in self._rows:
            row.pop("vat_override", None)

    def _line_vat(self, row):
        override = row.get("vat_override")
        rate, eligible = override if override is not None else (self._default_vat_rate(), self._vat_deductible)
        return rate, False if rate == 0 else eligible

    def _edit_vat_details(self):
        if self._vat_details is not None:
            self._vat_details.focus_first()
            return
        if not self._vat_enabled or self._vat_mode not in ("inclusive", "exclusive"):
            return
        panel = PurchaseVatDetails(self._line_vat, self._vat_freight, self._vat_deductible,
                                   self._apply_vat_details, self._close_vat_details, self)
        self._vat_details = panel
        self.vat_details_host.addWidget(panel)
        panel.sync_rows(self._rows)
        panel.freight.setVisible(self._has_positive_freight())
        panel.show()
        panel.focus_first()

    def _cancel_hidden_vat_details(self, checked):
        if not checked:
            self._close_vat_details()

    def _close_vat_details(self):
        panel, self._vat_details = self._vat_details, None
        if panel is not None:
            focus = panel.focusWidget()
            had_focus = focus is not None and focus.hasFocus()
            self.vat_details_host.removeWidget(panel)
            panel.hide()
            panel.deleteLater()
            if had_focus:
                target = self.vat_details_btn if self.vat_details_btn.isVisible() else self.vat_mode
                target.setFocus()

    def _apply_vat_details(self):
        panel = self._vat_details
        if panel is None:
            return
        try:
            freight, edits = panel.values()
        except ValueError as error:
            panel.notice.show_message(str(error), "warn")
            return
        self._vat_freight = freight and self._has_positive_freight()
        for row, value in edits:
            row["vat_override"] = value
        self._close_vat_details()
        self._on_row_changed()

    def _sync_vat_controls(self):
        available = self._vat_enabled and self._supplier_id is not None
        taxable = available and self._vat_mode in ("inclusive", "exclusive")
        self.vat_mode.setEnabled(available)
        self.vat_details_btn.setVisible(taxable)
        note = ""
        if taxable and any(rate is None or (rate and eligible is None)
                           for rate, eligible in (self._line_vat(row) for row in self._rows)):
            note = "أكمل إعدادات الضريبة أو افتح «استثناءات الضريبة»."
        elif taxable and self._has_applied_vat_overrides():
            note = "استثناءات ضريبية مطبّقة"
        self.vat_status_note.setText(note)
        self.vat_status_note.setVisible(bool(note))

    def _vat_lines(self, lines, *, preview=False):
        if not self._vat_enabled:
            return lines
        if self._supplier_id is None or self.sup_search.pending:
            raise PurchaseError("اختر المورد أولًا.")
        if self._vat_mode == "unknown":
            raise PurchaseError("حدد حالة ضريبة المورد من بياناته أو تفاصيل الفاتورة.")
        if self._vat_mode == "none":
            return [replace(line, input_tax_rate=0, input_tax_deductible=False) for line in lines]
        result = []
        for i, (row, line) in enumerate(zip(self._rows, lines, strict=True), 1):
            rate, eligible = self._line_vat(row)
            if rate is None:
                raise PurchaseError("نسبة الضريبة غير محددة في الإعدادات أو تفاصيل الفاتورة.")
            if eligible is None and not preview:
                raise PurchaseError(f"الصنف {i}: حدد قابلية خصم الضريبة في ملف المورد أو استثناءات الفاتورة.")
            # Preview of supplier payable is independent of deduction eligibility.
            # Do not post or display book cost using this provisional choice.
            result.append(replace(line, input_tax_rate=rate, input_tax_deductible=bool(eligible)))
        return result

    def _vat_kwargs(self):
        return dict(prices_tax_inclusive=self._vat_enabled and self._vat_mode == "inclusive",
                    freight_taxable=self._vat_enabled and self._vat_mode in ("inclusive", "exclusive")
                    and self._has_positive_freight() and self._vat_freight)

    def _open_new_supplier_dialog(self, query=None) -> None:
        self.sup_search.close_results()
        q = self.sup_search.text().strip() if query is None else query
        row = create_party_from_search(self.session, q, self, kind="supplier")
        if row is not None:
            self._pick_supplier(*row)

    # ---------- Item search ----------
    # ---------- Lines: one self-contained row per item, added on pick ----------
    def _add_row(self, item_id: int, kind: str, name: str) -> None:
        row_w = QWidget()
        h = self._line_table.purchase_row_layout(row_w)

        num_lbl = muted("")
        num_lbl.setWordWrap(False)
        h.addWidget(num_lbl, 0, Qt.AlignmentFlag.AlignTop)

        item_w = QWidget()
        iw = QHBoxLayout(item_w)
        iw.setContentsMargins(0, 0, 0, 0)
        iw.setSpacing(6)
        ic = QLabel()
        ic.setPixmap(icons.icon(KIND_ICON.get(kind, "inventory"), ICON_MUTED, 16).pixmap(16, 16))
        name_lbl = wrapping_line_label(name)
        iw.addWidget(ic)
        iw.addWidget(name_lbl, 1)
        h.addWidget(item_w, 1, Qt.AlignmentFlag.AlignTop)

        qty_spin = QSpinBox()
        qty_spin.setRange(1, 100000)
        qty_spin.setValue(1)
        qty_spin.setButtonSymbols(QSpinBox.ButtonSymbols.NoButtons)
        qty_spin.setAlignment(Qt.AlignmentFlag.AlignCenter)
        qty_w = QtyStepper(qty_spin, qty_spin.stepBy)
        h.addWidget(qty_w, 1, Qt.AlignmentFlag.AlignTop)

        # Cost + an inline note comparing it against the item's last purchase cost
        cost_w = QWidget()
        cw = QVBoxLayout(cost_w)
        cw.setContentsMargins(0, 0, 0, 0)
        cw.setSpacing(2)
        cost_edit = ltr_edit("0.00")
        cost_note = wrapping_line_label()
        # Hidden (not just empty) so the cell is single-line height like its
        # row-mates; it only grows the row when there is a note to show,
        # instead of always reserving a second line that pushed cost_edit
        # up and out of vertical alignment with the rest of the row.
        cost_note.hide()
        cw.addWidget(cost_edit)
        cw.addWidget(cost_note)
        h.addWidget(cost_w, 1, Qt.AlignmentFlag.AlignTop)

        dot_edit = ltr_edit("WWYY")
        if not item_kinds.BY_KEY[kind].needs_dot:
            policy = dot_edit.sizePolicy()
            policy.setRetainSizeWhenHidden(True)
            dot_edit.setSizePolicy(policy)
            dot_edit.hide()
        h.addWidget(dot_edit, 1, Qt.AlignmentFlag.AlignTop)

        disc_row, disc_edit, disc_unit_btn = _amount_or_percent_row(percent_only=True)
        h.addWidget(disc_row, 0, Qt.AlignmentFlag.AlignTop)

        # Keep manual input separate from the calculated share to preserve the draft when switching basis.
        freight_row = QWidget()
        freight_layout = QHBoxLayout(freight_row)
        freight_layout.setContentsMargins(0, 0, 0, 0)
        freight_layout.setSpacing(0)
        freight_edit = ltr_edit("0.00")
        freight_value = QLabel("—")
        freight_value.setAlignment(Qt.AlignmentFlag.AlignCenter)
        freight_layout.addWidget(freight_edit)
        freight_layout.addWidget(freight_value)
        manual = self._freight_basis() == "manual"
        freight_edit.setVisible(manual)
        freight_value.setVisible(not manual)
        h.addWidget(freight_row, 0, Qt.AlignmentFlag.AlignTop)

        total_lbl = QLabel(ltr(fmt(0)))
        total_lbl.setAlignment(Qt.AlignmentFlag.AlignRight | Qt.AlignmentFlag.AlignAbsolute
                               | Qt.AlignmentFlag.AlignVCenter)
        h.addWidget(total_lbl, 1, Qt.AlignmentFlag.AlignTop)

        del_btn = QPushButton()
        del_btn.setFlat(True)
        del_btn.setIcon(icons.icon("trash", ICON_MUTED, 16))
        del_btn.setFixedSize(30, 30)
        del_btn.setToolTip("حذف الصنف")
        h.addWidget(del_btn, 0, Qt.AlignmentFlag.AlignTop)
        self._line_table.register_purchase_row(row_w)

        row = {"widget": row_w, "item_id": item_id, "kind": kind, "name": name,
              "last_cost": self._last_cost_for_mode(item_id),
              "num_lbl": num_lbl, "qty_spin": qty_spin, "cost_edit": cost_edit,
              "disc_edit": disc_edit, "disc_unit_btn": disc_unit_btn,
              "freight_row": freight_row, "freight_edit": freight_edit, "freight_value": freight_value,
              "cost_note": cost_note, "dot_edit": dot_edit, "total_lbl": total_lbl,
              "name_lbl": name_lbl}
        qty_spin.valueChanged.connect(self._on_row_changed)
        cost_edit.textChanged.connect(self._on_row_changed)
        disc_edit.textChanged.connect(self._on_row_changed)
        disc_unit_btn.toggled.connect(self._on_row_changed)
        freight_edit.textChanged.connect(self._on_row_changed)
        del_btn.clicked.connect(lambda _=False, rw=row: self._remove_row(rw))

        self._rows.append(row)
        self._empty_lbl.hide()
        # Insert before the trailing stretch (always the layout's last item)
        # so rows stay stacked at the top instead of it.
        self._rows_container.insertWidget(self._rows_container.count() - 1, row_w)
        self._renumber()
        self._on_row_changed()

    def _remove_row(self, row: dict) -> None:
        self._rows.remove(row)
        self._rows_container.removeWidget(row["widget"])
        row["widget"].deleteLater()
        if not self._rows:
            self._empty_lbl.show()
        self._renumber()
        self._on_row_changed()

    def _renumber(self) -> None:
        for i, row in enumerate(self._rows, start=1):
            row["num_lbl"].setText(str(i))
        if self._vat_details is not None:
            self._vat_details.sync_rows(self._rows)

    def _on_freight_basis_changed(self) -> None:
        visible = self._has_positive_freight()
        self.freight_basis_field.setVisible(visible)
        self._line_table.set_purchase_freight_visible(visible)
        if self._vat_details is not None:
            self._vat_details.freight.setVisible(visible)
        manual = self._freight_basis() == "manual"
        for row in self._rows:
            row["freight_edit"].setVisible(manual)
            row["freight_value"].setVisible(not manual)
        self._on_row_changed()

    def _on_row_changed(self) -> None:
        for row in self._rows:
            try:
                cost = parse_money(row["cost_edit"].text())
            except MoneyError:
                cost = 0
            self._update_cost_note(row, cost)
        self.counters.set_counts(len(self._rows), sum(row["qty_spin"].value() for row in self._rows))
        self._sync_vat_controls()
        self._refresh_summary()

    def _draft_lines(self) -> list[PurchaseLine] | None:
        """Best-effort PurchaseLines from the current row widgets, for the live preview only.

        DOT is not needed to calculate cost. Invalid money/quantity fields make the
        preview unavailable rather than showing a misleading gross amount.
        """
        lines = []
        for row in self._rows:
            try:
                cost = parse_money(row["cost_edit"].text())
            except MoneyError:
                return None
            qty = row["qty_spin"].value()
            disc = _resolve_amount_or_percent(row["disc_edit"], row["disc_unit_btn"], qty * cost)
            if cost <= 0 or disc is None or not 0 <= disc <= qty * cost:
                return None
            freight_share = None
            if self._freight_basis() == "manual":
                try:
                    freight_share = parse_money(row["freight_edit"].text().strip() or "0")
                except MoneyError:
                    return None
                if freight_share < 0:
                    return None
            lines.append(PurchaseLine(row["item_id"], qty, cost, None,
                                       line_discount=disc, freight_share=freight_share))
        return lines

    @staticmethod
    def _update_cost_note(row: dict, cost: int) -> None:
        last = row["last_cost"]
        note = row["cost_note"]
        if not last or cost <= 0:
            note.setText("")
            note.hide()
            return
        pct = (cost - last) / last * 100
        if cost > last:
            note.setText(f"أعلى من آخر شراء +{pct:.1f}%")
            note.setObjectName("costUp")
            note.show()
        elif cost < last:
            note.setText(f"أقل من آخر شراء {abs(pct):.1f}%")
            note.setObjectName("costDown")
            note.show()
        else:
            note.setText("")
            note.hide()
        note.style().unpolish(note)
        note.style().polish(note)

    def _sub_total(self) -> int:
        total = 0
        for row in self._rows:
            try:
                cost = parse_money(row["cost_edit"].text())
            except MoneyError:
                cost = 0
            total += row["qty_spin"].value() * cost
        return total

    def _has_positive_freight(self) -> bool:
        try:
            return parse_money(self.ship.text().strip() or "0") > 0
        except MoneyError:
            return False

    def _freight_basis(self) -> str:
        # Zero freight must never use hidden manual shares. Keep the selected
        # basis and draft shares available if the user enters a positive amount again.
        if not self._has_positive_freight():
            return "qty"
        return self.freight_basis.currentData() or "qty"

    def _validate_lines(self) -> tuple[list[PurchaseLine] | None, str | None]:
        """Parse and validate every row. Returns (lines, None) or (None, error)."""
        if not self._rows:
            return None, "أضف صنفًا واحدًا على الأقل قبل الترحيل."
        manual = self._freight_basis() == "manual"
        lines = []
        for i, row in enumerate(self._rows, start=1):
            try:
                cost = parse_money(row["cost_edit"].text())
            except MoneyError as e:
                return None, f"الصنف {i} ({row['name']}): تكلفة الوحدة: {e}"
            if cost <= 0:
                return None, f"الصنف {i} ({row['name']}): تكلفة الوحدة يجب أن تكون أكبر من صفر."
            qty = row["qty_spin"].value()
            dot_text = row["dot_edit"].text().strip()
            dot = None
            if dot_text:
                try:
                    dot = dotmod.parse_dot(dot_text)
                except dotmod.DotError as e:
                    return None, f"الصنف {i} ({row['name']}): {e}"
            elif item_kinds.BY_KEY[row["kind"]].needs_dot:
                return None, f"رمز DOT إلزامي للإطار «{row['name']}»."
            disc = _resolve_amount_or_percent(row["disc_edit"], row["disc_unit_btn"], qty * cost)
            if disc is None:
                return None, f"الصنف {i} ({row['name']}): خصم الصنف: قيمة غير صحيحة."
            freight_share = None
            if manual:
                try:
                    freight_share = parse_money(row["freight_edit"].text().strip() or "0")
                except MoneyError:
                    return None, f"الصنف {i} ({row['name']}): نصيب الشحن: قيمة غير صحيحة."
                if freight_share < 0:
                    return None, f"الصنف {i} ({row['name']}): نصيب الشحن لا يمكن أن يكون سالبًا."
            lines.append(PurchaseLine(row["item_id"], qty, cost, dot,
                                       line_discount=disc, freight_share=freight_share))
        return lines, None

    def _refresh_summary(self) -> None:
        sub = self._sub_total()
        self._sub_lbl.setText(ltr(fmt(sub)))
        allocations = None
        tax_calcs = None
        lines = self._draft_lines()
        try:
            freight_amount = parse_money(self.ship.text().strip() or "0")
            invoice_discount = _resolve_amount_or_percent(self.disc_edit, self.disc_unit_btn, sub)
            if lines and freight_amount >= 0 and invoice_discount is not None and invoice_discount >= 0:
                allocations = purchasing.compute_allocations(
                    lines, freight_amount, self._freight_basis(), invoice_discount)
                tax_calcs = purchasing.compute_line_taxes(
                    self._vat_lines(lines, preview=True), allocations,
                    tax_enabled=self._vat_enabled, **self._vat_kwargs())
        except (MoneyError, purchasing.PurchaseError):
            allocations = None  # Incomplete/invalid draft: show no misleading total.

        for i, row in enumerate(self._rows):
            total_label = row["total_lbl"]
            if allocations is None:
                row["freight_value"].setText("—")
                total_label.setText("—")
                total_label.setToolTip("")
                continue
            allocation, line = allocations[i], lines[i]
            row["freight_value"].setText(ltr(fmt(allocation.freight_share)))
            calc = tax_calcs[i]
            payable = calc.cost_amount + calc.deductible_amount
            total_label.setText(ltr(fmt(payable)))
            # Preserve the allocation breakdown on demand, without adding another visible row.
            if line.line_discount or allocation.invoice_share or allocation.freight_share:
                details = (f"خصم الصنف {ltr(fmt(line.line_discount))} ج.م\n"
                           f"حصة خصم الفاتورة {ltr(fmt(allocation.invoice_share))} ج.م\n"
                           f"حصة الشحن {ltr(fmt(allocation.freight_share))} ج.م")
                if not self._vat_enabled or not calc.tax_amount or self._line_vat(row)[1] is not None:
                    average = (2 * calc.cost_amount + line.qty) // (2 * line.qty)
                    approx = "≈ " if calc.cost_amount % line.qty else ""
                    details += f"\nمتوسط تكلفة الوحدة {approx}{ltr(fmt(average))} ج.م"
                total_label.setToolTip(details)
            else:
                total_label.setToolTip("")

        self.tax.setText("—" if allocations is None and self._rows else
                         ltr(fmt(sum(c.tax_amount for c in tax_calcs or []))))
        self._preview_payable = None
        self.sub_row.setVisible(bool(self._rows))
        if allocations is None and self._rows:
            self._total_lbl.setText("—")
            self._rem_lbl.setText("المعاينة غير مكتملة")
        else:
            net = sum(c.cost_amount + c.deductible_amount for c in tax_calcs or [])
            if allocations is not None:
                self._preview_payable = net
            self._total_lbl.setText(f"{ltr(fmt(net))} ج.م")
            self.sub_row.setVisible(allocations is not None and sub != net)   # the same figure twice adds nothing
            paid = self._paid_amount()
            if paid is None:
                self._rem_lbl.setText("المدفوع الآن غير صحيح")
            elif paid > net:
                self._rem_lbl.setText("المدفوع الآن يتجاوز إجمالي الفاتورة")
            elif paid and paid == net:
                self._rem_lbl.setText(f"مدفوعة بالكامل — المتبقي: {ltr(fmt(0))} ج.م")
            elif paid:
                self._rem_lbl.setText(f"المتبقي لرصيد المورد: {ltr(fmt(net - paid))} ج.م")
            else:
                self._rem_lbl.setText(f"يُضاف بالكامل لرصيد المورد: {ltr(fmt(net))} ج.م")
        self.total_box.setEnabled(self._can_fill_exact_payment())
        self._line_table.sync_columns()

    def _can_fill_exact_payment(self) -> bool:
        return (not self._busy and self._preview_payable is not None and self._preview_payable > 0
                and self.paid.isEnabled() and self.session.can("purchases.post")
                and self.session.can("treasury.manage"))

    def _fill_exact_payment(self, *_args) -> None:
        if not self._can_fill_exact_payment():
            self.total_box.setEnabled(False)
            return
        self._refresh_summary()
        if self._can_fill_exact_payment():
            self.paid.setText(fmt(self._preview_payable))

    def _paid_amount(self) -> int | None:
        try:
            return parse_money(self.paid.text().strip() or "0")
        except MoneyError:
            return None

    def _fail(self, text: str) -> bool:
        self.notice.show_message(text)
        return False


    def has_draft(self) -> bool:
        return self.posted is None and bool(
            self._rows
            or self._supplier_id is not None
            or self.sup_search.text().strip()
            or self.inv_no.text().strip()
            or self.notes.text().strip()
            or any(w.text().strip() for w in (self.ship, self.paid, self.disc_edit))
            or self.inv_date.text() != self._received_date
        )

    # ---------- Posting ----------
    def post(self) -> None:
        if self._busy:
            return
        if self._vat_details is not None:
            self._vat_details.notice.show_message("اعتمد استثناءات الضريبة أو ألغها قبل ترحيل الفاتورة.", "warn")
            self._vat_details.apply_btn.setFocus()
            return
        if self._supplier_id is None or self.sup_search.pending:
            self._fail("اختر المورد.")
            return
        # Supplier invoice number is optional: when left blank, this invoice's
        # own request key stands in so the uniqueness rule on (supplier,
        # invoice no) still holds without forcing the user to type one.
        inv_no_text = self.inv_no.text().strip() or f"AUTO-{self._request_key[:10].upper()}"
        lines, err = self._validate_lines()
        if err:
            self._fail(err)
            return
        ship_text = self.ship.text().strip()
        try:
            freight_amount = parse_money(ship_text) if ship_text else 0
        except MoneyError as e:
            self._fail(f"الشحن: {e}")
            return
        paid = self._paid_amount()
        if paid is None:
            self._fail("المدفوع الآن: قيمة غير صحيحة.")
            return
        sub = sum(ln.qty * ln.unit_cost for ln in lines)
        invoice_discount = _resolve_amount_or_percent(self.disc_edit, self.disc_unit_btn, sub)
        if invoice_discount is None:
            self._fail("خصم الفاتورة: قيمة غير صحيحة.")
            return
        try:
            lines = self._vat_lines(lines)
        except PurchaseError as error:
            self._fail(str(error))
            if self._vat_mode == "unknown" and self._vat_enabled:
                self.vat_mode.setFocus()
            elif self._vat_enabled and self._vat_mode in ("inclusive", "exclusive"):
                self._edit_vat_details()
            return
        self._busy = True
        self.post_btn.setEnabled(False)
        try:
            request = PurchaseRequest(
                request_key=self._request_key,
                supplier_id=self._supplier_id,
                supplier_invoice_no=inv_no_text,
                invoice_date=self.inv_date.text().strip(),
                received_date=self._received_date,
                lines=lines,
                notes=self.notes.text(),
                freight_amount=freight_amount,
                freight_basis=self._freight_basis(),
                invoice_discount=invoice_discount,
                **self._vat_kwargs(),
            )
            pay = dict(paid=paid, money_account=self.pay_method.currentData())
            def confirm_payment(e):
                warnings = "\n".join(f"• {w}" for w in e.warnings)
                return ask(self, "تأكيد الدفع", f"{warnings}\n\nهل تريد اعتماد الفاتورة والدفعة؟", danger=True)

            done = post_with_funding(
                self, self.session,
                lambda **extra: post_invoice_with_payment(self.session.con, self.session.user, request, **pay, **extra),
                confirm_payment)
            if done is None:
                return
            self.posted = done.invoice
            self.drafts.drop()
            self.drafts.stop()                      # a posted invoice must never be autosaved as a draft again
        except PurchaseFundingRequired as e:
            guidance_dialog.show_guidance(self, e.guidance)
        except PurchaseError as e:
            refuse(self, f"لم تُرحَّل الفاتورة: {e}", "تعذّر اعتماد الفاتورة")
        except Exception:
            log.exception("Purchase posting failed unexpectedly")
            refuse(self, UNEXPECTED_POST_FAILURE, "تعذّر اعتماد الفاتورة")
        else:
            self.stack.back_to_list(keep_id=self.posted.id)
            notify(self.stack, "تم تسجيل فاتورة المشتريات بنجاح")
        finally:
            self._busy = False
            self.post_btn.setEnabled(True)
