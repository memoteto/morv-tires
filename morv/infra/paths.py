"""Where the application's files live on the device."""
import os
import sys
import tempfile
import threading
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
    # Inheritable ACLs also change children. Admit the database before hardening its parent.
    if private_files.inspect_existing(d, directory=True) and any(
            os.path.lexists(item) for item in private_files.database_files(d / DB_FILE)):
        return d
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


_NETWORK_FS = {"nfs", "nfs4", "cifs", "smb3", "smbfs", "afs", "ncpfs", "9p", "fuse.sshfs"}
_DRIVE_REMOTE = 4   # Win32 GetDriveTypeW value for a network drive


def _mount_table() -> str:
    try:
        return Path("/proc/mounts").read_text(encoding="utf-8", errors="replace")
    except OSError:
        return ""


def _drive_is_remote(root: str) -> bool:
    import ctypes
    return ctypes.windll.kernel32.GetDriveTypeW(root) == _DRIVE_REMOTE


def _remote_mount(target: str, table: str) -> bool:
    best, remote = "", False
    for line in table.splitlines():
        parts = line.split()
        if len(parts) < 3:
            continue
        point = parts[1].replace("\\040", " ")
        if (target == point or target.startswith(point.rstrip("/") + "/")) and len(point) >= len(best):
            best, remote = point, parts[2] in _NETWORK_FS
    return remote


_RESOLVE_SECONDS = 2.0


def _resolve_bounded(path: Path) -> Path | None:
    """Resolve symlinks without hanging on a dead mount; None means it did not answer in time."""
    box: list[Path] = []
    worker = threading.Thread(target=lambda: box.append(path.resolve()), daemon=True)
    worker.start()
    worker.join(_RESOLVE_SECONDS)
    return box[0] if box else None


def looks_synced_or_network(path: Path) -> bool:
    p = str(path).lower()
    if p.startswith("\\\\") or any(m in p for m in _SYNC_MARKERS):
        return True
    if sys.platform.startswith("win"):
        drive = path.drive
        return bool(drive) and not drive.startswith("\\\\") and _drive_is_remote(drive + "\\")
    if not sys.platform.startswith("linux"):
        return False
    resolved = _resolve_bounded(Path(path))
    return resolved is None or _remote_mount(str(resolved), _mount_table())
