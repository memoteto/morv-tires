"""Point of sale: the whole sale invoice in the screen, posted by the sales engine."""
import uuid
from datetime import date, datetime

from PySide6.QtCore import QEvent, QSignalBlocker, QSize, Qt, Signal
from PySide6.QtGui import QFont, QFontMetrics, QKeySequence, QShortcut
from PySide6.QtWidgets import (QApplication, QCheckBox, QComboBox, QFrame, QGridLayout, QHBoxLayout,
                               QLabel, QLineEdit, QPushButton, QSpinBox,
                               QVBoxLayout, QWidget)

from morv.core import item_kinds
from morv.core.guidance import UNEXPECTED_POST_FAILURE
from morv.core import old_goods as old_rules
from morv.core import sales_rules
from morv.core.money import MoneyError, fmt, parse_money
from morv.core.text import ltr
from morv.infra import old_goods
from morv.infra.logs import log
from morv.infra import (customer_receipts, customers, inventory, items, lot_prices, sale_view, sales,
                        sales_options, settings, users)
from morv.infra.sales import SaleError, SaleLineIn
from morv.ui import icons, tokens
from morv.ui.adaptive_layout import HeaderPlacement, InvoiceWorkspace
from morv.ui import dot_pick_dialog, draft_ui, pos_drafts, warranty_dialogs
from morv.ui.invoice_lines import InvoiceLineTable, wrapping_line_label
from morv.ui.guidance_dialog import refuse, show_guidance
from morv.ui import item_quick_card
from morv.ui.item_search import ItemSearch, KIND_ICON
from morv.ui.party_search import (FoldableDetails, InvoiceCounters, PartyInfoStrip, PartySearch, PartyTabs,
                                  create_party_from_search, party_field)
from morv.ui.notifications import notify
from morv.ui.qty_stepper import QtyStepper
from morv.ui.trade_in_dialog import OldGoodsRow, ask_forgotten_old_battery
from morv.ui.sales_presentation import POS_PAYMENT_LABELS, TIER_LABELS, tier_price
from morv.ui.widgets import (InvoiceFooter, InvoiceTotal, ask, confirm_discard_invoice, chip, deferred_button, field, field_label, ICON_MUTED, ICON_PRIMARY, kbd, kv_row, ltr_edit, muted, Notice, section_card, trail_icon)

PAYMENT_HINTS = {"cash": "استلام نقدية وحساب الباقي", "card": "يلزم رقم الإيصال", "transfer": "يلزم رقم المرجع",
                 "wallet": "يلزم رقم المرجع", "credit": "على حساب العميل",
                 "installment": "يُفتح العقد بعد الاعتماد"}
KIND_TABS = (("الكل", None), *((label, key) for key, label in item_kinds.PLURALS.items()))


OLD_GOODS_KEYWORD = "قديم"
CASH_CUSTOMER = (None, "عميل نقدي", "", "retail", "individual", "", 1)


class _KindTab(QPushButton):
    """Kind tab that reserves room for its bold checked state so the label is never clipped."""

    def sizeHint(self):
        bold = QFont(self.font())
        bold.setBold(True)
        hint = super().sizeHint()
        return QSize(max(hint.width(), QFontMetrics(bold).horizontalAdvance(self.text()) + 32), hint.height())


