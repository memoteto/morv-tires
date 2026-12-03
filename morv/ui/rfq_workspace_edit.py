"""Editable RFQ workspace controls; persistence and pricing stay in existing services."""
from dataclasses import replace

from PySide6.QtCore import Qt, QTimer
from PySide6.QtGui import QKeySequence, QShortcut
from PySide6.QtWidgets import (QAbstractItemView, QFileDialog, QHBoxLayout, QLineEdit,
                               QPushButton, QVBoxLayout, QWidget)

from morv.core.money import fmt, parse_money
from morv.core.text import ltr
from morv.core.rfq import Discount, RequestLine, RfqError
from morv.core.rfq_compare import Offer
from morv.infra import rfq_excel, suppliers
from morv.infra.rfq_pricing import price_basket
from morv.ui.adaptive_layout import scroll_content
from morv.ui.item_search import ItemSearch
from morv.ui.rfq_cell_editor import RfqCellEditor
from morv.ui.rfq_dialogs import TierDialog
from morv.ui.rfq_draft_state import RfqDraftState
from morv.ui.rfq_fields import PRICE_MODES, combo, read_terms, term_fields
from morv.ui.widgets import DateEdit, ask, icon_button, ltr_edit, space_button_icon
from morv.ui.workers import run_async


class QuoteFields(QWidget):
    def __init__(self, controller, sid):
        super().__init__(controller.w)
        self.controller, self.sid, self.loading = controller, sid, True
        q = controller.state.quote(sid)
        self.reference, self.reason = QLineEdit(q['reference']), QLineEdit()
        self.issued, self.expires = DateEdit(), DateEdit(allow_future=True)
        self.issued.setText(q['issued'])
        self.expires.setText(q['expires'])
        self.mode = combo(PRICE_MODES)
        self.mode.setCurrentIndex(self.mode.findData(q['terms'].price_mode))
        self.editors, entries = term_fields(q['terms'])
        entries = [('مرجع المورد', self.reference), ('تاريخ العرض', self.issued),
                   ('صالح حتى', self.expires), ('أساس الضريبة', self.mode),
                   ('سبب إصدار تعديل', self.reason)] + entries
        self.tiers = icon_button('شرائح الخصم', 'fa6-percent')
        self.tiers.clicked.connect(self.edit_tiers)
        entries.append(('خصومات مشروطة', self.tiers))
        self.details_button = icon_button('تفاصيل الصنف والدفعات', 'fa6-circle-dot')
        self.details_button.clicked.connect(lambda: controller.selected_line(sid))
        entries.append(('الصنف المحدد في الجدول', self.details_button))
        layout = QVBoxLayout(self)
        layout.setContentsMargins(0, 0, 0, 0)
        layout.addWidget(controller.w.fields(entries))
        for editor in (self.reference, self.reason, self.issued, self.expires):
            editor.textChanged.connect(self.flush)
        self.mode.currentIndexChanged.connect(self.flush)
        for editor, kind in self.editors.values():
            (editor.currentIndexChanged if kind == 'combo' else editor.textChanged).connect(self.flush)
        for button in self.findChildren(QPushButton):
            space_button_icon(button)
        self.loading = False

    def flush(self, *_args):
        if self.loading or not self.controller.ready:
            return
        state = self.controller.state
        q = state.quote(self.sid)
        for name in ('reference', 'reason', 'issued', 'expires'):
            q[name] = getattr(self, name).text()
        key = (self.sid, 'terms', 'fields')
        try:
            terms = read_terms(q['terms'], self.mode.currentData(), self.editors)
            terms.validate()
            q['terms'] = terms
            state.errors.pop(key, None)
        except (ValueError, TypeError) as error:
            state.errors[key] = str(error)
        self.controller.changed()

    def edit_tiers(self):
        self.flush()
        q = self.controller.state.quote(self.sid)
        dialog = TierDialog(q['terms'].order_tiers, quantity=False, mode=q['terms'].tier_basis,
                            parent=self.controller.w)
        if dialog.exec():
            q['terms'] = replace(q['terms'], order_tiers=tuple(dialog.tiers), tier_basis=dialog.mode.currentData())
            self.controller.changed()


