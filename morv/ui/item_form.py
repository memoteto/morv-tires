"""Layout plan and input examples for the item card: required fields first, extras folded away."""
from dataclasses import dataclass

IDENTITY = ("name", "code")
PRICES = ("price_retail", "price_wholesale", "price_super")
EVERYDAY = ("model", "barcode", "min_qty")
LEAD = ("size", "volt", "cat", "ah", "brand")

# Examples that fit each kind; price levels step down from retail so they read as one plausible set.
EXAMPLES = {
    "battery": {"brand": "Varta", "model": "Blue Dynamic", "price_retail": "4,200.00",
                "price_wholesale": "3,950.00", "price_super": "3,800.00"},
    "accessory": {"brand": "Bosch", "model": "", "price_retail": "350.00",
                  "price_wholesale": "320.00", "price_super": "300.00"},
    "service": {"price_retail": "150.00", "price_wholesale": "", "price_super": ""},
}


@dataclass(frozen=True)
class FormPlan:
    specs: tuple       # required fields other than identity and prices, in reading order
    identity: tuple
    prices: tuple      # retail plus any enabled price level, kept together
    everyday: tuple    # optional fields that stay visible
    folded: tuple      # optional extras shown on request


def plan(fields) -> FormPlan:
    """Split visible fields (objects with key and required) into the form regions, each key once."""
    by_key = {f.key: f for f in fields}
    keys = list(by_key)
    used: set = set()

    def take(candidates):
        picked = tuple(k for k in candidates if k in by_key and k not in used)
        used.update(picked)
        return picked

    identity, prices = take(IDENTITY), take(PRICES)
    required = [k for k in keys if by_key[k].required and k not in used]
    required.sort(key=lambda k: LEAD.index(k) if k in LEAD else len(LEAD))      # stable: config order otherwise
    specs = take(required)
    everyday = take(EVERYDAY)
    folded = take(sorted(keys, key=lambda k: (k == "notes", by_key[k].kind == "common")))      # notes last
    return FormPlan(specs, identity, prices, everyday, folded)


def example(kind: str, key: str, stored: str) -> str:
    """The input example shown for a field, adapted to the item kind."""
    return EXAMPLES.get(kind, {}).get(key, stored)
