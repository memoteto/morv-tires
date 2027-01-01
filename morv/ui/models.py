"""Model/View table models for the screens."""
from PySide6.QtCore import QAbstractTableModel, QModelIndex, Qt

from morv.core.text import ltr
from morv.infra import backup, users
from morv.ui.audit_display import EXTRA_ACTIONS, detail_text


class AuditModel(QAbstractTableModel):
    HEADERS = ["الوقت", "المستخدم", "العملية", "التفاصيل"]
    PAGE = 200
    ACTIONS = {
        "login.ok": "دخول", "login.failed": "محاولة دخول فاشلة", "user.create": "إنشاء مستخدم",
        "user.activate": "تفعيل مستخدم", "user.deactivate": "إيقاف مستخدم", "user.role": "تغيير دور",
        "user.permission": "تعديل صلاحية", "user.password": "كلمة مرور", "setup.done": "الإعداد الأول",
        "backup.restore": "استعادة نسخة", "backup.password": "تغيير كلمة مرور النسخ",
        "backup.recovery_key": "مفتاح استرداد جديد", "backup.relink": "إعادة ربط الجهاز",
        "shop.save": "تعديل بيانات المحل", "settings.usb": "تغيير مجلد الفلاشة",
        "user.setup_resume": "استكمال الإعداد الأول",
        "items.fields": "تعديل حقول الصنف", "items.fields.add": "إضافة حقل للصنف",
        "item.create": "إضافة صنف", "item.update": "تعديل صنف", "item.delete": "حذف صنف",
        "item.activate": "تفعيل صنف", "item.deactivate": "إيقاف صنف",
        "customer.create": "إضافة عميل", "customer.update": "تعديل عميل", "customer.delete": "حذف عميل",
        "customer.activate": "تفعيل عميل", "customer.deactivate": "إيقاف عميل",
        "supplier.create": "إضافة مورد", "supplier.update": "تعديل مورد", "supplier.delete": "حذف مورد",
        "supplier.activate": "تفعيل مورد", "supplier.deactivate": "إيقاف مورد",
        "sale.post": "ترحيل بيع", "sale.return": "مرتجع بيع", "sale.trade_in": "تقييم قديم مستلم",
        "sale.return.trade_in": "تسوية قديم في مرتجع", "old_goods.sale": "بيع قديم", "purchase.post": "ترحيل شراء",
        "purchase.return": "مرتجع شراء", "purchase.return.reverse": "عكس مرتجع شراء",
        "partner.add": "إضافة شريك", "partner.activate": "تفعيل شريك", "partner.deactivate": "إيقاف شريك",
        "treasury.movement": "حركة خزينة", "treasury.reverse": "عكس حركة خزينة",
        "treasury.funding_link": "ربط التمويل التكميلي بحركة الصرف",
        "personal.creditor_add": "تسجيل مسؤول مموّل",
        "personal.funding_document": "ترحيل مستند مستحقات مسؤول",
        "personal.funding_link": "ربط مستحقات المسؤول بحركة الصرف",
        "opening.post": "اعتماد الأرصدة الافتتاحية", "opening.reverse": "عكس الأرصدة الافتتاحية",
        "installment.contract": "عقد تقسيط", "installment.payment": "تحصيل قسط",
        "installment.interest_recognise": "إثبات فوائد التقسيط",
        "installment.interest_reverse": "عكس إثبات فوائد التقسيط",
        "installment.payment_reverse": "عكس تحصيل قسط", "old_goods.sale_reverse": "عكس بيع قديم",
        "draft.create": "حفظ مسودة", "draft.delete": "حذف مسودة", "warranty.record": "تسجيل ضمان بطارية",
        "warranty.close": "إغلاق ضمان بمرتجع",
        "stock.adjust": "تسوية مخزون", "stock.adjust.reverse": "عكس تسوية مخزون",
        "expense.reclassify": "إعادة تصنيف مصروف", "expense.reclassify.reverse": "عكس إعادة تصنيف مصروف",
        "sale.qty_correct": "تصحيح كمية بيع", "sale.qty_correct.reverse": "عكس تصحيح كمية بيع",
        "sale.qty_correct.direct": "تصحيح كمية بيع مباشر", "sale.qty_correct.direct.reverse": "عكس تصحيح كمية بيع مباشر",
        "purchase.qty_correct.direct": "تصحيح كمية شراء", "purchase.qty_correct.direct.reverse": "عكس تصحيح كمية شراء",
        "profit.reserve": "تعديل احتياطي الأرباح", "profit.shares": "تحديد نسب الأرباح",
        "profit.distribute": "توزيع أرباح", "profit.reverse": "عكس توزيع أرباح",
        "period.lock": "إقفال فترة", "period.unlock": "فتح فترة",
        "receipt.post": "تحصيل من عميل", "receipt.reverse": "عكس تحصيل عميل",
        "deposit.deposit": "استلام دفعة مقدمة", "deposit.refund": "رد دفعة مقدمة",
        "deposit.apply": "تطبيق دفعة مقدمة",
        "bank.reconcile": "مطابقة بنك", "bank.reconcile.cancel": "إلغاء مطابقة بنك",
        "cash.close": "إقفال يومي", "cash.close.cancel": "إلغاء إقفال يومي",
        "safe.count": "جرد صندوق", "safe.count.cancel": "إلغاء جرد صندوق",
        "email.contact.change": "تعديل بيانات البريد الإلكتروني",
        "email.consent.restore": "إبطال موافقات البريد بعد الاستعادة",
        "email.settings.save": "تعديل إعدادات البريد الإلكتروني",
        **EXTRA_ACTIONS,
    }

    def __init__(self, con, *, can_read=None):
        super().__init__()
        self.con = con
        self.can_read = can_read
        self.filters = {}
        self.rows = []
        self.reload()

    def _allowed(self):
        return self.can_read is None or self.can_read()

    def _replace_rows(self, rows):
        self.beginResetModel()
        self.rows = rows
        self.endResetModel()

    def clear(self):
        self._replace_rows([])

    def set_filters(self, **filters):
        rows = users.audit_rows(self.con, self.PAGE, **filters) if self._allowed() else []
        self.filters = filters
        self._replace_rows(rows)

    def reload(self) -> None:
        self.set_filters(**self.filters)

    def load_more(self) -> int:
        if not self._allowed():
            self.clear()
            return 0
        if not self.rows:
            return 0
        more = users.audit_rows(self.con, self.PAGE, before_id=self.rows[-1][0], **self.filters)
        if more:
            self.beginInsertRows(QModelIndex(), len(self.rows), len(self.rows) + len(more) - 1)
            self.rows.extend(more)
            self.endInsertRows()
        return len(more)

    def rowCount(self, parent=None) -> int:
        return 0 if parent is not None and parent.isValid() else len(self.rows)

    def columnCount(self, parent=None) -> int:
        return 4

    def data(self, index, role=Qt.ItemDataRole.DisplayRole):
        if not index.isValid() or role not in (Qt.ItemDataRole.DisplayRole, Qt.ItemDataRole.ToolTipRole):
            return None
        _id, at, username, action, _entity, _eid, detail = self.rows[index.row()]
        if role == Qt.ItemDataRole.ToolTipRole:
            return (at, username or "—", action, detail or "")[index.column()]
        return (ltr(at), username or "—", self.ACTIONS.get(action, action),
                detail_text(action, detail))[index.column()]

    def headerData(self, section, orientation, role=Qt.ItemDataRole.DisplayRole):
        if role == Qt.ItemDataRole.DisplayRole and orientation == Qt.Orientation.Horizontal:
            return self.HEADERS[section]
        return None


