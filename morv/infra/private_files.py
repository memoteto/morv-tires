"""Owner-only POSIX storage for the application's sensitive files."""
import os
import shutil
import stat
from pathlib import Path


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


def directory(path):
    """Create or restrict an explicitly app-owned directory, never its parents."""
    path = Path(path)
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
    """Create private plaintext output; Windows keeps the existing inherited ACL."""
    if mode not in ("w", "wb"):
        raise ValueError("private output requires write mode")
    if os.name == "posix":
        return open(path, mode, opener=_output_opener, **kwargs)
    return open(path, mode, **kwargs)


def copy_plain(source, destination, *, metadata=False):
    """Copy sensitive bytes without restoring a source file's permissive mode."""
    if os.name != "posix":
        copier = shutil.copy2 if metadata else shutil.copyfile
        copier(source, destination)
        return
    with open(source, "rb") as inp, open_output(destination) as out:
        shutil.copyfileobj(inp, out)
        if metadata:
            info = os.fstat(inp.fileno())
            os.utime(out.fileno(), ns=(info.st_atime_ns, info.st_mtime_ns))
