"""Validate WhatsApp destinations and render manual message links without network access."""
import re
from urllib.parse import quote

from morv.core.money import to_latin

_EGYPT_MOBILE = re.compile(r"01[0125][0-9]{8}")
_INTERNATIONAL = re.compile(r"[1-9][0-9]{6,14}")
_FIELD = re.compile(r"\{([^{}]+)\}")


class WhatsAppError(ValueError):
    pass


def normalize_phone(phone: str) -> str:
    """Only Egyptian mobiles may omit the country code; other numbers need an explicit prefix."""
    number = re.sub(r"[ \t\u00a0-]", "", to_latin(phone or ""))
    if _EGYPT_MOBILE.fullmatch(number):
        return "+20" + number[1:]
    if number.startswith("+"):
        number = number[1:]
    elif number.startswith("00"):
        number = number[2:]
    elif not number.startswith("20"):
        raise WhatsAppError("اكتب رقم موبايل مصريًا أو رقمًا دوليًا يبدأ بـ + أو 00")
    if not _INTERNATIONAL.fullmatch(number):
        raise WhatsAppError("تنسيق رقم واتساب غير صحيح")
    if number.startswith("20"):
        national = number[2:]
        if not national or national.startswith("0"):
            raise WhatsAppError("احذف صفر الاتصال المحلي بعد مفتاح مصر")
        if national.startswith("1") and not _EGYPT_MOBILE.fullmatch("0" + national):
            raise WhatsAppError("رقم الموبايل المصري غير صحيح")
    return "+" + number


def render_message(template: str, values: dict[str, str]) -> str:
    def replace(match):
        field = match.group(1)
        value = values.get(field)
        if not field.isidentifier() or not isinstance(value, str) or not value.strip():
            raise WhatsAppError("قالب الرسالة يحتوي على متغير غير معروف أو بلا قيمة")
        if "{" in value or "}" in value:
            raise WhatsAppError("قيمة متغير الرسالة تحتوي على أقواس غير مسموحة")
        return value

    result = _FIELD.sub(replace, template)
    if not result.strip() or "{" in result or "}" in result:
        raise WhatsAppError("الرسالة فارغة أو تحتوي على متغير غير مكتمل")
    return result


def chat_url(phone: str, message: str) -> str:
    number = normalize_phone(phone)
    if not message.strip() or "{" in message or "}" in message:
        raise WhatsAppError("الرسالة فارغة أو تحتوي على متغير غير مكتمل")
    return f"https://wa.me/{number[1:]}?text={quote(message, safe='')}"
