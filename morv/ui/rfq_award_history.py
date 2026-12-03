"""Offer-linked approval history and explicit cancellation of unreceived plan quantities."""
import uuid

from PySide6.QtWidgets import QLineEdit

from morv.infra import rfq_awards
from morv.infra.db.connection import DatabaseFailure
from morv.ui.document_table import HistoryDialog, HistoryRecord
from morv.ui.modal import Modal
from morv.ui.widgets import field, muted


class CancelPlanDialog(Modal):
    release_on_close = True

    def __init__(self, session, award_id, parent=None):
        super().__init__('إلغاء متبقي خطة الشراء',parent)
        self.session, self.award_id, self.saved = session, award_id, False
        self.key = uuid.uuid4().hex
        note = muted('يلغي الإجراء كل الكميات غير المستلمة في الخطة، لجميع مورديها. '
                     'لا يغير المستلم أو الفواتير المرحلة ولا يعيد إتاحتهما.')
        self.body.addWidget(note)
        self.reason = QLineEdit()
        self.body.addWidget(field('سبب إلغاء المتبقي',self.reason))
        self.add_footer('إلغاء المتبقي',self.save,danger=True)

    def save(self):
        try:
            rfq_awards.cancel_award(self.session.con,self.session.user,award_id=self.award_id,
                request_key=self.key,reason=self.reason.text())
        except (ValueError,DatabaseFailure) as error:
            self.notice.show_message(str(error))
            return
        self.saved = True
        self.accept()


class OfferAwardsDialog(HistoryDialog):
    def __init__(self, session, offer_id, parent=None):
        super().__init__('اعتمادات خطط الشراء المرتبطة بالعرض',parent,
            headings=['الاعتماد','التاريخ','الاقتصادي (ج.م)','المستحق (ج.م)','غير المستلم'],
            money_columns=(2,3),reverse_text='إلغاء متبقي الخطة')
        self.session, self.offer_id = session, offer_id
        self.changed = False
        self._fill()

    def _fill(self):
        user, offer_id = self.session.user, self.offer_id

        def fetch(con):
            awards = rfq_awards.get_awards(con,user,offer_id=offer_id)
            return [HistoryRecord(a['id'],[str(a['id']),a['created_at'],a['economic'],a['payable'],
                str(sum(line['remaining'] for line in a['lines']))],
                a['effective'] and self.session.can('purchases.rfq.cancel',con),
                '\n'.join([f'سبب القرار: {a["reason"]}',
                    *[f'{line["supplier"]} · كمية {line["qty"]} · مستلم {line["received"]} · ملغى {line["cancelled"]} · متبقٍ {line["remaining"]}'
                      for line in a['lines']]])) for a in awards]

        self.reload_records(fetch,self.session.con,empty_text='لا توجد اعتمادات استخدمت هذا العرض.')

    def reverse_selected(self):
        self.reverse_with(lambda key:CancelPlanDialog(self.session,key,self),'أُلغي المتبقي دون تغيير المستلم')
