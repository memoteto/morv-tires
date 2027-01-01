"""Start-up restore dialog shown before login when the shop database is damaged."""
from pathlib import Path

from PySide6.QtCore import Qt
from PySide6.QtWidgets import QAbstractItemView, QApplication, QFileDialog, QHeaderView, QPushButton, QTableView

from morv.core.text import ltr
from morv.infra import backup, vault
from morv.ui import tokens
from morv.ui.models import BackupsModel
from morv.ui.modal import Modal
from morv.ui.widgets import Notice, PasswordEdit, ScrollSettler, field, muted

PICK_FILTER = "نسخة مشفّرة من Morv Tires (*.mtb)"


class DamagedRestoreDialog(Modal):
    """Picks a copy and takes the backup secret; the restore runs here so a refusal can be retried."""

    RESTORE_TEXT = "فحص النسخة ثم الاستعادة"
    CONFIRM_TEXT = "أؤكد أنها نسخة هذا المحل وأتابع الاستعادة"

    def __init__(self, db_path, reason: str, license_gate=None, parent=None):
        super().__init__("استعادة بيانات المحل", parent, size="medium")
        self.db_path = Path(db_path)
        self.license_gate = license_gate
        self.picked: Path | None = None
        self.kept: Path | None = None
        self._confirm_for: tuple[Path, str] | None = None
        lay = self.body
        warn = Notice()
        warn.show_message(f"ملف بيانات المحل تالف ولا يمكن فتحه ({reason}). لم يُحذف ولم يتغيّر شيء. "
                          "اختر نسخة احتياطية مشفّرة واكتب كلمة مرور النسخ أو مفتاح الاسترداد؛ تُفحص النسخة أولًا، "
                          "وتُحفظ نسخة من الملف التالف للفحص ثم يُعاد تشغيل البرنامج.", "warn")
        lay.addWidget(warn)
        self.model = BackupsModel()
        self.model.beginResetModel()
        self.model.items = [b for b in self.model.items if b.encrypted]      # Only a copy that proves its shop
        self.model.endResetModel()
        self.view = self._table(self.model)
        lay.addWidget(self.view)
        self.pick_btn = QPushButton("اختيار ملف نسخة من مكان آخر (فلاشة)")
        self.pick_btn.clicked.connect(self.pick_file)
        lay.addWidget(self.pick_btn)
        self.chosen = muted("")
        lay.addWidget(self.chosen)
        self.identity_warning = Notice()
        lay.addWidget(self.identity_warning)
        self.secret = PasswordEdit("كلمة مرور النسخ أو مفتاح الاسترداد")
        lay.addWidget(field("كلمة مرور النسخ أو مفتاح الاسترداد", self.secret))
        self.restore_btn = self.add_footer(self.RESTORE_TEXT, self.go, "إغلاق البرنامج", danger=True)
        self.view.selectionModel().selectionChanged.connect(self._row_chosen)
        self.secret.edit.textChanged.connect(self._reset_confirmation)
        if self.model.items:
            self._describe(self.selected_path())
        else:
            self.chosen.setText("لا توجد نسخ مشفّرة في مجلد النسخ؛ اختر ملف نسخة من الفلاشة")

    @staticmethod
    def _table(model) -> QTableView:
        v = QTableView()
        v.setModel(model)
        ScrollSettler(v)
        v.setSelectionBehavior(QAbstractItemView.SelectionBehavior.SelectRows)
        v.setSelectionMode(QAbstractItemView.SelectionMode.SingleSelection)
        v.setEditTriggers(QAbstractItemView.EditTrigger.NoEditTriggers)
        v.setAlternatingRowColors(True)
        v.verticalHeader().setVisible(False)
        v.horizontalHeader().setStretchLastSection(True)
        v.horizontalHeader().setSectionResizeMode(QHeaderView.ResizeMode.ResizeToContents)
        v.setMinimumHeight(4 * tokens.LAYOUT["summary_table_row_height"])
        return v

    def showEvent(self, event) -> None:
        super().showEvent(event)
        if self.model.items and not self.view.selectionModel().selectedRows() and self.picked is None:
            self.view.selectRow(0)

    def _reset_confirmation(self, *_) -> None:
        """A different copy or secret needs its own confirmation."""
        if self._confirm_for is not None:
            self._confirm_for = None
            self.identity_warning.show_message("")
            self.restore_btn.setText(self.RESTORE_TEXT)

    def _row_chosen(self) -> None:
        if self.view.selectionModel().selectedRows():
            self.picked = None
            self._describe(self.selected_path())
            self._reset_confirmation()

    def selected_path(self) -> Path | None:
        if self.picked is not None:
            return self.picked
        rows = self.view.selectionModel().selectedRows()
        if rows:
            return self.model.items[rows[0].row()].path
        return self.model.items[0].path if self.model.items else None      # The newest copy is the default

    def _describe(self, path: Path | None) -> None:
        if path is None:
            self.chosen.setText("")
            return
        text = ltr(path.name)
        if path.suffix == vault.EXT:
            try:
                hdr = vault.read_header(path)
                text = f"{ltr(path.name)} · نسخة من {ltr(hdr.get('created_at', '?'))} · {hdr.get('db_detail', '')}"
            except vault.VaultError as e:
                text = f"{ltr(path.name)} · {e}"
        self.chosen.setText(text)

    def pick_file(self) -> None:
        name, _ = QFileDialog.getOpenFileName(self, "ملف النسخة الاحتياطية", "", PICK_FILTER)
        if name:
            self.view.clearSelection()
            self.picked = Path(name)
            self._describe(self.picked)
            self._reset_confirmation()

    def go(self) -> None:
        path = self.selected_path()
        if path is None:
            self.notice.show_message("اختر نسخة من القائمة أو من ملف")
            return
        if path.suffix != vault.EXT:
            self.notice.show_message(backup.PLAIN_REFUSED)
            return
        if not self.secret.text():
            self.notice.show_message("اكتب كلمة مرور النسخ أو مفتاح الاسترداد")
            return
        confirmed = self._confirm_for == (path, self.secret.text())
        self.restore_btn.setEnabled(False)
        QApplication.setOverrideCursor(Qt.CursorShape.WaitCursor)
        try:
            self.kept = backup.restore_damaged(self.db_path, path, self.secret.text(),
                                               license_gate=self.license_gate, identity_confirmed=confirmed)
        except backup.IdentityUnmatched as e:
            self._confirm_for = (path, self.secret.text())
            self.notice.show_message("")
            self.identity_warning.show_message(str(e), "warn")
            self.restore_btn.setText(self.CONFIRM_TEXT)
            return
        except (backup.BackupError, vault.VaultError) as e:
            self.notice.show_message(f"لم تتم الاستعادة ولم يتغيّر شيء في بياناتك: {e}")
            return
        finally:
            QApplication.restoreOverrideCursor()
            self.restore_btn.setEnabled(True)
        self.secret.clear()
        self.accept()
