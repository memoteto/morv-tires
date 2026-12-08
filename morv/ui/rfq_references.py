"""Cached, permission-filtered RFQ item references loaded in batches outside the UI thread."""
from dataclasses import replace

from PySide6.QtCore import QEvent, QObject, Qt, QTimer
from PySide6.QtGui import QKeySequence

from morv.core.money import fmt
from morv.core.text import ltr
from morv.infra import rfq_prices
from morv.infra.db.connection import read_snapshot
from morv.ui.rfq_price_dialog import PriceHistoryDialog
from morv.ui.rfq_cell_editor import RfqReferenceDelegate, STOCK_ROLE
from morv.ui.workers import run_async


class RfqReferences(QObject):
    def __init__(self, window):
        super().__init__(window)
        self.w = window
        self.values, self.errors = {}, {}
        self.wanted, self.serial, self.running = (), 0, False
        self.timer = QTimer(self, singleShot=True, interval=0)
        self.timer.timeout.connect(self._start)
        self.delegate = RfqReferenceDelegate(window.table.fixed)
        if not getattr(window, 'advisory', False):
            window.table.fixed.setItemDelegateForColumn(2,self.delegate)
        else:
            window.table.view.viewport().installEventFilter(self)
            window.table.view.installEventFilter(self)
            window.table.fixed.installEventFilter(self)
        window.table.fixed.viewport().installEventFilter(self)
        window.table.fixed.clicked.connect(self.open_history)

    def set_data(self, values):
        self.serial += 1
        self.values, self.errors = dict(values), {}
        self.check_access()
        self.changed()

    def clear(self):
        self.set_data({})
        self.wanted = ()
        self.timer.stop()

    def ensure(self, item_ids):
        self.wanted = tuple(dict.fromkeys(item_ids))
        if not self.running and any(i not in self.values and i not in self.errors for i in self.wanted):
            self.timer.start()

    def _start(self):
        ids = tuple(i for i in self.wanted if i not in self.values and i not in self.errors)
        if self.running or not ids:
            return
        self.running = True
        serial, user = self.serial, self.w.session.user

        def load(con):
            with read_snapshot(con):
                return rfq_prices.references(con, user, ids)

        def done(values, error):
            self.running = False
            if serial == self.serial:
                if error:
                    self.errors.update(dict.fromkeys(ids, error))
                    self.w.notice.show_message('تعذر تحميل آخر شراء والمخزون: '+error)
                else:
                    self.values.update(values)
                self.check_access()
                self.changed()
            self.ensure(self.wanted)

        run_async(load, done, self.w, self.w.session.con)

    def check_access(self):
        allowed = (self.w.session.can('purchases.rfq.view')
                   and rfq_prices.can_see_purchases(self.w.session.con, self.w.session.user))
        if not allowed and any(value.cost_visible or value.purchases for value in self.values.values()):
            self.values = {i: replace(value, purchases=(), cost_visible=False)
                           for i, value in self.values.items()}
            self.changed()
        return allowed

    def changed(self):
        model = self.w.matrix
        if model.rowCount():
            first = 0 if getattr(self.w,'advisory',False) else 2
            last = model.columnCount()-1 if getattr(self.w, 'advisory', False) else 2
            model.dataChanged.emit(model.index(0,first), model.index(model.rowCount()-1,last), [])

    def purchase_data(self, item_id, role):
        if role == Qt.ItemDataRole.ToolTipRole:
            return self.data(item_id, role)
        if role not in (Qt.ItemDataRole.DisplayRole, Qt.ItemDataRole.AccessibleTextRole):
            return None
        value = self.values.get(item_id)
        if value is None:
            return 'تعذر التحميل' if item_id in self.errors else 'جار التحميل…'
        if not value.cost_visible:
            return 'غير متاح بالصلاحية'
        if not value.purchases:
            return 'لا يوجد شراء سابق'
        prices = {p.unit_price for p in value.purchases}
        dots = {p.dot for p in value.purchases}
        price = ltr(fmt(next(iter(prices)))) if len(prices)==1 else 'عدة أسعار'
        dot = next(iter(dots)) if len(dots)==1 else None
        return f'{price}\n{ltr(value.purchases[0].day)}\nDOT {ltr(dot) if dot else "متعدد" if len(dots)>1 else "غير محدد"}'

    def change_label(self, item_id, price, basis):
        value = self.values.get(item_id)
        if not value or not value.cost_visible or not value.purchases or price is None:
            return ''
        prices = {p.unit_price for p in value.purchases}
        if len(prices)!=1 or any(p.basis!=basis for p in value.purchases):
            return ''
        previous = next(iter(prices))
        if not previous:
            return ''
        delta = price-previous
        bp = (abs(delta)*10000+previous//2)//previous
        return ('↑ ' if delta>0 else '↓ ' if delta<0 else '= ')+ltr(fmt(bp)+'%')

    def data(self, item_id, role):
        value = self.values.get(item_id)
        if role == STOCK_ROLE:
            return value.stock if value else None
        if role in (Qt.ItemDataRole.DisplayRole, Qt.ItemDataRole.AccessibleTextRole):
            if value is None:
                return '—\n—'
            prices = {p.unit_price for p in value.purchases} if value.cost_visible else set()
            price = ltr(fmt(next(iter(prices)))) if len(prices)==1 else 'عدة أسعار' if prices else '—'
            return f'{price}\n{ltr(str(value.stock))}'
        if role != Qt.ItemDataRole.ToolTipRole:
            return None
        if value is None:
            return ('تعذر تحميل المرجع: '+self.errors[item_id] if item_id in self.errors
                    else 'جار تحميل آخر شراء والمخزون؛ الشرطة لا تعني صفرًا.')
        lines = ['المخزون السليم المتاح للبيع وقت التحديث: '+ltr(str(value.stock))]
        if not value.cost_visible:
            lines.append('سعر الشراء يتطلب صلاحية الشراء أو رؤية التكلفة.')
        elif not value.purchases:
            lines.append('لا توجد فاتورة شراء سابقة لهذا الصنف.')
        else:
            lines += [f'{p.supplier} · {ltr(p.day)} · فاتورة {ltr(p.ref)} · كمية {ltr(str(p.qty))}'
                      f' · {ltr(fmt(p.unit_price))} ج.م · DOT {ltr(p.dot) if p.dot else "غير محدد"}'
                      f' · {p.basis} · {p.status}' for p in value.purchases]
            lines.append('سعر الوحدة التاريخي المدخل قبل توزيع الخصومات والشحن؛ لا يتغير بالمرتجع أو عكسه.')
            lines.append('ليس التكلفة الاقتصادية ولا يدخل في اختيار المورد الفائز.')
        lines.append('اضغط لعرض العروض السابقة وأسعار شراء الصنف.')
        return '\n'.join(lines)

    def eventFilter(self, watched, event):
        if event.type() in (QEvent.Type.ToolTip, QEvent.Type.MouseButtonPress):
            self.check_access()
        elif event.type() == QEvent.Type.KeyPress and event.matches(QKeySequence.StandardKey.Copy):
            self.check_access()
        return False

    def open_history(self, index):
        if not index.isValid() or index.column()!=2 or not self.w.session.can('purchases.rfq.view'):
            return
        row = self.w.proxy.mapToSource(index).row()
        line = self.w.matrix.request['lines'][row]
        allowed = self.check_access()
        dialog = PriceHistoryDialog(self.w.session, self.w, item_id=line['item_id'],
                    item_name=line['item_snapshot']['name'], source='invoice' if allowed else 'quote')
        dialog.exec()
