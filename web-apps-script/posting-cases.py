"""Generate normalized fixtures by executing actual Desktop postings and reading SQLite."""
import json
import os
import sqlite3
import tempfile
from pathlib import Path
from morv.core.sales_rules import Payment
from morv.infra import inventory, ledger, lot_prices, purchasing, sales, users
from morv.infra.db.bootstrap import open_main_db
from morv.infra.period_lock import lock_period

PERMS=('sales.post','sales.discount','sales.price_override','sales.below_cost','stock.pick_lot')
DAY='2026-11-10'

def snapshot(con, actor):
    def fields(table,statement):
        return [dict(zip(table,row)) for row in con.execute(statement)]
    items=fields(('id','kind','active','treatment','rate'),'SELECT id,kind,active,tax_treatment,tax_rate FROM items ORDER BY id')
    for i in items:
        i['allowedPrices']=sorted(lot_prices.allowed_prices(con,i['id'],()) or ())
    lots=fields(('id','item','mfg','received','qty'),'SELECT id,item_id,mfg_key,received_date,qty_on_hand FROM stock_lots ORDER BY id')
    for l in lots:
        l['allowedPrices']=sorted(lot_prices.allowed_prices(con,l['item'],[l['id']]) or ())
    return {'items':items,'lots':lots,
            'layers':fields(('id','item','qty','cost','wd'),'SELECT id,item_id,qty_remaining,cost_remaining,writedown_remaining FROM cost_layers ORDER BY id'),
            'history':fields(('item','day','qty'),'SELECT item_id,received_date,qty_received FROM cost_layers ORDER BY id'),
            'postableAccounts':[str(r[0]) for r in con.execute('SELECT code FROM accounts WHERE postable=1 AND active=1')],
            'permissions':{k:users.has_permission(con,actor,k) for k in PERMS},
            'discountLimit':users.permission_limit(con,actor,'sales.discount'),
            'lockedThrough':ledger.locked_through(con),'customers':[],
            'tax':{'enabled':True,'rate':1400},'today':'2026-12-09'}

