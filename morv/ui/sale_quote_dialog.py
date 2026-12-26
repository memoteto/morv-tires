"""Quotation editor, sharing invoice geometry without importing posting or payment behavior."""
from datetime import date, timedelta
from uuid import uuid4

from PySide6.QtCore import Qt
from PySide6.QtWidgets import (QCheckBox, QComboBox, QHBoxLayout, QLabel, QLineEdit, QSizePolicy,
                               QSpinBox, QVBoxLayout, QWidget)

from morv.core import item_kinds
from morv.core.money import MoneyError, fmt, parse_money
from morv.core.text import ltr
from morv.infra import customers, inventory, lot_prices, sale_quotes, sales_options, settings, users
from morv.ui.adaptive_layout import AdaptiveFields, InvoiceWorkspace
from morv.ui.invoice_lines import InvoiceLineTable, wrapping_line_label
from morv.ui.item_search import ItemSearch
from morv.ui.modal import Modal
from morv.ui.party_search import FoldableDetails, PartySearch, create_party_from_search, party_field
from morv.ui.sales_presentation import TIER_LABELS, tier_price
from morv.ui.tokens import LAYOUT
from morv.ui.widgets import (DateEdit, InvoiceFooter, InvoiceTotal, Notice, ask, field, icon_button,
                             kv_row, ltr_edit, muted, primary_button, section_card)


def _money_text(amount):
    return f"{amount // 100}.{amount % 100:02d}"


