"""Render known audit payloads for people without changing the original history."""
import re

from morv.core.money import fmt
from morv.core.text import ltr
from morv.core.security import PERMISSIONS
from morv.infra.defective_view import STATUS_TEXT
from morv.infra.treasury import LABELS as MOVEMENT_LABELS


ENTITIES = {
    "sale_quote": "عرض سعر", "sale": "فاتورة بيع", "sale_return": "مرتجع بيع", "purchase_invoice": "فاتورة شراء",
    "purchase_return": "مرتجع شراء", "journal_entry": "قيد محاسبي", "stock_issue": "صرف مخزون",
    "stock_lot": "دفعة مخزون", "stock_adjustment": "تسوية مخزون", "item": "صنف",
    "customer": "عميل", "supplier": "مورد", "user": "مستخدم", "partner": "شريك",
    "treasury_movement": "حركة خزينة", "cash_closing": "إقفال صندوق", "safe_count": "جرد خزنة",
    "bank_reconciliation": "مطابقة بنك", "installment_contract": "عقد تقسيط",
    "installment_payment": "تحصيل قسط", "customer_receipt": "سند قبض عميل",
    "customer_deposit": "عربون عميل", "interest_recognition": "إثبات فوائد التقسيط",
    "interest_recognition_reversal": "عكس فوائد التقسيط", "opening_balance": "رصيد افتتاحي",
    "profit_distribution": "توزيع أرباح", "profit_share_set": "نسب الأرباح",
    "inventory_writedown": "تخفيض قيمة مخزون", "defective_disposal": "حركة مخزون معيب",
    "settings": "إعدادات", "rfq_request": "طلب عروض أسعار", "supplier_quote": "عرض مورد",
    "rfq_award": "اعتماد عرض مورد", "whatsapp.contact": "محاولة تواصل واتساب",
}
PURPOSES = {
    "sale_quote": "عرض سعر للعميل",
    "sale": "فاتورة بيع", "customer_statement": "كشف حساب عميل", "supplier_statement": "كشف حساب مورد",
    "installment_reminder": "تذكير بقسط", "customer_receipt": "سند قبض عميل",
    "installment_receipt": "إيصال قسط", "sale_return": "مرتجع بيع",
    "purchase_return": "مرتجع شراء", "supplier_rfq": "طلب عروض أسعار",
}
EXTRA_ACTIONS = {
    "sale.quote.save": "حفظ عرض سعر", "sale.quote.sent": "تسجيل إرسال العرض",
    "sale.quote.accepted": "قبول العرض", "sale.quote.rejected": "رفض العرض",
    "sale.quote.cancelled": "إلغاء العرض",
    "journal.post": "ترحيل قيد محاسبي", "stock.issue": "صرف مخزون", "lot.prices": "تعديل أسعار دفعة",
    "deposit.reversal": "عكس حركة عربون", "tax.settings.change": "تغيير إعدادات الضريبة",
    "inventory.writedown.prepare": "إعداد تخفيض قيمة المخزون",
    "inventory.writedown.approve": "اعتماد تخفيض قيمة المخزون",
    "inventory.writedown.reject": "رفض تخفيض قيمة المخزون",
    "inventory.writedown.cancel": "إلغاء تخفيض قيمة المخزون",
    "inventory.writedown.void": "عكس تخفيض قيمة المخزون",
    "inventory.defective.classify": "تصنيف مخزون معيب", "inventory.defective.impair": "تخفيض قيمة المعيب",
    "inventory.defective.recover": "استرداد قيمة المعيب", "inventory.defective.reverse": "عكس حركة معيب",
    "inventory.defective.scrap_loss": "شطب مخزون معيب", "inventory.defective.repair": "إصلاح مخزون معيب",
    "rfq.open": "حفظ طلب عروض أسعار", "rfq.cancelled": "إلغاء طلب عروض أسعار",
    "rfq.quote.save": "حفظ عرض مورد", "rfq.quote.withdraw": "سحب عرض مورد",
    "rfq.award": "اعتماد عرض مورد", "rfq.award.cancel": "إلغاء اعتماد عرض مورد",
    "rfq.purchase": "تحويل عرض إلى شراء",
    "whatsapp.settings.save": "تعديل إعدادات واتساب", "whatsapp.consent.grant": "منح موافقة واتساب",
    "whatsapp.consent.revoke": "سحب موافقة واتساب", "whatsapp.contact.opened": "فتح واتساب",
    "whatsapp.contact.failed": "تعذر فتح واتساب", "whatsapp.contact.confirmed": "تأكيد الإرسال يدويًا",
}
EXTRA_ACTIONS.update({f"whatsapp.contact.{key}": f"محاولة تواصل واتساب: {label}"
                      for key, label in PURPOSES.items() if key != "supplier_rfq"})

