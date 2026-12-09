// Provides exact cash and dashboard projections without arithmetic in browser views.
function cashPreview_(summary,tender,kind){
 const total=summary.total,tax=summary.tax_total;
 if(!Number.isSafeInteger(total)||!Number.isSafeInteger(tax)||tax<0||tax>total)throw Error('إجمالي المعاينة غير صالح.');
 const received=kind==='purchase'||kind==='sale_return'?total:tender;
 if(received!==null&&(!Number.isSafeInteger(received)||received<0||received>100000000000))throw Error('راجع المبلغ المستلم.');
 const enough=received!==null&&received>=total;
 return {net:total-tax,received,enough,change:enough?received-total:null};
}
function dashboardCash_(movements,day){
 const parse=new Date(day+'T00:00:00Z');
 if(!Number.isFinite(parse.getTime()))throw Error('تاريخ لوحة التحكم غير صالح.');
 const totals=new Map();
 for(const i of movements){
  if(i.number.startsWith('PI-'))continue;
  if(!Number.isSafeInteger(i.amount)||i.amount<0)throw Error('حركة نقدية غير صالحة.');
  const next=(totals.get(i.day)||0)+(i.number.startsWith('SR-')?-i.amount:i.amount);
  if(!Number.isSafeInteger(next))throw Error('إجمالي حركات اليوم خارج الدقة.');
  totals.set(i.day,next);
 }
 const series=[];
 for(let i=6;i>=0;i--){
  const row=new Date(parse);row.setUTCDate(row.getUTCDate()-i);
  const d=row.toISOString().slice(0,10);
  series.push({day:d,total:totals.get(d)||0});
 }
 return {salesToday:totals.get(day)||0,series};
}