class SaleQuoteDialog(Modal):
    """Create an independent quotation or a new version; never post a sale."""

    def __init__(self, session, quote=None, parent=None):
        super().__init__("إصدار معدل لعرض السعر" if quote else "عرض سعر جديد", parent, size="table")
        self.session, self.quote = session, quote
        self.saved = None
        self._key = uuid4().hex
        self._rows = []
        self._totals = None
        self._busy = False
        self._loading = True
        self._dirty = False
        self._customer_id = None
        self._sales_options = sales_options.load(session.con)
        self._tax_enabled = settings.get(session.con, "tax.enabled", "0") == "1"

        primary = QWidget()
        main = QVBoxLayout(primary)
        main.setContentsMargins(0, 0, 0, 0)
        main.setSpacing(LAYOUT["pane_gap"])
        main.addWidget(self._customer_card())
        main.addWidget(self._items_card(), 1)
        summary = self._summary_card()
        self.body.addWidget(InvoiceWorkspace(primary, summary, self.summary_footer,
                                             spacing=LAYOUT["pane_gap"], line_table=self.line_table,
                                             fill_summary=True), 1)
        if quote:
            self._load_quote(quote)
        self._loading = False
        self._refresh()

    def _customer_card(self):
        box, body, head = section_card("بيانات العميل والعرض", "sales", compact=True)
        box.setSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Maximum)
        if self.quote:
            head.addWidget(muted(self.quote["number"]))
        status = QLabel("مسودة تعديل" if self.quote else "مسودة")
        status.setObjectName("pillWarn")
        head.addWidget(status)
        self.issued = DateEdit()
        self.issued.setText(date.today().isoformat())
        self.expires = DateEdit(allow_future=True)
        self.expires.setText((date.today() + timedelta(days=7)).isoformat())
        self.customer = PartySearch(
            self, label="العميل", lookup=lambda q, limit: customers.search(self.session.con, q, limit=limit),
            pick=self._pick_customer, new=self._open_new_customer,
            can_new=lambda: self.session.can("customers.manage"),
            cash=self._pick_general, default_empty=True, cash_label="عرض سعر عام",
            unresolved=lambda _q, _matches: self.notice.show_message("اختر العميل أو سجله قبل الحفظ", "warn"))
        self.customer_field = party_field(self.customer, required=False)
        self.tier = QComboBox()
        for key in self._sales_options.price_tiers:
            self.tier.addItem(TIER_LABELS[key], key)
        self.tier.setEnabled(users.is_active_manager(self.session.con, self.session.user))
        self.tier_field = field("فئة السعر", self.tier)
        if len(self._sales_options.price_tiers) == 1:
            self.tier_field.hide()
        body.addWidget(AdaptiveFields([self.customer_field, self.tier_field,
                                      field("تاريخ العرض", self.issued), field("صالح حتى", self.expires)]))
        self.notes = QLineEdit()
        self.notes.setPlaceholderText("اختياري")
        self.notes_details = FoldableDetails(
            [("ملاحظات العرض", self.notes)], "الملاحظات",
            lambda: self.notes.text(), stretches=(1,))
        head.addWidget(self.notes_details.summary, 1)
        head.addWidget(self.notes_details.toggle)
        body.addWidget(self.notes_details)
        self.reason = None
        if self.quote:
            self.reason = QLineEdit()
            body.addWidget(field("سبب التعديل", self.reason))
            self.reason.textChanged.connect(self._mark_dirty)
        for control in (self.issued, self.expires, self.customer, self.notes):
            control.textChanged.connect(self._mark_dirty)
        self.tier.currentIndexChanged.connect(self._tier_changed)
        return box

    def _items_card(self):
        box, body, head = section_card("الأصناف والخدمات", "tire", compact=True)
        self.item_search = ItemSearch(self, lambda: item_kinds.KEYS, sale_price=self._tier_price,
                                      on_pick=self._add_row)
        body.addWidget(self.item_search)
        self.details = QCheckBox("مواصفات إضافية")
        self.details.toggled.connect(self._show_details)
        head.addWidget(self.details)
        self.line_table = InvoiceLineTable(
            ("#", "الصنف / الخدمة", "الكمية", "السعر", "الخصم", "الإجمالي", ""), scroll_rows=True)
        self.empty = muted("ابحث عن صنف.")
        self.line_table.rows.addWidget(self.empty)
        self.line_table.rows.addStretch(1)
        body.addWidget(self.line_table, 1)
        self.stock_notice = Notice()
        body.addWidget(self.stock_notice)
        return box

    def _summary_card(self):
        box, body, head = section_card("ملخص العرض", "sales", compact=True)
        self.inclusive = QCheckBox("شامل الضريبة")
        self.inclusive.setChecked(True)
        if not self._tax_enabled:
            self.inclusive.hide()
        self.inclusive.toggled.connect(self._changed)
        head.addWidget(self.inclusive)
        if not self._tax_enabled:
            head.addWidget(muted("بدون ضريبة"))
        self.subtotal = QLabel("—")
        self.discount = ltr_edit("0.00")
        self.discount.textChanged.connect(self._changed)
        self.discount_total = QLabel("—")
        self.before_tax = QLabel("—")
        self.tax_value = QLabel("—")
        body.addWidget(kv_row("الإجمالي قبل الخصم", self.subtotal))
        body.addWidget(kv_row("خصم على العرض", self.discount))
        body.addWidget(kv_row("إجمالي الخصم", self.discount_total))
        self.before_tax_row = kv_row("الإجمالي قبل الضريبة", self.before_tax)
        self.tax_row = kv_row("ضريبة القيمة المضافة", self.tax_value)
        for row in (self.before_tax_row, self.tax_row):
            body.addWidget(row)
            row.setVisible(self._tax_enabled)
        self.summary_footer = InvoiceFooter()
        self.total = InvoiceTotal("الإجمالي النهائي", compact=True)
        self.summary_footer.layout().addWidget(self.total)
        self.save_btn = primary_button("حفظ عرض السعر", "save", readable_disabled_icon=True)
        self.save_btn.clicked.connect(self.save)
        self.summary_footer.add_action(self.save_btn)
        close = icon_button("إلغاء", "close")
        close.clicked.connect(self.reject)
        self.summary_footer.add_action(close)
        return box

    def _mark_dirty(self, *_):
        if not self._loading:
            self._dirty = True

    def _pick_general(self):
        self._customer_id = None
        self.customer.commit_text("")
        self.tier.setCurrentIndex(max(0, self.tier.findData("retail")))
        self._mark_dirty()
        self.notice.show_message("")

    def _open_new_customer(self, query):
        row = create_party_from_search(self.session, query, self, kind="customer")
        if row is not None:
            self._pick_customer(row)

    def _pick_customer(self, row):
        self._customer_id = row[0]
        self.customer.commit_text(row[1])
        index = self.tier.findData(row[3] or "retail")
        self.tier.setCurrentIndex(max(0, index))
        self._mark_dirty()

    def _tier_price(self, retail, wholesale, super_price):
        return tier_price(self._sales_options.choose_tier(self.tier.currentData()), retail, wholesale, super_price)

    def _tier_changed(self, *_):
        self._mark_dirty()
        for row in self._rows:
            self._auto_price(row)
        self._refresh()

    def _auto_price(self, row, *, explicit=False):
        if explicit or row["price"].text() == row["auto_price"]:
            amount = lot_prices.tier_price(self.session.con, row["item_id"], row["lot"].currentData(),
                                           self.tier.currentData())
            row["auto_price"] = _money_text(amount)
            row["price"].setText(row["auto_price"])

    def _show_details(self, shown):
        for row in self._rows:
            row["spec"].setVisible(shown or bool(row["spec"].text()))
            row["lot"].setVisible(row["lot"].count() > 1)
            row["details"].setVisible(any(not row[key].isHidden() for key in ("spec", "lot", "stock")))
        self.line_table.sync_columns()

    def _add_row(self, item_id, kind, name, saved=None):
        widget = QWidget()
        layout = self.line_table.sale_row_layout(widget)
        number = muted(str(len(self._rows) + 1))
        number.setAlignment(Qt.AlignmentFlag.AlignCenter)
        layout.addWidget(number)
        layout.addWidget(wrapping_line_label(name), 1)
        details = QWidget()
        detail_layout = QHBoxLayout(details)
        detail_layout.setContentsMargins(0, 0, 0, 0)
        detail_layout.setSpacing(LAYOUT["invoice_line_column_gap"])
        stock = muted("")
        stock.setWordWrap(False)
        spec = QLineEdit()
        spec.setPlaceholderText("مواصفات اختيارية")
        spec.setSizePolicy(QSizePolicy.Policy.Ignored, QSizePolicy.Policy.Fixed)
        lot = QComboBox()
        lot.setObjectName("invoicePriceReference")
        lot.setToolTip("مرجع السعر فقط؛ لا يحجز دفعة أو مخزونًا")
        lot.setSizeAdjustPolicy(QComboBox.SizeAdjustPolicy.AdjustToMinimumContentsLengthWithIcon)
        lot.setMinimumContentsLength(8)
        lot.addItem("سعر الصنف", None)
        if kind in item_kinds.STOCKED:
            for lot_id, ref, dot, _received, _available in inventory.available_lots(self.session.con, item_id):
                lot.addItem(ltr(f"DOT: {dot}") if dot else ltr(ref), lot_id)
        detail_layout.addWidget(lot)
        detail_layout.addWidget(stock)
        stock.setVisible(kind in item_kinds.STOCKED)
        detail_layout.addWidget(spec, 1)
        detail_layout.addStretch(1)
        qty = QSpinBox()
        qty.setRange(1, 100000)
        qty.setButtonSymbols(QSpinBox.ButtonSymbols.NoButtons)
        qty.setAlignment(Qt.AlignmentFlag.AlignCenter)
        layout.addWidget(qty)
        price = ltr_edit("0.00")
        price.setReadOnly(not self.session.can("sales.price_override"))
        layout.addWidget(price)
        disc = ltr_edit("0.00")
        disc.setReadOnly(not self.session.can("sales.discount"))
        layout.addWidget(disc)
        tax = QLabel("—", widget)
        tax.setAlignment(Qt.AlignmentFlag.AlignCenter)
        tax.hide()
        total = QLabel("—")
        total.setAlignment(Qt.AlignmentFlag.AlignCenter)
        layout.addWidget(total)
        remove = icon_button("", "fa6-trash-can")
        remove.setToolTip("حذف الصنف")
        layout.addWidget(remove)
        row = dict(widget=widget, number=number, item_id=item_id, kind=kind, stock=stock, spec=spec,
                   details=details, lot=lot, qty=qty, price=price, disc=disc, tax=tax, total=total, auto_price="")
        if saved:
            entry = saved["input"]
            ref = entry.get("price_lot_id")
            index = lot.findData(ref)
            if index < 0:
                dot = saved["item"].get("price_reference", {}).get("dot")
                lot.addItem(f"مرجع سابق: {dot or ref}", ref)
                index = lot.count() - 1
            lot.setCurrentIndex(index)
            qty.setValue(entry["qty"])
            spec.setText(entry["specifications"])
            price.setText(_money_text(entry["unit_price"]))
            disc.setText(_money_text(entry["line_discount"]))
            row["auto_price"] = ""
        else:
            self._auto_price(row, explicit=True)
        self._rows.append(row)
        self.line_table.register_sale_row(widget, tax, details=details)
        self.line_table.rows.insertWidget(self.line_table.rows.count() - 1, widget)
        for control in (price, disc, spec):
            control.textChanged.connect(self._changed)
        qty.valueChanged.connect(self._changed)
        lot.currentIndexChanged.connect(lambda _i: self._reference_changed(row))
        remove.clicked.connect(lambda _checked=False: self._remove_row(row))
        self._show_details(self.details.isChecked())
        self._changed()

    def _reference_changed(self, row):
        self._auto_price(row, explicit=True)
        self._changed()

    def _remove_row(self, row):
        self._rows.remove(row)
        self.line_table.rows.removeWidget(row["widget"])
        row["widget"].hide()
        row["widget"].deleteLater()
        for index, other in enumerate(self._rows, 1):
            other["number"].setText(str(index))
        self._changed()

    def _load_quote(self, quote):
        self.issued.setText(date.today().isoformat())
        self.expires.setText(max(quote["expires"], (date.today() + timedelta(days=7)).isoformat())
                             if quote["expired"] else quote["expires"])
        self._customer_id = quote["customer_id"]
        name = quote["customer"]["name"]
        self.customer.commit_text("" if self._customer_id is None and name == "عرض سعر عام" else name)
        # A quote does not store its tier; rows added in this revision follow the customer's, as when the customer is picked
        party = None if self._customer_id is None else customers.get_search_row(self.session.con, self._customer_id)
        self.tier.setCurrentIndex(max(0, self.tier.findData((party[3] if party else None) or "retail")))
        totals = quote["totals"]
        self.inclusive.setChecked(totals["prices_tax_inclusive"])
        self.discount.setText(_money_text(totals["invoice_discount"]))
        self.notes.setText(quote["notes"])
        for line in quote["lines"]:
            self._add_row(line["input"]["item_id"], line["item"]["kind"], line["item"]["name"], saved=line)
        if any(line["input"]["specifications"] for line in quote["lines"]):
            self.details.setChecked(True)

    def _changed(self, *_):
        self._mark_dirty()
        if not self._loading:
            self._refresh()

    def _lines(self):
        for row in self._rows:
            row["qty"].interpretText()
        return tuple(sale_quotes.QuoteLine(
            row["item_id"], row["qty"].value(), parse_money(row["price"].text()),
            parse_money(row["disc"].text() or "0"), row["spec"].text(), row["lot"].currentData())
            for row in self._rows)

    def _refresh(self):
        if self._loading:
            return
        self._totals = None
        self.empty.setVisible(not self._rows)
        self.line_table.set_sale_tax_visible(self._tax_enabled, ((r["widget"], r["tax"]) for r in self._rows))
        for label in (self.subtotal, self.discount_total, self.before_tax, self.tax_value, self.total.value):
            label.setText("—")
        requested = {}
        for row in self._rows:
            if row["kind"] in item_kinds.STOCKED:
                requested[row["item_id"]] = requested.get(row["item_id"], 0) + row["qty"].value()
            row["tax"].setText("—")
            row["total"].setText("—")
        balances = inventory.on_hand_many(self.session.con, requested)
        shortage = any(qty > balances.get(item, 0) for item, qty in requested.items())
        for row in self._rows:
            if row["item_id"] in requested:
                row["stock"].setText("متاح: " + ltr(str(balances.get(row["item_id"], 0))))
            else:
                row["stock"].hide()
        self.stock_notice.show_message("الكمية المطلوبة تتجاوز المتاح لبعض الأصناف؛ العرض لا يحجز مخزونًا"
                                       if shortage else "", "warn")
        self.notice.show_message("")
        if self._rows:
            try:
                discount = parse_money(self.discount.text() or "0")
                self._totals = sale_quotes.preview(
                    self.session.con, self.session.user, self._lines(), discount,
                    prices_tax_inclusive=self.inclusive.isChecked() if self._tax_enabled else None)
            except (sale_quotes.QuoteError, MoneyError) as error:
                self.notice.show_message(str(error))
            else:
                totals = self._totals
                self.subtotal.setText(ltr(fmt(totals.subtotal)))
                self.discount_total.setText(ltr(fmt(totals.line_discount + discount)))
                self.before_tax.setText(ltr(fmt(totals.total - totals.tax_total)))
                self.tax_value.setText(ltr(fmt(totals.tax_total)))
                self.total.value.setText(ltr(fmt(totals.total)))
                for row, amounts in zip(self._rows, totals.lines, strict=True):
                    row["tax"].setText(ltr(fmt(amounts.tax_amount)))
                    row["total"].setText(ltr(fmt(amounts.payable)))
        self.line_table.sync_columns()
        self.save_btn.setEnabled(self._totals is not None and not self._busy)

    def save(self):
        if self._busy:
            return
        if self.customer.pending:
            self.notice.show_message("اختر العميل أو سجله قبل الحفظ")
            return
        if self._totals is None:
            self.notice.show_message("راجع الأصناف والإجمالي قبل الحفظ")
            return
        self._busy = True
        self.save_btn.setEnabled(False)
        try:
            self.saved = sale_quotes.save_quote(
                self.session.con, self.session.user, request_key=self._key,
                issued=self.issued.text(), expires=self.expires.text(), lines=self._lines(),
                expected_totals=self._totals, customer_id=self._customer_id,
                customer_name=self.customer.selected_text or "عرض سعر عام",
                invoice_discount=parse_money(self.discount.text() or "0"),
                prices_tax_inclusive=self.inclusive.isChecked() if self._tax_enabled else None,
                notes=self.notes.text(), quote_id=self.quote["quote_id"] if self.quote else None,
                expected_revision=self.quote["revision_id"] if self.quote else None,
                reason=self.reason.text() if self.reason is not None else "")
        except (sale_quotes.QuoteError, MoneyError) as error:
            self.notice.show_message(str(error))
        else:
            self._dirty = False
            self.accept()
        finally:
            self._busy = False
            self.save_btn.setEnabled(self._totals is not None)

    def reject(self):
        if self._busy:
            return
        if self._dirty and not ask(self, "إلغاء عرض السعر", "هل تريد التخلص من التعديلات غير المحفوظة؟", danger=True):
            return
        super().reject()
