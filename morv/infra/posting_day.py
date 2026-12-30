"""The ledger day of a correcting entry: one rule for every document that re-dates a posted figure."""
from datetime import date

from morv.infra import ledger


def resolve(con, requested: str | None, *floors: str, today: str, error: type[Exception] = ValueError) -> str:
    """Today unless a manager picks an earlier day inside an open period; the clock is never changed.

    The day cannot be future, cannot precede any floor (the documents it corrects), and must lie after the
    last locked day, so a cost is never moved into a closed period or silently into another one.
    """
    day = (requested or "").strip() or today
    try:
        canonical = date.fromisoformat(day).isoformat() == day
    except ValueError:
        canonical = False
    if not canonical:
        raise error("تاريخ الترحيل غير صالح")
    if day > today:
        raise error("تاريخ الترحيل لا يكون في المستقبل")
    if floors and day < max(floors):
        raise error("تاريخ الترحيل لا يسبق تاريخ المستند الأصلي (الفاتورة أو التسوية أو المصروف أو التصحيح)")
    locked = ledger.locked_through(con)
    if locked and day <= locked:
        raise error("تاريخ الترحيل داخل فترة مقفلة؛ اختر يومًا في فترة مفتوحة")
    return day


def period_differs(day: str, *documents: str) -> bool:
    """True when the entry lands in another month than any document it corrects."""
    return any(day[:7] != d[:7] for d in documents)


def require_period_choice(requested: str | None, day: str, documents: tuple[str, ...], confirmed: bool,
                          error: type[Exception] = ValueError) -> None:
    """A posting day in another period than the original document is chosen and confirmed, never assumed."""
    if not period_differs(day, *documents):
        return
    if not (requested or "").strip():
        raise error("القيد يقع في فترة مختلفة عن المستند الأصلي؛ اختر تاريخ الترحيل صراحةً")
    if confirmed is not True:
        raise error("أكّد أثر القيد المحاسبي: يقع القيد في فترة مختلفة عن المستند الأصلي، فيتغيّر توزيع الحسابات بين الفترتين")
