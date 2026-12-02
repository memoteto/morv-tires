"""Diagnostic: positive, negative and GC controls for the destruction hook; never merge."""
import gc
import sys

import shiboken6
from PySide6.QtCore import QEvent
from PySide6.QtWidgets import QApplication, QWidget

sys.path.insert(0, __file__.rsplit("/", 1)[0])
from qss_hook import DestroyHook  # noqa: E402

hook = DestroyHook()
app = QApplication([])
mode = {"action": None}


class Probe(QWidget):
    def changeEvent(self, event):
        if event.type() == QEvent.Type.StyleChange and mode["action"]:
            action, mode["action"] = mode["action"], None
            if action == "delete":
                victim = QWidget()
                hook.watch(victim)
                shiboken6.delete(victim)
            elif action == "gc":
                victim = QWidget()
                victim.cycle = victim
                hook.watch(victim)
                del victim
                gc.collect()
        super().changeEvent(event)


probe = Probe()
app.setStyleSheet("QWidget { color: red; }")
results = {}
for name, action, color in (("negative", None, "blue"), ("positive", "delete", "green"), ("gc", "gc", "black")):
    mode["action"] = action
    with hook.window():
        app.setStyleSheet(f"QWidget {{ color: {color}; }}")
    results[name] = list(hook.hits)
outside = QWidget()
hook.watch(outside)
shiboken6.delete(outside)
outside_hits = len(hook.hits)
ok_negative = results["negative"] == []
ok_positive = len(results["positive"]) == 1 and not results["positive"][0]["during_gc"] \
    and any("changeEvent" in frame for frame in results["positive"][0]["stack"])
ok_gc = len(results["gc"]) == 1 and results["gc"][0]["during_gc"]
print(f"CONTROL negative_ok={ok_negative} positive_ok={ok_positive} gc_attribution_ok={ok_gc} "
      f"outside_window_recorded={outside_hits}", flush=True)
print("CONTROL_DETAIL " + repr(results), flush=True)
sys.exit(0 if ok_negative and ok_positive and ok_gc and outside_hits == 0 else 1)
