import assert from 'node:assert/strict';
import {readFileSync} from 'node:fs';
import {runInNewContext} from 'node:vm';
import {execFileSync} from 'node:child_process';
import {fileURLToPath} from 'node:url';
const here=new URL('.',import.meta.url);
const ref=process.env.MORV_REFERENCE||fileURLToPath(new URL('../',here));
const commit=execFileSync('git',['-C',ref,'rev-parse','HEAD'],{encoding:'utf8'}).trim();
assert.equal(commit, process.env.MORV_REFERENCE_COMMIT || '1a9337a833920aeb7d67b29607942ab66164c051');
const v=JSON.parse(execFileSync('python',[fileURLToPath(new URL('cases.py',here))],{encoding:'utf8',env:{...process.env,PYTHONPATH:ref},maxBuffer:4000000}));
const js=runInNewContext(readFileSync(new URL('MoneyParity.gs',here),'utf8')+'\n morvParityMoney_()');
let rejects=0;
for(const x of v){if(x.reject){assert.throws(()=>js[x.op](...x.args),undefined,JSON.stringify(x));rejects++;}
 else assert.deepEqual(JSON.parse(JSON.stringify(js[x.op](...x.args))),x.expect,JSON.stringify(x));}
assert.throws(()=>js.tax_on_exclusive(Number.MAX_SAFE_INTEGER+1,1400),/عدد صحيح/);
assert.throws(()=>js.tax_on_exclusive(Number.MAX_SAFE_INTEGER,50000),/الدقة/);
console.log('PASS '+v.length+' shared Python/JavaScript scenarios ('+rejects+' matched rejections); 2 JavaScript precision guards.');
const s=JSON.parse(execFileSync('python',[fileURLToPath(new URL('sale-cases.py',here))],{encoding:'utf8',env:{...process.env,PYTHONPATH:ref},maxBuffer:4000000}));
const sale=runInNewContext(['MoneyParity.gs','SaleTotalsParity.gs'].map(f=>readFileSync(new URL(f,here),'utf8')).join('\n')+'\n morvParitySaleTotals_');
for(const t of s){if(t.reject)assert.throws(()=>sale(...t.args),undefined,JSON.stringify(t));
 else assert.deepEqual(JSON.parse(JSON.stringify(sale(...t.args))),t.result,JSON.stringify(t));}
console.log('PASS '+s.length+' shared sale-invoice preview scenarios, with mixed VAT and discounts.');
const p=JSON.parse(execFileSync('python',[fileURLToPath(new URL('posting-cases.py',here))],{encoding:'utf8',env:{...process.env,PYTHONPATH:ref},maxBuffer:4000000}));
const post=runInNewContext(['MoneyParity.gs','SaleTotalsParity.gs','SalePostingParity.gs'].map(f=>readFileSync(new URL(f,here),'utf8')).join('\n')+'\n morvParitySalePosting_');
const messages={'insufficient stock on second line':/الرصيد غير كافٍ/,'backdating stock before receipt':/الرصيد غير كافٍ بتاريخ/,
 'period locked':/الفترة مقفلة/,'invalid discount':/الخصم أكبر/,'unauthorized price override':/صلاحية تعديل السعر/,
 'cash insufficient':/راجع المبلغ المستلم/,'lot override without explanation':/يحتاج سببًا/};
for(const t of p){
 const snapshot=JSON.stringify(t.state);
 if(t.reject)assert.throws(()=>post(t.state,t.request),messages[t.label],t.label);
 else {
  const {history:_,...output}=JSON.parse(JSON.stringify(post(t.state,t.request)));
  assert.deepEqual(output,t.result,t.label);
  for(const e of output.ledgers)assert.equal(e.lines.reduce((s,l)=>s+l[1]-l[2],0),0,t.label);
 }
 assert.equal(JSON.stringify(t.state),snapshot,'Do not mutate input: '+t.label);
}
const first=p.find(i=>i.label==='DOT older than FIFO layer').result;
assert.notEqual(first.issues[0].picks[0][0],first.issues[0].alloc[0][0]);
console.log('PASS '+p.length+' real Python/SQLite postings vs JavaScript plans ('+p.filter(x=>x.reject).length+' rejections); accounts, exact piasters, lot IDs, FIFO and audit order.');
const purchases=JSON.parse(execFileSync('python',[fileURLToPath(new URL('purchase-cases.py',here))],{encoding:'utf8',env:{...process.env,PYTHONPATH:ref},maxBuffer:4000000}));
const buy=runInNewContext(['MoneyParity.gs','PurchaseParity.gs'].map(f=>readFileSync(new URL(f,here),'utf8')).join('\n')+'\n morvParityPurchase_');
for(const t of purchases){
 const before=JSON.stringify(t.state);
 if(t.reject)assert.throws(()=>buy(t.state,t.request,t.day),undefined,t.label);
 else{
  const r=JSON.parse(JSON.stringify(buy(t.state,t.request,t.day)));
  const view=Object.fromEntries(Object.keys(t.result).filter(x=>x!=='cash').map(x=>[x,r[x]]));view.cash=t.state.cash-r.total;
  assert.deepEqual(view,t.result,t.label);
 }
 assert.equal(JSON.stringify(t.state),before,t.label);
}
console.log('PASS '+purchases.length+' original SQLite purchase/payment scenarios: '+purchases.filter(x=>x.result).length+' exact purchases, '+purchases.filter(x=>x.reject).length+' refusals.');
