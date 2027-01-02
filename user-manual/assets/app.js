"use strict";
const $=s=>document.querySelector(s),$$=s=>[...document.querySelectorAll(s)];
const norm=s=>s.normalize("NFKD").replace(/[ً-ٰٟـ]/g,"").replace(/[أإآٱ]/g,"ا").replace(/ى/g,"ي").replace(/ؤ/g,"و").replace(/ئ/g,"ي").replace(/ة/g,"ه").toLowerCase();
const pages=$$("section.page"),links=$$("nav a[data-p]");
const index=pages.map(p=>({id:p.id,title:p.dataset.title,text:norm(p.dataset.title+" "+p.textContent)}));
function show(id,jump){const p=document.getElementById(id)&&document.getElementById(id).classList.contains("page")?document.getElementById(id):pages[0];pages.forEach(x=>x.classList.toggle("on",x===p));links.forEach(a=>a.classList.toggle("on",a.dataset.p===p.id));document.title=p.dataset.title+" — دليل Morv Tires";if(jump!==false)window.scrollTo(0,0)}
function route(){let h;try{h=decodeURIComponent(location.hash.slice(1))}catch{h=""}const t=h&&document.getElementById(h),pg=t&&t.closest("section.page");if(!pg && location.hash){try{history.replaceState(null,"","#"+pages[0].id)}catch{location.hash=pages[0].id}}if(t&&pg&&t!==pg){show(pg.id,false);t.scrollIntoView();}else show(pg?pg.id:pages[0].id)}
addEventListener("hashchange",route);route();
$("#q").addEventListener("input",e=>{const r=$("#results");r.textContent="";const terms=norm(e.target.value).trim().split(/\s+/).filter(Boolean);if(!terms.length)return;const hits=index.filter(p=>terms.every(t=>p.text.includes(t))).sort((a,b)=>terms.filter(t=>norm(b.title).includes(t)).length-terms.filter(t=>norm(a.title).includes(t)).length).slice(0,25);if(!hits.length){r.textContent="لا توجد نتائج";return}for(const h of hits){const a=document.createElement("a");a.href="#"+h.id;a.textContent=h.title;r.append(a)}});
const root=document.documentElement;let th;try{th=localStorage.getItem("morv-manual-theme")}catch{}root.dataset.theme=th||(matchMedia("(prefers-color-scheme: dark)").matches?"dark":"light");
$("#theme").addEventListener("click",()=>{root.dataset.theme=root.dataset.theme==="dark"?"light":"dark";try{localStorage.setItem("morv-manual-theme",root.dataset.theme)}catch{}});
$("#print").addEventListener("click",()=>print());
$$("section.page").forEach((p,i)=>{const n=document.createElement("div");n.className="pgnav";const a=pages[i-1],b=pages[i+1];n.innerHTML=(a?`<a href="#${a.id}">→ ${a.dataset.title}</a>`:"<span></span>")+(b?`<a href="#${b.id}">${b.dataset.title} ←</a>`:"<span></span>");p.append(n)});

/* Shared offline learning controls. Existing content and evidence are retained. */
(function () {
  const key = "morv-manual-completed-v1";
  let completed = new Set();
  try { const saved = JSON.parse(localStorage.getItem(key) || "[]"); if (Array.isArray(saved)) completed = new Set(saved.filter(id => pages.some(p => p.id === id))); } catch {}
  const make = (tag, text, cls) => { const node = document.createElement(tag); if (text) node.textContent = text; if (cls) node.className = cls; return node; };
  const button = (text, action) => { const b = make("button", text); b.type = "button"; b.addEventListener("click", action); return b; };
  const progress = make("div", "", "learning-progress");
  const meter = make("progress"); meter.max = pages.length; meter.setAttribute("aria-label", "تقدم قراءة الدليل");
  const count = make("p"); count.setAttribute("aria-live", "polite");
  progress.append(make("strong", "مسار التعلم"), meter, count);
  document.querySelector("nav").prepend(progress);
  const marks = new Map();
  function refreshProgress() {
    meter.value = completed.size;
    count.textContent = "راجعت " + completed.size + " من " + pages.length + " درسًا";
    for (const [id, b] of marks) {
      const done = completed.has(id);
      b.textContent = done ? "إلغاء علامة المراجعة" : "أنهيت مراجعة هذا الدرس";
      b.setAttribute("aria-pressed", String(done));
    }
    for (const a of links) a.classList.toggle("reviewed", completed.has(a.dataset.p));
  }
  function save() { try { localStorage.setItem(key, JSON.stringify([...completed])); } catch {} refreshProgress(); }
  const reset = button("مسح تقدم القراءة", () => { if (confirm("هل تريد مسح علامات مراجعة الدروس؟")) { completed.clear(); save(); } });
  progress.append(reset);
  const speech = "speechSynthesis" in window && "SpeechSynthesisUtterance" in window ? window.speechSynthesis : null;
  const stop = () => { if (speech) speech.cancel(); };
  addEventListener("hashchange", stop);
  addEventListener("pagehide", stop);
  const current = () => pages.find(p => p.classList.contains("on"));
  const zoom = make("dialog", "", "learning-zoom");
  const zoomContent = make("div", "", "learning-zoom-content");
  const close = button("إغلاق الصورة", () => zoom.close());
  zoom.setAttribute("aria-label", "معاينة الصورة التوضيحية");
  zoom.append(close, zoomContent);
  document.body.append(zoom);
  let zoomOrigin = null;
  zoom.addEventListener("close", () => { zoomContent.textContent=""; if (zoomOrigin) zoomOrigin.focus(); zoomOrigin = null; });
  for (const p of pages) {
    const title = p.querySelector("h1");
    const content = p.textContent;
    // Navigation follows existing headings and explicitly ordered workflow steps.
    const targets = [...p.querySelectorAll("h2, ol.steps > li")];
    if (!targets.length && title) targets.push(title);
    const panel = make("div", "", "learning-panel");
    const toolbar = make("div", "", "learning-toolbar");
    const status = make("p", "", "learning-status");
    status.setAttribute("aria-live", "polite");
    let step = 0;
    const selection = make("select");
    selection.setAttribute("aria-label", "اختر خطوة أو موضوعًا في الدرس");
    targets.forEach((node, i) => {
      const label = node.textContent.trim().replace(/\s+/g, " ");
      const option = make("option", (i + 1) + ". " + (label.length > 95 ? label.slice(0, 95) + "…" : label));
      option.value = String(i);
      selection.append(option);
    });
    const previous = button("السابق", () => jump(step - 1));
    const next = button("التالي", () => jump(step + 1));
    function render() {
      selection.value = String(step);
      previous.disabled = step === 0;
      next.disabled = step >= targets.length - 1;
      status.textContent = "الموضوع " + (step + 1) + " من " + targets.length + " • اختر موضوعًا للانتقال إلى شرحه.";
    }
    function jump(i) {
      if (i < 0 || i >= targets.length) return;
      stop();
      targets.forEach(n => n.classList.remove("learning-focus"));
      step = i;
      targets[step].classList.add("learning-focus");
      targets[step].scrollIntoView({block: "center"});
      render();
    }
    selection.addEventListener("change", () => jump(Number(selection.value)));
    toolbar.append(previous, selection, next);
    const speechStatus = make("p", "", "learning-status");
    speechStatus.setAttribute("aria-live", "polite");
    const read = button("استمع إلى الدرس", () => {
      if (current() !== p) return;
      const voice = speech && speech.getVoices().find(v => v.localService && /^ar(?:-|_|$)/i.test(v.lang));
      if (!voice) { speechStatus.textContent = "لا يوجد صوت عربي محلي متاح في هذا المتصفح. يمكنك متابعة النص والصور دون إنترنت."; return; }
      stop();
      // Read original instructional text, not search or learning controls.
      const message = new SpeechSynthesisUtterance(content.replace(/\s+/g, " ").trim());
      message.lang = voice.lang; message.voice = voice; message.rate = 0.9;
      message.onend = () => { speechStatus.textContent = "انتهت القراءة الصوتية."; };
      message.onerror = () => { speechStatus.textContent = "توقفت القراءة الصوتية؛ تابع من النص."; };
      speechStatus.textContent = "قراءة عربية بصوت الجهاز المحلي.";
      speech.speak(message);
    });
    read.disabled = !speech;
    const halt = button("إيقاف الصوت", () => { stop(); speechStatus.textContent = "توقفت القراءة."; });
    halt.disabled = !speech;
    if (!speech) speechStatus.textContent = "القراءة الصوتية غير مدعومة في هذا المتصفح.";
    const mark = button("", () => { if (completed.has(p.id)) completed.delete(p.id); else completed.add(p.id); save(); });
    marks.set(p.id, mark);
    const actions = make("div", "", "learning-toolbar");
    actions.append(read, halt, mark);
    panel.append(make("strong", "تعلّم بالخطوات"), toolbar, status, actions, speechStatus,
      make("p", p.querySelector(".shot") ? "اضغط «تكبير الصورة» لرؤية التفاصيل والأسهم الموجودة." : "هذا الدرس نصي حاليًا؛ لا تتوفر له لقطة موثقة بعد.", "learning-status"),
      make("p", "علامة المراجعة للتقدم الشخصي، وليست إثباتًا لإتقان العملية أو تنفيذها في البرنامج.", "learning-status"));
    title.after(panel);
    render();
    for (const figure of p.querySelectorAll("figure.shot")) {
      if (typeof zoom.showModal !== "function") continue;
      const source = figure.closest(".guide-annotated") || figure;
      const b = button("تكبير الصورة", () => {
        if (zoom.open) return;
        const copy = source.cloneNode(true);
        copy.querySelectorAll("[id]").forEach(n => n.removeAttribute("id"));
        zoomContent.textContent=""; zoomContent.append(copy);
        zoomOrigin = b;
        zoom.showModal();
      });
      b.className = "learning-image-button";
      source.after(b);
    }
  }
  // Explicit educational examples from the opening-balances and partners lessons.
  const quizzes = [
    {id:"start", title:"تأكد من فهم الرصيد الافتتاحي", question:"بدأ المحل بنقد 50,000 ومخزون 50,000 جنيه بلا ديون. كم رأس المال؟", options:["50,000","100,000","150,000"], correct:1, explanation:"100,000 جنيه = النقد + المخزون؛ لا تُسجّل البضاعة الافتتاحية مرة أخرى كشراء جديد."},
    {id:"13a-partners", title:"تدريب على توزيع الأرباح", question:"إذا كان الربح القابل للتوزيع 6,000 جنيه، ونصيب أحمد 60%، فكم حصته؟", options:["2,400","3,600","6,000"], correct:1, explanation:"6,000 × 60% = 3,600 جنيه. اعتماد الحصة لا يعني دفعها نقدًا."}
  ];
  for (const q of quizzes) {
    const p = pages.find(x => x.id === q.id);
    if (!p) continue;
    const box = make("fieldset", "", "learning-quiz");
    box.append(make("legend", q.title), make("p", q.question));
    const answer = make("p"); answer.setAttribute("aria-live", "polite");
    const choices = make("div", "", "learning-toolbar");
    q.options.forEach((option, i) => choices.append(button(option, () => {
      answer.textContent = i === q.correct ? "صحيح. " + q.explanation : "حاول مرة أخرى وراجع المثال في الدرس.";
    })));
    box.append(choices, answer);
    const stamp = p.querySelector(".stamp");
    if (stamp) stamp.before(box); else p.append(box);
  }
  function openNavGroup() { const p = current(); const a = p && links.find(a => a.dataset.p === p.id); if (a) { const group = a.closest("details"); if (group) group.open = true; } }
  addEventListener("hashchange", openNavGroup);
  openNavGroup();
  refreshProgress();
})();

