"""Render the actual new document routes and measure full-report actions without external delivery."""
import json
import os
import subprocess
import sys
import tempfile
from dataclasses import replace
from datetime import date
from pathlib import Path
from threading import get_ident
from time import perf_counter
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from tools.ui_audit import SIZES, _capture_checked, _screen_config, _settle


def seed(con, actor):
    from morv.core.email_policy import EmailConfig
    from morv.infra import (customers, email_config, internal_recipients, opening_balances,
                            shop, suppliers, treasury, whatsapp, whatsapp_consents)

    customer = customers.create(con, actor, customers.Customer(
        None, "عميل الأرصدة التجريبي", "01000000011", email="customer@example.com", email_ok=True))
    supplier = suppliers.create(con, actor, suppliers.Supplier(
        None, "مورد السداد التجريبي", "01000000022", email="supplier@example.com", email_ok=True))
    day = date.today().isoformat()
    line = opening_balances.OpeningLine
    opening = opening_balances.post_opening(con, actor, request_key="audit-opening", opening_date=day,
        lines=[line("account", 10000000, account="1110"),
               line("customer", 100000, customer_id=customer.id),
               line("supplier", 200000, supplier_id=supplier.id),
               line("retained", 9900000)])
    payment = treasury.post_movement(con, actor, request_key="audit-payment", kind="supplier_payment",
        amount=50000, memo="سداد مورد", money_account="1110", supplier_id=supplier.id,
        movement_date=day, confirmed=True)
    creditor = treasury.add_personal_creditor(con, actor, "مسؤول تجريبي")
    direct = treasury.pay_supplier_personal(con, actor, request_key="audit-direct", creditor_id=creditor,
        supplier_id=supplier.id, amount=20000, memo="سداد مباشر", confirmed=True)
    transfer = treasury.post_movement(con, actor, request_key="audit-transfer", kind="transfer",
        amount=100000, memo="تحويل داخلي", money_account="1110", other_account="1210",
        movement_date=day, confirmed=True)
    shop.save_identity(con, actor, shop.Shop(name="مورف — معاينة داخلية", phone="01000000099"))
    cfg = EmailConfig(enabled=True, host="smtp.example.com", username="shop@example.com",
                      sender="shop@example.com", sender_name="Morv Tires")
    email_config.save(con, actor, cfg, expected=email_config.load(con))
    old = whatsapp.load(con)
    whatsapp.save(con, actor, replace(old, enabled=True, enabled_types=(
        "internal_document", "customer_opening_balance", "supplier_opening_balance",
        "supplier_payment", "supplier_direct")), expected=old)
    for party, obj, kinds in (
            ("customer", customer, ("customer_opening_balance",)),
            ("supplier", supplier, ("supplier_opening_balance", "supplier_payment", "supplier_direct"))):
        for kind in kinds:
            whatsapp_consents.grant(con, actor, party, obj.id, kind, obj.mobile, confirmed=True, expected=None)
    internal_recipients.save(con, actor, "محاسب تجريبي", "internal@example.com", "01000000088",
                             expected=internal_recipients.load(con), confirmed=True)
    return customer, supplier, opening, payment, direct, transfer


