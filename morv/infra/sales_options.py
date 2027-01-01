"""Persist available sales choices without changing financial rules or historical documents."""
import json
from dataclasses import asdict, dataclass

from morv.core.sales_rules import PAYMENT_ACCOUNT
from morv.infra import customers, settings, users
from morv.infra.db.connection import transaction

KEY = "sales.options"
PAYMENT_METHODS = tuple(PAYMENT_ACCOUNT)
PRICE_TIERS = tuple(customers.LEVELS)


class SalesOptionsError(ValueError):
    """Invalid sales option configuration."""


@dataclass(frozen=True)
class SalesOptions:
    payment_methods: tuple[str, ...] = PAYMENT_METHODS
    price_tiers: tuple[str, ...] = PRICE_TIERS

    @property
    def can_split(self):
        return sum(method != "installment" for method in self.payment_methods) >= 2

    def choose_tier(self, preferred):
        return preferred if preferred in self.price_tiers else self.price_tiers[0]


def _choices(values, allowed, label):
    if not isinstance(values, (list, tuple)) or not values:
        raise SalesOptionsError(f"فعّل خيارًا واحدًا على الأقل من {label}")
    if any(not isinstance(key, str) or key not in allowed for key in values):
        raise SalesOptionsError(f"خيار غير معروف في {label}")
    return tuple(key for key in allowed if key in values)


def _validated(payment_methods, price_tiers):
    return SalesOptions(_choices(payment_methods, PAYMENT_METHODS, "طرق الدفع"),
                        _choices(price_tiers, PRICE_TIERS, "فئات الأسعار"))


def load(con):
    raw = settings.get(con, KEY)
    if not raw:
        return SalesOptions()
    try:
        data = json.loads(raw)
        return _validated(data["payment_methods"], data["price_tiers"])
    except (TypeError, KeyError, ValueError):
        # A malformed preference cannot leave the sale editor with no usable options.
        return SalesOptions()


def save(con, by, *, payment_methods, price_tiers):
    with transaction(con):
        users.require(con, by, "settings.edit", SalesOptionsError)
        new = _validated(payment_methods, price_tiers)
        old = load(con)
        if new == old:
            return old
        settings.put(con, KEY, json.dumps(asdict(new), ensure_ascii=False, sort_keys=True))
        users.audit(con, by, "sales.settings.change", "settings",
                    detail=json.dumps({"before": asdict(old), "after": asdict(new)}, ensure_ascii=False))
    return new
