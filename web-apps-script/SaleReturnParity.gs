// Cash, all original lines, sound items only. Reject NRV releases until valuations are ported.
function morvParityCashReturn_(state,input,day,cash,sale){
 const fail=m=>{throw Error(m);};
 if(state.permissions['sales.return']!==true)fail('لا تملك صلاحية ترحيل مرتجعات البيع');
 if(!sale)fail('فاتورة البيع النقدي غير موجودة');
 if(sale.returned)fail('تم رد الفاتورة بالكامل من قبل');
 if(day<sale.day||day>state.today)fail('تاريخ المرتجع غير صالح');
 if(state.lockedThrough&&day<=state.lockedThrough)fail('الفترة مقفلة');
 const {plan}=sale,total=plan.total,tax=plan.tax;
 if(total>cash)fail('رصيد الخزنة لا يكفي لرد الفاتورة');
 if(plan.issues.some(i=>i.released!==0))fail('رد بضاعة سبق تخفيض قيمتها غير متاح في هذه النسخة');
 const physical=state.lots.map(x=>({...x})),layers=state.layers.map(x=>({...x})),history=state.history.slice();
 const returns=[],cogs=new Map();let stock=0;
 for(const i of plan.issues){
  const item=state.items.find(x=>x.id===i.item);
  const account={tire:'5110',battery:'5120'}[item?.kind];
  if(!account)fail('نوع المخزون غير مدعوم');
  for(const [id,q] of i.picks){
   const lot=physical.find(x=>x.id===id&&x.item===i.item);
   if(!lot)fail('دفعة البيع الأصلية غير موجودة');
   lot.qty+=q;
  }
  for(const [id,q,c] of i.alloc){
   const layer=layers.find(x=>x.id===id&&x.item===i.item);
   if(!layer)fail('طبقة التكلفة الأصلية غير موجودة');
   layer.qty+=q;layer.cost+=c;
  }
  history.push({item:i.item,day,qty:i.qty});
  returns.push(i);stock+=i.cost;cogs.set(account,(cogs.get(account)||0)+i.cost);
 }
 const lines=[];
 if(total-tax)lines.push(['4190',total-tax,0]);
 if(tax)lines.push(['2350',tax,0]);
 lines.push(['1110',0,total]);
 if(stock)lines.push(['1410',stock,0]);
 for(const [acc,n] of [...cogs].sort())if(n)lines.push([acc,0,n]);
 const allowed=new Set(state.postableAccounts);
 if(lines.some(([acc,d,c])=>!allowed.has(acc)||[d,c].some(n=>!Number.isSafeInteger(n)||n<0||n>1000000000000)||(d===0)===(c===0))||
    lines.reduce((n,[,d,c])=>n+BigInt(d)-BigInt(c),BigInt(0))!==BigInt(0))fail('قيد المرتجع غير صالح');
 return {total,tax,physical,layers,history,returns,issues:[],ledgers:[{type:'sale_return',lines}],audit:['journal.post','sale.return']};
}
