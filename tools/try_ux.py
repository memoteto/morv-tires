"""Run the real Morv Tires shell on a fresh isolated fake database, outside the shipped app."""
import os
import sys
import tempfile
from datetime import date, timedelta
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

BATTERY_BARCODE = "87654321"
TIRE_BARCODE = "12345678"
SERVICE_BARCODE = "11223344"


def prepare(data_dir: Path, *, activity: bool = False) -> None:
    """Reject existing contents before opening or migrating a database."""
    data_dir = Path(data_dir)
    if data_dir.is_symlink() or not data_dir.is_dir() or any(data_dir.iterdir()):
        raise SystemExit("The trial requires a new, empty directory")
    os.environ["MORV_DATA_DIR"] = str(data_dir.resolve())
    from morv.core.text import norm_ar
    from morv.infra import opening_balances, purchasing, settings, setup, users
    from morv.infra.db.bootstrap import open_main_db
    from morv.infra.opening_balances import OpeningLine
    from morv.infra.purchasing import PurchaseLine

    today = date.today()
    start = (today - timedelta(days=7)).isoformat()
    con = open_main_db(data_dir / "morv_tires.db")
    try:
        admin = users.create_user(con, None, "admin", "المدير التجريبي", "Admin12345", "manager")
        settings.put(con, setup.COMPLETE_KEY, "1")
        settings.put(con, "shop.name", "مورف — تجربة ببيانات وهمية")
        opening_balances.post_opening(con, admin, request_key="try-opening-01", opening_date=start,
                                      lines=[OpeningLine("account", 350000, account="1110"),
                                             OpeningLine("retained", 350000)])
        supplier = con.execute("INSERT INTO suppliers (name, name_norm, mobile) VALUES "
                               "('مورد وهمي','مورد وهمي','01000000001') RETURNING id").fetchone()[0]
        ids = {}
        for kind, code, name, qty, barcode in (
                ("battery", "BT-TRY", "بطارية تجريبية 70 أمبير", 2, BATTERY_BARCODE),
                ("tire", "TR-TRY", "إطار تجريبي 205/60R16", 4, TIRE_BARCODE)):
            item = con.execute(
                "INSERT INTO items (kind, code, name, name_norm, barcode, price_retail, price_wholesale, price_super) "
                "VALUES (?,?,?,?,?,200000,190000,180000) RETURNING id",
                (kind, code, name, norm_ar(name), barcode)).fetchone()[0]
            ids[kind] = item
            purchasing.post_invoice(con, admin, request_key=f"try-buy-{code}", supplier_id=supplier,
                                    supplier_invoice_no=f"TRY-{code}", invoice_date=start,
                                    lines=[PurchaseLine(item, qty, 120000, "2424" if kind == "tire" else None)])
        if activity:
            _activity(con, admin, ids, today)
    finally:
        con.close()


def _activity(con, admin, ids, today):
    from morv.core.sales_rules import Payment
    from morv.core.text import norm_ar
    from morv.infra import customer_deposits, customer_receipts, installments, sale_returns, sales
    from morv.infra.sale_returns import ReturnLineIn
    from morv.infra.sales import SaleLineIn

    yesterday = (today - timedelta(days=1)).isoformat()
    day = today.isoformat()
    name = "عميل تجريبي آجل وتقسيط"
    cid = con.execute("INSERT INTO customers(name,name_norm,mobile,credit_limit) VALUES (?,?,?,1000000) RETURNING id",
                      (name, norm_ar(name), "01000000011")).fetchone()[0]
    service = con.execute(
        "INSERT INTO items(kind,code,name,name_norm,barcode,price_retail,price_wholesale,price_super) "
        "VALUES('service','SV-TRY','خدمة تجريبية','خدمه تجريبيه',?,50000,50000,50000) RETURNING id",
        (SERVICE_BARCODE,)).fetchone()[0]
    tire = sales.post_sale(con, admin, request_key="try-tire-sale", customer_id=cid, sale_date=yesterday,
                           lines=[SaleLineIn(ids["tire"], 2, 200000)],
                           payments=[Payment("cash", 400000, 400000)])
    line = con.execute("SELECT id FROM sale_lines WHERE sale_id=?", (tire.id,)).fetchone()[0]
    sale_returns.post_return(con, admin, request_key="try-return-01", sale_id=tire.id,
                             lines=[ReturnLineIn(line, 1, "sound")], reason="مرتجع تجريبي",
                             refund_method="cash", return_date=day)
    sales.post_sale(con, admin, request_key="try-card-sale", customer_id=cid, sale_date=day,
                    lines=[SaleLineIn(service, 2, 50000)], payments=[Payment("card", 100000)])
    sales.post_sale(con, admin, request_key="try-credit-sale", customer_id=cid, sale_date=day,
                    lines=[SaleLineIn(service, 4, 50000)], payments=[Payment("credit", 200000)])
    customer_receipts.post_receipt(con, admin, request_key="try-receipt-01", customer_id=cid,
                                   amount=50000, method="transfer", receipt_date=day)
    customer_deposits.post_document(con, admin, request_key="try-deposit-01", customer_id=cid,
                                    kind="deposit", amount=30000, method="wallet", doc_date=day)
    financed = sales.post_sale(con, admin, request_key="try-installment-sale", customer_id=cid, sale_date=yesterday,
                               lines=[SaleLineIn(service, 4, 50000)], payments=[Payment("installment", 200000)])
    installments.post_contract(con, admin, request_key="try-contract-01", sale_id=financed.id,
                               down=40000, down_method="cash", rate_bp=0, months=4, first_due=day,
                               national_id="29001011201234", contract_date=yesterday)


def main() -> int:
    if len(sys.argv) != 1:
        raise SystemExit("Run without arguments; this development tool never accepts a data path")
    previous = os.environ.get("MORV_DATA_DIR")
    try:
        with tempfile.TemporaryDirectory(prefix="morv-ux05-") as tmp:
            path = Path(tmp)
            prepare(path, activity=True)
            from PySide6.QtCore import QLocale
            from PySide6.QtGui import QIcon
            from PySide6.QtWidgets import QApplication
            from morv.infra import users
            from morv.infra.db.bootstrap import open_main_db
            from morv.ui import theme
            from morv.ui.session import Session
            from morv.ui.shell import MainWindow
            from morv.ui.widgets import dispose

            QLocale.setDefault(QLocale("en_US"))
            app = QApplication([sys.argv[0]])
            app.setWindowIcon(QIcon(str(theme.ASSETS_DIR / "app_icon.ico")))
            theme.load_bundled_fonts()
            theme.apply(app)
            con = open_main_db(path / "morv_tires.db")
            win = None
            try:
                admin = users.list_users(con)[0]
                win = MainWindow(Session(con, admin, on_logout=app.quit), app)
                win.setWindowTitle("Morv Tires — تجربة معزولة ببيانات وهمية")
                print(f"Fake data only: {path}. Removed on normal exit. Do not send or print documents.", flush=True)
                win.showMaximized()
                return app.exec()
            finally:
                if win is not None:
                    win.health_timer.stop()
                    win.alert_feed.timer.stop()
                    dispose(win, app)
                con.close()
    finally:
        if previous is None:
            os.environ.pop("MORV_DATA_DIR", None)
        else:
            os.environ["MORV_DATA_DIR"] = previous


if __name__ == "__main__":
    sys.exit(main())
