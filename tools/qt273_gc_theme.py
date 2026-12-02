"""Observe a single controlled GC during theme application with a real tax selector."""
import argparse
import gc
import json
import os
import sys
import unittest
from collections import Counter
from unittest.mock import patch

from PySide6 import __version__
from PySide6.QtCore import QEvent, QObject, qVersion
from PySide6.QtWidgets import QWidget
from shiboken6 import Shiboken

from morv.ui import theme
from tests.qt_app import get_app
from tests.test_ui_installments import InstallmentsUiTest
from tools.qt273_lifecycle import drain
from tools.qt273_tax_selector import TEST, details, widget_id


def emit(label, value):
    print(label, json.dumps(value), flush=True)


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("arm", choices=("original", "parented"))
    arm = parser.parse_args().arm
    assert __version__ == qVersion() == "6.12.0"
    app = get_app()
    theme.apply(app, dark=False)
    witness = QWidget()
    witness.setObjectName("themeDiagnosticWitness")
    witness.show()
    app.processEvents()
    gc.collect()
    events = Counter()
    phase = "setup"
    gc_enabled = gc.isenabled()
    gc.disable()
    original = InstallmentsUiTest.opened_form

    def destroyed(label):
        events[label] += 1
        emit("DESTROYED", {"label": label, "phase": phase})

    def opened(test):
        page, form = original(test)
        combo = form.tax_collection
        assert combo.parentWidget() is None and Shiboken.ownedByPython(combo)
        if arm == "parented":
            combo.setParent(form)
            combo.hide()
            assert widget_id(combo.parentWidget()) == widget_id(form)
            assert not Shiboken.ownedByPython(combo)
        # Use the real selector and style; ensure the hidden widget has been polished.
        combo.ensurePolished()
        combo.style()
        emit("SELECTOR", details(combo))
        for label, widget in (("page", page), ("form", form), ("selector", combo)):
            widget.destroyed.connect(lambda *_, name=label: destroyed(name))
        return page, form

    class Observer(QObject):
        fired = False
        error = None

        def eventFilter(self, watched, event):
            nonlocal phase
            if (not self.fired and phase == "stylesheet" and watched is witness
                    and event.type() == QEvent.Type.StyleChange):
                self.fired = True
                phase = "gc_inside_style_change"
                emit("GC_ENTER", {"selector_destroyed": events["selector"]})
                try:
                    collected = gc.collect()
                    emit("GC_EXIT", {"selector_destroyed": events["selector"],
                                     "collected": collected})
                except Exception as error:
                    self.error = type(error).__name__
                finally:
                    phase = "stylesheet"
            return False

    observer = Observer()
    try:
        with patch.object(InstallmentsUiTest, "opened_form", opened):
            result = unittest.TextTestRunner(verbosity=2).run(
                unittest.TestSuite([InstallmentsUiTest(TEST)])
            )
        assert result.testsRun == 1 and result.wasSuccessful() and not result.skipped
        phase = "drain"
        drain(app)
        assert events["page"] == events["form"] == 1
        assert events["selector"] == (1 if arm == "parented" else 0)
        emit("PRECONDITION", {"arm": arm, "destroyed": dict(events)})
        app.installEventFilter(observer)
        original_sheet = app.setStyleSheet

        def sheet(value):
            nonlocal phase
            phase = "stylesheet"
            emit("SHEET_ENTER", {"arm": arm})
            try:
                return original_sheet(value)
            finally:
                phase = "after_stylesheet"
                emit("SHEET_EXIT", {"destroyed": dict(events)})

        with patch.object(app, "setStyleSheet", side_effect=sheet):
            theme.apply(app, dark=True)
        assert observer.fired and observer.error is None, "Collection trigger not observed"
        assert events["selector"] == 1, "Selector destruction not observed"
        emit("EXPERIMENT_COMPLETE", {"arm": arm, "destroyed": dict(events)})
    finally:
        app.removeEventFilter(observer)
        if gc_enabled:
            gc.enable()
    # Match the existing shard runner: do not conflate Qt shutdown with the experiment.
    sys.stdout.flush()
    sys.stderr.flush()
    os._exit(0)


if __name__ == "__main__":
    main()
