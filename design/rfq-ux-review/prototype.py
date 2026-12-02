"""Isolated RFQ UX study; current dialogs and a non-persisting editable Qt workspace."""
import json
import os
from pathlib import Path
import subprocess
import sys
import tempfile
from contextlib import closing
from dataclasses import replace
from datetime import date, timedelta

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT))

from PySide6.QtCore import QAbstractTableModel, QEvent, QModelIndex, QPoint, QRect, Qt, QTimer
from PySide6.QtGui import QColor, QFont
from PySide6.QtTest import QTest
from PySide6.QtWidgets import (
    QAbstractItemView, QApplication, QHBoxLayout, QLabel, QLineEdit,
    QMenu, QPushButton, QSpinBox, QStyledItemDelegate, QTableView, QWidget,
)

from morv.core.money import fmt, parse_money
from morv.core.rfq import Discount, QuoteLine, QuoteTerms, RequestLine
from morv.core.rfq_compare import compare_offers, line_issues, offer_issues, search
from morv.core.text import ltr
from morv.infra import rfq, rfq_awards, suppliers, users
from morv.infra.db.connection import open_db
from morv.infra.db.migrator import migrate
from morv.infra.rfq_pricing import price_basket
from morv.ui import theme, workers
from morv.ui.document_table import DocumentTableDialog
from morv.ui.rfq_compare_dialog import CompareDialog
from morv.ui.rfq_dialogs import QuoteDialog, RequestDialog
from morv.ui.session import Session
from morv.ui.item_search import ItemSearch
from morv.ui.party_search import MultiPartySearch
from morv.ui.widgets import dispose, field, icon_button, muted, space_button_icon
from tools.ui_audit import SIZES, _screen_config, _settle

NAMES = ('ميشلان', 'بريدجستون', 'هانكوك')
SPECS = ('225/55R17', '205/60R16', '205/60R16')
SUPPLIERS = ('منصور', 'الكوثر', 'المورد الثالث')
COUNTS = (10, 5, 10)
PRICES = ((21000, 22500, 12000), (22000, 21500, 11100), (20500, None, 10800))
DISP = Qt.ItemDataRole.DisplayRole


def seed(con):
    migrate(con)
    user = users.create_user(con, None, 'uxdemo', 'مدير تجريبي', 'Admin12345', 'manager')
    session = Session(con, user)
    sids = tuple(con.execute('INSERT INTO suppliers(name,name_norm,mobile) VALUES(?,?,?)',
                            (s, s, f'0100000000{i}')).lastrowid
                 for i, s in enumerate(SUPPLIERS))
    iids = tuple(con.execute(
        'INSERT INTO items(kind,code,name,name_norm,price_retail,price_wholesale,price_super) VALUES(?,?,?,?,100,100,100)',
        ('tire', f'UX-{i}', f'{name} {SPECS[i]}', name)).lastrowid for i, name in enumerate(NAMES))
    today = date.today().isoformat()
    expiry = (date.today() + timedelta(days=14)).isoformat()
    req = rfq.save_request(con, user, request_key='ux-request-fixture', issued=today, expires=expiry,
                           lines=tuple(RequestLine(str(i), iid, COUNTS[i]) for i, iid in enumerate(iids)),
                           supplier_ids=sids)
    rows = rfq.get_request(con, user, req.request_id)['lines']
    quotes = []
    for s, sid in enumerate(sids):
        terms = QuoteTerms(price_mode='exclusive', freight_amount=(8000, 15000, 0)[s],
                           invoice_discount=Discount('percent', (100, 0, 0)[s]),
                           payment_days=30, lead_days=3, warranty='وفق ضمان المصنع')
        quotes.append(rfq.save_quote(con, user, request_key=f'ux-quote-fixture-{s}',
            rfq_revision_id=req.revision_id, supplier_id=sid, reference=f'UX-{s}', issued=today,
            expires=expiry, terms=terms, lines=tuple(
                QuoteLine(row['id'], f'lot-{i}', COUNTS[i] if s != 2 else 3,
                          PRICES[s][i], dot='3826', conformity='match', tax_rate_bp=1400, deductible=True)
                for i, row in enumerate(rows))))
    return session, req, quotes


