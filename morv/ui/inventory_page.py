"""Stock screen tabs: items, lots and stocktake."""
from PySide6.QtCore import Qt, QTimer
from PySide6.QtWidgets import (QAbstractItemView, QCheckBox, QComboBox, QDialog, QHBoxLayout, QLineEdit, QPushButton, QSpinBox, QTableWidget, QTableWidgetItem, QTabWidget,
                               QVBoxLayout, QWidget)

from morv.core import brand_catalog, item_kinds, tire_catalog, validate
from morv.core.money import MoneyError, fmt, parse_money
from morv.core.text import ltr, norm_ar
from morv.infra import inventory, items, settings, users
from morv.infra.items import Item
from morv.ui import item_form, tokens
from morv.ui.adaptive_layout import AdaptiveFields, AdaptiveTableColumns, FoldedFields, PackedFields
from morv.ui.defective_page import DefectivePage, can_view as can_view_defective
from morv.ui.old_goods_page import OldGoodsPage, can_view as can_view_old_goods
from morv.ui.listpage import ListPage
from morv.ui.notifications import notify
from morv.ui.modal import Modal
from morv.ui.stock_pages import LotsPage, StockPage
from morv.ui.widgets import (Notice, ask, field, ltr_edit, muted, muted_icon, primary_button,
                             search_completer, searchable_edit, ScrollSettler)


OLD_GOODS_TITLE = "المخزون القديم"


class InventoryPage(QWidget):
    def __init__(self, session):
        super().__init__()
        self._session = session
        self.lots_tab: "LotsPage | None" = None
        self.stock_tab: "StockPage | None" = None
        self.defective_tab: "DefectivePage | None" = None
        self.old_goods_tab: "OldGoodsPage | None" = None
        lay = QVBoxLayout(self)
        lay.setContentsMargins(24, 16, 24, 16)
        self.tabs = QTabWidget()
        self.items_tab = ItemsPage(session)
        self.tabs.addTab(self.items_tab, muted_icon("inventory"), "الأصناف")
        # Lots and stock tabs are built on first selection to avoid blocking startup.
        self.tabs.addTab(QWidget(), muted_icon("calendar"), "الدفعات (DOT)")
        self.tabs.addTab(QWidget(), muted_icon("check"), "الجرد والتسويات")
        if can_view_defective(session):
            self.tabs.addTab(QWidget(), muted_icon("alert"), "المخزون المعيب")
        if can_view_old_goods(session):
            self.tabs.addTab(QWidget(), muted_icon("inventory"), OLD_GOODS_TITLE)
        self.tabs.currentChanged.connect(self._refresh_tab)
        lay.addWidget(self.tabs)

    def refresh(self) -> None:
        page = self.tabs.currentWidget()
        page.refresh() if hasattr(page, "refresh") else page.reload()

    def _refresh_tab(self, index: int) -> None:
        # Build lazy tabs on first access; guard against re-entrant signal during insertTab.
        if index == 1 and self.lots_tab is None:
            self.tabs.currentChanged.disconnect(self._refresh_tab)
            self.lots_tab = LotsPage(self._session)
            self.tabs.removeTab(1)
            self.tabs.insertTab(1, self.lots_tab, muted_icon("calendar"), "الدفعات (DOT)")
            self.tabs.setCurrentIndex(1)
            self.tabs.currentChanged.connect(self._refresh_tab)
            return
        if index == 2 and self.stock_tab is None:
            self.tabs.currentChanged.disconnect(self._refresh_tab)
            self.stock_tab = StockPage(self._session)
            self.tabs.removeTab(2)
            self.tabs.insertTab(2, self.stock_tab, muted_icon("check"), "الجرد والتسويات")
            self.tabs.setCurrentIndex(2)
            self.tabs.currentChanged.connect(self._refresh_tab)
            return
        if index >= 3 and self.old_goods_tab is None and self.tabs.tabText(index) == OLD_GOODS_TITLE:
            self.tabs.currentChanged.disconnect(self._refresh_tab)
            self.old_goods_tab = OldGoodsPage(self._session)
            self.tabs.removeTab(index)
            self.tabs.insertTab(index, self.old_goods_tab, muted_icon("inventory"), OLD_GOODS_TITLE)
            self.tabs.setCurrentIndex(index)
            self.tabs.currentChanged.connect(self._refresh_tab)
            return
        if index == 3 and self.defective_tab is None:
            self.tabs.currentChanged.disconnect(self._refresh_tab)
            self.defective_tab = DefectivePage(self._session)
            self.tabs.removeTab(3)
            self.tabs.insertTab(3, self.defective_tab, muted_icon("alert"), "المخزون المعيب")
            self.tabs.setCurrentIndex(3)
            self.tabs.currentChanged.connect(self._refresh_tab)
            return
        page = self.tabs.currentWidget()
        if page is not self.items_tab:
            page.reload()


