"""Diagnostic only: profile unmeasured nested tables, with fake data."""
import cProfile
import hashlib
import json
import os
import pstats
import statistics
import tempfile
import time
from pathlib import Path

from PySide6.QtCore import QTimer, Qt, qVersion
from PySide6.QtTest import QTest
from PySide6.QtWidgets import QApplication, QVBoxLayout, QWidget

from morv.core.sales_rules import Payment
from morv.infra import customer_statement, sales, users
from morv.infra.db.bootstrap import open_main_db
from morv.infra.db.connection import transaction
from morv.infra.sales import SaleLineIn
from morv.ui import summary_widgets, theme
from morv.ui.customer_statement_dialog import CustomerStatementDialog
from morv.ui.document_table import HistoryDialog, HistoryRecord
from morv.ui.session import Session
from morv.ui.settings_page import AuditTab
from morv.ui.widgets import dispose


class ReadOnlyHistory(HistoryDialog):
    def reverse_selected(self):
        raise AssertionError("Diagnostic must never reverse a document")


def geometry(view):
    return (view.width(), view.height(), view.viewport().width(), view.viewport().height(),
            tuple(view.columnWidth(i) for i in range(view.model().columnCount())),
            view.horizontalScrollBar().maximum(), view.verticalScrollBar().maximum())


def settle(app, root, view):
    deadline = time.monotonic() + 20
    stable = 0
    previous = None
    while time.monotonic() < deadline:
        app.processEvents()
        current = geometry(view)
        pending = any(timer.isActive() and timer.isSingleShot()
                      for timer in root.findChildren(QTimer))
        stable = stable + 1 if current == previous and not pending else 0
        if stable >= 3:
            return
        previous = current
        QTest.qWait(1)
    raise RuntimeError("Nested table did not settle")


def digest(view):
    model = view.model()
    rows = [[str(model.data(model.index(row, col), Qt.ItemDataRole.DisplayRole))
             for col in range(model.columnCount())] for row in range(model.rowCount())]
    return hashlib.sha256(json.dumps(rows, ensure_ascii=False).encode()).hexdigest()


def run(app, label, build, expected_count):
    timings = []
    reference = None
    report = None
    for index in range(6):
        prof = cProfile.Profile() if index == 5 else None
        start = time.perf_counter_ns()
        if prof:
            prof.enable()
        root, view = build()
        try:
            created = time.perf_counter_ns()
            root.show()
            shown = time.perf_counter_ns()
            settle(app, root, view)
            finished = time.perf_counter_ns()
            if prof:
                prof.disable()
            assert view.model().rowCount() == expected_count, label
            snap = (geometry(view), digest(view))
            if reference is None:
                reference = snap
            assert snap == reference, (label, snap[0], reference[0])
            if prof:
                stats = pstats.Stats(prof)
                top = sorted(stats.stats.items(), key=lambda kv: kv[1][3], reverse=True)[:15]
                report = [{"function": f"{Path(k[0]).name}:{k[1]}:{k[2]}",
                           "calls": v[1], "cum_ms": v[3] * 1000} for k, v in top]
            else:
                timings.append({"build_ms": (created - start) / 1e6,
                                "show_ms": (shown - created) / 1e6,
                                "total_ms": (finished - start) / 1e6})
        finally:
            dispose(root, app)
    result = {"label": label, "rows": expected_count, "geometry": reference[0],
              "row_hash": reference[1], "samples": timings,
              "medians_ms": {key: statistics.median(x[key] for x in timings) for key in timings[0]},
              "profile": report}
    print("NESTED_DIAG " + json.dumps(result, ensure_ascii=False), flush=True)
    return result


def summary(n, multiline):
    root = QWidget()
    root.resize(430, 650)
    layout = QVBoxLayout(root)
    if multiline:
        headers = ["الحركة", "الكمية", "التاريخ"]
        rows = [(f"صرف\nسبب اختيار الدفعة {i}", "1", "2026-12-01 12:00") for i in range(n)]
    else:
        headers = ["القسط", "الاستحقاق", "المبلغ", "الأصل", "الفائدة"]
        rows = [(str(i), "2026-12-01", "1,500.00", "1,300.00", "200.00") for i in range(n)]
    view = summary_widgets.add_table(layout, headers, rows, multiline_rows=multiline,
                                     one_line_dates=multiline, keep_table=not multiline)
    return root, view


