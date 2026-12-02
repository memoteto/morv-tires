"""Generate only synthetic review data using the real Morv posting engines."""
import os
import shutil
import sys
import tempfile
from dataclasses import replace
from datetime import date, timedelta
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

DEMO_USER = "review"
DEMO_PASSWORD = "Review12345"
DEMO_BACKUP_PASSWORD = "ReviewBackup12345"
MARKER = "morv.accounting.review.v1"


def seed_review(con):
    from morv.core import security
    from morv.core.money import fmt
    from morv.core.sales_rules import Payment
    from morv.infra import (cash_closing, customer_deposits, customer_receipts, customers,
                            income_statement, installment_view, installments, inventory, ledger,
                            opening_balances, period_lock, profit, purchase_returns, purchasing,
                            reports, sale_returns, sales, settings, setup, shop, stock_adjustments,
                            suppliers, tax_settings, treasury)
    from morv.infra.opening_balances import OpeningLine
    from morv.infra.purchase_payment import post_invoice_with_payment
    from morv.infra.purchasing import PurchaseLine, PurchaseRequest
    from morv.infra.sale_returns import ReturnLineIn
    from morv.infra.stock_adjustments import AdjustLine
    from tools.defective_demo import seed_defective
    from tools.seed_fake import seed

    if setup.is_complete(con) or con.execute("SELECT count(*) FROM users").fetchone()[0]:
        raise RuntimeError("Review generation requires a new database")
    today = date.today()
    def day(days):
        return (today + timedelta(days=days)).isoformat()

    admin = setup.run_first_setup(
        con, shop_name="Morv Tires — محل وهمي للمراجعة", shop_phone="01000000000",
        shop_address="بيانات تدريبية فقط — لا تخص أي محل حقيقي",
        admin_username=DEMO_USER, admin_name="المحاسب التجريبي", admin_password=DEMO_PASSWORD,
        backup_password=DEMO_BACKUP_PASSWORD, recovery_key=security.new_recovery_key())
    seed(con, admin, n_customers=50, n_items=50, n_suppliers=10)
    cids = [r[0] for r in con.execute("SELECT id FROM customers ORDER BY id")]
    sids = [r[0] for r in con.execute("SELECT id FROM suppliers ORDER BY id")]
    for cid in cids:
        customers.update(con, admin, replace(customers.get(con, cid), credit_limit=10_000_000, credit_days=30))
    for sid in sids:
        suppliers.update(con, admin, replace(suppliers.get(con, sid), payment_days=30))
    stock = con.execute("SELECT id,kind,price_retail FROM items WHERE kind<>'service' ORDER BY id").fetchall()
    services = con.execute("SELECT id,price_retail FROM items WHERE kind='service' ORDER BY id").fetchall()
    partners = [treasury.add_partner(con, admin, f"شريك تجريبي {n+1}") for n in range(4)]
    shares = (4000, 3000, 2000, 1000)
    opening = [OpeningLine("account", 100_000_000, account="1210"),
               OpeningLine("customer", 100_000, customer_id=cids[0]),
               OpeningLine("supplier", 100_000, supplier_id=sids[0])]
    opening += [OpeningLine("partner_capital", bp * 10_000, partner_id=p.id)
                for p, bp in zip(partners, shares, strict=True)]
    opening_balances.post_opening(con, admin, request_key="review-opening-01",
                                  opening_date=day(-90), lines=opening, note="رصيد افتتاحي وهمي")
    profit.set_shares(con, admin, request_key="review-shares-01", effective_from=day(-90),
                      shares=[(p.id, bp) for p, bp in zip(partners, shares, strict=True)],
                      memo="اتفاق افتراضي للشركاء")
    seq = 0

    def key(label):
        nonlocal seq
        seq += 1
        return f"review-{label}-{seq:04d}"

    def movement(kind, amount, offset, money="1210", **kw):
        return treasury.post_movement(con, admin, request_key=key(kind), kind=kind, amount=amount,
                                      money_account=money, movement_date=day(offset),
                                      memo=f"حركة مراجعة تجريبية {seq}", **kw)

    def sale(lines, method, cid, offset, *, vat=None, discount=0):
        quote = sales.compute_sale_totals(con, lines, discount, prices_tax_inclusive=vat)
        amount = quote.total
        if method == "mixed":
            part = amount // 2
            pays = [Payment("cash", part, received=part), Payment("card", amount-part)]
        else:
            pays = [Payment(method, amount, received=amount if method == "cash" else None)]
        return sales.post_sale(con, admin, request_key=key("sale"), customer_id=cid, lines=lines,
                               payments=pays, sale_date=day(offset), prices_tax_inclusive=vat,
                               invoice_discount=discount, expected_totals=quote, notes="عملية تجريبية")

    def check(condition, message):
        if not condition:
            raise RuntimeError(message)

    # A deliberately simple first period, independently checkable: no stock or cash-till movements.
    service, price = services[0]
    initial = sale([sales.SaleLineIn(service, 20, price)], "transfer", cids[1], -85)
    movement("expense", 10_000, -82, other_account="5210")
    expected_profit = 20 * price - 10_000
    check(initial.total == 20 * price, "Unexpected early-period sale total")
    check(ledger.account_balance(con, "1210") == 100_000_000 + expected_profit, "Opening/bank tie failed")
    check(income_statement.build(con, day(-90), day(-75)).net_result == expected_profit,
          "Independently computed first-period profit did not match")
    period_lock.lock_period(con, admin, request_key=key("lock"), through_date=day(-75),
                            memo="إقفال فترة مراجعة تجريبية")
    p = profit.preview(con, day(-75))
    check(p.max_amount > 0, "No distributable profit in controlled scenario")
    profit.distribute(con, admin, request_key=key("profit"), through_date=day(-75),
                      amount=p.max_amount // 2, memo="توزيع نصف الربح المتاح للمراجعة")
    movement("transfer", 10_000_000, -74, other_account="1110")
    movement("partner_deposit", 100_000, -72, partner_id=partners[0].id)
    movement("partner_withdrawal", 50_000, -2, money="1110", partner_id=partners[0].id)

    # Purchasing: two genuine receipt layers; all stock items have inventory.
    year = (today.year - 2) % 100
    dot1, dot2 = f"01{year:02d}", f"02{year:02d}"
    initial_invoices = []
    for i, sid in enumerate(sids):
        lines = [PurchaseLine(iid, 12, price * 3 // 5, dot1 if kind == "tire" else None)
                 for iid, kind, price in stock[i::len(sids)]]
        invoice = purchasing.post_invoice(
            con, admin, request_key=key("buy"), supplier_id=sid, supplier_invoice_no=f"DEMO-A-{i+1}",
            invoice_date=day(-70), lines=lines)
        initial_invoices.append(invoice)
        if i < 4:
            movement("supplier_payment", invoice.total // 4, -66+i, supplier_id=sid)
    for i, (iid, kind, price) in enumerate(stock[:10]):
        req = PurchaseRequest(key("replenish"), sids[i], f"DEMO-B-{i+1}", day(-35),
                              [PurchaseLine(iid, 12, price * 7 // 10, dot2 if kind == "tire" else None)])
        unit_cost = price * 7 // 10
        paid = unit_cost if i < 3 else (12 * unit_cost if i == 3 else 0)
        post_invoice_with_payment(con, admin, req, paid=paid,
                                  money_account="1210" if paid else None)

    # 60 invoices, spread across the period, with cash/credit/card/bank/wallet/mixed payments.
    methods = ("cash", "credit", "card", "transfer", "wallet", "mixed")
    for i in range(60):
        iid, _, price = stock[1 + i % (len(stock)-1)]
        method = methods[i % len(methods)]
        offset = -64 + (i * 56 // 59)
        doc = sale([sales.SaleLineIn(iid, 1, price)], method, cids[i % len(cids)],
                   offset, discount=price // 20 if i % 7 == 0 else 0)
        if method == "credit" and i % 3 == 1:
            customer_receipts.post_receipt(con, admin, request_key=key("receipt"),
                                           customer_id=cids[i % len(cids)], amount=doc.total // 3,
                                           method="cash", receipt_date=day(offset+1),
                                           notes="تحصيل جزئي تجريبي")
    first_id, _, first_price = stock[0]
    fifo = sale([sales.SaleLineIn(first_id, 14, first_price)], "cash", cids[2], -20)
    issue = con.execute("SELECT cost_total FROM stock_issues WHERE source_type='sale' AND source_id=?",
                        (fifo.id,)).fetchone()
    expected_fifo = 12 * (first_price * 3 // 5) + 2 * (first_price * 7 // 10)
    check(issue is not None and issue[0] == expected_fifo, "FIFO two-layer example did not match")
    line_id = con.execute("SELECT id FROM sale_lines WHERE sale_id=?", (fifo.id,)).fetchone()[0]
    sale_returns.post_return(con, admin, request_key=key("sale-return"), sale_id=fifo.id,
                             lines=[ReturnLineIn(line_id, 1)], reason="مرتجع سليم تجريبي",
                             refund_method="cash", return_date=day(-15))
    inv = initial_invoices[-1]
    purchase_line = con.execute("SELECT id FROM purchase_lines WHERE invoice_id=? ORDER BY id LIMIT 1",
                                (inv.id,)).fetchone()[0]
    purchase_returns.post_return(con, admin, request_key=key("supplier-return"), supplier_id=sids[-1],
                                 lines=[purchase_returns.ReturnLine(purchase_line, 1)],
                                 reason="مرتجع مورد تجريبي", return_date=day(-14))
    adjusted = stock_adjustments.post_adjustment(
        con, admin, request_key=key("adjust"), adjust_date=day(-13), reason="عجز جرد تجريبي",
        lines=[AdjustLine(first_id, "loss", 1)])
    stock_adjustments.reverse_adjustment(con, admin, request_key=key("adjust-reverse"),
                                         adjustment_id=adjusted.id, reason="تصحيح العجز التجريبي")
    stock_adjustments.post_adjustment(con, admin, request_key=key("adjust"), adjust_date=day(-12),
                                      reason="عجز جرد تجريبي آخر", lines=[AdjustLine(stock[1][0], "loss", 1)])

    # Credit/deposit lifecycle: the credit opening balance guarantees a live receivable.
    customer_deposits.post_document(con, admin, request_key=key("deposit"), customer_id=cids[0],
                                    kind="deposit", amount=50_000, method="cash", doc_date=day(-10))
    customer_deposits.post_document(con, admin, request_key=key("apply"), customer_id=cids[0],
                                    kind="apply", amount=20_000, doc_date=day(-9))
    for i, expense in enumerate(("5210", "5220", "5230", "5240", "5250", "5260")):
        movement("expense", 40_000 + i * 5_000, -10+i, money="1110", other_account=expense)

    # Live overdue, due-today, upcoming and fully paid installment contracts.
    for i, (offset, due) in enumerate(((-55, -25), (-30, 0), (-23, 7), (-15, 15))):
        iid, _, price = stock[2+i]
        invoice = sale([sales.SaleLineIn(iid, 2, price)], "installment", cids[10+i], offset)
        c = installments.post_contract(
            con, admin, request_key=key("contract"), sale_id=invoice.id, down=invoice.total // 5,
            rate_bp=1500, months=6, first_due=day(due), national_id="29001011201234",
            down_method="cash", contract_date=day(offset), notes="عقد وهمي للمراجعة")
        rows = installments.remaining_rows(con, c.id)
        if i == 0 or i == 3:
            amount = rows[0][4] // 2 if i == 0 else sum(row[4] for row in rows)
            installments.collect_payment(con, admin, request_key=key("collect"),
                                         contract_id=c.id, amount=amount, method="cash",
                                         payment_date=day(-1))
    # Existing tested synthetic defective-stock scenarios: impairment, repair and reversal.
    seed_defective(con, admin)

    # Explicitly fictional VAT rates and dates; ordinary historic documents remain unchanged.
    shop.save_identity(con, admin, replace(shop.load(con), tax_registered=True))
    tax_settings.save(con, admin, replace(tax_settings.load(con), enabled=True, installment_enabled=True,
                      reference_rate_bp=2725, reference_date=day(-7)), "نسب ضريبية وهمية للمراجعة")
    registered = replace(suppliers.get(con, sids[0]), vat_status="registered")
    suppliers.update(con, admin, registered)
    req = PurchaseRequest(key("vat-buy"), sids[0], "DEMO-VAT-001", day(-6),
                          [PurchaseLine(first_id, 10, 100_000, dot2,
                                        input_tax_rate=1400, input_tax_deductible=True)])
    tax_purchase = post_invoice_with_payment(con, admin, req, paid=570_000, money_account="1210")
    check(tax_purchase.invoice.total == 1_140_000, "Controlled input VAT calculation differs")
    tax_sale = sale([sales.SaleLineIn(service, 1, 100_000)], "cash", cids[20], -5, vat=False)
    check(tax_sale.total == 114_000, "Controlled output VAT calculation differs")
    tax_contract_sale = sale([sales.SaleLineIn(service, 1, 100_000)], "installment", cids[21], -4, vat=False)
    tc = installments.post_contract(con, admin, request_key=key("tax-contract"), sale_id=tax_contract_sale.id,
                                    down=0, rate_bp=3000, months=12, first_due=day(26),
                                    national_id="29001011201234", contract_date=day(-4),
                                    tax_collection="monthly", notes="ضريبة فوائد تجريبية")
    check(installment_view.get_contract(con, tc.id).interest_tax == 973,
          "Controlled installment interest VAT differs")
    # Close yesterday only, so a reviewer can still post documents today.
    _, book = cash_closing.book_snapshot(con)
    cash_closing.close_day(con, admin, request_key=key("cash-close"), closing_date=day(-1),
                           counted=book, expected_book=book, memo="مطابقة صندوق تجريبية")
    # Verify the complete dataset before it can be packaged.
    check(not ledger.unbalanced_entries(con), "Unbalanced journal entries")
    check(not ledger.incomplete_entries(con) and not ledger.open_entries(con), "Incomplete journal")
    check(not inventory.reconcile(con), "Inventory reconciliation failed")
    check(con.execute("PRAGMA integrity_check").fetchone() == ("ok",), "SQLite integrity failed")
    check(not con.execute("PRAGMA foreign_key_check").fetchall(), "Foreign key failure")
    customers_due = sum(customer_receipts.customer_balance(con, cid) for cid in cids)
    suppliers_due = sum(treasury.supplier_owed(con, sid) for (sid,) in con.execute("SELECT id FROM suppliers"))
    installment_due = sum(installment_view.collection_view(con, cid).remaining_total
                          for (cid,) in con.execute("SELECT id FROM installment_contracts"))
    check(customers_due == ledger.account_balance(con, "1310"), "Customer ledger tie failed")
    check(suppliers_due == -ledger.account_balance(con, "2110"), "Supplier ledger tie failed")
    check(installment_due == ledger.account_balance(con, "1320"), "Installment ledger tie failed")
    debit, credit = reports.trial_balance(con, day(0)).rows[-1][1][-2:]
    check(debit == credit, "Trial balance totals differ")
    st = income_statement.build(con, day(-90), day(0))
    settings.put(con, MARKER, "1")
    counts = {table: con.execute(f"SELECT count(*) FROM {table}").fetchone()[0]
              for table in ("customers", "suppliers", "items", "partners", "purchase_invoices", "sales",
                            "sale_returns", "purchase_returns", "installment_contracts", "journal_entries",
                            "stock_adjustments", "defective_stock", "profit_distributions", "cash_closings")}
    summary = [
        "Morv Tires — مراجعة محاسبية (بيانات وهمية بالكامل)",
        f"الفترة التجريبية: {day(-90)} إلى {day(0)}",
        "جميع القيم بالجنيه المصري. هذه نتائج مرجعية قبل أي تعديل من المحاسب.",
        "",
        f"رأس المال الافتتاحي: {fmt(100_000_000)}",
        f"إيراد الفترة الأولى (مثال مستقل): {fmt(initial.total)}",
        f"صافي ربح الفترة الأولى المقفلة المتوقع حسابيًا: {fmt(expected_profit)}",
        f"تكلفة FIFO المتوقعة لفاتورة {fifo.number}: {fmt(expected_fifo)}",
        f"فاتورة شراء ضريبية {tax_purchase.invoice.number}: 11,400.00، مدفوع 5,700.00",
        f"فاتورة بيع ضريبية {tax_sale.number}: 1,140.00 منها 140.00 ضريبة",
        f"ضريبة فوائد العقد {tc.number}: 9.73 (مرجع افتراضي 27.25%، وليس توصية ضريبية)",
        "",
        "نتائج مستخرجة من الدفاتر (تُراجع مستقلًا):",
        f"ميزان المراجعة: مدين {fmt(debit)} | دائن {fmt(credit)}",
        f"العملاء: {fmt(customers_due)} | الموردون: {fmt(suppliers_due)} | الأقساط: {fmt(installment_due)}",
        f"صافي الإيرادات: {fmt(st.revenue_total)} | تكلفة المبيعات: {fmt(st.cost_total)}",
        f"صافي الربح/الخسارة: {fmt(st.net_result)}",
        "",
        "عدد السجلات:",
        *(f"{table}: {count}" for table, count in counts.items()),
        "",
        "تحقق البرنامج المولد: توازن القيود، سلامة SQLite، تسوية المخزون ومطابقة أرصدة الأطراف.",
        "لا يمثل ذلك اعتمادًا محاسبيًا مستقلًا أو اعتمادًا قانونيًا أو ضريبيًا.",
    ]
    return admin, "\n".join(summary) + "\n"


def main():
    from morv.infra import backup, vault
    from morv.infra.db.bootstrap import open_main_db

    output = Path(sys.argv[1]).resolve()
    output.mkdir(parents=True, exist_ok=True)
    target = output / ("ReviewSeed" + vault.EXT)
    if target.exists():
        raise RuntimeError("Refusing to overwrite an existing review seed")
    previous = os.environ.get("MORV_DATA_DIR")
    try:
        with tempfile.TemporaryDirectory(prefix="morv-review-build-") as directory:
            os.environ["MORV_DATA_DIR"] = directory
            con = open_main_db()
            try:
                admin, summary = seed_review(con)
                result = backup.create_backup(con, username=admin.username)
                if result.path.suffix != vault.EXT:
                    raise RuntimeError("The review backup must be encrypted")
                tested = backup.restore_test(con, result.path, result.sha256, secret=DEMO_BACKUP_PASSWORD,
                                             username=admin.username)
                if not tested.ok:
                    raise RuntimeError("Review backup failed the restore test")
                shutil.copy2(result.path, target)
                (output / "نتائج-المراجعة.txt").write_text(summary, encoding="utf-8-sig")
                print(summary)
            finally:
                con.close()
    finally:
        if previous is None:
            os.environ.pop("MORV_DATA_DIR", None)
        else:
            os.environ["MORV_DATA_DIR"] = previous


if __name__ == "__main__":
    main()
