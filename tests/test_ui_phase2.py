"""Offscreen phase 2 screens: customers, suppliers, stock and permissions."""
import os
import shutil
import tempfile
import unittest
from pathlib import Path

from tests.qt_app import assert_no_widget_leaks, get_app, own_widget, require_qt


@require_qt()
class _Base(unittest.TestCase):
    def setUp(self):
        from morv.infra import users
        from morv.infra.db.bootstrap import open_main_db
        from morv.ui.session import Session
        self.tmp = Path(tempfile.mkdtemp())
        self.addCleanup(shutil.rmtree, self.tmp, True)
        os.environ["MORV_DATA_DIR"] = str(self.tmp)
        self.addCleanup(os.environ.pop, "MORV_DATA_DIR", None)
        self.con = open_main_db(self.tmp / "morv_tires.db")
        self.addCleanup(self.con.close)
        self.admin = users.create_user(self.con, None, "admin", "المدير", "Admin12345", "manager")
        self.cashier = users.create_user(self.con, self.admin, "karim", "كريم", "Karim12345", "cashier")
        self.session = Session(self.con, self.admin)
        self.cashier_session = Session(self.con, self.cashier)
        self.app = get_app()
        assert_no_widget_leaks(self)

    def destroy_on_cleanup(self, widget):
        return own_widget(self, widget)


class CustomersPageTest(_Base):
    def test_preview_opens_on_click_only(self):
        from morv.infra import customers
        from morv.infra.customers import Customer
        from morv.ui.customers_page import CustomersPage
        customers.create(self.con, self.admin, Customer(None, "أحمد محمود", "01012345678"))
        page = self.destroy_on_cleanup(CustomersPage(self.session))
        self.assertFalse(page.preview.isVisibleTo(page))
        self.assertEqual(page.model.rowCount(), 1)
        page.show_preview(page.model.rows[0])
        self.assertTrue(page.preview.isVisibleTo(page))
        page.hide_preview()
        self.assertFalse(page.preview.isVisibleTo(page))

    def test_search_filters_rows(self):
        from morv.infra import customers
        from morv.infra.customers import Customer
        from morv.ui.customers_page import CustomersPage
        customers.create(self.con, self.admin, Customer(None, "أحمد", "01012345678"))
        customers.create(self.con, self.admin, Customer(None, "محمد", "01111111111"))
        page = self.destroy_on_cleanup(CustomersPage(self.session))
        page.search.setText("احمد")
        page.reload()
        self.assertEqual([r[1] for r in page.model.rows], ["أحمد"])
        page.search.setText("0111")
        page.reload()
        self.assertEqual([r[1] for r in page.model.rows], ["محمد"])

    def test_dialog_rejects_duplicate_and_saves(self):
        from morv.infra import customers
        from morv.infra.customers import Customer, Vehicle
        from morv.ui.customers_page import CustomerDialog
        customers.create(self.con, self.admin, Customer(None, "أحمد", "01012345678"))
        dlg = self.destroy_on_cleanup(CustomerDialog(self.session, None))
        dlg.name.setText("سامي")
        dlg.mobile.setText("01012345678")
        dlg.save()
        self.assertIn("أحمد", dlg.notice.text())
        dlg.mobile.setText("01555555555")
        dlg.vehicles.append(Vehicle("كيا", "سيراتو", 2018, "ب هـ ج 7310"))
        dlg.save()
        self.assertIsNotNone(dlg.saved)
        self.assertEqual(dlg.saved.vehicles[0].plate, "ب هـ ج 7310")
        self.assertEqual(len(customers.search(self.con, "7310")), 1)

    def test_cashier_can_add_but_not_change_level(self):
        from morv.ui.customers_page import CustomerDialog, CustomersPage
        page = self.destroy_on_cleanup(CustomersPage(self.cashier_session))
        self.assertTrue(page.add_btn.isEnabled())
        dlg = self.destroy_on_cleanup(CustomerDialog(self.cashier_session, None))
        self.assertFalse(dlg.level.isEnabled())


class SuppliersPageTest(_Base):
    def test_cashier_read_only(self):
        from morv.ui.suppliers_page import SuppliersPage
        cashier_page = self.destroy_on_cleanup(SuppliersPage(self.cashier_session))
        admin_page = self.destroy_on_cleanup(SuppliersPage(self.session))
        self.assertFalse(cashier_page.add_btn.isEnabled())
        self.assertTrue(admin_page.add_btn.isEnabled())

    def test_the_stopped_filter_lists_only_stopped_suppliers(self):
        from morv.infra import suppliers
        from morv.infra.suppliers import Supplier
        from morv.ui.suppliers_page import SuppliersPage
        active = suppliers.create(self.con, self.admin, Supplier(None, "مورد نشط", "01222222221"))
        stopped = suppliers.create(self.con, self.admin, Supplier(None, "مورد موقوف", "01222222222"))
        suppliers.set_active(self.con, self.admin, stopped.id, False)
        page = self.destroy_on_cleanup(SuppliersPage(self.session))
        self.assertEqual([r[0] for r in page.model.rows], [active.id])
        page.set_filter("inactive")
        self.assertEqual([r[0] for r in page.model.rows], [stopped.id])

    def test_dialog_saves(self):
        from morv.ui.suppliers_page import SupplierDialog
        dlg = self.destroy_on_cleanup(SupplierDialog(self.session, None))
        dlg.name.setText("شركة الإطارات")
        dlg.mobile.setText("01222222222")
        dlg.save()
        self.assertEqual(dlg.saved.name, "شركة الإطارات")


