"""Central manual WhatsApp template, recipient and consent rules."""
import re
from dataclasses import dataclass, field

from morv.core.money import to_latin

from morv.core.whatsapp import WhatsAppError, normalize_phone, render_message

DEFAULT_TEMPLATES = {
    "internal_document": ("مرحبًا {اسم_المستلم}،\n"
        "مرفق مستند داخلي معتمد.\n{اسم_المحل}"),
    "supplier_direct": ("السادة / {اسم_المورد}،\n"
        "نرفق سند السداد المباشر رقم {رقم_المستند}.\n{اسم_المحل}"),
    "customer_opening_balance": ("مرحبًا {اسم_العميل}،\n"
        "نرفق بيان الرصيد الافتتاحي رقم {رقم_المستند}.\n{اسم_المحل}"),
    "supplier_opening_balance": ("السادة / {اسم_المورد}،\n"
        "نرفق بيان الرصيد الافتتاحي رقم {رقم_المستند}.\n{اسم_المحل}"),
    "customer_operations": ("مرحبًا {اسم_العميل}،\n"
        "نرفق كشف عمليات العميل.\n{اسم_المحل}"),
    "supplier_operations": ("السادة / {اسم_المورد}،\n"
        "نرفق كشف عمليات المورد.\n{اسم_المحل}"),
    "customer_installment_statement": ("مرحبًا {اسم_العميل}،\n"
        "نرفق كشف حساب التقسيط.\n{اسم_المحل}"),
    "customer_deposit_statement": ("مرحبًا {اسم_العميل}،\n"
        "نرفق كشف حساب العربون.\n{اسم_المحل}"),
    "purchase_invoice": ("السادة / {اسم_المورد}،\n"
        "نرفق بيان فاتورة الشراء رقم {رقم_المستند}.\n{اسم_المحل}"),
    "installment_contract": ("مرحبًا {اسم_العميل}،\n"
        "نرفق عقد بيع بالتقسيط رقم {رقم_المستند}.\n{اسم_المحل}"),
    "installment_original_schedule": ("مرحبًا {اسم_العميل}،\n"
        "نرفق جدول الأقساط الأصلي رقم {رقم_المستند}.\n{اسم_المحل}"),
    "installment_bundle": ("مرحبًا {اسم_العميل}،\n"
        "نرفق العقد مع جدول الأقساط رقم {رقم_المستند}.\n{اسم_المحل}"),
    "installment_schedule": ("مرحبًا {اسم_العميل}،\n"
        "نرفق كشف حالة سداد الأقساط رقم {رقم_المستند}.\n{اسم_المحل}"),
    "customer_deposit": ("مرحبًا {اسم_العميل}،\n"
        "نرفق مستند عربون رقم {رقم_المستند}.\n{اسم_المحل}"),
    "supplier_payment": ("مرحبًا {اسم_المورد}،\n"
        "نرفق سند سداد مورد رقم {رقم_المستند}.\n{اسم_المحل}"),
    "purchase_request": ("السادة / {اسم_المورد}،\nنرفق طلب الشراء رقم {رقم_الطلب} بتاريخ {تاريخ_الطلب}.\n"
                         "الأصناف المطلوبة:\n{الأصناف}\n{اسم_المحل}"),
    "sale_quote": ("مرحبًا {اسم_العميل}،\nنرفق عرض السعر رقم {رقم_العرض}، صالح حتى {صالح_حتى}.\n"
                   "الإجمالي: {الإجمالي} جنيه.\n{اسم_المحل}"),
    "sale_return": ("مرحبًا {اسم_العميل}،\nمستند مرتجع البيع رقم {رقم_المرتجع} بتاريخ {التاريخ} "
                    "للفاتورة {رقم_الفاتورة}.\n{تفاصيل_التسوية}\n{اسم_المحل}"),
    "purchase_return": ("السادة / {اسم_المورد}،\nمستند مرتجع المشتريات رقم {رقم_المرتجع} بتاريخ {التاريخ}.\n"
                        "مبلغ تسوية المورد: {مبلغ_التسوية} جنيه.\n{اسم_المحل}"),
    "customer_receipt": ("مرحبًا {اسم_العميل}،\nنرفق سند القبض رقم {رقم_الإيصال} بتاريخ {التاريخ}.\n"
                         "المبلغ المحصّل: {المبلغ_المحصل} جنيه — {طريقة_الدفع}.\n{اسم_المحل}"),
    "installment_receipt": ("مرحبًا {اسم_العميل}،\nنرفق إيصال التحصيل رقم {رقم_الإيصال} للعقد {رقم_العقد}.\n"
                            "بتاريخ {التاريخ} تم تحصيل {المبلغ_المحصل} جنيه — {طريقة_الدفع}.\n{اسم_المحل}"),
    "sale": ("مرحبًا {اسم_العميل}،\nنرفق فاتورة الشراء رقم {رقم_الفاتورة} بتاريخ {التاريخ}.\n"
             "شكرًا لتعاملك مع {اسم_المحل}."),
    "customer_statement": ("مرحبًا {اسم_العميل}،\nنرفق كشف الحساب عن الفترة من {بداية_الفترة} "
                           "إلى {نهاية_الفترة}.\n{اسم_المحل}"),
    "supplier_statement": ("السادة / {اسم_المورد}،\nنرفق كشف الحساب عن الفترة من {بداية_الفترة} "
                           "إلى {نهاية_الفترة}.\nيرجى المراجعة.\n{اسم_المحل}"),
    "supplier_offer": ("السادة / {اسم_المورد}،\nنرفق تأكيد بيانات العرض {رقم_المستند}.\n"
                       "للمراجعة فقط؛ ليس قبولًا أو طلب شراء.\n{اسم_المحل}"),
    "supplier_award": ("السادة / {اسم_المورد}،\nنرفق بيان الاعتماد {رقم_المستند}.\n{اسم_المحل}"),
    "supplier_rfq": ("السادة / {اسم_المورد}،\nنرجو تزويدنا بعرض سعر للطلب رقم {رقم_الطلب} "
                     "بتاريخ {تاريخ_الطلب}، صالح حتى {صالح_حتى}.\nالأصناف المطلوبة:\n{الأصناف}\n"
                     "{اسم_المحل}"),
    "installment_reminder": ("مرحبًا {اسم_العميل}،\nتذكير بالقسط رقم {رقم_القسط} "
                             "من العقد {رقم_العقد} بتاريخ {تاريخ_الاستحقاق}.\n"
                             "المبلغ المستحق: {المبلغ_المستحق} جنيه.\n{اسم_المحل}"),
}
_COMMON = {"اسم_المحل", "رقم_التواصل"}
_STATEMENT = {"بداية_الفترة", "نهاية_الفترة", "الرصيد", "حالة_الرصيد"}
_RECEIPT = _COMMON | {"اسم_العميل", "رقم_الإيصال", "التاريخ", "المبلغ_المحصل", "طريقة_الدفع"}
_RETURN = _COMMON | {"رقم_المرتجع", "التاريخ", "ضريبة_المرتجع"}
_ALLOWED = {
    "internal_document": _COMMON | {"اسم_المستلم", "رقم_المستند"},
    "customer_operations": _COMMON | {"اسم_العميل", "رقم_المستند"},
    "supplier_operations": _COMMON | {"اسم_المورد", "رقم_المستند"},
    "customer_installment_statement": _COMMON | {"اسم_العميل", "رقم_المستند"},
    "customer_deposit_statement": _COMMON | {"اسم_العميل", "رقم_المستند"},
    "purchase_invoice": _COMMON | {"اسم_المورد", "رقم_المستند"},
    "installment_contract": _COMMON | {"اسم_العميل", "رقم_المستند"},
    "installment_original_schedule": _COMMON | {"اسم_العميل", "رقم_المستند"},
    "installment_bundle": _COMMON | {"اسم_العميل", "رقم_المستند"},
    "installment_schedule": _COMMON | {"اسم_العميل", "رقم_المستند"},
    "customer_deposit": _COMMON | {"اسم_العميل", "رقم_المستند"},
    "supplier_payment": _COMMON | {"اسم_المورد", "رقم_المستند"},
    "supplier_direct": _COMMON | {"اسم_المورد", "رقم_المستند"},
    "customer_opening_balance": _COMMON | {"اسم_العميل", "رقم_المستند"},
    "supplier_opening_balance": _COMMON | {"اسم_المورد", "رقم_المستند"},
    "purchase_request": _COMMON | {"اسم_المورد", "رقم_الطلب", "تاريخ_الطلب", "الأصناف"},
    "sale_quote": _COMMON | {"اسم_العميل", "رقم_العرض", "التاريخ", "صالح_حتى", "الإجمالي"},
    "sale_return": _RETURN | {"اسم_العميل", "رقم_الفاتورة", "تفاصيل_التسوية", "إجمالي_المرتجع"},
    "purchase_return": _RETURN | {"اسم_المورد", "مبلغ_التسوية"},
    "customer_receipt": _RECEIPT,
    "installment_receipt": _RECEIPT | {"رقم_العقد"},
    "sale": _COMMON | {"اسم_العميل", "رقم_الفاتورة", "التاريخ", "الإجمالي", "المدفوع", "المتبقي"},
    "customer_statement": _COMMON | _STATEMENT | {"اسم_العميل"},
    "supplier_statement": _COMMON | _STATEMENT | {"اسم_المورد"},
    "supplier_offer": _COMMON | {"اسم_المورد", "رقم_المستند"},
    "supplier_award": _COMMON | {"اسم_المورد", "رقم_المستند"},
    "supplier_rfq": _COMMON | {"اسم_المورد", "رقم_الطلب", "تاريخ_الطلب", "صالح_حتى", "الأصناف"},
    "installment_reminder": _COMMON | {"اسم_العميل", "رقم_العقد", "رقم_القسط", "تاريخ_الاستحقاق",
                                       "المبلغ_المستحق", "المبلغ_المدفوع", "المبلغ_المتأخر", "الرصيد_المتبقي"},
}


