"""Own temporary PDFs and recover abandoned staged attachments after a process restart."""
import hashlib
import os
import re
import shutil
import stat
import tempfile
from contextlib import contextmanager
from pathlib import Path
from uuid import uuid4

from morv.core.whatsapp import WhatsAppError
from morv.infra import paths


_PREVIEW = re.compile(r"preview-[0-9a-f]{32}")
_INVOICE = re.compile(r"invoice-[A-Za-z0-9_-]{1,64}\.pdf")


def _reparse(info) -> bool:
    return bool(getattr(info, "st_file_attributes", 0) & stat.FILE_ATTRIBUTE_REPARSE_POINT)


def _private_directory(folder: Path) -> bool:
    info = folder.lstat()
    if not stat.S_ISDIR(info.st_mode) or _reparse(info):
        return False
    if os.name == "posix":
        return info.st_uid == os.getuid() and not info.st_mode & 0o077
    return True


def _staging_root(*, create: bool) -> Path | None:
    # Separate shops and OS users, without storing plaintext staging PDFs beside the database.
    identity = os.path.normcase(str(paths.data_dir().resolve()))
    if os.name == "posix":
        identity = f"{os.getuid()}:{identity}"
    key = hashlib.sha256(identity.encode("utf-8")).hexdigest()
    root = Path(tempfile.gettempdir()) / f"morv-wa-staging-{key}"
    if create:
        root.mkdir(mode=0o700, exist_ok=True)
    try:
        if not _private_directory(root):
            raise WhatsAppError("مساحة تجهيز ملفات واتساب غير آمنة")
    except FileNotFoundError:
        if not create:
            return None
        raise
    return root


def cleanup_abandoned_pdfs() -> int:
    """Run only at application startup after acquiring the data-folder instance lock."""
    removed = 0
    blocked = False
    try:
        root = _staging_root(create=False)
        if root is None:
            return 0
        for folder in root.iterdir():
            if not _PREVIEW.fullmatch(folder.name):
                continue
            if not _private_directory(folder):
                blocked = True
                continue
            entries = list(folder.iterdir())
            if len(entries) > 1:
                blocked = True
                continue
            for entry in entries:
                info = entry.lstat()
                if not _INVOICE.fullmatch(entry.name) or not stat.S_ISREG(info.st_mode) or _reparse(info):
                    blocked = True
                    break
            else:
                for entry in entries:
                    entry.unlink()
                folder.rmdir()
                removed += 1
    except OSError as error:
        raise WhatsAppError("تعذر تنظيف ملفات واتساب المؤقتة المتبقية") from error
    if blocked:
        raise WhatsAppError("لم تُحذف عناصر غير متوقعة في مساحة تجهيز واتساب")
    return removed


@contextmanager
def _preview_folder():
    root = _staging_root(create=True)
    folder = root / f"preview-{uuid4().hex}"
    folder.mkdir(mode=0o700)
    try:
        yield folder
    finally:
        shutil.rmtree(folder)


@contextmanager
def temporary_pdf(number: str, writer):
    """Keep each preview in its own temporary directory and remove it on normal or failed exit."""
    safe = re.sub(r"[^A-Za-z0-9_-]", "_", number)[:64].strip("_") or "document"
    try:
        with _preview_folder() as folder:
            path = folder / f"invoice-{safe}.pdf"
            try:
                writer(str(path))
                if path.is_symlink() or not path.is_file():
                    raise WhatsAppError("لم يتم إنشاء ملف PDF")
                with path.open("rb") as stream:
                    header = stream.read(5)
                    stream.seek(max(0, path.stat().st_size - 2048))
                    tail = stream.read().rstrip()
                if header != b"%PDF-" or not tail.endswith(b"%%EOF"):
                    raise WhatsAppError("ملف PDF غير مكتمل أو غير صالح")
            except (OSError, RuntimeError) as e:
                raise WhatsAppError("تعذر تجهيز ملف PDF") from e
            yield path
    except OSError as e:
        raise WhatsAppError("تعذر الوصول إلى ملف المعاينة المؤقت أو تنظيفه") from e