def history(n):
    root = ReadOnlyHistory("سجل تجريبي", headings=["المستند", "التاريخ", "القيمة"],
                           money_columns=(2,), reverse_text="عكس")
    root.set_records([HistoryRecord(i, (f"SI-{i:06d}", "2026-12-01", 1000), False)
                      for i in range(n)])
    return root, root.view


def main():
    app = QApplication([])
    app.setQuitOnLastWindowClosed(False)
    app.setLayoutDirection(Qt.LayoutDirection.RightToLeft)
    theme.load_bundled_fonts()
    theme.apply(app)
    print("NESTED_ENV " + qVersion(), flush=True)
    reports = []
    target = Path("nested-table-evidence.json")

    def record(label, build, count):
        reports.append(run(app, label, build, count))
        target.write_text(json.dumps(reports, indent=2, ensure_ascii=False), encoding="utf-8")

    for count in (30, 300, 1000):
        record("nested-multiline", lambda: summary(count, True), count)
        record("nested-schedule", lambda: summary(count, False), count)
        record("document-history", lambda: history(count), count)
    with tempfile.TemporaryDirectory(prefix="morv-nested-") as folder:
        os.environ["MORV_DATA_DIR"] = folder
        con = open_main_db(Path(folder) / "fake.db")
        try:
            admin = users.create_user(con, None, "admin", "Fake manager", "Admin12345", "manager")
            customer = con.execute(
                "INSERT INTO customers(name,name_norm,mobile,credit_limit) VALUES (?,?,?,?) RETURNING id",
                ("عميل وهمي", "عميل وهمي", "01000000011", 5000000)).fetchone()[0]
            item = con.execute(
                "INSERT INTO items(kind,code,name,name_norm,price_retail,price_wholesale,price_super) "
                "VALUES ('service','SV-DIAG','خدمة','خدمه',1000,1000,1000) RETURNING id").fetchone()[0]
            for i in range(1000):
                sales.post_sale(con, admin, request_key=f"nested-sale-{i:06d}",
                                customer_id=customer, lines=[SaleLineIn(item, 1, 1000)],
                                payments=[Payment("credit", 1000)], sale_date="2026-12-01")
            st = customer_statement.statement(con, customer)
            assert len(st.rows) == 1000 and st.closing == 1000000
            with transaction(con):
                for i in range(1000):
                    users.audit(con, admin, "sale.post", "sale", i, f"بيان تجريبي طويل {i} " * 4)
            before = hashlib.sha256("\n".join(con.iterdump()).encode()).hexdigest()
            con.execute("PRAGMA query_only=ON")

            def statement():
                dlg = CustomerStatementDialog("عميل وهمي", lambda a, b:
                                              customer_statement.statement(con, customer, a, b))
                assert dlg.statement == st
                return dlg, dlg.view

            def audit(count):
                tab = AuditTab(Session(con, admin))
                tab.resize(1100, 650)
                # Initial show refreshes; load pages from the actual model afterwards.
                tab.show()
                while tab.model.rowCount() < count:
                    prior = tab.model.rowCount()
                    tab.load_older()
                    assert tab.model.rowCount() > prior
                assert tab.model.rows == users.audit_rows(con, count)
                return tab, tab.view

            record("customer-statement-real-ledger", statement, 1000)
            for count in (200, 1000):
                record("settings-audit-real-reader", lambda: audit(count), count)
            assert hashlib.sha256("\n".join(con.iterdump()).encode()).hexdigest() == before
            assert con.execute("PRAGMA integrity_check").fetchall() == [("ok",)]
            assert not con.execute("PRAGMA foreign_key_check").fetchall()
            print("NESTED_DATABASE unchanged=true integrity=ok foreign_keys=0", flush=True)
        finally:
            con.close()
            os.environ.pop("MORV_DATA_DIR", None)


if __name__ == "__main__":
    main()
