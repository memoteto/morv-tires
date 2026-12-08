"""Standalone owner-only RTL license manager using the existing signing engine."""
import argparse
import subprocess
import sys
import time
from datetime import datetime
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from PySide6.QtCore import QItemSelectionModel, Qt, QTimer  # noqa: E402
from PySide6.QtWidgets import (QAbstractItemView, QApplication, QComboBox, QFileDialog, QHBoxLayout,  # noqa: E402
                               QLabel, QLineEdit, QMainWindow, QSpinBox, QTableView, QVBoxLayout, QWidget)

from morv.infra import license_transfer  # noqa: E402
from morv.infra.db.connection import DatabaseFailure  # noqa: E402
from morv.ui import icons, theme, tokens  # noqa: E402
from morv.ui.modal import Modal  # noqa: E402
from morv.ui.table_model import TupleModel  # noqa: E402
from morv.ui.widgets import (Notice, PasswordEdit, field, icon_button, kpi_tile, ltr_edit,  # noqa: E402
                             muted, primary_button)
from tools.license_manager_store import OwnerHistory, latest_by_device, search_history  # noqa: E402

_STATES = {"trial": "تجريبي سارٍ", "expired": "منتهٍ", "permanent": "دائم", "not_started": "لم يبدأ"}
_ERRORS = (ValueError, OSError, DatabaseFailure, TypeError, OverflowError)


def _date(value):
    return "—" if value is None else datetime.fromtimestamp(value).strftime("%Y-%m-%d %H:%M")


def _error_text(error):
    if isinstance(error, FileNotFoundError):
        return "مفتاح المالك غير موجود. أنشئ المفتاح أو استعد نسخته الأصلية."
    if isinstance(error, FileExistsError):
        return "المفتاح موجود بالفعل؛ لن يتم استبداله."
    if isinstance(error, ValueError) and any("\u0600" <= ch <= "\u06ff" for ch in str(error)):
        return str(error)
    return "تعذر إكمال العملية. تحقق من رمز الجهاز وكلمة مرور المفتاح وصلاحيات المجلد."


class IssueDialog(Modal):
    def __init__(self, store, parent=None, record=None):
        super().__init__("إصدار ترخيص" if record is None else "تجديد الترخيص", parent, size="medium")
        self.store = store
        self.record = None
        self.customer = QLineEdit()
        self.customer.setMaxLength(160)
        self.phone = ltr_edit()
        self.phone.setMaxLength(60)
        self.device = ltr_edit()
        self.device.setMaxLength(4096)
        self.kind = QComboBox()
        self.kind.addItem("تجريبي", "trial")
        self.kind.addItem("دائم", "permanent")
        self.days = QSpinBox()
        self.days.setRange(1, 36500)
        self.days.setValue(14)
        self.password = PasswordEdit("كلمة مرور مفتاح المالك")
        self.days_field = field("المدة بالأيام", self.days)
        for title, control in (("اسم العميل أو المحل", self.customer), ("الهاتف", self.phone)):
            self.body.addWidget(field(title, control))
        device_row = QWidget()
        device_layout = QHBoxLayout(device_row)
        device_layout.setContentsMargins(0, 0, 0, 0)
        device_layout.addWidget(self.device, 1)
        self.import_device_button = icon_button("استيراد ملف", "fa6-download")
        self.import_device_button.clicked.connect(self.import_device)
        device_layout.addWidget(self.import_device_button)
        self.import_device_button.setVisible(record is None)
        self.body.addWidget(field("رمز الجهاز", device_row))
        self.body.addWidget(field("نوع الترخيص", self.kind))
        self.body.addWidget(self.days_field)
        self.body.addWidget(field("كلمة مرور المفتاح", self.password))
        self.body.addWidget(muted("تبدأ المدة عند الإصدار. لا يثبت السجل تفعيل العميل للرمز."))
        self.kind.currentIndexChanged.connect(self._kind_changed)
        if record is not None:
            self.customer.setText(record.customer)
            self.phone.setText(record.phone)
            self.device.setText(record.device)
            self.device.setReadOnly(True)
            if record.kind == "permanent":
                self.kind.setCurrentIndex(1)
                self.kind.setEnabled(False)
        self._kind_changed()
        self.add_footer("إصدار الترخيص", self.submit)

    def import_device(self):
        if self.device.isReadOnly():
            return
        path, _ = QFileDialog.getOpenFileName(self, "استيراد رمز الجهاز", "", "Morv (*.morvdevice)")
        if not path:
            return
        try:
            device = license_transfer.read_device(path)
        except _ERRORS as error:
            self.notice.show_message(_error_text(error))
            return
        self.device.setText(device)
        self.notice.show_message("تم استيراد رمز الجهاز", "success")

    def _kind_changed(self):
        self.days_field.setVisible(self.kind.currentData() == "trial")

    def submit(self):
        password = self.password.text()
        self.password.clear()
        try:
            self.record = self.store.issue(password, self.customer.text(), self.phone.text(),
                                           self.device.text(), self.days.value()
                                           if self.kind.currentData() == "trial" else None)
        except _ERRORS as error:
            self.notice.show_message(_error_text(error))
            return
        self.accept()


