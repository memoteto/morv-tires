// Derive the browser shell from desktop navigation, tokens and approved icon artwork.
import {readFileSync} from 'node:fs';
import {execFileSync} from 'node:child_process';
import {fileURLToPath} from 'node:url';
import assert from 'node:assert/strict';
const file=f=>fileURLToPath(new URL(f,import.meta.url));
const read=f=>readFileSync(file(f),'utf8');
const repl=(s,a,b)=>{assert(s.includes(a),'Missing template anchor: '+a);return s.replace(a,b);};
const duplicateAliases={ink:'text',blue:'primary',navy:'side',paper:'surface',muted2:'muted',line:'border',accent:'primary_soft'};
export function designFromDesktop(repo){return JSON.parse(execFileSync('python',[file('desktop-design.py'),repo],{encoding:'utf8'}));}
export function desktopCss(d){
 const style=(s,t)=>s+'{'+Object.entries(t).map(([k,v])=>'--'+k.replaceAll('_','-')+':'+v).join(';')+'}';
 const refs={};for(const [k,v] of Object.entries(duplicateAliases))refs[k]='var(--'+v.replaceAll('_','-')+')';
 return style(':root',d.LIGHT)+style('html[data-theme="dark"]',d.DARK)+style(':root',{...refs,
  'sidebar-wide':d.SIDE_WIDE+'px','sidebar-narrow':d.SIDE_NARROW+'px','logo-height':d.LOGO_HEIGHT+'px',
  'page-margin':d.LAYOUT.page_margin+'px','pane-gap':d.LAYOUT.pane_gap+'px','form-input':d.LAYOUT.form_input_min_height+'px',
  'form-font':d.font.size+'px','desktop-family':JSON.stringify(d.font.name)
 });
}
const esc=t=>String(t).replace(/[&<>"']/g,x=>({'&':'&amp;','<':'&lt;','>':'&gt;','"':'&quot;',"'":'&#39;'}[x]));
export function desktopShared(html,d){
 const views={home:'home',sales:'sales',purchases:'purchases',inventory:'stock',treasury:'treasury'};
 const nav=d.NAV.map(([id,title,icon])=>{
  const iconSvg='<svg viewBox="0 0 24 24" aria-hidden="true">'+d.paths[icon]+'</svg>',key=views[id];
  return key?'<a target="_top" href="__MORV_BASE__?view='+key+'" data-desk="'+key+'">'+iconSvg+esc(title)+'</a>':
    '<button type="button" disabled title="غير متاح في النسخة الحالية">'+iconSvg+esc(title)+'</button>';
 }).join('');
 const side='<header class="sidebar" id="sidebar" hidden><div class="brand"><img width="100" height="52" src="'+d.logo+'" alt="Morv Tires"></div><nav class="nav" aria-label="أقسام مورف">'+nav+'</nav><div class="side-foot">مورف تايرز<small>نسخة خاصة · بيانات وهمية</small><div class="side-actions"><button id="design-theme" type="button" aria-label="تبديل المظهر">المظهر ◐</button></div></div></header>';
 // SVG is a pinned tracked asset; keep its attribution comment and only change presentation.
 const refresh=d.refresh.replace('<svg ','<svg aria-hidden="true" width="14" height="14" fill="currentColor" ');
 const mast='<div id="workspace" hidden><header class="mast" id="workhead"><h1 id="mast-title">مورف تايرز</h1><div class="mast-tools"><span class="badge">بيانات وهمية</span><button type="button" class="outline" id="design-refresh">'+refresh+' تحديث</button></div></header>';
 html=repl(html,'</style></head>',desktopCss(d)+read('DesktopShared.css')+'</style></head>');
 const orig=/<body><header>[\s\S]*?<\/header>\s*<main>/;
 assert(orig.test(html),'Transaction header not found');
 html=html.replace(orig,'<body>__MORV_GATE__'+side+mast+'<main id="workbody"><div id="desk-area" hidden></div><div id="workflow" hidden><div id="title" hidden></div><a id="switchMode" hidden></a>');
 html=repl(html,'</section></main>','</section></div></main></div>');
 html=repl(html,'<div><section id="returnOptions"', '<div><section id="invoiceParty"><h2>بيانات الفاتورة والعميل</h2><div class="card-line">عميل نقدي · من غير حساب عميل</div></section><section id="returnOptions"');
 html=repl(html,"if(purchase){document.body.classList.add('purchase');","if(purchase){$('invoiceParty').hidden=true;document.body.classList.add('purchase');");
 html=repl(html,"if(returning){\n $('switchMode')","if(returning){\n $('invoiceParty').hidden=true;$('switchMode')");
 html=repl(html,"$('signwall').hidden=true;$('workhead').hidden=false;$('workbody').hidden=false;render(snapshot);","$('signwall').hidden=true;desktopReady(snapshot);if(!summaryPages.has(routeView))render(snapshot);");
 html=repl(html,"draft(matches(pending?.input)?pending.input:null);","if(!summaryPages.has(routeView))draft(matches(pending?.input)?pending.input:null);");
 html=repl(html,'\n(async()=>','\n'+read('DesktopShared.js')+'\n(async()=>');
 return html;
}
