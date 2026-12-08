"""Validate and preserve original purchase documents without changing posted invoice fields."""
import hashlib
import io
import unicodedata
from dataclasses import dataclass
from pathlib import Path

from PIL import Image

from morv.infra import users
from morv.infra.purchasing import PurchaseError

MAX_BYTES = 5 * 1024 * 1024
MAX_PIXELS = 20_000_000
_TYPES = {".pdf": "application/pdf", ".png": "image/png",
          ".jpg": "image/jpeg", ".jpeg": "image/jpeg"}


@dataclass(frozen=True)
class Original:
    filename: str
    content: bytes
    media_type: str

    @property
    def sha256(self):
        return hashlib.sha256(self.content).hexdigest()


def validate(filename, content):
    if (not isinstance(filename, str) or not 1 <= len(filename) <= 180
            or any(ch in '<>:"/\\|?*' or unicodedata.category(ch).startswith("C") for ch in filename)
            or filename != filename.strip() or filename.endswith(".")):
        raise PurchaseError("اسم ملف الفاتورة الأصلية غير صالح")
    if type(content) is not bytes or not 1 <= len(content) <= MAX_BYTES:
        raise PurchaseError("اختر ملفًا غير فارغ بحجم لا يتجاوز 5 ميبيبايت")
    media = _TYPES.get(Path(filename).suffix.lower())
    if media == "application/pdf":
        if not content.startswith(b"%PDF-") or not content.rstrip().endswith(b"%%EOF"):
            raise PurchaseError("ملف PDF غير مكتمل أو غير صالح")
    elif media in ("image/jpeg", "image/png"):
        expected = "JPEG" if media == "image/jpeg" else "PNG"
        try:
            with Image.open(io.BytesIO(content)) as image:
                if image.format != expected or image.width * image.height > MAX_PIXELS:
                    raise ValueError
                image.verify()
            with Image.open(io.BytesIO(content)) as image:
                image.load()
        except (OSError, ValueError, SyntaxError, Image.DecompressionBombError) as error:
            raise PurchaseError("الصورة غير صالحة أو تتجاوز الحجم المسموح") from error
    else:
        raise PurchaseError("اختر ملف PDF أو JPG أو PNG")
    return Original(filename, content, media)


def load_file(path):
    try:
        with Path(path).open("rb") as stream:
            return validate(Path(path).name, stream.read(MAX_BYTES + 1))
    except OSError as error:
        raise PurchaseError("تعذرت قراءة الفاتورة الأصلية") from error


def _require_read(con, by):
    if by is None or not (users.has_permission(con, by, "purchases.post")
                          or users.has_permission(con, by, "items.cost_view")):
        raise PurchaseError("لا تملك صلاحية عرض الفاتورة الأصلية")


def exists(con, by, invoice_id):
    _require_read(con, by)
    return con.execute("SELECT 1 FROM purchase_originals WHERE invoice_id=?", (invoice_id,)).fetchone() is not None


def read(con, by, invoice_id):
    _require_read(con, by)
    row = con.execute(
        "SELECT filename, content, media_type, sha256 FROM purchase_originals WHERE invoice_id=?",
        (invoice_id,)).fetchone()
    if row is None:
        raise PurchaseError("لا توجد فاتورة أصلية مرفقة")
    original = Original(row[0], row[1], row[2])
    if original.sha256 != row[3]:
        raise PurchaseError("بصمة الفاتورة الأصلية غير مطابقة")
    return original


def persist(con, by, invoice, original):
    """Only the posting coordinator may persist the original in the invoice transaction."""
    if not con.in_transaction:
        raise PurchaseError("حفظ الفاتورة الأصلية يتطلب معاملة الفاتورة")
    users.require(con, by, "purchases.post", PurchaseError)
    if original is not None:
        if not isinstance(original, Original):
            raise PurchaseError("الفاتورة الأصلية غير صالحة")
        original = validate(original.filename, original.content)
    saved = con.execute(
        "SELECT filename, media_type, sha256 FROM purchase_originals WHERE invoice_id=?",
        (invoice.id,)).fetchone()
    identity = (original.filename, original.media_type, original.sha256) if original else None
    if invoice.replayed:
        if (tuple(saved) if saved else None) != identity:
            raise PurchaseError("أعيد طلب الفاتورة بمرفق مختلف")
        return
    if original is None:
        return
    con.execute(
        "INSERT INTO purchase_originals (invoice_id, filename, media_type, content, sha256, user_id) "
        "VALUES (?,?,?,?,?,?)",
        (invoice.id, original.filename, original.media_type, original.content, original.sha256, by.id))
    users.audit(con, by, "purchase.original.attach", "purchase_invoice", invoice.id, original.filename)
