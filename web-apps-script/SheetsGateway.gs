// Shared Apps Script lock and typed Sheets boundary for cash demo ledgers.
const LAB_TABS={Setup:901,Documents:902,Journal:903,Physical:904,Cost:905,Audit:906};
const LAB_HEAD={Setup:['Key','Value'],Documents:['Key','Digest','Amount','VAT'],Journal:['Key','Entry','Type','Line','Account','Debit','Credit'],
 Physical:['Key','Line','Lot','Delta'],Cost:['Key','Line','Layer','Quantity','Cost','Released'],Audit:['Key','EventIndex','Action']};
function labLocked_(fn){const lock=LockService.getScriptLock();lock.waitLock(25000);try{return fn(PropertiesService.getScriptProperties());}finally{lock.releaseLock();}}
function labCells_(tab,rows){
 return {appendCells:{sheetId:LAB_TABS[tab],fields:'userEnteredValue',rows:rows.map(r=>({values:r.map(v=>({
 userEnteredValue:typeof v==='number'?{numberValue:v}:{stringValue:String(v)}
 }))}))}};
}
function labRead_(id){
 const names=Object.keys(LAB_TABS);
 const reads=Sheets.Spreadsheets.Values.batchGet(id,{ranges:names.map(k=>k+'!A:G'),valueRenderOption:'UNFORMATTED_VALUE'}).valueRanges;
 const set={};names.forEach((k,i)=>set[k]=reads[i].values||[]);
 return set;
}