@dataclass(frozen=True)
class WhatsAppConfig:
    enabled: bool = False
    enabled_types: tuple[str, ...] = ()
    templates: dict[str, str] = field(default_factory=lambda: dict(DEFAULT_TEMPLATES))
    reminder_offsets: tuple[int, ...] = (-7, -3, 0, 3, 7)


def validate_template(kind: str, template: str) -> None:
    if kind not in _ALLOWED or not isinstance(template, str) or len(template) > 2000:
        raise WhatsAppError("نوع القالب أو طول النص غير صالح")
    render_message(template, {name: "معاينة" for name in _ALLOWED[kind]})


def validate_config(config: WhatsAppConfig) -> None:
    if not isinstance(config, WhatsAppConfig) or type(config.enabled) is not bool:
        raise WhatsAppError("إعدادات واتساب غير صالحة")
    if (not isinstance(config.templates, dict) or set(config.templates) != set(DEFAULT_TEMPLATES)
            or not isinstance(config.enabled_types, tuple)
            or any(not isinstance(kind, str) or kind not in _ALLOWED for kind in config.enabled_types)
            or len(set(config.enabled_types)) != len(config.enabled_types)):
        raise WhatsAppError("أنواع رسائل واتساب غير صالحة")
    for kind, template in config.templates.items():
        validate_template(kind, template)
    _validate_offsets(config.reminder_offsets)


