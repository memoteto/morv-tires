"""Review pasted supplier text before appending validated lines to the offer draft."""
from dataclasses import dataclass, replace
import re
from uuid import uuid4

from PySide6.QtCore import QEvent, QItemSelectionModel, QModelIndex, QPersistentModelIndex, Qt
from PySide6.QtGui import QBrush, QColor, QKeySequence, QShortcut, QTextCursor
from PySide6.QtWidgets import QAbstractItemView, QApplication, QComboBox, QDialog, QHBoxLayout, QLabel, QVBoxLayout, QWidget

from morv.core import countries, item_kinds, validate
from morv.core.money import fmt, parse_money, to_latin
from morv.core.offer_text import NOT_A_PRODUCT, ORIGIN_MISSING, identity_difference, match_candidates, near_matches, parse_offer_text, spec_mismatch
from morv.core.rfq import QuoteLine, QuoteTerms, RfqError, offer_content_key
from morv.core.text import ltr, norm_ar
from morv.infra import items
from morv.ui import theme
from morv.ui.document_table import DocumentEditor, DocumentTableDialog
from morv.ui.inventory_page import ItemDialog
from morv.ui.item_search import ItemSearch
from morv.ui.modal import ask
from morv.ui.table_model import TupleModel
from morv.ui.tokens import LAYOUT
from morv.ui.widgets import action_row, icon_button, ltr_edit, muted, rtl_message_edit, space_button_icon, whole_number


# Remove contact data without dropping the commercial wording that follows it.
_PHONE_GAP = r'(?:[^\S\r\n]|[.()-])*'
_CONTACT_PHONE = re.compile(
    rf'(?<!\d)\(?(?:(?:\+?2{_PHONE_GAP}0{_PHONE_GAP}(?:0{_PHONE_GAP})?|0{_PHONE_GAP})'
    rf'1{_PHONE_GAP}[0125]|(?:\+?966|0){_PHONE_GAP}5)(?:{_PHONE_GAP}\d){{8}}\)?(?!\d)')
_CONTACT_EMAIL = re.compile(r'(?i)[\w.+%-]+@[\w.-]+\.[a-z]{2,}')
_CONTACT_LABEL = re.compile(r'(?i)(?<!\w)(?:للتواصل|تليفون|موبايل|هاتف|واتساب|whatsapp|tel)(?!\w)\s*[:=-]?')


def commercial_text(notes):
    for match in reversed(tuple(_CONTACT_PHONE.finditer(to_latin(notes)))):
        notes = notes[:match.start()] + notes[match.end():]
    notes = _CONTACT_EMAIL.sub('', notes)
    notes = _CONTACT_LABEL.sub('', notes)
    return ' '.join(notes.split()).strip(' :;-،')


CONDITIONS_LIMIT = 2000


def joined_conditions(existing, added):
    return ' ؛ '.join(dict.fromkeys(filter(None, (existing, *added))))


def unmatched_reason(parsed, catalog):
    """The first fact that keeps the closest card from matching an otherwise readable line."""
    if parsed.status != 'item' or not (parsed.size or parsed.ah is not None):
        return ''
    if not catalog:
        return f'لا يوجد صنف {"بالمقاس " + ltr(parsed.size) if parsed.size else f"بسعة {parsed.ah} أمبير"}'
    reasons = [spec_mismatch(parsed, item) for item in catalog if item.active]
    # A card of the same maker explains more than any other card of the size
    closest = next((r for r in reasons if r and not r.startswith('الماركة')), '')
    return closest or next((r for r in reasons if r), '')


def marking_difference(parsed, item):
    """How the picked card's size or capacity contradicts the line; empty when it does not."""
    if parsed.size:
        stored = str(item.attrs.get('size') or '')
        try:
            same = validate.tire_size(stored)['size'] == parsed.size
        except validate.ValidationError:
            same = False
        if not same:
            return f'مقاس السطر {ltr(parsed.size)} والصنف {ltr(stored) if stored else "غير محدد"}'
    if parsed.ah is not None and not validate.same_amp_hours(item.attrs.get('ah', ''), parsed.ah):
        return f'سعة السطر {parsed.ah} والصنف {item.attrs.get("ah") or "غير محددة"}'
    return ''


