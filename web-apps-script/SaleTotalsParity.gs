// Read-only port of sales.compute_sale_totals for ordinary product/service rows.
// Posting and defective-stock selections are outside this phase.
function morvParitySaleTotals_(lines, invoiceDiscount, tax, pricesInclusive, items) {
  const money=morvParityMoney_(),safe=Number.isSafeInteger;
  const out=x=>{if(x>9007199254740991n||x<0n)throw Error('المبلغ خارج نطاق الدقة المضمونة');return Number(x);};
  const sum=xs=>out(xs.reduce((a,b)=>a+BigInt(b),0n));
  if(pricesInclusive!==null&&typeof pricesInclusive!=='boolean')throw Error('طريقة أسعار الضريبة غير صحيحة');
  if(!safe(invoiceDiscount)||invoiceDiscount<0)throw Error('خصم الفاتورة عدد صحيح بالقرش لا يقل عن صفر');
  if(!Array.isArray(lines)||!lines.length)throw Error('الفاتورة بلا أسطر');
  const gross=lines.map((line,i)=>{
    const fail=msg=>{throw Error('السطر '+(i+1)+': '+msg);};
    if(line.defective||line.picks)fail('اختيار الدفعة أو المعيب لم يجتز اختبار النقل بعد');
    if(!safe(line.qty)||line.qty<=0)fail('الكمية عدد صحيح موجب');
    if(!safe(line.unit_price)||line.unit_price<=0)fail('السعر بالقرش عدد صحيح موجب');
    const g=out(BigInt(line.qty)*BigInt(line.unit_price));
    if(!safe(line.line_discount)||line.line_discount<0||line.line_discount>g)fail('الخصم أكبر من قيمة السطر أو غير صحيح');
    return g;
  });
  const enabled=tax.enabled===true;
  if(enabled&&pricesInclusive===null)throw Error('حدد أساس أسعار البيع الضريبي');
  const inclusive=enabled&&pricesInclusive;
  const bases=lines.map((line,i)=>gross[i]-line.line_discount);
  if(invoiceDiscount>sum(bases))throw Error('الخصم أكبر من قيمة السطور');
  const shares=money.allocate(bases,invoiceDiscount);
  if(enabled&&(!safe(tax.rate)||tax.rate<0))throw Error('إعداد نسبة الضريبة غير صحيح');
  const rows=lines.map((line,i)=>{
    const entered=bases[i]-shares[i];
    let treatment='none',rate=0;
    if(enabled){
      const item=items.find(x=>x.id===line.item_id);
      if(!item)throw Error('الصنف غير موجود');
      treatment=item.treatment;rate=money.resolve_rate(treatment,item.rate,tax.rate);
    }
    const amount=inclusive?money.split_inclusive(entered,rate)[1]:money.tax_on_exclusive(entered,rate);
    return {invoice_share:shares[i],payable:inclusive?entered:sum([entered,amount]),
      tax_treatment:treatment,tax_rate:rate,tax_amount:amount};
  });
  return {subtotal:sum(gross),line_discount:sum(lines.map(r=>r.line_discount)),tax_enabled:enabled,
    prices_tax_inclusive:inclusive,lines:rows,total:sum(rows.map(r=>r.payable)),tax_total:sum(rows.map(r=>r.tax_amount))};
}
