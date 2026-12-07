"""Persist non-secret mail settings and authorize connection tests with live permissions."""
import json
from dataclasses import asdict

from morv.core.email_policy import EmailConfig, EmailError, validate_config
from morv.infra import email_transport, settings, users
from morv.infra.db.connection import transaction


_KEY = "email.config.v1"
CREDENTIAL_KEY = "email.credential.token.v1"


def require_settings(con, by):
    users.require(con, by, "email.settings", EmailError)
    if not users.is_active_manager(con, by):
        raise EmailError("إعدادات حساب البريد للمدير فقط")


def load(con):
    raw = settings.get(con, _KEY, "")
    if not raw:
        return EmailConfig()
    try:
        values = json.loads(raw)
        if not isinstance(values, dict) or set(values) != set(asdict(EmailConfig())):
            raise ValueError
        return validate_config(EmailConfig(**values))
    except (ValueError, TypeError):
        raise EmailError("إعدادات البريد المحفوظة غير صالحة") from None


def account(config):
    return (config.host, config.port, config.security, config.username, config.sender)


def credential_token(con):
    return settings.get(con, CREDENTIAL_KEY, "")


def invalidate_credential(con):
    if not con.in_transaction:
        raise EmailError("إبطال اعتماد البريد يتطلب معاملة")
    return con.execute("DELETE FROM settings WHERE key=?", (CREDENTIAL_KEY,)).rowcount


def save(con, by, config, *, expected):
    with transaction(con):
        require_settings(con, by)
        validate_config(config)
        if load(con) != expected:
            raise EmailError("تغيرت إعدادات البريد؛ أعد فتحها قبل الحفظ")
        if account(config) != account(expected) or not config.enabled:
            invalidate_credential(con)
        settings.put(con, _KEY, json.dumps(asdict(config), ensure_ascii=False, sort_keys=True))
        users.audit(con, by, "email.settings.save", detail="تعديل إعدادات حساب البريد")
    return config


def check_connection(con, by, config, password):
    require_settings(con, by)
    return email_transport.check_connection(config, password)