def card_conflicts(parsed, item):
    """Facts of the line the card contradicts: confirming such a card is always asked about."""
    identity = identity_difference(parsed, item)
    marking = marking_difference(parsed, item)
    # The matcher's own rules (brand, qualifier, PR, load index, model) bind a hand-picked card too
    spec = '' if marking else spec_mismatch(parsed, item, brand=bool(parsed.brand or parsed.variants),
                                            identity=bool(parsed.code or parsed.barcode) and not identity)
    if spec.startswith('الموديل') and not parsed.model:
        spec = ''       # Unread words, not a stated model: already a parser doubt on the line
    return tuple(filter(None, (identity, marking, spec)))


def review_reasons(row):
    """Why this line may only be confirmed on its own; bulk and automatic confirmation both obey it."""
    if row.item is None:
        return ()
    try:
        typed = bool(row.price.strip()) and parse_money(row.price) != row.parsed.price
    except ValueError:
        typed = False
    # A price the user typed answers the parser's doubts about the price, and nothing else
    issues = [issue for issue in row.parsed.issues if not (typed and 'سعر' in issue)]
    return tuple(dict.fromkeys(filter(None, (*card_conflicts(row.parsed, row.item), row.picked_difference,
                                             row.origin_warning(), *issues))))


@dataclass
class ReviewRow:
    parsed: object
    candidate_count: int
    item: object
    price: str
    qty: str
    dot: str
    confirmed: bool
    excluded: bool = False
    duplicate: bool = False
    duplicate_confirmed: bool = False
    suggestion: str = ''          # why a preselected item still needs the user's confirmation
    near: tuple = ()              # (item, reason) the card cannot confirm: shown for review, never chosen silently
    picked_difference: str = ''   # how a card the user picked contradicts the line
    why: str = ''                 # why no card fits the line
    pool: tuple = ()              # items with the line's marking (near ones first): what the picker lists

    def is_heading(self):
        return self.parsed.status == 'context'

    def editable(self):
        return self.parsed.status != 'condition' and not self.is_heading()

    def display_item(self):
        if self.item is not None:
            return self.item.name
        marking = ltr(self.parsed.size) if self.parsed.size else (
            f'{self.parsed.ah} أمبير' if self.parsed.ah is not None else '')
        return ' · '.join(filter(None, (marking, self.parsed.brand))) or '—'

    def source_origin(self):
        return (self.parsed.origin or 'غير محدد') if self.editable() else '—'

    def origin_warning(self):
        if self.parsed.origin and self.item is not None:
            actual = str(self.item.attrs.get('origin') or '')
            if not countries.same(actual, self.parsed.origin):
                return f'بلد الصنع في بطاقة الصنف: {actual or "غير محدد"}'
        return ''

    def status(self):
        if self.parsed.status == 'condition':
            return 'شرط محفوظ للمراجعة'
        if self.is_heading():
            return 'عنوان المقاس'
        if self.excluded:
            return 'مستبعد'
        if self.duplicate:
            return 'صنف مكرر — معتمد' if self.confirmed else 'صنف مكرر'
        if self.confirmed:
            return 'جاهز'
        if self.item is None:
            if self.candidate_count > 1:
                return 'مطابقات متعددة'
            if self.near:
                return 'أصناف قريبة تحتاج مراجعة'
            return 'لا يوجد صنف مطابق' if self.parsed.brand and self.parsed.kind else 'اختر الصنف'
        return f'راجع: {self.suggestion}' if self.suggestion else 'راجع البيانات'

    def near_text(self):
        return ' · '.join(f'{item.name}: {reason}' for item, reason in self.near)

    def commercial_notes(self):
        return commercial_text(self.parsed.notes)

    def conditions(self):
        conditions = tuple(filter(None, (commercial_text(c) for c in self.parsed.conditions)))
        if not conditions and (self.parsed.status == 'condition' or
                               'السعر متعدد أو مشروط، حدده يدويًا' in self.parsed.issues):
            conditions = (self.commercial_notes() or commercial_text(self.parsed.source) or 'السعر يحتاج مراجعة',)
        return conditions

    def line(self):
        if self.item is None:
            raise RfqError('اختر الصنف من القائمة')
        if not self.price.strip():
            raise RfqError('أدخل سعر الوحدة أو استبعد الصنف')
        known = bool(self.qty.strip())
        result = QuoteLine(None, uuid4().hex, whole_number(self.qty) if known else 0,
                           unit_price=parse_money(self.price), offered_item_id=self.item.id,
                           dot=self.dot.strip() or None, notes=self.commercial_notes(), quantity_known=known)
        result.validate()
        return result


