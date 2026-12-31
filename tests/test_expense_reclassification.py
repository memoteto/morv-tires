"""Expense reclassification: moves a posted expense between expense accounts; nothing else changes."""
import sqlite3
from unittest import mock

from morv.infra import (cash_closing, expense_reclassification as erc, income_statement, ledger, period_lock, reports,
                        treasury)
from morv.infra.db.connection import transaction
from morv.infra.treasury import TreasuryError
from tests.nrv_helpers import NrvBase

AMOUNT = 250000


class ReclassBase(NrvBase):
    MOVE_DAY = "2026-12-28"

    def setUp(self):
        super().setUp()
        clock = mock.patch.object(erc, "_today", return_value="2026-12-30")      # Never the real date: tests are stable
        clock.start()
        self.addCleanup(clock.stop)
        self.n = 0
        self.manager = self.admin
        with transaction(self.con):
            ledger.post_entry(self.con, self.admin, "2026-11-01", "test", 700, "رصيد وهمي",
                              [("1110", 9000000, 0), ("3200", 0, 9000000)])
        self.movement = self.spend("5210", AMOUNT)

    def key(self, prefix="k"):
        self.n += 1
        return f"{prefix}-{self.n:08d}"

    def spend(self, account, amount, day=None, kind="expense"):
        return treasury.post_movement(self.con, self.admin, request_key=self.key("mv"), kind=kind, amount=amount,
                                      memo="نجارة", money_account="1110", other_account=account,
                                      movement_date=day or self.MOVE_DAY).id

    def reclass(self, to="5250", movement=None, by=None, **kw):
        kw.setdefault("reason", "مصروف نجارة سُجّل في الإيجار")
        kw.setdefault("confirmed", True)
        movement = movement or self.movement
        if "expected_from" not in kw:
            p = erc.preview(self.con, movement, to, kw.get("posting_date"))
            kw.update(expected_from=p.from_account, expected_amount=p.amount)
            if p.period_differs:
                kw.setdefault("posting_date", p.posting_date)
                kw.setdefault("period_effect_confirmed", True)
        return erc.post_reclassification(self.con, by or self.manager, request_key=self.key("erc"),
                                         movement_id=movement, to_account=to, **kw)

    def undo(self, posted, **kw):
        kw.setdefault("reason", "تصنيف خاطئ")
        p = erc.reversal_preview(self.con, posted.id, kw.get("posting_date"))
        if p.period_differs:
            kw.setdefault("posting_date", p.posting_date)
            kw.setdefault("period_effect_confirmed", True)
        return erc.reverse_reclassification(self.con, self.manager, request_key=self.key("err"),
                                            reclassification_id=posted.id, **kw)

    def balance(self, code):
        return self.con.execute("SELECT coalesce(sum(debit - credit), 0) FROM journal_lines WHERE account_code=?",
                                (code,)).fetchone()[0]

    def statement(self):
        return income_statement.build(self.con, "2026-01-01", "2099-12-31")

    def frozen(self):
        return {t: tuple(self.con.execute(f"SELECT * FROM {t} ORDER BY id")) for t in ("treasury_movements",)}


