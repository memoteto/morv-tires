"""Keep optional SMTP credentials only in explicitly selected native OS credential stores."""
import json
import os
import sys
from contextlib import closing
from hashlib import sha256
from pathlib import Path
from uuid import uuid4

from morv.core.email_policy import EmailError
from morv.infra import email_config, settings, users
from morv.infra.db.connection import db_path, open_db, read_snapshot, require_connection_write, transaction


UNAVAILABLE = "تعذر الوصول إلى مخزن كلمات المرور الآمن؛ استخدم الإدخال اليدوي"
NOT_SAVED = "لا توجد كلمة مرور محفوظة صالحة لهذا الحساب"
CHANGED = "تغير الحساب أو الاعتماد؛ أعد فتح إعدادات البريد"
DELETE_FAILED = "أُبطل الاعتماد، لكن تعذر حذف كلمة المرور من مخزن النظام"
SAVE_FIRST = "احفظ إعدادات الحساب أولًا قبل حفظ كلمة المرور"
ERRORS = frozenset((UNAVAILABLE, NOT_SAVED, CHANGED, DELETE_FAILED, SAVE_FIRST))
_SERVICE = "Morv Tires SMTP"


class CredentialUnavailable(EmailError):
    pass


def _backend():
    # Never use backend discovery, alternate plaintext stores or an environment override.
    try:
        if sys.platform == "win32":
            from keyring.backends.Windows import WinVaultKeyring
            return WinVaultKeyring()
        if sys.platform.startswith("linux"):
            from keyring.backends.SecretService import Keyring
            return Keyring()
    except Exception:
        raise CredentialUnavailable(UNAVAILABLE) from None
    raise CredentialUnavailable(UNAVAILABLE)


def _slot(con):
    path = db_path(con)
    if not path:
        raise CredentialUnavailable(UNAVAILABLE)
    return sha256(os.path.normcase(str(Path(path).resolve())).encode("utf-8")).hexdigest()


def _password(con, config, token):
    if not token or not config.enabled:
        raise CredentialUnavailable(NOT_SAVED)
    try:
        raw = _backend().get_password(_SERVICE, _slot(con))
        record = json.loads(raw) if raw is not None else {}
    except Exception:
        raise CredentialUnavailable(UNAVAILABLE) from None
    if not isinstance(record, dict) or record.get("token") != token or (
            record.get("account") != list(email_config.account(config))):
        raise CredentialUnavailable(NOT_SAVED)
    password = record.get("password")
    if not isinstance(password, str) or not password or len(password) > 4096:
        raise CredentialUnavailable(NOT_SAVED)
    return password


def _current(con, by, config):
    email_config.require_settings(con, by)
    if config != email_config.load(con) or not config.enabled:
        raise EmailError(SAVE_FIRST)
    return email_config.credential_token(con)


def test_and_remember(reader, by, config, password):
    require_connection_write(reader)
    old = _current(reader, by, config)
    if not isinstance(password, str) or not password or len(password) > 4096:
        raise EmailError("أدخل كلمة مرور تطبيق البريد")
    if not email_config.check_connection(reader, by, config, password):
        raise EmailError("تعذر اختبار الاتصال أو المصادقة")
    path = db_path(reader)
    slot = _slot(reader)
    with closing(open_db(path)) as con:
        require_connection_write(con)
        if _current(con, by, config) != old:
            raise EmailError(CHANGED)
        token = uuid4().hex
        record = json.dumps(dict(token=token, account=list(email_config.account(config)), password=password))
        # The OS may prompt for unlock. Never hold a SQLite write transaction across this call.
        try:
            _backend().set_password(_SERVICE, slot, record)
        except Exception:
            raise CredentialUnavailable(UNAVAILABLE) from None
        with transaction(con):
            if _current(con, by, config) != old:
                raise EmailError(CHANGED)
            settings.put(con, email_config.CREDENTIAL_KEY, token)
            users.audit(con, by, "email.credential.save", detail="حفظ اعتماد البريد على الجهاز")
    return True


def test_saved(reader, by, config):
    token = _current(reader, by, config)
    password = _password(reader, config, token)
    if _current(reader, by, config) != token:
        raise EmailError(CHANGED)
    return email_config.check_connection(reader, by, config, password)


def forget(reader, by):
    email_config.require_settings(reader, by)
    path, slot = db_path(reader), _slot(reader)
    with closing(open_db(path)) as con:
        with transaction(con):
            email_config.require_settings(con, by)
            email_config.invalidate_credential(con)
            users.audit(con, by, "email.credential.remove", detail="إبطال اعتماد البريد على الجهاز")
    # Invalidate first: an unavailable OS store must never leave the credential usable by Morv.
    try:
        backend = _backend()
        if backend.get_password(_SERVICE, slot) is not None:
            backend.delete_password(_SERVICE, slot)
    except Exception:
        raise CredentialUnavailable(DELETE_FAILED) from None
    return True


def password_for_send(con, by, expected):
    from morv.infra import email_documents

    with read_snapshot(con):
        if email_documents.prepare(con, by, expected.ref) != expected:
            raise EmailError(CHANGED)
        token = email_config.credential_token(con)
    password = _password(con, expected.config, token)
    return password, token