/* Shared practical training. Educational simulations never access shop data. */
(function () {
  const paths = [["1. تأسيس المحل",["installation","first-setup","13a-partners","items","customers","suppliers","opening-balances"]],["2. تجهيز البضاعة",["items","dot-lots","rfq-requests","purchase-invoice","purchase-return","29i-costing"]],["3. البيع والعمل اليومي",["pos-sale","28a-sale-return","28b-sale-quote","28c-deposits","r-daily_sales"]],["4. التقسيط",["installment-contract","29a-installment-collect","r-aging","r-installment_expected","r-installment_interest"]],["5. الخزينة والمخزون",["29b-treasury-movements","29c-cash-closing","29d-safe-count","29e-bank-reconciliation","29f-stock-adjustment","29g-defective"]],["6. المحاسبة والتقارير والأرباح",["29q-accounting","29r-report-reading","reports-chooser","r-trial","r-income","r-balance_sheet","29k-period-lock","29l-profit","29m-full-cycle"]],["7. إدارة البرنامج وحل المشكلات",["login-users","permissions","settings-map","13b-print-messages","13c-notifications","backup","license","29o-errors"]]];
  const quizzes = [["items","هل تعريف صنف جديد يضيف كمية فعلية؟","لا، تحتاج إلى حركة مخزون صحيحة.","نعم، حسب سعر البيع.","نعم، وحدة واحدة تلقائيًا.","تعريف الصنف يحدد بياناته؛ الكمية تأتي من مستند مخزون."],["opening-balances","بضاعة موجودة قبل بداية التشغيل وأُثبتت افتتاحيًا. ماذا تفعل؟","لا تسجلها مرة أخرى كشراء جديد.","سجلها كشراء جديد أيضًا.","سجلها بسعر البيع.","منع التكرار يحافظ على المخزون والحسابات."],["purchase-invoice","شراء آجل بـ20,000 بلا ضريبة. ما أثره؟","زيادة المخزون والموردين 20,000.","زيادة الإيراد 20,000.","زيادة الصندوق 20,000.","الشراء الآجل يزيد الأصل والالتزام، ولا يضيف نقدًا."],["pos-sale","بيع آجل بـ30,000 وتكلفته 18,000. كم مجمل الربح؟","12,000","30,000","18,000","مجمل الربح = الإيراد ناقص التكلفة، قبل المصروفات."],["28c-deposits","تحصيل دين سابق بـ4,000: هل هو بيع جديد؟","لا، يخفض المديونية ويزيد النقد.","نعم، يزيد المبيعات.","لا، يخفض المخزون.","التحصيل لا يكرر الإيراد المثبت سابقًا."],["29a-installment-collect","قسط مستحق 1,150 ودفع العميل 500. ماذا تسجل؟","500؛ يبقى 650 من القسط.","1,150 كاملًا.","650 باعتبارها المقبوض.","سجل ما استلمته فعليًا، ثم راجع توزيع التحصيل."],["installment-contract","سعر 8,400 ومقدم 1,000. ما أصل التمويل؟","7,400","8,400","9,400","الأصل الممول هو السعر بعد خصم المقدم، قبل الفوائد."],["29b-treasury-movements","تحويل 5,000 من الصندوق للبنك. ما أثره على الربح؟","صفر في مثال بلا رسوم.","زيادة 5,000.","نقص 5,000.","التحويل بين أصلين ليس إيرادًا ولا مصروفًا."],["29c-cash-closing","النقد الفعلي أقل من الدفتري. ماذا تفعل؟","تحقق من الفرق وسجل الجرد الحقيقي.","غير المبيعات لتصفير الفرق.","أدخل مبلغًا وهميًا.","لا تخفِ العجز؛ اتبع إجراء الإقفال المعتمد."],["29f-stock-adjustment","الجرد الفعلي أقل من الدفاتر. ما الخطوة الآمنة؟","تحقق من الصنف والدفعة والحركات قبل التسوية.","أنشئ بيعًا وهميًا.","عدّل قاعدة البيانات.","تسوية موثقة بعد التحقيق تحافظ على أثر المراجعة."],["29i-costing","10 وحدات بـ2,000 ثم 10 بـ2,200. تكلفة 12 وحدة وفق الأقدم أولًا؟","24,400","26,400","25,200","10 × 2,000 + 2 × 2,200 = 24,400."],["29k-period-lock","ظهرت موانع للقفل. ماذا تفعل؟","عالج أسباب الموانع وفق المستندات والصلاحيات.","غيّر تاريخ الحركات عشوائيًا.","تجاوز الحماية.","القفل ليس بديلًا عن المطابقة ومعالجة العمليات الناقصة."],["29l-profit","اعتماد حصة شريك 3,600 دون سحب. ما أثره على النقد؟","صفر","نقص 3,600","زيادة 3,600","اعتماد التوزيع يختلف عن دفع الحصة."],["29o-errors","ظهر خطأ بعد اعتماد فاتورة. ما أول إجراء؟","ابحث عن المستند وتحقق من حالة الترحيل.","اضغط اعتماد مرة أخرى فورًا.","احذف قاعدة البيانات.","قد يكون الترحيل نجح وفشل العرض؛ لا تكرر العملية."],["backup","قبل الاستعادة على جهاز يستخدم بيانات حقيقية؟","تحقق من نسخة آمنة ومن ملف الاستعادة وكلمة المرور.","احذف البيانات أولًا.","استعد أي ملف متاح.","احمِ البيانات الأصلية ولا تستبدلها بملف غير متحقق."],["permissions","لا تملك صلاحية عملية. ما الحل؟","اطلب الصلاحية المناسبة من المسؤول.","استخدم حسابًا مشتركًا دون إذن.","عدّل قاعدة البيانات.","الصلاحيات تحمي العمليات ولا ينبغي تجاوزها."],["29q-accounting","أصول 320,000 والتزامات 70,000. ما حقوق الملكية؟","250,000","390,000","70,000","حقوق الملكية = الأصول ناقص الالتزامات."]];
  const reportGoals = {"income":"معرفة نتيجة النشاط من الإيرادات والتكاليف والمصروفات","balance_sheet":"معرفة الأصول والالتزامات وحقوق الملكية في تاريخ محدد","cash_flow":"فهم حركة النقد ومصادره واستخداماته","trial":"مراجعة أرصدة الحسابات وتوازن المدين والدائن","journal":"تتبع القيود ومصادرها","ledger":"تتبع حركات الحساب ورصيده","partner":"متابعة حركات الشريك ورصيده","suspended":"متابعة الأرصدة المعلقة التي تحتاج مراجعة","vat":"مراجعة أرقام ضريبة القيمة المضافة","vat_differences":"البحث عن تفاصيل فروق الضريبة","partner_distributions":"مراجعة مبالغ توزيع الأرباح على الشركاء","daily_sales":"متابعة ملخص المبيعات اليومي","sales_profit":"مراجعة المبيعات وربحية الأصناف","top_items":"معرفة الأصناف الأكثر مبيعًا","returns":"متابعة مرتجعات البيع","purchases":"تحليل المشتريات حسب المورد والصنف","purchase_returns":"متابعة مرتجعات الشراء","supplier_performance":"مراجعة أداء الموردين","stock_valuation":"مراجعة قيمة المخزون بالتكلفة","reorder_level":"متابعة الأصناف عند حد إعادة الطلب","slow_moving":"معرفة الأصناف بطيئة الحركة","dot_ages":"مراجعة أعمار دفعات الإطارات حسب DOT","inventory_turnover":"تحليل دوران المخزون","count_variances":"مراجعة فروقات الجرد","item_card":"تتبع حركات صنف","credit_aging":"متابعة أعمار مديونية البيع الآجل","aging":"متابعة أعمار مديونية التقسيط","installment_expected":"متابعة التحصيل المتوقع للأقساط","installment_efficiency":"مراجعة كفاءة التحصيل","installment_late":"متابعة العقود المتأخرة","installment_interest":"متابعة الفوائد غير المعترف بها","deposit_balances":"معرفة أرصدة عربون العملاء","suppliers":"معرفة أرصدة الموردين","supplier_aging":"مراجعة أعمار مستحقات الموردين","collections":"متابعة المقبوضات","expenses":"تحليل المصروفات حسب البند","cash_count_history":"مراجعة سجل إقفال الصندوق وجرد الخزنة","bank_reconciliations":"متابعة سجل المطابقات البنكية"};
  const make = (tag, value, cls) => { const n=document.createElement(tag); if(value) n.textContent=value; if(cls) n.className=cls; return n; };
  const page = id => document.getElementById(id);
  const place = (p,n) => p.querySelector(".stamp").before(n);
  const link = id => { const a=make("a",page(id).dataset.title); a.href="#"+id; return a; };
  const start=page("start"), hub=make("section","","practice-hub");
  hub.append(make("h2","اختر مسار التدريب المناسب لك"),make("p","ابدأ بالمسار الذي تحتاجه. هذه روابط للدروس الأصلية؛ نفّذ التمارين في محل تجريبي فقط."));
  const grid=make("div","","practice-paths");
  for(const [title,sequence] of paths) {
    const d=make("details","","practice-path");
    d.append(make("summary",title));
    const ol=make("ol");
    for(const id of sequence) {const li=make("li");li.append(link(id));ol.append(li);}
    d.append(ol);grid.append(d);
  }
  hub.append(grid);start.querySelector(".learning-panel").after(hub);
  function quiz(id,question,correct,wrong1,wrong2,explanation) {
    const p=page(id), box=make("fieldset","","learning-quiz practice-quiz");
    box.append(make("legend","اختبر فهمك"),make("p",question));
    const choices=make("div","","practice-choices"), result=make("p","","practice-result");
    result.setAttribute("aria-live","polite");
    const options=[correct,wrong1,wrong2], shift=(id.length+question.length)%3;
    for(let i=0;i<3;i++){
      const value=options[(i+shift)%3], b=make("button",value);
      b.type="button";
      b.addEventListener("click",()=>{
        result.dataset.state=value===correct?"ok":"retry";
        result.textContent=(value===correct?"إجابة صحيحة. ":"ليست الإجابة الصحيحة. ")+explanation;
      });
      choices.append(b);
    }
    box.append(choices,result);place(p,box);
  }
  for(const args of quizzes) quiz(...args);
  const reportKeys=Object.keys(reportGoals);
  for(let i=0;i<reportKeys.length;i++){
    const key=reportKeys[i], id="r-"+key;
    const wrong=[reportKeys[(i+13)%reportKeys.length],reportKeys[(i+25)%reportKeys.length]];
    quiz(id,"ما السؤال الذي يساعدك هذا التقرير على الإجابة عنه؟",reportGoals[key],reportGoals[wrong[0]],reportGoals[wrong[1]],"الغرض: "+reportGoals[key]+". راجع الفترة والمرشحات ثم طابق الرقم بمصدره.");
  }
  // Currency is parsed as integer cents, never binary floating-point input.
  const digits=s=>s.replace(/[٠-٩۰-۹]/g,c=>String(c.charCodeAt(0)%16)).replace("٫",".");
  function cents(raw) {
    raw=digits(raw);
    if(!/^\d{1,7}(\.\d{1,2})?$/.test(raw)) return null;
    const [whole,part=""]=raw.split(".");
    return Number(whole)*100+Number(part.padEnd(2,"0"));
  }
  function integer(raw){return /^\d{1,5}$/.test(raw)?Number(raw):null;}
  function money(n){return (n/100).toLocaleString("en-US",{minimumFractionDigits:2,maximumFractionDigits:2})+" جنيه";}
  function sim(id,title,description,fields,calculate) {
    const box=make("section","","practice-sim");
    box.append(make("h2",title),make("p",description),make("p","محاكاة حسابية تعليمية فقط؛ لا ترحّل مستندًا ولا تحاكي كل ضوابط Morv Tires.","note"));
    const form=make("form","","practice-inputs"), inputs=[];
    for(const [label,initial,kind] of fields){
      const l=make("label",label), input=make("input");
      input.type="text";input.inputMode=kind==="m"?"decimal":"numeric";input.dir="ltr";input.value=initial;input.required=true;
      l.append(input);form.append(l);inputs.push([input,kind]);
    }
    const result=make("div","","practice-result");result.setAttribute("aria-live","polite");
    function refresh(){
      const values=inputs.map(([input,kind])=>kind==="m"?cents(input.value):integer(digits(input.value)));
      result.textContent="";
      if(values.some(v=>v===null)){result.append(make("p","أدخل أرقامًا موجبة أو صفرًا، وبحد أقصى منزلتين عشريتين للمبالغ."));return;}
      const lines=calculate(...values);
      for(const [name,value] of lines){const line=make("p");line.append(make("strong",name+"："),document.createTextNode(value));result.append(line);}
    }
    form.addEventListener("submit",e=>e.preventDefault());form.addEventListener("input",refresh);
    box.append(form,result);place(page(id),box);refresh();
  }
  sim("opening-balances","جرّب توازن الأرصدة","افترض عدم وجود حسابات أخرى.",[["نقد","50000","m"],["مخزون","200000","m"],["بنك","30000","m"],["عملاء","40000","m"],["موردون","70000","m"],["حقوق الملكية المدخلة","250000","m"]],(cash,stock,bank,ar,ap,equity)=>{const assets=cash+stock+bank+ar;return [["الأصول",money(assets)],["حقوق الملكية اللازمة",money(assets-ap)],["الفرق",money(assets-ap-equity)],["المراجعة",assets===ap+equity?"متوازن حسابيًا؛ طابق المستندات قبل الاعتماد.":"غير متوازن؛ راجع الأرقام الحقيقية ولا تضف حسابًا وهميًا."]];});
  sim("pos-sale","جرّب أثر البيع والتحصيل","بيع واحد بلا ضريبة أو خصم، وتحصيل من نفس الفاتورة.",[["إيراد البيع","30000","m"],["تكلفة البضاعة","18000","m"],["المقبوض","10000","m"]],(sales,cost,received)=>received>sales?[["تنبيه","المقبوض أكبر من البيع في هذا المثال."]]:[["مجمل الربح",money(sales-cost)],["المديونية المتبقية",money(sales-received)],["زيادة النقد",money(received)],["انخفاض المخزون",money(cost)]]);
  sim("29i-costing","جرّب تكلفة الأقدم أولًا","دفعتان محاسبيتان؛ الأولى أقدم. لا يشمل النموذج اختيار DOT أو تكاليفًا إضافية.",[["كمية الأولى","10","n"],["تكلفة وحدة الأولى","2000","m"],["كمية الثانية","10","n"],["تكلفة وحدة الثانية","2200","m"],["كمية البيع","12","n"]],(q1,c1,q2,c2,sold)=>{if(sold>q1+q2)return [["تنبيه","الكمية المطلوبة أكبر من المتاح."]];const a=Math.min(sold,q1),b=sold-a,cost=a*c1+b*c2;return [["تكلفة البيع",money(cost)],["المخزون الباقي",money(q1*c1+q2*c2-cost)],["الكمية الباقية",String(q1+q2-sold)]];});
  sim("installment-contract","جرّب حساب المبلغ الممول","فائدة ثابتة على كامل الأصل، دون ضريبة فوائد أو رسوم. النسبة ليست معدلًا سنويًا.",[["سعر البيع","8400","m"],["المقدم","1000","m"],["نسبة الفائدة الكلية %","15","n"],["عدد الأقساط","6","n"]],(sale,down,rate,months)=>{if(down>=sale||months<1||months>120||rate>100)return [["تنبيه","راجع المقدم وعدد الأقساط والنسبة ضمن حدود هذا التمرين."]];const principal=sale-down,interest=Math.round(principal*rate/100),total=principal+interest,regular=Math.floor(total/months);return [["الأصل الممول",money(principal)],["إجمالي الفائدة",money(interest)],["مجموع الأقساط",money(total)],["قسط تقريبي",money(regular)],["آخر قسط تقريبي",money(total-regular*(months-1))],["تنبيه","هذا ليس جدول EIR أو طريقة التقريب المعتمدة في البرنامج؛ راجع معاينة العقد."]];});
  sim("29l-profit","جرّب توزيع الأرباح","ربح موجب بلا خسائر أو توزيعات سابقة أو موانع. نسب الشريكين مجموعها 100%.",[["صافي الربح","10000","m"],["الاحتياطي %","10","n"],["التوزيع المطلوب","6000","m"],["حصة أحمد %","60","n"]],(profit,reserve,distribution,share)=>{if(reserve>100||share<1||share>99)return [["تنبيه","الاحتياطي من 0 إلى 100، وحصتا الشريكين موجبتان."]];const cap=profit-Math.round(profit*reserve/100);if(distribution>cap)return [["الحد النظري",money(cap)],["تنبيه","المبلغ يتجاوز الحد النظري."]];const a=Math.round(distribution*share/100);return [["الحد النظري",money(cap)],["أحمد",money(a)],["محمود",money(distribution-a)],["غير موزع",money(profit-distribution)],["الأثر النقدي للاعتماد",money(0)]];});
  function exercise(id,title,task,fields,check){
    const box=make("section","","practice-sim lab"),form=make("form","","practice-inputs");
    const reply=make("p","","practice-result");reply.setAttribute("role","status");
    const inputs=fields.map(([name,value,mode])=>{
      const label=make("label",name),i=make("input");
      i.defaultValue=value;i.inputMode=mode||"decimal";i.autocomplete="off";i.dir="auto";
      label.append(i);form.append(label);return i;
    });
    const submit=make("button","تحقق من إجابتي"),reset=make("button","ابدأ من جديد");
    reset.type="reset";form.append(submit,reset);
    form.oninput=form.onreset=()=>{reply.textContent="";delete box.dataset.correct;};
    form.onsubmit=e=>{
      e.preventDefault();
      const [pass,why]=check(...inputs.map(i=>digits(i.value.trim())));
      reply.textContent=(pass?"أحسنت. ":"حاول مرة أخرى. ")+why;
      box.dataset.correct=String(pass);
    };
    box.append(make("h2",title),make("p",task),form,reply,make("small","تدريب فقط. استخدم بيانات وهمية، ولا تُحفظ إجاباتك في البرنامج."));
    const p=page(id);(p.querySelector("figure")?.closest(".guide-annotated")||p.querySelector("figure")||p.querySelector("h1")).after(box);
  }
  exercise("customers","أنشئ بطاقة عميل تجريبية","أدخل اسمًا وهميًا ورقمًا يبدأ بـ 01 من 11 رقمًا. الرقم 01000000000 مستخدم في هذا التدريب.",[["اسم العميل","","text"],["الموبايل","","tel"]],(name,phone)=>{
    phone=phone.replace(/[ -]/g,"");
    if(!name)return [false,"اسم العميل مطلوب."];
    if(!/^01[0-9]{9}$/.test(phone))return [false,"رقم الموبايل 11 رقمًا يبدأ بـ 01."];
    if(phone==="01000000000")return [false,"الرقم مسجّل. ابحث به وافتح البطاقة الموجودة بدل تكرارها."];
    return [true,"بطاقة تدريبية باسم "+name+"، فرد بسعر قطاعي. في البرنامج اضغط حفظ ثم ابحث بالرقم وافتح الحساب ← كشف الحساب. لا يظهر دين جديد من مجرد تسجيل البطاقة."];
  });
  function challenge(id,title,task,fields,answer,compute,why){
    exercise(id,title,task,[...fields,[answer,""]],(...raw)=>{
      const a=raw.map(cents),guess=a.pop();
      if(a.includes(null)||guess===null)return [false,"اكتب مبلغًا غير سالب دون فواصل الآلاف، وبحد أقصى منزلتين عشريتين."];
      const expected=compute(...a);
      if(expected<0)return [false,"تجاوزت الخصومات أو الالتزامات القيمة المتاحة. في هذا التمرين اختر قيمًا لا تعطي نتيجة سالبة."];
      return [guess===expected,why+" "+(guess===expected?money(expected):"راجع ترتيب الجمع والطرح.")];
    });
  }
  challenge("opening-balances","احسب رأس مال محل قائم","لا توجد أصول أو ديون أخرى في هذا التمرين المستقل.",[["النقد","50000"],["المخزون بالتكلفة","200000"],["ديون للموردين","70000"]],"رأس المال بالجنيه",(a,b,c)=>a+b-c,"اجمع النقد والمخزون ثم اطرح ديون الموردين.");
  challenge("purchase-invoice","كم بقي للمورد؟","في دورة المحل اشترينا بالأجل. غيّر المدفوع لتجربة أثره.",[["قيمة الشراء","111000"],["المسدّد","30000"],["مرتجع للمورد","4650"]],"المتبقي للمورد",(a,b,c)=>a-b-c,"اطرح السداد والمرتجع من المشتريات.");
  challenge("29m-full-cycle","من الفاتورة إلى التحصيل","بعت إطارين بالأجل. احسب الدين بعد تسجيل سند القبض.",[["قيمة البيع","6000"],["المقبوض","4000"]],"المتبقي على العميل",(a,b)=>a-b,"التحصيل يخفض الدين ولا يضيف بيعًا جديدًا.");
  challenge("r-income","هل ربح المحل؟","ابدأ من مجمل الربح بعد خصم التكلفة، ثم راجع النتيجة أسفل الجدول.",[["مجمل الربح","10204.94"],["المصروفات","3975"]],"صافي الربح",(a,b)=>a-b,"اطرح المصروفات من مجمل الربح. قارن الناتج بسطر صافي النتيجة.");
  challenge("r-cash_flow","طابق السيولة","في هذا المثال لا توجد محافظ أو حسابات نقدية أخرى.",[["الصندوق","43800"],["البنك","9950"]],"النقد في نهاية الفترة",(a,b)=>a+b,"اجمع الصندوق والبنك دون إضافة التحويل بينهما.");
  challenge("r-balance_sheet","راجع الأصول","الذمم تشمل البيع الآجل والتقسيط في هذه الدورة.",[["النقد والبنك","53750"],["الذمم","10510"],["المخزون","70350"]],"إجمالي الأصول",(a,b,c)=>a+b+c,"طابق الإجمالي مع الالتزامات وحقوق الملكية.");
})();