class ReclassifyTest(ReclassBase):
    def test_moves_the_expense_without_changing_totals_or_cash(self):
        before, frozen = self.statement(), self.frozen()
        cash = {c: self.balance(c) for c in ("1110", "1120", "2110", "3200")}
        posted = self.reclass()
        after = self.statement()
        self.assertEqual((after.expense_total, after.net_result, after.revenue_total),
                         (before.expense_total, before.net_result, before.revenue_total))
        self.assertEqual((self.balance("5210"), self.balance("5250")), (0, AMOUNT))
        self.assertEqual({c: self.balance(c) for c in cash}, cash)
        self.assertEqual(self.frozen(), frozen)                                    # the original is untouched
        entry = self.con.execute("SELECT e.entry_date, e.source_type FROM expense_reclassifications r JOIN "
                                 "journal_entries e ON e.id = r.journal_entry_id").fetchone()
        self.assertEqual(entry[1], "expense_reclassification")
        lines = self.con.execute("SELECT account_code, debit, credit FROM journal_lines WHERE entry_id = "
                                 "(SELECT journal_entry_id FROM expense_reclassifications)").fetchall()
        self.assertEqual(sorted(lines), [("5210", 0, AMOUNT), ("5250", AMOUNT, 0)])
        self.assertEqual(posted.amount, AMOUNT)
        table = {row[1][0]: row[1][2] for row in reports.expenses(self.con, "2026-12-01", "2026-12-31").rows
                 if row[0] == "line"}
        self.assertEqual(table, {"5250": AMOUNT})
        self.assertEqual(self.con.execute("SELECT count(*) FROM audit_log WHERE action='expense.reclassify'").fetchone()[0], 1)

    def test_the_preview_shows_before_and_after_and_everything_is_mandatory(self):
        p = erc.preview(self.con, self.movement, "5250")
        self.assertEqual((p.from_account, p.to_account, p.amount), ("5210", "5250", AMOUNT))
        with self.assertRaisesRegex(erc.ReclassError, "سبب"):
            self.reclass(reason=" ")
        with self.assertRaisesRegex(erc.ReclassError, "تأكيد"):
            self.reclass(confirmed=False)
        with self.assertRaisesRegex(erc.ReclassError, "الحساب الحالي نفسه"):
            self.reclass(to="5210")
        for forbidden in ("1510", "1610", "4110", "5270", "5110"):
            with self.assertRaisesRegex(erc.ReclassError, "غير مسموح"):
                erc.preview(self.con, self.movement, forbidden)
        self.assertEqual(self.con.execute("SELECT count(*) FROM expense_reclassifications").fetchone()[0], 0)

    def test_only_an_active_manager_with_the_permission(self):
        cashier = self.user("cash1", perms=("expenses.reclassify", "treasury.manage"))
        with self.assertRaisesRegex(erc.ReclassError, "للمدير"):
            self.reclass(by=cashier)
        with self.assertRaisesRegex(erc.ReclassError, "للمدير"):
            erc.post_reclassification(self.con, None, request_key=self.key("erc"), movement_id=self.movement,
                                      to_account="5250", reason="سبب", expected_from="5210", expected_amount=AMOUNT,
                                      confirmed=True)
        self.assertEqual(self.con.execute("SELECT count(*) FROM expense_reclassifications").fetchone()[0], 0)

    def test_only_expense_movements_and_never_a_reversed_one(self):
        other = self.spend("5210", AMOUNT + 1)
        treasury.reverse_movement(self.con, self.admin, request_key=self.key("rev"), movement_id=other, memo="خطأ")
        with self.assertRaisesRegex(erc.ReclassError, "معكوس"):
            erc.preview(self.con, other, "5250")
        transfer = treasury.post_movement(self.con, self.admin, request_key=self.key("tr"), kind="transfer",
                                          amount=1000, memo="تحويل", money_account="1110", other_account="1130",
                                          movement_date=self.MOVE_DAY).id
        with self.assertRaisesRegex(erc.ReclassError, "حركات المصروف فقط"):
            erc.preview(self.con, transfer, "5250")
        self.assertIsNotNone(erc.refusal(self.con, transfer))
        self.assertIsNone(erc.refusal(self.con, self.movement))

    def test_replay_duplicates_and_stale_previews(self):
        first = self.reclass()
        again = erc.post_reclassification(
            self.con, self.manager, request_key=self.con.execute("SELECT request_key FROM expense_reclassifications").fetchone()[0],
            movement_id=self.movement, to_account="5250", reason="مصروف نجارة سُجّل في الإيجار", expected_from="5210",
            expected_amount=AMOUNT, confirmed=True)
        self.assertEqual((again.id, again.replayed), (first.id, True))
        with self.assertRaisesRegex(erc.ReclassError, "مفتاح الطلب"):
            erc.post_reclassification(
                self.con, self.manager, request_key=self.con.execute("SELECT request_key FROM expense_reclassifications").fetchone()[0],
                movement_id=self.movement, to_account="5290", reason="سبب آخر", expected_from="5210",
                expected_amount=AMOUNT, confirmed=True)
        with self.assertRaisesRegex(erc.ReclassError, "اعكسه|اعكس"):
            self.reclass(to="5290", expected_from="5250", expected_amount=AMOUNT)
        self.assertEqual(self.con.execute("SELECT count(*) FROM expense_reclassifications").fetchone()[0], 1)
        fresh = self.spend("5220", AMOUNT)
        with self.assertRaisesRegex(erc.ReclassError, "تغيّر الحساب"):
            self.reclass(movement=fresh, to="5250", expected_from="5210", expected_amount=AMOUNT)

    def test_reversal_restores_the_original_account_and_frees_the_movement(self):
        posted = self.reclass()
        rev = self.undo(posted)
        self.assertTrue(rev.number.startswith("ERR-"))
        self.assertEqual((self.balance("5210"), self.balance("5250")), (AMOUNT, 0))
        with self.assertRaisesRegex(erc.ReclassError, "معكوسة سابقًا"):
            self.undo(posted)
        again = self.reclass(to="5290")                                          # a new move after the reversal
        self.assertEqual(self.balance("5290"), AMOUNT)
        self.assertEqual(len(erc.history(self.con, self.movement)), 3)
        self.assertIsNotNone(again.id)

    def test_the_original_movement_cannot_be_reversed_while_its_reclassification_is_live(self):
        posted = self.reclass()
        with self.assertRaisesRegex(TreasuryError, "معاد تصنيفه"):
            treasury.reverse_movement(self.con, self.admin, request_key=self.key("rev"), movement_id=self.movement,
                                      memo="خطأ")
        self.undo(posted)
        treasury.reverse_movement(self.con, self.admin, request_key=self.key("rev"), movement_id=self.movement,
                                  memo="خطأ")
        self.assertEqual((self.balance("5210"), self.balance("1110")), (0, 9000000))
        with self.assertRaisesRegex(erc.ReclassError, "معكوس"):
            erc.preview(self.con, self.movement, "5250")


