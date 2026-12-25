"""Customer list filter, vehicle year limits and search by the second phone."""
import os
import shutil
import tempfile
import unittest
from pathlib import Path

from tests.qt_app import get_app, own_widget, require_qt


class _Shop(unittest.TestCase):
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
        self.session = Session(self.con, self.admin)


class StoppedFilterTest(_Shop):
    def _two_customers(self):
        from morv.infra import customers
        from morv.infra.customers import Customer
        active = customers.create(self.con, self.admin, Customer(None, "أحمد نشط", "01012345678"))
        stopped = customers.create(self.con, self.admin, Customer(None, "سامي موقوف", "01111111111"))
        customers.set_active(self.con, self.admin, stopped.id, False)
        return active, stopped

    def test_search_can_list_only_the_stopped_customers(self):
        from morv.infra import customers
        _active, stopped = self._two_customers()
        self.assertEqual([r[0] for r in customers.search(self.con, only_inactive=True)], [stopped.id])
        self.assertEqual(len(customers.search(self.con, include_inactive=True)), 2)
        self.assertEqual(len(customers.search(self.con)), 1)

    @require_qt()
    def test_the_stopped_filter_lists_no_active_customer(self):
        from morv.ui.customers_page import CustomersPage
        get_app()
        _active, stopped = self._two_customers()
        page = own_widget(self, CustomersPage(self.session))
        page.set_filter("inactive")
        self.assertEqual([row[1] for row in page.model.rows], ["سامي موقوف"])
        page.set_filter("all")
        self.assertEqual([row[1] for row in page.model.rows], ["أحمد نشط"])


class VehicleYearTest(_Shop):
    def _customer(self, year):
        from morv.infra.customers import Customer, Vehicle
        return Customer(None, "أحمد", "01012345678", vehicles=[Vehicle("تويوتا", "كورولا", year, "ق س ط 4826")])

    def test_a_year_outside_the_stored_range_is_refused_with_a_message_not_a_database_error(self):
        from morv.infra import customers
        for year in (1949, 1800, 2101, 20190):
            with self.subTest(year=year), self.assertRaisesRegex(customers.CustomerError, "1950"):
                customers.create(self.con, self.admin, self._customer(year))
        self.assertEqual(customers.count(self.con), 0)

    def test_the_ends_of_the_range_and_no_year_are_accepted(self):
        from morv.infra import customers
        for n, year in enumerate((1950, 2100, None)):
            c = self._customer(year)
            c.mobile = f"0101234567{n}"
            self.assertEqual(customers.create(self.con, self.admin, c).vehicles[0].year, year)

    def test_an_update_with_a_bad_year_is_refused_too(self):
        from morv.infra import customers
        saved = customers.create(self.con, self.admin, self._customer(2019))
        saved.vehicles[0].year = 1800
        with self.assertRaises(customers.CustomerError):
            customers.update(self.con, self.admin, saved)

    @require_qt()
    def test_the_vehicle_dialog_refuses_the_year_at_once_and_reads_arabic_digits(self):
        from morv.ui.customers_page import VehicleDialog
        get_app()
        dialog = own_widget(self, VehicleDialog())
        dialog.make.setText("تويوتا")
        dialog.year.setText("1800")
        dialog.go()
        self.assertIsNone(dialog.vehicle)
        self.assertIn("1950", dialog.notice.text())
        dialog.year.setText("٢٠١٩")
        dialog.go()
        self.assertEqual(dialog.vehicle.year, 2019)

    @require_qt()
    def test_the_customer_dialog_shows_the_message_when_a_bad_year_reaches_save(self):
        from morv.infra import customers
        from morv.infra.customers import Vehicle
        from morv.ui.customers_page import CustomerDialog
        get_app()
        dialog = own_widget(self, CustomerDialog(self.session, None))
        dialog.name.setText("سامي")
        dialog.mobile.setText("01012345678")
        dialog.vehicles.append(Vehicle("كيا", "سيراتو", 1800, "ب هـ ج 7310"))
        dialog.save()
        self.assertIsNone(dialog.saved)
        self.assertIn("1950", dialog.notice.text())
        self.assertEqual(customers.count(self.con), 0)


class SecondPhoneSearchTest(_Shop):
    def test_a_customer_is_found_by_the_second_phone_in_any_digits(self):
        from morv.infra import customers
        from morv.infra.customers import Customer
        saved = customers.create(self.con, self.admin, Customer(None, "أحمد", "01012345678", "01155555555"))
        for query in ("01155555555", "٠١١٥٥٥٥٥٥٥٥", "0115555"):
            with self.subTest(query=query):
                self.assertEqual([r[0] for r in customers.search(self.con, query)], [saved.id])
        self.assertEqual(customers.search(self.con, "01299999999"), [])


class SecondPhoneDuplicateTest(_Shop):
    def _first(self):
        from morv.infra import customers
        from morv.infra.customers import Customer
        return customers.create(self.con, self.admin, Customer(None, "أحمد الأول", "01012345678", "01155555555"))

    def test_the_clash_names_every_other_customer_using_the_number_either_way(self):
        from morv.infra import customers
        from morv.infra.customers import Customer
        first = self._first()
        second = customers.create(self.con, self.admin, Customer(None, "سامي الثاني", "01199999999"))
        self.assertEqual(customers.second_phone_clash(self.con, "01012345678", second.id), ["أحمد الأول"])
        self.assertEqual(customers.second_phone_clash(self.con, "٠١١٥٥٥٥٥٥٥٥", second.id), ["أحمد الأول"])
        self.assertEqual(customers.second_phone_clash(self.con, "01155555555", first.id), [])
        self.assertEqual(customers.second_phone_clash(self.con, "", second.id), [])
        self.assertEqual(customers.second_phone_clash(self.con, "غير رقم", None), [])

    @require_qt()
    def test_the_dialog_warns_on_a_taken_second_phone_but_still_saves(self):
        from morv.infra import customers
        from morv.ui.customers_page import CustomerDialog
        get_app()
        self._first()
        dialog = own_widget(self, CustomerDialog(self.session, None))
        dialog.name.setText("خالد الثالث")
        dialog.mobile.setText("01233333333")
        dialog.mobile2.setText("01155555555")
        dialog.mobile2.editingFinished.emit()
        self.assertIn("أحمد الأول", dialog.notice.text())
        self.assertEqual(dialog.notice.objectName(), "noticeWarn")
        dialog.save()
        self.assertIsNotNone(dialog.saved)
        self.assertEqual(customers.get(self.con, dialog.saved.id).mobile2, "01155555555")

    @require_qt()
    def test_an_existing_card_with_a_shared_second_phone_warns_when_opened(self):
        from morv.infra import customers
        from morv.infra.customers import Customer
        from morv.ui.customers_page import CustomerDialog
        get_app()
        self._first()
        shared = customers.create(self.con, self.admin, Customer(None, "ليلى", "01277777777", "01012345678"))
        dialog = own_widget(self, CustomerDialog(self.session, customers.get(self.con, shared.id)))
        self.assertIn("أحمد الأول", dialog.notice.text())
        dialog.mobile2.setText("01388888888")
        dialog.mobile2.editingFinished.emit()
        self.assertEqual(dialog.notice.text(), "")


if __name__ == "__main__":
    unittest.main()
