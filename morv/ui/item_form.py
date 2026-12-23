"""Layout plan and input examples for the item card: required fields first, extras folded away."""
from dataclasses import dataclass

IDENTITY = ("name", "code", "barcode")
PRICES = ("price_retail", "price_wholesale", "price_super")
EVERYDAY = ("model", "min_qty")
GROUP = ("brand", "brand_country", "origin")      # the brand and its countries are read and filled together
LEAD = ("size", "volt", "cat", "ah", "brand")
# Optional fields most used per kind, shown only while they fit the main form's row budget.
POPULAR = {"tire": ("xl", "rf", "tl", "season"), "battery": ("term", "rc"),
           "accessory": ("war", "cond", "loc"), "service": ("dur", "per")}
# Narrow fields keep their natural width instead of the default column; others fall back to 150.
MINIMUM_WIDTH = {"name": 200, "code": 140, "barcode": 160, "li": 100, "si": 100, "volt": 110, "ah": 120,
                 "cca": 100, "min_qty": 110, "price_retail": 130, "price_wholesale": 130, "price_super": 130}
# Short values never stretch to the width of a text field.
MAXIMUM_WIDTH = {"li": 110, "si": 130, "volt": 130, "min_qty": 120}
# Rows of required fields that stay in view on the smallest supported screen, scroll bar included.
REQUIRED_ROWS = 5
SCROLLBAR_ALLOWANCE = 16
ROW_BUDGET = 6      # field rows of the main form; the fixed height comes from this, not from the kind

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
    popular: tuple     # most used optional fields of the kind; the dialog shows as many as fit
    folded: tuple      # optional extras shown on request
    group: tuple = ()  # the brand with its countries, one region; empty when fewer than two are shown


def plan(fields, kind: str = "") -> FormPlan:
    """Split visible fields (objects with key and required) into the form regions, each key once."""
    by_key = {f.key: f for f in fields}
    keys = list(by_key)
    used: set = set()

    def take(candidates):
        picked = tuple(k for k in candidates if k in by_key and k not in used)
        used.update(picked)
        return picked

    identity, prices = take(IDENTITY), take(PRICES)
    group = take(GROUP) if sum(k in by_key for k in GROUP) > 1 else ()
    required = [k for k in keys if by_key[k].required and k not in used]
    required.sort(key=lambda k: LEAD.index(k) if k in LEAD else len(LEAD))      # stable: config order otherwise
    specs = take(required)
    everyday = take(EVERYDAY)
    popular = take(POPULAR.get(kind, ()))
    folded = take(sorted(keys, key=lambda k: (k == "notes", by_key[k].kind == "common")))      # notes last
    return FormPlan(specs, identity, prices, everyday, popular, folded, group)


def example(kind: str, key: str, stored: str) -> str:
    """The input example shown for a field, adapted to the item kind."""
    return EXAMPLES.get(kind, {}).get(key, stored)