/* Shared illustrated coach. Screenshot positions are historical, not current application validation. */
(function(){
const data={
 "c8b19794": [
  [
   0.72,
   0.22,
   "الإجراءات السريعة",
   "ابدأ من الاختصارات بعد اختيار العملية الصحيحة."
  ],
  [
   0.45,
   0.4,
   "البطاقات",
   "اقرأ ملخص النشاط وافتح التقرير المناسب للتحقق."
  ]
 ],
 "5de9fc4f": [
  [
   0.45,
   0.4,
   "المستخدم",
   "اختر حسابك المصرح به."
  ],
  [
   0.45,
   0.56,
   "كلمة المرور",
   "أدخل كلمة مرورك دون مشاركتها."
  ],
  [
   0.45,
   0.77,
   "دخول",
   "افتح البرنامج بعد التأكد من الحساب."
  ]
 ],
 "67b9bdac": [
  [
   0.065,
   0.13,
   "مورد جديد",
   "ابحث عن المورد أولًا لتجنب التكرار، ثم افتح نموذج الإضافة."
  ],
  [
   0.55,
   0.33,
   "قائمة الموردين",
   "اختر الصف لمراجعة بطاقة المورد وحسابه."
  ]
 ],
 "7550fb6b": [
  [
   0.74,
   0.24,
   "اسم العميل",
   "اكتب أحمد علي حسن مثلًا حتى تميّزه عن عميل آخر."
  ],
  [
   0.31,
   0.24,
   "رقم الموبايل",
   "اكتب 11 رقمًا تبدأ بـ 01 وابحث بالرقم قبل إنشاء بطاقة أخرى."
  ],
  [
   0.76,
   0.35,
   "فئة السعر",
   "اختر قطاعي في التمرين. تغيير السعر يحتاج صلاحية."
  ],
  [
   0.31,
   0.35,
   "نوع العميل",
   "اختر فردًا في هذا المثال."
  ],
  [
   0.92,
   0.41,
   "واتساب",
   "لا تفعّل التواصل دون موافقة العميل."
  ],
  [
   0.43,
   0.5,
   "البريد الإلكتروني",
   "اتركه فارغًا إن لم يقدّمه العميل."
  ],
  [
   0.91,
   0.55,
   "موافقة البريد",
   "تحقق من موافقته قبل إرسال المستندات."
  ],
  [
   0.61,
   0.64,
   "العنوان",
   "اكتب عنوان التسليم إن احتجت إليه."
  ],
  [
   0.31,
   0.75,
   "ملاحظات",
   "سجّل تنبيهًا مختصرًا مثل الاتصال قبل التسليم."
  ],
  [
   0.34,
   0.84,
   "إضافة مركبة",
   "أدخل الماركة والموديل واللوحة إن توفرت."
  ],
  [
   0.92,
   0.95,
   "حفظ",
   "ابحث بالرقم ثم افتح الحساب واختر كشف الحساب."
  ]
 ],
 "63244856": [
  [
   0.85,
   0.15,
   "نوع الصنف",
   "اختر إطارًا لتظهر خصائصه."
  ],
  [
   0.93,
   0.95,
   "حفظ",
   "ابحث عن الصنف بالمقاس للتأكد من ظهوره مرة واحدة."
  ]
 ],
 "1d655932": [
  [
   0.63,
   0.2,
   "الدفعات",
   "راجع دفعات DOT للصنف."
  ],
  [
   0.5,
   0.37,
   "بيانات الدفعات",
   "راجع الكمية والرمز والتكلفة وفق المستند."
  ]
 ],
 "94d84f2b": [
  [
   0.72,
   0.17,
   "بيانات الرصيد",
   "حدد نوع الرصيد قبل إدخال قيمته."
  ],
  [
   0.88,
   0.36,
   "إضافة السطر",
   "راجع السطر في الجدول قبل الاعتماد."
  ]
 ],
 "e855c256": [
  [
   0.12,
   0.19,
   "فاتورة بيع جديدة",
   "ابدأ فاتورة واحدة للعملية."
  ],
  [
   0.6,
   0.37,
   "الفواتير",
   "ابحث عن رقم الفاتورة بعد الحفظ قبل تكرار البيع."
  ]
 ],
 "1d17475c": [
  [
   0.75,
   0.48,
   "حساب القبض",
   "حدد مكان النقد الحقيقي."
  ],
  [
   0.26,
   0.64,
   "المبلغ",
   "أدخل المقبوض فعلًا؛ العربون ليس إيراد بيع."
  ],
  [
   0.88,
   0.94,
   "إيداع العربون",
   "راجع العميل والمبلغ قبل التسجيل."
  ]
 ],
 "662a1a4e": [
  [
   0.38,
   0.36,
   "التاريخ",
   "حدد تاريخ الإقفال الحقيقي."
  ],
  [
   0.38,
   0.54,
   "النقد الفعلي",
   "أدخل المبلغ بعد العد لا الرصيد الدفتري."
  ],
  [
   0.87,
   0.94,
   "الإقفال",
   "راجع الفرق وسببه قبل الإقفال."
  ]
 ],
 "1d98ce03": [
  [
   0.39,
   0.37,
   "التاريخ",
   "راجع تاريخ الجرد."
  ],
  [
   0.39,
   0.59,
   "المبلغ الفعلي",
   "أدخل النقد المعدود في الخزنة."
  ],
  [
   0.87,
   0.94,
   "حفظ الجرد",
   "راجع نتيجة المطابقة."
  ]
 ],
 "b33eec2b": [
  [
   0.39,
   0.32,
   "الحساب",
   "حدد الحساب البنكي المقصود."
  ],
  [
   0.39,
   0.57,
   "رصيد الكشف",
   "أدخل الرصيد من كشف البنك."
  ],
  [
   0.87,
   0.94,
   "المطابقة",
   "راجع الرسوم والفرق قبل الحفظ."
  ]
 ],
 "f070ea04": [
  [
   0.72,
   0.24,
   "بيانات التسوية",
   "حدد الصنف والدفعة وتاريخ الجرد."
  ],
  [
   0.72,
   0.43,
   "إضافة البند",
   "أضف الفرق الذي ثبت بالجرد."
  ],
  [
   0.92,
   0.95,
   "اعتماد التسوية",
   "راجع أثر الكمية والتكلفة."
  ]
 ],
 "df491fbf": [
  [
   0.66,
   0.2,
   "المخزون المعيب",
   "افتح القسم المناسب للمخزون غير السليم."
  ],
  [
   0.51,
   0.47,
   "بيانات الأصناف",
   "راجع الحالة والكمية والقيمة قبل القرار."
  ]
 ],
 "c266951c": [
  [
   0.38,
   0.2,
   "نوع الحركة",
   "راجع نوع تسوية الضريبة والفترة."
  ],
  [
   0.38,
   0.56,
   "المبلغ",
   "طابق الأرقام مع التقرير والمستندات."
  ],
  [
   0.87,
   0.94,
   "التسجيل",
   "لا تسجل تسوية تخمينية."
  ]
 ],
 "dee56755": [
  [
   0.41,
   0.42,
   "القفل حتى تاريخ",
   "حدد نهاية الفترة المطلوب قفلها."
  ],
  [
   0.41,
   0.69,
   "المراجعة",
   "عالج الموانع قبل القفل."
  ],
  [
   0.87,
   0.94,
   "قفل الفترة",
   "لا تتجاوز الحماية بتغيير تاريخ المستند."
  ]
 ],
 "e9bde9ca": [
  [
   0.4,
   0.45,
   "الفترة",
   "راجع الفترة المقفلة المختارة."
  ],
  [
   0.4,
   0.66,
   "المبلغ",
   "راجع المبلغ القابل للتوزيع والحصص وفق المعاينة."
  ],
  [
   0.87,
   0.94,
   "اعتماد التوزيع",
   "التوزيع لا يعني دفع النقد."
  ]
 ],
 "a50c802b": [
  [
   0.63,
   0.24,
   "بيانات المحل",
   "طابق الاسم مع ما تريد طباعته على الفاتورة."
  ],
  [
   0.74,
   0.94,
   "حفظ",
   "بعد الحفظ افتح البيانات ثانية وتأكد أن الاسم والهاتف صحيحان."
  ]
 ],
 "a6442176": [
  [
   0.54,
   0.49,
   "المراجعة",
   "طابق السطور مع الجرد وكشوف الحساب."
  ],
  [
   0.88,
   0.95,
   "اعتماد الأرصدة",
   "لا تعتمد قبل تساوي الجانبين ومراجعة كل رصيد."
  ]
 ],
 "5c07d577": [
  [
   0.7,
   0.18,
   "حالة الأرصدة",
   "اقرأ هل سبق إدخالها كي لا تكررها."
  ],
  [
   0.72,
   0.83,
   "إدخال الأرصدة",
   "جهّز كشف النقد والمخزون والديون أولًا."
  ]
 ],
 "7a31985b": [
  [
   0.74,
   0.14,
   "مستخدم جديد",
   "أنشئ حسابًا منفصلًا لكل موظف."
  ],
  [
   0.48,
   0.35,
   "الصلاحيات",
   "حدد ما يحتاجه الموظف فقط وراجع حسابه بعد الحفظ."
  ]
 ],
 "97252869": [
  [
   0.64,
   0.29,
   "الإعدادات العامة",
   "ابدأ ببيانات المحل قبل طباعة الفواتير."
  ],
  [
   0.44,
   0.68,
   "إدارة الحسابات",
   "اختر المستخدمين والصلاحيات وحدد الموظف المطلوب."
  ]
 ],
 "29c2818f": [
  [
   0.75,
   0.13,
   "شريك جديد",
   "سجّل الشريك باسمه الوارد في الاتفاق."
  ],
  [
   0.74,
   0.58,
   "اعتماد الحصص",
   "راجع النسب وتاريخ السريان قبل اعتمادها."
  ],
  [
   0.58,
   0.75,
   "الاحتياطي",
   "راجع النسبة المتفق عليها قبل حفظها."
  ]
 ],
 "460a6f7b": [
  [
   0.66,
   0.26,
   "خيارات الطباعة",
   "راجع إعدادات الفاتورة قبل تجربة الطباعة."
  ],
  [
   0.18,
   0.33,
   "الطابعة",
   "تأكد من الطابعة المحددة ومقاس الورق."
  ],
  [
   0.77,
   0.94,
   "حفظ",
   "اختبر النتيجة على مستند تجريبي."
  ]
 ],
 "8e29413a": [
  [
   0.76,
   0.19,
   "التنبيه",
   "اقرأ نوع المشكلة أولًا."
  ],
  [
   0.44,
   0.36,
   "التفاصيل",
   "راجع المستند المعني وحالته قبل تنفيذ أي سداد."
  ]
 ],
 "6ed92434": [
  [
   0.65,
   0.24,
   "حالة النسخة",
   "راجع مكان النسخة وتاريخها."
  ],
  [
   0.51,
   0.49,
   "سجل النسخ",
   "طابق تاريخ النسخة المطلوبة واحتفظ بنسخة آمنة قبل الاستعادة."
  ]
 ],
 "5f62584c": [
  [
   0.53,
   0.24,
   "تحذير الاستعادة",
   "توقف إذا لم تتأكد من التاريخ وهوية المحل."
  ],
  [
   0.63,
   0.51,
   "بيانات التأكيد",
   "أدخل بياناتك في البرنامج وحده ولا تشارك كلمة المرور."
  ],
  [
   0.81,
   0.9,
   "الاستعادة",
   "اقرأ التحذير كاملًا قبل الموافقة على استبدال البيانات."
  ]
 ],
 "30473150": [
  [
   0.68,
   0.18,
   "حالة التجربة",
   "راجع المدة المعروضة على جهازك."
  ],
  [
   0.65,
   0.37,
   "رمز الجهاز",
   "انسخه عند طلب ترخيص الجهاز من الموزع المعتمد."
  ],
  [
   0.6,
   0.52,
   "رمز التفعيل",
   "ألصق الرمز المخصص للجهاز."
  ],
  [
   0.91,
   0.93,
   "تفعيل",
   "تحقق من تغير حالة الترخيص بعد القبول."
  ]
 ],
 "7942f137": [
  [
   0.07,
   0.15,
   "فاتورة شراء جديدة",
   "ابدأ من فاتورة المورد الأصلية."
  ],
  [
   0.58,
   0.36,
   "السجل",
   "ابحث عن الفاتورة قبل إدخالها مرة ثانية."
  ]
 ],
 "161f0d43": [
  [
   0.64,
   0.23,
   "المورد والفاتورة",
   "طابق الرقم والمورد مع أصل الفاتورة."
  ],
  [
   0.54,
   0.53,
   "الأصناف",
   "راجع الكميات والتكلفة والشحن."
  ],
  [
   0.21,
   0.73,
   "المدفوع",
   "أدخل ما خرج فعليًا فقط."
  ],
  [
   0.13,
   0.91,
   "اعتماد الاستلام",
   "طابق زيادة المخزون ورصيد المورد بعد الاستلام."
  ]
 ],
 "0d7e01f1": [
  [
   0.67,
   0.18,
   "أصل الشراء",
   "تأكد من المورد ورقم الفاتورة."
  ],
  [
   0.37,
   0.49,
   "كمية الرد",
   "أدخل عدد القطع التي تعيدها فقط."
  ],
  [
   0.88,
   0.94,
   "اعتماد المرتجع",
   "راجع قيمة التسوية ثم تحقق من نقص المخزون."
  ]
 ],
 "317fd220": [
  [
   0.72,
   0.2,
   "بيانات العرض",
   "طابق المورد والتاريخ."
  ],
  [
   0.31,
   0.56,
   "الإجمالي",
   "راجع الضريبة والمصاريف."
  ],
  [
   0.94,
   0.94,
   "حفظ العرض",
   "ارجع إلى قائمة العروض للمقارنة."
  ]
 ],
 "03eca3fb": [
  [
   0.63,
   0.35,
   "العروض",
   "حدد عروض الأصناف المتطابقة."
  ],
  [
   0.19,
   0.1,
   "مقارنة العروض",
   "قارن تكلفة الكمية المطلوبة وشروط التوريد."
  ]
 ],
 "e3c79b07": [
  [
   0.9,
   0.38,
   "المطلوب",
   "اكتب الكمية التي يحتاجها المحل."
  ],
  [
   0.65,
   0.46,
   "العرض",
   "راجع التكلفة بعد المصاريف وشروط المورد."
  ]
 ],
 "5aeaf9e8": [
  [
   0.64,
   0.22,
   "العميل",
   "اختر الحساب الصحيح عند البيع الآجل."
  ],
  [
   0.53,
   0.44,
   "الصنف",
   "ابحث بالمقاس وطابق النوع قبل إضافته."
  ]
 ],
 "967874c7": [
  [
   0.56,
   0.43,
   "سطر البيع",
   "راجع الكمية والسعر قبل اختيار الدفع."
  ],
  [
   0.13,
   0.58,
   "الدفعات",
   "طابق المبلغ المحصّل وطريقة الدفع."
  ],
  [
   0.14,
   0.81,
   "اعتماد الفاتورة",
   "راجع رقمها في سجل المبيعات بعد الاعتماد."
  ]
 ],
 "253614c1": [
  [
   0.71,
   0.15,
   "الفاتورة الأصلية",
   "طابق العميل ورقم البيع."
  ],
  [
   0.48,
   0.49,
   "المرتجع",
   "راجع الكمية وحالة القطعة."
  ],
  [
   0.88,
   0.94,
   "اعتماد المرتجع",
   "طابق المبلغ المردود وأثره على المخزون."
  ]
 ],
 "17c1ba64": [
  [
   0.67,
   0.61,
   "شروط العقد",
   "أدخل المقدم والمدة والفائدة المتفق عليها."
  ],
  [
   0.26,
   0.33,
   "ملخص العقد",
   "طابق القسط والإجمالي مع الاتفاق."
  ],
  [
   0.2,
   0.53,
   "اعتماد",
   "تحقق من ظهور العقد في التقسيط."
  ]
 ],
 "10ddf07b": [
  [
   0.66,
   0.36,
   "العقود",
   "طابق العميل ورقم العقد."
  ],
  [
   0.17,
   0.77,
   "تحصيل قسط",
   "افتح التحصيل بعد التأكد من الرصيد."
  ]
 ],
 "8a2f79a9": [
  [
   0.74,
   0.45,
   "الجدول",
   "راجع المستحق والمتبقي."
  ],
  [
   0.22,
   0.36,
   "المبلغ",
   "أدخل المقبوض فعليًا."
  ],
  [
   0.2,
   0.64,
   "التحصيل",
   "راجع السند ثم تحقق من انخفاض المديونية."
  ]
 ],
 "41e84b80": [
  [
   0.64,
   0.38,
   "التقسيط",
   "حدد العقد المطلوب."
  ],
  [
   0.1,
   0.15,
   "إجراءات العقد",
   "راجع حالة العقد قبل اختيار الإجراء."
  ]
 ],
 "b3b78bbd": [
  [
   0.1,
   0.1,
   "حركة جديدة",
   "حدد هل هي قبض أو صرف أو تحويل."
  ],
  [
   0.51,
   0.45,
   "سجل الحركات",
   "راجع المستند والتاريخ قبل تكرار حركة."
  ]
 ],
 "b377db1f": [
  [
   0.62,
   0.25,
   "الحسابات",
   "راجع حساب المصدر والوجهة عند التحويل."
  ],
  [
   0.48,
   0.58,
   "المبلغ",
   "أدخل المبلغ المنقول فقط."
  ],
  [
   0.85,
   0.89,
   "تسجيل الحركة",
   "تأكد من خصم المبلغ من المصدر وإضافته للوجهة."
  ]
 ],
 "77384599": [
  [
   0.63,
   0.2,
   "الدفعات",
   "راجع دفعات DOT للصنف."
  ],
  [
   0.5,
   0.37,
   "بيانات الدفعات",
   "راجع الكمية والرمز والتكلفة وفق المستند."
  ]
 ],
 "a129acef": [
  [
   0.63,
   0.42,
   "المستخدم",
   "راجع اسم حسابك."
  ],
  [
   0.43,
   0.57,
   "كلمة المرور",
   "تحقق من لغة لوحة المفاتيح."
  ],
  [
   0.52,
   0.7,
   "رسالة الدخول",
   "اتبع تعليمات الاسترداد إذا استمر الرفض."
  ]
 ],
 "a6a35906": [
  [
   0.68,
   0.18,
   "اختيار التقرير",
   "اختر التقرير الذي يجيب عن سؤالك."
  ],
  [
   0.43,
   0.36,
   "النتائج",
   "راجع الفترة ثم اقرأ اسم البند والقيمة في الصف نفسه."
  ]
 ],
 "99b5017d": [
  [
   0.68,
   0.18,
   "اختيار التقرير",
   "اختر التقرير الذي يجيب عن سؤالك."
  ],
  [
   0.43,
   0.36,
   "النتائج",
   "راجع الفترة ثم اقرأ اسم البند والقيمة في الصف نفسه."
  ]
 ],
 "ac567de3": [
  [
   0.68,
   0.18,
   "اختيار التقرير",
   "اختر التقرير الذي يجيب عن سؤالك."
  ],
  [
   0.43,
   0.36,
   "النتائج",
   "راجع الفترة ثم اقرأ اسم البند والقيمة في الصف نفسه."
  ]
 ]
}, decisions={"income":"قارن صافي الإيرادات بتكلفة المبيعات ثم اطرح المصروفات للوصول لصافي الربح. الصورة لا تعرض كل الصفوف.","balance_sheet":"راجع الأصول والالتزامات وحقوق الملكية والتنبيهات؛ التوازن الحسابي لا يلغي الحاجة إلى المراجعة.","cash_flow":"تابع التدفقات الداخلة والخارجة وصافي الحركة؛ قارنها بالنقد لا بصافي الربح.","trial":"قارن إجمالي المدين والدائن؛ تحقق من التصنيف أيضًا.","journal":"راجع القيد ومصدره والمدين والدائن.","ledger":"راجع رصيد البداية والحركات والرصيد الناتج للحساب.","partner":"راجع رأس المال والجاري والتوزيع والسحب كلًا على حدة.","suspended":"افحص سبب التعليق والمستند المرتبط؛ لا تعالج الفرق بقيد وهمي.","vat":"طابق الضريبة مع مستندات الفترة قبل التسوية.","vat_differences":"راجع مصدر الفرق في المستندات ولا تعدل رقمًا لتصفيره.","partner_distributions":"راجع الفترة والحصة المعتمدة، وافصل التوزيع عن السحب النقدي.","daily_sales":"قارن المبيعات والمرتجعات بالمستندات ولا تساوِ المبيعات بالمقبوضات.","sales_profit":"قارن الربحية لا قيمة البيع وحدها؛ راجع التكلفة والمرتجعات.","top_items":"راجع الكميات والقيمة قبل إعادة الطلب مع مراعاة المخزون المتاح.","returns":"راجع أسباب المرتجعات والأصناف المتكررة.","purchases":"راجع المورد والصنف والكميات والتكاليف قبل قرار الشراء.","purchase_returns":"طابق المرتجعات مع مستندات المورد وأرصدة الحساب.","supplier_performance":"قارن الموردين على فترة متجانسة قبل اختيار عرض.","stock_valuation":"طابق القيمة والكميات مع الجرد والحسابات؛ القيمة ليست سعر البيع.","reorder_level":"راجع الكمية المتاحة والطلب المتوقع قبل طلب بضاعة.","slow_moving":"راجع مدة الركود وموسمية الطلب قبل الخصم أو إعادة الشراء.","dot_ages":"راجع أعمار الدفعات وفق سياسة المحل والمستندات.","inventory_turnover":"قارن الدوران بين فترات متماثلة قبل تغيير خطة الشراء.","count_variances":"حقق في الفروق قبل اعتماد تسوية أخرى.","item_card":"تتبع حركات الصنف وطابق المستندات والكمية.","credit_aging":"حدد الديون المتأخرة ورتب متابعة التحصيل حسب العمر.","aging":"راجع الأقساط المتأخرة والمستحقة قبل الاتصال بالعميل.","installment_expected":"استخدم التحصيل المتوقع للتخطيط ولا تعتبره نقدًا متاحًا.","installment_efficiency":"راجع نسبة التحصيل ومبالغ الاستحقاق خلال نفس الفترة.","installment_late":"راجع العقود المتأخرة ومواعيد الاستحقاق.","installment_interest":"افصل الفوائد غير المعترف بها عن الإيراد المعترف به.","deposit_balances":"طابق العربون مع حساب العميل؛ لا تعتبره مبيعات جديدة.","suppliers":"راجع مستحقات المورد قبل السداد.","supplier_aging":"رتب الدفعات حسب الاستحقاق والاتفاق والسيولة.","collections":"طابق المقبوضات مع السندات وحسابات النقد.","expenses":"راجع بنود المصروفات والفترة والمستندات؛ لا تخلط بينها وبين سداد الدين.","cash_count_history":"راجع فروق الجرد والإقفال وتحقق من سبب كل فرق.","bank_reconciliations":"راجع تاريخ المطابقة ورصيد الكشف والرسوم قبل الاعتماد."};
const el=(tag,txt,cls)=>{const n=document.createElement(tag);if(txt)n.textContent=txt;if(cls)n.className=cls;return n};
const control=(txt,cls)=>{const b=el('button',txt,cls);b.type='button';return b};
const svg=(name,attrs)=>{const n=document.createElementNS('http://www.w3.org/2000/svg',name);for(const [k,v] of Object.entries(attrs))n.setAttribute(k,v);return n};
function sig(s){let n=2166136261;for(let i=0;i<s.length;i++)n=Math.imul(n^s.charCodeAt(i),16777619);return(n>>>0).toString(16).padStart(8,'0');}
function addCoach(f,points){
 const img=f.querySelector('img');if(!img||!points.length)return;
 const area=el('div','','coach-image');img.before(area);area.append(img);
 const layer=svg('svg',{class:'coach-arrows',viewBox:'0 0 1000 1000',preserveAspectRatio:'none','aria-hidden':'true'});area.append(layer);
 const note=el('div','','coach-note'),options=el('div','','coach-choices'),feedback=el('p','اختر رقمًا على الصورة أو من القائمة لقراءة وظيفته.','coach-feedback');feedback.setAttribute('aria-live','polite');note.append(el('strong','شرح الصورة خطوة بخطوة'),options,feedback,el('p',f.closest('section').id.startsWith('r-')?'هذه الأرقام تشرح الأدوات ولا تنفذ التصدير.':'لقطة تاريخية ببيانات اختبار؛ الأرقام لا تنفذ إجراءً داخل البرنامج.','coach-small'));f.append(note);feedback.textContent=points[0].slice(2).join(" — ");
 const next=control("الخطوة التالية","coach-next");
 next.dataset.advance="1";note.append(next);
 points.forEach(([x,y,title,desc],i)=>{
  const report=f.closest('section').id.startsWith('r-');
  const px=report?[.88,.32,.14,.61,.46][i]:(x>.5?x-.10:x+.10);
  const py=report ? .235 :(y>.89?y-.058:y+.058);
  layer.append(svg('line',{x1:px*1000,y1:py*1000,x2:x*1000,y2:y*1000,stroke:'#a61b1b','stroke-width':'3','vector-effect':'non-scaling-stroke'}));
  const dx=px-x,dy=py-y,len=Math.hypot(dx,dy),ux=dx/len,uy=dy/len;
  const ax=x+ux*.017,ay=y+uy*.017;
  layer.append(svg('polygon',{points:[x*1000+','+y*1000,(ax-uy*.009)*1000+','+(ay+ux*.009)*1000,(ax+uy*.009)*1000+','+(ay-ux*.009)*1000].join(' '),fill:'#a61b1b',stroke:'white','stroke-width':'1','vector-effect':'non-scaling-stroke'}));
  const pin=control(String(i+1),'coach-pin');pin.style.left=px*100+'%';pin.style.top=py*100+'%';pin.setAttribute('aria-label',(i+1)+'. '+title);pin.title=title;area.append(pin);
  const choice=control((i+1)+'. '+title,'coach-choice');options.append(choice);
  for(const b of [pin,choice]){b.dataset.coach=String(i+1);b.dataset.explanation=title+' — '+desc;b.setAttribute('aria-pressed',String(i===0));}
 });
}
const reportTools=[
 ["اختيار التقرير","طابق اسم التقرير مع السؤال الذي تريد الإجابة عنه، ثم راجع الفترة."],
 ["تصدير Excel","صدّر النتيجة للمراجعة الحسابية. طابق الفترة والإجمالي قبل استخدام الملف."],
 ["تحميل PDF","احفظ نسخة للقراءة. راجع العنوان والتاريخ قبل إرسالها."],
 ["تحديد نطاق التقرير","اختر الحساب أو الطرف أو الصنف المطلوب، وراجع الاسم قبل قراءة النتائج."],
 ["مقارنة بالفترة السابقة","فعّل المقارنة لمراجعة التغير بين الفترتين. راجع تواريخ الفترتين قبل تفسير الفرق."]
];
const reportGeometry={"income":["04cc3405",[[0,0.86384,0.12027],[1,0.30966,0.04865],[2,0.2101,0.04865],[4,0.35432,0.12027]]],"balance_sheet":["5de0c36d",[[0,0.86384,0.12027],[1,0.30966,0.04865],[2,0.2101,0.04865]]],"cash_flow":["06928cb3",[[0,0.86384,0.12027],[1,0.30966,0.04865],[2,0.2101,0.04865]]],"trial":["4f30e20f",[[0,0.86384,0.12027],[1,0.30966,0.04865],[2,0.2101,0.04865]]],"journal":["de2de946",[[0,0.86384,0.12027],[1,0.30966,0.04865],[2,0.2101,0.04865]]],"ledger":["970b1bcd",[[0,0.86384,0.12027],[1,0.30966,0.04865],[2,0.2101,0.04865],[3,0.54685,0.12027]]],"partner":["48a62520",[[0,0.86384,0.12297],[1,0.30966,0.05],[2,0.2101,0.05],[3,0.54685,0.12297]]],"suspended":["7101560f",[[0,0.86384,0.12027],[1,0.30966,0.04865],[2,0.2101,0.04865]]],"vat":["cbe5f808",[[0,0.86384,0.12297],[1,0.30966,0.05],[2,0.2101,0.05]]],"vat_differences":["eefd2eef",[[0,0.86384,0.12297],[1,0.30966,0.05],[2,0.2101,0.05]]],"partner_distributions":["28c2d551",[[0,0.86384,0.12027],[1,0.30966,0.04865],[2,0.2101,0.04865]]],"daily_sales":["59bbb00b",[[0,0.86384,0.15135],[1,0.30966,0.06351],[2,0.2101,0.06351]]],"sales_profit":["ecb9ac86",[[0,0.86384,0.12297],[1,0.30966,0.05],[2,0.2101,0.05],[3,0.54685,0.12297],[4,0.10615,0.12297]]],"top_items":["8c231ec4",[[0,0.86384,0.12297],[1,0.30966,0.05],[2,0.2101,0.05]]],"returns":["67540e81",[[0,0.86384,0.12027],[1,0.30966,0.04865],[2,0.2101,0.04865]]],"purchases":["2a302819",[[0,0.86384,0.12027],[1,0.30966,0.04865],[2,0.2101,0.04865],[3,0.54685,0.12027],[4,0.10615,0.12027]]],"purchase_returns":["dba7cd98",[[0,0.86384,0.12297],[1,0.30966,0.05],[2,0.2101,0.05]]],"supplier_performance":["ea5d4add",[[0,0.86384,0.12297],[1,0.30966,0.05],[2,0.2101,0.05]]],"stock_valuation":["cd5b41bf",[[0,0.86384,0.12027],[1,0.30966,0.04865],[2,0.2101,0.04865]]],"reorder_level":["58015ea4",[[0,0.86384,0.12297],[1,0.30966,0.05],[2,0.2101,0.05]]],"slow_moving":["6b084d47",[[0,0.86384,0.12027],[1,0.30966,0.04865],[2,0.2101,0.04865],[3,0.54685,0.12027]]],"dot_ages":["e16e6a65",[[0,0.86384,0.12297],[1,0.30966,0.05],[2,0.2101,0.05]]],"inventory_turnover":["34352ddc",[[0,0.86384,0.12297],[1,0.30966,0.05],[2,0.2101,0.05]]],"count_variances":["ed5a2cba",[[0,0.86384,0.12297],[1,0.30966,0.05],[2,0.2101,0.05]]],"item_card":["30554a65",[[0,0.86384,0.12297],[1,0.30966,0.05],[2,0.2101,0.05],[3,0.54685,0.12297]]],"credit_aging":["dc6ca357",[[0,0.86384,0.12027],[1,0.30966,0.04865],[2,0.2101,0.04865],[3,0.54685,0.12027]]],"aging":["2a55add4",[[0,0.86384,0.12027],[1,0.30966,0.04865],[2,0.2101,0.04865]]],"installment_expected":["38a92a0b",[[0,0.86384,0.12297],[1,0.30966,0.05],[2,0.2101,0.05]]],"installment_efficiency":["1ab3eca1",[[0,0.86384,0.12297],[1,0.30966,0.05],[2,0.2101,0.05]]],"installment_late":["8bcdb38b",[[0,0.86384,0.12297],[1,0.30966,0.05],[2,0.2101,0.05]]],"installment_interest":["00ee3600",[[0,0.86384,0.12297],[1,0.30966,0.05],[2,0.2101,0.05]]],"deposit_balances":["617b0cf6",[[0,0.86384,0.12027],[1,0.30966,0.04865],[2,0.2101,0.04865]]],"suppliers":["48153743",[[0,0.86384,0.12027],[1,0.30966,0.04865],[2,0.2101,0.04865]]],"supplier_aging":["ed84f0c7",[[0,0.86384,0.12027],[1,0.30966,0.04865],[2,0.2101,0.04865],[3,0.54685,0.12027]]],"collections":["5e385ea7",[[0,0.86384,0.12027],[1,0.30966,0.04865],[2,0.2101,0.04865]]],"expenses":["f0cea5ed",[[0,0.86384,0.12027],[1,0.30966,0.04865],[2,0.2101,0.04865]]],"cash_count_history":["2c6fdf08",[[0,0.86384,0.12297],[1,0.30966,0.05],[2,0.2101,0.05]]],"bank_reconciliations":["8486103d",[[0,0.86384,0.12297],[1,0.30966,0.05],[2,0.2101,0.05],[3,0.54685,0.12297]]]};
for(const p of pages){
 for(const f of p.querySelectorAll('figure.shot')){
  const im=f.querySelector("img"), decision=decisions[p.id.slice(2)];
  const report=p.id.startsWith("r-"), key=sig(im.src.split(",")[1]);
  const geometry=reportGeometry[p.id.slice(2)];
  const points=report
    ? (geometry && key===geometry[0] ? geometry[1].map(([i,x,y])=>[x,y,...reportTools[i]]) : null)
    : data[key];
  if(!points)continue;
  addCoach(f,points);
 }
 const decision=decisions[p.id.slice(2)];
 if(p.id.startsWith('r-')&&decision){const box=el('div','','coach-training');box.append(el('h2','ماذا تفعل بعد قراءة التقرير؟'),el('p',decision),el('p','تدريب: افتح التقرير في محل تجريبي، راجع نطاق التاريخ، اقرأ الأعمدة ثم طابق النتيجة مع المستندات.','coach-small'));p.querySelector('.stamp').before(box);}
}
document.addEventListener('click',e=>{
 const b=e.target.closest('[data-coach],[data-advance]');
 if(!b)return;
 const f=b.closest('figure.shot');
 if(!f)return;
 const choices=[...f.querySelectorAll('.coach-choice')];
 if(b.dataset.advance){
  const current=choices.findIndex(c=>c.getAttribute('aria-pressed')==='true');
  choices[(current+1)%choices.length].click();
  return;
 }
 for(const c of f.querySelectorAll('[data-coach]')){
  c.setAttribute('aria-pressed',String(c.dataset.coach===b.dataset.coach));
 }
 f.querySelector('.coach-feedback').textContent=b.dataset.explanation;
 f.querySelector('.coach-next').textContent=Number(b.dataset.coach)===choices.length?'أعد الشرح من البداية':'الخطوة التالية';
});
})();
index.forEach((item,i)=>item.text=norm(item.title+" "+pages[i].textContent));

