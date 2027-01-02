"""Private application storage using POSIX modes or native Windows ACLs."""
import os
import shutil
import stat
from pathlib import Path

from morv.infra import windows_private_files


def _restrict(fd, *, directory=False):
    info = os.fstat(fd)
    valid = stat.S_ISDIR(info.st_mode) if directory else stat.S_ISREG(info.st_mode) and info.st_nlink == 1
    if not valid or info.st_uid != os.geteuid():
        raise PermissionError("مسار البيانات ليس ملكًا للمستخدم أو ليس ملفًا عاديًا")
    mode = stat.S_IMODE(info.st_mode)
    safe = mode & (0o700 if directory else 0o600)
    if safe != mode:
        os.fchmod(fd, safe)
    if stat.S_IMODE(os.fstat(fd).st_mode) != safe:
        raise PermissionError("نظام الملفات لا يحفظ صلاحيات البيانات الخاصة")


def initialize_owner():
    return windows_private_files.initialize_owner() if os.name == "nt" else ""


def inspect_existing(path, *, directory=False):
    if os.name == "nt":
        return windows_private_files.inspect_existing(path, directory=directory)
    try:
        info = os.lstat(path)
    except FileNotFoundError:
        return False
    valid = stat.S_ISDIR(info.st_mode) if directory else stat.S_ISREG(info.st_mode) and info.st_nlink == 1
    if not valid or (os.name == "posix" and info.st_uid != os.geteuid()):
        raise PermissionError(f"مسار البيانات غير آمن — {Path(path).name}")
    return True


def database_files(path):
    return tuple(Path(str(path) + suffix) for suffix in ("", "-wal", "-shm", "-journal"))


def inspect_database(path):
    """Reject unsafe objects before SQLite can touch even the shared-memory index."""
    initialize_owner()
    for item in database_files(path):
        inspect_existing(item)


def directory(path):
    """Create or restrict an explicitly app-owned directory, never its parents."""
    path = Path(path)
    if os.name == "nt":
        return windows_private_files.directory(path)
    path.mkdir(mode=0o700 if os.name == "posix" else 0o777, parents=True, exist_ok=True)
    if os.name == "posix":
        fd = os.open(path, os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW)
        try:
            _restrict(fd, directory=True)
        finally:
            os.close(fd)
    return path


def restrict_existing(path):
    """Remove access for other accounts without following symlinks or hardlinks."""
    if os.name == "nt":
        return windows_private_files.restrict_existing(path)
    if os.name != "posix":
        return
    try:
        fd = os.open(path, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK)
    except FileNotFoundError:
        return False
    try:
        _restrict(fd)
    finally:
        os.close(fd)
    return True


def prepare_database(path):
    """Reserve the SQLite file before any sensitive bytes or sidecars are created."""
    inspect_database(path)
    if os.name == "nt":
        windows_private_files.prepare_database(path)
        return
    if os.name != "posix":
        return
    path = Path(path)
    try:
        fd = os.open(path, os.O_WRONLY | os.O_CREAT | os.O_EXCL | os.O_NOFOLLOW, 0o600)
    except FileExistsError:
        if not restrict_existing(path):
            raise FileNotFoundError(path) from None
    else:
        try:
            _restrict(fd)
        finally:
            os.close(fd)
    for suffix in ("-wal", "-shm", "-journal"):
        restrict_existing(str(path) + suffix)


def _output_opener(path, flags):
    # Validate the actual open inode before truncating a previous staging file.
    flags = (flags & ~os.O_TRUNC) | os.O_NOFOLLOW | os.O_NONBLOCK
    try:
        fd = os.open(path, flags | os.O_EXCL, 0o600)
    except FileExistsError:
        fd = os.open(path, flags & ~os.O_CREAT)
    try:
        _restrict(fd)
        os.ftruncate(fd, 0)
        return fd
    except BaseException:
        os.close(fd)
        raise


def open_output(path, mode="wb", **kwargs):
    """Create private plaintext output before writing the first sensitive byte."""
    if mode not in ("w", "wb"):
        raise ValueError("private output requires write mode")
    if os.name == "posix":
        return open(path, mode, opener=_output_opener, **kwargs)
    if os.name == "nt":
        return open(path, mode, opener=windows_private_files.output_opener, **kwargs)
    return open(path, mode, **kwargs)


def copy_plain(source, destination, *, metadata=False):
    """Copy sensitive bytes without restoring a source file's permissive mode."""
    if os.name not in ("posix", "nt"):
        copier = shutil.copy2 if metadata else shutil.copyfile
        copier(source, destination)
        return
    with open(source, "rb") as inp, open_output(destination) as out:
        shutil.copyfileobj(inp, out)
        if metadata:
            info = os.fstat(inp.fileno())
            if os.name == "posix":
                os.utime(out.fileno(), ns=(info.st_atime_ns, info.st_mtime_ns))
    if metadata and os.name == "nt":
        os.utime(destination, ns=(info.st_atime_ns, info.st_mtime_ns))
