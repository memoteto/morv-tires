"""Renders every page and key dialog at fixed sizes with fake data; saves PNGs and a layout report."""
import json
import os
import shutil
import subprocess
import sys
import tempfile
from datetime import date
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

# 1093x614 is 1366x768 at Windows 125% scale, in logical pixels
SIZES = [(1366, 768), (1920, 1080), (1093, 614)]
# A window on a screen of that size is shorter: the title bar and the task bar take this much
CHROME_PX = 40


def _dialogs(session, item_id):
    from morv.ui.alert_center import AlertCenter
    from morv.ui.customers_page import CustomerDialog, VehicleDialog
    from morv.ui.inventory_page import ItemDialog
    from morv.ui.opening_dialogs import OpeningBalancesDialog
    from morv.ui.personal_funding_dialogs import PersonalClaimsDialog
    from morv.ui.modal import Message
    from morv.ui.period_dialogs import PeriodLockDialog
    from morv.ui.profit_dialogs import DistributionDialog
    from morv.ui.reconciliation_dialogs import ReconciliationDialog
    from morv.ui.settings_page import NewUserDialog, TempPasswordDialog, SecretDialog, ShowKeyDialog, RestoreConfirmDialog
    from morv.ui.partners_tab import NewPartnerDialog
    from morv.ui.login import ChangePasswordDialog
    from morv.ui.profit_dialogs import ShareSetDialog, ReverseDistributionDialog
    from morv.ui.period_dialogs import UnlockDialog
    from morv.ui.reconciliation_dialogs import CancelReconciliationDialog
    from morv.ui.treasury_dialogs import ReverseDialog, CancelClosingDialog, CancelSafeCountDialog
    from morv.ui.purchase_return_dialogs import ReversePurchaseReturnDialog
    from morv.ui.opening_dialogs import ReverseOpeningDialog
    from morv.ui.interest_dialogs import ReverseInterestDialog
    from morv.ui.party_search import _NewSupplierDialog
    from datetime import datetime
    from types import SimpleNamespace
    from morv.ui.lot_price_dialog import LotPriceDialog
    from morv.ui.stock_adjustment_dialogs import (
        AdjustmentsHistoryDialog, ReverseAdjustmentDialog, StockAdjustmentDialog,
    )
    from morv.ui.suppliers_page import SupplierDialog
    from morv.ui.treasury_dialogs import CloseDialog, MovementDialog, SafeCountDialog
    def vat_movement(kind):
        dlg = MovementDialog(session)
        dlg.kind.setCurrentIndex(dlg.kind.findData(kind))
        return dlg

    def expanded_customer():
        dlg = CustomerDialog(session, None)
        dlg.more.setChecked(True)
        return dlg

    def personal_claims():
        dlg = PersonalClaimsDialog(session)
        dlg.person.setCurrentIndex(1)
        return dlg

    from morv.infra import stock_adjustments

    lot_id = _dialog_lot(session, item_id)
    history = stock_adjustments.history(session.con)
    # The reversal form itself does not load or post a document until Save.
    # Use a real history id if present; otherwise capture the unsubmitted form.
    adjustment_id = history[0][0] if history else 0
    return [("startup_error", lambda: Message("تعذّر فتح بيانات المحل",
                "بيانات تجريبية للتحقق من الرسالة. قد تكون البيانات من إصدار أحدث من البرنامج. "
                "ثبّت أحدث إصدار أو استعد نسخة احتياطية تناسب هذا الإصدار. لم يتغيّر شيء في بياناتك.", error=True)),
            ("alert_center", lambda: AlertCenter(session)),
            ("opening_balances", lambda: OpeningBalancesDialog(session)),
            ("stock_adjustment", lambda: StockAdjustmentDialog(session, item_id)),
            ("stock_history", lambda: AdjustmentsHistoryDialog(session)),
            ("stock_reverse", lambda: ReverseAdjustmentDialog(session, adjustment_id)),
            ("lot_price", lambda: LotPriceDialog(session, lot_id)),
            ("item", lambda: ItemDialog(session, None)), ("customer", lambda: CustomerDialog(session, None)),
            ("customer_expanded", expanded_customer), ("customer_vehicle", VehicleDialog),
            ("supplier", lambda: SupplierDialog(session, None)), ("new_user", lambda: NewUserDialog(session)),
            ("treasury_movement", lambda: MovementDialog(session)), ("treasury_close", lambda: CloseDialog(session)),
            ("personal_claims", personal_claims),
            ("vat_settlement", lambda: vat_movement("vat_settlement")),
            ("vat_payment", lambda: vat_movement("vat_payment")),
            ("safe_count", lambda: SafeCountDialog(session)),
            ("reconciliation", lambda: ReconciliationDialog(session)),
            ("profit_distribution", lambda: DistributionDialog(session)),
            ("period_lock", lambda: PeriodLockDialog(session)),
            ("partner_new", lambda: NewPartnerDialog(session)),
            ("partner_shares", lambda: ShareSetDialog(session)),
            ("profit_reverse", lambda: ReverseDistributionDialog(session, 0)),
            ("period_unlock", lambda: UnlockDialog(session, 0)),
            ("treasury_reverse", lambda: ReverseDialog(session, 0)),
            ("close_cancel", lambda: CancelClosingDialog(session, 0)),
            ("count_cancel", lambda: CancelSafeCountDialog(session, 0)),
            ("reconciliation_cancel", lambda: CancelReconciliationDialog(session, 0)),
            ("supplier_return_reverse", lambda: ReversePurchaseReturnDialog(session, 0)),
            ("opening_reverse", lambda: ReverseOpeningDialog(session, 0)),
            ("interest_reverse", lambda: ReverseInterestDialog(session)),
            ("quick_party", lambda: _NewSupplierDialog("اسم تجريبي", "01000000000", session)),
            ("password_change", lambda: ChangePasswordDialog(session.con, session.user)),
            ("password_temporary", lambda: TempPasswordDialog(session, session.user)),
            ("backup_secret", lambda: SecretDialog("تأكيد كلمة المرور", "كلمة المرور", True)),
            ("backup_key", lambda: ShowKeyDialog("DEMO-ONLY-NOT-A-REAL-RECOVERY-KEY")),
            ("backup_restore", lambda: RestoreConfirmDialog(session, SimpleNamespace(at=datetime(2026, 11, 1)))),
            ]


def _dialog_lot(session, item_id):
    from morv.infra import purchasing

    row = session.con.execute("SELECT id FROM stock_lots ORDER BY id LIMIT 1").fetchone()
    if row:
        return row[0]
    # Standalone dialog/clipping audits have no purchase seed. Supply a valid
    # batch through the same public posting API, only in their synthetic database.
    supplier = session.con.execute("SELECT id FROM suppliers ORDER BY id LIMIT 1").fetchone()
    if supplier is None:
        from morv.infra import suppliers
        supplier_id = suppliers.create(session.con, session.user,
                                       suppliers.Supplier(None, "مورد تدقيق تجريبي", "01099998888")).id
    else:
        supplier_id = supplier[0]
    kind = session.con.execute("SELECT kind FROM items WHERE id=?", (item_id,)).fetchone()[0]
    purchasing.post_invoice(session.con, session.user, request_key="audit-dialog-batch",
                            supplier_id=supplier_id, supplier_invoice_no="AUDIT-DIALOG-BATCH",
                            invoice_date="2026-11-01",
                            lines=[purchasing.PurchaseLine(item_id, 2, 10000,
                                                          "2324" if kind == "tire" else None)])
    return session.con.execute("SELECT id FROM stock_lots WHERE item_id=? ORDER BY id LIMIT 1",
                               (item_id,)).fetchone()[0]


# Tabs holding a table or form of their own, which a shot of the page's first tab never shows
EXTRA_TABS = {"inventory": (("lots", "الدفعات (DOT)"), ("stock", "الجرد والتسويات"),
                            ("defective", "المخزون المعيب"), ("old_goods", "المخزون القديم"))}


def _open_first_preview(page, app) -> bool:
    """Preview panels only exist after a row is clicked, so no plain page shot ever shows one."""
    rows = getattr(getattr(page, "model", None), "rows", None)
    if not rows or not hasattr(page, "show_preview"):
        return False
    page.show_preview(rows[0])
    _settle(app)
    return True


def _tabs_worth_capturing(tabs, key) -> list:
    if tabs is None:
        return []
    wanted = {title: slug for slug, title in EXTRA_TABS.get(key, ())}
    return [(wanted[tabs.tabText(i)], i) for i in range(tabs.count()) if tabs.tabText(i) in wanted]


def _ancestors(w):
    p = w.parentWidget()
    while p is not None:
        yield p
        p = p.parentWidget()


def _clipped_buttons(root) -> list:
    from PySide6.QtCore import QPoint
    from PySide6.QtWidgets import QAbstractButton, QScrollArea
    out = []
    bounds = root.rect()
    for b in root.findChildren(QAbstractButton):
        if not b.isVisibleTo(root) or not b.text().strip():
            continue
        top_left = b.mapTo(root, QPoint(0, 0))
        right, bottom = top_left.x() + b.width(), top_left.y() + b.height()
        if top_left.x() < 0 or top_left.y() < 0 or right > bounds.width() or bottom > bounds.height():
            in_scroll = any(isinstance(a, QScrollArea) for a in _ancestors(b))
            out.append({"text": b.text(), "x": top_left.x(), "y": top_left.y(), "w": b.width(), "h": b.height(),
                        "in_scroll": in_scroll})
    return out


def _table_report(root) -> list:
    from PySide6.QtWidgets import QTableView
    rows = []
    for t in root.findChildren(QTableView):
        if not t.isVisibleTo(root):
            continue
        h = t.horizontalHeader()
        needed = sum(h.sectionSize(i) for i in range(h.count()))
        rows.append({"name": t.objectName() or type(t).__name__, "viewport_w": t.viewport().width(),
                     "columns_w": needed, "h_scroll": t.horizontalScrollBar().isVisible(), "rows": t.model().rowCount() if t.model() else 0})
    return rows


def _measure(root) -> dict:
    available = root.screen().availableGeometry()
    frame = root.frameGeometry()
    return {"clipped_buttons": _clipped_buttons(root), "tables": _table_report(root),
            "window": [root.width(), root.height()], "frame": list(frame.getRect()),
            "available": list(available.getRect()), "outside_screen": not available.contains(frame)}


def _wait_for_events() -> None:
    from PySide6.QtCore import QEventLoop, QTimer

    # qWait holds the GIL while dispatching deferred QThread deletion; readers need it to exit.
    loop = QEventLoop()
    QTimer.singleShot(1, loop.quit)
    loop.exec()


def _settle(app) -> None:
    """Wait for actual read completion and zero-delay layout delivery before measuring widgets."""
    import time

    from PySide6.QtCore import QEvent, QTimer
    from morv.ui import workers

    # The initial read barrier is blocking and may outlast the layout budget.
    # Start that budget after the barrier, not before the result can reach Qt.
    workers.wait_all()
    deadline = time.monotonic() + 3
    while True:
        app.sendPostedEvents(None, QEvent.Type.LayoutRequest)
        app.processEvents()
        app.sendPostedEvents(None, QEvent.Type.LayoutRequest)
        pending = [timer for root in app.topLevelWidgets() for timer in root.findChildren(QTimer)
                   if timer.isActive() and timer.isSingleShot() and timer.interval() == 0]
        if not pending and not workers._LIVE:
            return
        if time.monotonic() >= deadline:
            raise RuntimeError("layout/read work did not settle before capture")
        # On Windows processEvents() alone can return before a zero timer is delivered.
        # Poll a completion condition, not a guessed paint duration or a desired geometry.
        _wait_for_events()
        workers.wait_all()


def _flush_deleted(app) -> None:
    """Rows removed by the page are deleted later; flush them so no ghost is painted in a screenshot."""
    from PySide6.QtCore import QEvent
    app.sendPostedEvents(None, QEvent.Type.DeferredDelete.value)
    app.processEvents()


