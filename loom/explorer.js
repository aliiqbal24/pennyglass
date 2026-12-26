'use strict';
const $=id=>document.getElementById(id);
const money=n=>new Intl.NumberFormat('en-US',{style:'currency',currency:'USD'}).format(n/100);
const cuts=['request','writing','committed','reply','unread'];
const moments=['7 bytes read','Write open','Committed','Reply started','Reply queued'];
const modes=['deliver','abandon','renumber','repeat','split','parallel'];
const decisions=['Let it finish','Stop, no retry','One new key','Reuse the key','Two new keys','Same key twice'];
const scenarios=[
 'The service has read only the first seven bytes of a 32-byte TCP request. There is no database write yet.',
 'The service has staged the refund in a transaction. Another connection still sees an empty table.',
 'SQLite has committed the refund. The clerk has received no acknowledgment.',
 'The clerk has read the first 11 bytes of a 40-byte receipt. The refund is already committed.',
 'The clerk has 11 bytes in memory. All remaining 29 bytes are queued in TCP, still unread.'
];
const actions=[
 'The original service continues normally. The clerk reads a complete receipt on the same connection.',
 'The service stops and the clerk discards any incomplete reply. There is no retry or acknowledgment.',
 'The service stops. The clerk discards any incomplete reply and retries with a new key.',
 'The service stops. The clerk discards any incomplete reply and retries using the original key.',
 'Two new workers retry with different fresh keys. The second hits the first writer’s SQLite lock, then resumes after the first commits.',
 'Both workers retry with the original key. The second hits the first writer’s SQLite lock, then resumes. The unique key prevents another row.'
];
const values=[0,1,2].map(i=>JSON.parse(atob($('run'+i).textContent)));
const files=['refunds.json','refunds-cent.json','refunds-limit.json'];
const branch=(r,c,m)=>values[r].tree.children[cuts[c]].children[modes[m]];
const query=new URLSearchParams(location.search);
const param=(name,choices,def)=>choices.includes(query.get(name))?choices.indexOf(query.get(name)):def;
let run=param('run',['standard','cent','limit'],0),cut=param('cut',cuts,2),mode=param('mode',modes,4);
const opts=(list,type)=>list.map((s,i)=>'<button id="'+type+i+'" data-i="'+i+'">'+
   (type==='c'?'<span aria-hidden="true" class="grip"></span>':'')+'<span>'+s+'</span>'+
   (type==='m'?' <span class="factor" id="x'+i+'"></span><span class="sr" id="spoken'+i+'"></span>':'')+'</button>').join('');
$('cuts').innerHTML=opts(moments,'c');
$('modes').innerHTML=opts(decisions,'m');
$('packet').innerHTML='<g fill="none" stroke="#162c26" stroke-width="1.3">'+
  Array.from({length:3},(_,i)=>'<rect x="5" y="'+(22-i*9)+'" rx="6" width="158" height="73" fill="'+['#d8dfd2','#e8efdf','#fbfbf6'][i]+'"/>').join('')+
  Array.from({length:32},(_,i)=>'<rect x="'+(16+i%8*17.6)+'" y="'+(13+Math.floor(i/8)*14.6)+'" rx="1.5" width="13" height="10.4" stroke="'+(i<7?'#9c3f1e':'#87978a')+'" fill="'+(i<7?'#f8824a':'#e4ebdf')+'"/>').join('')+'</g>';
$('files').innerHTML=values.map((v,i)=>{
 let binary=atob($('run'+i).textContent);
 const link=URL.createObjectURL(new Blob([Uint8Array.from(binary,b=>b.charCodeAt(0))],{type:'application/json'}));
 return '<a href="'+link+'" download="'+files[i]+'"><b>'+money(v.cents)+'</b><span>'+v.run+'</span><span>'+(v.ms/1000).toFixed(3)+' s</span><strong>↓ '+files[i]+'</strong></a>';
}).join('');

