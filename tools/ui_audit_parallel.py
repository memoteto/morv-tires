"""Run isolated visual audit parts, collect complete evidence, or repeat a focused scenario."""
import argparse
import json
import os
import shutil
import subprocess
import sys
import tempfile
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from tools import ui_audit  # noqa: E402

SIZES = {f"{w}x{h}": (w, h) for w, h in ui_audit.SIZES}
PARTS = (*SIZES, "samples")
PREFIX = "ui-audit-part-"
MANIFEST = "part.json"
ROOT = Path(__file__).resolve().parent.parent


def checkout_sha():
    return subprocess.check_output(["git", "rev-parse", "HEAD"], cwd=ROOT, text=True).strip()


def mark(out, part):
    (out / MANIFEST).write_text(json.dumps({"part": part, "checkout_sha": checkout_sha()}),
                                encoding="utf-8")


def collect(parts, out, sha):
    out.mkdir(parents=True, exist_ok=True)
    if any(out.iterdir()):
        raise RuntimeError("audit: collection output must be empty")
    errors = []
    expected = {PREFIX + part for part in PARTS}
    actual = {p.name for p in parts.iterdir()} if parts.is_dir() else set()
    errors.extend(f"missing part: {name}" for name in sorted(expected - actual))
    errors.extend(f"unexpected part: {name}" for name in sorted(actual - expected))
    for part in PARTS:
        folder = parts / (PREFIX + part)
        if not folder.is_dir():
            continue
        for path in sorted(folder.rglob("*")):
            if not path.is_file() or path == folder / MANIFEST:
                continue
            target = out / path.relative_to(folder)
            if target.exists():
                errors.append(f"duplicate evidence: {target.relative_to(out)}")
                continue
            target.parent.mkdir(parents=True, exist_ok=True)
            shutil.copy2(path, target)
        try:
            info = json.loads((folder / MANIFEST).read_text(encoding="utf-8"))
            if info != {"part": part, "checkout_sha": sha}:
                errors.append(f"wrong part or checkout: {part}")
        except (OSError, ValueError):
            errors.append(f"missing or invalid success manifest: {part}")
    if errors:
        raise RuntimeError("audit: incomplete parts\n" + "\n".join(errors))
    report = {"pages": {}, "dialogs": {}, "screens": {}}
    hashes = set()
    for tag, size in SIZES.items():
        part = json.loads((out / f"report_{tag}.json").read_text(encoding="utf-8"))
        ui_audit.validate_capture_report(out, part, size)
        if part["platform"] != "offscreen" or part["screen"] != list(size):
            raise RuntimeError(f"audit: wrong platform or screen for {tag}")
        hashes.add(part["source_sha256"])
        report["screens"][tag] = part["screen"]
        for kind in ("pages", "dialogs"):
            if report[kind].keys() & part[kind].keys():
                raise RuntimeError(f"audit: duplicate {kind} report entries for {tag}")
            report[kind].update(part[kind])
    if len(hashes) != 1:
        raise RuntimeError("audit: inconsistent application source hashes")
    for name in ("document-benchmark.json", "reports_benchmark.json"):
        path = out / name
        if not path.is_file() or not path.stat().st_size:
            raise RuntimeError(f"audit: missing sample evidence {name}")
    for name in ("rfq", "w7", "print"):
        if not any(p.stat().st_size for p in (out / name).rglob("*.png")):
            raise RuntimeError(f"audit: missing sample images {name}")
    (out / "report.json").write_text(json.dumps(report, ensure_ascii=False, indent=1), encoding="utf-8")
    summary = "\n".join(f"SCREEN {k}: available {v[0]}x{v[1]}" for k, v in report["screens"].items())
    summary += "\n" + ui_audit.summary(report)
    (out / "summary.txt").write_text(summary, encoding="utf-8")
    print(summary)


def child_env(size):
    env = dict(os.environ)
    env["QT_QPA_PLATFORM"] = f"offscreen:configfile={ui_audit._screen_config(*SIZES[size])}"
    return env


