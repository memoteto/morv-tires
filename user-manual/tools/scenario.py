"""Runs one fake shop story through the real engines and prints every posted journal entry as JSON."""
import contextlib
import json
import sys
import tempfile
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[2]))
from morv.core.sales_rules import Payment  # noqa: E402
from morv.infra import (customer_receipts, items, purchase_returns, purchasing, reports, sale_returns, sales,  # noqa: E402
                        stock_adjustments, suppliers, treasury, users)
from morv.infra.customers import Customer  # noqa: E402
from morv.infra import customers  # noqa: E402
from morv.infra.db.bootstrap import open_main_db  # noqa: E402
from morv.infra.items import Item  # noqa: E402
from morv.infra.purchasing import PurchaseLine  # noqa: E402
from morv.infra.sales import SaleLineIn  # noqa: E402
from morv.infra.suppliers import Supplier  # noqa: E402

STEPS = []


def entries_since(con, last_id):
    names = dict(con.execute("SELECT code, name FROM accounts"))
    out = []
    for eid, day, src, memo in con.execute("SELECT id, entry_date, source_type, memo FROM journal_entries WHERE id>? ORDER BY id", (last_id,)):
        lines = [(c, names[c], d, k) for c, d, k in con.execute(
            "SELECT account_code, debit, credit FROM journal_lines WHERE entry_id=? ORDER BY line_no", (eid,))]
        out.append({"date": day, "source": src, "memo": memo, "lines": lines})
    return out


