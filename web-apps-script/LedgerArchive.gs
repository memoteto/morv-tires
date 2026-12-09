// Verifies and restores a portable cash-demo ledger into a separate workbook.
const LEDGER_ARCHIVE_SCHEMA_='morv-web:cash-demo:v1';
const LEDGER_ARCHIVE_MAX_={Setup:2,Documents:31,Journal:2000,Physical:10000,Cost:10000,Audit:2000};
function ledgerArchiveBody_(tag,rows){
 const body={schema:LEDGER_ARCHIVE_SCHEMA_,source:tag,tabs:{}};
 for(const tab of Object.keys(LAB_TABS)){
  const data=rows?.[tab];
  if(!Array.isArray(data)||data.length<1||data.length>LEDGER_ARCHIVE_MAX_[tab])throw Error('حجم أو بنية النسخة غير مقبولة: '+tab);
  body.tabs[tab]=data.map(row=>{
   if(!Array.isArray(row)||!row.length||row.length>7||
    row.some(x=>typeof x==='string'?x.length>50000:!Number.isSafeInteger(x)))throw Error('بيانات غير صالحة داخل النسخة: '+tab);
   return row.slice();
  });
 }
 return body;
}
function ledgerArchiveMake_(p){
 const book=posOpen_(p);
 if(!book.initialized)throw Error('لا يوجد دفتر مُهيّأ للنسخ.');
 if(p.getProperty(POS_PENDING))throw Error('طلب ترحيل غير محسوم؛ أوقف النسخ حتى المطابقة.');
 const body=ledgerArchiveBody_('cash-demo',book.rows);
 return {body,digest:posHash_(body),summary:{cash:book.cash,documents:book.docs.length}};
}
function ledgerArchiveCheck_(archive,expectedDigest){
 if(typeof expectedDigest!=='string'||!expectedDigest||archive?.body?.schema!==LEDGER_ARCHIVE_SCHEMA_||
    archive.body.source!=='cash-demo'||archive.digest!==expectedDigest)throw Error('هوية النسخة أو بصمتها لا تطابق السجل.');
 const body=ledgerArchiveBody_(archive.body.source,archive.body.tabs);
 if(posHash_(body)!==expectedDigest)throw Error('تغيّر محتوى النسخة أو تلف.');
 const replay=posReplay_(body.tabs);
 return {body,replay};
}
function ledgerArchiveNewBook_(rows,title,forbiddenIds){
 const request={properties:{title},sheets:Object.keys(LAB_TABS).map(tab=>({properties:{sheetId:LAB_TABS[tab],title:tab,gridProperties:{frozenRowCount:1}}}))};
 const id=Sheets.Spreadsheets.create(request).spreadsheetId;
 if(!id||forbiddenIds.includes(id))throw Error('وجهة النسخ ليست مستقلة.');
 Sheets.Spreadsheets.batchUpdate({requests:Object.keys(LAB_TABS).map(tab=>labCells_(tab,rows[tab]))},id);
 return id;
}
function ledgerArchiveInspectBook_(id,digest,backupReference){
 if(id===backupReference)throw Error('وجهة الاستعادة تطابق ملف النسخة.');
 const rows=labRead_(id);
 const {replay}=ledgerArchiveCheck_({body:ledgerArchiveBody_('cash-demo',rows),digest},digest);
 return {id,cash:replay.cash,documents:replay.docs.length,digest};
}
function ledgerArchiveDrive_(p){
 const archive=ledgerArchiveMake_(p);
 const id=ledgerArchiveNewBook_(archive.body.tabs,'مورف | نسخة احتياطية تجريبية '+posDay_(),[p.getProperty(POS_BOOK)]);
 return ledgerArchiveInspectBook_(id,archive.digest,p.getProperty(POS_BOOK));
}
function ledgerArchiveRestore_(p,backupId,expectedDigest){
 if(typeof backupId!=='string'||!backupId||backupId===p.getProperty(POS_BOOK))throw Error('اختَر نسخة منفصلة عن دفتر التشغيل.');
 if(p.getProperty(POS_PENDING))throw Error('طلب ترحيل غير محسوم؛ أوقف الاستعادة حتى المطابقة.');
 const rows=labRead_(backupId);
 const {body}=ledgerArchiveCheck_({body:ledgerArchiveBody_('cash-demo',rows),digest:expectedDigest},expectedDigest);
 const id=ledgerArchiveNewBook_(body.tabs,'مورف | اختبار استعادة معزول '+posDay_(),[backupId,p.getProperty(POS_BOOK)]);
 return ledgerArchiveInspectBook_(id,expectedDigest,backupId);
}
