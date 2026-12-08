"""The one dialog for refusals and warnings that need a user decision; content comes from Guidance."""
from dataclasses import replace

from PySide6.QtCore import Qt
from PySide6.QtWidgets import QFrame, QHBoxLayout, QLabel, QPushButton, QVBoxLayout, QWidget

from morv.core.guidance import Guidance
from morv.core.text import ltr
from morv.ui import icons, theme
from morv.ui.modal import Modal, ask
from morv.ui.widgets import danger_button, muted, primary_button

_ICON = {"error": ("fa6-circle-exclamation", "danger"), "warning": ("fa6-triangle-exclamation", "warn"),
         "info": ("fa6-circle-info", "primary")}


def _label(text: str, name: str = "", **props) -> QLabel:
    label = QLabel(text)
    label.setWordWrap(True)
    if name:
        label.setObjectName(name)
    for key, value in props.items():
        label.setProperty(key, value)
    return label


class GuidanceDialog(Modal):
    def __init__(self, guidance: Guidance, parent=None):
        super().__init__(guidance.window_title, parent, size="small")
        self.guidance = guidance
        self.proceeded = False
        colors = theme.current_colors()
        icon_name, tone = _ICON[guidance.kind]

        head = QHBoxLayout()
        head.setSpacing(14)
        mark = QLabel()
        mark.setFixedSize(40, 40)
        mark.setAlignment(Qt.AlignmentFlag.AlignCenter)
        mark.setPixmap(icons.icon(icon_name, colors[tone], 36).pixmap(36, 36))
        head.addWidget(mark, 0, Qt.AlignmentFlag.AlignTop)
        text = QVBoxLayout()
        text.setSpacing(4)
        text.addWidget(_label(guidance.headline, "guidanceHeadline", kind=guidance.kind))
        if guidance.subject:
            text.addWidget(_label(guidance.subject, "guidanceSubject"))
        if guidance.summary:
            text.addWidget(muted(guidance.summary))
        head.addLayout(text, 1)
        self.body.addLayout(head)

        if guidance.facts:
            self.body.addWidget(self._tiles() if guidance.facts_layout == "row" else self._rows())
        if guidance.notes:
            self.body.addWidget(self._notes())
        if guidance.action:
            self.body.addWidget(self._action())

        self.primary = primary_button(guidance.primary_label)
        self.primary.setDefault(True)
        self.primary.clicked.connect(self.reject)
        self.add_footer_widget(self.primary)
        if guidance.proceed_label:
            self.proceed = (QPushButton(guidance.proceed_label) if guidance.split_actions
                            else danger_button(guidance.proceed_label))
            self.proceed.setAutoDefault(False)          # Enter must never post a warned operation
            self.proceed.clicked.connect(self._proceed)
            self.add_footer_widget(self.proceed, trailing=guidance.split_actions)

    def _tiles(self) -> QWidget:
        box = QWidget()
        row = QHBoxLayout(box)
        row.setContentsMargins(0, 0, 0, 0)
        row.setSpacing(8)
        for fact in self.guidance.facts:
            tile = QFrame()
            tile.setObjectName("guidanceTile")
            tile.setProperty("emphasis", fact.emphasis)
            col = QVBoxLayout(tile)
            col.setContentsMargins(10, 8, 10, 8)
            col.setSpacing(2)
            title = muted(fact.label)
            title.setAlignment(Qt.AlignmentFlag.AlignCenter)
            value = QLabel(ltr(fact.value))
            value.setObjectName("guidanceTileValue")
            value.setAlignment(Qt.AlignmentFlag.AlignCenter)
            col.addWidget(title)
            col.addWidget(value)
            row.addWidget(tile, 1)
        return box

    def _rows(self) -> QWidget:
        box = QFrame()
        box.setObjectName("guidanceRows")
        col = QVBoxLayout(box)
        col.setContentsMargins(14, 8, 14, 8)
        col.setSpacing(6)
        for fact in self.guidance.facts:
            if fact.emphasis:
                rule = QFrame()
                rule.setObjectName("guidanceRule")
                rule.setFixedHeight(1)
                col.addWidget(rule)
            row = QHBoxLayout()
            row.addWidget(_label(fact.label, "guidanceRowLabel"))
            row.addStretch(1)
            value = QLabel(ltr(fact.value))
            value.setObjectName("guidanceRowValue")
            value.setProperty("emphasis", fact.emphasis)
            row.addWidget(value)
            col.addLayout(row)
        return box

    def _notes(self) -> QWidget:
        box = QFrame()
        box.setObjectName("guidanceNotes")
        col = QVBoxLayout(box)
        col.setContentsMargins(14, 8, 14, 8)
        col.setSpacing(4)
        col.addWidget(_label("تنبيهات أخرى على هذه العملية", "guidanceSubject"))
        for note in self.guidance.notes:
            col.addWidget(_label(f"• {note}"))
        return box

    def _action(self) -> QWidget:
        box = QFrame()
        box.setObjectName("guidanceAction")
        row = QHBoxLayout(box)
        row.setContentsMargins(12, 10, 12, 10)
        row.setSpacing(10)
        mark = QLabel()
        mark.setPixmap(icons.icon("fa6-circle-info", theme.current_colors()["primary"], 18).pixmap(18, 18))
        row.addWidget(mark, 0, Qt.AlignmentFlag.AlignTop)
        row.addWidget(_label(self.guidance.action), 1)
        return box

    def _proceed(self) -> None:
        self.proceeded = True
        self.accept()

    def showEvent(self, event) -> None:
        super().showEvent(event)
        self.fit_wrapped_text()
        self.primary.setFocus()


def show_guidance(parent, guidance: Guidance) -> bool:
    """True only when the user explicitly chose the proceed action; close and Esc return False."""
    dialog = GuidanceDialog(guidance, parent)
    try:
        dialog.exec()
        return dialog.proceeded
    finally:
        dialog.deleteLater()


def refuse(parent, text: str, title: str) -> None:
    """Show a plain refusal text (headline, optional detail, optional action line) in the central dialog."""
    lines = [x for x in text.split("\n") if x.strip()]
    action = next((x.split(":", 1)[1].strip() for x in lines if x.startswith("الإجراء:")), "")
    body = [x for x in lines if not x.startswith("الإجراء:")]
    show_guidance(parent, Guidance("error", title, body[0], summary="\n".join(body[1:]), action=action))


def confirm_warnings(parent, needs, title: str, plain_ask=ask) -> bool:
    """Guidance dialog if the engine supplied one, else the caller's own ask (keeps its test seam)."""
    if needs.guidances:
        return show_guidance(parent, replace(needs.guidances[0], window_title=title))
    return plain_ask(parent, title, "\n".join(f"• {w}" for w in needs.warnings) + "\n\nهل تريد المتابعة؟",
                     danger=True)

