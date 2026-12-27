"""Shared invoice line columns with aligned cells and flexible item names."""
from PySide6.QtCore import QEvent, Qt, QTimer
from PySide6.QtWidgets import QFrame, QHBoxLayout, QLabel, QScrollArea, QSizePolicy, QVBoxLayout, QWidget

from morv.ui.discount_input import AmountOrPercentRow
from morv.ui.tokens import LAYOUT
from morv.ui.widgets import muted

DOT_COLUMN_WIDTH = 80
# Qt can lay a wrapped mixed-direction line a few pixels wider than its box, which cuts its last letter.
NAME_OVERHANG_SLACK = 4


def wrapping_line_label(text=""):
    label = QLabel(text)
    label.setWordWrap(True)
    # The application is right-to-left, so a wrapped line ends at the left edge.
    label.setContentsMargins(NAME_OVERHANG_SLACK, 0, 0, 0)
    policy = label.sizePolicy()
    policy.setHorizontalPolicy(QSizePolicy.Policy.Ignored)
    policy.setHeightForWidth(True)
    label.setSizePolicy(policy)
    return label


class InvoiceLineTable(QWidget):
    """Only the name column stretches; all other columns share measured widths."""

    def __init__(self, headings, *, purchase=False, dot_column=False, scroll_rows=False,
                 measured_numeric=False):
        super().__init__()
        self.purchase = purchase
        self.measured_numeric = measured_numeric
        # A sale may carry one fixed-width DOT column right after the name; indexes below shift by it.
        self.lead = 1 if dot_column else 0
        self._sale_tax_header = None
        self.total_column = len(headings) - 2
        self.compact_discount = purchase
        self.compact_sale_discount = False
        self.sale_discount_visible = True
        self.compact_sale_dot = False
        self.sale_min_width = 0
        self.compact_freight = purchase
        self.purchase_freight_visible = purchase
        self._discount_budget = 0
        self.rows_area = None
        outer = QVBoxLayout(self)
        outer.setContentsMargins(0, 0, 0, 0)
        outer.setSpacing(LAYOUT["invoice_line_header_gap"])
        header = QWidget()
        head = self.row_layout(header, header=True)
        self.headers = []
        for column, title in enumerate(headings):
            label = muted(title)
            if scroll_rows:
                label.setObjectName("invoiceColumnHeading")
            label.setWordWrap(False)
            if column != 1:
                label.setAlignment(Qt.AlignmentFlag.AlignHCenter | Qt.AlignmentFlag.AlignVCenter)
            head.addWidget(label, 1 if column == 1 else 0)
            self.headers.append(label)
        outer.addWidget(header)
        self.rows = QVBoxLayout()
        self.rows.setSpacing(LAYOUT["invoice_line_row_gap"])
        if scroll_rows:
            content = QWidget()
            content.setLayout(self.rows)
            self.rows.setContentsMargins(0, 0, 0, 0)
            self.rows_area = QScrollArea(self)
            self.rows_area.setFrameShape(QFrame.Shape.NoFrame)
            self.rows_area.setWidgetResizable(True)
            self.rows_area.setWidget(content)
            self.rows_area.setVerticalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAsNeeded)
            self.rows_area.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAsNeeded)
            self.rows_area.setMinimumHeight(LAYOUT["adaptive_table_row_min"])
            outer.addWidget(self.rows_area, 1)
        else:
            outer.addLayout(self.rows, 1)
        self._timer = QTimer(self, singleShot=True)
        self._timer.timeout.connect(self.sync_columns)
        if self.rows_area is not None:
            self.rows_area.verticalScrollBar().rangeChanged.connect(self._queue_column_sync)
        self.sync_columns()

    def _queue_column_sync(self, *_):
        self._timer.start(0)

    @staticmethod
    def row_layout(widget, *, header=False):
        layout = QHBoxLayout(widget)
        margin = LAYOUT["invoice_line_margin"]
        vertical = 0 if header else LAYOUT["invoice_line_row_padding"]
        layout.setContentsMargins(margin, vertical, margin, vertical)
        layout.setSpacing(LAYOUT["invoice_line_column_gap"])
        return layout

    def purchase_row_layout(self, widget):
        outer = QVBoxLayout(widget)
        outer.setContentsMargins(0, 0, 0, 0)
        outer.setSpacing(0)
        primary = QWidget()
        secondary = QWidget()
        widget._invoice_primary = self.row_layout(primary)
        widget._invoice_secondary = self.row_layout(secondary)
        widget._invoice_discount_label = muted("خصم")
        widget._invoice_freight_label = muted("شحن")
        widget._invoice_secondary.addWidget(widget._invoice_discount_label)
        widget._invoice_secondary.addWidget(widget._invoice_freight_label)
        widget._invoice_secondary.addStretch(1)
        outer.addWidget(primary)
        outer.addWidget(secondary)
        secondary.hide()
        return widget._invoice_primary

    def register_purchase_row(self, widget):
        primary = widget._invoice_primary
        widget._invoice_cells = tuple(primary.itemAt(i).widget() for i in range(primary.count()))
        self._place_adjustments(widget)

    def set_purchase_freight_visible(self, visible: bool) -> None:
        if self.purchase and self.purchase_freight_visible != visible:
            self.purchase_freight_visible = visible
            self.sync_columns()

    def _place_adjustments(self, widget):
        primary, secondary = widget._invoice_primary, widget._invoice_secondary
        discount, freight = widget._invoice_cells[5:7]
        for column, cell, label, compact, visible in (
            (5, discount, widget._invoice_discount_label, self.compact_discount, True),
            (6, freight, widget._invoice_freight_label, self.compact_freight, self.purchase_freight_visible),
        ):
            label.setVisible(visible and compact)
            if compact == (secondary.indexOf(cell) >= 0):
                cell.setVisible(visible)
                continue
            focus = cell.focusWidget()
            restore_focus = focus is not None and focus.hasFocus()
            if compact:
                primary.removeWidget(cell)
                secondary.insertWidget(secondary.indexOf(label) + 1, cell, 0, Qt.AlignmentFlag.AlignTop)
            else:
                secondary.removeWidget(cell)
                primary.insertWidget(column, cell, 0, Qt.AlignmentFlag.AlignTop)
            cell.setVisible(visible)
            if visible and restore_focus:
                focus.setFocus()
        secondary.parentWidget().setVisible(self.compact_discount or
                                            (self.purchase_freight_visible and self.compact_freight))

    def sale_row_layout(self, widget):
        """Use the shared two-line pattern only when a VAT sale needs more room."""
        outer = QVBoxLayout(widget)
        outer.setContentsMargins(0, 0, 0, 0)
        outer.setSpacing(0)
        primary, secondary = QWidget(), QWidget()
        widget._invoice_primary = self.row_layout(primary)
        widget._invoice_secondary = self.row_layout(secondary)
        widget._invoice_dot_label = muted("DOT")
        widget._invoice_discount_label = muted("الخصم")
        for label in (widget._invoice_dot_label, widget._invoice_discount_label):
            label.hide()
            widget._invoice_secondary.addWidget(label)
        widget._invoice_secondary.addStretch(1)
        outer.addWidget(primary)
        outer.addWidget(secondary)
        secondary.hide()
        return widget._invoice_primary

    def register_sale_row(self, widget, tax_cell, *, details=None):
        primary = widget._invoice_primary
        widget._invoice_cells = tuple(primary.itemAt(i).widget() for i in range(primary.count()))
        widget._invoice_tax_cell = tax_cell
        widget._invoice_details = details
        if details is not None:
            for cell in widget._invoice_cells:
                primary.setAlignment(cell, Qt.AlignmentFlag.AlignVCenter)
            secondary = widget._invoice_secondary
            secondary.takeAt(secondary.count() - 1)
            secondary.insertWidget(0, details, 1)
            separator = QFrame()
            separator.setObjectName("invoiceLineDivider")
            separator.setFixedHeight(1)
            widget.layout().addWidget(separator)

    @staticmethod
    def _primary_index(widget, cell):
        cells = widget._invoice_cells
        return sum(1 for other in cells[:cells.index(cell)] if widget._invoice_primary.indexOf(other) >= 0)

    def set_sale_discount_visible(self, visible):
        if not self.purchase and self.sale_discount_visible != visible:
            self.sale_discount_visible = visible
            self.sync_columns()

    def _place_sale_compact(self, widget):
        """Narrow windows move the DOT and discount cells to the row's second line."""
        primary, secondary = widget._invoice_primary, widget._invoice_secondary
        discount = widget._invoice_cells[4 + self.lead]
        blank = getattr(widget, "_invoice_blank_cells", ())
        moves = []
        if self.sale_discount_visible:
            if discount not in blank:
                discount.show()
            moves.append((discount, widget._invoice_discount_label, self.compact_sale_discount))
        else:
            discount.hide()
            widget._invoice_discount_label.hide()
        if self.lead:
            moves.insert(0, (widget._invoice_cells[2], widget._invoice_dot_label, self.compact_sale_dot))
        dot_cell = widget._invoice_cells[2] if self.lead else None
        unused = set(blank)
        if dot_cell is not None and not dot_cell.isEnabled():
            unused.add(dot_cell)
        for cell, label, compact in moves:
            if cell in unused:           # a DOT button of an item without batches never opens a second line
                # A row that merges its blank DOT cell into the name cell gives the name the DOT width
                merged = getattr(widget, "_invoice_merge_dot", False) and cell is dot_cell
                self._place_blank_cell(widget, cell, label, compact or merged)
                continue
            label.setVisible(compact)
            if compact == (secondary.indexOf(cell) >= 0):
                continue
            restore_focus = cell.hasFocus()
            if compact:
                primary.removeWidget(cell)
                secondary.insertWidget(secondary.indexOf(label) + 1, cell, 0, Qt.AlignmentFlag.AlignTop)
            else:
                secondary.removeWidget(cell)
                align = (Qt.AlignmentFlag.AlignVCenter if widget._invoice_details is not None
                         else Qt.AlignmentFlag.AlignTop)
                primary.insertWidget(self._primary_index(widget, cell), cell, 0, align)
            cell.show()
            if restore_focus:
                cell.setFocus()
        details = widget._invoice_details
        compact_cells = [(cell, compact) for cell, _label, compact in moves if cell not in unused]
        secondary.parentWidget().setVisible(any(compact for _cell, compact in compact_cells)
                                            or (details is not None and not details.isHidden()))

    def _place_blank_cell(self, widget, cell, label, compact):
        """A cell a row leaves empty drops out of a compact row instead of opening a second line."""
        label.hide()
        primary = widget._invoice_primary
        if compact and (primary.indexOf(cell) >= 0 or widget._invoice_secondary.indexOf(cell) >= 0):
            primary.removeWidget(cell)
            widget._invoice_secondary.removeWidget(cell)
            cell.hide()
        elif not compact and primary.indexOf(cell) < 0:
            primary.insertWidget(self._primary_index(widget, cell), cell, 0, Qt.AlignmentFlag.AlignTop)
            cell.show()

    def set_sale_tax_visible(self, enabled, rows):
        """Insert or remove the optional read-only sale VAT column in shared geometry."""
        if self.purchase:
            raise ValueError("Sale VAT column is not a purchase adjustment")
        if self._sale_tax_header is None and not enabled:
            return
        if self._sale_tax_header is None:
            self._sale_tax_header = muted("الضريبة")
            if self.rows_area is not None:
                self._sale_tax_header.setObjectName("invoiceColumnHeading")
            self._sale_tax_header.setWordWrap(False)
            self._sale_tax_header.setAlignment(Qt.AlignmentFlag.AlignCenter)
        header = self._sale_tax_header
        layout = self.headers[0].parentWidget().layout()
        if enabled and header not in self.headers:
            self.headers.insert(5 + self.lead, header)
            layout.insertWidget(5 + self.lead, header)
            header.show()
        elif not enabled and header in self.headers:
            self.headers.remove(header)
            layout.removeWidget(header)
            header.hide()
        for row, cell in rows:
            layout = row._invoice_primary
            if enabled and layout.indexOf(cell) < 0:
                total = row._invoice_cells[-2]
                align = (Qt.AlignmentFlag.AlignVCenter if row._invoice_details is not None
                         else Qt.AlignmentFlag.AlignTop)
                layout.insertWidget(layout.indexOf(total), cell, 0, align)
                cell.show()
            elif not enabled and layout.indexOf(cell) >= 0:
                layout.removeWidget(cell)
                cell.hide()
        self.total_column = len(self.headers) - 2

    @property
    def sale_tax_visible(self):
        return self._sale_tax_header is not None and self._sale_tax_header in self.headers

    def _sync_header_gutter(self):
        if self.rows_area is None:
            return
        bar = self.rows_area.verticalScrollBar()
        gutter = bar.sizeHint().width() if bar.maximum() > 0 else 0
        margin = LAYOUT["invoice_line_margin"]
        rtl = self.layoutDirection() == Qt.LayoutDirection.RightToLeft
        head = self.headers[0].parentWidget().layout()
        wanted = (margin + gutter if rtl else margin, 0,
                  margin if rtl else margin + gutter, 0)
        margins = head.contentsMargins()
        if (margins.left(), margins.top(), margins.right(), margins.bottom()) != wanted:
            head.setContentsMargins(*wanted)

    def set_discount_budget(self, width):
        if self.rows_area is not None:
            width = max(0, width - self.rows_area.verticalScrollBar().sizeHint().width())
        if width != self._discount_budget:
            self._discount_budget = width
            self.sync_columns()

    @staticmethod
    def _text_width(widget, text):
        return widget.fontMetrics().horizontalAdvance(text)

    def _align_row_height(self, cells):
        reference = cells[3].layout().itemAt(0).widget() if self.purchase else cells[3 + self.lead]
        reference.ensurePolished()
        height = max(reference.minimumHeight(), reference.minimumSizeHint().height(),
                     reference.sizeHint().height())
        # Keep single-line labels centered on the first input, even in taller rows.
        labels = (cells[0], cells[self.total_column])
        if self.purchase:
            labels += (cells[6].layout().itemAt(1).widget(),)  # calculated freight share
        elif self.sale_tax_visible:
            labels += (cells[5 + self.lead],)
        if self.lead:
            dot_cell = cells[2]
            if dot_cell.layout() is not None:        # a cell hosting DOT and warranty grows; only the DOT button is fixed
                dot_cell = dot_cell.layout().itemAt(0).widget()
            labels += (dot_cell,)                    # The DOT button keeps the height of the price field
        for label in labels:
            if label.minimumHeight() != height or label.maximumHeight() != height:
                label.setFixedHeight(height)
        # A wrapped name may grow naturally; its icon remains centered beside it.
        if cells[1].minimumHeight() != height:
            cells[1].setMinimumHeight(height)

    def sync_columns(self):
        self._sync_header_gutter()
        cells_by_row = [self.headers]
        purchase_rows = []
        sale_rows = []
        for index in range(self.rows.count()):
            widget = self.rows.itemAt(index).widget()
            if self.purchase:
                if hasattr(widget, "_invoice_cells"):
                    purchase_rows.append(widget)
                    cells_by_row.append(widget._invoice_cells)
            elif hasattr(widget, "_invoice_cells"):
                sale_rows.append(widget)
                cells = widget._invoice_cells
                if self.sale_tax_visible:
                    cells = cells[:5 + self.lead] + (widget._invoice_tax_cell,) + cells[5 + self.lead:]
                cells_by_row.append(cells)

        widths = [self._text_width(label, label.text()) + 2 for label in self.headers]
        widths[0] = max(widths[0], self._text_width(self.headers[0], "999") + 2)
        inset = LAYOUT["invoice_line_edit_inset"]
        qty_col, price_col, disc_col, tax_col = (2 + self.lead, 3 + self.lead, 4 + self.lead, 5 + self.lead)
        if self.lead:
            widths[2] = DOT_COLUMN_WIDTH
        for column in (price_col, disc_col):
            samples = ("9999", "WWYY") if self.purchase and column == 4 else ("999,999.99",)
            widths[column] = max(widths[column], max(self._text_width(self.headers[column], sample)
                                                     for sample in samples) + inset)
        total = self.total_column
        widths[total] = max(widths[total], self._text_width(self.headers[total], "999,999.99") + 4)
        if self.sale_tax_visible:
            widths[tax_col] = max(widths[tax_col], self._text_width(self.headers[tax_col], "999,999.99") + 4)
        widths[-1] = LAYOUT["invoice_line_delete_width"]

        for cells in cells_by_row[1:]:
            widths[0] = max(widths[0], self._text_width(cells[0], cells[0].text()) + 2)
            qty = cells[qty_col]
            quantity_width = (max(self._text_width(qty, value) for value in ('999999', qty.placeholderText(),
                                                                           qty.text()[:17])) + inset + 2 * LAYOUT["invoice_line_margin"]
                              if self.measured_numeric else qty.minimumSizeHint().width())
            widths[qty_col] = max(widths[qty_col], quantity_width)
            for column in (price_col, disc_col):
                cell = cells[column]
                compound = isinstance(cell, AmountOrPercentRow)
                editor = cell.edit if compound else (
                    cell.layout().itemAt(0).widget() if self.purchase and column == 3 else cell)
                # A generic line edit's minimum hint reserves room for unrelated longer text.
                # Use its own font, placeholder, normal value and themed horizontal inset instead.
                samples = ("9999", "WWYY") if self.purchase and column == 4 else ("999,999.99",)
                values = (*samples, editor.placeholderText(), editor.text()[:17])
                measured = max(self._text_width(editor, value) for value in values) + inset
                if compound:
                    if not self.measured_numeric:
                        measured = max(measured, editor.minimumSizeHint().width())
                    measured += cell.unit_button.minimumWidth() + cell.layout().spacing()
                widths[column] = max(widths[column], measured)
            if self.purchase:
                discount = cells[5].layout()
                editor = discount.itemAt(0).widget()
                toggle = discount.itemAt(1).widget()
                values = ("999,999.99", editor.placeholderText(), editor.text()[:17])
                editor_width = max(self._text_width(editor, value) for value in values) + inset
                widths[5] = max(widths[5], editor_width + toggle.minimumWidth() + discount.spacing())
                freight = cells[6].layout()
                edit, value = freight.itemAt(0).widget(), freight.itemAt(1).widget()
                freight_width = max(self._text_width(edit, sample)
                                    for sample in ("999,999.99", edit.placeholderText(), edit.text()[:17])) + inset
                widths[6] = max(widths[6], freight_width, self._text_width(value, value.text()) + 4)
            if self.sale_tax_visible:
                widths[tax_col] = max(widths[tax_col], self._text_width(cells[tax_col], cells[tax_col].text()) + 4)
            widths[total] = max(widths[total], self._text_width(cells[total], cells[total].text()) + 4)

        name_min = max(widths[1], max(widths[price_col], widths[disc_col] if self.sale_discount_visible else 0, widths[total])
                       + LAYOUT["invoice_line_name_icon_space"])
        if self.purchase:
            wide_min = (sum(widths) - widths[1] + name_min + 2 * LAYOUT["invoice_line_margin"]
                        + (len(widths) - 1) * LAYOUT["invoice_line_column_gap"])
            self.compact_freight = self.purchase_freight_visible and wide_min > self._discount_budget
            without_freight = wide_min - widths[6] - LAYOUT["invoice_line_column_gap"]
            self.compact_discount = without_freight > self._discount_budget
            self.headers[5].setVisible(not self.compact_discount)
            self.headers[6].setVisible(self.purchase_freight_visible and not self.compact_freight)
            for widget in purchase_rows:
                self._place_adjustments(widget)
        else:
            wide_min = (sum(widths) - widths[1] + name_min + 2 * LAYOUT["invoice_line_margin"]
                        + (len(widths) - 1) * LAYOUT["invoice_line_column_gap"])
            if not self.sale_discount_visible:
                wide_min -= widths[disc_col] + LAYOUT["invoice_line_column_gap"]
            self.sale_min_width = wide_min
            self.compact_sale_dot = bool(self.lead) and 0 < self._discount_budget < wide_min
            if self.compact_sale_dot:
                wide_min -= widths[2] + LAYOUT["invoice_line_column_gap"]
            compound_discount = any(isinstance(cells[disc_col], AmountOrPercentRow)
                                    for cells in cells_by_row[1:])
            self.compact_sale_discount = (self.sale_discount_visible and
                (self.sale_tax_visible or compound_discount) and wide_min > self._discount_budget)
            self.headers[disc_col].setVisible(self.sale_discount_visible and not self.compact_sale_discount)
            if self.lead:
                self.headers[2].setVisible(not self.compact_sale_dot)
            for widget in sale_rows:
                self._place_sale_compact(widget)
        for cells in cells_by_row:
            for column, cell in enumerate(cells):
                if self.measured_numeric and isinstance(cell, AmountOrPercentRow):
                    edit_width = widths[column] - cell.unit_button.minimumWidth() - cell.layout().spacing()
                    if cell.edit.minimumWidth() != edit_width or cell.edit.maximumWidth() != edit_width:
                        cell.edit.setFixedWidth(edit_width)
                if column == 1:
                    if cell.minimumWidth() != name_min:
                        cell.setMinimumWidth(name_min)
                elif cell.minimumWidth() != widths[column] or cell.maximumWidth() != widths[column]:
                    cell.setFixedWidth(widths[column])
        for cells in cells_by_row[1:]:
            self._align_row_height(cells)
        if self.purchase:
            for cells in cells_by_row[1:]:
                # The cost editor sits inside a vertical cell; override its generic hint as well.
                editor = cells[3].layout().itemAt(0).widget()
                if editor.minimumWidth() != widths[3] or editor.maximumWidth() != widths[3]:
                    editor.setFixedWidth(widths[3])
                freight = cells[6].layout()
                for index in (0, 1):
                    control = freight.itemAt(index).widget()
                    if control.minimumWidth() != widths[6] or control.maximumWidth() != widths[6]:
                        control.setFixedWidth(widths[6])

    def changeEvent(self, event):
        super().changeEvent(event)
        if event.type() in (QEvent.Type.FontChange, QEvent.Type.StyleChange, QEvent.Type.LayoutDirectionChange) and hasattr(self, "_timer"):
            self._timer.start(0)