class BackupsModel(QAbstractTableModel):
    HEADERS = ["التاريخ", "النوع", "الحجم", "التشفير"]

    def __init__(self):
        super().__init__()
        self.items: list[backup.BackupInfo] = []
        self.reload()

    def reload(self) -> None:
        self.beginResetModel()
        self.items = backup.list_backups()
        self.endResetModel()

    def rowCount(self, parent=None) -> int:
        return 0 if parent is not None and parent.isValid() else len(self.items)

    def columnCount(self, parent=None) -> int:
        return 4

    def data(self, index, role=Qt.ItemDataRole.DisplayRole):
        if role != Qt.ItemDataRole.DisplayRole:
            return None
        b = self.items[index.row()]
        size = f"{b.size_bytes / 1_048_576:.1f} MB" if b.size_bytes >= 1_048_576 else f"{b.size_bytes // 1024} KB"
        return (ltr(b.at.strftime("%Y-%m-%d %H:%M")), backup.KIND_LABELS.get(b.kind, b.kind), ltr(size),
                "مشفّرة" if b.encrypted else "غير مشفّرة")[index.column()]

    def headerData(self, section, orientation, role=Qt.ItemDataRole.DisplayRole):
        if role == Qt.ItemDataRole.DisplayRole and orientation == Qt.Orientation.Horizontal:
            return self.HEADERS[section]
        return None