class OfferReviewModel(TupleModel):
    SOURCE, ITEM, ORIGIN, PRICE, QTY, DOT, STATUS, CONFIRM, EXCLUDE = range(9)
    FIELDS = {PRICE: 'price', QTY: 'qty', DOT: 'dot'}

    def __init__(self, dialog):
        self.dialog = dialog
        center = Qt.AlignmentFlag.AlignCenter
        leading = Qt.AlignmentFlag.AlignLeading | Qt.AlignmentFlag.AlignVCenter
        super().__init__([
            ('النص الأصلي', lambda r: r.parsed.source),
            ('الصنف', lambda r: r.display_item()),
            ('بلد الصنع', lambda r: r.source_origin()),
            ('السعر', lambda r: ltr(r.price) if r.price else 'غير محدد'),
            ('الكمية', lambda r: ltr(r.qty) if r.qty else 'غير محددة'),
            ('DOT', lambda r: ltr(r.dot) if r.dot else '—'),
            ('الحالة', lambda r: r.status()),
            ('اعتماد', lambda r: ''),
            ('', lambda r: ''),
        ], column_alignments=(leading, leading, center, center, center, center, center, center, center))
        self.cell_icons.update({self.CONFIRM: 'fa6-check', self.EXCLUDE: 'fa6-trash-can'})

    def editable_row(self, index):
        return index.isValid() and self.rows[index.row()].editable() and self.dialog.allowed

    def flags(self, index):
        flags = super().flags(index)
        if index.isValid() and index.column() in (self.ITEM, *self.FIELDS) and self.editable_row(index):
            flags |= Qt.ItemFlag.ItemIsEditable
        return flags

    def data(self, index, role=Qt.ItemDataRole.DisplayRole):
        if index.isValid():
            row = self.rows[index.row()]
            col = index.column()
            if role == Qt.ItemDataRole.BackgroundRole and (row.is_heading() or row.confirmed):
                return QBrush(QColor(theme.current_colors()['border' if row.is_heading() else 'success_soft']))
            if col == self.ORIGIN and role == Qt.ItemDataRole.ToolTipRole and row.editable():
                return ' · '.join(filter(None, (f'بلد الصنع المذكور في العرض: {row.source_origin()}',
                                                row.origin_warning())))
            if col == self.ORIGIN and role == Qt.ItemDataRole.ForegroundRole and row.origin_warning():
                return QBrush(QColor(theme.current_colors()['warn']))
            if col in (self.CONFIRM, self.EXCLUDE):
                if not row.editable():
                    return None
                if role == Qt.ItemDataRole.AccessibleTextRole:
                    return 'اعتماد الصنف' if col == self.CONFIRM else 'استبعاد الصنف'
            if role == Qt.ItemDataRole.ToolTipRole and col == self.STATUS:
                return ' · '.join(filter(None, (row.status(), *row.parsed.issues, row.origin_warning(), row.near_text(),
                                                 row.why if row.item is None else '')))
            if role == Qt.ItemDataRole.EditRole:
                if col in self.FIELDS:
                    return getattr(row, self.FIELDS[col])
                if col == self.ITEM:
                    return row.parsed.size or (str(row.parsed.ah) if row.parsed.ah is not None else '')
        return super().data(index, role)

    def setData(self, index, value, role=Qt.ItemDataRole.EditRole):
        if role != Qt.ItemDataRole.EditRole or not self.flags(index) & Qt.ItemFlag.ItemIsEditable:
            return False
        row = self.rows[index.row()]
        col = index.column()
        if col == self.ITEM:
            if type(value) is not int:
                return False
            self.dialog.pick_item(value, None, None, row=row)
            return True
        field = self.FIELDS.get(col)
        if field is None:
            return False
        value = str(value)
        if getattr(row, field) != value:
            setattr(row, field, value)
            row.confirmed = row.excluded = row.duplicate_confirmed = False
            self.dialog.refresh_row(row)
        return True


