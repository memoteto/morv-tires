"""Simple shortage selection and optional supplier entry for purchase requests."""
import uuid
from dataclasses import dataclass
from datetime import date

from PySide6.QtCore import QModelIndex, Qt
from PySide6.QtGui import QBrush, QColor
from PySide6.QtWidgets import QLineEdit

from morv.core import item_kinds
from morv.core.text import ltr
from morv.infra import purchase_requests as requests, suppliers
from morv.infra.db.connection import DatabaseFailure
from morv.ui import theme
from morv.ui.adaptive_layout import AdaptiveFields
from morv.ui.document_table import DocumentEditor, DocumentTableDialog
from morv.ui.item_search import ItemSearch
from morv.ui.party_search import PartySearch
from morv.ui.table_model import TupleModel
from morv.ui.widgets import field, icon_button, muted, space_button_icon

MAX_WARNED = 5


@dataclass(frozen=True)
class Preset:
    """Lines a caller already confirmed (item id, quantity) and the note describing how they were found."""
    lines: tuple
    notes: str = ""
    names: tuple = ()           # (item id, name) pairs, so an unavailable item can be named to the user


class NeedsModel(TupleModel):
    QTY = 4
    REMOVE = 5

    def __init__(self, rows):
        center = Qt.AlignmentFlag.AlignCenter
        leading = Qt.AlignmentFlag.AlignLeading | Qt.AlignmentFlag.AlignVCenter
        super().__init__([
            ("", lambda r: ""), ("الصنف", lambda r: r[2]),
            ("الرصيد", lambda r: ltr(r[3])), ("حد الطلب", lambda r: ltr(r[4])),
            ("المطلوب", lambda r: ltr(r[5])), ("", lambda r: ""),
        ], column_alignments=(center, leading, center, center, center, center))
        self.checked_ids = set()
        self.manual_ids = set()
        self.cell_icons[self.REMOVE] = "fa6-trash-can"
        self.reset_rows(rows)

    def flags(self, index):
        flags = super().flags(index)
        if index.isValid() and index.column() == self.QTY:
            flags |= Qt.ItemFlag.ItemIsEditable
        return flags

    def data(self, index, role=Qt.ItemDataRole.DisplayRole):
        if index.isValid():
            row = self.rows[index.row()]
            if index.column() == self.REMOVE:
                if row[0] not in self.manual_ids:
                    return None
                if role in (Qt.ItemDataRole.ToolTipRole, Qt.ItemDataRole.AccessibleTextRole):
                    return "إزالة الصنف من الطلب"
            if role == Qt.ItemDataRole.EditRole and index.column() == self.QTY:
                return row[5]
            if role == Qt.ItemDataRole.ToolTipRole and index.column() == self.QTY:
                return "اضغط لتعديل الكمية المطلوبة"
            if role == Qt.ItemDataRole.ForegroundRole and index.column() == 2:
                if row[3] <= 0 or row[3] < row[4]:
                    color = "danger" if row[3] <= 0 else "warn"
                    return QBrush(QColor(theme.current_colors()[color]))
        return super().data(index, role)

    def setData(self, index, value, role=Qt.ItemDataRole.EditRole):
        if index.isValid() and index.column() == self.QTY and role == Qt.ItemDataRole.EditRole:
            if type(value) is not int or not 1 <= value <= requests.MAX_QTY:
                return False
            row = self.rows[index.row()]
            self.rows[index.row()] = (*row[:5], value)
            self.dataChanged.emit(index, index)
            return True
        return super().setData(index, value, role)

    def select_all(self, selected):
        self.checked_ids = {row[0] for row in self.rows} if selected else set()
        if self.rows:
            self.dataChanged.emit(self.index(0, 0), self.index(len(self.rows) - 1, 0),
                                  [Qt.ItemDataRole.CheckStateRole])

    def remove_manual(self, row):
        if not 0 <= row < len(self.rows) or self.rows[row][0] not in self.manual_ids:
            return
        identity = self.rows[row][0]
        self.beginRemoveRows(QModelIndex(), row, row)
        self.checked_ids.discard(identity)
        self.manual_ids.discard(identity)
        self.rows.pop(row)
        self.endRemoveRows()

    def selected_lines(self):
        return tuple((row[0], row[5]) for row in self.rows if row[0] in self.checked_ids)


class NeedsEditor(DocumentEditor):
    def __init__(self, parent):
        super().__init__(parent, consume_return=True, highlight_editable=True)

    def createEditor(self, parent, option, index):
        if index.column() != NeedsModel.QTY:
            return None
        editor = self.quantity_editor(parent, requests.MAX_QTY)
        editor.setMinimum(1)
        self.active_editor = editor
        return editor


