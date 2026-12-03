"""Explicit supplier free-balance confirmations through the canonical availability service."""
import uuid

from PySide6.QtWidgets import QComboBox, QLineEdit

from morv.infra import rfq_identity, supplier_offers
from morv.ui.modal import Modal
from morv.ui.widgets import field, ltr_edit, muted


class AvailabilityDialog(Modal):
    release_on_close = True

    def __init__(self, session, offer_id, parent=None):
        super().__init__('تأكيد إتاحة المورد',parent)
        self.session = session
        self.key = uuid.uuid4().hex
        self.source = supplier_offers.get_offer(session.con,session.user,offer_id)
        self.lot = QComboBox()
        for line,detail in zip(self.source['lines'],self.source['line_details'],strict=True):
            self.lot.addItem(f"{detail['item']['name']} · DOT {line.dot or '—'}",detail)
        self.mode = QComboBox()
        self.mode.addItem('تأكيد رصيد حر جديد','balance')
        self.mode.addItem('إضافة كمية جديدة إلى الإتاحة','add')
        self.quantity = ltr_edit('الكمية التي أكدها المورد')
        self.reason = QLineEdit()
        self.status = muted('')
        for label,editor in [('دفعة العرض',self.lot),('الإجراء',self.mode),('الكمية',self.quantity),
                             ('مرجع تأكيد المورد — إلزامي',self.reason)]:
            self.body.addWidget(field(label,editor))
        self.body.addWidget(self.status)
        self.body.addWidget(muted('تعديل السعر لا يجدد الإتاحة. الرصيد الحر لا يشمل الكميات المحجوزة أو المستلمة. '
            'يشترك رصيد الصنف مع عروض المورد الأخرى ما لم يُثبت استقلال كمياتها. '
            'تأكيد الرصيد هنا يؤكد المتاح للدفعة ولرصيد الصنف المشترك، ولا يضيفه مرتين.'))
        self.lot.currentIndexChanged.connect(self.show_balance)
        self.show_balance()
        self.add_footer('تأكيد',self.save).setEnabled(session.can('purchases.rfq.quotes') and self.lot.count()>0)

    def show_balance(self):
        detail = self.lot.currentData()
        if detail is None:
            self.status.setText('لا توجد دفعات في هذا الإصدار')
            return
        self.balance = rfq_identity.balance(self.session.con,self.session.user,detail['lot_id'])
        b = self.balance
        free = str(b['available']) if b['available'] is not None else 'غير مؤكد؛ راجع المورد'
        self.status.setText(f"المستهلك والمحجوز لهذه الدفعة: {b['used']} · للصنف لدى المورد: {b['group_used']}\nالمتاح: {free}")

    def save(self):
        try:
            detail = self.lot.currentData()
            rfq_identity.confirm(self.session.con,self.session.user,lot_id=detail['lot_id'],mode=self.mode.currentData(),
                quantity=int(self.quantity.text()),expected_token=self.balance['token'],request_key=self.key,reason=self.reason.text())
        except (ValueError,TypeError) as error:
            self.notice.show_message(str(error))
            return
        self.accept()