class Matrix(QAbstractTableModel):
    def __init__(self, data, colors, extra=0, empty=False):
        super().__init__()
        self.inputs, self.colors = data, colors
        self.offers = list(data['offers'])
        if extra:
            self.offers += [replace(self.offers[0], name=f'مورد {i+4}') for i in range(extra)]
        self.empty = empty
        self.base_count = 0 if empty else 3
        self.rows = [] if empty else list(zip(NAMES, SPECS, COUNTS, strict=True))
        self.edits = {}
        self.parts = {}
        self.headers = ['الصنف والمقاس', 'المطلوب', 'آخر شراء | المخزون'] + [
            o.name + ('\nعرض جزئي · شروط' if any(l.unit_price is None or l.available_qty < q for l, q in zip(o.lines, COUNTS, strict=True)) else '\nمكتمل · شروط')
            for i, o in enumerate(self.offers)]

    def rowCount(self, parent=None):
        return 0 if parent is not None and parent.isValid() else len(self.rows)

    def columnCount(self, parent=None):
        return 0 if parent is not None and parent.isValid() else len(self.headers)

    def headerData(self, section, orientation, role=DISP):
        return self.headers[section] if orientation == Qt.Orientation.Horizontal and role == DISP else None

    def values(self, row, col):
        if row >= self.base_count:
            return self.edits.get((row, col), [None, 0, None])
        line = self.offers[col-3].lines[row]
        return self.edits.get((row, col), [line.unit_price, line.available_qty, line.dot])

    def data(self, index, role=DISP):
        if not index.isValid():
            return None
        r, c = index.row(), index.column()
        if role == Qt.ItemDataRole.TextAlignmentRole:
            return int(Qt.AlignmentFlag.AlignCenter)
        if c < 3:
            if role == DISP:
                return (f'{self.rows[r][0]}\n{ltr(self.rows[r][1])}', ltr(str(self.rows[r][2])), '—\n0')[c]
            if role == Qt.ItemDataRole.ToolTipRole and c == 2:
                return 'لا شراء سابق في القاعدة التجريبية؛ المخزون السليم صفر. السعر ليس معيار الترشيح.'
            return None
        price, qty, dot = self.values(r, c)
        if role == Qt.ItemDataRole.EditRole:
            return '' if price is None else fmt(price)
        if role == DISP:
            return f'{fmt(price) if price is not None else "—"}\nمتاح: {qty}\nDOT {dot or "غير محدد"}'
        return None

    def flags(self, index):
        flags = Qt.ItemFlag.ItemIsEnabled | Qt.ItemFlag.ItemIsSelectable
        return flags | Qt.ItemFlag.ItemIsEditable if index.column() >= 3 else flags

    def setData(self, index, value, role=Qt.ItemDataRole.EditRole):
        if role != Qt.ItemDataRole.EditRole or index.column() < 3:
            return False
        vals = list(self.values(index.row(), index.column()))
        part = self.parts.get((index.row(), index.column()), 0)
        try:
            if part == 0:
                vals[0] = parse_money(value) if value.strip() else None
            elif part == 1:
                vals[1] = int(value)
                if vals[1] < 0:
                    return False
            else:
                from morv.core.dot import parse_dot
                if value:
                    parse_dot(value)
                vals[2] = value or None
        except (ValueError, TypeError):
            return False
        self.edits[index.row(), index.column()] = vals
        self.dataChanged.emit(index, index, [])
        return True


