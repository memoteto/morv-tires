"""Audit display wraps long details and paginates without changing stored rows."""
import unittest

from tests.qt_app import require_qt
from tests import test_ui_settings_hub


@require_qt()
class AuditLogTest(unittest.TestCase):
    settle = test_ui_settings_hub.SettingsHubTest.settle

    def setUp(self):
        from PySide6.QtCore import Qt
        test_ui_settings_hub.SettingsHubTest.setUp(self)
        self.addCleanup(self.app.setLayoutDirection, self.app.layoutDirection())
        self.app.setLayoutDirection(Qt.LayoutDirection.RightToLeft)

    def test_pagination_and_refresh_preserve_original_rows(self):
        from morv.infra import users
        from morv.infra.db.connection import transaction
        from morv.ui.settings_page import AuditTab
        from morv.ui.widgets import dispose

        with transaction(self.con):
            for i in range(425):
                users.audit(self.con, self.admin, "sale.post", "sale", i, f"Example {i}")
        before = users.audit_rows(self.con, 1000)
        tab = AuditTab(self.session)
        self.addCleanup(dispose, tab, self.app)
        self.assertEqual(tab.model.rows, before[:200])
        tab.more_btn.click()
        self.assertEqual(tab.model.rows, before[:400])
        tab.more_btn.click()
        self.assertEqual(tab.model.rows, before)
        tab.more_btn.click()
        self.assertFalse(tab.more_btn.isEnabled())
        self.assertEqual(len({r[0] for r in tab.model.rows}), len(before))
        self.assertEqual(users.audit_rows(self.con, 1000), before)
        users.audit(self.con, self.admin, "opening.post", detail="New event")
        tab.refresh_btn.click()
        self.assertTrue(tab.more_btn.isEnabled())
        self.assertEqual(tab.model.rows, users.audit_rows(self.con, 200))

    def test_filters_search_old_records_and_reference_without_writing(self):
        from morv.infra import users
        from morv.infra.db.connection import transaction
        from morv.ui.settings_page import AuditTab
        from morv.ui.widgets import dispose

        cashier = users.create_user(self.con, self.admin, "cashier", "Cashier", "Cashier12345", "cashier")
        with transaction(self.con):
            self.con.execute(
                "INSERT INTO audit_log(at,username,action,entity,entity_id,detail) VALUES (?,?,?,?,?,?)",
                ("2026-11-10 23:59:59", "cashier", "sale.post", "sale", "12", "SI-000012"))
            for i in range(205):
                users.audit(self.con, self.admin, "purchase.post", "purchase_invoice", i, f"PI-{i:06d}")
        before = users.audit_rows(self.con, 1000)
        tab = AuditTab(self.session)
        self.addCleanup(dispose, tab, self.app)
        self.assertNotIn("SI-000012", [r[6] for r in tab.model.rows])
        tab.user_filter.setCurrentIndex(tab.user_filter.findData(cashier.username))
        tab.action_filter.setCurrentIndex(tab.action_filter.findData("sale.post"))
        tab.from_date.setText("2026-11-10")
        tab.to_date.setText("2026-11-10")
        tab.search.setText("SI-000012")
        tab.apply_filters()
        self.assertEqual(len(tab.model.rows), 1)
        self.assertEqual(tab.model.rows[0][4:7], ("sale", "12", "SI-000012"))
        tab.view.setCurrentIndex(tab.model.index(0, 0))
        self.assertIn("12", tab.record_ref.text())
        tab.refresh_btn.click()
        self.assertEqual(len(tab.model.rows), 1)
        tab.from_date.setText("2026-11-11")
        tab.apply_filters()
        self.assertEqual(tab.model.rows, [])
        self.assertIn("تاريخ البداية", tab.count.text())
        self.assertFalse(tab.more_btn.isEnabled())
        self.assertEqual(users.audit_rows(self.con, 1000), before)

    def test_direct_tab_without_permission_cannot_read_or_filter_audit(self):
        from morv.infra import users
        from morv.ui.session import Session
        from morv.ui.settings_page import AuditTab
        from morv.ui.widgets import dispose
        cashier = users.create_user(self.con, self.admin, "cashier", "Cashier", "Cashier12345", "cashier")
        tab = AuditTab(Session(self.con, cashier))
        self.addCleanup(dispose, tab, self.app)
        self.assertEqual(tab.model.rows, [])
        self.assertEqual(tab.user_filter.count(), 1)
        self.assertEqual(tab.action_filter.count(), 1)
        tab.search.setText("admin")
        tab.apply_filters()
        self.assertEqual(tab.model.rows, [])
        self.assertFalse(tab.more_btn.isEnabled())
        users.set_permission(self.con, self.admin, cashier.id, "users.manage", True)
        tab.search.clear()
        tab.refresh()
        self.assertGreater(len(tab.model.rows), 0)
        users.set_permission(self.con, self.admin, cashier.id, "users.manage", False)
        tab.refresh()
        self.assertEqual(tab.model.rows, [])
        self.assertEqual(tab.user_filter.count(), 1)
        self.assertEqual(tab.action_filter.count(), 1)
        self.assertFalse(tab.more_btn.isEnabled())

    def test_arabic_display_preserves_exact_audit_payload_and_search(self):
        from PySide6.QtCore import Qt
        from morv.core.text import ltr
        from morv.infra import users
        from morv.ui.settings_page import AuditTab
        from morv.ui.widgets import dispose

        cases = (
            ("rfq.quote.save", "supplier_quote", '{"previous":null,"reason":""}', "حفظ عرض مورد",
             "تسجيل عرض جديد"),
            ("rfq.open", "rfq_request", '{"reason":"","revision":1}', "حفظ طلب عروض أسعار",
             "الإصدار الأول"),
            ("journal.post", "journal_entry", "purchase_return#1", "ترحيل قيد محاسبي",
             f"مرتجع شراء — الرقم الداخلي {ltr('1')}"),
            ("sale.post", "sale", "SI-000007 · 130000", "ترحيل بيع",
             f"{ltr('SI-000007')} · إجمالي الفاتورة: {ltr('1,300.00')} ج.م"),
            ("stock.issue", "stock_issue", "صنف 2 · 1 · 80000", "صرف مخزون",
             f"صنف 2 · الكمية: {ltr('1')} · التكلفة: {ltr('800.00')} ج.م"),
            ("inventory.defective.classify", "defective_disposal", "DD-2026-000004 · cosmetic",
             "تصنيف مخزون معيب", f"{ltr('DD-2026-000004')} · عيب تجميلي"),
            ("lot.prices", "stock_lot", "1200000 · - · 1320000", "تعديل أسعار دفعة",
             f"قطاعي: {ltr('12,000.00')} ج.م · جملة: يتبع الصنف · سوبر: {ltr('13,200.00')} ج.م"),
        )
        for action, entity, detail, _, _ in cases:
            users.audit(self.con, self.admin, action, entity, 7, detail)
        before = users.audit_rows(self.con, 1000)
        tab = AuditTab(self.session)
        self.addCleanup(dispose, tab, self.app)
        for i, (action, _entity, detail, label, rendered) in enumerate(reversed(cases)):
            with self.subTest(action=action):
                self.assertEqual(tab.model.index(i, 2).data(), label)
                self.assertEqual(tab.model.index(i, 3).data(), rendered)
                self.assertEqual(tab.model.index(i, 2).data(Qt.ItemDataRole.ToolTipRole), action)
                self.assertEqual(tab.model.index(i, 3).data(Qt.ItemDataRole.ToolTipRole), detail)
                self.assertGreaterEqual(tab.action_filter.findData(action), 0)
        tab.search.setText("previous")
        tab.apply_filters()
        self.assertEqual(len(tab.model.rows), 1)
        self.assertEqual(tab.model.index(0, 3).data(), "تسجيل عرض جديد")
        tab.search.setText("SI-000007")
        tab.apply_filters()
        self.assertEqual(len(tab.model.rows), 1)
        tab.view.setCurrentIndex(tab.model.index(0, 0))
        self.assertIn("فاتورة بيع", tab.record_ref.text())
        self.assertEqual(tab.record_ref.toolTip(), "sale#7")
        self.assertEqual(users.audit_rows(self.con, 1000), before)

    def test_wrapping_translation_and_fixed_actions(self):
        from PySide6.QtCore import QPoint, QRect, Qt
        from PySide6.QtGui import QFontInfo
        from morv.infra import users
        from morv.ui import theme
        from morv.ui.settings_page import AuditTab
        from morv.ui.widgets import dispose

        # This is a visual acceptance test. Use the exact shipped Arabic font and
        # stylesheet instead of a platform-dependent uninitialized QApplication.
        # In Windows CI the default Sans Serif measured 800 chars at only 840px.
        old = (self.app.palette(), self.app.styleSheet(), self.app.font(), self.app.layoutDirection())
        self.addCleanup(self.app.setPalette, old[0])
        self.addCleanup(self.app.setStyleSheet, old[1])
        self.addCleanup(self.app.setFont, old[2])
        self.addCleanup(self.app.setLayoutDirection, old[3])
        theme.apply(self.app, False)
        self.assertEqual(QFontInfo(self.app.font()).family(), theme.DEFAULT_FONT)
        detail = "تفاصيل عملية تجريبية " * 40
        users.audit(self.con, self.admin, "unknown.example", detail="Unknown action")
        users.audit(self.con, self.admin, "sale.post", detail=detail)
        before = users.audit_rows(self.con)
        tab = AuditTab(self.session)
        self.addCleanup(dispose, tab, self.app)
        tab.show()
        for width in (801, 1074, 1628):
            tab.resize(width, 482)
            self.settle()
            self.assertEqual(tab.view.horizontalScrollBar().maximum(), 0)
            observed = {
                "requested_width": width, "tab_size": tab.size().toTuple(),
                "viewport_size": tab.view.viewport().size().toTuple(),
                "column_widths": [tab.view.columnWidth(c) for c in range(tab.model.columnCount())],
                "row_height": tab.view.rowHeight(0), "row_hint": tab.view.sizeHintForRow(0),
                "minimum_row": tab.view.verticalHeader().minimumSectionSize(),
                "word_wrap": tab.view.wordWrap(), "font": tab.view.font().toString(),
                "reflow_pending": tab.columns.timer.isActive(),
                "first_row_detail_matches": tab.model.index(0, 3).data() == detail,
            }
            if observed["row_height"] <= 36:
                from PySide6.QtGui import QFontMetrics
                from PySide6.QtWidgets import QStyleOptionViewItem

                index = tab.model.index(0, 3)
                width_px = tab.view.columnWidth(3)
                metrics = QFontMetrics(tab.view.font())
                option = QStyleOptionViewItem()
                option.initFrom(tab.view)
                option.font = tab.view.font()
                option.rect = QRect(0, 0, width_px, tab.view.rowHeight(0))
                option.features |= QStyleOptionViewItem.ViewItemFeature.WrapText
                delegate = tab.view.itemDelegateForIndex(index)
                observed.update({
                    "text_advance": metrics.horizontalAdvance(detail),
                    "measured_wrapped_height": metrics.boundingRect(
                        QRect(0, 0, max(1, width_px - 20), 100000),
                        int(Qt.TextFlag.TextWordWrap), detail).height(),
                    "delegate_hint": delegate.sizeHint(option, index).toTuple(),
                    "detail_rect": tab.view.visualRect(index).getRect(),
                    "visible_columns": [tab.view.columnAt(x) for x in
                                        (0, tab.view.viewport().width() // 2,
                                         tab.view.viewport().width() - 1)],
                })
            self.assertGreater(tab.view.rowHeight(0), 36, f"AUDIT_ROW_LAYOUT {observed}")
            self.assertGreaterEqual(tab.view.rowHeight(0), tab.view.sizeHintForRow(0),
                                    f"AUDIT_ROW_LAYOUT {observed}")
            self.assertEqual(tab.model.index(0, 3).data(), detail)
            self.assertEqual(tab.model.index(0, 3).data(Qt.ItemDataRole.ToolTipRole), detail)
            self.assertEqual(tab.model.index(0, 2).data(), "ترحيل بيع")
            self.assertEqual(tab.model.index(0, 2).data(Qt.ItemDataRole.ToolTipRole), "sale.post")
            self.assertEqual(tab.model.index(1, 2).data(), "unknown.example")
            self.assertEqual(tab.model.rows, before)
            for button in (tab.refresh_btn, tab.more_btn):
                rect = QRect(button.mapTo(tab, QPoint()), button.size())
                self.assertTrue(tab.rect().contains(rect))
                self.assertGreater(rect.top(), tab.view.mapTo(tab, QPoint()).y() + tab.view.height())
        self.assertEqual(users.audit_rows(self.con), before)
