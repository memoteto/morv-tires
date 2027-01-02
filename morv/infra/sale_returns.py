"""Sales return: one atomic reversing document; the invoice is never touched."""
import hashlib
import json
import sqlite3
from dataclasses import dataclass
from datetime import date

from morv.core import costing, inventory_nrv
from morv.core import old_goods as old_goods_rules
from morv.core import return_rules as rules
from morv.core.sales_rules import PAYMENT_ACCOUNT
from morv.infra import (customer_receipts, customer_statement, installments, inventory, inventory_defective,
                        inventory_writedowns, ledger)
from morv.infra import document_seals, items, old_goods, warranties
from morv.infra.db.connection import transaction
from morv.infra.inventory import COGS_ACCOUNTS
from morv.infra.users import audit, has_permission


class ReturnError(ValueError):
    """Sales return refused, with a message fit to show."""


@dataclass(frozen=True)
class ReturnLineIn:
    sale_line_id: int
    qty: int
    condition: str = "sound"


@dataclass(frozen=True)
class PostedReturn:
    id: int
    number: str
    total: int
    replayed: bool


def _payload_hash(sale_id, day, lines, refund_method, reason) -> str:
    body = [sale_id, day, refund_method, reason,
            [[x.sale_line_id, x.qty, x.condition] for x in lines]]
    return hashlib.sha256(json.dumps(body, ensure_ascii=False).encode("utf-8")).hexdigest()


def _refund_method(con, sale_id: int, asked) -> str:
    methods = [r[0] for r in con.execute(
        "SELECT method FROM sale_payments WHERE sale_id=? ORDER BY id", (sale_id,))]
    if asked:
        if asked not in methods and not (set(methods) == {"credit"} and asked in customer_receipts.METHODS):
            raise ReturnError("طريقة الرد يجب أن تكون من وسائل دفع الفاتورة الأصلية")
        return asked
    if len(set(methods)) != 1:
        raise ReturnError("الفاتورة دُفعت بوسيلتين؛ حدّد طريقة الرد")
    return methods[0]



def _require_complete_sale(con, sale_id: int, lines: list[ReturnLineIn], partial_message: str | None = None) -> None:
    """Only every original invoice line and quantity may cancel the installment contract."""
    expected = dict(con.execute(
        "SELECT id, qty FROM sale_lines WHERE sale_id=?", (sale_id,),
    ).fetchall())
    submitted = {line.sale_line_id: line.qty for line in lines}
    if len(submitted) != len(lines) or submitted != expected:
        raise ReturnError(partial_message or "مرتجع التقسيط الجزئي موقوف حتى اعتماد سياسة إعادة قياس EIR")
    if con.execute(
        "SELECT 1 FROM sale_returns WHERE sale_id=? LIMIT 1", (sale_id,),
    ).fetchone():
        raise ReturnError("لا يمكن إلغاء عقد سبق تسجيل مرتجع منه")


@dataclass(frozen=True)
class InstallmentSettlement:
    contract_id: int
    principal: int
    markup: int
    refunded: int
    receivable_reduced: int
    refunds: tuple
    allocations: tuple
    recognized_reversal: int

    @property
    def deferred_reversal(self) -> int:
        return self.markup - self.recognized_reversal


