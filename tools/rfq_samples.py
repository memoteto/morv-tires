"""Capture real RFQ entry states on isolated fake databases using the shared UI audit checks."""
import json
import os
from pathlib import Path
import subprocess
import sys
import tempfile

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
from tools.ui_audit import SIZES, _screen_config


def capture(out):
    from datetime import date,timedelta
    from dataclasses import replace
    from PySide6.QtCore import QRect,QPoint,Qt
    from PySide6.QtWidgets import QApplication
    from morv.core.rfq import RequestLine,QuoteLine,QuoteTerms,Discount
    from morv.infra import users,rfq,rfq_awards,purchasing
    from morv.infra.db.connection import open_db
    from morv.infra.db.migrator import migrate
    from morv.ui.session import Session
    from morv.ui import theme,workers
    from morv.ui.rfq_dialogs import RequestDialog,QuoteDialog,TierDialog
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

            from morv.infra import whatsapp,whatsapp_consents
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
            for dark in (False,True):
                theme.apply(app,dark=dark)
                mode = 'dark' if dark else 'light'
                for name,make in [('request_empty',lambda:RequestDialog(session)),
                                  ('quote_empty',lambda:QuoteDialog(session,request.request_id)),
                                  ('incoming_empty',lambda:QuoteDialog(session)),
                                  ('incoming_filled',lambda:QuoteDialog(session,None,incoming.revision_id)),
                                  ('incoming_search',lambda:QuoteDialog(session)),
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
                                  ('prices',lambda:PriceHistoryDialog(session)),
                                  ('whatsapp',whatsapp_view),
                                  ('documents',lambda:SupplierDocumentsDialog(True)),
                                  ('workbench',lambda:RfqPage(session,requests=True)),
                                  ('workbench_award',workbench_award)]:
                    selected = os.environ.get('MORV_RFQ_SAMPLE_FILTER')
                    if selected and selected not in name:
                        continue
                    root = make()
                    try:
                        if name.startswith('workbench') or name in ('incoming_list','incoming_selected'):
                            root.resize(width-40,height-60)
                        root.show()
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
                            root.search_toggle.setChecked(True)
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
                            if root.approve_button.isEnabled():
                                raise RuntimeError(f'{name}: unverified workspace approval enabled')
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
                                (root.details_toggle if name.startswith('request') else root.advanced_toggle).setChecked(True)
                                _settle(app)
                                editor = root.minimum_year if name.startswith('request') else root.term_editors['freight_amount'][0]
                                viewport = root.form_scroll.viewport()
                                top = editor.mapTo(root.form_scroll.widget(),QPoint()).y()
                                root.form_scroll.verticalScrollBar().setValue(
                                    top-max(0,(viewport.height()-editor.height())//2))
                                _settle(app)
                                position = editor.mapTo(viewport,QPoint())
                                if not viewport.rect().contains(QRect(position,editor.size())):
                                    raise RuntimeError(f'{name}: expanded editor is not fully visible')
                            tag=f'rfq_{name}_{state}_{width}x{height}_{mode}'
                            _capture_checked(root,app,out,tag,report,dialog=not (name.startswith('workbench') or name in ('incoming_list','incoming_selected')),screen_h=height)
                            info = report['pages' if name.startswith('workbench') or name in ('incoming_list','incoming_selected') else 'dialogs'][tag]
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
                            if not name.startswith(('workbench','workspace')) and name not in ('receive','prices','whatsapp','documents','incoming_list','incoming_selected','incoming_availability') and not name.startswith('compare'):
                                point=root.add_button.mapTo(root,root.add_button.rect().topLeft())
                                if not root.rect().contains(QRect(point,root.add_button.size())):
                                    raise RuntimeError(f'{tag}: line action outside frame')
                    finally:
                        if isinstance(root,RfqWorkspace) and root.editing:
                            root.editing.clear()
                        dispose(root,app)
                        if name in ('compare_award','receive','workbench_award'):
                            rfq_awards.cancel_award(con,user,award_id=rfq_awards.get_awards(
                                con,user,request.request_id)[-1]['id'],request_key=f'rfq-visual-cancel-{name}-{mode}',
                                reason='visual sample')
    (out/f'report_{width}x{height}.json').write_text(json.dumps(report,ensure_ascii=False,indent=2),encoding='utf-8')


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
