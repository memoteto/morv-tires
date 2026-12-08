"""Choose and view original purchase documents using the existing modal and atomic file save."""
from pathlib import Path

from PySide6.QtCore import QIODevice, QSaveFile, Qt, QUrl
from PySide6.QtGui import QDesktopServices, QPixmap
from PySide6.QtWidgets import QFileDialog, QLabel

from morv.core.text import ltr
from morv.infra import purchase_originals
from morv.infra.purchasing import PurchaseError
from morv.ui.modal import Modal
from morv.ui.widgets import icon_button, muted


def choose_original(parent, current):
    if current is not None:
        dialog = Modal("الفاتورة الأصلية", parent)
        choice = []
        label = muted(ltr(current.filename))
        label.setWordWrap(True)
        dialog.body.addWidget(label)

        def pick(value):
            choice.append(value)
            dialog.accept()

        dialog.add_footer("استبدال الملف", lambda: pick("replace"))
        remove = icon_button("إزالة المرفق من المسودة", "fa6-download")
        remove.clicked.connect(lambda: pick("remove"))
        dialog.body.addWidget(remove)
        dialog.exec()
        if not choice:
            return current
        if choice[0] == "remove":
            return None
    path, _ = QFileDialog.getOpenFileName(parent, "إرفاق الفاتورة الأصلية", "",
                                        "PDF / Images (*.pdf *.jpg *.jpeg *.png)")
    return purchase_originals.load_file(path) if path else current


def save_original(parent, session, invoice_id, original):
    suffix = Path(original.filename).suffix.lower()
    path, _ = QFileDialog.getSaveFileName(parent, "حفظ وفتح الفاتورة الأصلية",
                                        original.filename, f"(*{suffix})")
    if not path:
        return
    if Path(path).suffix.lower() != suffix:
        raise PurchaseError("احتفظ بامتداد الملف الأصلي")
    fresh = purchase_originals.read(session.con, session.user, invoice_id)
    target = QSaveFile(path)
    target.setDirectWriteFallback(False)
    if not target.open(QIODevice.OpenModeFlag.WriteOnly):
        raise PurchaseError("تعذر فتح مسار حفظ الفاتورة الأصلية")
    try:
        if target.write(fresh.content) != len(fresh.content) or not target.commit():
            raise PurchaseError("تعذر حفظ الفاتورة الأصلية")
    finally:
        if target.isOpen():
            target.cancelWriting()
    if not QDesktopServices.openUrl(QUrl.fromLocalFile(path)):
        raise PurchaseError("تم حفظ الملف؛ افتحه من مكان الحفظ")


class OriginalPreview(Modal):
    def __init__(self, session, invoice_id, parent=None):
        super().__init__("الفاتورة الأصلية", parent)
        self.session = session
        self.invoice_id = invoice_id
        self.original = purchase_originals.read(session.con, session.user, invoice_id)
        label = muted(ltr(self.original.filename))
        label.setWordWrap(True)
        self.body.addWidget(label)
        if self.original.media_type.startswith("image/"):
            pixmap = QPixmap()
            if not pixmap.loadFromData(self.original.content):
                raise PurchaseError("تعذر عرض الصورة")
            preview = QLabel()
            preview.setPixmap(pixmap.scaled(420, 320, Qt.AspectRatioMode.KeepAspectRatio,
                                           Qt.TransformationMode.SmoothTransformation))
            preview.setAlignment(Qt.AlignmentFlag.AlignCenter)
            self.body.addWidget(preview)
        else:
            self.body.addWidget(muted("اختر مكان حفظ PDF لفتحه في قارئ المستندات على جهازك."))
        save = icon_button("حفظ وفتح الأصل", "fa6-download")
        save.clicked.connect(self.save)
        self.body.addWidget(save)
        self.add_close_footer()

    def save(self):
        try:
            save_original(self, self.session, self.invoice_id, self.original)
        except PurchaseError as error:
            self.notice.show_message(str(error))
