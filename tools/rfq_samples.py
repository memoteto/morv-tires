"""Capture real RFQ entry states on isolated fake databases using the shared UI audit checks."""
import json
import os
from pathlib import Path
import subprocess
import sys
import tempfile

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
from tools.ui_audit import SIZES, _screen_config


def _measure_supplier_editor(root):
    from PySide6.QtCore import QPoint
    from morv.ui.tokens import LAYOUT

    def measure(widget):
        return dict(rect=[*widget.mapTo(root, QPoint()).toTuple(), widget.width(), widget.height()],
                    minimum=list(widget.minimumSizeHint().toTuple()),
                    hint=list(widget.sizeHint().toTuple()), minimum_width=widget.minimumWidth(),
                    visible=widget.isVisibleTo(root),
                    fully_visible=widget.visibleRegion().contains(widget.rect()))

    workspace = root.workspace
    table = root.line_table
    rows = []
    for row in root._rows:
        measured = {key: measure(row[key]) for key in
                    ('qty', 'price', 'discount', 'discount_unit', 'dot', 'total')}
        measured['discount_cell'] = measure(row['discount'].parentWidget())
        measured['name'] = measure(row['widget']._invoice_cells[1])
        for key, sample in (('qty', '999999'), ('price', '999,999.99'),
                            ('discount', '999,999.99'), ('dot', 'WWYY')):
            editor = row[key]
            measured[key]['current_text_width'] = editor.fontMetrics().horizontalAdvance(editor.text())
            measured[key]['sample_width'] = editor.fontMetrics().horizontalAdvance(sample)
        rows.append(measured)
    summary = workspace.summary_area
    return dict(workspace=measure(workspace), columns=workspace.columns,
                column_minima=list(workspace._column_minima()),
                table=measure(table), table_budget=table._discount_budget,
                wide_minimum=table.sale_min_width, compact_dot=table.compact_sale_dot,
                compact_discount=table.compact_sale_discount,
                edit_inset=LAYOUT['invoice_line_edit_inset'],
                headers=[measure(header) for header in table.headers], rows=rows,
                summary_viewport=measure(summary.viewport()),
                summary_content=measure(summary.widget()),
                summary_scroll_max=summary.verticalScrollBar().maximum(),
                summary_footer=measure(workspace.footer),
                summary_rows={name: measure(getattr(root, name)) for name in
                              ('subtotal_row', 'discount_total_row', 'before_tax_row',
                               'tax_row', 'economic_row', 'terms_button', 'terms_hint')})


def _check_supplier_editor(root, geometry, tag, width, height):
    inset = geometry['edit_inset']
    for row in geometry['rows']:
        for key in ('qty', 'discount', 'price', 'dot'):
            cell = row[key]
            required = max(cell['current_text_width'], cell['sample_width']) + inset
            if cell['rect'][2] < required:
                raise RuntimeError(f'{tag}: {key} width {cell["rect"][2]} < {required}')
        if row['discount_cell']['rect'][2] < row['discount']['rect'][2] + row['discount_unit']['rect'][2]:
            raise RuntimeError(f'{tag}: compound discount overlaps')
    if width >= 1366 and height >= 768 and root._rows:
        if geometry['compact_dot'] or geometry['compact_discount']:
            raise RuntimeError(f'{tag}: DOT or discount left the main row: {geometry}')
        if geometry['summary_scroll_max']:
            raise RuntimeError(f'{tag}: ordinary summary still scrolls: {geometry}')
        for row in geometry['rows']:
            if row['qty']['rect'][1] != row['dot']['rect'][1]:
                raise RuntimeError(f'{tag}: DOT and quantity are not aligned')
            if row['qty']['rect'][2] >= row['qty']['minimum'][0]:
                raise RuntimeError(f'{tag}: quantity still uses generic minimum')
            if row['discount']['rect'][2] >= row['discount']['minimum'][0]:
                raise RuntimeError(f'{tag}: discount still uses generic minimum')


def _check_supplier_long_values(root, app, tag):
    from morv.core.rfq import Discount
    from morv.ui.tokens import LAYOUT
    from tools.ui_audit import _settle

    row = root._rows[0]
    controls = [row[key] for key in ('qty', 'price', 'discount')]
    previous = [editor.text() for editor in controls]
    unit = row['discount_unit']
    checked = unit.isChecked()
    original = root.lines()
    try:
        unit.setChecked(False)
        for editor, value in zip(controls, ('12345678', '10.00', '1234567.89'), strict=True):
            editor.setText(value)
        root.refresh()
        _settle(app)
        line = root.lines()[0]
        if line.available_qty != 12345678 or line.discount != Discount('amount', 123456789):
            raise RuntimeError(f'{tag}: large input values changed')
        for editor in (row['qty'], row['discount']):
            required = editor.fontMetrics().horizontalAdvance(editor.text()) + LAYOUT['invoice_line_edit_inset']
            if editor.width() < required:
                raise RuntimeError(f'{tag}: long numeric input clipped')
        return _measure_supplier_editor(root)
    finally:
        unit.setChecked(checked)
        for editor, value in zip(controls, previous, strict=True):
            editor.setText(value)
        root.refresh()
        _settle(app)
        if root.lines() != original:
            raise RuntimeError(f'{tag}: layout check changed original lines')


