"""Diagnostic: does deleting a widget inside a StyleChange handler crash setStyleSheet; never merge."""
import faulthandler
import sys

import shiboken6
from PySide6.QtCore import QEvent
from PySide6.QtWidgets import QApplication, QWidget

faulthandler.enable()
MODE = sys.argv[1]
deleted = []


class Killer(QWidget):
    victims = []

    def changeEvent(self, event):
        if event.type() == QEvent.Type.StyleChange and Killer.victims:
            victim = Killer.victims.pop()
            if shiboken6.isValid(victim):
                shiboken6.delete(victim)
                deleted.append(1)
        super().changeEvent(event)


app = QApplication([])
plain = [QWidget() for _ in range(40)]
killer = Killer()
if MODE == "delete":
    Killer.victims = list(plain)
app.setStyleSheet("QWidget { color: red; }")
app.setStyleSheet("QWidget { color: blue; }")
app.setStyleSheet("QWidget { color: green; }")
print("SURVIVED", MODE, "deleted_inside_qss=", len(deleted), flush=True)
