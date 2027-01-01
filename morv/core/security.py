"""Security rules: passwords, recovery key, roles and permissions."""
import hashlib
import hmac
import secrets

# ---------- Roles and permissions ----------

ROLES = {"manager": "مدير", "cashier": "كاشير"}

# Live permissions only; each phase adds its own when its screens are built.
PERMISSIONS = {
    "customers.manage": "إضافة وتعديل العملاء",
    "suppliers.manage": "إضافة وتعديل الموردين",
    "items.manage": "إضافة وتعديل الأصناف",
    "items.prices": "تعديل أسعار البيع",
    "items.cost_view": "رؤية التكلفة والهامش",
    "purchases.rfq.view": "عرض طلبات عروض الأسعار وإصدارات الموردين",
    "purchases.rfq.manage": "إنشاء وتعديل طلبات عروض الأسعار",
    "purchases.rfq.quotes": "تسجيل وسحب عروض أسعار الموردين",
    "purchases.rfq.cancel": "إلغاء طلبات عروض الأسعار",
    "purchases.rfq.approve": "مقارنة عروض الموردين واعتماد خطة الشراء",
    "purchases.requests.view": "عرض طلبات الشراء",
    "purchases.requests.manage": "إنشاء وتعديل طلبات الشراء",
    "purchases.post": "ترحيل فواتير الشراء واستلام البضاعة",
    "sales.post": "ترحيل فواتير البيع",
    "sales.quote.view": "عرض عروض أسعار المبيعات",
    "sales.quote.manage": "إنشاء وتعديل عروض أسعار المبيعات",
    "sales.quote.cancel": "إلغاء عروض أسعار المبيعات",
    "sales.quote.delete": "نقل مسودات عروض المبيعات إلى المحذوفات",
    "sales.quote.archive": "أرشفة عروض أسعار المبيعات",
    "sales.quote.restore": "استعادة عروض المبيعات من الأرشيف والمحذوفات",
    "sales.return": "ترحيل مرتجعات البيع",
    "sales.price_override": "البيع بسعر غير أسعار الفئات",
    "sales.discount": "منح خصم على الفاتورة (بحد أقصى نسبة)",
    "sales.below_cost": "البيع بأقل من التكلفة",
    "sales.trade_in": "استلام القديم وتقييمه وبيعه",
    "expenses.reclassify": "إعادة تصنيف مصروف مرحّل (للمدير فقط)",
    "sales.correct_quantity": "تصحيح كمية بيع مرحّلة (للمدير فقط)",
    "purchases.correct_quantity": "تصحيح كمية شراء مرحّلة (للمدير فقط)",
    "installments.manage": "اعتماد عقود التقسيط",
    "receipts.post": "سندات قبض العملاء وعكسها",
    "treasury.view": "الاطلاع على الخزينة وحركة الأموال",
    "treasury.manage": "تسجيل حركات الخزينة وإدارة الشركاء",
    "reports.view": "الاطلاع على التقارير المالية",
    "profit.manage": "حصص الشركاء وتوزيع الأرباح",
    "period.lock": "قفل الفترة المالية وفتحها",
    "treasury.close": "إقفال الصندوق اليومي وإلغاء الإقفال",
    "stock.pick_lot": "اختيار دفعة DOT غير الأقدم عند الصرف",
    "stock.adjust": "تسوية الجرد (زيادة وعجز) وعكسها",
    "inventory.writedown.prepare": "إعداد مستند تقييم المخزون بصافي القيمة البيعية",
    "inventory.writedown.approve": "اعتماد مستند تقييم المخزون أو رفضه",
    "inventory.writedown.reverse": "إبطال مستند تقييم مخزون مرحّل",
    "inventory.defective.dispose": "تصرفات المخزون المعيب: انخفاض واسترداد وغيرها",
    "inventory.defective.classify": "تصنيف المخزون المعيب (بانتظار الفحص، تجميلي، سلامة)",
    "inventory.defective.reverse": "عكس تصرف في المخزون المعيب",
    "inventory.defective.backfill": "ترحيل أرصدة المخزون المعيب القديمة إلى سجل القطع",
    "opening.post": "إدخال الأرصدة الافتتاحية وعكسها",
    "users.manage": "المستخدمون والصلاحيات",
    "settings.edit": "الإعدادات العامة",
    "whatsapp.communicate": "التواصل عبر واتساب",
    "email.settings": "إعدادات حساب البريد الإلكتروني (للمدير فقط)",
    "email.communicate": "إرسال المستندات بالبريد الإلكتروني",
    "tax.settings": "تعديل الإعدادات الضريبية (للمدير فقط)",
    "backup.restore": "الاستعادة من نسخة احتياطية",
}

