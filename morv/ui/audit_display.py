"""Render known audit payloads for people without changing the original history."""
import json
import re

from morv.core.money import fmt
from morv.core.profit_rules import fmt_percent
from morv.core.text import ltr
from morv.core.security import PERMISSIONS
from morv.infra.defective_view import STATUS_TEXT
from morv.infra.treasury import LABELS as MOVEMENT_LABELS
from morv.infra import internal_documents, shared_documents
from morv.ui.whatsapp_labels import KINDS as WHATSAPP_LABELS


ENTITIES = {
    "internal": "مستلم داخلي",
    "purchase_request": "طلب شراء",
    "sale": "فاتورة بيع", "sale_return": "مرتجع بيع", "purchase_invoice": "فاتورة شراء",
    "purchase_return": "مرتجع شراء", "journal_entry": "قيد محاسبي", "stock_issue": "صرف مخزون",
    "stock_lot": "دفعة مخزون", "stock_adjustment": "تسوية مخزون", "sale_quantity_correction": "تصحيح كمية بيع",
    "purchase_quantity_correction": "تصحيح كمية شراء", "expense_reclassification": "إعادة تصنيف مصروف", "item": "صنف",
    "customer": "عميل", "supplier": "مورد", "user": "مستخدم", "partner": "شريك",
    "treasury_movement": "حركة خزينة", "cash_closing": "إقفال صندوق", "safe_count": "جرد خزنة",
    "personal_creditor": "مسؤول مموّل", "personal_funding": "مستحقات مسؤول",
    "bank_reconciliation": "مطابقة بنك", "installment_contract": "عقد تقسيط",
    "installment_payment": "تحصيل قسط", "installment_payment_reversal": "عكس تحصيل قسط",
    "old_goods_sale_reversal": "عكس بيع قديم", "customer_receipt": "سند قبض عميل",
    "customer_deposit": "عربون عميل", "old_goods_sale": "بيع قديم", "interest_recognition": "إثبات فوائد التقسيط",
    "interest_recognition_reversal": "عكس فوائد التقسيط", "opening_balance": "رصيد افتتاحي",
    "profit_distribution": "توزيع أرباح", "profit_share_set": "نسب الأرباح",
    "inventory_writedown": "تخفيض قيمة مخزون", "defective_disposal": "حركة مخزون معيب",
    "settings": "إعدادات", "rfq_request": "طلب عروض أسعار", "supplier_quote": "عرض مورد",
    "rfq_award": "اعتماد عرض مورد", "whatsapp.contact": "محاولة تواصل واتساب",
}
PURPOSES = {
    **{kind: label for kind, (_, _, label) in internal_documents.KINDS.items()},
    "installment_contract": "عقد بيع بالتقسيط",
    "installment_original_schedule": "جدول الأقساط الأصلي",
    "installment_bundle": "العقد مع جدول الأقساط",
    "installment_schedule": "كشف حالة سداد الأقساط",
    "customer_deposit": "مستند عربون",
    "supplier_payment": "سند سداد مورد",
    **{kind: WHATSAPP_LABELS[kind] for kind in (*shared_documents.ACCOUNT_MODES, "purchase_invoice", *shared_documents.VOUCHER_KINDS)},
    "purchase_request": "طلب شراء",
    "sale": "فاتورة بيع", "customer_statement": "كشف حساب عميل", "supplier_statement": "كشف حساب مورد",
    "installment_reminder": "تذكير بقسط", "customer_receipt": "سند قبض عميل",
    "installment_receipt": "إيصال قسط", "sale_return": "مرتجع بيع",
    "purchase_return": "مرتجع شراء", "supplier_rfq": "طلب عروض أسعار",
    "supplier_offer": "تأكيد عرض المورد", "supplier_award": "بيان اعتماد مورد",
}
EXTRA_ACTIONS = {
    "shop.logo": "تغيير شعار المحل", "ui.preference": "تغيير مظهر البرنامج",
    "internal.recipient.change": "تغيير اعتماد المستلم الداخلي",
    "internal.recipient.restore": "إلغاء اعتماد المستلم الداخلي بعد الاستعادة",
    "purchase.request.save": "حفظ طلب شراء",
    "item.min_qty": "اعتماد حد الطلب",
    "item.reorder_settings": "تعديل أيام التوريد والأمان للصنف",
    "settings.reorder": "تعديل أيام التوريد والأمان العامة",
    "journal.post": "ترحيل قيد محاسبي", "stock.issue": "صرف مخزون", "lot.prices": "تعديل أسعار دفعة", "lot.dot_correct": "تصحيح DOT دفعة",
    "deposit.reversal": "عكس حركة عربون", "tax.settings.change": "تغيير إعدادات الضريبة",
    "sales.settings.change": "تغيير طرق الدفع وفئات الأسعار",
    "installment.clauses.save": "تغيير شروط عقود التقسيط",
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

# Audit writers added after the initial display catalogue.
ENTITIES.update({
    "item_field": "حقل بطاقة الصنف", "period_lock": "إقفال فترة", "defective_stock": "مخزون معيب",
    "supplier_quote_lot": "دفعة عرض مورد", "whatsapp_consents": "موافقات واتساب", "sale_quote": "عرض سعر",
    "email.delivery": "محاولة إرسال بريد إلكتروني", "email.attempt": "نتيجة إرسال البريد",
})
PURPOSES["sale_quote"] = "عرض سعر للعميل"
EXTRA_ACTIONS.update({
    "inventory.defective.backfill": "استكمال تسجيل المخزون المعيب",
    "rfq.offer.independent": "تسجيل عرض مستقل", "rfq.availability": "تأكيد الكمية المتاحة لدى المورد",
    "whatsapp.consent.restore": "إبطال موافقات واتساب بعد الاستعادة",
    "sale.quote.save": "حفظ عرض سعر", "sale.quote.sent": "تسجيل إرسال العرض",
    "sale.quote.accepted": "قبول العرض", "sale.quote.rejected": "رفض العرض",
    "sale.quote.cancelled": "إلغاء العرض", "whatsapp.contact.sale_quote": "محاولة تواصل واتساب: عرض سعر للعميل",
    "sale.quote.archive": "أرشفة عرض السعر", "sale.quote.trash": "نقل عرض السعر إلى المحذوفات",
    "sale.quote.restore": "استعادة عرض السعر",
    "email.send.begin": "محاولة إرسال بريد إلكتروني", "email.send.result": "نتيجة إرسال البريد الإلكتروني",
    "email.credential.save": "حفظ اعتماد البريد على الجهاز",
    "email.credential.remove": "إبطال اعتماد البريد على الجهاز",
    "email.credential.restore": "إبطال اعتماد البريد بعد الاستعادة",
})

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



_JSON_FIELDS = {
    "rfq.open": ("revision", "reason"), "rfq.cancelled": ("revision", "reason"),
    "rfq.quote.save": ("previous", "reason"),
    "rfq.award": ("request", "method", "economic", "shortfalls"),
    "rfq.award.cancel": ("lines", "reason"),
    "rfq.purchase": ("invoice", "quote", "lines"),
    "rfq.availability": ("mode", "quantity", "reason"),
    "sale.quote.save": ("revision", "reason"),
    **{f"sale.quote.{state}": ("revision_id", "reason") for state in ("sent", "accepted", "rejected", "cancelled")},
    **{f"sale.quote.{action}": ("revision_id", "reason", "storage_event_id")
       for action in ("archive", "trash", "restore")},
}
_CONTACT_FIELDS = ("document_id", "reference", "row_no", "phone_suffix")
_AWARD_METHODS = {"best_complete": "أفضل عرض كامل", "suggestion": "الاختيار المقترح", "manual": "اختيار يدوي"}
_AVAILABILITY_MODES = {"balance": "تأكيد الرصيد المتاح", "add": "إضافة كمية متاحة"}


def _email_detail(action, detail):
    from morv.infra.email_documents import KINDS

    try:
        data = json.loads(detail)
        if not isinstance(data, dict) or data.get("kind") not in KINDS:
            return None
        reference, domain = data.get("reference"), data.get("domain")
        if not isinstance(reference, str) or not isinstance(domain, str):
            return None
        parts = [KINDS[data["kind"]][2], f"المرجع: {ltr(reference)}", f"نطاق البريد: {ltr(domain)}"]
        if action == "email.send.begin":
            if set(data) != {"kind", "reference", "party_kind", "party_id", "domain",
                             "process", "pdf_sha256", "message_id"} or type(data["party_id"]) is not int:
                return None
            parts.append(f"رقم الطرف: {ltr(str(data['party_id']))}")
        else:
            if set(data) != {"kind", "reference", "domain", "status"}:
                return None
            status = {"accepted": "قبله خادم البريد", "rejected": "رفضه الخادم",
                      "not_sent": "لم يُرسل", "unknown": "النتيجة غير مؤكدة"}.get(data["status"])
            if status is None:
                return None
            parts.append(status)
        return " · ".join(parts)
    except (ValueError, TypeError, KeyError):
        return None


def _json_detail(action, detail):
    if action in ("email.send.begin", "email.send.result"):
        return _email_detail(action, detail)
    fields = _JSON_FIELDS.get(action)
    contact = action.startswith("whatsapp.contact.") and action.removeprefix("whatsapp.contact.") in PURPOSES
    if contact:
        fields = _CONTACT_FIELDS
    if fields is None:
        return None
    try:
        data = json.loads(detail)
        if not isinstance(data, dict) or set(data) != set(fields):
            return None

        def number(key):
            value = data[key]
            if type(value) is not int:
                raise ValueError(key)
            return value

        def string(key):
            value = data[key]
            if not isinstance(value, str):
                raise ValueError(key)
            return value

        def ref(key):
            return ltr(number(key))

        if contact:
            suffix = string("phone_suffix")
            if not re.fullmatch(r"[0-9]{4}", suffix):
                return None
            parts = [f"المرجع: {ltr(string('reference'))}", f"رقم المستند الداخلي: {ref('document_id')}"]
            if data["row_no"] is not None:
                parts.append(f"رقم القسط: {ref('row_no')}")
            parts.append(f"آخر أربعة أرقام من الهاتف: {ltr(suffix)}")
        elif action in ("rfq.open", "rfq.cancelled", "sale.quote.save"):
            revision = number("revision")
            parts = ["الإصدار الأول" if revision == 1 else f"الإصدار: {ltr(revision)}"]
        elif action == "rfq.quote.save":
            parts = (["تسجيل عرض جديد"] if data["previous"] is None
                     else [f"تحديث العرض · مرجع الإصدار السابق: {ref('previous')}"])
        elif action == "rfq.award":
            method = _AWARD_METHODS.get(string("method"))
            if method is None:
                return None
            parts = [f"رقم الطلب الداخلي: {ref('request')}", method,
                     f"التكلفة الاقتصادية: {_money(number('economic'))}",
                     f"بنود العجز: {ref('shortfalls')}"]
        elif action == "rfq.award.cancel":
            parts = [f"عدد البنود: {ref('lines')}"]
        elif action == "rfq.purchase":
            parts = [f"رقم فاتورة الشراء الداخلي: {ref('invoice')}", f"رقم العرض الداخلي: {ref('quote')}",
                     f"عدد بنود الاستلام: {ref('lines')}"]
        elif action == "rfq.availability":
            mode = _AVAILABILITY_MODES.get(string("mode"))
            if mode is None:
                return None
            parts = [mode, f"الكمية: {ref('quantity')}"]
        else:
            parts = [f"مرجع الإصدار: {ref('revision_id')}"]
        if "storage_event_id" in fields:
            parts.append(f"مرجع عملية النقل: {ref('storage_event_id')}")
        if "reason" in fields and string("reason"):
            parts.append(f"السبب: {string('reason')}")
        return " · ".join(parts)
    except (ValueError, TypeError):
        return None


_TAX_SETTINGS = {
    "tax.enabled": "ضريبة القيمة المضافة", "tax.rate": "نسبة الضريبة",
    "tax.installment.enabled": "ضريبة فوائد التقسيط",
    "tax.installment.reference_rate": "سعر الائتمان والخصم",
    "tax.installment.reference_date": "تاريخ سريان سعر الخصم",
    "tax.installment.base": "أساس حساب الحد المعفى",
}
_TAX_TREATMENTS = {"standard": "خاضع للضريبة", "exempt": "معفى من الضريبة", "zero": "خاضع بنسبة صفر"}
_FIELD_CHANGES = {"show=?": "تعديل الإظهار", "required=?": "تعديل الإلزام", "print=?": "تعديل الطباعة",
                  "filter=?": "تعديل التصفية", "show=1": "إظهار الحقل", "required=0": "الحقل غير إلزامي"}


def _percent(value):
    return ltr(fmt_percent(int(value)) + "%")


def _tax_value(key, value):
    if value == "-":
        return "غير محدد"
    if key.endswith(".enabled"):
        return {"0": "غير مفعّلة", "1": "مفعّلة"}.get(value)
    if key in ("tax.rate", "tax.installment.reference_rate"):
        return _percent(value) if _AMOUNT.fullmatch(value) else None
    if key == "tax.installment.reference_date":
        return ltr(value) if re.fullmatch(r"\d{4}-\d{2}-\d{2}", value) else None
    return {"before_tax": "قبل الضريبة", "after_tax": "بعد الضريبة"}.get(value)


def _tax_settings_detail(detail):
    parts = detail.split(" | ")
    if not parts[0].startswith("السبب: "):
        return None
    confirmed = parts[-1] == "تأكيد صريح"
    if confirmed:
        parts.pop()
    changes = []
    while len(parts) > 1:
        key, sep, values = parts[-1].partition(": ")
        if not sep or key not in _TAX_SETTINGS:
            break
        old, sep, new = values.partition(" ← ")
        before, after = _tax_value(key, old), _tax_value(key, new)
        if not sep or before is None or after is None:
            return None
        changes.append(f"{_TAX_SETTINGS[key]}: من {before} إلى {after}")
        parts.pop()
    if not changes:
        return None
    return " · ".join([" | ".join(parts), *reversed(changes), *(["تأكيد صريح"] if confirmed else [])])


def _item_tax(value):
    treatment, sep, rate = value.partition("/")
    if not sep or treatment not in _TAX_TREATMENTS:
        return None
    if rate == "None":
        return f"{_TAX_TREATMENTS[treatment]} (دون نسبة مخصصة)"
    return f"{_TAX_TREATMENTS[treatment]} ({_percent(rate)})" if _AMOUNT.fullmatch(rate) else None


def _item_detail(action, parts):
    rendered = list(parts)
    for i, part in enumerate(parts[1:], 1):
        if action == "item.update":
            match = re.fullmatch(r"الأسعار (\d+)/(\d+)/(\d+) → (\d+)/(\d+)/(\d+)", part)
            if match:
                rendered[i] = " · ".join(
                    f"{label}: من {_money(old)} إلى {_money(new)}"
                    for label, old, new in zip(("قطاعي", "جملة", "سوبر"), match.groups()[:3], match.groups()[3:],
                                               strict=True))
                continue
        if part.startswith("ضريبة المخرجات: ") and (action == "item.update" or i >= 2):
            values = part.removeprefix("ضريبة المخرجات: ").split(" → ")
            labels = [_item_tax(value) for value in values]
            if len(labels) in (1, 2) and all(label is not None for label in labels):
                rendered[i] = "ضريبة المخرجات: " + ("من " + " إلى ".join(labels) if len(labels) == 2 else labels[0])
    return " · ".join(rendered)


_PREFERENCES = {
    "ui.theme": ("المظهر", {"light": "فاتح", "dark": "داكن"}),
    "ui.font_family": ("نوع الخط", {}), "ui.font_size": ("حجم الخط", {}),
    "ui.sidebar_collapsed": ("الشريط الجانبي", {"1": "مطوي", "0": "مفتوح"}),
}


def _additional_detail(action, detail, parts):
    if action == "tax.settings.change":
        return _tax_settings_detail(detail)
    if action == "sales.settings.change":
        from morv.ui.sales_presentation import POS_PAYMENT_LABELS, TIER_LABELS
        try:
            values = json.loads(detail)
            return " · ".join(f"{label}: من {'، '.join(labels[k] for k in values['before'][key])} "
                              f"إلى {'، '.join(labels[k] for k in values['after'][key])}"
                              for key, label, labels in (("payment_methods", "طرق الدفع", POS_PAYMENT_LABELS),
                                                         ("price_tiers", "فئات الأسعار", TIER_LABELS)))
        except (ValueError, TypeError, KeyError):
            return detail
    if action == "items.fields":
        changes = detail.split(", ")
        if all(change in _FIELD_CHANGES for change in changes):
            return " · ".join(_FIELD_CHANGES[change] for change in changes)
    if action in ("item.create", "item.update"):
        return _item_detail(action, parts)
    if action in ("customer.create", "customer.update", "supplier.update"):
        match = re.fullmatch(r"(حد الآجل|حد الائتمان) (\d+) → (\d+)", parts[-1])
        if len(parts) > 1 and match:
            return " · ".join([*parts[:-1], f"{match[1]}: من {_money(match[2])} إلى {_money(match[3])}"])
    if action == "ui.preference":
        match = re.fullmatch(r"(ui\.[a-z_]+) (.+) → (.+)", detail)
        if match and match[1] in _PREFERENCES:
            label, words = _PREFERENCES[match[1]]
            old, new = (words.get(v, "غير محدد" if v == "-" else v) for v in match.group(2, 3))
            return f"{label}: من {old} إلى {new}"
    if action == "profit.reserve" and _AMOUNT.fullmatch(detail):
        return f"نسبة الاحتياطي: {_percent(detail)}"
    if action == "inventory.defective.backfill" and len(parts) == 2 and all(_AMOUNT.fullmatch(v) for v in parts):
        return f"عدد البنود: {ltr(parts[0])} · القيمة الدفترية: {_money(parts[1])}"
    if action == "whatsapp.consent.restore":
        match = re.fullmatch(r"count=(\d+)", detail)
        if match:
            return f"عدد الموافقات التي أُبطلت: {ltr(match[1])}"
    if action in ("installment.interest_recognise", "installment.interest_reverse") and len(parts) >= 3:
        if _DOCUMENT.fullmatch(parts[0]) and re.fullmatch(r"\d{4}-\d{2}", parts[1]) and _AMOUNT.fullmatch(parts[2]):
            return " · ".join([ltr(parts[0]), f"الفترة: {ltr(parts[1])}", f"الفوائد: {_money(parts[2])}", *parts[3:]])
    if action == "partner.add" and len(parts) == 3 and all(_AMOUNT.fullmatch(v) for v in parts[1:]):
        return f"{parts[0]} · حساب رأس المال: {ltr(parts[1])} · الحساب الجاري: {ltr(parts[2])}"
    return _json_detail(action, detail)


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
    if action in ("cash.close", "safe.count", "bank.reconcile") and len(parts) in (2, 3):
        if _DOCUMENT.fullmatch(parts[0]) and parts[1].startswith("فرق ") and _AMOUNT.fullmatch(parts[1][4:]):
            shown = f"{ltr(parts[0])} · الفرق: {_money(parts[1][4:])}"
            if len(parts) == 2:
                return shown
            belated = re.fullmatch(r"إقفال متأخر لتاريخ (\d{4}-\d{2}-\d{2})", parts[2])
            if action == "cash.close" and belated:
                return f"{shown} · إقفال متأخر لتاريخ {ltr(belated[1])}"
    if action == "stock.adjust" and len(parts) == 3 and _DOCUMENT.fullmatch(parts[0]):
        if parts[1].startswith("زيادة ") and parts[2].startswith("عجز "):
            gain, loss = parts[1][6:], parts[2][4:]
            if _AMOUNT.fullmatch(gain) and _AMOUNT.fullmatch(loss):
                return f"{ltr(parts[0])} · زيادة: {_money(gain)} · عجز: {_money(loss)}"
    if action == "user.permission":
        permission, sep, allowed = parts[0].partition("=")
        if sep and permission in PERMISSIONS and allowed in ("0", "1") and len(parts) <= 2:
            shown = f"{PERMISSIONS[permission]}: {'سماح' if allowed == '1' else 'منع'}"
            cap = re.fullmatch(r"الحد (\d+) → (\d+)", parts[1]) if len(parts) == 2 else None
            if cap:
                unit = (lambda v: f"{ltr(v)}٪") if permission == "sales.discount" else _money
                return f"{shown} · الحد: من {unit(cap[1])} إلى {unit(cap[2])}"
            if len(parts) == 1:
                return shown
    if action in ("whatsapp.consent.grant", "whatsapp.consent.revoke") and len(parts) == 2:
        if parts[0] in PURPOSES and parts[1].startswith("consent "):
            return f"{PURPOSES[parts[0]]} · مرجع الموافقة {ltr(parts[1][8:])}"
    if action == "shop.save":
        return {"identity": "بيانات المحل", "printing": "إعدادات الطباعة"}.get(detail, detail)
    if action == "whatsapp.settings.save" and detail == "configuration":
        return "إعدادات واتساب والرسائل"
    translated = _additional_detail(action, detail, parts)
    return detail if translated is None else translated