class PurchaseRequestDialog(DocumentTableDialog):
    def __init__(self, session, original=None, parent=None, preset=None):
        super().__init__("تعديل طلب الشراء" if original else "طلب شراء جديد", parent)
        self.session, self.original = session, original
        self.skipped = []
        self.saved = None
        self.request_key = uuid.uuid4().hex
        self.supplier_id = None
        self.party = PartySearch(self, label="المورد (اختياري)",
                                 lookup=lambda query, limit: suppliers.search(session.con, query, limit=limit),
                                 pick=self.pick_supplier, new=lambda _: None, can_new=lambda: False)
        self.party.setPlaceholderText("اختر المورد أو اكتب اسمه")
        self.party.setMaxLength(200)
        self.notes = QLineEdit()
        self.notes.setMaxLength(2000)
        self.notes.setPlaceholderText("ملاحظات")
        self.search = ItemSearch(self, lambda: item_kinds.STOCKED, on_pick=self.add_item, allow_new=False)
        self.search.setPlaceholderText("اسم الصنف أو الكود أو المقاس")
        self.body.addWidget(AdaptiveFields(
            (field("إضافة صنف", self.search), field("المورد (اختياري)", self.party)),
            column_weights=(2, 1)))
        rows = requests.needs(session.con, session.user)
        shortage_ids = {row[0] for row in rows}
        if original:
            self.party.commit_text(original.supplier_name)
            self.supplier_id = original.supplier_id
            self.notes.setText(original.notes)
            current = {r[0]: r for r in rows}
            ordered = []
            for line in original.lines:
                row = current.pop(line.item_id, None)
                if row is None:
                    found = requests.needs(session.con, session.user, line.item_id)
                    row = found[0] if found else (line.item_id, line.code, line.name, 0, 0, 0)
                ordered.append((*row[:5], line.qty))
            rows = ordered + list(current.values())
        elif preset:
            self.notes.setText(preset.notes)
            current = {r[0]: r for r in rows}
            ordered = []
            for item_id, qty in preset.lines:
                row = current.pop(item_id, None)
                if row is None:
                    found = requests.needs(session.con, session.user, item_id)
                    if not found:
                        self.skipped.append(item_id)          # never dropped silently: named and blocks saving
                        continue
                    row = found[0]
                ordered.append((*row[:5], qty))
            rows = ordered + list(current.values())
        self.model = NeedsModel(rows)
        if original:
            self.model.checked_ids = {line.item_id for line in original.lines}
            self.model.manual_ids = self.model.checked_ids - shortage_ids
        elif preset:
            self.model.checked_ids = {line[0] for line in ordered}          # only what the caller confirmed
            self.model.manual_ids = self.model.checked_ids - shortage_ids
        self.view = self.add_document_table(
            self.model, NeedsEditor, stretch_column=1, select_all=self.select_all,
            column_weights={1: 4, 2: 1, 3: 1, 4: 1}, compact_columns={NeedsModel.REMOVE: self.remove_width},
            empty_text="لا توجد أصناف ناقصة. يمكنك إضافة صنف من البحث.")
        self.view.clicked.connect(self.remove_clicked)
        self.refresh_remove_column()
        self.earlier = muted("")
        self.earlier.setWordWrap(True)
        self.earlier.setTextFormat(Qt.TextFormat.PlainText)
        self.earlier.hide()
        self.body.addWidget(self.earlier)
        self._earlier_cache = {}
        self._shown_earlier = ()
        self._submitted = False
        self.notes_toggle = icon_button("إضافة ملاحظات", "fa6-plus")
        space_button_icon(self.notes_toggle)
        self.notes_toggle.setCheckable(True)
        self.notes_toggle.setObjectName("link")
        self.notes.hide()
        self.notes_toggle.toggled.connect(self.notes.setVisible)
        self.body.addWidget(self.notes)
        if self.notes.text():
            self.notes_toggle.setChecked(True)
        self.save_btn = self.add_footer("حفظ الطلب", self.save)
        self.save_btn.setAutoDefault(False)
        self.add_footer_widget(self.notes_toggle, trailing=True)
        self._focused_enter_filter.watch(self.notes_toggle)      # Enter elsewhere must not toggle the notes
        for signal in (self.model.dataChanged, self.model.rowsInserted, self.model.rowsRemoved):
            signal.connect(self.refresh_save)
            signal.connect(self.refresh_earlier)
        for signal in (self.model.rowsInserted, self.model.rowsRemoved):
            signal.connect(self.refresh_remove_column)
        if self.skipped:
            names = dict(preset.names)
            self.notice.show_message(
                "لم يعد متاحًا للطلب (غير موجود أو غير نشط): "
                + "؛ ".join(names.get(i, str(i)) for i in self.skipped)
                + ". ألغِ وراجع الاختيار في القائمة قبل الحفظ.", "warn")
        self.refresh_save()
        self.refresh_earlier()

    def pick_supplier(self, row):
        self.supplier_id = row[0]
        self.party.commit_text(row[1])

    def select_all(self, selected):
        self.editor.finish()
        self.model.select_all(selected)

    def add_item(self, item_id, _kind, _name):
        self.editor.finish()
        for i, row in enumerate(self.model.rows):
            if row[0] == item_id:
                self.model.checked_ids.add(item_id)
                self.model.dataChanged.emit(self.model.index(i, 0), self.model.index(i, 0))
                self.view.setCurrentIndex(self.model.index(i, NeedsModel.QTY))
                return
        try:
            found = requests.needs(self.session.con, self.session.user, item_id)
            if not found:
                raise requests.RequestError("اختر صنفًا مخزنيًا نشطًا")
        except (requests.RequestError, DatabaseFailure) as error:
            self.notice.show_message(str(error))
            return
        row = found[0]
        self.model.checked_ids.add(item_id)
        self.model.manual_ids.add(item_id)
        self.model.append_rows([(*row[:5], max(1, row[5]))])
        self.view.setCurrentIndex(self.model.index(len(self.model.rows) - 1, NeedsModel.QTY))

    def remove_clicked(self, index):
        if index.column() == NeedsModel.REMOVE:
            self.editor.finish()
            self.model.remove_manual(index.row())

    def remove_width(self):
        for row, values in enumerate(self.model.rows):
            if values[0] in self.model.manual_ids:
                return self.view.sizeHintForIndex(self.model.index(row, NeedsModel.REMOVE)).width() + 1
        return 1

    def refresh_remove_column(self, *_args):
        self.view.setColumnHidden(NeedsModel.REMOVE, not self.model.manual_ids)
        self.view.columns.schedule()

    def refresh_earlier(self, *_args):
        """Warn about earlier requests listing a chosen item; never reduces the need or blocks saving."""
        wanted = sorted(self.model.checked_ids)
        missing = [i for i in wanted if i not in self._earlier_cache]
        if missing:
            self._read_earlier(missing)
        names = {row[0]: row[2] for row in self.model.rows}
        lines = []
        unverified = [names.get(i, str(i)) for i in wanted if self._earlier_cache.get(i) is None]
        if unverified:       # a failed lookup is "could not check", never "no earlier request"
            lines.append("• تعذر التحقق من الطلبات السابقة لـ: " + "؛ ".join(unverified))
        for item_id in wanted:
            earlier = self._earlier_cache.get(item_id)
            if not earlier:
                continue
            last = earlier[0]
            more = f" (و{ltr(len(earlier) - 1)} طلبات أخرى)" if len(earlier) > 1 else ""
            supplier = f" · المورد {last.supplier}" if last.supplier else ""
            lines.append(f"• {names.get(item_id, '')}: في {ltr(last.number)} بتاريخ {ltr(last.day)} بكمية "
                         f"{ltr(last.qty)}{supplier}{more}")
        if len(lines) > MAX_WARNED:
            lines = [*lines[:MAX_WARNED], f"و{ltr(len(lines) - MAX_WARNED)} أصناف أخرى مدرجة في طلبات سابقة"]
        self.earlier.setVisible(bool(lines))
        self.earlier.setText("\n".join(["تنبيه: أصناف مدرجة في طلبات شراء سابقة، وتنفيذها غير مؤكد في النظام "
                                        "ولا يُخصم منها من الحاجة:", *lines]) if lines else "")
        self._shown_earlier = self.earlier_key(wanted)

    def _read_earlier(self, ids):
        """Fill the cache from the database; None marks an item whose lookup failed."""
        try:
            found = requests.earlier_requests(self.session.con, self.session.user, ids,
                                              self.original.id if self.original else None)
            self._earlier_cache.update({i: found.get(i, []) for i in ids})
        except (requests.RequestError, DatabaseFailure):
            self._earlier_cache.update({i: None for i in ids})

    def earlier_key(self, wanted):
        """What the warning says, as comparable data: each earlier request in full, or None when unverified."""
        return tuple((i, None if self._earlier_cache.get(i) is None else
                      tuple((e.number, e.day, e.qty, e.supplier) for e in self._earlier_cache[i])) for i in wanted)

    def reread_earlier(self) -> bool:
        """Read the newest earlier requests just before saving; True when what the user saw still holds.

        When it changed, or could not be checked this time, the warning is redrawn and the save waits for a
        second click. The warning stays advisory: it never blocks the purchase or reduces a quantity.
        """
        wanted = sorted(self.model.checked_ids)
        self._read_earlier(wanted)
        if self.earlier_key(wanted) == self._shown_earlier:
            return True
        self.refresh_earlier()
        self.notice.show_message("تغيّرت الطلبات السابقة لهذه الأصناف أو تعذر التحقق منها؛ راجع التنبيه ثم احفظ مجددًا", "warn")
        return False

    def refresh_save(self, *_args):
        self.save_btn.setEnabled(bool(self.model.checked_ids) and not self.skipped)

    def save(self):
        self.editor.finish()
        if not self._submitted and not self.reread_earlier():
            return
        original = self.original
        name = self.party.text().strip()
        supplier_id = self.supplier_id if name and not self.party.pending and name == self.party.selected_text else None
        try:
            self.saved = requests.save(
                self.session.con, self.session.user, request_key=self.request_key,
                day=original.day if original else date.today().isoformat(),
                lines=self.model.selected_lines(), supplier_id=supplier_id, supplier_name=name,
                notes=self.notes.text(), request_id=original.id if original else None,
                expected_revision=original.revision_id if original else None)
        except (requests.RequestError, DatabaseFailure) as error:
            self.notice.show_message(str(error))
            return
        self._submitted = True               # a replay with the same key is not a new decision to warn about
        self.accept()