class OfferReviewEditor(DocumentEditor):
    def __init__(self, view, dialog):
        super().__init__(view, consume_return=True, highlight_editable=True)
        self.dialog = dialog

    def initStyleOption(self, option, index):
        super().initStyleOption(option, index)
        background = index.data(Qt.ItemDataRole.BackgroundRole)
        if background is not None:
            option.backgroundBrush = background
        if index.isValid() and index.model().rows[index.row()].is_heading():
            option.font.setBold(True)

    def createEditor(self, parent, option, index):
        if index.column() == OfferReviewModel.ITEM:
            persistent = QPersistentModelIndex(index)
            editor = ItemSearch(self.dialog, lambda: item_kinds.STOCKED, allow_new=False,
                                on_pick=lambda item_id, _kind, _name: self.pick(editor, persistent, item_id),
                                pool=lambda query: self.pool_ids(persistent, query))
            editor.setPlaceholderText('ابحث عن صنف بديل')
        else:
            editor = ltr_edit()
        editor.setParent(parent)
        self.active_editor = editor
        return editor

    def pool_ids(self, persistent, query):
        """Items already known for the row (same marking, near ones first), narrowed by what is typed."""
        if not persistent.isValid():
            return []
        row = self.dialog.model.rows[persistent.row()]
        text, marking = norm_ar(query), norm_ar(row.parsed.size or (
            str(row.parsed.ah) if row.parsed.ah is not None else ''))
        return [i.id for i in row.pool if text == marking or text in norm_ar(i.name)
                or text in norm_ar(i.code or '') or text in norm_ar(i.barcode or '')]

    def setEditorData(self, editor, index):
        editor.setText(index.data(Qt.ItemDataRole.EditRole) or '')
        editor.selectAll()

    def setModelData(self, editor, model, index):
        if not isinstance(editor, ItemSearch):
            model.setData(index, editor.text(), Qt.ItemDataRole.EditRole)

    def pick(self, editor, persistent, item_id):
        if persistent.isValid() and self.active_editor is editor:
            self.dialog.model.setData(QModelIndex(persistent), item_id)
            self.finish()

    def eventFilter(self, watched, event):
        if isinstance(watched, ItemSearch):
            if event.type() == QEvent.Type.KeyPress:
                if event.key() in (Qt.Key.Key_Return, Qt.Key.Key_Enter, Qt.Key.Key_Up, Qt.Key.Key_Down):
                    return False
                if event.key() == Qt.Key.Key_Escape and watched.popup.isVisible():
                    return False
            if event.type() == QEvent.Type.FocusOut and watched.popup.isVisible():
                return False
        return super().eventFilter(watched, event)


