"""Single source of truth for item kinds: stock behaviour, labels and ledger accounts."""
from dataclasses import dataclass


@dataclass(frozen=True)
class Kind:
    key: str
    label: str
    plural: str
    revenue: str
    cogs: str | None    # None for a kind that carries no stock cost
    needs_dot: bool = False


ALL = (
    Kind("tire", "إطار", "إطارات", "4110", "5110", needs_dot=True),
    Kind("battery", "بطارية", "بطاريات", "4120", "5120"),
    Kind("accessory", "إكسسوار", "إكسسوارات", "4160", "5170"),
    Kind("service", "خدمة", "خدمات", "4130", None),
)
BY_KEY = {k.key: k for k in ALL}
KEYS = tuple(k.key for k in ALL)
STOCKED = tuple(k.key for k in ALL if k.cogs)
LABELS = {k.key: k.label for k in ALL}
PLURALS = {k.key: k.plural for k in ALL}
REVENUE_ACCOUNT = {k.key: k.revenue for k in ALL}
COGS_ACCOUNTS = {k.key: k.cogs for k in ALL if k.cogs}
COGS_CODES = tuple(COGS_ACCOUNTS.values())


def sql_in(keys: tuple[str, ...] = STOCKED) -> str:
    """SQL list literal for kind keys; built only from the fixed constants above."""
    return "(" + ",".join(f"'{k}'" for k in keys) + ")"
