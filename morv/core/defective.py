"""Pure rules for defective-stock segments: cumulative value split by unit, no database."""
from dataclasses import dataclass


@dataclass(frozen=True)
class Segment:
    layer_id: int
    lot_id: int | None
    qty: int
    hist: int
    base: int


def cumulative(total: int, units: int, n: int) -> int:
    """Value of the first n of `units` units; half-up, exact at n == units, so any split sums to total."""
    return (2 * total * n + units) // (2 * units)


def unit_values(total: int, units: int) -> list[int]:
    return [cumulative(total, units, i + 1) - cumulative(total, units, i) for i in range(units)]


def segments(layer_parts, lot_parts) -> list[Segment]:
    """Merge layer parts (layer, qty, cost, released) with lot parts (lot, qty, _) by unit order."""
    lots = [(lot, q) for lot, q, _ in lot_parts]
    out: list[Segment] = []
    li, left = 0, (lots[0][1] if lots else 0)
    for layer_id, q, cost, released in layer_parts:
        if not 0 <= released <= cost:
            raise ValueError("الهبوط المحرَّر خارج تكلفة الجزء")
        done = 0
        while done < q:
            if lots and left == 0:
                raise ValueError("كمية الدفعات أقل من كمية الطبقات")
            lot_id = lots[li][0] if lots else None
            take = min(q - done, left) if lots else q - done
            out.append(Segment(layer_id, lot_id, take,
                               cumulative(cost, q, done + take) - cumulative(cost, q, done),
                               cumulative(cost - released, q, done + take) - cumulative(cost - released, q, done)))
            done += take
            if lots:
                left -= take
                if left == 0 and li + 1 < len(lots):
                    li += 1
                    left = lots[li][1]
    if lots and (li != len(lots) - 1 or left != 0):
        raise ValueError("كمية الدفعات لا تساوي كمية الطبقات")
    return out
