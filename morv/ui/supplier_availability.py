"""Explicit supplier free-balance confirmations through the canonical availability service."""
import uuid

from PySide6.QtWidgets import QCheckBox, QComboBox, QLineEdit

from morv.core.rfq import RfqError
from morv.core.text import ltr
from morv.infra import rfq_identity, supplier_offers
from morv.ui.modal import Modal
from morv.ui.widgets import field, int_edit, muted, whole_number


class AvailabilityDialog(Modal):
    release_on_close = True

    def __init__(self, session, offer_id, parent=None, *, revision_id=None, lot_id=None):
        super().__init__('تحديث الكمية المتاحة',parent)
        self.session = session
        self.key = uuid.uuid4().hex
        self.source = supplier_offers.get_offer(session.con,session.user,offer_id)
        if revision_id is not None and self.source['id'] != revision_id:
            raise RfqError('تغير إصدار العرض؛ أعد فتحه')
        self.lot = QComboBox()
        for line,detail in zip(self.source['lines'],self.source['line_details'],strict=True):
            self.lot.addItem(f"{detail['item']['name']} · DOT {line.dot or '—'}",
                             dict(detail, quantity_known=line.quantity_known))
        self.mode = QComboBox()
        self.mode.addItem('تحديد المتاح الآن','balance')
        self.mode.addItem('إضافة كمية جديدة','add')
        self.quantity = int_edit()
        self.reason = QLineEdit()
        self.confirmed = QCheckBox('أكد المورد الكمية المدخلة')
        self.status = muted('')
        self.quantity_field = field('الكمية', self.quantity)
        self.quantity.setPlaceholderText('المتاح الآن خارج الالتزامات')
        self.body.addWidget(field('الصنف / DOT',self.lot))
        self.body.addWidget(self.status)
        self.body.addWidget(field('طريقة التحديث',self.mode))
        self.body.addWidget(self.quantity_field)
        self.body.addWidget(self.confirmed)
        self.body.addWidget(field('ملاحظات أو مرجع التأكيد — اختياري',self.reason))
        self.body.addWidget(muted('لا تشمل الكمية المتاحة ما سبق اعتماده أو استلامه. '
            'تظل الكمية مشتركة مع عروض المورد الأخرى، ولا يغيّر التحديث أسعار العروض أو اعتماداتها. '
            'لتغيير كمية العرض المسجلة نفسها، عدّل العرض.'))
        if lot_id is not None:
            for index in range(self.lot.count()):
                if self.lot.itemData(index)['lot_id'] == lot_id:
                    self.lot.setCurrentIndex(index)
                    break
            else:
                raise RfqError('الدفعة غير موجودة في العرض الحالي')
        self.lot.currentIndexChanged.connect(self.change_lot)
        self.mode.currentIndexChanged.connect(self.change_mode)
        self.show_balance()
        self.save_button = self.add_footer('حفظ الكمية',self.save)
        self.save_button.setEnabled(session.can('purchases.rfq.quotes') and self.lot.count()>0
                                    and self.source['state']=='offered'
                                    and bool(self.lot.currentData()['quantity_known']))

    def change_lot(self, *_):
        self.quantity.clear()
        self.reason.clear()
        self.confirmed.setChecked(False)
        self.show_balance()

    def change_mode(self, *_):
        self.quantity.clear()
        self.confirmed.setChecked(False)
        self.quantity.setPlaceholderText('الكمية الإضافية' if self.mode.currentData()=='add'
                                         else 'المتاح الآن خارج الالتزامات')

    def show_balance(self):
        detail = self.lot.currentData()
        if detail is None:
            self.status.setText('لا توجد دفعات في هذا الإصدار')
            return
        known = detail['quantity_known']
        if hasattr(self, 'save_button'):
            self.save_button.setEnabled(known and self.session.can('purchases.rfq.quotes')
                                        and self.source['state'] == 'offered')
        for widget in (self.quantity, self.mode, self.reason, self.confirmed):
            widget.setEnabled(known)
        if not known:
            self.status.setText('الكمية غير محددة. عدّل العرض وسجل كمية مؤكدة من المورد أولًا.')
            return
        self.balance = rfq_identity.balance(self.session.con,self.session.user,detail['lot_id'])
        b = self.balance
        free = str(b['available']) if b['available'] is not None else 'غير مؤكد؛ راجع المورد'
        self.status.setText(f"المعتمد أو المستلم من الدفعة: {ltr(str(b['used']))}\n"
                            f"المعتمد أو المستلم للصنف لدى المورد: {ltr(str(b['group_used']))}\n"
                            f"المتاح الحالي: {ltr(free) if b['available'] is not None else free}")

    def save(self):
        try:
            detail = self.lot.currentData()
            if detail is None:
                raise RfqError('اختر الصنف أولًا')
            if not detail['quantity_known']:
                raise RfqError('حدد الكمية في إصدار جديد من العرض أولًا')
            reason = self.reason.text().strip()
            if not self.confirmed.isChecked() and len(reason)<3:
                raise RfqError('أكد الكمية مع المورد، ثم ضع علامة التأكيد أو سجل مرجعًا')
            evidence = ('تأكيد المستخدم لكمية المورد' + (' — ' + reason if reason else '')
                        if self.confirmed.isChecked() else reason)
            rfq_identity.confirm(self.session.con,self.session.user,lot_id=detail['lot_id'],mode=self.mode.currentData(),
                quantity=whole_number(self.quantity.text()),expected_token=self.balance['token'],request_key=self.key,
                reason=evidence,expected_revision=self.source['id'])
        except (ValueError,TypeError) as error:
            self.notice.show_message(str(error))
            return
        self.accept()