class ItemsPage(ListPage):
    cache_column_widths = True
    title = "الأصناف والمخزون"
    add_label = "صنف جديد"
    search_placeholder = "الاسم، الكود، المقاس (205/55R16) أو الباركود (F2)"
    filters_as_dropdown = True
    filters = [("all", "الكل"), *item_kinds.PLURALS.items(), ("inactive", "الموقوفة")]
    row_icon = staticmethod(lambda r: r[1])      # an item kind key
    columns = [
        ("الصنف", lambda r: r[3]),
        ("النوع", lambda r: items.KINDS[r[1]]),
        ("الكود", lambda r: ltr(r[2])),
        ("المواصفة", lambda r: ltr(r[4]) if r[4] else "—"),
        ("قطاعي", lambda r: ltr(fmt(r[5]))),
        ("جملة", lambda r: ltr(fmt(r[6]))),
        ("جملة الجملة", lambda r: ltr(fmt(r[7]))),
        ("حد الطلب", lambda r: "—" if r[1] == "service" else ltr(str(r[8]))),
    ]

    def __init__(self, session):
        super().__init__(session)
        self.search.returnPressed.connect(self.scan_enter)

    def can_edit(self) -> bool:
        return self.session.can("items.manage")

    def fetch(self, con, query, filter_key, offset):
        kind = filter_key if filter_key in items.KINDS else None
        return items.search(con, query, kind=kind, only_inactive=filter_key == "inactive", offset=offset)

    def total(self) -> str:
        return f"{items.count(self.session.con)} صنف نشط"

    def scan_enter(self) -> None:
        it = items.by_barcode(self.session.con, self.search.text())
        if it:
            self.show_preview_id(it.id)

    def build_preview(self, row_id: int) -> None:
        it = items.get(self.session.con, row_id)
        self.heading(it.name, f"{items.KINDS[it.kind]} · {ltr(it.code)}" + ("" if it.active else " · موقوف"))
        if it.kind != "service":
            metrics = [("الرصيد", ltr(str(inventory.on_hand(self.session.con, it.id)))),
                       ("حد الطلب", ltr(str(it.min_qty)))]
            if self.session.can_see_cost():
                metrics.append(("القيمة الدفترية", ltr(fmt(inventory.book_value(self.session.con, it.id)))))
            self.summary_metrics(metrics)
        self.summary_section("الأسعار", "cash")
        self.summary_metrics([
            ("قطاعي", ltr(fmt(it.price_retail))),
            ("جملة", ltr(fmt(it.price_wholesale))),
            ("جملة الجملة", ltr(fmt(it.price_super))),
        ])
        details = []
        if it.barcode:
            details.append(("الباركود", ltr(it.barcode)))
        if it.brand:
            details.append(("الماركة", it.brand + (f" · {it.model}" if it.model else "")))
        labels = {f.key: f for f in items.fields(self.session.con, it.kind)}
        for key, val in it.attrs.items():
            f = labels.get(key)
            if not f:
                continue
            shown = "نعم" if f.ftype == "bool" else (ltr(val) if any(ch.isascii() and ch.isalnum() for ch in val) else val)
            details.append((f.label, shown))
        if it.notes:
            details.append(("ملاحظات", it.notes))
        if details:
            self.summary_section("بيانات الصنف", it.kind)
            self.summary_details(details)
        if it.kind != "service":
            self.summary_note("تفاصيل الدفعات وDOT في تبويب «الدفعات (DOT)».")
        if self.can_edit():
            self.record_feature_actions([
                ("inventory.item.edit", "تعديل", lambda: self.open_dialog(it.id), "edit"),
                ("inventory.item.toggle", "إيقاف" if it.active else "تفعيل",
                 lambda: self.toggle_active(it), "fa6-lock"),
            ], compact=True, spaced_icons=True)

    def toggle_active(self, it: Item) -> None:
        verb = "إيقاف" if it.active else "تفعيل"
        if ask(self, verb, f"{verb} الصنف «{it.name}»؟" + (" لن يظهر في البيع." if it.active else ""), danger=it.active):
            items.set_active(self.session.con, self.session.user, it.id, not it.active)
            self.reload(keep_id=it.id)
            notify(self, f"تم {verb} الصنف", it.name)

    def open_dialog(self, row_id):
        if not self.can_edit():
            return
        dlg = ItemDialog(self.session, items.get(self.session.con, row_id) if row_id else None, self)
        if dlg.exec() == QDialog.DialogCode.Accepted:
            self.reload(keep_id=dlg.saved.id)
            notify(self, "تم حفظ بيانات الصنف بنجاح")


