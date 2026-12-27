"""Battery warranty UI: serial entry dialog, POS row hooks, search screen and the return panel."""
import uuid
from datetime import date

from PySide6.QtCore import QTimer, Qt, Signal
from PySide6.QtGui import QBrush, QColor
from PySide6.QtWidgets import QCheckBox, QComboBox, QDialog, QHBoxLayout, QLabel, QLineEdit, QPushButton, QSpinBox, QVBoxLayout, QWidget

from morv.core.text import ltr
from morv.infra import warranties
from morv.infra.logs import log
from morv.infra.warranties import Entry, WarrantyError
from morv.ui import icons, theme, tokens
from morv.ui.document_table import DocumentTableDialog
from morv.ui.modal import Modal
from morv.ui.table_model import TupleModel
from morv.ui.widgets import DateEdit, chip, field, ltr_edit, muted

MAX_UNITS = 50      # serial boxes one dialog shows; more units are completed from the invoice later
STATUS_LABELS = {"active": "ساري", "expired": "منتهٍ", "closed": "مغلق بمرتجع"}
STATUS_TONE = {"active": "success", "expired": "warn", "closed": "danger"}
UNIT_LABELS = (("day", "يوم"), ("month", "شهر"), ("year", "سنة"), ("custom", "فترة مخصصة"))
SOURCE_LABELS = {"manual": "يدوي", "item": "من بيانات الصنف", "supplier": "المورد"}


def as_entries(dicts) -> list[Entry]:
    return [Entry(d["serial"], d["start"], d["end"], d.get("terms", ""), d.get("source", "manual"),
                  d.get("replaces_id")) for d in dicts]


def replace_choices(con, customer_id) -> list[tuple[int, str]]:
    """Closed, not yet replaced warranties of the customer, offered when a sale replaces a unit."""
    if not customer_id:
        return []
    return [(f.id, f"{ltr(f.serial)} — {ltr(f.invoice)}") for f in warranties.closed_for_customer(con, customer_id)]