class KeyDialog(Modal):
    def __init__(self, store, parent=None):
        super().__init__("مفتاح المالك", parent, size="medium")
        self.store = store
        self.public = None
        self.create = not store.key_path.exists() and not store.history()
        self.body.addWidget(muted("احتفظ بالمفتاح المشفر خارج المستودع وبكلمة مروره منفصلة."))
        self.password = PasswordEdit()
        self.body.addWidget(field("كلمة المرور", self.password))
        self.repeat = PasswordEdit()
        if self.create:
            self.body.addWidget(muted("إنشاء المفتاح لأول مرة فقط. استخدم 12 حرفًا على الأقل."))
            self.body.addWidget(field("تأكيد كلمة المرور", self.repeat))
        else:
            self.repeat.setParent(self)
            self.repeat.hide()
        self.add_footer("إنشاء المفتاح" if self.create else "نسخ المفتاح العام", self.submit)

    def submit(self):
        password, repeat = self.password.text(), self.repeat.text()
        self.password.clear()
        self.repeat.clear()
        if self.create and password != repeat:
            self.notice.show_message("كلمتا المرور غير متطابقتين")
            return
        try:
            self.public = (self.store.generate_key(password) if self.create
                           else self.store.public_key(password))
        except _ERRORS as error:
            self.notice.show_message(_error_text(error))
            return
        self.accept()