with tempfile.TemporaryDirectory(prefix='morv-posting-parity-') as tmp:
    os.environ['MORV_DATA_DIR']=tmp
    base=open_main_db(Path(tmp)/'reference.sqlite')
    admin=users.create_user(base,None,'admin','المدير','Admin12345','manager')
    cashier=users.create_user(base,admin,'cash1','كاشير','Cash12345','cashier')
    sup=base.execute("INSERT INTO suppliers(name,name_norm,mobile) VALUES('مورد الاختبار','مورد الاختبار','01000000001') RETURNING id").fetchone()[0]
    ids=[]
    for kind,code in (('tire','TR1'),('battery','BT1'),('service','SV1')):
        ids.append(base.execute('INSERT INTO items(kind,code,name,name_norm,price_retail,price_wholesale,price_super) VALUES(?,?,?,?,?,?,?) RETURNING id',(kind,code,code,code.lower(),50000,48000,47000)).fetchone()[0])
    for n,(item,qty,cost,dot,freight) in enumerate(((ids[0],3,10000,'2525',2),(ids[0],2,13000,'1025',0),(ids[1],3,20000,None,1))):
        purchasing.post_invoice(base,admin,request_key='fixture-buy-'+str(n),supplier_id=sup,supplier_invoice_no='P-'+str(n),
             invoice_date='2026-11-01',received_date='2026-11-01',lines=[purchasing.PurchaseLine(item,qty,cost,dot)],freight_amount=freight)
    base.execute("INSERT INTO settings(key,value) VALUES ('tax.enabled','1') ON CONFLICT(key) DO UPDATE SET value='1'")
    base.execute("INSERT INTO settings(key,value) VALUES ('tax.rate','1400') ON CONFLICT(key) DO UPDATE SET value='1400'")
    line=lambda item,q=1,p=50000,d=0: {'item_id':item,'qty':q,'unit_price':p,'line_discount':d}
    t,b,s=ids
    tests=[
      ('DOT older than FIFO layer',[line(t)],0,False,DAY,admin),
      ('partial cost + mixed accounts',[line(t,4,d=19),line(b,2),line(s,1)],29,False,DAY,admin),
      ('same item twice',[line(t,2),line(t,2)],4,True,DAY,admin),
      ('DO NOT issue service stock',[line(s,2)],0,False,DAY,admin),
      ('insufficient stock on second line',[line(s),line(t,6)],0,False,DAY,admin),
      ('backdating stock before receipt',[line(t)],0,True,'2026-10-31',admin),
      ('period locked',[line(s)],0,False,DAY,admin),
      ('invalid discount',[line(s)],99000,False,DAY,admin),
      ('unauthorized price override',[line(s,p=50001)],0,False,DAY,cashier),
      ('cash insufficient',[line(s)],0,False,DAY,admin),
      ('intentional lot override',[line(t)|{'picks':[[1,1]],'pick_reason':'اختيار العميل'}],0,False,DAY,admin),
      ('lot override without explanation',[line(t)|{'picks':[[1,1]]}],0,False,DAY,admin),
      ('below cost with manager permission',[line(t,p=100)],0,False,DAY,admin),
      ('release recorded writedown',[line(t,2)],0,False,DAY,admin),
    ]
    out=[]
    for idx,(label,lines,discount,inclusive,day,actor) in enumerate(tests):
        con=open_main_db(Path(tmp)/(str(idx)+'.sqlite'))
        base.backup(con)
        if label=='period locked':
            lock_period(con,admin,request_key='fixture-lock',through_date=DAY,memo='إقفال اختباري')
        if label=='release recorded writedown':
            # Seed already-posted allowance for this allocation comparison only.
            con.execute('UPDATE cost_layers SET writedown_remaining=701 WHERE id=1')
        source=snapshot(con,actor)
        shape=[sales.SaleLineIn(**(r|({'picks':dict(r['picks'])} if r.get('picks') else {}))) for r in lines]
        try:
            quote=sales.compute_sale_totals(con,shape,discount,prices_tax_inclusive=inclusive)
            amount=quote.total
        except sales.SaleError: amount=1
        paid=amount-1 if label=='cash insufficient' else amount
        request={'lines':lines,'invoiceDiscount':discount,'inclusive':inclusive,'day':day,'payment':{'method':'cash','amount':amount,'received':paid}}
        case={'label':label,'state':source,'request':request}
        start=con.execute('SELECT max(id) FROM journal_entries').fetchone()[0]
        start_audit=con.execute('SELECT max(id) FROM audit_log').fetchone()[0]
        try:
            doc=sales.post_sale(con,actor,request_key='sale-parity-'+str(idx),customer_id=None,lines=shape,
                                payments=[Payment('cash',amount,received=paid)],sale_date=day,invoice_discount=discount,
                                prices_tax_inclusive=inclusive)
            entries=[[typ,[list(ln) for ln in con.execute('SELECT account_code,debit,credit FROM journal_lines WHERE entry_id=? ORDER BY line_no',(entry,))]]
                     for typ,entry in con.execute('SELECT source_type,id FROM journal_entries WHERE id>? ORDER BY id',(start,))]
            issues=[]
            for iid,item,q,c,n in con.execute('SELECT s.id,s.item_id,s.qty,s.cost_total,l.line_no FROM stock_issues s JOIN sale_lines l ON l.id=s.source_line_id WHERE s.source_type=\'sale\' AND s.source_id=? ORDER BY s.id',(doc.id,)):
                picks=[[lot,-qty] for lot,qty in con.execute('SELECT lot_id,qty FROM stock_movements WHERE issue_id=? ORDER BY id',(iid,))]
                alloc=[list(r) for r in con.execute('SELECT layer_id,qty,cost,writedown_released FROM cost_allocations WHERE issue_id=? ORDER BY id',(iid,))]
                issues.append({'line':n,'item':item,'qty':q,'cost':c,'released':sum(r[3] for r in alloc),
                                'picks':picks,'alloc':alloc,'override':bool(con.execute('SELECT max(picked_non_oldest) FROM stock_movements WHERE issue_id=?',(iid,)).fetchone()[0])})
            current=snapshot(con,actor)
            case['result']={'total':doc.total,'tax':quote.tax_total,'ledgers':[{'type':typ,'lines':ll} for typ,ll in entries],'issues':issues,
                            'physical':current['lots'],'layers':current['layers'],
                            'audit':[r[0] for r in con.execute('SELECT action FROM audit_log WHERE id>? ORDER BY id',(start_audit,))]}
            if label=='DOT older than FIFO layer': assert issues[0]['picks'][0][0]!=issues[0]['alloc'][0][0]
            if os.getenv('MORV_RETURN_FIXTURES') and label!='release recorded writedown':
                from morv.infra import sale_returns
                return_inputs=[sale_returns.ReturnLineIn(lid,qty) for lid,qty in con.execute(
                    'SELECT id,qty FROM sale_lines WHERE sale_id=? ORDER BY line_no',(doc.id,))]
                j=con.execute('SELECT max(id) FROM journal_entries').fetchone()[0]
                a=con.execute('SELECT max(id) FROM audit_log').fetchone()[0]
                note='تجربة مرتجع كاملة'
                returned=sale_returns.post_return(con,actor,request_key='return-parity-'+str(idx),sale_id=doc.id,
                        lines=return_inputs,reason=note,return_date=day,refund_method='cash')
                state_after=snapshot(con,actor)
                case['return']={'total':returned.total,
                    'tax':con.execute('SELECT tax_total FROM sale_returns WHERE id=?',(returned.id,)).fetchone()[0],
                    'ledgers':[{'type':typ,'lines':[list(r) for r in con.execute(
                        'SELECT account_code,debit,credit FROM journal_lines WHERE entry_id=? ORDER BY line_no',(eid,))]}
                        for typ,eid in con.execute('SELECT source_type,id FROM journal_entries WHERE id>? ORDER BY id',(j,))],
                    'physical':state_after['lots'], 'layers':state_after['layers'],
                    'audit':[r[0] for r in con.execute('SELECT action FROM audit_log WHERE id>? ORDER BY id',(a,))]}

        except sales.SaleError as exc:
            assert con.execute('SELECT max(id) FROM journal_entries').fetchone()[0]==start
            case['reject']=str(exc)
        out.append(case)
        con.close()
    print(json.dumps(out,ensure_ascii=False))
