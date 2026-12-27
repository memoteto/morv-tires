"""Read-only supplier prices and editable purchase quantities for independent comparison."""
from PySide6.QtCore import QAbstractTableModel, QRect, Qt
from PySide6.QtGui import QColor, QFontMetrics, QIcon, QPainter, QPalette, QPixmap
from PySide6.QtWidgets import QApplication, QCheckBox, QStyle, QStyleOptionButton, QStyleOptionViewItem

from datetime import date

from morv.core.dot import age_weeks, format_age
from morv.core.money import fmt
from morv.infra.rfq_prices import BASIS
from morv.core.rfq_compare import line_issues, offer_issues
from morv.core.text import ltr, norm_ar
from morv.ui import theme
from morv.ui.document_table import DocumentEditor

DOT_WARNING_ROLE = int(Qt.ItemDataRole.UserRole)+5


class DecisionMatrix(QAbstractTableModel):
    def __init__(self, window, *, summary=False):
        super().__init__(window)
        self.w, self.summary = window, summary
        self.references = None
        self.quantity_column = 0 if window.advisory else 1
        self._header_check = QCheckBox(window) if window.advisory and not summary else None
        if self._header_check is not None:
            self._header_check.hide()

    @property
    def request(self):
        return {'lines':[dict(item_id=r['item_id'], item_snapshot=r['item']) for r in self.w.entries]}

    def rowCount(self, parent=None):
        return 0 if parent is not None and parent.isValid() else 1 if self.summary else len(self.w.entries)

    def columnCount(self, parent=None):
        return 0 if parent is not None and parent.isValid() else 3+len(self.w.data.offers) if self.w.data else 3

    def header_check_size(self):
        check = self._header_check
        style = check.style()
        return (style.pixelMetric(QStyle.PixelMetric.PM_IndicatorWidth, None, check),
                style.pixelMetric(QStyle.PixelMetric.PM_IndicatorHeight, None, check))

    def header_check_icon(self, checked):
        check = self._header_check
        check.ensurePolished()
        width, height = self.header_check_size()
        option = QStyleOptionButton()
        check.initStyleOption(option)
        option.rect = QRect(0, 0, width, height)
        option.state &= ~(QStyle.StateFlag.State_On | QStyle.StateFlag.State_Off |
                          QStyle.StateFlag.State_NoChange | QStyle.StateFlag.State_MouseOver |
                          QStyle.StateFlag.State_HasFocus)
        option.state |= QStyle.StateFlag.State_On if checked else QStyle.StateFlag.State_Off
        pixmap = QPixmap(width*2, height*2)
        pixmap.setDevicePixelRatio(2)
        pixmap.fill(Qt.GlobalColor.transparent)
        painter = QPainter(pixmap)
        check.style().drawPrimitive(QStyle.PrimitiveElement.PE_IndicatorCheckBox, option, painter, check)
        painter.end()
        return QIcon(pixmap)

    def headerData(self, section, orientation, role=Qt.ItemDataRole.DisplayRole):
        if orientation != Qt.Orientation.Horizontal or section < 0 or section >= self.columnCount():
            return None
        if self._header_check is not None and section >= 3:
            selected = bool(self.w.ready_serial == self.w.serial and self.w.plan and self.w.plan.complete and
                            self.w.plan.picks and all(p.offer_index == section-3 for p in self.w.plan.picks))
            if role == Qt.ItemDataRole.CheckStateRole:
                return Qt.CheckState.Checked if selected else Qt.CheckState.Unchecked
            if role == Qt.ItemDataRole.DecorationRole:
                return self.header_check_icon(selected)
        if role not in (Qt.ItemDataRole.DisplayRole, Qt.ItemDataRole.ToolTipRole):
            return None
        if section < 3:
            if self.w.advisory and section in (0, 2):
                return ('الصنف والمقاس\nالمطلوب' if section==0 else 'آخر شراء')
            if section == 1 and self.w.advisory:
                return 'الكمية\nالمطلوبة' if role == Qt.ItemDataRole.DisplayRole else 'الكمية المطلوبة'
            if section == 2 and role == Qt.ItemDataRole.DisplayRole:
                return 'آخر شراء\nالمخزون'
            return ('الصنف والمقاس','المطلوب','آخر شراء / المخزون')[section]
        offer = self.w.data.offers[section-3]
        if self.w.advisory and role==Qt.ItemDataRole.ToolTipRole:
            return 'انقر لاختيار هذا المورد لكل الأصناف المطلوبة'
        lead = ''
        if self.w.advisory:      # a missing delivery time is stated as missing, never read as zero days
            days = offer.terms.lead_days
            lead = '\nمدة التوريد غير مذكورة' if days is None else f'\nتوريد {ltr(days)} يومًا'
        if self.w.focus_item is not None:      # one supplier can have several offers; tell them apart by date
            return (f"{offer.name} · {ltr(self.w.data.metadata[offer.quote_id]['issued'])}\n"
                    f"{BASIS[offer.terms.price_mode]}{lead}")
        return f'{offer.name}\n{BASIS[offer.terms.price_mode]}{lead}'

    def need(self, row):
        if not self.w.data or not self.w.entries[row]['qty']:
            return None
        index = sum(bool(r['qty']) for r in self.w.entries[:row+1])-1
        if index >= len(self.w.data.needs):
            return None
        need = self.w.data.needs[index]
        entry = self.w.entries[row]
        return need if (need.item_id,need.qty,need.minimum_year,need.notes)==(entry['item_id'],entry['qty'],entry['year'],entry.get('notes','').strip()) else None

    def lines(self, index):
        need = self.need(index.row())
        if need is None or index.column() < 3:
            return ()
        return self.w.cells.get((need.request_line_id,index.column()-3),())

    def eligible(self, index):
        if index.column() < 3 or self.w.ready_serial!=self.w.serial:
            return ()
        need = self.need(index.row())
        return self.w.eligible_cells.get((need.request_line_id,index.column()-3),()) if need else ()

    def dot_label(self, entry, dot):
        if not dot:
            return 'DOT غير محدد'
        today = date.fromisoformat(self.w.data.today)
        current = age_weeks(dot,today)
        if current is None:
            return f'DOT {ltr(dot)}'
        ages = [age_weeks(source['line'].dot,today)
                for (_,item_id),sources in self.w.raw_cells.items() if item_id==entry['item_id']
                for source in sources if source['line'].dot and source['available']
                and source['verified'] and not source['blocked']]
        if not self.w.advisory and any(age is not None and age<current for age in ages):
            return f'DOT {ltr(dot)} · أقدم من دفعة أخرى'
        return f'DOT {ltr(dot)}'

    def price_change(self, entry, offer, lines, prices):
        if not self.w.advisory or not self.references or len(set(prices))!=1:
            return ''
        if offer.terms.price_mode=='unknown' or any(line.tiers or line.offered_item_id!=entry['item_id'] for line in lines):
            return ''
        change = self.references.change_label(entry['item_id'], prices[0], BASIS[offer.terms.price_mode])
        return ' · '+change if change else ''

    def quoted_cell(self, entry, offer, role):
        sources = self.w.raw_cells.get((offer.quote_id,entry['item_id']),())
        if not sources:
            return 'لا يوجد عرض للصنف' if role==Qt.ItemDataRole.DisplayRole else None
        if role==Qt.ItemDataRole.ToolTipRole:
            notes = [issue.reason for issue in offer_issues(offer,self.w.data.today)]
            for source in sources:
                line = source['line']
                price = fmt(line.unit_price)+' ج.م' if line.unit_price is not None else 'سعر غير مقدم'
                free = ('كمية غير محددة' if not line.quantity_known else
                        'تحتاج تأكيد المورد' if not source['verified'] else
                        'محجوز بعرض بديل' if source['blocked'] else str(min(source['available'],line.available_qty)))
                notes.append(f'{price} · DOT {line.dot or "غير محدد"} · متاح {free}')
            notes.append('أسعار العرض الأساسية فقط؛ حدد المطلوب لحساب التغطية والتكلفة.')
            if self.w.advisory:
                notes.append('نسبة التغير تقارن سعر الوحدة الخام بآخر شراء على نفس أساس الضريبة؛ ليست فرق التكلفة.')
            return '\n'.join(notes)
        if role!=Qt.ItemDataRole.DisplayRole:
            return None
        prices = [s['line'].unit_price for s in sources if s['line'].unit_price is not None]
        unit = ('من ' if len(set(prices))>1 else '')+ltr(fmt(min(prices)))+' ج.م' if prices else 'سعر غير مقدم'
        if any(s['line'].tiers for s in sources):
            unit += ' · شرائح'
        unit += self.price_change(entry,offer,[s['line'] for s in sources],prices)
        hard = [issue.reason for issue in offer_issues(offer,self.w.data.today) if issue.hard]
        unknown = sum(not source['line'].quantity_known for source in sources)
        pending = ('كمية العرض غير محددة' if unknown == len(sources) else
                   'بعض كميات العرض غير محددة' if unknown else 'لم تحدد كمية الشراء')
        if hard:
            return f'{unit}\n{hard[0]}\n{pending}'
        if len(sources)>1:
            return f'{unit}\n{len(sources)} دفعات — التفاصيل بالتلميح\n{pending}'
        source = sources[0]
        line = source['line']
        free = ('كمية غير محددة' if not line.quantity_known else
                        'تحتاج تأكيد المورد' if not source['verified'] else
                'محجوز بعرض بديل' if source['blocked'] else str(min(source['available'],line.available_qty)))
        caption = 'معروض' if self.w.advisory else 'متاح'
        return f'{unit}\n{caption}: {ltr(free)}\n{self.dot_label(entry,line.dot)}'

    def data(self, index, role=Qt.ItemDataRole.DisplayRole):
        if not index.isValid():
            return None
        col, row = index.column(), index.row()
        if role == Qt.ItemDataRole.TextAlignmentRole:
            return int(Qt.AlignmentFlag.AlignCenter)
        if self.summary:
            if col < 3 or role not in (Qt.ItemDataRole.DisplayRole, Qt.ItemDataRole.ToolTipRole):
                return None
            result = self.w.ranking.get(col-3)
            if role == Qt.ItemDataRole.ToolTipRole:
                if not result or self.w.ready_serial != self.w.serial:
                    return None
                notes = list(result.reasons) if not result.plan else list(result.plan.warnings)
                if not result.proven:
                    notes.append('البحث محدود؛ لم تثبت الأمثلية أو استحالة التغطية')
                return '\n'.join(notes) or None
            if self.w.advisory and self.w.ready_serial != self.w.serial:
                return 'جار الحساب…'
            if not self.w.data or not self.w.data.needs:
                return 'حدد المطلوب لحساب الإجمالي'
            if result is None or result.plan is None:
                if self.w.advisory and (result is None or not result.proven):
                    return 'لم يُعثر على تغطية كاملة'
                return ('لا توجد تغطية كاملة محسوبة' if self.w.advisory else
                        'لا توجد تغطية كاملة محسوبة\nالمستحق: — · الاقتصادي: — ج.م')
            if self.w.advisory:
                suffix = ' · تقديري' if not result.proven or result.plan.warnings else ''
                return (f'الإجمالي: {ltr(fmt(result.plan.payable))}{suffix}' if result.plan.economic==result.plan.payable else
                        f'المبلغ المتوقع: {ltr(fmt(result.plan.payable))}{suffix}\nالتكلفة: {ltr(fmt(result.plan.economic))}')
            return f'المستحق: {ltr(fmt(result.plan.payable))} ج.م\nالاقتصادي: {ltr(fmt(result.plan.economic))} ج.م'
        entry = self.w.entries[row]
        if role == Qt.ItemDataRole.UserRole:
            return norm_ar(entry['item']['name'])
        if col == 0 and self.w.advisory:
            if role == Qt.ItemDataRole.EditRole:
                return entry['qty']
            if role == Qt.ItemDataRole.ToolTipRole:
                return 'انقر واكتب عدد القطع المطلوبة؛ لا ينسخ البرنامج كمية المورد.'
            return f'{entry["item"]["name"]}\nالمطلوب: {ltr(str(entry["qty"]))}' if role==Qt.ItemDataRole.DisplayRole else None
        if col == 0:
            return entry['item']['name'] if role == Qt.ItemDataRole.DisplayRole else None
        if col == 1:
            if role == Qt.ItemDataRole.EditRole:
                return entry['qty']
            if role == Qt.ItemDataRole.ToolTipRole:
                return 'انقر واكتب عدد القطع التي تريد شراءها' if self.w.advisory else 'الاحتياج الفعلي؛ لا ينسخ من المتاح'
            return ltr(str(entry['qty'])) if role == Qt.ItemDataRole.DisplayRole else None
        if col == 2:
            if not self.references:
                return None
            return (self.references.purchase_data(entry['item_id'], role) if self.w.advisory
                    else self.references.data(entry['item_id'],role))
        offer = self.w.data.offers[col-3]
        if not entry['qty']:
            return self.quoted_cell(entry,offer,role)
        lines = self.lines(index)
        selected = sum(self.w.picks.get(offer.line_ids[i],0) for i,_ in lines)
        current = self.w.plan is not None and self.w.ready_serial == self.w.serial
        if self.w.advisory and not current and role != Qt.ItemDataRole.EditRole:
            selected = 0
        warnings = tuple(self.w.dot_warnings.get(offer.line_ids[li], ()) for li, _ in lines
                         if current and self.w.picks.get(offer.line_ids[li])) if self.w.advisory else ()
        warned = any(warnings)
        if role == DOT_WARNING_ROLE:
            return warned
        if role == Qt.ItemDataRole.BackgroundRole and current and selected:
            return QColor(theme.current_colors()['warn_soft' if warned else 'success_soft'])
        if role == Qt.ItemDataRole.ToolTipRole:
            notes = [issue.reason for issue in offer_issues(offer,self.w.data.today)]
            notes += [f'DOT {line.dot or "غير محدد"} · متاح {line.available_qty if line.quantity_known else "غير محددة"} · {line.notes}' for _,line in lines]
            notes.extend(f'DOT {line.dot}: {format_age(age_weeks(line.dot,date.fromisoformat(self.w.data.today)))}'
                         for _,line in lines if line.dot)
            need = self.need(row)
            if need:
                notes.extend(issue.reason for _, line in lines for issue in line_issues(need, line, offer.terms))
            notes.append('الأخضر يحدد الكميات المختارة في الخطة الحالية؛ لا يعني أن الدفعة أحدث أو أن السعر الأقل هو الأفضل.')
            if self.w.advisory:
                notes.extend(note for group in warnings for note in group)
                notes.append('الكهرماني: اختيار بتنبيه DOT؛ نسبة التغير تقارن سعر الوحدة الخام على نفس أساس الضريبة.')
            notes.append(f'التوريد: {offer.terms.lead_days if offer.terms.lead_days is not None else "غير محدد"} يوم · '
                         f'الدفع: {offer.terms.payment_method or "غير محدد"} · أجل {offer.terms.payment_days} يوم · {offer.terms.warranty}')
            if any(line.tiers for _,line in lines):
                notes.append('السعر قبل الاختيار أساسي، وبعد الاختيار بحسب الكمية؛ التفاصيل المالية تعرض كل شريحة.')
            notes.append('انقر لاختيار المورد لهذا الصنف بالكامل؛ سعر العرض للقراءة فقط.' if self.w.advisory else
                         'عدّل كمية الشراء؛ انقر مرتين على خلية متعددة الدفعات لتوزيع الكمية المطلوبة.')
            return '\n'.join(notes)
        if role == Qt.ItemDataRole.EditRole:
            return selected
        if role != Qt.ItemDataRole.DisplayRole:
            return None
        if not lines:
            return 'لا عرض مطابق مربوط\nراجع ربط الأصناف والبدائل'
        chosen_lines = [(line, self.w.picks[offer.line_ids[li]]) for li, line in lines
                        if current and self.w.picks.get(offer.line_ids[li])]
        shown_lines = [line for line, _ in chosen_lines] if self.w.advisory and chosen_lines else [line for _, line in lines]
        prices = ([price for line, qty in chosen_lines for _, price in line.parts(qty)]
                  if self.w.advisory and chosen_lines else [line.unit_price for line in shown_lines if line.unit_price is not None])
        unit = ('من ' if len(set(prices)) > 1 else '')+ltr(fmt(min(prices)))+' ج.م' if prices else 'سعر غير مقدم'
        if any(line.tiers for line in shown_lines):
            unit += ' · شرائح'
        change = self.price_change(entry,offer,shown_lines,prices)
        dot = self.dot_label(entry,shown_lines[0].dot) if len(shown_lines)==1 else f'DOT: {len(shown_lines)} دفعات'
        groups = {}
        for li,line in lines:
            group,limit = offer.capacity_groups[li]
            current,cap = groups.get(group,(0,limit))
            groups[group] = current+line.available_qty,min(cap,limit)
        available = str(sum(min(qty,limit) for qty,limit in groups.values()))
        source_rows = [self.w.data.sources[offer.line_ids[li]] for li,_ in lines]
        if any(not source['verified'] for source in source_rows):
            available = 'تحتاج تأكيد المورد'
        elif any(source['blocked'] for source in source_rows):
            available = 'محجوز بعرض بديل'
        issues = [issue.reason for issue in offer_issues(offer,self.w.data.today) if issue.hard]
        if issues:
            label = 'مقترح' if self.w.advisory else 'شراء'
            return f'{issues[0]}\n{unit}\n{label}: {ltr(str(selected))}'
        label = 'مقترح' if self.w.advisory else 'شراء'
        chosen = f' · {label}: {ltr(str(selected))} ✓' if selected else ''
        caption = 'معروض' if self.w.advisory else 'متاح'
        if self.w.advisory and selected == entry['qty'] and selected:
            return f'{unit} ✓{change}\n{caption}: {ltr(available)} · مقترح: {ltr(str(selected))}\n{dot}'
        return f'{unit}{change}\n{caption}: {ltr(available)}{chosen}\n{dot}'

    def flags(self, index):
        flags = Qt.ItemFlag.ItemIsEnabled | Qt.ItemFlag.ItemIsSelectable
        if self.summary or not index.isValid():
            return flags
        if index.column()==self.quantity_column:
            return flags | Qt.ItemFlag.ItemIsEditable
        if not self.w.advisory and not self.w.running and self.w.ready_serial==self.w.serial and index.column()>=3 and len(self.lines(index))==1:
            offer = self.w.data.offers[index.column()-3]
            _,line = self.lines(index)[0]
            issues = [*offer_issues(offer,self.w.data.today),*line_issues(self.need(index.row()),line,offer.terms)]
            if not any(issue.hard for issue in issues):
                return flags | Qt.ItemFlag.ItemIsEditable
        return flags

    def setData(self, index, value, role=Qt.ItemDataRole.EditRole):
        if role != Qt.ItemDataRole.EditRole or type(value) is not int or value<0:
            return False
        if index.column()==self.quantity_column:
            if value!=self.w.entries[index.row()]['qty']:
                self.w.change_need(index.row(),qty=value)
            return True
        elif not self.w.advisory and index.column()>=3 and len(self.lines(index))==1:
            oi = index.column()-3
            li,line = self.lines(index)[0]
            if value>line.available_qty:
                return False
            lid = self.w.data.offers[oi].line_ids[li]
            if self.w.picks.get(lid,0)==value:
                return True
            self.w.picks[lid] = value
        else:
            return False
        self.w.invalidate('manual')
        self.dataChanged.emit(index,index,[])
        return True


