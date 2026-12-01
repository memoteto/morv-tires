"""Standalone UI demo: fresh temporary fake data, automatic session, never a shop database."""
import os
import secrets
import sys
import tempfile
from datetime import date, timedelta
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))


def create_demo(folder):
    """Only accept a new empty directory; all settings, keys and data stay inside it."""
    from morv.core.sales_rules import Payment
    from morv.infra import installments, purchasing, sales, treasury, users
    from morv.infra.db.bootstrap import open_main_db
    from morv.infra.purchasing import PurchaseLine
    from morv.infra.sales import SaleLineIn
    from morv.ui.session import Session
    from tools.seed_fake import seed

    folder = Path(folder)
    if any(folder.iterdir()):
        raise ValueError('نسخة العرض تتطلب مجلدًا تجريبيًا جديدًا وفارغًا')
    os.environ['MORV_DATA_DIR'] = str(folder)
    con = open_main_db(folder / 'demo-only.db')
    try:
        admin = users.create_user(con, None, 'demo', 'مدير تجريبي',
                                  'Aa1!' + secrets.token_urlsafe(24), 'manager')
        seed(con, admin, n_customers=4, n_items=12, n_suppliers=2)
        cust = con.execute('SELECT id FROM customers ORDER BY id LIMIT 1').fetchone()[0]
        sup = con.execute('SELECT id FROM suppliers ORDER BY id LIMIT 1').fetchone()[0]
        tire = con.execute("SELECT id FROM items WHERE kind='tire' ORDER BY id LIMIT 1").fetchone()[0]
        service = con.execute("SELECT id FROM items WHERE kind='service' ORDER BY id LIMIT 1").fetchone()[0]
        con.execute('UPDATE customers SET credit_days=20, credit_limit=5000000 WHERE id=?', (cust,))
        con.execute('UPDATE suppliers SET payment_days=20 WHERE id=?', (sup,))
        con.execute('UPDATE items SET min_qty=20 WHERE id=?', (tire,))
        today = date.today()
        old = (today - timedelta(days=70)).isoformat()
        purchasing.post_invoice(con, admin, request_key='demo-purchase-0001', supplier_id=sup,
                                supplier_invoice_no='DEMO-ONLY-1', invoice_date=old,
                                lines=[PurchaseLine(tire, 12, 100000, f'01{(today.year - 4) % 100:02d}')])
        for i, (day, method) in enumerate(((old, 'cash'), (old, 'credit'),
                                          ((today - timedelta(days=62)).isoformat(), 'installment'),
                                          ((today - timedelta(days=45)).isoformat(), 'installment'))):
            sale = sales.post_sale(con, admin, request_key=f'demo-sale-{i:04d}', customer_id=cust,
                                   lines=[SaleLineIn(service, 1, 1200000)],
                                   payments=[Payment(method, 1200000, 1200000 if method == 'cash' else None)],
                                   sale_date=day)
            if method == 'installment':
                due = today - timedelta(days=15) if i == 2 else today
                installments.post_contract(con, admin, request_key=f'demo-contract-{i:04d}',
                                           sale_id=sale.id, down=200000, rate_bp=1500, months=6,
                                           first_due=due.isoformat(), national_id='29001011201234',
                                           down_method='cash', contract_date=day)
        treasury.post_movement(con, admin, request_key='demo-safe-transfer', kind='transfer',
                               amount=100000, memo='بيانات تجريبية فقط', money_account='1110',
                               other_account='1130', movement_date=old, confirmed=True)
        return Session(con, admin)
    except BaseException:
        con.close()
        raise


def document_examples(session, folder):
    """Create real reversible demo documents and a separate pristine opening-balances database."""
    from morv.infra import customer_deposits, customer_receipts, purchase_returns, stock_adjustments, users
    from morv.infra.db.bootstrap import open_main_db
    from morv.infra.purchase_returns import ReturnLine
    from morv.infra.stock_adjustments import AdjustLine
    from morv.ui.session import Session
    from tools.seed_fake import seed

    con, user = session.con, session.user
    cid = con.execute("SELECT id FROM customers ORDER BY id LIMIT 1").fetchone()[0]
    iid = con.execute("SELECT item_id FROM purchase_lines ORDER BY id LIMIT 1").fetchone()[0]
    for index in range(2):
        document = stock_adjustments.post_adjustment(con, user, request_key=f"demo-adjustment-{index:04d}",
            adjust_date=None, reason="جرد تجريبي — لا يخص بيانات المحل", lines=[AdjustLine(iid, "loss", 1)])
        if index:
            stock_adjustments.reverse_adjustment(con, user, request_key="demo-adjustment-reverse",
                                                adjustment_id=document.id, reason="تصحيح تجريبي")
    customer_receipts.post_receipt(con, user, request_key="demo-receipt-0001", customer_id=cid,
                                  amount=10000, method="cash", notes="سند قبض تجريبي")
    deposit = customer_deposits.post_document(con, user, request_key="demo-deposit-0001", customer_id=cid,
                                             kind="deposit", amount=5000, method="cash")
    customer_deposits.reverse_document(con, user, request_key="demo-deposit-reverse", document_id=deposit.id,
                                      reason="إلغاء عربون تجريبي")
    line_id, supplier_id = con.execute("SELECT pl.id, p.supplier_id FROM purchase_lines pl "
                                      "JOIN purchase_invoices p ON p.id=pl.invoice_id ORDER BY pl.id LIMIT 1").fetchone()
    lines = [ReturnLine(line_id, 1)]
    quote = purchase_returns.preview_return(con, supplier_id, lines, date.today().isoformat())
    purchase_returns.post_return(con, user, request_key="demo-supplier-return", supplier_id=supplier_id,
                                 lines=lines, reason="مرتجع تجريبي", settlement_amount=quote.default_settlement)
    opening = open_main_db(Path(folder) / "opening-only.db")
    try:
        manager = users.create_user(opening, None, "openingdemo", "مدير تجريبي", "Aa1!" + secrets.token_urlsafe(24), "manager")
        seed(opening, manager, n_customers=8, n_items=12, n_suppliers=2)
        return Session(opening, manager)
    except BaseException:
        opening.close()
        raise