class ItemDialog(Modal):
    release_on_close = True

    def __init__(self, session, it: Item | None, parent=None):
        super().__init__("تعديل صنف" if it else "صنف جديد", parent, size="medium")
        self.session, self.it, self.saved = session, it, None
        kinds = QHBoxLayout()
        kinds.addWidget(muted("نوع الصنف"))
        self.kind_buttons = {}
        for k, label in items.KINDS.items():
            b = QPushButton(label)
            b.setCheckable(True)
            b.setObjectName("segment")
            b.clicked.connect(lambda _c=False, kk=k: self.set_kind(kk))
            self.kind_buttons[k] = b
            kinds.addWidget(b)
        kinds.addStretch(1)
        self.body.addLayout(kinds)
        self.fields_box = QWidget()
        self.body.addWidget(self.fields_box)
        self.widgets: dict = {}
        self._labels: dict = {}
        self.fold_toggle = None
        self._vat_enabled = settings.get(session.con, "tax.enabled", "0") == "1"
        self._vat_editable = self._vat_enabled and users.is_active_manager(session.con, session.user)
        self.tax_treatment = self.tax_rate = None
        self._tax_exceptional = False
        self.add_footer("حفظ", self.save)
        self._verify_timer = QTimer(self)
        self._verify_timer.setSingleShot(True)
        self._verify_timer.setInterval(0)
        self._verify_timer.timeout.connect(self._settle_layout)
        self.set_kind(it.kind if it else "tire")
        if it:
            for b in self.kind_buttons.values():
                b.setEnabled(False)      # Kind is fixed once created

    def _build_editor(self, fld, kind: str, price_ok: bool) -> None:
        it = self.it
        label = fld.label + (" *" if fld.required else "")
        current = ""
        if it:
            current = getattr(it, fld.key, None) if fld.key in items.FIXED_KEYS else it.attrs.get(fld.key, "")
            if fld.key.startswith("price_"):
                current = fmt(current) if current else ""
            current = "" if current is None else str(current)
        # An example is only a hint: it is marked as one and never saved as data.
        example = item_form.example(kind, fld.key, fld.example)
        hint = f"مثال: {example}" if example else ""
        if kind == "tire" and fld.key == "size":
            w = searchable_edit(sorted(self._tyre_catalog), tire_catalog.size_search_key, hint)
            w.setText(current)
            w.textChanged.connect(self._suggest)
            w.textEdited.connect(self._suggest_category)
            w.completer().activated[str].connect(self._suggest_category)
        elif fld.key == "brand" and kind != "service":
            w = searchable_edit(self._brands, norm_ar, hint, ltr=False, value_key=brand_catalog.search_key)
            w.setText(current)
            w.textChanged.connect(self._suggest)
            w.textEdited.connect(self._brand_edited)
            w.completer().activated[str].connect(self._brand_edited)
        elif fld.key in ("brand_country", "origin"):
            w = searchable_edit(self._countries, norm_ar, hint, ltr=False)
            w.setText(current)
            w.textEdited.connect(lambda _text, key=fld.key: self._manual.add(key))
            w.completer().activated[str].connect(lambda _text, key=fld.key: self._manual.add(key))
        elif fld.ftype == "sel":
            w = QComboBox()
            options = list(fld.options)
            if kind == "tire" and fld.key == "cat" and current in tire_catalog.LEGACY_CATEGORIES:
                options.append(current)
            w.addItem("")
            w.addItems(options)
            if kind == "tire" and fld.key == "cat":
                w.setEditable(True)
                w.setInsertPolicy(QComboBox.InsertPolicy.NoInsert)
                completer = search_completer(w, options, norm_ar)
                w.setCompleter(completer)
                w.lineEdit().textEdited.connect(self._category_edited)
                w.activated.connect(self._category_edited)
                completer.activated[str].connect(self._category_edited)
            if current in options:
                w.setCurrentText(current)
            w.currentTextChanged.connect(self._suggest)
        elif fld.ftype == "bool":
            w = QCheckBox(label)
            w.setChecked(current == "1")
        elif fld.key == "min_qty":
            w = QSpinBox()
            w.setObjectName("stepper")
            w.setRange(0, items.MAX_MIN_QTY)
            w.setValue(int(current or 0))
        elif fld.ftype in ("num", "size") or fld.key in ("code", "barcode"):
            w = ltr_edit(hint, submit=fld.key == "barcode")     # a scanner's trailing Enter must not save the card
            w.setText(current)
            w.textChanged.connect(self._suggest)
        else:
            w = QLineEdit(current)
            w.setPlaceholderText(hint)
            w.textChanged.connect(self._suggest)
        if fld.key.startswith("price_") and not price_ok:
            w.setEnabled(False)
        if fld.key in ("name", "code"):
            w.setToolTip("يُقترح تلقائيًا عند تركه فارغًا، ويمكن تعديله يدويًا.")
        self.widgets[fld.key] = w
        self._labels[fld.key] = label

    def _cells(self, keys) -> list:
        """(key, cell, compact) per key; a checkbox sits in a natural-width cell the height of a field row."""
        out = []
        for k in keys:
            editor = self.widgets[k]
            if isinstance(editor, QCheckBox):
                cell = QWidget()
                lay = QVBoxLayout(cell)
                lay.setContentsMargins(0, 0, 0, 0)
                lay.addStretch(1)
                lay.addWidget(editor)
                editor.setMinimumHeight(tokens.LAYOUT["form_input_min_height"])
                out.append((k, cell, True))
            else:
                cell = field(self._labels[k], editor)
                if k in item_form.MAXIMUM_WIDTH:
                    cell.setMaximumWidth(item_form.MAXIMUM_WIDTH[k])
                out.append((k, cell, False))
        return out

    @staticmethod
    def _spec(cells) -> tuple:
        wanted = {c: item_form.MINIMUM_WIDTH[k] for k, c, _x in cells if k in item_form.MINIMUM_WIDTH}
        return [c for _k, c, _x in cells], {"minimums": wanted, "compact": [c for _k, c, x in cells if x]}

    def _rows(self, cells, width) -> int:
        fields, kw = self._spec(cells)
        for cell in fields:
            cell.ensurePolished()      # natural widths are only the styled ones once the theme has been applied
        return len(PackedFields.rows_for(fields, width, **kw)) if cells else 0

    def _fit_count(self, cells, width, used, *, minimum=0) -> int:
        for count in range(len(cells), minimum, -1):
            if used + self._rows(cells[:count], width) <= item_form.ROW_BUDGET:
                return count
        return minimum

    def _pack(self, cells):
        if not cells:
            return None
        fields, kw = self._spec(cells)
        return PackedFields(fields, **kw)

    def set_kind(self, kind: str) -> None:
        self.kind = kind
        for k, b in self.kind_buttons.items():
            b.setChecked(k == kind)
        self.widgets, self._labels = {}, {}
        self._category_manual = self.it is not None
        self._tyre_catalog = items.tyre_catalog(self.session.con) if kind == "tire" else {}
        self._brands = items.brand_choices(self.session.con, kind)
        self._known_brands = {norm_ar(b) for b in self._brands}
        self._countries = items.country_choices(self.session.con)
        self._auto, self._manual = {}, set()      # filled from the brand list / typed or chosen by the user
        price_ok = self.session.can("items.prices")
        visible = {fld.key: fld for fld in items.visible_fields(self.session.con, kind)}
        layout_plan = item_form.plan(visible.values(), kind)
        for key in (*layout_plan.specs, *layout_plan.identity, *layout_plan.group, *layout_plan.prices,
                    *layout_plan.everyday, *layout_plan.popular, *layout_plan.folded):
            self._build_editor(visible[key], kind, price_ok)
        self._plan, self._grouped, self._has_group = layout_plan, True, False
        self._required_keys = {k for k, fld in visible.items() if fld.required}
        origin = self.widgets.get("origin")
        self._origin_hint = origin.placeholderText() if origin is not None else ""
        self._tax_region = self._add_tax_fields() if self._vat_enabled else None
        self._arrange()

    def _arrange(self, *, expanded=None) -> None:
        """Place the built editors in regions; the same editors move, so nothing typed is lost."""
        layout_plan = self._plan
        old = self.fields_box
        self.fields_box = QWidget()
        f = QVBoxLayout(self.fields_box)
        f.setContentsMargins(0, 0, 0, 0)
        f.setSpacing(tokens.LAYOUT["form_row_gap"])
        self.fold_toggle = None
        width = self.width() - 46      # the modal body margins and the scroll frame, as the packed rows really get
        lead = self._cells([*layout_plan.specs, *layout_plan.identity])
        group = self._cells(layout_plan.group)
        prices = self._cells(layout_plan.prices)
        extras = self._cells([*layout_plan.everyday, *layout_plan.popular])
        row_height = max((c.sizeHint().height() for _k, c, compact in lead + group + prices if not compact), default=0)
        used = self._rows(lead, width) + self._rows(group, width) + self._rows(prices, width)
        countries_spare, kept = [], len(layout_plan.everyday)
        if group and not self._grouped:
            # Measured after showing: a scroll bar narrowed the form and the group pushed required fields out.
            lead, countries_spare, group = self._ungroup(lead, group)
            used = self._rows(lead, width) + self._rows(prices, width)
        elif group and used + self._rows(extras[:kept], width) > item_form.ROW_BUDGET:
            # The fixed height wins. The brand group stays together when it alone fits; the everyday extras
            # then move to the extra data, otherwise the brand returns to the lead fields and its countries move.
            if used <= item_form.ROW_BUDGET:
                kept = 0
            else:
                lead, countries_spare, group = self._ungroup(lead, group)
                used = self._rows(lead, width) + self._rows(prices, width)
        shown = self._fit_count(extras, width, used, minimum=kept)
        used += self._rows(extras[:shown], width)
        spare = [*countries_spare, *extras[shown:], *self._cells([k for k in layout_plan.folded if k != "notes"])]
        notes = self._cells([k for k in layout_plan.folded if k == "notes"])
        promoted_count = self._fit_count(spare, width, used)
        promoted, spare = spare[:promoted_count], spare[promoted_count:]
        used += self._rows(promoted, width)
        main_notes = notes if notes and used + self._rows(notes, width) <= item_form.ROW_BUDGET else []
        if main_notes:
            used += self._rows(main_notes, width)
            notes = []
        for _k, cell, compact in lead + group + prices + extras[:shown] + promoted + spare:
            if compact:
                cell.setMinimumHeight(row_height)
        self._has_group = bool(group)
        self._regions, self._required_regions = [], []
        for cells, required in ((lead, True), (prices, True), (group, True), (extras[:shown], False),
                                (promoted, False), (main_notes, False)):
            region = self._pack(cells)
            if region:
                f.addWidget(region)
                region.reflowed.connect(self._verify_timer.start)
                self._regions.append(region)
                if required:
                    self._required_regions.append(region)
        parts = [self._tax_region] if self._tax_region is not None else []
        parts += [p for p in (self._pack(spare), self._pack(notes)) if p]
        if parts:
            kept = [k for k in (*layout_plan.popular, *layout_plan.folded, *layout_plan.group) if k in {c[0] for c in spare + notes}]
            filled = any(self._value(k) not in ("", "0") for k in kept)
            folded = FoldedFields("إظهار البيانات الإضافية", parts,
                                  expanded=filled or self._tax_exceptional if expanded is None else expanded)
            folded.toggled.connect(self.request_content_fit)
            self.fold_toggle = folded.toggle
            f.addWidget(folded)
        # Rows the kind does not use stay empty so every kind opens at the same height; opening the extras
        # gives that room to them.
        pad = QWidget()
        self._pad, self._row_step = pad, row_height + tokens.LAYOUT["form_row_gap"]
        unused_height = max(0, item_form.ROW_BUDGET - used) * self._row_step
        # Keep the native stepper's height allowance even when its field is not displayed.
        if "min_qty" not in {k for k, _cell, _compact in lead + group + prices + extras[:shown] + promoted}:
            stepper = QSpinBox()
            stepper.setObjectName("stepper")
            stepper.setRange(0, 100000)
            stepper.ensurePolished()
            regular = QLineEdit()
            regular.ensurePolished()
            unused_height += max(0, stepper.sizeHint().height() - regular.sizeHint().height())
        # An empty fold has no action, but its row still belongs to the stable form height.
        if not parts:
            toggle_measure = QCheckBox("إظهار البيانات الإضافية")
            toggle_measure.ensurePolished()
            unused_height += toggle_measure.sizeHint().height() + f.spacing()
        self._pad_extra = unused_height - max(0, item_form.ROW_BUDGET - used) * self._row_step
        pad.setFixedHeight(unused_height)
        f.addWidget(pad)
        if self.fold_toggle is not None:
            self.fold_toggle.toggled.connect(lambda expanded: pad.setVisible(not expanded))
            pad.setVisible(not self.fold_toggle.isChecked())
        self.body.replaceWidget(old, self.fields_box)
        old.hide()
        old.deleteLater()
        self._suggest()
        self.request_content_fit()

    def _ungroup(self, lead, group):
        """Brand and any required country join the lead fields; optional countries wait in the extra data."""
        keep = [c for c in group if c[0] == "brand" or c[0] in self._required_keys]
        return lead + keep, [c for c in group if c not in keep], []

    def _settle_layout(self) -> None:
        """Fit the fixed height and the brand group to the rows the packed regions really took."""
        if not self.isVisible() or not self._regions:
            return
        required = sum(len(r.placed_rows) for r in self._required_regions)
        if self._has_group and self._grouped and required > item_form.REQUIRED_ROWS \
                and self.scroll.verticalScrollBar().maximum() > 0:
            self._grouped = False
            self._arrange(expanded=self.fold_toggle.isChecked() if self.fold_toggle else None)
            return
        rows = sum(len(r.placed_rows) for r in self._regions)
        self._pad.setFixedHeight(self._pad_extra + max(0, item_form.ROW_BUDGET - rows) * self._row_step)
        self.request_content_fit()

    def _add_tax_fields(self):
        self.tax_treatment = QComboBox()
        general = None
        try:
            general = int(settings.get(self.session.con, "tax.rate", ""))
        except ValueError:
            pass
        standard = "خاضع للضريبة" + (f" ({fmt(general)}%)" if general is not None and general >= 0 else "")
        for key, label in (("standard", standard), ("special", "خاضع بنسبة خاصة"),
                           ("exempt", "معفى من الضريبة"), ("zero", "خاضع بنسبة صفر")):
            self.tax_treatment.addItem(label, key)
        treatment = (self.it.tax_treatment if self.it else None) or "standard"
        if treatment == "standard" and self.it and self.it.tax_rate is not None:
            treatment = "special"
        self._tax_exceptional = treatment != "standard"      # an exception stays visible when editing
        self.tax_treatment.setCurrentIndex(self.tax_treatment.findData(treatment))
        self.tax_rate = ltr_edit("مثال: 5")
        if self.it and self.it.tax_rate is not None:
            self.tax_rate.setText(fmt(self.it.tax_rate))
        self.tax_treatment.setEnabled(self._vat_editable)
        self.tax_rate.setEnabled(self._vat_editable)
        self.tax_rate.setToolTip("للمدير فقط.")
        rate_field = field("النسبة الخاصة (%)", self.tax_rate)
        region = AdaptiveFields([field("المعاملة الضريبية", self.tax_treatment), rate_field],
                                minimum_width=150, max_columns=2)
        combo, rate = self.tax_treatment, self.tax_rate

        def refresh(*_args):
            visible = combo.currentData() == "special"
            rate.setVisible(visible)
            rate_field.setVisible(visible)
            self.request_content_fit()

        combo.currentIndexChanged.connect(refresh)
        refresh()
        return region

    def _category_edited(self, *_args) -> None:
        self._category_manual = True

    def _suggest_category(self, value: str) -> None:
        category = self.widgets.get("cat")
        if self._category_manual or category is None:
            return
        try:
            size = validate.tire_size(value)["size"]
        except validate.ValidationError:
            category.setCurrentText("")
            return
        suggestion = tire_catalog.suggested_category(size, self._tyre_catalog.get(size, {}))
        category.setCurrentText(suggestion)

    def _brand_edited(self, text: str) -> None:
        """Offer the brand's known countries; fill only its own, never over a typed or saved value."""
        known = norm_ar(text) in self._known_brands
        saved_country, saved_origins = items.brand_history(self.session.con, self.kind, text) if known else ("", [])
        entry = brand_catalog.find(self.kind, text)
        listed = list(entry.made_in) if entry else []
        offered = [*dict.fromkeys([*saved_origins, *listed])]
        origin = self.widgets.get("origin")
        if origin is not None:
            origin.setPlaceholderText(f"المنطقة (ليست بلدًا): {entry.region}" if entry and entry.region
                                      else self._origin_hint)
            origin.completer().set_values([*offered, *(c for c in self._countries if c not in offered)])
        editor = self.widgets.get("brand_country")
        if editor is None or "brand_country" in self._manual:
            return
        value = saved_country or (entry.brand_country if entry else "")
        if editor.text().strip() in ("", self._auto.get("brand_country", "")):
            editor.setText(value)
            self._auto["brand_country"] = value

    def _value(self, key: str) -> str:
        w = self.widgets.get(key)
        if w is None:
            return ""
        if isinstance(w, QComboBox):
            return w.currentText()
        if isinstance(w, QCheckBox):
            return "1" if w.isChecked() else ""
        if isinstance(w, QSpinBox):
            return str(w.value())
        return w.text()

    def suggestions(self) -> tuple[str, str]:
        attrs = {k: self._value(k) for k in ("size", "li", "si", "ah")}
        if attrs.get("size"):
            try:
                attrs["size"] = validate.tire_size(attrs["size"])["size"]
            except validate.ValidationError:
                pass
        name = validate.suggest_item_name(self.kind, self._value("brand"), self._value("model"), attrs)
        code = validate.suggest_item_code(self.kind, self._value("brand"), attrs, items.next_seq(self.session.con, self.kind))
        return name, code

    def _suggest(self, *_args) -> None:
        if "name" not in self.widgets:
            return
        name, code = self.suggestions()
        self.widgets["name"].setPlaceholderText(name or "اسم الصنف كما يظهر في الفاتورة")
        if "code" in self.widgets:
            self.widgets["code"].setPlaceholderText(code)

    def _stored(self, key: str) -> str:
        """Value of a fixed field; one not on the form (hidden by settings) keeps its stored value."""
        if key in self.widgets:
            return self._value(key)
        stored = getattr(self.it, key, None) if self.it else None
        return "" if stored is None else str(stored)

    def save(self) -> None:
        prices = []
        for k in ("price_retail", "price_wholesale", "price_super"):
            if k not in self.widgets:
                prices.append(getattr(self.it, k) if self.it else 0)
                continue
            try:
                prices.append(parse_money(self._value(k)) if self._value(k).strip() else 0)
            except MoneyError as e:
                self.notice.show_message(f"السعر: {e}")
                return
        name, code = self.suggestions()
        attrs = {k: self._value(k) for k in self.widgets if k not in items.FIXED_KEYS}
        it = Item(self.it.id if self.it else None, self.kind, self._value("code").strip() or code,
                  self._value("name").strip() or name, self._stored("barcode"), self._stored("brand"),
                  self._stored("model"), *prices, int(self._stored("min_qty") or 0), self._stored("notes"), True, attrs)
        if self._vat_editable and self.tax_treatment is not None:
            treatment = self.tax_treatment.currentData()
            special = treatment == "special"
            treatment = "standard" if special else treatment
            if special and not self.tax_rate.text().strip():
                self.notice.show_message("أدخل النسبة الخاصة أو اختر «خاضع للضريبة» بالنسبة العامة.")
                return
            try:
                rate = parse_money(self.tax_rate.text()) if special else None
            except MoneyError as e:
                self.notice.show_message(f"نسبة الضريبة: {e}")
                return
            # Do not submit unchanged tax fields on an ordinary item edit.
            previous = ((self.it.tax_treatment or "standard"), self.it.tax_rate) if self.it else ("standard", None)
            if (treatment, rate) != previous:
                it.tax_treatment, it.tax_rate = treatment, rate
        try:
            if self.it:
                self.saved = items.update(self.session.con, self.session.user, it, loaded_min=self.it.min_qty)
            else:
                self.saved = items.create(self.session.con, self.session.user, it)
        except items.ItemError as e:
            self.notice.show_message(str(e))
            return
        self.accept()


