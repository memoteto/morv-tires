"""Automated tests for the CLAUDE.md rules, so they cannot break unnoticed."""
import ast
import io
import tokenize
import re
import unittest
from importlib.util import resolve_name
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
PKG = ROOT / "morv"
ARABIC = re.compile(r"[\u0600-\u06FF]")


def py_files(*dirs: Path) -> list[Path]:
    return sorted(f for d in dirs for f in d.rglob("*.py") if "__pycache__" not in f.parts)


def code_lines(path: Path):
    for no, line in enumerate(path.read_text(encoding="utf-8").splitlines(), 1):
        yield no, line.split("#", 1)[0]


class DocstringTest(unittest.TestCase):
    MAX_FIRST_LINE = 100     # a docstring's first line may not exceed this

    def test_every_module_has_a_short_docstring(self):
        for f in self.files():
            tree = ast.parse(f.read_text(encoding="utf-8"))
            if f.name == "__init__.py" and not tree.body:
                continue
            doc = ast.get_docstring(tree)
            rel = f.relative_to(ROOT)
            self.assertTrue(doc and doc.strip(), f"{rel}: the module has no docstring")
            self.assertLessEqual(len(doc.strip().splitlines()[0]), self.MAX_FIRST_LINE,
                                 f"{rel}: the first docstring line is too long")

    def test_no_docstring_first_line_is_too_long(self):
        long = []
        for f in self.files():
            tree = ast.parse(f.read_text(encoding="utf-8"))
            for node in ast.walk(tree):
                if not isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef, ast.ClassDef)):
                    continue
                doc = ast.get_docstring(node)
                if doc and len(doc.strip().splitlines()[0]) > self.MAX_FIRST_LINE:
                    long.append(f"{f.relative_to(ROOT)}:{node.lineno} {node.name}")
        self.assertEqual(long, [], "docstring first line too long:\n" + "\n".join(long))

    def test_explanations_are_not_arabic(self):
        """Arabic belongs in the program's own messages, not in docstrings or comments."""
        found = []
        for f in self.files() + py_files(ROOT / "tests"):
            src = f.read_text(encoding="utf-8")
            tree = ast.parse(src)
            for node in ast.walk(tree):
                if not isinstance(node, (ast.Module, ast.FunctionDef, ast.AsyncFunctionDef, ast.ClassDef)):
                    continue
                doc = ast.get_docstring(node)
                if doc and ARABIC.search(doc):
                    name = getattr(node, "name", "module")
                    found.append(f"{f.relative_to(ROOT)}: docstring of {name}")
            for tok in tokenize.generate_tokens(io.StringIO(src).readline):
                if tok.type == tokenize.COMMENT and ARABIC.search(tok.string):
                    found.append(f"{f.relative_to(ROOT)}:{tok.start[0]}: comment")
        self.assertEqual(found, [], "Arabic explanation in code:\n" + "\n".join(found))

    def files(self) -> list[Path]:
        return py_files(PKG, ROOT / "tools") + [ROOT / "run.py", ROOT / "run_tests.py"]


def forbidden_imports(source: str, package: str, forbidden: tuple[str, ...]) -> set[str]:
    names = set()
    for node in ast.walk(ast.parse(source)):
        if isinstance(node, ast.Import):
            names.update(alias.name for alias in node.names)
        elif isinstance(node, ast.ImportFrom):
            module = node.module or ""
            if node.level:
                module = resolve_name("." * node.level + module, package)
            names.add(module)
            names.update(f"{module}.{alias.name}" for alias in node.names)
    return {name for name in names if any(name == prefix or name.startswith(prefix + ".")
                                          for prefix in forbidden)}


