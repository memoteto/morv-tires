"""Shared sales presentation labels and default tier price selection."""

TIER_LABELS = {"retail": "قطاعي (تجزئة)", "wholesale": "جملة", "super": "جملة الجملة"}
TIER_SHORT = {"retail": "قطاعي", "wholesale": "جملة", "super": "جملة الجملة"}
PAYMENT_LABELS = {"cash": "نقدي", "card": "بطاقة", "transfer": "تحويل / محفظة", "wallet": "محفظة",
                  "credit": "آجل", "installment": "تقسيط"}
POS_PAYMENT_LABELS = {**PAYMENT_LABELS, "card": "بطاقة / ماكينة POS"}
PRINT_PAYMENT_LABELS = {**PAYMENT_LABELS, "deposit": "من العربون"}


def tier_price(tier, retail, wholesale, super_price):
    return dict(zip(TIER_LABELS, (retail, wholesale, super_price), strict=True))[tier] or retail
