import vm from 'node:vm';import fs from 'node:fs';import assert from 'node:assert/strict';
const base='https://script.google.com/macros/s/TestPortal/exec';
const data={cash:193200,dashboard:{salesToday:171000,series:[{day:'2026-12-09',total:171000}]},products:[{id:1,name:'إطار تجريبي',price:50000,available:5},{id:2,name:'بطارية تجريبية',price:50000,available:2}],
 invoices:[{number:'SI-000002',amount:171000,tax:21000}],sales:[{number:'SI-000002',day:'2026-12-09',amount:171000}],returns:[],
 movements:[{number:'SI-000002',day:'2026-12-09',amount:171000,tax:21000},{number:'PI-000001',day:'2026-12-09',amount:22800,tax:2800}]};
const auth=JSON.stringify({email:'operator@example.invalid',userKey:'shop'});
const c=vm.createContext({Session:{getTemporaryActiveUserKey:()=> 'shop'},CacheService:{getScriptCache:()=>({get:()=>auth})},PropertiesService:{getScriptProperties:()=>({getProperty(k){return ({MORV_SHARED_LOGIN_URL:base,MORV_SHARED_PORTAL_URL:base,MORV_APPROVED_ACCOUNTS:JSON.stringify({'operator@example.invalid':'operator'})})[k];}})},HtmlService:{createHtmlOutput(html){return {html,setTitle(){return this;},addMetaTag(){return this;}};}}});
vm.runInContext(fs.readFileSync('dist/Portal.gs','utf8'),c);
assert.throws(()=>c.sharedSnapshot(null),/الدخول غير صالح/);
const browserMock=`<script>
window.testCalls=[];
google={script:{url:{getLocation(fn){fn({hash:'',parameter:{}});}},history:{replace(){}},run:{
withSuccessHandler(ok){return {withFailureHandler(no){return {
sharedSnapshot(){queueMicrotask(()=>location.search.includes('signedout')?no(new Error('denied')):ok(${JSON.stringify(data)}));},
sharedQuote(token,doc){window.testCalls.push(doc);ok({summary:{total:57000,tax_total:7000,stock:[{item:'إطار تجريبي',qty:1}]},payment:{net:50000,received:57000,enough:true,change:0},day:'2026-12-09',token:'quote'});},
sharedCommit(token,req){window.testCalls.push(req);ok({number:req.input.kind==='sale_return'?'SR-000002':req.input.kind==='purchase'?'PI-000002':'SI-000004',snapshot:${JSON.stringify(data)}});}
};}};}
}}};</script>`;
fs.mkdirSync('/tmp/morv-desktop-ui',{recursive:true});
for(const view of ['home','pos','sales','purchases','buy','return','stock','treasury']){
 const html=c.doGet({parameter:{view}}).html;
 assert(html.includes('id="signwall"'));assert(html.includes('id="workspace" hidden'));assert(!html.includes('__MORV_BASE__'));
 fs.writeFileSync('/tmp/morv-desktop-ui/'+view+'.html',html.replace('<script>',browserMock+'<script>'));
}
