"""Run cash purchases through the original SQLite engine rather than copying expected numbers."""
import json, os, tempfile
from datetime import date
from pathlib import Path
from morv.infra import users, purchasing, treasury, ledger
from morv.infra.db.bootstrap import open_main_db
from morv.infra.purchase_payment import post_invoice_with_payment

with tempfile.TemporaryDirectory() as path:
    os.environ['MORV_DATA_DIR']=path
    con=open_main_db(Path(path)/'purchase.sqlite')
    admin=users.create_user(con,None,'admin','مدير الاختبار','TestPwd12345','manager')
    supplier=con.execute("INSERT INTO suppliers(name,name_norm,mobile) VALUES('مورد وهمي','مورد وهمي','01100000001') RETURNING id").fetchone()[0]
    ids=[]
    for kind,code in [('tire','TR1'),('battery','BT1'),('service','SV1')]:
        ids.append(con.execute('INSERT INTO items(kind,code,name,name_norm,price_retail,price_wholesale,price_super) VALUES(?,?,?,?,?,?,?) RETURNING id',
                  (kind,code,code,code.lower(),50000,48000,47000)).fetchone()[0])
    partner=treasury.add_partner(con,admin,'ممول وهمي')
    funded=1000000
    treasury.post_movement(con,admin,request_key='fixture-capital-0',kind='partner_capital',amount=funded,memo='تمويل اختباري',money_account='1110',partner_id=partner.id)
    today=date.today().isoformat()
    con.execute("INSERT INTO settings(key,value) VALUES ('tax.enabled','1') ON CONFLICT(key) DO UPDATE SET value='1'")
    con.execute("INSERT INTO settings(key,value) VALUES ('tax.rate','1400') ON CONFLICT(key) DO UPDATE SET value='1400'")
    clean=lambda item,q,c,dot='',disc=0,rate=1400,deduct=True,share=None:dict(item_id=item,qty=q,unit_cost=c,dot=dot,line_discount=disc,input_tax_rate=rate,input_tax_deductible=deduct,freight_share=share)
    tire,bat,serv=ids
    configs=[
        ('mixed', [clean(tire,2,42000,'٢٣٢٤',100),clean(bat,1,50001,deduct=False)],777,'qty',357,False,True),
        ('inclusive', [clean(tire,3,12100,'0125'),clean(bat,2,8300,rate=700)],899,'value',527,True,False),
        ('manual', [clean(bat,2,5001,share=2),clean(tire,1,4000,'2324',share=1)],3,'manual',0,False,True),
        ('bad manual', [clean(bat,2,5000,share=2)],6,'manual',0,False,False),
        ('DOT required',[clean(tire,2,5000)],0,'qty',0,False,False),
        ('service',[clean(serv,2,5000)],0,'qty',0,False,False),
        ('insufficient cash',[clean(bat,30,200000)],0,'qty',0,False,False),
        ('duplicate supplier bill',[clean(bat,1,40000)],0,'qty',0,False,False),
    ]
    refs=[];out=[]
    for k,(label,lines,freight,basis,disc,inc,ft) in enumerate(configs):
        def snap():
            lots=[dict(id=a,item=b,mfg=m,received=d,qty=q,dot=dot or '',allowedPrices=[47000,48000,50000]) for a,b,m,d,q,dot in con.execute('SELECT id,item_id,mfg_key,received_date,qty_on_hand,dot FROM stock_lots ORDER BY id')]
            layers=[dict(id=a,item=b,qty=q,cost=c,wd=w) for a,b,q,c,w in con.execute('SELECT id,item_id,qty_remaining,cost_remaining,writedown_remaining FROM cost_layers ORDER BY id')]
            return {'items':[{'id':a,'kind':b,'active':bool(c),'allowedPrices':[47000,48000,50000]} for a,b,c in con.execute('SELECT id,kind,active FROM items')],
                    'lots':lots,'layers':layers,'history':[dict(item=l['item'],day=l['received'],qty=l['qty']) for l in lots],
                    'cash':ledger.account_balance(con,'1110'),'today':today,'lockedThrough':None,'suppliers':[{'id':supplier,'active':True}],
                    'permissions':{x:users.has_permission(con,admin,x) for x in ('purchases.post','treasury.manage')},
                    'tax':{'enabled':True},'postableAccounts':[x[0] for x in con.execute('SELECT code FROM accounts WHERE active=1 AND postable=1')],
                    'purchaseRefs':[x[:] for x in refs]}
        code='LAB-'+str(0 if label=='duplicate supplier bill' else k)
        request={'lines':lines,'freight':freight,'freightBasis':basis,'invoiceDiscount':disc,'inclusive':inc,'freightTaxable':ft,'supplierId':supplier,'supplierNo':code}
        state=snap()
        before=con.execute('SELECT max(id) FROM journal_entries').fetchone()[0]
        aud=con.execute('SELECT max(id) FROM audit_log').fetchone()[0]
        row={'label':label,'day':today,'state':state,'request':request}
        inp=[purchasing.PurchaseLine(**x) for x in lines]
        req=purchasing.PurchaseRequest('lab-request-'+str(k),supplier,code,today,inp,received_date=today,freight_amount=freight,
                                    freight_basis=basis,invoice_discount=disc,prices_tax_inclusive=inc,freight_taxable=ft)
        try:
            alloc=purchasing.compute_allocations(purchasing._shape_lines(inp,basis),freight,basis,disc)
            tax=purchasing.compute_line_taxes(inp,alloc,tax_enabled=True,prices_tax_inclusive=inc,freight_taxable=ft)
            total=sum(x.cost_amount+x.deductible_amount for x in tax)
            result=post_invoice_with_payment(con,admin,req,paid=total,money_account='1110',confirmed=True)
            entries=[]
            for key,t in con.execute('SELECT id,source_type FROM journal_entries WHERE id>? ORDER BY id',(before,)):
                entries.append({'type':t,'lines':[list(x) for x in con.execute('SELECT account_code,debit,credit FROM journal_lines WHERE entry_id=? ORDER BY line_no',(key,))]})
            after=snap()
            row['result']={'total':result.invoice.total,'tax':sum(x.tax_amount for x in tax),'deductible':sum(x.deductible_amount for x in tax),
                           'physical':after['lots'],'layers':after['layers'],'ledgers':entries,
                           'audit':[x[0] for x in con.execute('SELECT action FROM audit_log WHERE id>? ORDER BY id',(aud,))],
                           'cash':after['cash']}
            refs.append([supplier,code])
        except purchasing.PurchaseError as exc:
            assert state==snap()
            assert before==con.execute('SELECT max(id) FROM journal_entries').fetchone()[0]
            row['reject']=str(exc)
        out.append(row)
    print(json.dumps(out,ensure_ascii=False))
