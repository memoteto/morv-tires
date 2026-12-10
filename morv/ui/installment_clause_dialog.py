"""Shared clause editor for print settings and individual installment drafts."""
from PySide6.QtCore import QStringListModel, Signal
from PySide6.QtWidgets import QLineEdit, QListView, QPlainTextEdit, QVBoxLayout, QWidget

from morv.infra.installment_clauses import ClauseError, ClauseSet, clause_text, validate
from morv.ui.modal import Modal
from morv.ui.widgets import action_row, field, icon_button, muted


class ClauseTextDialog(Modal):
    release_on_close = True

    def __init__(self, parent, text=""):
        super().__init__("نص البند", parent)
        self.editor = QPlainTextEdit(text)
        self.editor.setPlaceholderText("اكتب نص البند")
        self.body.addWidget(self.editor)
        self.add_footer("اعتماد البند", self.finish)

    def finish(self):
        try:
            self.value, = validate((self.editor.toPlainText(),))
        except ClauseError as error:
            self.notice.show_message(str(error))
            return
        self.accept()


class ClauseDialog(Modal):
    release_on_close = True

    def __init__(self, parent, clauses, save):
        super().__init__("إدارة بنود وشروط وأحكام العقد", parent, size="large")
        self.values = list(clauses.clauses)
        self.save = save
        self.heading = QLineEdit(clauses.title)
        self.body.addWidget(field("عنوان الشروط في العقد", self.heading))
        self.body.addWidget(muted("تظهر البنود بالترتيب المعروض. التغييرات لا تمس العقود المعتمدة."))
        self.model = QStringListModel(self)
        self.view = QListView()
        self.view.setModel(self.model)
        self.view.setWordWrap(True)
        self.view.setEditTriggers(QListView.EditTrigger.NoEditTriggers)
        self.body.addWidget(self.view)
        add = icon_button("إضافة", "fa6-plus")
        edit = icon_button("تعديل", "fa6-pen")
        delete = icon_button("حذف", "fa6-trash-can")
        up = icon_button("لأعلى", "fa6-arrow-up")
        down = icon_button("لأسفل", "fa6-arrow-down")
        add.clicked.connect(lambda: self.edit_clause(False))
        edit.clicked.connect(lambda: self.edit_clause(True))
        delete.clicked.connect(self.remove)
        up.clicked.connect(lambda: self.move_clause(-1))
        down.clicked.connect(lambda: self.move_clause(1))
        self.view.doubleClicked.connect(lambda _index: self.edit_clause(True))
        self.body.addLayout(action_row(add, edit, delete, up, down))
        self.add_footer("حفظ البنود", self.finish)
        self.refresh()

    def refresh(self, row=0):
        self.model.setStringList([f"{i}. {clause_text(text)}" for i, text in enumerate(self.values, 1)])
        if self.values:
            self.view.setCurrentIndex(self.model.index(min(row, len(self.values) - 1), 0))

    def selected(self):
        return self.view.currentIndex().row()

    def edit_clause(self, existing):
        row = self.selected()
        if existing and row < 0:
            return
        dialog = ClauseTextDialog(self, self.values[row] if existing else "")
        if dialog.exec():
            if existing:
                self.values[row] = dialog.value
            else:
                self.values.append(dialog.value)
                row = len(self.values) - 1
            self.refresh(row)

    def remove(self):
        row = self.selected()
        if row >= 0:
            del self.values[row]
            self.refresh(row)

    def move_clause(self, step):
        row = self.selected()
        target = row + step
        if row >= 0 and 0 <= target < len(self.values):
            self.values[row], self.values[target] = self.values[target], self.values[row]
            self.refresh(target)

    def finish(self):
        try:
            self.save(ClauseSet(self.heading.text(), tuple(self.values)))
        except ClauseError as error:
            self.notice.show_message(str(error))
            return
        self.accept()


class ClauseControl(QWidget):
    changed = Signal()

    def __init__(self, title, load, save, parent=None):
        super().__init__(parent)
        self.load, self.save = load, save
        layout = QVBoxLayout(self)
        layout.setContentsMargins(0, 0, 0, 0)
        self.caption = muted("")
        self.button = icon_button(title, "fa6-pen")
        self.button.clicked.connect(self.open_editor)
        layout.addWidget(self.caption)
        layout.addLayout(action_row(self.button))
        self.refresh()

    def refresh(self):
        try:
            current = self.load()
        except ClauseError as error:
            self.caption.setText(str(error))
            return
        self.caption.setText(f"{current.title} · {len(current.clauses)} بند")

    def open_editor(self):
        from morv.ui.notifications import notify
        try:
            clauses = self.load()
        except ClauseError as error:
            notify(self, "تعذر قراءة الشروط", str(error), level="error")
            return
        if ClauseDialog(self, clauses, self.save).exec():
            self.refresh()
            self.changed.emit()

