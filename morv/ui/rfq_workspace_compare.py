"""Workspace comparison orchestration reusing existing plan actions and authoritative award services."""
from datetime import date

from PySide6.QtCore import QEvent, QObject
from PySide6.QtWidgets import QHBoxLayout, QLabel, QLineEdit, QVBoxLayout, QWidget

from morv.core.money import fmt
from morv.core.rfq_compare import line_issues, offer_issues
from morv.core.text import ltr
from morv.infra import rfq_awards
from morv.infra.db.connection import read_snapshot
from morv.ui.rfq_compare_dialog import CompareModel, ComparisonActions, QuantityEditor
from morv.ui.widgets import field, icon_button, muted, space_button_icon
from morv.ui.workers import run_async


class WorkspaceComparison(ComparisonActions, QObject):
    def __init__(self, window):
        super().__init__(window)
        self.w, self.session, self.request_id = window, window.session, window.request_id
        self.data = None
        self.today = date.today().isoformat()
        self.method, self.plan, self.error, self._key, self._cancel = 'manual', None, '', None, False
        self.busy, self.checking, self.valid, self.version = False, False, False, 0
        self.can_view = False
        self.ranked, self.winners = {}, set()
        self.saved = None
        self.notice = window.notice
        self.editor = window.editing
        self.approve_button = window.approve_button
        self.approve_button.clicked.disconnect()
        self.approve_button.clicked.connect(self.approve)
        self.approve_button.setToolTip('احفظ التغييرات ثم قارن وحدد الكميات وسبب الاختيار عند الحاجة.')
        self.panel = QWidget(window)
        layout = QVBoxLayout(self.panel)
        layout.setContentsMargins(0, 0, 0, 0)
        tools = QHBoxLayout()
        self.best_button = icon_button('أفضل عرض كامل', 'check')
        self.suggest_button = icon_button('اقتراح الشراء', 'fa6-magnifying-glass')
        self.manual_button = icon_button('اختيار الكميات', 'fa6-circle-dot')
        self.stop_button = icon_button('إيقاف البحث', 'close')
        self.clear_button = icon_button('تصفير', 'close')
        self.clear_button.setParent(window)
        self.clear_button.hide()
        self.stop_button.hide()
        for button in (self.best_button, self.suggest_button, self.manual_button, self.stop_button):
            tools.addWidget(button)
            space_button_icon(button)
        tools.addStretch(1)
        layout.addLayout(tools)
        self.note = muted('الأخضر: أقل سعر وحدة لدفعة صالحة تغطي المطلوب؛ ليس أقل تكلفة نهائية.')
        self.note.setWordWrap(True)
        layout.addWidget(self.note)
        self.metrics = {key: QLabel(window) for key in ('التكلفة الاقتصادية', 'المستحق', 'التغطية', 'حالة البحث')}
        for label in self.metrics.values():
            label.hide()
        self.reason = QLineEdit()
        self.reason.setPlaceholderText('سبب الاختيار؛ إلزامي لليدوي أو النقص أو التنبيهات')
        self.manual = QWidget(window)
        manual_layout = QVBoxLayout(self.manual)
        manual_layout.setContentsMargins(0, 0, 0, 0)
        clear_row = QHBoxLayout()
        clear_row.addWidget(self.clear_button)
        clear_row.addStretch(1)
        manual_layout.addLayout(clear_row)
        self.model = CompareModel((), self)
        self.view = window.add_document_table(self.model, QuantityEditor, stretch_column=CompareModel.ITEM,
                                              layout=manual_layout)
        self.quantity_delegate = window.editor
        self.editor = window.editing or self.quantity_delegate
        self.manual.hide()
        self.reason_field = field('سبب الاختيار', self.reason)
        self.reason_field.hide()
        layout.addWidget(self.reason_field)
        window.body.insertWidget(window.body.indexOf(window.table), self.panel)
        window.body.insertWidget(window.body.indexOf(window.table)+1, self.manual, 1)
        self.reason.textChanged.connect(self._approval_state)
        self.best_button.clicked.connect(self.run_best)
        self.suggest_button.clicked.connect(self.run_suggestion)
        self.manual_button.clicked.connect(self.toggle_manual)
        self.stop_button.clicked.connect(self._stop)
        self.clear_button.clicked.connect(lambda: self._set_plan([], 'manual'))
        self.model.dataChanged.connect(self._edited)
        for widget in (window.parties, window.query, *([window.editing.panel] if window.editing else [])):
            widget.installEventFilter(self)
        self._approval_state()

    def eventFilter(self, watched, event):
        if event.type() in (QEvent.Type.Show, QEvent.Type.Hide):
            editing = self.w.editing
            self.panel.setVisible(not (self.w.parties.isVisible() or self.w.query.isVisible()
                                       or (editing and editing.panel.isVisible())))
        return super().eventFilter(watched, event)

    def dirty(self):
        e = self.w.editing
        return bool(e and (e.state.dirty or e.line_dirty or e.busy))

    def invalidate(self):
        self.version += 1
        self.valid = False
        self.plan = None
        if hasattr(self, 'reason_field'):
            self.reason_field.hide()
        self.ranked, self.winners = {}, set()
        self.approve_button.setEnabled(False)
        self.w.details.hide()
        self._approval_state()
        self.refresh()

    def loaded(self, data, awards):
        self.invalidate()
        self.data, self.request_id = data, self.w.request_id
        self.expected_quotes = tuple(o.quote_id for o in data['offers'])
        self.saved, self._key = None, None
        self.today = date.today().isoformat()
        self.can_view = self.session.can('purchases.rfq.view')
        self.award = next((a for a in awards if a['effective']), None)
        self.needs = {n.request_line_id: n for n in data['needs']}
        self.names = {ln['id']: ln['item_snapshot']['name'] for ln in self.w.request['lines']}
        rows = self._rows()
        self.model.beginResetModel()
        self.model.rows, self.model.quantities = tuple(rows), [0]*len(rows)
        self.model.endResetModel()
        self.manual.hide()
        self.clear_button.hide()
        self.w.table.show()
        self.w.hint.show()
        self.reason.clear()
        self.manual_button.setText('اختيار الكميات')
        self.valid = not self.award and data['state'] == 'open'
        self.note.setText('يوجد اعتماد ساري؛ تفاصيله وإلغاؤه في إجراءات الطلب الحالية.' if self.award else
                          'الأخضر: أقل سعر وحدة لدفعة صالحة تغطي المطلوب؛ ليس أقل تكلفة نهائية.')
        self._approval_state()

    def available(self):
        return (self.valid and self.data is not None and not self.w._running
                and self.can_view and self.today == date.today().isoformat())

    def _approval_state(self, *_):
        usable = self.available() and not self.dirty() and not self.busy and not self.checking
        for button in (self.best_button, self.suggest_button, self.manual_button):
            button.setEnabled(usable)
        plan = self.plan
        reason_required = plan and (self.method == 'manual' or not plan.complete or plan.warnings)
        self.approve_button.setEnabled(bool(usable and plan and self.session.can('purchases.rfq.approve')
                                            and (not reason_required or len(self.reason.text().strip()) >= 3)))

    def _busy(self, on, text=''):
        self.busy = on
        self.view.setEnabled(not on)
        if on:
            self.job_version = self.version
        super()._busy(on, text)
        self._approval_state()

    def run_best(self):
        self.finish()
        if self.available() and not self.dirty() and not self.busy and self.session.can('purchases.rfq.view'):
            super().run_best()

    def run_suggestion(self):
        self.finish()
        if self.available() and not self.dirty() and not self.busy and self.session.can('purchases.rfq.view'):
            super().run_suggestion()

    def _best_done(self, ranked, error):
        if (self.job_version != self.version or not self.available() or self.dirty()
                or not self.session.can('purchases.rfq.view')):
            self._busy(False)
            self.invalidate()
            return
        self.ranked = {self.data['offers'][r.offer_index].supplier_id: r for r in ranked or []}
        complete = [r for r in ranked or [] if r.plan and r.plan.complete]
        if not error and complete and any(not r.proven for r in ranked):
            self._busy(False)
            self._set_plan(complete[0].plan.picks, 'manual')
            self.metrics['حالة البحث'].setText('اقتراح عرض كامل — غير مثبت')
            self.show_plan()
            self.note.setText('اقتراح عرض كامل من النتائج المحسوبة؛ لم يثبت أنه الأقل تكلفة. يلزم سبب الاختيار.')
        else:
            super()._best_done(ranked, error)
        self.w.table.caption.setText('تكلفة تغطية كامل الطلب\nالمستحق | الاقتصادي · ج.م')
        self.note.setToolTip(self.note.text())
        self.note.setText('الأخضر: أقل سعر وحدة لدفعة صالحة تغطي المطلوب؛ ليس أقل تكلفة نهائية.')
        self.refresh()

    def _suggest_done(self, found, error):
        if (self.job_version != self.version or not self.available() or self.dirty()
                or not self.session.can('purchases.rfq.view')):
            self._busy(False)
            self.invalidate()
            return
        self.ranked = {}
        self.w.table.caption.setText('تكلفة الكميات المختارة\nالمستحق | الاقتصادي · ج.م')
        super()._suggest_done(found, error)
        self.refresh()

    def _edited(self, *_):
        self.version += 1
        self.ranked = {}
        self.w.table.caption.setText('تكلفة الكميات المختارة\nالمستحق | الاقتصادي · ج.م')
        super()._edited()

    def _recompute(self, status='—'):
        if not self.available() or self.dirty() or self.busy:
            self.approve_button.setEnabled(False)
            return
        super()._recompute(status)
        self.reason_field.setVisible(bool(self.plan and (self.method == 'manual' or not self.plan.complete or self.plan.warnings)))
        self._approval_state()
        self.refresh()
        self.w.hint.setText(f'{self.metrics["التغطية"].text()} · {self.metrics["حالة البحث"].text()}')
        self.show_plan()
        if not self.error:
            self.note.setToolTip(self.note.text())
            self.note.setText('الأخضر: أقل سعر وحدة لدفعة صالحة تغطي المطلوب؛ ليس أقل تكلفة نهائية.')

    def refresh(self):
        w = self.w
        if not hasattr(w, 'matrix'):
            return
        self.winners = set()
        if self.available():
            eligible = {}
            needs = {n.request_line_id: n for n in self.data['needs']}
            for offer in self.data['offers']:
                if offer_issues(offer, self.today):
                    continue
                for line in offer.lines:
                    need = needs.get(line.request_line_id)
                    if need and line.available_qty >= need.qty and not line_issues(need, line, offer.terms):
                        eligible.setdefault(need.request_line_id, []).append((offer.supplier_id, line.unit_price))
            for lid, prices in eligible.items():
                lowest = min(price for _, price in prices)
                self.winners.update((lid, sid) for sid, price in prices if price == lowest)
        for model in (w.matrix, w.totals):
            if model.rowCount():
                model.dataChanged.emit(model.index(0, 0), model.index(model.rowCount()-1, model.columnCount()-1), [])

    def show_plan(self):
        if not self.plan:
            self.w.details.hide()
            return
        plan = self.plan
        lines = [f'{self.metrics["حالة البحث"].text()} · خطة الشراء · المستحق {ltr(fmt(plan.payable))} ج.م · الاقتصادي {ltr(fmt(plan.economic))} ج.م']
        for pick in plan.picks:
            offer = self.data['offers'][pick.offer_index]
            line = offer.lines[pick.line_index]
            lines.append(f'{offer.name} · {self.names[line.request_line_id]} · الكمية {pick.qty} · DOT {line.dot or "غير محدد"}')
        for lid, qty in plan.shortfalls:
            lines.append(f'ناقص: {self.names[lid]} · {qty} وحدة — يلزم سبب اعتماد صريح')
        lines.extend(plan.warnings)
        self.w.hint.hide()
        self.w.details.setPlainText('\n'.join(lines))
        self.w.details.show()

    def toggle_manual(self):
        self.finish()
        if not self.available() or self.dirty():
            return
        opened = not self.manual.isVisible()
        self.manual.setVisible(opened)
        self.clear_button.setVisible(opened)
        self.w.table.setVisible(not opened)
        self.manual_button.setText('العودة للمقارنة' if opened else 'اختيار الكميات')

    def finish(self):
        if self.w.editing:
            self.w.editing.finish()
        # The central document delegate owns the active quantity editor.
        self.quantity_delegate.finish()

    def approve(self):
        self.finish()
        self._approval_state()
        if not self.approve_button.isEnabled():
            return
        self.checking = True
        self.view.setEnabled(False)
        self.reason.setEnabled(False)
        self._approval_state()
        data, version = self.data, self.version
        user, request_id = self.session.user, self.request_id

        def check(con):
            with read_snapshot(con):
                current = rfq_awards.load_inputs(con, user, request_id)
                awards = rfq_awards.get_awards(con, user, request_id)
                return current == data and not any(a['effective'] for a in awards)

        def checked(fresh, error):
            self.checking = False
            self.view.setEnabled(True)
            self.reason.setEnabled(True)
            if error or not fresh or version != self.version or not self.available():
                self.invalidate()
                self.notice.show_message(error or 'تغيرت البيانات أو المقارنة؛ حدّث الطلب وأعد المقارنة.')
                self._approval_state()
                return
            super(WorkspaceComparison, self).approve()
            if self.saved is None:
                self.invalidate()
            self._approval_state()

        run_async(check, checked, self.w, self.session.con)

    def accept(self):
        self.w.saved = self.saved
        self.w.reload(force=True)
