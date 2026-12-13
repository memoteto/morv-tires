"""Exercise the actual unified dialog, selection and document previews without sending or printing."""
import unittest
from unittest.mock import patch

from tests import test_party_account
from tests.qt_app import get_app, own_widget, require_qt
from tools.ui_audit import _settle


@require_qt()
class PartyAccountUiTest(unittest.TestCase):
    def setUp(self):
        from morv.ui import theme
        from morv.ui.session import Session

        self.fixture = test_party_account.PartyAccountTest()
        self.addCleanup(self.fixture.doCleanups)
        self.fixture.setUp()
        self.app = get_app()
        self.addCleanup(theme.apply, self.app)
        self.session = Session(self.fixture.con, self.fixture.admin)

    def test_actual_register_and_reviewed_previews_in_both_themes(self):
        from morv.infra import installments, treasury
        from morv.ui import printing, theme
        from morv.ui.party_account_dialog import PartyAccountDialog

        f = self.fixture
        contract_id = f.con.execute("SELECT id FROM installment_contracts").fetchone()[0]
        installments.collect_payment(f.con, f.admin, request_key="ui-party-collect", contract_id=contract_id,
                                     amount=40000, method="cash", payment_date=f.day)
        treasury.post_movement(f.con, f.admin, request_key="ui-party-pay", kind="supplier_payment",
                               amount=50000, memo="Test", money_account="1110", supplier_id=f.supplier,
                               movement_date=f.day)
        before = tuple(f.con.iterdump())
        for dark in (False, True):
            theme.apply(self.app, dark=dark)
            for party, identity in (("customer", f.customer), ("supplier", f.supplier)):
                with self.subTest(dark=dark, party=party):
                    dlg = own_widget(self, PartyAccountDialog(self.session, party, identity, "Test"))
                    dlg.show()
                    _settle(self.app)
                    self.assertIsNone(dlg.selected())
                    self.assertFalse(dlg.preview_button.isEnabled())
                    self.assertFalse(dlg.reverse_btn.isEnabled())
                    self.assertTrue(dlg.model.rows)
                    metrics = tuple(label.text() for label in dlg.metrics.values())
                    first = dlg.model.rows[0]
                    dlg.search.setText(first.number)
                    dlg.reset_filter()
                    self.assertIn(first, dlg.model.rows)
                    self.assertEqual(tuple(label.text() for label in dlg.metrics.values()), metrics)
                    dlg.search.clear()
                    dlg.reset_filter()
                    checked = []

                    def inspect(preview, checked=checked):
                        preview._review_current() if isinstance(preview, printing.PrintPreview) else preview._review_document()
                        self.assertGreater(preview.page_count, 0)
                        self.assertFalse(preview._render_page(0).isNull())
                        checked.append(True)
                        return 0

                    rows = list(dlg.model.rows)
                    for index, row in enumerate(rows):
                        dlg.view.selectRow(index)
                        self.assertEqual(dlg.selected().key, row.key)
                        with patch.object(printing.PrintPreview, "exec", inspect), \
                                patch.object(printing.ReportPreview, "exec", inspect):
                            dlg.preview_selected()
                        self.assertEqual(len(checked), index + 1, row.key)
                    dlg.close()
        self.assertEqual(tuple(f.con.iterdump()), before)
