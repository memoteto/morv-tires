import dataclasses
import json
import random
import sqlite3
from morv.infra import sales

db=sqlite3.connect(':memory:')
db.executescript('CREATE TABLE settings(key TEXT,value TEXT);CREATE TABLE items(id INTEGER,tax_treatment TEXT,tax_rate INTEGER);')
items=[{'id':1,'treatment':'standard','rate':None},{'id':2,'treatment':'standard','rate':700},{'id':3,'treatment':'exempt','rate':None},{'id':4,'treatment':'zero','rate':1200}]
db.executemany('INSERT INTO items VALUES(:id,:treatment,:rate)',items)
rng=random.Random(428)
out=[]
def compare(lines,discount,enabled,inclusive,rate=1400):
    db.execute('DELETE FROM settings')
    db.executemany('INSERT INTO settings VALUES(?,?)',[('tax.enabled',str(int(enabled))),('tax.rate',str(rate))])
    case={'args':[lines,discount,{'enabled':enabled,'rate':rate},inclusive,items]}
    try:
        r=sales.compute_sale_totals(db,[sales.SaleLineIn(**x) for x in lines],discount,prices_tax_inclusive=inclusive)
        case['result']=dataclasses.asdict(r)|{'total':r.total,'tax_total':r.tax_total}
    except sales.SaleError: case['reject']=True
    out.append(case)
base=[dict(item_id=1,qty=1,unit_price=10000,line_discount=0)]
compare(base,0,True,False);compare(base,0,True,True);compare(base,0,False,None);compare(base,0,True,None)
compare(base,10001,True,False);compare(base,-1,True,False);compare(base,0,True,False,-1);compare([],0,False,None)
compare([base[0]|{'qty':0}],0,True,True);compare([base[0]|{'item_id':99}],0,True,True)
for _ in range(320):
    lines=[]
    for j in range(rng.randrange(1,10)):
        i,q,p=rng.randrange(1,5),rng.randrange(1,40),rng.randrange(1,999999)
        lines.append(dict(item_id=i,qty=q,unit_price=p,line_discount=rng.randrange(q*p+1)))
    compare(lines,rng.randrange(sum(l['qty']*l['unit_price']-l['line_discount'] for l in lines)+1),
            rng.choice((True,False)),rng.choice((True,False,None)))
print(json.dumps(out))
