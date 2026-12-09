// Exercises centralized demo replay/backup/restore against a fake Sheets boundary.
import fs from 'node:fs';import vm from 'node:vm';import crypto from 'node:crypto';import assert from 'node:assert/strict';
const src=fs.readFileSync(new URL('dist/Core.gs',import.meta.url),'utf8'), props=new Map(), books=new Map();
let locked=false, mode='', writes=0;
const fake={LockService:{getScriptLock:()=>({waitLock(){assert(!locked);locked=true;},releaseLock(){locked=false;}})},PropertiesService:{getScriptProperties:()=>({getProperty:k=>props.get(k),setProperty:(k,v)=>props.set(k,v),deleteProperty:k=>props.delete(k)})},
Utilities:{formatDate:()=> '2026-12-09',DigestAlgorithm:{SHA_256:'sha256'},computeDigest:(a,x)=>crypto.createHash(a).update(x).digest(),base64EncodeWebSafe:x=>x.toString('base64url')},
Sheets:{Spreadsheets:{
 create(q){assert(locked);const id='book'+books.size;books.set(id,new Map(q.sheets.map(x=>[x.properties.sheetId,{title:x.properties.title,rows:[]}])));return {spreadsheetId:id};},
 Values:{batchGet(id,q){return {valueRanges:q.ranges.map(x=>({values:structuredClone([...books.get(id).values()].find(z=>z.title===x.split('!')[0]).rows)}))};}},
 batchUpdate(q,id){
  assert(locked);const original=books.get(id), next=structuredClone(original);
  if(mode==='before'){mode='';throw Error('unknown-before');}
  for(const {appendCells:x} of q.requests){const tab=next.get(x.sheetId);if(!tab)throw Error('invalid sheet id '+x.sheetId);
   tab.rows.push(...x.rows.map(r=>r.values.map(({userEnteredValue:v})=>v.stringValue??v.numberValue)));}
  books.set(id,next);writes++;
  if(mode==='after'){mode='';throw Error('unknown-after');}
 }}}
};
const c=vm.createContext(fake);vm.runInContext(src,c);
const prefs=fake.PropertiesService.getScriptProperties();
const archive=()=>c.labLocked_(p=>c.ledgerArchiveMake_(p));
const backup=()=>c.labLocked_(p=>c.ledgerArchiveDrive_(p));
const restore=(id,digest)=>c.labLocked_(p=>c.ledgerArchiveRestore_(p,id,digest));
const key=n=>'POS-'+String(n).padStart(32,'0');
const post=(input,n)=>{
 const q=c.posQuote(input);
 const req={key:key(n),token:q.token,day:q.day,input,amount:q.summary.total,received:q.summary.total};
 return [req,c.posCommit(req)];
};
const sale={lines:[{item_id:1,qty:2,unit_price:50000,line_discount:0},{item_id:2,qty:1,unit_price:50000,line_discount:0}],inclusive:false,invoiceDiscount:0};
const purchase={kind:'purchase',supplierId:1,supplierNo:'ARCHIVE-001',freight:0,freightBasis:'qty',invoiceDiscount:0,inclusive:false,freightTaxable:false,lines:[{item_id:1,qty:2,unit_cost:10000,line_discount:0,dot:'2324',input_tax_rate:1400,input_tax_deductible:true,freight_share:null}]};
const sale2={...sale,lines:[{item_id:1,qty:1,unit_price:50000,line_discount:0}]};
const ret={kind:'sale_return',original:'SI-000002',reason:'اختبار استعادة'};
assert.throws(archive,/دفتر مُهيّأ/);
post(sale,1);post(purchase,2);post(sale2,3);const [retReq]=post(ret,4);
const active=prefs.getProperty('MORV_PARITY_POS_BOOK_V1');
const activeRows=structuredClone(books.get(active));
const values=m=>JSON.parse(JSON.stringify([...m]));
const a=archive();
assert.equal(a.summary.documents,4);assert.equal(a.summary.cash,148200);
const b=backup(),restored=restore(b.id,b.digest);
assert.equal(b.digest,a.digest);assert.notEqual(b.id,restored.id);assert.notEqual(active,restored.id);
assert.equal(restored.cash,148200);assert.equal(restored.documents,4);
assert.deepEqual(values(books.get(b.id)),values(activeRows));assert.deepEqual(values(books.get(restored.id)),values(activeRows));
assert.equal(prefs.getProperty('MORV_PARITY_POS_BOOK_V1'),active);
assert.equal(c.posCommit(retReq).duplicate,true);
const v=structuredClone(a);v.body.tabs.Journal[1][5]+=1;
assert.throws(()=>c.ledgerArchiveCheck_(v,a.digest),/تغيّر محتوى/);
const wrongButSelfConsistent=c.posHash_(v.body);v.digest=wrongButSelfConsistent;
assert.throws(()=>c.ledgerArchiveCheck_(v,wrongButSelfConsistent),/لا تطابق/);
assert.throws(()=>restore(active,a.digest),/منفصلة/);
const n=books.size;assert.throws(()=>restore(b.id,'unmatched'),/تغيّر محتوى/);assert.equal(books.size,n);
prefs.setProperty('MORV_PARITY_POS_PENDING_V1','unresolved');assert.throws(backup,/غير محسوم/);
assert.throws(()=>restore(b.id,b.digest),/غير محسوم/);prefs.deleteProperty('MORV_PARITY_POS_PENDING_V1');
mode='before';assert.throws(()=>restore(b.id,b.digest),/unknown-before/);
assert.equal(prefs.getProperty('MORV_PARITY_POS_BOOK_V1'),active);assert.deepEqual(values(books.get(active)),values(activeRows));
const reordered=structuredClone(a.body.tabs);
[reordered.Documents[1],reordered.Documents[2]]=[reordered.Documents[2],reordered.Documents[1]];
assert.throws(()=>c.posReplay_(reordered),/رصيد الصندوق لا يكفي لسداد فاتورة الشراء/);
console.log('CONFIRMED production gap: changing only document row order changes replay acceptance.');
console.log('PASS 12 archive/replay invariants: 4 docs, row equality, stable live pointer, once-only, tamper, wrong digest/target, unresolved and atomic failures.');