class ItemFieldsTab(QWidget):
    COLS = ["الحقل", "مثال", "إظهار", "إلزامي", "في الطباعة", "فلتر بحث"]
    CONTROLS = {2: ("إظهار", "eye"), 3: ("إلزامي", "alert"),
                4: ("طباعة", "printer"), 5: ("بحث", "search")}

    def __init__(self, session):
        super().__init__()
        self.session = session
        self._loading = False
        self._loaded_kind = None
        lay = QVBoxLayout(self)
        lay.setContentsMargins(0, 0, 0, 0)
        lay.setSpacing(tokens.LAYOUT["pane_gap"])
        self.hint = muted("عرض فقط — تعديل الحقول يتطلب صلاحية إدارة الأصناف.")
        self.hint.hide()
        lay.addWidget(self.hint)
        top = QHBoxLayout()
        top.setSpacing(tokens.LAYOUT["page_back_gap"])
        self.kind = QComboBox()
        for k, label in (("common", "مشترك"), *items.KINDS.items()):
            self.kind.addItem(label, k)
        top.addWidget(muted("مجموعة الحقول"))
        top.addWidget(self.kind)
        top.addStretch(1)
        self.add_btn = primary_button("إضافة حقل مخصص", "plus")
        self.add_btn.clicked.connect(self.add_custom)
        top.addWidget(self.add_btn)
        lay.addLayout(top)
        self.table = QTableWidget(0, len(self.COLS))
        self.table.setHorizontalHeaderLabels(self.COLS)
        ScrollSettler(self.table)
        controls = {}
        for col, (label, name) in self.CONTROLS.items():
            head = self.table.horizontalHeaderItem(col)
            head.setText(label)
            head.setToolTip(self.COLS[col])
            head.setData(Qt.ItemDataRole.AccessibleTextRole, self.COLS[col])
            controls[col] = (label, muted_icon(name))
        self.table.verticalHeader().setVisible(False)
        self.table.setEditTriggers(QAbstractItemView.EditTrigger.NoEditTriggers)
        self.table.setAlternatingRowColors(True)
        self.columns = AdaptiveTableColumns(
            self.table, {0: tokens.LAYOUT["item_field_name_weight"],
                         1: tokens.LAYOUT["item_field_example_weight"]}, controls)
        self.table.itemChanged.connect(self.on_change)
        lay.addWidget(self.table, 1)
        self.notice = Notice()
        lay.addWidget(self.notice)
        self.kind.currentIndexChanged.connect(self.reload)
        self.reload()

    def showEvent(self, event):
        super().showEvent(event)
        self.reload()

    def reload(self) -> None:
        kind = self.kind.currentData()
        current = self.table.currentRow()
        selected = self.table.item(current, 0) if current >= 0 else None
        key = selected.data(Qt.ItemDataRole.UserRole) if selected and self._loaded_kind == kind else None
        column = max(0, self.table.currentColumn())
        editable = self.session.can("items.manage")
        self.add_btn.setEnabled(editable)
        self.hint.setVisible(not editable)
        rows = [f for f in items.fields(self.session.con, kind) if f.kind == kind]
        self._loading = True
        try:
            self.table.setRowCount(len(rows))
            for i, f in enumerate(rows):
                name = QTableWidgetItem(f.label)
                name.setData(Qt.ItemDataRole.UserRole, f.key)
                if f.builtin:
                    name.setIcon(muted_icon("lock"))
                name.setToolTip(f.label + (" — حقل أساسي" if f.builtin else ""))
                self.table.setItem(i, 0, name)
                example = QTableWidgetItem(ltr(f.example) if f.example else "")
                example.setToolTip(example.text())
                self.table.setItem(i, 1, example)
                for col, val, locked in ((2, f.show, f.builtin), (3, f.required, f.builtin),
                                         (4, f.print, False), (5, f.filter, False)):
                    cell = QTableWidgetItem()
                    flags = Qt.ItemFlag.ItemIsUserCheckable
                    if editable and not locked:
                        flags |= Qt.ItemFlag.ItemIsEnabled | Qt.ItemFlag.ItemIsSelectable
                    cell.setFlags(flags)
                    cell.setCheckState(Qt.CheckState.Checked if val else Qt.CheckState.Unchecked)
                    cell.setToolTip(self.COLS[col] + (" — حقل أساسي" if locked else ""))
                    self.table.setItem(i, col, cell)
                if f.key == key:
                    self.table.setCurrentCell(i, column)
            self._loaded_kind = kind
        finally:
            self._loading = False
        self.columns.schedule()

    def on_change(self, cell: QTableWidgetItem) -> None:
        if self._loading or cell.row() < 0 or cell.column() < 2:
            return
        if not cell.flags() & Qt.ItemFlag.ItemIsEnabled:
            self.reload()
            return
        key = self.table.item(cell.row(), 0).data(Qt.ItemDataRole.UserRole)
        on = cell.checkState() == Qt.CheckState.Checked
        kw = {2: "show", 3: "required", 4: "print_", 5: "filter_"}[cell.column()]
        try:
            items.set_field(self.session.con, self.session.user, self.kind.currentData(), key, **{kw: on})
        except items.ItemError as e:
            self.notice.show_message(str(e))
        self.reload()

    def add_custom(self) -> None:
        if not self.session.can("items.manage"):
            self.notice.show_message("لا تملك صلاحية إدارة الأصناف")
            self.reload()
            return
        dlg = CustomFieldDialog(self)
        try:
            if dlg.exec() == QDialog.DialogCode.Accepted:
                try:
                    items.add_custom_field(self.session.con, self.session.user, self.kind.currentData(),
                                           dlg.label, dlg.ftype, dlg.options)
                except items.ItemError as e:
                    self.notice.show_message(str(e))
                self.reload()
        finally:
            dlg.deleteLater()


