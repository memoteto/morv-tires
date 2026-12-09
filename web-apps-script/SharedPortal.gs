// Ship in a separate pinned owner-executed deployment; every financial RPC authenticates first.
function doGet(e){
 const routes=['home','pos','sales','purchases','buy','return','stock','treasury'];
 const ask=e?.parameter?.view,view=routes.includes(ask)?ask:'home';
 const base=morvSharedProps_().getProperty(MORV_PORTAL_PROP_);
 if(!MORV_URL_.test(base||''))return HtmlService.createHtmlOutput('رابط مورف المشترك غير مفعّل.');
 const login=morvSharedProps_().getProperty(MORV_LOGIN_PROP_);
 const splash='<div id="signwall" hidden style="max-width:620px;margin:8vh auto;padding:24px;text-align:center"><h1>مورف ويب</h1><p id="signnote" role="status" hidden></p>'+(MORV_URL_.test(login||'')?'<a target="_top" href="'+login+'" style="display:inline-block;margin-top:14px;padding:10px 18px;border-radius:8px;background:#205ccc;color:white;text-decoration:none;font-weight:650">الدخول إلى مورف</a>':'')+'</div>';
 const section=view==='buy'?'purchases':(view==='return'||view==='pos')?'sales':view;
 const html=SHARED_POS_HTML_.replace('const purchase=false;','const purchase='+(view==='buy')+';')
  .replace('const returning=false;','const returning='+(view==='return')+';')
  .replace(/__MORV_BASE__/g,base).replace('__MORV_VIEW__',view)
  .replace('__MORV_GATE__',splash).replace('data-desk="'+section+'"','aria-current="page" data-desk="'+section+'"');
 return HtmlService.createHtmlOutput(html).setTitle('مورف ويب | دفتر مشترك تجريبي').addMetaTag('viewport','width=device-width, initial-scale=1');
}
function sharedRedeem(ticket){return morvSharedRedeem_(ticket);}
function sharedSnapshot(token){
 morvSharedRequire_('read',token);
 return labLocked_(p=>{
  const book=posOpen_(p);
  const movements=book.docs.slice().reverse().map(x=>{
   const r=JSON.parse(x[5]);return {number:x[4],amount:x[2],tax:x[3],day:r.day,original:r.input.kind==='sale_return'?r.input.original:null};
  });
  return {...posSummary_(book),dashboard:dashboardCash_(movements,posDay_()),movements};
 });
}
function sharedQuote(token,input,tender=null){
 morvSharedRequire_('preview',token);
 const q=posQuote_(input);
 return {...q,payment:cashPreview_(q.summary,tender,input?.kind)};
}
function sharedCheck(token,key){morvSharedRequire_('check',token);return posCheckCommit_(key);}
function sharedCommit(token,input){const actor=morvSharedRequire_('write',token);return posCommit_(input,actor);}
function sharedLogout(token){
 const data=morvSharedRead_('morv:session:',token);
 morvSharedCache_().remove('morv:session:'+token);
 return !!data;
}
