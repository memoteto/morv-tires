"""Run the same vectors through the pinned desktop implementation."""
import json
import random
from morv.core import money, tax

vectors=[]
def add(name,*args):
    fn=money.allocate if name=='allocate' else getattr(tax,name)
    item={'op':name,'args':args}
    try: item['expect']=fn(*args)
    except money.MoneyError: item['reject']=True
    vectors.append(item)

for bases, amount in [([1,1,1],2),([3,3,2],101),([1,0,1],3),([1,2,3],0),([],0),
                       ([0,0],1),([4,5],-1),([10**12-10, 10**12+1],10**12-2),
                       ([-3,5,5],8),([-3,-5],21)]:
    add('allocate',bases,amount)
for a,r in [(10_000,1400),(50,100),(1,5000),(123456789012,1750),(-1,20),(20,-1)]:
    add('tax_on_exclusive',a,r);add('split_inclusive',a,r)
for t in ('standard','exempt','zero','none'):
    for r in (None,0,1421,-1):
        for general in (0,1400,-1): add('resolve_rate',t,r,general)
for args in [(10000,1000,False,1400,False),(10000,1000,False,1400,True),(5,6,True,1400,False),(-1,0,False,1400,True)]:
    add('purchase_line_split',*args)
rng=random.Random(244)
for _ in range(600):
    add('allocate',[rng.randrange(10**12) for i in range(rng.randrange(1,25))],rng.randrange(10**12))
    n=rng.randrange(10**12); r=rng.choice([0,350,500,1400,1700,10000,rng.randrange(50000)])
    add('tax_on_exclusive',n,r)
    add('split_inclusive',n,r)
    add('purchase_line_split',n,rng.randrange(n+1),rng.choice((True,False)),r,rng.choice((True,False)))
print(json.dumps(vectors,ensure_ascii=False))