def _validate_offsets(offsets) -> None:
    if (not isinstance(offsets, tuple) or len(offsets) > 31
            or any(type(day) is not int or not -365 <= day <= 365 for day in offsets)
            or tuple(sorted(set(offsets))) != offsets):
        raise WhatsAppError("مواعيد التذكير يجب أن تكون أيامًا صحيحة مرتبة وغير مكررة")


def parse_reminder_offsets(raw: str) -> tuple[int, ...]:
    raw = to_latin(raw).replace("،", ",").replace("−", "-").strip()
    parts = raw.split(",") if raw else []
    if len(parts) > 31 or any(not re.fullmatch(r"[+-]?[0-9]{1,3}", part.strip()) for part in parts):
        raise WhatsAppError("اكتب أيام التذكير مفصولة بفاصلة، مثل -7, -3, 0, 3, 7")
    offsets = tuple(int(part.strip()) for part in parts)
    _validate_offsets(offsets)
    return offsets


def preview_fields(kind: str) -> tuple[str, ...]:
    """Sale collection values are unavailable until a verified outstanding-balance rule exists."""
    if kind not in _ALLOWED:
        raise WhatsAppError("نوع القالب غير معروف")
    fields = _ALLOWED[kind] - {"المدفوع", "المتبقي"} if kind == "sale" else _ALLOWED[kind]
    return tuple(sorted(fields))


