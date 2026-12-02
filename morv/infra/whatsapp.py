"""Store validated WhatsApp configuration and check current installment recipient consent."""
import json
from dataclasses import asdict

from morv.core.whatsapp import WhatsAppError
from morv.core.whatsapp_policy import (DEFAULT_TEMPLATES, WhatsAppConfig, require_enabled,
                                       require_reminder_consent, validate_config)
from morv.infra import settings, whatsapp_consents
from morv.infra.db.connection import read_snapshot, transaction
from morv.infra.users import audit, require

_KEY = "whatsapp.config.v1"


def load(con) -> WhatsAppConfig:
    raw = settings.get(con, _KEY, "")
    if not raw:
        return WhatsAppConfig()
    try:
        values = json.loads(raw)
        if type(values) is not dict or set(values) != set(asdict(WhatsAppConfig())):
            raise ValueError
        for name in ("enabled_types", "reminder_offsets"):
            if type(values[name]) is not list:
                raise ValueError
            values[name] = tuple(values[name])
        # Configs saved before a template kind existed keep working and get its default.
        if type(values["templates"]) is dict:
            values["templates"] = {**DEFAULT_TEMPLATES, **values["templates"]}
        config = WhatsAppConfig(**values)
        validate_config(config)
    except (TypeError, ValueError) as e:
        raise WhatsAppError("إعدادات واتساب المحفوظة غير صالحة؛ راجع الإعدادات") from e
    return config


def save(con, by, config: WhatsAppConfig, *, expected: WhatsAppConfig) -> WhatsAppConfig:
    with transaction(con):
        require(con, by, "settings.edit", WhatsAppError)
        validate_config(config)
        if load(con) != expected:
            raise WhatsAppError("تغيرت إعدادات واتساب؛ أعد تحميلها قبل الحفظ")
        raw = json.dumps(asdict(config), ensure_ascii=False, sort_keys=True)
        settings.put(con, _KEY, raw)
        audit(con, by, "whatsapp.settings.save", detail="configuration")
        return load(con)


def require_communication(con, by, document_permission: str) -> None:
    """Communication never replaces the original permission to access its document."""
    require(con, by, document_permission, WhatsAppError)
    require(con, by, "whatsapp.communicate", WhatsAppError)


def reminder_phone(con, by, contract_id: int, customer_id: int, selected: str) -> str:
    """Check current recipient and both consent layers; due amounts are a separate gate."""
    with read_snapshot(con):
        require_communication(con, by, "installments.manage")
        require_enabled(load(con), "installment_reminder")
        if type(contract_id) is not int or type(customer_id) is not int:
            raise WhatsAppError("هوية العقد أو العميل غير صالحة")
        row = con.execute(
            "SELECT cu.active, cu.whatsapp_ok, c.whatsapp_ok "
            "FROM installment_contracts c JOIN customers cu ON cu.id=c.customer_id "
            "WHERE c.id=? AND cu.id=?", (contract_id, customer_id)).fetchone()
        if row is None:
            raise WhatsAppError("العقد لا يخص العميل المحدد")
        require_reminder_consent(row[0] == 1, row[1] == 1, row[2] == 1)
        return whatsapp_consents.require_current(con, "customer", customer_id, "installment_reminder", selected)