class OfferTextDialog(DocumentTableDialog):
    release_on_close = True

    def __init__(self, session, parent=None, *, existing=(), default_tax=None, existing_conditions=""):
        super().__init__('لصق عرض مورد', parent)
        self.session = session
        self.default_tax = default_tax
        self.existing_conditions = existing_conditions
        self.existing_keys = {self.line_key(line) for line in existing}
        self.overlap_keys = {self.overlap_key(line) for line in existing}
        self.result_items = ()
        self.result_conditions = ()
        self.allowed = session.can('purchases.rfq.quotes')
        self.source_text = ''
        self.hint = muted('الصق نص المورد كما هو. لن يُحفظ شيء قبل مراجعة العرض وحفظه.')
        self.body.addWidget(self.hint)
        self.source = rtl_message_edit()
        self.source.setPlaceholderText('الصق رسالة عرض الأسعار هنا')
        self.source.setAccessibleName('نص عرض المورد')
        self.body.addWidget(self.source, 1)
        self.clipboard_button = icon_button('لصق النص', 'fa6-download')
        self.clipboard_button.setToolTip('إضافة نص الحافظة في نهاية النص الحالي')
        self.clipboard_button.clicked.connect(self.append_clipboard_text)
        self.analyze_button = icon_button('تحليل النص', 'fa6-magnifying-glass')
        self.analyze_button.clicked.connect(self.analyze)
        self.edit_text_button = icon_button('تعديل النص', 'fa6-pen')
        self.edit_text_button.clicked.connect(self.edit_text)
        self.paste_actions = QWidget()
        self.paste_actions.setLayout(action_row(self.clipboard_button, self.analyze_button))
        self.body.addWidget(self.paste_actions)
        self.review = QWidget()
        layout = QVBoxLayout(self.review)
        layout.setContentsMargins(0, 0, 0, 0)
        layout.setSpacing(LAYOUT['document_spacing'])
        self.summary = muted('')
        self.details = QLabel()
        self.details.setTextFormat(Qt.TextFormat.PlainText)
        self.details.setWordWrap(True)
        toolbar = QHBoxLayout()
        toolbar.addWidget(self.summary)
        toolbar.addWidget(self.details, 1)
        toolbar.addWidget(self.edit_text_button)
        layout.addLayout(toolbar)
        self.summary.setWordWrap(False)
        self.confirm_selected_button = icon_button('اعتماد المحدد', 'fa6-check')
        self.confirm_selected_button.setToolTip('حدد عدة أسطر بالسحب أو Shift أو Ctrl')
        self.confirm_selected_button.clicked.connect(self.confirm_selected)
        self.exclude_selected_button = icon_button('استبعاد المحدد', 'fa6-trash-can')
        self.exclude_selected_button.clicked.connect(self.exclude_selected)
        self.new_item_button = icon_button('صنف جديد من السطر', 'fa6-plus')
        self.new_item_button.clicked.connect(self.new_item_from_row)
        self.new_item_button.setVisible(session.can('items.manage'))
        layout.addLayout(action_row(self.confirm_selected_button, self.exclude_selected_button, self.new_item_button))
        self.model = OfferReviewModel(self)
        weights = {self.model.SOURCE: 4, self.model.ITEM: 4, self.model.ORIGIN: 2,
                   self.model.PRICE: 2, self.model.QTY: 2, self.model.DOT: 1, self.model.STATUS: 2}
        self.table = self.read_only_table(self.model, layout, weights, multiline_rows=True)
        self.table.columns.compact_columns = {self.model.CONFIRM: None, self.model.EXCLUDE: lambda: max(
            LAYOUT['adaptive_table_row_min'], self.table.sizeHintForColumn(self.model.EXCLUDE) + 1)}
        self.editor = OfferReviewEditor(self.table, self)
        self.table.setItemDelegate(self.editor)
        self.table.setSelectionBehavior(QAbstractItemView.SelectionBehavior.SelectItems)
        self.table.setSelectionMode(QAbstractItemView.SelectionMode.ExtendedSelection)
        self.table.setEditTriggers(QAbstractItemView.EditTrigger.EditKeyPressed |
                                   QAbstractItemView.EditTrigger.AnyKeyPressed)
        self.table.clicked.connect(self.row_action)
        self.action_shortcut = QShortcut(QKeySequence('Space'), self.table)
        self.action_shortcut.setContext(Qt.ShortcutContext.WidgetShortcut)
        self.action_shortcut.activated.connect(lambda: self.row_action(self.table.currentIndex()))
        self.body.addWidget(self.review, 1)
        self.review.hide()
        self.apply_button = self.add_footer('إضافة إلى العرض', self.apply)
        self.apply_button.setAutoDefault(False)
        self.apply_button.setDefault(False)
        self.apply_button.setEnabled(False)
        for button in (self.clipboard_button, self.analyze_button, self.edit_text_button,
                       self.confirm_selected_button, self.exclude_selected_button, self.new_item_button):
            space_button_icon(button)
        self.table.selectionModel().currentRowChanged.connect(self.select_row)
        self.source.textChanged.connect(lambda: self.analyze_button.setEnabled(bool(self.source.toPlainText().strip())))
        self.analyze_button.setEnabled(False)

    def append_clipboard_text(self):
        text = QApplication.clipboard().text()
        if not text:
            return
        existing = self.source.toPlainText()
        cursor = self.source.textCursor()
        cursor.movePosition(QTextCursor.MoveOperation.End)
        cursor.beginEditBlock()
        if existing and not existing.endswith('\n') and not text.startswith(('\n', '\r', '\u2028', '\u2029')):
            cursor.insertText('\n')
        cursor.insertText(text)
        cursor.endEditBlock()
        self.source.setTextCursor(cursor)
        self.source.setFocus()

    def analyze(self):
        if not self.session.can('purchases.rfq.quotes'):
            self.notice.show_message('لا توجد صلاحية لتسجيل عروض الموردين')
            return
        try:
            brands = {kind: items.brand_choices(self.session.con, kind, active_only=True)
                      for kind in ("tire", "battery")}
            parsed_lines = parse_offer_text(self.source.toPlainText(), brands=brands,
                                            identities=items.identities(self.session.con))
            cache = {}
            rows = []
            for parsed in parsed_lines:
                if parsed.status in ('blank', 'title'):
                    continue
                key = parsed.kind, parsed.size, parsed.ah
                if key[0] and (key[1] or key[2] is not None) and key not in cache:
                    cache[key] = items.with_marking(self.session.con, key[0], size=key[1], ah=key[2])
                catalog = list(cache.get(key, ()))
                if parsed.status == 'item' and (parsed.code or parsed.barcode):
                    known = {i.id for i in catalog}
                    catalog += [i for i in items.with_identity(self.session.con, parsed.code, parsed.barcode)
                                if i.id not in known]
                matches = match_candidates(parsed, catalog) if parsed.status == 'item' else ()
                near = () if matches else near_matches(parsed, catalog)
                selected = next((i for i in catalog if len(matches) == 1 and i.id == matches[0]), None)
                suggestion = ''
                if selected is None and len(near) == 1 and near[0].reason == ORIGIN_MISSING:
                    selected = next(i for i in catalog if i.id == near[0].item_id)      # shown, never confirmed
                    suggestion = near[0].text(parsed.origin)
                row = ReviewRow(parsed, len(matches), selected,
                                '' if parsed.price is None else fmt(parsed.price),
                                '' if parsed.qty is None else str(parsed.qty),
                                parsed.dot or '', False,
                                excluded=parsed.status in ('condition', 'context') or NOT_A_PRODUCT in parsed.issues,
                                       suggestion=suggestion,
                                near=tuple((next(i for i in catalog if i.id == n.item_id), n.text(parsed.origin or ''))
                                           for n in near),
                                pool=tuple(sorted(catalog, key=lambda i: i.id not in {n.item_id for n in near})))
                row.confirmed = bool(selected and parsed.price is not None and not suggestion and not review_reasons(row))
                if selected is not None and not suggestion:
                    row.suggestion = identity_difference(parsed, selected)
                if selected is None and not near:
                    row.why = unmatched_reason(parsed, catalog)
                if row.confirmed:
                    try:
                        row.line()
                    except ValueError:
                        row.confirmed = False
                rows.append(row)
            if not rows:
                raise RfqError('لا يوجد نص قابل للمراجعة')
        except ValueError as error:
            self.notice.show_message(str(error))
            return
        self.source_text = self.source.toPlainText()
        self.allowed = True
        self.review_duplicates(rows)
        self.model.reset_rows(rows)
        self.source.hide()
        self.hint.hide()
        self.paste_actions.hide()
        self.review.show()
        if len(rows) > 8:
            available = self.screen().availableGeometry()
            self.set_table_content_size(available.width(), available.height())
        # Current without selected, so a first Ctrl+click does not drag the first row into a bulk action
        self.table.selectionModel().setCurrentIndex(self.model.index(0, 0), QItemSelectionModel.SelectionFlag.NoUpdate)
        self.update_summary()
        self.notice.show_message('')

    def edit_text(self):
        self.editor.finish()
        if self.model.rows and not ask(self, 'إعادة تحليل النص', 'ستُمسح تصحيحات المراجعة الحالية فقط. هل تريد تعديل النص؟'):
            return
        self.notice.show_message('')
        self.model.reset_rows([])
        self.review.hide()
        self.source.show()
        self.hint.show()
        self.paste_actions.show()
        self.set_table_content_size(LAYOUT['document_dialog_width'], LAYOUT['document_dialog_height'])
        self.apply_button.setEnabled(False)
        self.source.setFocus()

    def current(self):
        index = self.table.currentIndex()
        return self.model.rows[index.row()] if index.isValid() else None

    def select_row(self, *_):
        row = self.current()
        if row is not None:
            self.show_details(row)

    def row_action(self, index):
        keys = QApplication.keyboardModifiers()
        # Shift and Ctrl clicks build a selection; they never edit, confirm or exclude a row
        if keys & (Qt.KeyboardModifier.ShiftModifier | Qt.KeyboardModifier.ControlModifier):
            return
        if not self.model.editable_row(index):
            return
        if self.model.flags(index) & Qt.ItemFlag.ItemIsEditable:
            self.editor.finish()
            self.table.edit(index)
        elif index.column() in (self.model.CONFIRM, self.model.EXCLUDE):
            self.editor.finish()
            row = self.model.rows[index.row()]
            if index.column() == self.model.CONFIRM:
                self.confirm_row(row)
            else:
                self.exclude_row(row)

    @staticmethod
    def overlap_key(line):
        return line.offered_item_id, line.dot_key()

    def line_key(self, line):
        if self.default_tax is not None and line.tax_rate_bp is None:
            line = replace(line, tax_rate_bp=self.default_tax)
        return offer_content_key(QuoteTerms(), (line,))[1][0]

    def review_duplicates(self, rows):
        seen = set(self.existing_keys)
        seen_identities = set(self.overlap_keys)
        for row in rows:
            key = None
            identity = None
            if not row.excluded:
                try:
                    line = row.line()
                    key = self.line_key(line)
                    identity = self.overlap_key(line)
                except ValueError:
                    pass
            duplicate = key is not None and (key in seen or identity in seen_identities)
            if duplicate and not row.duplicate_confirmed:
                row.confirmed = False
            if not duplicate:
                row.duplicate_confirmed = False
            row.duplicate = duplicate
            if key is not None:
                seen.add(key)
                seen_identities.add(identity)

    def show_details(self, row):
        extracted = [ltr(row.parsed.size) if row.parsed.size else
                     (f'{row.parsed.ah} أمبير' if row.parsed.ah else ''),
                     row.parsed.brand, row.parsed.origin]
        self.details.setText(' · '.join(str(v) for v in
                             [f"{'شرط' if row.parsed.status == 'condition' else 'عنوان' if row.parsed.status == 'context' else 'صنف'} {row.parsed.line_no}",
                              row.status(), *extracted, *row.parsed.issues, row.origin_warning(), row.near_text(),
                              row.why if row.item is None else '',
                              'صنف مكرر؛ اعتمد صراحة أو استبعد' if row.duplicate else ''] if v))

    def pick_item(self, item_id, _kind, _name, *, row=None):
        row = self.current() if row is None else row
        if row and row.editable() and self.session.can('purchases.rfq.quotes'):
            item = items.get(self.session.con, item_id)
            if row.parsed.kind and item.kind != row.parsed.kind:
                self.notice.show_message('نوع الصنف المختار لا يطابق السطر (إطار أو بطارية)')
                return
            row.item = item
            conflicts = card_conflicts(row.parsed, item)
            row.picked_difference = '، '.join(conflicts)
            row.near = ()
            # Shown in the status; every conflict is asked at confirmation
            row.suggestion = '، '.join(filter(None, (identity_difference(row.parsed, item),
                                                    marking_difference(row.parsed, item))))
            self.notice.show_message('')
            row.confirmed = row.excluded = row.duplicate_confirmed = False
            self.refresh_row(row)

    def selected_rows(self):
        numbers = sorted({index.row() for index in self.table.selectionModel().selectedIndexes()})
        return [self.model.rows[n] for n in numbers if self.model.rows[n].editable()]

    def confirm_selected(self):
        """Confirm the selected lines that need no individual answer; the rest stay pending."""
        self.editor.finish()
        if not self.session.can('purchases.rfq.quotes'):
            return
        done = left = 0
        for row in self.selected_rows():
            if row.confirmed or row.excluded:
                continue
            ready = row.item is not None and not row.duplicate and not review_reasons(row)
            if ready:
                try:
                    row.line()
                except ValueError:
                    ready = False
            if not ready:
                left += 1
                continue
            row.confirmed = True
            done += 1
            self.review_duplicates(self.model.rows)
            if not row.confirmed:
                done, left = done - 1, left + 1
        self.refresh_row()
        self.notice.show_message(f'اعتُمد {done}' + (f'، وتُرك {left} يحتاج مراجعة فردية' if left else ''))

    def exclude_selected(self):
        self.editor.finish()
        if not self.session.can('purchases.rfq.quotes'):
            return
        for row in self.selected_rows():
            row.confirmed, row.excluded, row.duplicate_confirmed = False, True, False
        self.refresh_row()
        self.notice.show_message('')

    def new_item_from_row(self):
        """Open the ordinary item card filled from the line; saving it picks it for this line."""
        self.editor.finish()
        row = self.current()
        if row is None or not row.editable() or not self.session.can('items.manage'):
            self.notice.show_message('حدد سطر صنف أولًا')
            return
        card = self.item_card(row.parsed)
        if card.exec() == QDialog.DialogCode.Accepted and card.saved:
            row.pool = (*row.pool, card.saved)
            self.pick_item(card.saved.id, card.saved.kind, card.saved.name, row=row)

    def item_card(self, parsed):
        card = ItemDialog(self.session, None, parent=self)
        if parsed.kind:
            card.set_kind(parsed.kind)
        for key, value in (('size', parsed.size), ('ah', parsed.ah), ('brand', parsed.brand), ('pr', parsed.pr),
                           ('origin', parsed.origin), ('code', parsed.code), ('barcode', parsed.barcode)):
            widget = card.widgets.get(key)
            if value and widget is not None:
                if isinstance(widget, QComboBox):
                    widget.setCurrentText(next((widget.itemText(n) for n in range(widget.count())
                                                if widget.itemText(n).upper().startswith(str(value).upper())), ''))
                else:
                    widget.setText(str(value))
        return card

    def confirm_row(self, row=None):
        row = self.current() if row is None else row
        if row and row.editable() and self.session.can('purchases.rfq.quotes'):
            try:
                row.line()
            except ValueError as error:
                self.notice.show_message(str(error))
                return
            difference = row.picked_difference or '، '.join(card_conflicts(row.parsed, row.item))
            if difference and not ask(self, 'صنف بمواصفة مختلفة', f'{difference}. هل تعتمد هذا الصنف بدلًا منه؟'):
                return
            row.confirmed, row.excluded = True, False
            row.duplicate_confirmed = row.duplicate
            self.refresh_row(row)
            self.notice.show_message('')

    def exclude_row(self, row=None):
        row = self.current() if row is None else row
        if row and row.editable() and self.session.can('purchases.rfq.quotes'):
            self.notice.show_message('')
            row.confirmed, row.excluded = False, True
            row.duplicate_confirmed = False
            self.refresh_row(row)

    def refresh_row(self, *changed):
        """Repaint the rows named and those whose duplicate state moved; with none named, all of them."""
        before = [(row.confirmed, row.duplicate) for row in self.model.rows]
        self.review_duplicates(self.model.rows)
        last = self.model.columnCount() - 1
        touched = [n for n, row in enumerate(self.model.rows)
                   if any(row is c for c in changed) or before[n] != (row.confirmed, row.duplicate)]
        if not changed:
            touched = [0, len(self.model.rows) - 1]
        if touched:
            self.model.dataChanged.emit(self.model.index(min(touched), 0), self.model.index(max(touched), last))
        self.select_row()
        self.update_summary()

    def update_summary(self):
        count = sum(row.confirmed for row in self.model.rows)
        conditions = sum(row.parsed.status == 'condition' for row in self.model.rows)
        headings = sum(row.is_heading() for row in self.model.rows)
        excluded = sum(row.excluded and row.editable() for row in self.model.rows)
        pending = len(self.model.rows) - count - excluded - conditions - headings
        self.summary.setText(f'أصناف جاهزة: {count} · بحاجة إلى مراجعة: {pending} · مستبعد: {excluded}'
                             + (f' · شروط محفوظة: {conditions}' if conditions else ''))
        self.apply_button.setEnabled(bool(count and not pending) and self.session.can('purchases.rfq.quotes'))

    def apply(self):
        self.editor.finish()
        if not self.session.can('purchases.rfq.quotes'):
            self.notice.show_message('لا توجد صلاحية لتسجيل عروض الموردين')
            return
        self.review_duplicates(self.model.rows)
        self.update_summary()
        if any(not (r.confirmed or r.excluded) for r in self.model.rows):
            self.notice.show_message('اعتمد أو استبعد كل صنف قبل الإضافة')
            return
        try:
            accepted = []
            conditions = []
            for row in self.model.rows:
                if row.parsed.status == 'condition':
                    conditions.extend(row.conditions())
                elif row.confirmed:
                    item = items.get(self.session.con, row.item.id)
                    if not item.active:
                        raise RfqError('أحد الأصناف أصبح موقوفًا؛ اختر صنفًا نشطًا')
                    accepted.append((item.id, item.kind, item.name, row.line()))
                    conditions.extend(f'{item.name}: {note}' for note in row.conditions())
            if not accepted:
                return
            conditions = tuple(dict.fromkeys(conditions))
            if len(joined_conditions(self.existing_conditions, conditions)) > CONDITIONS_LIMIT:
                raise RfqError('شروط العرض أطول من الحد المسموح؛ اختصر نصها بزر «تعديل النص» أو اختصر حقل الشروط')
            self.result_items = tuple(accepted)
            self.result_conditions = conditions
        except ValueError as error:
            self.notice.show_message(str(error))
            return
        self.accept()
