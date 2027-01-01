"""Treasury screen: cash, bank and wallet balances, their ledger movements, and manual movements."""
from PySide6.QtWidgets import QDialog, QGridLayout, QLabel, QPushButton, QWidget

from morv.core.money import fmt
from morv.core.text import ltr
from morv.infra import cash_closing, expense_reclassification, internal_documents, reports, safe_count, shared_documents, treasury, treasury_view
from morv.ui.expense_reclassification_dialog import ExpenseReclassifyDialog, ExpenseReclassifyReverseDialog
from morv.ui.listpage import ListPage
from morv.ui.notifications import notify
from morv.ui.reconciliation_dialogs import ReconciliationDialog
from morv.ui.treasury_dialogs import CloseDialog, MovementDialog, ReverseDialog, SafeCountDialog
from morv.ui.widgets import danger_button, info as show_info, kpi_tile, muted

ACCOUNT_NAMES = {"1110": "الصندوق", "1130": "الخزنة", "1210": "بنك التحويلات", "1220": "بنك البطاقات", "1230": "المحافظ الإلكترونية"}
SOURCE_LABELS = {**reports.SOURCE_TEXT, "sale": "فاتورة بيع", "sale_return": "مرتجع بيع", "purchase_invoice": "فاتورة شراء",
                 "installment_payment": "تحصيل قسط", "installment_payment_reversal": "عكس تحصيل قسط",
                 "old_goods_sale_reversal": "عكس بيع قديم", "customer_receipt": "سند قبض عميل", "installment_contract": "عقد تقسيط",
                 "treasury_movement": "حركة خزينة", "cash_closing": "فرق إقفال الصندوق", "safe_count": "فرق جرد الخزنة",
                 "personal_funding": "مستحقات مسؤول"}


class _RowsWithBalances(list):
    """Rows plus the account balances read in the same snapshot."""
    balances = None
    closing = None
    unclosed = 0
    safe = None


