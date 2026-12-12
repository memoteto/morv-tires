"""Shared Arabic labels for the supported WhatsApp message purposes."""
from morv.core.whatsapp_policy import INSTALLMENT_DOCUMENT_LABELS, SUPPLIER_DOCUMENT_LABELS

KINDS = {
    "sale": "فاتورة بيع",
    "sale_quote": "عرض سعر للعميل",
    "customer_statement": "كشف حساب عميل",
    "supplier_statement": "كشف حساب مورد",
    "supplier_rfq": "طلب عرض سعر لمورد",
    "supplier_offer": "تأكيد عرض المورد",
    "supplier_award": "بيان اعتماد مورد",
    "installment_reminder": "تذكير بقسط",
    "customer_receipt": "سند قبض عميل",
    "installment_receipt": "إيصال تحصيل قسط",
    "sale_return": "مرتجع بيع",
    "purchase_return": "مرتجع مشتريات",
    "purchase_request": "طلب شراء",
    **INSTALLMENT_DOCUMENT_LABELS,
    **SUPPLIER_DOCUMENT_LABELS,
}

