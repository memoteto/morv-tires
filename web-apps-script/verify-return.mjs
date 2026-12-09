import fs from 'node:fs';
import vm from 'node:vm';
import assert from 'node:assert/strict';
import {execFileSync} from 'node:child_process';
import {fileURLToPath} from 'node:url';
const path=s=>fileURLToPath(new URL(s,import.meta.url));
const cases=JSON.parse(execFileSync('python',[path('posting-cases.py')],{encoding:'utf8',env:{...process.env,PYTHONPATH:process.env.MORV_REFERENCE||path('../'),MORV_RETURN_FIXTURES:'1'} }));
const src=fs.readFileSync(path('dist/Core.gs'),'utf8');
const c=vm.createContext({});vm.runInContext(src,c);
let n=0;
for(const x of cases.filter(x=>x.return)){
 const sold=c.morvParitySalePosting_(x.state,x.request);
 const state={...x.state,lots:sold.physical,layers:sold.layers,history:sold.history,permissions:{...x.state.permissions,'sales.return':true}};
 const sale={day:x.request.day,plan:sold};
 const input={kind:'sale_return',original:'SI-000001',reason:'تجربة مرتجع كاملة'};
 const actual=c.morvParityCashReturn_(state,input,sale.day,sold.total,sale);
 const normalized=JSON.parse(JSON.stringify(actual));
 for(const k of Object.keys(x.return))assert.deepEqual(normalized[k],x.return[k],x.label+' '+k);
 assert.throws(()=>c.morvParityCashReturn_(state,input,sale.day,sold.total-1,sale),/الخزنة/);
 assert.throws(()=>c.morvParityCashReturn_(state,input,sale.day,sold.total,{...sale,returned:'SR-000001'}),/بالكامل/);
 assert.deepEqual(state.lots,sold.physical);assert.deepEqual(state.layers,sold.layers);
 n++;
}
assert(n>=6);
console.log('PASS desktop vs Apps Script: '+n+' full cash returns incl. cash, VAT, stock lots, FIFO costs, journals, audit.');