def document_gallery(parent, session, opening_session):
    """Open the real shared dialogs without modifying the application's production entry point."""
    from morv.ui.deposit_dialogs import CustomerDocumentsDialog
    from morv.ui.modal import Modal
    from morv.ui.opening_dialogs import OpeningBalancesDialog
    from morv.ui.purchase_return_dialogs import SupplierReturnsDialog
    from morv.ui.stock_adjustment_dialogs import AdjustmentsHistoryDialog, StockAdjustmentDialog
    from morv.ui.widgets import icon_button, muted

    cid, name = session.con.execute("SELECT id, name FROM customers ORDER BY id LIMIT 1").fetchone()
    menu = Modal("تجربة النوافذ — بيانات وهمية معزولة", parent)
    menu.release_on_close = True
    menu.body.addWidget(muted("كل البيانات مؤقتة وتُحذف عند الخروج. الأرصدة الافتتاحية لها قاعدة تجريبية مستقلة."))
    for title, factory in (
            ("تسوية الجرد", lambda: StockAdjustmentDialog(session, parent=menu)),
            ("الأرصدة الافتتاحية", lambda: OpeningBalancesDialog(opening_session, menu)),
            ("سجل تسويات الجرد", lambda: AdjustmentsHistoryDialog(session, menu)),
            ("مستندات العميل", lambda: CustomerDocumentsDialog(session, cid, name, menu)),
            ("مرتجعات الموردين", lambda: SupplierReturnsDialog(session, parent=menu))):
        button = icon_button(title, "fa6-chevron-left")
        button.clicked.connect(lambda _checked=False, make=factory: make().exec())
        menu.body.addWidget(button)
    menu.add_close_footer()
    menu.exec()


def main():
    from PySide6.QtCore import QTimer
    from PySide6.QtWidgets import QApplication

    from morv.infra import business_alerts, ledger
    from morv.ui import theme
    from morv.ui.shell import MainWindow
    from morv.ui.widgets import dispose

    app = QApplication(sys.argv)
    theme.load_bundled_fonts()
    with tempfile.TemporaryDirectory(prefix='morv-demo-only-') as folder:
        session = create_demo(folder)
        win = None
        opening_session = None
        try:
            if "--documents" in sys.argv:
                opening_session = document_examples(session, folder)
            if "--defective" in sys.argv:
                from tools.defective_demo import seed_defective
                seed_defective(session.con, session.user)
            win = MainWindow(session, app)
            win.setWindowTitle('Morv Tires — نسخة تجريبية ببيانات وهمية')
            win.show()
            if "--defective" in sys.argv:
                win.go_key("inventory")
                win.stack.currentWidget().tabs.setCurrentIndex(3)
            if "--documents" in sys.argv and "--selfcheck" not in sys.argv:
                QTimer.singleShot(0, lambda: document_gallery(win, session, opening_session))
            if '--selfcheck' in sys.argv:
                alerts = business_alerts.active(session.con, session.user)
                if ((opening_session is None and '--defective' not in sys.argv and len({a.kind for a in alerts}) != 11) or
                        ledger.unbalanced_entries(session.con)):
                    raise RuntimeError('بيانات الإشعارات التجريبية غير مكتملة')
                if opening_session is not None:
                    from morv.ui import document_table, opening_dialogs, stock_adjustment_dialogs
                    if not (issubclass(opening_dialogs.OpeningBalancesDialog, document_table.DocumentDraftDialog)
                            and issubclass(stock_adjustment_dialogs.StockAdjustmentDialog, document_table.DocumentDraftDialog)):
                        raise RuntimeError("document demo imported an unexpected UI implementation")
                    print("ok: shared document workspaces; two isolated temporary databases; " +
                          document_table.__file__, flush=True)
                elif '--defective' in sys.argv:
                    from morv.infra import defective_view
                    if not defective_view.totals(session.con)['qty']:
                        raise RuntimeError('بيانات المخزون المعيب التجريبية غير مكتملة')
                    print('ok: defective stock demo data; isolated temporary database', flush=True)
                else:
                    print('ok: 11 non-tax notification types; isolated temporary database', flush=True)
                QTimer.singleShot(0, app.quit)
            return app.exec()
        finally:
            if win is not None:
                win.alert_feed.timer.stop()
                win.health_timer.stop()
                dispose(win, app)
            if opening_session is not None:
                opening_session.con.close()
            session.con.close()


if __name__ == '__main__':
    sys.exit(main())
