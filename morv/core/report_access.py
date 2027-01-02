"""Which reports need cost visibility and which columns hide without it, as pure data rules."""
from morv.core import item_kinds

COST_PERMISSION = "items.cost_view"
VIEW_PERMISSION = "reports.view"
# These reports cannot be shown without exposing cost or book value, so they are refused whole.
DENIED_WITHOUT_COST = frozenset({
    "income", "balance_sheet", "cash_flow", "partner_distributions", "trial", "journal", "ledger", "partner", "stock_valuation", "purchases", "item_card",
    "inventory_turnover", "count_variances", "tradein_profitability",
})
# Reports that also need a second permission on top of reports.view, checked live like the cost one.
EXTRA_PERMISSION = {"bank_reconciliations": "treasury.view"}
# Margin and profit let a reader derive cost from sales, so they hide together with the cost column.
HIDDEN_WITHOUT_COST = {
    "sales_profit": ("التكلفة", "الربح", "الهامش", "الربح السابق", "فرق الربح", "تغير الربح"),
    "slow_moving": ("القيمة الدفترية",),
    # Units beside a settlement would give a unit price, so quantities hide with the book value and the gap.
    "purchase_returns": ("الكمية", "قيمة المخزون", "فرق التسوية"),
    "supplier_performance": ("كمية مرتجعة", "منها لفواتير قبل الفترة"),
}
# New reports must be classified explicitly rather than silently exposing their values.
SAFE_WITHOUT_COST = frozenset({
    "daily_sales", "top_items", "returns", "aging", "credit_aging", "supplier_aging",
    "suppliers", "collections", "expenses", "cash_count_history", "suspended", "vat", "vat_differences",
    "deposit_balances", "bank_reconciliations", "reorder_level", "dot_ages",
    "installment_expected", "installment_efficiency", "installment_late", "installment_interest",
})
# A subtitle part naming any of these would describe or total the hidden figures.
_COST_WORDS = ("التكلفة", "تكلفة", "القيمة", "الربح", "الهامش", "1410", *item_kinds.COGS_CODES)


def hidden_columns(key: str) -> tuple[str, ...]:
    return HIDDEN_WITHOUT_COST.get(key, ())


def requires_cost(key: str) -> bool:
    return key not in SAFE_WITHOUT_COST and key not in HIDDEN_WITHOUT_COST


def leaks(key: str, headers, can_cost: bool) -> bool:
    """True when a table built for this report would show cost to a reader without the cost permission."""
    if can_cost:
        return False
    return requires_cost(key) or any(h in headers for h in hidden_columns(key))


def clean_subtitle(subtitle: str) -> str:
    return " · ".join(p for p in subtitle.split(" · ") if not any(w in p for w in _COST_WORDS))
