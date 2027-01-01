"""Reject incomplete visual evidence and exercise the real purchase audit workspace."""
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from tests import test_ui_w6_customer_dialogs
from tests.qt_app import own_widget, require_qt
from tools.ui_audit import _save_png, validate_capture_report


class AuditEvidenceTest(unittest.TestCase):
    def test_missing_captures_report_errors_and_empty_images_are_rejected(self):
        from tools.sale_quote_samples import QUOTE_CAPTURE_STATES

        with tempfile.TemporaryDirectory() as folder:
            out = Path(folder)
            report = {"pages": {}, "dialogs": {}}
            with self.assertRaisesRegex(RuntimeError, "dlg_whatsapp_quick"):
                validate_capture_report(out, report, (1366, 768))
            for mode in ("light", "dark"):
                tag = f"1366x768_{mode}"
                for state in QUOTE_CAPTURE_STATES:
                    name = f"dlg_sale_quote_{state}_{tag}"
                    report["dialogs"][name] = {}
                    (out / f"{name}.png").write_bytes(b"sample")
                (out / f"sale_quote_export_{tag}.png").write_bytes(b"sample")
                report["dialogs"][f"dlg_sale_quote_document_{tag}"]["export_png"] = {
                    "width": 1440, "height": 900, "bytes": 6}
                for state in ("manual", "saved", "sent"):
                    name = f"dlg_email_{state}_{tag}"
                    report["dialogs"][name] = {}
                    (out / f"{name}.png").write_bytes(b"sample")
                for state in ("choose", "message"):
                    name = f"dlg_whatsapp_sale_{state}_{tag}"
                    report["dialogs"][name] = {}
                    (out / f"{name}.png").write_bytes(b"sample")
                for kind in ("customer", "supplier"):
                    for form, states in (("quick", ("checked", "unchecked")),
                                         ("card", ("folded", "expanded"))):
                        for state in states:
                            name = f"dlg_whatsapp_{form}_{kind}_{state}_{tag}"
                            report["dialogs"][name] = {}
                            (out / f"{name}.png").write_bytes(b"sample")
            validate_capture_report(out, report, (1366, 768), documents_only=True)
            quote_png = out / "sale_quote_export_1366x768_light.png"
            quote_png.write_bytes(b"")
            with self.assertRaisesRegex(RuntimeError, "invalid quote PNG evidence"):
                validate_capture_report(out, report, (1366, 768), documents_only=True)
            quote_png.write_bytes(b"sample")
            name = "dlg_whatsapp_quick_customer_checked_1366x768_light"
            (out / f"{name}.png").write_bytes(b"")
            with self.assertRaisesRegex(RuntimeError, "missing or empty PNG"):
                validate_capture_report(out, report, (1366, 768), documents_only=True)
            report["dialogs"][name] = {"error": "forced capture failure"}
            with self.assertRaisesRegex(RuntimeError, "forced capture failure"):
                validate_capture_report(out, report, (1366, 768), documents_only=True)

    def test_failed_png_save_is_not_success(self):
        from unittest.mock import Mock

        image = Mock()
        image.save.return_value = False
        with self.assertRaisesRegex(RuntimeError, "cannot save"):
            _save_png(image, Path("sample.png"))

    def test_visual_workflow_commands_have_independent_exit_status(self):
        workflow = (Path(__file__).resolve().parents[1] / ".github/workflows/ci.yml").read_text(
            encoding="utf-8")
        scripts = ("tools/ui_audit.py", "tools/ui_audit_parallel.py", "tools/rfq_samples.py",
                   "tools/w7_visual.py", "tools/print_samples.py")
        calls = [line.strip() for line in workflow.splitlines()
                 if any(f"python {script} " in line for script in scripts)]
        expected = [
            "run: python tools/w7_visual.py notification_evidence",
            "run: python tools/print_samples.py print_win",
            "run: python tools/rfq_samples.py print_win/rfq",
            "run: python tools/ui_audit_parallel.py capture ui_audit_out --size ${{ matrix.part }}",
            "run: python tools/rfq_samples.py ui_audit_out/rfq",
            "run: python tools/ui_audit.py ui_audit_out --benchmark-documents",
            "run: python tools/ui_audit.py ui_audit_out --benchmark-reports",
            "run: python tools/w7_visual.py ui_audit_out/w7",
            "run: python tools/print_samples.py ui_audit_out/print",
            "run: python tools/ui_audit_parallel.py mark ui_audit_out --part ${{ matrix.part }}",
            "run: python tools/ui_audit_parallel.py collect ui_audit_out --parts ui_audit_parts",
        ]
        self.assertCountEqual(calls, expected)
        self.assertIn('part: ["1366x768", "1920x1080", "1093x614", "samples"]', workflow)
        self.assertIn("needs: ui-audit-parts", workflow)
        self.assertIn('run: test "$PARTS_RESULT" = success', workflow)

    def test_parallel_capture_preserves_original_child_and_exit_status(self):
        import os
        import subprocess
        import sys
        from tools import ui_audit_parallel

        with tempfile.TemporaryDirectory() as folder:
            out = Path(folder)
            env = dict(os.environ, QT_QPA_PLATFORM="offscreen:configfile=screen.json")
            with patch.object(ui_audit_parallel, "child_env", return_value=env) as child_env, \
                    patch.object(ui_audit_parallel.subprocess, "run") as run:
                run.side_effect = subprocess.CalledProcessError(1, "ui_audit")
                with self.assertRaises(subprocess.CalledProcessError):
                    ui_audit_parallel.capture(out, "1093x614")
                child_env.assert_called_once_with("1093x614")
                run.assert_called_once_with(
                    [sys.executable, str(ui_audit_parallel.ROOT / "tools/ui_audit.py"),
                     str(out.resolve()), "--size=1093x614"], env=env, check=True)


