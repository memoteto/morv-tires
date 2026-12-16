"use strict";
const $=s=>document.querySelector(s),$$=s=>[...document.querySelectorAll(s)];
const norm=s=>s.normalize("NFKD").replace(/[ً-ٰٟـ]/g,"").replace(/[أإآٱ]/g,"ا").replace(/ى/g,"ي").replace(/ؤ/g,"و").replace(/ئ/g,"ي").replace(/ة/g,"ه").toLowerCase();
const pages=$$("section.page"),links=$$("nav a[data-p]");
const index=pages.map(p=>({id:p.id,title:p.dataset.title,text:norm(p.dataset.title+" "+p.textContent)}));
function show(id,jump){const p=document.getElementById(id)&&document.getElementById(id).classList.contains("page")?document.getElementById(id):pages[0];pages.forEach(x=>x.classList.toggle("on",x===p));links.forEach(a=>a.classList.toggle("on",a.dataset.p===p.id));document.title=p.dataset.title+" — دليل Morv Tires";if(jump!==false)window.scrollTo(0,0)}
function route(){const h=decodeURIComponent(location.hash.slice(1));const t=h&&document.getElementById(h);if(t&&!t.classList.contains("page")){const pg=t.closest("section.page");show(pg.id,false);t.scrollIntoView();}else show(h||pages[0].id)}
addEventListener("hashchange",route);route();
$("#q").addEventListener("input",e=>{const r=$("#results");r.replaceChildren();const terms=norm(e.target.value).trim().split(/\s+/).filter(Boolean);if(!terms.length)return;const hits=index.filter(p=>terms.every(t=>p.text.includes(t))).sort((a,b)=>terms.filter(t=>norm(b.title).includes(t)).length-terms.filter(t=>norm(a.title).includes(t)).length).slice(0,25);if(!hits.length){r.textContent="لا توجد نتائج";return}for(const h of hits){const a=document.createElement("a");a.href="#"+h.id;a.textContent=h.title;r.append(a)}});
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
  zoom.addEventListener("close", () => { zoomContent.replaceChildren(); if (zoomOrigin) zoomOrigin.focus(); zoomOrigin = null; });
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
      const label = node.textContent.trim().replace(/\\s+/g, " ");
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
      const message = new SpeechSynthesisUtterance(content.replace(/\\s+/g, " ").trim());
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
        zoomContent.replaceChildren(copy);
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
