"""SQL list literal for item kind keys, built only from the fixed central constants."""
from morv.core import item_kinds


def in_list(keys: tuple[str, ...] = item_kinds.STOCKED) -> str:
    return "(" + ",".join(f"'{k}'" for k in keys) + ")"
