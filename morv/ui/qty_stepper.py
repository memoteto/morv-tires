"""One quantity cell for every invoice table: a minus button, the quantity field and a plus button."""
from collections.abc import Callable

from PySide6.QtWidgets import QHBoxLayout, QPushButton, QSizePolicy, QSpinBox, QWidget


def _spin_width() -> int:
    """The width the invoice rows give their quantity spin box, the measure every quantity cell follows."""
    spin = QSpinBox()
    spin.setRange(1, 100000)
    spin.setButtonSymbols(QSpinBox.ButtonSymbols.NoButtons)
    return spin.sizeHint().width()


class QtyStepper(QWidget):
    """Wraps the caller's own field, so each screen keeps its own validation of what is typed."""

    def __init__(self, field: QWidget, step: Callable[[int], None]):
        super().__init__()
        self.field = field
        if not isinstance(field, QSpinBox):       # a text box would size the shared column by its own wider hint
            policy = field.sizePolicy()
            policy.setHorizontalPolicy(QSizePolicy.Policy.Ignored)
            field.setSizePolicy(policy)
            field.setMinimumWidth(_spin_width())
        layout = QHBoxLayout(self)
        layout.setContentsMargins(0, 0, 0, 0)
        layout.setSpacing(2)
        # #stepperBtn overrides the base button padding, which would leave a narrow button no room for its glyph.
        self.minus = QPushButton("−")
        self.plus = QPushButton("+")
        for button, delta in ((self.minus, -1), (self.plus, 1)):
            button.setObjectName("stepperBtn")
            button.clicked.connect(lambda _checked=False, d=delta: step(d))
        layout.addWidget(self.minus)
        layout.addWidget(field, 1)
        layout.addWidget(self.plus)