class TreasuryPage(ListPage):
    cache_column_widths = True
    stretch_column = 2   # the free-text statement column, not the fixed-width date in column 0
    title = "الخزينة وحركة الأموال"
    add_label = "حركة جديدة"
    search_placeholder = "البيان أو التاريخ (F2)"
    empty_message = "لا توجد حركات مطابقة"
    filters_as_dropdown = True
    filters = [("all", "كل الحسابات النقدية")] + [(code, name) for code, name in ACCOUNT_NAMES.items()] + [
        (treasury_view.VAT_SETTLEMENT_FILTER, "تسويات الضريبة")]
    columns = [
        ("التاريخ", lambda r: ltr(r[1])),
        ("الحساب", lambda r: "غير نقدي" if r[2] == "2350" else ACCOUNT_NAMES.get(r[2], r[2])),
        ("البيان", lambda r: f"{r[3]} · {ltr(fmt(r[5] or r[6]))}" if r[2] == "2350" else r[3] or "—"),
        ("النوع", lambda r: "تسوية ضريبية" if r[2] == "2350" else SOURCE_LABELS.get(r[4], r[4])),
        ("وارد", lambda r: ltr(fmt(r[5])) if r[5] and r[2] != "2350" else "—"),
        ("صادر", lambda r: ltr(fmt(r[6])) if r[6] and r[2] != "2350" else "—"),
    ]

    def __init__(self, session):
        self._balance_values: dict[str, QLabel] = {}
        self.close_btn = None
        self.safe_btn = None
        self.bank_btn = None
        self.distribute_btn = None
        self.lock_btn = None
        self.close_note = None
        self.claims_btn = None
        super().__init__(session)

    def can_edit(self) -> bool:
        return self.session.can("treasury.manage")

    def open_dialog(self, row_id) -> None:
        if not self.can_edit():
            return
        dlg = MovementDialog(self.session, self)
        if dlg.exec() == QDialog.DialogCode.Accepted:
            if dlg.kind.currentData() == "vat_settlement":
                self.set_filter(treasury_view.VAT_SETTLEMENT_FILTER)
            elif dlg.kind.currentData() == "vat_payment":
                self.set_filter("all")
            else:
                self.reload(self.current_id)
            notify(self, "تم تسجيل حركة الخزينة بنجاح")

    def can_view(self, con=None) -> bool:
        return self.session.can("treasury.view", con)

    def extra_header(self) -> QWidget:
        grid_host = QWidget()
        grid = QGridLayout(grid_host)
        grid.setContentsMargins(0, 0, 0, 0)
        grid.setSpacing(10)
        tiles = [("total", "إجمالي الأموال")] + list(ACCOUNT_NAMES.items())
        for i, (key, title) in enumerate(tiles):
            box, value, _sub = kpi_tile(title, sub=False, initial="0")
            self._balance_values[key] = value
            grid.addWidget(box, 0, i)
        if self.session.can("treasury.close"):
            # Two Arabic lines from the start: a note that grows late squeezes the tiles above it
            self.close_note = muted("لم يُقفل الصندوق بعد\nلم تُجرد الخزنة بعد")
            grid.addWidget(self.close_note, 1, 0, 1, len(tiles))
        return grid_host

    def open_personal_claims(self):
        if not self.can_view():
            return
        from morv.ui.personal_funding_dialogs import PersonalClaimsDialog
        dialog = PersonalClaimsDialog(self.session, self)
        try:
            dialog.exec()
            if dialog.changed:
                self.reload(self.current_id)
        finally:
            dialog.deleteLater()

    def extra_actions(self) -> list:
        """Periodic money checks and the two period-end decisions; each follows its own permission."""
        actions = []
        if self.session.can("treasury.view"):
            self.claims_btn = self.header_feature_action(
                "treasury.personal_claims.view", "مستحقات المسؤولين", self.open_personal_claims, "fa6-users")
            actions.append(self.claims_btn)
        if self.session.can("treasury.close"):
            self.close_btn = QPushButton("إقفال الصندوق")
            self.close_btn.clicked.connect(self.close_day)
            self.safe_btn = QPushButton("جرد الخزنة")
            self.safe_btn.clicked.connect(self.count_safe)
            self.bank_btn = QPushButton("مطابقة البنك")
            self.bank_btn.clicked.connect(self.reconcile_banks)
            actions += [self.close_btn, self.safe_btn, self.bank_btn]
        # Both moved off the reports screen, which reads and exports and decides nothing
        if self.session.can("profit.manage"):
            self.distribute_btn = QPushButton("توزيع الأرباح")
            self.distribute_btn.clicked.connect(self.distribute_profit)
            actions.append(self.distribute_btn)
        if self.session.can("period.lock"):
            self.lock_btn = QPushButton("قفل الفترة")
            self.lock_btn.clicked.connect(self.lock_period)
            actions.append(self.lock_btn)
        return actions

    def distribute_profit(self) -> None:
        from morv.ui.profit_dialogs import DistributionDialog
        if DistributionDialog(self.session, self).exec() == QDialog.DialogCode.Accepted:
            notify(self, "تم تسجيل إجراء توزيع الأرباح بنجاح")

    def lock_period(self) -> None:
        from morv.ui.period_dialogs import PeriodLockDialog
        if PeriodLockDialog(self.session, self).exec() == QDialog.DialogCode.Accepted:
            notify(self, "تم تسجيل إجراء الفترة المالية بنجاح")

    def count_safe(self) -> None:
        if SafeCountDialog(self.session, self).exec() == QDialog.DialogCode.Accepted:
            self.reload(self.current_id)
            notify(self, "تم تسجيل إجراء جرد الخزنة بنجاح")

    def reconcile_banks(self, *, review_through=None) -> None:
        if not self.session.can("treasury.close"):
            return
        kwargs = {"review_through": review_through} if review_through else {}
        if ReconciliationDialog(self.session, self, **kwargs).exec() == QDialog.DialogCode.Accepted:
            notify(self, "تم تسجيل إجراء المطابقة بنجاح")

    def close_day(self) -> None:
        if CloseDialog(self.session, self).exec() == QDialog.DialogCode.Accepted:
            self.reload(self.current_id)
            notify(self, "تم تسجيل إجراء إقفال الصندوق بنجاح")

    def fetch(self, con, query, filter_key, offset):
        if not self.can_view(con):
            return []
        rows = _RowsWithBalances(treasury_view.movements(con, filter_key, query, offset=offset))
        rows.balances = treasury_view.balances(con)
        rows.closing = cash_closing.latest_closing(con)
        rows.unclosed = cash_closing.unclosed_days(con)
        rows.safe = safe_count.latest_count(con)
        return rows

    def on_loaded(self, rows: list) -> None:
        balances = getattr(rows, "balances", None)
        if balances is None:
            return
        for code, amount in balances:
            self._balance_values[code].setText(ltr(fmt(amount)))
        self._balance_values["total"].setText(ltr(fmt(sum(amount for _, amount in balances))))
        if self.close_note is not None:
            last = rows.closing
            text = f"آخر إقفال {ltr(last[2])} · {ltr(last[3])}" if last else "لم يُقفل الصندوق بعد"
            text += f" · أيام بلا إقفال: {ltr(str(rows.unclosed))}" if rows.unclosed else ""
            safe = f"آخر جرد للخزنة {ltr(rows.safe[2])}" if rows.safe else "لم تُجرد الخزنة بعد"
            self.close_note.setText(text + "\n" + safe)

    def total(self) -> str:
        if not self.can_view():
            return "لا تملك صلاحية الاطلاع على الخزينة"
        if self.filter_key == treasury_view.VAT_SETTLEMENT_FILTER:
            return f"{treasury_view.count(self.session.con, self.filter_key)} حركة غير نقدية · اضغط صفًا لمعاينة القيد"
        return f"{treasury_view.count(self.session.con)} حركة · اضغط صفًا لمعاينة القيد كاملًا"

    def build_preview(self, row_id: int) -> None:
        entry = treasury_view.get_entry(self.session.con, row_id)
        self.heading(SOURCE_LABELS.get(entry.source_type, entry.source_type), entry.memo)
        details = [("تاريخ القيد", ltr(entry.entry_date)), ("وقت الترحيل", ltr(entry.posted_at))]
        if entry.user_name:
            details.append(("المستخدم", entry.user_name))
        info = treasury.movement_info(self.session.con, entry.source_id) if entry.source_type == "treasury_movement" else None
        if info:
            details = [("رقم الحركة", ltr(info[0])), ("نوع الحركة", treasury.LABELS[info[1]])] + details
            period = treasury.movement_vat_period(self.session.con, entry.source_id)
            if period:
                details.append(("نهاية الفترة الضريبية", ltr(period)))
            if info[3]:
                details.append(("الطرف", info[3]))
            if info[2]:
                details.append(("المرجع", info[2]))
            if info[4]:
                details.append(("معكوسة بالحركة", ltr(info[4])))
            if info[5]:
                details.append(("تعكس الحركة", ltr(info[5])))
        self.summary_section("بيانات القيد", "calendar")
        self.summary_details(details)
        self.summary_section("سطور القيد", "cash")
        self.summary_table(
            ["الحساب", "مدين", "دائن"],
            [(f"{ltr(code)} {name}", ltr(fmt(debit)) if debit else "—", ltr(fmt(credit)) if credit else "—")
             for code, name, debit, credit in entry.lines])
        if (info and info[1] == "supplier_payment" and info[4] is None
                and self.session.can_read("treasury.manage")):
            # A treasury row is a journal line. Only the source movement identifies its voucher.
            self.record_feature_action("treasury.supplier_payment.document", "سند سداد المورد",
                                       lambda: self._open_supplier_payment(row_id, entry.source_id), "fa6-eye")
        elif info and self.session.can_read("treasury.view"):
            self.record_feature_action("treasury.internal_voucher.document", "مستند الحركة",
                                       lambda: self._open_internal_voucher(row_id, entry.source_id), "fa6-eye")
        offer = self._reclassification_section(entry.source_id) if info and info[1] == "expense" else None
        if offer == "reverse":
            self.record_feature_action("treasury.expense.reclassify.reverse", "عكس إعادة التصنيف",
                                       lambda: self._reclassify(entry.source_id, row_id, True), "fa6-clock-rotate-left")
        elif offer == "reclassify":
            self.record_feature_action("treasury.expense.reclassify", "إعادة تصنيف المصروف",
                                       lambda: self._reclassify(entry.source_id, row_id, False), "fa6-pen")
        moved = bool(info) and info[1] == "expense" and any(
            h[2] == "reclassification" and not h[8] for h in expense_reclassification.history(self.session.con, entry.source_id))
        if info and info[1] != "reversal" and info[4] is None and self.can_edit() and not moved:
            reverse = danger_button("عكس الحركة")
            reverse.clicked.connect(lambda: self._reverse(entry.source_id, row_id))
            self.actions(reverse)

    def can_reclassify(self) -> bool:
        from morv.infra import users
        return (self.session.can("treasury.manage") and self.session.can(expense_reclassification.PERMISSION)
                and users.is_active_manager(self.session.con, self.session.user))

    def _reclassification_section(self, movement_id: int) -> str | None:
        """Shows the history of an expense's reclassifications; returns the action to offer, if any."""
        con = self.session.con
        past = expense_reclassification.history(con, movement_id)
        if past:
            self.summary_section("إعادة تصنيف المصروف", "alert")
            if any(h[2] == "reclassification" and not h[8] for h in past):
                self.summary_details([("عكس الحركة الأصلية", "غير متاح قبل عكس إعادة التصنيف الفعّالة")])
            names = dict(treasury_view.account_names(con, [c for h in past for c in (h[3], h[4])]))
            self.summary_table(
                ["المستند", "من", "إلى", "التاريخ", "الحالة"],
                [(ltr(h[1]), f"{ltr(h[3])} {names.get(h[3], '')}", f"{ltr(h[4])} {names.get(h[4], '')}", ltr(h[6]),
                  "عكس" if h[2] == "reversal" else ("معكوس" if h[8] else "فعّال")) for h in past])
        if not self.can_reclassify():
            return None
        if any(h[2] == "reclassification" and not h[8] for h in past):
            return "reverse"
        return "reclassify" if expense_reclassification.refusal(con, movement_id) is None else None

    def _reclassify(self, movement_id: int, row_id: int, reverse: bool) -> None:
        dialog = (ExpenseReclassifyReverseDialog if reverse else ExpenseReclassifyDialog)(self.session, movement_id, self)
        if dialog.exec() == QDialog.DialogCode.Accepted:
            self.reload(row_id)
            notify(self, "تم عكس إعادة تصنيف المصروف" if reverse else "تمت إعادة تصنيف المصروف بنجاح")

    def _open_internal_voucher(self, row_id, movement_id):
        from morv.infra import shop
        from morv.infra.db.connection import read_snapshot
        from morv.ui import print_doc, printing

        def load():
            with read_snapshot(self.session.con):
                if self.current_id != row_id or not self.session.can_read("treasury.view"):
                    raise ValueError("تغير اختيار الحركة أو صلاحية عرض المستند")
                entry = treasury_view.get_entry(self.session.con, row_id)
                if entry.source_type != "treasury_movement" or entry.source_id != movement_id:
                    raise ValueError("تغير مصدر الحركة")
                table = internal_documents.treasury_voucher(self.session.con, self.session.user, movement_id)
                return table, print_doc.a4_identity(shop.load(self.session.con))

        from morv.infra.email_documents import Ref

        printing.open_reviewed_document(self, self.session, load, email_ref=Ref("treasury_internal", movement_id))

    def _open_supplier_payment(self, row_id, movement_id):
        from morv.infra.db.connection import DatabaseFailure, read_snapshot
        from morv.ui.purchase_return_dialogs import open_supplier_payment_document

        try:
            if (self.current_id != row_id or not self.session.can_read("treasury.view")
                    or not self.session.can_read("treasury.manage")):
                raise ValueError("تغير اختيار الحركة أو صلاحية عرض السند")
            with read_snapshot(self.session.con):
                entry = treasury_view.get_entry(self.session.con, row_id)
                if entry.source_type != "treasury_movement" or entry.source_id != movement_id:
                    raise ValueError("تغير مصدر الحركة")
                supplier_id, _, _ = shared_documents.resolve(self.session.con, "supplier_payment", movement_id)
        except (ValueError, LookupError, DatabaseFailure) as error:
            show_info(self, "سند سداد المورد", str(error), error=True)
            return
        open_supplier_payment_document(self, self.session, supplier_id, "supplier_payment", movement_id,
                                       payments_only=True)

    def _reverse(self, movement_id: int, row_id: int) -> None:
        if ReverseDialog(self.session, movement_id, self).exec() == QDialog.DialogCode.Accepted:
            self.reload(row_id)
            notify(self, "تم عكس حركة الخزينة بنجاح")