class PartyColumnSizingTest(_Base):
    def test_party_columns_refit_only_when_needed(self):
        from unittest.mock import patch
        from PySide6.QtWidgets import QHeaderView
        from morv.infra import customers, suppliers
        from morv.infra.customers import Customer, Vehicle
        from morv.infra.suppliers import Supplier
        from morv.ui import theme
        from morv.ui.customers_page import CustomersPage
        from morv.ui.suppliers_page import SuppliersPage
        from tests.qt_app import wait_until

        customer = customers.create(self.con, self.admin, Customer(
            None, "عميل", "01012345678", vehicles=[Vehicle("Car", "A")]))
        supplier = suppliers.create(self.con, self.admin, Supplier(
            None, "مورد", "01222222222", address="A"))
        self.addCleanup(theme.apply, self.app)
        def widths(widget):
            h = widget.view.horizontalHeader()
            return [h.sectionSize(i) for i in range(h.count())]

        def settled(page, reference, header):
            self.assertTrue(wait_until(lambda: not page._column_fit_timer.isActive()
                                       and page._column_fit_key ==
                                       (header.resizeContentsPrecision(), tuple(page.model.rows))))
            # A global content resize ignores the Stretch mode of the name column.
            reference_header = reference.view.horizontalHeader()
            self.assertEqual(header.sectionResizeMode(0), QHeaderView.ResizeMode.Stretch)
            self.assertEqual(reference_header.sectionResizeMode(0), QHeaderView.ResizeMode.Stretch)
            for i in range(1, reference_header.count()):
                self.assertEqual(reference_header.sectionResizeMode(i), QHeaderView.ResizeMode.ResizeToContents)
            # Reapply the existing mode to schedule Qt's native mixed-mode resize.
            reference_header.setSectionResizeMode(0, QHeaderView.ResizeMode.Stretch)
            # Closing the preview posts a layout update; equal column widths alone
            # do not establish that the viewport and scroll range have settled.
            self.assertTrue(wait_until(
                lambda: widths(page) == widths(reference)
                and page.view.viewport().width() == reference.view.viewport().width()
                and page.view.horizontalScrollBar().maximum() == reference.view.horizontalScrollBar().maximum()),
                (widths(page), widths(reference),
                 page.view.viewport().width(), reference.view.viewport().width(),
                 page.view.horizontalScrollBar().maximum(), reference.view.horizontalScrollBar().maximum()))
            self.assertEqual(widths(page), widths(reference))
            self.assertEqual(page.view.viewport().width(), reference.view.viewport().width())
            self.assertEqual(page.model.rows, reference.model.rows)
            self.assertEqual(page.view.horizontalScrollBar().maximum(),
                             reference.view.horizontalScrollBar().maximum())

        for cls, module, record, column in (
            (CustomersPage, customers, customer, 4),
            (SuppliersPage, suppliers, supplier, 2),
        ):
            with self.subTest(page=cls.__name__):
                theme.apply(self.app, False, theme.DEFAULT_FONT, 13)

                class AutomaticPage(cls):
                    cache_column_widths = False

                page = self.destroy_on_cleanup(cls(self.session))
                reference = self.destroy_on_cleanup(AutomaticPage(self.session))
                for widget in (page, reference):
                    widget.resize(1200, 600)
                    widget.show()
                header = page.view.horizontalHeader()
                self.assertEqual(header.sectionResizeMode(0), QHeaderView.ResizeMode.Stretch)
                for i in range(1, header.count()):
                    self.assertEqual(header.sectionResizeMode(i), QHeaderView.ResizeMode.Fixed)

                settled(page, reference, header)
                initial = header.sectionSize(column)
                self.assertEqual([r[0] for r in page.model.rows], [record.id])
                with patch.object(page.view, "resizeColumnToContents",
                                  wraps=page.view.resizeColumnToContents) as fit:
                    page.hide()
                    page.show()
                    page.reload()
                    settled(page, reference, header)
                    fit.assert_not_called()

                    if cls is CustomersPage:
                        record.vehicles[0].model = "W" * 32
                    else:
                        record.address = "W" * 32
                    module.update(self.con, self.admin, record)
                    for widget in (page, reference):
                        widget.reload()
                    settled(page, reference, header)
                    self.assertGreater(header.sectionSize(column), initial)
                    self.assertGreater(fit.call_count, 0)

                    for query, ids in (("no-such-record", []), (record.mobile, [record.id])):
                        for widget in (page, reference):
                            widget.search.setText(query)
                            widget._debounce.stop()
                            widget.reload()
                        settled(page, reference, header)
                        self.assertEqual([r[0] for r in page.model.rows], ids)

                    module.set_active(self.con, self.admin, record.id, False)
                    for widget in (page, reference):
                        widget.open_filter("all")
                    settled(page, reference, header)
                    self.assertEqual(page.model.rows, [])
                    for widget in (page, reference):
                        widget.open_filter("inactive")
                    settled(page, reference, header)
                    self.assertEqual([r[0] for r in page.model.rows], [record.id])

                    module.set_active(self.con, self.admin, record.id, True)
                    for widget in (page, reference):
                        widget.open_filter("all")
                    settled(page, reference, header)
                    page.show_preview_id(record.id)
                    self.assertEqual(page.current_id, record.id)
                    self.assertTrue(page.preview.isVisibleTo(page))
                    page.hide_preview()
                    self.assertIsNone(page.current_id)
                    settled(page, reference, header)

                    fit.reset_mock()
                    page.hide()
                    theme.apply(self.app, True, theme.DEFAULT_FONT, 18)
                    page.show()
                    settled(page, reference, header)
                    self.assertGreater(fit.call_count, 0)

                page.hide()
                reference.hide()


class InvoiceColumnSizingTest(_Base):
    def test_invoice_lists_reuse_central_sizing(self):
        from unittest.mock import patch
        from PySide6.QtWidgets import QHeaderView
        from morv.ui import theme
        from morv.ui.purchases_page import PurchasesListPage
        from morv.ui.sales_page import SalesPage
        from tests.qt_app import wait_until
        from tools.seed_fake import seed_activity

        seed_activity(self.con, self.admin, 2, 4)
        self.addCleanup(theme.apply, self.app)
        theme.apply(self.app, False, theme.DEFAULT_FONT, 13)

        def geometry(page):
            h = page.view.horizontalHeader()
            return (tuple(h.sectionSize(i) for i in range(h.count())),
                    page.view.viewport().width(), page.view.horizontalScrollBar().maximum())

        def settled(page, reference):
            h = page.view.horizontalHeader()
            rh = reference.view.horizontalHeader()
            rh.setSectionResizeMode(page.stretch_column, QHeaderView.ResizeMode.Stretch)
            self.assertTrue(wait_until(lambda: not page._column_fit_timer.isActive()
                                       and page._column_fit_key ==
                                       (h.resizeContentsPrecision(), tuple(page.model.rows))
                                       and geometry(page) == geometry(reference)),
                            (geometry(page), geometry(reference)))
            self.assertEqual(page.model.rows, reference.model.rows)
            self.assertEqual(h.sectionResizeMode(page.stretch_column), QHeaderView.ResizeMode.Stretch)
            for i in range(h.count()):
                if i != page.stretch_column:
                    self.assertEqual(h.sectionResizeMode(i), QHeaderView.ResizeMode.Fixed)

        for cls in (SalesPage, PurchasesListPage):
            with self.subTest(page=cls.__name__):
                class AutomaticPage(cls):
                    cache_column_widths = False

                page = self.destroy_on_cleanup(cls(self.session))
                reference = self.destroy_on_cleanup(AutomaticPage(self.session))
                for widget in (page, reference):
                    widget.resize(1200, 600)
                    widget.show()
                self.assertTrue(page.model.rows)
                settled(page, reference)
                with patch.object(page.view, "resizeColumnToContents",
                                  wraps=page.view.resizeColumnToContents) as fit:
                    page.hide()
                    page.show()
                    page.reload()
                    settled(page, reference)
                    fit.assert_not_called()

                    for query in ("no-such-invoice", ""):
                        for widget in (page, reference):
                            widget.search.setText(query)
                            widget._debounce.stop()
                            widget.reload()
                        settled(page, reference)
                        self.assertEqual(bool(page.model.rows), not query)

                    page.show_preview_id(page.model.rows[0][0])
                    page.hide_preview()
                    settled(page, reference)
                    for widget in (page, reference):
                        widget.resize(1000, 600)
                    settled(page, reference)
                    fit.reset_mock()
                    theme.apply(self.app, True, theme.DEFAULT_FONT, 18)
                    settled(page, reference)
                    self.assertGreater(fit.call_count, 0)
                page.hide()
                reference.hide()
                theme.apply(self.app, False, theme.DEFAULT_FONT, 13)