def preview_template(kind: str, template: str) -> str:
    validate_template(kind, template)
    examples = {
        "رقم_العرض": "SQ-000001", "رقم_المستند": "1-R1",
        "رقم_المرتجع": "SR-000001", "مبلغ_التسوية": "350.00", "ضريبة_المرتجع": "43.00",
        "إجمالي_المرتجع": "350.00",
        "تفاصيل_التسوية": "المردود نقدًا: 100.00 جنيه؛ تخفيض المديونية: 250.00 جنيه",
        "رقم_الإيصال": "RC-2026-000001", "المبلغ_المحصل": "350.00", "طريقة_الدفع": "نقدًا",
        "اسم_المحل": "محل تجريبي", "رقم_التواصل": "01000000000",
        "اسم_العميل": "عميل تجريبي", "اسم_المورد": "مورد تجريبي", "اسم_المستلم": "مستلم تجريبي",
        "رقم_الفاتورة": "S-2026-000001", "التاريخ": "2026-11-30",
        "الإجمالي": "1,250.00", "بداية_الفترة": "2026-11-01", "نهاية_الفترة": "2026-11-30",
        "الرصيد": "500.00", "حالة_الرصيد": "مدين", "رقم_العقد": "IC-2026-000001",
        "رقم_القسط": "2", "تاريخ_الاستحقاق": "2026-12-05",
        "المبلغ_المستحق": "350.00", "المبلغ_المدفوع": "100.00",
        "المبلغ_المتأخر": "250.00", "الرصيد_المتبقي": "750.00", "رقم_الطلب": "RFQ-2026-000001",
        "تاريخ_الطلب": "2026-11-30", "صالح_حتى": "2026-12-07", "الأصناف": "1. صنف تجريبي — الكمية: 4",
    }
    return render_message(template, {name: examples[name] for name in preview_fields(kind)})


def require_enabled(config: WhatsAppConfig, kind: str) -> None:
    validate_config(config)
    if not config.enabled or kind not in config.enabled_types:
        raise WhatsAppError("نوع رسالة واتساب غير مفعّل")


def configured_message(config: WhatsAppConfig, kind: str, values: dict[str, str]) -> str:
    require_enabled(config, kind)
    if not isinstance(values, dict) or set(values) - _ALLOWED[kind]:
        raise WhatsAppError("متغيرات الرسالة لا تخص نوع المستند")
    return render_message(config.templates[kind], values)


def confirmed_phone(primary: str, alternate: str, selected: str) -> str:
    """Never fall back to another number or accept a number outside the current recipient record."""
    number = normalize_phone(selected)
    for stored in (primary, alternate):
        try:
            candidate = normalize_phone(stored)
        except WhatsAppError:
            continue
        if number == candidate:
            return number
    raise WhatsAppError("رقم المستلم تغير أو لا يطابق بياناته الحالية")


def require_reminder_consent(active: bool, customer_ok: bool) -> None:
    if not all(value is True for value in (active, customer_ok)):
        raise WhatsAppError("العميل موقوف أو لا توجد موافقة حالية على تذكيرات هذا العقد")