_AMOUNT = re.compile(r"-?[0-9]+")
_DOCUMENT = re.compile(r"[A-Z][A-Z0-9]*-(?:[0-9]+-)*[0-9]+")
_MONEY_ACTIONS = {
    "sale.post": "إجمالي الفاتورة", "sale.return": "إجمالي المرتجع", "purchase.post": "إجمالي الفاتورة",
    "purchase.return": "إجمالي المرتجع", "receipt.post": "المبلغ", "installment.payment": "المبلغ",
    "installment.contract": "إجمالي العقد", "deposit.deposit": "المبلغ", "deposit.refund": "المبلغ",
    "deposit.apply": "المبلغ", "deposit.reversal": "المبلغ", "profit.distribute": "المبلغ",
    "inventory.defective.impair": "قيمة التخفيض", "inventory.defective.recover": "القيمة المستردة",
    "inventory.defective.repair": "المبلغ", "inventory.defective.scrap_loss": "القيمة",
}


def entity_label(entity):
    return ENTITIES.get(entity, entity or "")


def _money(value):
    return f"{ltr(fmt(int(value)))} ج.م"


def detail_text(action, detail):
    """Recognize verified payload formats only; keep unfamiliar historical text verbatim."""
    if not detail:
        return ""
    if action == "journal.post":
        match = re.fullmatch(r"([a-z_]+)#([0-9]+)", detail)
        if match and match[1] in ENTITIES:
            return f"{entity_label(match[1])} — الرقم الداخلي {ltr(match[2])}"
    parts = detail.split(" · ")
    if action in _MONEY_ACTIONS and len(parts) >= 2:
        if _DOCUMENT.fullmatch(parts[0]) and _AMOUNT.fullmatch(parts[1]):
            rest = parts[2:]
            if action == "installment.contract" and rest and _AMOUNT.fullmatch(rest[0]):
                rest[0] = f"عدد الشهور: {ltr(rest[0])}"
            return " · ".join([ltr(parts[0]), f"{_MONEY_ACTIONS[action]}: {_money(parts[1])}", *rest])
    if action == "stock.issue" and len(parts) >= 3:
        if re.fullmatch(r"صنف [0-9]+", parts[0]) and all(_AMOUNT.fullmatch(v) for v in parts[1:3]):
            return " · ".join([parts[0], f"الكمية: {ltr(parts[1])}", f"التكلفة: {_money(parts[2])}", *parts[3:]])
    if action == "lot.prices" and len(parts) == 3 and all(v == "-" or _AMOUNT.fullmatch(v) for v in parts):
        return " · ".join(f"{label}: {'يتبع الصنف' if value == '-' else _money(value)}"
                          for label, value in zip(("قطاعي", "جملة", "سوبر"), parts, strict=True))
    if action == "inventory.defective.classify" and len(parts) == 2 and parts[1] in STATUS_TEXT:
        return f"{ltr(parts[0])} · {STATUS_TEXT[parts[1]]}"
    if action == "treasury.movement" and len(parts) == 3:
        if _DOCUMENT.fullmatch(parts[0]) and parts[1] in MOVEMENT_LABELS and _AMOUNT.fullmatch(parts[2]):
            return f"{ltr(parts[0])} · {MOVEMENT_LABELS[parts[1]]} · المبلغ: {_money(parts[2])}"
    if action in ("cash.close", "safe.count", "bank.reconcile") and len(parts) == 2:
        if _DOCUMENT.fullmatch(parts[0]) and parts[1].startswith("فرق ") and _AMOUNT.fullmatch(parts[1][4:]):
            return f"{ltr(parts[0])} · الفرق: {_money(parts[1][4:])}"
    if action == "stock.adjust" and len(parts) == 3 and _DOCUMENT.fullmatch(parts[0]):
        if parts[1].startswith("زيادة ") and parts[2].startswith("عجز "):
            gain, loss = parts[1][6:], parts[2][4:]
            if _AMOUNT.fullmatch(gain) and _AMOUNT.fullmatch(loss):
                return f"{ltr(parts[0])} · زيادة: {_money(gain)} · عجز: {_money(loss)}"
    if action == "user.permission":
        permission, sep, allowed = detail.partition("=")
        if sep and permission in PERMISSIONS and allowed in ("0", "1"):
            return f"{PERMISSIONS[permission]}: {'سماح' if allowed == '1' else 'منع'}"
    if action in ("whatsapp.consent.grant", "whatsapp.consent.revoke") and len(parts) == 2:
        if parts[0] in PURPOSES and parts[1].startswith("consent "):
            return f"{PURPOSES[parts[0]]} · مرجع الموافقة {ltr(parts[1][8:])}"
    if action == "shop.save":
        return {"identity": "بيانات المحل", "printing": "إعدادات الطباعة"}.get(detail, detail)
    if action == "whatsapp.settings.save" and detail == "configuration":
        return "إعدادات واتساب والرسائل"
    return detail