class AdditionalColumnSizingTest(_Base):
    def test_measured_lists_reuse_central_sizing_and_refit_changed_rows(self):
        from datetime import date, timedelta
        from unittest.mock import patch

        from PySide6.QtWidgets import QHeaderView
        from morv.core.rfq import QuoteLine, QuoteTerms
        from morv.core.sales_rules import Payment
        from morv.infra import installments, purchase_requests, rfq, sale_quotes, sales
        from morv.infra.sales import SaleLineIn
        from morv.ui import theme
        from morv.ui.installments_page import ContractsPage
        from morv.ui.purchase_requests_page import PurchaseRequestsPage
        from morv.ui.rfq_page import RfqPage
        from morv.ui.sale_quotes_page import SaleQuotesPage
        from morv.ui.stock_pages import LotsPage, StockPage
        from morv.ui.treasury_page import TreasuryPage
        from morv.ui.widgets import dispose
        from tests.qt_app import wait_until
        from tools.seed_fake import seed_activity

        seed_activity(self.con, self.admin, 3, 4)
        supplier = self.con.execute("SELECT min(id) FROM suppliers").fetchone()[0]
        items = self.con.execute("SELECT id, price_retail FROM items WHERE kind='tire' ORDER BY id").fetchall()
        service = self.con.execute(
            "INSERT INTO items(kind,code,name,name_norm,price_retail,price_wholesale,price_super) "
            "VALUES ('service','FQA-SVC','Service','service',300000,300000,300000) RETURNING id"
        ).fetchone()[0]
        customer = self.con.execute(
            "INSERT INTO customers(name,name_norm,mobile,credit_limit) "
            "VALUES ('FQA Customer','fqa customer','01012345678',100000000) RETURNING id"
        ).fetchone()[0]
        sale = sales.post_sale(
            self.con, self.admin, request_key="fqa-cache-sale", customer_id=customer,
            lines=[SaleLineIn(service, 1, 300000)], payments=[Payment("installment", 300000)],
            sale_date="2026-11-10",
        )
        installments.post_contract(
            self.con, self.admin, request_key="fqa-cache-contract", sale_id=sale.id,
            down=20000, rate_bp=1500, months=10, first_due="2026-12-13",
            national_id="29001011201234", down_method="cash", contract_date="2026-11-13",
            tax_method="cash",
        )
        issued = date.today().isoformat()
        expires = (date.today() + timedelta(days=7)).isoformat()
        for n, (item, price) in enumerate(items):
            purchase_requests.save(self.con, self.admin, request_key=f"fqa-cache-request-{n}",
                                   day=issued, lines=((item, 7),), supplier_id=supplier)
            lines = (sale_quotes.QuoteLine(item, 4, price),)
            totals = sale_quotes.preview(self.con, self.admin, lines, 0, prices_tax_inclusive=None)
            sale_quotes.save_quote(self.con, self.admin, request_key=f"fqa-cache-quote-{n}",
                                   issued=issued, expires=expires, lines=lines, expected_totals=totals,
                                   customer_name="FQA Customer")
            rfq.save_quote(self.con, self.admin, request_key=f"fqa-cache-offer-{n}", rfq_revision_id=None,
                           supplier_id=supplier, reference=f"FQA-{n}", issued=issued, expires=expires,
                           terms=QuoteTerms(price_mode="none"),
                           lines=(QuoteLine(None, "stable", 10, 12500, offered_item_id=item, dot="2324"),))

        self.addCleanup(theme.apply, self.app)
        theme.apply(self.app, False, theme.DEFAULT_FONT, 13)
        fixed = QHeaderView.ResizeMode.Fixed
        stretch = QHeaderView.ResizeMode.Stretch

        def geometry(widget):
            header = widget.view.horizontalHeader()
            return (tuple(header.sectionSize(i) for i in range(header.count())),
                    widget.view.viewport().width(), widget.view.horizontalScrollBar().maximum())

        def settled(page, reference):
            header = page.view.horizontalHeader()
            self.assertTrue(wait_until(
                lambda: not page._column_fit_timer.isActive()
                and page._column_fit_key == (header.resizeContentsPrecision(), tuple(page.model.rows))
                and geometry(page) == geometry(reference)),
                (geometry(page), geometry(reference)))
            self.assertEqual(page.model.rows, reference.model.rows)
            self.assertEqual(header.sectionResizeMode(page.stretch_column), stretch)
            for i in range(header.count()):
                if i != page.stretch_column:
                    self.assertEqual(header.sectionResizeMode(i), fixed)

        for cls in (TreasuryPage, ContractsPage, LotsPage, StockPage, SaleQuotesPage,
                    PurchaseRequestsPage, RfqPage):
            with self.subTest(page=cls.__name__):
                page = self.destroy_on_cleanup(cls(self.session))
                # Keep the real page identity so the registered action placement remains valid.
                with patch.object(cls, "cache_column_widths", False):
                    reference = self.destroy_on_cleanup(cls(self.session))
                    reference.cache_column_widths = False
                try:
                    for widget in (page, reference):
                        widget.resize(1200, 600)
                        widget.show()
                    self.assertTrue(page.cache_column_widths)
                    self.assertFalse(reference.cache_column_widths)
                    self.assertFalse(page.cache_sampled_column_widths)
                    self.assertTrue(page.model.rows)

                    settled(page, reference)
                    with patch.object(page.view, "resizeColumnToContents",
                                      wraps=page.view.resizeColumnToContents) as fit:
                        generation = page._fetch_gen
                        page.hide()
                        page.show()
                        page.reload()
                        settled(page, reference)
                        self.assertGreater(page._fetch_gen, generation)
                        fit.assert_not_called()
                        for query in ("no-such-fqa-cache-record", ""):
                            fit.reset_mock()
                            for widget in (page, reference):
                                widget.search.setText(query)
                                widget._debounce.stop()
                                widget.reload()
                            settled(page, reference)
                            self.assertEqual(bool(page.model.rows), not query)
                            self.assertGreater(fit.call_count, 0)
                        page.show_preview_id(page.model.rows[0][0])
                        page.hide_preview()
                        settled(page, reference)
                        for widget in (page, reference):
                            widget.resize(1000, 600)
                        settled(page, reference)
                        fit.reset_mock()
                        theme.apply(self.app, True, theme.DEFAULT_FONT, 18)
                        settled(page, reference)
                        self.assertGreater(fit.call_count, 0)
                finally:
                    dispose(page, self.app)
                    dispose(reference, self.app)
                    theme.apply(self.app, False, theme.DEFAULT_FONT, 13)

        legacy = self.destroy_on_cleanup(RfqPage(self.session, requests=True))
        self.assertFalse(legacy.cache_column_widths)


