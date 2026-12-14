"""Shared Arabic labels for the supported WhatsApp message purposes."""
from morv.infra import shared_documents

KINDS = {
    "internal_document": "المستندات الداخلية",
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
    "installment_contract": "عقد بيع بالتقسيط",
    "installment_original_schedule": "جدول الأقساط الأصلي",
    "installment_bundle": "العقد مع جدول الأقساط",
    "installment_schedule": "كشف حالة سداد الأقساط",
    "customer_deposit": "مستند عربون",
    "supplier_payment": "سند سداد مورد",
    **{kind: shared_documents.KINDS[kind][2] for kind in (*shared_documents.ACCOUNT_MODES, "purchase_invoice", *shared_documents.VOUCHER_KINDS)},
}
