"""Cash flow classification of one cash-moving entry by its document, kind and counter accounts."""
OPERATING, INVESTING, FINANCING = "operating", "investing", "financing"
ADJUSTMENT, INTERNAL = "adjustment", "internal"
CASH_ACCOUNTS = ("1110", "1130", "1210", "1220", "1230")      # 1120 (custody) is deliberately outside
CUSTODY = "1120"

CATEGORIES = {
    "sales": (OPERATING, "المبيعات (نقدًا وبطاقة ومحفظة)"),
    "collections": (OPERATING, "تحصيل ذمم العملاء"),
    "installment_down": (OPERATING, "مقدم عقود التقسيط"),
    "installment_collections": (OPERATING, "تحصيل أقساط التقسيط"),
    "deposits": (OPERATING, "عربون العملاء (مقبوض ومردود)"),
    "sale_returns": (OPERATING, "مردودات المبيعات المدفوعة"),
    "purchases": (OPERATING, "المشتريات المدفوعة"),
    "supplier_payments": (OPERATING, "سداد الموردين"),
    "purchase_returns": (OPERATING, "مرتجعات الشراء"),
    "expenses": (OPERATING, "المصروفات التشغيلية"),
    "vat_paid": (OPERATING, "ضريبة مسددة لمصلحة الضرائب"),
    "till_differences": (OPERATING, "فروق إقفال الصندوق وجرد الخزنة"),
    "partner_capital": (FINANCING, "رأس المال المدفوع من الشركاء"),
    "partner_deposits": (FINANCING, "تمويل من الشركاء"),
    "partner_withdrawals": (FINANCING, "مسحوبات الشركاء"),
    "personal_funding": (FINANCING, "تمويل المسؤولين وسداد مستحقاتهم"),
}
_SOURCE_KEY = {"sale": "sales", "old_goods_sale": "sales", "old_goods_sale_reversal": "sales",
               "installment_payment_reversal": "installment_collections", "sale_return": "sale_returns", "purchase_invoice": "purchases",
               "purchase_return": "purchase_returns", "customer_receipt": "collections",
               "installment_contract": "installment_down", "installment_payment": "installment_collections",
               "customer_deposit": "deposits", "cash_closing": "till_differences", "safe_count": "till_differences",
               "personal_funding": "personal_funding"}
_MOVEMENT_KEY = {"expense": "expenses", "supplier_payment": "supplier_payments", "vat_payment": "vat_paid",
                 "partner_withdrawal": "partner_withdrawals", "partner_deposit": "partner_deposits",
                 "partner_capital": "partner_capital"}
# Counter accounts a category may legitimately touch; anything else is ambiguous and shown, not guessed.
_ALLOWED = {
    "sales": ("13", "14", "1520", "2340", "2350", "2410", "41", "42", "5"),
    "sale_returns": ("13", "14", "1520", "2340", "2350", "2410", "41", "42", "5"),
    "purchases": ("14", "1510", "1520", "2110"), "purchase_returns": ("14", "1520", "2110", "2350"),
    "collections": ("13",), "installment_down": ("13", "2350", "2410", "41"),
    "installment_collections": ("13", "2350", "2410", "41"), "deposits": ("2340",),
    "expenses": ("5", "2310", "1510"), "supplier_payments": ("2110",), "vat_paid": ("2350",),
    "till_differences": ("5", "23"), "partner_capital": ("31",), "partner_deposits": ("33",),
    "partner_withdrawals": ("33",), "personal_funding": ("2360",),
}


def classify(source: str, kind: str | None, others: frozenset[str], both_sides: bool) -> str | None:
    """A category key, ADJUSTMENT or INTERNAL; None when the entry cannot be classified with confidence."""
    if source == "opening_balance":
        return ADJUSTMENT
    if not others:
        return INTERNAL if both_sides else None
    key = _MOVEMENT_KEY.get(kind or "") if source == "treasury_movement" else _SOURCE_KEY.get(source)
    if key is None or both_sides:
        return None
    return key if all(a.startswith(_ALLOWED[key]) for a in others) else None