class InventoryPageTest(_Base):
    def test_items_columns_follow_rows_without_manual_resize(self):
        from unittest.mock import patch
        from PySide6.QtWidgets import QHeaderView
        from morv.infra import items
        from morv.infra.items import Item
        from morv.ui import theme
        from morv.ui.inventory_page import ItemsPage
        from tests.qt_app import wait_until

        short = items.create(self.con, self.admin, Item(None, "service", "S1", "Service", price_retail=1000))
        self.addCleanup(theme.apply, self.app)
        theme.apply(self.app)
        class AutoItemsPage(ItemsPage):
            cache_column_widths = False

        page = self.destroy_on_cleanup(AutoItemsPage(self.session))
        page.resize(1200, 600)
        page.show()
        header = page.view.horizontalHeader()
        self.app.processEvents()
        self.assertEqual(header.sectionResizeMode(0), QHeaderView.ResizeMode.Stretch)
        for column in range(1, header.count()):
            self.assertEqual(header.sectionResizeMode(column), QHeaderView.ResizeMode.ResizeToContents)
        short_width = header.sectionSize(2)
        with patch.object(page.view, "resizeColumnsToContents", wraps=page.view.resizeColumnsToContents) as manual:
            page.reload()
            self.assertEqual([row[0] for row in page.model.rows], [short.id])
            short.code = "SERVICE-" + "W" * 24
            items.update(self.con, self.admin, short)
            page.reload()
            self.assertEqual(page.model.rows[0][2], short.code)
            self.assertTrue(wait_until(lambda: header.sectionSize(2) > short_width))
            page.open_filter("tire")
            self.assertEqual(page.model.rows, [])
            page.open_filter("service")
            self.assertEqual([row[0] for row in page.model.rows], [short.id])
            page.search.setText("does-not-exist")
            page._debounce.stop()
            page.reload()
            self.assertEqual(page.model.rows, [])
            page.open_filter("service")
            self.assertEqual([row[0] for row in page.model.rows], [short.id])
            manual.assert_not_called()

        for dark, font_size in ((False, 13), (True, 18)):
            with self.subTest(dark=dark, font_size=font_size):
                theme.apply(self.app, dark, theme.DEFAULT_FONT, font_size)
                page.reload()
                self.app.processEvents()
                auto = [header.sectionSize(i) for i in range(1, header.count())]
                page.view.resizeColumnsToContents()
                self.app.processEvents()
                self.assertEqual(auto, [header.sectionSize(i) for i in range(1, header.count())])
                self.assertEqual(page.model.rows[0][2], short.code)

    def test_cached_item_columns_match_automatic_sizing_and_refit_on_changes(self):
        from unittest.mock import patch
        from PySide6.QtWidgets import QHeaderView
        from morv.infra import items
        from morv.infra.items import Item
        from morv.ui import theme
        from morv.ui.inventory_page import ItemsPage
        from tests.qt_app import wait_until

        class AutoItemsPage(ItemsPage):
            cache_column_widths = False

        item = items.create(self.con, self.admin, Item(None, "service", "S1", "Service", price_retail=1000))
        self.addCleanup(theme.apply, self.app)
        theme.apply(self.app, False, theme.DEFAULT_FONT, 13)
        page = self.destroy_on_cleanup(ItemsPage(self.session))
        reference = self.destroy_on_cleanup(AutoItemsPage(self.session))
        for widget in (page, reference):
            widget.resize(1200, 600)
            widget.show()
        header = page.view.horizontalHeader()
        self.assertEqual(header.sectionResizeMode(0), QHeaderView.ResizeMode.Stretch)
        self.assertEqual(header.sectionResizeMode(2), QHeaderView.ResizeMode.Fixed)

        def widths(widget):
            h = widget.view.horizontalHeader()
            return [h.sectionSize(i) for i in range(1, h.count())]

        def settled():
            self.assertTrue(wait_until(lambda: not page._column_fit_timer.isActive()
                                       and widths(page) == widths(reference)))
            self.assertEqual(page.model.rows, reference.model.rows)

        settled()
        initial = widths(page)
        with patch.object(page.view, "resizeColumnToContents", wraps=page.view.resizeColumnToContents) as fit:
            page.hide()
            page.show()
            page.reload()
            self.assertTrue(wait_until(lambda: not page._column_fit_timer.isActive()))
            fit.assert_not_called()
            self.assertEqual(widths(page), initial)

            item.code = "SERVICE-" + "W" * 24
            items.update(self.con, self.admin, item)
            for widget in (page, reference):
                widget.reload()
            settled()
            self.assertGreater(header.sectionSize(2), initial[1])
            self.assertGreater(fit.call_count, 0)

            for key in ("tire", "service"):
                for widget in (page, reference):
                    widget.open_filter(key)
                settled()

            for query in ("does-not-exist", ""):
                for widget in (page, reference):
                    widget.search.setText(query)
                    widget._debounce.stop()
                    widget.reload()
                settled()

            fit.reset_mock()
            page.hide()
            theme.apply(self.app, True, theme.DEFAULT_FONT, 18)
            page.show()
            settled()
            self.assertGreater(fit.call_count, 0)

            before_append = header.sectionSize(2)
            fit.reset_mock()
            extra = list(page.model.rows[0])
            extra[0] = item.id + 1
            extra[2] = "X" * 70
            for widget in (page, reference):
                with patch.object(widget, "fetch", return_value=[tuple(extra)]):
                    widget.load_more()

            # Qt's automatic reference can retain stale widths after rowsInserted.
            # Verify the candidate grows on its own before refreshing the oracle.
            self.assertTrue(wait_until(lambda: not page._column_fit_timer.isActive()
                                       and header.sectionSize(2) > before_append))
            self.assertGreater(fit.call_count, 0)
            self.assertEqual(len(page.model.rows), 2)
            self.assertEqual(page.model.rows, reference.model.rows)
            self.assertEqual(page.model.rows[-1][2], extra[2])
            expected = max(header.minimumSectionSize(), header.sectionSizeHint(2),
                           page.view.sizeHintForColumn(2))
            self.assertEqual(header.sectionSize(2), min(expected, header.maximumSectionSize()))
            reference.view.resizeColumnsToContents()
            settled()

            header.setResizeContentsPrecision(1)
            page.reload()
            self.assertTrue(wait_until(lambda: not page._column_fit_timer.isActive()))
            with patch.object(page, "fetch", return_value=[tuple(extra)]):
                page.load_more()
            self.assertTrue(wait_until(lambda: not page._column_fit_timer.isActive()))
            self.assertEqual(header.sectionResizeMode(2), QHeaderView.ResizeMode.ResizeToContents)
            page.reload()
            self.assertTrue(wait_until(lambda: not page._column_fit_timer.isActive()))
            self.assertEqual(header.sectionResizeMode(2), QHeaderView.ResizeMode.Fixed)

    def test_tabs_and_item_dialog_from_fields(self):
        from morv.infra import items
        from morv.ui.inventory_page import InventoryPage, ItemDialog
        admin_page = self.destroy_on_cleanup(InventoryPage(self.session))
        cashier_page = self.destroy_on_cleanup(InventoryPage(self.cashier_session))
        self.assertEqual(admin_page.tabs.count(), 5)        # items, lots, stocktake, defective, old goods
        self.assertEqual(cashier_page.tabs.count(), 4)        # the cashier holds sales.trade_in, so sees old goods
        dlg = self.destroy_on_cleanup(ItemDialog(self.session, None))
        self.assertIn("size", dlg.widgets)          # the tyre field
        dlg.set_kind("battery")
        self.assertIn("ah", dlg.widgets)
        self.assertNotIn("size", dlg.widgets)
        dlg.set_kind("tire")
        dlg.widgets["brand"].setText("Michelin")
        dlg.widgets["model"].setText("Primacy 4")
        dlg.widgets["size"].setText("205/55r16")
        dlg.widgets["li"].setText("91")
        dlg.widgets["si"].setCurrentText("V")
        # name and code are suggested as placeholder text and accepted when left empty
        self.assertEqual(dlg.widgets["name"].placeholderText(), "إطار Michelin Primacy 4 205/55R16 91V")
        self.assertEqual(dlg.widgets["code"].placeholderText(), "TR-2055516-MI")
        keys = list(dlg.widgets)
        self.assertLess(keys.index("size"), keys.index("name"))   # kind fields come before the shared ones
        dlg.widgets["price_retail"].setText("6450")
        dlg.save()
        self.assertIn("الفئة", dlg.notice.text())     # a required field is missing
        dlg.widgets["cat"].setCurrentText("ملاكي")
        dlg.widgets["cons"].setCurrentText("Radial")
        dlg.save()
        self.assertIsNotNone(dlg.saved)
        self.assertEqual(dlg.saved.price_retail, 645000)
        self.assertEqual(dlg.saved.code, "TR-2055516-MI")
        self.assertEqual(items.count(self.con), 1)
        # a battery in the same dialog
        dlg2 = self.destroy_on_cleanup(ItemDialog(self.session, None))
        dlg2.set_kind("battery")
        dlg2.widgets["brand"].setText("Varta")
        dlg2.widgets["ah"].setText("70")
        dlg2.widgets["volt"].setCurrentText("12V")
        dlg2.widgets["cca"].setText("640")
        dlg2.widgets["tech"].setCurrentText("EFB")
        dlg2.widgets["box"].setText("L3")
        dlg2.widgets["pol"].setCurrentText("الموجب يمين")
        dlg2.widgets["dims"].setText("278×175×190")
        dlg2.widgets["price_retail"].setText("4200")
        dlg2.save()
        self.assertEqual(dlg2.saved.name, "بطارية Varta 70 أمبير")
        # a service
        dlg3 = self.destroy_on_cleanup(ItemDialog(self.session, None))
        dlg3.set_kind("service")
        dlg3.widgets["name"].setText("تركيب إطار")
        dlg3.widgets["price_retail"].setText("50")
        dlg3.save()
        self.assertEqual(dlg3.saved.code, "SV-001")

    def test_tyre_search_and_category_override(self):
        from morv.core import tire_catalog
        from morv.infra import items
        from morv.ui.inventory_page import ItemDialog
        dlg = self.destroy_on_cleanup(ItemDialog(self.session, None))
        size, category = dlg.widgets["size"], dlg.widgets["cat"]
        completer = size.completer()

        def matches(completion, prefix):
            completion.setCompletionPrefix(prefix)
            model = completion.completionModel()
            return {model.index(i, 0).data() for i in range(model.rowCount())}

        self.assertEqual(matches(completer, "٢"), {s for s in tire_catalog.SIZES if "2" in s})
        self.assertIn("205/55R16", matches(completer, "205 55 16"))
        self.assertIn("7.50R16", matches(completer, "750"))
        self.assertEqual(matches(category.completer(), "نقل"), {"ربع نقل", "نصف نقل", "نقل متوسط"})
        self.assertEqual(matches(category.completer(), "اتوبيس"), {"أتوبيس"})
        self.assertTrue(all(category.findText(c) == -1 for c in tire_catalog.LEGACY_CATEGORIES))
        size.setText("205/55R16")
        size.textEdited.emit(size.text())
        self.assertEqual(category.currentText(), "ملاكي")
        size.setText("7.50R16")
        size.completer().activated[str].emit(size.text())
        self.assertEqual(category.currentText(), "جامبو")
        category.setCurrentText("نصف نقل")
        category.activated.emit(category.findText("نصف نقل"))
        size.setText("195/80R16")
        size.textEdited.emit(size.text())
        self.assertEqual(category.currentText(), "نصف نقل")
        dlg.widgets["brand"].setText("Test")
        dlg.widgets["li"].setText("91")
        dlg.widgets["si"].setCurrentText("V")
        dlg.widgets["cons"].setCurrentText("Radial")
        dlg.widgets["price_retail"].setText("100")
        dlg.save()
        self.assertEqual(dlg.saved.attrs["cat"], "نصف نقل")
        next_dlg = self.destroy_on_cleanup(ItemDialog(self.session, None))
        next_size = next_dlg.widgets["size"]
        self.assertIn("195/80R16", matches(next_size.completer(), "195/80"))
        next_size.setText("195/80R16")
        next_size.textEdited.emit(next_size.text())
        self.assertEqual(next_dlg.widgets["cat"].currentText(), "نصف نقل")
        next_size.setText("199/80R16")
        next_size.textEdited.emit(next_size.text())
        self.assertEqual(next_dlg.widgets["cat"].currentText(), "")
        self.con.execute("UPDATE item_attrs SET value='نقل خفيف' WHERE item_id=? AND field_key='cat'",
                         (dlg.saved.id,))
        old = self.destroy_on_cleanup(ItemDialog(self.session, items.get(self.con, dlg.saved.id)))
        self.assertEqual(old.widgets["cat"].currentText(), "نقل خفيف")
        old.widgets["size"].setText("205/55R16")
        old.widgets["size"].textEdited.emit("205/55R16")
        self.assertEqual(old.widgets["cat"].currentText(), "نقل خفيف")
        old.save()
        self.assertEqual(old.saved.attrs["cat"], "نقل خفيف")

    def test_scan_enter_opens_preview(self):
        from morv.infra import items
        from morv.infra.items import Item
        from morv.ui.inventory_page import ItemsPage
        items.create(self.con, self.admin, Item(None, "service", "SV-001", "تركيب", barcode="12345678", price_retail=5000))
        page = self.destroy_on_cleanup(ItemsPage(self.session))
        page.search.setText("12345678")
        page.scan_enter()
        self.assertTrue(page.preview.isVisibleTo(page))

    def test_fields_tab_toggle(self):
        from morv.infra import items
        from morv.ui.inventory_page import ItemFieldsTab
        from PySide6.QtCore import Qt
        tab = self.destroy_on_cleanup(ItemFieldsTab(self.session))
        tab.kind.setCurrentIndex(1)   # the tyre
        row = next(i for i in range(tab.table.rowCount()) if tab.table.item(i, 0).data(Qt.ItemDataRole.UserRole) == "season")
        tab.table.item(row, 2).setCheckState(Qt.CheckState.Unchecked)
        self.assertFalse(next(f for f in items.fields(self.con, "tire") if f.key == "season").show)
        row = next(i for i in range(tab.table.rowCount()) if tab.table.item(i, 0).data(Qt.ItemDataRole.UserRole) == "size")
        self.assertFalse(tab.table.item(row, 2).flags() & Qt.ItemFlag.ItemIsEnabled)


