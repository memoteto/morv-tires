"""Render or open the standalone manager with disposable fictional data."""
import argparse
import sys
import tempfile
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from PySide6.QtCore import Qt  # noqa: E402
from PySide6.QtWidgets import QApplication  # noqa: E402

from morv.ui import theme  # noqa: E402
from morv.ui.widgets import dispose  # noqa: E402
from tools.license_manager import IssueDialog, KeyDialog, LicenseManager  # noqa: E402
from tools.license_manager_store import OwnerHistory  # noqa: E402


def main(argv=None):
    parser = argparse.ArgumentParser()
    parser.add_argument("--output", type=Path)
    args = parser.parse_args(argv)
    app = QApplication([])
    app.setApplicationName("Morv License Manager Preview")
    app.setLayoutDirection(Qt.LayoutDirection.RightToLeft)
    theme.load_bundled_fonts()
    theme.apply(app)
    password = "Preview-Only-Fake-Key"
    with tempfile.TemporaryDirectory(prefix="morv-owner-preview-") as folder:
        store = OwnerHistory(Path(folder) / "owner")
        store.generate_key(password)
        now = int(time.time())
        for name, phone, device, days, issued in (
            ("محل الإطارات التجريبي", "01000000001", "a" * 64, 14, now),
            ("مركز خدمة وهمي", "01000000002", "b" * 64, None, now),
            ("متجر اختبار منتهي", "01000000003", "c" * 64, 7, now - 10 * 86400),
        ):
            store.issue(password, name, phone, device, days, now=issued)
        manager = LicenseManager(store)
        manager.show()
        if args.output is None:
            manager.notice.show_message("بيانات وهمية ومفتاح اختباري فقط — كلمة مرور التجربة: " + password, "success")
            return app.exec()
        args.output.mkdir(parents=True, exist_ok=True)
        for dark in (False, True):
            if manager.dark != dark:
                manager.toggle_theme()
            mode = "dark" if dark else "light"
            app.processEvents()
            if not manager.grab().save(str(args.output / f"manager_{mode}.png")):
                raise RuntimeError("Cannot save manager capture")
            for name, dlg in (("issue", IssueDialog(store, manager)), ("key", KeyDialog(store, manager))):
                try:
                    dlg.show()
                    app.processEvents()
                    if not dlg.grab().save(str(args.output / f"{name}_{mode}.png")):
                        raise RuntimeError("Cannot save dialog capture")
                    if dlg.scroll.horizontalScrollBar().maximum() != 0:
                        raise RuntimeError("Unexpected horizontal scrolling")
                finally:
                    dlg.close()
                    dispose(dlg, app)
        manager.close()
        dispose(manager, app)
    return 0


if __name__ == "__main__":
    sys.exit(main())
