"""The posting-day field of a correcting document: asked only when today is in another month."""
from PySide6.QtCore import QDate

from morv.ui.widgets import DateEdit


def needs_posting_day(*days: str) -> bool:
    """The posting day is asked only when today is in another month than any date the entry ties together."""
    today = QDate.currentDate()
    return any((today.year(), today.month()) != (int(d[:4]), int(d[5:7])) for d in days)


def set_posting_range(edit: DateEdit, floor: str) -> None:
    edit.blockSignals(True)
    edit.setMinimumDate(QDate.fromString(floor, "yyyy-MM-dd"))
    edit.setDate(QDate.currentDate())
    edit.blockSignals(False)
