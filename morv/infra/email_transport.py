"""Send a single-recipient MIME message over verified TLS without automatic retry."""
import re
import smtplib
import socket
import ssl
from contextlib import contextmanager, suppress
from email.headerregistry import Address
from email.message import EmailMessage
from email.utils import make_msgid

from morv.core.email_policy import EmailError, address, validate_config


TIMEOUT = 12
MAX_PDF_BYTES = 10 * 1024 * 1024
_AUTH = "رفض خادم البريد المصادقة؛ راجع اسم المستخدم وكلمة مرور التطبيق"
_DNS = "تعذر العثور على خادم البريد؛ راجع اسم الخادم والإنترنت"
_CERT = "شهادة خادم البريد غير موثوقة؛ راجع التاريخ وإعدادات الخادم"
_TLS = "تعذر إنشاء اتصال مشفر؛ راجع نوع التشفير والمنفذ"
_TIMEOUT = "انتهت مهلة الاتصال بخادم البريد"
_NETWORK = "تعذر الوصول إلى خادم البريد؛ راجع الإنترنت والمنفذ"
_SMTP = "لم يقبل خادم البريد الاتصال أو إعدادات المصادقة"
CONNECTION_ERRORS = frozenset((_AUTH, _DNS, _CERT, _TLS, _TIMEOUT, _NETWORK, _SMTP))


def _connection_error(error):
    if isinstance(error, smtplib.SMTPAuthenticationError):
        return _AUTH
    if isinstance(error, socket.gaierror):
        return _DNS
    if isinstance(error, ssl.SSLCertVerificationError):
        return _CERT
    if isinstance(error, ssl.SSLError):
        return _TLS
    if isinstance(error, TimeoutError):
        return _TIMEOUT
    if isinstance(error, smtplib.SMTPException):
        return _SMTP
    return _NETWORK if isinstance(error, OSError) else _SMTP


@contextmanager
def _authenticated(config, password):
    validate_config(config, complete=True)
    if not isinstance(password, str) or not password or len(password) > 4096:
        raise EmailError("أدخل كلمة مرور تطبيق البريد")
    client = None
    try:
        context = ssl.create_default_context()
        if config.security == "ssl":
            client = smtplib.SMTP_SSL(config.host, config.port, timeout=TIMEOUT, context=context)
        else:
            client = smtplib.SMTP(config.host, config.port, timeout=TIMEOUT)
            client.ehlo()
            client.starttls(context=context)
        client.ehlo()
        client.login(config.username, password)
    except (OSError, ValueError, smtplib.SMTPException) as error:
        if client is not None:
            with suppress(OSError, smtplib.SMTPException):
                client.close()
        raise EmailError(_connection_error(error)) from None
    try:
        yield client
    finally:
        with suppress(OSError, smtplib.SMTPException):
            client.quit()
        with suppress(OSError, smtplib.SMTPException):
            client.close()


def check_connection(config, password):
    with _authenticated(config, password):
        return True


def prepare_message(config, recipient, subject, body, *, pdf=None, filename=None, message_id=None):
    validate_config(config, complete=True)
    recipient = address(recipient, required=True)
    if (not isinstance(subject, str) or not subject.strip() or len(subject) > 500
            or any(ord(c) < 32 or ord(c) == 127 for c in subject)):
        raise EmailError("موضوع رسالة البريد غير صالح")
    if not isinstance(body, str) or not body.strip() or len(body) > 16000 or "\x00" in body:
        raise EmailError("نص رسالة البريد غير صالح")
    msg = EmailMessage()
    msg["From"] = Address(display_name=config.sender_name, addr_spec=config.sender)
    msg["To"] = Address(addr_spec=recipient)
    msg["Subject"] = subject
    msg["Message-ID"] = message_id or make_msgid(domain=config.sender.rsplit("@", 1)[1])
    msg.set_content(body)
    if pdf is not None:
        if (not isinstance(pdf, bytes) or len(pdf) > MAX_PDF_BYTES or not pdf.startswith(b"%PDF-")
                or not pdf.rstrip().endswith(b"%%EOF")):
            raise EmailError("ملف PDF غير مكتمل أو أكبر من 10 ميجابايت")
        if not isinstance(filename, str) or not re.fullmatch(r"[A-Za-z0-9\u0621-\u063a\u0641-\u064a _-]{1,100}\.pdf", filename):
            raise EmailError("اسم الملف المرفق غير صالح")
        msg.add_attachment(pdf, maintype="application", subtype="pdf", filename=filename)
    elif filename is not None:
        raise EmailError("المرفق غير موجود")
    return msg


def deliver(config, password, recipient, subject, body, *, pdf=None, filename=None, message_id=None,
            authorize=None):
    """Accepted by SMTP is not delivered; a lost response after DATA must not trigger retry."""
    if not config.enabled:
        raise EmailError("إرسال البريد الإلكتروني غير مفعّل")
    recipient = address(recipient, required=True)
    msg = prepare_message(config, recipient, subject, body, pdf=pdf, filename=filename, message_id=message_id)
    try:
        with _authenticated(config, password) as client:
            if authorize is not None:
                authorize()
            try:
                refused = client.send_message(msg, from_addr=config.sender, to_addrs=[recipient])
            except (smtplib.SMTPRecipientsRefused, smtplib.SMTPSenderRefused, smtplib.SMTPDataError):
                return "rejected"
            except (OSError, smtplib.SMTPException):
                return "unknown"
            return "rejected" if refused else "accepted"
    except EmailError:
        return "not_sent"