def _installment_settlement(con, sale_id: int, amount: int, day: str) -> InstallmentSettlement:
    """Full rescission: cancel the entire contract and refund only actual receipts."""
    contract = con.execute(
        "SELECT id, cash_price, down, down_method, markup, contract_date "
        "FROM installment_contracts WHERE sale_id=?", (sale_id,),
    ).fetchone()
    if contract is None:
        raise ReturnError("لا يمكن إلغاء فاتورة التقسيط قبل اعتماد عقدها")
    if con.execute("SELECT 1 FROM journal_lines l JOIN installment_contracts c ON c.journal_entry_id=l.entry_id "
                   "WHERE c.id=? AND l.account_code='2350'", (contract[0],)).fetchone():
        raise ReturnError("عقد عليه ضريبة فوائد؛ إلغاؤه يحتاج مستند تسوية ضريبية مرتبطًا لم يُعتمد بعد")
    cid, cash_price, down, down_method, markup, contract_date = contract
    if amount != cash_price:
        raise ReturnError("مرتجع التقسيط الجزئي موقوف حتى اعتماد سياسة إعادة قياس EIR")
    if con.execute(
        "SELECT 1 FROM installment_return_adjustments WHERE contract_id=? LIMIT 1", (cid,),
    ).fetchone():
        raise ReturnError("سُجلت تسوية أخرى لهذا العقد؛ لا يجوز تكرار الإلغاء")
    last_payment = con.execute(
        "SELECT max(event_date) FROM installment_payment_events WHERE contract_id=?", (cid,),
    ).fetchone()[0]
    last_interest = con.execute(
        "SELECT max(entry_date) FROM active_interest_recognitions WHERE contract_id=?", (cid,),
    ).fetchone()[0]
    if day < max(d for d in (contract_date, last_payment, last_interest) if d):
        raise ReturnError("تاريخ إلغاء التقسيط يسبق عقدًا أو تحصيلًا أو قيد فائدة مرحّلًا")

    recognized = con.execute(
        "SELECT coalesce(sum(amount),0) FROM active_interest_recognitions WHERE contract_id=?",
        (cid,),
    ).fetchone()[0]
    if not 0 <= recognized <= markup:
        raise ReturnError("إيراد فوائد EIR المعترف به لا يطابق إجمالي فوائد العقد")

    receipts = {"cash": 0, "card": 0, "transfer": 0, "wallet": 0}
    if down:
        receipts[down_method] += down
    for method, paid in con.execute(
        "SELECT method, sum(amount) FROM installment_payment_events "
        "WHERE contract_id=? GROUP BY method", (cid,),
    ):
        receipts[method] += paid
    received = sum(receipts.values())
    due = installments.remaining_rows(con, cid)
    receivable = sum(row[4] for row in due)
    if cash_price + markup != received + receivable:
        raise ReturnError("تسوية التقسيط موقوفة: التحصيل والمديونية لا يساويان قيمة العقد")
    return InstallmentSettlement(
        cid, cash_price, markup, received, receivable,
        tuple((method, value) for method, value in receipts.items() if value),
        tuple((row_id, outstanding) for row_id, _no, _due, _amount, outstanding in due),
        recognized,
    )


def preview_installment_refund(con, sale_id: int, lines: list,
                               return_date: str) -> InstallmentSettlement | None:
    """Read-only full-return preview; partial installment returns fail closed."""
    if not con.execute(
        "SELECT 1 FROM sale_payments WHERE sale_id=? AND method='installment'",
        (sale_id,),
    ).fetchone():
        return None
    try:
        day = ledger.valid_date(return_date, "تاريخ المرتجع")
    except ledger.LedgerError as exc:
        raise ReturnError(str(exc)) from exc
    if not lines:
        raise ReturnError("حدّد كل أصناف الفاتورة لإلغاء عقد التقسيط بالكامل")
    _require_complete_sale(con, sale_id, lines)
    total = 0
    for line in lines:
        _, _, _item, sold, net, _kind, already = _sale_line(con, sale_id, line.sale_line_id)
        try:
            rules.check_condition(line.condition)
            qty = rules.returnable(sold, already, line.qty)
        except rules.ReturnRuleError as exc:
            raise ReturnError(str(exc)) from exc
        total += rules.portion(net, already, qty, sold)
    settlement = _installment_settlement(con, sale_id, total, day)
    tax_enabled = con.execute("SELECT tax_enabled FROM sales WHERE id=?", (sale_id,)).fetchone()[0]
    _check_installment_vat(settlement, tax_enabled)
    return settlement


def _check_installment_vat(settlement, tax_enabled):
    if settlement and tax_enabled and settlement.markup:
        raise ReturnError("مرتجع التقسيط الضريبي بفوائد موقوف حتى اعتماد معاملة ضريبة الفوائد")


def corrected_block(con, sale_id: int) -> str | None:
    """Message when a live quantity correction makes the sale's recorded quantities unfit for a return."""
    if not inventory.has_table(con, "quantity_corrections"):
        return None
    row = con.execute("SELECT c.number FROM active_quantity_corrections c WHERE c.sale_id=? ORDER BY c.id",
                      (sale_id,)).fetchone()
    return (f"كمية الفاتورة مصحَّحة بالمستند {row[0]}؛ المرتجع منها موقوف حتى اعتماد معالجة تكلفة الوحدة المصحَّحة"
            if row else None)


