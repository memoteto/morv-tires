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
