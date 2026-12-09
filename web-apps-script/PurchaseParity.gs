// Immediate, full cash payment only. Equivalent accounting to buying then settling in one transaction.
function morvParityPurchase_(state,d,day){
 const fail=m=>{throw Error(m);},safe=Number.isSafeInteger,M=morvParityMoney_();
 const val=(n,min=0)=>{if(!safe(n)||n<min)fail('راجع القيم الصحيحة بالقروش والكميات.');return n;};
 const num=n=>{if(n>BigInt('9007199254740991')||n<BigInt('-9007199254740991'))fail('تجاوز الدقة المضمونة');return Number(n);};
 const sum=xs=>num(xs.reduce((a,x)=>a+BigInt(x),BigInt(0)));
 const cash=val(state.cash??0);
 if(!state.permissions['purchases.post']||!state.permissions['treasury.manage'])fail('لا تملك صلاحية الشراء والسداد.');
 if(state.lockedThrough&&day<=state.lockedThrough)fail('الفترة مقفلة.');
 if(!/^20\d{2}-\d{2}-\d{2}$/.test(day)||new Date(day+'T00:00:00Z').toISOString().slice(0,10)!==day||day>state.today)fail('تاريخ غير صالح.');
 if(!state.suppliers?.some(s=>s.id===d.supplierId&&s.active))fail('المورد غير موجود أو موقوف.');
 if(typeof d.supplierNo!=='string'||!d.supplierNo.trim())fail('رقم فاتورة المورد مطلوب.');
 if((state.purchaseRefs||[]).some(x=>x[0]===d.supplierId&&x[1].toLowerCase()===d.supplierNo.toLowerCase()))fail('فاتورة بنفس رقم فاتورة المورد مرحّلة من قبل.');
 if(!Array.isArray(d.lines)||!d.lines.length||!['qty','value','manual'].includes(d.freightBasis))fail('راجع البنود وأساس الشحن.');
 if(typeof d.inclusive!=='boolean'||typeof d.freightTaxable!=='boolean')fail('خيارات الضريبة غير صالحة.');
 const freight=val(d.freight),disc=val(d.invoiceDiscount),taxEnabled=state.tax.enabled===true;
 const items=new Map(state.items.map(x=>[x.id,x]));
 const normalized=d.lines.map(l=>{
  const item=items.get(l.item_id);
  if(!item?.active||!['tire','battery'].includes(item.kind))fail('الصنف غير موجود أو الخدمة لا تُشترى ولا تُخزّن.');
  const dot=l.dot?String(l.dot).trim().replace(/ /g,'').replace(/[٠-٩۰-۹]/g,a=>String('٠١٢٣٤٥٦٧٨٩۰۱۲۳۴۵۶۷۸۹'.indexOf(a)%10)):'';
  let mfg=null;
  if(dot){
   const wk=Number(dot.slice(0,2)),yr=2000+Number(dot.slice(2));
   if(!/^[0-9]{4}$/.test(dot)||wk<1||wk>53)fail('رمز DOT غير صالح.');
   const dt=new Date(Date.UTC(yr,0,1));dt.setUTCDate(1+(7-dt.getUTCDay())%7+7*(wk-1));
   if(dt.getUTCFullYear()!==yr||dt.toISOString().slice(0,10)>state.today)fail('أسبوع DOT غير موجود أو تاريخ التصنيع في المستقبل.');
   mfg=(yr-2000)*100+wk;
  }else if(item.kind==='tire')fail('رمز DOT إلزامي للإطارات.');
  const qty=val(l.qty,1),unitCost=val(l.unit_cost,1),lineDiscount=val(l.line_discount);
  const gross=num(BigInt(qty)*BigInt(unitCost));
  if(lineDiscount>gross)fail('خصم السطر أكبر من قيمة السطر.');
  if(d.freightBasis==='manual')val(l.freight_share);else if(l.freight_share!=null)fail('نصيب الشحن اليدوي لا يستخدم إلا مع التوزيع اليدوي.');
  if(taxEnabled){val(l.input_tax_rate);if(typeof l.input_tax_deductible!=='boolean')fail('حدد قابلية الضريبة للخصم.');}
  else if(l.input_tax_rate!=null||l.input_tax_deductible!=null)fail('الضريبة غير مفعلة.');
  return {...l,dot,mfg,gross};
 });
 const bases=normalized.map(l=>l.gross-l.line_discount);
 if(disc>sum(bases))fail('خصم الفاتورة أكبر من صافي الأصناف.');
 const discounts=M.allocate(bases,disc),nets=bases.map((x,i)=>x-discounts[i]);
 const freights=d.freightBasis==='manual'?normalized.map(l=>l.freight_share):M.allocate(d.freightBasis==='qty'?normalized.map(l=>l.qty):nets,freight);
 if(sum(freights)!==freight)fail('مجموع الشحن اليدوي لا يساوي المبلغ.');
 const newLots=[],newLayers=[],details=[],history=state.history.slice();
 const startLot=state.lots.reduce((n,l)=>Math.max(n,l.id),0),startLayer=state.layers.reduce((n,l)=>Math.max(n,l.id),0);
 for(const [i,l] of normalized.entries()){
  const net=sum([nets[i],freights[i]]);if(net<l.qty)fail('التكلفة الصافية لا تكفي قرشًا لكل قطعة.');
  const [taxBase,tax,rawCost]=M.purchase_line_split(net,freights[i],d.freightTaxable,taxEnabled?l.input_tax_rate:0,d.inclusive);
  const deductible=l.input_tax_deductible?tax:0,cost=sum([rawCost,tax,-deductible]);
  if(cost<l.qty)fail('التكلفة بعد الضريبة أقل من الحد المسموح.');
  const id=startLot+i+1,layer=startLayer+i+1;
  newLots.push({id,item:l.item_id,mfg:l.mfg,received:day,qty:l.qty,dot:l.dot,allowedPrices:items.get(l.item_id).allowedPrices});
  newLayers.push({id:layer,item:l.item_id,qty:l.qty,cost,wd:0});
  details.push({line:i+1,item:l.item_id,lot:id,layer,qty:l.qty,cost,tax,deductible,taxBase,invoiceShare:discounts[i],freightShare:freights[i]});
  history.push({item:l.item_id,day,qty:l.qty});
 }
 const tax=sum(details.map(x=>x.tax)),deductible=sum(details.map(x=>x.deductible)),cost=sum(details.map(x=>x.cost)),total=sum([cost,deductible]);
 if(cash<total)fail('رصيد الصندوق لا يكفي لسداد فاتورة الشراء.');
 const journals=[{type:'purchase_invoice',lines:[['1410',cost,0],...(deductible?[['1520',deductible,0]]:[]),['2110',0,total]]},
                 {type:'treasury_movement',lines:[['2110',total,0],['1110',0,total]]}];
 for(const e of journals)for(const [a,dr,cr] of e.lines)if(!state.postableAccounts.includes(a)||Math.max(dr,cr)>1000000000000)fail('حساب غير قابل للترحيل أو مبلغ خارج الحد.');
 return {total,tax,deductible,details,newLots,newLayers,ledgers:journals,issues:[],
         physical:[...state.lots,...newLots],layers:[...state.layers,...newLayers],history,audit:['journal.post','purchase.post','journal.post','treasury.movement']};
}