class DecisionEditor(DocumentEditor):
    def __init__(self, parent, window):
        super().__init__(parent,consume_return=True)
        self.w = window

    def paint(self, painter, option, index):
        if self.w.advisory and index.column()>=3:
            option = QStyleOptionViewItem(option)
            option.state &= ~QStyle.StateFlag.State_Selected
        if not index.data(DOT_WARNING_ROLE):
            return super().paint(painter, option, index)
        box = QStyleOptionViewItem(option)
        self.initStyleOption(box,index)
        parts = box.text.splitlines()
        box.text = ''
        style = box.widget.style() if box.widget else QApplication.style()
        painter.save()
        style.drawControl(QStyle.ControlElement.CE_ItemViewItem,box,painter,box.widget)
        metrics = QFontMetrics(box.font)
        line_h = metrics.lineSpacing()
        y = box.rect.center().y()-len(parts)*line_h//2
        painter.setClipRect(box.rect)
        painter.setFont(box.font)
        for i, part in enumerate(parts):
            color = (QColor(theme.current_colors()['danger']) if i==len(parts)-1 and part.startswith('DOT')
                     else box.palette.color(QPalette.ColorRole.HighlightedText if box.state & QStyle.StateFlag.State_Selected
                                            else QPalette.ColorRole.Text))
            painter.setPen(color)
            painter.drawText(QRect(box.rect.x()+4,y+i*line_h,box.rect.width()-8,line_h),
                             Qt.AlignmentFlag.AlignCenter,part)
        painter.restore()

    def createEditor(self, parent, option, index):
        source = self.w.proxy.mapToSource(index)
        lines = self.w.matrix.lines(source)
        maximum = 2_147_483_647 if source.column()==self.w.matrix.quantity_column else lines[0][1].available_qty
        self.active_editor = self.quantity_editor(parent,maximum)
        if source.column()>=3:
            self.active_editor.setPrefix('مقترح: ' if self.w.advisory else 'شراء: ')
        return self.active_editor

    def setEditorData(self, editor, index):
        editor.setValue(index.data(Qt.ItemDataRole.EditRole))

    def setModelData(self, editor, model, index):
        editor.interpretText()
        model.setData(index,editor.value())