class ModalTest(_Base):
    def test_fits_screen_and_footer_visible(self):
        from PySide6.QtCore import Qt
        from PySide6.QtGui import QGuiApplication
        from morv.ui.inventory_page import ItemDialog
        from morv.ui.customers_page import CustomerDialog
        avail = QGuiApplication.primaryScreen().availableGeometry().height()
        for cls in (ItemDialog, CustomerDialog):
            dlg = self.destroy_on_cleanup(cls(self.session, None))
            dlg.show()
            self.app.processEvents()
            self.assertLessEqual(dlg.height(), avail - 60)
            self.assertTrue(dlg.footer.isVisibleTo(dlg))
            self.assertTrue(dlg.windowFlags() & Qt.WindowType.FramelessWindowHint)   # without an OS title bar
            dlg.close()
        self.app.processEvents()


class ShellPagesTest(_Base):
    def test_real_pages_mounted(self):
        from morv.ui.customers_page import CustomersPage
        from morv.ui.inventory_page import InventoryPage
        from morv.ui.shell import MainWindow
        from morv.ui.suppliers_page import SuppliersPage
        w = MainWindow(self.session, self.app)
        w.health_timer.stop()
        from morv.ui.widgets import dispose
        self.addCleanup(dispose, w, self.app)
        # Pages are built on first navigation (lazy); trigger each before asserting type.
        w.go_key("customers")
        self.assertIsInstance(w.pages["customers"], CustomersPage)
        w.go_key("suppliers")
        self.assertIsInstance(w.pages["suppliers"], SuppliersPage)
        w.go_key("inventory")
        self.assertIsInstance(w.pages["inventory"], InventoryPage)


