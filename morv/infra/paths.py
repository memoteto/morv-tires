"""Where the application's files live on the device."""
import os
import sys
import tempfile
from pathlib import Path

from morv import APP_NAME
from morv.infra import private_files

DB_FILE = "morv_tires.db"


def data_dir() -> Path:
    override = os.environ.get("MORV_DATA_DIR")
    if override:
        d = Path(override)
    elif sys.platform.startswith("win"):
        base = Path(os.environ.get("LOCALAPPDATA", Path.home() / "AppData" / "Local"))
        d = base / APP_NAME
    else:
        base = Path(os.environ.get("XDG_DATA_HOME", Path.home() / ".local" / "share"))
        d = base / APP_NAME
    if override and os.name in ("posix", "nt"):
        # An override must be a dedicated shop folder, not a general system/user directory.
        resolved = d.resolve()
        broad = [Path(resolved.anchor), Path.home(), Path.cwd(), Path(tempfile.gettempdir()),
                 Path(os.environ.get("XDG_DATA_HOME", Path.home() / ".local" / "share"))]
        if os.name == "nt":
            broad.extend(Path(os.environ[key]) for key in
                         ("LOCALAPPDATA", "APPDATA", "USERPROFILE", "PUBLIC", "ProgramData",
                          "ProgramFiles", "ProgramFiles(x86)", "SystemRoot") if os.environ.get(key))
            broad.extend((Path.home().parent, Path.home() / "AppData",
                          Path.home() / "AppData" / "Local"))
        if any(resolved == path.resolve() for path in broad):
            raise PermissionError("اختر مجلدًا خاصًا ببيانات البرنامج، وليس مجلدًا عامًا")
    return private_files.directory(d)


def db_path() -> Path:
    return data_dir() / DB_FILE


def backups_dir() -> Path:
    d = data_dir() / "backups"
    return private_files.directory(d)


def logs_dir() -> Path:
    d = data_dir() / "logs"
    return private_files.directory(d)


_SYNC_MARKERS = ("google drive", "googledrive", "onedrive", "dropbox", "icloud", "my drive")


def looks_synced_or_network(path: Path) -> bool:
    p = str(path).lower()
    return p.startswith("\\\\") or any(m in p for m in _SYNC_MARKERS)