def capture_routes(win, app, out, tag, h, fixtures):
    from PySide6.QtWidgets import QPushButton
    from morv.infra import party_account
    from morv.ui import party_account_documents, printing
    from morv.ui.email_documents import EmailComposeDialog
    from morv.ui.whatsapp_documents import SharedDocumentWhatsAppPreview
    from tools.record_action_checks import inspect_document_popup

    session = win.session
    con, actor = session.con, session.user
    customer, supplier, opening, payment, direct, transfer = fixtures
    evidence = {"pages": {}, "dialogs": {}}
    case = ""

    def shot(widget, suffix, dialog=True):
        name = f"{case}_{suffix}_{tag}"
        widget.show()
        _capture_checked(widget, app, out, name, evidence, dialog=dialog, screen_h=h)
        info = evidence["dialogs" if dialog else "pages"][name]
        if (dialog and info["outside_screen"]) or any(not b["in_scroll"] for b in info["clipped_buttons"]):
            raise RuntimeError(f"audit: inaccessible controls or dialog: {name}")

    def channels(menu):
        actions = menu.actions()
        assert {a.text() for a in actions} == {"البريد الإلكتروني", "واتساب"}, case
        assert all(a.isEnabled() and not a.icon().isNull() and a.isIconVisibleInMenu() for a in actions), case
        for action in actions:
            action.trigger()

    def email(dlg):
        assert dlg.data.document == expected, case
        shot(dlg, "email")
        dlg.hide()
        return 0

    def wa(dlg):
        dlg.phone.setCurrentIndex(1)
        assert dlg.prepared is not None and dlg.prepared.document == expected, case
        shot(dlg, "whatsapp")
        dlg.hide()
        return 0

    def preview(dlg):
        nonlocal expected
        expected = dlg.table
        shot(dlg, "document")
        buttons = [b for b in dlg.findChildren(QPushButton) if b.text() == "إرسال" and b.menu() is not None]
        assert len(buttons) == 1, case
        channels(buttons[0].menu())
        dlg.hide()
        return 0

    def party_record(kind, obj, key):
        record = party_account.record(con, actor, kind, obj.id, key)
        party_account_documents.open_record(win, session, kind, obj.id, record)

    expected = None
    with patch.object(EmailComposeDialog, "exec", email), patch.object(SharedDocumentWhatsAppPreview, "exec", wa), \
            patch.object(printing.ReportPreview, "exec", preview):
        for case, kind, obj, key in (
                ("customer_opening", "customer", customer, ("opening_balance", opening.id)),
                ("supplier_opening", "supplier", supplier, ("opening_balance", opening.id)),
                ("supplier_payment", "supplier", supplier, ("supplier_payment", payment.id)),
                ("supplier_direct", "supplier", supplier, ("supplier_direct", direct.id))):
            party_record(kind, obj, key)
            _settle(app)
            for suffix in ("document", "email", "whatsapp"):
                assert f"{case}_{suffix}_{tag}" in evidence["dialogs"]

        win.go_key("settings")
        _settle(app)
        settings_page = win.pages["settings"]
        case = "internal_recipient"
        assert settings_page.open_page("internal_recipient")
        shot(win, "settings", False)
        case = "opening_internal"
        assert settings_page.open_page("opening")
        shot(win, "status", False)
        settings_page.opening_tab.document_btn.click()
        _settle(app)

        win.go_key("treasury")
        _settle(app)
        page = win.pages["treasury"]
        for case, movement, text in (("treasury_payment", payment, "سند سداد المورد"),
                                     ("treasury_transfer", transfer, "مستند الحركة")):
            row_id = con.execute("SELECT l.id FROM journal_lines l JOIN treasury_movements m "
                                 "ON m.journal_entry_id=l.entry_id WHERE m.id=? AND l.account_code='1110'",
                                 (movement.id,)).fetchone()[0]
            page.show_preview_id(row_id)
            _settle(app)
            shot(win, "row", False)
            button = next(b for _, buttons in page._action_groups for b in buttons if b.text() == text)
            button.click()
            _settle(app)
            for suffix in ("document", "email", "whatsapp"):
                assert f"{case}_{suffix}_{tag}" in evidence["dialogs"]

        win.go_key("reports")
        _settle(app)
        page = win.pages["reports"]
        case = "internal_report"
        expected = page.table
        assert page.share_report_btn.isEnabled() and page.print_report_btn.isEnabled()
        shot(win, "header", False)

        def popup(menu):
            shot(menu, "menu", False)
            menu.hide()
            channels(menu)

        inspect_document_popup(page.share_report, popup)
        _settle(app)

    required = {
        f"{kind}_{suffix}_{tag}"
        for kind in ("customer_opening", "supplier_opening", "supplier_payment", "supplier_direct",
                     "opening_internal", "treasury_payment", "treasury_transfer")
        for suffix in ("document", "email", "whatsapp")
    } | {f"internal_report_{suffix}_{tag}" for suffix in ("email", "whatsapp")}
    if required - evidence["dialogs"].keys():
        raise RuntimeError(f"missing document captures: {sorted(required - evidence['dialogs'].keys())}")
    (out / f"layout_{tag}.json").write_text(json.dumps(evidence, ensure_ascii=False, indent=2), encoding="utf-8")


