// Candidate plan only; does not write Google Sheets. Inputs come from a trusted store, not the browser.
// Reference: core/costing.py, core/inventory_nrv.py, infra/{sales,inventory,stock_asof,ledger}.py.
function morvParitySalePosting_(source, request) {
  const refuse=msg=>{throw Error(msg);};
  const ints=(n)=>Number.isSafeInteger(n);
  const exact=n=>{if(n < -9007199254740991n || n > 9007199254740991n)refuse('المبلغ خارج الدقة المضمونة');return Number(n);};
  const count=n=>{if(!ints(n)||n<1)refuse('الكمية عدد صحيح موجب');return n;};
  const half=(a,b)=>(2n*a+b)/(2n*b);
  const add=(a,b)=>exact(BigInt(a)+BigInt(b));
  const sum=list=>list.reduce(add,0);
  const slice=(c,q,t)=>exact(half(BigInt(c)*BigInt(t),BigInt(q)));
  const revenueAccount={tire:'4110',battery:'4120',service:'4130'}, cogsAccount={tire:'5110',battery:'5120'};
  const permitted=k=>Object.prototype.hasOwnProperty.call(source.permissions,k)&&source.permissions[k]===true;
  const ledgers=[],issues=[],audit=['journal.post'];
  const activeAccounts=new Set(source.postableAccounts);
  const day=request.day;
  if(!permitted('sales.post'))refuse('لا تملك صلاحية ترحيل فواتير البيع');
  const parsed=typeof day==='string'?new Date(day+'T00:00:00Z'):new Date(NaN);
  if(!Number.isFinite(parsed.getTime())||!/^[0-9]{4}-[0-9]{2}-[0-9]{2}$/.test(day)||parsed.toISOString().slice(0,10)!==day||day>source.today)refuse('تاريخ غير صالح أو في المستقبل');
  if(source.lockedThrough&&day<=source.lockedThrough)refuse('الفترة مقفلة');
  if(!Array.isArray(request.lines)||!request.lines.length)refuse('الفاتورة بلا أسطر');
  if(request.lines.some(x=>x.defective))refuse('المخزون المعيب لم يجتز اختبار النقل بعد');
  if(request.customerId!=null&&!source.customers.some(c=>c.id===request.customerId&&c.active))refuse('العميل غير موجود أو موقوف');
  const items=new Map(source.items.map(x=>[x.id,x]));
  for(const r of request.lines){const item=items.get(r.item_id);if(!item?.active||!Object.prototype.hasOwnProperty.call(revenueAccount,item.kind))refuse('الصنف غير موجود أو موقوف');}
  const totals=morvParitySaleTotals_(request.lines.map(({picks,pick_reason,...r})=>r),request.invoiceDiscount,source.tax,request.inclusive,source.items);
  if(request.payment?.method!=='cash')refuse('هذا المسار متاح للنقد فقط');
  const cash=request.payment.amount,received=request.payment.received;
  if(!ints(cash)||cash<1||!ints(received)||received<cash||cash!==totals.total)refuse('راجع المبلغ المستلم ومجموع الدفع');
  const discount=add(request.invoiceDiscount,totals.line_discount);
  if(discount&&!permitted('sales.discount'))refuse('لا تملك صلاحية منح خصم');
  if(discount&&source.discountLimit!=null&&BigInt(discount)*100n>BigInt(source.discountLimit)*BigInt(totals.subtotal))refuse('الخصم يتجاوز حدك المسموح');
  function journal(kind,lines){
    if(lines.length<2)refuse('القيد يحتاج سطرين على الأقل');
    let d=0,c=0;
    for(const [acc,debit,credit] of lines){
      if(!activeAccounts.has(acc))refuse('الحساب غير قابل للترحيل');
      if(!ints(debit)||!ints(credit)||debit<0||credit<0||debit>1000000000000||credit>1000000000000||((debit>0)===(credit>0)))refuse('سطر قيد غير صالح');
      d=add(d,debit);c=add(c,credit);
    }
    if(d!==c)refuse('القيد غير متوازن');
    ledgers.push({type:kind,lines});
  }
  const totalsByAccount=new Map();
  for(let i=0;i<request.lines.length;i++){
    const r=request.lines[i],item=items.get(r.item_id),rev=totals.lines[i].payable-totals.lines[i].tax_amount,acc=revenueAccount[item.kind];
    totalsByAccount.set(acc,add(totalsByAccount.get(acc)||0,rev));
  }
  const credits=[...totalsByAccount].sort(([a],[b])=>a<b?-1:a>b?1:0).filter(([,v])=>v>0).map(([acc,v])=>[acc,0,v]);
  if(totals.tax_total)credits.push(['2350',0,totals.tax_total]);
  journal('sale',[['1110',cash,0],...credits]);
  const physical=source.lots.map(x=>({...x})),layers=source.layers.map(x=>({...x})), history=source.history.map(x=>({...x}));
  const order=(a,b)=>(Number(a.mfg==null)-Number(b.mfg==null))||(a.mfg??0)-(b.mfg??0)||(a.received<b.received?-1:a.received>b.received?1:0)||a.id-b.id;
  const keyOf=xs=>JSON.stringify([...xs].sort((a,b)=>a[0]-b[0]));
  function select(rows,need){
    const taken=[];
    for(const r of rows){if(!need)break;const q=Math.min(need,r.qty);if(q>0){taken.push([r,q]);need-=q;}}
    if(need)refuse('الرصيد غير كافٍ: ينقص '+need);
    return taken;
  }
  for(let i=0;i<request.lines.length;i++){
    const r=request.lines[i],item=items.get(r.item_id), qty=count(r.qty),line=i+1;
    const manual=Array.isArray(r.picks)&&r.picks.length>0;
    const list=physical.filter(x=>x.item===item.id&&x.qty>0).sort(order);
    const requested=manual?r.picks.map(([id,q])=>{const lot=list.find(l=>l.id===id);if(!lot||count(q)>lot.qty)refuse('دفعة أو كمية غير صالحة');return [lot,q];}):null;
    if(requested&&(new Set(requested.map(([lot])=>lot.id)).size!==requested.length||sum(requested.map(([,q])=>q))!==qty))refuse('راجع مجموع الدفعات المختارة');
    // “allowedPrices” must be populated using the desktop price-list rules by a trusted adapter.
    if(!Array.isArray(item.allowedPrices))refuse('سياسة أسعار الصنف غير متوفرة');
    const allowed=requested?requested.reduce((acc,[lot])=>{
      if(!Array.isArray(lot.allowedPrices))refuse('سياسة أسعار الدفعة غير متوفرة');
      return acc===null?lot.allowedPrices:acc.filter(p=>lot.allowedPrices.includes(p));
    },null):item.allowedPrices;
    if(!allowed.includes(r.unit_price)&&!permitted('sales.price_override'))refuse('لا تملك صلاحية تعديل السعر');
    if(item.kind==='service'){if(manual)refuse('الخدمة ليست صنف مخزون');continue;}
    const proposed=select(list,qty),chosen=requested||proposed;
    const picks=chosen.map(([lot,q])=>[lot.id,q]);
    const override=keyOf(picks)!==keyOf(proposed.map(([lot,q])=>[lot.id,q]));
    if(override&&!permitted('stock.pick_lot'))refuse('لا تملك صلاحية اختيار دفعة غير الأقدم');
    if(override&&(typeof r.pick_reason!=='string'||r.pick_reason.trim().length<3))refuse('اختيار دفعة غير الأقدم يحتاج سببًا مسجلًا');
    const allocation=select(layers.filter(x=>x.item===item.id&&x.qty>0).sort((a,b)=>a.id-b.id),qty);
    const alloc=allocation.map(([layer,q])=>{
      if(!ints(layer.cost)||layer.cost<1||!ints(layer.wd)||layer.wd<0||layer.wd>layer.cost)refuse('طبقة تكلفة غير متسقة');
      const cost=slice(layer.cost,layer.qty,q),released=slice(layer.wd,layer.cost,cost);
      layer.qty-=q;layer.cost-=cost;layer.wd-=released;
      if((layer.qty===0)!==(layer.cost===0))refuse('رصيد طبقة غير متسق');
      return [layer.id,q,cost,released];
    });
    const cost=sum(alloc.map(x=>x[2])),released=sum(alloc.map(x=>x[3]));
    const net=cost-released,rev=totals.lines[i].payable-totals.lines[i].tax_amount;
    if(rev<net&&!permitted('sales.below_cost'))refuse('السعر أقل من التكلفة ولا تملك صلاحية ذلك');
    const stockLines=[];
    if(net)stockLines.push([cogsAccount[item.kind],net,0]);
    if(released)stockLines.push(['1490',released,0]);
    stockLines.push(['1410',0,cost]);
    journal('stock_issue',stockLines);
    for(const [lot,q] of chosen)lot.qty-=q;
    history.push({item:item.id,day,qty:-qty});
    const daily=new Map();for(const ev of history)if(ev.item===item.id)daily.set(ev.day,add(daily.get(ev.day)||0,ev.qty));
    let running=0;for(const [d,q] of [...daily].sort(([a],[b])=>a<b?-1:a>b?1:0)){
      running=add(running,q);if(d>=day&&running<0)refuse('الرصيد غير كافٍ بتاريخ '+d);
    }
    if(sum(physical.filter(x=>x.item===item.id).map(x=>x.qty))!==sum(layers.filter(x=>x.item===item.id).map(x=>x.qty)))refuse('اختلاف كمية الدفعات وطبقات التكلفة');
    issues.push({line,item:item.id,qty,cost,released,picks,alloc,override});audit.push('journal.post','stock.issue');
  }
  audit.push('sale.post');
  return {total:totals.total,tax:totals.tax_total,ledgers,issues,physical,layers,audit,history};
}