def _sale_line(con, sale_id: int, line_id: int) -> tuple:
    blocked = corrected_block(con, sale_id)
    if blocked:
        raise ReturnError(blocked)
    row = con.execute(
        "SELECT l.id, l.line_no, l.item_id, l.qty, l.net_total, i.kind FROM sale_lines l "
        "JOIN items i ON i.id = l.item_id WHERE l.id=? AND l.sale_id=?", (line_id, sale_id)).fetchone()
    if not row:
        raise ReturnError("صنف غير موجود في هذه الفاتورة")
    already = con.execute("SELECT coalesce(sum(qty), 0) FROM sale_return_lines WHERE sale_line_id=?",
                          (line_id,)).fetchone()[0]
    return (*row, already)


@dataclass(frozen=True)
class _Part:
    layer_id: int
    qty: int
    cost: int
    released: int
    restore: inventory_nrv.Restore
    reason: str


def _restores(con, shaped_line, day: str) -> list:
    """Writedown re-established per returned layer part; only sound returns go back to a layer."""
    ln, _item, kind, _qty, _value, _cost, layer_take, _lots, _tax = shaped_line
    if ln.condition != "sound" or kind not in COGS_ACCOUNTS:
        return []
    out = []
    for layer_id, q, c, r in layer_take:
        valuation = inventory_writedowns.latest_valuation(con, layer_id, day) if inventory.has_release(con) else None
        out.append(_Part(layer_id, q, c, r, inventory_nrv.restore_on_return(c, q, r, valuation),
                         "missing" if valuation is None else "stale"))
    return out


def _open_request(con, line_id: int, item_id: int, day: str, part: _Part) -> None:
    if not part.restore.needs_revaluation or not inventory.has_table(con, "inventory_revaluation_requests"):
        return
    con.execute("INSERT INTO inventory_revaluation_requests (return_line_id, layer_id, item_id, return_date, released, "
                "restored, reason) VALUES (?,?,?,?,?,?,?)",
                (line_id, part.layer_id, item_id, day, part.released, part.restore.restored,
                 part.reason))


def _issue_parts(con, sale_id: int, line_id: int) -> tuple:
    issue = con.execute("SELECT id FROM stock_issues WHERE source_type='sale' AND source_id=? AND source_line_id=?",
                        (sale_id, line_id)).fetchone()
    if not issue:
        raise ReturnError("لا يوجد صرف مخزون لهذا الصنف")
    released = "writedown_released" if inventory.has_release(con) else "0"
    layers = [(r[0], r[1], r[2], r[3]) for r in con.execute(
        f"SELECT layer_id, qty, cost, {released} FROM cost_allocations WHERE issue_id=? ORDER BY id", (issue[0],))]
    lots = [(r[0], -r[1], 0) for r in con.execute(
        "SELECT lot_id, qty FROM stock_movements WHERE issue_id=? ORDER BY id", (issue[0],))]
    return layers, lots


def _defective_sale_parts(con, line_id: int):
    """Layer and lot parts of a sale line sold from defective stock, or None for a normal line."""
    if not inventory.has_column(con, "defective_disposal_lines", "sale_line_id"):
        return None
    rows = con.execute(
        "SELECT s.layer_id, s.lot_id, l.qty, l.hist, l.carried FROM defective_disposal_lines l "
        "JOIN defective_stock s ON s.id = l.segment_id WHERE l.sale_line_id=? ORDER BY l.id", (line_id,)).fetchall()
    if not rows:
        return None
    lots = [r[1] for r in rows]
    if any(x is None for x in lots) and any(x is not None for x in lots):
        raise ReturnError("صنف بيع معيب يخلط دفعات بتاريخ إنتاج وأخرى بلا؛ غير مدعوم في المرتجع")
    return ([(r[0], r[2], r[3], r[3] - r[4]) for r in rows],
            [(r[1], r[2], 0) for r in rows] if lots[0] is not None else [])


