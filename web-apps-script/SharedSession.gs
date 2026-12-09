// Shared script cache between two versions of the same Apps Script project.
// The identity-only deployment runs as the visiting Google account.
const MORV_PORTAL_PROP_='MORV_SHARED_PORTAL_URL';
const MORV_LOGIN_PROP_='MORV_SHARED_LOGIN_URL';
const MORV_URL_=/^https:\/\/script\.google\.com\/macros\/s\/[\w-]+\/exec$/;
const MORV_TOKEN_=/^[a-f0-9]{64}$/;
function morvSharedProps_(){return PropertiesService.getScriptProperties();}
function morvSharedError_(){throw Error('الدخول غير صالح أو انتهت مدته. افتح رابط الدخول وسجّل بحسابك.');}
function morvSharedToken_(){return (Utilities.getUuid()+Utilities.getUuid()).replace(/-/g,'').toLowerCase();}
function morvSharedCache_(){return CacheService.getScriptCache();}
function morvSharedRead_(scope,id){
 if(typeof id!=='string'||!MORV_TOKEN_.test(id))morvSharedError_();
 const record=morvSharedCache_().get(scope+id);
 if(!record)morvSharedError_();
 const data=JSON.parse(record);
 if(!data.userKey||data.userKey!==Session.getTemporaryActiveUserKey())morvSharedError_();
 return data;
}
function morvSharedMint_(){
 const email=Session.getActiveUser().getEmail().trim().toLowerCase();
 const userKey=Session.getTemporaryActiveUserKey(),props=morvSharedProps_();
 // Active identity comes from Google, never a form field, script execution identity or request parameter.
 if(!userKey||email!==Session.getEffectiveUser().getEmail().trim().toLowerCase())morvSharedError_();
 morvAccountRequire_('read',email,props.getProperty(MORV_ACCOUNT_POLICY_));
 const portal=props.getProperty(MORV_PORTAL_PROP_);
 if(!MORV_URL_.test(portal||''))morvSharedError_();
 const ticket=morvSharedToken_();
 morvSharedCache_().put('morv:ticket:'+ticket,JSON.stringify({email,userKey}),180);
 return portal+'#'+ticket;
}
function morvSharedRedeem_(ticket){
 const lock=LockService.getScriptLock();
 lock.waitLock(10000);
 try {
  const data=morvSharedRead_('morv:ticket:',ticket);
  morvAccountRequire_('read',data.email,morvSharedProps_().getProperty(MORV_ACCOUNT_POLICY_));
  const id=morvSharedToken_(),cache=morvSharedCache_();
  cache.remove('morv:ticket:'+ticket);
  cache.put('morv:session:'+id,JSON.stringify(data),7200);
  return id;
 } finally {lock.releaseLock();}
}
function morvSharedRequire_(operation,token){
 const data=morvSharedRead_('morv:session:',token);
 morvAccountRequire_(operation,data.email,morvSharedProps_().getProperty(MORV_ACCOUNT_POLICY_));
 return data.email;
}