class Cells(QStyledItemDelegate):
    def __init__(self, parent, colors):
        super().__init__(parent)
        self.colors = colors

    def paint(self, painter, option, index):
        if index.column() < 3:
            return super().paint(painter, option, index)
        t = self.colors
        price, qty, _dot = index.model().values(index.row(), index.column())
        rect = option.rect.adjusted(4, 4, -4, -4)
        painter.save()
        painter.setPen(Qt.PenStyle.NoPen)
        valid = []
        model = index.model()
        if index.row() < model.base_count:
            need = model.inputs['needs'][index.row()]
            for c in range(3, model.columnCount()):
                offer = model.offers[c-3]
                p, q, _ = model.values(index.row(), c)
                issues = offer_issues(offer, date.today().isoformat()) + line_issues(need, offer.lines[index.row()], offer.terms)
                if p is not None and q >= need.qty and not issues:
                    valid.append(p)
        lowest = price is not None and qty >= model.rows[index.row()][2] and valid and price == min(valid)
        painter.setBrush(QColor(t['success_soft'] if lowest else t['surface2']))
        painter.drawRoundedRect(rect, 6, 6)
        if option.state & option.state.State_Selected:
            painter.setPen(QColor(t['primary']))
            painter.setBrush(Qt.BrushStyle.NoBrush)
            painter.drawRoundedRect(rect, 6, 6)
        lines = index.data().split('\n')
        if lowest:
            lines[0] += ' · أقل وحدة'
        for i, text in enumerate(lines):
            font = QFont(option.font)
            font.setBold(i == 0)
            painter.setFont(font)
            painter.setPen(QColor(t['success'] if i == 0 and lowest else t['text'] if i == 0 else t['muted']))
            if i == 1 and qty < index.model().rows[index.row()][2]:
                painter.setPen(QColor(t['warn']))
            painter.drawText(QRect(rect.x()+3, rect.y()+i*(38 if option.rect.height() >= 110 else 23), rect.width()-6, 23),
                             Qt.AlignmentFlag.AlignCenter, text)
        painter.restore()

    def editorEvent(self, event, model, option, index):
        from PySide6.QtCore import QEvent
        if event.type() in (QEvent.Type.MouseButtonPress, QEvent.Type.MouseButtonDblClick):
            model.parts[index.row(), index.column()] = min(2, max(0, (event.position().toPoint().y()
                                                                      - option.rect.y()-4)//23))
        return super().editorEvent(event, model, option, index)

    def createEditor(self, parent, option, index):
        view = self.parent()
        view.setRowHeight(index.row(), 114)
        view.window().frozen.setRowHeight(index.row(), 114)
        editor = QLineEdit(parent)
        editor.setProperty('uxEditor', True)
        editor.ux_index = index
        return editor

    def eventFilter(self, editor, event):
        if event.type() == QEvent.Type.KeyPress and event.key() in (Qt.Key.Key_Return, Qt.Key.Key_Enter):
            self.commit_next(editor, editor.ux_index)
            return True
        return super().eventFilter(editor, event)

    def commit_next(self, editor, index):
        self.commitData.emit(editor)
        self.closeEditor.emit(editor, QStyledItemDelegate.EndEditHint.NoHint)
        view = self.parent()
        row = (index.row()+1) % index.model().rowCount()
        nxt = index.model().index(row, index.column())
        index.model().parts[row, index.column()] = 0
        view.setCurrentIndex(nxt)
        QTimer.singleShot(0, lambda: view.edit(nxt))

    def destroyEditor(self, editor, index):
        self.parent().setRowHeight(index.row(), 78)
        frozen = getattr(self.parent().window(), 'frozen', None)
        if frozen is not None:
            frozen.setRowHeight(index.row(), 78)
        super().destroyEditor(editor, index)

    def setEditorData(self, editor, index):
        part = index.model().parts.get((index.row(), index.column()), 0)
        value = index.model().values(index.row(), index.column())[part]
        editor.setText('' if value is None else fmt(value) if part == 0 else str(value))
        editor.selectAll()

    def setModelData(self, editor, model, index):
        model.setData(index, editor.text())

    def updateEditorGeometry(self, editor, option, index):
        part = index.model().parts.get((index.row(), index.column()), 0)
        rect = self.parent().visualRect(index)
        editor.setGeometry(QRect(rect.x()+5, rect.y()+part*38+3, rect.width()-10, 38))


class Workspace(DocumentTableDialog):
    def __init__(self, data, colors, session, *, extra=0, empty=False):
        super().__init__('طلب ومقارنة عروض الموردين — نموذج معزول')
        self.colors, self.inputs, self.session = colors, data, session
        self.model = Matrix(data, colors, extra, empty)
        self.body.addWidget(muted('RFQ-000001  ·  أسعار غير شاملة VAT 14% قابلة للخصم  ·  بيانات تجريبية'))
        toolbar = QHBoxLayout()
        self.add = icon_button('إضافة صنف', 'fa6-plus')
        self.suppliers = icon_button('إضافة مورد', 'fa6-truck')
        self.details = icon_button('شروط المورد', 'fa6-percent')
        self.best = icon_button('أفضل عرض كامل', 'fa6-circle-dot')
        self.suggest = icon_button('اقتراح الشراء', 'fa6-magnifying-glass')
        self.more = icon_button('المزيد', 'fa6-eye')
        for b in (self.add, self.suppliers, self.details, self.best, self.suggest):
            toolbar.addWidget(b)
        toolbar.addStretch(1)
        toolbar.addWidget(self.more)
        self.body.addLayout(toolbar)
        self.drawer = QWidget()
        dr = QHBoxLayout(self.drawer)
        dr.setContentsMargins(0, 0, 0, 0)
        self.query = ItemSearch(self, lambda: ("tire", "battery"))
        self.query.setPlaceholderText('ابحث بالاسم أو المقاس أو الكود')
        self.qty = QSpinBox()
        self.qty.setRange(1, 9999)
        self.qty.setValue(1)
        self.qty.setMaximumWidth(90)
        self.insert = icon_button('إضافة', 'fa6-plus')
        dr.addWidget(self.query, 1)
        dr.addWidget(self.qty)
        dr.addWidget(self.insert)
        self.body.addWidget(self.drawer)
        self.drawer.hide()
        self.add.clicked.connect(self.toggle_add)
        self.insert.clicked.connect(self.add_item)
        self.supplier_drawer = QWidget()
        sd = QHBoxLayout(self.supplier_drawer)
        sd.setContentsMargins(0, 0, 0, 0)
        self.party_query = MultiPartySearch(self, label='المورد', lookup=lambda q, n: suppliers.search(session.con, q, limit=n))
        for offer in data['offers']:
            self.party_query.add_party((offer.supplier_id, offer.name, '01000000000'))
        sd.addWidget(self.party_query, 1)
        self.body.addWidget(self.supplier_drawer)
        self.supplier_drawer.hide()
        self.suppliers.clicked.connect(self.toggle_suppliers)
        self.terms = QWidget()
        tl = QHBoxLayout(self.terms)
        tl.setContentsMargins(0, 0, 0, 0)
        for caption, value in [(f'شروط {data["offers"][0].name} · خصم %', fmt(data['offers'][0].terms.invoice_discount.value)), ('شحن للطلب', fmt(data['offers'][0].terms.freight_amount)),
                               ('VAT قابلة للخصم %', '14.00'), ('التوريد · يوم', '3')]:
            e = QLineEdit(value)
            tl.addWidget(field(caption, e))
            e.textChanged.connect(self.invalidate)
        self.body.addWidget(self.terms)
        self.terms.hide()
        self.details.clicked.connect(lambda: self.terms.setVisible(not self.terms.isVisible()))
        area = QHBoxLayout()
        area.setSpacing(0)
        self.frozen = self.make_view()
        self.view = self.make_view()
        self.frozen.setFixedWidth(420)
        for c in range(self.model.columnCount()):
            self.frozen.setColumnHidden(c, c >= 3)
            self.view.setColumnHidden(c, c < 3)
        for c, w in enumerate((170, 80, 168)):
            self.frozen.setColumnWidth(c, w)
        for c in range(3, self.model.columnCount()):
            self.view.setColumnWidth(c, 214)
        self.view.horizontalHeader().setStretchLastSection(False)
        area.addWidget(self.frozen)
        area.addWidget(self.view, 1)
        self.body.addLayout(area, 1)
        self.view.verticalScrollBar().valueChanged.connect(self.frozen.verticalScrollBar().setValue)
        self.frozen.verticalScrollBar().valueChanged.connect(self.view.verticalScrollBar().setValue)
        self.frozen.setVerticalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        self.total_labels = []
        totals_row = QHBoxLayout()
        for offer in data['offers']:
            box, layout = self.document_card()
            title = QLabel(offer.name)
            title.setObjectName('cardTitle')
            value = QLabel()
            value.setWordWrap(True)
            layout.addWidget(title)
            layout.addWidget(value)
            totals_row.addWidget(box, 1)
            self.total_labels.append(value)
        self.totals_box = QWidget()
        self.totals_box.setLayout(totals_row)
        self.body.addWidget(self.totals_box)
        self.best_text = ''
        self.suggestion_text = ''
        self.plans = QLabel('اختر خطة للمراجعة؛ لا اعتماد تلقائي. تاريخ الأسعار والسجل والمستندات في «المزيد».')
        self.plans.setWordWrap(True)
        self.plans.setObjectName('cardTitle')
        self.body.addWidget(self.plans)
        self.status = muted('تعديل السعر: Enter للصنف التالي · النقر على المتاح أو DOT لتحريره · لا حفظ فعلي في النموذج')
        self.status.setWordWrap(True)
        self.body.addWidget(self.status)
        self.approve = self.add_footer('اعتماد الشراء', lambda: self.status.setText('نموذج فقط — لم يعتمد أو يرحّل شيء'), 'إغلاق')
        self.save = QPushButton('حفظ التغييرات')
        self.footer_layout.insertWidget(2, self.save)
        self.save.clicked.connect(lambda: self.status.setText('نموذج فقط — لا كتابة للطلبات أو العروض'))
        self.best.clicked.connect(self.show_best)
        self.suggest.clicked.connect(self.show_suggestion)
        self.more.clicked.connect(self.menu)
        self.model.dataChanged.connect(self.invalidate)
        for b in self.findChildren(QPushButton):
            space_button_icon(b)
        self.refresh_totals()

    def make_view(self):
        v = QTableView()
        v.setModel(self.model)
        v.setItemDelegate(Cells(v, self.colors))
        v.verticalHeader().hide()
        v.verticalHeader().setDefaultSectionSize(78)
        v.horizontalHeader().setFixedHeight(54)
        v.horizontalHeader().setMinimumSectionSize(40)
        v.setWordWrap(True)
        v.setSelectionMode(QAbstractItemView.SelectionMode.SingleSelection)
        v.setEditTriggers(QAbstractItemView.EditTrigger.DoubleClicked | QAbstractItemView.EditTrigger.EditKeyPressed)
        v.setMinimumHeight(90)
        return v

    def toggle_suppliers(self):
        opening = not self.supplier_drawer.isVisible()
        self.supplier_drawer.setVisible(opening)
        for widget in (self.totals_box, self.plans, self.status):
            widget.setVisible(not opening)

    def toggle_add(self):
        self.drawer.setVisible(not self.drawer.isVisible())
        if self.drawer.isVisible():
            self.query.setFocus()

    def _add_row(self, _item_id, _kind, name):
        self.query.setText(name)
        self.add_item()

    def add_item(self):
        if not self.query.text().strip():
            return
        row = len(self.model.rows)
        self.model.beginInsertRows(QModelIndex(), row, row)
        self.model.rows.append((self.query.text(), '', self.qty.value()))
        self.model.empty = False
        self.model.endInsertRows()
        self.invalidate()
        self.status.setText('أضيف الصنف داخل النموذج؛ البحث مطوي، والتذييل ثابت. لا حفظ فعلي.')
        self.drawer.hide()
        self.view.setFocus()

    def menu(self):
        m = QMenu(self)
        for text in ('سجل الإصدارات', 'إلغاء الطلب / سحب عرض', 'تاريخ الأسعار',
                     'PDF / Excel / واتساب حسب صلاحيات المورد', 'استلام المعتمد'):
            m.addAction(text)
        m.popup(self.more.mapToGlobal(QPoint(0, self.more.height())))

    def refresh_totals(self):
        parts = []
        for offer in self.inputs['offers']:
            if any(l.unit_price is None or l.available_qty < q for l, q in zip(offer.lines, COUNTS, strict=True)) or self.model.empty:
                parts.append(f'{offer.name}: غير مكتمل؛ لا إجمالي للطلب الكامل')
            else:
                b = price_basket(offer.lines, offer.terms, COUNTS)
                parts.append(f'{offer.name}: اقتصادي {fmt(b.economic)} | مستحق {fmt(b.payable)}')
        for label, part in zip(self.total_labels, parts, strict=True):
            label.setText(part.split(': ', 1)[1])
            label.setToolTip('بعد الخصومات والشحن والضريبة؛ ليس سعر الوحدة وحده.')

    def invalidate(self, *_):
        for label in self.total_labels:
            label.setText('بيانات معدلة — يلزم إعادة الحساب؛ لا إجمالي قديم.')
        self.plans.setText('النتيجة السابقة غير صالحة بعد التعديل؛ لا توفير أو اعتماد مبني عليها.')
        self.approve.setEnabled(False)
        self.best.setEnabled(False)
        self.suggest.setEnabled(False)

    def show_best(self):
        results = compare_offers(self.inputs['needs'], self.inputs['offers'], price_basket,
                                 date.today().isoformat())
        first = next((r for r in results if r.plan and r.proven), None)
        if first:
            plan = first.plan
            name = self.inputs['offers'][first.offer_index].name
            self.best_text = f'أفضل عرض كامل: {name} · اقتصادي {fmt(plan.economic)} · مستحق {fmt(plan.payable)}'
            self.plans.setText('\n'.join(t for t in (self.best_text, self.suggestion_text) if t))

    def show_suggestion(self):
        result = search(self.inputs['needs'], self.inputs['offers'], price_basket,
                        date.today().isoformat(), max_cases=1000)
        if result.plan:
            self.suggestion_text = f'اقتراح الشراء · اقتصادي {fmt(result.plan.economic)} · مستحق {fmt(result.plan.payable)}' + (' · تغطية كاملة' if result.plan.complete else ' · تغطية ناقصة') + (' · بحث مكتمل ضمن القيود' if result.proven else ' · غير مثبت الأمثلية')
            self.plans.setText('\n'.join(t for t in (self.best_text, self.suggestion_text) if t))
        else:
            self.suggestion_text = 'اقتراح الشراء: لم يعثر البحث المحدود على خطة؛ ليس إثباتًا لعدم وجودها.'
            self.plans.setText('\n'.join(t for t in (self.best_text, self.suggestion_text) if t))


def check_geometry(win, app):
    _settle(app)
    for c in range(3, win.model.columnCount()):
        win.view.setColumnWidth(c, max(180, (win.view.viewport().width()-2)//3))
    _settle(app)
    bounds = win.rect()
    assert app.primaryScreen().availableGeometry().contains(win.frameGeometry()), 'outside physical screen'
    for b in (win.add, win.suppliers, win.approve, win.save):
        r = QRect(b.mapTo(win, QPoint()), b.size())
        assert b.isVisible() and bounds.contains(r), (b.text(), r, bounds)
        assert b.width() >= b.fontMetrics().horizontalAdvance(b.text()) + (b.iconSize().width()+20 if not b.icon().isNull() else 20), (b.text(), b.width(), b.sizeHint().width())
    assert win.frozen.geometry().right() > win.view.geometry().right(), 'fixed columns must be on screen right'
    assert win.frozen.columnWidth(2) >= win.fontMetrics().horizontalAdvance('آخر شراء | المخزون') + 16
    assert win.frozen.horizontalScrollBar().maximum() == 0, (win.frozen.width(), win.frozen.viewport().width(), [win.frozen.columnWidth(c) for c in range(3)], win.frozen.horizontalScrollBar().maximum())
    return {'window': win.size().toTuple(), 'table_viewport': win.view.viewport().size().toTuple(),
            'frozen_widths': [win.frozen.columnWidth(c) for c in range(3)], 'row_heights': [win.view.rowHeight(r) for r in range(win.model.rowCount())],
            'supplier_columns': win.model.columnCount()-3,
            'horizontal_range': win.view.horizontalScrollBar().maximum(),
            'vertical_range': win.view.verticalScrollBar().maximum(),
            'footer': QRect(win.approve.mapTo(win, QPoint()), win.approve.size()).getRect()}


def child(out):
    app = QApplication([])
    workers.SYNC = True
    width, height = app.primaryScreen().availableGeometry().size().toTuple()
    report = {}
    with tempfile.TemporaryDirectory() as folder:
        with closing(open_db(Path(folder)/'fake-ux.db', create=True)) as con:
            session, req, quotes = seed(con)
            data = rfq_awards.load_inputs(con, session.user, req.request_id)
            baseline = '\n'.join(con.iterdump())
            for dark in (False, True):
                colors = theme.apply(app, dark=dark)
                mode = 'dark' if dark else 'light'
                for name, make in (
                    ('current_request', lambda: RequestDialog(session, req.request_id)),
                    ('current_quote', lambda: QuoteDialog(session, req.request_id, quotes[0].revision_id)),
                    ('current_compare', lambda: CompareDialog(session, req.request_id)),
                ):
                    w = make()
                    try:
                        w.show()
                        _settle(app)
                        if name == 'current_compare':
                            w.run_best()
                            _settle(app)
                        w.grab().save(str(out/f'{name}_{width}x{height}_{mode}.png'))
                    finally:
                        dispose(w, app)
                for state in ('normal', 'add', 'terms', 'ten_suppliers', 'empty', 'edited', 'added', 'suppliers'):
                    w = Workspace(data, colors, session, extra=7 if state == 'ten_suppliers' else 0,
                                  empty=state == 'empty')
                    try:
                        w.show()
                        _settle(app)
                        if state == 'add':
                            w.add.click()
                            w.query.setText('205/60R16')
                        elif state == 'added':
                            w.add.click()
                            first = rfq.get_request(con, session.user, req.request_id)['lines'][0]
                            w.query.pick(first['item_id'], 'tire', 'صنف مختار تجريبيًا')
                            assert w.model.rowCount() == 4 and not w.drawer.isVisible()
                        elif state == 'suppliers':
                            w.suppliers.click()
                            assert len(w.party_query.selected_ids()) == 3
                        elif state == 'terms':
                            w.details.click()
                        elif state == 'normal':
                            w.show_best()
                            w.show_suggestion()
                        elif state == 'edited':
                            idx = w.model.index(0, 3)
                            w.model.parts[0, 3] = 0
                            w.view.setCurrentIndex(idx)
                            w.view.edit(idx)
                            _settle(app)
                            editor = next(e for e in w.view.findChildren(QLineEdit) if e.isVisible())
                            editor.selectAll()
                            QTest.keyClicks(editor, '211.00')
                            QTest.keyClick(editor, Qt.Key.Key_Return)
                            _settle(app)
                            assert w.model.values(0, 3)[0] == 21100
                            assert w.view.currentIndex().row() == 1
                        report[f'{state}_{mode}'] = check_geometry(w, app)
                        if state == 'ten_suppliers':
                            before = w.frozen.geometry().getRect()
                            w.view.horizontalScrollBar().setValue(w.view.horizontalScrollBar().maximum())
                            _settle(app)
                            assert w.frozen.geometry().getRect() == before
                        w.grab().save(str(out/f'improved_{state}_{width}x{height}_{mode}.png'))
                    finally:
                        dispose(w, app)
            assert '\n'.join(con.iterdump()) == baseline, 'capture must not mutate stored RFQ or ledger'
    (out/f'measurements_{width}x{height}.json').write_text(json.dumps(report, indent=2), encoding='utf-8')


def main():
    out = Path(sys.argv[1]).resolve()
    out.mkdir(parents=True, exist_ok=True)
    if '--child' in sys.argv:
        child(out)
        return
    for width, height in SIZES:
        env = dict(os.environ, QT_QPA_PLATFORM=f'offscreen:configfile={_screen_config(width, height)}')
        subprocess.run([sys.executable, __file__, str(out), '--child'], env=env, check=True)


if __name__ == '__main__':
    main()
