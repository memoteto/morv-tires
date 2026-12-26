"""Tyre DOT code (four digits, week and year): parsing and ordering."""
import re
from datetime import date, timedelta

from morv.core.money import to_latin

_DOT = re.compile(r"^([0-9]{2})([0-9]{2})$")


class DotError(ValueError):
    """Invalid DOT code."""


def _week_start(week: int, year: int) -> date:
    """Week 1 starts on the first Sunday of the year; this is the convention the DOT check already uses."""
    jan_first = date(year, 1, 1)
    first_sunday = jan_first + timedelta(days=(6 - jan_first.weekday()) % 7)
    return first_sunday + timedelta(weeks=week - 1)


def _normalized_code(text):
    return to_latin(str(text or "")).strip().replace(" ", "")


def age_weeks(dot: str, on: date) -> int | None:
    """Whole weeks from the DOT week start to a date; None if the week is invalid or later."""
    m = _DOT.match(_normalized_code(dot))
    if not m or not 1 <= int(m.group(1)) <= 53:
        return None
    start = _week_start(int(m.group(1)), 2000 + int(m.group(2)))
    if start.year != 2000 + int(m.group(2)) or start > on:
        return None
    return (on - start).days // 7


def format_age(weeks: int | None) -> str:
    return "" if weeks is None else f"{weeks // 52} سنة و{weeks % 52} أسبوع"


def parse_dot(text) -> str:
    s = _normalized_code(text)
    m = _DOT.match(s)
    if not m or not 1 <= int(m.group(1)) <= 53:
        raise DotError(f"رمز DOT غير صالح (المطلوب أسبوع وسنة مثل 2324): {text!r}")
    week = int(m.group(1))
    year = 2000 + int(m.group(2))
    week_start = _week_start(week, year)
    if week_start.year != year:
        raise DotError(f"أسبوع DOT {week:02d} غير موجود في سنة {year}")
    if week_start > date.today():
        raise DotError(f"تاريخ تصنيع DOT في المستقبل: {s}")
    return s


def mfg_key(dot: str) -> int:
    d = parse_dot(dot)
    return int(d[2:]) * 100 + int(d[:2])