/* Beginner review: reuse existing lessons and evidence, never post application data. */
(function(){
 const E=(tag,text,cls)=>{const n=document.createElement(tag);if(text)n.textContent=text;if(cls)n.className=cls;return n;};
 const A=(id,label)=>{const a=E('a',label||document.getElementById(id).dataset.title);a.href='#'+id;return a;};
 const B=(label,fn)=>{const b=E('button',label);b.type='button';b.addEventListener('click',fn);return b;};
 const start=document.getElementById('start'), nav=document.querySelector('nav');
 const home=A('start','ابدأ من هنا');home.className='beginner-home';nav.prepend(home);
 const menu=B('الفهرس والبحث',()=>{const open=nav.classList.toggle('beginner-open');menu.setAttribute('aria-expanded',String(open));});menu.className='beginner-menu';menu.setAttribute('aria-expanded','false');document.querySelector('.top').append(menu);
 function closeNav(){nav.classList.remove('beginner-open');menu.setAttribute('aria-expanded','false');}
 nav.addEventListener('click',e=>{if(e.target.closest('a[href^="#"]'))closeNav();});
 addEventListener('hashchange',closeNav);
 const intro=E('div','','beginner-start');intro.append(E('h2','أول مرة؟ اختر نقطة البداية'),E('p','لا تحتاج إلى قراءة 83 درسًا دفعة واحدة. اختر حالتك، ثم نفّذ دورة تدريبية على بيانات منفصلة عن المحل الحقيقي.'));
 const routes=[['محل جديد','first-setup','إعداد المحل ثم تمويله وشراء أول بضاعة.','29m-full-cycle'],['محل يعمل بالفعل','opening-balances','جرد الموجود وإثبات الأرصدة مرة واحدة، دون تكرار الشراء.','29m-full-cycle'],['تعلّم العمل اليومي','customers','ابدأ ببطاقة العميل ثم البيع والتحصيل.','pos-sale'],['صاحب المحل أو المحاسب','29r-report-reading','افهم الربح والسيولة وراجع التقارير قبل القفل.','29l-profit']];
 for(const [label,id,desc,next] of routes){const item=E('div','','beginner-route');item.append(A(id,label),E('p',desc),A(next,'ثم: '+document.getElementById(next).dataset.title));intro.append(item);}
 intro.append(E('p','إذا لم تثبّت البرنامج بعد: '),A('installation','التثبيت والتحديث الآمن'));start.querySelector('h1').after(intro);
 for(const p of pages){
   const panel=p.querySelector('.learning-panel');if(panel){const d=E('details','','beginner-tools');d.append(E('summary','أدوات الدرس: التنقل والصوت وتسجيل القراءة'));panel.before(d);d.append(panel);}
   const shot=p.querySelector('figure.shot');const guide=E('div','','beginner-guide');guide.append(E('strong','طريقة هذا الدرس'),E('p',p.id.startsWith('r-')?'حدّد سؤالك ← افتح التقرير ← اقرأ الصورة والأعمدة ← جرّب قراءة الجدول ← اتخذ القرار.':shot?'اقرأ الهدف والمسار ← تعرّف على الصورة ← اتبع الخطوات ← راجع النتيجة قبل الاعتماد.':'اقرأ الهدف والشرح ← اتبع الخطوات أو المثال ← راجع النتيجة. لا توجد لقطة مباشرة موثقة لهذا الدرس.'));
   if(p!==start)p.querySelector('h1').after(guide);
   if(!shot&&p!==start){const text=p.querySelector('.lead');if(text)text.after(E('p','هذا فصل مرجعي نصي؛ لا تُستخدم صورة من شاشة أخرى على أنها صورته.','note'));}
 }
 function exercise(id,title,steps){
   const p=document.getElementById(id), box=E('section','','practice-sim guided-lab'),status=E('p','','practice-result');status.setAttribute('role','status');
   let i=0;const stage=E('div'),counter=E('p','','note');
   box.append(E('h2',title),E('p','تمرين قرارات تدريبي؛ لا يحفظ مستندًا ولا يحاكي كل ضوابط البرنامج.'),counter,stage,status,B('أعد التمرين',()=>{i=0;render();}));
   function render(){stage.replaceChildren();status.textContent='';counter.textContent='الخطوة '+Math.min(i+1,steps.length)+' من '+steps.length;
     if(i===steps.length){stage.append(E('p','أكملت خطوات التمرين. طبّقها في محل تجريبي، ثم راجع المستند أو التقرير المتوقع.'));return;}
     const [q,good,bad,why]=steps[i];stage.append(E('strong',q));const choices=E('div','','practice-choices');
     const options=i%2?[bad,good]:[good,bad];for(const choice of options)choices.append(B(choice,()=>{if(choice!==good){status.textContent='راجع الخطوة: '+why;status.dataset.state='retry';return;}i++;render();status.textContent='صحيح: '+why;status.dataset.state='ok';}));stage.append(choices);
   }render();p.querySelector('.stamp').before(box);
 }
 const labs=[
 ['first-setup','تدريب: إعداد أو استعادة',[['لديك نسخة احتياطية من محلك القديم. ماذا تختار؟','مسار الاستعادة','إنشاء محل جديد','استعد بيانات المحل بدل إنشاء سجل مستقل.'],['قبل العمل بعد الاستعادة؟','طابق آخر فاتورة والأرصدة','سجّل فاتورة فورًا','المراجعة تمنع العمل على بيانات ناقصة.']]],
 ['permissions','تدريب: صلاحيات الموظف',[['موظف يحتاج تسجيل بيع فقط. ماذا تمنحه؟','الصلاحيات اللازمة لعمله','حساب المدير وكلمة مروره','استخدم حسابًا مستقلًا وأقل صلاحيات مناسبة.'],['رفض البرنامج إجراءً غير مسموح. ماذا تفعل؟','راجع المدير','استخدم حساب موظف آخر','لا تتجاوز الصلاحيات.']]],
 ['suppliers','تدريب: تسجيل مورد',[['المورد موجود برقم الهاتف. ماذا تفعل؟','افتح بطاقته الحالية','سجّل بطاقة مكررة','البطاقة الواحدة تحفظ كشف الحساب الصحيح.'],['عليك دين سابق قبل التشغيل. أين تثبته؟','الأرصدة الافتتاحية','فاتورة شراء وهمية','الدين السابق ليس استلامًا جديدًا.']]],
 ['items','تدريب: تعريف واستلام الصنف',[['عرّفت إطارًا جديدًا. هل أصبح لديك مخزون؟','لا، يلزم مستند مخزون','نعم، أصبح رصيده وحدة','تعريف الصنف لا يضيف كمية.'],['وصلت 20 وحدة بعد بدء التشغيل. ماذا تسجل؟','فاتورة شراء واستلام','رصيدًا افتتاحيًا مكررًا','الحركة الجديدة تدخل بمستندها.']]],
 ['purchase-invoice','تدريب: أول فاتورة شراء',[['20 ميشلان و20 هانكوك وشحن 1,000. ما نوع الدفع في دورة المحل؟','آجل بالكامل','نقدي بالكامل','لم يُدفع للمورد عند الاستلام في المثال.'],['ما الإجمالي المتوقع قبل الاعتماد؟','111,000 جنيه','110,000 جنيه','أضف الشحن 1,000 إلى ثمن البضاعة.'],['بعد الاعتماد، أين تراجع النتيجة؟','تقييم المخزون وأرصدة الموردين','قائمة الأرباح وحدها','الشراء الآجل يزيد المخزون ومستحق المورد.']]],
 ['pos-sale','تدريب: بيع آجل وتحصيل',[['عميل اشترى إطارين بـ6,000 دون دفع. ماذا تختار؟','بيع آجل لعميل مسجل','بيع نقدي','الآجل يثبت دينًا للعميل.'],['دفع لاحقًا 4,000. ماذا تسجل؟','سند قبض على الدين','فاتورة بيع جديدة','التحصيل ليس إيرادًا جديدًا.'],['كم بقي على هذه الفاتورة؟','2,000 جنيه','6,000 جنيه','اطرح المقبوض من الدين.']]],
 ['purchase-return','تدريب: إرجاع بضاعة للمورد',[['إطاران مرتبطان بفاتورة شراء. كيف تبدأ؟','افتح المستند الأصلي وراجع الكمية','أنشئ شراءً بقيمة سالبة عشوائيًا','المرتجع يجب أن يرتبط بالمصدر.'],['ما قيمة المرتجع في دورة المحل؟','4,650 جنيه','6,450 جنيه','إطاران من الهانكوك بتكلفة وصول 2,325 للوحدة.']]],
 ['28a-sale-return','تدريب: مرتجع عميل',[['عاد إطار من بيع نقدي. ماذا تفحص؟','الفاتورة والكمية وحالة الإطار','اسم العميل فقط','حالة الإطار تحدد مسار المخزون.'],['الإطار سليم وقيمة المرتجع 4,200. ماذا تراجع بعد الاعتماد؟','المستند والنقد والمخزون','المبيعات دون المرتجع','راجع أثر المرتجع على كل طرف.']]],
 ['28c-deposits','تدريب: عربون أم قبض دين',[['دفع عميل 1,000 قبل وجود فاتورة. ماذا تسجل؟','عربونًا','إيراد مبيعات','العربون ليس بيعًا.'],['دفع عميل من دين فاتورة سابقة. ماذا تسجل؟','سند قبض','عربونًا جديدًا','القبض يخفض الدين الموجود.']]],
 ['installment-contract','تدريب: عقد التقسيط',[['فاتورة 8,400 ومقدم 1,000. ما الأصل الممول؟','7,400 جنيه','8,400 جنيه','اطرح المقدم أولًا.'],['فائدة ثابتة كلية 15% دون ضريبة. كم مجموع الأقساط؟','8,510 جنيه','9,510 جنيه','أضف 1,110 فائدة إلى الأصل الممول.'],['هل كل الفائدة ربح فوري؟','لا، اعترف بها وفق القواعد','نعم، كلها فورًا','تابع الاعتراف بالفوائد ولا تكرر الإيراد.']]],
 ['29a-installment-collect','تدريب: التحصيل الجزئي',[['قسط 1,150 ودفع العميل 500. ماذا تسجل؟','500 فعليًا','1,150','سجّل المقبوض الحقيقي.'],['كم بقي من القسط في المثال البسيط؟','650 جنيه','500 جنيه','راجع توزيع التحصيل وكشف العقد.']]],
 ['29b-treasury-movements','تدريب: تحويل ومصروف',[['نقلت 10,000 من الصندوق للبنك. هل هو مصروف؟','تحويل بين حسابين','مصروف تشغيل','التحويل لا يغير إجمالي النقد.'],['دفع المحل إيجار 1,500. ماذا تسجل؟','مصروف إيجار','سداد مورد','اختر نوع الحركة وفق المستند.']]],
 ['29f-stock-adjustment','تدريب: فرق الجرد',[['وجدت إطارًا ناقصًا. أول خطوة؟','تحقق من الصنف والدفعة والمستندات','أنشئ بيعًا وهميًا','راجع السبب قبل التسوية.'],['بعد إثبات العجز؟','سجّل تسوية موثقة','عدّل قاعدة البيانات','التسوية تحافظ على أثر المراجعة.']]],
 ['29k-period-lock','تدريب: قبل قفل الفترة',[['ظهر مانع بسبب فائدة لم يعترف بها. ماذا تفعل؟','راجع الاعتراف بالفائدة','غيّر تاريخ المستند','عالج المانع ولا تتجاوز الحماية.'],['بعد المطابقة وزوال الموانع؟','راجع التقرير واعتمد القفل إن كنت مخولًا','وزع الأرباح قبل القفل','التوزيع يتطلب فترة مقفلة.']]],
 ['29l-profit','تدريب: التوزيع والسحب',[['صافي ربح نوفمبر 6,229.94 وحصة أحمد 100% والاحتياطي صفر. ماذا تراجع؟','الحد المسموح ومعاينة التوزيع','رصيد الصندوق وحده','الربح لا يساوي السيولة.'],['اعتمد التوزيع. هل نقص النقد؟','لا، خُصص المبلغ في الجاري','نعم، سُحب نقدًا','السحب حركة مستقلة.']]],
 ['backup','تدريب: حماية البيانات',[['قبل تحديث أو نقل جهاز؟','خذ نسخة آمنة وتحقق من بيانات استردادها','احذف البيانات الحالية','حافظ على النسخة الأصلية.'],['فشلت الاستعادة؟','احتفظ بالنسخة السليمة وراجع الملف وكلمة المرور','استبدل الأصل بأي ملف','لا تخاطر ببيانات المحل.']]]
 ];for(const lab of labs)exercise(...lab);
 // Ask for a value from the actual embedded report table, not the historical image.
 for(const p of pages.filter(p=>p.id.startsWith('r-'))){
   const table=p.querySelector('table');if(!table)continue;const headers=[...table.querySelectorAll('thead th')].map(x=>x.textContent.trim());
   const rows=[...table.querySelectorAll('tbody tr')];const candidates=[];
   rows.forEach((tr,i)=>{const cells=[...tr.cells].map(x=>x.textContent.trim());if(cells.length!==headers.length)return;
     const label=p.id==='r-vat_differences'?'الحساب '+cells[3]:cells.find((v,j)=>j>0&&/[\u0600-\u06ff]/.test(v))||cells.find(v=>/[\u0600-\u06ff]/.test(v))||cells.find(v=>v&&!/^[-\d.,%]+$/.test(v));
     if(!label)return;cells.forEach((v,j)=>{if(j===0||(p.id==='r-vat_differences'&&j!==5))return;const numeric=/^[-+]?\d[\d,]*(?:\.\d+)?%?$/.test(v)?v:p.id==='r-suspended'?v.match(/[-+]?\d[\d,]*\.\d{2}/)?.[0]:null;if(numeric!==null&&numeric!==undefined)candidates.push({i,j,label:p.id==='r-suspended'?(cells[1]||'ملخص الأرصدة المعلقة'):label,v:numeric,priority:(Number(numeric.replace(/[, %]/g,''))!==0?4:0)+(tr.classList.contains('grand')?3:tr.classList.contains('total')?2:1)});});});
   const pick=candidates.sort((a,b)=>b.priority-a.priority)[0];
   if(!pick){exercise(p.id,'تدريب: قراءة نتيجة خالية أو صفرية',[['لا توجد حركات مطابقة في جدول هذا المثال. ماذا تفعل؟','راجع الفترة والمرشحات ومصدر البيانات','اعتبر ذلك دليلًا أن المحل بلا نشاط','النتيجة تخص نطاق التقرير ولا تكفي للحكم على كل المحل.']]);continue;}
   const box=E('section','','practice-sim report-lab');box.append(E('h2','جرّب قراءة جدول التدريب'),E('p','ابحث في جدول الأرقام أعلاه عن الصف '+(pick.i+1)+' («'+pick.label+'») والعمود «'+headers[pick.j]+'». اكتب القيمة الرقمية كما تظهر، دون فواصل الآلاف إن أردت.'));
   const form=E('form'),label=E('label','القيمة '),input=E('input');input.inputMode='decimal';input.autocomplete='off';label.append(input);const result=E('p','','practice-result');result.setAttribute('role','status');const submit=E('button','تحقق من إجابتي');submit.type='submit';form.append(label,submit);box.append(form,result);
   const clean=s=>s.trim().replace(/[٠-٩۰-۹]/g,c=>String(c.charCodeAt(0)%16)).replace(/[,٬\s]/g,'').replace('٫','.').replace(/[%٪]$/,'');
   form.addEventListener('submit',e=>{e.preventDefault();const value=clean(input.value),ok=/^[-+]?\d+(\.\d+)?$/.test(value)&&Number(value)===Number(clean(pick.v));result.dataset.state=ok?'ok':'retry';result.textContent=ok?'صحيح. القيمة هي '+pick.v+'. الآن اقرأ شرح النتيجة قبل اتخاذ القرار.':'راجع الصف والعمود المحددين والفترة، ثم حاول مرة أخرى.';});
   table.closest('.tbl').after(box);
 }
 index.forEach((item,i)=>item.text=norm(item.title+' '+pages[i].textContent));
})();