class PosPage(QWidget):
    contract_needed = Signal(int)
    cancelled = Signal()

    def __init__(self, session, parent=None):
        super().__init__(parent)
        self.session = session
        self.posted = None
        self._busy = False
        self._request_key = uuid.uuid4().hex     # One key per invoice: pressing again cannot duplicate it
        self._sales_options = sales_options.load(session.con)
        self.tier = self._sales_options.price_tiers[0]
        self._kind = None
        self._can_trade_in = self._read_trade_in_right()
        self._last_cash_due = 0
        self._tax_enabled = settings.get(session.con, "tax.enabled", "0") == "1"
        self._tax_quote = None
        self._tax_error = None
        self.drafts = draft_ui.DraftFlow(self, "sale", pos_drafts.hooks(self))

        root = QVBoxLayout(self)
        root.setContentsMargins(20, 14, 20, 8)
        root.setSpacing(12)
        self.notice = Notice()
        header = self._build_header()
        root.addWidget(header)
        self.header_placement = HeaderPlacement(header, root)
        primary = QWidget()
        primary_layout = self._build_right_column()
        primary_layout.setContentsMargins(0, 0, 0, 0)
        primary.setLayout(primary_layout)
        summary = QWidget()
        summary_layout = self._build_left_column()
        summary_layout.setContentsMargins(0, 0, 0, 0)
        summary.setLayout(summary_layout)
        self.invoice_layout = InvoiceWorkspace(
            primary, summary, self.summary_footer, spacing=16, content_margins=(9, 9, 9, 9),
            line_table=self._line_table)
        root.addWidget(self.invoice_layout, 1)
        self._shortcuts()

        self._stamp()
        self._on_customer_changed()
        self._on_row_changed()
        if not items.search(self.session.con, "", limit=1):
            self.notice.show_message("لا توجد أصناف نشطة؛ أضف أصنافًا من شاشة المخزون أولًا.", "warn")
        self.drafts.refresh_badge()

    # ---------- Layout ----------
    def _build_header(self) -> QFrame:
        w = QFrame()
        h = QHBoxLayout(w)
        h.setContentsMargins(0, 0, 0, 0)
        h.setSpacing(10)
        title = QLabel("فاتورة بيع جديدة")
        title.setObjectName("pageTitle")
        h.addWidget(title)
        subtitle = QLabel("المخزن الرئيسي")
        subtitle.setObjectName("muted")
        h.addWidget(subtitle)
        draft = QLabel("مسودة")
        draft.setObjectName("pillWarn")
        h.addWidget(draft)
        h.addStretch(1)
        self.drafts.add_header_actions(h)
        h.addWidget(deferred_button("معاينة الطباعة", "printer"))
        self.cancel_btn = QPushButton("إلغاء")
        self.cancel_btn.setObjectName("dangerLink")
        self.cancel_btn.setIcon(icons.icon("close", tokens.ICON_DANGER, 16))
        self.cancel_btn.clicked.connect(self.cancel_invoice)
        h.addWidget(self.cancel_btn)
        return w

    def _build_right_column(self) -> QVBoxLayout:
        col = QVBoxLayout()
        col.setSpacing(tokens.LAYOUT["compact_card_gap"])
        col.addWidget(self._invoice_card())
        col.addWidget(self._items_card(), 1)
        return col

    def _invoice_card(self) -> QFrame:
        box, body, head = section_card(None, "sales", compact=True)
        grid = QGridLayout()
        grid.setHorizontalSpacing(12)
        grid.setVerticalSpacing(12)
        for c, stretch in enumerate((3, 2, 2)):
            grid.setColumnStretch(c, stretch)

        self.number_edit = chip(sales.next_number_preview(self.session.con))
        self.number_edit.setToolTip("رقم الفاتورة")
        self.sale_date = chip("")
        self.sale_date.setToolTip("التاريخ والوقت")
        self.tier_combo = QComboBox()
        for key in self._sales_options.price_tiers:
            self.tier_combo.addItem(TIER_LABELS[key], key)
        self.tier_combo.currentIndexChanged.connect(lambda _i: self._set_tier(self.tier_combo.currentData()))
        self.tier_combo.setEnabled(users.is_active_manager(self.session.con, self.session.user))
        self.odometer = ltr_edit("مثال: 84500")

        self._customer = CASH_CUSTOMER
        self.customer = PartySearch(
            self, label="العميل",
            lookup=lambda q, limit: customers.search(self.session.con, q, limit=limit),
            pick=self._pick_customer, new=self._open_new_customer_dialog,
            can_new=lambda: self.session.can("customers.manage"),
            cash=lambda: self._pick_customer(CASH_CUSTOMER),
            unresolved=self._unresolved_customer, default_empty=True,
        )
        self.customer.setToolTip("تغيير العميل (F4) — البحث بالاسم أو رقم الموبايل")
        self.customer.commit_text("")
        self.plate = ltr_edit("رقم اللوحة")
        trail_icon(self.plate, "car")
        self._invoice_grid = grid
        self._customer_field = party_field(self.customer, "F4", required=False)
        self.tier_field = field("فئة السعر", self.tier_combo, locked=True)
        grid.addWidget(self.tier_field, 0, 2)
        self._place_tier_field()
        primary = QWidget()
        primary.setLayout(grid)

        # Vehicle and note are occasional: a second tab beside the invoice data, so they cost no row
        self.note = QLineEdit()
        self.note.setPlaceholderText("تظهر في الطباعة")
        self.extra_box = FoldableDetails(
            [("ملاحظة على الفاتورة", self.note), ("عداد الكيلومترات", self.odometer),
             ("المركبة / اللوحة", self.plate)],
            "تفاصيل المركبة والملاحظة", self._extra_summary_text)
        self.extra_summary = self.extra_box.summary
        self.extra_toggle = self.extra_box.toggle
        self.party_tabs = PartyTabs(head, "بيانات الفاتورة والعميل", primary, self.extra_box)
        head.addWidget(self.number_edit)
        head.addWidget(self.sale_date)
        self.counters = InvoiceCounters()
        self.party_info = PartyInfoStrip(self.counters)
        self.cust_kind = self.party_info.kind
        self.cust_stats = self.party_info.stats
        body.addWidget(self.party_tabs)
        body.addWidget(self.party_info)
        return box

    def _items_card(self) -> QFrame:
        # The search takes the place of a title: search, shortcut, kind filters and quick action share the header
        box, body, head = section_card(None, None, compact=True)
        head.setSpacing(10)
        self.item_search = ItemSearch(
            self, lambda: (self._kind,) if self._kind else
            item_kinds.KEYS, icon_size=18, sale_price=self._tier_price,
            extra=self._old_goods_entry() if self._can_trade_in else None)
        self._item_popup = self.item_search.popup
        self._do_item_search = self.item_search.search
        self.quick_card = item_quick_card.install(self, self.item_search, lambda: self._rows)
        head.addWidget(self.item_search, 1)
        head.addWidget(kbd("F2"))
        seg = QFrame()
        seg.setObjectName("segBar")
        sl = QHBoxLayout(seg)
        sl.setContentsMargins(4, 2, 4, 2)
        sl.setSpacing(2)
        self.kind_tabs = {}
        for label, kind in KIND_TABS:
            b = _KindTab(label)
            b.setObjectName("tab")
            b.setCheckable(True)
            b.setChecked(kind is None)
            b.clicked.connect(lambda _c=False, k=kind: self._set_kind(k))
            self.kind_tabs[kind] = b
            sl.addWidget(b)
        head.addWidget(seg)
        quick_btn = deferred_button("الأصناف الأكثر بيعًا", "plus")
        quick_btn.setObjectName("quickChip")
        head.addWidget(quick_btn)

        self._rows: list[dict] = []
        self._line_table = InvoiceLineTable(
            ("#", "الصنف / الخدمة", "DOT", "الكمية", "السعر", "الخصم", "الإجمالي", ""), dot_column=True)
        self._rows_container = self._line_table.rows
        body.addWidget(self._line_table, 1)
        self.old_rows: list[OldGoodsRow] = []       # Old goods are rows of this table, added on request

        self.empty_label = muted("الفاتورة فارغة. ابحث عن صنف أو امسح الباركود.")
        self._rows_container.addWidget(self.empty_label)
        # Trailing stretch absorbs leftover height so rows stay pinned at the
        # top of the card instead of stretching/centering when there are few.
        self._rows_container.addStretch(1)
        return box

    def _build_left_column(self) -> QVBoxLayout:
        col = QVBoxLayout()
        col.setSpacing(16)
        col.addWidget(self._summary_card())
        col.addStretch(1)
        return col

    def _summary_card(self) -> QFrame:
        box, body, head = section_card("ملخص الفاتورة والدفع", "sales", compact=True)
        self.no_tax_chip = chip("بدون ضريبة")
        self.no_tax_chip.setToolTip("الضريبة: المحل غير مسجّل — بدون ضريبة")
        head.addWidget(self.no_tax_chip)
        self.tax_inclusive = QCheckBox("شامل الضريبة")
        self.tax_inclusive.setChecked(True)
        self.tax_inclusive.setToolTip("محدد: الضريبة ضمن السعر. غير محدد: تضاف إلى السعر.")
        head.addWidget(self.tax_inclusive)
        self.no_tax_chip.setVisible(not self._tax_enabled)
        self.tax_inclusive.setVisible(self._tax_enabled)
        self.tax_inclusive.toggled.connect(self._refresh_total)
        self.subtotal_label = QLabel()
        self.invoice_disc = ltr_edit("0.00")
        self.invoice_disc.setFixedWidth(150)
        self.invoice_disc.textChanged.connect(self._refresh_total)
        self.subtotal_row = kv_row("الإجمالي قبل الخصم", self.subtotal_label)
        body.addWidget(self.subtotal_row)
        self.subtotal_row.setVisible(False)
        discount_box = QWidget()
        discount_layout = QVBoxLayout(discount_box)
        discount_layout.setContentsMargins(0, 0, 0, 0)
        discount_layout.setSpacing(2)
        discount_layout.addWidget(self.invoice_disc)
        self.discount_total = muted("")
        discount_layout.addWidget(self.discount_total)
        self.discount_total.hide()
        self.discount_row = kv_row("خصم على الفاتورة", discount_box)
        self.discount_caption = self.discount_row.layout().itemAt(0).widget()
        body.addWidget(self.discount_row)
        self.before_tax_value = QLabel()
        self.before_tax_row = kv_row("الإجمالي قبل الضريبة", self.before_tax_value)
        body.addWidget(self.before_tax_row)
        self.before_tax_row.setVisible(self._tax_enabled)
        self.tax_value = QLabel()
        self.tax_row = kv_row("ضريبة القيمة المضافة", self.tax_value)
        self.tax_caption = self.tax_row.layout().itemAt(0).widget()
        body.addWidget(self.tax_row)
        self.tax_row.setVisible(self._tax_enabled)
        self.old_value_label, self.old_due_label = QLabel(), QLabel()
        self.old_row = kv_row("قديم مستلم", self.old_value_label)             # Shown only while old goods are received
        self.old_due_row = kv_row("المطلوب سداده بعد القديم", self.old_due_label)
        for old_row in (self.old_row, self.old_due_row):
            body.addWidget(old_row)
            old_row.setVisible(False)
        self.summary_footer = InvoiceFooter(pair_actions=True)
        self.summary_footer.set_notice(self.notice)      # warnings dock under the approval buttons
        footer = self.summary_footer.layout()
        self.total_box = InvoiceTotal(
            "الإجمالي النهائي", self._fill_exact_cash, compact=True)
        self.total_box.setAccessibleName("تعبئة المبلغ النقدي المطلوب")
        self.total_label = self.total_box.value
        footer.addWidget(self.total_box)
        self._payment_section(body)
        return box

    def _payment_section(self, body: QVBoxLayout) -> None:
        self.split_btn = QPushButton("تقسيم الدفع على وسيلتين")
        self.split_btn.setObjectName("link")
        self.split_btn.setCheckable(True)
        self.method_row_box = QWidget()
        method_row = QHBoxLayout(self.method_row_box)
        self._method_layout = method_row
        method_row.setContentsMargins(0, 0, 0, 0)
        method_row.setSpacing(tokens.LAYOUT["form_permission_gap"])
        method_row.addWidget(field_label("طريقة الدفع"))
        self.pay1_method = self._method_combo(first_blank=False)
        self.pay1_method.setObjectName("payMethod")
        # Sized to its longest hint, it forced the payment column wide enough to clip the page at 1366px
        self.pay1_method.setSizeAdjustPolicy(QComboBox.SizeAdjustPolicy.AdjustToMinimumContentsLengthWithIcon)
        self.pay1_method.setMinimumContentsLength(14)
        self.pay1_method.currentIndexChanged.connect(self._on_method_changed)
        method_row.addWidget(self.pay1_method, 1)
        method_row.addWidget(kbd("F8"))
        body.addWidget(self.method_row_box)
        split_row = self._split_row = QHBoxLayout()
        split_row.addStretch(1)
        split_row.addWidget(self.split_btn)
        body.addLayout(split_row)
        pbox = QFrame()
        self.pay_box = pbox
        pbox.setObjectName("payBox")
        pb = self._pay_layout = QVBoxLayout(pbox)
        pb.setContentsMargins(12, 12, 12, 12)
        pb.setSpacing(10)
        self.cash_box = QWidget()
        cash_layout = QVBoxLayout(self.cash_box)
        cash_layout.setContentsMargins(0, 0, 0, 0)
        cash_layout.setSpacing(10)
        rec = QHBoxLayout()
        self.pay1_received = ltr_edit("0.00")
        self.pay1_received.textChanged.connect(self._refresh_change)
        self.pay1_received.installEventFilter(self)
        self.pay1_received.setToolTip("Enter: الانتقال إلى زر الاعتماد دون ترحيل")
        rec.addWidget(muted("المبلغ المستلم"))
        rec.addStretch(1)
        rec.addWidget(self.pay1_received, 2)
        cash_layout.addLayout(rec)
        chips = QHBoxLayout()
        chips.setSpacing(6)
        self.amount_chips = []
        for _ in range(2):
            b = QPushButton()
            b.setObjectName("quickChip")
            b.clicked.connect(lambda _c=False, btn=b: self.pay1_received.setText(btn.property("amount") or ""))
            self.amount_chips.append(b)
            chips.addWidget(b, 1)
        cash_layout.addLayout(chips)
        change = QFrame()
        change.setObjectName("changeBox")
        c = QHBoxLayout(change)
        c.setContentsMargins(14, 10, 14, 10)
        cl = QLabel("الباقي للعميل")
        cl.setObjectName("changeLabel")
        self.change_label = QLabel()
        self.change_label.setObjectName("changeValue")
        c.addWidget(cl)
        c.addStretch(1)
        c.addWidget(self.change_label)
        cash_layout.addWidget(change)
        pb.addWidget(self.cash_box)
        self.pay1_ref = ltr_edit("رقم الإيصال / المرجع")
        pb.addWidget(self.pay1_ref)
        self.pay2_ref = ltr_edit("مرجع الوسيلة الثانية")
        pb.addWidget(self.pay2_ref)
        body.addWidget(pbox)
        self.credit_hint = muted("")
        self.credit_hint.setVisible(False)
        body.addWidget(self.credit_hint)
        self.instalment_hint = muted("يُرحَّل كامل المبلغ على حساب التقسيط، ثم يُعتمد العقد ويُحصَّل المقدم.")
        self.instalment_hint.setVisible(False)
        body.addWidget(self.instalment_hint)

        self.split = QFrame()
        sp = self._split_grid = QGridLayout(self.split)
        sp.setContentsMargins(0, 0, 0, 0)
        sp.setHorizontalSpacing(6)
        sp.setVerticalSpacing(4)
        self.pay1_amount = ltr_edit("فارغ = المتبقي")
        self.pay1_amount.setParent(self.split)          # Owned from the start; the grid places it when split is on
        self.pay2_method = self._method_combo(first_blank=True)
        self.pay2_method.setSizeAdjustPolicy(QComboBox.SizeAdjustPolicy.AdjustToMinimumContentsLengthWithIcon)
        self.pay2_method.setMinimumContentsLength(8)
        self.pay2_amount = ltr_edit("فارغ = المتبقي")
        self.pay1_amount.textChanged.connect(self._refresh_change)
        self.pay2_amount.textChanged.connect(self._refresh_change)
        self.pay2_method.currentIndexChanged.connect(self._on_method_changed)
        for column, title in enumerate(("الوسيلة", "المبلغ", "المرجع")):
            sp.addWidget(field_label(title), 0, column)
        sp.addWidget(self.pay2_method, 2, 0)
        sp.addWidget(self.pay2_amount, 2, 1)
        self.split.setVisible(False)
        self.split_btn.toggled.connect(self._on_split_toggled)
        body.insertWidget(body.indexOf(self._split_row) + 1, self.split)      # the rows sit right under the toggle

        self.post_btn = QPushButton("اعتماد وتحصيل")
        self.post_btn.setObjectName("primary")
        self.post_btn.setAutoDefault(False)
        self.post_btn.setDefault(False)
        self.post_btn.setIcon(icons.icon("check", tokens.ICON_ON_PRIMARY, 18))
        self.post_btn.setProperty("shortcutBadge", True)
        inner = QHBoxLayout(self.post_btn)
        inner.setContentsMargins(8, 0, 8, 0)
        inner.addStretch(1)
        badge = kbd("F9", on_primary=True)
        inner.addWidget(badge)
        # The centred label must never run under the shortcut badge, which sits on the button's edge.
        self.post_btn.setMinimumWidth(self.post_btn.fontMetrics().horizontalAdvance(self.post_btn.text()) + 24
                                      + 2 * (badge.sizeHint().width() + 8))
        self.post_btn.clicked.connect(self.post)
        self.summary_footer.add_action(self.post_btn)
        self.post_print_btn = QPushButton("اعتماد وطباعة")
        self.post_print_btn.setAutoDefault(False)
        self.post_print_btn.setDefault(False)
        self.post_print_btn.setIcon(icons.icon("printer", tokens.ICON_MUTED, 16))
        self.post_print_btn.setToolTip("اعتماد وطباعة (F10)")
        self.post_print_btn.clicked.connect(lambda: self.post(and_print=True))
        self.summary_footer.add_action(self.post_print_btn)
        # Mouse approval must not settle and reprice the focused quantity ahead of post().
        for button in (self.post_btn, self.post_print_btn):
            button.setFocusPolicy(Qt.FocusPolicy.TabFocus)
        self._on_method_changed()

    # ---------- Builders ----------
    def _place_tier_field(self) -> None:
        multiple = len(self._sales_options.price_tiers) > 1
        self.tier_field.setVisible(multiple)
        self._invoice_grid.removeWidget(self._customer_field)
        self._invoice_grid.addWidget(self._customer_field, 0, 0, 1, 2 if multiple else 3)

    def _apply_sales_options(self) -> None:
        """Refresh defaults only when the invoice is empty or explicitly reset."""
        self._sales_options = sales_options.load(self.session.con)
        self.tier_combo.blockSignals(True)
        self.tier_combo.clear()
        for key in self._sales_options.price_tiers:
            self.tier_combo.addItem(TIER_LABELS[key], key)
        self.tier_combo.blockSignals(False)
        self._place_tier_field()
        self._set_tier(self._sales_options.price_tiers[0])
        for combo, blank in ((self.pay1_method, False), (self.pay2_method, True)):
            combo.blockSignals(True)
            combo.clear()
            self._fill_methods(combo, blank)
            combo.setCurrentIndex(0)
            combo.blockSignals(False)
        self._on_method_changed()

    def _set_tier(self, key: str) -> None:
        self.tier = self._sales_options.choose_tier(key)
        self.tier_combo.blockSignals(True)
        self.tier_combo.setCurrentIndex(max(self.tier_combo.findData(self.tier), 0))
        self.tier_combo.blockSignals(False)
        for row in getattr(self, "_rows", ()):      # Untouched prices follow the new tier; typed ones stay
            self._apply_auto_price(row)
        if hasattr(self, "item_search") and self.item_search.popup.isVisible():
            self.item_search.search()

    def _set_kind(self, kind) -> None:
        self._kind = kind
        for k, b in self.kind_tabs.items():
            b.setChecked(k == kind)
        if self.item_search.text().strip():
            self._do_item_search()

    def _method_combo(self, first_blank: bool) -> QComboBox:
        c = QComboBox()
        self._fill_methods(c, first_blank)
        return c

    def _fill_methods(self, c, first_blank: bool) -> None:
        """Only configured methods; the second starts with a 'none' entry."""
        if first_blank:
            c.addItem("— لا —", None)
        for key in self._sales_options.payment_methods:
            if first_blank and key == "installment":
                continue
            c.addItem(icons.icon("cash", ICON_PRIMARY, 20), POS_PAYMENT_LABELS[key], key)
            c.setItemData(c.count() - 1, PAYMENT_HINTS[key], Qt.ItemDataRole.ToolTipRole)

    def _shortcuts(self) -> None:
        # Window-wide while the page shows: arriving from the sidebar leaves focus outside the page,
        # and a children-only context then ignored every key until the user clicked inside
        ctx = Qt.ShortcutContext.WindowShortcut
        for key, slot in (("F2", self.item_search.setFocus), ("F4", self._focus_customer),
                          ("F6", self._focus_last_quantity), ("F8", self.pay1_method.setFocus),
                          ("F9", self.post), ("F10", lambda: self.post(and_print=True))):
            sc = QShortcut(QKeySequence(key), self)
            sc.setContext(ctx)
            if key in ("F9", "F10"):
                sc.setAutoRepeat(False)
            sc.activated.connect(slot)

    def showEvent(self, event) -> None:
        super().showEvent(event)
        self._sync_trade_in_right()
        self.item_search.setFocus()

    def _read_trade_in_right(self) -> bool:
        """Live from the central permission source; a cap of 0 leaves valuing old goods to a manager."""
        return (self.session.can(old_goods.PERMISSION)
                and users.permission_limit(self.session.con, self.session.user, old_goods.PERMISSION) != 0)

    def _old_goods_entry(self) -> tuple:
        return OLD_GOODS_KEYWORD, "استلام قديم (بطارية أو إطار) من العميل", lambda: self.request_old_row()

    def _sync_trade_in_right(self) -> None:
        """Re-read the valuation right and cap so a manager's grant or revoke applies without a restart."""
        allowed = self._read_trade_in_right()
        if allowed != self._can_trade_in:
            self._can_trade_in = allowed
            self.item_search.extra = self._old_goods_entry() if allowed else None
        if not allowed:
            for row in self._old_rows():          # A filled row stays to be cleared; the engine refuses the post
                if row.is_empty():
                    self._drop_old_row(row)
        self._place_old_goods_rows()

    def _focus_last_quantity(self) -> None:
        if self._rows:
            self._rows[-1]["qty_spin"].setFocus()
            self._rows[-1]["qty_spin"].selectAll()

    def _keyboard_row(self, widget):
        return next((row for row in self._rows
                     if widget is row["widget"] or row["widget"].isAncestorOf(widget)), None)

    @staticmethod
    def _row_snapshot(row):
        return (row["qty_spin"].value(), row["price_edit"].text(), row["disc_edit"].text(),
                row["lot"], row["lot_id"], row["reason"])

    def _row_is_live(self, row) -> bool:
        return any(current is row for current in self._rows)

    def _focus_row_quantity(self, row) -> None:
        if self._row_is_live(row):
            row["qty_spin"].setFocus()
            if self._row_is_live(row):
                row["qty_spin"].selectAll()

    def _row_key(self, row, key) -> None:
        if self._busy or QApplication.activeModalWidget() is not None:
            return
        index = next((i for i, current in enumerate(self._rows) if current is row), None)
        if index is None:
            return
        if key != Qt.Key.Key_Delete:
            target = index + (-1 if key == Qt.Key.Key_Up else 1)
            if 0 <= target < len(self._rows):
                self._focus_row_quantity(self._rows[target])
            return
        # Committing the focused editor may merge DOT rows. Never delete a changed or replaced row.
        row["qty_spin"].interpretText()
        before = self._row_snapshot(row)
        if not ask(self, "حذف صنف الفاتورة", f"هل تريد حذف صنف «{row['name']}» من المسودة؟", danger=True):
            return
        if self._busy or not self._row_is_live(row) or self._row_snapshot(row) != before:
            self.notice.show_message("تغيّر الصنف؛ راجع الأصناف قبل الحذف.", "warn")
            return
        self._remove_row(row)
        if self._rows:
            self._focus_row_quantity(self._rows[min(index, len(self._rows) - 1)])
        else:
            self.item_search.setFocus()

    def eventFilter(self, watched, event) -> bool:
        if event.type() in (QEvent.Type.ShortcutOverride, QEvent.Type.KeyPress):
            key, mods = event.key(), event.modifiers()
            cash_enter = (watched is getattr(self, "pay1_received", None)
                          and key in (Qt.Key.Key_Return, Qt.Key.Key_Enter)
                          and mods in (Qt.KeyboardModifier.NoModifier, Qt.KeyboardModifier.KeypadModifier))
            row_key = (mods == Qt.KeyboardModifier.ControlModifier
                       and key in (Qt.Key.Key_Up, Qt.Key.Key_Down, Qt.Key.Key_Delete))
            row = self._keyboard_row(watched) if row_key else None
            if cash_enter or row is not None:
                event.accept()
                if event.type() == QEvent.Type.KeyPress and self.isVisible():
                    if cash_enter:
                        if not self._busy and self.post_btn.isVisible() and self.post_btn.isEnabled():
                            self.post_btn.setFocus()
                    elif key != Qt.Key.Key_Delete or not event.isAutoRepeat():
                        self._row_key(row, key)
                return True
        return super().eventFilter(watched, event)

    def _focus_customer(self) -> None:
        self.customer.open_search()

    def _stamp(self) -> str:
        now = datetime.now()
        self.sale_date.setText(ltr(now.strftime("%Y-%m-%d %H:%M")))
        return date.today().isoformat()

    def _extra_summary_text(self) -> str:
        parts = []
        if self.odometer.text().strip():
            parts.append(f"العداد {ltr(self.odometer.text().strip())}")
        if self.plate.text().strip():
            parts.append(f"اللوحة {ltr(self.plate.text().strip())}")
        if self.note.text().strip():
            parts.append("ملاحظة")
        return " · ".join(parts)

    def _selected_methods(self) -> tuple:
        first = self.pay1_method.currentData()
        second = self.pay2_method.currentData() if self.split_btn.isChecked() else None
        return first, second if first != "installment" else None

    def _place_split_rows(self, enabled: bool) -> None:
        """Split payment shows one row per method (method, amount, reference); single payment keeps its layout."""
        grid, box = self._split_grid, self._pay_layout
        for widget in (self.pay1_method, self.pay1_amount, self.pay1_ref, self.pay2_ref):
            for layout in (self._method_layout, grid, box):
                layout.removeWidget(widget)
        if enabled:
            grid.addWidget(self.pay1_method, 1, 0)
            grid.addWidget(self.pay1_amount, 1, 1)
            grid.addWidget(self.pay1_ref, 1, 2)
            grid.addWidget(self.pay2_ref, 2, 2)
            grid.setColumnStretch(0, 3)
            grid.setColumnStretch(1, 2)
            grid.setColumnStretch(2, 2)
            self.pay1_method.setMinimumContentsLength(8)
            self.pay2_method.setMinimumContentsLength(8)
            self.pay1_ref.setPlaceholderText("المرجع")
            self.pay2_ref.setPlaceholderText("المرجع")
        else:
            self._method_layout.insertWidget(1, self.pay1_method, 1)
            box.insertWidget(1, self.pay1_ref)
            box.insertWidget(2, self.pay2_ref)
            self.pay1_method.setMinimumContentsLength(14)
            self.pay1_ref.setPlaceholderText("رقم الإيصال / المرجع")
            self.pay2_ref.setPlaceholderText("مرجع الوسيلة الثانية")
        self.method_row_box.setVisible(not enabled)
        self.pay1_method.setToolTip("F8: التركيز على طريقة الدفع")

    def _on_split_toggled(self, enabled: bool) -> None:
        self._place_split_rows(enabled)
        self.split.setVisible(enabled)
        if not enabled:
            self.pay2_method.blockSignals(True)
            self.pay2_method.setCurrentIndex(0)
            self.pay2_method.blockSignals(False)
            self.pay1_amount.clear()
            self.pay2_amount.clear()
            self.pay2_ref.clear()
        self._on_method_changed()

    def _restore_methods(self, previous: tuple) -> None:
        for combo, method in ((self.pay1_method, previous[0]), (self.pay2_method, previous[1])):
            combo.blockSignals(True)
            combo.setCurrentIndex(max(combo.findData(method), 0))
            combo.blockSignals(False)
        self._previous_methods = previous

    def _on_trade_in_changed(self) -> None:
        """Re-fill an untouched exact-cash amount and keep entered payments and references."""
        previous = self._last_cash_due
        try:
            typed = parse_money(self.pay1_received.text()) if self.pay1_received.text().strip() else None
        except MoneyError:
            typed = None
        self._refresh_change()
        if typed is not None and typed == previous and self._last_cash_due != previous:
            self._fill_exact_cash()
        if self.split_btn.isChecked() and (self.pay1_amount.text().strip() or self.pay2_amount.text().strip()):
            self.notice.show_message("تغيّر المستحق بعد القديم؛ راجع مبالغ تقسيم الدفع.", "warn")

    def _old_rows(self) -> tuple:
        return tuple(self.old_rows)

    def _old_row_items(self) -> list:
        return [item for row in self._old_rows() for item in row.items()]

    def _old_value(self) -> int:
        """Value of everything received on the invoice; it settles part of the due, never the invoice total."""
        return sum(item.value for item in self._old_row_items())

    def add_old_row(self, category: str | None = None, *, focus: bool = True) -> OldGoodsRow | None:
        """The one way to receive old goods: a new row in the items table, never forced onto the invoice."""
        if not self._can_trade_in or len(self.old_rows) >= old_rules.MAX_LINES:
            return None
        if category is None:
            last = self._rows[-1]["kind"] if self._rows else "battery"
            category = last if last in old_rules.CATEGORIES else "battery"
        row = OldGoodsRow(self._line_table, category)
        row.changed.connect(self._on_old_goods_changed)
        row.removed.connect(self._drop_old_row)
        self.old_rows.append(row)
        self._rows_container.insertWidget(self._rows_container.count() - 1, row)
        if self._line_table.sale_tax_visible:       # The row joins the VAT column already shown on its siblings
            self._line_table.set_sale_tax_visible(True, [(row, row.tax_label)])
        self._place_old_goods_rows()
        if focus:
            row.unit_value.setFocus()
        self._on_old_goods_changed()
        return row

    def request_old_row(self, category: str | None = None) -> OldGoodsRow | None:
        """Both entries (the search action and the forgotten-battery answer) land here: no empty rows stack up."""
        waiting = next((r for r in self._old_rows() if r.is_empty() and category in (None, r.category)), None)
        if waiting is None:
            return self.add_old_row(category)
        waiting.unit_value.setFocus()
        return waiting

    def _drop_old_row(self, row: OldGoodsRow) -> None:
        if row in self.old_rows:
            self.old_rows.remove(row)
            self._rows_container.removeWidget(row)
            row.hide()                               # It stays painted until the deferred delete runs
            row.deleteLater()
            self._on_old_goods_changed()

    def _on_old_goods_changed(self) -> None:
        self._place_old_goods_rows()
        self._on_trade_in_changed()

    def _place_old_goods_rows(self) -> None:
        """Keep each old-goods row under the last item of its kind, else at the end of the table."""
        container = self._rows_container
        for row in self._old_rows():
            lines = [r["widget"] for r in self._rows if r["kind"] == row.category]
            container.removeWidget(row)
            index = container.indexOf(lines[-1]) + 1 if lines else container.count() - 1
            container.insertWidget(index, row)
            row.show()
        self._line_table.sync_columns()

    def _has_old_goods(self) -> bool:
        return any(not row.is_empty() for row in self._old_rows())

    def _clear_old_goods(self) -> None:
        for row in self._old_rows():
            self._drop_old_row(row)

    def _on_method_changed(self, *_args) -> None:
        first, second = self._selected_methods()
        previous = getattr(self, "_previous_methods", (None, None))
        # Ask before anything is cleared so declining leaves every entered amount and reference intact.
        if self._has_old_goods() and {"credit", "installment"} & {first, second}:
            if not ask(self, "القديم المستلم", "الآجل والتقسيط لا يُجمعان مع القديم المستلم. "
                                               "هل تريد إلغاء القديم والمتابعة؟"):
                self._restore_methods(previous)
                return
            self._clear_old_goods()
        on_instalments = first == "installment"
        if on_instalments and self.split_btn.isChecked():
            self.split_btn.setChecked(False)
            return
        self._previous_methods = first, second
        if previous[0] != first:
            self.pay1_ref.clear()
        if previous[1] != second:
            self.pay2_ref.clear()
        if ("cash" in previous) != ("cash" in (first, second)):
            self.pay1_received.clear()
        cash = "cash" in (first, second)
        reference_methods = ("card", "transfer", "wallet")
        ref1, ref2 = first in reference_methods, second in reference_methods
        self.cash_box.setVisible(cash)
        self.pay1_ref.setVisible(ref1)
        self.pay2_ref.setVisible(ref2)
        self.pay_box.setVisible(cash or ((ref1 or ref2) and not self.split_btn.isChecked()))
        self.split_btn.setVisible(not on_instalments and self._sales_options.can_split)
        self.instalment_hint.setVisible(on_instalments)
        self.post_btn.setText("اعتماد البيع الآجل" if first == "credit" and second is None
                              else "اعتماد وتحصيل")
        self._refresh_credit()
        self._refresh_change()

    # ---------- Customer and items ----------
    def _pick_customer(self, row):
        self._customer = row
        self.customer.commit_text(row[1] if row[0] is not None else "")
        self._on_customer_changed()
        self.notice.show_message(self._customer_note(row[0]), "warn")

    def _customer_note(self, customer_id) -> str:
        """The customer card promises its note to the cashier when the customer is picked."""
        try:
            note = customers.get(self.session.con, customer_id).notes if customer_id is not None else ""
        except customers.CustomerError:
            return ""
        return f"ملاحظة على العميل: {note}" if note else ""

    def _unresolved_customer(self, query, has_matches):
        message = ("اختر العميل من نتائج البحث." if has_matches else
                   f"لا يوجد عميل مسجّل يطابق «{query}».")
        self.notice.show_message(message, "warn")

    def _open_new_customer_dialog(self, query):
        row = create_party_from_search(self.session, query, self, kind="customer")
        if row is not None:
            self._pick_customer(row)

    def _on_customer_changed(self, *_args) -> None:
        self._show_customer_info()
        self._set_tier(self._customer[3] or "retail")
        self._refresh_credit()

    def _show_customer_info(self) -> None:
        cid, _name, mobile, _level, _kind, vehicle, active = self._customer
        vehicle = (vehicle or "").strip()
        self.plate.setPlaceholderText(f"{vehicle} · رقم اللوحة" if vehicle else "رقم اللوحة")
        if cid:
            n, last = sale_view.customer_stats(self.session.con, cid)
            history = f"{ltr(str(n))} فواتير سابقة" + (f" · آخر زيارة {ltr(last)}" if last else "")
            status = "عميل مسجّل" if active else "العميل موقوف"
            self.party_info.set_info(status, registered=bool(active), mobile=mobile, description=history)
        else:
            self.party_info.set_info("عميل نقدي", description="بيع نقدي بدون حساب عميل")

    def _refresh_selected_customer(self) -> None:
        cid = self._customer[0]
        if cid is not None:
            row = customers.get_search_row(self.session.con, cid)
            if row is None:
                # Retain the identity; the posting engine must refuse a missing customer.
                self.plate.setPlaceholderText("رقم اللوحة")
                self.party_info.set_info("العميل غير موجود")
            else:
                self._customer = row
                self.customer.refresh_selected_text(row[1])
                self._show_customer_info()
        self._refresh_credit()

    # ---------- Lines: one self-contained row per item, added on pick ----------
    def _add_row(self, item_id: int, kind: str, name: str, *, qty: int = 1, index: int | None = None,
                 settle: bool = True) -> dict:
        row_w = QWidget()
        h = self._line_table.sale_row_layout(row_w)

        num_lbl = muted("")
        num_lbl.setWordWrap(False)
        h.addWidget(num_lbl, 0, Qt.AlignmentFlag.AlignTop)

        item_w = QWidget()
        iv = QVBoxLayout(item_w)
        iv.setContentsMargins(0, 0, 0, 0)
        iv.setSpacing(2)
        name_w = QWidget()
        iw = QHBoxLayout(name_w)
        iw.setContentsMargins(0, 0, 0, 0)
        iw.setSpacing(6)
        ic = QLabel()
        ic.setPixmap(icons.icon(KIND_ICON.get(kind, "inventory"), ICON_MUTED, 16).pixmap(16, 16))
        name_lbl = wrapping_line_label(name)
        iw.addWidget(ic)
        iw.addWidget(name_lbl, 1)
        iv.addWidget(name_w)
        h.addWidget(item_w, 1, Qt.AlignmentFlag.AlignTop)

        dot_btn = dot_pick_dialog.opener_button("—")
        dot_btn.setEnabled(False)
        dot_cell = dot_btn
        if kind == "battery":            # the DOT cell of a battery also hosts its optional warranty button
            dot_cell = QWidget()
            dot_layout = QVBoxLayout(dot_cell)      # stacked: both fit the narrow DOT column unclipped
            dot_layout.setContentsMargins(0, 0, 0, 0)
            dot_layout.setSpacing(2)
            dot_layout.addWidget(dot_btn)
            dot_btn.hide()
        h.addWidget(dot_cell, 0, Qt.AlignmentFlag.AlignTop)

        qty_spin = QSpinBox()
        qty_spin.setRange(1, 100000)
        qty_spin.setValue(qty)
        qty_spin.setButtonSymbols(QSpinBox.ButtonSymbols.NoButtons)
        qty_spin.setAlignment(Qt.AlignmentFlag.AlignCenter)

        def step(delta: int, spin=qty_spin) -> None:
            spin.stepBy(delta)
            self._settle(item_id)

        qty_w = QtyStepper(qty_spin, step)
        minus_btn, plus_btn = qty_w.minus, qty_w.plus
        h.addWidget(qty_w, 1, Qt.AlignmentFlag.AlignTop)

        price_edit = ltr_edit("0.00")
        price_edit.setText(self._tier_price_text(item_id))
        h.addWidget(price_edit, 1, Qt.AlignmentFlag.AlignTop)

        disc_edit = ltr_edit("0.00")
        h.addWidget(disc_edit, 1, Qt.AlignmentFlag.AlignTop)

        tax_lbl = QLabel("—", row_w)
        tax_lbl.setAlignment(Qt.AlignmentFlag.AlignRight | Qt.AlignmentFlag.AlignAbsolute
                             | Qt.AlignmentFlag.AlignVCenter)
        tax_lbl.hide()
        total_lbl = QLabel(ltr(fmt(0)))
        total_lbl.setAlignment(Qt.AlignmentFlag.AlignRight | Qt.AlignmentFlag.AlignAbsolute
                               | Qt.AlignmentFlag.AlignVCenter)
        h.addWidget(total_lbl, 1, Qt.AlignmentFlag.AlignTop)

        del_btn = QPushButton()
        del_btn.setFlat(True)
        del_btn.setIcon(icons.icon("trash", ICON_MUTED, 16))
        del_btn.setFixedSize(30, 30)
        del_btn.setToolTip("حذف الصنف · Ctrl+Delete")
        qty_spin.setToolTip("Ctrl+↑ / Ctrl+↓: التنقل بين الأصناف · Ctrl+Delete: حذف الصنف")
        h.addWidget(del_btn, 0, Qt.AlignmentFlag.AlignTop)

        row = {"widget": row_w, "item_id": item_id, "kind": kind, "name": name,
              "num_lbl": num_lbl, "qty_spin": qty_spin, "price_edit": price_edit,
              "disc_edit": disc_edit, "total_lbl": total_lbl, "tax_lbl": tax_lbl,
              "dot_btn": dot_btn, "lot": None, "lot_id": None, "reason": None, "name_lbl": name_lbl,
              "auto_price": price_edit.text(), "warranty": []}
        if kind == "battery":
            warranty_dialogs.attach_row_button(self, row, dot_layout)
        dot_btn.clicked.connect(lambda _=False, rw=row: self._pick_lot(rw))
        # Settling on every keystroke would rewrite a number while it is still being typed.
        qty_spin.editingFinished.connect(lambda: self._settle(item_id))
        qty_spin.valueChanged.connect(self._on_row_changed)
        price_edit.textChanged.connect(self._on_row_changed)
        disc_edit.textChanged.connect(self._on_row_changed)
        del_btn.clicked.connect(lambda _=False, rw=row: self._remove_row(rw))

        self._line_table.register_sale_row(row_w, tax_lbl)
        position = len(self._rows) if index is None else index
        self._rows.insert(position, row)
        later = self._rows[position + 1]["widget"] if position + 1 < len(self._rows) else None
        for control in (qty_spin, qty_spin.lineEdit(), price_edit, disc_edit, dot_btn, minus_btn, plus_btn, del_btn):
            control.installEventFilter(self)
        self.empty_label.hide()
        # Rows sit before the trailing stretch (always the layout's last item) so they stay stacked at the top.
        # Before the next line, else before the trailing stretch; index 0 is the empty-invoice hint.
        self._rows_container.insertWidget(self._rows_container.indexOf(later) if later is not None
                                          else self._rows_container.count() - 1, row_w)
        self._place_old_goods_rows()
        if settle:
            self._settle(item_id)
        return row

    def set_row_warranty(self, row: dict, entries) -> None:
        warranty_dialogs.set_row_entries(row, entries)

    def _lots_for(self, item_id: int) -> list:
        try:
            return inventory.available_lots(self.session.con, item_id)
        except Exception:                            # noqa: BLE001 - a listing must never block a sale
            return []

    def _settle(self, item_id: int, *, refresh: bool = True) -> bool:
        """Assign one batch per row in row order, as the engine will issue them; True if anything moved."""
        lots = self._lots_for(item_id)
        free = {lot[0]: lot[4] for lot in lots}
        dots = {lot[0]: lot[2] for lot in lots}
        has_dot = any(dots.values())
        # A batch is named on the row when it has a DOT or its own price, so the row sells at that batch's price
        tracked = has_dot or any(any(lot_prices.get(self.session.con, lot_id)) for lot_id in free)
        notes, moved, previous, i = [], False, None, 0
        split_rows: list = []
        while i < len(self._rows):
            row = self._rows[i]
            i += 1
            if row["item_id"] != item_id:
                continue
            old_lot, qty = row["lot"], row["qty_spin"].value()
            if not tracked:
                row["lot"] = None
                self._show_dot(row, None, False)
                moved = self._apply_auto_price(row) or moved
                continue
            if row["lot_id"] is not None and free.get(row["lot_id"], 0) <= 0:
                row["lot_id"], row["reason"] = None, None
                notes.append(f"نفد رصيد الدفعة المختارة لـ«{row['name']}» فعاد الصنف إلى الأقدم تصنيعًا.")
            lot = row["lot_id"] if row["lot_id"] is not None else next((k for k in free if free[k] > 0), None)
            if lot is None or qty > sum(free.values()):   # Short of stock: the engine refuses it at posting
                row["lot"] = None
                self._show_dot(row, None, True)
                moved = self._apply_auto_price(row) or moved
                previous = None
                moved = moved or old_lot is not None
                continue
            take = min(qty, free[lot])
            if take < qty:
                self._set_qty(row, take)
                extra = self._add_row(item_id, row["kind"], row["name"], qty=qty - take, index=i, settle=False)
                split_rows += [row, extra]
                moved = True
            free[lot] -= take
            row["lot"] = lot
            moved = self._apply_auto_price(row) or moved     # Before the merge test, which compares price texts
            moved = moved or old_lot != lot
            if (previous is not None and previous["lot"] == lot and row["lot_id"] is None
                    and previous["lot_id"] is None and not row["disc_edit"].text().strip()
                    and previous["price_edit"].text() == row["price_edit"].text()):
                self._set_qty(previous, previous["qty_spin"].value() + take)
                self._drop_row(row)
                i -= 1
                moved = True
                continue
            previous = row
            shown = row.get("dot_shown")
            if old_lot == lot and shown and shown != dots.get(lot):
                text = f"رمز DOT لدفعة «{row['name']}» صُحّح من {ltr(shown)} إلى {ltr(dots.get(lot) or '—')}."
                notes.append(text)
                draft_ui.flag_row(row, text)
                moved = True
            row["dot_shown"] = dots.get(lot)
            self._show_dot(row, lot, has_dot, dots.get(lot))
        if refresh:
            self._renumber()
            self._on_row_changed()
        if split_rows:
            self._announce_split(split_rows)
        if notes:
            self.notice.show_message(" ".join(dict.fromkeys(notes)), "warn")
        return moved or bool(notes) or bool(split_rows)

    def _announce_split(self, rows: list) -> None:
        """A split is information, not a fault: a brief toast and a hint on the rows it concerns."""
        for row in rows:
            row["widget"].setToolTip("قُسّمت كمية هذا الصنف على دفعات حسب الرصيد المتاح")
        name = rows[0]["name"]
        notify(self, "قُسّمت الكمية على دفعات", f"«{name}» · حسب الرصيد المتاح", level="info")

    @staticmethod
    def _set_qty(row: dict, qty: int) -> None:
        row["qty_spin"].blockSignals(True)
        row["qty_spin"].setValue(qty)
        row["qty_spin"].blockSignals(False)

    @staticmethod
    def _show_dot(row: dict, lot, has_dot: bool, dot: str | None = None) -> None:
        btn = row["dot_btn"]
        btn.setText(ltr(dot) if dot else "—")
        btn.setEnabled(lot is not None and has_dot)
        btn.setToolTip("اختيار دفعة DOT" if btn.isEnabled() else "")
        if row["kind"] == "battery":     # without a usable DOT the cell holds the warranty button alone
            btn.setVisible(btn.isEnabled())

    def _row_stock(self, row: dict) -> tuple[list, dict, int | None]:
        """Lots, what is still free for this row after the rows above it, and the automatic batch."""
        lots = self._lots_for(row["item_id"])
        free = {lot[0]: lot[4] for lot in lots}
        for other in self._rows:
            if other is row:
                break
            if other["item_id"] == row["item_id"] and other["lot"] in free:
                free[other["lot"]] -= other["qty_spin"].value()
        return lots, free, next((k for k in free if free[k] > 0), None)

    def _pick_lot(self, row: dict) -> None:
        lots, free, auto = self._row_stock(row)
        chosen = dot_pick_dialog.pick_lot(self.session, row["item_id"], free, row["lot_id"], auto,
                                          lambda lot: lot_prices.tier_price(self.session.con, row["item_id"], lot,
                                                                            self.tier),
                                          row["reason"], self)
        if chosen is None:
            return
        row["lot_id"], row["reason"] = chosen
        self._settle(row["item_id"])

    def _apply_auto_price(self, row: dict) -> bool:
        """Follow the batch's price at this tier, never over a typed price; True if the price shown changed."""
        if row["price_edit"].text() != row["auto_price"]:
            return False
        cents = lot_prices.tier_price(self.session.con, row["item_id"], row["lot"], self.tier)
        if cents <= 0:
            return False
        shown = row["price_edit"].text()
        row["auto_price"] = f"{cents // 100}.{cents % 100:02d}"
        row["price_edit"].setText(row["auto_price"])
        return row["auto_price"] != shown

    def _tier_price(self, retail, wholesale, super_price):
        return tier_price(self.tier, retail, wholesale, super_price)

    def _tier_price_text(self, item_id: int) -> str:
        try:
            it = items.get(self.session.con, item_id)
        except items.ItemError:
            return "0.00"
        cents = self._tier_price(it.price_retail, it.price_wholesale, it.price_super)
        return f"{cents // 100}.{cents % 100:02d}"

    def _drop_row(self, row: dict) -> None:
        self._rows.remove(row)
        self._rows_container.removeWidget(row["widget"])
        row["widget"].hide()                         # It stays painted until the deferred delete runs
        row["widget"].deleteLater()
        if not self._rows:
            self.empty_label.show()
        self._place_old_goods_rows()

    def _remove_row(self, row: dict) -> None:
        self._drop_row(row)
        self._settle(row["item_id"])                 # The freed stock moves up to the rows below

    def _renumber(self) -> None:
        for i, row in enumerate(self._rows, start=1):
            row["num_lbl"].setText(str(i))

    def _refresh_untaxed_lines(self) -> None:
        for row in self._rows:
            try:
                price = parse_money(row["price_edit"].text())
            except MoneyError:
                price = 0
            try:
                disc = parse_money(row["disc_edit"].text() or "0")
            except MoneyError:
                disc = 0
            row["total_lbl"].setText(ltr(fmt(max(row["qty_spin"].value() * price - disc, 0))))

    def _on_row_changed(self) -> None:
        pieces = sum(row["qty_spin"].value() for row in self._rows)
        self.counters.set_counts(len(self._rows), pieces)
        self._refresh_total()

    def _validate_lines(self) -> tuple[list[SaleLineIn] | None, str | None]:
        """Parse and validate every row. Returns (lines, None) or (None, error)."""
        if not self._rows:
            return None, "أضف صنفًا واحدًا على الأقل قبل الترحيل."
        lines = []
        for i, row in enumerate(self._rows, start=1):
            try:
                unit = parse_money(row["price_edit"].text())
            except MoneyError as e:
                return None, f"الصنف {i} ({row['name']}): السعر: {e}"
            if unit <= 0:
                return None, f"الصنف {i} ({row['name']}): سعر الوحدة يجب أن يكون أكبر من صفر."
            try:
                disc = parse_money(row["disc_edit"].text() or "0")
            except MoneyError as e:
                return None, f"الصنف {i} ({row['name']}): الخصم: {e}"
            qty = row["qty_spin"].value()
            if disc < 0 or disc > qty * unit:
                return None, f"الصنف {i} ({row['name']}): خصم الصنف أكبر من قيمة الصنف."
            lines.append(SaleLineIn(item_id=row["item_id"], qty=qty, unit_price=unit, line_discount=disc,
                                    picks={row["lot"]: qty} if row["lot"] is not None else None,
                                    pick_reason=row["reason"] if row["lot_id"] is not None else None))
        return lines, None

    def subtotal_minor(self) -> int:
        total = 0
        for row in self._rows:
            try:
                price = parse_money(row["price_edit"].text())
            except MoneyError:
                price = 0
            total += row["qty_spin"].value() * price
        return total

    def _line_discount_minor(self) -> int:
        total = 0
        for row in self._rows:
            try:
                total += parse_money(row["disc_edit"].text() or "0")
            except MoneyError:
                pass
        return total

    def _total_or_zero(self) -> int:
        try:
            return self.total_minor()
        except (SaleError, MoneyError):
            return 0

    def total_minor(self) -> int:
        """Gross payable in piasters; never use an invalid VAT preview for payment."""
        if self._tax_enabled:
            if self._tax_error:
                raise SaleError(self._tax_error)
            return self._tax_quote.total if self._tax_quote is not None else 0
        try:
            inv_disc = parse_money(self.invoice_disc.text() or "0")
        except MoneyError:
            inv_disc = 0
        return self.subtotal_minor() - self._line_discount_minor() - inv_disc

    def refresh(self) -> None:
        """Re-read settings and party facts without repricing or changing draft payments."""
        if not self.has_draft() and self._sales_options != sales_options.load(self.session.con):
            self._apply_sales_options()
        self._sync_trade_in_right()
        self._refresh_selected_customer()
        self._refresh_total()
        self.drafts.refresh_badge()

    def _has_discount(self) -> bool:
        """True once a line or the invoice carries a discount; only then is the pre-discount total shown."""
        try:
            return self._line_discount_minor() > 0 or parse_money(self.invoice_disc.text() or "0") > 0
        except MoneyError:
            return bool(self.invoice_disc.text().strip())

    def _refresh_total(self, *_args) -> None:
        enabled = settings.get(self.session.con, "tax.enabled", "0") == "1"
        if enabled != self._tax_enabled:
            self._tax_enabled = enabled
            self.tax_inclusive.blockSignals(True)
            self.tax_inclusive.setChecked(True)
            self.tax_inclusive.blockSignals(False)
        self.no_tax_chip.setVisible(not enabled)
        self.tax_inclusive.setVisible(enabled)
        self.tax_row.setVisible(enabled)
        self.before_tax_row.setVisible(enabled)
        self.discount_caption.setText("الخصم" if enabled else "خصم على الفاتورة")
        self.invoice_disc.setToolTip("خصم إضافي على الفاتورة" if enabled else "")
        self.total_box.caption.setText("الإجمالي شامل\nالقيمة المضافة" if enabled else "الإجمالي النهائي")
        self._line_table.set_sale_tax_visible(enabled, (
            [*((row["widget"], row["tax_lbl"]) for row in self._rows),
             *((row, row.tax_label) for row in self._old_rows())]))
        self._tax_quote = None
        self._tax_error = None
        self.subtotal_label.setText(ltr(fmt(self.subtotal_minor())))
        self.subtotal_row.setVisible(self._has_discount())
        if enabled:
            self.tax_caption.setText("ضريبة القيمة المضافة")
            try:
                discount = parse_money(self.invoice_disc.text() or "0")
                if self._rows:
                    lines, error = self._validate_lines()
                    if error:
                        raise SaleError(error)
                    self._tax_quote = sales.compute_sale_totals(
                        self.session.con, lines, discount,
                        prices_tax_inclusive=self.tax_inclusive.isChecked())
                elif discount != 0:
                    raise SaleError("الخصم أكبر من قيمة الأصناف")
            except (MoneyError, SaleError) as e:
                self._tax_error = str(e)
            self.tax_value.setText("—" if self._tax_error else ltr(fmt(
                self._tax_quote.tax_total if self._tax_quote is not None else 0)))
            self.tax_value.setToolTip(self._tax_error or "")
            quote = self._tax_quote
            self.before_tax_value.setText("—" if self._tax_error else ltr(fmt(
                quote.total - quote.tax_total if quote is not None else 0)))
            for i, row in enumerate(self._rows):
                amounts = quote.lines[i] if quote is not None else None
                row["tax_lbl"].setText(ltr(fmt(amounts.tax_amount)) if amounts is not None else "—")
                row["total_lbl"].setText(ltr(fmt(amounts.payable)) if amounts is not None else "—")
                row["total_lbl"].setToolTip("الإجمالي المستحق بعد جميع الخصومات والضريبة")
            line_discount = self._line_discount_minor()
            self.discount_total.setVisible(bool(line_discount))
            self.discount_total.setText("إجمالي الخصم: " + (
                "—" if self._tax_error else ltr(fmt(line_discount + discount))))
        else:
            self.discount_total.hide()
            self._refresh_untaxed_lines()
            for row in self._rows:
                row["total_lbl"].setToolTip("")
        self._line_table.sync_columns()
        try:
            total = self.total_minor()
        except SaleError:
            self.total_label.setText("—")
        else:
            self.total_label.setText(f"{ltr(fmt(total))} ج.م")
        self._refresh_change()

    def _payment_parts(self, total: int) -> list[tuple]:
        total -= self._old_value()      # old goods settle part of the due; the invoice total is unchanged
        first, second = self._selected_methods()
        if first == "installment" or not self.split_btn.isChecked():
            return [(first, total)]
        if second is None:
            raise sales_rules.SaleRuleError("اختر وسيلة الدفع الثانية أو ألغِ تقسيم الدفع")
        if first == second:
            raise sales_rules.SaleRuleError("لا تتكرر الوسيلة في الفاتورة الواحدة")
        first_text, second_text = self.pay1_amount.text().strip(), self.pay2_amount.text().strip()
        if first_text:
            amount = parse_money(first_text)
        elif second_text:
            amount = total - parse_money(second_text)
        else:
            raise sales_rules.SaleRuleError("حدد مبلغ إحدى وسيلتي الدفع")
        rest = parse_money(second_text) if second_text else total - amount
        if amount <= 0 or rest <= 0 or amount + rest != total:
            raise sales_rules.SaleRuleError("مبالغ الدفع يجب أن تكون موجبة ومجموعها يساوي الإجمالي")
        return [(first, amount), (second, rest)]

    def _cash_due(self) -> int:
        return sum(amount for method, amount in self._payment_parts(self.total_minor()) if method == "cash")

    def _fill_exact_cash(self, *_args) -> None:
        try:
            due = self._cash_due()
        except (MoneyError, SaleError, sales_rules.SaleRuleError):
            return
        if due > 0:
            self.pay1_received.setText(f"{due // 100}.{due % 100:02d}")

    def _refresh_credit(self) -> None:
        credit = bool({"credit", "installment"} & set(self._selected_methods()))
        self.credit_hint.setVisible(credit)
        if not credit:
            return
        cid = self._customer[0]
        if not cid:
            self.credit_hint.setText("البيع الآجل يحتاج عميلًا مسجلًا")
            return
        con = self.session.con
        try:
            customer = customers.get(con, cid)
        except customers.CustomerError as e:
            self.credit_hint.setText(str(e))
            return
        if not customer.active:
            self.credit_hint.setText("العميل موقوف")
            return
        debt = customer_receipts.credit_exposure(con, cid)
        room = customer_receipts.credit_capacity(con, cid, customer.credit_limit)
        available = max(0, room - debt) if room > 0 else 0
        self.credit_hint.setText(f"حد الائتمان: {ltr(fmt(customer.credit_limit))} · المديونية: {ltr(fmt(debt))}"
                                 f"\nالمتاح: {ltr(fmt(available))} ج.م")

    def _refresh_old_summary(self) -> None:
        """State the value received and what is still due, so the old rows never hide the amount to collect."""
        value = self._old_value()
        for row in (self.old_row, self.old_due_row):
            row.setVisible(value > 0)
        if value > 0:
            self.old_value_label.setText(ltr(fmt(value)))
            try:
                self.old_due_label.setText(ltr(fmt(max(self.total_minor() - value, 0))))
            except (MoneyError, SaleError, sales_rules.SaleRuleError):
                self.old_due_label.setText("—")

    def _refresh_change(self, *_args) -> None:
        self._refresh_old_summary()
        try:
            due = self._cash_due()
        except (MoneyError, SaleError, sales_rules.SaleRuleError):
            due = 0
        self._last_cash_due = due
        self.total_box.setEnabled(due > 0)
        self.total_box.setCursor(Qt.CursorShape.PointingHandCursor if due > 0 else Qt.CursorShape.ArrowCursor)
        self.total_box.setToolTip("اضغط لتعبئة النقد المطلوب" if due > 0 else "")
        amounts = []
        if due > 0:
            for step in (10000, 50000):
                up = -(-due // step) * step
                if up != due and up not in amounts:
                    amounts.append(up)
        for i, b in enumerate(self.amount_chips):
            b.setVisible(i < len(amounts))
            if i < len(amounts):
                b.setText(ltr(fmt(amounts[i])))
                b.setProperty("amount", f"{amounts[i] // 100}.{amounts[i] % 100:02d}")
        try:
            received = parse_money(self.pay1_received.text()) if self.pay1_received.text().strip() else due
            self.change_label.setText(ltr(fmt(max(received - due, 0))) if due > 0 else ltr(fmt(0)))
        except MoneyError:
            self.change_label.setText("—")

    def _fail(self, text: str) -> bool:
        self.notice.show_message(text)
        return False

    # ---------- Payment and posting ----------
    def _payments(self, total: int) -> list:
        out = []
        for index, (method, amount) in enumerate(self._payment_parts(total)):
            received = None
            if method == "cash" and self.pay1_received.text().strip():
                received = parse_money(self.pay1_received.text())
            ref = self.pay1_ref if index == 0 else self.pay2_ref
            reference = (ref.text().strip() or None) if method in ("card", "transfer", "wallet") else None
            out.append(sales_rules.Payment(method=method, amount=amount, received=received, reference=reference))
        return out

    def post(self, and_print: bool = False) -> None:
        """Posts through the engine; any refusal is shown and nothing is written."""
        if self._busy:
            return
        self._sync_trade_in_right()
        if self.customer.pending:
            self._fail("اختر العميل من نتائج البحث أو اختر عميل نقدي قبل الاعتماد.")
            return
        # The approval button retains the editor's focus on a mouse click. Validate pending text here.
        for i, row in enumerate(self._rows, start=1):
            spin = row["qty_spin"]
            if not spin.hasAcceptableInput():
                self._fail(f"الصنف {i} ({row['name']}): تحقق من الكمية قبل الاعتماد.")
                spin.setFocus()
                return
        quantity_changed = False
        for row in self._rows:
            spin = row["qty_spin"]
            before = spin.value()
            with QSignalBlocker(spin):
                spin.interpretText()
            quantity_changed = quantity_changed or spin.value() != before
        # Refreshing the quote here would hide a rate change.
        moved = any([self._settle(i, refresh=False) for i in dict.fromkeys(r["item_id"] for r in self._rows)])
        if moved or quantity_changed:
            self._renumber()
            self._on_row_changed()
            self._fail("تغيّر سعر أو كمية أو DOT أو توزيع الدفعات على بعض الأصناف؛ راجع الأصناف ثم اعتمد مرة أخرى.")
            return
        lines, err = self._validate_lines()
        if err:
            self._fail(err)
            return
        warranty_plan, err = warranty_dialogs.plan_for_post(self.session.con, self._rows, date.today().isoformat())
        if err:
            self._fail(err)
            return
        # Asked before any payment or tax check so a refusal there can never hide the question.
        try:
            row_items = [item for row in self._old_rows() if (item := row.read())]
        except old_rules.OldGoodsError as e:
            self._fail(f"تحقق من المدخلات: {e}")
            return
        old_items = row_items
        if not self._old_battery_settled(old_items):
            return
        try:
            enabled = settings.get(self.session.con, "tax.enabled", "0") == "1"
            if enabled != self._tax_enabled:
                self._refresh_total()
                self._fail("تغيّر إعداد الضريبة؛ راجع الإجمالي ثم اعتمد مرة أخرى.")
                return
            basis = self.tax_inclusive.isChecked() if enabled else None
            inv_disc = parse_money(self.invoice_disc.text() or "0")
            quote = sales.compute_sale_totals(self.session.con, lines, inv_disc,
                                              prices_tax_inclusive=basis)
            if enabled and quote != self._tax_quote:
                self._refresh_total()
                self._fail("تغيّر الحساب الضريبي؛ راجع الإجمالي ثم اعتمد مرة أخرى.")
                return
            if old_items:
                old_rules.check_trade_ins(old_items, quote.total)
            payments = self._payments(quote.total)
            odometer = int(self.odometer.text()) if self.odometer.text().strip() else None
        except (MoneyError, ValueError, sales_rules.SaleRuleError, old_rules.OldGoodsError) as e:
            self._fail(f"تحقق من المدخلات: {e}")
            return
        customer = self._customer
        refusal = None
        self._busy = True
        self.post_btn.setEnabled(False)
        try:
            self.posted = sales.post_sale(
                self.session.con, self.session.user, request_key=self._request_key,
                customer_id=customer[0] or None, lines=lines, payments=payments,
                sale_date=self._stamp(), invoice_discount=inv_disc,
                odometer=odometer, vehicle_plate=self.plate.text().strip() or None,
                notes=self.note.text().strip() or None,
                prices_tax_inclusive=basis, expected_totals=quote,
                trade_ins=old_items)
        except (SaleError, sales_rules.SaleRuleError) as e:
            self._refresh_total()
            refusal = getattr(e, "guidance", None)
            if refusal is None:
                refuse(self, f"لم تُرحَّل الفاتورة: {e}", "تعذّر اعتماد الفاتورة")
        except Exception:      # Any unexpected failure: the engine is atomic, so nothing half-written remains
            log.exception("POS sale posting failed unexpectedly")
            refuse(self, UNEXPECTED_POST_FAILURE, "تعذّر اعتماد الفاتورة")
        else:
            on_instalments = self.pay1_method.currentData() == "installment"
            sale_id = self.posted.id
            received = self._old_value()
            warranty_failure = warranty_dialogs.record_posted(self.session, sale_id, warranty_plan, self._request_key)
            self._reset_after_post()
            if warranty_failure:
                self.notice.show_message(warranty_failure, "warn")
            if and_print:
                self._print_posted(sale_id)
            else:
                notify(self, "تم البيع بنجاح", f"رقم الفاتورة: {self.posted.number}" + (
                    f"\nقديم مستلم: {ltr(fmt(received))} ج.م · المطلوب سداده: "
                    f"{ltr(fmt(self.posted.total - received))} ج.م" if received else ""))
            if on_instalments:
                self.contract_needed.emit(sale_id)
        finally:
            self._busy = False
            self.post_btn.setEnabled(True)
        if refusal is not None:
            self._explain(refusal)

    def _old_battery_settled(self, old_items: list) -> bool:
        """Before posting a sold battery with no old battery recorded, ask once; False stops the post."""
        first, second = self._selected_methods()
        if ({"credit", "installment"} & {first, second}
                or not any(r["kind"] == "battery" for r in self._rows)
                or any(i.category == "battery" for i in old_items)):
            return True
        answer = ask_forgotten_old_battery(self)
        if answer == "register" and self._can_trade_in:
            self.request_old_row("battery")
        elif answer == "register":
            # Asking never grants valuation: the sale waits until a manager or an authorised user records the old goods.
            self.notice.show_message("تقييم القديم للمدير فقط؛ لا يُعتمد البيع حتى يسجّله مدير أو مستخدم مخوّل بالتقييم.",
                                     "warn")
        return answer == "none"

    def _explain(self, refusal) -> None:
        """Refusal goes to the central dialog only; focus then returns to the quantity at fault."""
        self.notice.show_message("")
        show_guidance(self, refusal)
        same = [row for row in self._rows if row["item_id"] == refusal.item_id]
        at_line = self._rows[refusal.line - 1] if refusal.line and refusal.line <= len(self._rows) else None
        row = at_line if at_line is not None and at_line["item_id"] == refusal.item_id else (
            same[0] if len(same) == 1 else None)
        if row is not None:
            row["qty_spin"].setFocus()
            row["qty_spin"].selectAll()

    def _print_posted(self, sale_id: int) -> None:
        """A failed print never undoes a posted invoice; it is reprinted from the sales screen."""
        from morv.infra import sale_view, shop
        from morv.ui import printing
        try:
            shop_data = shop.load(self.session.con)
            saved = sale_view.get_sale(self.session.con, sale_id)
            where = printing.send(shop_data, printing.sale_document(saved, shop_data))
        except (printing.PrintError, LookupError) as e:
            self.notice.show_message(f"رُحِّلت الفاتورة ولم تُطبع: {e}")
            return
        notify(self, "تم البيع وأُرسلت الفاتورة إلى الطابعة", f"رقم الفاتورة: {saved.number} · {where}")

    def _reset_after_post(self) -> None:
        self._request_key = uuid.uuid4().hex
        for row in list(self._rows):
            self._drop_row(row)
        self.tax_inclusive.blockSignals(True)
        self.tax_inclusive.setChecked(True)
        self.tax_inclusive.blockSignals(False)
        self.empty_label.show()
        self.odometer.clear()
        self.plate.clear()
        self.note.clear()
        self.party_tabs.show_details(False)
        self.invoice_disc.clear()
        self.pay1_amount.clear()
        self.pay1_received.clear()
        self.pay1_ref.clear()
        self.pay2_ref.clear()
        self.pay2_method.setCurrentIndex(0)
        self.pay2_amount.clear()
        self.split_btn.setChecked(False)
        self._clear_old_goods()
        self._apply_sales_options()
        self._pick_customer(CASH_CUSTOMER)
        self.number_edit.setText(sales.next_number_preview(self.session.con))
        self._stamp()
        self._on_row_changed()
        self.drafts.drop()
        self.item_search.setFocus()

    def has_draft(self) -> bool:
        return bool(
            self._rows
            or self._customer[0] is not None
            or self.customer.pending
            or self.tier != self._sales_options.price_tiers[0]
            or self.pay1_method.currentData() != self._sales_options.payment_methods[0]
            or self.split_btn.isChecked()
            or self._has_old_goods()
            or (self._tax_enabled and not self.tax_inclusive.isChecked())
            or any(widget.text().strip() for widget in (
                self.note, self.plate, self.odometer,
                self.invoice_disc, self.pay1_received,
                self.pay1_amount, self.pay2_amount,
                self.pay1_ref, self.pay2_ref,
            ))
        )

    def cancel_invoice(self) -> None:
        if not confirm_discard_invoice(
                self, dirty=self.has_draft(), busy=self._busy, suspend=self.drafts.suspender()):
            return
        self._reset_after_post()
        self.notice.show_message("")
        self.cancelled.emit()