if __name__ == "__main__":
    unittest.main()


@require_qt()
class CustomerStatementUiTest(unittest.TestCase):
    def setUp(self):
        from morv.core.sales_rules import Payment
        from morv.infra import sales, users
        from morv.infra.db.bootstrap import open_main_db
        from morv.infra.sales import SaleLineIn
        from morv.ui.session import Session
        self.tmp = Path(tempfile.mkdtemp())
        self.addCleanup(shutil.rmtree, self.tmp, True)
        os.environ["MORV_DATA_DIR"] = str(self.tmp)
        self.addCleanup(os.environ.pop, "MORV_DATA_DIR", None)
        self.con = open_main_db(self.tmp / "morv_tires.db")
        self.addCleanup(self.con.close)
        self.admin = users.create_user(self.con, None, "admin", "المدير", "Admin12345", "manager")
        self.session = Session(self.con, self.admin)
        self.app = get_app()
        assert_no_widget_leaks(self)
        self.service = self.con.execute(
            "INSERT INTO items (kind, code, name, name_norm, price_retail, price_wholesale, price_super) "
            "VALUES ('service','SV-1','خدمة','خدمه',50000,50000,50000) RETURNING id").fetchone()[0]
        self.cust = self.con.execute(
            "INSERT INTO customers (name, name_norm, mobile, credit_limit) "
            "VALUES ('عميل وهمي','عميل وهمي','01000000011',5000000) RETURNING id").fetchone()[0]
        sales.post_sale(self.con, self.admin, request_key="ui-st-key-0001", customer_id=self.cust,
                        lines=[SaleLineIn(self.service, 1, 100000)], payments=[Payment("credit", 100000)],
                        sale_date="2026-02-01")

    def dialog(self):
        from morv.infra import customer_statement
        from morv.ui.customer_statement_dialog import CustomerStatementDialog
        dlg = CustomerStatementDialog(
            "عميل وهمي",
            lambda f, t: customer_statement.statement(self.con, self.cust, f, t))
        return own_widget(self, dlg)

    def test_dialog_shows_the_movement_and_the_balance(self):
        dlg = self.dialog()
        self.assertEqual(len(dlg.model.rows), 1)
        self.assertEqual(dlg.statement.closing, 100000)

    def test_period_before_the_sale_shows_nothing(self):
        from PySide6.QtCore import QDate
        dlg = self.dialog()
        dlg.period_filter.setCurrentIndex(dlg.period_filter.findData("custom"))
        dlg.date_from.setDate(QDate(2026, 5, 1))
        dlg.date_to.setDate(QDate(2026, 6, 1))
        self.assertEqual(len(dlg.model.rows), 0)
        self.assertEqual(dlg.statement.opening, 100000)
        self.assertFalse(dlg.empty_panel.isHidden())

    def test_bad_date_is_refused_without_breaking_the_view(self):
        from PySide6.QtCore import QDate
        dlg = self.dialog()
        dlg.period_filter.setCurrentIndex(dlg.period_filter.findData("custom"))
        dlg.date_to.setDate(QDate(2026, 12, 1))
        dlg.date_from.setDate(QDate(2026, 8, 1))
        previous_rows = list(dlg.model.rows)
        previous_statement = dlg.statement
        dlg.date_to.setDate(QDate(2026, 1, 1))
        self.assertEqual(dlg.model.rows, previous_rows)
        self.assertIs(dlg.statement, previous_statement)
        self.assertIn("تاريخ البداية بعد تاريخ النهاية", dlg.notice.text())
        dlg.period_filter.setCurrentIndex(dlg.period_filter.findData("all"))
        self.assertEqual(len(dlg.model.rows), 1)
        self.assertFalse(dlg.notice.text())

    def test_statement_layout_keeps_dates_and_opening_before_table(self):
        from PySide6.QtCore import QPoint
        from PySide6.QtWidgets import QScrollArea
        dlg = self.dialog()
        dlg.period_filter.setCurrentIndex(dlg.period_filter.findData("custom"))
        dlg.show()
        self.app.processEvents()
        self.assertTrue(dlg.table_mode)
        self.assertTrue(dlg.date_from.calendarPopup())
        self.assertTrue(dlg.date_controls.isVisibleTo(dlg))
        self.assertIsNone(dlg.scroll)
        self.assertEqual(dlg.findChildren(QScrollArea), [])
        self.assertEqual(dlg.date_from.mapTo(dlg, QPoint()).y(),
                         dlg.date_to.mapTo(dlg, QPoint()).y())
        self.assertLess(dlg.opening_label.mapTo(dlg, QPoint()).y(),
                        dlg.view.mapTo(dlg, QPoint()).y())
        self.assertTrue(dlg.opening_label.isVisibleTo(dlg))
        self.assertTrue(dlg.footer.isVisibleTo(dlg))
        self.assertEqual(dlg.statement.closing, 100000)
        dlg.close()

    def test_compact_calendars_and_single_row_filters(self):
        from PySide6.QtCore import QPoint
        from PySide6.QtWidgets import QCalendarWidget

        dlg = self.dialog()
        dlg.period_filter.setCurrentIndex(dlg.period_filter.findData("custom"))
        dlg.show()
        self.app.processEvents()
        self.assertTrue(dlg.date_controls.isVisibleTo(dlg))
        self.assertEqual(dlg.period_filter.mapTo(dlg, QPoint()).y(),
                         dlg.date_from.mapTo(dlg, QPoint()).y())
        self.assertEqual(dlg.movement_filter.mapTo(dlg, QPoint()).y(),
                         dlg.date_to.mapTo(dlg, QPoint()).y())
        for edit in (dlg.date_from, dlg.date_to):
            calendar = edit.calendarWidget()
            self.assertIsNotNone(calendar)
            self.assertEqual(calendar.minimumSize().width(), 316)
            self.assertEqual(calendar.maximumSize().width(), 316)
            self.assertEqual(calendar.minimumSize().height(), 272)
            self.assertEqual(calendar.maximumSize().height(), 272)
            self.assertEqual(calendar.verticalHeaderFormat(),
                             QCalendarWidget.VerticalHeaderFormat.NoVerticalHeader)
            self.assertTrue(edit.calendarPopup())
        dlg.close()

    def test_customer_phone_stays_below_name_at_the_right(self):
        from PySide6.QtCore import Qt

        # Production theme.apply sets RTL. The shared test application may
        # inherit LTR from another module or start without the theme.
        # This right-edge assertion must run in the production direction.
        self.addCleanup(self.app.setLayoutDirection, self.app.layoutDirection())
        self.app.setLayoutDirection(Qt.LayoutDirection.RightToLeft)
        dlg = self.dialog()
        dlg.show()
        self.app.processEvents()
        self.assertEqual(dlg.layoutDirection(), Qt.LayoutDirection.RightToLeft)
        name_right = dlg.customer_name_label.mapTo(
            dlg, dlg.customer_name_label.rect().topRight()).x()
        phone_right = dlg.strip.mapTo(dlg, dlg.strip.rect().topRight()).x()
        self.assertLessEqual(abs(name_right - phone_right), 2)
        self.assertLess(dlg.customer_name_label.y(), dlg.strip.y())
        dlg.close()

    def test_table_headers_stay_visible_when_results_are_empty(self):
        from PySide6.QtCore import Qt

        dlg = self.dialog()
        dlg.show()
        self.app.processEvents()
        self.assertTrue(dlg.view.horizontalHeader().isVisibleTo(dlg))
        self.assertTrue(dlg.empty_panel.isHidden())
        self.assertEqual(dlg.model.headerData(
            0, Qt.Orientation.Horizontal, Qt.ItemDataRole.DisplayRole), "التاريخ")
        self.assertEqual(dlg.model.headerData(
            5, Qt.Orientation.Horizontal, Qt.ItemDataRole.DisplayRole), "الرصيد")
        dlg.movement_filter.setCurrentIndex(dlg.movement_filter.findData("return"))
        self.app.processEvents()
        self.assertFalse(dlg.empty_panel.isHidden())
        self.assertTrue(dlg.view.isVisibleTo(dlg))
        self.assertTrue(dlg.view.horizontalHeader().isVisibleTo(dlg))
        self.assertEqual(dlg.empty_panel.geometry(), dlg.view.viewport().rect())
        dlg.view.resize(dlg.view.width() - 15, dlg.view.height() - 10)
        self.app.processEvents()
        self.assertEqual(dlg.empty_panel.geometry(), dlg.view.viewport().rect())
        dlg.movement_filter.setCurrentIndex(dlg.movement_filter.findData("all"))
        self.app.processEvents()
        self.assertTrue(dlg.empty_panel.isHidden())
        self.assertTrue(dlg.view.horizontalHeader().isVisibleTo(dlg))
        dlg.close()

    def test_title_and_input_indicators(self):
        from PySide6.QtWidgets import QLabel

        dlg = self.dialog()
        dlg.period_filter.setCurrentIndex(dlg.period_filter.findData("custom"))
        dlg.show()
        self.app.processEvents()
        self.assertGreaterEqual(dlg.title_label.contentsMargins().right(), 18)
        self.assertTrue(dlg.title_label.isVisibleTo(dlg))
        for control in (dlg.period_filter, dlg.movement_filter, dlg.date_from, dlg.date_to):
            indicators = [label for label in control.findChildren(QLabel)
                          if label.pixmap() is not None]
            self.assertEqual(len(indicators), 1)
            self.assertTrue(indicators[0].isVisibleTo(dlg))
            self.assertGreaterEqual(indicators[0].geometry().left(), 0)
            self.assertLess(indicators[0].geometry().right(), control.width())
        dlg.close()

    def test_statement_table_scrolls_without_moving_controls(self):
        from PySide6.QtCore import QPoint
        dlg = self.dialog()
        dlg.show()
        self.app.processEvents()
        dlg.model.reset_rows([
            ("2026-02-01", f"SI-{i:06d}", "فاتورة بيع آجلة", 100000, 0, 100000)
            for i in range(120)
        ])
        self.app.processEvents()
        bar = dlg.view.verticalScrollBar()
        self.assertGreater(bar.maximum(), 0)
        self.assertGreater(dlg.view.height(), 120)
        fixed = (dlg.date_from.mapTo(dlg, QPoint()),
                 dlg.opening_label.mapTo(dlg, QPoint()),
                 dlg.footer.mapTo(dlg, QPoint()))
        bar.setValue(bar.maximum())
        self.app.processEvents()
        self.assertEqual(fixed, (dlg.date_from.mapTo(dlg, QPoint()),
                                 dlg.opening_label.mapTo(dlg, QPoint()),
                                 dlg.footer.mapTo(dlg, QPoint())))
        self.assertTrue(dlg.footer.isVisibleTo(dlg))
        self.assertTrue(dlg.opening_label.isVisibleTo(dlg))
        dlg.close()

    def test_presets_query_the_expected_dates(self):
        from PySide6.QtCore import QDate
        dlg = self.dialog()
        today = QDate.currentDate()
        start = QDate(today.year(), today.month(), 1)
        dlg.period_filter.setCurrentIndex(dlg.period_filter.findData("today"))
        self.assertEqual(dlg.statement.date_from, today.toString("yyyy-MM-dd"))
        self.assertEqual(dlg.statement.date_to, today.toString("yyyy-MM-dd"))
        dlg.period_filter.setCurrentIndex(dlg.period_filter.findData("month"))
        self.assertEqual(dlg.statement.date_from, start.toString("yyyy-MM-dd"))
        self.assertEqual(dlg.statement.date_to, today.toString("yyyy-MM-dd"))
        dlg.period_filter.setCurrentIndex(dlg.period_filter.findData("previous"))
        self.assertEqual(dlg.statement.date_from, start.addMonths(-1).toString("yyyy-MM-dd"))
        self.assertEqual(dlg.statement.date_to, start.addDays(-1).toString("yyyy-MM-dd"))
        dlg.period_filter.setCurrentIndex(dlg.period_filter.findData("all"))
        self.assertEqual((dlg.statement.date_from, dlg.statement.date_to), ("", ""))

    def test_statement_order_and_balance_caption_preserve_ledger_values(self):
        from dataclasses import replace
        from morv.infra.customer_statement import StatementRow
        from morv.ui.customer_statement_dialog import CustomerStatementDialog

        original = self.dialog().statement
        rows = (StatementRow("2026-02-01", "SI-1", "فاتورة بيع آجلة", 100000, 0, 100000),
                StatementRow("2026-02-01", "CR-1", "سند قبض", 0, 40000, 60000),
                StatementRow("2026-02-02", "CR-2", "سند قبض", 0, 60000, 0))
        data = replace(original, rows=rows, debit_total=100000, credit_total=100000, closing=0)
        dlg = own_widget(self, CustomerStatementDialog(data.customer_name, lambda f, t: data))
        self.assertEqual(dlg.order_filter.currentData(), "newest")
        self.assertEqual([(r[1], r[5]) for r in dlg.model.rows],
                         [("CR-2", 0), ("CR-1", 60000), ("SI-1", 100000)])
        self.assertEqual(dlg.balance_caption.text(), "مسدد بالكامل")
        dlg.movement_filter.setCurrentIndex(dlg.movement_filter.findData("credit"))
        self.assertEqual([(r[1], r[5]) for r in dlg.model.rows], [("CR-2", 0), ("CR-1", 60000)])
        dlg.order_filter.setCurrentIndex(dlg.order_filter.findData("oldest"))
        self.assertEqual([(r[1], r[5]) for r in dlg.model.rows], [("CR-1", 60000), ("CR-2", 0)])
        self.assertEqual(dlg.statement.rows, rows)
        for closing, title in ((100000, "الرصيد غير المسدد"), (-5000, "رصيد مستحق للعميل")):
            data = replace(data, closing=closing)
            dlg.reload()
            self.assertEqual(dlg.balance_caption.text(), title)
            self.assertEqual(dlg.statement.closing, closing)

    def test_type_filter_does_not_change_financial_totals(self):
        dlg = self.dialog()
        original = (dlg.kpi_debit.text(), dlg.kpi_credit.text(), dlg.kpi_balance.text())
        dlg.movement_filter.setCurrentIndex(dlg.movement_filter.findData("sale"))
        self.assertEqual(len(dlg.model.rows), 1)
        dlg.movement_filter.setCurrentIndex(dlg.movement_filter.findData("return"))
        self.assertEqual(len(dlg.model.rows), 0)
        self.assertFalse(dlg.empty_panel.isHidden())
        self.assertEqual((dlg.kpi_debit.text(), dlg.kpi_credit.text(), dlg.kpi_balance.text()), original)
        dlg.movement_filter.setCurrentIndex(dlg.movement_filter.findData("debit"))
        self.assertEqual(len(dlg.model.rows), 1)
        dlg.movement_filter.setCurrentIndex(dlg.movement_filter.findData("credit"))
        self.assertEqual(len(dlg.model.rows), 0)
        dlg.movement_filter.setCurrentIndex(dlg.movement_filter.findData("all"))
        self.assertEqual(len(dlg.model.rows), 1)
        self.assertTrue(dlg.empty_panel.isHidden())

    def test_type_filter_works_with_real_credit_return(self):
        from morv.infra import sale_returns
        from morv.infra.sale_returns import ReturnLineIn
        sale_id = self.con.execute("SELECT id FROM sales WHERE customer_id=?", (self.cust,)).fetchone()[0]
        line_id = self.con.execute("SELECT id FROM sale_lines WHERE sale_id=?", (sale_id,)).fetchone()[0]
        sale_returns.post_return(
            self.con, self.admin, request_key="ui-st-return-01", sale_id=sale_id,
            lines=[ReturnLineIn(line_id, 1)], reason="إلغاء الخدمة", return_date="2026-02-05")
        dlg = self.dialog()
        self.assertEqual(len(dlg.model.rows), 2)
        self.assertEqual(dlg.statement.closing, 0)
        dlg.movement_filter.setCurrentIndex(dlg.movement_filter.findData("return"))
        self.assertEqual(len(dlg.model.rows), 1)
        self.assertEqual(dlg.model.rows[0][2], "مرتجع بيع")
        self.assertEqual(dlg.model.rows[0][5], 0)
        dlg.movement_filter.setCurrentIndex(dlg.movement_filter.findData("credit"))
        self.assertEqual(len(dlg.model.rows), 1)
        dlg.movement_filter.setCurrentIndex(dlg.movement_filter.findData("all"))
        self.assertEqual(len(dlg.model.rows), 2)
        self.assertEqual(dlg.statement.closing, 0)