def capture(out, size):
    subprocess.run([sys.executable, str(ROOT / "tools/ui_audit.py"), str(out.resolve()),
                    f"--size={size}"], env=child_env(size), check=True)


def focus_purchase_requests(out, size, theme_name):
    w, h = SIZES[size]
    out.mkdir(parents=True, exist_ok=False)
    with tempfile.TemporaryDirectory(prefix="morv-ui-focus-") as data:
        os.environ["MORV_DATA_DIR"] = data
        from PySide6.QtWidgets import QApplication
        from morv.infra import users
        from morv.infra.db.bootstrap import open_main_db
        from morv.ui import theme
        from morv.ui.session import Session
        from morv.ui.shell import MainWindow
        from tools.defective_demo import seed_defective
        from tools.seed_fake import seed

        app = QApplication.instance() or QApplication([])
        theme.load_bundled_fonts()
        con = open_main_db(Path(data) / "audit.db")
        try:
            admin = users.create_user(con, None, "admin", "المدير", "Admin12345", "manager")
            seed(con, admin, n_customers=60, n_items=80, n_suppliers=10)
            ui_audit._seed_search_examples(con, admin)
            seed_defective(con, admin)
            session = Session(con, admin)
            win = MainWindow(session, app)
            try:
                win.health_timer.stop()
                if win.dark != (theme_name == "dark"):
                    win.toggle_theme()
                win.show()
                win.resize(w, h - ui_audit.CHROME_PX)
                ui_audit._settle(app)
                geo = app.primaryScreen().availableGeometry()
                if (geo.width(), geo.height()) != (w, h):
                    raise RuntimeError("audit: focused screen size mismatch")
                report = {"pages": {}, "dialogs": {}}
                try:
                    ui_audit._capture_purchase_requests(win, session, app, out,
                                                       f"{size}_{theme_name}", report, h)
                finally:
                    (out / "report.json").write_text(json.dumps(report, ensure_ascii=False, indent=1),
                                                     encoding="utf-8")
            finally:
                win.close()
                win.deleteLater()
                ui_audit._flush_deleted(app)
        finally:
            con.close()


def focus(out, size, theme_name, repeat):
    failed = 0
    for n in range(1, repeat + 1):
        path = out / f"repeat-{n:03d}"
        result = subprocess.run([sys.executable, str(ROOT / "tools/ui_audit_parallel.py"), "focus-child", str(path.resolve()),
                                 "--size", size, "--theme", theme_name], env=child_env(size), check=False)
        failed += result.returncode != 0
        print(f"focus: {n}/{repeat} exit={result.returncode}", flush=True)
    print(f"focus: {repeat - failed} passed, {failed} failed", flush=True)
    return int(failed > 0)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    sub = parser.add_subparsers(dest="mode", required=True)
    for mode in ("capture", "mark", "collect", "focus", "focus-child"):
        cmd = sub.add_parser(mode)
        cmd.add_argument("out", type=Path)
        if mode in ("capture", "focus", "focus-child"):
            cmd.add_argument("--size", required=True, choices=SIZES)
        if mode in ("focus", "focus-child"):
            cmd.add_argument("--theme", choices=("light", "dark"), default="light")
        if mode == "focus":
            cmd.add_argument("--repeat", type=int, default=10, choices=range(1, 101),
                             metavar="1..100")
        if mode == "mark":
            cmd.add_argument("--part", required=True, choices=PARTS)
        if mode == "collect":
            cmd.add_argument("--parts", required=True, type=Path)
    args = parser.parse_args()
    if args.mode == "capture":
        capture(args.out, args.size)
    elif args.mode == "mark":
        mark(args.out, args.part)
    elif args.mode == "collect":
        collect(args.parts, args.out, checkout_sha())
    elif args.mode == "focus":
        return focus(args.out, args.size, args.theme, args.repeat)
    else:
        focus_purchase_requests(args.out, args.size, args.theme)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