def benchmark(win, app, out):
    import re
    from collections import Counter
    from contextlib import ExitStack
    from io import BytesIO

    from pypdf import PdfReader, PdfWriter
    from PySide6.QtCore import QTimer
    from PySide6.QtGui import QTextDocument
    from PySide6.QtPrintSupport import QPrinter
    from morv.core.money import fmt
    from morv.infra import email_documents, ledger, reports
    from morv.infra.db.connection import transaction
    from morv.ui import printing, report_export
    from morv.ui.email_documents import EmailComposeDialog
    from morv.ui.whatsapp_documents import SharedDocumentWhatsAppPreview
    from morv.ui.widgets import dispose
    from tests.qt_app import wait_until
    from tools.ci_resource_sampler import read_process_metrics

    con, actor = win.session.con, win.session.user
    ui_thread = get_ident()
    original = reports.build_for
    results, violations = [], []
    # The comparison at 25255a0 established the cooperative strategy.
    # Both runs below exercise the actual production renderer, including its
    # checkpoints. The profiled run retains the original native-stage evidence.
    modes = ("profiled", "plain")
    day = date.today().isoformat()
    win.go_key("reports")
    page = win.pages["reports"]
    page.report_combo.setCurrentIndex(page.report_combo.findData("journal"))
    _settle(app)

    def marker(index):
        return "AUDIT" + "".join(chr(65 + (index // (26 ** n)) % 26) for n in (3, 2, 1, 0)) + "END"

    def verify_pdf(data, expected, painted_pages):
        """Independent output check, outside the measured preparation interval."""
        assert data.startswith(b"%PDF-") and data.rstrip().endswith(b"%%EOF")
        reader = PdfReader(BytesIO(data), strict=True)
        assert painted_pages > 0 and len(reader.pages) == painted_pages, "incomplete PDF page count"
        texts = [p.extract_text() for p in reader.pages]
        assert all(t.strip() for t in texts), "empty PDF page"
        text = "\n".join(texts)
        wanted = re.findall(r"AUDIT[A-Z]{4}END", " ".join(
            str(cell) for _, cells in expected.rows for cell in cells))
        actual = re.findall(r"AUDIT[A-Z]{4}END", re.sub(r"\s+", "", text))
        assert actual == wanted, ("missing, duplicated or reordered journal entries", len(actual), len(wanted))
        money = Counter(fmt(cell) for _, cells in expected.rows
                        for cell, kind in zip(cells, expected.kinds, strict=True)
                        if kind == reports.MONEY and type(cell) is int)
        amounts = Counter(re.findall(r"(?<![\d,.])[-+]?\d[\d,]*\.\d{2}(?![\d.,])", text))
        assert amounts == money, ("missing or duplicated financial values", money - amounts, amounts - money)
        return len(reader.pages)

    def measure(name, line_count, callback, expected=None, *, mode="profiled"):
        calls, native, completed, rss, pauses, attempts = [], [], [], [], [], []
        ticks = [perf_counter()]

        def sample_memory():
            rss.append(read_process_metrics(os.getpid())[1])

        sample_memory()
        memory_timer = QTimer(interval=100)
        memory_timer.timeout.connect(sample_memory)

        def timed(label, fn, *args, **kwargs):
            start = perf_counter()
            try:
                return fn(*args, **kwargs)
            finally:
                end = perf_counter()
                if end - start >= 0.05:
                    native.append((label, get_ident() == ui_thread, start, end))

        class MeasuredDocument(QTextDocument):
            # Delegate to exactly the same Qt renderer; distinguish the long
            # native operations from Python/SQL time and from event-loop gaps.
            def setHtml(self, *args):
                return timed("setHtml", super().setHtml, *args)

            def setTextWidth(self, *args):
                return timed("setTextWidth", super().setTextWidth, *args)

            def setPageSize(self, *args):
                return timed("setPageSize", super().setPageSize, *args)

            def pageCount(self):
                return timed("pageCount", super().pageCount)

            def size(self):
                return timed("size", super().size)

            def drawContents(self, *args):
                return timed("drawContents", super().drawContents, *args)

        original_paint = report_export.paint_device
        original_sleep = report_export.sleep
        original_page_documents = report_export._page_documents

        def observe_layout(*args, **kwargs):
            result = original_page_documents(*args, **kwargs)
            attempts.append(len(args[0].rows))
            return result

        def observe_sleep(seconds):
            # Observe the actual production pause, never inject a candidate
            # scheduling policy or change the sleep duration in the audit.
            assert get_ident() != ui_thread, "render pause on GUI thread"
            assert seconds == report_export._RENDER_YIELD_SECONDS == 0.001
            before = perf_counter()
            original_sleep(seconds)
            pauses.append(perf_counter() - before)

        def paint(*args, **kwargs):
            pages = timed("paint_device", original_paint, *args, **kwargs)
            completed.append(pages)
            return pages
        pulse = QTimer(interval=10)
        pulse.timeout.connect(lambda: ticks.append(perf_counter()))

        def build(*args, **kwargs):
            start = perf_counter()
            try:
                return original(*args, **kwargs)
            finally:
                calls.append((get_ident() == ui_thread, (perf_counter() - start) * 1000))

        start = perf_counter()
        pulse.start()
        memory_timer.start()
        try:
            with ExitStack() as stack:
                stack.enter_context(patch.object(reports, "build_for", build))
                stack.enter_context(patch.object(report_export, "paint_device", paint))
                stack.enter_context(patch.object(report_export, "sleep", observe_sleep))
                stack.enter_context(patch.object(report_export, "_page_documents", observe_layout))
                if mode == "profiled":
                    stack.enter_context(patch.object(report_export, "QTextDocument", MeasuredDocument))
                output = callback()
                assert wait_until(lambda: not page._exporting, timeout_ms=120000), name
                app.processEvents()
        finally:
            pulse.stop()
            memory_timer.stop()
        end = perf_counter()
        ticks.append(end)
        sample_memory()
        verified = None
        if expected is not None:
            assert len(completed) == 1, ("render did not successfully finish once", completed)
            if isinstance(output, tuple):
                output, reviewed_pages = output
                assert reviewed_pages == completed[0], "attachment preview and PDF page counts differ"
            verified = verify_pdf(output, expected, completed[0])
            if line_count > reports.JOURNAL_LIMIT:
                # Every actual bounded layout attempt (including a rejected
                # short-tail candidate) and every painted page must yield.
                # Content measurement yields once per scan block and sample.
                assert attempts and max(attempts) <= report_export._LAYOUT_ROWS
                expected_pauses = len(attempts) + verified + len(expected.rows) // report_export._LAYOUT_ROWS + 1
                if name == "email_attachment_review":
                    expected_pauses += 1
                assert len(pauses) == expected_pauses, ("missing production checkpoints", len(pauses), expected_pauses)
            else:
                assert not pauses, "small synchronous document was delayed"
        gap_start, gap_end = max(zip(ticks[:-1], ticks[1:], strict=True), key=lambda pair: pair[1] - pair[0])
        spans = [{"stage": label, "ui_thread": ui, "start_ms": round((a-start)*1000, 1),
                  "duration_ms": round((b-a)*1000, 1),
                  "longest_gap_overlap_ms": round(max(0, min(b, gap_end)-max(a, gap_start))*1000, 1)}
                 for label, ui, a, b in sorted(native, key=lambda item: item[2])]
        row = {"operation": name, "lines": line_count, "mode": mode,
               "elapsed_ms": round((end-start)*1000, 1),
               "max_event_gap_ms": round((gap_end-gap_start)*1000, 1),
               "longest_gap_start_ms": round((gap_start-start)*1000, 1),
               "report_builds": len(calls), "ui_builds": sum(ui for ui, _ in calls),
               "ui_build_ms": round(sum(ms for ui, ms in calls if ui), 1)}
        row["native_stages"] = spans
        row["verified_pdf_pages"] = verified
        row["sampled_peak_rss_bytes"] = max(rss)
        row["checkpoints"] = len(pauses)
        row["layout_attempts"] = len(attempts)
        row["checkpoint_wait_ms"] = round(sum(pauses)*1000, 1)
        results.append(row)
        print("MORV-INTERNAL-BENCH", json.dumps(row), flush=True)
        (out / "report_action_benchmark.json").write_text(json.dumps(results, indent=2), encoding="utf-8")
        # The previous 3214-line run blocked the GUI for 3.5–8.2 seconds.
        # Allow CI scheduling variance, but reject a recurrence of the measured multi-second freeze.
        if line_count > reports.JOURNAL_LIMIT and name != "share_menu" and row["max_event_gap_ms"] > 1500:
            violations.append(row)

    def scenario(amount):
        if amount:
            with transaction(con):
                for i in range(amount):
                    ledger.post_entry(con, actor, day, "test", i + 1, "قيد قياس وهمي " + marker(i),
                                      [("1110", 100, 0), ("4110", 0, 100)])
        page.reload()
        _settle(app)
        scope = page._loaded_scope
        expected = reports.build_for(con, actor, scope.key, scope.start, scope.end, full=True)
        line_count = sum(kind == "line" for kind, _ in expected.rows)
        if amount:
            assert line_count > reports.JOURNAL_LIMIT and len(expected.rows) > len(page.table.rows)
            # A syntactically complete but empty PDF must never pass.
            blank = BytesIO()
            writer = PdfWriter()
            writer.add_blank_page(width=595, height=842)
            writer.write(blank)
            try:
                verify_pdf(blank.getvalue(), expected, 1)
            except AssertionError:
                pass
            else:
                raise AssertionError("empty PDF passed the independent check")
        entries = []

        def sharing():
            with patch.object(printing, "popup_document_entries", lambda _, values: entries.extend(values)):
                page.share_report()
                assert wait_until(lambda: bool(entries) or not page._exporting, timeout_ms=120000)
                assert {entry[0] for entry in entries} == {"البريد الإلكتروني", "واتساب"}

        measure("share_menu", line_count, sharing)
        ref = email_documents.Ref("internal_report", 1, report_scope=scope)

        def print_full(mode):
            suffix = "" if mode == "profiled" else f"_{mode}"
            path = out / f"journal_print_{line_count}{suffix}.pdf"
            path.unlink(missing_ok=True)
            printer = QPrinter()
            printer.setOutputFormat(QPrinter.OutputFormat.PdfFormat)
            printer.setOutputFileName(str(path))
            outcome = []
            original_print = printing.ReviewedReportActions.print_document

            def print_reviewed(actions):
                result = original_print(actions)
                outcome.append(result)
                return result

            with patch.object(printing, "printer_for", return_value=printer), \
                    patch.object(printing.ReviewedReportActions, "print_document", print_reviewed), \
                    patch.object(report_export, "paint_device", wraps=report_export.paint_device) as paint:
                page.print_report()
                assert wait_until(lambda: not page._exporting, timeout_ms=120000)
                assert outcome == [True], ("print did not succeed", page.notice.text())
                assert paint.call_count == 1 and paint.call_args.args[0] == expected
            return path.read_bytes()

        def email():
            dlg = EmailComposeDialog(win.session, ref, win)
            try:
                assert dlg.data.document == expected
                reviewed = []

                def inspect_preview(preview):
                    reviewed.append(preview.page_count)
                    assert not preview._source.isNull()
                    return 0

                with patch.object(printing.ReportPreview, "exec", inspect_preview):
                    dlg.review_attachment()
                assert dlg.pdf is not None and dlg.send_btn.isEnabled(), dlg.notice.text()
                assert len(reviewed) == 1 and reviewed[0] > 0, "attachment was not reviewed"
                return dlg.pdf, reviewed[0]
            finally:
                dispose(dlg, app)

        def wa(mode):
            dlg = SharedDocumentWhatsAppPreview(win.session, "internal_report", 1, 1, win, report_scope=scope)
            try:
                dlg.phone.setCurrentIndex(1)
                assert dlg.prepared is not None and dlg.prepared.document == expected
                suffix = "" if mode == "profiled" else f"_{mode}"
                path = out / f"journal_whatsapp_{line_count}{suffix}.pdf"
                path.unlink(missing_ok=True)
                assert dlg._write_pdf_attachment(dlg.prepared, str(path)), dlg.notice.text()
                return path.read_bytes()
            finally:
                dispose(dlg, app)

        def download(mode):
            suffix = "" if mode == "profiled" else f"_{mode}"
            path = out / f"journal_download_{line_count}{suffix}.pdf"
            path.unlink(missing_ok=True)
            page.export_pdf_to(str(path))
            assert wait_until(lambda: not page._exporting, timeout_ms=120000)
            return path.read_bytes()

        # Retain the original profiled pass and verify the actual production
        # paths again without the native QTextDocument diagnostic wrappers.
        operations = (
            ("print_pdf_device", print_full),
            ("email_attachment_review", lambda _mode: email()),
            ("whatsapp_attachment", wa),
            ("download_pdf", download),
        )

        def compare(name, action, mode):
            _settle(app)
            measure(name, line_count, lambda: action(mode), expected, mode=mode)
            assert reports.build_for(con, actor, scope.key, scope.start, scope.end, full=True) == expected

        for name, action in operations:
            compare(name, action, "profiled")
        if amount:
            for name, action in operations:
                compare(name, action, "plain")
            # Compare the previous automatic, independently sized chunks
            # against the new actual layout on identical data, outside timing.
            from morv.infra import shop
            identity = shop.load(con)
            stamp = day + " 12:00"
            rect = report_export._page_layout(expected).paintRectPixels(report_export._DPI)
            width, height = rect.width(), rect.height()
            control = []
            for index, part in enumerate(report_export._report_parts(expected)):
                body, body_height, footer_height = report_export._page_documents(
                    part, identity, stamp, actor.display_name, width, height, include_header=index == 0)
                control.append(report_export._LayoutPart(part, body, body_height, footer_height,
                                                        max(1, body.pageCount()), index == 0, ()))
            actual = list(report_export._layout_parts(expected, identity, stamp, actor.display_name, width, height))

            def geometry(parts):
                positions = [report_export._column_geometry(part.body)[0] for part in parts]
                tails = [report_export._last_page_fraction(part) for part in parts[:-1]]
                return {"pages": sum(part.pages for part in parts),
                        "short_intermediate_pages": sum(value < 0.5 for value in tails),
                        "tail_fractions": tails,
                        "column_positions": positions,
                        "column_drift_px": max(max(col) - min(col) for col in zip(*positions, strict=True))}

            before, after = geometry(control), geometry(actual)
            evidence = {"previous": before, "current": after}
            (out / "report_layout_comparison.json").write_text(json.dumps(evidence, indent=2), encoding="utf-8")
            print("MORV-LAYOUT-COMPARISON", json.dumps(evidence), flush=True)
            assert tuple(row for part in actual for row in part.table.rows) == expected.rows
            assert all(0 < len(part.table.rows) <= report_export._LAYOUT_ROWS for part in actual)
            assert after["column_drift_px"] <= 2, evidence
            assert after["pages"] <= before["pages"], evidence
            if before["short_intermediate_pages"]:
                assert after["short_intermediate_pages"] < before["short_intermediate_pages"], evidence
            else:
                assert after["short_intermediate_pages"] == 0, evidence

    for amount in (0, 1600):
        scenario(amount)
    large = [row for row in results if row["lines"] > reports.JOURNAL_LIMIT and row["operation"] != "share_menu"]
    comparison = []
    for name in ("print_pdf_device", "email_attachment_review", "whatsapp_attachment", "download_pdf"):
        records = {row["mode"]: row for row in large if row["operation"] == name}
        assert set(records) == set(modes), (name, records.keys())
        assert len({row["verified_pdf_pages"] for row in records.values()}) == 1, (name, records)
        comparison.append({"operation": name, "modes": {
            mode: {key: records[mode][key] for key in (
                "elapsed_ms", "max_event_gap_ms", "verified_pdf_pages", "sampled_peak_rss_bytes",
                "checkpoints", "checkpoint_wait_ms")} for mode in modes}})
    summary = {"platform": sys.platform, "pause_seconds": report_export._RENDER_YIELD_SECONDS, "limit_ms": 1500,
               "comparison": comparison, "all_operations_pass": {
                   mode: all(row["max_event_gap_ms"] <= 1500 for row in large if row["mode"] == mode)
                   for mode in modes}}
    (out / "report_scheduling_comparison.json").write_text(json.dumps(summary, indent=2), encoding="utf-8")
    print("MORV-SCHEDULING-COMPARISON", json.dumps(summary), flush=True)
    if violations:
        raise RuntimeError(f"report rendering blocked GUI: {violations}")


def run(out, size):
    from PySide6.QtGui import QDesktopServices
    from PySide6.QtWidgets import QApplication
    from morv.infra import email_transport, users
    from morv.infra.db.bootstrap import open_main_db
    from morv.ui import theme
    from morv.ui.session import Session
    from morv.ui.shell import MainWindow
    from morv.ui.widgets import dispose

    app = QApplication([])
    theme.load_bundled_fonts()
    w, h = size
    geo = app.primaryScreen().availableGeometry()
    assert (geo.width(), geo.height()) == (w, h), (geo.width(), geo.height(), size)
    with tempfile.TemporaryDirectory(prefix="morv-internal-audit-") as folder, \
            patch.dict(os.environ, {"MORV_DATA_DIR": folder}), \
            patch.object(QDesktopServices, "openUrl", side_effect=AssertionError("external WhatsApp forbidden")), \
            patch.object(email_transport, "deliver", side_effect=AssertionError("external email forbidden")):
        con = open_main_db(Path(folder) / "audit.db")
        try:
            actor = users.create_user(con, None, "admin", "مدير تجريبي", "Admin12345", "manager")
            fixtures = seed(con, actor)
            win = MainWindow(Session(con, actor), app)
            try:
                win.health_timer.stop()
                win.resize(w - 12, h - 48)
                win.show()
                for dark in (False, True):
                    if win.dark != dark:
                        win.toggle_theme()
                    tag = f"{w}x{h}_{'dark' if dark else 'light'}"
                    capture_routes(win, app, out, tag, h, fixtures)
                if size == (1366, 768):
                    benchmark(win, app, out)
                assert con.execute("PRAGMA integrity_check").fetchone()[0] == "ok"
                assert not con.execute("PRAGMA foreign_key_check").fetchall()
            finally:
                dispose(win, app)
        finally:
            con.close()


if __name__ == "__main__":
    out = Path(sys.argv[1]).resolve()
    out.mkdir(parents=True, exist_ok=True)
    if len(sys.argv) == 3:
        size = tuple(map(int, sys.argv[2].split("x")))
        run(out, size)
    else:
        failed = []
        for w, h in SIZES:
            env = dict(os.environ, QT_QPA_PLATFORM=f"offscreen:configfile={_screen_config(w, h)}")
            result = subprocess.run([sys.executable, __file__, str(out), f"{w}x{h}"], env=env, check=False)
            if result.returncode:
                failed.append((f"{w}x{h}", result.returncode))
        if failed:
            raise SystemExit(f"internal document audit failed: {failed}")
