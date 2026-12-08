"""Need rows, item matching and lot editing actions of the decision dialog."""
from morv.ui.tokens import LAYOUT


class NeedsMixin:
    def finish_editors(self):
        self.need_editor.finish()
        self.editor.finish()

    def wanted(self):
        return tuple((r['item_id'],r['qty'],r['year'],r.get('notes','')) for r in self.entries if r['qty'])

    def need_origins(self):
        return tuple((i,r['source_line']) for i,r in enumerate((e for e in self.entries if e['qty']),1)
                     if r.get('source_line'))

    def add_need(self, item_id, _kind, name):
        self.finish_editors()
        if self.advisory and any(entry['item_id'] == item_id and not entry['year'] and not entry.get('notes')
                                 for entry in self.entries):
            self.notice.show_message('الصنف موجود بالفعل؛ عدّل كميته المطلوبة في الجدول')
            return
        self.matrix.beginResetModel()
        self.entries.append(dict(item_id=item_id,item=dict(id=item_id,name=name),qty=0,year=None))
        self.matrix.endResetModel()
        self.search_button.setChecked(False)
        self.invalidate('suggestion' if self.advisory else 'manual')

    def change_need(self, row, *, qty=None, year=None, set_year=False, notes=None, remove=False):
        active = [entry for entry in self.entries if entry['qty']]
        target = self.entries[row]
        if not remove and (qty is None or qty==target['qty']) and (not set_year or year==target['year']) and (notes is None or notes==target.get('notes','')):
            return
        previous_key = next((i for i,entry in enumerate(active,1) if entry is target),None)
        removed = remove or qty==0
        if removed and previous_key and self.data:
            for offer in self.data.offers:
                for li,line in enumerate(offer.lines):
                    if line.request_line_id==previous_key:
                        self.picks.pop(offer.line_ids[li],None)
        binding = {lid:id(active[key-1]) for lid,key in self.matches.items() if key<=len(active)}
        if remove:
            self.matrix.beginResetModel()
        if remove:
            self.entries.pop(row)
        else:
            if qty is not None:
                target['qty'] = qty
            if set_year:
                target['year'] = year
            if notes is not None:
                target['notes'] = notes
        positions = {id(entry):i for i,entry in enumerate((e for e in self.entries if e['qty']),1)}
        self.matches = {lid:positions[key] for lid,key in binding.items() if key in positions}
        if remove:
            self.matrix.endResetModel()
        elif self.matrix.columnCount():
            self.matrix.dataChanged.emit(self.matrix.index(row,0),self.matrix.index(row,self.matrix.columnCount()-1),[])
        self.invalidate('suggestion' if self.advisory else 'manual')

    def prepare_items(self, *, common):
        if not self.data:
            return
        appearances, catalog = {}, {}
        for source in self.data.sources.values():
            item_id = source['item']['id']
            appearances.setdefault(item_id,set()).add(source['revision_id'])
            catalog[item_id] = source['item']
        wanted = {i for i,offers in appearances.items() if not common or len(offers)==len(self.data.offers)}
        self.finish_editors()
        self.matrix.beginResetModel()
        self.entries = [r for r in self.entries if r['item_id'] in wanted or r['qty'] or r['year']
                        or r.get('notes') or r.get('source_line')]
        existing = {r['item_id'] for r in self.entries}
        self.entries.extend(dict(item_id=i,item=catalog[i],qty=0,year=None) for i in sorted(wanted-existing))
        self.matrix.endResetModel()
        self.references.ensure([r['item_id'] for r in self.entries])

    def import_needs(self):
        self.finish_editors()
        from morv.ui.rfq_decision_options import import_needs
        import_needs(self)

    def show_search(self, shown):
        self.search_field.setVisible(shown)
        if shown:
            self.details_button.setChecked(False)
            self.item_search.setFocus()
        self.table.set_summary_visible(not shown and (not self.details_button.isChecked()
                                      or self.height()>=LAYOUT['document_dialog_height']))

    def edit_selected_need(self):
        index = self.table.fixed.currentIndex()
        if index.isValid():
            from morv.ui.rfq_decision_options import edit_need
            self.finish_editors()
            edit_need(self,self.proxy.mapToSource(index).row())
        else:
            self.notice.show_message('حدد الصنف المطلوب أولًا')

    def edit_need(self, index):
        if index.isValid() and index.column()==0 and not self.advisory:
            from morv.ui.rfq_decision_options import edit_need
            edit_need(self,self.proxy.mapToSource(index).row())

    def choose_cell(self, index):
        if not index.isValid() or index.column()<3 or not self.data or self.ready_serial!=self.serial:
            return
        source = self.proxy.mapToSource(index)
        if not self.advisory and len(self.matrix.lines(source))<=1:
            return
        self.finish_editors()
        if self.ready_serial!=self.serial:
            return
        need = self.matrix.need(source.row())
        if need is None:
            self.notice.show_message('حدد الكمية المطلوبة أسفل اسم الصنف أولًا')
            return
        self.invalidate('manual',direct_choice=(need.request_line_id,self.data.offers[source.column()-3].quote_id))

    def choose_supplier(self, column):
        if column<3 or not self.data or self.ready_serial!=self.serial:
            return
        self.finish_editors()
        if self.ready_serial!=self.serial:
            return
        if not self.wanted():
            self.notice.show_message('حدد الكميات المطلوبة أولًا')
            return
        self.invalidate('manual',direct_choice=(None,self.data.offers[column-3].quote_id))

    def edit_matches(self):
        if self.data:
            from morv.ui.rfq_decision_options import edit_matches
            self.finish_editors()
            edit_matches(self)