class WarrantyEntryDialog(Modal):
    """One warranty per ticked unit: internal number made on posting, maker serial optional."""

    def __init__(self, con, *, item_name, capacity, sale_day, months=None, existing=(), others=(),
                 choices=(), parent=None):
        super().__init__("ضمان وأرقام تسلسلية", parent)
        self.con, self.sale_day, self.months, self.others = con, sale_day, months, list(others)
        self.entries: list[dict] | None = None
        self._accepted = bool(existing) and existing[0].get("source") == "item"
        shown = min(capacity, MAX_UNITS)
        hint = (f"{item_name} — الكمية {ltr(str(capacity))}. اختر الوحدات التي يُسجَّل لها ضمان؛ رقم الضمان "
                "الداخلي يُولَّد تلقائيًا عند اعتماد الفاتورة، والرقم التسلسلي للمصنّع اختياري.")
        self.body.addWidget(muted(hint, plain=True))
        self.start, self.end = DateEdit(optional=True, allow_future=True), DateEdit(optional=True, allow_future=True)
        self.amount = QSpinBox()
        self.amount.setSpecialValueText("—")
        self.amount.setAlignment(Qt.AlignmentFlag.AlignCenter)
        self.unit = QComboBox()
        for unit, label in UNIT_LABELS:
            self.unit.addItem(label, unit)
        self.unit.setCurrentIndex(self.unit.findData("month"))
        self._busy = False
        self._set_amount_limit()
        duration = QHBoxLayout()
        duration.addWidget(field("مدة الضمان", self.amount), 1)
        duration.addWidget(field("الوحدة", self.unit), 1)
        self.body.addLayout(duration)
        row = QHBoxLayout()
        row.addWidget(field("بداية الضمان", self.start), 1)
        row.addWidget(field("نهاية الضمان", self.end), 1)
        self.body.addLayout(row)
        self.start.setText(sale_day)
        self.amount.valueChanged.connect(self._recalc)
        self.unit.currentIndexChanged.connect(self._unit_changed)
        self.start.textChanged.connect(self._recalc)
        self.end.textChanged.connect(self._end_edited)
        if months:
            self.suggestion = QHBoxLayout()
            self.suggestion_text = muted(f"المدة المسجلة للصنف: {ltr(str(months))} شهرًا (للمراجعة فقط)")
            self.suggestion_btn = QPushButton("تطبيق المقترح")
            self.suggestion_btn.clicked.connect(self.apply_suggestion)
            self.suggestion.addWidget(self.suggestion_text, 1)
            self.suggestion.addWidget(self.suggestion_btn)
            self.body.addLayout(self.suggestion)
        self.terms = QLineEdit()
        self.terms.setPlaceholderText("شروط الضمان (اختياري)")
        self.body.addWidget(field("شروط الضمان", self.terms))
        self.serials: list[QLineEdit] = []
        self.units: list[QCheckBox] = []
        self.replaces: list[QComboBox | None] = []
        for number in range(1, shown + 1):
            line = QHBoxLayout()
            unit = QCheckBox(f"وحدة {ltr(str(number))}" if shown > 1 else "ضمان")
            unit.setChecked(True)
            self.units.append(unit)
            line.addWidget(unit)
            edit = ltr_edit("الرقم التسلسلي للمصنّع (اختياري)")
            edit.setEnabled(True)
            unit.toggled.connect(edit.setEnabled)
            self.serials.append(edit)
            line.addWidget(edit, 1)
            combo = None
            if choices:
                combo = QComboBox()
                combo.addItem("لا يستبدل ضمانًا", None)
                for wid, label in choices:
                    combo.addItem(f"يستبدل {label}", wid)
                line.addWidget(combo, 1)
                unit.toggled.connect(combo.setEnabled)
            self.replaces.append(combo)
            self.body.addLayout(line)
        if capacity > shown:
            self.body.addWidget(muted(f"يظهر أول {ltr(str(shown))} وحدة؛ أكمل الباقي من الفاتورة لاحقًا."))
        if existing:
            for unit in self.units[len(existing):]:
                unit.setChecked(False)         # only the units already recorded stay ticked when reopening
        for i, entry in enumerate(existing):
            if i >= shown:
                break
            self.serials[i].setText(entry["serial"])
            combo = self.replaces[i]
            if combo is not None and entry.get("replaces_id") is not None:
                combo.setCurrentIndex(max(0, combo.findData(entry["replaces_id"])))
        if existing:
            self._busy = True
            self.start.setText(existing[0]["start"])
            self.end.setText(existing[0]["end"])
            self._busy = False
            self._show_duration(existing[0]["start"], existing[0]["end"])
            self.terms.setText(existing[0].get("terms", ""))
        self.add_footer("اعتماد", self.save)

    def _set_amount_limit(self) -> None:
        self.amount.setMaximum(warranties.MAX_DURATION.get(self.unit.currentData(), 0))

    def _custom(self) -> bool:
        return self.unit.currentData() == "custom"

    def _unit_changed(self) -> None:
        self.amount.setEnabled(not self._custom())
        self._set_amount_limit()
        self._recalc()

    def _recalc(self, *_args) -> None:
        """A duration (or a new start) rewrites the end date; a custom period leaves both dates alone."""
        if self._busy or self._custom():
            return
        if not self.amount.value() or not self.start.text():
            if self.end.text():                       # a cleared duration leaves no stale end date behind
                self._busy = True
                self.end.setText("")
                self._busy = False
            return
        try:
            end = warranties.end_for(self.start.text(), self.amount.value(), self.unit.currentData())
        except (ValueError, OverflowError):
            self.notice.show_message("بداية الضمان أو المدة غير صالحة")
            return
        self.notice.show_message("")
        self._busy = True
        self.end.setText(end)
        self._busy = False

    def _end_edited(self, *_args) -> None:
        """Typing an end date by hand turns the period into a custom one."""
        if self._busy or self._custom():
            return
        self.unit.setCurrentIndex(self.unit.findData("custom"))

    def _show_duration(self, start: str, end: str) -> None:
        found = warranties.duration_of(start, end)
        self._busy = True
        if found is None:
            self.unit.setCurrentIndex(self.unit.findData("custom"))
        else:
            self.unit.setCurrentIndex(self.unit.findData(found[1]))
            self._set_amount_limit()
            self.amount.setValue(found[0])
            if self.amount.value() != found[0]:       # never show a different duration than the dates hold
                self.unit.setCurrentIndex(self.unit.findData("custom"))
        self.amount.setEnabled(not self._custom())
        self._busy = False

    def apply_suggestion(self) -> None:
        start = self.start.text() or self.sale_day
        try:
            end = warranties.add_months(start, self.months)
        except ValueError:
            self.notice.show_message("بداية الضمان غير صالحة")
            return
        self.start.setText(start)
        self._busy = True
        self.end.setText(end)
        self._busy = False
        self._show_duration(start, end)
        self._accepted = True
        self.notice.show_message("")

    def save(self) -> None:
        typed = [(i, self.serials[i].text().strip()) for i, unit in enumerate(self.units) if unit.isChecked()]
        if not typed:
            self.entries = []
            self.accept()
            return
        start, end = self.start.text(), self.end.text()
        if not start or not end:
            self.notice.show_message("حدّد بداية الضمان ونهايته، أو ألغِ اختيار الوحدات.")
            return
        if start < self.sale_day:
            self.notice.show_message("بداية الضمان قبل تاريخ الفاتورة")
            return
        picked = [self.replaces[i].currentData() for i, _ in typed if self.replaces[i] is not None]
        picked = [p for p in picked if p is not None]
        if len(set(picked)) != len(picked):
            self.notice.show_message("لا يُستبدل الضمان نفسه بأكثر من وحدة")
            return
        entries = [{"serial": text, "start": start, "end": end, "terms": self.terms.text().strip(),
                    "source": "manual",
                    **({"replaces_id": self.replaces[i].currentData()}
                       if self.replaces[i] is not None and self.replaces[i].currentData() is not None else {})}
                   for i, text in typed]
        try:
            shaped = warranties.check(self.con, [*as_entries(self.others), *as_entries(entries)])
        except WarrantyError as exc:
            self.notice.show_message(str(exc))
            return
        mine = shaped[len(shaped) - len(entries):]
        # The item's months count as the source only while the dates still match them exactly.
        if self._accepted and self.months and all(
                e.end_date == warranties.add_months(e.start_date, self.months) for e in mine):
            for d in entries:
                d["source"] = "item"
        for d, e in zip(entries, mine, strict=True):
            d["serial"] = e.serial
        self.entries = entries
        self.accept()


