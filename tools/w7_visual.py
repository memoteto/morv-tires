"""Render the real notification feed in both themes on the approved logical screens."""
import json
import os
import subprocess
import sys
import tempfile
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from tools.ui_audit import _screen_config, _settle  # noqa: E402


EXPECTED_ALERTS = frozenset({
    "late", "due_today", "old_dot", "safe_count", "backup", "cash_close",
    "period_lock", "interest", "low_stock", "supplier_due", "credit_due",
    "pending_contract", "bank_review", "suspended_review",
})


def seed_review_cases(session):
    """Exercise new alerts using only the freshly created temporary audit database."""
    from datetime import date, timedelta

    from morv.core.sales_rules import Payment
    from morv.infra import bank_reconciliation, ledger, sales, treasury
    from morv.infra.db.connection import transaction
    from morv.infra.sales import SaleLineIn

    con, user = session.con, session.user
    old = (date.today() - timedelta(days=70)).isoformat()
    service = con.execute("SELECT id FROM items WHERE kind='service' ORDER BY id LIMIT 1").fetchone()[0]
    customers = con.execute("SELECT id FROM customers ORDER BY id LIMIT 3").fetchall()[1:]
    for i, (customer,) in enumerate(customers):
        con.execute("UPDATE customers SET credit_limit=5000000 WHERE id=?", (customer,))
        sales.post_sale(con, user, request_key=f"visual-pending-{i:04d}", customer_id=customer,
                        lines=[SaleLineIn(service, 1, 1200000)],
                        payments=[Payment("installment", 1200000)], sale_date=old)
    treasury.post_movement(con, user, request_key="visual-bank-transfer", kind="transfer",
                           amount=100000, memo="بيانات اختبار المطابقة", money_account="1110",
                           other_account="1210", movement_date=old, confirmed=True)
    book = bank_reconciliation.program_balance(con, "1210", old)
    bank_reconciliation.reconcile(con, user, request_key="visual-bank-review", account="1210",
                                  statement_date=old, expected_program=book,
                                  statement_balance=book - 5000, memo="فرق اختبار فقط")
    # Deliberately reproduce the balanced but undocumented shortage fixture used by
    # test_suspended_balances, solely in this disposable test database.
    with transaction(con):
        ledger.post_entry(con, user, old, "test", 9001, "فرق دفتر تجريبي",
                          [("5291", 200, 0), ("1110", 0, 200)])
    if ledger.unbalanced_entries(con):
        raise RuntimeError("Unbalanced visual test fixture")