@require_qt()
class PurchaseAuditWorkspaceTest(unittest.TestCase):
    setUp = test_ui_w6_customer_dialogs.CustomerCentralDialogTest.setUp

    def test_real_vat_capture_uses_invoice_stack_and_restores_idle_page(self):
        from morv.infra import settings, suppliers
        from morv.ui.purchases_page import PurchaseForm, PurchasesPage
        from tools.ui_audit import _capture_purchase_vat, _seed_search_examples, _settle

        records = [suppliers.create(self.con, self.session.user, suppliers.Supplier(
            None, f"Audit supplier {i}", f"0109999000{i}",
            vat_status="registered", vat_prices_inclusive=inclusive))
            for i, inclusive in enumerate((False, True), 1)]
        _seed_search_examples(self.con, self.session.user)
        page = own_widget(self, PurchasesPage(self.session))
        page.resize(760, 540)
        page.show()
        _settle(self.app)
        before = tuple(self.con.execute("SELECT id FROM purchase_invoices ORDER BY id"))
        previous = (settings.get(self.con, "tax.enabled", "0"), settings.get(self.con, "tax.rate", "1400"))
        captured = []

        def capture(root, app, out, name, report, **kwargs):
            if name.startswith("form_purchase_vat_"):
                form = page.currentWidget()
                self.assertIsInstance(form, PurchaseForm)
                self.assertTrue(form.isVisible())
                self.assertEqual(page.invoice_stack.indexOf(form), 1)
            captured.append(name)

        with tempfile.TemporaryDirectory() as folder:
            with patch("tools.ui_audit._capture_checked", side_effect=capture):
                _capture_purchase_vat(page, page, self.session, records, self.app,
                                      Path(folder), "test", {}, 600)
        self.assertEqual(len(captured), 12)
        self.assertIs(page.currentWidget(), page.list_page)
        self.assertEqual(page.invoice_stack.count(), 1)
        self.assertIsNone(page.form_page)
        self.assertEqual(tuple(self.con.execute("SELECT id FROM purchase_invoices ORDER BY id")), before)
        self.assertEqual((settings.get(self.con, "tax.enabled", "0"),
                          settings.get(self.con, "tax.rate", "1400")), previous)