# ---------- POS rows ----------
def attach_row_button(page, row: dict, cell_layout) -> None:
    """Optional per-row warranty button of a battery line, in the row's DOT cell."""
    button = QPushButton("ضمان")
    button.setObjectName("link")
    button.setToolTip("ضمان وأرقام تسلسلية للبطارية (اختياري)")
    button.clicked.connect(lambda _=False: edit_row(page, row))
    row["warranty_btn"] = button
    cell_layout.addWidget(button)


def set_row_entries(row: dict, entries) -> None:
    row["warranty"] = [dict(e) for e in entries]
    button = row.get("warranty_btn")
    if button is not None:
        count = len(row["warranty"])
        button.setText(f"ضمان ({ltr(str(count))})" if count else "ضمان")


def edit_row(page, row: dict) -> None:
    con = page.session.con
    others = [d for other in page._rows if other is not row for d in other.get("warranty", [])]
    dialog = WarrantyEntryDialog(
        con, item_name=row["name"], capacity=row["qty_spin"].value(), sale_day=date.today().isoformat(),
        months=warranties.default_months(con, row["item_id"]), existing=row["warranty"], others=others,
        choices=replace_choices(con, page._customer[0]), parent=page)
    try:
        if dialog.exec() == QDialog.DialogCode.Accepted:
            set_row_entries(row, dialog.entries)
    finally:
        dialog.deleteLater()


