"""Standalone W7 demo: fresh temporary fake data, automatic session, never a shop database."""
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
        try:
            win = MainWindow(session, app)
            win.setWindowTitle('Morv Tires — نسخة تجريبية ببيانات وهمية')
            win.show()
            if '--selfcheck' in sys.argv:
                alerts = business_alerts.active(session.con, session.user)
                if len({a.kind for a in alerts}) != 11 or ledger.unbalanced_entries(session.con):
                    raise RuntimeError('بيانات الإشعارات التجريبية غير مكتملة')
                print('ok: 11 non-tax notification types; isolated temporary database', flush=True)
                QTimer.singleShot(0, app.quit)
            return app.exec()
        finally:
            if win is not None:
                win.alert_feed.timer.stop()
                win.health_timer.stop()
                dispose(win, app)
            session.con.close()


if __name__ == '__main__':
    sys.exit(main())