class PostingDayTest(ReclassBase):
    JAN = "2027-01-05"

    def on(self, day):
        return mock.patch.object(erc, "_today", return_value=day)

    def test_a_december_expense_corrected_in_january_in_an_open_period(self):
        before = self.statement()
        with self.on(self.JAN):
            posted = self.reclass()
        row = self.con.execute("SELECT correction_date, posting_date FROM expense_reclassifications").fetchone()
        self.assertEqual(tuple(row), (self.JAN, self.JAN))
        december = income_statement.build(self.con, "2026-12-01", "2026-12-31").expense_total
        self.assertEqual(december, AMOUNT)
        with self.on(self.JAN):
            self.undo(posted, posting_date=self.JAN)
        self.assertEqual(self.statement().expense_total, before.expense_total)
        with self.on(self.JAN):
            with self.assertRaisesRegex(erc.ReclassError, "يسبق آخر عكس"):
                self.reclass(to="5240", posting_date="2026-12-31")     # never before the reversal just posted
            self.reclass(to="5240", posting_date=self.JAN)
        entry = self.con.execute("SELECT e.entry_date FROM expense_reclassifications r JOIN journal_entries e "
                                 "ON e.id = r.journal_entry_id ORDER BY r.id DESC LIMIT 1").fetchone()[0]
        self.assertEqual(entry, self.JAN)

    def test_a_relink_is_never_dated_before_the_latest_reversal_three_different_days(self):
        with self.on("2027-01-03"):
            first = self.reclass(posting_date="2027-01-03")
        with self.on("2027-01-10"):
            self.undo(first, posting_date="2027-01-10")
        with self.on("2027-01-12"):
            for day in ("2027-01-05", "2027-01-09"):
                with self.assertRaisesRegex(erc.ReclassError, "يسبق آخر عكس"):
                    self.reclass(posting_date=day)
            again = self.reclass(posting_date="2027-01-10")
        self.assertEqual(self.con.execute("SELECT count(*) FROM expense_reclassifications").fetchone()[0], 3)
        self.assertEqual(self.balance("5250"), AMOUNT)
        self.assertIsNotNone(again.id)

    def test_another_period_needs_a_chosen_day_and_a_confirmed_effect(self):
        with self.on(self.JAN):
            p = erc.preview(self.con, self.movement, "5250")
            args = dict(movement_id=self.movement, to_account="5250", reason="سبب", expected_from=p.from_account,
                        expected_amount=p.amount, confirmed=True)
            with self.assertRaisesRegex(erc.ReclassError, "اختر تاريخ الترحيل صراحةً"):
                erc.post_reclassification(self.con, self.manager, request_key=self.key("a"), **args)
            with self.assertRaisesRegex(erc.ReclassError, "أكّد أثر القيد"):
                erc.post_reclassification(self.con, self.manager, request_key=self.key("b"), posting_date=self.JAN, **args)
            self.assertEqual(self.con.execute("SELECT count(*) FROM expense_reclassifications").fetchone()[0], 0)
            posted = erc.post_reclassification(self.con, self.manager, request_key=self.key("c"), posting_date=self.JAN,
                                               period_effect_confirmed=True, **args)
        with self.on("2027-01-06"):
            with self.assertRaisesRegex(erc.ReclassError, "اختر تاريخ الترحيل صراحةً"):
                erc.reverse_reclassification(self.con, self.manager, request_key=self.key("d"),
                                             reclassification_id=posted.id, reason="خطأ")
            with self.assertRaisesRegex(erc.ReclassError, "أكّد أثر القيد"):
                erc.reverse_reclassification(self.con, self.manager, request_key=self.key("e"), posting_date="2027-01-06",
                                             reclassification_id=posted.id, reason="خطأ")

    def test_before_the_expense_in_the_future_or_garbage_is_refused(self):
        with self.on(self.JAN):
            for day, message in (("2026-12-27", "لا يسبق"), ("2027-01-06", "المستقبل"), ("x", "غير صالح")):
                with self.assertRaisesRegex(erc.ReclassError, message):
                    self.reclass(posting_date=day)
            posted = self.reclass()
        with self.on("2027-01-06"):
            with self.assertRaisesRegex(erc.ReclassError, "لا يسبق"):
                self.undo(posted, posting_date="2027-01-04")

    def test_a_closed_period_stops_a_move_but_never_traps_an_existing_one(self):
        older = self.spend("5290", 100, day="2026-12-20")
        with self.on(self.JAN):
            posted = self.reclass()
        book = cash_closing.book_snapshot(self.con)[1]
        cash_closing.close_day(self.con, self.admin, request_key=self.key("cls"), closing_date="2026-12-29",
                               counted=book, expected_book=book)
        period_lock.lock_period(self.con, self.admin, request_key=self.key("lock"), through_date="2026-12-29")
        self.assertIn("فترة مقفلة", erc.refusal(self.con, older) or "")
        with self.assertRaisesRegex(erc.ReclassError, "فترة مقفلة"):
            erc.preview(self.con, older, "5240")
        with self.on("2027-01-06"):
            with self.assertRaisesRegex(erc.ReclassError, "لا يسبق"):         # never before the reclassification itself
                self.undo(posted, posting_date="2026-12-29")
            undone = self.undo(posted)               # the expense's month is closed now; the reversal posts in the open one
        self.assertEqual(self.con.execute("SELECT posting_date FROM expense_reclassifications WHERE id=?",
                                          (undone.id,)).fetchone()[0], "2027-01-06")
        self.assertEqual(self.balance("5210"), AMOUNT)

    def test_a_bank_fee_movement_is_never_reclassified_even_after_its_reconciliation_is_cancelled(self):
        self.con.execute(
            "INSERT INTO bank_reconciliations (number, request_key, payload_hash, kind, account_code, statement_date, "
            "statement_balance, program_balance, difference) VALUES ('BR-1', 'bankrec-0001', 'x', 'reconciliation', "
            "'1210', '2026-12-28', 0, 0, 0)")
        fee = treasury.post_movement(self.con, self.admin, request_key="bankrec-0001-fee", kind="expense", amount=100,
                                     memo="رسوم", money_account="1110", other_account="5290", movement_date=self.MOVE_DAY).id
        self.assertIn("رسوم مطابقة بنكية", erc.refusal(self.con, fee) or "")
        with self.assertRaisesRegex(erc.ReclassError, "رسوم مطابقة بنكية"):
            erc.preview(self.con, fee, "5250")

    def test_only_active_expense_accounts_are_offered_and_accepted(self):
        self.con.execute("UPDATE accounts SET active = 0 WHERE code = '5220'")
        self.assertNotIn("5220", [c for c, _ in erc.targets(self.con, self.movement)])
        with self.assertRaisesRegex(erc.ReclassError, "غير مفعّل"):
            erc.preview(self.con, self.movement, "5220")

    def test_the_engine_and_the_database_allow_the_same_expense_accounts(self):
        import re
        from pathlib import Path
        sql = next(Path("morv/infra/db/migrations").glob("0090_expense_reclassifications.sql")).read_text(encoding="utf-8")
        found = set(re.findall(r"'(52\d\d)'", sql))
        self.assertEqual(found, set(treasury.EXPENSE_ACCOUNTS))


