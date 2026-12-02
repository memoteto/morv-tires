"""Prepare a real live QWidget for a non-crashing native register calibration."""
import os
import signal
from pathlib import Path

from PySide6 import __version__
from PySide6.QtCore import qVersion
from PySide6.QtWidgets import QApplication, QWidget
from shiboken6 import Shiboken

assert __version__ == qVersion() == "6.12.0"
app = QApplication([])
widget = QWidget()
app.setStyleSheet("QWidget { color: red; }")
widget.show()
app.processEvents()
Path(os.environ["QT273_CALIBRATION_POINTER"]).write_text(
    str(Shiboken.getCppPointer(widget)[0]), encoding="ascii"
)
os.kill(os.getpid(), signal.SIGTRAP)
widget.style()