def plan_for_post(con, rows, sale_day: str) -> tuple[list, str | None]:
    """Entries per invoice line to record after posting, or the Arabic reason one must be corrected first."""
    plan, taken = [], []
    for line_no, row in enumerate(rows, start=1):
        entries = row.get("warranty") or []
        if not entries:
            continue
        label = f"الصنف {line_no} ({row['name']})"
        if len(entries) > row["qty_spin"].value():
            return [], f"{label}: عدد وحدات الضمان أكبر من الكمية؛ عدّل الضمان أو الكمية."
        try:
            shaped = warranties.check(con, [*taken, *as_entries(entries)])
        except WarrantyError as exc:
            return [], f"{label}: {exc}؛ صحّح الرقم أو امسحه من زر الضمان."
        if any(e.start_date < sale_day for e in shaped[len(taken):]):
            return [], f"{label}: بداية الضمان قبل تاريخ الفاتورة"
        plan.append((line_no, shaped[len(taken):]))
        taken = shaped
    return plan, None


def record_posted(session, sale_id: int, plan: list, record_key: str | None = None) -> str | None:
    """Record after the sale posted; a failure never undoes the sale and comes back as a notice.

    The invoice's own request key makes a repeated approval find these rows again instead of recording twice."""
    if not plan:
        return None
    try:
        warranties.record_sale(session.con, session.user, sale_id=sale_id, per_line=dict(plan), record_key=record_key)
    except WarrantyError as exc:
        reason = str(exc)
    except Exception:
        log.exception("Warranty recording after a posted sale failed unexpectedly")
        reason = "خطأ غير متوقع"
    else:
        return None
    entered = [e for _line, entries in plan for e in entries]
    serials = "، ".join(ltr(e.serial) for e in entered if e.serial)
    detail = f"وحدات الضمان: {ltr(str(len(entered)))}" + (f". الأرقام التسلسلية: {serials}" if serials else "")
    return f"رُحِّلت الفاتورة لكن لم يُسجَّل الضمان ({reason}). {detail}. سجّله من الفاتورة في قائمة فواتير البيع."


# ---------- Register on an existing invoice ----------
def register_for_sale(parent, session, sale_id: int) -> int:
    """Offer each battery line with unregistered units; returns how many warranties were recorded."""
    con = session.con
    lines = [ln for ln in warranties.battery_lines(con, sale_id) if ln.qty > ln.held]
    done = 0
    for n, ln in enumerate(lines, start=1):
        title = f"{ln.item} ({ltr(str(n))}/{ltr(str(len(lines)))})" if len(lines) > 1 else ln.item
        dialog = WarrantyEntryDialog(
            con, item_name=title, capacity=ln.qty - ln.held, sale_day=ln.sale_date,
            months=warranties.default_months(con, ln.item_id), choices=replace_choices(con, ln.customer_id),
            parent=parent)
        try:
            if dialog.exec() != QDialog.DialogCode.Accepted or not dialog.entries:
                continue
            try:
                warranties.record_sale(con, session.user, sale_id=sale_id,
                                       per_line={ln.line_no: as_entries(dialog.entries)}, record_key=uuid.uuid4().hex)
            except WarrantyError as exc:
                from morv.ui.widgets import info
                info(parent, "تسجيل الضمان", str(exc), error=True)
            else:
                done += len(dialog.entries)
        finally:
            dialog.deleteLater()
    return done


# ---------- Search screen ----------
class _FoundModel(TupleModel):
    def data(self, index, role=Qt.ItemDataRole.DisplayRole):
        if index.isValid() and index.column() == 8 and role == Qt.ItemDataRole.ForegroundRole:
            return QBrush(QColor(theme.current_colors()[STATUS_TONE[self.rows[index.row()].status]]))
        return super().data(index, role)