def _seed_search_examples(con, admin):
    from morv.core.text import norm_ar
    from morv.infra import purchasing

    examples = (
        ("tire", "إطار تجريبي Michelin Primacy 205/55R16", "size", "205/55R16", 1250050, 4, 12),
        ("tire", "إطار تجريبي Continental PremiumContact 6 215/60R16 95V", "size", "215/60R16", 875000, 4, 2),
        ("tire", "إطار تجريبي Bridgestone Turanza", "size", "225/45R17", 990000, 3, 0),
        ("battery", "بطارية تجريبية Varta 70 أمبير", "ah", "70", 465000, 3, 8),
        ("service", "خدمة تجريبية ترصيص العجلات", None, None, 15000, 0, 0),
    )
    lines = []
    for index, (kind, name, key, value, price, minimum, qty) in enumerate(examples):
        item_id = con.execute(
            "INSERT INTO items (kind, code, name, name_norm, price_retail, price_wholesale, price_super, min_qty) "
            "VALUES (?,?,?,?,?,?,?,?)",
            (kind, f"AUDIT-SEARCH-{index}", name, norm_ar(name), price, price, price, minimum)).lastrowid
        if key:
            con.execute("INSERT INTO item_attrs (item_id, field_key, value) VALUES (?,?,?)",
                        (item_id, key, value))
        if qty:
            lines.append(purchasing.PurchaseLine(item_id, qty, price // 2, "2324" if kind == "tire" else None))
    supplier_id = con.execute("SELECT id FROM suppliers ORDER BY id LIMIT 1").fetchone()[0]
    purchasing.post_invoice(con, admin, request_key="audit-search-stock", supplier_id=supplier_id,
                            supplier_invoice_no="AUDIT-SEARCH", invoice_date="2026-11-01", lines=lines)


def _capture_item_search(form, app, out, name, expected, report):
    from PySide6.QtWidgets import QLabel

    search = form.item_search
    search.setFocus()
    search.setText("AUDIT-SEARCH")
    search.search()
    _settle(app)
    popup = search.popup
    try:
        if not popup.isVisible() or popup._layout.count() != expected + 1:
            raise RuntimeError(f"audit: missing search results in {name}")
        if not popup.grab().save(str(out / f"{name}.png")):
            raise RuntimeError(f"audit: cannot save {name}")
        info = _measure(popup)
        info["search_width"] = search.width()
        info["minimum_popup_width"] = min(search.width(), search.screen().availableGeometry().width())
        info["fits_screen"] = popup.screen().availableGeometry().contains(popup.frameGeometry())
        info["search_labels"] = []
        for index in range(expected):
            button = popup._layout.itemAt(index).widget()
            for label in button.findChildren(QLabel):
                if not label.text():
                    continue
                width = label.width()
                height = label.height()
                needed_w = label.sizeHint().width()
                needed_h = (label.heightForWidth(width) if label.wordWrap()
                            else label.sizeHint().height())
                info["search_labels"].append({
                    "row": index, "role": label.objectName(), "text": label.text(),
                    "width": width, "height": height, "needed_width": needed_w,
                    "needed_height": needed_h,
                    "clipped": not button.rect().contains(label.geometry())
                    or needed_h > height or (not label.wordWrap() and needed_w > width),
                })
        report["pages"][name] = info
        print(f"audit: captured {name} ({expected} results)", flush=True)
    finally:
        search.clear()
        search.close_results()
        _settle(app)


def _save_png(image, path):
    if not image.save(str(path)):
        raise RuntimeError(f"audit: cannot save {path}")


def _table_capture_state(view):
    """Snapshot layout and scroll ranges without judging whether the layout is correct."""
    header = view.horizontalHeader()
    return ((view.viewport().width(), view.viewport().height()), header.length(),
            tuple(header.sectionSize(i) for i in range(header.count())),
            tuple((bar.minimum(), bar.maximum(), bar.value(), bar.isVisible())
                  for bar in (view.horizontalScrollBar(), view.verticalScrollBar())),
            view.visualRect(view.model().index(0, 0)).getRect())


def _stable_grab(root, app, state):
    """Accept unchanged geometry across a paint and an event-loop turn, not a desired value."""
    import time

    deadline = time.monotonic() + 3
    while True:
        _settle(app)
        before = state()
        image = root.grab()
        _wait_for_events()
        _settle(app)
        after = state()
        if before == after:
            return image
        if time.monotonic() >= deadline:
            raise RuntimeError(f"audit: geometry did not settle across capture: {before!r} -> {after!r}")


def _capture_checked(root, app, out, name, report, *, dialog=False, screen_h=None, stable_table=None):
    """Capture an actual settled widget; a missing required screenshot is an audit failure."""
    if dialog:
        # Native frame/layout updates can arrive after a zero-delay fit timer.
        # Compare actual geometry across paint and event delivery. A stable
        # overflow is still reported and rejected by the containment checks.
        def state():
            return (_measure(root),
                    _table_capture_state(stable_table) if stable_table is not None else None)

        image = _stable_grab(root, app, state) if root.isVisible() else None
    elif stable_table is None:
        _settle(app)
        image = root.grab() if root.isVisible() else None
    else:
        image = _stable_grab(root, app, lambda: _table_capture_state(stable_table))
    if not root.isVisible() or image is None or not image.save(str(out / f"{name}.png")):
        raise RuntimeError(f"audit: cannot capture {name}")
    info = _measure(root)
    if dialog:
        info["size"] = [root.width(), root.height()]
        info["screen_h"] = screen_h
    report["dialogs" if dialog else "pages"][name] = info
    print(f"audit: captured {name}", flush=True)


def _capture_pos_lots(win, page, session, app, out, tag, report, height):
    """A tyre sold from two batches with different prices: one row per batch, then the batch menu."""
    from morv.infra import inventory, lot_prices, purchasing
    from morv.ui import dot_pick_dialog

    con = session.con
    if page._rows:
        raise RuntimeError("audit: POS lots requires an empty audit draft")
    item_id, kind, name = con.execute("SELECT id,kind,name FROM items WHERE code='AUDIT-SEARCH-0'").fetchone()
    if len(inventory.available_lots(con, item_id)) < 2:
        supplier_id = con.execute("SELECT id FROM suppliers ORDER BY id LIMIT 1").fetchone()[0]
        purchasing.post_invoice(con, session.user, request_key="audit-lots-second", supplier_id=supplier_id,
                                supplier_invoice_no="AUDIT-LOTS", invoice_date="2026-11-02",
                                lines=[purchasing.PurchaseLine(item_id, 8, 700000, "2424")])
        older, newer = (lot[0] for lot in inventory.available_lots(con, item_id))
        lot_prices.set_prices(con, session.user, older, 1180000, 1100000, 1050000)
        lot_prices.set_prices(con, session.user, newer, 1320000, 1250000, 1200000)
    try:
        row = page._add_row(item_id, kind, name)
        row["qty_spin"].setValue(14)
        row["qty_spin"].editingFinished.emit()
        _settle(app)
        shown = [r for r in page._rows if r["item_id"] == item_id]
        if len(shown) != 2 or len({r["price_edit"].text() for r in shown}) != 2:
            raise RuntimeError("audit: expected two rows with two batch prices")
        page.invoice_layout.primary_area.ensureWidgetVisible(shown[-1]["widget"])
        table = page._line_table
        print(f"audit: pos lots {tag} budget={table._discount_budget} need={table.sale_min_width} "
              f"widths={[h.minimumWidth() for h in table.headers]}", flush=True)
        _capture_checked(win, app, out, f"page_pos_lots_{tag}", report)
        lots, free, auto = page._row_stock(shown[0])
        dlg = dot_pick_dialog.DotPickDialog(
            session, lots, free, shown[0]["lot_id"], auto,
            lambda lot: lot_prices.tier_price(con, item_id, lot, page.tier), None, page)
        dlg.show()
        try:
            _capture_checked(dlg, app, out, f"dialog_pos_dot_menu_{tag}", report, dialog=True, screen_h=height)
            for row_index, lot in enumerate(lots):
                if lot[0] != auto and free.get(lot[0], 0) > 0 and dlg.allowed:
                    from PySide6.QtCore import QItemSelectionModel
                    dlg.view.selectionModel().setCurrentIndex(
                        dlg.model.index(row_index, 0),
                        QItemSelectionModel.SelectionFlag.ClearAndSelect | QItemSelectionModel.SelectionFlag.Rows)
                    dlg.reason.setText("طلب العميل")
                    _capture_checked(dlg, app, out, f"dialog_pos_dot_override_{tag}",
                                     report, dialog=True, screen_h=height)
                    break
        finally:
            dlg.close()
    finally:
        page._reset_after_post()
        _flush_deleted(app)
        _settle(app)


def _capture_pos_vat(win, page, session, app, out, tag, report):
    from morv.infra import settings

    con = session.con
    previous = settings.get(con, "tax.enabled", "0")
    if page._rows:
        raise RuntimeError("audit: POS VAT requires an empty audit draft")
    try:
        settings.put(con, "tax.enabled", "1")
        page.refresh()
        for code in ("AUDIT-SEARCH-0", "AUDIT-SEARCH-4"):
            row = con.execute("SELECT id,kind,name FROM items WHERE code=?", (code,)).fetchone()
            page._add_row(*row)
        page.invoice_disc.setText("100.00")
        for inclusive in (True, False):
            page.tax_inclusive.setChecked(inclusive)
            _settle(app)
            area = (page.invoice_layout.summary_area if page.invoice_layout.columns == 2
                    else page.invoice_layout.primary_area)
            area.ensureWidgetVisible(page.tax_inclusive)
            _settle(app)
            if (not page.tax_inclusive.isVisible() or not page.tax_row.isVisible()
                    or not page.before_tax_row.isVisible() or not page._line_table.sale_tax_visible
                    or any(row["tax_lbl"].isHidden() for row in page._rows)
                    or page._tax_quote is None or not page.summary_footer.isVisible()):
                raise RuntimeError("audit: missing POS VAT preview or fixed footer")
            mode = "inclusive" if inclusive else "exclusive"
            _capture_checked(win, app, out, f"page_pos_vat_{mode}_{tag}", report)
    finally:
        settings.put(con, "tax.enabled", previous)
        page._reset_after_post()
        page.refresh()
        _flush_deleted(app)
        _settle(app)


def _audit_accessory(con, admin) -> tuple:
    """The audit accessory with stock, created once: (id, kind, name)."""
    from morv.core.text import norm_ar
    from morv.infra import purchasing

    row = con.execute("SELECT id,kind,name FROM items WHERE code='AUDIT-ACC-1'").fetchone()
    if row:
        return row
    name = "دعاسة أرضية تجريبية"
    item_id = con.execute(
        "INSERT INTO items (kind, code, name, name_norm, brand, price_retail, price_wholesale, price_super, min_qty) "
        "VALUES ('accessory','AUDIT-ACC-1',?,?, 'Generic', 90000, 85000, 80000, 2)", (name, norm_ar(name))).lastrowid
    supplier_id = con.execute("SELECT id FROM suppliers ORDER BY id LIMIT 1").fetchone()[0]
    purchasing.post_invoice(con, admin, request_key="audit-accessory-stock", supplier_id=supplier_id,
                            supplier_invoice_no="AUDIT-ACC", invoice_date="2026-11-01",
                            lines=[purchasing.PurchaseLine(item_id, 10, 50000)])
    return item_id, "accessory", name


def _capture_pos_accessory(win, page, session, app, out, tag, report):
    """An accessory in the real sale invoice: no DOT or lot picker, stock shown, price and total filled."""
    if page._rows:
        raise RuntimeError("audit: POS accessory requires an empty audit draft")
    item_id, kind, name = _audit_accessory(session.con, session.user)
    try:
        page.kind_tabs["accessory"].click()
        _settle(app)
        page._add_row(item_id, kind, name)
        row = page._rows[-1]
        row["qty_spin"].setValue(2)
        row["qty_spin"].editingFinished.emit()
        _settle(app)
        if len(page._rows) != 1 or not row["widget"].isVisible():
            raise RuntimeError("audit: accessory row missing in the sale invoice")
        _capture_checked(win, app, out, f"page_pos_accessory_{tag}", report)
    finally:
        page.kind_tabs[None].click()
        page._reset_after_post()
        _flush_deleted(app)
        _settle(app)


def _audit_battery(con, admin) -> tuple:
    """The audit battery with stock, created once: (id, kind, name)."""
    from morv.core.text import norm_ar
    from morv.infra import purchasing

    row = con.execute("SELECT id,kind,name FROM items WHERE code='AUDIT-BAT-1'").fetchone()
    if row:
        return row
    name = "بطارية تجريبية 65 أمبير"
    item_id = con.execute(
        "INSERT INTO items (kind, code, name, name_norm, brand, price_retail, price_wholesale, price_super, min_qty) "
        "VALUES ('battery','AUDIT-BAT-1',?,?, 'Generic', 300000, 290000, 280000, 2)", (name, norm_ar(name))).lastrowid
    supplier_id = con.execute("SELECT id FROM suppliers ORDER BY id LIMIT 1").fetchone()[0]
    purchasing.post_invoice(con, admin, request_key="audit-battery-stock", supplier_id=supplier_id,
                            supplier_invoice_no="AUDIT-BAT", invoice_date="2026-11-01",
                            lines=[purchasing.PurchaseLine(item_id, 10, 200000)])
    return item_id, "battery", name


def _capture_pos_old_battery(win, page, session, app, out, tag, report, screen_h):
    """The old-battery receipt row, empty and filled, and the forgotten-battery question."""
    from morv.ui.trade_in_dialog import ForgottenOldBatteryDialog

    if page._rows:
        raise RuntimeError("audit: POS old-battery row requires an empty audit draft")
    item_id, kind, name = _audit_battery(session.con, session.user)
    try:
        page._add_row(item_id, kind, name)
        _settle(app)
        if page.old_rows:
            raise RuntimeError("audit: an old-goods row must never exist until it is asked for")
        old = page.add_old_row("battery")
        _settle(app)
        if old is None or not old.isVisible():
            raise RuntimeError("audit: old-battery row is not shown under the battery line")
        _capture_checked(win, app, out, f"page_pos_old_battery_empty_{tag}", report)
        old.qty.setText("2")
        old.unit_value.setText("150")
        old.description.setText("بطارية قديمة 65 أمبير")
        _settle(app)
        _capture_checked(win, app, out, f"page_pos_old_battery_filled_{tag}", report)
        old.clear_btn.click()
        dlg = ForgottenOldBatteryDialog(win)
        try:
            dlg.show()
            _settle(app)
            _capture_checked(dlg, app, out, f"dlg_forgotten_old_battery_{tag}", report, dialog=True,
                             screen_h=screen_h)
        finally:
            dlg.close()
            dlg.deleteLater()
            _settle(app)
    finally:
        page._reset_after_post()
        _flush_deleted(app)
        _settle(app)


def _capture_pos_trade_in(win, page, session, app, out, tag, report, screen_h):
    """Capture the POS invoice with a battery and a tire received as table rows, and seed old-goods stock."""
    from morv.core.old_goods import TradeIn
    from morv.core.sales_rules import Payment
    from morv.infra import sales, settings
    from morv.infra.sales import SaleLineIn

    if page._rows:
        raise RuntimeError("audit: POS trade-in requires an empty audit draft")
    item_id, kind, name = _audit_accessory(session.con, session.user)
    try:
        page._add_row(item_id, kind, name)
        row = page._rows[-1]
        row["qty_spin"].setValue(2)
        row["qty_spin"].editingFinished.emit()
        _settle(app)
        for category, text, value in (("battery", "بطارية قديمة 65 أمبير", "200"), ("tire", "إطار قديم", "100")):
            old = page.add_old_row(category)
            old.description.setText(text)
            old.unit_value.setText(value)
        page._refresh_change()
        _settle(app)
        if len(page.old_rows) != 2 or not all(r.isVisible() for r in page.old_rows):
            raise RuntimeError("audit: old-goods rows are hidden")
        _capture_checked(win, app, out, f"page_pos_trade_in_{tag}", report)
    finally:
        page._reset_after_post()
        _flush_deleted(app)
        _settle(app)
    basis = True if settings.get(session.con, "tax.enabled", "0") == "1" else None
    sales.post_sale(session.con, session.user, request_key="audit-trade-in-sale", customer_id=None,
                    lines=[SaleLineIn(item_id, 1, 90000)], payments=[Payment("cash", 70000, received=70000)],
                    prices_tax_inclusive=basis, trade_ins=[TradeIn("tire", "إطار قديم 15", 4, 20000)])


def _capture_sale_print_old_goods(win, session, app, out, tag, report, screen_h):
    """Capture the printed sale invoice with and without received old goods."""
    from morv.infra import sale_view, shop
    from morv.ui import printing

    con = session.con
    shop_data = shop.load(con)
    queries = (("with_old_goods", "IN"), ("without_old_goods", "NOT IN"))
    for name, op in queries:
        row = con.execute(f"SELECT id FROM sales WHERE id {op} (SELECT sale_id FROM sale_trade_ins) "
                          "ORDER BY id DESC LIMIT 1").fetchone()
        if row is None:
            raise RuntimeError(f"audit: no sale {name.replace('_', ' ')} to print")
        doc = printing.sale_document(sale_view.get_sale(con, row[0]), shop_data)
        dlg = printing.PrintPreview(win, shop_data, doc, allow_export=True)
        try:
            dlg.show()
            _settle(app)
            _capture_checked(dlg, app, out, f"dlg_sale_print_{name}_{tag}", report, dialog=True, screen_h=screen_h)
        finally:
            dlg.close()
            dlg.deleteLater()
            _settle(app)


def _capture_reversals(win, session, app, out, tag, report, screen_h):
    """Old-goods resale history with its reverse dialog, and the instalment receipt reversal dialog."""
    from morv.infra import old_goods
    from morv.ui.receipt_dialogs import ReverseInstallmentReceiptDialog
    from morv.ui.trade_in_dialog import OldGoodsHistoryDialog, ReverseOldGoodsSaleDialog
    from morv.ui.widgets import dispose

    con = session.con
    held = old_goods.stock(con)
    if not held:
        raise RuntimeError("audit: no held old goods to resell")
    done = old_goods.sell(con, session.user, request_key=f"audit-og-resale-{tag}", lines=[(held[0].id, 1, 90000)],
                          method="cash")
    payment = con.execute("SELECT coalesce(max(id), 1) FROM installment_payments").fetchone()[0]
    for slug, make in (("history", lambda: OldGoodsHistoryDialog(session, win)),
                       ("reverse", lambda: ReverseOldGoodsSaleDialog(session, done.id, win)),
                       ("instalment_reverse", lambda: ReverseInstallmentReceiptDialog(session, payment, win))):
        dlg = make()
        try:
            dlg.show()
            _settle(app)
            _capture_checked(dlg, app, out, f"dlg_reversal_{slug}_{tag}", report, dialog=True, screen_h=screen_h)
        finally:
            dispose(dlg, app)


def _capture_return_old_goods(win, session, app, out, tag, report, screen_h):
    """The return dialog of an invoice that took old goods: the extra choice, whole-invoice and partial."""
    from morv.infra import sale_view
    from morv.ui.sale_return_dialog import SaleReturnDialog

    con = session.con
    row = con.execute("SELECT sale_id FROM sale_trade_ins ORDER BY id LIMIT 1").fetchone()
    if row is None:
        raise RuntimeError("audit: no invoice with old goods to return")
    dlg = SaleReturnDialog(session, sale_view.get_sale(con, row[0]), sale_view.returnable_lines(con, row[0]),
                           sale_view.refund_methods(con, row[0]), win)
    try:
        dlg.reason.setCurrentText("طلب العميل")
        dlg.model.select_all()
        dlg.show()
        _settle(app)
        if dlg.old_goods is None or not dlg.old_goods.isVisible() or _clipped_buttons(dlg):
            raise RuntimeError("audit: old-goods choice missing or clipped in the return dialog")
        _capture_checked(dlg, app, out, f"dlg_sale_return_old_goods_{tag}", report, dialog=True, screen_h=screen_h)
    finally:
        dlg.close()
        dlg.deleteLater()
        _settle(app)


def _capture_quantity_corrections(win, session, app, out, tag, report, screen_h):
    """The simplified sale and purchase quantity-correction dialogs, and their reversal dialogs."""
    from morv.core.sales_rules import Payment
    from morv.infra import purchasing, quantity_corrections, purchase_view, sale_view, sales, suppliers
    from morv.infra.sales import SaleLineIn
    from morv.ui.purchase_quantity_correction_dialog import (
        PurchaseQuantityCorrectionDialog, PurchaseQuantityReversalDialog)
    from morv.ui.sale_quantity_correction_dialog import SaleQuantityCorrectionDialog, SaleQuantityReversalDialog

    con = session.con
    # A fresh item per call (never reused across sizes/themes): sharing one item's FIFO stock across
    # several correction/sale cycles can make a later call's sale draw on an earlier call's already-
    # corrected layer, which the backdating guard then (correctly) refuses as it would for real data.
    code = f"AUDIT-QC-TIRE-{tag}"
    row = con.execute("SELECT id FROM items WHERE code=?", (code,)).fetchone()
    if row:
        item_id = row[0]
    else:
        item_id = con.execute(
            "INSERT INTO items (kind, code, name, name_norm, price_retail, price_wholesale, price_super) "
            "VALUES ('tire',?,'إطار تدقيق التصحيح','اطار تدقيق التصحيح',300000,280000,260000) "
            "RETURNING id", (code,)).fetchone()[0]
    supplier_row = con.execute("SELECT id FROM suppliers ORDER BY id LIMIT 1").fetchone()
    supplier_id = (supplier_row[0] if supplier_row else
                  suppliers.create(con, session.user, suppliers.Supplier(None, "مورد تدقيق التصحيح",
                                                                         "01099997777")).id)
    purchasing.post_invoice(con, session.user, request_key=f"audit-qc-sale-buy-{tag}",
                                      supplier_id=supplier_id, supplier_invoice_no=f"AUDIT-QC-SALE-{tag}",
                                      invoice_date="2026-11-01",
                                      lines=[purchasing.PurchaseLine(item_id, 5, 10000000, "2424")])
    sale = sales.post_sale(con, session.user, request_key=f"audit-qc-sale-{tag}", customer_id=None,
                           lines=[SaleLineIn(item_id, 1, 500000)],
                           payments=[Payment("cash", 500000, received=500000)], sale_date="2026-11-10")
    purchase_inv = purchasing.post_invoice(con, session.user, request_key=f"audit-qc-purchase-{tag}",
                                           supplier_id=supplier_id, supplier_invoice_no=f"AUDIT-QC-PURCHASE-{tag}",
                                           invoice_date="2026-11-01",
                                           lines=[purchasing.PurchaseLine(item_id, 10, 10000000, "2424")])

    def sale_correction():
        dlg = SaleQuantityCorrectionDialog(session, sale_view.get_sale(con, sale.id), win)
        dlg.qty.setValue(2)
        return dlg

    def sale_reversal():
        line_id = sale_view.get_sale(con, sale.id).lines[0].sale_line_id
        p = quantity_corrections.preview_direct(con, line_id, 2)
        quantity_corrections.post_direct_correction(
            con, session.user, request_key=f"audit-qc-sale-correct-{tag}", sale_line_id=line_id,
            target_qty=2, reason="تدقيق بصري", expected_amount=p.amount,
            expected_direction=p.direction,
            expected_effective_before=p.effective_before, expected_entry_lines=p.entry_lines, posting_date=p.posting_date,
            period_effect_confirmed=True)
        return SaleQuantityReversalDialog(session, sale_view.get_sale(con, sale.id), win)

    def purchase_correction():
        dlg = PurchaseQuantityCorrectionDialog(session, purchase_view.get_invoice(con, purchase_inv.id), win)
        dlg.qty.setValue(12)
        return dlg

    def purchase_reversal():
        line_id = con.execute("SELECT id FROM purchase_lines WHERE invoice_id=?", (purchase_inv.id,)).fetchone()[0]
        p = quantity_corrections.preview_purchase(con, line_id, 12)
        quantity_corrections.post_purchase_correction(
            con, session.user, request_key=f"audit-qc-purchase-correct-{tag}", purchase_line_id=line_id, new_qty=12,
            reason="تدقيق بصري", expected_cost_total=p.cost_total, expected_recorded_qty=p.recorded_qty,
            posting_date=p.posting_date, period_effect_confirmed=True)
        return PurchaseQuantityReversalDialog(session, purchase_view.get_invoice(con, purchase_inv.id), win)

    for slug, make in (("sale_correct", sale_correction), ("sale_reverse", sale_reversal),
                       ("purchase_correct", purchase_correction), ("purchase_reverse", purchase_reversal)):
        dlg = make()
        try:
            dlg.show()
            _settle(app)
            if _clipped_buttons(dlg):
                raise RuntimeError(f"audit: {slug} dialog has clipped controls")
            _capture_checked(dlg, app, out, f"dlg_qty_correction_{slug}_{tag}", report, dialog=True,
                            screen_h=screen_h)
        finally:
            dlg.close()
            dlg.deleteLater()
            _settle(app)


def _capture_purchase_accessory(win, page, session, app, out, tag, report):
    """An accessory in the real purchase invoice: the DOT editor stays hidden."""
    from morv.ui.purchases_page import PurchaseForm

    item_id, kind, name = _audit_accessory(session.con, session.user)
    stack, form = page.invoice_stack, None
    if page.form_page is not None or page.currentWidget() is not page.list_page:
        raise RuntimeError("audit: purchase accessory requires the idle invoice list")
    try:
        form = PurchaseForm(session, page)
        stack.addWidget(form)
        page.setCurrentWidget(form)
        _settle(app)
        form._add_row(item_id, kind, name)
        row = form._rows[-1]
        row["cost_edit"].setText("500")
        _settle(app)
        if not row["dot_edit"].isHidden():
            raise RuntimeError("audit: accessory purchase row must not show a DOT editor")
        _capture_checked(win, app, out, f"form_purchase_accessory_{tag}", report)
    finally:
        if form is not None:
            page.setCurrentWidget(page.list_page)
            stack.removeWidget(form)
            form.deleteLater()
        _settle(app)


def _capture_sale_quote(win, session, app, out, tag, report, screen_h):
    from morv.infra import settings
    from morv.ui.sale_quote_dialog import SaleQuoteDialog
    from morv.ui.widgets import dispose

    con = session.con
    previous = settings.get(con, "tax.enabled", "0")
    rate = settings.get(con, "tax.rate", "1400")
    settings.put(con, "tax.enabled", "1")
    settings.put(con, "tax.rate", "1400")
    dlg = None
    try:
        tire = con.execute("SELECT id,kind,name FROM items WHERE code='AUDIT-SEARCH-0'").fetchone()
        service = con.execute("SELECT id,kind,name FROM items WHERE code='AUDIT-SEARCH-4'").fetchone()
        dlg = SaleQuoteDialog(session, parent=win)
        dlg.show()
        _capture_checked(dlg, app, out, f"dlg_sale_quote_empty_{tag}", report, dialog=True, screen_h=screen_h)
        dlg._add_row(*tire)
        dlg.details.setChecked(True)
        row = dlg._rows[0]
        if row["lot"].count() < 2:
            raise RuntimeError("audit: quote requires a DOT reference")
        row["lot"].setCurrentIndex(1)
        _capture_checked(dlg, app, out, f"dlg_sale_quote_one_{tag}", report, dialog=True, screen_h=screen_h)
        if dlg._totals is None:
            raise RuntimeError("audit: quote totals unavailable")
        dlg.details.setChecked(False)
        for _ in range(11):
            dlg._add_row(*service)
        _capture_checked(dlg, app, out, f"dlg_sale_quote_many_{tag}", report, dialog=True, screen_h=screen_h)
        bar = dlg.line_table.rows_area.verticalScrollBar()
        if bar.maximum() <= 0:
            raise RuntimeError("audit: quote rows did not overflow")
        bar.setValue(bar.maximum())
        _capture_checked(dlg, app, out, f"dlg_sale_quote_end_{tag}", report, dialog=True, screen_h=screen_h)
    finally:
        if dlg is not None:
            dispose(dlg, app)
        settings.put(con, "tax.enabled", previous)
        settings.put(con, "tax.rate", rate)


def _capture_offer_search(win, session, app, out, tag, report, screen_h):
    """Supplier offers page with live suggestions open, then narrowed by a chosen size."""
    import time
    from datetime import date, timedelta

    from PySide6.QtCore import Qt
    from PySide6.QtTest import QTest

    from morv.core.rfq import QuoteLine, QuoteTerms
    from morv.infra import rfq

    con = session.con
    today = date.today()
    people = [con.execute("INSERT INTO suppliers(name,name_norm,mobile) VALUES(?,?,?)",
                          (name, name, f"0100{con.execute('SELECT count(*) FROM suppliers').fetchone()[0]:07d}")).lastrowid
              for n, name in enumerate((f"محمد محمود علي {tag}", f"أحمد محمد حسن {tag}", f"سعيد إبراهيم {tag}"))]
    goods = []
    for n, (kind, name, field, value) in enumerate((("tire", "إطار ميشلان", "size", "205/55R16"),
                                                    ("tire", "إطار بريدجستون", "size", "215/60R17"),
                                                    ("battery", "بطارية فارتا", "ah", "70"))):
        item = con.execute("INSERT INTO items(kind,code,name,name_norm,brand,min_qty,price_retail,price_wholesale,price_super)"
                           " VALUES(?,?,?,?,?,0,100,100,100)",
                           (kind, f"OS-{tag}-{n}", name, name, name.split()[-1])).lastrowid
        con.execute("INSERT INTO item_attrs(item_id,field_key,value) VALUES(?,?,?)", (item, field, value))
        goods.append(item)
    for n, (who, item) in enumerate(((0, 0), (1, 1), (2, 2), (0, 1))):
        rfq.save_quote(con, session.user, request_key=f"audit-offer-search-{tag}-{n}", rfq_revision_id=None,
                       supplier_id=people[who], reference=f"IN-{n + 1}00", issued=today.isoformat(),
                       expires=(today + timedelta(days=30)).isoformat(), terms=QuoteTerms(price_mode="none"),
                       lines=(QuoteLine(None, "lot", 5, 9000, offered_item_id=goods[item]),))
    win.go_key("purchases")
    page = win.stack.currentWidget()
    page.tabs.setCurrentIndex(2)
    offers = page.rfq_page
    _settle(app)
    offers.search.setFocus()
    QTest.keyClicks(offers.search, "2")
    popup = offers.search.completer().popup()
    deadline = time.monotonic() + 5
    while time.monotonic() < deadline and not (popup.isVisible() and popup.model().rowCount() > 1):
        _wait_for_events()
    _settle(app)
    if not popup.isVisible() or popup.model().rowCount() < 2:
        raise RuntimeError("audit: offer suggestions did not open")
    win.grab().save(str(out / f"page_offer_search_{tag}.png"))
    report["pages"][f"page_offer_search_{tag}"] = _measure(win)
    if not popup.grab().save(str(out / f"popup_offer_search_{tag}.png")):
        raise RuntimeError("audit: cannot capture the suggestion list")
    report["pages"][f"popup_offer_search_{tag}"] = {**_measure(popup), "rows": popup.model().rowCount()}
    model = popup.model()
    row = next(i for i in range(model.rowCount()) if model.index(i, 0).data(Qt.ItemDataRole.UserRole + 1)[0][0] == "size")
    offers.search.completer().activated[type(model.index(row, 0))].emit(model.index(row, 0))
    popup.hide()
    _settle(app)
    _capture_checked(win, app, out, f"page_offer_search_chosen_{tag}", report)
    from morv.infra import supplier_offers
    from morv.ui.rfq_decision import DecisionDialog

    found = supplier_offers.offers_for_item(con, session.user, goods[1])
    dlg = DecisionDialog(session, found, win, advisory=True, item=dict(id=goods[1], name="إطار بريدجستون"))
    try:
        dlg.show()
        deadline = time.monotonic() + 5
        while time.monotonic() < deadline and not (dlg.data is not None and dlg.ready_serial == dlg.serial):
            _wait_for_events()
        if dlg.data is None or dlg.matrix.rowCount() != 1 or len(found) != 2:
            raise RuntimeError("audit: the one-item comparison did not load")
        _capture_checked(dlg, app, out, f"dlg_offer_item_compare_{tag}", report, dialog=True, screen_h=screen_h)
    finally:
        dlg.close()
        dlg.deleteLater()
        _settle(app)
    _capture_offer_text(win, session, app, out, tag, report, screen_h)
    page.tabs.setCurrentIndex(0)


def _capture_offer_text(win, session, app, out, tag, report, screen_h):
    from morv.ui.offer_text_dialog import OfferTextDialog
    from morv.ui.supplier_quote_dialog import SupplierQuoteDialog

    editor = SupplierQuoteDialog(session, parent=win)
    editor.show()
    dlg = OfferTextDialog(session, editor)
    try:
        dlg.source.setPlainText('205/55R16 ميشلان 2500\n215/60R17 بريدجستون 3100\n'
                                '70 أمبير فارتا 2700\nعبارة غير واضحة')
        dlg.show()
        _capture_checked(dlg, app, out, f"dlg_offer_text_paste_{tag}", report, dialog=True, screen_h=screen_h)
        dlg.analyze()
        if len(dlg.model.rows) != 4:
            raise RuntimeError("audit: the offer text review did not load every source line")
        _capture_checked(dlg, app, out, f"dlg_offer_text_review_{tag}", report, dialog=True, screen_h=screen_h,
                         stable_table=dlg.table)
    finally:
        dlg.close()
        dlg.deleteLater()
        editor.close()
        editor.deleteLater()
        _settle(app)


def _capture_sale_returns(win, session, app, out, tag, report, screen_h):
    from morv.core.sales_rules import Payment
    from morv.infra import sale_view, sales, settings
    from morv.infra.sales import SaleLineIn
    from morv.ui.sale_return_dialog import SaleReturnDialog

    con = session.con
    previous = settings.get(con, "tax.enabled", "0")
    try:
        items = con.execute("SELECT id FROM items WHERE kind='service' ORDER BY id LIMIT 2").fetchall()
        if len(items) != 2:
            raise RuntimeError("audit: two service items are required")
        for enabled in (False, True):
            settings.put(con, "tax.enabled", str(int(enabled)))
            lines = [SaleLineIn(items[0][0], 2, 57000), SaleLineIn(items[1][0], 1, 57000)]
            sale = sales.post_sale(con, session.user, request_key=f"audit-return-{tag}-{enabled}",
                                   customer_id=None, lines=lines, payments=[Payment("cash", 171000, received=171000)],
                                   prices_tax_inclusive=True if enabled else None)
            dlg = SaleReturnDialog(session, sale_view.get_sale(con, sale.id),
                                   sale_view.returnable_lines(con, sale.id),
                                   sale_view.refund_methods(con, sale.id), win)
            try:
                dlg.reason.setCurrentText("مقاس خاطئ")
                dlg.model.setData(dlg.model.index(0, dlg.model.QTY), 1)
                dlg.show()
                _settle(app)
                if (dlg.scroll is not None or not dlg.footer.isVisible()
                        or not dlg.screen().availableGeometry().contains(dlg.frameGeometry())
                        or dlg.view.horizontalScrollBar().isVisible() or _clipped_buttons(dlg)):
                    raise RuntimeError("audit: sale return controls or dialog bounds are clipped")
                mode = "vat" if enabled else "legacy"
                _capture_checked(dlg, app, out, f"dlg_sale_return_{mode}_{tag}", report,
                                 dialog=True, screen_h=screen_h)
            finally:
                dlg.close()
                dlg.deleteLater()
                _settle(app)
    finally:
        settings.put(con, "tax.enabled", previous)


def _capture_purchase_requests(win, session, app, out, tag, report, screen_h):
    from datetime import date
    from morv.infra import purchase_requests as requests
    from morv.ui.purchase_request_dialog import PurchaseRequestDialog
    from morv.ui.purchase_request_documents import RequestPrintPreview
    from morv.ui.widgets import dispose

    con = session.con
    ids = []
    for n, name in enumerate(("إطار Michelin 205/55R16", "إطار Bridgestone 195/65R15",
                              "بطارية Varta 70 أمبير", "إطار Continental 225/45R17")):
        code = f"AUDIT-NEED-{tag}-{n}"
        ids.append(con.execute(
            "INSERT INTO items(kind,code,name,name_norm,min_qty,price_retail,price_wholesale,price_super)"
            " VALUES(?,?,?,?,?,?,?,?)",
            ("battery" if n == 2 else "tire", code, name, name, n + 4, 100, 100, 100)).lastrowid)
    dlg = PurchaseRequestDialog(session, parent=win)
    try:
        dlg.show()
        _capture_checked(dlg, app, out, f"dlg_purchase_request_new_{tag}", report, dialog=True, screen_h=screen_h)
        for i, row in enumerate(dlg.model.rows):
            if row[0] in ids:
                from PySide6.QtCore import Qt
                dlg.model.setData(dlg.model.index(i, 0), Qt.CheckState.Checked, Qt.ItemDataRole.CheckStateRole)
        manual = con.execute(
            "INSERT INTO items(kind,code,name,name_norm,min_qty,price_retail,price_wholesale,price_super)"
            " VALUES(?,?,?,?,0,100,100,100)",
            ("battery", f"AUDIT-MANUAL-{tag}", "بطارية إضافية", "بطارية إضافية")).lastrowid
        dlg.add_item(manual, "battery", "بطارية إضافية")
        dlg.editor.finish()
        _capture_checked(dlg, app, out, f"dlg_purchase_request_selected_{tag}", report,
                         dialog=True, screen_h=screen_h, stable_table=dlg.view)
        header = dlg.view.horizontalHeader()
        row_rect = dlg.editor.check_indicator_rect(dlg.model.index(0, 0))
        row_x = dlg.view.viewport().mapToGlobal(row_rect.center()).x()
        header_x = header.checkbox.mapToGlobal(header.indicator_rect().center()).x()
        if (not header.checkbox.isVisibleTo(dlg) or not row_rect.isValid()
                or header.logicalIndexAt(header.checkbox.geometry().center().x()) != 0
                or abs(header_x - row_x) > 1
                or abs(row_rect.center().x() - dlg.view.visualRect(dlg.model.index(0, 0)).center().x()) > 2
                or dlg.view.horizontalScrollBar().maximum() != 0
                or not dlg.notes.isHidden()):
            raise RuntimeError("audit: purchase request checkbox alignment, widths or collapsed notes")
        dlg.notes_toggle.click()
        dlg.notes.setText("ملاحظات تجريبية")
        _capture_checked(dlg, app, out, f"dlg_purchase_request_notes_{tag}", report, dialog=True, screen_h=screen_h)
        if (not dlg.save_btn.isEnabled() or not dlg.screen().availableGeometry().contains(dlg.frameGeometry())
                or dlg.view.viewport().height() < dlg.view.rowHeight(0) or _clipped_buttons(dlg)):
            raise RuntimeError("audit: purchase request controls or table are clipped")
    finally:
        dispose(dlg, app)
    rid = requests.save(con, session.user, request_key=f"audit-request-{tag}", day=date.today().isoformat(),
                        lines=tuple((identity, n + 4) for n, identity in enumerate(ids)))
    win.go_key("purchases")
    page = win.stack.currentWidget()
    page.tabs.setCurrentIndex(1)
    page.requests_page.reload(keep_id=rid)
    _capture_checked(win, app, out, f"page_purchase_requests_{tag}", report)
    doc = requests.get(con, session.user, rid)
    preview = RequestPrintPreview(session, doc, win)
    try:
        preview.show()
        _capture_checked(preview, app, out, f"dlg_purchase_request_print_{tag}", report, dialog=True, screen_h=screen_h)
    finally:
        dispose(preview, app)
    page.tabs.setCurrentIndex(0)


def _capture_ux_features(win, session, app, out, tag, report, screen_h):
    """Capture the drafts, warranty, suggested-list and item-card screens plus the invoice header actions."""
    from PySide6.QtCore import QRect
    from morv.infra import drafts
    from morv.ui import draft_ui
    from morv.ui.reorder_list_dialog import ReorderListDialog
    from morv.ui.warranty_dialogs import WarrantySearchDialog
    from morv.ui.widgets import dispose

    con = session.con
    for n, name in enumerate(("إطار Michelin 205/55R16", "بطارية Varta 70 أمبير")):
        con.execute("INSERT INTO items(kind,code,name,name_norm,min_qty,price_retail,price_wholesale,price_super)"
                    " VALUES(?,?,?,?,?,100,100,100)",
                    ("battery" if n else "tire", f"AUDIT-REORDER-{tag}-{n}", name, name, 6 + n))
    win.go_key("pos")
    pos = win.pages["sales"].form_page
    win.go_key("purchases")
    purchases = win.pages["purchases"]
    purchases.open_form()
    form = purchases.form_page
    saved = [(kind, drafts.save(con, session.user, kind=kind, payload={"schema": 1}, title=f"{title} · ٢ سطر",
                                request_key=f"audit-draft-{kind}-{tag}-{n}"))
             for kind, title in (("sale", "عميل نقدي"), ("purchase", "مورد تجريبي")) for n in range(2)]
    pos.drafts.refresh_badge()
    form.drafts.refresh_badge()
    try:
        _capture_checked(win, app, out, f"page_purchase_form_drafts_{tag}", report)
        win.go_key("pos")
        _capture_checked(win, app, out, f"page_pos_drafts_{tag}", report)
        for name, make in (
                ("dlg_drafts_list", lambda: draft_ui.DraftListDialog(pos.drafts, pos)),
                ("dlg_warranty_search", lambda: WarrantySearchDialog(session)),
                ("dlg_reorder_list", lambda: ReorderListDialog(session, win))):
            dlg = make()
            try:
                dlg.show()
                _capture_checked(dlg, app, out, f"{name}_{tag}", report, dialog=True, screen_h=screen_h)
                if _clipped_buttons(dlg) or not dlg.screen().availableGeometry().contains(dlg.frameGeometry()):
                    raise RuntimeError(f"audit: {name} controls are clipped")
            finally:
                dispose(dlg, app)
        item_id = con.execute("SELECT id FROM items WHERE code LIKE 'AUDIT-REORDER-%' ORDER BY id LIMIT 1").fetchone()[0]
        pos.quick_card.open(item_id, QRect(40, 120, 300, 40))
        _capture_checked(pos.quick_card, app, out, f"dlg_item_quick_card_{tag}", report, dialog=True,
                         screen_h=screen_h)
        pos.quick_card.hide()
    finally:
        for kind, info in saved:
            drafts.delete(con, session.user, info.id, kind, info.version)
        pos.drafts.refresh_badge()
        form.drafts.refresh_badge()
        purchases.back_to_list()


def _capture_purchase_returns(win, session, app, out, tag, report, screen_h):
    from morv.infra import purchasing, settings
    from morv.infra.purchasing import PurchaseLine
    from morv.ui.purchase_return_dialogs import PurchaseReturnDialog

    con = session.con
    previous = settings.get(con, "tax.enabled", "0")
    try:
        item_ids = [r[0] for r in con.execute("SELECT id FROM items WHERE kind='tire' ORDER BY id LIMIT 5")]
        if len(item_ids) != 5:
            raise RuntimeError("audit: five tire items are required")
        for enabled in (False, True):
            settings.put(con, "tax.enabled", str(int(enabled)))
            name = f"مورد مراجعة المرتجع {tag} {int(enabled)}"
            next_id = con.execute("SELECT coalesce(max(id),0)+1 FROM suppliers").fetchone()[0]
            sid = con.execute("INSERT INTO suppliers (name,name_norm,mobile) VALUES (?,?,?)",
                              (name, name, f"019{next_id:08d}")).lastrowid
            tax = dict(input_tax_rate=1400, input_tax_deductible=True) if enabled else {}
            invoice = purchasing.post_invoice(
                con, session.user, request_key=f"audit-preturn-{tag}-{enabled}", supplier_id=sid,
                supplier_invoice_no=f"AUDIT-{tag}-{enabled}", invoice_date="2026-11-01",
                lines=[PurchaseLine(i, 3, 100000, "2324", **tax) for i in item_ids])
            dlg = PurchaseReturnDialog(session, sid, name, win, invoice_id=invoice.id)
            try:
                dlg.date.setText("2026-11-28")
                dlg.reason.setText("عيب تصنيع")
                dlg.model.setData(dlg.model.index(0, dlg.model.QTY), 2)
                dlg.model.setData(dlg.model.index(1, dlg.model.QTY), 1)
                dlg.settlement_mode.setCurrentIndex(dlg.settlement_mode.findData("book"))
                dlg.show()
                _settle(app)
                mode = "vat" if enabled else "legacy"
                # A real five-line draft must keep a usable table even on short screens.
                minimum_rows = 3 if dlg.height() >= 680 else 1
                if dlg.view.viewport().height() < minimum_rows * dlg.view.rowHeight(0):
                    raise RuntimeError("audit: document metadata or totals crowd out the purchase return table")
                if (dlg.scroll is not None or not dlg.post_btn.isEnabled()
                        or not dlg.screen().availableGeometry().contains(dlg.frameGeometry())
                        or dlg.view.horizontalScrollBar().isVisible() or _clipped_buttons(dlg)):
                    raise RuntimeError("audit: purchase return controls or dialog bounds are clipped")
                _capture_checked(dlg, app, out, f"dlg_purchase_return_{mode}_{tag}", report,
                                 dialog=True, screen_h=screen_h)
            finally:
                dlg.close()
                dlg.deleteLater()
                _settle(app)
    finally:
        settings.put(con, "tax.enabled", previous)


def _capture_vat_report(win, app, out, tag, report):
    from datetime import date

    from morv.ui.reports_page import CUSTOM

    win.go_key("reports")
    _settle(app)
    page = win.stack.currentWidget()
    previous_report = page.report_combo.currentIndex()
    previous_filter = page.filter_key
    previous_from, previous_to = page.from_edit.text(), page.to_edit.text()
    try:
        today = date.today().isoformat()
        page.from_edit.setText(min("2026-11-01", today))
        page.to_edit.setText(max("2026-11-28", today))
        page.set_filter(CUSTOM)
        page.report_combo.setCurrentIndex(page.report_combo.findData("vat"))
        _settle(app)
        if (page.table is None or page.table.key != "vat"
                or not page.account_combo.isHidden() or not page.compare_box.isHidden()
                or not page.export_pdf_btn.isEnabled() or not page.export_csv_btn.isEnabled()):
            raise RuntimeError("audit: VAT report or export controls unavailable")
        _capture_checked(win, app, out, f"page_reports_vat_{tag}", report)
        from morv.infra.shop import Shop
        from morv.ui import report_export
        sample = Shop(name="مورف للإطارات", phone="01000000000", tax_registered=True, tax_id="123-456-789")
        image = report_export.preview_image(page.table, shop=sample, printed_at="2026-11-28 19:45",
                                            operator="المدير")
        if not image.save(str(out / f"print_report_vat_{tag}.png")):
            raise RuntimeError("audit: could not save report print preview")
    finally:
        page.from_edit.setText(previous_from)
        page.to_edit.setText(previous_to)
        page.set_filter(previous_filter)
        page.report_combo.setCurrentIndex(previous_report)
        _settle(app)


def _capture_whole_report(win, app, out, tag, report, key, seed, end="2026-12-01", group="", compare=False,
                          variant=""):
    """One report on its own fake ledger: top/mid/end scroll and the print preview.

    `variant` only renames the scratch db file and the screenshot files, for two seeds of the same report
    key that must not collide or overwrite each other's images (e.g. tax off vs on).
    """
    from morv.infra import users
    from morv.infra.db.bootstrap import open_main_db
    from morv.ui.reports_page import CUSTOM, ReportsPage
    from morv.ui.session import Session
    from morv.ui.widgets import dispose
    from tools.seed_fake import seed_activity

    win.go_key("reports")
    _settle(app)
    size = win.stack.currentWidget().size()
    path = Path(os.environ["MORV_DATA_DIR"]) / f"{key}{'_' + variant if variant else ''}_audit.db"
    con = open_main_db(path)
    page = None
    try:
        admin = users.create_user(con, None, "sheetadmin", "المدير", "Admin12345", "manager")
        seed_activity(con, admin, 12, 15)
        seed(con, admin)
        page = ReportsPage(Session(con, users.get_user(con, admin.id)))
        page.resize(size)
        page.show()
        page.from_edit.setText("2026-01-01")
        page.to_edit.setText(end)
        page.set_filter(CUSTOM)
        page.report_combo.setCurrentIndex(page.report_combo.findData(key))
        if group:
            page.account_combo.setCurrentIndex(page.account_combo.findData(group))
        if compare:
            page.compare_box.setChecked(True)
        _settle(app)
        if page.table is None or page.table.key != key:
            raise RuntimeError(f"audit: {key} unavailable")
        name = f"{key}_{group}{'_compare' if compare else ''}_{variant}".rstrip("_")
        bar = page.view.verticalScrollBar()
        for part, value in (("top", 0), ("mid", bar.maximum() // 2), ("end", bar.maximum())):
            bar.setValue(value)
            _capture_checked(page, app, out, f"page_reports_{name}_{part}_{tag}", report)
        from morv.infra.shop import Shop
        from morv.ui import report_export
        sample = Shop(name="مورف للإطارات", phone="01000000000", tax_registered=True, tax_id="123-456-789")
        image = report_export.preview_image(page.table, shop=sample, printed_at="2026-12-01 19:45", operator="المدير")
        if not image.save(str(out / f"print_report_{name}_{tag}.png")):
            raise RuntimeError(f"audit: could not save {key} print preview")
    finally:
        if page is not None:
            dispose(page, app)
        con.close()
        for suffix in ("", "-wal", "-shm"):
            Path(str(path) + suffix).unlink(missing_ok=True)


def _post_audit_entries(con, admin, entries, source="audit"):
    from morv.infra import ledger
    from morv.infra.db.connection import transaction
    for n, (debit, credit, amount) in enumerate(entries, start=1):
        with transaction(con):
            ledger.post_entry(con, admin, "2026-11-20", source, 9000 + n, "قيد تدقيق وهمي",
                              [(debit, amount, 0), (credit, 0, amount)])


def _seed_balance_sheet(con, admin):
    from morv.infra import treasury
    a = treasury.add_partner(con, admin, "أحمد")
    b = treasury.add_partner(con, admin, "بهاء")
    _post_audit_entries(con, admin, (
        ("1110", a.capital_account, 300_000), ("1110", b.capital_account, 200_000), ("1110", "3200", 80_000),
        ("1110", "3250", 20_000), ("1110", "3500", 25_000), ("2310", "1110", 3_000),
        (a.account, "1110", 40_000), ("1110", b.account, 25_000)))


def _seed_cash_flow(con, admin):
    from morv.infra import treasury
    a = treasury.add_partner(con, admin, "أحمد")
    treasury.post_movement(con, admin, request_key="audit-cf-cap-1", kind="partner_capital", amount=300_000,
                           memo="رأس مال", money_account="1210", partner_id=a.id, movement_date="2026-11-18")
    treasury.post_movement(con, admin, request_key="audit-cf-fee-1", kind="expense", amount=1_500, memo="رسوم",
                           money_account="1210", other_account="5260", movement_date="2026-11-19")
    treasury.post_movement(con, admin, request_key="audit-cf-wd-1", kind="partner_withdrawal", amount=40_000,
                           memo="سحب", money_account="1110", partner_id=a.id, movement_date="2026-11-20",
                           confirmed=True)
    _post_audit_entries(con, admin, (("1120", "1110", 4_000),))     # an unclassified custody movement


def _seed_deposits(con, admin):
    from morv.infra import customer_deposits
    docs = []
    for n in range(10):
        name = f"عميل عربون {n + 1}"
        cid = con.execute("INSERT INTO customers (name, name_norm, mobile, credit_limit) VALUES (?,?,?,0) RETURNING id",
                          (name, name, f"01000001{n:03d}")).fetchone()[0]
        for kind, amount, day, method in (("deposit", 90_000 + n * 7_000, "2026-11-02", "cash"),
                                          ("deposit", 25_000, "2026-11-09", "transfer"),
                                          ("refund", 15_000 + n * 1_000, "2026-11-15", "cash")):
            docs.append(customer_deposits.post_document(con, admin, request_key=f"audit-dep-{n}-{kind}-{amount}",
                                                         customer_id=cid, kind=kind, amount=amount, method=method,
                                                         doc_date=day))
    customer_deposits.reverse_document(con, admin, request_key="audit-dep-rev-01", document_id=docs[2].id,
                                       reason="خطأ إدخال")


def _seed_inventory(con, admin):
    from morv.infra import stock_adjustments as sa
    con.execute("UPDATE items SET min_qty = coalesce((SELECT sum(qty_on_hand) FROM stock_lots WHERE item_id = items.id), 0) + "
                "2 + id % 5 WHERE id % 3 = 0 AND kind IN ('tire', 'battery')")
    lots = con.execute("SELECT item_id, min(id) FROM stock_lots GROUP BY item_id ORDER BY item_id LIMIT 4").fetchall()
    for n, (item, lot) in enumerate(lots):
        adj = sa.post_adjustment(con, admin, request_key=f"audit-sa-{n:05d}", adjust_date="2026-11-2" + str(n),
                                 reason="فرق جرد وهمي بسبب عد خاطئ في الرف",
                                 lines=[sa.AdjustLine(item, "gain", 1 + n, source_lot_id=lot)])
        if n == 0:
            sa.reverse_adjustment(con, admin, request_key="audit-sar-0001", adjustment_id=adj.id, reason="عكس وهمي")


def _seed_bank(con, admin):
    from morv.infra import bank_reconciliation as br
    _post_audit_entries(con, admin, (("1210", "3250", 500_000), ("1220", "3250", 90_000), ("1230", "3250", 40_000)))
    first = br.reconcile(con, admin, request_key="audit-br-key-01", account="1210", statement_date="2026-11-21",
                         statement_balance=500_000, expected_program=br.program_balance(con, "1210", "2026-11-21"),
                         reference="كشف البنك رقم 2026-11")
    br.cancel(con, admin, request_key="audit-br-cancel1", reconciliation_id=first.id, memo="أُدخل الكشف بتاريخ خاطئ")
    br.reconcile(con, admin, request_key="audit-br-key-02", account="1210", statement_date="2026-11-25",
                 statement_balance=497_500, expected_program=br.program_balance(con, "1210", "2026-11-25"),
                 memo="رسوم بنكية وعمولات خدمات لم تُسجَّل بعد في دفاتر المحل وتحتاج متابعة")
    br.reconcile(con, admin, request_key="audit-br-key-03", account="1220", statement_date="2026-11-25",
                 statement_balance=90_000, expected_program=br.program_balance(con, "1220", "2026-11-25"))
    br.reconcile(con, admin, request_key="audit-br-key-04", account="1230", statement_date="2026-11-26",
                 statement_balance=40_000, expected_program=br.program_balance(con, "1230", "2026-11-26"))


def _seed_distributions(con, admin):
    from morv.infra import cash_closing, period_lock, profit, treasury
    a = treasury.add_partner(con, admin, "أحمد")
    b = treasury.add_partner(con, admin, "بهاء")
    _post_audit_entries(con, admin, (("1110", "4110", 400_000),))
    book = cash_closing.book_snapshot(con)[1]
    cash_closing.close_day(con, admin, request_key="audit-close-0001", closing_date="2026-11-20", counted=book,
                           expected_book=book)
    period_lock.lock_period(con, admin, request_key="audit-lock-0001", through_date="2026-11-20")
    profit.set_shares(con, admin, request_key="audit-shares-001", effective_from="2026-01-01",
                      shares=[(a.id, 6000), (b.id, 4000)], memo="محضر حصص وهمي")
    profit.set_reserve_bp(con, admin, 1000)
    first = profit.distribute(con, admin, request_key="audit-dist-0001", through_date="2026-11-20", amount=90_000,
                              memo="توزيع")
    profit.reverse_distribution(con, admin, request_key="audit-rev-00001", distribution_id=first.id, memo="تصحيح")
    profit.distribute(con, admin, request_key="audit-dist-0002", through_date="2026-11-20", amount=60_000,
                      memo="توزيع ثانٍ")


def _capture_balance_sheet(win, app, out, tag, report):
    _capture_whole_report(win, app, out, tag, report, "balance_sheet", _seed_balance_sheet)


def _capture_cash_flow(win, app, out, tag, report):
    _capture_whole_report(win, app, out, tag, report, "cash_flow", _seed_cash_flow)


def _seed_profit(con, admin):
    """Brands, sizes, a named customer, a return and a December sale so every grouping has rows."""
    from morv.infra import sale_returns
    for n, (item,) in enumerate(con.execute("SELECT id FROM items WHERE kind = 'tire' ORDER BY id LIMIT 6").fetchall()):
        con.execute("UPDATE items SET brand = ? WHERE id = ?", (("Michelin", "Pirelli", "Bridgestone")[n % 3], item))
        con.execute("INSERT OR REPLACE INTO item_attrs (item_id, field_key, value) VALUES (?, 'size', ?)",
                    (item, ("205/55R16", "195/65R15")[n % 2]))
    from morv.core.sales_rules import Payment
    from morv.infra import sales
    from morv.infra.sales import SaleLineIn
    cust = con.execute("INSERT INTO customers (name,name_norm,mobile,credit_limit) VALUES "
                       "('عميل وهمي','عميل وهمي','01000000011',50000000) RETURNING id").fetchone()[0]
    item, price = con.execute("SELECT i.id, i.price_retail FROM items i JOIN stock_lots l ON l.item_id = i.id "
                              "WHERE i.kind = 'tire' AND l.qty_on_hand >= 3 ORDER BY i.id LIMIT 1").fetchone()
    sale = sales.post_sale(con, admin, request_key="audit-prof-sale1", customer_id=cust, lines=[SaleLineIn(item, 3, price)],
                           payments=[Payment("credit", 3 * price)], sale_date="2026-11-20")
    line = con.execute("SELECT id FROM sale_lines WHERE sale_id = ?", (sale.id,)).fetchone()[0]
    sale_returns.post_return(con, admin, request_key="audit-prof-ret1", sale_id=sale.id,
                             lines=[sale_returns.ReturnLineIn(line, 1, "sound")], reason="عيب في الصنف",
                             return_date="2026-11-25")


def _seed_tradein(con, admin):
    """A trade-in invoice priced at a loss on the new item, so the breakeven columns actually render.

    seed_activity only stocks tire items, so a battery (what old goods trade-ins model) is created here.
    """
    from morv.core.old_goods import TradeIn
    from morv.core.sales_rules import Payment
    from morv.infra import items, purchasing, sales
    from morv.infra.items import Item
    from morv.infra.purchasing import PurchaseLine
    from morv.infra.sales import SaleLineIn
    supplier = con.execute("INSERT INTO suppliers (name, name_norm, mobile) VALUES "
                           "('مورد بطاريات','مورد بطاريات','01000000099') RETURNING id").fetchone()[0]
    # kind="accessory" (not "battery"): an old-goods TradeIn's own category="battery" is unrelated to the new
    # item's kind, and accessory items need no battery-specific attributes (voltage, CCA, ...).
    item = items.create(con, admin, Item(
        None, "accessory", "AUDIT-BT-001", "بطارية تجريبية 60 أمبير", brand="Audit",
        price_retail=12000, price_wholesale=11000, price_super=10000)).id
    purchasing.post_invoice(con, admin, request_key="audit-tradein-buy1", supplier_id=supplier,
                            supplier_invoice_no="AUD-1", invoice_date="2026-09-01",
                            lines=[PurchaseLine(item, 5, 6000)])
    price = 5500                                         # sold under its own 6,000-piastre cost: an open loss
    sales.post_sale(con, admin, request_key="audit-tradein-sale1", customer_id=None, sale_date="2026-11-20",
                    lines=[SaleLineIn(item, 1, price)],
                    payments=[Payment("cash", price - 2000, received=price - 2000)],
                    trade_ins=[TradeIn("battery", "بطارية قديمة", 1, 2000)])


def _seed_tradein_taxed(con, admin):
    from morv.infra import settings
    _seed_tradein(con, admin)
    settings.put(con, "tax.enabled", "1")            # surfaces the conditional tax-inclusive breakeven column


def _capture_tradein_report(win, app, out, tag, report):
    end = date.today().isoformat()
    _capture_whole_report(win, app, out, tag, report, "tradein_profitability", _seed_tradein, end, variant="notax")
    _capture_whole_report(win, app, out, tag, report, "tradein_profitability", _seed_tradein_taxed, end, variant="vat")
    for choice in ("with", "without"):                   # the filter changes which columns exist
        _capture_whole_report(win, app, out, tag, report, "tradein_profitability", _seed_tradein_taxed, end,
                              choice, variant="vat")


def _seed_installments(con, admin):
    from tools.bench_reports import seed_installments
    seed_installments(con, 40)


def _seed_purchases(con, admin):
    """Thirty invoices over fifty fake suppliers with returns, and one reversal dated today."""
    from morv.infra import purchase_returns
    from tools.bench_reports import seed_purchases
    seed_purchases(con, admin, 30)
    first = con.execute("SELECT id FROM purchase_returns ORDER BY id LIMIT 1").fetchone()[0]
    purchase_returns.reverse_return(con, admin, request_key="audit-pret-rev1", return_id=first, reason="رفض المورد")


def _capture_purchase_reports(win, app, out, tag, report):
    end = date.today().isoformat()
    for group in ("supplier", "item", "brand"):
        _capture_whole_report(win, app, out, tag, report, "purchases", _seed_purchases, end, group)
    _capture_whole_report(win, app, out, tag, report, "purchases", _seed_purchases, end, "item", True)
    for key in ("purchase_returns", "supplier_performance"):
        _capture_whole_report(win, app, out, tag, report, key, _seed_purchases, end)


def _seed_overview(con, admin):
    """Credit sales with receipts and returns, expenses, cash closings, a partner and supplier purchases."""
    from morv.infra import treasury
    from tools.bench_reports import seed_dimensions, seed_installments, seed_purchases
    seed_dimensions(con, admin, 40)
    seed_purchases(con, admin, 30)
    seed_installments(con, 20)
    treasury.add_partner(con, admin, "شريك وهمي")


def _capture_overview_reports(win, app, out, tag, report):
    """The older catalogue reports that no phase captured yet, on one shared fake ledger shape."""
    end = date.today().isoformat()
    for key in ("income", "trial", "journal", "ledger", "partner", "suspended", "vat", "vat_differences", "daily_sales",
                "stock_valuation", "slow_moving", "credit_aging", "aging", "suppliers", "supplier_aging", "collections",
                "expenses", "cash_count_history", "item_card"):
        _capture_whole_report(win, app, out, tag, report, key, _seed_overview, end)


def _capture_installment_contract(win, session, app, out, tag, report, screen_h):
    from morv.core.sales_rules import Payment
    from morv.infra import installment_clauses, installment_view, installments, sales, shop
    from morv.infra.sales import SaleLineIn
    from morv.ui import print_doc, printing
    from morv.ui.installment_clause_dialog import ClauseDialog
    from morv.ui.whatsapp_receipt_dialogs import InstallmentReceiptsDialog
    from morv.ui.widgets import dispose

    con, by = session.con, session.user
    customer = con.execute("SELECT id FROM customers WHERE active=1 AND coalesce(national_id,'')='' "
                           "ORDER BY id LIMIT 1").fetchone()[0]
    item = con.execute("SELECT id FROM items WHERE kind='service' AND active=1 ORDER BY id LIMIT 1").fetchone()[0]
    con.execute("UPDATE customers SET credit_limit=max(credit_limit, 10000000) WHERE id=?", (customer,))
    sale = sales.post_sale(con, by, request_key=f"audit-installment-{tag}", customer_id=customer,
                          lines=[SaleLineIn(item, 1, 200000)], payments=[Payment("installment", 200000)],
                          sale_date=date.today().isoformat())
    page = win.pages["installments"]
    page.open_form_for_sale(sale.id)
    form = page.form_page
    form.national_id.setText("29001011201234")
    # Match the owner's twelve-clause layout case with synthetic, non-contractual text.
    clauses = tuple(f"نص تجريبي للبند {i} لاختبار قياس التفاف النص ووضوح الطباعة "
                    "وتوزيع مساحة البيانات والتوقيعات في المستند المطبوع."
                    for i in range(1, 13))
    form._set_clauses(installment_clauses.ClauseSet(clauses=clauses))
    form.clause_control.refresh()
    _capture_checked(win, app, out, f"page_installment_contract_{tag}", report, stable_table=form.view)
    dialog = ClauseDialog(win, form.clauses, form._set_clauses)
    try:
        dialog.show()
        _capture_checked(dialog, app, out, f"dlg_installment_clauses_{tag}", report,
                         dialog=True, screen_h=screen_h)
    finally:
        dispose(dialog, app)
    form.post()
    if form.posted is None:
        raise RuntimeError("audit: installment contract was not posted")
    contract = installment_view.get_contract(con, form.posted.id)
    identity = print_doc.a4_identity(shop.load(con))
    for name, doc in (("contract", printing.installment_contract_document(contract)),
                      ("schedule", printing.installment_schedule_document(contract)),
                      ("bundle", printing.installment_contract_document(contract, combined=True))):
        shape = print_doc.SHAPES["a4"]
        count = print_doc.preview_page_count(identity, doc, shape)
        if doc.agreement and doc.agreement.clauses:
            width, height = print_doc.content_px(shape)
            body, _, body_h = print_doc._page_documents(identity, doc, shape, width, height)
            clause = body.find("نص تجريبي للبند")
            if clause.isNull():
                raise RuntimeError("audit: first agreement clause is missing")
            size = clause.charFormat().fontPointSize()
            if size not in print_doc.CLAUSE_FONT_SIZES:
                raise RuntimeError(f"audit: agreement clause font out of bounds: {size}")
            print(f"MORV-440-CLAUSES {tag} {name}: {size}pt, body={body_h:.2f}", flush=True)
        print(f"MORV-440-PRINT {tag} {name}: {count} pages", flush=True)
        print_doc.write_pdf(identity, doc, str(out / f"installment_{name}_{tag}.pdf"))
        for index in range(count):
            image = print_doc.preview_image(identity, doc, shape, page_index=index)
            if not image.save(str(out / f"installment_{name}_{tag}_p{index + 1}.png")):
                raise RuntimeError("audit: failed saving printed page")
        preview = printing.PrintPreview(win, identity, doc, allow_export=True)
        try:
            preview.show()
            _capture_checked(preview, app, out, f"dlg_installment_{name}_print_{tag}", report,
                             dialog=True, screen_h=screen_h)
        finally:
            dispose(preview, app)
    payment = installments.collect_payment(con, by, request_key=f"audit-payment-{tag}", contract_id=contract.id,
                                           amount=5000, method="cash")
    history = InstallmentReceiptsDialog(session, contract.id, win)
    try:
        history.show()
        history.tabs.setCurrentIndex(1)
        _settle(app)
        history.view.columns.reflow()
        from PySide6.QtCore import Qt
        from PySide6.QtTest import QTest
        index = history.model.index(0, 0)
        history.view.scrollTo(index)
        point = history.view.visualRect(index).center()
        if not history.view.viewport().rect().contains(point) or history.view.indexAt(point) != index:
            raise RuntimeError("audit: posted receipt row cannot be clicked")
        QTest.mouseClick(history.view.viewport(), Qt.MouseButton.LeftButton, pos=point)
        _capture_checked(history, app, out, f"dlg_installment_payment_history_{tag}", report,
                         dialog=True, screen_h=screen_h)
        if history.selected() is None or history.selected().id != payment.id:
            raise RuntimeError("audit: posted receipt is missing from the history")
        history.tabs.setCurrentIndex(0)
        _settle(app)
        _capture_checked(history, app, out, f"dlg_installment_statement_{tag}", report,
                         dialog=True, screen_h=screen_h)
        history.tabs.setCurrentIndex(1)
        receipt = installment_view.payment_receipt(con, by, payment.id)
        preview = printing.PrintPreview(win, print_doc.receipt_identity(shop.load(con)),
                                        printing.receipt_document(receipt), allow_export=True)
        try:
            preview.show()
            _capture_checked(preview, app, out, f"dlg_installment_payment_receipt_{tag}", report,
                             dialog=True, screen_h=screen_h)
        finally:
            dispose(preview, app)
    finally:
        dispose(history, app)
    page.back_to_list()


def _capture_installment_reports(win, app, out, tag, report):
    end = date.today().isoformat()
    for key in ("installment_expected", "installment_efficiency", "installment_late", "installment_interest"):
        _capture_whole_report(win, app, out, tag, report, key, _seed_installments, end)


def _capture_profit_reports(win, app, out, tag, report):
    end = date.today().isoformat()
    for group in ("item", "brand", "size", "customer"):
        _capture_whole_report(win, app, out, tag, report, "sales_profit", _seed_profit, end, group)
    _capture_whole_report(win, app, out, tag, report, "sales_profit", _seed_profit, end, "brand", True)
    _capture_whole_report(win, app, out, tag, report, "returns", _seed_profit, end)


def _capture_inventory_reports(win, app, out, tag, report):
    for key in ("reorder_level", "top_items", "dot_ages", "inventory_turnover", "count_variances"):
        _capture_whole_report(win, app, out, tag, report, key, _seed_inventory, date.today().isoformat())


def _capture_deposit_balances(win, app, out, tag, report):
    _capture_whole_report(win, app, out, tag, report, "deposit_balances", _seed_deposits, date.today().isoformat())


def _capture_bank_reconciliations(win, app, out, tag, report):
    _capture_whole_report(win, app, out, tag, report, "bank_reconciliations", _seed_bank, date.today().isoformat())


def _capture_partner_distributions(win, app, out, tag, report):
    _capture_whole_report(win, app, out, tag, report, "partner_distributions", _seed_distributions,
                          date.today().isoformat())


def _capture_vat_print_preview(win, app, out, tag, report, screen_h):
    from morv.ui.printing import PrintPreview
    from tools.print_samples import _shop, _vat_sale

    dlg = PrintPreview(win, _shop(), _vat_sale(False))
    try:
        dlg.show()
        _settle(app)
        if (dlg.preview_area.verticalScrollBar().maximum()
                or dlg.preview_area.horizontalScrollBar().maximum()):
            raise RuntimeError("audit: fitted VAT sheet unexpectedly requires scrolling")
        _capture_checked(dlg, app, out, f"dlg_vat_print_preview_{tag}", report,
                         dialog=True, screen_h=screen_h)
    finally:
        dlg.close()
        dlg.deleteLater()
        _settle(app)


def _capture_item_cards(win, session, app, out, tag, report, screen_h):
    """Capture the item card for every kind (add mode) and measure how much of it needs scrolling."""
    from morv.core import item_kinds
    from morv.ui.inventory_page import ItemDialog

    for kind in item_kinds.KEYS:
        dlg = ItemDialog(session, None, win)
        try:
            dlg.set_kind(kind)
            dlg.show()
            _settle(app)
            name = f"dlg_item_card_{kind}_{tag}"
            _capture_checked(dlg, app, out, name, report, dialog=True, screen_h=screen_h)
            bar = dlg.scroll.verticalScrollBar()
            report["dialogs"][name]["scroll_range"] = bar.maximum()
            report["dialogs"][name]["content_height"] = dlg.scroll.widget().height()
            fold = getattr(dlg, "fold_toggle", None)
            if kind == "tire" and fold is not None:
                fold.setChecked(True)
                _settle(app)
                _capture_checked(dlg, app, out, f"dlg_item_card_tire_extras_{tag}", report, dialog=True,
                                 screen_h=screen_h)
        finally:
            dlg.close()
            dlg.deleteLater()
            _settle(app)


def _capture_item_vat(win, session, app, out, tag, report, screen_h):
    from morv.infra import items, settings
    from morv.ui.inventory_page import ItemDialog

    con = session.con
    old_enabled = settings.get(con, "tax.enabled", "0")
    try:
        settings.put(con, "tax.enabled", "1")
        for kind, code in (("tire", "AUDIT-SEARCH-0"), ("battery", "AUDIT-SEARCH-3"),
                           ("service", "AUDIT-SEARCH-4")):
            item_id = con.execute("SELECT id FROM items WHERE code=?", (code,)).fetchone()[0]
            dlg = ItemDialog(session, items.get(con, item_id), win)
            try:
                dlg.show()
                _settle(app)
                if dlg.fold_toggle is not None:
                    dlg.fold_toggle.setChecked(True)       # tax controls live in the extra-data section
                    _settle(app)
                dlg.tax_treatment.setCurrentIndex(dlg.tax_treatment.findData("special"))
                _settle(app)
                if (dlg.kind != kind or not dlg.tax_treatment.isVisible()
                        or not dlg.tax_rate.isVisible()):
                    raise RuntimeError(f"audit: missing item VAT controls for {kind}")
                dlg.scroll.ensureWidgetVisible(dlg.tax_rate)
                _capture_checked(dlg, app, out, f"dlg_item_vat_{kind}_standard_{tag}", report,
                                 dialog=True, screen_h=screen_h)
                dlg.tax_treatment.setCurrentIndex(dlg.tax_treatment.findData("exempt"))
                _settle(app)
                if not dlg.tax_rate.isHidden():
                    raise RuntimeError(f"audit: item VAT rate not hidden for {kind}")
                dlg.scroll.ensureWidgetVisible(dlg.tax_treatment)
                _capture_checked(dlg, app, out, f"dlg_item_vat_{kind}_exempt_{tag}", report,
                                 dialog=True, screen_h=screen_h)
            finally:
                dlg.close()
                dlg.deleteLater()
                _settle(app)
    finally:
        settings.put(con, "tax.enabled", old_enabled)


def _capture_purchase_vat(win, page, session, supplier_records, app, out, tag, report, screen_h):
    """Populate an isolated draft in the real purchase workspace, without posting."""
    from morv.infra import settings
    from morv.ui.purchases_page import PurchaseForm
    from morv.ui.suppliers_page import SupplierDialog

    con = session.con
    old_enabled = settings.get(con, "tax.enabled", "0")
    old_rate = settings.get(con, "tax.rate", "1400")
    form = None
    stack = page.invoice_stack
    if page.form_page is not None or page.currentWidget() is not page.list_page:
        raise RuntimeError("audit: purchase VAT requires the idle invoice list")
    try:
        settings.put(con, "tax.enabled", "1")
        settings.put(con, "tax.rate", "1400")
        form = PurchaseForm(session, page)
        stack.addWidget(form)
        page.setCurrentWidget(form)
        _settle(app)
        if page.currentWidget() is not form or not form.isVisible():
            raise RuntimeError("audit: purchase VAT draft is not the visible invoice form")
        items = con.execute(
            "SELECT id, kind, name FROM items WHERE code IN ('AUDIT-SEARCH-0','AUDIT-SEARCH-3') "
            "ORDER BY code").fetchall()
        if len(items) != 2:
            raise RuntimeError("audit: missing VAT purchase examples")
        for item_id, kind, name in items:
            form._add_row(item_id, kind, name)
            row = form._rows[-1]
            row["cost_edit"].setText("1000")
            if kind == "tire":
                row["dot_edit"].setText("2324")
        for mode, supplier in zip(("exclusive", "inclusive"), supplier_records, strict=True):
            form._pick_supplier(supplier.id, supplier.name, supplier.mobile)
            for amount, freight in (("0", "no_freight"), ("100", "freight")):
                form.ship.setText(amount)
                _settle(app)
                expected_tax = "280.00" if mode == "exclusive" else "245.62"
                # Freight is untaxed in this fixture; two lines of 1000 each.
                if (form.vat_mode.currentData() != mode or form.vat_mode.isHidden() or form.tax_row.isHidden()
                        or expected_tax not in form.tax.text()
                        or form.freight_basis_field.isHidden() != (amount == "0")):
                    raise RuntimeError(f"audit: wrong purchase VAT state {mode}/{freight}")
                workspace = form.invoice_layout
                area = workspace.summary_area if workspace.columns == 2 else workspace.primary_area
                area.verticalScrollBar().setValue(0)
                _capture_checked(win, app, out, f"form_purchase_vat_{mode}_{freight}_{tag}", report)
                # A stacked or short layout may put the summary below the initial viewport.
                area.ensureWidgetVisible(form.freight_basis_field if amount != "0" else form.ship)
                _capture_checked(win, app, out, f"form_purchase_vat_{mode}_{freight}_summary_{tag}", report)
        form.extra_toggle.setChecked(True)
        form.vat_details_btn.click()
        _settle(app)
        panel = form._vat_details
        if panel is None or len(panel.editors) != 2 or not panel.isVisibleTo(form) or panel.window() is not win:
            raise RuntimeError("audit: missing inline VAT line editors")
        form.invoice_layout.primary_area.ensureWidgetVisible(panel)
        _capture_checked(win, app, out, f"form_purchase_vat_details_{tag}", report)
        panel.scroll.ensureWidgetVisible(panel.editors[-1][2])
        _capture_checked(win, app, out, f"form_purchase_vat_detail_lines_{tag}", report)
        form._close_vat_details()
        form.party_tabs.show_details(False)
        # The registered supplier opens expanded; scroll to the real VAT controls.
        dlg = SupplierDialog(session, supplier_records[0], win)
        try:
            dlg.show()
            _settle(app)
            if not dlg.more.isChecked() or not dlg.vat_fields.prices.isVisible():
                raise RuntimeError("audit: missing expanded supplier VAT fields")
            _capture_checked(dlg, app, out, f"dlg_supplier_expanded_{tag}", report,
                             dialog=True, screen_h=screen_h)
            dlg.scroll.ensureWidgetVisible(dlg.vat_fields.prices)
            _capture_checked(dlg, app, out, f"dlg_supplier_vat_{tag}", report,
                             dialog=True, screen_h=screen_h)
        finally:
            dlg.close()
            dlg.deleteLater()
    finally:
        # Only the audit-owned temporary draft is discarded. No invoice is posted,
        # no production discard confirmation is bypassed, and later shots are untaxed.
        if form is not None:
            page.setCurrentWidget(page.list_page)
            stack.removeWidget(form)
            form.deleteLater()
        settings.put(con, "tax.enabled", old_enabled)
        settings.put(con, "tax.rate", old_rate)
        _settle(app)


def _scroll_metrics(dlg) -> dict:
    """Why a modal shows a scrollbar: the label height Qt asked for against the viewport it got."""
    from PySide6.QtWidgets import QLabel
    labels = [{"text": label.text()[:40], "width": label.width(), "height": label.height(),
               "size_hint_h": label.sizeHint().height(), "for_width_h": label.heightForWidth(label.width())}
              for label in dlg.findChildren(QLabel) if label.wordWrap() and label.isVisible()]
    body = dlg.scroll.widget()
    return {"vbar_visible": dlg.scroll.verticalScrollBar().isVisible(), "viewport_h": dlg.scroll.viewport().height(),
            "body_h": body.height(), "body_hint_h": body.sizeHint().height(),
            "body_min_hint_h": body.minimumSizeHint().height(), "dialog_h": dlg.height(),
            "dialog_max_h": dlg.maximumHeight(), "labels": labels}


def _capture_guidance(win, app, out, tag, report, screen_h):
    """Capture the central guidance dialogs and the old plain confirmation, with scroll measurements."""
    from morv.core.guidance import Fact, Guidance
    from morv.ui.guidance_dialog import GuidanceDialog
    from morv.ui.modal import Confirm

    stock = Guidance("error", "تعذّر اعتماد الفاتورة", "الكمية المتاحة غير كافية", subject="بطارية تجريبية 70 أمبير",
                     facts=(Fact("المتاح", "2"), Fact("المطلوب", "3"), Fact("العجز", "1", True)),
                     action="خفّض الكمية إلى 2 أو استلم مخزونًا إضافيًا.", primary_label="مراجعة الكمية")
    cash = Guidance("warning", "تأكيد حركة الخزينة", "رصيد الصندوق غير كافٍ", summary="تحويل داخلي إلى «بنك التحويلات»",
                    facts_layout="rows",
                    facts=(Fact("الرصيد المتاح", "3,500.00 ج.م"), Fact("المبلغ المطلوب", "5,000.00 ج.م"),
                           Fact("العجز", "1,500.00 ج.م", True)),
                    action="إذا تابعت سيصبح رصيد الصندوق سالبًا. يمكنك العودة لتعديل المبلغ أو اختيار حساب آخر.",
                    primary_label="مراجعة الحركة", proceed_label="متابعة رغم العجز")
    cases = [
        ("guidance_stock", GuidanceDialog(stock, win)),
        ("guidance_stock_long_name", GuidanceDialog(Guidance(
            stock.kind, stock.window_title, stock.headline, subject="إطار سيارة ملاكي راديال بدون كاميرا 205/60R16 92V "
            "موسم صيفي إصدار خاص طويل جدًا لاختبار الالتفاف", facts=stock.facts, action=stock.action,
            primary_label=stock.primary_label), win)),
        ("guidance_cash", GuidanceDialog(cash, win)),
        ("guidance_cash_notes_big", GuidanceDialog(Guidance(
            cash.kind, cash.window_title, cash.headline, summary=cash.summary, facts_layout="rows",
            facts=(Fact("الرصيد المتاح", "123,456,789.00 ج.م"), Fact("المبلغ المطلوب", "223,456,789.00 ج.م"),
                   Fact("العجز", "100,000,000.00 ج.م", True)), action=cash.action, primary_label=cash.primary_label,
            proceed_label=cash.proceed_label, notes=("التاريخ يقع في فترة مُقفلة (آخر إقفال 2026-11-30)",
                                                     "سُجّلت حركة مماثلة من قبل")), win)),
        ("guidance_old_confirm", Confirm("تأكيد الحركة", "• رصيد الحساب الدافع لا يكفي: «الصندوق» رصيده 3,500.00 "
                                         "والمطلوب 5,000.00 والعجز 1,500.00؛ ألغِ واختر حسابًا آخر أو عدّل المبلغ، أو "
                                         "تابع ليصبح الرصيد سالبًا\n\nهل تريد المتابعة؟", win, danger=True)),
        ("restore_draft_confirm", Confirm(
            "فواتير غير مرحّلة", "توجد فاتورة غير مرحّلة. الاستعادة تُغلق البرنامج وتُعيد تشغيله فتضيع مدخلاتها "
            "نهائيًا. هل تريد المتابعة؟", win, danger=True)),
    ]
    for name, dlg in cases:
        try:
            dlg.show()
            _capture_checked(dlg, app, out, f"dlg_{name}_{tag}", report, dialog=True, screen_h=screen_h)
            report["dialogs"][f"dlg_{name}_{tag}"]["scroll"] = _scroll_metrics(dlg)
        finally:
            dlg.close()
            dlg.deleteLater()
            _settle(app)


def _capture_w4(win, app, out, tag, report, screen_h):
    """Capture the shared toast, field error and dangerous confirmation with synthetic content."""
    from PySide6.QtWidgets import QLineEdit
    from morv.ui.modal import Confirm, Modal
    from morv.ui.notifications import notify
    from morv.ui.widgets import field

    toast = notify(win, "تم الحفظ", "تم اعتماد المستند التجريبي بنجاح.")
    try:
        _capture_checked(win, app, out, f"w4_toast_{tag}", report)
    finally:
        toast.dismiss()
    dlg = Modal("التحقق من البيانات", win)
    try:
        amount = field("المبلغ", QLineEdit("100.00"))
        dlg.body.addWidget(amount)
        dlg.body.addWidget(field("المرجع", QLineEdit("TEST-001")))
        amount.set_error("أدخل مبلغًا صحيحًا لا يتجاوز الرصيد المستحق قبل اعتماد العملية المالية.")
        dlg.notice.show_message("يرجى مراجعة البيانات قبل المتابعة.", "warn")
        dlg.add_footer("حفظ", dlg.accept)
        dlg.show()
        _capture_checked(dlg, app, out, f"dlg_w4_validation_{tag}", report,
                         dialog=True, screen_h=screen_h)
    finally:
        dlg.close()
        dlg.deleteLater()
        _settle(app)
    dlg = Confirm("تأكيد العملية", "هل تريد تنفيذ هذه العملية؟", win, danger=True)
    try:
        dlg.show()
        _capture_checked(dlg, app, out, f"dlg_w4_confirm_{tag}", report,
                         dialog=True, screen_h=screen_h)
    finally:
        dlg.close()
        dlg.deleteLater()
        _settle(app)


def _capture_document_workspaces(win, session, app, out, tag, report, screen_h):
    """Exercise actual draft entry, conditional fields, previews and bounded growing rows."""
    from morv.infra import stock_adjustments
    from morv.ui.opening_dialogs import OpeningBalancesDialog
    from morv.ui.stock_adjustment_dialogs import StockAdjustmentDialog
    from morv.ui.widgets import dispose

    stocked = stock_adjustments.stocked_items(session.con)
    stocked = [r for r in stocked if not r[1].startswith("DEF-")]
    stocked_id = next(iid for iid, _code, _name, qty in stocked if qty > 0)
    for state in ("loss", "gain", "review"):
        dlg = StockAdjustmentDialog(session, stocked_id, win)
        try:
            if state == "gain":
                dlg.direction.setCurrentIndex(dlg.direction.findData("gain"))
                dlg.cost.setText("500.00")
            if state == "review":
                dlg.add_line()
                other = next(iid for iid, _code, _name, _qty in stocked if iid != stocked_id)
                dlg.item.setCurrentIndex(dlg.item.findData(other))
                dlg.direction.setCurrentIndex(dlg.direction.findData("gain"))
                dlg.cost.setText("500.00")
                dlg.dot.setText("2324")
                dlg.add_line()
                dlg.review()
                if not dlg.previewed:
                    raise RuntimeError("audit: stock preview failed: " + dlg.notice.text())
            dlg.show()
            _capture_checked(dlg, app, out, f"dlg_draft_stock_{state}_{tag}", report,
                             dialog=True, screen_h=screen_h)
        finally:
            dispose(dlg, app)
    for state in ("entry", "inventory", "review", "many"):
        dlg = OpeningBalancesDialog(session, win)
        try:
            if state == "inventory":
                dlg.kind.setCurrentIndex(dlg.kind.findData("inventory"))
            if state in ("review", "many"):
                count = 30 if state == "many" else 1
                for index in range(count):
                    dlg.kind.setCurrentIndex(dlg.kind.findData("customer" if count > 1 else "account"))
                    if count > 1:
                        dlg.target.setCurrentIndex(index)
                    dlg.amount.setText("100")
                    dlg.add_line()
                dlg.kind.setCurrentIndex(dlg.kind.findData("retained"))
                dlg.amount.setText(str(100 * count))
                dlg.add_line()
                dlg.review()
                if not dlg.previewed:
                    raise RuntimeError("audit: opening preview failed: " + dlg.notice.text())
            dlg.show()
            _capture_checked(dlg, app, out, f"dlg_draft_opening_{state}_{tag}", report,
                             dialog=True, screen_h=screen_h)
        finally:
            dispose(dlg, app)

    from unittest.mock import patch
    from PySide6.QtCore import QItemSelectionModel
    from morv.infra import interest_reversal
    from morv.ui.interest_dialogs import ReverseInterestDialog
    with patch.object(interest_reversal, "reversible", return_value=[(7, "IC-DEMO-7", "2026-10", 12345, "2026-11-01")]):
        dlg = ReverseInterestDialog(session, win)
        try:
            dlg.show()
            _settle(app)
            dlg.view.selectionModel().select(dlg.proxy.index(0, 0),
                QItemSelectionModel.SelectionFlag.ClearAndSelect | QItemSelectionModel.SelectionFlag.Rows)
            dlg.reason.setText("سبب عكس تجريبي — لم يُنفّذ أي ترحيل")
            _capture_checked(dlg, app, out, f"dlg_history_interest_populated_{tag}", report,
                             dialog=True, screen_h=screen_h)
        finally:
            dispose(dlg, app)


def _capture_history_states(win, session, app, out, tag, report, screen_h):
    """Render the three real history dialogs with read-only synthetic histories."""
    from unittest.mock import patch

    from PySide6.QtWidgets import QPushButton

    from morv.infra import customer_deposits, customer_receipts, purchase_returns, stock_adjustments
    from morv.ui.deposit_dialogs import CustomerDocumentsDialog
    from morv.ui.purchase_return_dialogs import SupplierReturnsDialog
    from morv.ui.stock_adjustment_dialogs import AdjustmentsHistoryDialog
    from morv.ui.widgets import dispose

    cid, name = session.con.execute("SELECT id, name FROM customers ORDER BY id LIMIT 1").fetchone()
    cases = (
        ("stock", lambda: AdjustmentsHistoryDialog(session, win), stock_adjustments,
         [(1, "AD-1", "adjustment", "2026-11-01", 0, 100000, "جرد", False),
          (2, "AD-2", "adjustment", "2026-11-02", 0, 100000, "جرد", True)]),
        ("supplier", lambda: SupplierReturnsDialog(session, parent=win), purchase_returns,
         [(1, "PR-1", "return", "2026-11-01", "مورد", 100000, "مرتجع", False),
          (2, "PR-2", "return", "2026-11-02", "مورد", 100000, "مرتجع", True)]),
        ("customer", lambda: CustomerDocumentsDialog(session, cid, name, win), customer_receipts,
         [(1, "RC-1", "receipt", "2026-11-02", "cash", 100000, "", False),
          (2, "RC-2", "receipt", "2026-11-01", "cash", 100000, "", True)]),
    )
    geometry = {}
    for slug, make, source, records in cases:
        for state, rows in (("empty", []), ("populated", records), ("disabled", records)):
            with (
                patch.object(source, "history", return_value=rows),
                patch.object(customer_deposits, "history", return_value=[]),
            ):
                dlg = make()
                try:
                    dlg.show()
                    _settle(app)
                    if state != "empty":
                        from PySide6.QtCore import QItemSelectionModel
                        index = 1 if state == "disabled" else 0
                        dlg.view.selectionModel().select(dlg.proxy.index(index, 0),
                            QItemSelectionModel.SelectionFlag.ClearAndSelect |
                            QItemSelectionModel.SelectionFlag.Rows)
                    shot = f"dlg_history_{slug}_{state}_{tag}"
                    _capture_checked(dlg, app, out, shot, report, dialog=True, screen_h=screen_h)
                    visible = [b for b in dlg.footer.findChildren(QPushButton) if b.isVisible()]
                    expected = [dlg.close_button] if state == "empty" else [
                        dlg.close_button, dlg.reverse_btn]
                    # Party histories support local review even for reversed documents.
                    # Stock history still has only its original close/reverse actions.
                    if slug in ("supplier", "customer") and state != "empty":
                        preview = dlg.document_button
                        if preview is None or not preview.isEnabled() or preview.text() != "معاينة المستند":
                            raise RuntimeError(f"audit: local document preview unavailable: {shot}")
                        if preview.icon().isNull():
                            raise RuntimeError(f"audit: missing document preview icon: {shot}")
                        expected.append(preview)
                    if (visible != expected
                            or dlg.search_field.isVisible() != bool(rows)
                            or dlg.reverse_btn.isEnabled() != (state == "populated")):
                        raise RuntimeError(f"audit: incorrect history controls: {shot}; "
                                           f"visible={[b.text() for b in visible]}; "
                                           f"expected={[b.text() for b in expected]}; "
                                           f"reverse_enabled={dlg.reverse_btn.isEnabled()}")
                    from PySide6.QtCore import QPoint, QRect, Qt
                    rects = [QRect(b.mapTo(dlg.footer, QPoint()), b.size()) for b in visible]
                    for index, rect in enumerate(rects):
                        if (not dlg.footer.rect().contains(rect)
                                or any(rect.intersects(other) for other in rects[:index])):
                            raise RuntimeError(f"audit: clipped or overlapping history action: {shot}; "
                                               f"{visible[index].text()}: {rect.getRect()}")
                    if not dlg.screen().availableGeometry().contains(dlg.frameGeometry()):
                        raise RuntimeError(f"audit: history expanded outside its screen: {shot}")
                    measured = (dlg.width(), dlg.height(), dlg.footer.height(), dlg.close_button.geometry())
                    if state in geometry and measured != geometry[state]:
                        raise RuntimeError(f"audit: inconsistent shared history geometry: {shot}")
                    geometry[state] = measured
                    if slug in ("supplier", "customer") and state != "empty":
                        close_rect, reverse_rect, preview_rect = rects
                        gaps = (close_rect.left() - reverse_rect.right() - 1,
                                reverse_rect.left() - preview_rect.right() - 1)
                        spacing = dlg.footer_layout.spacing()
                        hints = [b.sizeHint().width() for b in visible]
                        actual = [rect.getRect() for rect in rects]
                        print(f"audit: party footer {shot}; rects={actual}; "
                              f"size_hint_widths={hints}; gaps={gaps}; spacing={spacing}", flush=True)
                        if (dlg.footer.layoutDirection() != Qt.LayoutDirection.RightToLeft
                                or min(gaps) < 0 or gaps[0] != gaps[1]
                                or (spacing >= 0 and gaps != (spacing, spacing))
                                or any(abs(rect.center().y() - close_rect.center().y()) > 1 for rect in rects)):
                            raise RuntimeError(f"audit: misaligned party footer: {shot}; "
                                               f"rects={actual}; gaps={gaps}; spacing={spacing}")
                        # The reverse label has a natural width; its growth shifts the adjacent
                        # preview left by the same amount. Compare the invariant layout instead.
                        preview_key = (state, "preview")
                        preview_geometry = (preview_rect.width(), preview_rect.height(), preview_rect.y(),
                                            reverse_rect.height(), reverse_rect.y(), reverse_rect.right(),
                                            gaps, reverse_rect.width() - hints[1],
                                            preview_rect.x() + reverse_rect.width())
                        if preview_key in geometry and preview_geometry != geometry[preview_key]:
                            raise RuntimeError(f"audit: inconsistent party preview geometry: {shot}; "
                                               f"expected={geometry[preview_key]}; actual={preview_geometry}")
                        geometry[preview_key] = preview_geometry
                finally:
                    dispose(dlg, app)


def _tip_window(app):
    for widget in app.topLevelWidgets():
        if widget.metaObject().className() == "QTipLabel" and widget.isVisible():
            return widget
    return None


def _capture_shell(win, app, out, tag, report):
    """Dashboard with the session area: sidebar states, chart hover, backup LED states, bell center."""
    from unittest.mock import patch

    from PySide6.QtCore import QEvent, QPointF, Qt
    from PySide6.QtGui import QMouseEvent
    from PySide6.QtWidgets import QToolTip

    from morv.infra.backup_status import BackupStatus
    from morv.ui.alert_center import AlertCenter

    def save(name):
        win.grab().save(str(out / f"{name}_{tag}.png"))
        report["pages"][f"{name}_{tag}"] = _measure(win)

    win.go_key("home")
    _settle(app)
    save("shell_dashboard")
    win.toggle_sidebar()
    _settle(app)
    save("shell_dashboard_sidebar_collapsed" if win.collapsed else "shell_dashboard_sidebar_open")
    win.toggle_sidebar()
    _settle(app)
    chart = win.stack.currentWidget().chart
    if chart.points:
        index = max(range(len(chart.points)), key=lambda i: chart.points[i].value)
        pos = QPointF(chart.x_at(index), chart.height() / 2)
        event = QMouseEvent(QEvent.Type.MouseMove, pos, chart.mapToGlobal(pos), Qt.MouseButton.NoButton,
                            Qt.MouseButton.NoButton, Qt.KeyboardModifier.NoModifier)
        app.sendEvent(chart, event)
        _settle(app)
        save("shell_chart_hover")
        tip = _tip_window(app)
        if tip is not None:
            _save_png(tip.grab(), out / f"shell_chart_tooltip_{tag}.png")
        app.sendEvent(chart, QEvent(QEvent.Type.Leave))
        QToolTip.hideText()
    states = {"ok": BackupStatus("ok", ("حالة النسخ الاحتياطي: سليم", "آخر نسخة: 2026-11-30 22:10", "النسخ الخارجي: سليم")),
              "warn": BackupStatus("warn", ("حالة النسخ الاحتياطي: يحتاج إلى مراجعة", "السبب: لا توجد نسخة خارجية حديثة",
                                            "الإجراء المطلوب: افتح الإعدادات ثم النسخ الاحتياطي")),
              "danger": BackupStatus("danger", ("حالة النسخ الاحتياطي: يوجد خلل", "السبب: آخر نسخة فشلت",
                                                "الإجراء المطلوب: افتح الإعدادات ثم النسخ الاحتياطي")),
              "unknown": BackupStatus(None, ("تعذر التحقق من حالة النسخ الاحتياطي",))}
    for name, status in states.items():
        with patch("morv.ui.shell.backup_status.snapshot", return_value=status):
            win.refresh_health()
        _settle(app)
        save(f"shell_led_{name}")
    with patch("morv.ui.shell.backup_status.snapshot", return_value=states["warn"]):
        win.refresh_health()
    _settle(app)
    led = win.backup_led
    QToolTip.showText(led.mapToGlobal(led.rect().center()), led.toolTip(), led)
    _settle(app)
    tip = _tip_window(app)
    if tip is not None:
        _save_png(win.grab(), out / f"shell_led_tooltip_{tag}.png")
        _save_png(tip.grab(), out / f"shell_led_tooltip_label_{tag}.png")
    QToolTip.hideText()
    win.refresh_health()
    center = AlertCenter(win.session, win)
    center.show()
    _settle(app)
    from PySide6.QtGui import QPainter
    base = win.grab()
    painter = QPainter(base)
    painter.drawPixmap(win.mapFromGlobal(center.frameGeometry().topLeft()), center.grab())
    painter.end()
    _save_png(base, out / f"shell_notification_center_{tag}.png")
    _save_png(center.grab(), out / f"shell_notification_center_window_{tag}.png")
    center.close()
    center.deleteLater()
    _settle(app)


def _capture_defective(win, session, app, out, tag, report, screen_h):
    """Defective stock tab states and every action dialog, on the seeded fake segments."""
    from unittest.mock import patch

    from morv.infra import defective_view
    from morv.ui import defective_dialogs as dlgs
    from morv.ui.defective_page import DefectivePage
    from morv.ui.widgets import dispose

    con = session.con

    def seg(status):
        return con.execute("SELECT id FROM defective_stock WHERE status=? AND qty_remaining>0 ORDER BY id LIMIT 1",
                           (status,)).fetchone()[0]

    pending, cosmetic = seg("pending"), seg("cosmetic")
    cases = (("classify", lambda: dlgs.ClassifyDialog(session, pending, win)),
             ("impair", lambda: dlgs.ValueDialog(session, cosmetic, "impair", win)),
             ("recover", lambda: dlgs.ValueDialog(session, cosmetic, "recover", win)),
             ("repair", lambda: dlgs.RepairDialog(session, cosmetic, win)),
             ("sell", lambda: dlgs.SellDialog(session, cosmetic, win)),
             ("supplier_return", lambda: dlgs.SupplierReturnDialog(session, cosmetic, win)),
             ("history", lambda: dlgs.DefectiveHistoryDialog(session, win)))
    for slug, make in cases:
        dlg = make()
        try:
            dlg.show()
            if slug == "repair":
                dlg.nrv.setText("1000.00")
                dlg.review()
            _capture_checked(dlg, app, out, f"dlg_defective_{slug}_{tag}", report, dialog=True, screen_h=screen_h)
        finally:
            dispose(dlg, app)
    last = con.execute("SELECT id FROM defective_disposals WHERE kind='repair' ORDER BY id DESC LIMIT 1").fetchone()[0]
    dlg = dlgs.ReverseDisposalDialog(session, last, win)
    try:
        dlg.show()
        _capture_checked(dlg, app, out, f"dlg_defective_reverse_{tag}", report, dialog=True, screen_h=screen_h)
    finally:
        dispose(dlg, app)
    zero = {"qty": 0, "value": 0, "pending": 0, "cosmetic": 0, "safety": 0}
    states = {"empty": (lambda *a, **k: [], lambda *a, **k: zero), "error": (None, None)}
    for state, (rows, totals) in states.items():
        if state == "error":
            def rows(*a, **k):
                raise RuntimeError("خطأ تجريبي في التحميل")
            totals = rows
        with patch.object(defective_view, "rows", rows), patch.object(defective_view, "totals", totals):
            page = DefectivePage(session)
            try:
                page.resize(win.width(), win.height())
                page.show()
                _capture_checked(page, app, out, f"page_defective_{state}_{tag}", report)
            except Exception as e:      # an error state that cannot render is itself a finding
                report["pages"][f"page_defective_{state}_{tag}"] = {"error": f"{type(e).__name__}: {e}"}
            finally:
                dispose(page, app)


def _capture_w66(win, session, app, out, tag, report, screen_h):
    """Capture the actual financial dialogs and a real successful sale in the synthetic audit DB."""
    from PySide6.QtCore import QPoint, Qt
    from PySide6.QtTest import QTest
    from PySide6.QtWidgets import QPlainTextEdit

    from morv.ui.deposit_dialogs import CustomerDocumentsDialog, DepositDialog
    from morv.ui.interest_dialogs import InterestRecognitionDialog, ReverseInterestDialog
    from morv.ui.notifications import Toast
    from morv.ui.party_account_dialog import PartyAccountDialog
    from morv.ui.receipt_dialogs import ReceiptDialog

    cid, name = session.con.execute("SELECT id, name FROM customers ORDER BY id LIMIT 1").fetchone()
    sid, supplier = session.con.execute("SELECT id, name FROM suppliers ORDER BY id LIMIT 1").fetchone()
    for slug, make in (
            ("customer_account", lambda: PartyAccountDialog(session, "customer", cid, name, win)),
            ("supplier_account", lambda: PartyAccountDialog(session, "supplier", sid, supplier, win)),
            ("receipt", lambda: ReceiptDialog(session, cid, name, win)),
            ("deposit", lambda: DepositDialog(session, cid, name, win)),
            ("customer_documents", lambda: CustomerDocumentsDialog(session, cid, name, win)),
            ("interest_recognition", lambda: InterestRecognitionDialog(session, win)),
            ("interest_reverse", lambda: ReverseInterestDialog(session, win))):
        dlg = make()
        try:
            dlg.show()
            _capture_checked(dlg, app, out, f"dlg_w66_{slug}_{tag}", report,
                             dialog=True, screen_h=screen_h)
            if slug in ("customer_account", "supplier_account"):
                modes = ("1310", "1320", "2340") if slug == "customer_account" else ("all",)
                view = dlg.view
                from morv.ui import tokens
                limit = max(1, dlg.screen().availableGeometry().height() - tokens.LAYOUT["modal_screen_margin_y"])
                if not min(tokens.LAYOUT["document_dialog_height"], limit) <= dlg.height() <= limit:
                    raise RuntimeError(f"audit: account height outside approved limits {slug} at {tag}")
                for mode in modes:
                    dlg.mode_filter.setCurrentIndex(dlg.mode_filter.findData(mode))
                    _settle(app)
                    if dlg.view is not view or dlg._data is None:
                        raise RuntimeError(f"audit: account mode not rendered {mode} at {tag}")
                    _capture_checked(dlg, app, out, f"dlg_w66_{slug}_{mode}_{tag}", report,
                                     dialog=True, screen_h=screen_h)
                dlg.mode_filter.setCurrentIndex(dlg.mode_filter.findData("all"))
                _settle(app)
                header = dlg.view.horizontalHeader()
                point = QPoint(header.sectionViewportPosition(0) + header.sectionSize(0) // 2,
                               header.viewport().height() // 2)
                prior = tuple(dlg.model.rows)
                QTest.mouseClick(header.viewport(), Qt.MouseButton.LeftButton, pos=point)
                _settle(app)
                if (not dlg.date_order.oldest or header.sortIndicatorSection() != 0
                        or header.sortIndicatorOrder() != Qt.SortOrder.AscendingOrder
                        or any(left.day > right.day for left, right in zip(dlg.model.rows, dlg.model.rows[1:], strict=False))):
                    raise RuntimeError(f"audit: date header ordering failed {slug} at {tag}")
                _capture_checked(dlg, app, out, f"dlg_w66_{slug}_oldest_{tag}", report,
                                 dialog=True, screen_h=screen_h)
                QTest.mouseClick(header.viewport(), Qt.MouseButton.LeftButton, pos=point)
                _settle(app)
                if tuple(dlg.model.rows) != prior or dlg.date_order.oldest:
                    raise RuntimeError(f"audit: date header order not restored {slug} at {tag}")
                for index, record in enumerate(dlg.model.rows):
                    if not record.details and record.kind != "installment_contract":
                        continue
                    cell = dlg.model.index(index, 0)
                    dlg.view.scrollTo(cell)
                    _settle(app)
                    point = dlg.view.visualRect(cell).center()
                    if not dlg.view.viewport().rect().contains(point) or dlg.view.indexAt(point) != cell:
                        raise RuntimeError(f"audit: account selection clipped {slug} at {tag}")
                    frame, footer, table = dlg.geometry(), dlg.footer.geometry(), dlg.view.geometry()
                    QTest.mouseClick(dlg.view.viewport(), Qt.MouseButton.LeftButton, pos=point)
                    _settle(app)
                    if dlg.selected() != record or dlg.findChildren(QPlainTextEdit):
                        raise RuntimeError(f"audit: unexpected account detail box {slug} at {tag}")
                    if dlg.geometry() != frame or dlg.footer.geometry() != footer or dlg.view.geometry() != table:
                        raise RuntimeError(f"audit: account selection changed dialog geometry {slug} at {tag}")
                    _capture_checked(dlg, app, out, f"dlg_w66_{slug}_selected_{tag}", report,
                                     dialog=True, screen_h=screen_h)
                    break
        finally:
            dlg.close()
            dlg.deleteLater()
            _settle(app)

    win.go_key("pos")
    _settle(app)
    page = win.pages["sales"].form_page
    page._reset_after_post()
    sid, service = session.con.execute(
        "SELECT id, name FROM items WHERE code='AUDIT-SEARCH-4'").fetchone()
    page._add_row(sid, "service", service)
    page.pay1_received.setText("100000.00")
    before = session.con.execute("SELECT count(*) FROM sales").fetchone()[0]
    page.post()
    after = session.con.execute("SELECT count(*) FROM sales").fetchone()[0]
    toast = win.findChild(Toast, "centralToast")
    if after != before + 1 or toast is None or not toast.isVisible() or not page.notice.isHidden():
        raise RuntimeError(f"audit: actual POS success did not show a floating notification: {page.notice.text()}")
    try:
        _capture_checked(win, app, out, f"w67_pos_success_{tag}", report)
    finally:
        toast.dismiss()


def _capture_global_search(win, app, out, tag, report, height):
    from morv.ui.global_search import GlobalSearchDialog
    from morv.ui.widgets import dispose

    dlg = GlobalSearchDialog(win.session, win)
    try:
        dlg.show()
        _capture_checked(dlg, app, out, f"dlg_global_search_empty_{tag}", report, dialog=True, screen_h=height)
        dlg.search.setText("AUDIT-SEARCH")
        dlg._timer.stop()
        dlg._launch()
        _settle(app)
        if dlg.results.currentItem() is None:
            raise RuntimeError("global search did not return a selectable record")
        _capture_checked(dlg, app, out, f"dlg_global_search_results_{tag}", report, dialog=True, screen_h=height)
        dlg.search.setText("NO-SUCH-AUDIT-RECORD")
        dlg._timer.stop()
        dlg._launch()
        _settle(app)
        if dlg.results.count() or dlg._running:
            raise RuntimeError("global search empty result did not settle")
        _capture_checked(dlg, app, out, f"dlg_global_search_no_match_{tag}", report, dialog=True, screen_h=height)
    finally:
        dlg.reject()
        dispose(dlg, app)


def _capture_login(win, app, out, tag, report, height):
    from morv.ui.login import LoginDialog
    from morv.ui.widgets import dispose

    dlg = LoginDialog(win.session.con)
    try:
        dlg.show()
        _capture_checked(dlg, app, out, f"dlg_login_normal_{tag}", report, dialog=True, screen_h=height)
        dlg.notice.show_message("كلمة المرور غير صحيحة. المحاولات المتبقية: 4")
        _capture_checked(dlg, app, out, f"dlg_login_error_{tag}", report, dialog=True, screen_h=height)
    finally:
        dlg.close()
        dispose(dlg, app)


def _capture_license(win, app, out, tag, report, height):
    from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey

    from morv.infra.license_gate import LicenseGate
    from morv.infra.license_state import LicenseStore
    from morv.ui.license_dialog import LicenseDialog
    from morv.ui.widgets import dispose
    from tools.license_owner import issue_token

    key = Ed25519PrivateKey.generate()
    now = 1800000000
    clock = [now]
    with tempfile.TemporaryDirectory(prefix="morv-audit-license-") as folder:
        store = LicenseStore(key.public_key().public_bytes_raw(), "a" * 64, Path(folder) / "activation.json",
                             wall_clock=lambda: clock[0], monotonic_clock=lambda: 0)
        gate = LicenseGate(store)
        gate.activate(issue_token(key, gate.device, starts_at=now, days=14))
        for name, elapsed in (("trial", 0), ("expired", 14 * 86400)):
            clock[0] = now + elapsed
            dlg = LicenseDialog(gate, win, allow_continue=name == "expired")
            try:
                dlg.show()
                _capture_checked(dlg, app, out, f"dlg_license_{name}_{tag}", report,
                                 dialog=True, screen_h=height)
            finally:
                dlg.close()
                dispose(dlg, app)


def _capture_damaged_restore(win, app, out, tag, report, height):
    from datetime import datetime

    from morv.core.text import ltr
    from morv.infra import backup
    from morv.ui.damaged_restore import DamagedRestoreDialog
    from morv.ui.widgets import dispose

    folder = Path(tempfile.mkdtemp(prefix="morv-audit-restore-"))
    items = [backup.BackupInfo(folder / f"morv_tires_20261224_09{n}000_000001_{kind}.mtb",
                               datetime(2026, 12, 24, 9, n), kind, True, 4_200_000 + n)
             for n, kind in ((30, "daily"), (15, "manual"), (0, "pre_migration"))]
    for state in ("list", "error", "identity", "empty"):
        dlg = DamagedRestoreDialog(folder / "morv_tires.db", "الملف ليس قاعدة بيانات سليمة")
        try:
            dlg.model.beginResetModel()
            dlg.model.items = items if state != "empty" else []
            dlg.model.endResetModel()
            first = dlg.selected_path()
            dlg.chosen.setText("" if first is None else
                               f"{ltr(first.name)} · نسخة من {ltr('2026-12-24 09:30:00')} · سليمة · ترقية 80 · 99 جدول")
            if state == "error":
                dlg.notice.show_message("لم تتم الاستعادة ولم يتغيّر شيء في بياناتك: كلمة المرور أو مفتاح الاسترداد غير صحيح")
            if state == "identity":     # The unmatched-identity warning and the second explicit button
                dlg.identity_warning.show_message(backup.IDENTITY_UNMATCHED, "warn")
                dlg.restore_btn.setText(dlg.CONFIRM_TEXT)
            dlg.show()
            _capture_checked(dlg, app, out, f"dlg_damaged_restore_{state}_{tag}", report, dialog=True, screen_h=height)
        finally:
            dlg.close()
            dispose(dlg, app)
    shutil.rmtree(folder, ignore_errors=True)


def _close_audit_window(win, app) -> None:
    from morv.ui.widgets import dispose

    win.close()
    dispose(win, app)


def run(out: Path, size: tuple, *, documents_only=False) -> dict:
    os.environ["MORV_DATA_DIR"] = tempfile.mkdtemp()
    from PySide6.QtWidgets import QApplication
    from morv.infra import suppliers, users
    from morv.infra.db.bootstrap import open_main_db
    from morv.ui import theme
    from morv.ui.session import Session
    from morv.ui.shell import NAV, MainWindow
    from tools.seed_fake import seed
    app = QApplication.instance() or QApplication(sys.argv)
    theme.load_bundled_fonts()
    con = open_main_db(Path(os.environ["MORV_DATA_DIR"]) / "audit.db")
    try:
        admin = users.create_user(con, None, "admin", "المدير", "Admin12345", "manager")
        seed(con, admin, n_customers=60, n_items=80, n_suppliers=10)
        from morv.infra import treasury
        treasury.add_personal_creditor(con, admin, "مسؤول تجريبي")
        _seed_search_examples(con, admin)
        from tools.defective_demo import seed_defective
        seed_defective(con, admin)
        supplier_records = [
            suppliers.create(con, admin, suppliers.Supplier(
                None, name, mobile, vat_status="registered", vat_prices_inclusive=inclusive))
            for name, mobile, inclusive in (
                ("مورد تجريبي غير شامل الضريبة", "01099990001", False),
                ("مورد تجريبي شامل الضريبة", "01099990002", True),
            )
        ]
        item_id = con.execute("SELECT id FROM items ORDER BY id LIMIT 1").fetchone()[0]
        session = Session(con, admin)
        geo = app.primaryScreen().availableGeometry()
        print(f"audit: app ready on {app.platformName()} screen {geo.width()}x{geo.height()}", flush=True)
        import hashlib
        source_hash = hashlib.sha256()
        for path in sorted((Path(__file__).resolve().parent.parent / "morv").rglob("*.py")):
            source_hash.update(path.read_bytes())
        report: dict = {"source_sha256": source_hash.hexdigest(), "platform": app.platformName(), "screen": [geo.width(), geo.height()], "pages": {}, "dialogs": {}}
        out.mkdir(parents=True, exist_ok=True)
        for dark in (False, True):
            mode = "dark" if dark else "light"
            win = MainWindow(session, app)
            try:
                win.health_timer.stop()
                if win.dark != dark:
                    win.toggle_theme()
                win.show()
                for w, h in [size]:
                    win.resize(w, h - CHROME_PX)
                    _settle(app)
                    if win.collapsed:       # narrow screens start collapsed; the open sidebar is the tighter case
                        win.toggle_sidebar()
                        _settle(app)
                        win.grab().save(str(out / f"sidebar_open_{w}x{h}_{mode}.png"))
                        report["pages"][f"sidebar_open_{w}x{h}_{mode}"] = _measure(win)
                        win.toggle_sidebar()
                        _settle(app)
                    for key, _title, _icon, _phase in (() if documents_only else NAV):
                        win.go_key(key)
                        _settle(app)
                        print(f"audit: page {key} {mode}", flush=True)
                        name = f"page_{key}_{w}x{h}_{mode}"
                        win.grab().save(str(out / f"{name}.png"))
                        report["pages"][name] = _measure(win)
                        if key == "sales":
                            win.go_key("pos")
                            _settle(app)
                            page = win.pages["sales"].form_page
                            shot = f"page_pos_{w}x{h}_{mode}"
                            win.grab().save(str(out / f"{shot}.png"))
                            report["pages"][shot] = _measure(win)
                            _capture_item_search(page, app, out, f"popup_pos_search_{w}x{h}_{mode}", 5, report)
                            _capture_pos_vat(win, page, session, app, out, f"{w}x{h}_{mode}", report)
                            _capture_pos_accessory(win, page, session, app, out, f"{w}x{h}_{mode}", report)
                            _capture_pos_old_battery(win, page, session, app, out, f"{w}x{h}_{mode}", report, h)
                            _capture_pos_trade_in(win, page, session, app, out, f"{w}x{h}_{mode}", report, h)
                            _capture_pos_lots(win, page, session, app, out, f"{w}x{h}_{mode}", report, h)
                            win.pages["sales"].show_invoice_list()
                            _settle(app)
                        if key == "installments":
                            _capture_installment_contract(win, session, app, out, f"{w}x{h}_{mode}", report, h)
                        if key == "purchases":
                            page = win.stack.currentWidget()
                            page.open_form()
                            _settle(app)
                            _capture_item_search(page.form_page, app, out,
                                                 f"popup_purchase_search_{w}x{h}_{mode}", 4, report)
                            page.back_to_list()
                            _settle(app)
                            _capture_purchase_vat(win, page, session, supplier_records, app, out,
                                                  f"{w}x{h}_{mode}", report, h)
                            _capture_purchase_accessory(win, page, session, app, out, f"{w}x{h}_{mode}", report)
                        if _open_first_preview(win.stack.currentWidget(), app):
                            shot = f"page_{key}_preview_{w}x{h}_{mode}"
                            print(f"audit: preview {key} {mode}", flush=True)
                            win.grab().save(str(out / f"{shot}.png"))
                            report["pages"][shot] = _measure(win)
                            win.go_key(key)          # rebuild the page so the next shot starts without a preview
                            _settle(app)
                        if key == "settings":
                            page = win.stack.currentWidget()
                            win.toggle_sidebar()
                            _settle(app)
                            side = "collapsed" if win.collapsed else "open"
                            shot = f"page_settings_sidebar_{side}_{w}x{h}_{mode}"
                            win.grab().save(str(out / f"{shot}.png"))
                            report["pages"][shot] = _measure(win)
                            win.toggle_sidebar()
                            _settle(app)
                            for route in page.destinations:
                                if route == "audit":
                                    # The isolated audit database must show the real historical payload formats.
                                    for action, entity, payload in (
                                        ("tax.settings.change", "settings",
                                         "السبب: مراجعة النسبة | tax.rate: 1400 ← 1200 | تأكيد صريح"),
                                        ("whatsapp.contact.sale", "customer",
                                         '{"document_id":1,"reference":"SI-000001","row_no":null,"phone_suffix":"0011"}'),
                                        ("rfq.availability", "supplier_quote_lot",
                                         '{"mode":"balance","quantity":12,"reason":"تأكيد الكمية من المورد"}'),
                                        ("rfq.open", "rfq_request", '{"revision":2,"reason":"إضافة أصناف مطلوبة"}'),
                                        ("rfq.quote.save", "supplier_quote", '{"previous":4,"reason":"تحديث أسعار العرض"}'),
                                        ("rfq.quote.save", "supplier_quote", '{"previous":null,"reason":""}'),
                                    ):
                                        users.audit(con, admin, action, entity, 1, payload)
                                if not page.open_page(route):
                                    raise RuntimeError(f"audit: cannot open settings/{route}")
                                _settle(app)
                                shot = f"page_settings_tab_{route}_{w}x{h}_{mode}"
                                win.grab().save(str(out / f"{shot}.png"))
                                report["pages"][shot] = _measure(win)
                                if route == "printing":
                                    page.printing_tab.preview_kind.setCurrentIndex(1)
                                    _capture_checked(win, app, out, f"page_settings_contract_preview_{w}x{h}_{mode}",
                                                     report)
                                    page.printing_tab.preview_kind.setCurrentIndex(0)
                            page.show_hub()
                            _settle(app)
                        tabs = getattr(win.stack.currentWidget(), "tabs", None)
                        for tab_name, tab_index in _tabs_worth_capturing(tabs, key):
                            tabs.setCurrentIndex(tab_index)
                            _settle(app)
                            tab_shot = f"page_{key}_tab_{tab_name}_{w}x{h}_{mode}"
                            print(f"audit: tab {key}/{tab_name} {mode}", flush=True)
                            win.grab().save(str(out / f"{tab_shot}.png"))
                            report["pages"][tab_shot] = _measure(win)
                            if tab_name in ("defective", "old_goods") and _open_first_preview(tabs.currentWidget(), app):
                                win.grab().save(str(out / f"{tab_shot}_preview.png"))
                                report["pages"][f"{tab_shot}_preview"] = _measure(win)
                            tabs.setCurrentIndex(0)
                            _settle(app)
                    if not documents_only:
                        _capture_login(win, app, out, f"{w}x{h}_{mode}", report, h)
                        _capture_license(win, app, out, f"{w}x{h}_{mode}", report, h)
                        _capture_damaged_restore(win, app, out, f"{w}x{h}_{mode}", report, h)
                        _capture_global_search(win, app, out, f"{w}x{h}_{mode}", report, h)
                        _capture_item_vat(win, session, app, out, f"{w}x{h}_{mode}", report, h)
                        _capture_item_cards(win, session, app, out, f"{w}x{h}_{mode}", report, h)
                        _capture_vat_print_preview(win, app, out, f"{w}x{h}_{mode}", report, h)
                        _capture_sale_quote(win, session, app, out, f"{w}x{h}_{mode}", report, h)
                        _capture_sale_returns(win, session, app, out, f"{w}x{h}_{mode}", report, h)
                        _capture_sale_print_old_goods(win, session, app, out, f"{w}x{h}_{mode}", report, h)
                        _capture_return_old_goods(win, session, app, out, f"{w}x{h}_{mode}", report, h)
                        _capture_reversals(win, session, app, out, f"{w}x{h}_{mode}", report, h)
                        _capture_quantity_corrections(win, session, app, out, f"{w}x{h}_{mode}", report, h)
                        _capture_purchase_returns(win, session, app, out, f"{w}x{h}_{mode}", report, h)
                        _capture_purchase_requests(win, session, app, out, f"{w}x{h}_{mode}", report, h)
                        _capture_ux_features(win, session, app, out, f"{w}x{h}_{mode}", report, h)
                        _capture_offer_search(win, session, app, out, f"{w}x{h}_{mode}", report, h)
                        _capture_vat_report(win, app, out, f"{w}x{h}_{mode}", report)
                        _capture_balance_sheet(win, app, out, f"{w}x{h}_{mode}", report)
                        _capture_cash_flow(win, app, out, f"{w}x{h}_{mode}", report)
                        _capture_deposit_balances(win, app, out, f"{w}x{h}_{mode}", report)
                        _capture_bank_reconciliations(win, app, out, f"{w}x{h}_{mode}", report)
                        _capture_partner_distributions(win, app, out, f"{w}x{h}_{mode}", report)
                        _capture_inventory_reports(win, app, out, f"{w}x{h}_{mode}", report)
                        _capture_profit_reports(win, app, out, f"{w}x{h}_{mode}", report)
                        _capture_tradein_report(win, app, out, f"{w}x{h}_{mode}", report)
                        _capture_installment_reports(win, app, out, f"{w}x{h}_{mode}", report)
                        _capture_purchase_reports(win, app, out, f"{w}x{h}_{mode}", report)
                        _capture_overview_reports(win, app, out, f"{w}x{h}_{mode}", report)
                        _capture_w4(win, app, out, f"{w}x{h}_{mode}", report, h)
                        _capture_guidance(win, app, out, f"{w}x{h}_{mode}", report, h)
                        _capture_w66(win, session, app, out, f"{w}x{h}_{mode}", report, h)
                    _capture_history_states(win, session, app, out, f"{w}x{h}_{mode}", report, h)
                    _capture_defective(win, session, app, out, f"{w}x{h}_{mode}", report, h)
                    _capture_shell(win, app, out, f"{w}x{h}_{mode}", report)
                    _capture_document_workspaces(win, session, app, out, f"{w}x{h}_{mode}", report, h)
                    from tools.whatsapp_samples import capture_consent_dialogs
                    capture_consent_dialogs(win, session, app, out, f"{w}x{h}_{mode}", report, h, _capture_checked)
                    from tools.email_samples import capture_email_composer
                    capture_email_composer(win, session, app, out, f"{w}x{h}_{mode}", report, h, _capture_checked)
                    for dname, make in _dialogs(session, item_id):
                        name = f"dlg_{dname}_{w}x{h}_{mode}"
                        try:
                            dlg = make()
                            dlg.show()
                            _settle(app)
                            dlg.grab().save(str(out / f"{name}.png"))
                            if dname == "period_lock":      # the calendar popup is a separate window; capture it too
                                from morv.ui.widgets import DateEdit
                                popup = dlg.findChild(DateEdit).calendarWidget().window()
                                popup.show()
                                _settle(app)
                                _save_png(popup.grab(), out / f"popup_calendar_{w}x{h}_{mode}.png")
                                popup.hide()
                            info = _measure(dlg)
                            info["size"] = [dlg.width(), dlg.height()]
                            info["screen_h"] = h
                            report["dialogs"][name] = info
                            dlg.close()
                            dlg.deleteLater()
                        except Exception as e:   # one broken dialog must not hide the others
                            report["dialogs"][name] = {"error": f"{type(e).__name__}: {e}"}
            finally:
                _close_audit_window(win, app)
        return report
    finally:
        try:
            con.close()
        finally:
            shutil.rmtree(os.environ["MORV_DATA_DIR"], ignore_errors=True)


def validate_capture_report(out, report, size, *, documents_only=False):
    """Fail for capture errors or missing evidence, not informational geometry findings."""
    w, h = size
    from tools.sale_quote_samples import QUOTE_CAPTURE_STATES

    required = set()
    for mode in ("light", "dark"):
        tag = f"{w}x{h}_{mode}"
        required.update(f"dlg_sale_quote_{state}_{tag}" for state in QUOTE_CAPTURE_STATES)
        required.update(f"dlg_email_{state}_{tag}" for state in ("manual", "saved", "sent"))
        for state in ("choose", "message"):
            required.add(f"dlg_whatsapp_sale_{state}_{tag}")
        for kind in ("customer", "supplier"):
            for state in ("checked", "unchecked"):
                required.add(f"dlg_whatsapp_quick_{kind}_{state}_{tag}")
            for state in ("folded", "expanded"):
                required.add(f"dlg_whatsapp_card_{kind}_{state}_{tag}")
        if not documents_only:
            for state in ("normal", "error"):
                required.add(f"dlg_login_{state}_{tag}")
            for state in ("list", "error", "identity", "empty"):
                required.add(f"dlg_damaged_restore_{state}_{tag}")
            for state in ("empty", "results", "no_match"):
                required.add(f"dlg_global_search_{state}_{tag}")
            for state in ("empty", "one", "many", "end"):
                required.add(f"dlg_sale_quote_{state}_{tag}")
            required.update((f"page_offer_search_{tag}", f"popup_offer_search_{tag}", f"page_offer_search_chosen_{tag}",
                             f"dlg_offer_item_compare_{tag}", f"dlg_offer_text_paste_{tag}", f"dlg_offer_text_review_{tag}"))
            required.update((f"form_purchase_vat_details_{tag}", f"form_purchase_vat_detail_lines_{tag}"))
            required.update(f"{name}_{tag}" for name in (
                "page_purchase_form_drafts", "page_pos_drafts", "dlg_drafts_list", "dlg_warranty_search",
                "dlg_reorder_list", "dlg_item_quick_card"))
            for mode_name in ("exclusive", "inclusive"):
                for freight in ("no_freight", "freight"):
                    required.add(f"form_purchase_vat_{mode_name}_{freight}_{tag}")
                    required.add(f"form_purchase_vat_{mode_name}_{freight}_summary_{tag}")
    entries = {**report["pages"], **report["dialogs"]}
    errors = [f"missing capture: {name}" for name in sorted(required - entries.keys())]
    for name, info in entries.items():
        if "error" in info:
            errors.append(f"{name}: {info['error']}")
        else:
            path = out / f"{name}.png"
            if not path.is_file() or path.stat().st_size == 0:
                errors.append(f"missing or empty PNG: {name}")
    for mode in ("light", "dark"):
        tag = f"{w}x{h}_{mode}"
        export = entries.get(f"dlg_sale_quote_document_{tag}", {}).get("export_png", {})
        path = out / f"sale_quote_export_{tag}.png"
        if (not path.is_file() or not export or path.stat().st_size != export.get("bytes")
                or export.get("width") != 1440 or not 0 < export.get("height", 0) <= 4320):
            errors.append(f"missing or invalid quote PNG evidence: {tag}")
    if errors:
        raise RuntimeError("audit: incomplete capture report\n" + "\n".join(errors))


def summary(report: dict) -> str:
    lines = []
    for kind in ("pages", "dialogs"):
        for name, r in report[kind].items():
            if "error" in r:
                lines.append(f"ERROR {name}: {r['error']}")
                continue
            if kind == "dialogs" and r.get("outside_screen"):
                lines.append(f"OUTSIDE-SCREEN {name}: frame {r['frame']} outside {r['available']}")
            for b in r["clipped_buttons"]:
                where = "inside a scroll area (reachable by scrolling)" if b["in_scroll"] else "NOT in a scroll area (unreachable)"
                lines.append(f"CLIPPED {name}: window {r['window']}: button '{b['text']}' at ({b['x']},{b['y']}) "
                             f"{b['w']}x{b['h']} - {where}")
            if "search_labels" in r:
                if r["window"][0] < r["minimum_popup_width"] or not r["fits_screen"]:
                    lines.append(f"SEARCH-BOUNDS {name}: popup {r['window']}, input {r['search_width']}px, "
                                 f"fits screen: {r['fits_screen']}")
                for label in r["search_labels"]:
                    if label["clipped"]:
                        lines.append(f"SEARCH-CLIPPED {name}: row {label['row']} {label['role']} "
                                     f"{label['width']}x{label['height']} needs "
                                     f"{label['needed_width']}x{label['needed_height']}: {label['text']}")
            for t in r["tables"]:
                if t["h_scroll"] or t["columns_w"] > t["viewport_w"]:
                    lines.append(f"TABLE-SCROLL {name}: {t['name']} needs {t['columns_w']}px in {t['viewport_w']}px")
            if kind == "dialogs" and r["size"][1] >= r["screen_h"] - 60:
                lines.append(f"TALL {name}: dialog {r['size'][0]}x{r['size'][1]} on screen height {r['screen_h']}")
    return "\n".join(lines) or "no layout findings"


def _screen_config(w: int, h: int) -> str:
    """Offscreen Qt defaults to an 800x600 screen; a config file gives it the size being audited."""
    cfg = {"screens": [{"name": "audit", "x": 0, "y": 0, "width": w, "height": h,
                        "logicalDpi": 96, "logicalBaseDpi": 96, "dpr": 1}]}
    # Qt splits platform arguments on ':', so a Windows drive path (C:\...) would be cut; keep it relative
    name = f"ui_audit_screen_{w}x{h}.json"
    Path(name).write_text(json.dumps(cfg), encoding="utf-8")
    return name


def benchmark_reports(out: Path):
    """Time the reports page rendering prepared tables of growing size, apart from SQL and fixture cost."""
    import ctypes
    import faulthandler
    import gc
    import time
    from unittest.mock import patch

    from PySide6.QtCore import QEventLoop, QTimer
    from PySide6.QtWidgets import QApplication

    from morv.infra import reports, users
    from morv.infra.db.bootstrap import open_main_db
    from morv.ui import theme, workers
    from morv.ui.reports_page import CUSTOM, ReportsPage
    from morv.ui.session import Session
    from morv.ui.widgets import dispose

    faulthandler.enable()

    def rss_kib():
        if sys.platform == "linux":
            return int(next(ln.split()[1] for ln in Path("/proc/self/status").read_text().splitlines()
                            if ln.startswith("VmRSS:")))

        class Counters(ctypes.Structure):
            _fields_ = [("cb", ctypes.c_ulong), ("faults", ctypes.c_ulong), ("peak", ctypes.c_size_t),
                        ("working", ctypes.c_size_t), ("a", ctypes.c_size_t), ("b", ctypes.c_size_t),
                        ("c", ctypes.c_size_t), ("d", ctypes.c_size_t), ("pagefile", ctypes.c_size_t),
                        ("peak_pagefile", ctypes.c_size_t)]
        info = Counters()
        info.cb = ctypes.sizeof(info)
        handle = ctypes.windll.kernel32.GetCurrentProcess()
        ctypes.windll.psapi.GetProcessMemoryInfo(ctypes.c_void_p(handle), ctypes.byref(info), info.cb)
        return info.working // 1024

    def table(count):
        rows = []
        for i in range(count):
            if i % 15 == 0:
                rows.append(("head", (f"استحقاق {2026 + i // 180}-{i // 15 % 12 + 1:02d}", "", "", "", "", "")))
            rows.append(("line", (f"BN-{i:07d}", f"عميل تقسيط رقم {i}", "1", 9000 + i, 4000, 5000 + i)))
        return reports.Table("installment_expected", "التحصيل المتوقع للأقساط", "بيانات قياس",
                             ("العقد", "العميل", "الأقساط", "المستحق", "المحصَّل", "المتبقي"),
                             (reports.CODE, reports.TEXT, reports.CODE, reports.MONEY, reports.MONEY, reports.MONEY),
                             tuple(rows), 1)

    app = QApplication.instance() or QApplication([])
    theme.load_bundled_fonts()
    theme.apply(app)
    results = []
    with tempfile.TemporaryDirectory(prefix="morv-ui-benchmark-") as folder:
        os.environ["MORV_DATA_DIR"] = folder
        con = open_main_db(Path(folder) / "benchmark.db")
        try:
            user = users.create_user(con, None, "benchmark", "مدير تجريبي", "Admin12345", "manager")
            session = Session(con, user)
            workers.SYNC = False
            for count in (1000, 10000, 79000):
                print(f"reports-benchmark: preparing {count} source rows", flush=True)
                prepared = table(count)
                with patch.object(reports, "build_for", return_value=prepared):
                    before = rss_kib()
                    start = time.perf_counter()
                    page = ReportsPage(session)
                    print("reports-benchmark: page constructed", flush=True)
                    page.resize(1366, 600)
                    page.show()
                    print("reports-benchmark: page shown", flush=True)
                    page.set_filter(CUSTOM)
                    page.report_combo.setCurrentIndex(page.report_combo.findData("installment_expected"))
                    print("reports-benchmark: controls set", flush=True)
                    gap, last = [0.0], [time.perf_counter()]
                    wait, pulse = QEventLoop(), QTimer(interval=5)

                    def tick(gap=gap, last=last, wait=wait, page=page, prepared=prepared, start=start):
                        now = time.perf_counter()
                        gap[0] = max(gap[0], (now - last[0]) * 1000)
                        last[0] = now
                        if len(page.model.rows) >= len(prepared.rows) or now > start + 120:
                            wait.quit()

                    pulse.timeout.connect(tick)
                    pulse.start()
                    wait.exec()
                    pulse.stop()
                    ready_ms = (time.perf_counter() - start) * 1000
                    if len(page.model.rows) < len(prepared.rows):
                        raise RuntimeError("reports benchmark did not render every row")
                    bar = page.view.verticalScrollBar()
                    tick_start = time.perf_counter()
                    bar.setValue(bar.maximum())
                    _settle(app)
                    scroll_ms = (time.perf_counter() - tick_start) * 1000
                    after = rss_kib()
                    dispose(page, app)
                    workers.wait_all()
                    gc.collect()
                results.append(dict(rows=len(prepared.rows), ready_ms=round(ready_ms, 1),
                                    event_gap_max_ms=round(gap[0], 1), scroll_to_end_ms=round(scroll_ms, 1),
                                    rss_before_kib=before, rss_after_kib=after))
                print(f"reports-benchmark: {results[-1]}", flush=True)
        finally:
            con.close()
    out.mkdir(parents=True, exist_ok=True)
    (out / "reports_benchmark.json").write_text(json.dumps(results, ensure_ascii=False, indent=1), encoding="utf-8")
    return 0


def benchmark_documents(out: Path):
    """Measure rendering separately from fixture construction and database query cost."""
    import gc
    import time
    from unittest.mock import patch

    from PySide6.QtCore import QEventLoop, QTimer
    from PySide6.QtWidgets import QApplication
    from shiboken6 import getCppPointer, isValid

    from morv.infra import customer_deposits, customer_receipts, purchase_returns, stock_adjustments, users
    from morv.infra.db.bootstrap import open_main_db
    from morv.ui import theme, workers
    from morv.ui.deposit_dialogs import CustomerDocumentsDialog
    from morv.ui.purchase_return_dialogs import SupplierReturnsDialog
    from morv.ui.session import Session
    from morv.ui.stock_adjustment_dialogs import AdjustmentsHistoryDialog
    from morv.ui.widgets import dispose

    def memory_kib():
        if sys.platform == "linux":
            return int(next(line.split()[1] for line in Path("/proc/self/status").read_text().splitlines()
                            if line.startswith("VmRSS:")))
        return None

    app = QApplication.instance() or QApplication([])
    theme.load_bundled_fonts()
    theme.apply(app)
    results = []
    with tempfile.TemporaryDirectory(prefix="morv-ui-benchmark-") as folder:
        previous = os.environ.get("MORV_DATA_DIR")
        os.environ["MORV_DATA_DIR"] = folder
        con = open_main_db(Path(folder) / "benchmark.db")
        try:
            user = users.create_user(con, None, "benchmark", "مدير تجريبي", "Admin12345", "manager")
            session = Session(con, user)
            workers.SYNC = False
            for count in (0, 1, 10, 100, 1000, 10000):
                # Prepared immutable read results: timings do not include seeding or financial posting.
                reason = "سبب عربي طويل لاختبار استعراض التفاصيل دون توسيع النافذة " * 8
                cases = (
                    ("stock", lambda: AdjustmentsHistoryDialog(session), stock_adjustments,
                     [(i, f"AD-{i}", "adjustment", "2026-11-01", 10000, 20000, reason, i % 2 == 1)
                      for i in range(count)]),
                    ("supplier", lambda: SupplierReturnsDialog(session), purchase_returns,
                     [(i, f"PR-{i}", "return", "2026-11-01", "مورد تجريبي طويل الاسم", 10000, reason, i % 2 == 1)
                      for i in range(count)]),
                    ("customer", lambda: CustomerDocumentsDialog(session, 1, "عميل تجريبي"), customer_receipts,
                     [(i, f"RC-{i}", "receipt", "2026-11-01", "cash", 10000, reason, i % 2 == 1)
                      for i in range(count)]),
                )
                for kind, make, source, records in cases:
                    baseline = {getCppPointer(w)[0] for w in app.allWidgets() if isValid(w)}
                    start = time.perf_counter()
                    with patch.object(source, "history", return_value=records), patch.object(customer_deposits, "history", return_value=[]):
                        dlg = make()
                        dlg.show()
                        app.processEvents()
                        visible_ms = (time.perf_counter() - start) * 1000
                        gap = [0.0]
                        if getattr(dlg, "_loading", False):
                            wait = QEventLoop()
                            pulse = QTimer(interval=5)
                            previous_tick = [time.perf_counter()]

                            def check_ready(gap=gap, previous_tick=previous_tick, dlg=dlg,
                                            start=start, wait=wait):
                                now = time.perf_counter()
                                gap[0] = max(gap[0], (now - previous_tick[0]) * 1000)
                                previous_tick[0] = now
                                if not getattr(dlg, "_loading", False) or now > start + 10:
                                    wait.quit()

                            pulse.timeout.connect(check_ready)
                            pulse.start()
                            wait.exec()
                            pulse.stop()
                            if getattr(dlg, "_loading", False):
                                raise RuntimeError("history benchmark read did not finish")
                        _settle(app)
                        ready_ms = (time.perf_counter() - start) * 1000
                        search_ms = None
                        if hasattr(dlg, "search"):
                            tick = time.perf_counter()
                            dlg.search.setText(str(count - 1))
                            dlg.apply_search()
                            _settle(app)
                            search_ms = (time.perf_counter() - tick) * 1000
                            dlg.search.clear()
                            dlg.apply_search()
                        theme.apply(app, dark=True)
                        _settle(app)
                        theme.apply(app, dark=False)
                        _settle(app)
                        timers = sum(timer.isActive() for timer in dlg.findChildren(QTimer))
                        loop = QEventLoop()
                        idle_cpu = time.process_time()
                        QTimer.singleShot(100, loop.quit)
                        loop.exec()
                        idle_cpu = (time.process_time() - idle_cpu) * 1000
                        rss = memory_kib()
                        dispose(dlg, app)
                        workers.wait_all()
                        app.processEvents()
                        gc.collect()
                    left = [type(w).__name__ for w in app.allWidgets()
                            if isValid(w) and getCppPointer(w)[0] not in baseline]
                    if left:
                        raise RuntimeError(f"history widgets survived disposal: {left}")
                    results.append(dict(kind=kind, records=count, visible_ms=round(visible_ms, 2),
                        ready_ms=round(ready_ms, 2), search_ms=round(search_ms, 2) if search_ms is not None else None,
                        event_gap_max_ms=round(gap[0], 2), rss_kib=rss, widgets_after_close=len(left),
                        active_timers_at_idle=timers, idle_cpu_ms=round(idle_cpu, 2)))
            from types import SimpleNamespace
            from morv.infra import opening_balances
            from morv.infra.opening_balances import OpeningLine
            from morv.infra.stock_adjustments import AdjustLine, Priced
            from morv.ui.opening_dialogs import OpeningBalancesDialog
            from morv.ui.stock_adjustment_dialogs import StockAdjustmentDialog

            drafts = []
            for count in (0, 1, 10, 100, 1000):
                items = [(i, f"IT-{i}", "اسم صنف عربي طويل لاختبار العرض", 100)
                         for i in range(max(1, count))]
                loss_lines = [AdjustLine(i, "loss", 1) for i in range(count)]
                priced = [Priced(line, 10000, "fifo", None, None, ((i + 1, 1, 10000),), {}, None)
                          for i, line in enumerate(loss_lines)]
                opening_lines = [OpeningLine("customer", 10000, customer_id=i + 1) for i in range(count)]
                quote = SimpleNamespace(planned=[SimpleNamespace(side="asset", line=line) for line in opening_lines],
                                        assets=count * 10000, liabilities=0, equity=0, difference=count * 10000)
                for kind, cls in (("stock", StockAdjustmentDialog), ("opening", OpeningBalancesDialog)):
                    baseline = {getCppPointer(w)[0] for w in app.allWidgets() if isValid(w)}
                    with (patch.object(stock_adjustments, "stocked_items", return_value=items),
                          patch.object(stock_adjustments, "preview", return_value=priced),
                          patch.object(opening_balances, "preview", return_value=quote)):
                        start = time.perf_counter()
                        dlg = cls(session)
                        dlg.show()
                        _settle(app)
                        opened = (time.perf_counter() - start) * 1000
                        dlg.lines = loss_lines if kind == "stock" else opening_lines
                        if kind == "opening":
                            dlg._draft_rows = [("عميل", f"اسم عميل تجريبي طويل {i}", "—", "100.00")
                                               for i in range(count)]
                        start = time.perf_counter()
                        if count:
                            dlg.review()
                        _settle(app)
                        rendered = (time.perf_counter() - start) * 1000
                        ticks = []
                        if hasattr(dlg, "_form_fit"):
                            dlg._form_fit.timeout.connect(lambda ticks=ticks: ticks.append(1))
                        timers = sum(timer.isActive() for timer in dlg.findChildren(QTimer))
                        loop = QEventLoop()
                        idle_cpu = time.process_time()
                        QTimer.singleShot(100, loop.quit)
                        loop.exec()
                        idle_cpu = (time.process_time() - idle_cpu) * 1000
                        info = dict(kind=kind, rows=count, open_ms=round(opened, 2),
                                    review_render_ms=round(rendered, 2), height=dlg.height(),
                                    approval=dlg.post_btn.isEnabled(), idle_fit_ticks=len(ticks),
                                    idle_cpu_ms=round(idle_cpu, 2), active_timers_at_idle=timers,
                                    rss_kib=memory_kib())
                        if ticks:
                            raise RuntimeError("draft keeps refitting while idle")
                        dispose(dlg, app)
                        gc.collect()
                    left = [type(w).__name__ for w in app.allWidgets()
                            if isValid(w) and getCppPointer(w)[0] not in baseline]
                    if left:
                        raise RuntimeError(f"draft widgets survived disposal: {left}")
                    info["widgets_after_close"] = len(left)
                    drafts.append(info)
        finally:
            con.close()
            if previous is None:
                os.environ.pop("MORV_DATA_DIR", None)
            else:
                os.environ["MORV_DATA_DIR"] = previous
    out.mkdir(parents=True, exist_ok=True)
    (out / "document-benchmark.json").write_text(json.dumps({
        "fixture": "prebuilt history results; DB query/seeding time excluded; production async reads",
        "results": results,
        "draft_fixture": "prepared UI preview quotes; pricing and DB query time excluded; no posting",
        "draft_results": drafts}, ensure_ascii=False, indent=2), encoding="utf-8")
    return 0


def main() -> int:
    args = [a for a in sys.argv[1:] if not a.startswith("--")]
    out = Path(args[0] if args else "ui_audit_out")
    if "--benchmark-documents" in sys.argv:
        return benchmark_documents(out)
    if "--benchmark-reports" in sys.argv:
        return benchmark_reports(out)
    native = "--native" in sys.argv
    one = next((a.split("=", 1)[1] for a in sys.argv if a.startswith("--size=")), None)
    if one:
        import faulthandler
        faulthandler.enable()
    if one:      # child process: one screen size per process, since the screen is fixed at start-up
        w, h = (int(v) for v in one.split("x"))
        part = run(out, (w, h), documents_only="--documents-only" in sys.argv)
        print(f"audit: {one} captured {len(part['pages'])} pages, {len(part['dialogs'])} dialogs", flush=True)
        (out / f"report_{one}.json").write_text(json.dumps(part, ensure_ascii=False, indent=1), encoding="utf-8")
        print("audit: report written", flush=True)
        validate_capture_report(out, part, (w, h), documents_only="--documents-only" in sys.argv)
        return 0
    out.mkdir(parents=True, exist_ok=True)
    report: dict = {"pages": {}, "dialogs": {}, "screens": {}}
    for w, h in SIZES:
        env = dict(os.environ)
        if not native:
            env["QT_QPA_PLATFORM"] = f"offscreen:configfile={_screen_config(w, h)}"
        tag = f"{w}x{h}"
        subprocess.run([sys.executable, __file__, str(out), f"--size={tag}"] + (["--native"] if native else []) +
                       (["--documents-only"] if "--documents-only" in sys.argv else []),
                       env=env, check=True)
        part = json.loads((out / f"report_{tag}.json").read_text(encoding="utf-8"))
        report["screens"][tag] = part["screen"]
        report["pages"].update(part["pages"])
        report["dialogs"].update(part["dialogs"])
    (out / "report.json").write_text(json.dumps(report, ensure_ascii=False, indent=1), encoding="utf-8")
    text = "\n".join(f"SCREEN {k}: available {v[0]}x{v[1]}" for k, v in report["screens"].items())
    text += "\n" + summary(report)
    (out / "summary.txt").write_text(text, encoding="utf-8")
    print(text)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