class TransientEditorLifecycleTest(_Base):
    def _exercise(self, page_type, dialog_type, configure, lookup):
        from threading import get_ident
        from unittest.mock import patch
        from PySide6.QtCore import QTimer, Qt
        from shiboken6 import isValid
        from morv.ui import workers
        from tests.qt_app import wait_until

        self.enterContext(patch.object(workers, "SYNC", False))
        page = own_widget(self, page_type(self.session))
        page.show()
        self.assertTrue(wait_until(lambda: not workers._LIVE, 10000))
        original_exec = dialog_type.exec
        opened, destroyed, errors = [], [], []
        main_thread = get_ident()
        saved = []

        def run_dialog(row_id, name=None):
            def observe(dialog):
                opened.append(dialog)
                dialog.destroyed.connect(lambda: destroyed.append(get_ident()),
                                         Qt.ConnectionType.DirectConnection)

                def finish():
                    try:
                        if name is None:
                            dialog.reject()
                        else:
                            configure(dialog, name)
                            dialog.save()
                            self.assertIsNotNone(dialog.saved, dialog.notice.text())
                            saved.append(dialog.saved.id)
                    except BaseException as error:
                        errors.append(error)
                        dialog.reject()

                QTimer.singleShot(0, dialog, finish)
                return original_exec(dialog)

            with patch.object(dialog_type, "exec", observe):
                page.open_dialog(row_id)
            if errors:
                raise errors[0]
            self.assertTrue(wait_until(lambda: not workers._LIVE and not isValid(opened[-1]), 10000))
            self.assertTrue(isValid(page))
            self.assertEqual(page.findChildren(dialog_type), [])
            self.assertEqual(destroyed, [main_thread] * len(opened))

        run_dialog(None, "Lifecycle test")
        record_id = saved[-1]
        self.assertEqual(lookup(record_id).name, "Lifecycle test")
        before = self.con.total_changes
        for row_id in (None, record_id) * 5:
            run_dialog(row_id)
        self.assertEqual(self.con.total_changes, before)
        run_dialog(record_id, "Lifecycle revised")
        self.assertEqual(saved, [record_id, record_id])
        self.assertEqual(lookup(record_id).name, "Lifecycle revised")

    def test_customer_editor_released_after_real_create_edit_and_cancel(self):
        from morv.infra import customers
        from morv.ui.customers_page import CustomerDialog, CustomersPage

        def configure(dialog, name):
            dialog.name.setText(name)
            dialog.mobile.setText("01099998881")

        self._exercise(CustomersPage, CustomerDialog, configure,
                       lambda record_id: customers.get(self.con, record_id))

    def test_item_editor_released_after_real_create_edit_and_cancel(self):
        from morv.infra import items
        from morv.ui.inventory_page import ItemDialog, ItemsPage

        def configure(dialog, name):
            if dialog.it is None:
                dialog.set_kind("service")
            dialog.widgets["name"].setText(name)
            dialog.widgets["code"].setText("STAB01-SVC")
            dialog.widgets["price_retail"].setText("100")

        self._exercise(ItemsPage, ItemDialog, configure,
                       lambda record_id: items.get(self.con, record_id))
