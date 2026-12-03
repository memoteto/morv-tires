"""Unified RFQ workspace using existing revision, pricing, comparison and approval services."""
from PySide6.QtCore import QAbstractTableModel, QSortFilterProxyModel, Qt
from PySide6.QtWidgets import QHBoxLayout, QLineEdit, QPushButton

from morv.core.money import fmt
from morv.core.text import ltr, norm_ar
from morv.infra import rfq, rfq_awards, rfq_prices
from morv.infra.db.connection import read_snapshot
from morv.ui.document_table import DocumentTableDialog
from morv.ui.frozen_table import FrozenDocumentTable
from morv.ui.party_search import MultiPartySearch
from morv.ui.rfq_dialogs import RequestDialog
from morv.ui.widgets import document_detail, icon_button, muted, space_button_icon
from morv.ui.workers import run_async


class RfqMatrix(QAbstractTableModel):
    def __init__(self, parent=None, *, summary=False):
        super().__init__(parent)
        self.summary = summary
        self.request, self.responses, self.offers = None, (), {}
        self.editor = None
        self.references = None
        self.comparison = None

    def load(self, request, responses, offers):
        self.beginResetModel()
        self.request, self.responses, self.offers = request, tuple(responses), dict(offers)
        self.endResetModel()

    def rowCount(self, parent=None):
        if parent is not None and parent.isValid():
            return 0
        return int(self.request is not None) if self.summary else len(self.request['lines']) if self.request else 0

    def columnCount(self, parent=None):
        return 0 if parent is not None and parent.isValid() else 3+len(self.responses)

    def headerData(self, section, orientation, role=Qt.ItemDataRole.DisplayRole):
        if orientation != Qt.Orientation.Horizontal:
            return None
        if section < 3:
            return ('الصنف والمقاس', 'المطلوب', 'آخر شراء | المخزون')[section] if role == Qt.ItemDataRole.DisplayRole else None
        row = self.responses[section-3]
        if role in (Qt.ItemDataRole.DisplayRole, Qt.ItemDataRole.ToolTipRole):
            if self.editor and self.editor.state.quote_dirty(row[0]):
                return f'{row[1]}\nغير محفوظ'
            state = 'لم يرد' if row[2] is None else 'عرض مسحوب' if row[3] == 'withdrawn' else 'ورد عرض'
            return f'{row[1]}\n{state}'
        return None

    def cell_lines(self, index):
        if not self.request or index.column() < 3:
            return ()
        offer = self.offers.get(self.responses[index.column()-3][0])
        line_id = self.request['lines'][index.row()]['id']
        return tuple(ln for ln in offer.lines if ln.request_line_id == line_id) if offer else ()

    def data(self, index, role=Qt.ItemDataRole.DisplayRole):
        if not index.isValid() or not self.request:
            return None
        col = index.column()
        if role == Qt.ItemDataRole.TextAlignmentRole:
            return int(Qt.AlignmentFlag.AlignCenter)
        comparison = self.comparison
        if col >= 3 and comparison and comparison.available():
            sid = self.responses[col-3][0]
            if self.summary and role == Qt.ItemDataRole.DisplayRole:
                if comparison.plan and not comparison.ranked:
                    basket = next((b for oi, b in comparison.plan.baskets
                                   if comparison.data['offers'][oi].supplier_id == sid), None)
                    if basket:
                        return f'المستحق: {ltr(fmt(basket.payable))} ج.م\nالاقتصادي: {ltr(fmt(basket.economic))} ج.م'
                    return 'غير مختار في الخطة\nالمستحق: — · الاقتصادي: —'
                result = comparison.ranked.get(sid)
                if result and result.plan:
                    price = result.plan
                    return f'المستحق: {ltr(fmt(price.payable))} ج.م\nالاقتصادي: {ltr(fmt(price.economic))} ج.م'
                if result:
                    return 'لا يغطي الطلب كاملًا\nراجع الكميات والشروط'
            if self.summary and role == Qt.ItemDataRole.ToolTipRole:
                result = comparison.ranked.get(sid)
                if result and result.reasons:
                    return '\n'.join(result.reasons)
                return ('تكلفة تغطية كامل الطلب بمحرك التسعير، بعد الخصومات والشحن والضريبة.'
                        if comparison.ranked else 'تكلفة الكميات المختارة لهذا المورد في الخطة الحالية؛ ليست كل الكميات المعروضة.')
            if not self.summary and role in (Qt.ItemDataRole.ForegroundRole, Qt.ItemDataRole.BackgroundRole):
                if (self.request['lines'][index.row()]['id'], sid) in comparison.winners:
                    from PySide6.QtGui import QColor
                    from morv.ui.theme import current_colors
                    return QColor(current_colors()['success' if role == Qt.ItemDataRole.ForegroundRole else 'success_soft'])
        if self.summary:
            if self.editor and role == Qt.ItemDataRole.DisplayRole and col >= 3:
                price = self.editor.preview_values.get(self.responses[col-3][0])
                if price is not None:
                    return f'المستحق: {ltr(fmt(price.payable))} ج.م\nالاقتصادي: {ltr(fmt(price.economic))} ج.م'
            if role == Qt.ItemDataRole.DisplayRole and col >= 3:
                return ('الحساب غير مكتمل\nالمستحق: — · الاقتصادي: — ج.م' if self.editor else
                        'المستحق: — ج.م\nالاقتصادي: — ج.م')
            if role == Qt.ItemDataRole.ToolTipRole:
                return ('معاينة كامل الكميات المعروضة، وليست تكلفة تغطية الطلب أو خطة شراء معتمدة. '
                        'لا يُحسب إجمالي عند غياب السعر أو أساس ضريبي مكتمل.' if self.editor else
                        'هذه المساحة للعرض؛ الإجماليات النهائية في إجراء المقارنة والاعتماد الحالي.')
            return None
        row = self.request['lines'][index.row()]
        if col == 2 and self.references:
            return self.references.data(row['item_id'],role)
        if self.editor and col >= 3 and role == Qt.ItemDataRole.DisplayRole:
            lines = self.editor.lines(index)
            if len(lines) == 1:
                values = [self.editor.cell_text(index, i) for i in range(3)]
                return f'{ltr(values[0]) if values[0] else "—"}\nالمتاح: {ltr(values[1])}\nDOT {ltr(values[2]) if values[2] else "غير محدد"}'
        if role == Qt.ItemDataRole.UserRole:
            return norm_ar(row['item_snapshot']['name'])
        if col < 3:
            if role == Qt.ItemDataRole.DisplayRole:
                if col == 1 and self.editor and row['key'] in self.editor.state.request_raw:
                    return self.editor.state.request_raw[row['key']]
                return (row['item_snapshot']['name'], ltr(str(row['qty'])), '—\n—')[col]
            if role == Qt.ItemDataRole.ToolTipRole:
                return ('لم تحمّل بيانات آخر شراء أو المخزون؛ الشرطة لا تعني صفرًا.' if col == 2 else row['notes'])
            return None
        lines = self.cell_lines(index)
        text = '\n'.join(f'{fmt(ln.unit_price) if ln.unit_price is not None else "سعر غير مقدم"} ج.م'
                         f' · المتاح {ln.available_qty} · DOT {ln.dot or "غير محدد"}' for ln in lines)
        if role == Qt.ItemDataRole.ToolTipRole:
            return text or 'لم يقدم المورد سعرًا لهذا الصنف.'
        if role == Qt.ItemDataRole.DisplayRole:
            if not lines:
                return '—\nسعر غير مقدم'
            if len(lines) > 1:
                return f'{len(lines)} دفعات\nأسعار وكميات وDOT مختلفة\nحدد الخلية للتفاصيل'
            ln = lines[0]
            price = ltr(fmt(ln.unit_price)) if ln.unit_price is not None else '—'
            return f'{price}\nالمتاح: {ln.available_qty}\nDOT {ln.dot or "غير محدد"}'
        return None

    def flags(self, index):
        flags = super().flags(index)
        return flags | Qt.ItemFlag.ItemIsEditable if self.editor and self.editor.can_edit(index) else flags

    def setData(self, index, value, role=Qt.ItemDataRole.EditRole):
        if (self.editor and role == Qt.ItemDataRole.EditRole and self.editor.can_edit(index)
                and isinstance(value, tuple) and len(value) == 2 and value[0] in (0, 1, 2)
                and isinstance(value[1], str)):
            return self.editor.set_cell(index, value)
        return False


