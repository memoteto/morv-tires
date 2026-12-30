"""The posting-day field of a correcting document: asked only when today is in another month."""
from PySide6.QtCore import QDate

from morv.ui.widgets import DateEdit


def needs_posting_day(floor: str) -> bool:
    """The posting day is asked only when today is in another month than the dates the entry ties together."""
    today = QDate.currentDate()
    return (today.year(), today.month()) != (int(floor[:4]), int(floor[5:7]))


def set_posting_range(edit: DateEdit, floor: str) -> None:
    edit.blockSignals(True)
    edit.setMinimumDate(QDate.fromString(floor, "yyyy-MM-dd"))
    edit.setDate(QDate.currentDate())
    edit.blockSignals(False)