class LicenseManager(QMainWindow):
    def __init__(self, store, *, dark=False):
        super().__init__()
        self.store = store
        self.dark = dark
        self.rows = []
        self.now = int(time.time())
        self.setWindowTitle("Morv License Manager")
        self.setWindowIcon(icons.icon("fa6-shield-halved", tokens.ICON_MUTED, 32))
        self.resize(940, 560)
        body = QWidget()
        self.setCentralWidget(body)
        layout = QVBoxLayout(body)
        layout.setContentsMargins(16, 16, 16, 16)
        layout.setSpacing(12)
        header = QHBoxLayout()
        heading = QLabel("مدير تراخيص العملاء")
        heading.setObjectName("cardTitle")
        header.addWidget(heading, 1)
        self.theme_button = icon_button("الثيم", "fa6-shield-halved")
        self.key_button = icon_button("مفتاح المالك", "fa6-lock")
        self.backup_button = icon_button("نسخ السجل", "fa6-download")
        for button, slot in ((self.key_button, self.manage_key), (self.backup_button, self.backup),
                             (self.theme_button, self.toggle_theme)):
            button.clicked.connect(slot)
            header.addWidget(button)
        layout.addLayout(header)
        stats = QHBoxLayout()
        self.metrics = []
        for title in ("الأجهزة المرخصة", "تجريبي سارٍ", "دائم", "منتهٍ"):
            tile, value, _ = kpi_tile(title, sub=False, initial="0")
            self.metrics.append(value)
            stats.addWidget(tile, 1)
        layout.addLayout(stats)
        controls = QHBoxLayout()
        self.search = QLineEdit()
        self.search.setPlaceholderText("بحث بالاسم أو الهاتف أو رمز الجهاز")
        self.search.textChanged.connect(self.refresh)
        self.scope = QComboBox()
        self.scope.addItem("أحدث ترخيص لكل جهاز", False)
        self.scope.addItem("كل عمليات الإصدار", True)
        self.scope.currentIndexChanged.connect(self.refresh)
        self.new_button = primary_button("إصدار ترخيص", "fa6-plus")
        self.new_button.clicked.connect(self.issue_new)
        controls.addWidget(self.search, 1)
        controls.addWidget(self.scope)
        controls.addWidget(self.new_button)
        layout.addLayout(controls)
        self.model = TupleModel([
            ("العميل", lambda row: row.customer),
            ("الهاتف", lambda row: row.phone),
            ("الجهاز", lambda row: row.device[:12] + "…"),
            ("الحالة", lambda row: _STATES[row.state(self.now)]),
            ("الإصدار", lambda row: _date(row.starts_at)),
            ("الانتهاء", lambda row: _date(row.expires_at)),
        ])
        self.table = QTableView()
        self.table.setModel(self.model)
        self.table.setSelectionBehavior(QAbstractItemView.SelectionBehavior.SelectRows)
        self.table.setSelectionMode(QAbstractItemView.SelectionMode.SingleSelection)
        self.table.setEditTriggers(QAbstractItemView.EditTrigger.NoEditTriggers)
        self.table.verticalHeader().hide()
        from PySide6.QtWidgets import QHeaderView
        self.table.horizontalHeader().setSectionResizeMode(QHeaderView.ResizeMode.Stretch)
        self.table.selectionModel().selectionChanged.connect(self._selection_changed)
        layout.addWidget(self.table, 1)
        actions = QHBoxLayout()
        self.renew_button = icon_button("تجديد", "fa6-clock-rotate-left")
        self.copy_button = icon_button("نسخ الرمز", "fa6-shield-halved")
        self.share_button = icon_button("نسخ رسالة للعميل", "fa6-shield-halved")
        self.export_button = icon_button("حفظ ملف الترخيص", "fa6-download")
        for button, slot in ((self.renew_button, self.renew), (self.copy_button, self.copy_token),
                             (self.share_button, self.copy_message), (self.export_button, self.export_license)):
            button.clicked.connect(slot)
            actions.addWidget(button)
        actions.addStretch(1)
        layout.addLayout(actions)
        self.notice = Notice()
        layout.addWidget(self.notice)
        layout.addWidget(muted("السجل محلي ويعرض حالة الرمز الصادر، وليس حالة جهاز العميل الفعلية."))
        self.timer = QTimer(self, interval=60000)
        self.timer.timeout.connect(self.refresh)
        self.timer.start()
        self.refresh()
        self._refresh_icons()

    def _refresh_icons(self):
        for button, name in ((self.theme_button, "fa6-shield-halved"), (self.key_button, "fa6-lock"),
                             (self.backup_button, "fa6-download"), (self.renew_button, "fa6-clock-rotate-left"),
                             (self.copy_button, "fa6-shield-halved"), (self.share_button, "fa6-shield-halved"),
                             (self.export_button, "fa6-download")):
            button.setIcon(icons.icon(name, tokens.ICON_MUTED, 18))
        self.theme_button.setText("فاتح" if self.dark else "داكن")

    def toggle_theme(self):
        self.dark = not self.dark
        theme.apply(QApplication.instance(), dark=self.dark)
        self._refresh_icons()

    def selected(self):
        indexes = self.table.selectionModel().selectedRows()
        return self.model.rows[indexes[0].row()] if indexes else None

    def _select_token(self, token):
        for index, row in enumerate(self.model.rows):
            if row.token == token:
                self.table.selectionModel().setCurrentIndex(
                    self.model.index(index, 0),
                    QItemSelectionModel.SelectionFlag.ClearAndSelect | QItemSelectionModel.SelectionFlag.Rows,
                )
                break

    def _selection_changed(self, *_args):
        selected = self.selected() is not None
        for button in (self.renew_button, self.copy_button, self.share_button, self.export_button):
            button.setEnabled(selected)

    def refresh(self, *_args):
        selected = self.selected()
        try:
            rows = self.store.history()
        except _ERRORS as error:
            self.notice.show_message(_error_text(error))
            self.model.reset_rows([])
            self._selection_changed()
            return
        self.rows = rows
        self.now = int(time.time())
        latest = latest_by_device(rows)
        for label, count in zip(self.metrics, (len(latest), *(sum(row.state(self.now) == state for row in latest)
                                                             for state in ("trial", "permanent", "expired"))),
                                strict=True):
            label.setText(str(count))
        visible = search_history(rows if self.scope.currentData() else latest, self.search.text())
        self.model.reset_rows(visible)
        if selected is not None:
            self._select_token(selected.token)
        self._selection_changed()

    def manage_key(self):
        try:
            dlg = KeyDialog(self.store, self)
        except _ERRORS as error:
            self.notice.show_message(_error_text(error))
            return
        try:
            if dlg.exec():
                QApplication.clipboard().setText(dlg.public.hex())
                self.notice.show_message("تم نسخ المفتاح العام فقط", "success")
        finally:
            dlg.deleteLater()

    def issue_new(self):
        self._issue(None)

    def renew(self):
        row = self.selected()
        if row is not None:
            latest = next((record for record in latest_by_device(self.rows) if record.device == row.device), row)
            self._issue(latest)

    def _issue(self, previous):
        dlg = IssueDialog(self.store, self, previous)
        try:
            if dlg.exec():
                self.refresh()
                self._select_token(dlg.record.token)
                QApplication.clipboard().setText(dlg.record.token)
                self.notice.show_message("تم حفظ الترخيص ونسخ رمز التفعيل", "success")
        finally:
            dlg.deleteLater()

    def export_license(self):
        row = self.selected()
        if row is None:
            return
        path, _ = QFileDialog.getSaveFileName(
            self, "حفظ ملف الترخيص", f"Morv-{row.device[:12]}-{row.starts_at}.morvlicense",
            "Morv (*.morvlicense)")
        if not path:
            return
        try:
            license_transfer.write_license(path, row.token)
        except _ERRORS as error:
            self.notice.show_message(_error_text(error))
            return
        self.notice.show_message("تم حفظ ملف الترخيص — أرسله للعميل", "success")

    def copy_token(self):
        row = self.selected()
        if row is not None:
            QApplication.clipboard().setText(row.token)
            self.notice.show_message("تم نسخ رمز التفعيل", "success")

    def copy_message(self):
        row = self.selected()
        if row is not None:
            expiry = "دائم" if row.expires_at is None else f"ينتهي في {_date(row.expires_at)}"
            QApplication.clipboard().setText(
                f"ترخيص Morv Tires — {row.customer}\n{expiry}\n"
                f"انسخ رمز التفعيل التالي والصقه في نافذة التفعيل:\n{row.token}")
            self.notice.show_message("تم نسخ رسالة العميل", "success")

    def backup(self):
        try:
            path = self.store.backup()
        except _ERRORS as error:
            self.notice.show_message(_error_text(error))
            return
        self.notice.show_message(f"تم حفظ نسخة السجل: {path.name}", "success")


