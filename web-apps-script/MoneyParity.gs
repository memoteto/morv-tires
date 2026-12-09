// Port of morv/core/money.py:allocate and morv/core/tax.py
// Source locked in BASELINE.md. Convert to Number only at the validated Sheets boundary.
function morvParityMoney_() {
  const integer=(x,label)=>{if(!Number.isSafeInteger(x))throw Error(label+' عدد صحيح بالقرش');return BigInt(x);};
  const output=x=>{if(x>9007199254740991n||x<-9007199254740991n)throw Error('الناتج يتجاوز الدقة المضمونة للتخزين');return Number(x);};
  const divide=(a,b)=>{let q=a/b,r=a%b;if(r!==0n&&((r<0n)!==(b<0n))){q-=1n;r+=b;}return [q,r];};
  const halfUp=(a,b)=>(2n*a+b)/(2n*b); // Inputs are nonnegative.
  function allocate(bases,amount){
    const a=integer(amount,'المبلغ'),b=bases.map(x=>integer(x,'الأساس'));
    if(a<0n)throw Error('المبلغ الموزَّع سالب');
    if(a===0n)return b.map(()=>0);
    const total=b.reduce((s,x)=>s+x,0n);
    if(total===0n)throw Error('لا يمكن التوزيع على أساس مجموعه صفر');
    const rows=b.map((v,i)=>{const [q,r]=divide(v*a,total);return {i,q,r};});
    const left=a-rows.reduce((s,x)=>s+x.q,0n);
    [...rows].sort((x,y)=>x.r===y.r?x.i-y.i:x.r>y.r?-1:1).slice(0,Number(left)).forEach(x=>x.q++);
    return rows.map(x=>output(x.q));
  }
  function resolve_rate(treatment,item_rate,general_rate){
    if(!['standard','exempt','zero'].includes(treatment))throw Error('معاملة ضريبية غير معروفة: '+treatment);
    if(item_rate!==null&&integer(item_rate,'نسبة الصنف')<0n)throw Error('نسبة الصنف سالبة');
    if(integer(general_rate,'النسبة العامة')<0n)throw Error('النسبة العامة سالبة');
    return treatment==='standard'?(item_rate??general_rate):0;
  }
  function tax_on_exclusive(base,rate){
    const a=integer(base,'القيمة'),r=integer(rate,'النسبة');
    if(a<0n||r<0n)throw Error('قيمة أو نسبة سالبة');
    return output(halfUp(a*r,10000n));
  }
  function split_inclusive(total,rate){
    const a=integer(total,'الإجمالي'),r=integer(rate,'النسبة');
    if(a<0n||r<0n)throw Error('قيمة أو نسبة سالبة');
    const vat=halfUp(a*r,10000n+r);
    return [output(a-vat),output(vat)];
  }
  function purchase_line_split(net,freight,isTaxable,rate,inclusive){
    const n=integer(net,'صافي السطر'),f=integer(freight,'نصيب الشحن'),r=integer(rate,'النسبة');
    if(n<0n||f<0n||r<0n)throw Error('قيمة أو نسبة سالبة');
    if(f>n)throw Error('نصيب الشحن أكبر من صافي السطر');
    const base=isTaxable?net:net-freight, remaining=net-base;
    const [taxBase,tax]=inclusive?split_inclusive(base,rate):[base,tax_on_exclusive(base,rate)];
    return [taxBase,tax,taxBase+remaining];
  }
  return {allocate,resolve_rate,tax_on_exclusive,split_inclusive,purchase_line_split};
}
