"""Measure ownership and disposal of the inactive installment tax selector."""
import argparse
import gc
import json
import unittest
from collections import Counter
from unittest.mock import patch

from PySide6 import __version__
from PySide6.QtCore import qVersion
from PySide6.QtWidgets import QWidget
from shiboken6 import Shiboken

from tests.qt_app import get_app
from tests.test_ui_installments import InstallmentsUiTest
from tools.qt273_lifecycle import drain

TEST = "test_tax_collection_choice_is_absent_while_the_tax_is_off"


def widget_id(widget):
    return Shiboken.getCppPointer(widget)[0]


def details(widget):
    parent = widget.parentWidget()
    return {
        "class": type(widget).__name__,
        "qt_class": widget.metaObject().className(),
        "parent_class": type(parent).__name__ if parent is not None else None,
        "python_owned": Shiboken.ownedByPython(widget),
        "hidden": widget.isHidden(),
        "window": widget.isWindow(),
    }


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("arm", choices=("original", "parented"))
    args = parser.parse_args()
    assert __version__ == qVersion() == "6.12.0"
    app = get_app()
    assert not app.topLevelWidgets(), "Unexpected baseline widgets"
    events = Counter()
    tracked = {}
    original = InstallmentsUiTest.opened_form

    def opened(test):
        page, form = original(test)
        combo = form.tax_collection
        assert combo.parentWidget() is None and combo.isHidden()
        print("INITIAL", json.dumps(details(combo)), flush=True)
        if args.arm == "parented":
            combo.setParent(form)
            print("AFTER_REPARENT", json.dumps(details(combo)), flush=True)
            combo.hide()
            parent = combo.parentWidget()
            assert parent is not None and widget_id(parent) == widget_id(form)
            assert combo.isHidden() and not combo.isWindow()
            assert not Shiboken.ownedByPython(combo), "Qt must own the child"
        print("AFTER_ARM", json.dumps(details(combo)), flush=True)
        for label, widget in [("page", page), ("form", form), ("tax_selector", combo)]:
            tracked[widget_id(widget)] = label
            widget.destroyed.connect(lambda *_, name=label: events.update([name]))
        for i, child in enumerate(combo.findChildren(QWidget)):
            label = f"selector_child_{i}"
            tracked[widget_id(child)] = label
            child.destroyed.connect(lambda *_, name=label: events.update([name]))
        return page, form

    def measure(stage):
        rows = []
        for widget in app.topLevelWidgets():
            if Shiboken.isValid(widget):
                label = tracked.get(widget_id(widget))
                rows.append({"tracked": label, **details(widget)})
        print(stage, json.dumps({
            "top_levels": rows, "destroyed": dict(events),
        }), flush=True)

    with patch.object(InstallmentsUiTest, "opened_form", opened):
        result = unittest.TextTestRunner(verbosity=2).run(
            unittest.TestSuite([InstallmentsUiTest(TEST)])
        )
    assert result.testsRun == 1 and result.wasSuccessful() and not result.skipped
    measure("AFTER_SUITE")
    drain(app)
    measure("AFTER_DRAIN")
    assert events["page"] == 1 and events["form"] == 1, "Destruction observer did not see form disposal"
    if args.arm == "parented":
        assert events["tax_selector"] == 1, "Child did not die with the form"
        assert all(events[label] == 1 for label in tracked.values()
                   if label.startswith("selector_child_")), "Selector descendant survived form disposal"
    gc.collect()
    measure("AFTER_GC")
    assert events["tax_selector"] == 1, "Selector survived final collection"
    print("ARM_COMPLETE", args.arm, flush=True)


if __name__ == "__main__":
    main()
