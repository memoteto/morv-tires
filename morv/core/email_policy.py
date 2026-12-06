"""Validate single email recipients, SMTP settings and document message templates."""
import re
from dataclasses import dataclass
from string import Formatter


class EmailError(ValueError):
    pass


_LOCAL = re.compile(r"[A-Za-z0-9!#$%&'*+/=?^_`{|}~-]+(?:\.[A-Za-z0-9!#$%&'*+/=?^_`{|}~-]+)*")
_LABEL = re.compile(r"[A-Za-z0-9](?:[A-Za-z0-9-]{0,61}[A-Za-z0-9])?")
_FIELDS = {"document", "number", "recipient", "shop"}
DEFAULT_SUBJECT = "{document} {number} — {shop}"
DEFAULT_BODY = "السادة/ {recipient}،\nمرفق {document} رقم {number}.\nمع خالص التحية،\n{shop}"


def _single_line(value):
    if not isinstance(value, str) or any(ord(c) < 32 or ord(c) == 127 for c in value):
        raise EmailError("قيمة البريد الإلكتروني غير صالحة")
    return value.strip()


def host_name(value):
    value = _single_line(value)
    try:
        host = value.encode("idna").decode("ascii").lower()
    except UnicodeError:
        raise EmailError("اسم خادم البريد غير صالح") from None
    if len(host) > 253 or not all(_LABEL.fullmatch(label) for label in host.split(".")):
        raise EmailError("اسم خادم البريد غير صالح")
    return host


def address(value, *, required=False):
    value = _single_line(value)
    if not value and not required:
        return ""
    local, sep, domain = value.rpartition("@")
    if not sep or len(local) > 64 or not _LOCAL.fullmatch(local):
        raise EmailError("اكتب عنوان بريد إلكتروني واحدًا صالحًا")
    domain = host_name(domain)
    result = f"{local}@{domain}"
    if "." not in domain or len(result) > 254:
        raise EmailError("اكتب عنوان بريد إلكتروني واحدًا صالحًا")
    return result


@dataclass(frozen=True)
class EmailConfig:
    enabled: bool = False
    host: str = ""
    port: int = 587
    security: str = "starttls"
    username: str = ""
    sender: str = ""
    sender_name: str = ""
    subject: str = DEFAULT_SUBJECT
    body: str = DEFAULT_BODY


def render_template(template, values):
    if not isinstance(template, str) or len(template) > 8000:
        raise EmailError("قالب البريد غير صالح")
    if set(values) != _FIELDS or not all(isinstance(v, str) for v in values.values()):
        raise EmailError("بيانات قالب البريد غير مكتملة")
    try:
        for _, name, spec, conversion in Formatter().parse(template):
            if name is not None and (name not in _FIELDS or spec or conversion):
                raise EmailError("متغير غير مسموح في قالب البريد")
        return template.format_map(values)
    except (ValueError, KeyError) as error:
        raise EmailError("قالب البريد غير صالح") from error


def validate_config(config, *, complete=False):
    if not isinstance(config, EmailConfig) or type(config.enabled) is not bool:
        raise EmailError("إعدادات البريد غير صالحة")
    if config.security not in ("ssl", "starttls") or type(config.port) is not int or not 1 <= config.port <= 65535:
        raise EmailError("اختر اتصال TLS آمنًا ومنفذًا صالحًا")
    required = complete or config.enabled
    if config.host or required:
        if not config.host or host_name(config.host) != config.host:
            raise EmailError("اكتب اسم خادم البريد بصيغة صحيحة")
    username = _single_line(config.username)
    if required and not username:
        raise EmailError("اسم مستخدم البريد مطلوب")
    if username != config.username or len(username) > 254:
        raise EmailError("اسم مستخدم البريد غير صالح")
    if address(config.sender, required=required) != config.sender:
        raise EmailError("راجع صيغة عنوان المرسل")
    if _single_line(config.sender_name) != config.sender_name or len(config.sender_name) > 120:
        raise EmailError("اسم المرسل غير صالح")
    example = dict(document="عرض سعر", number="SQ-1", recipient="عميل", shop="Morv Tires")
    if not _single_line(render_template(config.subject, example)):
        raise EmailError("موضوع الرسالة مطلوب")
    if not render_template(config.body, example).strip():
        raise EmailError("نص الرسالة مطلوب")
    return config
