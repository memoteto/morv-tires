"""Own temporary PDF attachments for the lifetime of a single local preview."""
import re
import tempfile
from contextlib import contextmanager
from pathlib import Path

from morv.core.whatsapp import WhatsAppError


@contextmanager
def temporary_pdf(number: str, writer):
    """Keep each preview in its own temporary directory and remove it on normal or failed exit."""
    safe = re.sub(r"[^A-Za-z0-9_-]", "_", number)[:64].strip("_") or "document"
    try:
        with tempfile.TemporaryDirectory(prefix="morv-wa-") as folder:
            path = Path(folder) / f"invoice-{safe}.pdf"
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
