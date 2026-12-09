// Build pinned Apps Script bundles and test fixtures from only checked-in source.
import fs from 'node:fs';
import {execFileSync} from 'node:child_process';
import {runInNewContext} from 'node:vm';
import {fileURLToPath} from 'node:url';
import {desktopShared,designFromDesktop} from './desktop-shared.mjs';
import assert from 'node:assert/strict';
const file=f=>fileURLToPath(new URL(f,import.meta.url)),read=f=>fs.readFileSync(file(f),'utf8');
const ref=process.env.MORV_REFERENCE||file('../');
const design=designFromDesktop(ref);
const actual=execFileSync('git',['-C',ref,'rev-parse','HEAD'],{encoding:'utf8'}).trim();
assert.equal(actual,design.source,'Check out desktop at the pinned commit in a separate worktree; set MORV_REFERENCE.');
const desktopFixtures=JSON.parse(execFileSync('python',[file('posting-cases.py')],{encoding:'utf8',env:{...process.env,PYTHONPATH:ref},maxBuffer:4000000}));
const files=['MoneyParity.gs','SaleTotalsParity.gs','SalePostingParity.gs','SheetsGateway.gs','PosServer.gs','PurchaseParity.gs','SaleReturnParity.gs','LedgerArchive.gs','CashViews.gs'];
const core=files.map(read).join('\n').replace(/\b(\d+)n\b/g,(_,n)=>'BigInt('+JSON.stringify(n)+')')+'\nconst LAB_FIXTURE='+JSON.stringify(desktopFixtures[0])+';\n';
const session=read('AccountAccess.gs')+'\n'+read('SharedSession.gs');
const identity=session+'\n'+read('IdentityEntry.gs');
let hidden=core;
for(const name of ['posSnapshot','posQuote','posCheckCommit','posCommit']){
 hidden=hidden.replace(new RegExp('function '+name+'\\(','g'),'function '+name+'_(');
}
hidden=hidden.replace('function posCommit_(x){','function posCommit_(x,actor){').replace('  const digest=posHash_(req),existing=posOpen_(p);','  if(actor)req.actor=actor;\n  const digest=posHash_(req),existing=posOpen_(p);');
assert(![...hidden.matchAll(/^function ([\w]+)\(/gm)].some(m=>!m[1].endsWith('_')));
const rpc=`
const authSlot='morv:shared:session';
let authToken=null,triedTicket=false;
const sharedRun=(name,...args)=>new Promise((ok,no)=>google.script.run.withSuccessHandler(ok).withFailureHandler(no)[name](...args));
async function enterShared(){
 const loc=await new Promise(r=>google.script.url.getLocation(r));
 if(loc.hash){
  triedTicket=true;
  try{
   authToken=await sharedRun('sharedRedeem',loc.hash);
   try{sessionStorage.setItem(authSlot,authToken);}catch{}
  }finally{google.script.history.replace(null,loc.parameter,'');}
 }else{try{authToken=sessionStorage.getItem(authSlot);}catch{}}
}
const calls={posSnapshot:'sharedSnapshot',posQuote:'sharedQuote',posCheckCommit:'sharedCheck',posCommit:'sharedCommit'};
const call=(name,...args)=>sharedRun(calls[name],authToken,...args);`;
const pos=desktopShared(read('Pos.html').replace(/^const call=.*$/m,rpc)
 .replace("try{render(await call('posSnapshot'));","try{await enterShared();const snapshot=await call('posSnapshot');$('signwall').hidden=true;$('workhead').hidden=false;$('workbody').hidden=false;render(snapshot);")
 .replace('catch(e){say(e.message,true);}})();',"catch(e){$('signwall').hidden=false;if(triedTicket){$('signnote').hidden=false;$('signnote').textContent='تعذّر تسجيل الدخول. جرّب مرة تانية.';}say(e.message,true);}})();")
 .replace('morv-pos-parity:v1:pending','morv-pos-shared:v1:pending'),design);
const portal=hidden+'\n'+session+'\n'+read('SharedPortal.gs')+'\nconst SHARED_POS_HTML_='+JSON.stringify(pos)+';\n';
for(const s of [portal,identity,core])runInNewContext(s);
runInNewContext('()=>{'+pos.split('<script>')[1].split('</script>')[0]+'}');
fs.mkdirSync(file('dist'),{recursive:true});
for(const [n,body] of [['Core.gs',core],['Portal.gs',portal],['Identity.gs',identity]])fs.writeFileSync(file('dist/'+n),body);
const m={timeZone:'Asia/Riyadh',runtimeVersion:'V8',exceptionLogging:'STACKDRIVER'};
fs.writeFileSync(file('dist/identity.appsscript.json'),JSON.stringify({...m,oauthScopes:['https://www.googleapis.com/auth/userinfo.email'],webapp:{executeAs:'USER_ACCESSING',access:'ANYONE'}},null,2));
fs.writeFileSync(file('dist/portal.appsscript.json'),JSON.stringify({...m,oauthScopes:['https://www.googleapis.com/auth/drive.file'],dependencies:{enabledAdvancedServices:[{userSymbol:'Sheets',serviceId:'sheets',version:'v4'}]},webapp:{executeAs:'USER_DEPLOYING',access:'ANYONE'}},null,2));
console.log('Built from desktop '+design.source.slice(0,7)+': '+Buffer.byteLength(portal)+' bytes');
