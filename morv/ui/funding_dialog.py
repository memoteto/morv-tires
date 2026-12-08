"""Select real supplementary funding without turning a shortfall into a confirmation override."""
from dataclasses import replace

from PySide6.QtWidgets import QCheckBox, QComboBox, QDialog

from morv.core.money import fmt
from morv.core.text import ltr
from morv.infra import treasury
from morv.infra.purchase_payment import PurchaseFundingRequired
from morv.ui import guidance_dialog
from morv.ui.modal import Modal
from morv.ui.widgets import form, muted


class FundingDialog(Modal):
    def __init__(self, options, amount, parent=None):
        super().__init__("تغطية العجز", parent, size="small")
        self.options = tuple(options)
        self.selected = None
        self.body.addWidget(muted("يُسجَّل التمويل الحقيقي والصرف معًا، أو لا يُرحَّل أي منهما."))
        fields = form()
        self.source = QComboBox()
        self.source.addItem("اختر مصدر التمويل")
        for index, (label, _funding) in enumerate(self.options):
            self.source.addItem(label, index)
        fields.addRow("مصدر التمويل *", self.source)
        fields.addRow("العجز المطلوب", muted(ltr(f"{fmt(amount)} ج.م")))
        self.body.addLayout(fields)
        self.actual = QCheckBox("أؤكد أن التمويل تم فعليًا")
        self.body.addWidget(self.actual)
        self.confirm_btn = self.add_footer("تسجيل التمويل والصرف", self.save)
        self.confirm_btn.setAutoDefault(False)
        self.source.currentIndexChanged.connect(self._state)
        self.actual.toggled.connect(self._state)
        self._state()
        self.source.setFocus()

    def _state(self, *_args):
        self.confirm_btn.setEnabled(self.source.currentData() is not None and self.actual.isChecked())

    def save(self):
        index = self.source.currentData()
        if index is None or not self.actual.isChecked():
            return
        self.selected = self.options[index][1]
        self.accept()


def choose_funding(parent, session, error):
    options = treasury.supplemental_sources(session.con, session.user, error)
    if not options:
        guidance_dialog.show_guidance(parent, error.guidance)
        return None
    detail = replace(error.guidance, proceed_label="تغطية العجز", split_actions=True,
                     action="غطِّ العجز بتمويل فعلي، أو راجع الحركة لتعديل المبلغ أو الحساب.")
    if not guidance_dialog.show_guidance(parent, detail):
        return None
    dialog = FundingDialog(options, error.shortfall, parent)
    try:
        if dialog.exec() == QDialog.DialogCode.Accepted:
            return dialog.selected
        return None
    finally:
        dialog.deleteLater()


def post_with_funding(parent, session, attempt, confirm):
    """Retry only after explicit funding selection; cancellation never posts a document."""
    funding = None
    confirmed = False
    while True:
        extra = {}
        if funding is not None:
            extra["funding"] = funding
        if confirmed:
            extra["confirmed"] = True
        try:
            return attempt(**extra)
        except treasury.NeedsConfirmation as error:
            if confirmed:
                raise
            if not confirm(error):
                return None
            confirmed = True
        except (treasury.FundingRequired, PurchaseFundingRequired) as error:
            cause = error.funding_error if isinstance(error, PurchaseFundingRequired) else error
            if funding is not None:
                guidance_dialog.show_guidance(parent, cause.guidance)
                return None
            funding = choose_funding(parent, session, cause)
            if funding is None:
                return None
            confirmed = False