class TriggerTest(ReclassBase):
    def test_the_database_refuses_a_relink_dated_before_the_latest_reversal(self):
        with mock.patch.object(erc, "_today", return_value="2027-01-10"):
            first = self.reclass(posting_date="2027-01-03")
            self.undo(first, posting_date="2027-01-10")
        with self.assertRaisesRegex(sqlite3.DatabaseError, "يسبق آخر عكس"):
            self.raw(posting_date="2027-01-05", entry_date="2027-01-05", correction_date="2027-01-10")
        self.raw(posting_date="2027-01-10", entry_date="2027-01-10", correction_date="2027-01-10")

    def raw(self, **over):
        self.n += 1
        entry_date = over.pop("entry_date", "2026-12-30")
        with transaction(self.con):
            entry = ledger.post_entry(self.con, self.admin, entry_date, "test", 800 + self.n, "قيد وهمي",
                                      [("5250", 1, 0), ("5210", 0, 1)])
        cols = dict(id=100 + self.n, number=f"ERX-{self.n:06d}", request_key=f"rawkey-{self.n:08d}", payload_hash="h",
                    kind="reclassification", movement_id=self.movement, from_account="5210", to_account="5250",
                    amount=AMOUNT, reason="سبب", confirmed=1, correction_date="2026-12-30", posting_date="2026-12-30",
                    journal_entry_id=entry, user_id=self.admin.id)
        cols.update(over)
        self.con.execute(f"INSERT INTO expense_reclassifications ({', '.join(cols)}) VALUES ({', '.join('?' * len(cols))})",
                         tuple(cols.values()))
        return cols["id"]

    def test_the_database_refuses_for_the_intended_reason(self):
        with self.assertRaisesRegex(sqlite3.DatabaseError, "الحساب والمبلغ"):
            self.raw(amount=AMOUNT + 1)
        with self.assertRaisesRegex(sqlite3.DatabaseError, "الحساب والمبلغ"):
            self.raw(from_account="5220")
        with self.assertRaisesRegex(sqlite3.DatabaseError, "سابق لتاريخ المصروف"):
            self.raw(posting_date="2026-12-27")
        with self.assertRaisesRegex(sqlite3.DatabaseError, "لا يطابق تاريخ القيد"):
            self.raw(posting_date="2026-12-31")
        with self.assertRaisesRegex(sqlite3.DatabaseError, "CHECK"):
            self.raw(to_account="1510")
        first = self.raw()                                                      # control: a valid row is accepted
        with self.assertRaisesRegex(sqlite3.DatabaseError, "تصنيفه فعّال"):
            self.raw()
        with self.assertRaisesRegex(sqlite3.DatabaseError, "يطابق إعادة التصنيف"):
            self.raw(kind="reversal", reverses_id=first, from_account="5250", to_account="5210", amount=AMOUNT + 1)
        with self.assertRaisesRegex(sqlite3.DatabaseError, "لا تُعدَّل"):
            self.con.execute("UPDATE expense_reclassifications SET amount = 1")
        with self.assertRaisesRegex(sqlite3.DatabaseError, "الحذف ممنوع"):
            self.con.execute("DELETE FROM expense_reclassifications")
        with self.assertRaisesRegex(sqlite3.DatabaseError, "اعكس إعادة التصنيف أولًا"):
            self.con.execute("INSERT INTO treasury_movements (id, number, request_key, payload_hash, kind, movement_date, "
                             "amount, debit_account, credit_account, memo, reverses_id, journal_entry_id) VALUES "
                             "(99,'TM-X','xxxxxxxx-1','h','reversal','2026-12-30',?,'1110','5210','m',?,1)",
                             (AMOUNT, self.movement))


