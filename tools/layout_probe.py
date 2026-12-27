"""Measure the sale and purchase invoice layouts per scenario, size and theme; saves a PNG for each."""
import json
import os
import subprocess
import sys
import tempfile
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from tools import ui_audit  # noqa: E402

SIZES = ui_audit.SIZES
LONG = "إطار ميشلان برايمسي 4 مقاس 205/55R16 91V إصدار خاص طويل الاسم جدًا لاختبار القص والالتفاف"


def _geometry(widget, root):
    from PySide6.QtCore import QPoint
    top = widget.mapTo(root, QPoint(0, 0))
    return [top.x(), top.y(), widget.width(), widget.height()]


def _overflow(root) -> list:
    """Names of the visible scroll areas and tables that show a horizontal scroll bar."""
    from PySide6.QtWidgets import QAbstractScrollArea
    found = []
    for area in root.findChildren(QAbstractScrollArea):
        bar = area.horizontalScrollBar()
        if area.isVisible() and bar.isVisible() and bar.maximum() > 0:
            found.append(f"hscroll {type(area).__name__}")
    return found


def run_one(out: Path, size: tuple) -> dict:
    os.environ["MORV_DATA_DIR"] = tempfile.mkdtemp()
    from PySide6.QtWidgets import QApplication
    from morv.infra import users
    from morv.infra.db.bootstrap import open_main_db
    from morv.ui import theme
    from morv.ui.session import Session
    from morv.ui.shell import MainWindow
    from tools.seed_fake import seed
    app = QApplication.instance() or QApplication(sys.argv)
    theme.load_bundled_fonts()
    con = open_main_db(Path(os.environ["MORV_DATA_DIR"]) / "probe.db")
    admin = users.create_user(con, None, "admin", "المدير", "Admin12345", "manager")
    seed(con, admin, n_customers=20, n_items=40, n_suppliers=4)
    session = Session(con, admin)
    report = {}
    w, h = size
    battery = ui_audit._audit_battery(con, admin)
    ids = {k: con.execute("SELECT id, name FROM items WHERE kind=? AND active=1 ORDER BY id LIMIT 3", (k,)).fetchall()
           for k in ("tire", "service")}
    only = os.environ.get("PROBE_SCENES", "").split(",")
    for dark in (False, True):
        mode = "dark" if dark else "light"
        if os.environ.get("PROBE_LIGHT_ONLY") and dark:
            continue
        for scene in ("pos_empty", "pos_mixed", "pos_old", "purchase_empty", "purchase_mixed"):
            if only != [""] and scene not in only:
                continue
            win = MainWindow(session, app)
            win.health_timer.stop()
            if win.dark != dark:
                win.toggle_theme()
            win.show()
            win.resize(w, h - ui_audit.CHROME_PX)
            ui_audit._settle(app)
            if win.collapsed:
                win.toggle_sidebar()
                ui_audit._settle(app)
            if scene.startswith("pos"):
                win.go_key("pos")
                ui_audit._settle(app)
                page = win.pages["sales"].form_page
                if scene != "pos_empty":
                    for i, (item_id, name) in enumerate(ids["tire"][:2]):
                        page._add_row(item_id, "tire", LONG if i == 0 else name, qty=2)
                    page._add_row(battery[0], battery[1], battery[2], qty=1)
                    page._add_row(ids["service"][0][0], "service", ids["service"][0][1], qty=1)
                    if scene == "pos_old":
                        page.old_battery.request()
                        page.old_battery.qty.setText("2")
                        page.old_battery.unit_value.setText("150")
                        page.old_battery.description.setText("بطارية قديمة 65 أمبير")
            else:
                win.go_key("purchases")
                ui_audit._settle(app)
                holder = win.stack.currentWidget()
                holder.open_form()
                ui_audit._settle(app)
                page = holder.form_page
                if scene == "purchase_mixed":
                    for i, (item_id, name) in enumerate(ids["tire"][:2]):
                        page._add_row(item_id, "tire", LONG if i == 0 else name)
                    page._add_row(battery[0], battery[1], battery[2])
                    page._add_row(ids["service"][0][0], "service", ids["service"][0][1])
            ui_audit._settle(app)
            name = f"{scene}_{w}x{h}_{mode}"
            win.grab().save(str(out / f"{name}.png"))
            page._line_table.grab().save(str(out / f"{name}_table.png"))     # the whole table, scrolled or not
            report[name] = {
                "line_table": _geometry(page._line_table, win),
                "search": _geometry(page.item_search, win),
                "page": _geometry(page, win),
                "overflow": _overflow(win),
                "clipped": ui_audit._clipped_buttons(win),
            }
            win._leave_confirmed = True
            win.close()
            win.deleteLater()
            ui_audit._settle(app)
    return report


def main() -> int:
    args = [a for a in sys.argv[1:] if not a.startswith("--")]
    out = Path(args[0] if args else "layout_probe_out")
    out.mkdir(parents=True, exist_ok=True)
    one = next((a.split("=", 1)[1] for a in sys.argv if a.startswith("--size=")), None)
    if one:
        w, h = (int(v) for v in one.split("x"))
        (out / f"probe_{one}.json").write_text(
            json.dumps(run_one(out, (w, h)), ensure_ascii=False, indent=1), encoding="utf-8")
        return 0
    total = {}
    for w, h in SIZES:
        env = dict(os.environ, QT_QPA_PLATFORM=f"offscreen:configfile={ui_audit._screen_config(w, h)}")
        subprocess.run([sys.executable, __file__, str(out), f"--size={w}x{h}"], env=env, check=True)
        total.update(json.loads((out / f"probe_{w}x{h}.json").read_text(encoding="utf-8")))
    (out / "probe.json").write_text(json.dumps(total, ensure_ascii=False, indent=1), encoding="utf-8")
    print(json.dumps({k: v["line_table"] for k, v in total.items()}, ensure_ascii=False, indent=0))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
