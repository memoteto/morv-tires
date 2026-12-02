"""Diagnostic only for PR 272: summary column width and remainder label clipping (never merge)."""
import json
import sys

from tests.qt_app import require_qt
from tests.test_ui_fixed_invoice_summary import FixedInvoiceSummaryTest


@require_qt()
class Diag272(FixedInvoiceSummaryTest):
    def measure(self, win, form, tag):
        from PySide6.QtWidgets import QFrame
        ws = form.invoice_layout
        card = form.summary.findChildren(QFrame, "card")[0]
        lay = card.layout()
        rows = []
        for i in range(lay.count()):
            it = lay.itemAt(i)
            w = it.widget()
            rows.append((type(w).__name__ if w else type(it.layout()).__name__, it.minimumSize().width(), it.minimumSize().height()))
        rem = form._rem_lbl
        host = ws._summary_host
        area = ws.summary_area
        info = dict(tag=tag, columns=ws.columns, minima=list(ws._column_minima()),
                    summary_min=form.summary.minimumSizeHint().width(), panel_w=ws._summary_panel.width(),
                    panel_h=ws._summary_panel.height(), vmax=area.verticalScrollBar().maximum(),
                    vpage=area.verticalScrollBar().pageStep(), viewport_h=area.viewport().height(),
                    host_h=host.height(), host_hint_h=host.sizeHint().height(),
                    rem_y=rem.mapTo(host, rem.rect().topLeft()).y(), rem_h=rem.height(), rem_hint_h=rem.sizeHint().height(),
                    rem_w=rem.width(), rem_hint_w=rem.sizeHint().width(), rem_wrap=rem.wordWrap(),
                    paid_min=form.paid.minimumSizeHint().width(), pay_min=form.pay_method.minimumSizeHint().width(),
                    pay_hint=form.pay_method.sizeHint().width(), pay_w=form.pay_method.width(), paid_w=form.paid.width(),
                    pay_policy=int(form.pay_method.sizeAdjustPolicy().value), rows=rows,
                    items=[form.pay_method.itemText(i) for i in range(form.pay_method.count())])
        print("DIAG272 " + json.dumps(info, ensure_ascii=False), file=sys.stderr, flush=True)

    def test_measure(self):
        from morv.infra import settings, suppliers
        for vat in (False, True):
            if vat:
                settings.put(self.con, "tax.enabled", "1")
                settings.put(self.con, "tax.rate", "1400")
            for size in ((1366, 768), (1920, 1080)):
                win, page = self.invoice(purchase=True)
                for i in range(len(page._rows) - 2):
                    page._remove_row(page._rows[-1]) if hasattr(page, "_remove_row") else None
                win.resize(*size)
                if vat:
                    sup = suppliers.create(self.con, self.session.user, suppliers.Supplier(
                        None, f"مورد ضريبي {size[0]}", f"0101234{size[0]}", vat_status="registered"))
                    page._pick_supplier(sup.id, sup.name, sup.mobile)
                page.ship.setText("100")
                self.settle()
                tag = f"vat={vat} {size[0]}x{size[1]}"
                self.measure(win, page, tag + " new-items")
                saved = [(page.pay_method.itemText(i), page.pay_method.itemData(i)) for i in range(page.pay_method.count())]
                page.pay_method.clear()
                for label in ("الخزينة (نقدي)", "تحويل بنكي", "InstaPay / محفظة"):
                    page.pay_method.addItem(label)
                page.pay_method.updateGeometry()
                self.settle()
                self.measure(win, page, tag + " old-items")
