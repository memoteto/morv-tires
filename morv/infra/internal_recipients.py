"""Explicit manager-approved internal destination, separate from customer and supplier grants."""
import json
from dataclasses import asdict, dataclass
from uuid import uuid4

from morv.core.email_policy import address
from morv.core.whatsapp import normalize_phone
from morv.infra import settings, users
from morv.infra.db.connection import transaction

KEY = "communication.internal_recipient.v1"


@dataclass(frozen=True)
class Recipient:
    name: str = ""
    email: str = ""
    phone: str = ""
    version: str = ""


def require_manager(con, by):
    users.require(con, by, "settings.edit", ValueError)
    if not users.is_active_manager(con, by):
        raise ValueError("مشاركة المستندات الداخلية للمدير فقط")


def _validated(name, email, phone):
    if any(type(v) is not str for v in (name, email, phone)):
        raise ValueError("بيانات المستلم غير صالحة")
    name = name.strip()
    email = address(email.strip()) or ""
    phone = normalize_phone(phone) if phone.strip() else ""
    if not email and not phone:
        return Recipient()
    if not name or len(name) > 150 or any(ch in name for ch in "{}\r\n"):
        raise ValueError("أدخل اسم المستلم المعتمد")
    return Recipient(name, email, phone)


def load(con):
    raw = settings.get(con, KEY, "")
    if not raw:
        return Recipient()
    try:
        data = json.loads(raw)
        result = Recipient(**data)
        clean = _validated(result.name, result.email, result.phone)
        if (clean.name, clean.email, clean.phone) != (result.name, result.email, result.phone):
            raise ValueError
        if not result.version or not isinstance(result.version, str):
            raise ValueError
        return result
    except (TypeError, ValueError) as error:
        raise ValueError("إعداد المستلم الداخلي غير صالح") from error


def current(con, by, channel):
    require_manager(con, by)
    users.require(con, by, {"email": "email.communicate", "whatsapp": "whatsapp.communicate"}[channel], ValueError)
    data = load(con)
    target = data.email if channel == "email" else data.phone
    if not data.version or not target:
        raise ValueError("لم يُعتمد مستلم داخلي لهذه القناة")
    return data, target


def save(con, by, name, email, phone, *, expected, confirmed):
    clean = _validated(name, email, phone)
    if confirmed is not True:
        raise ValueError("أكد اعتماد المستلم الداخلي أو إلغاء اعتماده")
    with transaction(con):
        require_manager(con, by)
        if load(con) != expected:
            raise ValueError("تغير المستلم الداخلي؛ أعد فتح الإعدادات")
        if not clean.email and not clean.phone:
            con.execute("DELETE FROM settings WHERE key=?", (KEY,))
        else:
            data = Recipient(clean.name, clean.email, clean.phone, uuid4().hex)
            settings.put(con, KEY, json.dumps(asdict(data), ensure_ascii=False))
        users.audit(con, by, "internal.recipient.change", "internal", 1,
                    "اعتماد مستلم داخلي" if clean.email or clean.phone else "إلغاء اعتماد المستلم الداخلي")
        return load(con)


def revoke_restored(con):
    if not con.in_transaction:
        raise ValueError("إلغاء الاعتماد يتطلب معاملة")
    if con.execute("DELETE FROM settings WHERE key=?", (KEY,)).rowcount:
        users.audit(con, None, "internal.recipient.restore", "internal", 1, "إلغاء اعتماد المستلم بعد الاستعادة")