class WarrantySearchDialog(DocumentTableDialog):
    """Find warranties by invoice number, serial or customer mobile and show their status."""

    release_on_close = True

    def __init__(self, session, parent=None, query: str = ""):
        super().__init__("الضمان", parent)
        self.session = session
        self.search = QLineEdit()
        self.search.setPlaceholderText("رقم الضمان أو الرقم التسلسلي للمصنّع أو رقم الفاتورة أو موبايل العميل أو اسمه")
        self.search.setClearButtonEnabled(True)
        self.search.addAction(icons.icon("fa6-magnifying-glass", tokens.ICON_MUTED, 16),
                              QLineEdit.ActionPosition.LeadingPosition)
        self.body.addWidget(field("بحث في الضمانات", self.search))
        self.note = muted("")
        self.body.addWidget(self.note)
        self.model = _FoundModel([
            ("رقم الضمان", lambda f: ltr(f.warranty_no)),
            ("الرقم التسلسلي للمصنّع", lambda f: ltr(f.maker_serial) if f.maker_serial else "—"),
            ("الصنف", lambda f: f.item),
            ("الفاتورة", lambda f: ltr(f.invoice)), ("العميل", lambda f: f.customer or "—"),
            ("البداية", lambda f: ltr(f.start_date)), ("النهاية", lambda f: ltr(f.end_date)),
            ("الشروط", lambda f: f.terms or "—"), ("الحالة", lambda f: STATUS_LABELS[f.status]),
            ("المصدر", lambda f: SOURCE_LABELS.get(f.source, f.source))])
        self.view = self.read_only_table(self.model, self.body, {0: 2, 1: 2, 2: 3, 3: 2, 4: 2, 5: 2, 6: 2, 7: 3, 8: 2, 9: 2})
        status_row = QHBoxLayout()
        self.status_chip = chip("")
        self.status_chip.hide()
        status_row.addWidget(self.status_chip)
        status_row.addStretch(1)
        self.body.addLayout(status_row)
        self.add_close_footer()
        self._debounce = QTimer(self, singleShot=True, interval=200)
        self._debounce.timeout.connect(self.run)
        self.search.setText(query)
        self.search.textChanged.connect(lambda _text: self._debounce.start())
        self.view.selectionModel().selectionChanged.connect(self._selected)
        self.run()

    def run(self) -> None:
        text = self.search.text().strip()
        found = warranties.search(self.session.con, text) if text else []
        self.model.reset_rows(found)
        self.status_chip.hide()
        self.note.setText("اكتب رقم الضمان أو الرقم التسلسلي أو رقم الفاتورة أو الموبايل للبحث." if not text else
                          f"{ltr(str(len(found)))} ضمان" if found else
                          "لا توجد ضمانات مطابقة. لتسجيل ضمان لفاتورة افتحها من قائمة الفواتير واختر «تسجيل الضمان».")

    def selected(self):
        rows = self.view.selectionModel().selectedRows()
        return self.model.rows[rows[0].row()] if rows else None

    def _selected(self, *_args) -> None:
        found = self.selected()
        self.status_chip.setVisible(found is not None)
        if found is not None:
            tail = f" — {ltr(found.closed_return)}" if found.status == "closed" else f" حتى {ltr(found.end_date)}"
            self.status_chip.setText(f"{STATUS_LABELS[found.status]}{tail}")