def capture(out, size):
    from time import perf_counter

    from PySide6.QtCore import QPoint
    from PySide6.QtWidgets import QApplication, QLabel, QPushButton

    from morv.ui import theme
    from morv.ui.alert_center import AlertCenter
    from morv.ui.interest_dialogs import InterestRecognitionDialog
    from morv.ui.shell import MainWindow
    from morv.ui.widgets import dispose
    from tools.demo_notifications import create_demo

    app = QApplication(sys.argv)
    theme.load_bundled_fonts()
    report = []
    with tempfile.TemporaryDirectory(prefix='morv-w7-visual-') as folder:
        session = create_demo(folder)
        try:
            seed_review_cases(session)
            for dark in (False, True):
                theme.apply(app, dark=dark)
                win = MainWindow(session, app)
                dlg = None
                try:
                    if win.dark != dark:
                        win.toggle_theme()
                    win.show()
                    win.resize(size[0], size[1] - 40)
                    win.move(0, 0)
                    _settle(app)
                    tag = f'{size[0]}x{size[1]}_{"dark" if dark else "light"}'
                    if not win.grab().save(str(out / f'bell_{tag}.png')):
                        raise RuntimeError(f"cannot capture bell {tag}")
                    started = perf_counter()
                    dlg = AlertCenter(session, win)
                    dlg.show()
                    _settle(app)
                    open_ms = (perf_counter() - started) * 1000
                    if not dlg.grab().save(str(out / f'notifications_{tag}.png')):
                        raise RuntimeError(f"cannot capture notifications {tag}")
                    dlg.scroll.verticalScrollBar().setValue(dlg.scroll.verticalScrollBar().maximum())
                    _settle(app)
                    if not dlg.grab().save(str(out / f'notifications_bottom_{tag}.png')):
                        raise RuntimeError(f"cannot capture notifications bottom {tag}")
                    actions = dlg.rows.findChildren(QPushButton, 'alertRow')
                    old_scroll = dlg.scroll.verticalScrollBar().value()
                    started = perf_counter()
                    dlg.reload()
                    _settle(app)
                    refresh_ms = (perf_counter() - started) * 1000
                    if dlg.rows.findChildren(QPushButton, 'alertRow') != actions:
                        raise RuntimeError("unchanged snapshot rebuilt notification rows")
                    if dlg.scroll.verticalScrollBar().value() != old_scroll:
                        raise RuntimeError("unchanged refresh moved the scroll")
                    groups = dlg.rows.findChildren(QLabel, 'alertGroup')
                    geo = app.primaryScreen().availableGeometry()
                    rows = []
                    for action in actions:
                        children = action.layout()
                        icon = children.itemAt(0).widget()
                        arrow = children.itemAt(2).widget()
                        title = action.findChild(QLabel, 'alertTitle')
                        rows.append({'title': title.text(), 'icon_right': icon.x() > title.x(),
                                     'arrow_left': arrow.x() < title.x()})
                    result = {'tag': tag, 'count': len(win.alert_feed.alerts),
                              'badge': win.alert_button.badge.text(), 'rows': rows,
                              'fits_screen': geo.contains(dlg.frameGeometry()),
                              'horizontal_scroll': dlg.scroll.horizontalScrollBar().maximum() > 0,
                              'vertical_scroll': dlg.scroll.verticalScrollBar().isVisible(),
                              'header_visible': dlg.header.isVisible() and dlg.refresh_button.isVisible()
                                  and dlg.close_btn.isVisible(),
                              'footer_visible': dlg.footer.isVisible(),
                              'groups': [g.property('alertTone') for g in groups],
                              'open_ms': round(open_ms, 2), 'refresh_ms': round(refresh_ms, 2),
                              'popup': [dlg.x(), dlg.y(), dlg.width(), dlg.height()],
                              'bell': [win.alert_button.mapToGlobal(QPoint()).x(),
                                       win.alert_button.mapToGlobal(QPoint()).y()]}
                    report.append(result)
                    expected = len(EXPECTED_ALERTS)
                    if ({a.kind for a in win.alert_feed.alerts} != EXPECTED_ALERTS
                            or result['count'] != expected or result['badge'] != str(expected) or len(rows) != expected
                            or not result['fits_screen'] or result['horizontal_scroll']
                            or not result['header_visible'] or result['footer_visible']
                            or result['groups'] != ['bad', 'warn']
                            or not all(r['icon_right'] and r['arrow_left'] for r in rows)):
                        raise RuntimeError(f'notification geometry/count mismatch: {result}')
                    # Use the same real demo contracts, not mock review rows.
                    interest = InterestRecognitionDialog(session, win)
                    try:
                        interest.show()
                        _settle(app)
                        from morv.infra.interest_review import READY

                        if not any(i.status == READY for i in interest.items):
                            raise RuntimeError("interest demo has no recognisable months")
                        if not interest.grab().save(str(out / f'interest_ready_{tag}.png')):
                            raise RuntimeError("cannot capture populated interest dialog")
                    finally:
                        dispose(interest, app)
                finally:
                    if dlg is not None:
                        dispose(dlg, app)
                    win.alert_feed.timer.stop()
                    win.health_timer.stop()
                    dispose(win, app)
        finally:
            session.con.close()
    (out / f'w7-{size[0]}x{size[1]}.json').write_text(json.dumps(report, ensure_ascii=False, indent=2),
                                                   encoding='utf-8')


def main():
    out = Path(sys.argv[1] if len(sys.argv) > 1 else 'w7-images').resolve()
    out.mkdir(parents=True, exist_ok=True)
    one = next((arg.split('=', 1)[1] for arg in sys.argv if arg.startswith('--size=')), None)
    if one:
        capture(out, tuple(map(int, one.split('x'))))
        return 0
    for width, height in ((1093, 614), (1366, 768), (1920, 1080)):
        config = Path(_screen_config(width, height))
        env = dict(os.environ, QT_QPA_PLATFORM=f'offscreen:configfile={config}')
        try:
            subprocess.run([sys.executable, __file__, str(out), f'--size={width}x{height}'], env=env, check=True)
        finally:
            config.unlink(missing_ok=True)
    return 0


if __name__ == '__main__':
    sys.exit(main())