class LayersTest(unittest.TestCase):
    CORE_FORBIDDEN = ("PySide6", "sqlite3", "morv.infra", "morv.ui", "morv.app")

    def imports_from_file(self, path: Path, forbidden: tuple[str, ...]) -> set[str]:
        package = ".".join(path.relative_to(ROOT).parts[:-1])
        return forbidden_imports(path.read_text(encoding="utf-8"), package, forbidden)

    def test_core_import_guard_rejects_cross_layer_dependencies(self):
        rejected = (
            "import morv.infra.settings as settings",
            "from morv.infra import settings",
            "from morv import infra as data",
            "from .. import infra as data",
            "from ..infra import settings",
            "def deferred():\n    from morv.ui import theme",
            "from ..app.main import main",
            "import PySide6.QtCore",
            "from sqlite3 import Connection",
        )
        for source in rejected:
            with self.subTest(source=source):
                self.assertTrue(forbidden_imports(source, "morv.core", self.CORE_FORBIDDEN))

    def test_core_import_guard_allows_pure_dependencies(self):
        allowed = (
            "from morv import APP_ID",
            "from .money import fmt",
            "import morv.core.money",
            "from ..core import money",
            "import sqlite3_helper",
        )
        for source in allowed:
            with self.subTest(source=source):
                self.assertFalse(forbidden_imports(source, "morv.core", self.CORE_FORBIDDEN))

    def test_ui_import_guard_preserves_infra_access(self):
        self.assertTrue(forbidden_imports("import sqlite3.dbapi2 as db", "morv.ui", ("sqlite3",)))
        self.assertFalse(forbidden_imports("from morv.infra import customers", "morv.ui", ("sqlite3",)))

    def test_core_is_pure(self):
        for f in py_files(PKG / "core"):
            bad = self.imports_from_file(f, self.CORE_FORBIDDEN)
            self.assertFalse(bad, f"{f.name} يستورد {bad}")

    def test_ui_has_no_sql(self):
        sql = re.compile(r"\b(SELECT|INSERT|UPDATE|DELETE)\b.*\b(FROM|INTO|SET|WHERE)\b")
        for f in py_files(PKG / "ui"):
            self.assertFalse(self.imports_from_file(f, ("sqlite3",)), f.name)
            for node in ast.walk(ast.parse(f.read_text(encoding="utf-8"))):
                if isinstance(node, ast.Constant) and isinstance(node.value, str):
                    self.assertIsNone(sql.search(node.value), f"SQL داخل {f.name}")

    def test_shared_models_are_imported_from_their_owners(self):
        reexports = tuple("morv.ui.listpage." + name
                          for name in ("TupleModel", "SummaryAdaptiveTable", "SummaryDetailRow"))
        for f in py_files(PKG / "ui"):
            self.assertFalse(self.imports_from_file(f, reexports), str(f))

    def test_shared_sales_components_do_not_import_business_pages(self):
        for filename in ("party_search.py", "sale_quote_dialog.py", "dashboard_page.py", "sales_presentation.py"):
            path = PKG / "ui" / filename
            tree = ast.parse(path.read_text(encoding="utf-8"))
            for node in ast.walk(tree):
                if isinstance(node, ast.ImportFrom):
                    names = [node.module or ""]
                    if node.module in ("morv.ui", None) or node.level:
                        names.extend(alias.name for alias in node.names)
                elif isinstance(node, ast.Import):
                    names = [alias.name for alias in node.names]
                else:
                    continue
                for name in names:
                    self.assertNotIn(name.rsplit(".", 1)[-1], {"pos_page", "purchases_page"},
                                     f"{filename}:{node.lineno} imports {name}")

    def test_shared_sales_presentation_preserves_prices_and_labels(self):
        from morv.ui.sales_presentation import (PAYMENT_LABELS, POS_PAYMENT_LABELS, PRINT_PAYMENT_LABELS,
                                                 TIER_LABELS, tier_price)

        self.assertEqual(tuple(TIER_LABELS), ("retail", "wholesale", "super"))
        for tier, expected in zip(TIER_LABELS, (12000, 10000, 8000), strict=True):
            self.assertEqual(tier_price(tier, 12000, 10000, 8000), expected)
        for tier in ("wholesale", "super"):
            self.assertEqual(tier_price(tier, 12000, 0, 0), 12000)
        with self.assertRaises(KeyError):
            tier_price("unknown", 12000, 10000, 8000)
        self.assertEqual(tuple(PAYMENT_LABELS), ("cash", "card", "transfer", "wallet", "credit", "installment"))
        self.assertEqual(POS_PAYMENT_LABELS, {**PAYMENT_LABELS, "card": "بطاقة / ماكينة POS"})
        self.assertEqual(PAYMENT_LABELS["card"], "بطاقة")
        self.assertEqual(PRINT_PAYMENT_LABELS, {**PAYMENT_LABELS, "deposit": "من العربون"})


class MoneyTest(unittest.TestCase):
    def test_no_float_in_core(self):
        for f in py_files(PKG / "core"):
            for node in ast.walk(ast.parse(f.read_text(encoding="utf-8"))):
                self.assertFalse(isinstance(node, ast.Name) and node.id == "float",
                                 f"float في {f.name}:{getattr(node, 'lineno', '?')}")
                self.assertFalse(isinstance(node, ast.Constant) and type(node.value) is float,
                                 f"رقم عشري في {f.name}:{getattr(node, 'lineno', '?')}")

    def test_no_real_columns(self):
        for f in sorted((PKG / "infra" / "db" / "migrations").glob("*.sql")):
            text = "\n".join(line.split("--", 1)[0] for line in f.read_text(encoding="utf-8").splitlines())
            self.assertIsNone(re.search(r"\b(REAL|FLOAT|DOUBLE)\b", text, re.I), f.name)

    def test_no_double_spinbox(self):
        for f in py_files(PKG):
            self.assertNotIn("QDoubleSpinBox", f.read_text(encoding="utf-8"), f.name)