# ---------- Return dialog ----------
class ReturnWarranties(QWidget):
    """Open serial warranties of a return: each returned unit is a ticked serial or confirmed unnumbered."""
    changed = Signal()

    def __init__(self, con, rows, parent=None):
        super().__init__(parent)
        self._sold = {r.sale_line_id: r for r in rows}
        self._open = warranties.open_for_lines(con, self._sold)
        self._quantities: dict[int, int] = {}
        self.model = TupleModel([("رقم الضمان", lambda w: ltr(w[2])),
                                 ("الرقم التسلسلي للمصنّع", lambda w: ltr(w[3]) if w[3] else "—"),
                                 ("الصنف", lambda w: self._sold[w[1]].item_name)])
        self.model.checked_ids = set()
        layout = QVBoxLayout(self)
        layout.setContentsMargins(0, 0, 0, 0)
        title = QLabel("ضمان البطاريات المرتجعة: حدّد أرقام الضمان المستردة")
        title.setObjectName("cardTitle")
        layout.addWidget(title)
        from morv.ui.summary_widgets import read_only_table
        self.view = read_only_table(self.model, layout, {0: 2, 1: 2, 2: 4})
        self.view.setMaximumHeight(tokens.LAYOUT["document_table_min"] + 3 * tokens.LAYOUT["adaptive_table_row_min"])
        self._confirm = {}
        for line_id in sorted({w[1] for w in self._open}):
            box = QCheckBox()
            box.setVisible(False)
            box.toggled.connect(lambda *_: self.changed.emit())
            self._confirm[line_id] = box
            layout.addWidget(box)
        self.model.dataChanged.connect(lambda *_: self._sync())
        self.setVisible(False)

    def refresh(self, quantities: dict[int, int]) -> None:
        """quantities maps sale_line_id to the quantity being returned now."""
        shown = [w for w in self._open if quantities.get(w[1], 0) > 0]
        for line_id in {w[1] for w in self._open}:
            was, now = self._is_full(line_id, self._quantities), self._is_full(line_id, quantities)
            ids = {w[0] for w in self._open if w[1] == line_id}
            if now and not was:
                if len(ids) <= quantities.get(line_id, 0):
                    self.model.checked_ids |= ids
            elif was and not now or quantities.get(line_id, 0) == 0:
                self.model.checked_ids -= ids
        self._quantities = dict(quantities)
        self.model.reset_rows(shown)
        self.setVisible(bool(shown))
        self._sync()

    def _ticked(self, line_id: int) -> int:
        return sum(1 for w in self._open if w[1] == line_id and w[0] in self.model.checked_ids)

    def _unrecorded(self, line_id: int) -> int:
        source = self._sold[line_id]
        return source.sold - source.returned - sum(1 for w in self._open if w[1] == line_id)

    def _owed(self, line_id: int) -> int:
        """Returned units of a partly returned line that are neither a ticked serial nor a full return."""
        qty = self._quantities.get(line_id, 0)
        return 0 if qty == 0 or self._is_full(line_id, self._quantities) else max(qty - self._ticked(line_id), 0)

    def _sync(self) -> None:
        for line_id, box in self._confirm.items():
            owed = self._owed(line_id)
            box.setVisible(owed > 0)
            box.setText(f"{self._sold[line_id].item_name}: {ltr(str(owed))} وحدة مرتجعة بلا أرقام تسلسلية مسجلة، أؤكد ذلك")
        self.changed.emit()

    def unnumbered(self) -> dict[int, int]:
        return {line_id: self._owed(line_id) for line_id, box in self._confirm.items()
                if self._owed(line_id) and box.isChecked()}

    def _is_full(self, line_id: int, quantities: dict) -> bool:
        source = self._sold[line_id]
        qty = quantities.get(line_id, 0)
        return qty > 0 and source.returned + qty == source.sold

    def selected(self) -> tuple[int, ...]:
        return tuple(sorted(w[0] for w in self._open
                            if w[0] in self.model.checked_ids and self._quantities.get(w[1], 0) > 0))

    def problem(self) -> str | None:
        per_line: dict[int, int] = {}
        for w in self._open:
            if w[0] in self.model.checked_ids and self._quantities.get(w[1], 0) > 0:
                per_line[w[1]] = per_line.get(w[1], 0) + 1
        for line_id, count in per_line.items():
            if count > self._quantities[line_id]:
                return (f"{self._sold[line_id].item_name}: عدد الأرقام التسلسلية المحددة أكبر من كمية المرتجع؛ "
                        "ألغِ تحديد الزائد.")
        for line_id in self._confirm:
            owed = self._owed(line_id)
            if owed and owed > self._unrecorded(line_id):
                return f"{self._sold[line_id].item_name}: حدّد الأرقام التسلسلية للوحدات المرتجعة."
            if owed and not self._confirm[line_id].isChecked():
                return (f"{self._sold[line_id].item_name}: حدّد الأرقام التسلسلية المرتجعة أو أكّد أن "
                        "الوحدات بلا أرقام مسجلة.")
        return None
