"""Calibrate the native lifetime trace on actual Qt widgets before trusting its evidence."""
import ctypes

from PySide6.QtCore import qVersion
from PySide6.QtWidgets import QApplication, QPushButton, QWidget
from shiboken6 import delete, getCppPointer

CAP = 262144


class Event(ctypes.Structure):
    _fields_ = [(name, ctypes.c_uint64) for name in ("seq", "kind", "widget", "caller")]


def main():
    lib = ctypes.CDLL(None)
    ring = (Event * CAP).in_dll(lib, "morv_ring")
    next_event = ctypes.c_uint64.in_dll(lib, "morv_next")
    styles = ctypes.c_uint64.in_dll(lib, "morv_styles")
    qss = ctypes.c_uint64.in_dll(lib, "morv_qss")
    app = QApplication([])
    host = QWidget()
    child = QPushButton("calibration", host)
    address = getCppPointer(child)[0]
    app.setStyleSheet("QPushButton { color: red; }")
    host.show()
    app.processEvents()
    lib.morv_reset()
    app.setStyleSheet("QPushButton { color: blue; }")
    observed = {e.widget for e in ring[:next_event.value] if e.kind == 3}
    print("PROBE_STYLE_CALIBRATION", qVersion(), qss.value, styles.value,
          hex(address), address in observed, flush=True)
    assert qss.value == 1 and styles.value > 0 and address in observed
    delete(host)
    destroyed = {e.widget for e in ring[:next_event.value] if e.kind in (5, 7, 9)}
    print("PROBE_DESTRUCTION_CALIBRATION", hex(address), address in destroyed, flush=True)
    assert address in destroyed
    print("PROBE_CALIBRATED", flush=True)


if __name__ == "__main__":
    main()
