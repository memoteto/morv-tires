"""Verify scoped settings, permissions, atomic audit and fresh reminder recipient checks."""
import os
import tempfile
import unittest
from dataclasses import replace
from datetime import date, timedelta
from pathlib import Path
from unittest.mock import patch

from morv.core.money import fmt
from morv.core.sales_rules import Payment
from morv.core.text import ltr
from morv.core.whatsapp import WhatsAppError
from morv.core.whatsapp_policy import WhatsAppConfig
from morv.infra import installment_view, installments, sales, settings, shop, users, whatsapp, whatsapp_consents
from morv.infra.whatsapp_reminders import prepare_reminder_preview, reminder_list_view, reminder_recipient
from morv.infra.db.bootstrap import open_main_db
from morv.infra.sales import SaleLineIn


class WhatsAppSettingsTest(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        env = patch.dict(os.environ, {"MORV_DATA_DIR": tmp.name})
        env.start()
        self.addCleanup(env.stop)
        self.con = open_main_db(Path(tmp.name) / "wa-settings.db")
        self.addCleanup(self.con.close)
        self.admin = users.create_user(self.con, None, "admin", "Admin", "Admin12345", "manager")
        self.cashier = users.create_user(self.con, self.admin, "cashier", "Cashier", "Cash12345", "cashier")
        self.default = whatsapp.load(self.con)

    def config(self):
        return replace(self.default, enabled=True, enabled_types=("installment_reminder",))

    def audits(self):
        return self.con.execute("SELECT detail FROM audit_log WHERE action='whatsapp.settings.save'").fetchall()

    def test_disabled_defaults_save_without_touching_shop_contact(self):
        self.assertEqual(self.default, WhatsAppConfig())
        self.assertIsNone(self.con.execute("SELECT value FROM settings WHERE key='whatsapp.config.v1'").fetchone())
        settings.put(self.con, "shop.whatsapp", "01000000099")
        config = self.config()
        self.assertEqual(whatsapp.save(self.con, self.admin, config, expected=self.default), config)
        self.assertEqual(whatsapp.load(self.con), config)
        self.assertEqual(settings.get(self.con, "shop.whatsapp"), "01000000099")
        self.assertEqual(self.audits(), [("configuration",)])
        with self.assertRaises(WhatsAppError):
            whatsapp.save(self.con, self.admin, self.default, expected=self.default)
        self.assertEqual(whatsapp.load(self.con), config)

    def test_permission_rechecked_and_failed_audit_rolls_back(self):
        config = self.config()
        with self.assertRaises(WhatsAppError):
            whatsapp.save(self.con, self.cashier, config, expected=self.default)
        users.set_permission(self.con, self.admin, self.cashier.id, "settings.edit", True)
        whatsapp.save(self.con, self.cashier, config, expected=self.default)
        users.set_permission(self.con, self.admin, self.cashier.id, "settings.edit", False)
        with self.assertRaises(WhatsAppError):
            whatsapp.save(self.con, self.cashier, self.default, expected=config)

        def fail(*args, **kwargs):
            users.audit(*args, **kwargs)
            raise WhatsAppError("Injected audit failure")

        with patch.object(whatsapp, "audit", side_effect=fail), self.assertRaises(WhatsAppError):
            whatsapp.save(self.con, self.admin, self.default, expected=config)
        self.assertEqual(whatsapp.load(self.con), config)
        self.assertEqual(self.audits(), [("configuration",)])
        self.assertFalse(self.con.in_transaction)

    def test_bad_persisted_configuration_fails_closed(self):
        for raw in ("{", "[]", "{}", '{"enabled": true}'):
            settings.put(self.con, "whatsapp.config.v1", raw)
            with self.subTest(raw=raw), self.assertRaises(WhatsAppError):
                whatsapp.load(self.con)

    def contract(self, consent, customer_id):
        item = self.con.execute(
            "INSERT INTO items(kind,code,name,name_norm,price_retail,price_wholesale,price_super) "
            "VALUES('service',?,?,?,1200000,1200000,1200000) RETURNING id",
            (f"SV-{customer_id}", "Test", "test")).fetchone()[0]
        today = date.today()
        sale = sales.post_sale(self.con, self.admin, request_key=f"sale-wa-{customer_id}", customer_id=customer_id,
                               lines=[SaleLineIn(item, 1, 1200000)], payments=[Payment("installment", 1200000)],
                               sale_date=today.isoformat())
        return installments.post_contract(
            self.con, self.admin, request_key=f"contract-wa-{customer_id}", sale_id=sale.id, down=200000,
            rate_bp=1500, months=10, first_due=(today + timedelta(days=30)).isoformat(),
            national_id="29001011201234", down_method="cash", contract_date=today.isoformat(),
            whatsapp_ok=consent).id

    def customer(self, suffix, consent):
        return self.con.execute(
            "INSERT INTO customers(name,name_norm,mobile,mobile2,whatsapp_ok,credit_limit) VALUES(?,?,?,?,?,100000000) RETURNING id",
            ("Test", "test", f"010000000{suffix}", f"011000000{suffix}", int(consent))).fetchone()[0]

    def test_reminder_requires_current_customer_contract_identity_phone_and_consent(self):
        customer_id = self.customer("11", True)
        contract_id = self.contract(True, customer_id)
        other = self.customer("22", True)
        other_contract = self.contract(False, other)
        whatsapp_consents.grant(self.con, self.admin, "customer", other, "installment_reminder",
                                "01100000022", confirmed=True, expected=None)

        def phone(by=self.admin, cid=customer_id, contract=contract_id, selected="01100000011"):
            return whatsapp.reminder_phone(self.con, by, contract, cid, selected)

        with self.assertRaises(WhatsAppError):
            phone()
        whatsapp.save(self.con, self.admin, self.config(), expected=self.default)
        with self.assertRaises(WhatsAppError):
            phone()
        whatsapp_consents.grant(self.con, self.admin, "customer", customer_id, "installment_reminder",
                                "01100000011", confirmed=True, expected=None)
        self.assertEqual(phone(), "+201100000011")
        users.set_permission(self.con, self.admin, self.cashier.id, "installments.manage", True)
        with self.assertRaisesRegex(WhatsAppError, "صلاحية"):
            phone(by=self.cashier)
        users.set_permission(self.con, self.admin, self.cashier.id, "whatsapp.communicate", True)
        self.assertEqual(phone(by=self.cashier), "+201100000011")
        users.set_permission(self.con, self.admin, self.cashier.id, "installments.manage", False)
        with self.assertRaisesRegex(WhatsAppError, "صلاحية"):
            phone(by=self.cashier)
        users.set_permission(self.con, self.admin, self.cashier.id, "installments.manage", True)
        users.set_permission(self.con, self.admin, self.cashier.id, "whatsapp.communicate", False)
        with self.assertRaisesRegex(WhatsAppError, "صلاحية"):
            phone(by=self.cashier)
        self.assertTrue(users.has_permission(self.con, self.cashier, "installments.manage"))
        for args in (dict(cid=other), dict(by=self.cashier), dict(selected="01100000022"),
                     dict(cid=other, contract=other_contract, selected="01100000022")):
            with self.subTest(args=args), self.assertRaises(WhatsAppError):
                phone(**args)
        self.con.execute("UPDATE customers SET whatsapp_ok=0 WHERE id=?", (customer_id,))
        with self.assertRaises(WhatsAppError):
            phone()
        self.con.execute("UPDATE customers SET whatsapp_ok=1,mobile2='01100000033' WHERE id=?", (customer_id,))
        with self.assertRaises(WhatsAppError):
            phone()
        with self.assertRaises(WhatsAppError):
            phone(selected="01100000033")
        whatsapp_consents.grant(self.con, self.admin, "customer", customer_id, "installment_reminder",
                                "01100000033", confirmed=True, expected=None)
        self.assertEqual(phone(selected="01100000033"), "+201100000033")
        self.con.execute("UPDATE customers SET active=0 WHERE id=?", (customer_id,))
        with self.assertRaises(WhatsAppError):
            phone(selected="01100000033")
        self.assertFalse(self.con.in_transaction)

    def reminder_fixture(self, *, with_identity=True):
        if with_identity:
            shop.save_identity(self.con, self.admin, shop.Shop(name="Test Shop", phone="01000000099"))
        cid = self.customer("11", True)
        contract = self.contract(True, cid)
        config = self.config()
        whatsapp.save(self.con, self.admin, config, expected=self.default)
        grant = whatsapp_consents.grant(self.con, self.admin, "customer", cid, "installment_reminder",
                                        "01100000011", confirmed=True, expected=None)
        row = installment_view.collection_view(self.con, contract).rows[0]
        return cid, contract, row, grant

    def test_reminder_offsets_and_amounts_are_read_only(self):
        cid, contract, row, _ = self.reminder_fixture()
        due = date.fromisoformat(row.due_date)
        before = tuple(self.con.iterdump())
        for offset in (-7, -3, 0, 3, 7):
            day = (due + timedelta(days=offset)).isoformat()
            options = reminder_recipient(self.con, self.admin, contract, today=day)
            self.assertEqual(options.customer_id, cid)
            self.assertEqual(options.phones, ("+201100000011",))
            self.assertEqual([(r.no, r.days_from_due) for r in options.rows], [(1, offset)])
            data = prepare_reminder_preview(self.con, self.admin, contract, cid, 1, "01100000011", today=day)
            self.assertEqual(data.row.remaining, row.remaining)
            self.assertIn(fmt(row.remaining), data.message)
            self.assertIn(row.due_date, data.message)
            self.assertIn(ltr(row.due_date), data.message)
            self.assertIn("Test Shop", data.message)
        for offset in (-8, -2, 1, 8):
            with self.assertRaises(WhatsAppError):
                reminder_recipient(self.con, self.admin, contract,
                                   today=(due + timedelta(days=offset)).isoformat())
        self.assertEqual(tuple(self.con.iterdump()), before)
        self.assertFalse(self.con.in_transaction)

    def test_reminder_changes_after_partial_payment_and_disappears_after_full_payment(self):
        cid, contract, row, _ = self.reminder_fixture()

        def preview():
            return prepare_reminder_preview(self.con, self.admin, contract, cid, 1,
                                            "01100000011", today=row.due_date)

        original = preview()
        installments.collect_payment(self.con, self.admin, request_key="wa-partial-01", contract_id=contract,
                                     amount=100, method="cash", payment_date=date.today().isoformat())
        data = preview()
        self.assertNotEqual(original, data)
        self.assertEqual((data.row.remaining, data.row.paid), (row.remaining - 100, 100))
        self.assertEqual(data.remaining_total, original.remaining_total - 100)
        self.assertIn(fmt(row.remaining - 100), data.message)
        installments.collect_payment(self.con, self.admin, request_key="wa-full-0001", contract_id=contract,
                                     amount=row.remaining - 100, method="cash", payment_date=date.today().isoformat())
        with self.assertRaises(WhatsAppError):
            preview()

    def test_reminder_rejects_wrong_identity_and_revoked_consent(self):
        cid, contract, row, grant = self.reminder_fixture()
        other = self.customer("22", True)
        for customer, no, phone, by in (
            (other, 1, "01100000011", self.admin),
            (cid, 1, "01100000022", self.admin),
            (cid, 2, "01100000011", self.admin),
            (cid, True, "01100000011", self.admin),
            (cid, 1, "01100000011", self.cashier),
        ):
            with self.subTest(customer=customer, no=no), self.assertRaises(WhatsAppError):
                prepare_reminder_preview(self.con, by, contract, customer, no, phone, today=row.due_date)
        whatsapp_consents.revoke(self.con, self.admin, "customer", cid, "installment_reminder",
                                 "01100000011", expected=grant)
        before = tuple(self.con.iterdump())
        with self.assertRaises(WhatsAppError):
            prepare_reminder_preview(self.con, self.admin, contract, cid, 1, "01100000011", today=row.due_date)
        self.assertEqual(tuple(self.con.iterdump()), before)

    def test_reminder_missing_shop_identity_is_refused(self):
        cid, contract, row, _ = self.reminder_fixture(with_identity=False)
        self.assertEqual(shop.load(self.con).name, "")
        recipient = reminder_recipient(self.con, self.admin, contract, today=row.due_date)
        self.assertEqual(recipient.customer_id, cid)
        self.assertEqual(recipient.phones, ("+201100000011",))
        self.assertEqual(recipient.rows[0].remaining, row.remaining)
        before = tuple(self.con.iterdump())
        with self.assertRaisesRegex(WhatsAppError, "متغير غير معروف أو بلا قيمة"):
            prepare_reminder_preview(self.con, self.admin, contract, cid, 1, "01100000011",
                                     today=row.due_date)
        self.assertEqual(tuple(self.con.iterdump()), before)
        self.assertFalse(self.con.in_transaction)


    def test_reminder_filter_precedes_paging_and_preserves_search_kpis(self):
        _, first, row, _ = self.reminder_fixture()
        second_cid = self.customer("22", True)
        second = self.contract(True, second_cid)
        whatsapp_consents.grant(self.con, self.admin, "customer", second_cid, "installment_reminder",
                                "01100000022", confirmed=True, expected=None)
        denied_cid = self.customer("33", True)
        self.contract(False, denied_cid)
        self.customer("44", True)
        before = tuple(self.con.iterdump())
        day = row.due_date
        all_rows = installment_view.list_view(self.con, today=day)
        page1 = reminder_list_view(self.con, self.admin, today=day, limit=1)
        page2 = reminder_list_view(self.con, self.admin, today=day, limit=1, offset=1)
        page3 = reminder_list_view(self.con, self.admin, today=day, limit=1, offset=2)
        self.assertEqual([r.contract_id for r in page1.rows + page2.rows], [second, first])
        for page in (page1, page2, page3):
            self.assertEqual(page.reminder_count, 2)
            self.assertEqual(page.kpis, all_rows.kpis)
        self.assertEqual(page3.rows, ())
        matched = reminder_list_view(self.con, self.admin, "01000000011", today=day)
        self.assertEqual([r.contract_id for r in matched.rows], [first])
        self.assertEqual(matched.reminder_count, 1)
        self.assertEqual(matched.kpis, installment_view.list_view(self.con, "01000000011", today=day).kpis)
        self.assertEqual(tuple(self.con.iterdump()), before)
        self.assertFalse(self.con.in_transaction)
        installments.collect_payment(self.con, self.admin, request_key="wa-filter-pay", contract_id=first,
                                     amount=row.remaining, method="cash", payment_date=date.today().isoformat())
        self.assertEqual(reminder_list_view(self.con, self.admin, today=day).reminder_count, 1)
        self.con.execute("UPDATE customers SET whatsapp_ok=0 WHERE id=?", (second_cid,))
        self.assertEqual(reminder_list_view(self.con, self.admin, today=day).reminder_count, 0)

    def test_empty_reminder_filter_aggregates_kpis_once(self):
        _, _, row, _ = self.reminder_fixture()
        day = row.due_date
        config = whatsapp.load(self.con)
        whatsapp.save(self.con, self.admin, replace(config, reminder_offsets=()), expected=config)
        before = tuple(self.con.iterdump())
        expected = installment_view.list_view(self.con, today=day)
        self.assertGreater(expected.kpis.today_count, 0)
        statements = []
        self.con.set_trace_callback(statements.append)
        try:
            result = reminder_list_view(self.con, self.admin, today=day, limit=1)
        finally:
            self.con.set_trace_callback(None)
        self.assertEqual(result.rows, ())
        self.assertEqual(result.reminder_count, 0)
        self.assertEqual(result.kpis, expected.kpis)
        self.assertEqual(tuple(self.con.iterdump()), before)
        self.assertFalse(self.con.in_transaction)
        aggregates = [sql for sql in statements if sql.lstrip().startswith("WITH paid AS")]
        self.assertEqual(len(aggregates), 1, "empty reminder filter repeats KPI aggregation")

    def test_alert_count_matches_filter_and_reuses_snapshot_without_list_kpis(self):
        from morv.infra import business_alerts, whatsapp_reminders
        from morv.infra.db.connection import read_snapshot

        cid, contract, row, grant = self.reminder_fixture()
        day = row.due_date
        expected = reminder_list_view(self.con, self.admin, today=day).reminder_count
        self.assertEqual(expected, 1)
        before = tuple(self.con.iterdump())
        with patch.object(installment_view, "list_view", side_effect=AssertionError("unexpected list KPIs")):
            self.assertEqual(whatsapp_reminders.reminder_count(self.con, self.admin, today=day), expected)
            with read_snapshot(self.con):
                self.assertEqual(whatsapp_reminders.reminder_count(self.con, self.admin, today=day), expected)
                self.assertTrue(self.con.in_transaction)
        alerts = business_alerts.active(self.con, self.admin, day)
        alert, = (a for a in alerts if a.kind == "whatsapp_reminders")
        self.assertEqual((alert.count, alert.amount, alert.nav_key), (expected, 0, "installments"))
        self.assertEqual(tuple(self.con.iterdump()), before)
        self.assertFalse(self.con.in_transaction)
        self.assertNotIn("whatsapp_reminders", {a.kind for a in business_alerts.get(self.con, day)})
        users.set_permission(self.con, self.admin, self.cashier.id, "installments.manage", True)
        users.set_permission(self.con, self.admin, self.cashier.id, "whatsapp.communicate", False)
        self.assertFalse(business_alerts.allowed(self.con, self.cashier, alert.kind))
        self.assertFalse(business_alerts.can_open(self.con, self.cashier, "installments", kind=alert.kind))
        self.assertEqual(business_alerts.visible(self.con, self.cashier, (alert,)), ())
        with patch.object(whatsapp_reminders, "reminder_count", side_effect=AssertionError("denied count")):
            self.assertNotIn(alert.kind, {a.kind for a in business_alerts.active(self.con, self.cashier, day)})
        users.set_permission(self.con, self.admin, self.cashier.id, "whatsapp.communicate", True)
        self.assertTrue(business_alerts.allowed(self.con, self.cashier, alert.kind))
        users.set_permission(self.con, self.admin, self.cashier.id, "installments.manage", False)
        self.assertFalse(business_alerts.allowed(self.con, self.cashier, alert.kind))
        config = whatsapp.load(self.con)
        whatsapp.save(self.con, self.admin, replace(config, enabled=False), expected=config)
        self.assertEqual(business_alerts.visible(self.con, self.admin, (alert,)), ())
        self.assertFalse(business_alerts.can_open(self.con, self.admin, "installments", kind=alert.kind))
        whatsapp.save(self.con, self.admin, config, expected=whatsapp.load(self.con))
        installments.collect_payment(self.con, self.admin, request_key="wa-alert-partial",
                                     contract_id=contract, amount=100, method="cash",
                                     payment_date=date.today().isoformat())
        self.assertEqual(whatsapp_reminders.reminder_count(self.con, self.admin, today=day), 1)
        whatsapp_consents.revoke(self.con, self.admin, "customer", cid, "installment_reminder",
                                 "01100000011", expected=grant)
        self.assertNotIn(alert.kind, {a.kind for a in business_alerts.active(self.con, self.admin, day)})

    def test_reminder_filter_offsets_and_permissions_match_single_recipient(self):
        _, contract, row, _ = self.reminder_fixture()
        current = whatsapp.load(self.con)
        day = row.due_date
        for offset in (-7, -3, 0, 3, 7, 8):
            reference = (date.fromisoformat(day) + timedelta(days=offset)).isoformat()
            result = reminder_list_view(self.con, self.admin, today=reference)
            if offset == 8:
                self.assertEqual(result.rows, ())
                with self.assertRaises(WhatsAppError):
                    reminder_recipient(self.con, self.admin, contract, today=reference)
            else:
                self.assertEqual(result.reminder_count, 1)
                self.assertEqual(result.rows[0].contract_id,
                                 reminder_recipient(self.con, self.admin, contract, today=reference).contract_id)
        users.set_permission(self.con, self.admin, self.cashier.id, "installments.manage", True)
        self.assertEqual(reminder_list_view(self.con, self.cashier, today=day).rows, ())
        users.set_permission(self.con, self.admin, self.cashier.id, "whatsapp.communicate", True)
        self.assertEqual(reminder_list_view(self.con, self.cashier, today=day).reminder_count, 1)
        users.set_permission(self.con, self.admin, self.cashier.id, "installments.manage", False)
        with self.assertRaises(WhatsAppError):
            reminder_list_view(self.con, self.cashier, today=day)
        custom = replace(current, reminder_offsets=(2,))
        whatsapp.save(self.con, self.admin, custom, expected=current)
        self.assertEqual(reminder_list_view(self.con, self.admin, today=day).rows, ())
        reference = (date.fromisoformat(day) + timedelta(days=2)).isoformat()
        self.assertEqual(reminder_list_view(self.con, self.admin, today=reference).reminder_count, 1)
        whatsapp.save(self.con, self.admin, replace(custom, reminder_offsets=()), expected=custom)
        self.assertEqual(reminder_list_view(self.con, self.admin, today=reference).rows, ())


    def test_returned_contract_is_excluded_without_writing_on_read(self):
        from morv.infra import ledger, sale_returns
        from morv.infra.sale_returns import ReturnLineIn

        _, contract, row, _ = self.reminder_fixture()
        sale_id, line_id = self.con.execute(
            "SELECT c.sale_id, l.id FROM installment_contracts c JOIN sale_lines l ON l.sale_id=c.sale_id "
            "WHERE c.id=?", (contract,)).fetchone()
        self.assertEqual(reminder_list_view(self.con, self.admin, today=row.due_date).reminder_count, 1)
        sale_returns.post_return(self.con, self.admin, request_key="wa-reminder-return",
                                 sale_id=sale_id, lines=[ReturnLineIn(line_id, 1, "sound")],
                                 reason="مرتجع تجريبي", return_date=date.today().isoformat())
        self.assertEqual(installment_view.collection_view(self.con, contract).remaining_total, 0)
        before = tuple(self.con.iterdump())
        self.assertEqual(reminder_list_view(self.con, self.admin, today=row.due_date).rows, ())
        with self.assertRaises(WhatsAppError):
            reminder_recipient(self.con, self.admin, contract, today=row.due_date)
        self.assertEqual(tuple(self.con.iterdump()), before)
        self.assertEqual(ledger.unbalanced_entries(self.con), [])

    def test_monthly_interest_tax_keeps_reminder_eligible_until_tax_is_paid(self):
        from morv.core import installment_tax as calc
        from morv.infra import ledger, tax_settings

        today = date.today().isoformat()
        cid = self.customer("55", True)
        shop.save_identity(self.con, self.admin, shop.Shop(name="Test Shop", phone="01000000099"))
        config = replace(tax_settings.load(self.con), enabled=True, installment_enabled=True,
                         installment_base="before_tax", reference_rate_bp=2725, reference_date=today)
        tax_settings.save(self.con, self.admin, config, "إعداد اختبار", confirmed=True)
        item = self.con.execute(
            "INSERT INTO items(kind,code,name,name_norm,price_retail,price_wholesale,price_super) "
            "VALUES('service','WA-VAT','Test','test',100000,100000,100000) RETURNING id").fetchone()[0]
        sale = sales.post_sale(self.con, self.admin, request_key="wa-tax-sale", customer_id=cid,
                               lines=[SaleLineIn(item, 1, 100000)], payments=[Payment("installment", 114000)],
                               sale_date=today, prices_tax_inclusive=False)
        due = (date.today() + timedelta(days=30)).isoformat()
        contract = installments.post_contract(
            self.con, self.admin, request_key="wa-tax-contract", sale_id=sale.id, down=0, rate_bp=3000,
            months=12, first_due=due, national_id="29001011201234", contract_date=today,
            tax_collection=calc.MONTHLY, whatsapp_ok=True).id
        whatsapp.save(self.con, self.admin, self.config(), expected=self.default)
        whatsapp_consents.grant(self.con, self.admin, "customer", cid, "installment_reminder",
                                "01100000055", confirmed=True, expected=None)
        amount, tax = self.con.execute(
            "SELECT amount,tax FROM installment_rows WHERE contract_id=? AND no=1", (contract,)).fetchone()
        self.assertEqual(tax, 81)
        installments.collect_payment(self.con, self.admin, request_key="wa-tax-before-tax", contract_id=contract,
                                     amount=amount, method="cash", payment_date=today)
        before = tuple(self.con.iterdump())
        result = reminder_list_view(self.con, self.admin, today=due)
        self.assertEqual([r.contract_id for r in result.rows], [contract])
        preview = prepare_reminder_preview(self.con, self.admin, contract, cid, 1, "01100000055", today=due)
        self.assertEqual(preview.row.remaining, tax)
        self.assertEqual(tuple(self.con.iterdump()), before)
        installments.collect_payment(self.con, self.admin, request_key="wa-tax-final", contract_id=contract,
                                     amount=tax, method="cash", payment_date=today)
        self.assertEqual(reminder_list_view(self.con, self.admin, today=due).rows, ())
        self.assertEqual(ledger.unbalanced_entries(self.con), [])
