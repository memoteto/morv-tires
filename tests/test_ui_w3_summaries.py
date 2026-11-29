"""W3 regression checks for shared summary components inside a neutral modal."""
import unittest

from tests.qt_app import assert_no_widget_leaks, get_app, own_widget, require_qt


@require_qt()
class CentralSummaryTest(unittest.TestCase):
    def setUp(self):
        self.app = get_app()
        assert_no_widget_leaks(self)

    def test_long_summary_caption_wraps_when_stacked_inside_a_new_modal(self):
        from PySide6.QtCore import Qt
        from PySide6.QtTest import QTest

        from morv.ui import theme
        from morv.ui.listpage import SummaryDetailRow
        from morv.ui.modal import Modal

        self.addCleanup(theme.apply, self.app)
        theme.apply(self.app)
        title = ("إجمالي القيمة المستحقة بعد خصم جميع المبالغ المسددة "
                 "والتسويات المعتمدة حتى نهاية الفترة المحاسبية")
        amount = "123,456,789.01"
        dlg = own_widget(self, Modal("ملخص تجريبي", size="small"))
        detail = SummaryDetailRow(title, amount)
        dlg.body.addWidget(detail)
        dlg.add_footer("إغلاق", dlg.accept)
        dlg.show()
        QTest.qWait(100)

        self.assertEqual(dlg.layoutDirection(), Qt.LayoutDirection.RightToLeft)
        self.assertTrue(detail._stacked)
        self.assertEqual(detail.key_label.text(), title)
        self.assertTrue(detail.value_label.text().endswith(amount))
        self.assertGreater(detail.key_label.fontMetrics().horizontalAdvance(title),
                           detail.key_label.width(), "fixture must exceed the available caption width")
        self.assertTrue(detail.key_label.wordWrap(), "stacked summary captions must wrap")
        self.assertGreater(detail.key_label.heightForWidth(detail.key_label.width()),
                           detail.key_label.fontMetrics().height())
        self.assertGreaterEqual(detail.key_label.height(),
                                detail.key_label.heightForWidth(detail.key_label.width()))
        self.assertLess(detail.key_label.geometry().bottom(), detail.value_label.geometry().top())
        self.assertTrue(detail.rect().contains(detail.key_label.geometry()))
        self.assertTrue(detail.rect().contains(detail.value_label.geometry()))
        self.assertLessEqual(dlg.scroll.widget().width(), dlg.scroll.viewport().width())
        self.assertTrue(dlg.footer.isVisible())
        self.assertEqual(detail.styleSheet(), "")

        detail.set_value("0.00")
        QTest.qWait(100)
        self.assertTrue(detail.value_label.text().endswith("0.00"))
        self.assertEqual(detail.key_label.text(), title)
        self.assertTrue(detail.key_label.wordWrap())

    def test_new_modal_uses_shared_summary_widgets_without_a_list_page(self):
        from PySide6.QtCore import Qt
        from PySide6.QtTest import QTest
        from PySide6.QtWidgets import QLabel

        from morv.ui import summary_widgets, theme
        from morv.ui.listpage import SummaryDetailRow
        from morv.ui.modal import Modal
        from morv.ui.tokens import LAYOUT

        self.assertIs(SummaryDetailRow, summary_widgets.SummaryDetailRow)
        self.addCleanup(theme.apply, self.app)
        for dark in (False, True):
            with self.subTest(dark=dark):
                theme.apply(self.app, dark=dark)
                dlg = own_widget(self, Modal("ملخص مستقل"))
                dlg.body.addWidget(summary_widgets.section("الأرصدة", "cash"))
                cards = summary_widgets.metrics([("الرصيد", "123,456,789.01")])
                dlg.body.addWidget(cards)
                details = summary_widgets.details([("المرجع", "TEST-001")])
                dlg.body.addWidget(details)
                dlg.body.addWidget(summary_widgets.note("ملاحظة اختبار"))
                total = summary_widgets.amount_row(dlg.body, "الإجمالي", strong=True)
                total.setText("123,456,789.01")
                dlg.add_footer("إغلاق", dlg.accept)
                dlg.show()
                QTest.qWait(100)
                amount = cards.findChild(QLabel, "summaryMetricValue")
                self.assertEqual(amount.text(), total.text())
                self.assertEqual(amount.toolTip(), total.text())
                self.assertGreaterEqual(amount.width(),
                                        amount.fontMetrics().horizontalAdvance(amount.text()))
                self.assertTrue(amount.alignment() & Qt.AlignmentFlag.AlignAbsolute)
                self.assertTrue(amount.alignment() & Qt.AlignmentFlag.AlignRight)
                self.assertEqual(cards.layout().spacing(), LAYOUT["summary_gap"])
                self.assertEqual(details.layout().spacing(), LAYOUT["summary_detail_gap"])
                self.assertEqual(total.objectName(), "totalValue")
                self.assertEqual(cards.styleSheet(), "")
                self.assertEqual(total.styleSheet(), "")
                self.assertLessEqual(dlg.scroll.widget().width(), dlg.scroll.viewport().width())
                self.assertTrue(dlg.footer.isVisible())
                dlg.close()

    def test_new_modal_inherits_adaptive_summary_table(self):
        from PySide6.QtCore import Qt
        from PySide6.QtTest import QTest
        from PySide6.QtWidgets import QLabel

        from morv.ui import summary_widgets, theme
        from morv.ui.listpage import SummaryAdaptiveTable, TupleModel
        from morv.ui.modal import Modal
        from morv.ui.table_model import TupleModel as SharedTupleModel
        from morv.ui.tokens import LAYOUT

        self.assertIs(TupleModel, SharedTupleModel)
        self.assertIs(SummaryAdaptiveTable, summary_widgets.SummaryAdaptiveTable)
        self.addCleanup(theme.apply, self.app)
        theme.apply(self.app)
        headers = ["القسط", "التاريخ", "المبلغ", "الأصل", "الفائدة"]
        rows = [("1", "2026-11-29 12:00", "1,731.35", "1,549.00", "182.35")]
        dlg = own_widget(self, Modal("جدول ملخص مستقل", size="small"))
        table = summary_widgets.add_table(dlg.body, headers, rows,
                                          column_alignments=(Qt.AlignmentFlag.AlignCenter,) * 5)
        dlg.add_footer("إغلاق", dlg.accept)
        dlg.show()
        QTest.qWait(100)
        wrapper = table.parentWidget()
        self.assertIsInstance(wrapper, SummaryAdaptiveTable)
        self.assertLess(wrapper.width(), LAYOUT["summary_table_cards_below"])
        self.assertIs(wrapper.stack.currentWidget(), wrapper.cards_scroll)
        self.assertIn("1,731.35", [label.text() for label in wrapper.cards_scroll.findChildren(QLabel)])
        self.assertEqual(table.model().rowCount(), 1)
        self.assertEqual(table.model().data(table.model().index(0, 1)), "2026-11-29\n12:00")
        self.assertEqual(table.model().data(table.model().index(0, 2)), "1,731.35")
        self.assertEqual(table.model().data(table.model().index(0, 2), Qt.ItemDataRole.TextAlignmentRole),
                         Qt.AlignmentFlag.AlignCenter)
        self.assertEqual(wrapper.styleSheet(), "")
        self.assertTrue(dlg.footer.isVisible())
        self.assertLessEqual(dlg.scroll.widget().width(), dlg.scroll.viewport().width())
        dlg.close()

        wide = own_widget(self, Modal("جدول ملخص واسع", size="large"))
        table = summary_widgets.add_table(wide.body, headers, rows)
        wide.add_footer("إغلاق", wide.accept)
        wide.show()
        QTest.qWait(100)
        wrapper = table.parentWidget()
        self.assertGreaterEqual(wrapper.width(), LAYOUT["summary_table_cards_below"])
        self.assertIs(wrapper.stack.currentWidget(), table)
        self.assertTrue(table.horizontalHeader().isVisible())
        self.assertEqual(table.model().data(table.model().index(0, 2)), "1,731.35")
        self.assertTrue(wide.footer.isVisible())
        self.assertLessEqual(wide.scroll.widget().width(), wide.scroll.viewport().width())

    def test_kpi_amounts_align_to_physical_right_in_both_tile_types(self):
        from PySide6.QtCore import Qt
        from PySide6.QtTest import QTest
        from PySide6.QtWidgets import QPushButton

        from morv.core.text import ltr
        from morv.ui import theme
        from morv.ui.modal import Modal
        from morv.ui.widgets import kpi_tile

        self.addCleanup(theme.apply, self.app)
        for dark in (False, True):
            with self.subTest(dark=dark):
                theme.apply(self.app, dark=dark)
                dlg = own_widget(self, Modal("مؤشرات تجريبية", size="medium"))
                expected = Qt.AlignmentFlag.AlignRight | Qt.AlignmentFlag.AlignAbsolute | Qt.AlignmentFlag.AlignVCenter
                for clickable in (False, True):
                    box, amount, sub = kpi_tile("الرصيد", clickable=clickable, initial="0")
                    dlg.body.addWidget(box)
                    amount.setText(ltr("123,456,789.01"))
                    sub.setText("12 عقدًا")
                    self.assertEqual(amount.alignment(), expected)
                    self.assertEqual(amount.text(), ltr("123,456,789.01"))
                    if clickable:
                        self.assertIsInstance(box, QPushButton)
                        self.assertTrue(box.isCheckable())
                        box.click()
                        self.assertTrue(box.isChecked())
                    else:
                        self.assertNotIsInstance(box, QPushButton)
                dlg.add_footer("إغلاق", dlg.accept)
                dlg.show()
                QTest.qWait(100)
                for index in range(2):
                    box = dlg.body.itemAt(index).widget()
                    amount = box.layout().itemAt(1).widget()
                    self.assertGreaterEqual(amount.width(),
                                            amount.fontMetrics().horizontalAdvance(amount.text()))
                    self.assertEqual(amount.alignment(), expected)
                dlg.close()

    def test_document_metric_amounts_remain_fully_visible_with_long_captions(self):
        from PySide6.QtCore import QPoint, QRect, Qt
        from PySide6.QtTest import QTest

        from morv.core.text import ltr
        from morv.ui import theme
        from morv.ui.document_table import DocumentTableDialog

        self.addCleanup(theme.apply, self.app)
        for dark in (False, True):
            with self.subTest(dark=dark):
                theme.apply(self.app, dark=dark)
                dlg = own_widget(self, DocumentTableDialog("ملخص مستند مستقل"))
                entries = [
                    ("إجمالي قيمة الفاتورة بعد التسويات", ltr("123,456,789.01")),
                    ("إجمالي المبالغ المستحقة للتحصيل", ltr("98,765,432.10")),
                    ("إجمالي المبالغ المتبقية على الحساب", ltr("24,691,356.91")),
                ]
                labels = dlg.add_document_metrics(entries)
                dlg.add_footer("إغلاق", dlg.accept)
                dlg.show()
                QTest.qWait(100)
                for caption, value in entries:
                    label = labels[caption]
                    self.assertEqual(label.text(), value)
                    self.assertTrue(label.alignment() & Qt.AlignmentFlag.AlignAbsolute)
                    self.assertTrue(label.alignment() & Qt.AlignmentFlag.AlignRight)
                    self.assertGreaterEqual(
                        label.contentsRect().width(), label.fontMetrics().horizontalAdvance(value),
                        f"Clipped financial amount in document metric: {caption}")
                    card = label.parentWidget()
                    self.assertTrue(card.contentsRect().contains(label.geometry()))
                    self.assertTrue(dlg.body.contentsRect().contains(card.geometry()))
                self.assertTrue(dlg.table_mode)
                self.assertIsNone(dlg.scroll)
                body = dlg.body.parentWidget()
                self.assertLessEqual(body.minimumSizeHint().width(), body.width())
                body_rect = QRect(body.mapTo(dlg, QPoint(0, 0)), body.size())
                footer_rect = QRect(dlg.footer.mapTo(dlg, QPoint(0, 0)), dlg.footer.size())
                self.assertTrue(dlg.rect().contains(body_rect))
                self.assertTrue(dlg.rect().contains(footer_rect))
                self.assertFalse(body_rect.intersects(footer_rect))
                self.assertTrue(dlg.footer.isVisible())
                dlg.close()
