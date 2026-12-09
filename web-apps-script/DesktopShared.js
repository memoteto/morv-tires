const routeView='__MORV_VIEW__',basePath='__MORV_BASE__';
const designHref=view=>basePath+'?view='+view;
const summaryPages=new Set(['home','sales','stock','treasury','purchases']);
const moneyCell=n=>fmt(n);
function words(parent,tag,value){
 const e=document.createElement(tag);e.textContent=String(value);parent.append(e);return e;
}
function deskLink(view,title){
 const a=document.createElement('a');a.href=designHref(view);a.target='_top';a.className='button-link';a.textContent=title;return a;
}
function rows(parent,heads,list,empty='لا توجد بيانات'){
 const section=document.createElement('section');section.className='report-box';parent.append(section);
 const table=document.createElement('table'),head=document.createElement('thead'),body=document.createElement('tbody');section.append(table);table.append(head,body);
 const r=head.insertRow();for(const title of heads)words(r,'th',title).scope='col';
 if(!list.length){const cell=body.insertRow().insertCell();cell.colSpan=heads.length;cell.textContent=empty;}
 for(const line of list){const r=body.insertRow();for(const value of line){const td=r.insertCell();if(value instanceof HTMLElement)td.append(value);else td.textContent=value??'—';}}
 return section;
}
function quick(parent,title,hint,view){
 const e=document.createElement(view?'a':'button');e.className='shortcut'+(view==='pos'?' primary':'');
 if(view){e.href=designHref(view);e.target='_top';}else{e.disabled=true;e.type='button';}
 words(e,'strong',title);words(e,'small',hint);parent.append(e);
}
function card(parent,title,value,note){
 const d=document.createElement('div');d.className='metric';parent.append(d);
 words(d,'small',title);words(d,'strong',value);if(note)words(d,'small',note);
}
const typeName=d=>d.number.startsWith('SI-')?'بيع نقدي':d.number.startsWith('PI-')?'شراء نقدي':'مرتجع بيع';
function makeChart(target,series){
 const s=document.createElementNS('http://www.w3.org/2000/svg','svg');s.setAttribute('viewBox','0 0 700 110');s.setAttribute('class','chart');s.setAttribute('role','img');s.setAttribute('aria-label','صافي المبيعات خلال آخر سبعة أيام');target.append(s);
 const days=series.map(x=>x.day),values=series.map(x=>x.total);
 const low=Math.min(0,...values),high=Math.max(0,...values),amp=high-low||1;
 const node=(tag,props)=>{const e=document.createElementNS(s.namespaceURI,tag);for(const [k,v] of Object.entries(props))e.setAttribute(k,v);s.append(e);return e;};
 const xy=values.map((v,i)=>[27+107*i,83-(v-low)*65/amp]);
 const floor=83-(0-low)*65/amp;node('line',{x1:26,x2:670,y1:floor,y2:floor,stroke:'var(--border-strong)'});
 node('polygon',{points:[[27,floor],...xy,[669,floor]].map(x=>x.join(',')).join(' '),fill:'var(--primary)',opacity:'.16'});
 node('polyline',{points:xy.map(x=>x.join(',')).join(' '),stroke:'var(--primary)','stroke-width':'2',fill:'none'});
 xy.forEach(([x,y],i)=>{node('circle',{cx:x,cy:y,r:3,stroke:'var(--primary)',fill:'var(--paper)'});node('text',{x,y:103,'text-anchor':'middle'}).textContent=days[i].slice(5);});
}
function drawDesk(data){
 const dst=$('desk-area');if(!dst||!summaryPages.has(routeView))return;
 dst.replaceChildren();const docs=data.movements||[],saleMoves=docs.filter(d=>!d.number.startsWith('PI-')), sales=docs.filter(d=>d.number.startsWith('SI-'));
 const tool=document.createElement('div');tool.className='toolbar';dst.append(tool);
 words(tool,'h2',{home:'لوحة التحكم',sales:'فواتير البيع والمرتجعات',purchases:'فواتير الشراء',stock:'الأصناف والمخزون',treasury:'الخزينة'}[routeView]);
 if(routeView==='home'){
  words(tool,'span','اليوم');const q=document.createElement('div');q.className='shortcuts';dst.append(q);
  quick(q,'فاتورة بيع جديدة','نقطة البيع','pos');quick(q,'تحصيل قسط','غير متاح');quick(q,'استلام بضاعة','فاتورة شراء','buy');quick(q,'كشف حساب عميل','غير متاح');
  const k=document.createElement('div');k.className='metrics';dst.append(k);
  card(k,'صافي مبيعات اليوم',fmt(data.dashboard.salesToday),'بعد طرح مرتجعات اليوم');card(k,'صافي المقبوضات اليوم',fmt(data.dashboard.salesToday),'مقبوضات البيع بعد رد النقد');card(k,'أقساط مستحقة ومتأخرة','غير متاح');card(k,'إجمالي الأموال الآن',fmt(data.cash),'الصندوق التجريبي');
  if(data.dashboard.series.length){const box=document.createElement('section');dst.append(box);words(box,'h2','صافي المبيعات آخر 7 أيام');makeChart(box,data.dashboard.series);}
  words(dst,'h2','آخر فواتير البيع');rows(dst,['الفاتورة','التاريخ','الدفع','الإجمالي'],sales.slice(0,5).map(x=>[x.number,x.day,'نقدي',fmt(x.amount)]));return;
 }
 if(routeView==='treasury'){
  const k=document.createElement('div');k.className='metrics';dst.append(k);card(k,'رصيد الصندوق',fmt(data.cash),'الحركات النقدية التجريبية');
  rows(dst,['التاريخ','الحساب','المستند','النوع','وارد','صادر'],docs.map(x=>[x.day,'الصندوق',x.number,typeName(x),x.number.startsWith('SI-')?fmt(x.amount):'—',x.number.startsWith('SI-')?'—':fmt(x.amount)]));return;
 }
 const tools=document.createElement('div');tools.className='toolbar-right';tool.append(tools);
 if(routeView==='sales'){tools.append(deskLink('pos','+ فاتورة بيع جديدة'),deskLink('return','مرتجع بيع نقدي'));}
 if(routeView==='purchases')tools.append(deskLink('buy','+ فاتورة شراء جديدة'));
 const filter=document.createElement('input');filter.id='desk-search';filter.type='search';filter.placeholder=(routeView==='stock'?'ابحث باسم الصنف':'ابحث برقم المستند')+' (F2)';filter.setAttribute('aria-label',filter.placeholder);tools.append(filter);
 const results=document.createElement('div');dst.append(results);
 const paint=()=>{results.replaceChildren();const query=filter.value.trim().toLowerCase();
  if(routeView==='stock'){rows(results,['الصنف','الكود','المتاح'],data.products.filter(x=>x.available!==null&&[x.name,x.id].join(' ').toLowerCase().includes(query)).map(x=>[x.name,x.id,x.available]),'لا توجد أصناف مطابقة');return;}
  const list=(routeView==='sales'?saleMoves:docs.filter(d=>d.number.startsWith('PI-'))).filter(x=>[x.number,x.original,x.day].join(' ').toLowerCase().includes(query));
  rows(results,['المستند','التاريخ','النوع','الضريبة','الإجمالي','مرجع المرتجع'],list.map(x=>[x.number,x.day,typeName(x),fmt(x.tax),fmt(x.amount),x.original||'—']),'لا توجد مستندات مطابقة');
 };filter.oninput=paint;paint();
}
function desktopReady(data){
 const standard=summaryPages.has(routeView);
 $('desk-area').hidden=!standard;$('workflow').hidden=standard;
 $('mast-title').textContent={home:'الرئيسية',pos:'نقطة البيع · فاتورة بيع جديدة',sales:'المبيعات',buy:'المشتريات · فاتورة شراء',purchases:'المشتريات',stock:'المخزون',treasury:'الخزينة',return:'المبيعات · مرتجع بيع نقدي'}[routeView];
 $('sidebar').hidden=false;$('workspace').hidden=false;
 $('design-theme').onclick=()=>{const d=document.documentElement;const t=d.dataset.theme==='dark'?'light':'dark';d.dataset.theme=t;try{localStorage.setItem('morv:theme:v1',t);}catch{}};
 try{document.documentElement.dataset.theme=localStorage.getItem('morv:theme:v1')==='dark'?'dark':'light';}catch{}
 $('design-refresh').onclick=async()=>{try{const fresh=await call('posSnapshot');if(standard)drawDesk(fresh);else render(fresh);}catch(e){if(standard)window.location.reload();else say(e.message,true);}};
 document.addEventListener('keydown',e=>{if(e.key==='F2'&&$('desk-search')){e.preventDefault();$('desk-search').focus();}});
 if(standard)drawDesk(data);
}