# Default permissions per role: a template applied at creation, editable after
ROLE_DEFAULTS = {
    "manager": set(PERMISSIONS),
    "cashier": {"customers.manage", "sales.post", "purchases.rfq.view", "purchases.rfq.approve",
                "sales.quote.view", "sales.quote.manage", "sales.trade_in"},
}


def role_permissions(role: str) -> set:
    if role not in ROLES:
        raise ValueError(f"دور غير معروف: {role}")
    return set(ROLE_DEFAULTS[role])


# ---------- Login passwords ----------

MIN_LOGIN_PASSWORD = 8
_SCRYPT = dict(n=2 ** 14, r=8, p=1)   # Cost tuned to stay under 100ms on the shop machine


def password_strength(pw: str) -> int:
    pw = pw or ""
    return ((len(pw) >= 8) + any(c.isdigit() for c in pw)
            + any(c.isalpha() for c in pw) + (len(pw) >= 12))


def hash_password(pw: str) -> str:
    if len(pw or "") < MIN_LOGIN_PASSWORD:
        raise ValueError(f"كلمة المرور {MIN_LOGIN_PASSWORD} أحرف على الأقل")
    salt = secrets.token_bytes(16)
    digest = hashlib.scrypt(pw.encode("utf-8"), salt=salt, dklen=32, **_SCRYPT)
    return f"scrypt${_SCRYPT['n']}${salt.hex()}${digest.hex()}"


def verify_password(pw: str, stored: str) -> bool:
    try:
        algo, n, salt_hex, digest_hex = stored.split("$")
        if algo != "scrypt":
            return False
        digest = hashlib.scrypt((pw or "").encode("utf-8"), salt=bytes.fromhex(salt_hex),
                                n=int(n), r=_SCRYPT["r"], p=_SCRYPT["p"], dklen=32)
        return hmac.compare_digest(digest, bytes.fromhex(digest_hex))
    except (ValueError, AttributeError):
        return False


# ---------- Backup password and recovery key ----------

MIN_BACKUP_PASSWORD = 12
MAX_LOGIN_FAILURES = 5
LOCK_MINUTES = 5

# Recovery-key alphabet without 0/O/1/I, so handwriting cannot confuse them
_RK_ALPHABET = "ABCDEFGHJKLMNPQRSTUVWXYZ23456789"
RK_GROUPS = 6
RK_GROUP_LEN = 4


def new_recovery_key() -> str:
    chars = [secrets.choice(_RK_ALPHABET) for _ in range(RK_GROUPS * RK_GROUP_LEN)]
    return "-".join("".join(chars[i:i + RK_GROUP_LEN]) for i in range(0, len(chars), RK_GROUP_LEN))


def normalize_recovery_key(text: str) -> str:
    raw = "".join(ch for ch in (text or "").upper() if ch.isalnum())
    raw = raw.replace("0", "O").replace("1", "I")
    if len(raw) != RK_GROUPS * RK_GROUP_LEN or any(c not in _RK_ALPHABET for c in raw):
        raise ValueError("مفتاح الاسترداد 24 رمزًا من الحروف والأرقام")
    return "-".join(raw[i:i + RK_GROUP_LEN] for i in range(0, len(raw), RK_GROUP_LEN))


def check_backup_password(pw: str) -> str | None:
    pw = pw or ""
    if len(pw) < MIN_BACKUP_PASSWORD:
        return f"كلمة مرور النسخ {MIN_BACKUP_PASSWORD} حرفًا على الأقل"
    if not any(c.isdigit() for c in pw) or not any(c.isalpha() for c in pw):
        return "يجب أن تحتوي على حروف وأرقام معًا"
    return None