def install_shortcut() -> Path:
    if not sys.platform.startswith("linux"):
        raise ValueError("اختصار سطح المكتب متاح على Linux")
    desktop = Path(subprocess.check_output(["xdg-user-dir", "DESKTOP"], text=True).strip())
    if not desktop.is_absolute() or not desktop.is_dir():
        raise ValueError("Desktop directory not found")
    target = desktop / "Morv-License-Manager.desktop"
    marker = "X-Morv-License-Manager=true"
    if target.is_symlink() or (target.exists() and marker not in target.read_text(encoding="utf-8")):
        raise ValueError("Refusing to replace an unrelated shortcut")
    executable = str(Path(sys.executable).absolute())
    script = str(ROOT / "tools" / "license_manager.py")
    icon = str(ROOT / "morv" / "ui" / "assets" / "fa6-shield-halved.svg")
    if any(any(ch in value for ch in '\\\"$`%\n\r') for value in (executable, script, icon)):
        raise ValueError("Unsupported characters in shortcut path")
    target.write_text(
        f"[Desktop Entry]\nType=Application\nName=Morv License Manager\n"
        f'Exec="{executable}" "{script}"\nIcon={icon}\nTerminal=false\n{marker}\n', encoding="utf-8")
    target.chmod(0o700)
    return target


def main(argv=None):
    parser = argparse.ArgumentParser(description="Morv owner-only license manager")
    parser.add_argument("--install-shortcut", action="store_true")
    options = parser.parse_args(argv)
    if options.install_shortcut:
        print(install_shortcut())
        return 0
    app = QApplication([])
    app.setApplicationName("Morv License Manager")
    app.setLayoutDirection(Qt.LayoutDirection.RightToLeft)
    theme.load_bundled_fonts()
    theme.apply(app)
    try:
        store = OwnerHistory(Path.home() / ".config" / "morv-owner")
        win = LicenseManager(store)
    except _ERRORS as error:
        dlg = Modal("تعذر فتح مدير التراخيص")
        dlg.body.addWidget(muted(_error_text(error)))
        dlg.add_close_footer()
        dlg.exec()
        return 1
    win.show()
    return app.exec()


if __name__ == "__main__":
    sys.exit(main())
