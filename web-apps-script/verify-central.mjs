// Protect navigation, theme source, authorization and server-only cash computations.
import fs from 'node:fs';
import vm from 'node:vm';
import assert from 'node:assert/strict';
import {designFromDesktop,desktopCss} from './desktop-shared.mjs';
const d=designFromDesktop(process.env.MORV_REFERENCE||'..');
const read=f=>fs.readFileSync(f,'utf8');
const base='https://script.google.com/macros/s/TestCentralPortal/exec';
const approved=JSON.stringify({'owner@example.invalid':'owner','operator@example.invalid':'operator'});
const props=new Map([['MORV_APPROVED_ACCOUNTS',approved],['MORV_SHARED_PORTAL_URL',base],['MORV_SHARED_LOGIN_URL',base]]);
const cache=new Map();
let visitorKey='approved-test-key';
const c=vm.createContext({PropertiesService:{getScriptProperties:()=>({getProperty:key=>props.get(key)})},
 Session:{getTemporaryActiveUserKey:()=>visitorKey},CacheService:{getScriptCache:()=>({get:k=>cache.get(k)})},
 HtmlService:{createHtmlOutput:html=>({html,setTitle(){return this;},addMetaTag(){return this;}})}});
vm.runInContext(read('dist/Portal.gs'),c);
const before=c.doGet({parameter:{view:'pos'}}).html;
assert(before.includes('data-desk="sales"'));
assert(!before.includes('data-desk="pos"'));
assert(before.includes('aria-current="page" data-desk="sales"'));
assert.deepEqual(Array.from(before.matchAll(/data-desk="([^"]+)"/g),x=>x[1]),['home','sales','purchases','stock','treasury']);
const nav=before.match(/<nav class="nav"[\s\S]*?<\/nav>/)[0];let last=-1;
for(const [,label] of d.NAV){const i=nav.indexOf(label);assert(i>last,label);last=i;}
for(const key of Object.keys(d.LIGHT))assert(desktopCss(d).includes('--'+key.replaceAll('_','-')+':'+d.LIGHT[key]));
for(const key of Object.keys(d.DARK))assert(desktopCss(d).includes('--'+key.replaceAll('_','-')+':'+d.DARK[key]));
assert(before.includes('Font Awesome Free 6.7.2'));assert(before.includes('width:var(--sidebar-wide)'));
assert(before.includes('id="signwall" hidden'));assert(before.includes('id="workspace" hidden'));
assert.equal((before.match(/<html[^>]*dir="rtl"/g)||[]).length,1);
assert(!read('DesktopShared.js').includes('sumMoney'));assert(!read('Pos.html').includes('summary.total-quote.summary.tax_total'));
const a=c.cashPreview_({total:11400,tax_total:1400},15000,undefined);
assert.equal(a.net,10000);assert.equal(a.change,3600);assert.equal(a.enough,true);
assert.equal(c.cashPreview_({total:11400,tax_total:1400},10000,undefined).change,null);
assert.equal(c.cashPreview_({total:11400,tax_total:1400},null,'purchase').enough,true);
assert.throws(()=>c.cashPreview_({total:11400,tax_total:1400},0.1,undefined),/المبلغ/);
const k=c.dashboardCash_([{number:'SI-000001',day:'2026-12-09',amount:500},{number:'SR-000001',day:'2026-12-09',amount:100},{number:'PI-000001',day:'2026-12-09',amount:900}], '2026-12-09');
assert.equal(k.salesToday,400);assert.equal(k.series.length,7);
assert.throws(()=>c.sharedSnapshot(null),/الدخول غير صالح/);assert.throws(()=>c.sharedCommit(null,{}),/الدخول غير صالح/);
const token='a'.repeat(64);
cache.set('morv:session:'+token,JSON.stringify({email:'operator@example.invalid',userKey:visitorKey}));
assert.equal(c.morvSharedRequire_('write',token),'operator@example.invalid');
visitorKey='unknown';assert.throws(()=>c.sharedCommit(token,{}),/الدخول غير صالح/);
visitorKey='approved-test-key';props.set('MORV_APPROVED_ACCOUNTS',JSON.stringify({'operator@example.invalid':'viewer'}));
assert.throws(()=>c.sharedCommit(token,{}),/غير مصرح/);
console.log('PASS desktop source navigation/theme, POS owned by sales, guarded public ingress and server-only cash projections.');