function press(button,on){button.setAttribute('aria-pressed',String(on))}
function lines(id,fields){
  const dl=$(id);
  dl.replaceChildren();
  for(let [key,value] of fields){
    const row=document.createElement('div'),dt=document.createElement('dt'),dd=document.createElement('dd');
    dt.textContent=key;dd.textContent=value;row.append(dt,dd);dl.append(row);
  }
}
function evidence(r,p,b){
 const a=b.observation,s=a.before;
 $('entry').textContent=r.run;
 $('headline').textContent=moments[cut]+' / '+decisions[mode].toLowerCase();
 $('moment').textContent=scenarios[cut];
 $('attempt').textContent=actions[mode];
 lines('before',[
  ['Original key',s.clerk.key],['Transaction open',s.service.pending?'Yes':'No'],
  ['Visible to writer',money(s.service.staged)],['Visible to another reader',money(s.rows.reduce((n,row)=>n+row[1],0))],
  ['Clerk has read',s.clerk.read.length+' / 40 bytes'],['Waiting in TCP',s.queued.length+' bytes'],
  ['Parent capture',p.point],['Capture time',p.snapshot_ms+' ms']
 ]);
 lines('after',[
  ['Receipt key',a.receipt.slice(8,32)||'None'],['Second key',a.overlap?.receipt.slice(8,32)||'—'],
  ['Worker PIDs',a.overlap?a.overlap.first+' and '+a.overlap.second:'—'],
  ['Lock observed',a.overlap?.lock||'—'],['Ledger rows',a.rows.length],
  ['Child machine',b.machine],['Disk copy + fork',b.fork_ms+' ms'],
  ['Parent after forks',money(p.after.rows.reduce((n,row)=>n+row[1],0))]
 ]);
 $('json').textContent=JSON.stringify(b,null,2);
 document.querySelectorAll('.proofCard').forEach((card,i)=>{
   const first=i===0?0:2;
   card.classList.toggle('active',i===+(cut>=2));
   card.querySelector('p').textContent=r.tree.children[cuts[first]].state.sqlite_backup.sha256;
   card.querySelectorAll('button').forEach(el=>press(el,+el.dataset.jump===cut));
 });
}
$('backups').innerHTML=[[0,1],[2,3,4]].map((group,i)=>'<article class="proofCard"><h3>'+
 (i?'After commit · one row':'Before commit · empty')+'</h3><section>'+
 group.map(j=>'<button data-jump="'+j+'">'+moments[j]+'</button>').join('')+'</section><p></p></article>').join('');
document.querySelectorAll('[data-jump]').forEach(el=>el.onclick=()=>{cut=+el.dataset.jump;render();$('explore').scrollIntoView()});

