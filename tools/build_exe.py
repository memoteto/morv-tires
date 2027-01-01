"""Build MorvTires.exe with PyInstaller in onedir mode."""
import argparse
import shutil
import sys
import tempfile
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent

# Qt modules the app never uses; excluding them shrinks the build
EXCLUDES = ["PySide6.QtNetwork", "PySide6.QtQml", "PySide6.QtQuick", "PySide6.QtOpenGL",
            "PySide6.QtDBus", "PySide6.QtTest", "PySide6.QtConcurrent", "PySide6.QtSql",
            "PySide6.QtXml", "tkinter", "unittest", "pydoc", "PIL"]

# Deleted after the build: software OpenGL, 20 MB a plain widgets app never needs
DROP_AFTER = ["opengl32sw.dll"]


def _commercial_entry(directory: Path, public_key: str) -> Path:
    key = bytes.fromhex(public_key)
    if len(key) != 32:
        raise ValueError("commercial public key must be 32 bytes")
    entry = directory / "morv_commercial.py"
    entry.write_text(
        '"""Commercial Morv Tires launcher with the owner public key pinned at build time."""\n'
        'import sys\nfrom morv.app.main import commercial_main\n'
        f'if __name__ == "__main__":\n    sys.exit(commercial_main(bytes.fromhex({key.hex()!r})))\n',
        encoding="utf-8")
    return entry


def main(argv=None) -> int:
    import PyInstaller.__main__

    parser = argparse.ArgumentParser()
    mode = parser.add_mutually_exclusive_group(required=True)
    mode.add_argument("--development", action="store_true", help="Development/CI build; not for distribution")
    mode.add_argument("--commercial-public-key", help="Owner Ed25519 public key, 64 hexadecimal characters")
    options = parser.parse_args(argv)

    sep = ";" if sys.platform == "win32" else ":"
    migrations = ROOT / "morv" / "infra" / "db" / "migrations"
    assets = ROOT / "morv" / "ui" / "assets"
    args = [str(ROOT / "run.py"), "--name", "MorvTires", "--onedir", "--windowed", "--noconfirm",
            "--clean", "--distpath", str(ROOT / "dist"), "--workpath", str(ROOT / "build"),
            "--specpath", str(ROOT / "build"),
            "--add-data", f"{migrations}{sep}morv/infra/db/migrations",
            "--icon", str(assets / "app_icon.ico"),
            "--add-data", f"{assets}{sep}morv/ui/assets",
            "--add-data", f"{ROOT / 'morv' / 'ui' / 'fonts'}{sep}morv/ui/fonts"]
    for mod in EXCLUDES:
        args += ["--exclude-module", mod]
    with tempfile.TemporaryDirectory(prefix="morv-build-entry-") as folder:
        if options.commercial_public_key is not None:
            try:
                args[0] = str(_commercial_entry(Path(folder), options.commercial_public_key))
            except ValueError as e:
                parser.error(str(e))
            args += ["--paths", str(ROOT)]
        PyInstaller.__main__.run(args)

    out = ROOT / "dist" / "MorvTires"
    (out / "BUILD_MODE.txt").write_text(
        "commercial\n" if options.commercial_public_key is not None else "development - not for distribution\n",
        encoding="utf-8")
    if options.commercial_public_key is not None:
        (out / "PUBLIC_KEY.txt").write_text(bytes.fromhex(options.commercial_public_key).hex() + "\n",
                                            encoding="ascii")
    for name in DROP_AFTER:
        for f in out.rglob(name):
            f.unlink()
            print(f"حُذف {f.name}")
    needed = ("0001_foundation.sql", "IBMPlexSansArabic-Regular.ttf", "sidebar_logo.png", "app_icon.ico")
    if not all(any(out.rglob(name)) for name in needed):
        print("خطأ: ملفات الترقية أو الخطوط أو الشعار غير موجودة داخل البناء")
        return 1
    size = sum(f.stat().st_size for f in out.rglob("*") if f.is_file())
    print(f"تم البناء: {out} ({size / 1_048_576:.0f} MB)")
    shutil.rmtree(ROOT / "build", ignore_errors=True)
    return 0


if __name__ == "__main__":
    sys.exit(main())
