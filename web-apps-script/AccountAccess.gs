// Resolve approved accounts from deployment properties, not from source code.
const MORV_ACCOUNT_POLICY_='MORV_APPROVED_ACCOUNTS';
function morvAccountRole_(email,policy){
 if(typeof email!=='string'||!email)return null;
 const who=email.trim().toLowerCase();
 let users;
 try{users=JSON.parse(policy);}catch{return null;}
 if(!users||typeof users!=='object'||Array.isArray(users)||!Object.prototype.hasOwnProperty.call(users,who))return null;
 const role=users[who];
 return ['owner','operator','viewer'].includes(role)?role:null;
}
function morvAccountRequire_(operation,identity,policy){
 const role=morvAccountRole_(identity,policy);
 const can={owner:['read','preview','write','check'],operator:['read','preview','write','check'],viewer:['read']};
 if(!role||!can[role].includes(operation))throw Error('الحساب غير مصرح له بهذه العملية.');
 return role;
}