const compact=matchMedia('(max-width:950px)');
function draw(){
 const area=$('visual').getBoundingClientRect();
 const node=id=>{
   const r=$(id).getBoundingClientRect();
   return {x:r.x-area.x,y:r.y-area.y+r.height/2,w:r.width};
 };
 function wire(a,b,offset=0){
   const x=a.x+a.w-2,X=b.x+2,y=a.y+offset,Y=b.y,D=(X-x)*.48;
   return 'M'+x+' '+y+' C'+(x+D)+' '+y+' '+(X-D)+' '+Y+' '+X+' '+Y;
 }
 const origin=node('origin'),receipt=node('paper'),cs=cuts.map((_,i)=>node('c'+i)),ms=modes.map((_,j)=>node('m'+j));
 const paths=[],active=[];
 if(!compact.matches){
   cs.forEach((c,i)=>{const w=wire(origin,c);paths.push(w);if(i===cut)active.push(w)});
 }
 cs.forEach((c,i)=>ms.forEach((m,j)=>{
   const w=wire(c,m,(j-2.5)*2);
   paths.push(w);
   if(i===cut&&j===mode)active.push(w);
 }));
 if(!compact.matches){
   const w=wire(ms[mode],receipt);active.push(w);
 }
 $('paths').innerHTML='<path d="'+paths.join(' ')+'" opacity=".66"/>';
 $('chosen').innerHTML=active.map((w,i)=>'<path class="'+(i||compact.matches?'out':'')+'" d="'+w+'"/><path class="dash" d="'+w+'"/>').join('');
}
function render(){
 const r=values[run],p=r.tree.children[cuts[cut]],b=branch(run,cut,mode),a=b.observation;
 const original=r.initial.clerk.key, n=a.rows.length,sum=a.rows.reduce((total,row)=>total+row[1],0),extra=sum-r.cents;
 const good=extra===0&&!!a.receipt;
 $('explore').className=(good?'good':n<2?'warn':'')+(run===2?' limit':'');
 $('fragment').textContent=r.initial.service.received+'…';
 document.querySelectorAll('[data-run]').forEach(el=>press(el,+el.dataset.run===run));
 cuts.forEach((_,i)=>press($('c'+i),cut===i));
 modes.forEach((_,j)=>{
   const count=branch(run,cut,j).observation.rows.length;
   press($('m'+j),mode===j);
   $('x'+j).textContent=count+'×';
   $('x'+j).dataset.count=count;
   $('spoken'+j).textContent=', '+count+(count===1?' refund':' refunds');
 });
 $('total').textContent=money(sum);
 $('balance').textContent=extra>0?money(extra)+' extra':good?'Paid once':n?'No receipt':'Refund missing';
 $('rowcount').textContent=n+(n===1?' row':' rows');
 const rows=a.rows.slice().sort((x,y)=>+(y[0]===original)-+(x[0]===original));
 const short=innerWidth<390&&run===2?4:7;
 $('rows').innerHTML=rows.map(([key,cents])=>'<div><span title="'+key+'">'+key.slice(0,short)+'…</span><span>'+money(cents)+'</span></div>').join('')||'<div>No payments recorded</div>';
 let bar='';
 for(let ch of b.machine.slice(4)){
   const number=parseInt(ch,16);
   bar+='<path stroke="#162c26" stroke-width="'+(1+number%4)+'" d="M'+(4+bar.split('path').length*7)+' 0v25"/>';
 }
 $('barcode').innerHTML='<svg aria-hidden="true" width="100%" height="100%" viewBox="0 0 150 25" preserveAspectRatio="none">'+bar+'</svg>';
 let message;
 const committed=p.state.rows.length>0;
 const lead=committed?'The original refund committed.':'The original refund never committed.';
 if(mode===0)message='The service finishes normally. The clerk receives one complete receipt.';
 if(mode===1)message=committed?'The refund committed. Without a retry, the clerk gets no receipt.':'No commit and no retry. The refund never reaches the ledger.';
 if(mode===2)message=committed?'The first refund committed. A new key records a second refund.':lead+' The new key pays once.';
 if(mode===3)message=committed?'The first refund committed. SQLite recognizes its key and skips the duplicate.':lead+' Retrying the same key records one refund.';
 if(mode===4)message=lead+' Each fresh key records another refund.';
 if(mode===5)message='Both writers contend for the lock. Reusing one key leaves just one refund.';
 $('meaning').innerHTML='<b>'+money(r.cents)+' → '+money(sum)+'</b> &nbsp; '+message;
 $('compareLabel').textContent=['Try two new keys','Retry the same key','Reuse the original key','Try a new key','Reuse one key twice','Try two new keys'][mode];
 evidence(r,p,b);
 draw();
}
$('compare').onclick=()=>{mode=[4,3,3,2,5,4][mode];render()};
document.querySelectorAll('[data-run]').forEach(el=>el.onclick=()=>{run=+el.dataset.run;render()});
function bind(group,set){
 const parent=$(group),items=[...parent.querySelectorAll('button')];
 let dragging=null;
 function pick(i,focus=false){if(focus)items[i].focus({preventScroll:true});set(i);render()}
 items.forEach((b,i)=>b.onclick=()=>pick(i));
 parent.addEventListener('keydown',event=>{
   const i=items.indexOf(event.target);
   const next={ArrowUp:(i+items.length-1)%items.length,ArrowDown:(i+1)%items.length,Home:0,End:items.length-1}[event.key];
   if(next!==undefined){event.preventDefault();pick(next,true)}
 });
 parent.onpointerdown=e=>{
   if(e.pointerType==='touch'||!e.isPrimary||e.button!==0)return;
   const b=e.target.closest('button');
   if(!b)return;
   parent.setPointerCapture(e.pointerId);
   dragging={id:e.pointerId,last:+b.dataset.i};
   pick(dragging.last,true);
 };
 parent.onpointermove=e=>{
   if(dragging?.id!==e.pointerId)return;
   const i=items.findIndex(b=>{const r=b.getBoundingClientRect();return e.clientY>=r.top&&e.clientY<=r.bottom});
   if(i!==-1&&dragging.last!==i){dragging.last=i;pick(i,true)}
 };
 parent.onpointerup=parent.onlostpointercapture=parent.onpointercancel=()=>dragging=null;
}
bind('cuts',i=>cut=i);
bind('modes',j=>mode=j);
window.addEventListener('resize',render);
document.fonts.ready.then(draw);
new ResizeObserver(draw).observe($('visual'));
render();

const cinema=$('cinema'), movie=cinema.querySelector('video');
const standalone=location.protocol==='file:' && location.pathname.endsWith('/examples/refunds.html');
if(standalone){
 document.querySelectorAll('a[href="index.html"]').forEach(a=>a.href="report.html");
 document.querySelectorAll('.webAsset').forEach(a=>a.hidden=true);
}
document.querySelector('a.film').addEventListener('click',event=>{
 if(event.metaKey||event.ctrlKey||event.shiftKey||!cinema.showModal)return;
 event.preventDefault();
 cinema.showModal();
 movie.play().catch(()=>{});
});
cinema.querySelector('button').onclick=()=>cinema.close();
cinema.onclose=()=>movie.pause();