def capture(out):
    from datetime import date,timedelta
    from dataclasses import replace
    from PySide6.QtCore import QRect,QPoint,Qt
    from PySide6.QtWidgets import QApplication
    from morv.core.rfq import RequestLine,QuoteLine,QuoteTerms,Discount
    from morv.infra import users,rfq,rfq_awards,purchasing,supplier_offers
    from morv.infra.db.connection import open_db
    from morv.infra.db.migrator import migrate
    from morv.ui.session import Session
    from morv.ui import theme,workers
    from morv.ui.rfq_dialogs import RequestDialog,QuoteDialog,TierDialog
    from morv.ui.supplier_quote_dialog import SupplierQuoteDialog
    from morv.ui.rfq_decision import DecisionDialog
    from morv.ui.rfq_compare_dialog import CompareDialog
    from morv.ui.rfq_receive_dialog import ReceiveDialog
    from morv.ui.rfq_price_dialog import PriceHistoryDialog
    from morv.ui.supplier_availability import AvailabilityDialog
    from morv.ui.rfq_page import RfqPage
    from morv.ui.rfq_workspace import RfqWorkspace
    from morv.ui.widgets import dispose
    from tools.ui_audit import _settle,_capture_checked
    app = QApplication([])
    workers.SYNC = True
    width,height = app.primaryScreen().availableGeometry().size().toTuple()
    report = {'pages':{},'dialogs':{}}
    with tempfile.TemporaryDirectory() as folder:
        from contextlib import closing
        with closing(open_db(Path(folder)/'fake-rfq.db',create=True)) as con:
            migrate(con)
            user = users.create_user(con,None,'admin','مدير تجريبي','Admin12345','manager')
            session = Session(con,user)
            sids = tuple(con.execute('INSERT INTO suppliers(name,name_norm,mobile) VALUES(?,?,?)',
                (name,name,f'0100000000{i}')).lastrowid for i,name in enumerate(
                    ['مورد الإطارات التجريبي','شركة البطاريات التجريبية','المورد الثالث التجريبي']))
            iids = tuple(con.execute("INSERT INTO items(kind,code,name,name_norm,price_retail,price_wholesale,price_super) "
                "VALUES(?,?,?,?,100,100,100)",(kind,f'RFQ-{i}',name,name)).lastrowid
                for i,(kind,name) in enumerate([('tire','إطار Michelin 205/55R16'),('battery','بطارية Varta 70 أمبير')]))
            today = date.today().isoformat()
            expires = (date.today()+timedelta(days=14)).isoformat()
            purchasing.post_invoice(con,user,request_key='rfq-reference-buy',supplier_id=sids[0],
                supplier_invoice_no='REFERENCE-01',invoice_date=today,
                lines=[purchasing.PurchaseLine(iids[0],2,23000,'2324')])
            multi_item = con.execute("INSERT INTO items(kind,code,name,name_norm,price_retail,price_wholesale,price_super) "
                "VALUES('tire','REF-MULTI','إطار متعدد الدفعات','إطار متعدد الدفعات',100,100,100)").lastrowid
            purchasing.post_invoice(con,user,request_key='rfq-reference-multi-buy',supplier_id=sids[0],
                supplier_invoice_no='REFERENCE-02',invoice_date=today,
                lines=[purchasing.PurchaseLine(multi_item,2,21000,'2324'),
                       purchasing.PurchaseLine(multi_item,3,24000,'2424')])
            multi_request = rfq.save_request(con,user,request_key='rfq-reference-multi-request',issued=today,
                expires=expires,lines=(RequestLine('multi',multi_item,5),),supplier_ids=sids)
            viewer = users.create_user(con,user,'viewer','مستخدم دون صلاحية التكلفة','Viewer12345','cashier')

            request = rfq.save_request(con,user,request_key='rfq-visual-request',issued=today,expires=expires,
                lines=tuple(RequestLine(str(i),iid,8 if i==0 else 3) for i,iid in enumerate(iids)),supplier_ids=sids)
            lines = rfq.get_request(con,user,request.request_id)['lines']
            terms = QuoteTerms(price_mode='exclusive',freight_amount=25000,invoice_discount=Discount('percent',500),
                               payment_days=30,lead_days=3,warranty='وفق ضمان المصنع')
            quote = rfq.save_quote(con,user,request_key='rfq-visual-quote',rfq_revision_id=request.revision_id,
                supplier_id=sids[0],reference='Q-2026-105',issued=today,expires=expires,terms=terms,
                lines=tuple(QuoteLine(ln['id'],f'lot{i}',ln['qty'],325000 if i==0 else 450000,
                    dot='2324' if i==0 else None,conformity='match',tax_rate_bp=1400,deductible=True)
                    for i,ln in enumerate(lines)))
            rfq.save_quote(con,user,request_key='rfq-visual-rival',rfq_revision_id=request.revision_id,
                supplier_id=sids[1],reference='Q-2026-106',issued=today,expires=expires,
                terms=QuoteTerms(price_mode='exclusive',freight_amount=10000,payment_days=15),
                lines=tuple(QuoteLine(ln['id'],f'lot{i}',ln['qty'] if i==0 else 2,315000 if i==0 else 440000,
                    dot='2424' if i==0 else None,conformity='match',tax_rate_bp=1400,deductible=True)
                    for i,ln in enumerate(lines)))

            extra_sids = tuple(con.execute('INSERT INTO suppliers(name,name_norm,mobile) VALUES(?,?,?)',
                (f'مورد إضافي {i}',f'extra supplier {i}',f'0110000000{i}')).lastrowid for i in range(7))
            wide_request = rfq.save_request(con,user,request_key='rfq-visual-wide',issued=today,expires=expires,
                lines=tuple(RequestLine(str(i),iid,8 if i==0 else 3) for i,iid in enumerate(iids)),
                supplier_ids=sids+extra_sids)

            from morv.infra import email_config,email_contacts,whatsapp,whatsapp_consents
            from morv.core.email_policy import EmailConfig
            from morv.infra.db.connection import transaction
            from morv.ui.whatsapp_documents import RfqWhatsAppPreview
            from morv.ui.rfq_documents_dialog import SupplierDocumentsDialog
            from morv.infra import shop
            shop.save_identity(con,user,shop.Shop(name='محل تجريبي',phone='01000000099'))
            base = whatsapp.load(con)
            whatsapp.save(con,user,replace(base,enabled=True,enabled_types=('supplier_rfq',)),expected=base)
            whatsapp_consents.grant(con,user,'supplier',sids[0],'supplier_rfq','01000000000',confirmed=True,expected=None)

            def whatsapp_view():
                dialog = RfqWhatsAppPreview(session,request.request_id)
                dialog.supplier.setCurrentIndex(1)
                dialog.phone.setCurrentIndex(1)
                return dialog

            def award_view():
                first = CompareDialog(session,request.request_id)
                first.run_best()
                first.approve()
                dispose(first,app)
                return CompareDialog(session,request.request_id)

            def receive_view():
                dispose(award_view(),app)
                return ReceiveDialog(session,rfq_awards.get_awards(con,user,request.request_id)[-1]['id'])

            r4_seq = 0

            def r4_view(kind):
                nonlocal r4_seq
                from morv.infra import rfq_comparison, rfq_purchase
                from morv.ui.rfq_award_history import OfferAwardsDialog
                from morv.ui.rfq_documents_dialog import SavedDocumentsDialog
                from PySide6.QtCore import QItemSelectionModel
                r4_seq += 1
                sources = []
                for index in range(2):
                    q = rfq.save_quote(con,user,request_key=f'r4-visual-{r4_seq}-{index}',
                        rfq_revision_id=None,supplier_id=sids[0],
                        reference='مرجع-'+('R'*90)+str(index) if kind=='long_documents' else f'R4-{r4_seq}-{index}',
                        independence_reference=f'physical stock {r4_seq}-{index}',issued=today,expires=expires,
                        terms=QuoteTerms(price_mode='none',freight_amount=1001,
                            invoice_discount=Discount('amount',1003),payment_days=30,payment_from='received_date'),
                        lines=tuple(QuoteLine(None,f'r4-{j}',8 if j==0 else 3,325000+j*50000,
                            offered_item_id=iid,dot='2324' if j==0 else None,conformity='match')
                            for j,iid in enumerate(iids)))
                    sources.append((q.offer_id,q.revision_id))
                needs=tuple((iid,8 if j==0 else 3,None) for j,iid in enumerate(iids))
                data=rfq_comparison.load(con,user,sources,needs)
                first=next(o for o in data.offers if o.quote_id==sources[0][1])
                saved=rfq_comparison.approve(con,user,selection=sources,needs=needs,
                    expected_token=data.token,request_key=f'r4-approval-{r4_seq}',method='manual',
                    picks=tuple(zip(first.line_ids,(8,3),strict=True)),reason='visual sample')
                if kind in ('documents','long_documents'):
                    from morv.infra import rfq_documents
                    from morv.ui import report_export
                    table=rfq_documents.award_table(con,user,award_id=saved.award_id,quote_id=sources[0][1])
                    page=report_export.preview_image(table,shop=shop.load(con),printed_at=today)
                    if not page.save(str(out/f'rfq_r4_award_report_{width}x{height}.png')):
                        raise RuntimeError('Could not capture the supplier award report')
                    return SavedDocumentsDialog(session,award_id=saved.award_id)
                if kind=='offer':
                    return SavedDocumentsDialog(session,offer_id=sources[0][0],revision_id=sources[0][1])
                if kind=='history':
                    dialog=OfferAwardsDialog(session,sources[0][0])
                    dialog.view.selectionModel().select(dialog.proxy.index(0,0),
                        QItemSelectionModel.SelectionFlag.ClearAndSelect|QItemSelectionModel.SelectionFlag.Rows)
                    return dialog
                if kind=='partial':
                    line=rfq_purchase.receivable(con,user,saved.award_id)[0]['lines'][0]['id']
                    rfq_purchase.convert(con,user,award_id=saved.award_id,quote_id=sources[0][1],
                        request_key=f'r4-receipt-{r4_seq}',supplier_invoice_no=f'R4-IN-{r4_seq}',
                        invoice_date=today,received_date=today,receipts=((line,3),))
                dialog=ReceiveDialog(session,saved.award_id)
                if kind!='blocked':
                    for index,line in enumerate(dialog.model.lines):
                        dialog.model.setData(dialog.model.index(index,dialog.model.QTY),line['remaining'])
                return dialog

            def workbench_award():
                dispose(award_view(),app)
                return RfqPage(session,requests=True)
            incoming = rfq.save_quote(con,user,request_key='incoming-visual-offer',rfq_revision_id=None,
                supplier_id=sids[0],reference='IN-2026-20',issued=today,expires=expires,terms=terms,
                lines=tuple(QuoteLine(None,f'incoming-{i}',8 if i==0 else 3,325000 if i==0 else 450000,
                    offered_item_id=iid,dot='2324' if i==0 else None,tax_rate_bp=1400,deductible=True)
                    for i,iid in enumerate(iids)))
            for i in range(9):
                rfq.save_quote(con,user,request_key=f'incoming-visual-extra-{i}',rfq_revision_id=None,
                    supplier_id=sids[i%len(sids)],reference=f'IN-2026-{100+i}',issued=today,expires=expires,terms=terms,
                    lines=(QuoteLine(None,'incoming-extra',5,250000,offered_item_id=iids[0],dot='2324',
                                     tax_rate_bp=1400,deductible=True),))
            decisions = []
            for i,supplier in enumerate(sids+extra_sids[:1]):
                saved = rfq.save_quote(con,user,request_key=f'decision-visual-{i}',rfq_revision_id=None,
                    supplier_id=supplier,reference=f'DECISION-{i}',issued=today,expires=expires,
                    terms=replace(terms,freight_amount=10000*i),
                    lines=tuple(QuoteLine(None,f'decision-{j}',8 if j==0 else 3,320000+i*5000+j*50000,
                        offered_item_id=iid,dot='2324' if j==0 else None,conformity='match',
                        tax_rate_bp=1400,deductible=True) for j,iid in enumerate(iids)))
                decisions.append((saved.offer_id,saved.revision_id))
            for dark in (False,True):
                theme.apply(app,dark=dark)
                mode = 'dark' if dark else 'light'
                for name,make in [(f'decision_{state}',lambda:DecisionDialog(session,decisions))
                                  for state in ('empty','best','suggestion','partial','details','search','terms','needs','matches')]+[('request_empty',lambda:RequestDialog(session)),
                                  ('quote_empty',lambda:QuoteDialog(session,request.request_id)),
                                  ('advisory_empty',lambda:SupplierQuoteDialog(session)),
                                  ('advisory_filled',lambda:SupplierQuoteDialog(session,supplier_offers.get_offer(con,user,incoming.offer_id))),
                                  ('advisory_compare',lambda:DecisionDialog(session,decisions,advisory=True)),
                                  ('incoming_empty',lambda:QuoteDialog(session)),
                                  ('incoming_filled',lambda:QuoteDialog(session,None,incoming.revision_id)),
                                  ('incoming_search',lambda:QuoteDialog(session)),
                                  ('incoming_details',lambda:QuoteDialog(session,None,incoming.revision_id)),
                                  ('incoming_edit',lambda:QuoteDialog(session,None,incoming.revision_id)),
                                  ('incoming_summary',lambda:QuoteDialog(session,None,incoming.revision_id)),
                                  ('incoming_list',lambda:RfqPage(session)),
                                  ('incoming_selected',lambda:RfqPage(session)),
                                  ('incoming_availability',lambda:AvailabilityDialog(session,incoming.offer_id)),
                                  ('request',lambda:RequestDialog(session,request.request_id)),
                                  ('quote',lambda:QuoteDialog(session,request.request_id,quote.revision_id)),
                                  ('quote_partial',lambda:QuoteDialog(session,request.request_id,quote.revision_id)),
                                  ('quote_unpriced',lambda:QuoteDialog(session,request.request_id,quote.revision_id)),
                                  ('workspace_reference_multi',lambda:RfqWorkspace(session,multi_request.request_id,editable=True)),
                                  ('workspace_reference_hidden',lambda:RfqWorkspace(Session(con,viewer),request.request_id)),
                                  ('workspace_entry',lambda:RfqWorkspace(session,request.request_id,editable=True)),
                                  ('workspace_entry_add',lambda:RfqWorkspace(session,request.request_id,editable=True)),
                                  ('workspace_entry_terms',lambda:RfqWorkspace(session,request.request_id,editable=True)),
                                  ('workspace_entry_lots',lambda:RfqWorkspace(session,request.request_id,editable=True)),
                                  ('workspace_entry_empty',lambda:RfqWorkspace(session,editable=True)),
                                  ('workspace',lambda:RfqWorkspace(session,request.request_id)),
                                  ('workspace_search',lambda:RfqWorkspace(session,request.request_id)),
                                  ('workspace_suppliers',lambda:RfqWorkspace(session,request.request_id)),
                                  ('workspace_ten',lambda:RfqWorkspace(session,wide_request.request_id)),
                                  ('tiers',lambda:TierDialog((),quantity=True,mode='all_units',parent=None)),
                                  ('compare',lambda:CompareDialog(session,request.request_id)),
                                  ('compare_award',award_view),
                                  ('receive',receive_view),
                                  *[(f'r4_{state}',lambda state=state:r4_view(state))
                                    for state in ('receive','partial','blocked','history','documents','long_documents','offer')],
                                  ('prices',lambda:PriceHistoryDialog(session)),
                                  ('whatsapp',whatsapp_view),
                                  ('documents',lambda:SupplierDocumentsDialog(True)),
                                  ('workbench',lambda:RfqPage(session,requests=True)),
                                  ('workbench_award',workbench_award)]:
                    selected = os.environ.get('MORV_RFQ_SAMPLE_FILTER')
                    if selected and selected not in name:
                        continue
                    share_sample = name in ('r4_documents','r4_long_documents','r4_offer')
                    if share_sample:
                        old_email = email_config.load(con)
                        with transaction(con):
                            email_contacts.apply(con,user,'supplier',sids[0],'supplier@example.com',
                                True,expected=('',False),confirmed=True)
                        email_config.save(con,user,EmailConfig(enabled=True,host='smtp.example.com',
                            username='shop@example.com',sender='shop@example.com'),expected=old_email)
                    root = make()
                    try:
                        if name.startswith('workbench') or name in ('incoming_list','incoming_selected'):
                            root.resize(width-40,height-60)
                        root.show()
                        _settle(app)
                        if name.startswith('decision_') or name=='advisory_compare':
                            if root.data is None or root.running:
                                raise RuntimeError(f'{name}: comparison did not finish loading')
                            if name!='decision_empty':
                                for entry in root.entries:
                                    entry['qty'] = 8 if entry['item_id']==iids[0] else 3
                                root.invalidate('best_complete' if name=='decision_best' else 'suggestion')
                                _settle(app)
                                if root.plan is None:
                                    raise RuntimeError(f'{name}: no calculated plan: {root.feedback}')
                            if name in ('decision_partial','decision_details'):
                                root.picks = {next(iter(root.picks)):1}
                                if name=='decision_details':
                                    root.entries[0]['notes']='ضمان ومواصفات تحتاج مراجعة يدوية'
                                root.invalidate('manual')
                                _settle(app)
                                root.reason.setText('اختيار كمية جزئية للمراجعة')
                                root.shortfall.setChecked(True)
                            if name=='decision_details':
                                root.details_button.setChecked(True)
                            if name=='decision_search':
                                root.search_button.setChecked(True)
                            _settle(app)
                        if name.startswith('workbench'):
                            root.show_preview_id(request.request_id)
                        if name=='incoming_list':
                            root.show_preview_id(incoming.offer_id)
                        if name=='incoming_selected':
                            root.search.setText('IN-2026-')
                            root.reload()
                            from PySide6.QtTest import QTest
                            from PySide6.QtWidgets import QStyle,QStyleOptionViewItem
                            for row in range(5):
                                index=root.model.index(row,0)
                                option=QStyleOptionViewItem();option.initFrom(root.view)
                                root.view.itemDelegate().initStyleOption(option,index)
                                option.rect=root.view.visualRect(index)
                                rect=root.view.style().subElementRect(QStyle.SubElement.SE_ItemViewItemCheckIndicator,option,root.view)
                                QTest.mouseClick(root.view.viewport(),Qt.MouseButton.LeftButton,pos=rect.center())
                            if len(root.selected_quotes)!=5 or not root.preview.isHidden():
                                raise RuntimeError('checkbox selection opened preview or lost the source list')
                        if name=='incoming_search':
                            root.item_search.setFocus()
                        if name in ('incoming_details', 'incoming_edit'):
                            root.edit_line(root.line_model.index(0, 0))
                        if name=='incoming_summary':
                            from PySide6.QtCore import QTimer
                            def apply_sample_terms(root=root):
                                root.term_editors['freight_amount'][0].setText('25.00')
                                root.term_editors['invoice_discount'][0].setText('10.00')
                                root.term_editors['payment_method'][0].setText('نقدي')
                                root.terms_dialog.accept()
                            QTimer.singleShot(0, apply_sample_terms)
                            root.edit_terms()
                            root.review()

                        if name=='compare':
                            root.run_best()
                            _settle(app)
                        if name=='workspace_entry_add':
                            root.search_button.click()
                        if name=='workspace_entry_terms':
                            root.editing.show_quote(sids[0])
                        if name=='workspace_entry_lots':
                            root.editing.show_line(root.matrix.index(0,3))
                        if name=='workspace_search':
                            root.search_button.click()
                        if name=='workspace_suppliers':
                            root.suppliers_button.click()
                        if name=='workspace_reference_hidden':
                            tip = root.matrix.index(0,2).data(Qt.ItemDataRole.ToolTipRole)
                            if '230.00' in tip or root.references.values[iids[0]].purchases:
                                raise RuntimeError('purchase cost leaked into a restricted reference')
                        if name.startswith('workspace'):
                            _settle(app)
                            table = root.table
                            if table.fixed.horizontalScrollBar().maximum():
                                raise RuntimeError(f'{name}: fixed columns are clipped')
                            before = table.fixed.geometry()
                            table.view.horizontalScrollBar().setValue(table.view.horizontalScrollBar().maximum())
                            _settle(app)
                            if table.fixed.geometry()!=before:
                                raise RuntimeError(f'{name}: fixed columns moved')
                            if table.summary.horizontalScrollBar().value()!=table.view.horizontalScrollBar().value():
                                raise RuntimeError(f'{name}: supplier summary lost horizontal alignment')
                            if hasattr(root, 'approve_button') or root.close_button.isHidden():
                                raise RuntimeError(f'{name}: workspace must offer close without approval')
                            if name=='workspace_suppliers':
                                selection = root.parties.selection
                                for row in range(root.parties.model.rowCount()):
                                    rect = selection.visualRect(root.parties.model.index(row,0))
                                    if rect.isEmpty() or not selection.viewport().rect().contains(rect):
                                        raise RuntimeError(f'{name}: selected supplier is not visible')
                                if table.view.viewport().height()<table.view.rowHeight(0):
                                    raise RuntimeError(f'{name}: table cannot show one full row')
                        if name=='quote_partial':
                            root.lines=root.lines[:1]
                            root.refresh_lines()
                        if name=='quote_unpriced':
                            root.lines[0]=replace(root.lines[0],unit_price=None)
                            root.refresh_lines()
                        if name.startswith('quote'):
                            root.review()
                        states = ('folded','expanded') if name in ('quote','request','quote_empty','request_empty','incoming_empty','incoming_filled') else ('normal',)
                        for state in states:
                            if state=='expanded':
                                if name.startswith('request'):
                                    root.details_toggle.setChecked(True)
                                    _settle(app)
                                    editor = root.minimum_year
                                    viewport = root.form_scroll.viewport()
                                    top = editor.mapTo(root.form_scroll.widget(),QPoint()).y()
                                    root.form_scroll.verticalScrollBar().setValue(
                                        top-max(0,(viewport.height()-editor.height())//2))
                                    _settle(app)
                                    position = editor.mapTo(viewport,QPoint())
                                    if not viewport.rect().contains(QRect(position,editor.size())):
                                        raise RuntimeError(f'{name}: expanded editor is not fully visible')
                                else:
                                    _capture_options(root.terms_dialog, app, out,
                                        f'rfq_{name}_terms_{width}x{height}_{mode}', report, height,
                                        expect_folded=name.startswith('incoming_'))
                            if name=='incoming_details':
                                _capture_options(root.details_dialog, app, out,
                                    f'rfq_{name}_tax_discount_{width}x{height}_{mode}', report, height)
                            tag=f'rfq_{name}_{state}_{width}x{height}_{mode}'
                            _capture_checked(root,app,out,tag,report,dialog=not (name.startswith('workbench') or name in ('incoming_list','incoming_selected')),screen_h=height)
                            info = report['pages' if name.startswith('workbench') or name in ('incoming_list','incoming_selected') else 'dialogs'][tag]
                            if name.startswith('r4_') and isinstance(root,ReceiveDialog):
                                for widget in (root.post_button,root.reviewed,root.summary,root.financial_button):
                                    bounds=QRect(widget.mapTo(root,QPoint()),widget.size())
                                    if not root.rect().contains(bounds) or not widget.visibleRegion():
                                        raise RuntimeError(f'{tag}: receipt review action is clipped')
                                info['receipt_viewport_height']=root.view.viewport().height()
                                if root.view.viewport().height()<root.view.rowHeight(0):
                                    raise RuntimeError(f'{tag}: receipt cannot show one complete row')
                                if name=='r4_receive':
                                    _capture_decision_option(root,root.show_financial_details,app,out,
                                        tag+'_financial',report,height)
                            if share_sample:
                                from PySide6.QtWidgets import QPushButton
                                buttons = {b.text(): b for b in root.footer.findChildren(QPushButton) if b.isVisible()}
                                if set(buttons) != {'تحميل','إرسال','نسخة داخلية','تكبير'}:
                                    raise RuntimeError(f'{tag}: sharing footer actions missing: {list(buttons)}')
                                if [a.text() for a in buttons['إرسال'].menu().actions() if a.isVisible()] != ['واتساب', 'البريد']:
                                    raise RuntimeError(f'{tag}: sharing channels missing')
                                menu = buttons['تحميل'].menu()
                                if menu is None or [a.text() for a in menu.actions()] != ['PDF', 'صورة PNG']:
                                    raise RuntimeError(f'{tag}: download formats missing')
                                if not all(a.isEnabled() for a in menu.actions()):
                                    raise RuntimeError(f'{tag}: supported download formats disabled')
                                if root._source.isNull() or root.preview_area.viewport().height() <= 0:
                                    raise RuntimeError(f'{tag}: document preview is missing')
                                if root.image is None or root.image.width() != 1440:
                                    raise RuntimeError(f'{tag}: compact commercial document not rendered')
                                if root.image.height() * 210 >= root.image.width() * 297:
                                    raise RuntimeError(f'{tag}: short sample occupies a full A4 sheet')
                                if not root.document.grid or root.document.grid.headers != root.preview_table.headers:
                                    raise RuntimeError(f'{tag}: commercial grid does not match supplier projection')
                                if not root.document.date or not root.document.totals:
                                    raise RuntimeError(f'{tag}: commercial date or summary missing')
                                if not dict(root.document.info).get('المورد'):
                                    raise RuntimeError(f'{tag}: commercial supplier field missing')
                                info['share_geometry'] = {
                                    'window': list(root.size().toTuple()),
                                    'info_fields': [label for label, _ in root.document.info],
                                    'summary_fields': [label for label, _ in root.document.totals],
                                    'viewport': list(root.preview_area.viewport().size().toTuple()),
                                    'pages': root.page_count,
                                    'document_pixels': list(root.image.size().toTuple()),
                                    'preview_pixels': list(root.page.size().toTuple()),
                                    'buttons': {label: list(b.size().toTuple()) for label,b in buttons.items()}}
                                for label,button in buttons.items():
                                    bounds = QRect(button.mapTo(root,QPoint()),button.size())
                                    if not root.rect().contains(bounds) or not button.visibleRegion().contains(button.rect()):
                                        raise RuntimeError(f'{tag}: sharing action is clipped: {label}')
                            if name in ('r4_documents','r4_long_documents'):
                                bounds=QRect(root.source.mapTo(root,QPoint()),root.source.size())
                                if not root.rect().contains(bounds):
                                    raise RuntimeError(f'{tag}: supplier source is clipped')
                            if isinstance(root, DecisionDialog):
                                if name in ('decision_best','advisory_compare'):
                                    _capture_decision_option(root,root.financial_button.click,app,out,
                                        tag+'_financial',report,height)
                                if name=='advisory_compare':
                                    from morv.ui import rfq_decision_options as options
                                    _capture_decision_option(root,lambda root=root:options.show_offer_terms(root,0),app,out,
                                        tag+'_terms',report,height)
                                if name in ('decision_terms','decision_needs','decision_matches'):
                                    from morv.ui import rfq_decision_options as options
                                    actions = {
                                        'decision_terms':lambda root=root:options.show_offer_terms(root,0),
                                        'decision_needs':lambda root=root:options.edit_need(root,0),
                                        'decision_matches':lambda root=root:options.edit_matches(root)}
                                    _capture_decision_option(root,actions[name],app,out,tag+'_dialog',report,height)
                                table=root.table
                                if name in ('decision_best','decision_details','advisory_compare'):
                                    _measure_decision_text(root, tag, info)
                                info['matrix_viewport_height']=table.view.viewport().height()
                                info['matrix_row_height']=table.view.rowHeight(0)
                                if root.advisory:
                                    rows_height = table.view.verticalHeader().length()
                                    empty_height = max(0, table.view.viewport().height()-rows_height)
                                    gap = root.result_card.geometry().top()-table.geometry().bottom()-1
                                    info['advisory_layout'] = dict(rows_height=rows_height,
                                        viewport_height=table.view.viewport().height(), empty_height=empty_height,
                                        table_height=table.height(), result_height=root.result_card.height(),
                                        result_gap=gap, single=root.single_total.text(),
                                        distribution=root.distributed_total.text(), saving=root.saving_total.text() or root.saving_economic.text(),
                                        single_economic=root.single_economic.text(),
                                        distribution_economic=root.distributed_economic.text())
                                    from morv.ui.tokens import LAYOUT
                                    pairs = [(root.single_label, root.single_total),
                                             (root.distributed_label, root.distributed_total),
                                             (root.saving_label, root.saving_total)]
                                    pairs = [(label, value) for label, value in pairs if value.isVisibleTo(root)]
                                    label_rects = [label.geometry() for label, _ in pairs]
                                    value_rects = [value.geometry() for _, value in pairs]
                                    gaps = [max(l.left()-v.right()-1,v.left()-l.right()-1)
                                            for l,v in zip(label_rects,value_rects,strict=True)]
                                    info['advisory_layout'].update(
                                        label_edges=[r.right() for r in label_rects],
                                        value_edges=[r.right() for r in value_rects],
                                        column_gaps=gaps,
                                        currency=root.result_currency.text())
                                    economic_values = [w for w in (root.single_economic, root.distributed_economic,
                                                                   root.saving_economic) if w.isVisibleTo(root)]
                                    info['advisory_layout']['economic_edges'] = [w.geometry().right() for w in economic_values]
                                    info['advisory_layout']['header_height'] = root.payable_heading.height()
                                    info['advisory_layout']['summary_left'] = root.result_amounts.mapTo(root.result_card,QPoint()).x()
                                    info['advisory_layout']['summary_bottom_gap'] = root.body.contentsRect().bottom()-root.result_card.geometry().bottom()
                                    if (not root.result_currency.isHidden() or root.result_currency.text() or
                                            info['advisory_layout']['summary_left'] != 0 or
                                            abs(info['advisory_layout']['summary_bottom_gap']) > LAYOUT['document_spacing']):
                                        raise RuntimeError(f'{tag}: comparison summary not at bottom left: '+str(info['advisory_layout']))
                                    info['advisory_layout'].update(
                                        window_size=list(root.size().toTuple()),
                                        supplier_minimum=table.supplier_minimum,
                                        supplier_viewport=table.view.viewport().width(),
                                        horizontal_range=table.view.horizontalScrollBar().maximum(),
                                        vertical_range=table.view.verticalScrollBar().maximum())
                                    if not table.fixed.isColumnHidden(1) or table.fixed.isColumnHidden(2):
                                        raise RuntimeError(f'{tag}: quantity/history column visibility incorrect')
                                    if (table.view.viewport().width() >=
                                            table.supplier_minimum * (root.matrix.columnCount()-3)
                                            and table.view.horizontalScrollBar().maximum()):
                                        raise RuntimeError(f'{tag}: unnecessary horizontal scrolling')
                                    print(f'RFQ_LAYOUT_DIAG {tag} '+json.dumps(info['advisory_layout'],ensure_ascii=False),flush=True)
                                    if len({w.geometry().right() for w in economic_values})>1:
                                        raise RuntimeError(f'{tag}: tax-adjusted amounts not aligned')
                                    for widget in (*economic_values, root.result_currency,
                                                   root.payable_heading, root.economic_heading):
                                        if widget.isVisibleTo(root) and widget.fontMetrics().horizontalAdvance(
                                                widget.text())>widget.contentsRect().width():
                                            raise RuntimeError(f'{tag}: tax amount or heading clipped: {widget.text()}')
                                    if (len({r.right() for r in label_rects})>1 or
                                            len({r.right() for r in value_rects})>1 or
                                            any(gap!=LAYOUT['document_metric_gap'] for gap in gaps)):
                                        raise RuntimeError(f'{tag}: comparison amounts not aligned: '+str(info['advisory_layout']))
                                    for label,value in pairs:
                                        for widget in (label,value):
                                            if max((widget.fontMetrics().horizontalAdvance(line)
                                                    for line in widget.text().splitlines()),default=0)>widget.contentsRect().width():
                                                raise RuntimeError(f'{tag}: comparison amount text clipped: {widget.text()}')
                                    if table.view.viewport().height()<min(rows_height,table.view.rowHeight(0)*2):
                                        raise RuntimeError(f'{tag}: comparison cannot show two complete rows: '+str(info['advisory_layout']))
                                    if not root.legend.isHidden():
                                        raise RuntimeError(f'{tag}: redundant comparison legend exposed')
                                    if empty_height > table.view.horizontalScrollBar().sizeHint().height()+2*table.view.frameWidth()+table.layout().spacing():
                                        raise RuntimeError(f'{tag}: unused comparison viewport height {empty_height}')
                                    if not root.result_card.isVisibleTo(root) or not root.rect().contains(QRect(
                                            root.result_card.mapTo(root,QPoint()),root.result_card.size())):
                                        raise RuntimeError(f'{tag}: comparison result not visible inside window')
                                    if not root.best_button.isHidden() or not root.suggest_button.isHidden():
                                        raise RuntimeError(f'{tag}: redundant manual calculation buttons exposed')
                                    if not root.approve_button.isHidden() or not root.conditions.isHidden() or not root.close_button.visibleRegion():
                                        raise RuntimeError(f'{tag}: advisory comparison exposes approval controls or hides close')
                                elif not root.approve_button.visibleRegion():
                                    raise RuntimeError(f'{tag}: approval footer hidden')
                                if table.view.viewport().height()<table.view.rowHeight(0):
                                    raise RuntimeError(f'{tag}: comparison cannot show one complete item row')
                                for col in range(3,root.matrix.columnCount()):
                                    if table.view.columnWidth(col)!=table.summary.columnWidth(col):
                                        raise RuntimeError(f'{tag}: supplier totals lost column alignment')
                                table.view.horizontalScrollBar().setValue(table.view.horizontalScrollBar().maximum())
                                _settle(app)
                                if table.view.horizontalScrollBar().value()!=table.summary.horizontalScrollBar().value():
                                    raise RuntimeError(f'{tag}: supplier totals lost scroll alignment')
                                _capture_checked(root,app,out,tag+'_scroll_end',report,dialog=True,screen_h=height)
                            if isinstance(root, QuoteDialog):
                                info['header_scroll_max'] = root.form_scroll.verticalScrollBar().maximum()
                                info['table_viewport_height'] = root.line_table.viewport().height()
                                info['pinned_entry'] = list(root.pinned_entry.geometry().getRect())
                                if name!='incoming_search' and info['header_scroll_max']:
                                    raise RuntimeError(f'{tag}: compact quote header needs scrolling')
                                expected_details = (root.request is not None or root.selected_item is not None
                                                    or root.editing is not None or root.line_table.currentIndex().isValid())
                                if root.details_button.isVisibleTo(root) != expected_details:
                                    raise RuntimeError(f'{tag}: contextual line options visibility mismatch')
                                actions = [root.terms_button, root.add_button]
                                if expected_details:
                                    actions.append(root.details_button)
                                for action in actions:
                                    if not action.visibleRegion().contains(action.rect()):
                                        raise RuntimeError(f'{tag}: main action clipped: {action.text()}')

                            if info['outside_screen']:
                                raise RuntimeError(f'{tag}: {info}')
                            from PySide6.QtWidgets import QAbstractButton,QScrollArea
                            for scroll in root.findChildren(QScrollArea):
                                if scroll.isVisibleTo(root) and scroll.widget() is not None:
                                    if scroll.widget().width()>scroll.viewport().width():
                                        raise RuntimeError(f'{tag}: horizontal form clipping')
                            info['scroll_reachable_buttons'] = []
                            for clipped in info['clipped_buttons']:
                                button = next(b for b in root.findChildren(QAbstractButton)
                                              if b.text()==clipped['text'] and b.isVisibleTo(root))
                                scroll = button.parentWidget()
                                while scroll is not None and not isinstance(scroll,QScrollArea):
                                    scroll = scroll.parentWidget()
                                if scroll is None:
                                    raise RuntimeError(f'{tag}: unreachable action {clipped}')
                                scroll.ensureWidgetVisible(button,0,0)
                                _settle(app)
                                point=button.mapTo(scroll.viewport(),button.rect().topLeft())
                                if not scroll.viewport().rect().contains(QRect(point,button.size())):
                                    raise RuntimeError(f'{tag}: action cannot be reached by scrolling {clipped}')
                                info['scroll_reachable_buttons'].append(button.text())
                            if info['clipped_buttons']:
                                _capture_checked(root,app,out,tag+'_scroll_end',report,
                                                 dialog=True,screen_h=height)
                            if not name.startswith('workbench') and hasattr(root,'pinned_entry'):
                                from PySide6.QtWidgets import QLabel
                                entry=QRect(root.pinned_entry.mapTo(root,QPoint()),root.pinned_entry.size())
                                viewport=root.form_scroll.viewport()
                                bounds=QRect(viewport.mapTo(root,QPoint()),viewport.size())
                                if bounds.intersects(entry):
                                    raise RuntimeError(f'{tag}: terms viewport intersects pinned entry')
                                for label in root.form_scroll.findChildren(QLabel):
                                    visible=label.visibleRegion().translated(label.mapTo(root,QPoint()))
                                    if not visible.intersected(entry).isEmpty():
                                        raise RuntimeError(f'{tag}: terms label paints over pinned entry')
                            if isinstance(root,SupplierQuoteDialog):
                                info['editor_geometry'] = _measure_supplier_editor(root)
                                _check_supplier_editor(root, info['editor_geometry'], tag, width, height)
                                if name == 'advisory_filled' and width >= 1366 and height >= 768:
                                    info['editor_long_values'] = _check_supplier_long_values(root, app, tag)
                                for button in (root.save_btn,root.cancel_btn,root.terms_button):
                                    if not button.visibleRegion().contains(button.rect()):
                                        raise RuntimeError(f'{tag}: quotation footer action clipped')
                            if isinstance(root, (RequestDialog, QuoteDialog, TierDialog)):
                                point=root.add_button.mapTo(root,root.add_button.rect().topLeft())
                                if not root.rect().contains(QRect(point,root.add_button.size())):
                                    raise RuntimeError(f'{tag}: line action outside frame')
                    finally:
                        if isinstance(root,RfqWorkspace) and root.editing:
                            root.editing.clear()
                        dispose(root,app)
                        if share_sample:
                            email_config.save(con,user,old_email,expected=email_config.load(con))
                            with transaction(con):
                                email_contacts.apply(con,user,'supplier',sids[0],'',False,
                                    expected=('supplier@example.com',True))
                        if name in ('compare_award','receive','workbench_award'):
                            rfq_awards.cancel_award(con,user,award_id=rfq_awards.get_awards(
                                con,user,request.request_id)[-1]['id'],request_key=f'rfq-visual-cancel-{name}-{mode}',
                                reason='visual sample')
    (out/f'report_{width}x{height}.json').write_text(json.dumps(report,ensure_ascii=False,indent=2),encoding='utf-8')


def _check_option_editors(dialog, app, tag, editors):
    from PySide6.QtCore import QRect
    from PySide6.QtWidgets import QAbstractButton
    from tools.ui_audit import _settle

    scroll = dialog.scroll
    viewport = scroll.viewport()
    if scroll.widget().width() > viewport.width():
        raise RuntimeError(f'{tag}: option dialog clipped horizontally')
    for editor in editors:
        if not editor.isVisible():
            raise RuntimeError(f'{tag}: expected option editor is hidden')
        center = editor.mapTo(scroll.widget(), editor.rect().center())
        scroll.ensureVisible(center.x(), center.y(),
                             editor.width()//2+1, editor.height()//2+1)
        _settle(app)
        rect = QRect(editor.mapTo(viewport, editor.rect().topLeft()), editor.size())
        if (not viewport.rect().contains(rect) or
                editor.visibleRegion().boundingRect() != editor.rect()):
            raise RuntimeError(f'{tag}: option editor cannot be reached without clipping: '
                               f'{type(editor).__name__} {rect.getRect()} vs {viewport.rect().getRect()}')
    for button in dialog.footer.findChildren(QAbstractButton):
        point = button.mapTo(dialog, button.rect().topLeft())
        if not dialog.rect().contains(QRect(point, button.size())) or not button.visibleRegion():
            raise RuntimeError(f'{tag}: fixed footer action clipped')


def _capture_options(dialog, app, out, tag, report, height, *, expect_folded=False):
    from PySide6.QtCore import QRect, Qt
    from PySide6.QtTest import QTest
    from PySide6.QtWidgets import QAbstractButton
    from tools.ui_audit import _settle, _capture_checked

    dialog.show()
    _settle(app)
    _capture_checked(dialog, app, out, tag, report, dialog=True, screen_h=height)
    info = report['dialogs'][tag]
    if info['outside_screen']:
        raise RuntimeError(f'{tag}: option dialog outside screen')
    toggles = [button for button in dialog.findChildren(QAbstractButton)
               if button.text().strip() == 'خيارات متقدمة' and button.isCheckable()]
    if len(toggles) != int(expect_folded):
        raise RuntimeError(f'{tag}: unexpected number of advanced option toggles')
    folded = tuple(editor for editor in dialog.editors if editor.isVisible())
    if expect_folded:
        toggle = toggles[0]
        if toggle.isChecked() or not 0 < len(folded) < len(dialog.editors):
            raise RuntimeError(f'{tag}: expected collapsed advanced options')
        _check_option_editors(dialog, app, tag, folded)
        info['folded_editors_reachable'] = len(folded)
        dialog.scroll.ensureWidgetVisible(toggle, 0, 0)
        _settle(app)
        viewport = dialog.scroll.viewport()
        bounds = QRect(toggle.mapTo(viewport, toggle.rect().topLeft()), toggle.size())
        if (not toggle.isVisible() or not toggle.isEnabled() or
                not viewport.rect().contains(bounds) or toggle.visibleRegion().boundingRect() != toggle.rect()):
            raise RuntimeError(f'{tag}: advanced options toggle is unreachable')
        QTest.mouseClick(toggle, Qt.MouseButton.LeftButton)
        _settle(app)
        if not toggle.isChecked() or not all(editor.isVisible() for editor in dialog.editors):
            raise RuntimeError(f'{tag}: advanced options did not reveal all editors')
        dialog.scroll.verticalScrollBar().setValue(0)
        _settle(app)
        expanded_tag = tag+'_expanded'
        _capture_checked(dialog, app, out, expanded_tag, report, dialog=True, screen_h=height)
        if report['dialogs'][expanded_tag]['outside_screen']:
            raise RuntimeError(f'{expanded_tag}: option dialog outside screen')
    _check_option_editors(dialog, app, tag, dialog.editors)
    info['all_editors_reachable'] = True
    info['expanded_editors_reachable'] = len(dialog.editors)
    print(f'audit: {tag}: folded={len(folded)}, reachable={len(dialog.editors)}', flush=True)
    dialog.scroll.verticalScrollBar().setValue(dialog.scroll.verticalScrollBar().maximum())
    _settle(app)
    _capture_checked(dialog, app, out, tag+'_scroll_end', report, dialog=True, screen_h=height)
    if expect_folded:
        dialog.scroll.ensureWidgetVisible(toggle, 0, 0)
        _settle(app)
        QTest.mouseClick(toggle, Qt.MouseButton.LeftButton)
        _settle(app)
        if toggle.isChecked() or tuple(editor for editor in dialog.editors if editor.isVisible()) != folded:
            raise RuntimeError(f'{tag}: advanced options did not return to their folded state')
        _check_option_editors(dialog, app, tag, folded)
    dialog.hide()


def _measure_decision_text(root, tag, info):
    """Measure current native style contents, actual checked fonts and fixed header section widths."""
    from PySide6.QtCore import QRect, Qt
    from PySide6.QtGui import QFont, QFontMetrics
    from PySide6.QtWidgets import QStyle, QStyleOptionButton, QStyleOptionHeader

    buttons = []
    for button in (root.search_button, root.best_button, root.suggest_button,
                   root.details_button, root.financial_button, root.options_button, root.reload_button):
        if not button.isVisible():
            continue
        option = QStyleOptionButton()
        button.initStyleOption(option)
        contents = button.style().subElementRect(QStyle.SubElement.SE_PushButtonContents, option, button)
        if button.objectName() == 'choice':
            font = QFont(button.font())
            font.setWeight(QFont.Weight.DemiBold)
            required = QFontMetrics(font).horizontalAdvance(button.text()) + button.iconSize().width() + 4
            if contents.width() < required:
                raise RuntimeError(f'{tag}: choice text/icon content {contents.width()} < {required}: {button.text()}')
        buttons.append(dict(text=button.text(), checked=button.isChecked(),
            width=button.width(), hint=button.sizeHint().width(), contents=contents.width(),
            text_width=button.fontMetrics().horizontalAdvance(button.text()),
            icon_width=button.iconSize().width(), bold=button.font().bold()))
    header = root.table.fixed.horizontalHeader()
    sections = []
    for col in range(3):
        if header.isSectionHidden(col):
            continue
        title = root.matrix.headerData(col, Qt.Orientation.Horizontal)
        option = QStyleOptionHeader()
        option.initFrom(header)
        option.rect = QRect(0, 0, header.sectionSize(col), header.height())
        option.text = title
        label = header.style().subElementRect(QStyle.SubElement.SE_HeaderLabel, option, header)
        font = QFont(header.font())
        font.setWeight(QFont.Weight.DemiBold)
        required = max(QFontMetrics(font).horizontalAdvance(line) for line in title.splitlines())
        if label.width() < required:
            raise RuntimeError(f'{tag}: fixed header text {label.width()} < {required}: {title}')
        sections.append(dict(text=title, width=header.sectionSize(col),
            hint=header.sectionSizeHint(col), label_width=label.width(),
            text_width=required, bold=header.font().bold()))
    if root.advisory:
        header = root.table.view.horizontalHeader()
        for col in range(3,root.matrix.columnCount()):
            title = root.matrix.headerData(col,Qt.Orientation.Horizontal)
            icon = root.matrix.headerData(col,Qt.Orientation.Horizontal,Qt.ItemDataRole.DecorationRole)
            option = QStyleOptionHeader()
            option.initFrom(header)
            option.rect = QRect(0,0,header.sectionSize(col),header.height())
            option.text = title
            option.icon = icon
            label = header.style().subElementRect(QStyle.SubElement.SE_HeaderLabel,option,header)
            font = QFont(header.font())
            font.setWeight(QFont.Weight.DemiBold)
            text_width = max(QFontMetrics(font).horizontalAdvance(line) for line in title.splitlines())
            indicator_width, _ = root.matrix.header_check_size()
            if icon.isNull() or label.width() < text_width+indicator_width:
                raise RuntimeError(f'{tag}: supplier header checkbox/text is clipped: {title}')
            sections.append(dict(text=title,width=header.sectionSize(col),label_width=label.width(),
                                 text_width=text_width,indicator_width=indicator_width))
    info['decision_text_measurements'] = dict(buttons=buttons, headers=sections)
    print(f'RFQ_TEXT_DIAG {tag} '+json.dumps(info['decision_text_measurements'], ensure_ascii=False), flush=True)


def _capture_decision_option(owner, open_dialog, app, out, tag, report, height):
    from PySide6.QtCore import QTimer
    errors = []

    def capture_modal():
        dialog = app.activeModalWidget()
        try:
            if dialog is None:
                raise RuntimeError(f'{tag}: expected contextual dialog')
            from tools.ui_audit import _settle,_capture_checked
            _settle(app)
            _capture_checked(dialog,app,out,tag,report,dialog=True,screen_h=height)
            info = report['dialogs'][tag]
            if info['clipped_buttons'] or info['outside_screen']:
                raise RuntimeError(f'{tag}: dialog actions clipped or outside screen')
        except BaseException as error:
            errors.append(error)
        finally:
            if dialog is not None:
                dialog.reject()

    QTimer.singleShot(0,owner,capture_modal)
    open_dialog()
    if errors:
        raise errors[0]


def main():
    out = Path(sys.argv[1]).resolve()
    out.mkdir(parents=True,exist_ok=True)
    if '--child' in sys.argv:
        capture(out)
        return
    for width,height in SIZES:
        env = dict(os.environ,QT_QPA_PLATFORM=f'offscreen:configfile={_screen_config(width,height)}')
        subprocess.run([sys.executable,__file__,str(out),'--child'],env=env,check=True)


if __name__=='__main__':
    main()