class ReportsAndTrialBalanceTest(ReclassBase):
    def test_every_report_ties_after_a_move_and_its_reversal(self):
        for _ in range(2):
            posted = self.reclass()
            statement = self.statement()
            self.assertEqual(statement.expense_total, AMOUNT)
            lines = {line.code if hasattr(line, "code") else line[0]: line for line in statement.expenses}
            self.assertIn("5250", {str(k) for k in lines})
            trial = self.con.execute("SELECT sum(debit) - sum(credit) FROM journal_lines").fetchone()[0]
            self.assertEqual(trial, 0)
            self.undo(posted)
        self.assertEqual(self.statement().expense_total, AMOUNT)
        self.assertEqual(self.balance("5210"), AMOUNT)


class MigrationAndRestoreTest(ReclassBase):
    def test_a_populated_0089_database_upgrades_without_touching_posted_rows_and_restores(self):
        import tempfile
        from pathlib import Path
        from morv.infra import users
        from morv.infra.db.connection import open_db
        from morv.infra.db.migrator import current_version, load_migrations, migrate
        temp = tempfile.TemporaryDirectory(prefix="morv_mig90_")
        self.addCleanup(temp.cleanup)
        con = open_db(Path(temp.name) / "old.db", create=True)
        self.addCleanup(con.close)
        migrations = load_migrations()
        target = next(m for m in migrations if m.name == "expense_reclassifications")
        migrate(con, [m for m in migrations if m.version < target.version])
        self.assertFalse(erc.available(con))
        admin = users.create_user(con, None, "mg_admin", "مدير", "Admin12345", "manager")
        with transaction(con):
            ledger.post_entry(con, admin, "2026-11-01", "test", 1, "رصيد", [("1110", 900000, 0), ("3200", 0, 900000)])
        moved = treasury.post_movement(con, admin, request_key="mg90-exp-0001", kind="expense", amount=AMOUNT,
                                       memo="نجارة", money_account="1110", other_account="5210",
                                       movement_date="2026-12-28").id
        tables = ("treasury_movements", "journal_entries", "journal_lines", "audit_log")
        before = {t: tuple(con.execute(f"SELECT * FROM {t} ORDER BY id")) for t in tables}
        migrate(con, [m for m in migrations if m.version <= target.version])
        self.assertEqual(current_version(con), target.version)
        self.assertEqual({t: tuple(con.execute(f"SELECT * FROM {t} ORDER BY id")) for t in tables}, before)
        self.assertTrue(erc.available(con))
        p = erc.preview(con, moved, "5250")
        posted = erc.post_reclassification(con, admin, request_key="mg90-erc-0001", movement_id=moved,
                                           to_account="5250", reason="نجارة", expected_from=p.from_account,
                                           expected_amount=p.amount, confirmed=True)
        copy = open_db(Path(temp.name) / "restored.db", create=True)
        self.addCleanup(copy.close)
        con.backup(copy)
        self.assertEqual(copy.execute("SELECT number, amount FROM expense_reclassifications").fetchall(),
                         [(posted.number, AMOUNT)])
        self.assertEqual(copy.execute("SELECT coalesce(sum(debit - credit), 0) FROM journal_lines WHERE "
                                      "account_code='5250'").fetchone()[0], AMOUNT)
        with self.assertRaisesRegex(sqlite3.DatabaseError, "الحذف ممنوع"):
            copy.execute("DELETE FROM expense_reclassifications")