class CustomFieldDialog(Modal):
    def __init__(self, parent=None):
        super().__init__("حقل مخصص", parent, size="small")
        self.label = self.ftype = ""
        self.options = []
        self.name = QLineEdit()
        self.type = QComboBox()
        for k, v in (("text", "نص"), ("num", "رقم"), ("sel", "قائمة اختيارات"), ("bool", "نعم / لا")):
            self.type.addItem(v, k)
        self.opts = QLineEdit()
        self.opts.setPlaceholderText("الاختيارات مفصولة بـ |")
        self.body.addWidget(field("اسم الحقل *", self.name))
        self.body.addWidget(field("النوع", self.type))
        self.options_field = field("الاختيارات *", self.opts)
        self.body.addWidget(self.options_field)
        self.type.currentIndexChanged.connect(self._type_changed)
        self._type_changed()
        self.add_footer("إضافة الحقل", self.go)

    def _type_changed(self):
        self.options_field.setVisible(self.type.currentData() == "sel")
        self.request_content_fit()

    def go(self) -> None:
        label = self.name.text().strip()
        ftype = self.type.currentData()
        options = [o.strip() for o in self.opts.text().split("|") if o.strip()] if ftype == "sel" else []
        if not label:
            self.notice.show_message("اسم الحقل مطلوب")
            self.name.setFocus()
            return
        if ftype == "sel" and not options:
            self.notice.show_message("قائمة الاختيارات مطلوبة")
            self.opts.setFocus()
            return
        self.label, self.ftype, self.options = label, ftype, options
        self.accept()
