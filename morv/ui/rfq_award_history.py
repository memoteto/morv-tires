"""Offer-linked approval history and explicit cancellation of unreceived plan quantities."""
import uuid

from PySide6.QtWidgets import QLineEdit

from morv.infra import rfq_awards, rfq_purchase
from morv.infra.db.connection import DatabaseFailure
from morv.ui import printing
from morv.ui.document_table import HistoryDialog, HistoryRecord
from morv.ui.modal import Modal
from morv.ui.widgets import field, icon_button, muted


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
        super().__init__('اعتمادات الشراء',parent,
            headings=['الاعتماد','التاريخ','تكلفة الخطة','مستحق الخطة','متبقي العرض'],
            money_columns=(2,3),reverse_text='إلغاء متبقي الخطة')
        self.session, self.offer_id = session, offer_id
        self.changed = False
        self.reverse_btn.setToolTip('يلغي جميع الكميات غير المستلمة في الخطة لجميع الموردين')
        self.receive_button = icon_button('تسجيل الاستلام', 'fa6-boxes-stacked')
        self.documents_button = icon_button('مشاركة الاعتماد', 'fa6-share-nodes')
        self.receive_button.clicked.connect(self.receive_selected)
        self.documents_button.clicked.connect(self.documents_selected)
        self.add_footer_widget(self.receive_button)
        self.add_footer_widget(self.documents_button)
        self._fill()
        self._selected()

    def _fill(self):
        self.receive_button.setEnabled(False)
        self.documents_button.setEnabled(False)
        user, offer_id = self.session.user, self.offer_id

        def fetch(con):
            awards = rfq_awards.get_awards(con,user,offer_id=offer_id)
            return [HistoryRecord(a['id'],[str(a['id']),a['created_at'].replace('T',' ').removesuffix('Z'),a['economic'],a['payable'],
                str(sum(line['remaining'] for basket in rfq_purchase.receivable(con,user,a['id'])
                        if basket['offer_id']==offer_id for line in basket['lines']))],
                a['effective'] and self.session.can('purchases.rfq.cancel',con),
                '\n'.join([*([f'سبب القرار: {a["reason"]}'] if a['reason'] else []),
                    *[f'{line["supplier"]} · كمية {line["qty"]} · مستلم {line["received"]} · ملغى {line["cancelled"]} · متبقٍ {line["remaining"]}'
                      for line in a['lines']]])) for a in awards]

        self.reload_records(fetch,self.session.con,empty_text='لا توجد اعتمادات استخدمت هذا العرض.')

    def reverse_selected(self):
        self.reverse_with(lambda key:CancelPlanDialog(self.session,key,self),'أُلغي المتبقي دون تغيير المستلم')

    def _selected(self):
        super()._selected()
        if hasattr(self, 'receive_button'):
            record = self.selected_record()
            self.receive_button.setEnabled(bool(record and not self._loading and int(record.cells[4]) > 0)
                and self.session.can('purchases.post'))
            self.receive_button.setToolTip('حدد اعتمادًا له كميات متبقية لهذا العرض'
                if not self.receive_button.isEnabled() else 'استلام الكميات المتبقية لهذا المورد فقط')
            self.documents_button.setEnabled(bool(record) and not self._loading)

    def receive_selected(self):
        from morv.ui.rfq_receive_dialog import ReceiveDialog
        record = self.selected_record()
        if not record or self._loading:
            return
        try:
            dialog = ReceiveDialog(self.session, record.key, self, offer_id=self.offer_id)
            if dialog.exec() and dialog.saved:
                self.changed = True
                self._fill()
        except (ValueError, DatabaseFailure) as error:
            self.notice.show_message(str(error))

    def documents_selected(self):
        from morv.ui.rfq_documents_dialog import SavedDocumentsDialog
        record = self.selected_record()
        if record and not self._loading:
            try:
                SavedDocumentsDialog(self.session, self, award_id=record.key, source_offer_id=self.offer_id).exec()
            except (ValueError, DatabaseFailure, OSError, printing.PrintError) as error:
                self.notice.show_message(str(error))