def run(con):
    last = [0]

    def step(title, what):
        result = what()
        new = entries_since(con, last[0])
        last[0] = con.execute("SELECT coalesce(max(id),0) FROM journal_entries").fetchone()[0]
        STEPS.append({"step": title, "entries": new})
        return result

    admin = users.create_user(con, None, "admin1", "المدير", "Admin12345", "manager")
    pid = treasury.add_partner(con, admin, "الشريك أحمد")
    pid = pid if isinstance(pid, int) else getattr(pid, "id", pid)
    step("رأس مال الشريك 50,000 جنيه نقدًا", lambda: treasury.post_movement(
        con, admin, request_key="cap-0000001", kind="partner_capital", amount=5_000_000, memo="رأس مال مبدئي",
        money_account="1110", partner_id=pid, movement_date="2026-11-01"))
    sup = suppliers.create(con, admin, Supplier(None, "شركة النيل للإطارات", "01012345678", payment_days=30))
    sid = sup if isinstance(sup, int) else sup.id
    cus = customers.create(con, admin, Customer(None, "محمود سعيد", "01098765432", credit_limit=2_000_000, credit_days=30))
    cid = cus if isinstance(cus, int) else cus.id
    mk = lambda code, name, brand, price, kind="tire", attrs=None: items.create(con, admin, Item(None, kind, code, name, "", brand, "", price, price - 20000, price - 40000, 4, "", True, attrs or {}))
    a = mk("MI-20555R16", "إطار ميشلان 205/55R16", "Michelin", 420000, attrs={"size": "205/55R16", "li": "91", "si": "V", "cat": "ملاكي", "cons": "Radial"})
    b = mk("HK-19565R15", "إطار هانكوك 195/65R15", "Hankook", 300000, attrs={"size": "195/65R15", "li": "91", "si": "H", "cat": "ملاكي", "cons": "Radial"})
    ids = {}
    for key, it in (("a", a), ("b", b)):
        ids[key] = it if isinstance(it, int) else it.id
    inv = step("فاتورة شراء من المورد: 20 إطار ميشلان بسعر 3,200 و20 هانكوك بسعر 2,300 + شحن 1,000", lambda: purchasing.post_invoice(
        con, admin, request_key="buy-0000001", supplier_id=sid, supplier_invoice_no="NL-1001", invoice_date="2026-11-02",
        lines=[PurchaseLine(ids["a"], 20, 320000, "1025"), PurchaseLine(ids["b"], 20, 230000, "2025")],
        freight_amount=100000, freight_basis="qty"))
    cash_sale = step("بيع نقدي: 8 إطارات ميشلان بسعر 4,200", lambda: sales.post_sale(
        con, admin, request_key="sale-0000001", customer_id=None, lines=[SaleLineIn(ids["a"], 8, 420000)],
        payments=[Payment("cash", 3_360_000, received=3_360_000)], sale_date="2026-11-05"))
    credit_sale = step("بيع آجل لعميل: 2 إطار هانكوك بسعر 3,000 (آجل كامل)", lambda: sales.post_sale(
        con, admin, request_key="sale-0000002", customer_id=cid, lines=[SaleLineIn(ids["b"], 2, 300000)],
        payments=[Payment("credit", 600_000)], sale_date="2026-11-08"))
    step("سند قبض من العميل 4,000 جنيه نقدًا", lambda: customer_receipts.post_receipt(
        con, admin, request_key="rcpt-000001", customer_id=cid, amount=400_000, method="cash", receipt_date="2026-11-12"))
    step("مصروف إيجار 1,500 جنيه من الصندوق", lambda: treasury.post_movement(
        con, admin, request_key="exp-0000001", kind="expense", amount=150_000, memo="إيجار نوفمبر",
        money_account="1110", other_account="5210", movement_date="2026-11-15"))
    step("سداد المورد 30,000 جنيه من الصندوق", lambda: treasury.post_movement(
        con, admin, request_key="pay-0000001", kind="supplier_payment", amount=3_000_000, memo="دفعة للمورد",
        money_account="1110", supplier_id=sid, movement_date="2026-11-18"))
    line = con.execute("SELECT id FROM sale_lines WHERE sale_id=?", (cash_sale.id,)).fetchone()[0]
    step("مرتجع بيع: العميل أعاد إطارًا واحدًا سليمًا (يُرد نقدًا)", lambda: sale_returns.post_return(
        con, admin, request_key="ret-0000001", sale_id=cash_sale.id, lines=[sale_returns.ReturnLineIn(line, 1, "sound")],
        reason="العميل غيّر رأيه", refund_method="cash", return_date="2026-11-09"))
    pl = con.execute("SELECT id FROM purchase_lines WHERE item_id=? ORDER BY id LIMIT 1", (ids["b"],)).fetchone()[0]
    step("مرتجع للمورد: 2 إطار هانكوك بسبب عيب تصنيع", lambda: purchase_returns.post_return(
        con, admin, request_key="pret-000001", supplier_id=sid, lines=[purchase_returns.ReturnLine(pl, 2)],
        reason="عيب تصنيع", return_date="2026-11-20"))
    from morv.infra import cash_closing, customer_deposits
    step("عربون من العميل 1,000 جنيه", lambda: customer_deposits.post_document(
        con, admin, request_key="dep-0000001", customer_id=cid, kind="deposit", amount=100_000, method="cash",
        doc_date="2026-11-21", notes=None))
    from morv.infra import bank_reconciliation, installments, period_lock, profit
    inst_sale = step("بيع بالتقسيط: 2 إطار ميشلان بسعر 4,200 (8,400 جنيه)", lambda: sales.post_sale(
        con, admin, request_key="sale-0000003", customer_id=cid, lines=[SaleLineIn(ids["a"], 2, 420000)],
        payments=[Payment("installment", 840_000)], sale_date="2026-11-22"))
    contract = step("عقد تقسيط: مقدم 1,000 جنيه نقدًا و6 أشهر بفائدة 15%", lambda: installments.post_contract(
        con, admin, request_key="inst-000001", sale_id=inst_sale.id, down=100_000, rate_bp=1500, months=6,
        first_due="2026-12-22", national_id="29001011201234", down_method="cash", contract_date="2026-11-22"))
    step("تحويل 10,000 جنيه من الصندوق إلى بنك التحويلات", lambda: treasury.post_movement(
        con, admin, request_key="trf-0000001", kind="transfer", amount=1_000_000, memo="إيداع بنكي",
        money_account="1110", other_account="1210", movement_date="2026-11-23"))
    step("مطابقة البنك: الكشف 9,950 والبرنامج 10,000 وتسجيل الفرق رسومًا بنكية", lambda: bank_reconciliation.reconcile_fee(
        con, admin, request_key="bank-000001", account="1210", statement_date="2026-11-30", statement_balance=995_000,
        expected_program=bank_reconciliation.program_balance(con, "1210", "2026-11-30"), reference="كشف نوفمبر"))
    book = cash_closing.book_snapshot(con, "1110")
    step("إقفال الصندوق: الدفتر %s والمعدود أقل بمبلغ 100 جنيه" % (book,), lambda: cash_closing.close_day(
        con, admin, request_key="close-000001", closing_date="2026-11-30", counted=book[1] - 10_000,
        expected_book=book[1], memo="عجز بسيط عند العد"))
    step("تسوية جرد: عجز إطار واحد هانكوك", lambda: stock_adjustments.post_adjustment(
        con, admin, request_key="adj-0000001", adjust_date="2026-11-30", reason="عجز جرد",
        lines=[stock_adjustments.AdjustLine(ids["b"], "loss", 1)]))
    from morv.infra import interest_recognition
    step("الاعتراف بفائدة شهر نوفمبر من عقد التقسيط", lambda: interest_recognition.recognise_month(
        con, admin, contract_id=contract.id, period="2026-11", entry_date="2026-11-30"))
    STEPS.append({"step": "period_blockers", "entries": [], "value": str(period_lock.blockers(con, "2026-11-30"))})
    STEPS.append({"step": "period_warnings", "entries": [], "value": str(period_lock.warnings(con, "2026-11-30"))})
    step("قفل الفترة المالية حتى 30 نوفمبر 2026", lambda: period_lock.lock_period(
        con, admin, request_key="lock-0000001", through_date="2026-11-30", memo="إقفال نوفمبر"))
    step("اعتماد حصص الشركاء: الشريك أحمد 100%", lambda: profit.set_shares(
        con, admin, request_key="shr-0000001", effective_from="2026-11-01", shares=[(pid, 10000)], memo="حصة وحيدة"))
    pv = profit.preview(con, "2026-11-30")
    STEPS.append({"step": "profit_preview", "entries": [], "value": str(pv)})
    step("توزيع الأرباح عن نوفمبر: كامل الحد المسموح", lambda: profit.distribute(
        con, admin, request_key="dist-000001", through_date="2026-11-30", amount=pv.max_amount, memo="توزيع نوفمبر"))
    return admin, ids, sid, cid, inv, cash_sale, credit_sale, contract, pid


if __name__ == "__main__":
    with tempfile.TemporaryDirectory() as d, contextlib.closing(open_main_db(Path(d) / "m.db")) as con:
        run(con)
        print(json.dumps(STEPS, ensure_ascii=False, indent=1))
