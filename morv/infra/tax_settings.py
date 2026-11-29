"""Central VAT and installment-interest tax settings: manager-only saves, reason, audit row."""
import sqlite3
from dataclasses import dataclass
from datetime import date

from morv.core.installment_tax import BASES, BEFORE_TAX
from morv.infra import settings
from morv.infra.db.connection import transaction
from morv.infra.users import audit, has_permission

# The engine exists; commercial use still waits for the tax accountant to approve the formula.
INSTALLMENT_TAX_ENGINE_READY = True

MAX_RATE_BP = 10_000
_KEYS = ("tax.enabled", "tax.rate", "tax.installment.enabled", "tax.installment.reference_rate",
         "tax.installment.reference_date", "tax.installment.base")


class TaxSettingsError(ValueError):
    pass


@dataclass(frozen=True)
class TaxSettings:
    enabled: bool = False
    rate_bp: int = 1400
    installment_enabled: bool = False
    reference_rate_bp: int | None = None      # the central-bank discount rate, entered by the manager, never coded
    reference_date: str | None = None         # the day that reference rate took effect
    installment_base: str = BEFORE_TAX        # which price the exempt reference interest is measured on


def load(con: sqlite3.Connection) -> TaxSettings:
    ref = settings.get(con, "tax.installment.reference_rate", "")
    return TaxSettings(
        enabled=settings.get(con, "tax.enabled", "0") == "1",
        rate_bp=int(settings.get(con, "tax.rate", "1400")),
        installment_enabled=settings.get(con, "tax.installment.enabled", "0") == "1",
        reference_rate_bp=int(ref) if ref else None,
        reference_date=settings.get(con, "tax.installment.reference_date", "") or None,
        installment_base=settings.get(con, "tax.installment.base", BEFORE_TAX))


def last_change(con: sqlite3.Connection) -> tuple[str, str, str] | None:
    """(when, who, reason) of the latest tax settings change, from the audit log."""
    row = con.execute("SELECT at, coalesce(username, ''), coalesce(detail, '') FROM audit_log "
                      "WHERE action = 'tax.settings.change' ORDER BY id DESC LIMIT 1").fetchone()
    return None if row is None else (row[0], row[1], row[2].split(" | ")[0].removeprefix("السبب: "))


def installment_tax_active(con: sqlite3.Connection) -> bool:
    """The one switch every installment screen and engine asks; off means no trace of the tax at all."""
    current = load(con)
    return INSTALLMENT_TAX_ENGINE_READY and current.enabled and current.installment_enabled


def needs_confirmation(current: TaxSettings, new: TaxSettings) -> bool:
    """Switching general VAT off or lowering its rate is saved only after an explicit confirmation."""
    return (current.enabled and not new.enabled) or new.rate_bp < current.rate_bp


def _check(new: TaxSettings, current: TaxSettings) -> None:
    for value, label in ((new.rate_bp, "نسبة ضريبة القيمة المضافة"), (new.reference_rate_bp, "سعر الائتمان والخصم")):
        if value is None:
            continue
        if type(value) is not int or not 0 < value <= MAX_RATE_BP:
            raise TaxSettingsError(f"{label} بين 0 و100% بحد أقصى خانتين عشريتين")
    if (new.reference_rate_bp is None) != (new.reference_date is None):
        raise TaxSettingsError("سعر الائتمان والخصم وتاريخ سريانه يُدخلان معًا أو يُتركان معًا")
    if new.reference_date is not None:
        try:
            date.fromisoformat(new.reference_date)
        except ValueError as e:
            raise TaxSettingsError("تاريخ سريان سعر الخصم غير صالح") from e
    if new.installment_enabled and not new.enabled:
        raise TaxSettingsError("ضريبة فوائد التقسيط تتطلب تفعيل ضريبة القيمة المضافة العامة")
    if new.installment_enabled and new.reference_rate_bp is None:
        raise TaxSettingsError("أدخل سعر الائتمان والخصم وتاريخ سريانه قبل تفعيل ضريبة فوائد التقسيط")
    if new.installment_base not in BASES:
        raise TaxSettingsError("أساس حساب الحد المعفى غير معروف")
    if new.installment_enabled and not current.installment_enabled and not INSTALLMENT_TAX_ENGINE_READY:
        raise TaxSettingsError("ضريبة فوائد التقسيط غير متاحة قبل اكتمال المحرك واعتماد المعادلة")


def _stored(new: TaxSettings) -> dict:
    return {"tax.enabled": "1" if new.enabled else "0", "tax.rate": str(new.rate_bp),
            "tax.installment.enabled": "1" if new.installment_enabled else "0",
            "tax.installment.reference_rate": "" if new.reference_rate_bp is None else str(new.reference_rate_bp),
            "tax.installment.reference_date": new.reference_date or "", "tax.installment.base": new.installment_base}


def save(con: sqlite3.Connection, by, new: TaxSettings, reason: str, *, confirmed: bool = False) -> TaxSettings:
    """Manager only; one transaction writes the changed keys and one audit row with old and new values."""
    reason = (reason or "").strip()
    with transaction(con):
        if by is None or not by.is_manager or not has_permission(con, by, "tax.settings"):
            raise TaxSettingsError("تغيير الإعدادات الضريبية للمدير فقط")
        if len(reason) < 3:
            raise TaxSettingsError("اكتب سبب التغيير (3 أحرف على الأقل)")
        current = load(con)
        _check(new, current)
        before, after = _stored(current), _stored(new)
        changed = [k for k in _KEYS if before[k] != after[k]]
        if not changed:
            raise TaxSettingsError("لا تغيير لحفظه")
        risky = needs_confirmation(current, new)
        if risky and not confirmed:
            raise TaxSettingsError("إيقاف الضريبة أو تخفيض نسبتها يحتاج تأكيدًا صريحًا")
        for key in changed:
            settings.put(con, key, after[key])
        detail = " | ".join([f"السبب: {reason}"] + [f"{k}: {before[k] or '-'} ← {after[k] or '-'}" for k in changed]
                            + (["تأكيد صريح"] if risky else []))
        audit(con, by, "tax.settings.change", entity="settings", detail=detail)
    return load(con)