class WorkspaceEditor(QWidget):
    def __init__(self, window):
        super().__init__(window)
        self.hide()
        self.w, self.ready, self.busy = window, False, False
        self.state = RfqDraftState()
        self.names, self.forms = {}, {}
        self.visible_supplier_ids = None
        self.loading = False
        self.active_line = None
        self.line_loading, self.line_dirty = False, False
        self.selected_item = None
        self.request_row = None
        self.preview_running, self.preview_again, self.version = False, False, 0
        self.preview_values, self.preview_errors = {}, {}
        self.preview_timer = QTimer(window, singleShot=True, interval=0)
        self.preview_timer.timeout.connect(self._price_start)
        self.panel = scroll_content(QWidget(window))
        self.panel.setMaximumHeight(150)
        self.panel.hide()
        window.body.insertWidget(window.body.indexOf(window.table), self.panel)
        self.request_fields = self._request_fields()
        self.request_fields.hide()
        self.add_fields = self._add_fields()
        self.add_fields.hide()
        self.line_fields = self._line_fields()
        self.line_fields.hide()
        self.save_button = QPushButton('حفظ التغييرات')
        self.save_button.clicked.connect(self.save)
        window.add_footer_widget(self.save_button)
        for shortcut in window.findChildren(QShortcut):
            if shortcut.key().toString() == 'Ctrl+S':
                shortcut.setEnabled(False)
        self.shortcut = QShortcut(QKeySequence('Ctrl+S'), window, activated=self.save)
        self.quote_button = icon_button('شروط المورد', 'fa6-percent')
        self.quote_button.clicked.connect(self.show_quote)
        tools = window.search_button.parentWidget().layout()
        for i in range(tools.count()):
            row = tools.itemAt(i).layout()
            if row is not None and row.indexOf(window.search_button) >= 0:
                row.insertWidget(3, self.quote_button)
                break
        self.import_button = icon_button('استيراد Excel', 'fa6-download')
        self.import_button.clicked.connect(self.import_excel)
        window.add_footer_widget(self.import_button)
        self.revert_button = QPushButton('تراجع عن التغييرات')
        self.revert_button.clicked.connect(self.revert)
        window.add_footer_widget(self.revert_button)
        window.search_button.setText('إضافة صنف')
        if window.session.can('purchases.rfq.manage'):
            window.suppliers_button.setText('الموردون المدعوون')
            window.suppliers_button.setToolTip('تغيير الدعوات يُحفظ في إصدار طلب جديد؛ لا ينقل العروض السابقة.')
        window.edit_button.setText('بيانات الطلب')
        self.delegates = []
        for view in (window.table.fixed, window.table.view):
            delegate = RfqCellEditor(view, self)
            view.setItemDelegate(delegate)
            view.setEditTriggers(QAbstractItemView.EditTrigger.DoubleClicked |
                                 QAbstractItemView.EditTrigger.EditKeyPressed |
                                 QAbstractItemView.EditTrigger.AnyKeyPressed)
            self.delegates.append(delegate)
        window.table.view.horizontalHeader().sectionClicked.connect(self._header)
        for button in window.findChildren(QPushButton):
            space_button_icon(button)

    def _box(self, entries):
        box = QWidget(self.w)
        layout = QVBoxLayout(box)
        layout.setContentsMargins(0, 0, 0, 0)
        layout.addWidget(self.w.fields(entries))
        return box

    def _request_fields(self):
        self.issued, self.expires = DateEdit(), DateEdit(allow_future=True)
        self.notes, self.request_reason = QLineEdit(), QLineEdit()
        self.edit_item_button = icon_button('تفاصيل الصنف المحدد', 'fa6-eye')
        self.edit_item_button.clicked.connect(self.edit_requested)
        self.remove_item_button = icon_button('حذف الصنف المحدد من المسودة', 'fa6-trash-can')
        self.remove_item_button.clicked.connect(self.remove_requested)
        box = self._box([('تاريخ الطلب', self.issued), ('الصلاحية', self.expires),
                         ('ملاحظات الطلب', self.notes), ('سبب تعديل الطلب', self.request_reason),
                         ('اشتراطات الصنف', self.edit_item_button), ('حذف سطر', self.remove_item_button)])
        for editor in (self.issued, self.expires, self.notes):
            editor.textChanged.connect(self._request_changed)
        return box

    def _add_fields(self):
        self.item = ItemSearch(self.w, lambda: ('tire', 'battery'))
        self.quantity = ltr_edit()
        self.quantity.setText('1')
        self.quantity.setMaximumWidth(90)
        self.year, self.item_notes = ltr_edit('اختياري'), QLineEdit()
        self.add_button = icon_button('إضافة السطر', 'fa6-plus')
        self.add_button.clicked.connect(self.add_item)
        self.quantity.returnPressed.connect(self.add_item)
        box = QWidget(self.w)
        layout = QVBoxLayout(box)
        layout.setContentsMargins(0, 0, 0, 0)
        row = QHBoxLayout()
        row.addWidget(self.item, 1)
        row.addWidget(self.quantity)
        row.addWidget(self.add_button)
        layout.addLayout(row)
        layout.addWidget(self.w.fields([('أقل سنة تصنيع', self.year), ('اشتراطات السطر', self.item_notes)]))
        return box

    def _line_fields(self):
        self.lot = combo([])
        self.lot.currentIndexChanged.connect(self._lot_changed)
        self.line_price, self.line_qty, self.line_dot = ltr_edit(), ltr_edit(), ltr_edit()
        self.discount, self.tax_rate, self.freight_share = ltr_edit(), ltr_edit(), ltr_edit()
        self.discount_kind = combo([('amount', 'مبلغ'), ('percent', 'نسبة %')])
        self.deductible = combo([(None, 'غير محدد'), (True, 'قابلة للخصم'), (False, 'غير قابلة للخصم')])
        self.conformity = combo([('unknown', 'لم تؤكد المطابقة'), ('match', 'مطابق'), ('different', 'مختلف')])
        self.line_notes = QLineEdit()
        self.alternative = ItemSearch(self, lambda: ('tire', 'battery'))
        self.alternative_id = None
        self.session = self.w.session
        self.apply_line = icon_button('تطبيق تفاصيل الدفعة', 'fa6-circle-dot')
        self.apply_line.clicked.connect(self.commit_line)
        self.add_lot = icon_button('دفعة DOT إضافية', 'fa6-plus')
        self.add_lot.clicked.connect(self.new_lot)
        self.line_tiers = icon_button('شرائح الكمية', 'fa6-percent')
        self.line_tiers.clicked.connect(self.edit_line_tiers)
        self.remove_lot_button = icon_button('حذف الدفعة من المسودة', 'fa6-trash-can')
        self.remove_lot_button.clicked.connect(self.remove_lot)
        for editor in (self.line_price, self.line_qty, self.line_dot, self.discount,
                       self.tax_rate, self.freight_share, self.line_notes):
            editor.textChanged.connect(self._line_changed)
        for editor in (self.discount_kind, self.deductible, self.conformity):
            editor.currentIndexChanged.connect(self._line_changed)
        return self._box([('الدفعة', self.lot), ('سعر الوحدة', self.line_price), ('المتاح', self.line_qty),
                          ('DOT', self.line_dot), ('خصم السطر', self.discount), ('نوع الخصم', self.discount_kind),
                          ('ضريبة %', self.tax_rate), ('خصم الضريبة', self.deductible),
                          ('المطابقة', self.conformity), ('شحن يدوي', self.freight_share),
                          ('ملاحظات', self.line_notes), ('صنف بديل', self.alternative),
                          ('تفاصيل الدفعة', self.apply_line), ('إضافة دفعة', self.add_lot),
                          ('حذف دفعة', self.remove_lot_button),
                          ('أسعار الكميات', self.line_tiers)])

    def _add_row(self, item_id, _kind, name):
        self.alternative_id = item_id
        self.alternative.setPlaceholderText(name)
        self._line_changed()

    def loaded(self, headers):
        self.panel.hide()
        self.selected_item, self.request_row = None, None
        self.visible_supplier_ids = None
        self.loading = True
        self.state = RfqDraftState(self.w.request, headers)
        self.names = {r[0]: r[1] for r in self.w.responses}
        for form in self.forms.values():
            form.deleteLater()
        self.forms = {}
        for key in ('issued', 'expires', 'notes'):
            getattr(self, key).setText(self.state.request[key])
        self.request_reason.clear()
        self.active_line = None
        self.line_dirty = False
        self.ready, self.loading = True, False
        self.w.search_button.setEnabled(self.w.session.can('purchases.rfq.manage') and self.state.request['state'] == 'open')
        self.w.edit_button.setEnabled(self.w.session.can('purchases.rfq.manage') and self.state.request['state'] == 'open')
        self.quote_button.setEnabled(self.w.session.can('purchases.rfq.quotes') and self.state.request['state'] == 'open')
        self.import_button.setEnabled(self.quote_button.isEnabled())
        self.w.suppliers_button.setEnabled(True)
        self.sync()
        self.changed()

    def clear(self):
        self.finish()
        self.ready = False
        self.loading = True
        self.panel.hide()
        self.state = RfqDraftState()
        self.active_line = None
        self.line_dirty = False
        self.preview_values = {}
        self.version += 1
        self.w.matrix.load(None, (), {})
        self.w.totals.load(None, (), {})
        for form in self.forms.values():
            form.loading = True
            form.deleteLater()
        self.forms = {}
        self.save_button.setEnabled(False)
        self.w.search_button.setEnabled(False)
        self.w.suppliers_button.setEnabled(False)
        self.loading = False

    def revert(self):
        if not self.confirm_leave():
            return
        self.clear()
        self.w.reload(force=True)

    def new_request(self):
        self.w.request = self.state.request
        self.w.responses, self.w.offers = (), {}
        self.loaded({})
        self.state.original_request = None
        self.w.meta.setText('طلب جديد — احفظ الأصناف والموردين أولًا، ثم أدخل الأسعار في الجدول نفسه')

    def source(self, index):
        return self.w.proxy.mapToSource(index) if index.model() is self.w.proxy else index

    def sid(self, index):
        return self.w.matrix.responses[index.column()-3][0]

    def lines(self, index):
        return self.state.lines(self.sid(index), self.state.request['lines'][index.row()]['id'])

    def can_edit(self, index):
        if not self.ready or self.busy or not index.isValid() or self.state.request['state'] != 'open':
            return False
        if index.column() == 1:
            return self.w.session.can('purchases.rfq.manage')
        return (index.column() >= 3 and self.w.request_id is not None and not self.state.request_dirty
                and self.w.session.can('purchases.rfq.quotes'))

    def cell_text(self, index, part):
        if index.column() == 1:
            line = self.state.request['lines'][index.row()]
            return self.state.request_raw.get(line['key'], str(line['qty']))
        lines = self.lines(index)
        if not lines:
            return ('', str(self.state.request['lines'][index.row()]['qty']), '')[part]
        line = lines[0]
        key = (self.sid(index), line.lot_key, part)
        if key in self.state.raw:
            return self.state.raw[key]
        return (fmt(line.unit_price) if line.unit_price is not None else '', str(line.available_qty), line.dot or '')[part]

    def prepare_cell(self):
        if not self.commit_line():
            return False
        self.active_line = None
        if self.panel.widget() is self.line_fields:
            self.panel.hide()
            self.w.table.set_summary_visible(True)
            self.w.hint.show()
        return True

    def set_cell(self, index, value):
        if not self.prepare_cell():
            return False
        part, text = value
        try:
            if index.column() == 1:
                if not self.structure_allowed():
                    return False
                line = self.state.request['lines'][index.row()]
                try:
                    qty = int(text)
                    RequestLine(line['key'],line['item_id'],qty,line['minimum_year'],line['notes']).validate()
                except (ValueError,TypeError) as error:
                    self.state.request_raw[line['key']] = text
                    self.w.notice.show_message(str(error))
                else:
                    self.state.request_raw.pop(line['key'],None)
                    line['qty'] = qty
            else:
                self.state.set_cell(self.sid(index), self.state.request['lines'][index.row()]['id'], part, text)
        except (ValueError, TypeError) as error:
            self.w.notice.show_message(str(error))
            return False
        self.sync(reset=False)
        self.w.matrix.dataChanged.emit(index, index, [])
        self.changed()
        return True

    def finish(self):
        for delegate in self.delegates:
            delegate.finish()

    def sync(self, reset=True):
        responses = []
        for sid in self.state.request['supplier_ids']:
            q = self.state.quotes.get(sid)
            responses.append((sid, self.names.get(sid, str(sid)), q['id'] if q else None,
                              q['state'] if q else None))
        if self.visible_supplier_ids is not None:
            responses = [row for row in responses if row[0] in self.visible_supplier_ids]
        offers = {sid: Offer(q['id'] or 0, sid, self.names.get(sid, str(sid)), q['terms'], tuple(q['lines']), (),
                             q['state'], q['expires']) for sid, q in self.state.quotes.items()}
        if reset:
            self.w.matrix.load(self.state.request, responses, offers)
            self.w.totals.load(self.state.request, responses, offers)
        else:
            self.w.matrix.request, self.w.matrix.offers = self.state.request, offers
            self.w.matrix.responses = tuple(responses)
            self.w.totals.responses = tuple(responses)
        request = self.state.request
        quantity = 'غير مكتمل' if self.state.request_raw else ltr(str(sum(line['qty'] for line in request['lines'])))
        self.w.meta.setText(f"{ltr(request['number'])} · إصدار {request['revision_no']} · "
                            f"{ltr(request['issued'])} — صالح حتى {ltr(request['expires'])} · "
                            f"{len(request['lines'])} أصناف · إجمالي الكمية: {quantity} · {len(responses)} موردين")
        self.w.table.caption.setText('إجمالي بنود عرض المورد\nليست خطة شراء معتمدة')
        self.w.references.ensure(line['item_id'] for line in self.state.request['lines'])

    def changed(self):
        if self.loading:
            return
        self.version += 1
        if hasattr(self.w, 'comparison'):
            self.w.comparison.invalidate()
        dirty = self.state.dirty or self.line_dirty
        self.save_button.setEnabled(self.ready and dirty and not self.busy)
        self.w.approve_button.setEnabled(False)
        self.w.hint.setText('تغييرات غير محفوظة — لا اعتماد قبل الحفظ وإعادة المقارنة' if dirty
                            else 'المبالغ معاينة عروض؛ الاعتماد والاستلام لا يتغيران تلقائيًا')
        self.w.matrix.headerDataChanged.emit(Qt.Orientation.Horizontal, 0, self.w.matrix.columnCount()-1)
        self.preview_values = {}
        self.w.totals.dataChanged.emit(self.w.totals.index(0, 0),
                                       self.w.totals.index(0, self.w.totals.columnCount()-1), [])
        if not self.preview_timer.isActive():
            self.preview_timer.start()

    def _request_changed(self):
        if not self.ready or self.loading:
            return
        if not self.structure_allowed():
            return
        for key in ('issued', 'expires', 'notes'):
            self.state.request[key] = getattr(self, key).text()
        self.changed()

    def structure_allowed(self):
        if not self.w.session.can('purchases.rfq.manage'):
            self.w.notice.show_message('لا تملك صلاحية تعديل الطلب')
            return False
        if any(self.state.quote_dirty(sid) for sid in self.state.quotes):
            self.w.notice.show_message('احفظ عروض الموردين أو تراجع عنها قبل تعديل بنية الطلب')
            return False
        return True

    def lookup(self, query, limit):
        if self.w.session.can('purchases.rfq.manage'):
            return suppliers.search(self.w.session.con, query, limit=limit)
        from morv.core.text import norm_ar
        return [(r[0], r[1], '') for r in self.w.responses if norm_ar(query) in norm_ar(r[1])][:limit]

    def participants_changed(self):
        if self.loading or self.w._loading_parties or not self.ready:
            return
        self.finish()
        if not self.w.session.can('purchases.rfq.manage'):
            wanted = set(self.w.parties.selected_ids())
            self.visible_supplier_ids = wanted
            responses = [r for r in self.w.responses if r[0] in wanted]
            self.w.matrix.load(self.state.request, responses, self.w.matrix.offers)
            self.w.totals.load(self.state.request, responses, self.w.matrix.offers)
            return
        if not self.structure_allowed():
            self.loading = True
            wanted = set(self.state.request['supplier_ids'])
            for i in range(self.w.parties.model.rowCount()):
                item = self.w.parties.model.item(i)
                item.setCheckState(Qt.CheckState.Checked if item.data(Qt.ItemDataRole.UserRole) in wanted else Qt.CheckState.Unchecked)
            self.loading = False
            return
        ids = sorted(self.w.parties.selected_ids())
        for sid in ids:
            if sid not in self.names:
                self.names[sid] = suppliers.get(self.w.session.con, sid).name
        self.state.request['supplier_ids'] = ids
        self.sync()
        self.changed()

    def panel_for(self, widget):
        self.finish()
        self.w.query.hide()
        self.w.parties.hide()
        self.w.details.hide()
        opening = not (self.panel.isVisible() and self.panel.widget() is widget)
        if self.panel.widget() is not widget:
            previous = self.panel.takeWidget()
            if previous is not None:
                previous.hide()
                previous.setParent(self.w)
            self.panel.setWidget(widget)
            widget.show()
        self.panel.verticalScrollBar().setValue(0)
        self.panel.setVisible(opening)
        self.w.table.set_summary_visible(not opening)
        self.w.hint.setVisible(not opening)

    def toggle_add(self):
        self.request_row = None
        self.add_button.setText('إضافة السطر')
        self.panel_for(self.add_fields)
        self.item.setFocus()

    def select_item(self, item_id, name):
        self.selected_item = (item_id, name)
        self.item.setPlaceholderText(name)
        QTimer.singleShot(0, self.quantity, self.quantity.setFocus)

    def add_item(self):
        self.finish()
        try:
            if not self.structure_allowed() or self.selected_item is None:
                raise RfqError('اختر صنفًا من نتائج البحث')
            qty = int(self.quantity.text())
            year = int(self.year.text()) if self.year.text().strip() else None
            if self.request_row is None:
                self.state.add_item(*self.selected_item, qty, year, self.item_notes.text())
            else:
                row = self.state.request['lines'][self.request_row]
                item_id, name = self.selected_item
                RequestLine(row['key'], item_id, qty, year, self.item_notes.text()).validate()
                row.update(item_id=item_id, item_snapshot=dict(id=item_id, name=name),
                           qty=qty, minimum_year=year, notes=self.item_notes.text())
                self.state.request_raw.pop(row['key'], None)
        except ValueError as error:
            self.w.notice.show_message(str(error))
            return
        self.selected_item = None
        self.item.clear()
        self.panel.hide()
        self.w.table.set_summary_visible(True)
        self.w.hint.show()
        self.sync()
        self.changed()

    def edit_requested(self):
        self.finish()
        if not self.structure_allowed():
            return
        index = self.source(self.w.table.fixed.currentIndex())
        if not index.isValid():
            index = self.source(self.w.table.view.currentIndex())
        if not index.isValid():
            self.w.notice.show_message('حدد صنفًا من الجدول أولًا')
            return
        self.request_row = index.row()
        line = self.state.request['lines'][self.request_row]
        self.selected_item = (line['item_id'], line['item_snapshot']['name'])
        self.item.setPlaceholderText(self.selected_item[1])
        self.quantity.setText(self.state.request_raw.get(line['key'], str(line['qty'])))
        self.year.setText(str(line['minimum_year']) if line['minimum_year'] else '')
        self.item_notes.setText(line['notes'])
        self.add_button.setText('تطبيق تعديل السطر')
        self.panel_for(self.add_fields)

    def remove_requested(self):
        self.finish()
        if not self.structure_allowed():
            return
        index = self.source(self.w.table.fixed.currentIndex())
        if not index.isValid():
            self.w.notice.show_message('حدد صنفًا من الجدول أولًا')
            return
        if not ask(self.w, 'حذف سطر من المسودة', 'حذف الصنف المحدد؟ لن تتغير الإصدارات المحفوظة.'):
            return
        line = self.state.request['lines'].pop(index.row())
        self.state.request_raw.pop(line['key'], None)
        self.sync()
        self.changed()

    def selected_line(self, sid):
        index = self.source(self.w.table.view.currentIndex())
        row = index.row() if index.isValid() else 0
        column = next((i+3 for i, response in enumerate(self.w.matrix.responses) if response[0] == sid), -1)
        if column >= 3 and row < self.w.matrix.rowCount():
            self.show_line(self.w.matrix.index(row, column))

    def _header(self, column):
        if column >= 3:
            self.show_quote(self.w.matrix.responses[column-3][0])

    def show_quote(self, sid=None):
        if (not self.ready or self.state.request_dirty or self.w.request_id is None
                or not self.w.session.can('purchases.rfq.quotes') or self.state.request['state'] != 'open'):
            self.w.notice.show_message('احفظ الطلب أولًا قبل تحرير العروض')
            return
        if type(sid) is not int:
            index = self.source(self.w.table.view.currentIndex())
            sid = self.sid(index) if index.isValid() and index.column() >= 3 else next(iter(self.state.request['supplier_ids']), None)
        if sid is None:
            return
        if sid not in self.forms:
            self.forms[sid] = QuoteFields(self, sid)
            self.forms[sid].hide()
        self.current_sid = sid
        self.panel_for(self.forms[sid])

    def show_line(self, index):
        if not self.can_edit(index):
            return
        self.finish()
        if not self.commit_line():
            return
        sid = self.sid(index)
        line_id = self.state.request['lines'][index.row()]['id']
        lines = self.state.lines(sid, line_id)
        if not lines:
            lines = (self.state.add_lot(sid, line_id),)
        self.loading = True
        self.active_line = (sid, line_id)
        self.lot.clear()
        for line in lines:
            self.lot.addItem(line.dot or 'DOT غير محدد', line.lot_key)
        self.loading = False
        self._lot_changed()
        self.panel_for(self.line_fields)

    def _lot_changed(self):
        if self.loading or not self.active_line:
            return
        if self.line_dirty and not self.commit_line():
            self.loading = True
            self.lot.setCurrentIndex(self.lot.findData(self.current_line.lot_key))
            self.loading = False
            return
        sid, line_id = self.active_line
        line = next((ln for ln in self.state.lines(sid, line_id) if ln.lot_key == self.lot.currentData()), None)
        if line is None:
            return
        self.line_loading = True
        self.current_line = line
        raw = self.state.raw
        for editor, value in ((self.line_price, raw.get((sid,line.lot_key,0),fmt(line.unit_price) if line.unit_price is not None else '')),
                              (self.line_qty, raw.get((sid,line.lot_key,1),str(line.available_qty))),
                              (self.line_dot, raw.get((sid,line.lot_key,2),line.dot or '')),
                              (self.discount, fmt(line.discount.value)),
                              (self.tax_rate, fmt(line.tax_rate_bp) if line.tax_rate_bp is not None else ''),
                              (self.freight_share, fmt(line.freight_share) if line.freight_share is not None else ''),
                              (self.line_notes, line.notes)):
            editor.setText(value)
        for editor, value in ((self.discount_kind, line.discount.kind), (self.deductible, line.deductible),
                              (self.conformity, line.conformity)):
            editor.setCurrentIndex(editor.findData(value))
        self.alternative_id = line.offered_item_id
        self.alternative.setPlaceholderText('الصنف الأصلي' if line.offered_item_id is None else 'بديل محفوظ')
        self.line_loading = False
        self.line_dirty = any(key[:2] == (sid, line.lot_key) for key in raw)

    def _line_changed(self, *_args):
        if self.loading or self.line_loading or not self.active_line:
            return
        self.line_dirty = True
        sid, _line_id = self.active_line
        self.state.errors[(sid, self.current_line.lot_key, 'fields')] = 'تفاصيل دفعة غير مطبقة'
        self.changed()

    def commit_line(self):
        if not self.active_line or not self.line_dirty:
            return True
        sid, _line_id = self.active_line
        old = self.current_line
        try:
            line = replace(old, unit_price=parse_money(self.line_price.text()) if self.line_price.text().strip() else None,
                           available_qty=int(self.line_qty.text()), dot=self.line_dot.text().strip() or None,
                           discount=Discount(self.discount_kind.currentData(), parse_money(self.discount.text() or '0')),
                           tax_rate_bp=parse_money(self.tax_rate.text()) if self.tax_rate.text().strip() else None,
                           deductible=self.deductible.currentData(), conformity=self.conformity.currentData(),
                           freight_share=parse_money(self.freight_share.text()) if self.freight_share.text().strip() else None,
                           notes=self.line_notes.text(), offered_item_id=self.alternative_id)
            line.validate()
        except (ValueError, TypeError) as error:
            self.w.notice.show_message(str(error))
            return False
        self.state.replace_line(sid, old, line)
        for cache in (self.state.errors, self.state.raw):
            for key in list(cache):
                if key[:2] == (sid, old.lot_key):
                    cache.pop(key)
        self.current_line = line
        self.line_dirty = False
        self.sync(reset=False)
        self.changed()
        return True

    def remove_lot(self):
        if not self.active_line:
            return
        sid, line_id = self.active_line
        key = self.lot.currentData()
        quote = self.state.quote(sid)
        quote['lines'] = tuple(ln for ln in quote['lines']
                               if not (ln.request_line_id == line_id and ln.lot_key == key))
        for cache in (self.state.raw, self.state.errors):
            for name in list(cache):
                if name[:2] == (sid, key):
                    cache.pop(name)
        self.active_line, self.line_dirty = None, False
        self.panel.hide()
        self.w.table.set_summary_visible(True)
        self.sync(reset=False)
        self.changed()

    def new_lot(self):
        if not self.active_line or not self.commit_line():
            return
        sid, line_id = self.active_line
        line = self.state.add_lot(sid, line_id, quantity=1)
        self.lot.addItem('DOT غير محدد', line.lot_key)
        self.lot.setCurrentIndex(self.lot.count()-1)
        self.sync(reset=False)
        self.changed()

    def edit_line_tiers(self):
        if not self.active_line or not self.commit_line():
            return
        line = self.current_line
        dialog = TierDialog(line.tiers, quantity=True, mode=line.tier_mode, parent=self.w)
        if dialog.exec():
            new = replace(line, tiers=tuple(dialog.tiers), tier_mode=dialog.mode.currentData())
            self.state.replace_line(self.active_line[0], line, new)
            self.current_line = new
            self.changed()

    def import_excel(self):
        self.finish()
        if not self.commit_line():
            return
        self.show_quote()
        sid = getattr(self, 'current_sid', None)
        if sid is None:
            return
        path, _ = QFileDialog.getOpenFileName(self.w, 'استيراد عرض المورد للمراجعة', '', 'Excel (*.xlsx)')
        if not path:
            return
        if self.state.quote_dirty(sid) and not ask(self.w, 'استبدال مسودة العرض', 'استبدال أسطر المورد الحالي ببيانات الملف؟'):
            return
        try:
            imported = rfq_excel.read_quote(self.w.session.con, self.w.session.user, self.w.request_id, path)
        except (ValueError, OSError) as error:
            self.w.notice.show_message(str(error))
            return
        q = self.state.quote(sid)
        q['lines'] = tuple(imported.lines)
        for cache in (self.state.raw, self.state.errors):
            for key in list(cache):
                if key[0] == sid:
                    cache.pop(key)
        self.active_line, self.line_dirty = None, False
        form = self.forms[sid]
        head = imported.header
        form.reference.setText(head['reference'] or q['reference'])
        if head['price_mode']:
            form.mode.setCurrentIndex(form.mode.findData(head['price_mode']))
        for key, name in (('freight', 'freight_amount'), ('payment_days', 'payment_days'),
                          ('lead_days', 'lead_days'), ('warranty', 'warranty')):
            if head[key] not in (None, ''):
                form.editors[name][0].setText(fmt(head[key]) if key == 'freight' else str(head[key]))
        self.sync(reset=False)
        self.changed()

    def save(self):
        if self.busy or not self.ready:
            return
        self.finish()
        if not self.commit_line():
            return
        for form in self.forms.values():
            form.flush()
        self.busy = True
        reload_saved = False
        try:
            if self.state.request_dirty or self.w.request_id is None:
                if self.state.original_quotes and not ask(self.w, 'إصدار جديد للطلب',
                        'ستبقى العروض المحفوظة في الإصدار السابق دون نقل أسعارها تلقائيًا. هل تحفظ إصدار الطلب الجديد؟'):
                    return
                self.w.saved = self.state.save_request(self.w.session.con, self.w.session.user, self.request_reason.text())
                self.w.request_id = self.w.saved.request_id
                reload_saved = True
            else:
                saved, error = self.state.save_quotes(self.w.session.con, self.w.session.user)
                if saved:
                    from morv.infra.rfq import Saved
                    self.w.saved = Saved(self.w.request_id, self.state.request['revision_id'], self.state.request['revision_no'])
                if error:
                    sid, message = error
                    self.w.notice.show_message(f'حُفظ {len(saved)} عرض؛ لم يُحفظ عرض {self.names.get(sid,sid)}: {message}')
                else:
                    self.w.notice.show_message(f'تم حفظ {len(saved)} عرض؛ لا قيد أو حركة مخزون', 'success')
                    reload_saved = bool(saved)
                for sid in saved:
                    if sid in self.forms:
                        self.forms[sid].loading = True
                        self.forms[sid].reason.clear()
                        self.forms[sid].loading = False
                self.sync(reset=False)
        except Exception as error:
            self.w.notice.show_message(str(error))
        finally:
            self.busy = False
            self.changed()
        if reload_saved:
            self.w.reload(force=True)

    def confirm_leave(self):
        self.finish()
        return not (self.state.dirty or self.line_dirty) or ask(self.w, 'تعديلات غير محفوظة', 'الخروج والتراجع عن التغييرات غير المحفوظة؟', danger=True)

    def _price_start(self):
        if self.preview_running:
            self.preview_again = True
            return
        version = self.version
        values = [(sid, tuple(q['lines']), q['terms']) for sid, q in self.state.quotes.items()]
        errors = set(k[0] for k in self.state.errors)
        dirty_request = self.state.request_dirty
        self.preview_running = True

        def calculate(_con):
            result = {}
            for sid, lines, terms in values:
                try:
                    if (dirty_request or sid in errors or not lines or terms.unmodeled_conditions.strip()
                            or any(ln.unit_price is None for ln in lines)):
                        raise RfqError('الحساب غير مكتمل')
                    result[sid] = price_basket(lines, terms, tuple(ln.available_qty for ln in lines))
                except ValueError:
                    result[sid] = None
            return result

        def done(result, error):
            self.preview_running = False
            if self.preview_again or version != self.version:
                self.preview_again = False
                self.preview_timer.start()
                return
            self.preview_values = result or {} if not error else {}
            self.w.totals.dataChanged.emit(self.w.totals.index(0, 0),
                                           self.w.totals.index(0, self.w.totals.columnCount()-1), [])

        run_async(calculate, done, self.w, self.w.session.con)
