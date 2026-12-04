"""Which reports need cost visibility and which columns hide without it, as pure data rules."""

COST_PERMISSION = "items.cost_view"
VIEW_PERMISSION = "reports.view"
# These reports cannot be shown without exposing cost or book value, so they are refused whole.
DENIED_WITHOUT_COST = frozenset({"stock_valuation", "purchases", "item_card"})
# Margin and profit let a reader derive cost from sales, so they hide together with the cost column.
HIDDEN_WITHOUT_COST = {
    "sales_profit": ("التكلفة", "الربح", "الهامش"),
    "slow_moving": ("القيمة الدفترية",),
}
# A subtitle part naming any of these would describe or total the hidden figures.
_COST_WORDS = ("التكلفة", "تكلفة", "القيمة", "الربح", "الهامش", "1410", "5110", "5120")


def hidden_columns(key: str) -> tuple[str, ...]:
    return HIDDEN_WITHOUT_COST.get(key, ())


def leaks(key: str, headers, can_cost: bool) -> bool:
    """True when a table built for this report would show cost to a reader without the cost permission."""
    if can_cost:
        return False
    return key in DENIED_WITHOUT_COST or any(h in headers for h in hidden_columns(key))


def clean_subtitle(subtitle: str) -> str:
    return " · ".join(p for p in subtitle.split(" · ") if not any(w in p for w in _COST_WORDS))