class UiRulesTest(unittest.TestCase):
    def test_business_dialogs_use_the_central_modal(self):
        allowed = {("modal.py", "Modal"), ("login.py", "LoginDialog"),
                   ("setup_wizard.py", "SetupWizard")}
        for path in py_files(PKG / "ui"):
            tree = ast.parse(path.read_text(encoding="utf-8"))
            aliases = {alias.asname or alias.name for node in ast.walk(tree)
                       if isinstance(node, ast.ImportFrom) and node.module == "PySide6.QtWidgets"
                       for alias in node.names if alias.name == "QDialog"}
            for node in ast.walk(tree):
                if not isinstance(node, ast.ClassDef):
                    continue
                direct = any((isinstance(base, ast.Name) and base.id in aliases)
                             or (isinstance(base, ast.Attribute) and base.attr == "QDialog")
                             for base in node.bases)
                if direct:
                    self.assertIn((path.name, node.name), allowed, str(path))

    def test_summary_table_style_ids_are_owned_by_shared_widgets(self):
        """Prevent copies of the shared summary table implementation in business screens."""
        reserved = {"summaryTable", "summaryAdaptiveTable", "summaryCardsScroll"}
        for path in py_files(PKG / "ui"):
            if path.name == "summary_widgets.py":
                continue
            for node in ast.walk(ast.parse(path.read_text(encoding="utf-8"))):
                if (isinstance(node, ast.Call) and isinstance(node.func, ast.Attribute)
                        and node.func.attr == "setObjectName" and node.args
                        and isinstance(node.args[0], ast.Constant)):
                    self.assertNotIn(node.args[0].value, reserved, str(path))

    def test_notification_style_ids_are_owned_by_shared_components(self):
        """Keep W4 visual implementations in the shared notification and field APIs."""
        owners = {"centralToast": "notifications.py", "toastTitle": "notifications.py",
                  "toastDetails": "notifications.py", "toastClose": "notifications.py",
                  "toastProgress": "notifications.py", "fieldError": "widgets.py"}
        for path in py_files(PKG / "ui"):
            for node in ast.walk(ast.parse(path.read_text(encoding="utf-8"))):
                if (isinstance(node, ast.Call) and isinstance(node.func, ast.Attribute)
                        and node.func.attr == "setObjectName" and node.args
                        and isinstance(node.args[0], ast.Constant)):
                    name = node.args[0].value
                    if name in owners:
                        self.assertEqual(path.name, owners[name], str(path))

    def test_forbidden_calls(self):
        banned = ["FramelessWindowHint", "setIndexWidget", "setDirection(", "QMessageBox"]
        for f in py_files(PKG):
            for no, line in code_lines(f):
                for word in banned:
                    if word == "FramelessWindowHint" and f.name == "modal.py":
                        continue   # only the shared modal is frameless, with its own draggable header
                    self.assertNotIn(word, line, f"{f.name}:{no}")

    def test_align_right_only_absolute(self):
        for f in py_files(PKG):
            for no, line in code_lines(f):
                if "AlignRight" in line:
                    self.assertIn("AlignAbsolute", line, f"{f.name}:{no}")

    def test_single_stylesheet_and_direction(self):
        for f in py_files(PKG):
            if f.name == "theme.py":
                continue
            for no, line in code_lines(f):
                self.assertNotIn("setStyleSheet(", line, f"{f.name}:{no}")
                self.assertNotIn("setLayoutDirection(", line, f"{f.name}:{no}")


if __name__ == "__main__":
    unittest.main()


class TestDiscoveryTest(unittest.TestCase):
    """A test class imported into another test module is discovered twice, and CI rejects duplicate test IDs."""

    def test_no_test_module_imports_a_class_that_holds_tests(self):
        tests_dir = ROOT / "tests"
        holders = {}
        for f in tests_dir.glob("*.py"):
            for node in ast.parse(f.read_text(encoding="utf-8")).body:
                if isinstance(node, ast.ClassDef) and any(
                        isinstance(m, ast.FunctionDef) and m.name.startswith("test") for m in node.body):
                    holders.setdefault(f.stem, set()).add(node.name)
        for f in tests_dir.glob("*.py"):
            for node in ast.parse(f.read_text(encoding="utf-8")).body:      # Top level only: a local import is not found
                if isinstance(node, ast.ImportFrom) and node.module and node.module.startswith("tests."):
                    source = node.module.split(".")[-1]
                    for alias in node.names:
                        with self.subTest(file=f.name, name=alias.name):
                            self.assertNotIn(alias.name, holders.get(source, set()))
