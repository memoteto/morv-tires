"""The «stopped» filter of the item and supplier lists shows only stopped records."""
from tests.qt_app import get_app, own_widget, require_qt
from tests.test_customer_details import _Shop


class StoppedFilterTest(_Shop):
    def _items(self):
        from morv.infra import items
        make = lambda code, name: items.create(self.con, self.admin, items.Item(None, "service", code, name, price_retail=1000)).id  # noqa: E731
        active, stopped = make("TR-A", "صنف نشط"), make("TR-S", "صنف موقوف")
        items.set_active(self.con, self.admin, stopped, False)
        return active, stopped

    def _suppliers(self):
        from morv.infra import suppliers
        active = suppliers.create(self.con, self.admin, suppliers.Supplier(None, "مورد نشط", "01012345678"))
        stopped = suppliers.create(self.con, self.admin, suppliers.Supplier(None, "مورد موقوف", "01111111111"))
        suppliers.set_active(self.con, self.admin, stopped.id, False)
        return active.id, stopped.id

    def test_item_search_can_list_only_the_stopped_items(self):
        from morv.infra import items
        active, stopped = self._items()
        self.assertEqual([r[0] for r in items.search(self.con, only_inactive=True)], [stopped])
        self.assertEqual({r[0] for r in items.search(self.con, include_inactive=True)}, {active, stopped})
        self.assertEqual([r[0] for r in items.search(self.con)], [active])

    def test_supplier_search_can_list_only_the_stopped_suppliers(self):
        from morv.infra import suppliers
        active, stopped = self._suppliers()
        self.assertEqual([r[0] for r in suppliers.search(self.con, only_inactive=True)], [stopped])
        self.assertEqual({r[0] for r in suppliers.search(self.con, include_inactive=True)}, {active, stopped})

    @require_qt()
    def test_the_pages_list_no_active_record_under_the_stopped_filter(self):
        from morv.ui.inventory_page import ItemsPage
        from morv.ui.suppliers_page import SuppliersPage
        get_app()
        self._items()
        self._suppliers()
        for cls, active, stopped in ((ItemsPage, "صنف نشط", "صنف موقوف"),
                                     (SuppliersPage, "مورد نشط", "مورد موقوف")):
            with self.subTest(page=cls.__name__):
                page = own_widget(self, cls(self.session))
                page.set_filter("inactive")
                self.assertEqual([row[3 if cls is ItemsPage else 1] for row in page.model.rows], [stopped])
                page.set_filter("all")
                self.assertEqual([row[3 if cls is ItemsPage else 1] for row in page.model.rows], [active])
