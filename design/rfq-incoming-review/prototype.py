"""Render isolated RFQ design studies with real Qt components and synthetic, non-persistent data."""
from dataclasses import replace
import json
import os
from pathlib import Path
import subprocess
import sys
import tempfile

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT))

STATES = {
    'list_empty': 'قائمة فارغة', 'list_ten': 'عشرة عروض محفوظة',
    'list_five': 'خمسة عروض محددة', 'list_search': 'بحث وتصفية', 'list_rfq': 'طلبات اختيارية',
    'entry_empty': 'عرض جديد', 'entry_filled': 'عرض محفوظ', 'entry_add': 'إضافة صنف',
    'entry_edit': 'تحرير مباشر', 'entry_advanced': 'شروط متقدمة',
    'compare_needs': 'تحديد الاحتياج', 'compare_three': 'ثلاثة عروض', 'compare_five': 'خمسة عروض',
    'compare_partial': 'عرض ناقص', 'compare_best': 'مورد منفرد', 'compare_proposal': 'اقتراح شراء',
    'compare_manual': 'تخصيص داخل المصفوفة', 'compare_details': 'تفاصيل الخطة',
    'compare_warning': 'تحذير مؤثر', 'compare_blocked': 'مقارنة قديمة',
}


def render(out, width, height):
    from PySide6.QtCore import QAbstractTableModel, QRect, Qt
    from PySide6.QtGui import QColor
    from PySide6.QtSvg import QSvgRenderer
    from PySide6.QtWidgets import (QApplication, QComboBox, QHBoxLayout, QLabel, QLineEdit,
        QPushButton, QStyledItemDelegate, QTabBar, QTableView, QWidget)
    from morv.core.money import fmt
    from morv.core.rfq import Discount, QuoteLine, QuoteTerms
    from morv.core.rfq_compare import Need, Offer, Pick, build_plan, compare_offers, search
    from morv.core.text import ltr
    from morv.infra.rfq_pricing import price_basket
    from morv.ui import icons, theme
    from morv.ui.document_table import DocumentDraftDialog, DocumentTableDialog
    from morv.ui.frozen_table import FrozenDocumentTable
    from morv.ui.listpage import ListPage
    from morv.ui.widgets import dispose, field, icon_button, muted, space_button_icon
    from tools.ui_audit import _settle

    app = QApplication([])
    names = ('تويوتا 225/55R17', 'نيو ستار 205/60R16', 'هنكوك 205/60R16')
    suppliers = ('منصور', 'الكوثر', 'الأمان', 'منصور', 'البدر')
    needs = tuple(Need(i+1, i+1, qty, 2024) for i, qty in enumerate((10, 5, 10)))
    prices = ((21000,22500,12000), (22000,21500,11100), (20500,23000,11800),
              (21200,22000,11600), (23000,24000,12500))
    terms = tuple(QuoteTerms(price_mode='exclusive', freight_amount=freight, freight_taxable=True,
        invoice_discount=Discount('percent', discount), payment_days=days, lead_days=lead)
        for freight, discount, days, lead in ((10000,200,30,2),(0,0,15,1),(18000,0,0,4),(5000,0,30,3),(0,0,7,2)))
    offers = tuple(Offer(i+101, 1 if i in (0,3) else i+1, suppliers[i], terms[i],
        tuple(QuoteLine(j+1, f'{i}-{j}', n.qty if i != 2 or j != 2 else 4, prices[i][j],
              dot='3826', conformity='match', tax_rate_bp=1400, deductible=True)
              for j,n in enumerate(needs)), tuple(i*10+j+1 for j in range(3)), expires='2026-12-20')
        for i in range(5))
    totals = [price_basket(o.lines, o.terms, tuple(ln.available_qty for ln in o.lines)) for o in offers]
    ranked = compare_offers(needs, offers[:3], price_basket, '2026-12-03')
    best = next(r.plan for r in ranked if r.plan and r.plan.complete)
    proposed = search(needs, offers[:3], price_basket, '2026-12-03')
    plan = proposed.plan
    financial = {'offers': [dict(gross=b.gross, discounts=b.discounts, freight=b.freight,
        before_tax=b.before_tax, tax=b.tax, economic=b.economic, payable=b.payable) for b in totals],
        'best': {'economic':best.economic,'payable':best.payable},
        'proposal': {'economic':plan.economic,'payable':plan.payable,'proven':proposed.proven,
                     'picks':[(p.offer_index,p.line_index,p.qty) for p in plan.picks]}}

    class Model(QAbstractTableModel):
        def __init__(self, headers, rows, *, checked=(), actions=False, green=(), parent=None):
            super().__init__(parent)
            self.headers, self.rows = headers, rows
            self.checked, self.actions, self.green = set(checked), actions, set(green)

        def rowCount(self, parent=None):
            return 0 if parent is not None and parent.isValid() else len(self.rows)

        def columnCount(self, parent=None):
            return 0 if parent is not None and parent.isValid() else len(self.headers)

        def headerData(self, section, orientation, role=Qt.ItemDataRole.DisplayRole):
            return self.headers[section] if orientation == Qt.Orientation.Horizontal and role == Qt.ItemDataRole.DisplayRole else None

        def data(self, idx, role=Qt.ItemDataRole.DisplayRole):
            if not idx.isValid():
                return None
            if role == Qt.ItemDataRole.CheckStateRole and self.headers[idx.column()] == '' and not self.actions:
                return Qt.CheckState.Checked if idx.row() in self.checked else Qt.CheckState.Unchecked
            if role in (Qt.ItemDataRole.DisplayRole,Qt.ItemDataRole.EditRole):
                return self.rows[idx.row()][idx.column()]
            if role == Qt.ItemDataRole.TextAlignmentRole:
                return int(Qt.AlignmentFlag.AlignCenter)
            if (idx.row(),idx.column()) in self.green:
                if role == Qt.ItemDataRole.ForegroundRole:
                    return QColor(theme.colors(dark)['success'])
                if role == Qt.ItemDataRole.BackgroundRole:
                    return QColor(theme.colors(dark)['success_soft'])
            return None

        def flags(self, index):
            flags=Qt.ItemFlag.ItemIsEnabled | Qt.ItemFlag.ItemIsSelectable
            if getattr(self,'editing',False) and index.column()==2:
                flags |= Qt.ItemFlag.ItemIsEditable
            return flags

        def setData(self,index,value,role=Qt.ItemDataRole.EditRole):
            if role==Qt.ItemDataRole.EditRole and getattr(self,'editing',False):
                row=list(self.rows[index.row()]);row[index.column()]=str(value);self.rows[index.row()]=tuple(row)
                self.dataChanged.emit(index,index,[]);return True
            return False

    def table(model, parent=None):
        v = QTableView(parent)
        v.setModel(model)
        v.verticalHeader().hide()
        v.setAlternatingRowColors(True)
        v.setSelectionBehavior(QTableView.SelectionBehavior.SelectRows)
        v.setShowGrid(False)
        v.horizontalHeader().setMinimumSectionSize(30)
        from PySide6.QtWidgets import QHeaderView
        v.horizontalHeader().setSectionResizeMode(QHeaderView.ResizeMode.Stretch)
        v.verticalHeader().setDefaultSectionSize(40)
        v.setMinimumHeight(55)
        v.setMinimumWidth(0)
        return v

    class Actions(QStyledItemDelegate):
        def paint(self, painter, option, index):
            super().paint(painter,option,index)
            color = theme.colors(dark)['muted']
            svg = (Path(__file__).parent/'assets/pen-to-square.svg').read_text().replace('<svg ',f'<svg fill="{color}" ')
            x = option.rect.center().x()-28
            QSvgRenderer(svg.encode()).render(painter,QRect(x,option.rect.center().y()-9,18,18))
            icons.icon('fa6-trash-can',color,18).paint(painter,QRect(x+32,option.rect.center().y()-9,18,18))

    class Listing(ListPage):
        add_label = 'عرض جديد'
        search_placeholder = 'المورد، رقم العرض أو الصنف'
        filters = [('valid','السارية'),('all','كل العروض'),('expired','المنتهية')]
        columns = [(x,lambda r,j=i:r[j]) for i,x in enumerate(('', 'العرض','المورد','التاريخ','الصلاحية','الأصناف','الإجمالي ج.م','الحالة'))]

        def __init__(self, state):
            self.state = state
            super().__init__(None)
            self.view.setModel(self.mock)
            self.view.setColumnWidth(0,36)
            from PySide6.QtWidgets import QHeaderView
            h=self.view.horizontalHeader()
            h.setMinimumSectionSize(30)
            h.setSectionResizeMode(QHeaderView.ResizeMode.Stretch)
            h.setSectionResizeMode(0,QHeaderView.ResizeMode.Fixed)
            self.view.setColumnWidth(0,36)
            self.view.verticalHeader().setDefaultSectionSize(38)
            self.preview.hide()
            self.count_label.setText('10 عروض محفوظة' if state != 'list_empty' else 'عروض أسعار الموردين')
            if state=='list_search':
                self.search.setText('منصور')
                self.count_label.setText('3 نتائج · 5 محددة، منها 3 خارج التصفية')
            tabs=QTabBar()
            tabs.addTab('فواتير الشراء')
            tabs.addTab('عروض أسعار الموردين')
            tabs.setCurrentIndex(1)
            self.layout().insertWidget(0,tabs)
            if state=='list_empty':
                self.empty_label.setText('سجّل أول عرض وارد من المورد؛ طلب RFQ اختياري.')
                self.empty_label.show()
            if state=='list_rfq':
                self.count_label.setText('طلبات RFQ · اختياري')
                self.add_btn.setText('طلب جديد')
                self.search.setPlaceholderText('رقم الطلب أو الصنف')
                self.mock=Model(('الطلب','التاريخ','الأصناف','الموردون','الحالة'),[
                    ('RFQ-00003','2026-12-03','3','5','مفتوح'),('RFQ-00002','2026-12-01','8','3','مكتمل')],parent=self)
                self.view.setModel(self.mock)
                self.compare.hide()

        def reload(self,*args,**kwargs):
            rows=[] if self.state=='list_empty' else [('',f'Q-{104+i}',suppliers[i%5],
                '2026-12-03','2026-12-20','3',fmt(totals[i%5].payable),'ساري') for i in range(10)]
            if self.state=='list_search':
                rows=[r for r in rows if r[2]=='منصور'][:3]
            self.mock=Model(tuple(x[0] for x in self.columns),rows,
                            checked=range(5) if self.state=='list_five' else (0,1) if self.state=='list_search' else (),parent=self)
            self.model.reset_rows([])

        def extra_actions(self):
            self.compare=icon_button('مقارنة (5)' if self.state in ('list_five','list_search') else 'مقارنة', 'fa6-magnifying-glass')
            self.compare.setEnabled(self.state in ('list_five','list_search'))
            return [icon_button('تاريخ الأسعار','fa6-clock'),icon_button('طلبات RFQ','fa6-calendar'),self.compare]

        def open_dialog(self,_id):
            pass

    class Entry(DocumentDraftDialog):
        def __init__(self,state):
            super().__init__('عرض سعر المورد')
            self.workspace.hide()
            supplier=QComboBox();supplier.addItems(['اختر المورد'] if state=='entry_empty' else ['منصور'])
            editors=[supplier,QLineEdit('' if state=='entry_empty' else 'Q-104'),QLineEdit('2026-12-03'),QLineEdit('2026-12-20')]
            basic=QWidget();basic_row=QHBoxLayout(basic);basic_row.setContentsMargins(0,0,0,0)
            for i,(caption,editor) in enumerate(zip(('المورد','مرجع العرض','التاريخ','الصلاحية'),editors,strict=True)):
                cell=field(caption,editor)
                if i:cell.setFixedWidth(180 if i==1 else 150)
                basic_row.addWidget(cell,1 if i==0 else 0)
            self.form.addWidget(basic)
            entry=QWidget();row=QHBoxLayout(entry);row.setContentsMargins(0,0,0,0)
            item=QLineEdit('هنكوك 205/60R16' if state=='entry_add' else '')
            item.setPlaceholderText('ابحث عن الصنف أو امسح الباركود')
            qty=QLineEdit('10');qty.setMaximumWidth(70)
            price=QLineEdit('120.00' if state=='entry_add' else '');price.setMaximumWidth(120)
            dot=QLineEdit('3826');dot.setMaximumWidth(80)
            for label,w,stretch in (('الصنف',item,6),('المتاح',qty,1),('سعر الوحدة',price,2),('DOT',dot,1)):
                row.addWidget(field(label,w),stretch)
            add=icon_button('إضافة','fa6-plus');row.addWidget(add,0,Qt.AlignmentFlag.AlignBottom)
            self.body.addWidget(entry)
            elines=list(offers[0].lines)
            if state=='entry_advanced':
                elines[0]=replace(elines[0],available_qty=8)
                elines.append(replace(elines[0],lot_key='second-dot',available_qty=2,unit_price=22000,dot='4226'))
            rows=[] if state=='entry_empty' else [(names[ln.request_line_id-1],str(ln.available_qty),fmt(ln.unit_price),ln.dot,fmt(ln.available_qty*ln.unit_price),'') for ln in elines]
            self.mock=Model(('الصنف','المتاح','سعر الوحدة','DOT','الإجمالي ج.م',''),rows,actions=True,parent=self)
            self.mock.editing=state=='entry_edit'
            self.view=table(self.mock,self)
            from PySide6.QtWidgets import QHeaderView
            header=self.view.horizontalHeader()
            header.setSectionResizeMode(0,QHeaderView.ResizeMode.Stretch)
            for col,width0 in ((1,70),(2,120),(3,80),(4,150),(5,82)):
                header.setSectionResizeMode(col,QHeaderView.ResizeMode.Fixed);self.view.setColumnWidth(col,width0)
            self.view.setItemDelegateForColumn(5,Actions(self.view))
            self.body.addWidget(self.view,1)
            toggle=icon_button('الشروط والخصومات والضريبة','fa6-percent')
            toggle_row=QHBoxLayout();toggle_row.addWidget(toggle);toggle_row.addStretch(1)
            self.body.addLayout(toggle_row)
            if state=='entry_advanced':
                basic.hide()
                self.title_label.setText('عرض سعر المورد · منصور · Q-104')
                self.advanced=self.draft_fields([('الخصم الإجمالي',QLineEdit('2 %')),('الشحن',QLineEdit('100.00 ج.م')),
                    ('الضريبة',QLineEdit('14% · غير شامل · قابلة للخصم')),('الدفع والتوريد',QLineEdit('30 يومًا · يومان'))])
                self.advanced.max_columns=4
                toggle.setText('عودة للبيانات الأساسية')
                more=icon_button('شروط إضافية','fa6-percent')
                more.setToolTip('الشرائح والحد الأدنى والشحن المجاني والضمان والملاحظات؛ التفاصيل والبدائل من قلم الصنف')
                toggle_row.insertWidget(1,more)
            b=price_basket(tuple(elines),terms[0],tuple(ln.available_qty for ln in elines))
            total_text='أضف أصنافًا لحساب الإجمالي' if not rows else f'قبل الضريبة {fmt(b.before_tax)} ج.م   ·   الضريبة {fmt(b.tax)} ج.م   ·   الإجمالي {fmt(b.payable)} ج.م'
            self.body.addWidget(muted(total_text))
            self.save=self.add_footer('حفظ',lambda:None,'إلغاء')
            self.save.setEnabled(bool(rows))
            self.save.setToolTip('نموذج تصميم فقط؛ لا كتابة ولا ترحيل')
            if state=='entry_edit':
                self.view.setCurrentIndex(self.mock.index(1,2))
            self.add=add

        def add_line(self):
            pass

        def review(self):
            pass

    class Comparison(DocumentTableDialog):
        def __init__(self,state):
            super().__init__('مقارنة العروض المختارة')
            count=5 if state=='compare_five' else 3
            self.body.addWidget(muted(f'{count} عروض · {len(set(o.supplier_id for o in offers[:count]))} موردين · الاحتياج مستقل عن المتاح'))
            controls=QHBoxLayout()
            for label,icon in [('الاحتياج','fa6-boxes-stacked'),('أفضل مورد منفرد','fa6-truck'),('اقتراح الشراء','fa6-magnifying-glass'),('اختيار يدوي','fa6-circle-dot')]:
                controls.addWidget(icon_button(label,icon))
            controls.addStretch(1);self.body.addLayout(controls)
            if state=='compare_needs':
                self.body.addWidget(self.fields([('أصناف المقارنة',QComboBox()),('الكمية المطلوبة',QLineEdit(''))]))
                self.body.addWidget(muted('اختر كل الأصناف أو المشتركة، ثم أدخل الكميات المطلوبة.'))
            warning='تغير عرض الكوثر بعد المقارنة؛ حدّث النتائج قبل الاعتماد.' if state=='compare_blocked' else (
                'عرض الأمان ناقص 6 من هنكوك؛ لا يصنّف كعرض كامل.' if state=='compare_partial' else
                'الخطة ناقصة 6 من هنكوك · يلزم تحديد معالجة النقص قبل الاعتماد.' if state=='compare_warning' else '')
            if warning:
                self.notice.show_message(warning,'warn')
            elif state=='compare_five':
                self.body.addWidget(muted('عرضا منصور بديلان؛ لا يُجمعان في خطة واحدة دون تأكيد استقلال الكميات والشروط.'))
            else:
                legend=muted('الأخضر: أقل سعر وحدة مؤهل، وليس الأقل تكلفة نهائية.')
                self.body.addWidget(legend)
            rows=[]
            green=set()
            manual=state=='compare_manual'
            for j,n in enumerate(needs):
                row=[names[j],str(n.qty) if state!='compare_needs' else '—',('230.00 · رصيد 2','200.00 · رصيد 0','115.00 · رصيد 3')[j]]
                for i,o in enumerate(offers[:count]):
                    ln=o.lines[j]
                    chosen=next((p.qty for p in plan.picks if p.offer_index==i and p.line_index==j),0)
                    row.append(f'{fmt(ln.unit_price)}\n'+(f'شراء {chosen} · متاح {ln.available_qty}' if manual else f'متاح {ln.available_qty} · DOT {ln.dot}'))
                    eligible=[p[j] for k,p in enumerate(prices[:count]) if offers[k].lines[j].available_qty>=n.qty]
                    if state not in ('compare_blocked','compare_needs') and ln.available_qty>=n.qty and ln.unit_price==min(eligible):
                        green.add((j,i+3))
                rows.append(row)
            headers=('الصنف','المطلوب','آخر شراء | المخزون')+tuple(f'{suppliers[i]}\nQ-{104+i}' for i in range(count))
            self.matrix=Model(headers,rows,green=green,parent=self)
            total_rows=[['','','']+[f'المستحق {fmt(b.payable)} ج.م\nالاقتصادي {fmt(b.economic)} ج.م' for b in totals[:count]]]
            self.sum=Model(headers,total_rows,parent=self)
            self.frozen=FrozenDocumentTable(self.matrix,self.sum,(215,70,155),self,
                summary_caption='إجمالي بديل المورد\nللكميات المطلوبة')
            for i,o in enumerate(offers[:count]):
                if any(ln.available_qty<n.qty for ln,n in zip(o.lines,needs,strict=True)):
                    total_rows[0][i+3]='تغطية ناقصة\nليس بديلًا كاملًا'
            self.body.addWidget(self.frozen,1)
            picked=best if state=='compare_best' else plan
            if state=='compare_warning':
                picked=build_plan(needs,offers[:3],[Pick(p.offer_index,p.line_index,p.qty-(6 if p.line_index==2 else 0))
                    for p in plan.picks],price_basket,'2026-12-03')
            is_plan=state in ('compare_best','compare_proposal','compare_manual','compare_details','compare_warning')
            detail_button=icon_button('تفاصيل الخطة','fa6-chevron-left')
            details_row=QHBoxLayout();details_row.addWidget(detail_button);details_row.addStretch(1)
            self.body.addLayout(details_row)
            detail_button.setEnabled(is_plan)
            if state=='compare_details':
                drows=[(suppliers[p.offer_index],names[p.line_index],str(p.qty),fmt(offers[p.offer_index].lines[p.line_index].unit_price),'3826',fmt(p.qty*offers[p.offer_index].lines[p.line_index].unit_price)) for p in picked.picks]
                self.details=table(Model(('المورد','الصنف','الكمية','الوحدة','DOT','قبل التوزيع ج.م'),drows,parent=self),self)
                self.details.setMaximumHeight(125);self.body.addWidget(self.details)
                self.frozen.set_summary_visible(False)
            if is_plan:
                ids={offers[p.offer_index].supplier_id for p in picked.picks}
                text=f'الخطة: الاقتصادي {ltr(fmt(picked.economic))} ج.م   ·   المستحق {ltr(fmt(picked.payable))} ج.م'
                covered=sum(p.qty for p in picked.picks)
                meta=f'الموردون: {len(ids)}  ·  تغطية {covered} / 25 وحدة'
                if state=='compare_proposal' and not proposed.proven:meta+=' · اقتراح غير مثبت الأمثلية'
                if state=='compare_warning':meta+=' · ناقص 6؛ يلزم قرار صريح'
            else:
                text='لم تُعتمد خطة شراء' if state!='compare_needs' else 'حدد الكميات أولًا'
                meta=''
            self.summary=QLabel(text+'\n'+meta);self.summary.setWordWrap(False)
            self.summary.setMinimumWidth(min(650,self.width()-280))
            self.add_footer_widget(self.summary)
            self.approve=self.add_footer('اعتماد الشراء',lambda:None,'إغلاق')
            self.approve.setEnabled(is_plan and state!='compare_warning')
            self.frozen.set_row_height(65)
            self.frozen.setMinimumHeight(self.frozen.view.horizontalHeader().height()+65+
                (0 if state=='compare_details' else self.frozen.summary.height())+12)

    report=[]
    for dark in (False,True):
        theme.apply(app,dark=dark)
        for state,title in STATES.items():
            root=Listing(state) if state.startswith('list') else Entry(state) if state.startswith('entry') else Comparison(state)
            if state.startswith('list'):
                root.resize(min(1120,width-40),min(700,height-60))
            for button in root.findChildren(QPushButton):space_button_icon(button)
            root.show();_settle(app)
            if hasattr(root,'advanced'):
                root.advanced._reflow();_settle(app)
                for editor in root.advanced.findChildren(QLineEdit):
                    rect=QRect(editor.mapTo(root.form_scroll.viewport(),editor.rect().topLeft()),editor.size())
                    if not root.form_scroll.viewport().rect().contains(rect):raise AssertionError((state,'advanced input clipped',rect))
            if state=='entry_edit':
                root.view.edit(root.mock.index(1,2));_settle(app)
            screen=app.primaryScreen().availableGeometry()
            if root.width()>screen.width() or root.height()>screen.height():
                raise AssertionError((state,'frame outside screen',root.size()))
            for b in [getattr(root,'save',None),getattr(root,'approve',None),getattr(root,'add',None)]:
                if b is not None:
                    rect=QRect(b.mapTo(root,b.rect().topLeft()),b.size())
                    if not root.rect().contains(rect):
                        raise AssertionError((state,'critical action clipped',rect))
            if hasattr(root,'frozen'):
                if root.frozen.view.viewport().height()<65:raise AssertionError((state,'no complete comparison row'))
                if root.frozen.fixed.horizontalScrollBar().maximum():raise AssertionError('fixed columns clipped')
                root.frozen.view.horizontalScrollBar().setValue(root.frozen.view.horizontalScrollBar().maximum());_settle(app)
                if root.frozen.view.horizontalScrollBar().value()!=root.frozen.summary.horizontalScrollBar().value():raise AssertionError('supplier totals misaligned')
                root.frozen.view.horizontalScrollBar().setValue(0);_settle(app)
            filename=f'{state}_{width}x{height}_{"dark" if dark else "light"}.png'
            root.grab().save(str(out/filename))
            report.append(dict(state=state,title=title,file=filename,theme='dark' if dark else 'light',screen=[width,height],window=list(root.size().toTuple())))
            dispose(root,app)
    (out/f'manifest_{width}x{height}.json').write_text(json.dumps(dict(source='9b1919c',kind='design-only synthetic Qt',captures=report,financial=financial),ensure_ascii=False,indent=2))


def main():
    out=Path(__file__).parent/'images';out.mkdir(exist_ok=True)
    if '--child' in sys.argv:
        i=sys.argv.index('--child');render(out,int(sys.argv[i+1]),int(sys.argv[i+2]));return
    from tools.ui_audit import _screen_config
    with tempfile.TemporaryDirectory() as tmp:
        os.chdir(tmp)
        for width,height in ((1366,768),(1093,614),(1920,1080)):
            env=dict(os.environ,QT_QPA_PLATFORM=f'offscreen:configfile={_screen_config(width,height)}')
            subprocess.run([sys.executable,str(Path(__file__).resolve()),'--child',str(width),str(height)],env=env,check=True)


if __name__=='__main__':
    main()