class RfqWorkspace(DocumentTableDialog):
    def __init__(self, session, request_id=None, parent=None, *, editable=False):
        super().__init__('مساحة طلب عروض الأسعار', parent)
        self.session, self.request_id, self.saved = session, request_id, None
        self.editing = None
        self._running, self._again = False, False
        self._loading_parties = False
        self.request, self.responses, self.offers = None, (), {}
        self.meta = muted('جار تحميل الطلب...')
        self.meta.setWordWrap(True)
        self.body.addWidget(self.meta)
        tools = QHBoxLayout()
        self.search_button = icon_button('بحث الأصناف', 'fa6-magnifying-glass')
        self.suppliers_button = icon_button('الموردون المعروضون', 'fa6-users')
        self.edit_button = icon_button('تحرير الطلب', 'fa6-eye')
        self.reload_button = icon_button('تحديث', 'fa6-clock')
        for button in (self.search_button, self.suppliers_button, self.edit_button, self.reload_button):
            tools.addWidget(button)
        tools.addStretch(1)
        self.body.addLayout(tools)
        self.query = QLineEdit()
        self.query.setPlaceholderText('اسم الصنف أو المقاس داخل الطلب')
        self.query.hide()
        self.body.addWidget(self.query)
        self.parties = MultiPartySearch(self, label='المورد المدعو', lookup=self._lookup)
        self.parties.hide()
        self.body.addWidget(self.parties)
        self.matrix, self.totals = RfqMatrix(self), RfqMatrix(self, summary=True)
        self.proxy = QSortFilterProxyModel(self)
        self.proxy.setSourceModel(self.matrix)
        self.proxy.setFilterRole(Qt.ItemDataRole.UserRole)
        self.proxy.setFilterKeyColumn(0)
        fm = self.fontMetrics()
        widths = (max(180, fm.horizontalAdvance('الصنف والمقاس')+20),
                  fm.horizontalAdvance('المطلوب')+24, fm.horizontalAdvance('آخر شراء | المخزون')+20)
        self.table = FrozenDocumentTable(self.proxy, self.totals, widths, self,
                                        summary_caption='المستحق والتكلفة الاقتصادية\nتظهران في المقارنة الحالية')
        self.body.addWidget(self.table, 1)
        self.details = document_detail()
        self.details.hide()
        self.body.addWidget(self.details)
        self.approve_button = self.add_footer('اعتماد الشراء', lambda: None, 'إغلاق')
        self.approve_button.setEnabled(False)
        self.approve_button.setToolTip('استخدم إجراء المقارنة والاعتماد الحالي؛ لا توجد خطة متحققة في هذه المساحة.')
        self.hint = muted('عرض الطلب والعروض المحفوظة؛ التسجيل والمقارنة والاستلام متاحة في إجراءات الطلب الحالية.')
        self.hint.setWordWrap(True)
        self.body.addWidget(self.hint)
        self.query.textChanged.connect(lambda text: self.proxy.setFilterFixedString(norm_ar(text)))
        self.search_button.clicked.connect(self._toggle_search)
        self.suppliers_button.clicked.connect(self._toggle_suppliers)
        self.edit_button.clicked.connect(self.edit_request)
        self.reload_button.clicked.connect(self.reload)
        self.parties.model.itemChanged.connect(self._filter_suppliers)
        self.parties.model.rowsInserted.connect(self._filter_suppliers)
        self.parties.model.rowsRemoved.connect(self._filter_suppliers)
        self.table.view.selectionModel().currentChanged.connect(self._details)
        for button in self.findChildren(QPushButton):
            space_button_icon(button)
        from morv.ui.rfq_references import RfqReferences
        self.references = RfqReferences(self)
        self.matrix.references = self.references
        if editable:
            from morv.ui.rfq_workspace_edit import WorkspaceEditor
            self.editing = WorkspaceEditor(self)
            self.matrix.editor = self.totals.editor = self.editing
        from morv.ui.rfq_workspace_compare import WorkspaceComparison
        self.comparison = WorkspaceComparison(self)
        self.matrix.comparison = self.totals.comparison = self.comparison
        self.reload()

    def _toggle_search(self):
        if self.editing and self.session.can('purchases.rfq.manage'):
            self.editing.toggle_add()
            return
        if self.parties.isVisible():
            self._toggle_suppliers()
        self.query.setVisible(not self.query.isVisible())
        if self.query.isVisible():
            self.query.setFocus()

    def _toggle_suppliers(self):
        if self.editing:
            self.editing.finish()
            self.editing.panel.hide()
        opening = not self.parties.isVisible()
        self.parties.setVisible(opening)
        self.table.set_summary_visible(not opening)
        self.hint.setVisible(not opening)
        if opening:
            self.query.hide()
            self.details.hide()

    def _lookup(self, query, limit):
        if self.editing:
            return self.editing.lookup(query, limit)
        return [(r[0], r[1], '') for r in self.responses if norm_ar(query) in norm_ar(r[1])][:limit]

    def _filter_suppliers(self, *_args):
        if self._loading_parties:
            return
        if self.editing:
            self.editing.participants_changed()
            return
        ids = set(self.parties.selected_ids())
        responses = [r for r in self.responses if r[0] in ids]
        self.details.hide()
        self.matrix.load(self.request, responses, self.offers)
        self.totals.load(self.request, responses, self.offers)

    def reload(self, force=False):
        if self.editing and not force and self.editing.ready and not self.editing.confirm_leave():
            return
        if self.editing and self.request_id is None:
            self.editing.new_request()
            return
        if self._running:
            self._again = True
            return
        self.comparison.invalidate()
        self._running = True
        self.reload_button.setEnabled(False)
        user, request_id = self.session.user, self.request_id
        editable = self.editing is not None

        def load(con):
            with read_snapshot(con):
                request = rfq.get_request(con, user, request_id)
                responses = rfq.invited_responses(con, user, request['revision_id'])
                data = rfq_awards.load_inputs(con, user, request_id)
                headers = {o.supplier_id: rfq.get_quote(con, user, o.quote_id) for o in data['offers']} if editable else {}
                references = rfq_prices.references(con,user,(line['item_id'] for line in request['lines']))
                return (request, responses, {o.supplier_id: o for o in data['offers']}, headers, references,
                        data, rfq_awards.get_awards(con, user, request_id))

        run_async(load, self._loaded, self, self.session.con)

    def _loaded(self, data, error):
        self._running = False
        self.reload_button.setEnabled(True)
        if self._again:
            self._again = False
            self.reload()
            return
        if self.editing:
            self.editing.loading = True
        self.request, self.responses, self.offers = data[:3] if not error else (None, (), {})
        self.references.set_data(data[4] if not error else {})
        self.details.hide()
        self._loading_parties = True
        try:
            self.parties.model.clear()
            for row in self.responses:
                self.parties.add_party((row[0], row[1], ''))
        finally:
            self._loading_parties = False
        self.parties._update_count()
        self._filter_suppliers()
        self.edit_button.setEnabled(not error and self.session.can('purchases.rfq.manage'))
        if error:
            if self.editing:
                self.editing.clear()
            self.meta.setText('تعذر تحميل الطلب')
            self.notice.show_message(error)
            return
        self.notice.clear()
        r = self.request
        self.meta.setText(f'{ltr(r["number"])} · إصدار {r["revision_no"]} · {ltr(r["issued"])}'
                          f' · صالح حتى {ltr(r["expires"])} · {len(r["lines"])} أصناف · {len(self.responses)} موردين')
        if self.editing:
            self.editing.loaded(data[3])
        self.comparison.loaded(data[5], data[6])

    def _details(self, index, _previous):
        if self.editing:
            return
        source = self.proxy.mapToSource(index)
        if not source.isValid() or source.column() < 3 or self.parties.isVisible():
            self.details.hide()
            return
        row = self.matrix.responses[source.column()-3]
        text = self.matrix.data(source, Qt.ItemDataRole.ToolTipRole)
        offer = self.offers.get(row[0])
        if offer:
            terms = offer.terms
            text += f'\nالشحن: {fmt(terms.freight_amount)} ج.م · أجل {terms.payment_days} يوم'
            text += f' · التوريد: {terms.lead_days if terms.lead_days is not None else "غير محدد"} · {terms.warranty}'
        self.details.setPlainText(f'{row[1]}\n{text}')
        self.details.show()

    def edit_request(self):
        if self.editing:
            self.editing.panel_for(self.editing.request_fields)
            return
        if not self.session.can('purchases.rfq.manage'):
            self.notice.show_message('لا تملك صلاحية تعديل الطلب')
            return
        dialog = RequestDialog(self.session, self.request_id, self)
        if dialog.exec() and dialog.saved:
            self.saved = dialog.saved
            self.reload()

    def _add_row(self, item_id, _kind, name):
        if self.editing:
            self.editing.select_item(item_id, name)

    def reject(self):
        if self.editing and not self.editing.confirm_leave():
            return
        super().reject()
