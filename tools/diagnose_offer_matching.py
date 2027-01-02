"""Read-only check of how a pasted supplier offer matches the items of a database copy.

Usage: python tools/diagnose_offer_matching.py DATABASE.db OFFER.txt

The database is opened read-only. For every parsed item line it prints the cards that carry the same marking
and, for each one, either that it matches or the first fact that excludes it.
"""
import sqlite3
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from morv.core import offer_text  # noqa: E402
from morv.infra.db.connection import FORBIDDEN_NAMES  # noqa: E402
from morv.infra import items  # noqa: E402


def explain(con, text: str) -> list[str]:
    """One report line per parsed item line and per card with the same marking."""
    out = []
    brands = {kind: items.brand_choices(con, kind, active_only=True) for kind in ("tire", "battery")}
    for line in offer_text.parse_offer_text(text, brands=brands, identities=items.identities(con)):
        if line.status != "item":
            continue
        out.append(f"[{line.line_no}] {line.source}  ->  brand={line.brand} size={line.size or line.ah} "
                   f"origin={line.origin} code={line.code} barcode={line.barcode} issues={list(line.issues)}")
        catalog = []
        if line.kind and (line.size or line.ah is not None):
            catalog = items.with_marking(con, line.kind, size=line.size, ah=line.ah)
        known = {card.id for card in catalog}
        catalog += [card for card in items.with_identity(con, line.code, line.barcode) if card.id not in known]
        strict = set(offer_text.match_candidates(line, catalog))
        near = {n.item_id: n for n in offer_text.near_matches(line, catalog)}
        if not catalog:
            out.append("    no active card with this marking")
        for card in catalog:
            identity = offer_text._has_identity(line, card)
            if card.id in strict:
                verdict = "MATCH"
            elif card.id in near:
                verdict = "NEAR: " + near[card.id].text(line.origin or "")
            else:
                verdict = "EXCLUDED: " + (offer_text.spec_mismatch(line, card, identity=identity)
                                          or "manufacturing country")
            out.append(f"    #{card.id} {card.code} {card.name} brand={card.brand} origin="
                       f"{card.attrs.get('origin') or '-'} model={card.model or '-'}  =>  {verdict}")
    return out


def main(argv) -> int:
    if len(argv) != 3:
        print(__doc__)
        return 2
    database = Path(argv[1]).resolve()
    if database.name.lower() in FORBIDDEN_NAMES:
        print("رفض فتح قاعدة البرنامج القديم")
        return 2
    con = sqlite3.connect(f"{database.as_uri()}?mode=ro", uri=True)
    con.row_factory = sqlite3.Row
    print("\n".join(explain(con, Path(argv[2]).read_text(encoding="utf-8"))))
    return 0


if __name__ == "__main__":
    raise SystemExit(main(sys.argv))
