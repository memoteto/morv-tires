// Private POS demonstration; never reads the earlier live demo or the lab workbook.
const POS_BOOK='MORV_PARITY_POS_BOOK_V1', POS_PENDING='MORV_PARITY_POS_PENDING_V1';
const POS_NAMES={1:'إطار تجريبي',2:'بطارية تجريبية',3:'خدمة تركيب تجريبية'};
const POS_HEAD={...LAB_HEAD,Documents:['Key','Digest','Amount','VAT','Number','RequestJSON']};

function posSeed_(){return JSON.parse(JSON.stringify(LAB_FIXTURE.state));}
function posHash_(v){return Utilities.base64EncodeWebSafe(Utilities.computeDigest(Utilities.DigestAlgorithm.SHA_256,JSON.stringify(v)));}
function posDoc_(x){
 if(x?.kind==='sale_return'){
  const reason=typeof x.reason==='string'?x.reason.trim():'';
  if(typeof x.original!=='string'||!/^SI-\d{6}$/.test(x.original)||[...reason].length<3||reason.length>200)throw Error('اختر فاتورة واكتب سبب المرتجع (3 أحرف على الأقل).');
  return {kind:'sale_return',original:x.original,reason};
 }
 if(x?.kind==='purchase'){
  const nn=(v,min,max)=>{if(!Number.isSafeInteger(v)||v<min||v>max)throw Error('راجع الكمية والمبلغ.');return v;};
  if(typeof x.supplierNo!=='string'||!/^[A-Za-z0-9][A-Za-z0-9 /._-]{0,39}$/.test(x.supplierNo.trim())||x.supplierId!==1||
     typeof x.inclusive!=='boolean'||typeof x.freightTaxable!=='boolean'||!['qty','value','manual'].includes(x.freightBasis)||
     !Array.isArray(x.lines)||x.lines.length<1||x.lines.length>12)throw Error('راجع رقم فاتورة المورد وبنود الشراء.');
  return {kind:'purchase',supplierId:1,supplierNo:x.supplierNo.trim(),inclusive:x.inclusive,
    invoiceDiscount:nn(x.invoiceDiscount,0,100000000),freight:nn(x.freight,0,100000000),
    freightBasis:x.freightBasis,freightTaxable:x.freightTaxable,
    lines:x.lines.map(r=>{
      if(typeof r.dot!=='string'||r.dot.length>10||typeof r.input_tax_deductible!=='boolean')throw Error('راجع رمز DOT وخيار خصم الضريبة.');
      return {item_id:nn(r.item_id,1,2),qty:nn(r.qty,1,10000),unit_cost:nn(r.unit_cost,1,100000000),
       line_discount:nn(r.line_discount,0,100000000),dot:r.dot.trim(),input_tax_rate:nn(r.input_tax_rate,0,10000),
       input_tax_deductible:r.input_tax_deductible,freight_share:x.freightBasis==='manual'?nn(r.freight_share,0,100000000):null};
    })};
 }

 if(!x||typeof x.inclusive!=='boolean'||!Array.isArray(x.lines)||x.lines.length<1||x.lines.length>12)
   throw Error('أدخل من بند واحد إلى 12 بندًا واختر طريقة الضريبة.');
 const n=(v,min,max)=>{if(!Number.isSafeInteger(v)||v<min||v>max)throw Error('راجع الكمية أو المبلغ. القيم المالية بالقروش.');return v;};
 return {inclusive:x.inclusive,invoiceDiscount:n(x.invoiceDiscount,0,100000000),
   lines:x.lines.map(r=>({item_id:n(r.item_id,1,3),qty:n(r.qty,1,10000),
                        unit_price:n(r.unit_price,1,100000000),line_discount:n(r.line_discount,0,100000000)}))};
}
function posDay_(){return Utilities.formatDate(new Date(),'Asia/Riyadh','yyyy-MM-dd');}
function posPlan_(state,input,day,paid){
 state.today=day>posDay_()?posDay_():day;
 return morvParitySalePosting_(state,{...input,day,payment:{method:'cash',amount:paid.amount,received:paid.received}});
}
function posPlanFor_(state,input,day,paid,cash,refs,sales){
 if(input.kind==='sale_return'){
  const plan=morvParityCashReturn_({...state,today:posDay_(),permissions:{...state.permissions,'sales.return':true}},input,day,cash,sales.get(input.original));
  if(paid&&(paid.amount!==plan.total||paid.received!==plan.total))throw Error('مبلغ رد الفاتورة غير مطابق.');
  return plan;
 }
 if(input.kind!=='purchase')return posPlan_(state,input,day,paid);
 const plan=morvParityPurchase_({...state,today:posDay_(),cash,purchaseRefs:refs,
  suppliers:[{id:1,active:true}],permissions:{...state.permissions,'purchases.post':true,'treasury.manage':true}},input,day);
 if(paid&&(paid.amount!==plan.total||paid.received!==plan.total))throw Error('فاتورة الشراء النقدية يجب أن تُسدد بالكامل.');
 return plan;
}
function posNo_(docs,kind){
 const prefix=kind==='purchase'?'PI-':kind==='sale_return'?'SR-':'SI-';
 return prefix+String(docs.filter(row=>row[4].startsWith(prefix)).length+1).padStart(6,'0');
}
function posRefs_(docs){return docs.filter(x=>x[4].startsWith('PI-')).map(x=>[1,JSON.parse(x[5]).input.supplierNo]);}
function posQuoteOn_(state,input,day,cash,refs,sales){
 if(input.kind==='sale_return'){
  const plan=posPlanFor_(state,input,day,null,cash,refs,sales);
  const summary={total:plan.total,tax_total:plan.tax,stock:plan.returns.map(i=>({item:POS_NAMES[i.item],qty:i.qty}))};
  return {summary,day,token:posHash_([day,input,summary,plan.ledgers,plan.returns])};
 }
 if(input.kind==='purchase'){
  const plan=posPlanFor_(state,input,day,null,cash,refs),summary={total:plan.total,tax_total:plan.tax,deductible:plan.deductible};
  return {summary,day,token:posHash_([day,input,summary,plan.details,plan.ledgers])};
 }

 const summary=morvParitySaleTotals_(input.lines,input.invoiceDiscount,state.tax,input.inclusive,state.items);
 const plan=posPlan_(state,input,day,{amount:summary.total,received:summary.total});
 // Requote whenever the validated financial or stock result changes; do not trust the browser amount.
 const token=posHash_([day,input,summary,plan.ledgers,plan.issues]);
 return {summary,token,day};
}
function posBatchRows_(request, digest, docNo, plan){
 const k=request.key,out={Documents:[[k,digest,plan.total,plan.tax,docNo,JSON.stringify(request)]],Journal:[],Physical:[],Cost:[],Audit:[]};
 plan.ledgers.forEach((e,i)=>e.lines.forEach((r,j)=>out.Journal.push([k,i+1,e.type,j+1,...r])));
 plan.issues.forEach(it=>{
  it.picks.forEach(([lot,q])=>out.Physical.push([k,it.line,lot,-q]));
  it.alloc.forEach(x=>out.Cost.push([k,it.line,...x]));
 });
 if(request.input.kind==='purchase')plan.details.forEach(r=>{
  out.Physical.push([k,r.line,r.lot,r.qty,plan.newLots[r.line-1].dot||'—']);
  out.Cost.push([k,r.line,r.layer,r.qty,r.cost,0,r.deductible]);
 });
 if(request.input.kind==='sale_return')for(const i of plan.returns){
  i.picks.forEach(([lot,q])=>out.Physical.push([k,i.line,lot,q]));
  i.alloc.forEach(([layer,q,c])=>out.Cost.push([k,i.line,layer,-q,-c,0]));
 }
 plan.audit.forEach((a,i)=>out.Audit.push([k,i+1,a]));
 return out;
}
function posOpen_(p,create=false){
 let id=p.getProperty(POS_BOOK);if(!id&&!create)return {id:null,initialized:false,state:posSeed_(),docs:[],cash:0,sales:new Map()};
 if(!id){
  id=Sheets.Spreadsheets.create({properties:{title:'مورف | نقطة البيع التجريبية | بيانات وهمية فقط'},sheets:Object.keys(LAB_TABS).map(title=>({properties:{sheetId:LAB_TABS[title],title,gridProperties:{frozenRowCount:1}}}))}).spreadsheetId;
  p.setProperty(POS_BOOK,id);
 }
 let data=labRead_(id);
 if(Object.values(data).every(x=>x.length===0)){
  if(!create)return {id,initialized:false,state:posSeed_(),docs:[],cash:0,sales:new Map()};
  Sheets.Spreadsheets.batchUpdate({requests:Object.keys(LAB_TABS).map(k=>labCells_(k,k==='Setup'?[POS_HEAD.Setup,['source',JSON.stringify(posSeed_())]]:[POS_HEAD[k]]))},id);
  data=labRead_(id);
 }
 const replay=posReplay_(data);
 const stale=p.getProperty(POS_PENDING);
 if(stale&&replay.docs.some(r=>r[1]===stale))p.deleteProperty(POS_PENDING);
 return {id,initialized:true,...replay,rows:data};
}
function posReplay_(data){
 const same=(a,b)=>JSON.stringify(a)===JSON.stringify(b);
 for(const k of Object.keys(LAB_TABS))if(!same(data[k][0],POS_HEAD[k]))throw Error('بنية دفتر نقطة البيع غير مطابقة؛ توقف الحفظ.');
 if(!same(data.Setup.slice(1),[['source',JSON.stringify(posSeed_())]]))throw Error('الرصيد التجريبي الافتتاحي تغيّر؛ توقف الحفظ.');
 const cache={Documents:[],Journal:[],Physical:[],Cost:[],Audit:[]},keys=new Set();
 let state=posSeed_(),cash=0;
 const docs=data.Documents.slice(1),sales=new Map();
 for(const [i,row] of docs.entries()){
  const req=JSON.parse(row[5]);if(keys.has(row[0])||req.key!==row[0]||posHash_(req)!==row[1])throw Error('مفتاح مستند غير مطابق أو مكرر.');
  keys.add(row[0]);
  const head=docs.slice(0,i);
  const plan=posPlanFor_(state,req.input,req.day,{amount:req.amount,received:req.received},cash,posRefs_(head),sales);
  const no=posNo_(head,req.input.kind);
  const expected=posBatchRows_(req,row[1],no,plan);
  Object.keys(cache).forEach(k=>cache[k].push(...expected[k]));
  cash+=no.startsWith('SI-')?plan.total:-plan.total;
  if(no.startsWith('SI-'))sales.set(no,{day:req.day,plan,returned:null});
  if(no.startsWith('SR-'))sales.get(req.input.original).returned=no;
  state={...state,lots:plan.physical,layers:plan.layers,history:plan.history};
 }
 for(const k of Object.keys(cache))if(!same(data[k].slice(1),cache[k]))throw Error('حركات '+k+' لا تطابق المستندات؛ توقف الحفظ.');
 return {state,docs,cash,sales};
}
function posSummary_(book){
 return {products:book.state.items.map(item=>({id:item.id,name:POS_NAMES[item.id],price:item.allowedPrices[2],
   available:item.kind==='service'?null:book.state.lots.filter(l=>l.item===item.id).reduce((a,l)=>a+l.qty,0)})),
   cash:book.cash, invoices:book.docs.slice(-8).reverse().map(x=>({number:x[4],amount:x[2],tax:x[3]})),
   sales:[...book.sales].reverse().map(([number,s])=>({number,day:s.day,amount:s.plan.total,returned:s.returned})),
   returns:book.docs.filter(x=>x[4].startsWith('SR-')).reverse().map(x=>({number:x[4],amount:x[2],original:JSON.parse(x[5]).input.original}))};
}
function posSnapshot(){return labLocked_(p=>posSummary_(posOpen_(p)));}
function posQuote(x){return labLocked_(p=>{const book=posOpen_(p);return posQuoteOn_(book.state,posDoc_(x),posDay_(),book.cash,posRefs_(book.docs),book.sales);});}
function posCheckCommit(key){
 return labLocked_(p=>{
  if(typeof key!=='string'||!/^POS-[0-9a-f]{32}$/.test(key))throw Error('رقم طلب غير صالح.');
  const book=posOpen_(p),row=book.docs.find(x=>x[0]===key);
  return row?{found:true,number:row[4],snapshot:posSummary_(book)}:{found:false,uncertain:!!p.getProperty(POS_PENDING)};
 });
}
function posCommit(x){
 return labLocked_(p=>{
  if(!x||typeof x.key!=='string'||!/^POS-[0-9a-f]{32}$/.test(x.key)||typeof x.token!=='string'||
     !Number.isSafeInteger(x.amount)||!Number.isSafeInteger(x.received)||x.amount<1||x.received<x.amount||x.received>100000000000||
     typeof x.day!=='string'||!/^20\d{2}-\d{2}-\d{2}$/.test(x.day))throw Error('بيانات الاعتماد غير صالحة.');
  const input=posDoc_(x.input),req={key:x.key,token:x.token,day:x.day,amount:x.amount,received:x.received,input};
  const digest=posHash_(req),existing=posOpen_(p);
  const prior=existing.docs.find(r=>r[0]===req.key);
  if(prior){
   if(prior[1]!==digest)throw Error('رقم الطلب محفوظ ببيانات مختلفة.');
   return {duplicate:true,number:prior[4],snapshot:posSummary_(existing)};
  }
  if(p.getProperty(POS_PENDING))throw Error('طلب سابق غير محسوم؛ أوقفنا الكتابة حتى تتم المطابقة.');
  if(existing.docs.length>=30)return {rejected:true,message:'وصل المختبر إلى حد 30 فاتورة تجريبية.'};
  let quote;
  try{quote=posQuoteOn_(existing.state,input,posDay_(),existing.cash,posRefs_(existing.docs),existing.sales);}
  catch(e){return {rejected:true,message:e.message};}
  if(quote.day!==req.day||quote.token!==req.token||quote.summary.total!==req.amount)return {rejected:true,message:'تغيرت المعاينة أو المخزون. راجع الفاتورة مرة ثانية.'};
  const plan=posPlanFor_(existing.state,input,req.day,{amount:req.amount,received:req.received},existing.cash,posRefs_(existing.docs),existing.sales);
  const ready=existing.initialized?existing:posOpen_(p,true);
  if(ready.docs.length!==existing.docs.length)throw Error('تغيّرت حالة الدفتر؛ أعد المعاينة.');
  const no=posNo_(ready.docs,input.kind);
  p.setProperty(POS_PENDING,digest);
  Sheets.Spreadsheets.batchUpdate({requests:Object.entries(posBatchRows_(req,digest,no,plan)).map(([k,r])=>labCells_(k,r))},ready.id);
  const saved=posOpen_(p);
  if(!saved.docs.some(r=>r[0]===req.key&&r[1]===digest))throw Error('لم يتأكد الحفظ؛ تحقّق من نفس الطلب.');
  return {duplicate:false,number:no,snapshot:posSummary_(saved)};
 });
}
