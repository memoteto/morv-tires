// Ship in a pinned identity-only deployment: USER_ACCESSING, signed-in users, userinfo.email only.
function doGet(){
 let body;
 try {
  const route=morvSharedMint_();
  body='<h1>الدخول إلى مورف</h1><p>تم التحقق من حساب Google.</p><a target="_top" rel="noreferrer" href="'+route+'">افتح مورف</a>';
 }catch(_){body='<h1>حساب غير مصرح به</h1><p>اختَر حساب مورف أو حساب المحل المصرح به من Google ثم افتح رابط الدخول مجددًا.</p>';}
 return HtmlService.createHtmlOutput('<!doctype html><html lang="ar" dir="rtl"><meta name="viewport" content="width=device-width,initial-scale=1"><style>body{font:17px system-ui;background:#f1f4f8;color:#17233a;margin:0}main{max-width:550px;margin:10vh auto;padding:28px;background:white;border-radius:14px}a{display:inline-block;padding:12px 20px;margin-top:10px;background:#205ccc;color:white;border-radius:8px;text-decoration:none}</style><main>'+body+'</main></html>').setTitle('دخول مورف');
}
