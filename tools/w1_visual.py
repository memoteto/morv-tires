"""Temporary W1 pilot captures with geometry checks on the actual Qt offscreen screen."""
import json
import os
import subprocess
import sys
import tempfile
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))


def capture(out, width, height):
    from PySide6.QtCore import QPoint, Qt
    from PySide6.QtWidgets import QApplication
    from morv.core.sales_rules import Payment
    from morv.infra import items, sales, sale_view, users
    from morv.infra.items import Item
    from morv.infra.db.bootstrap import open_main_db
    from morv.infra.sales import SaleLineIn
    from morv.ui import theme
    from morv.ui.inventory_page import ItemDialog
    from morv.ui.modal import Confirm
    from morv.ui.sale_return_dialog import SaleReturnDialog
    from morv.ui.session import Session
    from morv.ui.treasury_dialogs import MovementDialog
    from morv.ui.widgets import dispose
    from tools.ui_audit import _clipped_buttons, _measure, _settle

    app = QApplication([])
    app.setQuitOnLastWindowClosed(False)
    records = {}
    with tempfile.TemporaryDirectory() as data:
        os.environ['MORV_DATA_DIR'] = data
        con = open_main_db(Path(data) / 'w1.db')
        admin = users.create_user(con, None, 'admin', 'مدير تجريبي', 'Admin12345', 'manager')
        session = Session(con, admin)
        lines = []
        for i, name in enumerate(('تركيب إطارات', 'ترصيص عجلات', 'ضبط زوايا', 'فحص بطارية')):
            item = items.create(con, admin, Item(None, 'service', f'W1-{i}', name, price_retail=10000))
            lines.append(SaleLineIn(item.id, 2, 10000))
        sale = sales.post_sale(con, admin, request_key='w1-visual-sale', customer_id=None, lines=lines,
                               payments=[Payment('cash', 80000, received=80000)], sale_date='2026-11-01')
        factories = {
            'small_confirm': lambda: Confirm('تأكيد العملية', 'هل تريد متابعة هذه العملية؟'),
            'medium_movement': lambda: MovementDialog(session),
            'large_item': lambda: ItemDialog(session, None),
            'table_return': lambda: SaleReturnDialog(session, sale_view.get_sale(con, sale.id),
                                                    sale_view.returnable_lines(con, sale.id),
                                                    sale_view.refund_methods(con, sale.id)),
        }
        try:
            for dark in (False, True):
                theme.apply(app, dark)
                for name, factory in factories.items():
                    dlg = factory()
                    try:
                        dlg.show()
                        _settle(app)
                        key = f'{name}_{width}x{height}_{"dark" if dark else "light"}'
                        available = dlg.screen().availableGeometry()
                        assert (available.width(), available.height()) == (width, height)
                        assert available.contains(dlg.frameGeometry()), key
                        assert dlg.layoutDirection() == Qt.LayoutDirection.RightToLeft
                        assert dlg.footer.isVisibleTo(dlg)
                        point = dlg.footer.mapTo(dlg, QPoint())
                        assert dlg.rect().contains(dlg.footer.rect().translated(point)), key
                        assert not [b for b in _clipped_buttons(dlg) if not b['in_scroll']], key
                        if dlg.scroll:
                            assert dlg.scroll.widget().width() <= dlg.scroll.viewport().width(), key
                            assert dlg.scroll.horizontalScrollBar().maximum() == 0, key
                        assert dlg.grab().save(str(out / f'{key}.png'))
                        records[key] = _measure(dlg)
                        records[key]['size'] = [dlg.width(), dlg.height()]
                    finally:
                        dispose(dlg, app)
        finally:
            con.close()
    (out / f'measurements_{width}x{height}.json').write_text(
        json.dumps(records, ensure_ascii=False, indent=2), encoding='utf-8')


def main():
    from tools.ui_audit import SIZES, _screen_config
    out = Path(sys.argv[1]).resolve()
    out.mkdir(parents=True, exist_ok=True)
    if len(sys.argv) > 2:
        capture(out, *map(int, sys.argv[2].split('x')))
        return
    for width, height in SIZES:
        env = dict(os.environ, QT_QPA_PLATFORM=f'offscreen:configfile={_screen_config(width, height)}')
        subprocess.run([sys.executable, __file__, str(out), f'{width}x{height}'], env=env, check=True)


if __name__ == '__main__':
    main()