def settles_on_account(con: sqlite3.Connection, sale_id: int, total: int, method: str, day: str) -> int:
    """Part of a return that is taken off the customer's account; the rest goes back in the chosen method."""
    if method == "credit":
        return total
    kinds = {r[0] for r in con.execute("SELECT method FROM sale_payments WHERE sale_id=?", (sale_id,))}
    if "credit" not in kinds or "installment" in kinds:
        return 0
    owner = con.execute("SELECT customer_id FROM sales WHERE id=?", (sale_id,)).fetchone()[0]
    # Money goes back only up to what was paid in money or collected; the rest settles on the account
    room = customer_receipts.sale_money_room(con, sale_id) + max(
        0, customer_receipts.collected_unrefunded(con, owner, day))
    if min(total, room) <= 0:
        raise ReturnError("لا يوجد مبلغ مدفوع أو محصَّل يُرَدّ نقدًا؛ اختر الرد على حساب العميل")
    return total - min(total, room)


def post_return(con: sqlite3.Connection, by, *, request_key: str, sale_id: int, lines: list, reason: str,
                refund_method: str | None = None, return_date: str | None = None,
                notes: str | None = None,
                expected_amounts: dict[int, tuple[int, int, int]] | None = None,
                old_goods_handling: str | None = None, close_warranties: tuple = (),
                unnumbered_warranty_units: dict | None = None) -> PostedReturn:
    if by is None or not has_permission(con, by, "sales.return"):
        raise ReturnError("لا تملك صلاحية ترحيل مرتجعات البيع")
    key = (request_key or "").strip()
    if len(key) < 8:
        raise ReturnError("مفتاح الطلب مطلوب (8 أحرف على الأقل)")
    if not lines:
        raise ReturnError("المرتجع بلا أصناف")
    try:
        why = rules.check_reason(reason)
        for ln in lines:
            rules.check_condition(ln.condition)
        day = ledger.valid_date(return_date or date.today().isoformat(), "تاريخ المرتجع")
    except (rules.ReturnRuleError, ledger.LedgerError) as e:
        raise ReturnError(str(e)) from e

    with transaction(con):
        sale = con.execute("SELECT id, number, sale_date, journal_entry_id FROM sales WHERE id=?",
                           (sale_id,)).fetchone()
        if not sale:
            raise ReturnError("الفاتورة غير موجودة")
        if day < sale[2]:
            raise ReturnError("تاريخ المرتجع قبل تاريخ الفاتورة")
        method = _refund_method(con, sale_id, refund_method)
        if con.execute(
            "SELECT 1 FROM sale_payments WHERE sale_id=? AND method='installment'",
            (sale_id,),
        ).fetchone() and method != "installment":
            raise ReturnError("مرتجع التقسيط يجب تسويته على عقده لا برد نقدي منفرد")
        h = _payload_hash(sale_id, day, lines, method, why)
        if old_goods_handling:
            h = hashlib.sha256(f"old-goods-v1:{h}:{old_goods_handling}".encode("utf-8")).hexdigest()
        old = con.execute("SELECT id, number, total, payload_hash FROM sale_returns WHERE request_key=?",
                          (key,)).fetchone()
        if old:
            if old[3] != h:
                raise ReturnError("مفتاح الطلب سبق استخدامه لمرتجع بمحتوى مختلف")
            if not warranties.closing_matches(con, old[0], close_warranties):
                raise ReturnError("مفتاح الطلب سبق استخدامه مع أرقام تسلسلية مختلفة")
            return PostedReturn(old[0], old[1], old[2], True)
        # Historical migration fixtures still post on pre-VAT schemas.
        vat_schema = any(row[1] == "tax_total" for row in con.execute("PRAGMA table_info(sale_returns)"))
        posted_tax = con.execute(
            "SELECT coalesce(sum(credit-debit),0) FROM journal_lines WHERE entry_id=? AND account_code='2350'",
            (sale[3],)).fetchone()[0]
        tax_enabled = False
        if vat_schema:
            tax_enabled, original_tax = con.execute(
                "SELECT tax_enabled, tax_total FROM sales WHERE id=?", (sale_id,)).fetchone()
            line_tax = con.execute("SELECT coalesce(sum(tax_amount),0) FROM sale_lines WHERE sale_id=?",
                                   (sale_id,)).fetchone()[0]
            if original_tax != posted_tax or original_tax != line_tax:
                raise ReturnError("ضريبة الفاتورة الأصلية لا تطابق قيدها وأصنافها")
        elif posted_tax:
            raise ReturnError("مرتجع الفاتورة الضريبية غير متاح حتى اكتمال معالجة الضريبة")
        if len({ln.sale_line_id for ln in lines}) != len(lines):
            raise ReturnError("صنف الفاتورة مكرر في المرتجع؛ اجمعه في صنف واحد")

        shaped = []
        for i, ln in enumerate(lines, start=1):
            _, _, item_id, sold, net_total, kind, already = _sale_line(con, sale_id, ln.sale_line_id)
            try:
                qty = rules.returnable(sold, already, ln.qty)
            except rules.ReturnRuleError as e:
                raise ReturnError(f"الصنف {i}: {e}") from e
            value = rules.portion(net_total, already, qty, sold)
            tax = 0
            if vat_schema and tax_enabled:
                original = con.execute("SELECT tax_amount FROM sale_lines WHERE id=?",
                                       (ln.sale_line_id,)).fetchone()[0]
                previous = con.execute(
                    "SELECT coalesce(sum(value),0), coalesce(sum(tax_amount),0) "
                    "FROM sale_return_lines WHERE sale_line_id=?", (ln.sale_line_id,)).fetchone()
                if previous != (rules.portion(net_total, 0, already, sold),
                                rules.tax_portion(net_total, original, 0, already, sold)):
                    raise ReturnError(f"الصنف {i}: مبالغ المرتجعات السابقة لا تطابق الفاتورة الأصلية")
                tax = rules.tax_portion(net_total, original, already, qty, sold)
            if expected_amounts is not None and expected_amounts.get(ln.sale_line_id) != (already, value, tax):
                raise ReturnError("تغيّرت معاينة المرتجع؛ أعد فتح النافذة وراجع الكميات والضريبة")
            layer_take, lot_take = [], []
            if kind in COGS_ACCOUNTS:
                sold_defective = _defective_sale_parts(con, ln.sale_line_id)
                if sold_defective and ln.condition == "sound":
                    raise ReturnError(f"الصنف {i}: بيع هذا الصنف من المعيب؛ لا يعود إلى المخزون السليم")
                layers, lots = sold_defective or _issue_parts(con, sale_id, ln.sale_line_id)
                try:
                    layer_take = inventory_nrv.return_parts(layers, already, qty)
                    lot_take = costing.take_units(lots, already, qty) if lots else []
                except costing.InsufficientStock as e:
                    raise ReturnError(f"الصنف {i}: {e}") from e
            cost = sum(c for _, _, c, _ in layer_take)
            shaped.append((ln, item_id, kind, qty, value, cost, layer_take, lot_take, tax))
        restores = {id(x[0]): _restores(con, x, day) for x in shaped}

        if method == "installment":
            _require_complete_sale(con, sale_id, lines)
        held = (con.execute("SELECT id, value FROM sale_trade_ins WHERE sale_id=?", (sale_id,)).fetchall()
                if old_goods.enabled(con) else [])
        if held and old_goods_handling not in old_goods_rules.RETURN_HANDLING:
            raise ReturnError("الفاتورة استلمت قديمًا؛ اختر رد القديم بعينه أو رد قيمته")
        if not held and old_goods_handling:
            raise ReturnError("الفاتورة لم تستلم قديمًا")
        total = sum(x[4] for x in shaped)
        cost_total = sum(x[5] for x in shaped)
        tax_total = sum(x[8] for x in shaped)
        trade_value = 0
        if held:
            trade_value = old_goods.return_share(con, sale_id, total)
            if old_goods_handling == "item":
                _require_complete_sale(con, sale_id, lines, "رد القديم بعينه يلزمه رد الفاتورة كاملة؛ ردّ قيمته")
                if old_goods.any_sold(con, sale_id):
                    raise ReturnError("بعض القديم بِيع؛ لا يُرد بعينه، ردّ قيمته")
                # A prior resale of this same trade-in may have been reversed and so no longer counts as
                # "sold" above; still refuse a hand-back dated before that reversal, or stock/report history
                # between the two dates would show the item as both resold and physically returned at once.
                for tid, _value in held:
                    undone = old_goods.latest_reversal_day(con, tid)
                    if undone is not None and day < undone:
                        raise ReturnError(f"تاريخ الرد يسبق تاريخ عكس بيع سابق لهذا القديم ({undone})")
        if total <= 0 and cost_total <= 0:
            raise ReturnError("المرتجع بلا قيمة ولا تكلفة")
        owner = con.execute("SELECT customer_id FROM sales WHERE id=?", (sale_id,)).fetchone()[0]
        credit_part = settles_on_account(con, sale_id, total, method, day)
        if credit_part and credit_part > customer_receipts.customer_balance(con, owner):
            raise ReturnError("الرد على الحساب أكبر من دين العميل الآجل المتبقي؛ لا يُترك رصيد دائن للعميل")
        if (credit_part and day < date.today().isoformat()
                and credit_part > customer_receipts.historical_debt_room(con, owner, day)):
            raise ReturnError("الرد على الحساب أكبر من الدين المتاح في تاريخ المرتجع أو بعده")
        return_id = con.execute("SELECT coalesce(max(id), 0) + 1 FROM sale_returns").fetchone()[0]
        number = f"SR-{return_id:06d}"

        settlement = _installment_settlement(con, sale_id, total, day) if method == "installment" else None
        _check_installment_vat(settlement, tax_enabled)
        entry = []
        if total - tax_total:
            entry.append((rules.RETURNS_ACCOUNT, total - tax_total, 0))
        if tax_total:
            entry.append(("2350", tax_total, 0))
        if settlement:
            if settlement.deferred_reversal:
                entry.append((installments.DEFERRED_INTEREST_ACCOUNT, settlement.deferred_reversal, 0))
            if settlement.recognized_reversal:
                entry.append(("4140", settlement.recognized_reversal, 0))
            if settlement.receivable_reduced:
                entry.append((installments.RECEIVABLE_ACCOUNT, 0, settlement.receivable_reduced))
            entry.extend((PAYMENT_ACCOUNT[m], 0, amount) for m, amount in settlement.refunds)
        elif total:
            cash_back = total - credit_part - (trade_value if old_goods_handling == "item" else 0)
            if cash_back:
                entry.append((PAYMENT_ACCOUNT[method], 0, cash_back))
            if old_goods_handling == "item":
                entry.append((old_goods_rules.STOCK_ACCOUNT, 0, trade_value))
            if credit_part:
                entry.append((customer_statement.CUSTOMER_ACCOUNT, 0, credit_part))
        stock_side: dict[str, int] = {}
        cogs_side: dict[str, int] = {}
        allowance = pnl = 0
        for ln, _item, kind, _qty, _value, cost, layer_take, _lots, _tax in shaped:
            if not cost:
                continue
            acc = rules.stock_account(ln.condition)
            released = sum(rs.released for rs in restores[id(ln)])
            restored = sum(rs.restore.restored for rs in restores[id(ln)])
            if ln.condition != "sound":
                # The sale already released r from 1490 (the loss stays in 5150), so the defect account takes only c - r
                carried = cost - sum(p[3] for p in layer_take)
                stock_side[acc] = stock_side.get(acc, 0) + carried
                cogs_side[COGS_ACCOUNTS[kind]] = cogs_side.get(COGS_ACCOUNTS[kind], 0) + carried
                continue
            stock_side[acc] = stock_side.get(acc, 0) + cost
            cogs_side[COGS_ACCOUNTS[kind]] = cogs_side.get(COGS_ACCOUNTS[kind], 0) + cost - released
            allowance += restored
            pnl += released - restored
        entry += [(a, v, 0) for a, v in sorted(stock_side.items()) if v]
        entry += [(a, 0, v) for a, v in sorted(cogs_side.items()) if v]
        if allowance:
            entry.append((inventory_writedowns.ALLOWANCE, 0, allowance))
        if pnl:
            entry.append((inventory_writedowns.LOSS, 0, pnl) if pnl > 0 else (inventory_writedowns.LOSS, -pnl, 0))
        try:
            entry_id = ledger.post_entry(con, by, day, "sale_return", return_id,
                                         f"مرتجع بيع {number} على {sale[1]}", entry)
        except ledger.LedgerError as e:
            raise ReturnError(str(e)) from e

        columns = ["id", "number", "request_key", "payload_hash", "sale_id", "return_date", "total", "cost_total",
                   "reason", "refund_method", "notes", "journal_entry_id", "user_id"]
        values = [return_id, number, key, h, sale_id, day, total, cost_total, why, method,
                  (notes or "").strip() or None, entry_id, by.id]
        if credit_part:                                  # the column defaults to 0; schemas before 0025 lack it
            columns.append("credit_part")
            values.append(credit_part)
        if vat_schema:
            columns.append("tax_total")
            values.append(tax_total)
        document_seals.prepare(con, "sale_return", return_id, len(shaped))
        con.execute(f"INSERT INTO sale_returns ({', '.join(columns)}) VALUES ({', '.join('?' * len(values))})", values)
        if held:
            con.execute("INSERT INTO sale_return_trade_ins (return_id, sale_id, handling, value) VALUES (?,?,?,?)",
                        (return_id, sale_id, old_goods_handling, trade_value))
            audit(con, by, "sale.return.trade_in", "sale_return", return_id,
                  f"{number} · {'رد القديم بعينه' if old_goods_handling == 'item' else 'رد قيمة القديم'} · {trade_value}")
        if settlement:
            con.execute(
                "INSERT INTO installment_return_adjustments "
                "(return_id,contract_id,principal,markup,refunded,receivable_reduced) "
                "VALUES (?,?,?,?,?,?)",
                (return_id, settlement.contract_id, total, settlement.markup, settlement.refunded,
                 settlement.receivable_reduced))
            for method_name, amount in settlement.refunds:
                con.execute(
                    "INSERT INTO installment_return_refunds (return_id,method,amount) VALUES (?,?,?)",
                    (return_id, method_name, amount))
            for row_id, amount in settlement.allocations:
                con.execute(
                    "INSERT INTO installment_return_allocations (return_id,row_id,amount) VALUES (?,?,?)",
                    (return_id, row_id, amount))
        for no, (ln, item_id, _kind, qty, value, cost, layer_take, lot_take, tax) in enumerate(shaped, start=1):
            line_columns = "return_id, line_no, sale_line_id, qty, condition, value, cost"
            line_values = (return_id, no, ln.sale_line_id, qty, ln.condition, value, cost)
            if vat_schema:
                line_columns += ", tax_amount"
                line_values += (tax,)
            parts = restores[id(ln)]
            if items.has_name_snapshot(con, "sale_return_lines"):
                line_columns += ", item_name"
                line_values += (items.line_name(con, "sale_lines", ln.sale_line_id),)
            if inventory.has_column(con, "sale_return_lines", "writedown_released"):
                line_columns += ", writedown_released"
                line_values += (sum(p.released for p in parts) + (
                    sum(p[3] for p in layer_take) if ln.condition != "sound" else 0),)
            cur = con.execute(
                f"INSERT INTO sale_return_lines ({line_columns}) VALUES ({','.join('?' for _ in line_values)})",
                line_values)
            if ln.condition != "sound":
                if layer_take:                           # defective returns neither to sellable stock nor to its layer
                    inventory_defective.record_in_tx(con, cur.lastrowid, item_id, day, layer_take, lot_take)
                continue
            for lot_id, q, _ in lot_take:
                con.execute("UPDATE stock_lots SET qty_on_hand = qty_on_hand + ? WHERE id=?", (q, lot_id))
                con.execute("INSERT INTO stock_movements (item_id, lot_id, kind, qty, return_line_id, user_id) "
                            "VALUES (?,?,'return',?,?,?)", (item_id, lot_id, q, cur.lastrowid, by.id))
            for part in parts:
                inventory.consume_layer(con, part.layer_id, -part.qty, -part.cost, -part.restore.restored,
                                        "return_line_id", cur.lastrowid)
                _open_request(con, cur.lastrowid, item_id, day, part)
        audit(con, by, "sale.return", "sale_return", return_id, f"{number} · {total} · {why}")
        document_seals.seal(con, "sale_return", return_id)
        try:
            warranties.settle_return(con, by, return_id=return_id, chosen=close_warranties,
                                     unnumbered=unnumbered_warranty_units)
        except warranties.WarrantyError as e:             # the return and its warranty closings stand or fall together
            raise ReturnError(str(e)) from e
    return PostedReturn(return_id, number, total, False)
