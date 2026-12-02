"""Separate portable accounting-review entry point; never used by the normal application."""
import os
import shutil
import sys
import tempfile
from pathlib import Path

DEMO_BACKUP_PASSWORD = "ReviewBackup12345"
MARKER = "morv.accounting.review.v1"


def prepare(root):
    from morv.infra import backup, instance_lock, paths, settings, setup
    from morv.infra.db.bootstrap import open_main_db

    data = root / "ReviewData"
    if not instance_lock.acquire(root, wait=0.0, name="review-startup.lock"):
        raise RuntimeError("نسخة المراجعة تعمل بالفعل")
    if data.is_symlink() or data.resolve() != root / "ReviewData":
        raise RuntimeError("مجلد البيانات التجريبية ليس محليًا داخل الحزمة")
    if data.exists():
        if not (data / "review-only.marker").is_file() or not (data / paths.DB_FILE).is_file():
            raise RuntimeError("مجلد ReviewData غير معروف؛ لن يُستبدل")
        os.environ["MORV_DATA_DIR"] = str(data)
        # Normal app will open this database; inspect the marker read-only before allowing startup.
        from morv.infra.db.connection import open_reader
        con = open_reader(data / paths.DB_FILE)
        try:
            if settings.get(con, MARKER) != "1":
                raise RuntimeError("القاعدة ليست قاعدة المراجعة الوهمية")
        finally:
            con.close()
        return
    source = root / "ReviewSeed.mtb"
    if not source.is_file():
        raise RuntimeError("ملف البيانات التجريبية مفقود؛ فك ضغط الحزمة بالكامل")
    staged = Path(tempfile.mkdtemp(prefix=".review-first-", dir=root))
    os.environ["MORV_DATA_DIR"] = str(staged)
    try:
        backup.restore_file(staged / paths.DB_FILE, source, secret=DEMO_BACKUP_PASSWORD)
        con = open_main_db()
        try:
            if not setup.is_complete(con) or settings.get(con, MARKER) != "1":
                raise RuntimeError("ملف المراجعة غير صالح")
            backup.relink_device(con, DEMO_BACKUP_PASSWORD)
        finally:
            con.close()
        (staged / "review-only.marker").write_text(MARKER, encoding="utf-8")
        staged.rename(data)
    finally:
        if staged.exists():
            shutil.rmtree(staged)
    os.environ["MORV_DATA_DIR"] = str(data)


def main():
    root = (Path(sys.executable) if getattr(sys, "frozen", False) else Path(__file__)).resolve().parent
    try:
        prepare(root)
    except Exception as exc:  # noqa: BLE001 - windowed entry must show a useful startup error
        if sys.platform == "win32":
            import ctypes
            ctypes.windll.user32.MessageBoxW(None, str(exc), "Morv Tires — مراجعة محاسبية", 0x10)
        elif sys.stderr is not None:
            print(str(exc), file=sys.stderr)
        return 1
    from morv.app.main import main as run_app
    return run_app()


if __name__ == "__main__":
    sys.exit(main())
