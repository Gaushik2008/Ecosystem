const $=s=>document.querySelector(s),R=Math.random,TAU=Math.PI*2,calm=matchMedia('(prefers-reduced-motion:reduce)').matches;
const col=()=>getComputedStyle(document.body).getPropertyValue('--c').trim(),col2=()=>getComputedStyle(document.body).getPropertyValue('--c2').trim();
function fit(c){const d=Math.min(devicePixelRatio||1,2),w=c.clientWidth,h=c.clientHeight;if(c.width!==Math.round(w*d)||c.height!==Math.round(h*d)){c.width=w*d;c.height=h*d}const x=c.getContext('2d');x.setTransform(d,0,0,d,0,0);x.clearRect(0,0,w,h);return[x,w,h]}
['radar','wave'].forEach(i=>{const c=$('#'+i);c.style.height=c.getAttribute('height')+'px'});
function log(m){const p=document.createElement('p'),b=document.createElement('b');b.textContent=new Date().toTimeString().slice(0,8)+' ';p.append(b,m);$('#log').append(p);$('#log').scrollTop=1e6;while($('#log').children.length>40)$('#log').firstChild.remove()}
let typing,energy=0;
function say(t){clearInterval(typing);let i=0;$('#say').textContent='';energy=1;typing=setInterval(()=>{$('#say').textContent=t.slice(0,++i);energy=Math.max(energy,.6);if(i>=t.length)clearInterval(typing)},22)}
const TABS={hq:'Home',dash:'Dashboard',graph:'Graph',planner:'Planner',agent:'Agents',project:'Projects',hack:'Hackathons',intern:'Internships',review:'Review',system:'System'};
const ST={planner:['To do','Done'],agent:['Idea','Building','Testing','Live'],project:['Idea','Building','Paused','Shipped'],hack:['Watching','Registered','Building','Submitted','Finished'],intern:['Wishlist','Applied','Test','Interview','Offer','Closed']};
const KEY='halcyon-hq-v1';let tab='hq',items=[];
const uid=()=>Date.now().toString(36)+R().toString(36).slice(2,6);
const item=(k,t,d='',st=0)=>({id:uid(),k,t,d,st});
function valid(a){return Array.isArray(a)&&a.every(i=>i&&ST[i.k]&&typeof i.t==='string'&&typeof i.id==='string'&&typeof i.d==='string'&&Number.isInteger(i.st)&&ST[i.k][i.st])}
/* backend: items, dashboard and timer persist in the local Ecosystem server */
const TOKEN=(()=>{const q=new URLSearchParams(location.hash.slice(1)),h=q.get('token');if(q.has('session')){location.replace('/assistant'+location.hash);return ''}/* chat-session links made before the Command Centre became the landing page */if(h){sessionStorage.setItem('ecosystem-token',h);history.replaceState(null,'',location.pathname)}return h||sessionStorage.getItem('ecosystem-token')||''})();
let version=0,ready=false,saving=null,dirty=false,online=false,link='connecting',health=null;
async function api(path,method='GET',data){const o={method,headers:{Authorization:'Bearer '+TOKEN},cache:'no-store'};if(data!==undefined){o.headers['Content-Type']='application/json';o.body=JSON.stringify(data)}
const r=await fetch('/v1'+path,o),j=await r.json().catch(()=>({}));if(r.status===401)throw Object.assign(new Error('This link stopped working because JARVIS was restarted. Run “jarvis-hub dashboard” and open the link it prints.'),{status:401});if(!r.ok&&r.status!==409)throw Object.assign(new Error(j.error||'Request failed.'),{status:r.status});return{status:r.status,body:j}}
function adopt(st){version=st.version;items=st.items;if(st.dash&&dvalid(st.dash))D=st.dash;render()}
async function pull(){adopt((await api('/hq')).body)}
/* only the fields the server stores are sent; the planner's working copies stay in the page */
const wire=i=>({id:i.id,k:i.k,t:i.t,d:i.d,st:i.st,...(i.dn?{dn:i.dn}:{}),...(i.x?{x:i.x}:{})});
function save(){if(!ready)return;dirty=true;if(!saving)saving=flush()}
async function flush(){let fresh=false;try{while(dirty){dirty=false;const r=await api('/hq/state','POST',{items:items.map(wire),dash:D,base_version:version});
if(r.status===409){adopt(r.body.state);say('Another window changed this first. Your last change was not saved; please redo it.');log('save conflict · reloaded');dirty=false}else{version=r.body.version;fresh=r.body.spawned>0}}if(fresh)await pull()}
catch(e){say(e.message+' Changes are not saved.');log('save failed');dirty=false}finally{saving=null}}
const iso=(d=new Date())=>new Date(d-d.getTimezoneOffset()*6e4).toISOString().slice(0,10);
const days=d=>Math.round((Date.parse(d)-Date.parse(iso()))/864e5);
const closed=i=>(i.k==='planner'&&i.st===1)||(i.k==='agent'&&i.st===3)||(i.k==='project'&&i.st===3)||(i.k==='hack'&&i.st>=3)||(i.k==='intern'&&i.st>=4);
const DATED={hack:[['submission','submission']],intern:[['interview','interview'],['followup','follow-up']]};
const upcoming=()=>items.flatMap(i=>[i,...(DATED[i.k]||[]).filter(([f])=>i.x?.[f]).map(([f,n])=>({...i,t:i.t+' · '+n,d:i.x[f]}))]).filter(i=>i.d&&!closed(i)).sort((a,b)=>a.d.localeCompare(b.d));
/* per-kind details persisted with the item (server validates the same keys) */
const DETAILS={planner:[['repeat','Repeat','select'],['note','Notes']],project:[['repo','Repository','url'],['progress','Progress / milestones'],['note','Notes']],agent:[['repo','Repository','url'],['note','Notes']],
hack:[['link','Link','url'],['team','Team'],['round','Round'],['submission','Submission due','date'],['result','Result'],['note','Notes']],
intern:[['company','Company'],['role','Role'],['link','Application link','url'],['applied','Applied on','date'],['interview','Interview','date'],['followup','Follow up','date'],['note','Notes']]};
const openDetails=new Set();
function details(i){const box=el('details'),sum=el('summary','Details');box.open=openDetails.has(i.id);box.ontoggle=()=>box.open?openDetails.add(i.id):openDetails.delete(i.id);box.append(sum);const g=el('div',null,'xgrid');
for(const[f,label,type]of DETAILS[i.k]){const l=el('label',label),inp=el(type==='select'?'select':'input');if(type==='select')['','daily','weekdays','weekly','monthly'].forEach(o=>inp.add(new Option(o||'Never',o)));else inp.type=type||'text';if(type!=='select')inp.maxLength=1000;inp.value=i.x?.[f]||'';if(type==='date')inp.style.colorScheme='dark';
inp.onchange=()=>{i.x={...(i.x||{}),[f]:inp.value.trim()};if(!i.x[f])delete i.x[f];if(!Object.keys(i.x).length)delete i.x;save();vitals()};l.append(inp);g.append(l)}
box.append(g);return box}
const when=d=>{const n=days(d);return n<0?`${-n}d late`:n===0?'today':n===1?'tomorrow':`in ${n}d`};
const el=(tag,text,cls)=>{const e=document.createElement(tag);if(text!=null)e.textContent=text;if(cls)e.className=cls;return e};
const btn=(t,f)=>{const b=el('button',t);b.type='button';b.onclick=f;return b};
const NAV_ICONS={
 hq:'M3 11l9-8 9 8M5 10v10h14V10',dash:'M12 3a9 9 0 1 0 0 18 9 9 0 1 0 0-18M12 12l5-5M7 16h10',
 graph:'M6 3a3 3 0 1 0 0 6 3 3 0 1 0 0-6M18 6a3 3 0 1 0 0 6 3 3 0 1 0 0-6M9 15a3 3 0 1 0 0 6 3 3 0 1 0 0-6M9 7l6 1M7 9l1 6M16 12l-5 4',
 planner:'M4 5h16v16H4zM4 10h16M9 3v4M15 3v4',agent:'M5 8h14v11H5zM12 8V4M9 13v1M15 13v1',
 project:'M12 3l9 5-9 5-9-5zM3 13l9 5 9-5',hack:'M13 3L5 14h6l-1 7 9-12h-6z',
 intern:'M3 8h18v12H3zM9 8V5h6v3',review:'M4 20V10M10 20V4M16 20v-7M22 20H2',
 system:'M4 5h16v12H4zM8 21h8M12 17v4M8 10h8'
};
function navIcon(key){const ns='http://www.w3.org/2000/svg',svg=document.createElementNS(ns,'svg'),path=document.createElementNS(ns,'path');svg.setAttribute('viewBox','0 0 24 24');svg.setAttribute('aria-hidden','true');svg.setAttribute('fill','none');svg.setAttribute('stroke','currentColor');svg.setAttribute('stroke-width','1.8');svg.setAttribute('stroke-linecap','round');svg.setAttribute('stroke-linejoin','round');path.setAttribute('d',NAV_ICONS[key]);svg.append(path);return svg}
function vitals(){const by=k=>items.filter(i=>i.k===k),pl=by('planner').filter(i=>!i.d||i.d<=iso());
const m=[['Tasks done',pl.filter(closed).length,pl.length],['Builds shipped',[...by('agent'),...by('project')].filter(closed).length,by('agent').length+by('project').length],['Hacks submitted',by('hack').filter(closed).length,by('hack').length],['Applied',by('intern').filter(i=>i.st>0).length,by('intern').length]];
const done=m.reduce((t,row)=>t+row[1],0),all=m.reduce((t,row)=>t+row[2],0),top=el('div',null,'mv-top');
top.append(el('b',(all?Math.round(done/all*100):0)+'%'),el('span',all?done+' of '+all+' complete':'Nothing tracked yet'));
const meta=[['planner','#7aa2ff','Plan a task','to do today'],['project','#a5aefc','Add a build','to ship'],['hack','#8ec5ff','Add a hackathon','to submit'],['intern','#79d4bb','Track a role','to apply']];
$('#meters').replaceChildren(top,...m.map(([n,a,b],idx)=>{const[key,color,empty,left]=meta[idx],row=btn('',()=>go(key)),head=el('span',null,'mv-h'),bar=el('span',null,'mv-bar');
row.className='mv-row';row.style.setProperty('--k',color);head.append(el('span',n),el('b',b?a+' / '+b:'–'));const parts=Math.min(b,12)||1;
for(let k=0;k<parts;k++){const seg=el('i'),f=el('u');f.style.width=(b?Math.max(0,Math.min(1,a/b*parts-k))*100:0)+'%';seg.append(f);bar.append(seg)}
row.append(head,bar,el('small',!b?empty:a===b?'All done':(b-a)+' '+left));row.setAttribute('aria-label',n+', '+a+' of '+b+'. Open section');return row}));
const u=upcoming();$('#due').replaceChildren(...(u.length?u.slice(0,5).map(i=>{const p=el('p');p.append(el('span',i.t),el('small',when(i.d)));return p}):[el('p','Add a date to any entry and it shows up here.')]));
$('#contacts').textContent=u.filter(i=>days(i.d)<=30).length+' due or overdue'}
function add(k,t,d){items.push(item(k,t,d));save();log('added '+t);render()}
function row(i){const r=el('div',null,'row'+(closed(i)?' done':'')),name=el('span',i.t);
const info=el('small',(tab==='planner'&&i.k!=='planner'?TABS[i.k]+' · ':''),i.d&&!closed(i)&&days(i.d)<0?'late':'');if(i.d)info.textContent+=when(i.d);
const sel=el('select');sel.setAttribute('aria-label','Status of '+i.t);ST[i.k].forEach((v,n)=>sel.add(new Option(v,n)));sel.value=i.st;sel.onchange=()=>{i.st=+sel.value;save();render();energy=1;waves.push(0)};
const date=el('input');date.type='date';date.value=i.d;date.setAttribute('aria-label','Date for '+i.t);date.onchange=()=>{i.d=date.value;save();render()};
const del=btn('✕',()=>{const at=items.indexOf(i);items.splice(at,1);save();render();const u=$('#undo');u.hidden=false;u.textContent='UNDO DELETE: '+i.t;u.setAttribute('aria-label','Undo delete of '+i.t);clearTimeout(u.t);u.t=setTimeout(()=>u.hidden=true,6000);u.onclick=()=>{items.splice(at,0,i);save();render();u.hidden=true}});del.setAttribute('aria-label','Delete '+i.t);
if(i.k==='planner'){const c=check(!!i.st,'Mark '+i.t+(i.st?' not done':' done'),()=>{i.st=i.st?0:1;save();render()});r.classList.add('task');r.append(c)}
r.append(name,info,date,sel,del);if(DETAILS[i.k])r.append(details(i));return r}
function render(){vitals();
$('#nav').replaceChildren(...Object.entries(TABS).map(([k,v])=>{const q=items.filter(i=>!closed(i)&&(k==='planner'?i.d&&days(i.d)<=0:i.k===k)).length,b=btn(v,()=>k==='graph'?openWorkGraph():go(k));b.prepend(navIcon(k));if(q)b.append(el('em',q));b.setAttribute('aria-current',k===tab);return b}));
if(tab==='graph'&&!G.loaded){G.loaded=true;loadReal()}
const hq=tab==='hq';$('.app').classList.toggle('wide',!hq);$('.app').dataset.tab=tab;document.body.dataset.tab=tab;$('.core').hidden=!hq;const bd=$('#board');bd.hidden=hq;if(hq)return;
if(tab==='dash'){renderDash(bd);return}
if(tab==='graph'){renderGraph(bd);return}
if(tab==='system'){renderSystem(bd);return}
if(tab==='review'){renderReview(bd);return}
const f=el('form',null,'add'),n=el('input'),d=el('input'),go_=el('button','Add');n.type='text';n.required=true;n.placeholder=tab==='planner'?'New task':'New entry';n.setAttribute('aria-label','Name');d.type='date';d.setAttribute('aria-label','Date');if(tab==='planner')d.value=iso();go_.type='submit';f.append(n,d,go_);
f.onsubmit=e=>{e.preventDefault();if(n.value.trim()){add(tab,n.value.trim(),d.value);$('#board .add input[type=text]').focus()}};
bd.replaceChildren(el('h2',TABS[tab]),f);
const list=(title,a)=>{if(!a.length)return;bd.append(el('h2',title),...a.map(row))};
const by=(a,b)=>closed(a)-closed(b)||(a.d||'9999').localeCompare(b.d||'9999');
if(tab==='planner'){const t=iso(),all=items.slice().sort(by);
list('OVERDUE',all.filter(i=>i.d&&i.d<t&&!closed(i)));list('TODAY',all.filter(i=>i.d===t));list('NEXT 7 DAYS',all.filter(i=>i.d&&days(i.d)>0&&days(i.d)<=7));list('LATER',all.filter(i=>i.d&&days(i.d)>7));list('NO DATE',all.filter(i=>!i.d&&i.k==='planner'))}
else{const a=items.filter(i=>i.k===tab).sort(by);a.length?bd.append(...a.map(row)):bd.append(el('p','Nothing here yet. Add your first entry.'))}
if(tab==='planner'){const tools=el('div',null,'tools'),box=el('textarea');box.hidden=true;box.setAttribute('aria-label','Backup text');
tools.append(btn('Copy backup',()=>{box.hidden=false;box.value=JSON.stringify({items,dash:D});box.select();navigator.clipboard?.writeText(box.value).then(()=>say('Backup copied.'),()=>say('Copy the selected text.'))}),
btn('Restore',()=>{if(box.hidden||!box.value.trim()){box.hidden=false;box.value='';say('Paste your backup, then press restore again.');return}try{const j=JSON.parse(box.value),a=Array.isArray(j)?j:j.items;if(!valid(a)||(j.dash&&!dvalid(j.dash)))throw 0;items=a;if(j.dash)D=j.dash;save();render();say('Backup restored.')}catch{say('That is not a valid backup.')}}));
bd.append(tools,box)}}
const DKEY='jarvis-dash-v1';
const blank=()=>({top:{},water:{},sleep:{},focus:{},mood:{},energy:{},line:{},pages:{},book:'',goal:'',wheel:[5,5,5,5,5,5],habits:['Code for 1 hour','Solve a DSA problem','Move for 30 minutes','Plan tomorrow'].map(n=>({n,days:{}}))});
const obj=o=>o&&typeof o==='object'&&!Array.isArray(o);
function dvalid(d){return obj(d)&&['top','water','sleep','focus','mood','energy','line','pages'].every(k=>obj(d[k]))&&Object.values(d.top).every(a=>Array.isArray(a)&&a.every(x=>obj(x)&&typeof x.t==='string'))&&typeof d.book==='string'&&typeof d.goal==='string'&&Array.isArray(d.wheel)&&d.wheel.length===6&&d.wheel.every(n=>n>=1&&n<=10)&&Array.isArray(d.habits)&&d.habits.every(h=>obj(h)&&typeof h.n==='string'&&obj(h.days))}
let D=blank();
function dsave(){save();render()}
const ago=n=>{const d=new Date();d.setDate(d.getDate()-n);return iso(d)};
const streak=h=>{let n=h.days[ago(0)]?0:1,c=0;while(h.days[ago(n)]){c++;n++}return c};
const WD=['sun','mon','tue','wed','thu','fri','sat'];
function parseLine(line){let t=line.trim(),d=iso();const m=t.match(/(?:^|\s)(today|tomorrow|sun|mon|tue|wed|thu|fri|sat|\d{4}-\d\d-\d\d)(?=\s|$)/i);
if(m){const w=m[1].toLowerCase(),x=new Date();if(w==='tomorrow'){x.setDate(x.getDate()+1);d=iso(x)}else if(WD.includes(w)){x.setDate(x.getDate()+(WD.indexOf(w)-x.getDay()+7)%7);d=iso(x)}else if(w!=='today')d=w;t=(t.slice(0,m.index)+t.slice(m.index+m[0].length)).trim()}
return[t||line.trim(),d]}
function card(title,cls,...kids){const c=el('div',null,'card '+(cls||''));c.append(el('h2',title),...kids);return c}
function field(value,ph,done,type='text'){const i=el('input');i.type=type;i.value=value;i.placeholder=ph;i.setAttribute('aria-label',ph);i.onchange=()=>done(i.value);return i}
function line(...kids){const d=el('div',null,'ln');d.append(...kids);return d}
function check(on,label,f){const b=btn(on?'✓':'',f);b.className='ck';b.setAttribute('aria-pressed',on);b.setAttribute('aria-label',label);return b}
function bars(map,max,unit){const w=el('div',null,'bars');for(let n=6;n>=0;n--){const k=ago(n),v=+map[k]||0,c=el('div'),f=el('i');f.style.height=Math.min(100,v/max*100)+'%';c.title=k+': '+v+unit;c.append(f,el('small',WD[new Date(k+'T12:00').getDay()][0].toUpperCase()));w.append(c)}return w}
function stepper(map,step,max,unit,goal){const t=iso(),v=+map[t]||0,set=n=>{map[t]=Math.max(0,Math.min(max,n));energy=1;dsave()};
return line(el('b',v+unit,'big'),el('small','/ '+goal+unit),btn('−',()=>set(v-step)),btn('+',()=>set(v+step)))}
function wheel(){const names=['BODY','MIND','SKILLS','CAREER','PEOPLE','FUN'],c=el('canvas');c.className='w';c.style.height='190px';
const draw=()=>{if(!c.clientWidth)return;const[x,w,h]=fit(c),r=h/2-22,pt=(i,k)=>[w/2+Math.cos(i*TAU/6-TAU/4)*r*k,h/2+Math.sin(i*TAU/6-TAU/4)*r*k],poly=k=>{x.beginPath();names.forEach((_,i)=>x[i?'lineTo':'moveTo'](...pt(i,k(i))));x.closePath()};
x.strokeStyle=col();x.globalAlpha=.25;[.33,.66,1].forEach(k=>{poly(()=>k);x.stroke()});x.globalAlpha=.35;x.fillStyle=col();poly(i=>D.wheel[i]/10);x.fill();x.globalAlpha=1;x.stroke();x.fillStyle='#cfe8ff';x.font="10px 'JetBrains Mono',monospace";x.textAlign='center';x.textBaseline='middle';names.forEach((n,i)=>x.fillText(n,...pt(i,1.2)))};
requestAnimationFrame(draw);
return[c,...names.map((n,i)=>{const s=field(D.wheel[i],n+' score',v=>{D.wheel[i]=+v;dsave()},'range');s.min=1;s.max=10;s.value=D.wheel[i];s.oninput=()=>{D.wheel[i]=+s.value;draw()};return line(el('small',n),s)})]}
function renderDash(bd){const top=bd.scrollTop,t=iso(),now=new Date(),tasks=items.filter(i=>i.k==='planner'&&(i.d===t||(i.d&&i.d<t&&!i.st))),tp=D.top[t]||[];
const total=tasks.length+D.habits.length,done=tasks.filter(i=>i.st).length+D.habits.filter(h=>h.days[t]).length,pct=total?Math.round(done/total*100):0;
const ring=el('div',null,'ring');ring.style.setProperty('--v',pct);ring.append(el('b',pct+'%'));
const h=now.getHours(),hero=card(now.toLocaleDateString('en-IN',{weekday:'long'}).toUpperCase(),'wide hero',line((()=>{const d=el('div');d.append(el('div',now.toLocaleDateString('en-IN',{day:'numeric',month:'short'}).toUpperCase(),'date'),el('div',(h<12?'Good morning':h<17?'Good afternoon':'Good evening')+', Gaushik.'),el('small',`${done} of ${total} done today · ${days('2027-01-01')>0?days('2027-01-01')+' days to 2027':'2027 is on'}`));return d})(),ring));
const dump=el('textarea');dump.placeholder='One thought per line\nrevise DSA tomorrow\ncall team fri 7pm';dump.setAttribute('aria-label','Brain dump');dump.value=window.jdraft||'';dump.oninput=()=>window.jdraft=dump.value;
const sort=btn('Give it to Jarvis',()=>{const l=dump.value.split('\n').filter(x=>x.trim());if(!l.length)return;window.jdraft='';organise(dump.value)});
const top3=card('TOP 3','',...[0,1,2].map(n=>{const e=tp[n]||{t:'',done:false},put=o=>{const a=[0,1,2].map(i=>tp[i]||{t:'',done:false});a[n]={...e,...o};D.top[t]=a;dsave()};return line(check(e.done,'Priority '+(n+1)+' done',()=>put({done:!e.done})),field(e.t,'Priority '+(n+1),v=>put({t:v})))}));
const plan=card("TODAY'S PLAN",'',...(tasks.length?tasks.map(i=>line(check(!!i.st,i.t,()=>{i.st=i.st?0:1;save();render()}),el('span',i.t,i.st?'off':''),el('small',i.d<t?'late':''))):[el('p','Clear. Add a thought above.')]),field('','Add to today',v=>{if(v.trim()){const[n,d]=parseLine(v);add('planner',n,d)}}));
const water=el('div',null,'tank'),fill=el('i');fill.style.height=Math.min(100,(+D.water[t]||0)/8*100)+'%';water.append(fill);
const habits=card('HABITS','',...D.habits.map((hb,n)=>line(check(!!hb.days[t],hb.n,()=>{hb.days[t]?delete hb.days[t]:hb.days[t]=1;energy=1;dsave()}),el('span',hb.n),el('small',streak(hb)+'d streak'),btn('✕',()=>{if(confirmDel===n){D.habits.splice(n,1);confirmDel=-1;dsave()}else{confirmDel=n;say('Tap the cross again to remove that habit.')}}))),field('','New habit',v=>{if(v.trim()){D.habits.push({n:v.trim(),days:{}});dsave()}}));
const scale=(map,label,names)=>line(el('small',label),...names.map((n,i)=>{const b=btn(n,()=>{map[t]=i+1;dsave()});b.setAttribute('aria-pressed',map[t]===i+1);return b}));
const week=el('div',null,'week');for(let n=0;n<7;n++){const x=new Date();x.setDate(x.getDate()+n);const k=iso(x),c=el('div');c.append(el('b',WD[x.getDay()].toUpperCase()+' '+x.getDate()),...items.filter(i=>i.d===k&&!closed(i)).map(i=>el('p',i.t)));week.append(c)}
const heat=el('div',null,'heat');for(let n=111;n>=0;n--){const k=ago(n),v=D.habits.filter(a=>a.days[k]).length,c=el('i');c.style.opacity=v?.3+.7*v/Math.max(1,D.habits.length):.08;c.title=k+': '+v+' habits';heat.append(c)}
const notes=Object.keys(D.line).sort().reverse().filter(k=>k!==t&&D.line[k]).slice(0,3);
const g=el('div',null,'dash');g.append(hero,card('CLEAR YOUR HEAD','wide',dump,sort),plan,top3,
card('WATER','',water,stepper(D.water,1,20,'',8)),card('SLEEP','',stepper(D.sleep,.5,16,'h',8),bars(D.sleep,10,'h')),card('FOCUS','',stepper(D.focus,15,720,'m',120),bars(D.focus,180,'m'),btn('Start 25 min',()=>run('timer 25'))),
habits,card('READING','',field(D.book,'Book title',v=>{D.book=v;dsave()}),stepper(D.pages,5,999,'',20)),card('CHECK-IN','',scale(D.mood,'Mood',['1','2','3','4','5']),scale(D.energy,'Energy',['1','2','3','4','5'])),
card('ONE LINE A DAY','',field(D.line[t]||'','What is worth remembering today?',v=>{D.line[t]=v;dsave()}),...notes.map(k=>el('p',k.slice(5)+'  '+D.line[k]))),
card('2027 GOAL','',field(D.goal,'The one thing for 2027',v=>{D.goal=v;dsave()}),el('div',D.goal||'Not set yet','goal')),card('LIFE BALANCE','',...wheel()),
card('THE WEEK','full',week),card('CONSISTENCY · 16 WEEKS','full',heat));
bd.replaceChildren(g);bd.scrollTop=top}
/* Review uses the same server-backed data as Home and Dashboard. */
function renderReview(bd){
 const a=Array.from({length:14},(_,i)=>ago(13-i)),done=Object.fromEntries(a.map(d=>[d,items.filter(i=>i.dn===d).length]));
 const sum=(map,dates)=>dates.reduce((n,d)=>n+(+map[d]||0),0),trend=(map,unit)=>el('p','Last 7 days: '+sum(map,a.slice(7))+unit+' · previous 7: '+sum(map,a.slice(0,7))+unit);
 const flow=(k)=>ST[k].map((name,n)=>{const r=el('div',null,'row2 flow'),count=items.filter(i=>i.k===k&&i.st===n).length,m=Math.max(1,...ST[k].map((_,j)=>items.filter(i=>i.k===k&&i.st===j).length));r.style.setProperty('--w',count/m*100+'%');r.append(el('span',name),el('b',count));return r});
 const chart=(map,unit)=>{const w=el('div',null,'bars'),max=Math.max(1,...a.map(d=>+map[d]||0));a.forEach(d=>{const c=el('div'),f=el('i');f.style.height=(+map[d]||0)/max*100+'%';c.title=d+': '+(+map[d]||0)+unit;c.append(f,el('small',d.slice(8)));w.append(c)});return w};
 const habits=D.habits.map(h=>{const n=a.slice(7).filter(d=>h.days[d]).length,r=el('div',null,'row2'),tr=el('div',null,'track'),fill=el('i');r.append(el('span',h.n),el('b',n+'/7'));fill.style.width=n/7*100+'%';tr.append(fill);const w=el('div');w.append(r,tr);return w});
 const stuck=items.filter(i=>!closed(i)&&(!i.d||days(i.d)<0)).slice(0,12);
 const g=el('div',null,'dash');g.append(card('Completed entries','',trend(done,''),chart(done,'')),card('Focus time','',trend(D.focus,' min'),chart(D.focus,' min')),card('Habits · last 7 days','',...(habits.length?habits:[el('p','No habits yet.')])),...['agent','project','hack','intern'].map(k=>card(TABS[k]+' pipeline','',...flow(k))),card('Needs attention','',...(stuck.length?stuck.map(i=>btn(i.t+' · '+(i.d?when(i.d):'no date'),()=>go(i.k))):[el('p','No overdue or undated open entries.')])));
 bd.replaceChildren(el('h2','Review'),g)
}
let confirmDel=-1;
const G={src:'work',ext:null,pos:new Map(),cam:null,sel:null,q:'',run:0,real:{memories:[],projects:[]}};
const PAL=['#6f9fd8','#8b93c9','#6db0b4','#b9a37a','#b58a9c','#8fa98a','#9aa7b8','#c2906f'];
function workGraph(){return linkReal(baseGraph())}
function baseGraph(){const nodes=[{id:'me',label:'Gaushik',r:13,c:'#fff',info:'You'}],links=[],tags={};
Object.entries(TABS).filter(([k])=>ST[k]).forEach(([k,name],n)=>{const a=items.filter(i=>i.k===k),done=a.filter(closed).length;nodes.push({id:k,label:name,r:9,c:PAL[n],group:k,hub:true,info:`${done} of ${a.length} complete`});links.push(['me',k,'area']);
a.forEach(i=>{const p=i.st/(ST[k].length-1);nodes.push({id:i.id,label:i.t,r:6,c:PAL[n],group:k,p,info:ST[k][i.st]+(i.d?' · '+when(i.d):''),late:i.d&&!closed(i)&&days(i.d)<0});links.push([k,i.id,'contains']);
(i.t.match(/#[\w-]+/g)||[]).forEach(t=>{const id=t.toLowerCase();if(!tags[id]){tags[id]=1;nodes.push({id,label:t,r:5,c:'#8fa6c8',info:'Tag'})}links.push([i.id,id,'tagged'])})})});
return{nodes,links}}
function sampleGraph(){const groups={
'Agents':['Research agent','Planner agent','Review agent','Scraper agent','Summariser','Router','Evaluator','Memory store','Tool registry','Prompt library','Retriever','Citation checker','Scheduler','Notifier','Guardrails','Trace logger','Embedding job','Reranker','Intent parser','Report writer','Task queue','Retry policy','Context builder','Cost tracker'],
'Projects':['Brief analyser','Risk scoring','Exam prep app','Campaign board','Year planner','Workspace editor','Auth flow','Dashboard UI','REST API','Database schema','Live updates','Deploy pipeline','Landing page','Settings page','Search index','File upload','Billing mock','Test suite','Error tracking','Theme system','Onboarding','Export to PDF','Offline cache','Rate limiter'],
'Skills':['Python','Java','C','TypeScript','React','FastAPI','PostgreSQL','Supabase','Git','Linux','Vercel','Docker','SQL','Data structures','Algorithms','System design','OOP','Networking','Operating systems','CSS','Node.js','REST','Testing','Security basics'],
'Hackathons':['Idea pitch','Problem statement','Team sync','Prototype','Demo video','Slide deck','Judging notes','Round 1','Round 2','Final demo','Mentor feedback','Submission','Architecture sketch','User interviews','MVP scope','Bug bash','README','Live demo link','Timeline','Retrospective','Sponsor API','Design mockups','Load check','Certificate'],
'Internships':['Resume v1','Resume v2','Cover letter','Portfolio site','LinkedIn profile','GitHub cleanup','Referral ask','Company A','Company B','Company C','Company D','Company E','Online test','Technical round','HR round','Mock interview','Follow-up email','Offer review','Application sheet','Aptitude prep','DSA sheet','Behavioural answers','Project walkthrough','Contact list'],
'Planner':['Morning study','Deep work block','DSA practice','Bootcamp class','College lab','Assignment','Internal exam','Semester plan','Weekly review','Reading','Exercise','Sleep target','Monthly goals','Code review','Refactor day','Docs day','Open source PR','Blog draft','Course module','Revision','Backup data','Inbox zero','Plan tomorrow','Rest day']};
const names=Object.keys(groups),nodes=[{id:'core',label:'My work',r:10,c:'#e6ebf2',info:'Sample data'}],links=[],ids=[];
names.forEach((g,gi)=>{const hub='s'+gi;nodes.push({id:hub,label:g,r:8,c:PAL[gi],info:'Sample area',hub:1});links.push(['core',hub,'area']);ids[gi]=[];
groups[g].forEach((t,i)=>{const id=hub+'-'+i;ids[gi].push(id);nodes.push({id,label:t,r:3.5+(i<4?2:0),c:PAL[gi],info:g+' · sample'});links.push([i<4?hub:hub+'-'+(i%4),id,'contains'])})});
for(let k=0;k<70;k++){const a=(k*5)%6,b=(a+1+k%4)%6;links.push([ids[a][(k*7)%24],ids[b][(k*11+3)%24],'related'])}
return{nodes,links}}
function readGraphify(j){const raw=j&&j.nodes,es=j&&(j.links||j.edges);if(!Array.isArray(raw)||!Array.isArray(es))throw 0;
const deg=new Map(),end=v=>String(v&&typeof v==='object'?v.id:v);es.forEach(e=>[e.source,e.target].forEach(v=>deg.set(end(v),(deg.get(end(v))||0)+1)));
const keep=raw.slice().sort((a,b)=>(deg.get(String(b.id))||0)-(deg.get(String(a.id))||0)).slice(0,1200),ids=new Set(keep.map(n=>String(n.id)));
return{total:raw.length,nodes:keep.map(n=>{const d=deg.get(String(n.id))||0,cm=Number.isInteger(n.community)?n.community:0;return{id:String(n.id),label:String(n.label||n.id),r:Math.min(11,2.5+Math.sqrt(d)),c:PAL[Math.abs(cm)%PAL.length],info:[n.community_name||'Community '+cm,n.source_file,d+' links'].filter(Boolean).join(' · ')}}),
links:es.map(e=>[end(e.source),end(e.target),String(e.relation||'')]).filter(e=>ids.has(e[0])&&ids.has(e[1]))}}
/* Primary graph ownership is explicit: registered projects under Projects,
   project memories under their project, and global memories under topics.
   Classification uses saved metadata only, never an AI or a substring of a title. */
const MEMORY_TOPICS=[
 ['identity','Personal profile',['profile','identity','personal','name','location','background']],
 ['education','Education',['education','college','university','degree','academic','cgpa','school','course','semester']],
 ['skills','Skills & learning',['skill','skills','learning','programming','dsa','certification','certifications','technology']],
 ['hack','Hackathons',['hackathon','hackathons','competition','competitions']],
 ['intern','Internships',['internship','internships','application','applications']],
 ['career','Career',['career','resume','linkedin','portfolio','job','jobs','employment']],
 ['achievement','Achievements',['achievement','achievements','award','awards','chess','sports']],
 ['preferences','Preferences',['preference','preferences','workflow','communication']],
 ['goals','Goals',['goal','goals','aspiration','aspirations']],
 ['knowledge','Knowledge',['knowledge','research','reference']],
 ['privacy','Privacy & security',['privacy','security','confidential','encryption']],
];
const MEMORY_FALLBACK={preference:'preferences',goal:'goals',knowledge:'knowledge',decision:'decisions',outcome:'outcomes',task_outcome:'outcomes',conversation:'conversation',fact:'facts'};
const MEMORY_EXTRA={decisions:'Decisions',outcomes:'Outcomes',conversation:'Conversations',facts:'Other facts',other:'Other memories'};
function memoryTopic(m){
 const tokens=new Set((Array.isArray(m.tags)?m.tags:[]).flatMap(t=>String(t).toLowerCase().split(/[^a-z0-9]+/)).filter(Boolean));
 // A security/privacy tag takes precedence over ordinary topic tags.
 if(MEMORY_TOPICS.find(([k])=>k==='privacy')[2].some(t=>tokens.has(t)))return 'privacy';
 let best=null,score=0;
 for(const [k,,terms] of MEMORY_TOPICS){const n=terms.filter(t=>tokens.has(t)).length;if(n>score){best=k;score=n}}
 return best||MEMORY_FALLBACK[m.category]||'other';
}
function linkReal(g){
 const nodes=new Map(g.nodes.map(n=>[n.id,n])),edges=new Set(g.links.map(e=>JSON.stringify(e)));
 const add=n=>{if(!nodes.has(n.id)){nodes.set(n.id,n);g.nodes.push(n)}return nodes.get(n.id)};
 const edge=(a,b,rel)=>{if(a===b||!nodes.has(a)||!nodes.has(b))return;const e=[a,b,rel],key=JSON.stringify(e);if(!edges.has(key)){edges.add(key);g.links.push(e)}};
 const norm=s=>String(s||'').trim().toLowerCase(),repos=new Map();
 const projectItems=items.filter(i=>i.k==='project');
 const projectColour=nodes.get('project')?.c||'#6db0b4';
 for(const i of projectItems){const n=nodes.get(i.id);if(n){n.group='project:'+norm(i.t);n.hub=true}}
 // Reuse a tracker project when its name or explicit repository basename matches.
 function projectNode(name,p){
  const key=norm(name);if(!key)return null;
  if(repos.has(key))return repos.get(key);
  const match=projectItems.find(i=>norm(i.t)===key||norm(i.x?.repo).replace(/\.git\/?$/,'').replace(/\/$/,'').split('/').pop()===key);
  const id=match?match.id:'repo:'+key,group='project:'+key;
  const n=add({id,label:name,r:7,c:projectColour,hub:true,group,info:p?'Registered repository':'Project memories · repository not registered'});
  n.group=group;n.hub=true;
  if(p)n.info+=(match?' · Registered repository':'')+(p.exists===false?' (folder missing)':'');
  if(!match)edge('project',id,'contains');
  repos.set(key,id);return id;
 }
 for(const p of G.real.projects)projectNode(p.name,p);
 function topicNode(key){
  if(key==='hack'||key==='intern')return nodes.get(key);
  const title=MEMORY_TOPICS.find(t=>t[0]===key)?.[1]||MEMORY_EXTRA[key]||'Other memories',id='topic:'+key;
  const n=add({id,label:title,r:9,c:PAL[(MEMORY_TOPICS.findIndex(t=>t[0]===key)+PAL.length)%PAL.length],hub:true,group:id,info:'Saved memories'});
  edge('me',id,'area');return n;
 }
 for(const m of G.real.memories){
  if(!m||typeof m.content!=='string'||!m.memory_id||/^\s*evaluation[\s_-]+memory\b/i.test(m.content))continue;
  const id='mem:'+m.memory_id;if(nodes.has(id))continue;
  const parent=m.scope==='project'&&m.project?nodes.get(projectNode(m.project)):topicNode(memoryTopic(m));
  if(!parent)continue;
  add({id,label:m.content.length>48?m.content.slice(0,47)+'…':m.content,fullLabel:m.content,r:4,c:parent.c,group:parent.group||parent.id,info:m.category+' · '+(m.project?'project '+m.project:'global')});
  edge(parent.id,id,'contains');
 }
 return g;
}
async function loadReal(){if(!TOKEN)return;try{const[m,p]=await Promise.all([api('/memory/search?limit=100&q='),api('/projects')]);
G.real={memories:m.body.entries||[],projects:p.body.projects||[]};if(tab==='graph'&&G.src==='work')render()}catch{}}
function renderGraph(bd){const hadFocus=document.activeElement?.id==='kg',heard=bd.querySelector('.gwrap .sr')?.textContent||'';  /* a redraw (new data) must not drop keyboard focus or the last announcement */
const data=G.src==='ext'&&G.ext?G.ext:G.src==='sample'?sampleGraph():workGraph(),run=++G.run;
const map=new Map(data.nodes.map((n,i)=>{const key=G.src+n.id;let p=G.pos.get(key);if(!p){const a=i*2.39996,r=14*Math.sqrt(i);const h=1-2*(i+.5)/data.nodes.length,q=Math.sqrt(1-h*h),R0=30*Math.cbrt(data.nodes.length);p={x:-h*R0*2.6,y:Math.cos(a)*q*R0*.6,z:Math.sin(a)*q*R0*.6,vx:0,vy:0,vz:0};G.pos.set(key,p)}return[n.id,Object.assign(n,{s:p,nb:[]})]}));
const E=data.links.map(([a,b,rel])=>{const A=map.get(a),B=map.get(b);A.nb.push([B,rel]);B.nb.push([A,rel]);return[A,B]}),N=data.nodes;
const cv=el('canvas');cv.id='kg';cv.setAttribute('aria-label',`Knowledge graph with ${N.length} nodes. Arrow keys rotate, plus and minus zoom, full stop and comma step to the next and previous node, Home fits the view, Escape clears the selection.`);
const side=el('div',null,'card gside'),detail=el('div',null,'gx-card');
const pick=n=>{G.sel=n?.id||null;detail.replaceChildren();detail.hidden=!n;if(!n)return;
if($('#ans'))$('#ans').hidden=true;const close=btn('✕',()=>pick(null));close.className='gx-x';close.setAttribute('aria-label','Close node details');
detail.style.setProperty('--k',n.c||'#7aa2ff');detail.append(close,el('h2',n.fullLabel||n.label),el('p',n.info),...n.nb.slice(0,30).map(([m,rel])=>{const b=btn(m.label+(rel?' · '+rel:''),()=>{flyTo(m);pick(m)});b.className='gx-link';return b}))};
const search=field(G.q,'Search nodes',v=>{const n=N.find(n=>(n.fullLabel||n.label).toLowerCase().includes(v.toLowerCase()));if(v&&n){flyTo(n);pick(n)}else if(v)say('No node matches that.')});search.oninput=()=>G.q=search.value;G.find=v=>{const n=N.find(n=>(n.fullLabel||n.label).toLowerCase().includes(v.toLowerCase()));if(n){flyTo(n);pick(n)}return !!n};
const file=el('input');file.type='file';file.accept='.json';file.hidden=true;file.onchange=async()=>{try{const f=file.files[0];if(!f||f.size>2e7)throw 0;G.ext=readGraphify(JSON.parse(await f.text()));G.src='ext';G.sel=null;G.cam=null;render();say('Loaded '+G.ext.nodes.length+' of '+G.ext.total+' nodes.')}catch{say('I could not read that. Choose graphify-out/graph.json, under 20 MB.')}};
const bar=el('div',null,'gx-tools'),head=el('div',null,'gx-head');head.append(el('h2','Knowledge graph'),el('p',N.length+' nodes · '+E.length+' connections'+(G.src==='sample'?' · Sample data':'')));
bar.append(search,btn('Reset view',()=>fitView()));
side.append(file);
const wrap=el('div',null,'card gwrap');wrap.append(cv);const g=el('div',null,'graph gx');const surface=el('div',null,'gx-surface');surface.append(wrap,head,bar);g.append(surface,detail,side);bd.replaceChildren(g);pick(map.get(G.sel));
let seed=7;const rnd=()=>(seed=(seed*16807)%2147483647)/2147483647;
const TINT=['#a78bfa','#5fe3e8','#8b7bff','#67c8ff','#c4a6ff','#7cf0d6','#b18cff','#7dd3fc'];
const centre=['me','core'].includes(N[0]?.id)?N[0]:null,groups=new Map();N.forEach(n=>{if(n!==centre)(groups.get(n.group||n.c)||groups.set(n.group||n.c,[]).get(n.group||n.c)).push(n)});
const HW=600,WW=HW*Math.max(.55,Math.min(2.4,(cv.clientWidth||900)/(cv.clientHeight||600))),cols=Math.max(1,Math.round(Math.sqrt(groups.size*WW/HW))),rows=Math.ceil(groups.size/cols)||1;
[...groups.values()].forEach((list,g)=>{const row=Math.floor(g/cols),inRow=Math.min(cols,groups.size-row*cols),cw=WW/inRow,ch=HW/rows,cx=-WW/2+cw*(g%cols+.5)+(rnd()-.5)*cw*.16,cy=-HW/2+ch*(row+.5)+(g%2?1:-1)*ch*.07;
list.forEach((n,i)=>{const a=i*2.39996+g,d=Math.pow((i+.5)/list.length,.6);Object.assign(n.s,{x:cx+Math.cos(a)*d*cw*.42,y:cy+Math.sin(a)*d*ch*.4,z:(rnd()-.5)*160});n.tint=TINT[g%TINT.length];n.dust=[]})});
if(centre){Object.assign(centre.s,{x:0,y:0,z:0});centre.tint='#ffffff';centre.dust=[]}
const each=Math.max(2,Math.min(8,Math.round(480/N.length)));N.forEach(n=>{for(let i=0;i<each;i++){const a=rnd()*TAU,d=8+Math.pow(rnd(),2)*62;n.dust.push({x:n.s.x+Math.cos(a)*d,y:n.s.y+Math.sin(a)*d,z:n.s.z+(rnd()-.5)*50,s:.6+rnd()*1.3,p:rnd()*TAU})}});
const stars=Array.from({length:260},()=>[rnd(),rnd(),rnd()]);
const sprite=c=>{const k=document.createElement('canvas');k.width=k.height=64;const g=k.getContext('2d'),r=g.createRadialGradient(32,32,0,32,32,32);r.addColorStop(0,'#fff');r.addColorStop(.12,c);r.addColorStop(.35,c+'44');r.addColorStop(1,c+'00');g.fillStyle=r;g.fillRect(0,0,64,64);return k},SPR={};
const glow=c=>SPR[c]||(SPR[c]=sprite(c));
let hover=null;
const extent=()=>WW/2;
const home=()=>{const w=cv.clientWidth||900,h=cv.clientHeight||600,f=Math.min(w,h)*1.1;return{yaw:0,pitch:0,dist:f*Math.max((WW+60)/(w*.96),(HW+100)/(h*.95)),x:0,y:0,z:0}};
function fitView(){goal=home();spin=!calm}
function flyTo(n){spin=false;const{x,y,z}=n.s;goal={yaw:0,pitch:0,dist:home().dist*.5,x,y,z}}
let goal=null,spin=!calm&&!G.cam;
if(!G.cam)G.cam=home();
const NEAR=12;
function view(p){const c=G.cam,x=p.x-c.x,y=p.y-c.y,z=p.z-c.z,cy=Math.cos(c.yaw),sy=Math.sin(c.yaw),cp=Math.cos(c.pitch),sp=Math.sin(c.pitch),X=x*cy-z*sy,Z=x*sy+z*cy;return[X,y*cp-Z*sp,y*sp+Z*cp+c.dist]}
let W=0,H=0;const F=()=>Math.min(W,H)*1.1,proj=v=>[W/2+v[0]*F()/v[2],H/2+v[1]*F()/v[2]];
function draw(ms){if(run!==G.run||tab!=='graph'||!cv.isConnected)return;const[x,w,h]=fit(cv);W=w;H=h;
const c=G.cam,t=calm?0:ms/1000;if(goal){let far=0;for(const k in goal){const d=goal[k]-c[k];c[k]+=calm?d:d*.12;far+=Math.abs(d)}if(far<1)goal=null}else if(spin){Object.assign(c,home(),{yaw:Math.sin(t/7)*.05,pitch:Math.sin(t/11)*.025})}
for(const n of N){n.v=view(n.s);n.on=n.v[2]>NEAR;if(n.on){[n.X,n.Y]=proj(n.v);n.R=Math.min(26,n.r*F()/n.v[2]*.55+1);n.fade=Math.max(.35,Math.min(1,1-(n.v[2]-c.dist)/500))}}
const focus=hover||map.get(G.sel),near=focus&&new Set([focus,...focus.nb.map(a=>a[0])]),dim=n=>near&&!near.has(n)?.2:1;
x.globalCompositeOperation='source-over';x.fillStyle='#cfd8ff';for(const[sx,sy,s]of stars){x.globalAlpha=.12+s*.35;x.fillRect(sx*w,sy*h,s*1.6,s*1.6)}
x.globalCompositeOperation='lighter';x.lineWidth=.7;
for(const n of N){if(!n.on)continue;const pts=n.dust.map(d=>{const v=view(d);return v[2]>NEAR?[...proj(v),d]:null}).filter(Boolean);
x.strokeStyle=n.tint;x.globalAlpha=.16*dim(n);x.beginPath();for(const[X,Y]of pts){x.moveTo(n.X,n.Y);x.quadraticCurveTo((n.X+X)/2+(Y-n.Y)*.18,(n.Y+Y)/2-(X-n.X)*.18,X,Y)}x.stroke();
x.fillStyle=n.tint;for(const[X,Y,d]of pts){x.globalAlpha=(.55+.4*Math.sin(t*1.5+d.p))*dim(n);x.beginPath();x.arc(X,Y,d.s,0,TAU);x.fill()}
x.globalAlpha=.3*dim(n);for(let i=0;i<pts.length;i+=4){const[X,Y]=pts[i];x.drawImage(glow(n.tint),X-6,Y-6,12,12)}}
for(const[a,b]of E){if(!a.on||!b.on)continue;const on=focus&&(a===focus||b===focus),mx=(a.X+b.X)/2+(b.Y-a.Y)*.14,my=(a.Y+b.Y)/2-(b.X-a.X)*.14;
x.strokeStyle=on?'#ffffff':a.tint;x.lineWidth=on?1.2:.7;x.globalAlpha=focus?(on?.85:.05):.24;x.beginPath();x.moveTo(a.X,a.Y);x.quadraticCurveTo(mx,my,b.X,b.Y);x.stroke();
if(on&&!calm){const k=ms/1400%1,q=1-k;x.globalAlpha=1;x.drawImage(glow('#ffffff'),q*q*a.X+2*q*k*mx+k*k*b.X-7,q*q*a.Y+2*q*k*my+k*k*b.Y-7,14,14)}}
const order=N.filter(n=>n.on).sort((a,b)=>b.v[2]-a.v[2]);
for(const n of order){const{X,Y}=n,hub=n.hub||n===centre||n.r>=8,col=n.late?'#ff5c7a':hub?'#ffb347':n.tint,s=n.R*(hub?8:5.5);x.globalAlpha=n.fade*dim(n);x.drawImage(glow(col),X-s/2,Y-s/2,s,s);
if(n.p!=null){x.lineWidth=1.5;x.strokeStyle='#ffffff';x.globalAlpha=.25;x.beginPath();x.arc(X,Y,n.R+5,0,TAU);x.stroke();x.globalAlpha=.9;x.beginPath();x.arc(X,Y,n.R+5,-TAU/4,-TAU/4+TAU*n.p);x.stroke()}}
x.globalCompositeOperation='source-over';x.textAlign='center';x.font="12px 'Manrope',sans-serif";x.shadowColor='#000';x.shadowBlur=6;
for(const n of order)if(n===focus||near?.has(n)&&near.size<25||G.src==='work'&&N.length<60||n.hub){x.globalAlpha=dim(n);x.fillStyle='#eef2ff';x.fillText(n.label.length>28?n.label.slice(0,27)+'…':n.label,n.X,n.Y+n.R+18)}
x.shadowBlur=0;requestAnimationFrame(draw)}
const at=e=>{const r=cv.getBoundingClientRect(),mx=e.clientX-r.left,my=e.clientY-r.top;let best=null;for(const n of N)if(n.on&&Math.hypot(n.X-mx,n.Y-my)<n.R+8&&(!best||n.v[2]<best.v[2]))best=n;return best};
const fly=d=>{spin=false;goal=null;const e=extent();G.cam.dist=Math.max(-e*1.5,Math.min(e*6,G.cam.dist-d))};
const speed=()=>Math.max(14,extent()*.09);
function slide(dx,dy){const c=G.cam,k=Math.max(120,Math.abs(c.dist))/F(),cy=Math.cos(c.yaw),sy=Math.sin(c.yaw),cp=Math.cos(c.pitch),sp=Math.sin(c.pitch),X=-dx*k,Y=-dy*k;c.x+=X*cy-Y*sp*sy;c.y+=Y*cp;c.z+=-X*sy-Y*sp*cy}
const P=new Map();let moved=0,gap=0;
cv.onpointerdown=e=>{cv.setPointerCapture(e.pointerId);cv.focus({preventScroll:true});P.set(e.pointerId,{x:e.clientX,y:e.clientY});if(P.size===1)moved=0;gap=0;spin=false;goal=null};
cv.onpointermove=e=>{const o=P.get(e.pointerId);if(!o){hover=at(e)||null;cv.style.cursor=hover?'pointer':'grab';return}const dx=e.clientX-o.x,dy=e.clientY-o.y;o.x=e.clientX;o.y=e.clientY;moved+=Math.abs(dx)+Math.abs(dy);
if(P.size===2){const[a,b]=[...P.values()],d=Math.hypot(a.x-b.x,a.y-b.y);if(gap)fly((d-gap)*extent()/120);gap=d;slide(dx/2,dy/2)}else if(e.ctrlKey||e.metaKey||e.shiftKey||e.buttons&6){cv.style.cursor='move';slide(dx,dy)}else{G.cam.yaw+=dx*.007;G.cam.pitch=Math.max(-1.5,Math.min(1.5,G.cam.pitch+dy*.007))}};
cv.onpointerup=e=>{cv.style.cursor='grab';if(P.size===1&&moved<6){const n=at(e);pick(n);if(n)flyTo(n)}P.delete(e.pointerId);gap=0};cv.onpointercancel=e=>{P.delete(e.pointerId);gap=0};cv.onpointerleave=()=>hover=null;cv.oncontextmenu=e=>e.preventDefault();
cv.onwheel=e=>{e.preventDefault();fly(-Math.sign(e.deltaY)*speed())};
/* keyboard: step through the nodes and hear each one, without the pointer */
const live=el('span',null,'sr');live.setAttribute('aria-live','polite');wrap.append(live);live.textContent=heard;
const walk=d=>{const n=N[(N.indexOf(map.get(G.sel))+d+N.length)%N.length];if(!n)return;pick(n);flyTo(n);live.textContent=n.label+'. '+n.info+'. '+n.nb.length+(n.nb.length===1?' connection.':' connections.')};
cv.tabIndex=0;if(hadFocus)cv.focus({preventScroll:true});cv.onkeydown=e=>{const k={ArrowLeft:()=>G.cam.yaw-=.12,ArrowRight:()=>G.cam.yaw+=.12,ArrowUp:()=>G.cam.pitch=Math.max(-1.5,G.cam.pitch-.12),ArrowDown:()=>G.cam.pitch=Math.min(1.5,G.cam.pitch+.12),'+':()=>fly(speed()),'=':()=>fly(speed()),'-':()=>fly(-speed()),'.':()=>walk(1),',':()=>walk(-1),Home:()=>fitView(),Escape:()=>{pick(null);live.textContent='Selection cleared.';fitView()}}[e.key];if(k){e.preventDefault();spin=false;goal=null;k()}};
const zoom=el('div',null,'zoom');[['+',1],['−',-1]].forEach(([t,f])=>{const b=btn(t,()=>fly(f*speed()*2));b.setAttribute('aria-label',t==='+'?'Zoom in':'Zoom out');zoom.append(b)});wrap.append(zoom,el('small','Drag to rotate · Ctrl + drag to move · Scroll to zoom','ghint'));const full=btn('Full screen',()=>{if(document.fullscreenElement)document.exitFullscreen?.();else g.requestFullscreen?.().catch(()=>say('Full screen is unavailable.'))});zoom.prepend(full);
requestAnimationFrame(draw)}
function openWorkGraph(){if(G.src!=='work'){G.src='work';G.sel=null;G.cam=null}go('graph')}
function go(k){if(k!==tab&&$('#ans')?.dataset.kind==='answer')$('#ans').hidden=true;tab=k;render()}

let end=0,timerPaused=null;
function tick(){const d=new Date();$('#clock').textContent=d.toTimeString().slice(0,8);$('#date').textContent=d.toDateString();$('#stamp').textContent=d.toDateString();if(end){const s=Math.max(0,Math.ceil((end-Date.now())/1000));$('#timer').textContent='T- '+String(s/60|0).padStart(2,'0')+':'+String(s%60).padStart(2,'0');if(!s){end=0;syncTimer()}}else if(timerPaused!=null){const s=Math.ceil(timerPaused);$('#timer').textContent='PAUSED '+String(s/60|0).padStart(2,'0')+':'+String(s%60).padStart(2,'0')}}
setInterval(tick,500);tick();let today=iso();setInterval(()=>{if(today!==iso()){today=iso();render()}},6e4);
function glitch(){document.body.classList.remove('glitch');void document.body.offsetWidth;document.body.classList.add('glitch')}
function mode(cls,name){document.body.classList.remove('alert','focus');if(cls)document.body.classList.add(cls);$('#mode').textContent=name;document.body.dataset.core=name;glitch()}
function run(raw){const q=raw.trim().toLowerCase();if(!q)return;log('> '+raw.trim());let m;
if(m=q.match(/^timer\s*(\d+)?/)){const n=Math.max(1,Math.min(999,+(m[1]||5)));timer('start',n).then(()=>say(`Focus timer running for ${n} minutes.`))}
else if(m=raw.trim().match(/^(task|agent|project|hack(?:athon)?|intern(?:ship)?)\s+(.+)/i)){const w=m[1].toLowerCase(),k=w==='task'?'planner':w.startsWith('hack')?'hack':w.startsWith('intern')?'intern':w;let t=m[2],d='';const x=t.match(/\s+(today|tomorrow|\d{4}-\d\d-\d\d)$/i);if(x){const v=x[1].toLowerCase();d=v==='today'?iso():v==='tomorrow'?iso(new Date(Date.now()+864e5)):v;t=t.slice(0,x.index)}add(k,t,d);say('Added to '+TABS[k].toLowerCase()+'.')}
else if(q==='today'||q==='plan'){go('planner');const n=upcoming().filter(i=>days(i.d)<=0).length;say(`${n} item${n===1?'':'s'} due today or overdue.`)}
else if(Object.values(TABS).some(v=>v.toLowerCase()===q)){const k=Object.keys(TABS).find(k=>TABS[k].toLowerCase()===q);go(k);say(TABS[k]+' open.')}
else if(q.includes('focus')){mode('focus','Focus');say('Focus mode engaged. Distractions dimmed.')}
else if(q.includes('normal')||q.includes('reset')){(end||timerPaused!=null?timer('stop'):Promise.resolve()).then(()=>{mode('','Standby');say('All systems back to standby.')})}
else if(q.includes('time'))say('It is '+new Date().toLocaleTimeString()+'.');
else if(/^(hi|hello|hey)\b/.test(q))say('Hello. Jarvis online and listening.');
else if(q.includes('help'))say('Try: task, agent, project, hack or intern followed by a name. Add today, tomorrow or a date. Also: today, projects, focus, timer 25, reset. Keys 1 to 8 switch tabs.');
else say('I do not know that command yet.')}
$('#f').onsubmit=e=>{e.preventDefault();run($('#in').value);$('#in').value=''};
document.querySelectorAll('.chips button').forEach(b=>b.onclick=()=>run(b.textContent));
addEventListener('keydown',e=>{if(e.ctrlKey||e.metaKey||e.altKey||/INPUT|SELECT|TEXTAREA/.test(e.target.tagName))return;if(e.key==='/'){e.preventDefault();$('#in').focus()}const k=Object.keys(TABS)[e.key-1];if(k)go(k)});
/* scene */
let mx=0,my=0;addEventListener('pointermove',e=>{mx=e.clientX/innerWidth-.5;my=e.clientY/innerHeight-.5});
const pts=Array.from({length:620},(_,i)=>{const y=1-2*(i+.5)/620,r=Math.sqrt(1-y*y),a=i*2.39996;return[Math.cos(a)*r,y,Math.sin(a)*r]});
const stars=Array.from({length:90},()=>[R(),R(),R()]),waves=[];
$('#orb').onclick=()=>{waves.push(0);energy=1;say('Core pulse acknowledged.')};
function frame(ms){const t=calm?0:ms/1000,c=col(),c2=col2();if(tab!=='hq'){requestAnimationFrame(frame);return}let[x,w,h]=fit($('#orb'));
if(w>0&&h>60){const S=Math.min(w,h-60)*.3,cx=w/2,cy=h/2-22;energy*=.97;
const g=x.createRadialGradient(cx,cy,0,cx,cy,S*(1+energy*.3));g.addColorStop(0,c);g.addColorStop(1,'transparent');x.globalAlpha=.16+energy*.2;x.fillStyle=g;x.fillRect(0,0,w,h);
const ay=t*.35+mx*1.6,ax=.35+my;
pts.forEach(([px,py,pz],i)=>{const n=1+Math.sin(py*7+t*3+i*.05)*(.025+energy*.13);
const X=px*Math.cos(ay)+pz*Math.sin(ay),Z=pz*Math.cos(ay)-px*Math.sin(ay),Y=py*Math.cos(ax)-Z*Math.sin(ax),D=py*Math.sin(ax)+Z*Math.cos(ax),k=2.8/(2.8-D);
x.globalAlpha=.18+(D+1)*.38;x.fillStyle=i%9?c:c2;const s=(D+1.4)*.9;x.fillRect(cx+X*S*n*k,cy+Y*S*n*k,s,s)});
x.lineCap='butt';[[1.28,.5,[60,18],2,c],[1.42,-.3,[3,9],6,c2],[1.58,.18,[140,60,8,60],1,c]].forEach(([r,v,dash,lw,cl])=>{x.save();x.translate(cx,cy);x.rotate(t*v*(1+energy));x.setLineDash(dash);x.lineWidth=lw;x.strokeStyle=cl;x.globalAlpha=.6;x.beginPath();x.arc(0,0,S*r,0,TAU);x.stroke();x.restore()});
x.setLineDash([]);x.lineWidth=1;
for(let i=0;i<3;i++){const tilt=i*TAU/3+t*.15;x.strokeStyle=c2;x.globalAlpha=.35;x.beginPath();x.ellipse(cx,cy,S*1.5,S*.42,tilt,0,TAU);x.stroke();
const a=t*(1.1+i*.3)+i*2,ex=Math.cos(a)*S*1.5,ey=Math.sin(a)*S*.42;x.fillStyle=c;x.globalAlpha=1;x.shadowColor=c;x.shadowBlur=14;x.beginPath();x.arc(cx+ex*Math.cos(tilt)-ey*Math.sin(tilt),cy+ex*Math.sin(tilt)+ey*Math.cos(tilt),3.5,0,TAU);x.fill();x.shadowBlur=0}
for(let i=waves.length;i--;){const v=waves[i]+=.018;x.strokeStyle=c;x.globalAlpha=Math.max(0,1-v);x.beginPath();x.arc(cx,cy,S*(1+v*1.3),0,TAU);x.stroke();if(v>1)waves.splice(i,1)}
x.save();x.textAlign='center';x.textBaseline='middle';const fs=Math.max(18,S*.27)*(1+energy*.08);x.font='700 '+fs+"px 'Chakra Petch',sans-serif";if('letterSpacing' in x)x.letterSpacing=fs*.18+'px';const tx=cx+fs*.09,bg=x.createRadialGradient(cx,cy,0,cx,cy,S*.9);bg.addColorStop(0,'rgba(3,7,18,.85)');bg.addColorStop(1,'rgba(3,7,18,0)');x.globalAlpha=1;x.fillStyle=bg;x.beginPath();x.arc(cx,cy,S*.9,0,TAU);x.fill();x.shadowColor=c;x.shadowBlur=18+energy*24;x.fillStyle='#eaf8ff';x.fillText('JARVIS',tx,cy);x.restore();
}
[x,w,h]=fit($('#radar'));const rx=w/2,ry=h/2,rr=Math.max(0,Math.min(w,h)/2-4),sw=(t*1.4)%TAU;x.strokeStyle=c;x.globalAlpha=.3;
[.33,.66,1].forEach(k=>{x.beginPath();x.arc(rx,ry,rr*k,0,TAU);x.stroke()});x.beginPath();x.moveTo(rx-rr,ry);x.lineTo(rx+rr,ry);x.moveTo(rx,ry-rr);x.lineTo(rx,ry+rr);x.stroke();
x.fillStyle=c;for(let i=0;i<24;i++){x.globalAlpha=(1-i/24)*.22;x.beginPath();x.moveTo(rx,ry);x.arc(rx,ry,rr,sw-(i+1)*.05,sw-i*.05);x.fill()}
upcoming().filter(i=>days(i.d)<=30).forEach((i,n)=>{const a=n*2.39996,r=.15+Math.max(0,days(i.d))/30*.8;x.globalAlpha=Math.max(.08,1-((sw-a+TAU)%TAU)/3);x.beginPath();x.arc(rx+Math.cos(a)*rr*r,ry+Math.sin(a)*rr*r,3,0,TAU);x.fill()});
/* Core signal is hidden in this design; no invisible waveform rendering. */
requestAnimationFrame(frame)}
requestAnimationFrame(frame);
render();
let seen=false;try{seen=!!sessionStorage.getItem('jv-booted');sessionStorage.setItem('jv-booted','1')}catch{}
if(seen)$('#boot').style.display='none';
const lines=['> calibrating optics','> linking neural mesh','> loading voice matrix','> charging core','> all systems nominal'];let step=0;
const bt=setInterval(()=>{if(step<lines.length){const d=document.createElement('div');d.textContent=lines[step];$('#bootlog').append(d);$('#bar i').style.width=(++step)*20+'%'}else{clearInterval(bt);$('#boot').classList.add('done');$('.app').classList.add('go');if(online||link==='connecting'){log('interface ready');say(online?'Good to see you, Gaushik. Jarvis is online.':'Good to see you, Gaushik. Connecting…',{quiet:true})}setTimeout(()=>$('#boot').remove(),900)}},calm||seen?20:160);


(()=>{const nav=$('#nav'),bd=$('#board');let last='',box=null,ringV=0;
function place(el,b){el.style.width=b[2]+'px';el.style.height=b[3]+'px';el.style.transform=`translate(${b[0]}px,${b[1]}px)`}
function decorate(){const cur=nav.querySelector('[aria-current=true]');if(cur){let p=$('#pill');if(!p){p=document.createElement('i');p.id='pill';if(box)place(p,box);nav.prepend(p);p.offsetWidth}box=[cur.offsetLeft,cur.offsetTop,cur.offsetWidth,cur.offsetHeight];place(p,box)}
const fresh=tab!==last;if(fresh){last=tab;ringV=0;bd.classList.add('enter');clearTimeout(bd.t);bd.t=setTimeout(()=>bd.classList.remove('enter'),1600);bd.querySelectorAll('.card,.row,.add,h2').forEach((e,i)=>e.style.setProperty('--i',Math.min(i,12)));if(cur&&nav.scrollWidth>nav.clientWidth)nav.scrollLeft=cur.offsetLeft-60}
const r=bd.querySelector('.ring');if(r){const to=+r.style.getPropertyValue('--v');r.style.setProperty('--v',ringV);r.offsetWidth;r.style.setProperty('--v',to);ringV=to}}
const base=render;render=function(){base();decorate()};render();
document.fonts?.ready.then(()=>{box=null;$('#pill')?.remove();decorate()});addEventListener('resize',decorate);
addEventListener('click',e=>{const b=e.target.closest?.('button');if(!b||calm)return;
if(b.classList.contains('ck')&&b.getAttribute('aria-pressed')==='false'){for(let i=0;i<14;i++){const s=document.createElement('i'),a=i/14*TAU,d=30+R()*30;s.className='spark';s.style.cssText=`left:${e.clientX}px;top:${e.clientY}px;background:${['#27b4ff','#6c7bff','#fff'][i%3]}`;document.body.append(s);s.animate([{transform:'none',opacity:1},{transform:`translate(${Math.cos(a)*d}px,${Math.sin(a)*d}px) scale(0)`,opacity:0}],{duration:650,easing:'cubic-bezier(.1,.8,.3,1)'}).onfinish=()=>s.remove()}return}
const r=b.getBoundingClientRect(),w=document.createElement('i');w.className='rip';w.style.left=e.clientX-r.left+'px';w.style.top=e.clientY-r.top+'px';b.append(w);w.animate([{transform:'scale(0)',opacity:.45},{transform:'scale(18)',opacity:0}],{duration:600}).onfinish=()=>w.remove()},true);
})();
/* Jarvis brain: local, rule-based. Sorts what you say, answers questions, scores life balance. */
const AREA=['BODY','MIND','SKILLS','CAREER','PEOPLE','FUN'];
const WORDS=[/\b(gym|run|walk|exercise|workout|move|yoga|doctor|sleep|water|cycle)\b/i,/\b(plan|meditate|journal|relax|pray|reflect|therapy)\b/i,/\b(code|dsa|study|revise|learn|read|course|practi[cs]e|exam|assignment|lab|record)\b/i,/\b(resume|intern\w*|apply|hackathon|project|portfolio|linkedin|submit|pitch|ppt|interview|build|deploy)\b/i,/\b(call|meet|friends?|family|mom|mum|dad|team|visit|birthday|wish)\b/i,/\b(game|play|movie|music|cricket|football|minecraft|trip|draw|fun)\b/i];
const areasOf=t=>WORDS.flatMap((r,i)=>r.test(t)?[i]:[]);
function balance(){const week=[0,1,2,3,4,5,6].map(ago),avg=(m,goal)=>week.reduce((s,k)=>s+Math.min(1,(+m[k]||0)/goal),0)/7,pts=[0,0,0,0,0,0],why=AREA.map(()=>[]);
const give=(i,n,w)=>{if(n>0){pts[i]+=n;why[i].push(w)}};
give(0,avg(D.water,8)*3,'water');give(0,avg(D.sleep,8)*3,'sleep');give(1,avg(D.mood,5)*3,'mood');give(1,avg(D.energy,5)*2,'energy');give(1,week.filter(k=>D.line[k]).length/7*2,'journal');give(2,avg(D.focus,120)*4,'focus');give(2,avg(D.pages,20)*2,'reading');
D.habits.forEach(h=>{const n=week.filter(k=>h.days[k]).length;areasOf(h.n).forEach(a=>give(a,n/7*3,h.n))});
items.filter(i=>closed(i)&&week.includes(i.dn)).forEach(i=>{const a=i.k==='planner'?areasOf(i.t):[3];a.forEach(x=>give(x,2,i.t))});
week.forEach(k=>(D.top[k]||[]).filter(e=>e.done&&e.t).forEach(e=>areasOf(e.t).forEach(a=>give(a,1.5,e.t))));
items.filter(i=>(i.k==='intern'&&i.st>0)||(i.k==='hack'&&i.st>0&&i.st<3)).forEach(i=>give(3,1,i.t));
return{score:pts.map(p=>Math.max(1,Math.min(10,Math.round(1+p)))),why}}
wheel=function(){const{score,why}=balance(),c=el('canvas');c.className='w';c.style.height='190px';
requestAnimationFrame(()=>{if(!c.clientWidth)return;const[x,w,h]=fit(c),r=h/2-22,pt=(i,k)=>[w/2+Math.cos(i*TAU/6-TAU/4)*r*k,h/2+Math.sin(i*TAU/6-TAU/4)*r*k],poly=k=>{x.beginPath();AREA.forEach((_,i)=>x[i?'lineTo':'moveTo'](...pt(i,k(i))));x.closePath()};
x.strokeStyle=col();x.globalAlpha=.25;[.33,.66,1].forEach(k=>{poly(()=>k);x.stroke()});x.globalAlpha=.35;x.fillStyle=col();poly(i=>score[i]/10);x.fill();x.globalAlpha=1;x.stroke();x.fillStyle='#cfe8ff';x.font="10px system-ui";x.textAlign='center';x.textBaseline='middle';AREA.forEach((n,i)=>x.fillText(n,...pt(i,1.2)))});
return[c,...AREA.map((n,i)=>{const tr=el('div',null,'track'),f=el('i');f.style.width=score[i]*10+'%';tr.append(f);const l=line(el('small',n),tr,el('small',score[i]+'/10'));l.classList.add('bal');l.title=why[i].length?'From: '+[...new Set(why[i])].join(', '):'Nothing logged in the last 7 days';return l}),el('small','Updates from the last 7 days of what you tick and log.')]};
const baseSave=save;save=function(){items.forEach(i=>{if(closed(i))i.dn=i.dn||iso();else delete i.dn});baseSave()};

function answer(title,rows){const a=$('#ans');
// Empty tracker/search results belong in the activity log, not in a response panel.
if(!rows.length){a.hidden=true;a.replaceChildren();const msg=title+': no results.';log(msg);say(msg);return}
a.dataset.kind='answer';a.replaceChildren(el('h2',title),closeBtn(a),...rows.map(r=>el('p',r)));a.hidden=false}
const KIND={task:'planner',agent:'agent',project:'project',hackathon:'hack',hack:'hack',internship:'intern',intern:'intern'};
const label=i=>i.t+' · '+ST[i.k][i.st]+(i.d&&!closed(i)?' · '+when(i.d):'');
const tokens=s=>s.toLowerCase().split(/[^a-z0-9.]+/).filter(w=>w.length>2&&!/^(the|for|and|with|done|finished|completed|did|have|has|was|today|task|project|hackathon|internship)$/.test(w));
function match(text,list,name){const q=tokens(text);let best=null,top=0;list.forEach(x=>{const n=tokens(name(x)),hit=q.filter(w=>n.includes(w)).length,s=hit/Math.max(q.length,1);if(s>top){top=s;best=x}});return top>=.5?best:null}
function ask(q,raw){let list=null,title='';
if(/balance/.test(q)){const{score,why}=balance();return answer('Life balance',AREA.map((n,i)=>n+' '+score[i]+'/10'+(why[i].length?' · '+[...new Set(why[i])].slice(0,3).join(', '):'')))}
if(/habit|streak/.test(q))return answer('Habits',D.habits.map(h=>(h.days[iso()]?'✓ ':'○ ')+h.n+' · '+streak(h)+'d streak'));
if(/water|sleep|focus|mood|energy|pages/.test(q)){const t=iso();return answer('Today',['Water '+(D.water[t]||0)+'/8','Sleep '+(D.sleep[t]||0)+'h','Focus '+(D.focus[t]||0)+'m','Pages '+(D.pages[t]||0),'Mood '+(D.mood[t]||'not set'),'Energy '+(D.energy[t]||'not set')])}
const kind=Object.keys(KIND).find(k=>new RegExp('\\b'+k+'s?\\b').test(q));
if(/overdue|late/.test(q)){list=upcoming().filter(i=>days(i.d)<0);title='Overdue'}
else if(/today/.test(q)){list=upcoming().filter(i=>days(i.d)<=0);title='Due today'}
else if(/tomorrow/.test(q)){list=upcoming().filter(i=>days(i.d)===1);title='Tomorrow'}
else if(/week|deadline|due|upcoming/.test(q)){list=upcoming().filter(i=>days(i.d)<=(/week/.test(q)?7:30));title='Coming up'}
if(kind){list=(list||items).filter(i=>i.k===KIND[kind]);title=title||TABS[KIND[kind]]}
if(!list){if(/pending|open|left|everything|\ball\b/.test(q)){list=items.filter(i=>!closed(i));title='Still open'}else{const w=tokens(q.replace(/^(what|show|list|find|fetch|get|search|when|which|how)\b( is| are| me| my| about)*/,''));list=items.filter(i=>w.some(x=>i.t.toLowerCase().includes(x)));title='Matches';if(raw&&!list.length&&!(G.find&&tab==='graph'))return converse(raw);if(G.find&&tab==='graph'&&w.length&&G.find(w.join(' ')))return}}
answer(title,list.map(label))}
function file(raw){let t=raw.trim().replace(/^(i need to|i have to|i want to|i should|need to|have to|remind me to|remember to|please)\s+/i,''),m;const low=t.toLowerCase(),day=iso(),num=r=>{const x=low.match(r);return x?+x[1]:null};
const log1=(map,v,max,add1,name)=>{map[day]=Math.min(max,add1?(+map[day]||0)+v:v);return name+' '+map[day]};
if((m=num(/(?:drank|water)\D{0,6}(\d+)/))!=null||(m=num(/(\d+)\s*(?:glass|glasses)\b/))!=null)return log1(D.water,m,20,true,'Water');
if((m=num(/(?:slept|sleep for)\D{0,6}(\d+(?:\.\d+)?)/))!=null)return log1(D.sleep,m,16,false,'Sleep hours');
if((m=num(/(?:focused|studied|coded)\D{0,8}(\d+(?:\.\d+)?)\s*h/))!=null)return log1(D.focus,m*60,720,true,'Focus minutes');
if((m=num(/(?:focused|studied|coded)\D{0,8}(\d+)\s*m/))!=null)return log1(D.focus,m,720,true,'Focus minutes');
if((m=num(/read\s+(\d+)\s*pages?/))!=null)return log1(D.pages,m,999,true,'Pages');
if((m=num(/^(?:my )?mood\D{0,4}([1-5])\b/))!=null)return log1(D.mood,m,5,false,'Mood');
if((m=num(/^(?:my )?energy\D{0,4}([1-5])\b/))!=null)return log1(D.energy,m,5,false,'Energy');
if(m=t.match(/^(?:note|journal)\s*:?\s+(.+)/i)){D.line[day]=m[1];return'Journal saved'}
if(m=t.match(/^(?:2027 )?goal\s*:?\s+(.+)/i)){D.goal=m[1];return'Goal set'}
if(m=t.match(/^(?:i )?(?:have |just )?(?:done|finished|completed|did|submitted|applied to|applied for)\s+(.+)/i)){const w=m[1],h=match(w,D.habits,x=>x.n),applied=/applied/i.test(t),sent=/submitted/i.test(t),i=match(w,items.filter(x=>!closed(x)),x=>x.t);
 if(i){i.st=i.k==='intern'?(applied?1:i.st):i.k==='hack'?3:ST[i.k].length-1;return'Updated '+i.t+' to '+ST[i.k][i.st]}
 if(h){h.days[day]=1;return'Ticked habit: '+h.n}
 const n=item(applied?'intern':sent?'hack':'planner',w,'',1);items.push(n);return'Logged as '+ST[n.k][1].toLowerCase()+': '+w}
let k=null;if(m=t.match(/^(task|agent|project|hack(?:athon)?|intern(?:ship)?)\s*:?\s+(.+)/i)){k=KIND[m[1].toLowerCase()];t=m[2]}
k=k||(/intern(ship)?\b/i.test(t)?'intern':/hackathon/i.test(t)?'hack':/\b(project idea|app idea|new project)\b/i.test(t)?'project':'planner');
t=t.replace(/\b(sun|mon|tues?|wednes|thurs?|fri|satur)day\b/gi,x=>x.slice(0,3));
const dated=/\b(today|tonight|tomorrow|sun|mon|tue|wed|thu|fri|sat|\d{4}-\d\d-\d\d)\b/i.test(t);
let[name,d]=parseLine(t.replace(/\btonight\b/i,'today'));name=name.replace(/\s+(on|by|due|before)$/i,'').replace(/\s{2,}/g,' ');
if(!dated&&k!=='planner')d='';
if(items.some(i=>i.k===k&&i.t.toLowerCase()===name.toLowerCase()))return'Already there: '+name;
items.push(item(k,name,d));return TABS[k]+': '+name+(d?' · '+when(d):'')}
function organise(text){const parts=text.split(/\n|;|\.\s+|\s+(?:and then|then|also)\s+|,\s*(?=(?:i |need |call |submit |finish|apply|drank |slept |read |done |remind ))/i).map(s=>s.replace(/[.\s]+$/,'').trim()).filter(Boolean);
if(!parts.length)return;const out=parts.map(file);save();dsave();render();say(`Organised ${out.length} ${out.length===1?'thing':'things'}.`);answer('Filed',out)}
const oldRun=run;run=function(raw){const q=raw.trim().toLowerCase();if(!q)return;
if(q==='graph'||q==='show graph'||q==='show my graph'||q==='show my work graph')return openWorkGraph();
if(/^(stop speaking|stop talking|be quiet|silence|shut up)$/.test(q)||(talking&&/^(stop|cancel|never ?mind)$/.test(q))){log('> '+raw.trim());cancelTalk();return voice.stop()}
if(/^(mute|unmute)( voice)?$/.test(q)){log('> '+raw.trim());return voice.setOn(q.startsWith('unmute'))}
if(/^(reminders?|notifications?) (on|off)$/.test(q)){log('> '+raw.trim());const on=q.endsWith('on');
return api('/hq/reminders','POST',{enabled:on}).then(r=>say(on?`Reminders on. Quiet from ${r.body.quiet_start}:00 to ${r.body.quiet_end}:00.`:'Reminders off.')).catch(e=>say(e.message))}
{const qh=q.match(/^quiet hours? (\d{1,2})(?::00)? ?(?:to|-) ?(\d{1,2})(?::00)?$/);if(qh){log('> '+raw.trim());return api('/hq/reminders','POST',{quiet_start:+qh[1],quiet_end:+qh[2]}).then(()=>say(`Quiet hours ${qh[1]}:00 to ${qh[2]}:00.`)).catch(e=>say(e.message))}}
if(/^(briefing|daily briefing|brief me|good morning)$/.test(q)){log('> '+raw.trim());return api('/hq/briefing').then(r=>{answer('Briefing',r.body.lines);say(r.body.lines.slice(0,2).join(' '))}).catch(e=>say(e.message))}
if(/^(?:please\s+)?(?:search (?:the )?web for|search online for|ask nvidia)(?:\s|:|$)/i.test(q)){log('> '+raw.trim());return converse(raw.trim())}
if(q.startsWith('/')){log('> '+raw.trim());return command(raw.trim())}
{const wfm=raw.trim().match(/^(?:plan|workflow|goal)[:,]?\s+(.{3,})$/i),acts=(q.match(/\b(analy[sz]e|inspect|identify|fix|implement|refactor|test|tests|document|review|commit|research|summari[sz]e)\b/g)||[]);
if(wfm||(new Set(acts).size>=3&&/\b(and|then)\b|,/.test(q))){log('> '+raw.trim());return startWorkflow(wfm?wfm[1]:raw.trim())}}
{const m=raw.trim().match(/^(?:run|do|agent|execute)[:,]?\s+(.{3,})$/i);const fixed=/^(analy[sz]e this project|run (the )?(project )?tests|review recent changes)$/i.test(q)?raw.trim():null;
if((m&&!/^(timer|focus|you|i|we|they|it|that|this)\b/i.test(m[1]))||fixed){log('> '+raw.trim());return orchestrate(fixed||m[1])}}
{const NL=[[/\b(running|active) (agents|tasks)\b|\bwhat(?:'s| is) running\b|\bagent status\b/,'/tasks'],[/\b(show|list|which|available) (local )?models?\b|\bmodels? available\b/,'/models'],
[/\b(system|ecosystem|service|repo|repository) status\b|\bstatus check\b|\bhealth check\b/,'/status'],[/\b(run )?diagnostics\b|\bdoctor\b/,'/doctor'],[/\b(recent|show) (errors|logs)\b|\breview (recent )?errors\b/,'/logs'],
[/\b(show|list) (my )?workflows\b/,'/workflows'],[/\b(registered|code) projects\b|\b(list|show) repositor(y|ies)\b/,'/projects']];
const hit=NL.find(([re])=>re.test(q));if(hit){log('> '+raw.trim());return command(hit[1])}
const fm=q.match(/\b(?:start|begin)\b.*?\b(\d{1,3})[- ]?min(?:ute)?s?\b.*\b(?:focus|timer|session)\b|\bfocus (?:for )?(\d{1,3}) ?min/);
if(fm)return oldRun('timer '+(fm[1]||fm[2]))}
if(/^(pause|resume|stop)( timer| focus)?$/.test(q)){log('> '+raw.trim());const a=q.split(' ')[0];return timer(a).then(()=>say({pause:'Focus paused.',resume:'Focus resumed.',stop:'Focus session stopped.'}[a]))}
if(/^(what('?s| is) the time|what time is it)( now)?\??$/.test(q)){log('> '+raw.trim());return say('It is '+new Date().toLocaleTimeString()+'.')}
{const mm=raw.trim().match(/^(?:please\s+)?remember(?:\s+that)?[:,]?\s+(?!to\b)(.{3,500})$/i);if(mm){log('> '+raw.trim());return api('/memory','POST',{content:mm[1],category:'fact',scope:'global',project:null}).then(()=>say('I will remember that.')).catch(e=>say(e.message))}}
if(/^(show|list|find|fetch|get|search)\b/.test(q)||((/^(what|when|which|how|do i|any)\b/.test(q)||/\?$/.test(q))&&TRACK.test(q))){log('> '+raw.trim());
 if(/sample/.test(q)&&/graph/.test(q)){G.src='sample';G.cam=null;return go('graph')}
 if(/code graph/.test(q)){G.src='ext';G.cam=null;go('graph');if(!G.ext)answer('Code graph',['Say "import graph" to load graphify-out/graph.json.']);return}
 const t=Object.keys(TABS).find(k=>new RegExp('^show( me)?( my| the)? '+TABS[k].toLowerCase()+'$').test(q));if(t){$('#ans').hidden=true;if(t==='graph')openWorkGraph();else go(t);say(TABS[t]+' open.');return}
 return ask(q,raw.trim())}
if(q==='import graph'){go('graph');return document.querySelector('.gside input[type=file]').click()}
if(/^(timer\b.*|focus|normal|reset|help|time|today|plan)$/.test(q)||Object.values(TABS).some(v=>v.toLowerCase()===q)){if(q==='help')answer('You can say',['revise DSA tomorrow; hackathon X friday','done revise DSA · slept 7 hours · drank 2 glasses','read 10 pages · mood 4 · note: good day','what is due this week? · show projects · find Python','timer 25 · import graph']);return oldRun(raw)}
log('> '+raw.trim());
{const dm=q.match(/^(?:i )?(?:have |just )?(?:done|finished|completed)\s+(.+)/);
if(CAPTURE.test(q)||(SAYSWHEN.test(q)&&!CHATTY.test(q))||(dm&&(match(dm[1],items.filter(x=>!closed(x)),x=>x.t)||match(dm[1],D.habits,x=>x.n))))return organise(raw)}
converse(raw.trim())};
/* intent routing: an entry is filed only when the words ask for one (add, remind me, task:, a tracker log,
   or a plain instruction with a date). Tracker questions are answered from the tracker. Everything else is conversation. */
const TRACK=/\b(due|overdue|deadlines?|pending|still open|streaks?|habits?|life balance|upcoming)\b|\b(my|open|any|all|which|what) (tasks?|projects?|agents?|hackathons?|internships?)\b|\b(water|sleep|mood|energy|pages|focus)\b.*\btoday\b|\b(today|tomorrow|this week)\b.*\b(tasks?|plan|schedule)\b|\bon (today|tomorrow|this week)\b/,
CAPTURE=/^(please\s+)?(add|create|remind me|remember to|(an?\s+)?(new\s+)?(task|project|hackathon|hack|internship|intern)\b\s*:?\s+\S|(note|journal|(2027 )?goal)\s*:|drank\b|slept\b|(water|sleep)( \d|$)|(focused|studied|coded)\b.*\d|read (\d|some pages|pages)|(my )?(mood|energy)( \d|$)|(i )?(have |just )?(submitted|applied (to|for))\s+\S)/,
SAYSWHEN=/\b(today|tonight|tomorrow|(mon|tues?|wednes|thurs?|fri|satur|sun)day|mon|tue|thu|fri|\d{4}-\d\d-\d\d|\d{1,2}(:\d\d)?\s?(am|pm)|\d{1,2}(st|nd|rd|th)? (jan|feb|mar|apr|may|jun|jul|aug|sep|oct|nov|dec)\w*|next week|every (day|week|month))\b/,
CHATTY=/^(i'?m\b|i am\b|i (feel|think|was|will|love|like|hate|don'?t|can'?t|just|had|did)\b|you\b|we\b|it\b|that\b|this\b|is\b|are\b|can\b|could\b|would\b|will\b|do\b|does\b|did\b|thanks?\b|ok(ay)?\b|yes\b|no\b|hi\b|hello\b|hey\b|good\b|tell\b|why\b|who\b|where\b|what\b|how\b|when\b|see you\b|let'?s\b|the\b)|\?$/;
/* conversation: goes to the configured AI model in one chat session, so the model sees the earlier turns.
   Nothing here writes to the tracker. */
let talking=null;const RECALL=/\b(remember|recall|told you|about me|do you know my|what do you know)\b/i,nap=ms=>new Promise(r=>setTimeout(r,ms));
function cancelTalk(){if(!talking)return;talking.stop=true;if(talking.turn)api('/sessions/'+talking.sid+'/stop','POST',{turn_id:talking.turn}).catch(()=>{})}
async function converse(text){if(talking){say('I am still answering. Say stop to cancel.',{quiet:true});return}
const me=talking={};flash='Thinking';core();
try{const send=async()=>{me.sid=sessionStorage.getItem('jarvis-chat')||'';if(!me.sid){me.sid=(await api('/sessions','POST',{})).body.id;sessionStorage.setItem('jarvis-chat',me.sid)}
  const r=await api('/sessions/'+me.sid+'/turns','POST',{text,mode:'chat',use_memory:!(/^(?:please\s+)?(?:search (?:the )?web for|search online for|ask nvidia)(?:\s|:|$)/i.test(text))&&RECALL.test(text)});if(r.status===409&&/limit/i.test(r.body.error||''))throw{status:404};return r};
 let r;try{r=await send()}catch(e){if(e.status!==404)throw e;sessionStorage.removeItem('jarvis-chat');r=await send()}  /* the session ended or is full: start a new one */
 if(r.status!==202)throw new Error(r.body.error||'The model request could not start.');
 let t=r.body.turns.at(-1);me.turn=t.id;if(me.stop)cancelTalk();
 /* the reply is shown and spoken sentence by sentence while the model is still writing it */
 const feed=voice.stream(),show=o=>{clearInterval(typing);$('#say').textContent=o.length<=220?o:o.slice(0,o.slice(0,200).search(/[.!?](\s|$)/)+1||160)+' …'};
 while(t.state==='running'||t.state==='stopping'){await nap(300);t=(await api('/sessions/'+me.sid)).body.turns.find(x=>x.id===me.turn);flash=t.waiting?'Waiting for the model':t.output?null:'Thinking';core();energy=Math.max(energy,.8);
  if(t.output&&!me.stop){show(t.output.trim());feed.push(t.output)}}
 flash=null;const out=(t.output||'').trim(),ok=t.state==='succeeded'&&out;feed.end(ok?t.output:'');
 if(t.state==='cancelled')say('Cancelled.',{quiet:true});
 else if(!ok)say(t.error||'The model did not answer.');
 else{show(out);if(out.length>220)answer('Jarvis',out.split('\n').filter(Boolean))}}
catch(e){say(e.message)}finally{flash=null;talking=null;core()}}
$('#in').placeholder='Tell Jarvis anything, or ask: what is due this week?';
{const a=el('div',null,'card');a.id='ans';a.hidden=true;a.setAttribute('aria-live','polite');$('#inline-actions').append(a)}
{const a=el('section');a.id='action';a.hidden=true;a.setAttribute('aria-label','Task and workflow actions');$('#inline-actions').append(a)}
let permissionPending=false;
function inlineConfirm(message){if(permissionPending)return Promise.resolve(false);permissionPending=true;const p=$('#permission');return new Promise(resolve=>{const finish=ok=>{p.hidden=true;p.replaceChildren();permissionPending=false;resolve(ok)};p.replaceChildren(el('h2','Permission required'),el('p',message),btn('Allow',()=>finish(true)),btn('Cancel',()=>finish(false)));p.hidden=false;p.scrollIntoView({block:'nearest'})})}
async function command(text){core('Thinking');try{const r=(await api('/hq/command','POST',{text})).body;answer(text,r.text.split('\n').filter(Boolean).slice(0,40));say(r.ok?'Done.':'That command did not succeed.')}catch(e){say(e.message)}finally{core()}}
/* agent execution: auto-routed, shown as an exact-scope approval, run only after the user approves */
let runningTask=null,currentWf=null;
/* multi-step workflows: plan, exact per-step scopes, plan approval for review steps, own approval for write steps */
async function startWorkflow(goal){flash='Planning';core();try{const r=await api('/hq/workflows','POST',{goal});flash=null;if(r.status!==201)throw new Error(r.body.error||'Planning failed.');
currentWf=r.body.id;showWorkflow(r.body);say(`Plan ready with ${r.body.steps.length} steps. Review it before anything runs.`)}catch(e){flash=null;core();panel('Workflow not planned',el('p',e.message));say(e.message)}}
async function wfAction(path,body){try{const r=await api('/hq/workflows/'+currentWf+path,'POST',body||{});if(r.status>=400)throw new Error(r.body.error||'Request failed.');showWorkflow(r.body)}catch(e){say(e.message)}}
const WF_CORE={planned:'Awaiting approval',awaiting_approval:'Awaiting approval',running:'Executing',paused:'Standby',succeeded:'Task completed',failed:'Error',cancelled:'Standby'};
function showWorkflow(wf){const rows=wf.steps.map(s=>{const d=el('div',null,'row wfstep');const info=el('span');info.append(el('b',s.id+' '),document.createTextNode('· '+s.platform+(s.risk==='workspace_write'?' · writes files':' · read/review')));
const st=el('small',s.state+(s.depends_on.length?' · after '+s.depends_on.join(', '):'')+(s.note?' · '+s.note:''),s.state==='failed'||s.state==='interrupted'?'late':'');d.append(info,st);
const det=el('details');det.append(el('summary','Exact scope'),kv('Directory',s.cwd),kv('Command',s.argv.join(' ')),kv('Timeout',s.timeout+' s'),kv('Done when',s.criterion),...(s.output?[el('pre',s.output.slice(-800))]:[]));d.append(det);
if(s.state==='awaiting_approval')d.append(btn('Approve step '+s.id,()=>wfAction('/steps/'+s.id+'/approve',{digest:s.digest})));
if((s.state==='failed'||s.state==='interrupted')&&!['cancelled','succeeded'].includes(wf.state))d.append(btn('Retry '+s.id,()=>wfAction('/steps/'+s.id+'/retry')));return d});
const ctl=[];if(wf.state==='planned')ctl.push(btn('Approve plan',()=>wfAction('/approve',{digest:wf.plan_digest})));
if(wf.state==='running'||wf.state==='awaiting_approval')ctl.push(btn('Pause',()=>wfAction('/pause')));if(wf.state==='paused')ctl.push(btn('Resume',()=>wfAction('/resume')));
if(['planned','running','awaiting_approval','paused'].includes(wf.state))ctl.push(btn('Cancel workflow',()=>wfAction('/cancel')));
const note=wf.state==='planned'?[el('small','Approving the plan runs only the read/review steps at these exact scopes. Each step that writes files asks again.')]:[];
const av=wf.report&&wf.report.assessment;if(av)note.push(el('small','Independent check: '+av.verdict+' · '+av.requirements.filter(r=>r.verdict==='satisfied').length+' of '+av.requirements.length+' steps supported by recorded evidence'));
panel('Workflow · '+wf.state,kv('Goal',wf.goal),...note,...rows,...ctl);core(WF_CORE[wf.state]);if(['succeeded','failed','cancelled'].includes(wf.state))setTimeout(()=>core(),4000)}
async function refreshWorkflow(id,state){if(id!==currentWf)return;try{const wf=(await api('/hq/workflows/'+id)).body;showWorkflow(wf);
const once={once:'wf:'+id+':'+state};if(state==='succeeded')say('Workflow finished. All steps verified.',once);else if(state==='failed')say('Workflow stopped: a step failed.',once);else if(state==='awaiting_approval')say('A step that writes files needs your approval.',once)}catch{}}
function closeBtn(a){const b=btn('✕',()=>a.hidden=true);b.className='x';b.setAttribute('aria-label','Close');return b}
function panel(title,...nodes){const a=$('#action');a.dataset.kind='action';a.replaceChildren(el('h2',title),closeBtn(a),...nodes);a.hidden=false;a.scrollIntoView({block:'nearest'});return a}
function kv(k,v){const p=el('p');p.append(el('b',k+': '),document.createTextNode(String(v)));return p}
async function orchestrate(task){flash='Planning';core();try{
const r=await api('/approvals','POST',{platform:'auto',task});if(r.status!==201)throw new Error(r.body.error||'The task could not be prepared.');const ap=r.body,sc=ap.scope;flash=null;core('Awaiting approval');
const rows=[kv('Task',sc.task),kv('Agent',sc.platform+(ap.route?' · fit '+ap.route.score+'/100':'')),kv('Directory',sc.cwd),kv('Timeout',sc.timeout+' s'),kv('Command',(sc.argv||[]).join(' ')),
...(ap.route?[...ap.route.reasons,...ap.route.warnings].slice(0,4).map(x=>el('small',x)):[]),el('small','Runs with this agent\'s own permissions in that directory. Inference is not verified until the task finishes.')];
const go=btn('Approve and run',async()=>{go.disabled=no.disabled=true;try{await api('/approvals/'+ap.id+'/approve','POST',{scope_digest:ap.scope_digest});
const t=(await api('/tasks','POST',{approval_id:ap.id})).body;runningTask=t.id;showRun(sc,runningTask,t.state||'queued');const now=(await api('/tasks/'+t.id)).body;if(TERMINAL.includes(now.state))taskFinished(t.id,now.state)}catch(e){say(e.message);core()}}),
no=btn('Deny',async()=>{go.disabled=no.disabled=true;try{await api('/approvals/'+ap.id+'/deny','POST',{})}catch{}$('#action').hidden=true;say('Denied. Nothing ran.');core()});
panel('Approve agent task',...rows,go,no);say('This needs your approval before anything runs.')}
catch(e){flash=null;core();panel('Agent task not started',el('p',e.message));say(e.message)}}
function showRun(sc,id,state){const cancel=btn('Cancel task',async()=>{cancel.disabled=true;try{await api('/tasks/'+id+'/cancel','POST',{})}catch(e){say(e.message)}});
const wait=el('small','');/* one inference at a time: show why this task is queued, while it is */
const poll=setInterval(async()=>{if(runningTask!==id)return clearInterval(poll);try{const q=(await api('/inference')).body.waiting.find(x=>x.kind==='agent'&&x.reason);wait.textContent=q?q.reason:'';if(q)core('Waiting for the model');else if(coreName==='Waiting for the model')core()}catch(e){}},1500);
panel('Agent task · '+state,kv('Task',sc.task),kv('Agent',sc.platform),kv('Task id',id.slice(0,8)),wait,cancel);say('Approved. Running on '+sc.platform+'.')}
const TERMINAL=['succeeded','failed','cancelled','timed_out','interrupted','denied','unavailable'];
async function taskFinished(id,state){if(id!==runningTask)return;runningTask=null;try{const d=(await api('/tasks/'+id)).body;
const out=String(d.output||d.error||'').split('\n').filter(Boolean).slice(-20).map(x=>el('p',x));
panel('Agent task · '+state,kv('Agent',d.platform||''),kv('Exit code',d.exit_code??'n/a'),...(d.verification?[kv('Verification',d.verification.status||JSON.stringify(d.verification))]:[]),
...(d.artifacts&&d.artifacts.length?[kv('Artifacts',d.artifacts.length)]:[]),...(out.length?out:[el('p','No output was returned.')]));
say(state==='succeeded'?'Task finished.':'Task '+state.replace('_',' ')+'.')}catch(e){say(e.message)}}
/* System: live agents, providers, automation settings and focus history from the backend */
async function renderSystem(bd){const at=tab;bd.replaceChildren(el('h2','System'),el('p','Loading live status…'));
try{const[t,p,r,f]=await Promise.all([api('/tasks'),api('/providers'),api('/hq/reminders'),api('/hq/timer')]);if(tab!==at)return;
const sec=(title,...n)=>{const d=el('section',null,'sys');d.append(el('h3',title),...n);return d};
const tasks=[...(t.body.foreground||[]),...(t.body.background||[])].sort((a,b)=>String(b.updated_at).localeCompare(String(a.updated_at))).slice(0,12);
const trows=tasks.length?tasks.map(x=>{const r_=el('div',null,'row');r_.append(el('span',x.platform+' · '+x.id.slice(0,8)),el('small',x.state+(x.updated_at?' · '+String(x.updated_at).slice(0,16).replace('T',' '):'')));
if(['running','queued','launching','claimed'].includes(x.state))r_.append(btn('Cancel',async()=>{try{await api('/tasks/'+x.id+'/cancel','POST',{});say('Cancel requested.')}catch(e){say(e.message)}}));return r_}):[el('p','No tasks recorded yet.')];
const prows=p.body.providers.map(x=>{const r_=el('div',null,'row');r_.append(el('span',x.name),el('small',x.status+(x.selected?' · selected':'')+(x.foreground_supported?'':' · handoff only')));return r_});
const cfg=r.body,ctl=el('div',null,'xgrid'),field=(label,inp)=>{const l=el('label',label);l.append(inp);return l};
const on=el('input');on.type='checkbox';on.checked=cfg.enabled;const hl=el('input');hl.type='checkbox';hl.checked=cfg.health;
const num=(v,min,max)=>{const i=el('input');i.type='number';i.min=min;i.max=max;i.value=v;return i},qs=num(cfg.quiet_start,0,23),qe=num(cfg.quiet_end,0,23),ld=num(cfg.lead_days,0,14);
const saveCfg=async()=>{try{await api('/hq/reminders','POST',{enabled:on.checked,health:hl.checked,quiet_start:+qs.value,quiet_end:+qe.value,lead_days:+ld.value});say('Automation settings saved.')}catch(e){say(e.message)}};
[on,hl,qs,qe,ld].forEach(i=>i.onchange=saveCfg);ctl.append(field('Reminders',on),field('Health alerts',hl),field('Quiet from (hour)',qs),field('Quiet until (hour)',qe),field('Remind days ahead',ld));
const tv=f.body,frows=tv.history.length?tv.history.map(h=>el('p',new Date(h.started_ts*1e3).toLocaleString()+' · '+Math.round(h.focused_seconds/60)+' of '+Math.round(h.planned_seconds/60)+' min'+(h.completed?'':' · stopped'))):[el('p','No focus sessions yet.')];
const vs=await voice.load(),sp=vs.speech,vc=sp.settings,vctl=el('div',null,'xgrid'),micSel=el('select'),wk=el('input');wk.type='checkbox';wk.checked=voice.wake;
const box=k=>{const i=el('input');i.type='checkbox';i.checked=vc[k];i.onchange=()=>vset({[k]:i.checked});return i},pickOf=(k,opts)=>{const x=el('select');opts.forEach(([a,b])=>x.add(new Option(b,a)));x.value=vc[k];x.onchange=()=>vset({[k]:x.value});return x},
slide=(k,min,max)=>{const i=el('input');i.type='range';i.min=min;i.max=max;i.step=.05;i.value=vc[k];i.onchange=()=>vset({[k]:+i.value});return i};
const vset=async o=>{try{await voice.set(o);if(tab===at)renderSystem(bd)}catch(e){say(e.message)}};
const cloudBox=el('input');cloudBox.type='checkbox';cloudBox.checked=vc.cloud;cloudBox.onchange=async()=>{if(!cloudBox.checked)return vset({cloud:false});cloudBox.checked=false;cloudBox.disabled=true;try{if(await inlineConfirm('Cloud speech sends the text of each spoken reply to ElevenLabs and uses your paid credits. Allow it?')){cloudBox.checked=true;await vset({cloud:true})}}finally{cloudBox.disabled=false}};
const kk=sp.kokoro,vname={kokoro:kk.voice_label,amelia:'Amelia (ElevenLabs, cloud)',local:'Piper Cori',browser:'Browser voice'};
const vstate=el('p','Active voice: '+sp.label+(sp.active==='kokoro'?' · local processing · no API key required · no monthly character quota · no subscription required':sp.active==='local'?' ('+sp.local.voice+', on this computer)':sp.active==='amelia'&&sp.amelia.voice_name?' ('+sp.amelia.voice_name+')':'')+'. Preferred: '+vname[vc.voice]+'. Automatic fallback: '+(vc.fallback==='none'?'off':'on')+'.');vstate.id='vstate';
const kstate=el('p',kk.available?'Kokoro model: '+kk.model+' · '+(kk.loading?'loading…':kk.loaded?'loaded'+(kk.memory_mb?' ('+kk.memory_mb+' MB)':''):'not loaded (loads when JARVIS next speaks)')+' · speech service on this computer only (127.0.0.1) · works offline.':'Kokoro is not installed. '+kk.setup);kstate.id='kstate';
const vnotes=[kk.error?'Kokoro: '+kk.error:null,vc.voice==='amelia'&&!sp.amelia.configured?'Amelia: '+sp.amelia.setup:null,sp.local.available?null:'Piper fallback: '+sp.local.setup,sp.error?'Last speech error: '+sp.error:null].filter(Boolean).map(t=>el('small',t));
const vprev=btn('Preview voice',()=>voice.speak("Hey, it's Jarvis! I'm all set, and honestly, I can't wait to get started. So, what are we working on today?",{preview:true})),vstop=btn('Stop speech',()=>voice.stop());
/* ElevenLabs: the key goes to the server's private file and is never sent back or kept in the browser */
const keyIn=el('input');keyIn.type='password';keyIn.autocomplete='off';keyIn.placeholder=sp.amelia.has_key?'Saved. Type to replace':'Paste the key';
const vidIn=el('input');vidIn.type='text';vidIn.autocomplete='off';vidIn.value=sp.amelia.voice_id||'';vidIn.placeholder='From My Voices in ElevenLabs';
const lim=el('input');lim.type='number';lim.min=0;lim.max=200000;lim.step=500;lim.value=vc.cloud_limit;lim.onchange=()=>vset({cloud_limit:Math.round(+lim.value)});
const vres=el('small',sp.amelia.plan?`ElevenLabs plan ${sp.amelia.plan.tier}: ${sp.amelia.plan.used} of ${sp.amelia.plan.limit} characters used.`:'');vres.id='vtest';vres.setAttribute('aria-live','polite');
const vsave=btn('Save key and voice ID',async()=>{try{const o={voice_id:vidIn.value.trim()};if(keyIn.value)o.api_key=keyIn.value.trim();await voice.call('/voice/provider',o);keyIn.value='';await voice.load();say('Saved on this computer.');if(tab===at)renderSystem(bd)}catch(e){say(e.message)}});
const vtest=btn('Test connection',async()=>{vres.textContent='Asking ElevenLabs…';try{const r=await voice.call('/voice/provider/test',{});
vres.textContent=(r.voice_name?(r.is_amelia?'Confirmed: ':'This ID is not Amelia. It is: ')+r.voice_name+'. ':'No voice ID saved yet. ')+(r.candidates.length?'Amelia voices in your account: '+r.candidates.map(c=>c.name+' = '+c.voice_id).join('; ')+'. ':'No Amelia voice in your account yet: add it from the Voice Library. ')+`Plan ${r.plan.tier}: ${r.plan.used} of ${r.plan.limit} characters used. No credits were spent.`;voice.load().catch(()=>{})}catch(e){vres.textContent='Test failed: '+e.message}});
const vclear=btn('Clear phrase cache ('+sp.cache.phrases+')',async()=>{try{await voice.call('/voice/cache/clear',{});say('Phrase cache cleared.');if(tab===at)renderSystem(bd)}catch(e){say(e.message)}});
const vbtns=el('div',null,'tools');vbtns.append(vprev,vstop,vsave,vtest,vclear);
micSel.add(new Option('Default microphone',''));try{(await navigator.mediaDevices.enumerateDevices()).filter(d=>d.kind==='audioinput'&&d.deviceId&&d.deviceId!=='default').forEach((d,n)=>micSel.add(new Option(d.label||'Microphone '+(n+1),d.deviceId)))}catch{}
micSel.value=localStorage.getItem('jarvis-mic')||'';micSel.onchange=()=>{localStorage.setItem('jarvis-mic',micSel.value);say('Microphone saved.')};
wk.onchange=async()=>{if(!(await voice.setWake(wk.checked)))wk.checked=false};
vctl.append(field('Speak replies',box('enabled')),field('Speak automatically',box('auto')),field('Voice provider',pickOf('voice',[['kokoro','Kokoro (local, default)'],['local','Piper Cori (local, lightweight)'],['browser','Browser voice'],['amelia','Amelia (ElevenLabs, cloud, paid)']])),...(kk.voices.length?[field('Kokoro voice',pickOf('kokoro_voice',kk.voices.map(n=>[n,n==='af_heart'?'Heart (af_heart, default)':n])))]:[]),field('Fallback voice',pickOf('fallback',[['local','Piper Cori'],['browser','Browser voice'],['none','None (stay silent)']])),field('Allow cloud speech',cloudBox),field('Volume',slide('volume',0,1)),field('Speaking speed ('+vc.rate+'×)',slide('rate',.5,2)),field('Push-to-talk button',box('ptt')),field('ElevenLabs API key',keyIn),field('Amelia voice ID',vidIn),field('Cloud characters per day (used '+sp.amelia.used_today+')',lim),field('Cache repeated short phrases',box('cache')),field('Microphone',micSel),field('Wake word "Jarvis" (local only)',wk));
const vinfo=el('p',vs.available?`Local speech recognition: ${vs.engine} (${vs.model}). Audio stays on this computer.`:'Local speech recognition not installed. '+vs.setup);
if(tab!==at)return;
const sv=el('div');sv.id='sysvitals';const ss=el('div');ss.id='sysstatus';const chat=el('a','Open the assistant chat page');chat.href='/assistant';
bd.replaceChildren(el('h2','System'),sec('This computer',ss,sv,chat),sec('Agents',...trows),sec('Voice',vstate,kstate,...vnotes,vinfo,vctl,vbtns,vres),sec('Providers',...prows),sec('Automation',ctl),sec('Focus · today '+Math.round(tv.today_focused_seconds/60)+' min',...frows));systemVitals();sysStatus()}
catch(e){if(tab===at)bd.replaceChildren(el('h2','System'),el('p',e.message))}}
async function timer(action,minutes){try{showTimer((await api('/hq/timer','POST',minutes?{action,minutes}:{action})).body)}catch(e){say(e.message)}}
async function syncTimer(){try{showTimer((await api('/hq/timer')).body)}catch{}}
let timerView=null;
function showTimer(t){const was=timerView;timerView=t;const skew=Date.now()/1e3-t.server_time;
end=t.active&&!t.paused?(t.ends_ts+skew)*1e3:0;timerPaused=t.active&&t.paused?t.remaining_seconds:null;if(!t.active)$('#timer').textContent='';
if(was&&was.active&&!t.active&&t.history[0]?.completed){say('Focus session complete. Take a breath.');glitch()}core();tick()}
/* activity log and assistant state from real runtime events */
const TASK_STATE={running:'Executing',launching:'Executing',queued:'Planning',pending:'Awaiting approval',succeeded:'Task completed',failed:'Error',timed_out:'Error',interrupted:'Error',cancelled:'Standby'};
let flash=null,flashTimer=0,coreName='';const LINK={connecting:'Connecting',none:'No session',expired:'Session expired',down:'Disconnected'};
function core(override){const busy=liveTasks.size,name=override||(voice.listening?'Listening':'')||flash||(!online?LINK[link]:busy?'Executing':timerView?.active&&!timerView.paused?'Focus':voice.speaking?'Speaking':'Standby');
if(name!==coreName){coreName=name;mode(name==='Error'||(!online&&link!=='connecting'&&name===LINK[link])?'alert':'',name)}document.body.dataset.link=online?'ok':link;energy=Math.max(energy,name==='Standby'||!online?0:.8)}
const liveTasks=new Set();
function describe(e){const d=e.detail||{};if(e.entity_type==='hq'){if(e.category.startsWith('item.'))return({created:'added',updated:'updated',status:'status changed',deleted:'removed'}[e.state]||e.state)+' · '+(d.title||'entry');
if(e.category==='reminder')return 'reminder · '+(d.text||'');if(e.category==='import.browser')return 'imported '+d.items+' browser entries';if(e.category.startsWith('timer.'))return 'focus '+e.state;if(e.category==='dash.updated')return 'dashboard updated';if(e.category.startsWith('voice.'))return 'voice · '+(e.state==='speaking'?'speaking':e.state==='stopped'?'stopped':e.state==='muted'?'muted':'settings saved');return e.category}
if(e.entity_type==='workflow')return 'workflow · '+e.category.replace('_',' ')+(d.step?' · '+d.step:'')+' · '+e.state;return e.entity_type+' '+String(e.entity_id).slice(0,8)+' · '+(e.state||e.category)}
function onEvent(e,live){log(describe(e));if(live&&e.entity_type==='workflow')refreshWorkflow(e.entity_id,e.state);if(live&&e.entity_type==='task'&&TERMINAL.includes(e.state))taskFinished(e.entity_id,e.state);if(e.entity_type==='task'&&e.state){if(['running','launching'].includes(e.state))liveTasks.add(e.entity_id);else liveTasks.delete(e.entity_id);
if(live){const n=TASK_STATE[e.state];if(n&&n!=='Executing'){flash=n;clearTimeout(flashTimer);flashTimer=setTimeout(()=>{flash=null;core()},n==='Error'?8000:3000)}energy=1;waves.push(0);core()}}
if(live&&e.category==='proactive.suggestion'&&e.detail?.text&&!talking){say(e.detail.text,{quiet:true})}
if(live&&e.category==='reminder'&&e.detail?.text){say(e.detail.text+'.',{once:'reminder:'+e.seq});}
if(live&&e.category?.startsWith('voice.'))voice.onEvent(e);
if(live&&e.entity_type==='hq'){if(e.detail?.version>version&&!saving)pull().catch(()=>{});if(e.category.startsWith('timer.'))syncTimer()}}
async function stream(cursor){while(true){try{const r=await fetch('/v1/events',{headers:{Authorization:'Bearer '+TOKEN,'Last-Event-ID':String(cursor)},cache:'no-store'});if(r.status===401){online=false;link='expired';core();say('This link stopped working because JARVIS was restarted. Run “jarvis-hub dashboard” and open the link it prints.',{quiet:true});log('session token rejected');return}if(!r.ok)throw 0;
online=true;link='ok';core();sysStatus();const rd=r.body.getReader(),dec=new TextDecoder();let buf='';
for(;;){const {value,done}=await rd.read();if(done)break;buf+=dec.decode(value,{stream:true});let k;while((k=buf.indexOf('\n\n'))>=0){const block=buf.slice(0,k);buf=buf.slice(k+2);
const data=block.split('\n').filter(l=>l.startsWith('data: ')).map(l=>l.slice(6)).join('');if(data){try{const e=JSON.parse(data);cursor=Math.max(cursor,e.seq||0);onEvent(e,true)}catch{}}}}}catch{}
online=false;link='down';core();await new Promise(r=>setTimeout(r,3000));try{await pull();await syncTimer()}catch{}}}
/* verified state of each part, so one failing part is named instead of a blanket Offline */
const partState=(h,k)=>k==='desktop'?(h.desktop.connected?'connected':'not connected'):h[k].state.replace('_',' ');
const statusLines=()=>health?['Dashboard: '+(health.dashboard.state==='ok'?'running':'running, but its database is not readable'),'AI model: '+(health.ai.state==='ready'?health.ai.model+' is installed and Ollama is running':health.ai.detail),'Voice: '+(health.voice.state==='ready'?health.voice.label+(health.voice.enabled?'':' (muted)'):'no voice is available'),'EMO / DO.IT desktop app: '+(health.desktop.connected?'connected':'not connected')]:['Status not checked yet.'];
async function sysStatus(){try{const h=(await api('/hq/status')).body,was=health;health=h;
[['ai','AI model'],['voice','voice'],['desktop','desktop app']].forEach(([k,n])=>{const now=partState(h,k);if(was?now!==partState(was,k):k!=='desktop'&&now!=='ready')log(n+' · '+now)});
$('#mode').parentNode.title=statusLines().join('\n');$('#sysstatus')?.replaceChildren(...statusLines().map(l=>el('p',l)))}catch{}}
/* mission vitals: measured host and agent state next to the tracker counts */
async function systemVitals(){try{const v=(await api('/hq/vitals')).body,m=v.health.memory,dk=v.health.disk.used_percent;
const rows=[['CPU load',v.cpu_load_percent],['Memory',m?m.used_percent:null],['Disk',dk]].map(([n,p])=>{const d=el('div',null,'m'),h=el('div'),tr=el('div',null,'track'),f=el('i');h.append(el('span',n),el('span',p==null?'n/a':p+'%'));f.style.width=(p||0)+'%';tr.append(f);d.append(h,tr);return d});
const a=el('p',null,'tag');a.textContent=`Agents: ${v.running} running · ${v.queued} queued · ${v.failed} failed · ${v.succeeded} done`;
$('#sysvitals')?.replaceChildren(...rows,a)}catch{}}  /* shown in the System tab: Home stays as designed */
async function boot(){if(!TOKEN){online=false;link='none';core();say('Not connected. Open JARVIS with its private launch link to load your data.');log('no session token');return}
try{let st=(await api('/hq')).body;
const old=JSON.parse(localStorage.getItem(KEY)||'null'),oldDash=JSON.parse(localStorage.getItem(DKEY)||'null');
if(!localStorage.getItem('jarvis-hq-imported')&&(valid(old)||dvalid(oldDash))){const r=(await api('/hq/import','POST',{items:valid(old)?old.map(i=>({id:i.id,k:i.k,t:i.t.replace('in HALCYON','in JARVIS').trim(),d:i.d,st:i.st,...(/^\d{4}-\d\d-\d\d$/.test(i.dn||'')?{dn:i.dn}:{})})).filter(i=>i.t&&i.t.length<=300&&!/[\x00-\x1f]/.test(i.t)&&/^[A-Za-z0-9_-]{1,40}$/.test(i.id)&&(!i.d||/^\d{4}-\d\d-\d\d$/.test(i.d))):[],dash:dvalid(oldDash)?oldDash:null})).body;
localStorage.setItem('jarvis-hq-imported',new Date().toISOString());log('migrated '+r.imported+' browser entries');st=r}
ready=true;adopt(st);await voice.load().catch(()=>{});if(localStorage.getItem('jarvis-voice')){if(voice.sp&&!voice.sp.saved)await voice.set({enabled:localStorage.getItem('jarvis-voice')==='on'}).catch(()=>{});localStorage.removeItem('jarvis-voice')}
const act=(await api('/hq/activity')).body;act.events.forEach(e=>onEvent(e,false));await syncTimer();setInterval(systemVitals,10000);setInterval(sysStatus,30000);stream(act.cursor)}
catch(e){link=e.status===401?'expired':'down';core();say(e.message,{quiet:true});log(e.status===401?'session token rejected':'dashboard unreachable')}}
/* voice: opt-in, half-duplex (never listens while speaking), one utterance and one speaker at a time.
   Settings and the voice itself come from the server, shared with DO.IT; the browser voice is the offline fallback. */
const voice=(()=>{const SR=window.SpeechRecognition||window.webkitSpeechRecognition;
/* the speaker itself (queue, sentence-by-sentence speech, ownership) is speech.js, shared with the assistant page */
const v=JarvisSpeech({auth:()=>TOKEN,onState:()=>{paintToggle();if(['Standby','Speaking','Focus',''].includes(coreName))core()},onNote:log});  /* speaking never replaces a state that matters more */Object.assign(v,{listening:false,rec:null});
const paintToggle=()=>{toggle.textContent=v.on?'Voice on':'Voice off';toggle.setAttribute('aria-pressed',v.on);mic.hidden=!!v.sp&&!v.sp.settings.ptt};
{const stopSpeech=v.stop;v.stop=()=>{v.rec?.abort();v.listening=false;stopSpeech();core();return 'stopped'}}
v.setOn=async on=>{try{await v.set({enabled:on});say(on?'Voice replies on.':'Voice muted.')}catch(e){say(e.message)}};
const chips=$('.chips'),toggle=el('button','Voice off');toggle.type='button';toggle.setAttribute('aria-pressed',false);toggle.onclick=()=>v.setOn(!v.on);chips.append(toggle);
/* microphone: the local whisper.cpp engine when installed (audio never leaves this computer), else the
   browser recogniser after one-time consent. One listener at a time; never records while speaking. */
v.local=null;v.clip=null;v.busy=false;
v.status=async()=>{if(v.local===null){try{await v.load()}catch{v.local=false}}return v.local};
async function recordClip({maxMs=15000,silenceMs=900,waitMs=6000}={}){const id=localStorage.getItem('jarvis-mic')||'';
const audio={echoCancellation:true,noiseSuppression:true,autoGainControl:true};
const stream=await navigator.mediaDevices.getUserMedia({audio:id?{...audio,deviceId:{exact:id}}:audio});
const ctx=new AudioContext(),src=ctx.createMediaStreamSource(stream),node=ctx.createScriptProcessor(4096,1,1),chunks=[];let started=false,loud=0,floor=0.002;const t0=performance.now();
return new Promise(resolve=>{let done=false;const stop=()=>{if(done)return;done=true;node.disconnect();src.disconnect();stream.getTracks().forEach(t=>t.stop());ctx.close();mic.style.setProperty('--lvl','0');resolve({chunks,rate:ctx.sampleRate,started})};
v.clip={stop};node.onaudioprocess=e=>{const d=e.inputBuffer.getChannelData(0);chunks.push(new Float32Array(d));let q=0;for(const x of d)q+=x*x;const rms=Math.sqrt(q/d.length),now=performance.now();
mic.style.setProperty('--lvl',Math.min(1,rms*12).toFixed(2));if(rms>Math.min(.02,Math.max(.006,3*floor))){started=true;loud=now}
else if(!started)floor=.85*floor+.15*rms;
if((started&&now-loud>silenceMs)||now-t0>maxMs||(!started&&now-t0>waitMs))stop()};src.connect(node);node.connect(ctx.destination)})}
function toWav(chunks,rate){const n=chunks.reduce((a,c)=>a+c.length,0),all=new Float32Array(n);let o=0;for(const c of chunks){all.set(c,o);o+=c.length}
const step=rate/16000,len=Math.floor(n/step),buf=new DataView(new ArrayBuffer(44+len*2)),w=(p,str)=>[...str].forEach((ch,i)=>buf.setUint8(p+i,ch.charCodeAt(0)));
w(0,'RIFF');buf.setUint32(4,36+len*2,true);w(8,'WAVE');w(12,'fmt ');buf.setUint32(16,16,true);buf.setUint16(20,1,true);buf.setUint16(22,1,true);buf.setUint32(24,16000,true);buf.setUint32(28,32000,true);buf.setUint16(32,2,true);buf.setUint16(34,16,true);w(36,'data');buf.setUint32(40,len*2,true);
for(let i=0;i<len;i++){let a=0;const s0=Math.floor(i*step),s1=Math.max(s0+1,Math.floor((i+1)*step));for(let k=s0;k<s1;k++)a+=all[k]||0;const x=Math.max(-1,Math.min(1,a/(s1-s0)));buf.setInt16(44+i*2,x<0?x*32768:x*32767,true)}return new Blob([buf],{type:'audio/wav'})}
async function transcribe(blob){const r=await fetch('/v1/voice/transcribe',{method:'POST',headers:{Authorization:'Bearer '+TOKEN,'Content-Type':'audio/wav'},body:blob,cache:'no-store'});
const j=await r.json().catch(()=>({}));if(!r.ok)throw new Error(j.error||'Speech recognition failed.');return j.text||''}
v.listenLocal=async(opts)=>{if(v.busy)return null;v.busy=true;v.halt();v.listening=true;mic.textContent='Stop';core();
try{const clip=await recordClip(opts);v.listening=false;mic.textContent='Talk';if(!clip.started)return '';core('Transcribing');return await transcribe(toWav(clip.chunks,clip.rate))}
finally{v.listening=false;v.busy=false;mic.textContent='Talk';core()}};
const mic=el('button','Talk');mic.type='button';mic.className='mic';mic.setAttribute('aria-label','Push to talk');
mic.onclick=async()=>{if(v.listening){v.clip?.stop();v.rec?.stop();return}if(v.busy||v.wakeBusy)return;
if(await v.status()){try{const text=await v.listenLocal();if(text){log('heard · '+text);$('#in').value='';run(text)}else say('I did not hear anything.')}catch(e){say(e.message)}return}
if(!SR){say('No speech recognition is available. Install the local engine to talk to JARVIS.');return}
if(!localStorage.getItem('jarvis-mic-ok')){if(!(await inlineConfirm("Voice input uses your browser's speech recognition service, which may send audio to its provider. Continue?")))return;localStorage.setItem('jarvis-mic-ok','1')}
v.halt();const r=new SR();v.rec=r;r.lang=navigator.language||'en-US';r.interimResults=false;r.maxAlternatives=1;
r.onresult=e=>{const t=e.results[0][0].transcript.trim();if(t){$('#in').value='';run(t)}};r.onerror=e=>{if(e.error!=='aborted'&&e.error!=='no-speech')say('Voice input unavailable: '+e.error+'.')};
r.onend=()=>{v.listening=false;v.rec=null;mic.textContent='Talk';core()};v.listening=true;mic.textContent='Stop';core();r.start()};chips.append(mic);
/* Wake word defaults on; explicit opt-out persists. Local engine only, visible page only. */
v.wake=localStorage.getItem('jarvis-wake')!=='off';v.wakeBusy=false;
v.setWake=async on=>{if(on&&!(await v.status())){say('The wake word needs the local speech engine.');return false}v.wake=on;if(!on&&v.wakeBusy)v.clip?.stop();localStorage.setItem('jarvis-wake',on?'on':'off');if(on)wakeLoop();say(on?'Wake word on. Say "Jarvis" followed by a command.':'Wake word off.');return true};
async function wakeLoop(){if(v.wakeBusy)return;v.wakeBusy=true;try{while(v.wake){if(document.hidden||v.speaking||v.busy||!online||Date.now()<v.quietUntil){await new Promise(r=>setTimeout(r,800));continue}
let text='';try{text=await v.listenLocal({maxMs:15000,silenceMs:1150,waitMs:4000})}catch{await new Promise(r=>setTimeout(r,3000));continue}
if(!v.wake||document.hidden)continue;const m=(text||'').match(/^\W*(?:hey |ok |okay )?jarvis\b[\s,.!?]*(.*)$/i);if(!m)continue;
let cmd=m[1].trim();if(!cmd){say('Listening…');cmd=(await v.listenLocal({silenceMs:1150}).catch(()=>''))||''}
if(cmd&&v.wake&&!document.hidden){log('heard · '+cmd);run(cmd)}}}finally{v.wakeBusy=false}}
if(v.wake)setTimeout(()=>v.status().then(ok=>ok?wakeLoop():null),2000);
addEventListener('keydown',e=>{if(e.key==='Escape'){cancelTalk();if(v.speaking||v.listening)v.stop()}});addEventListener('pagehide',()=>{v.wake=false;v.clip?.stop()});paintToggle();return v})();
/* everything JARVIS says is also spoken, except {quiet:true}; {once:key} is spoken by one window only */
{const baseSay=say;say=function(t,o){baseSay(t);if(!o?.quiet)voice.speak(t,o)}}


(()=>{
const PIPE=['agent','project','hack','intern'],PLAN=['planner',...PIPE];
const PR=['','low','med','high'],PRN=['None','Low','Medium','High'],REP={'':'Never',d:'Daily',wd:'Weekdays',w:'Weekly',m:'Monthly'};
const VK='jarvis-views-v1';let views={};try{views=JSON.parse(localStorage.getItem(VK))||{}}catch{}
const view=()=>{const ok=tab==='planner'?['list','week','month']:['board','list'];return ok.includes(views[tab])?views[tab]:ok[0]};
const setView=v=>{views[tab]=v;try{localStorage.setItem(VK,JSON.stringify(views))}catch{}render()};
let q='',filter='',only=false,offset=0,mo=0,picked=iso(),showDone=false,lastTab='';
const dt=s=>new Date(s+'T12:00'),plus=(s,n)=>{const d=dt(s);d.setDate(d.getDate()+n);return iso(d)};
const plusM=(s,n)=>{const d=dt(s),day=d.getDate();d.setDate(1);d.setMonth(d.getMonth()+n);d.setDate(Math.min(day,new Date(d.getFullYear(),d.getMonth()+1,0).getDate()));return iso(d)};
const fmt=(s,o={day:'numeric',month:'short'})=>dt(s).toLocaleDateString('en-IN',o);
const clock=t=>{const[h,m]=t.split(':').map(Number);return(h%12||12)+(m?':'+String(m).padStart(2,'0'):'')+(h<12?' am':' pm')};
const safeUrl=u=>/^https?:\/\//i.test(u||'')?u:'';
const order=(a,b)=>closed(a)-closed(b)||(a.d||'9999').localeCompare(b.d||'9999')||(b.p||0)-(a.p||0)||(a.tm||'99').localeCompare(b.tm||'99');

/* extra fields are optional, so old data and backups still load */
const baseValid=valid;valid=a=>baseValid(a)&&a.every(i=>['tm','note','url','rep','spawn'].every(k=>i[k]==null||typeof i[k]==='string')&&(i.p==null||[0,1,2,3].includes(i.p))&&(i.sub==null||Array.isArray(i.sub)&&i.sub.every(s=>s&&typeof s.t==='string')));

/* The backend is authoritative. The planner's fields are kept in each item's details (x), and the
   server creates the next occurrence of a repeating task, so nothing here depends on this browser. */
const RC={daily:'d',weekdays:'wd',weekly:'w',monthly:'m'},RW={d:'daily',wd:'weekdays',w:'weekly',m:'monthly'},LINK={planner:'url',agent:'repo',project:'repo',hack:'link',intern:'link'};
const flat=i=>{const x=i.x||{};i.note=x.note||'';i.rep=i.k==='planner'?RC[x.repeat]||'':'';i.url=x[LINK[i.k]]||'';i.tm=x.tm||'';i.p=+x.p||0;try{i.sub=x.sub?JSON.parse(x.sub):[]}catch{i.sub=[]}if(!Array.isArray(i.sub))i.sub=[];return i};
const pack=i=>{const x={...(i.x||{})},put=(k,v)=>{if(v===undefined)return;if(v)x[k]=String(v).slice(0,1000);else delete x[k]};
 put('note',i.note);if(i.k==='planner')put('repeat',i.rep===undefined?undefined:RW[i.rep]||'');put(LINK[i.k],i.url===undefined?undefined:safeUrl(i.url));put('tm',i.tm);put('p',i.p);
 if(i.sub)x.sub=JSON.stringify(i.sub.slice(0,20).map(s=>({t:String(s.t).slice(0,120),done:!!s.done})));if(!i.sub?.length)delete x.sub;
 if(Object.keys(x).length)i.x=x;else delete i.x};
const baseSave=save;save=function(){items.forEach(pack);baseSave()};
const baseAdopt=adopt;adopt=function(st){st.items.forEach(flat);baseAdopt(st)};

/* natural language: dates, time, priority, repeat */
function smart(raw){let t=' '+raw.trim()+' ';const o={d:'',tm:'',p:0,rep:''},today=iso();
 const cut=(re,f)=>{const m=t.match(re);if(m&&f(m)!==false)t=t.replace(m[0],' ')};
 cut(/\s!(high|med|medium|low|[123])(?=\s)/i,m=>{const w=m[1].toLowerCase();o.p={high:3,1:3,med:2,medium:2,2:2,low:1,3:1}[w]});
 cut(/\s(?:every\s+(day|week|month)|(daily|weekly|monthly))(?=\s)/i,m=>{o.rep=(m[1]||m[2])[0].toLowerCase();if(m[2])o.rep={daily:'d',weekly:'w',monthly:'m'}[m[2].toLowerCase()]});
 cut(/\s(?:at\s+)?(\d{1,2})(?::([0-5]\d))?\s*(am|pm)(?=\s)/i,m=>{let h=+m[1];if(h<1||h>12)return false;h=h%12+(m[3].toLowerCase()==='pm'?12:0);o.tm=String(h).padStart(2,'0')+':'+(m[2]||'00')});
 if(!o.tm)cut(/\s(?:at\s+)?([01]?\d|2[0-3]):([0-5]\d)(?=\s)/i,m=>{o.tm=m[1].padStart(2,'0')+':'+m[2]});
 const MON=['jan','feb','mar','apr','may','jun','jul','aug','sep','oct','nov','dec'],pre='\\s(?:(?:on|by|due)\\s+)?',mn='('+MON.join('|')+')[a-z]*';
 const cal=(day,m)=>{const mi=MON.indexOf(m.toLowerCase());let y=new Date().getFullYear(),x=new Date(y,mi,+day,12);if(x.getMonth()!==mi)return false;if(iso(x)<today)x.setFullYear(y+1);o.d=iso(x)};
 cut(new RegExp(pre+'(\\d{4}-\\d\\d-\\d\\d)(?=\\s)','i'),m=>{if(isNaN(dt(m[1])))return false;o.d=m[1]});
 if(!o.d)cut(new RegExp(pre+'(\\d{1,2})(?:st|nd|rd|th)?\\s+'+mn+'(?=\\s)','i'),m=>cal(m[1],m[2]));
 if(!o.d)cut(new RegExp(pre+mn+'\\s+(\\d{1,2})(?:st|nd|rd|th)?(?=\\s)','i'),m=>cal(m[2],m[1]));
 if(!o.d)cut(/\sin\s+(\d{1,3})\s+(day|week)s?(?=\s)/i,m=>{o.d=plus(today,+m[1]*(m[2].toLowerCase()==='week'?7:1))});
 if(!o.d)cut(/\snext\s+week(?=\s)/i,()=>{o.d=plus(today,7)});
 if(!o.d)cut(/\s(?:(?:on|by|due|next)\s+)?(today|tonight|tomorrow|sunday|monday|tuesday|wednesday|thursday|friday|saturday|sun|mon|tue|wed|thu|fri|sat)(?=\s)/i,m=>{const w=m[1].toLowerCase();o.d=w==='today'||w==='tonight'?today:w==='tomorrow'?plus(today,1):plus(today,(WD.indexOf(w.slice(0,3))-new Date().getDay()+7)%7)});
 o.t=t.replace(/\s+/g,' ').trim();if(o.rep&&!o.d)o.d=today;return o}
window.jsmart=smart;
const chips=(o)=>[o.d&&el('span',fmt(o.d),'chip'),o.tm&&el('span',clock(o.tm),'chip'),o.p&&el('span',PRN[o.p],'chip '+PR[o.p]),o.rep&&el('span',REP[o.rep],'chip')].filter(Boolean);

/* editor */
const dlg=el('section');dlg.id='entry-editor';dlg.hidden=true;dlg.setAttribute('aria-label','Edit entry');$('#inline-actions').append(dlg);const closeEditor=()=>{dlg.hidden=true;dlg.replaceChildren()};dlg.addEventListener('keydown',e=>{e.stopPropagation();if(e.key==='Escape')closeEditor()});
function edit(id){const i=items.find(x=>x.id===id);if(!i)return;const sub=(i.sub||[]).map(s=>({...s})),f=el('form');
 const lab=(t,c)=>{const l=el('label',t);l.append(c);return l};
 const inp=(type,v)=>{const x=el(type==='area'?'textarea':'input');if(type!=='area')x.type=type;x.value=v||'';return x};
 const sel=(pairs,v)=>{const x=el('select');pairs.forEach(([a,b])=>x.add(new Option(b,a)));x.value=v;return x};
 const name=inp('text',i.t);name.required=true;
 const d=inp('date',i.d),tm=inp('time',i.tm),st=sel(ST[i.k].map((v,n)=>[n,v]),i.st),p=sel(PRN.map((v,n)=>[n,v]),i.p||0),rep=sel(Object.entries(REP),i.rep||''),url=inp('url',i.url),note=inp('area',i.note);url.placeholder='https://';note.maxLength=1000;name.maxLength=300;
 const xd={},kind=DETAILS[i.k].filter(([f])=>!['note','repeat','repo','link'].includes(f)).map(([f,label,type])=>{const x=inp(type||'text',i.x?.[f]);x.maxLength=1000;x.oninput=()=>xd[f]=x.value.trim();return lab(label,x)});
 const steps=el('div');const draw=()=>steps.replaceChildren(...sub.map((s,n)=>{const r=el('div',null,'sub'),c=inp('checkbox'),x=inp('text',s.t);c.checked=!!s.done;c.onchange=()=>s.done=c.checked;c.setAttribute('aria-label','Step done');x.maxLength=120;x.oninput=()=>s.t=x.value;x.setAttribute('aria-label','Step');r.append(c,x,btn('✕',()=>{sub.splice(n,1);draw()}));return r}));draw();
 const more=inp('text');more.placeholder='Add a step and press Enter';
 more.maxLength=120;const push=()=>{if(more.value.trim()&&sub.length<20){sub.push({t:more.value.trim(),done:false});more.value='';draw()}};
 more.onkeydown=e=>{if(e.key==='Enter'){e.preventDefault();push()}};
 const two=(...k)=>{const w=el('div',null,'two');w.append(...k);return w};
 const go_=el('button','Save');go_.type='submit';const del=btn('Delete',()=>{closeEditor();remove(i.id)});del.className='del';
 const acts=el('div',null,'acts');acts.append(del,btn('Cancel',()=>closeEditor()),go_);
 const link=safeUrl(i.url),a=el('a','Open link ↗');if(link){a.href=link;a.target='_blank';a.rel='noopener';a.style.color='var(--c)'}
 f.append(el('h2',TABS[i.k]),lab('Title',name),two(lab('Date',d),lab('Time',tm)),two(lab('Status',st),lab('Priority',p)),...(i.k==='planner'?[two(lab('Repeat',rep),lab('Link',url))]:[lab('Link',url)]),...kind,...(link?[a]:[]),lab('Notes',note),el('label','Steps'),steps,more,acts);
 f.onsubmit=e=>{e.preventDefault();const cur=items.find(x=>x.id===id);if(!cur||!name.value.trim())return closeEditor();push();
  const x={...(cur.x||{})};for(const f in xd){if(xd[f])x[f]=xd[f];else delete x[f]}cur.x=x;
  Object.assign(cur,{t:name.value.trim(),d:d.value,tm:tm.value,st:+st.value,p:+p.value,rep:rep.value,url:url.value.trim(),note:note.value.trim(),sub:sub.filter(s=>s.t.trim())});closeEditor();save();render()};
 dlg.replaceChildren(f);dlg.hidden=false;name.focus({preventScroll:true});dlg.scrollIntoView({block:'nearest'})}
function remove(id){const at=items.findIndex(x=>x.id===id);if(at<0)return;const[i]=items.splice(at,1);save();render();const u=$('#undo');u.hidden=false;u.textContent='Undo delete: '+i.t;u.setAttribute('aria-label','Undo delete of '+i.t);clearTimeout(u.t);u.t=setTimeout(()=>u.hidden=true,6000);u.onclick=()=>{items.splice(at,0,i);save();render();u.hidden=true}}

const change=(i,o)=>{Object.assign(i,o);save();render()};
const toggle=i=>change(i,{st:i.st?0:1});
function drag(node,id){node.draggable=true;node.ondragstart=e=>e.dataTransfer.setData('text/jarvis',id)}
function drop(node,f){node.ondragover=e=>{e.preventDefault();node.classList.add('over')};node.ondragleave=()=>node.classList.remove('over');node.ondrop=e=>{e.preventDefault();node.classList.remove('over');const i=items.find(x=>x.id===e.dataTransfer.getData('text/jarvis'));if(i)f(i)}}
function card2(i,mode){const c=el('div',null,'it '+PR[i.p||0]+(closed(i)?' done':''));c.dataset.m=i.t.trim().split(/\s+/).slice(0,2).map(w=>Array.from(w)[0]||'').join('').toUpperCase()||'•';
 if(i.k==='planner')c.append(check(!!i.st,'Mark '+i.t+(i.st?' not done':' done'),()=>toggle(i)));
 const o=btn('',()=>edit(i.id));o.className='open';o.append(el('b',i.t));const m=el('span',null,'meta');
 if(tab==='planner'&&i.k!=='planner')m.append(el('span',TABS[i.k],'chip'));
 if(i.d&&mode!=='cal')m.append(el('span',fmt(i.d)+(closed(i)?'':' · '+when(i.d)),'chip'+(!closed(i)&&days(i.d)<0?' late':'')));
 if(i.tm)m.append(el('span',clock(i.tm),'chip'));if(i.p)m.append(el('span',PRN[i.p],'chip '+PR[i.p]));
 if(i.sub?.length)m.append(el('span','☑ '+i.sub.filter(s=>s.done).length+'/'+i.sub.length,'chip'));
 if(i.rep)m.append(el('span','↻ '+REP[i.rep],'chip'));if(i.note)m.append(el('span','Note','chip'));if(i.url)m.append(el('span','Link','chip'));
 o.append(m);c.append(o);
 if(mode==='list'&&i.k!=='planner'){const s=el('select');ST[i.k].forEach((v,n)=>s.add(new Option(v,n)));s.value=i.st;s.setAttribute('aria-label','Status of '+i.t);s.onchange=()=>change(i,{st:+s.value});c.append(s)}
 if(mode==='board'){const mv=el('span',null,'mv');[['←',-1],['→',1]].forEach(([s,n])=>{const to=i.st+n;if(ST[i.k][to]){const b=btn(s,()=>change(i,{st:to}));b.setAttribute('aria-label',`Move ${i.t} to ${ST[i.k][to]}`);mv.append(b)}});c.append(mv)}
 if(mode==='board'||mode==='cal')drag(c,i.id);return c}

const scope=()=>items.filter(i=>tab==='planner'?(i.k==='planner'||i.d)&&(!only||i.k==='planner'):i.k===tab);
const match2=i=>!q||(i.t+' '+(i.note||'')).toLowerCase().includes(q.toLowerCase());
const FILTERS={late:i=>!closed(i)&&i.d&&days(i.d)<0,today:i=>!closed(i)&&i.d===iso(),week:i=>!closed(i)&&i.d&&days(i.d)>=0&&days(i.d)<=7,done:i=>closed(i)};
const empty=t=>el('div',t,'empty');
const sec=(title,n,...act)=>{const s=el('div',null,'sec'),h=el('h2',title);h.append(el('i',n));s.append(h,...act);return s};

function listView(out){const all=scope().filter(match2).sort(order);
 const put=(title,a,...act)=>{if(a.length)out.append(sec(title,a.length,...act),...a.map(i=>card2(i,'list')))};
 if(filter){const a=all.filter(FILTERS[filter]);a.length?put({late:'Overdue',today:'Today',week:'Next 7 days',done:'Done'}[filter],a):out.append(empty('Nothing in this view.'));return}
 const open=all.filter(i=>!closed(i)),late=open.filter(i=>i.d&&days(i.d)<0);
 put('Overdue',late,btn('Move all to today',()=>{late.forEach(i=>i.d=iso());save();render()}));
 put('Today',open.filter(i=>i.d===iso()));put('Tomorrow',open.filter(i=>i.d&&days(i.d)===1));
 put('Next 7 days',open.filter(i=>i.d&&days(i.d)>1&&days(i.d)<=7));put('Later',open.filter(i=>i.d&&days(i.d)>7));put('No date',open.filter(i=>!i.d));
 const done=all.filter(closed);if(done.length){out.append(sec('Done',done.length,btn(showDone?'Hide':'Show',()=>{showDone=!showDone;render()})));if(showDone)out.append(...done.map(i=>card2(i,'list')))}
 if(!all.length)out.append(empty(q?'No entry matches your search.':'Nothing here yet. Type above to add your first one.'))}

function boardView(out){const all=scope().filter(match2).filter(filter?FILTERS[filter]:()=>true).sort(order),k=el('div',null,'kan');
 ST[tab].forEach((name,n)=>{const a=all.filter(i=>i.st===n),lane=el('section',null,'lane'),h=el('h3',name);h.append(el('span',a.length));lane.append(h,...a.map(i=>card2(i,'board')));drop(lane,i=>{if(i.k===tab)change(i,{st:n})});k.append(lane)});out.append(k)}

const calNav=(label,move,reset)=>{const n=el('div',null,'cal-nav'),a=btn('←',()=>move(-1)),b=btn('→',()=>move(1));a.setAttribute('aria-label','Previous');b.setAttribute('aria-label','Next');n.append(el('b',label),a,btn('Today',reset),b);return n};
function addOn(d){const i=item('planner','New task',d);items.push(i);save();render();edit(i.id)}
function weekView(out){const now=iso(),mon=plus(now,-((new Date().getDay()+6)%7)+offset*7),all=scope().filter(match2),w=el('div',null,'wk');
 out.append(calNav(fmt(mon)+' – '+fmt(plus(mon,6)),n=>{offset+=n;render()},()=>{offset=0;render()}));
 for(let n=0;n<7;n++){const d=plus(mon,n),c=el('section',null,'day'+(d===now?' now':''));c.append(el('h3',fmt(d,{weekday:'short',day:'numeric'})),...all.filter(i=>i.d===d).sort(order).map(i=>card2(i,'cal')),btn('+ Add',()=>addOn(d)));drop(c,i=>change(i,{d}));w.append(c)}
 out.append(w);const loose=all.filter(i=>!i.d&&!closed(i));if(loose.length)out.append(sec('Not scheduled',loose.length),...loose.map(i=>card2(i,'list')))}
function monthView(out){const base=plusM(iso().slice(0,8)+'01',mo),month=base.slice(0,7),start=plus(base,-((dt(base).getDay()+6)%7)),all=scope().filter(match2),g=el('div',null,'mon');
 out.append(calNav(fmt(base,{month:'long',year:'numeric'}),n=>{mo+=n;picked=plusM(iso().slice(0,8)+'01',mo);render()},()=>{mo=0;picked=iso();render()}));
 g.append(...['Mon','Tue','Wed','Thu','Fri','Sat','Sun'].map(d=>el('small',d)));
 for(let n=0;n<42;n++){const d=plus(start,n),a=all.filter(i=>i.d===d).sort(order),c=btn('',()=>{picked=d;render()});c.className='cell'+(d.slice(0,7)!==month?' out':'')+(d===iso()?' now':'');c.setAttribute('aria-pressed',d===picked);c.setAttribute('aria-label',fmt(d)+', '+a.length+' entries');c.append(el('b',+d.slice(8)),...a.slice(0,3).map(i=>el('em',i.t)));if(a.length>3)c.append(el('small','+'+(a.length-3)));drop(c,i=>change(i,{d}));g.append(c)}
 const a=all.filter(i=>i.d===picked).sort(order);out.append(g,sec(fmt(picked,{weekday:'long',day:'numeric',month:'long'}),a.length,btn('+ Add',()=>addOn(picked))),...(a.length?a.map(i=>card2(i,'list')):[empty('Nothing on this day.')]))}

function build(bd){const tools=bd.querySelector('.tools'),backup=bd.querySelector(':scope>textarea'),v=view(),all=scope(),open=all.filter(i=>!closed(i));
 const head=el('div',null,'pl-head'),title=el('div'),next=open.filter(i=>i.d&&days(i.d)>=0).sort(order)[0];
 title.append(el('h2',TABS[tab]),el('p',`${open.length} open`+(next?` · next: ${next.t}, ${when(next.d)}`:'')));
 const seg=el('div',null,'seg');(tab==='planner'?['list','week','month']:['board','list']).forEach(x=>{const b=btn(x[0].toUpperCase()+x.slice(1),()=>setView(x));b.setAttribute('aria-pressed',x===v);seg.append(b)});head.append(title,seg);
 const stats=el('div',null,'stats');[['late','Overdue'],['today','Today'],['week','Next 7 days'],['done','Done']].forEach(([k,n])=>{const c=all.filter(FILTERS[k]).length,b=btn('',()=>{filter=filter===k?'':k;if(tab==='planner')views[tab]='list';render()});const dial=el('b',c);dial.style.setProperty('--v',all.length?c/all.length*100:0);b.append(dial,el('span',n));if(k==='late'&&c)b.className='bad';b.setAttribute('aria-pressed',filter===k);stats.append(b)});
 const f=el('form',null,'quick'),n=el('input'),go_=el('button','Add'),hint=el('div',null,'hint');n.type='text';n.id='quick';n.autocomplete='off';go_.type='submit';n.setAttribute('aria-label','Quick add');
 n.placeholder={planner:'Add a task: revise DSA tomorrow 7pm !high',agent:'Add an agent idea',project:'Add a project: portfolio site by 10 jan',hack:'Add a hackathon and its deadline',intern:'Add a company: Zoho SDE intern friday'}[tab];
 const tip='Understands dates, times, !high / !med / !low, and "every week".';
 const preview=()=>{const o=smart(n.value),c=n.value.trim()?chips(o):[];hint.replaceChildren(...(c.length?c:[el('span',tip)]))};n.oninput=preview;preview();
 f.append(n,go_);f.onsubmit=e=>{e.preventDefault();const o=smart(n.value);if(!o.t)return;const i=item(tab,o.t,o.d);Object.assign(i,{tm:o.tm,p:o.p,rep:o.rep});items.push(i);filter='';q='';save();log('added '+o.t);render();$('#quick').focus()};
 const bar=el('div',null,'bar'),s=el('input'),out=el('div');s.type='search';s.value=q;s.placeholder='Search '+TABS[tab].toLowerCase();s.setAttribute('aria-label','Search');
 const draw=()=>{out.replaceChildren();({list:listView,board:boardView,week:weekView,month:monthView})[view()](out)};
 s.oninput=()=>{q=s.value;draw()};bar.append(s);
 if(tab==='planner'){const b=btn('Tasks only',()=>{only=!only;render()});b.setAttribute('aria-pressed',only);bar.append(b)}
 bd.replaceChildren(head,stats,f,hint,bar,out,...[tools,backup].filter(Boolean));draw()}

/* home: today's focus list, clickable deadlines */
const panel=el('section',null,'p today');$('.col.l').prepend(panel);
function home(){const a=items.filter(i=>(!closed(i)&&i.d&&days(i.d)<=0)||(i.k==='planner'&&i.d===iso())||(i.k==='planner'&&!i.d&&!closed(i))).sort(order).slice(0,6);
 panel.replaceChildren(el('h2','Focus for today'),...(a.length?a.map(i=>{const r=el('div',null,'t'),o=el('span',i.t,closed(i)?'off':'');r.append(i.k==='planner'?check(!!i.st,'Toggle '+i.t,()=>toggle(i)):el('small',TABS[i.k]),o);o.onclick=()=>edit(i.id);o.style.cursor='pointer';return r}):[el('p','All clear. Add a task from the Planner.')]));
 const u=upcoming().slice(0,5);$('#due').querySelectorAll('p').forEach((p,n)=>{if(!u[n])return;p.tabIndex=0;p.onclick=()=>edit(u[n].id);p.onkeydown=e=>{if(e.key==='Enter')edit(u[n].id)}})}

const baseRender=render;render=function(){const bd=$('#board'),sc=bd.scrollTop,kx=bd.querySelector('.kan')?.scrollLeft||0,same=tab===lastTab;
 if(!same){q='';filter='';offset=0;mo=0;picked=iso();showDone=false;lastTab=tab}
 baseRender();const plan=PLAN.includes(tab);bd.classList.toggle('pl',plan);bd.classList.toggle('rv',tab==='review');bd.classList.toggle('full',plan&&['board','week'].includes(view()));home();
 if(!plan)return;build(bd);bd.scrollTop=same?sc:0;const k=bd.querySelector('.kan');if(k&&same)k.scrollLeft=kx};
addEventListener('keydown',e=>{if(e.key==='n'&&!e.ctrlKey&&!e.metaKey&&!e.altKey&&!dlg.open&&!/INPUT|SELECT|TEXTAREA/.test(e.target.tagName)){e.preventDefault();if(!PLAN.includes(tab))go('planner');$('#quick').focus()}});
render();
})();


(()=>{
/* ---------- stopwatch: 25 min work, 5 min break ---------- */
const SK='jarvis-stopwatch-v1',WORK=25*6e4,REST=5*6e4,fresh=()=>({on:false,phase:'work',acc:0,since:0,total:0});
const okSw=x=>!!x&&typeof x.on==='boolean'&&['work','break'].includes(x.phase)&&[x.acc,x.since,x.total].every(n=>Number.isFinite(n)&&n>=0);
let S=fresh();
/* The stopwatch is part of the dashboard document on the server, so it survives a refresh, a restart
   and a second window. A stopwatch left in this browser by the standalone page is moved over once. */
const keep=()=>{D.sw=S;save()};
const load=()=>{if(okSw(D.sw)){S=D.sw;return}if(!ready)return;try{const x=JSON.parse(localStorage.getItem(SK));localStorage.removeItem(SK);if(okSw(x)){S=x;keep()}}catch{}};
const span=()=>S.acc+(S.on?Date.now()-S.since:0);
const hms=ms=>{const s=Math.floor(ms/1000),p=n=>String(n).padStart(2,'0');return(s>=3600?Math.floor(s/3600)+':':'')+p(Math.floor(s/60)%60)+':'+p(s%60)};
const HK='jarvis-stopwatch-hidden';
const show=(on,jump)=>{box.hidden=!on;try{localStorage.setItem(HK,on?'':'1')}catch{}if(on&&jump){if(tab!=='hq')go('hq');box.scrollIntoView({block:'nearest'})}};
const btnSw=btn('⏱ Stopwatch',()=>show(box.hidden||tab!=='hq',true));btnSw.id='swbtn';$('.app header').append(btnSw);
const box=el('section',null,'p'),time=el('div'),info=el('small'),row=el('div',null,'swrow'),start=btn('Start',()=>S.on?pause():begin()),skip=btn('Skip break',()=>{next('work');paint()});
time.id='swtime';box.id='swbox';try{box.hidden=!!localStorage.getItem(HK)}catch{}row.append(start,skip,btn('Reset',()=>{S=fresh();keep();paint()}));const x=btn('✕',()=>show(false));x.id='swx';x.setAttribute('aria-label','Close stopwatch');box.append(el('h2','Stopwatch'),x,time,info,row);$('.col.r').append(box);
const alertBox=el('section'),head=el('h2'),text=el('p'),okRow=el('div',null,'swrow');alertBox.id='brk';alertBox.hidden=true;alertBox.setAttribute('role','status');okRow.append(btn('Dismiss',()=>alertBox.hidden=true));alertBox.append(head,text,okRow);$('#inline-actions').append(alertBox);
let audio;
function beep(){try{audio.resume();[0,.3,.6].forEach(t=>{const o=audio.createOscillator(),g=audio.createGain();o.frequency.value=880;g.gain.value=.15;o.connect(g);g.connect(audio.destination);o.start(audio.currentTime+t);o.stop(audio.currentTime+t+.18)})}catch{}}
function tell(h,m){head.textContent=h;text.textContent=m;alertBox.hidden=false;beep();navigator.vibrate?.([200,100,200]);log(h.toLowerCase())}
function next(phase){S.phase=phase;S.acc=0;S.since=Date.now();keep()}
function begin(){try{audio=audio||new AudioContext()}catch{}S.on=true;S.since=Date.now();keep();paint()}
function pause(){S.acc=span();S.on=false;keep();paint()}
function paint(){load();if(S.on&&S.phase==='work'&&span()>=WORK){S.total+=WORK;D.focus[iso()]=Math.min(720,(+D.focus[iso()]||0)+25);next('break');tell('Take a break','25 minutes done. Rest for 5 minutes.')}
 else if(S.on&&S.phase==='break'&&span()>=REST){next('work');tell('Break over','Your next 25 minutes have started.')}
 const work=S.total+(S.phase==='work'?span():0),brk=S.phase==='break',left=hms(Math.max(0,(brk?REST:WORK)-span())+999);
 time.textContent=brk?left:hms(work);info.textContent=brk?'Break time left':'Total work · break in '+left;
 start.textContent=S.on?'Pause':span()||S.total?'Resume':'Start';skip.hidden=!brk;
 btnSw.textContent=S.on?(brk?'☕ '+left:'⏱ '+hms(work)):span()||S.total?'⏸ '+hms(work):'⏱ Stopwatch'}
setInterval(paint,500);paint();
document.querySelectorAll('.chips button').forEach(b=>{if(b.textContent==='Stopwatch')b.onclick=()=>{show(true,true);if(!S.on)begin()}});

/* ---------- command box: ask, confirm, then save ---------- */
const chat=el('div');chat.id='chat';chat.hidden=true;chat.setAttribute('aria-live','polite');$('#inline-actions').append(chat);
let queue=[],cur=null,waiting=null;
const TYPES={Task:'planner',Project:'project',Agent:'agent',Hackathon:'hack',Internship:'intern'};
const WORD={task:'planner',project:'project',agent:'agent',hackathon:'hack',hack:'hack',internship:'intern',intern:'intern'};
const nice=d=>new Date(d+'T12:00').toLocaleDateString('en-IN',{weekday:'short',day:'numeric',month:'short',year:'numeric'});
function ask2(msg,opts,handle){waiting={handle,opts};const r=el('div',null,'opts');[...opts,'Cancel'].forEach(o=>r.append(btn(o,()=>reply(o))));
 chat.replaceChildren(el('p',(queue.length?`(${queue.length} more after this)\n`:'')+msg),r);chat.hidden=false;$('#ans').hidden=true}
function close(msg){cur=null;waiting=null;chat.hidden=true;if(msg)say(msg);if(queue.length)start2(queue.shift())}
function reply(text){const a=text.trim();if(!a||!waiting)return;if(/^(cancel|never ?mind|stop)$/i.test(a))return close('Cancelled. Nothing saved.');
 const w=waiting,o=w.opts.find(o=>o.toLowerCase()===a.toLowerCase());w.handle(o||a)}
const commit=msg=>{save();dsave();render();log(msg);close(msg)};
const confirm2=(msg,fn)=>ask2(msg,['Yes','No'],a=>/^(yes|y)$/i.test(a)?fn():/^(no|n)$/i.test(a)?close('Nothing saved.'):confirm2('Please answer yes or no.\n'+msg,fn));

/* reads one date or time answer; returns null if unclear */
const readDate=a=>{const o=window.jsmart(a);return o.d&&!o.t&&!/next\s+(mon|tue|wed|thu|fri|sat|sun)/i.test(a)?o.d:null};
const readTime=a=>{const o=window.jsmart(a);return o.tm&&!o.t?o.tm:null};

function step(){const c=cur;
 if(!c.t)return ask2('What should I call it?',[],a=>{c.t=a;step()});
 if(!c.k)return ask2(`“${c.t}”: what is this?`,Object.keys(TYPES),a=>{if(TYPES[a])c.k=TYPES[a];step()});
 if(c.hour){const[h,m]=c.hour;return ask2(`You said ${h}${m?':'+m:''}. Morning or evening?`,['AM','PM'],a=>{if(/^(am|pm)$/i.test(a)){c.tm=readTime(h+(m?':'+m:'')+a.toLowerCase());c.hour=null}step()})}
 if(c.d===undefined)return ask2((c.why?c.why+'\n':'')+`Which date for “${c.t}”? (e.g. 28 dec)`,['Today','Tomorrow','No date'],a=>{if(a==='No date'){c.d='';c.tm=''}else{const d=readDate(a);if(d){c.d=d;c.why=''}else c.why='I could not read that as one exact date.'}step()});
 if(c.tm===undefined)return ask2(`What time? (e.g. 7:30pm)`,['No time'],a=>{if(a==='No time')c.tm='';else{const t=readTime(a);if(t)c.tm=t}step()});
 const dup=items.some(i=>i.k===c.k&&!closed(i)&&i.t.toLowerCase()===c.t.toLowerCase());
 const sum=[`Type: ${TABS[c.k]}`,`Title: ${c.t}`,`Date: ${c.d?nice(c.d):'none'}`,`Time: ${c.tm||'none'}`,`Status: ${ST[c.k][c.st]}`,`Priority: ${['none','low','medium','high'][c.p]}`,`Repeat: ${{'':'never',d:'daily',w:'weekly',m:'monthly'}[c.rep]}`].join('\n');
 ask2((dup?'An open entry with this name already exists.\n':'')+'Save this?\n\n'+sum,['Save','Change'],a=>{
  if(/^(save|yes|y)$/i.test(a)){const i=item(c.k,c.t,c.d,c.st);Object.assign(i,{tm:c.tm,p:c.p,rep:c.rep});items.push(i);commit('Saved: '+c.t)}
  else if(/^(change|no|n)$/i.test(a))change();else step()})}
function change(){const c=cur;ask2('What should I change?',['Title','Type','Date','Time','Priority','Status'],a=>{
 if(a==='Title')c.t='';else if(a==='Type'){c.k='';c.st=0}else if(a==='Date')c.d=undefined;else if(a==='Time')c.tm=undefined;
 else if(a==='Priority')return ask2('Which priority?',['None','Low','Medium','High'],v=>{const n=['None','Low','Medium','High'].indexOf(v);if(n>=0)c.p=n;step()});
 else if(a==='Status')return ask2('Which status?',ST[c.k],v=>{const n=ST[c.k].indexOf(v);if(n>=0)c.st=n;step()});
 else return change();step()})}

function draft(text,extra){let t=text.trim().replace(/^(please\s+)?(add|create|remind me to|remember to|i need to|i have to|i want to|need to|have to)\s+/i,''),k='',m;
 if(m=t.match(/^(?:an?\s+)?(?:new\s+)?(task|project|agent|hackathon|hack|internship|intern)\b\s*:?\s*(.*)$/i)){k=WORD[m[1].toLowerCase()];t=m[2]}
 k=k||(/intern(ship)?\b/i.test(t)?'intern':/hackathon/i.test(t)?'hack':/\b(project idea|app idea|new project)\b/i.test(t)?'project':'planner');  /* shown in the summary, changeable there: no type question */
 let why='';const vague=t.match(/\bnext\s+(?:mon|tue|wed|thu|fri|sat|sun)\w*|\b(?:this\s+|next\s+)?(?:weekend|month)\b|\b\d{1,2}[\/.-]\d{1,2}(?:[\/.-]\d{2,4})?\b(?![-\d])/i);
 if(vague&&!/every\s+month/i.test(t)){why=`“${vague[0]}” could mean more than one date.`;t=t.replace(vague[0],' ')}
 const o=window.jsmart(t);let title=o.t,hour=null;
 if(!o.tm&&(m=title.match(/\bat\s+(1[0-2]|[1-9])(?::([0-5]\d))?(?=\s|$)/i))){hour=[m[1],m[2]];title=title.replace(m[0],'')}
 if(!o.tm&&!hour)title=title.trim();
 cur={k,t:title.replace(/\s+(on|by|due|at|before)$/i,'').replace(/\s{2,}/g,' ').trim(),d:why?undefined:(o.d||undefined),tm:o.tm||undefined,hour,why,p:o.p,rep:o.rep,st:0,...extra};
 if(cur.d===''&&cur.tm===undefined)cur.tm='';step()}

function tracker(t){let m;const day=iso(),low=t.toLowerCase().replace(/^i\s+/,'');
 const num=(map,name,question,max,add)=>{const go2=v=>{const n=+v;if(v===''||!Number.isFinite(n)||n<0||n>max)return ask2(question,[],a=>go2((a.match(/\d+(\.\d+)?/)||[''])[0]));
   if(add===null)return ask2(`${name}: should I add ${n} to today’s ${+map[day]||0}, or set today to ${n}?`,['Add','Set'],a=>{if(a==='Add'||a==='Set'){map[day]=Math.min(max,a==='Add'?(+map[day]||0)+n:n);commit(`${name} today: ${map[day]}`)}else go2(v)});
   confirm2(`Set today’s ${name.toLowerCase()} to ${n}?`,()=>{map[day]=n;commit(`${name} today: ${n}`)})};cur={};go2(question&&((low.match(/\d+(\.\d+)?/)||[''])[0]))};
 if(/^(drank|water)\b/.test(low)){num(D.water,'Water (glasses)','How many glasses?',20,null);return true}
 if(/^(slept|sleep)\b(\s+(for\s+)?\d|\s+(well|badly)|$)|^slept\b/.test(low)){num(D.sleep,'Sleep (hours)','How many hours did you sleep?',16,false);return true}
 if(/^(focused|studied|coded)\b.*\d\s*(h|hrs?|hours?|m|mins?|minutes?)\b/.test(low)){m=low.match(/(\d+(?:\.\d+)?)\s*(h|m)/);const mins=Math.round(+m[1]*(m[2]==='h'?60:1));cur={};confirm2(`Add ${mins} focus minutes to today?`,()=>{D.focus[day]=Math.min(720,(+D.focus[day]||0)+mins);commit('Focus minutes: '+D.focus[day])});return true}
 if(/^read\s+\d+(\s*pages?)?$|^read\s+(some\s+)?pages?$/.test(low)){num(D.pages,'Pages','How many pages?',999,null);return true}
 if(m=low.match(/^(?:my\s+)?(mood|energy)\b/)){const k=m[1];num(D[k],k==='mood'?'Mood':'Energy',`${k==='mood'?'Mood':'Energy'} from 1 to 5?`,5,false);return true}
 if(m=t.match(/^(note|journal)\s*:\s*(.+)/i)){cur={};const v=m[2];confirm2(`Save as today’s journal line?${D.line[day]?'\nThis replaces: '+D.line[day]:''}\n\n${v}`,()=>{D.line[day]=v;commit('Journal saved')});return true}
 if(m=t.match(/^(?:2027\s+)?goal\s*:\s*(.+)/i)){cur={};const v=m[1];confirm2(`Set your 2027 goal to:\n${v}`,()=>{D.goal=v;commit('Goal saved')});return true}
 return false}

function finish(text){const m=text.match(/^(?:i\s+)?(?:have\s+|just\s+)?(done|finished|completed|did|submitted|applied\s+(?:to|for))\s+(.+)/i);if(!m)return false;
 const verb=m[1].toLowerCase(),name=m[2].trim(),words=s=>s.toLowerCase().split(/[^a-z0-9]+/).filter(w=>w.length>1),q=words(name);
 const hit=s=>q.length&&q.filter(w=>words(s).some(x=>x.startsWith(w))).length/q.length>=.5;
 const found=[...items.filter(i=>!closed(i)&&hit(i.t)).map(i=>({label:i.t+' ('+TABS[i.k]+')',i})),...D.habits.filter(h=>!h.days[iso()]&&hit(h.n)).map(h=>({label:h.n+' (Habit)',h}))].slice(0,6);
 const use=f=>{cur={};if(f.h)return confirm2(`Tick the habit “${f.h.n}” for today?`,()=>{f.h.days[iso()]=1;commit('Ticked: '+f.h.n)});
  const i=f.i,set=n=>confirm2(`Change “${i.t}” from ${ST[i.k][i.st]} to ${ST[i.k][n]}?`,()=>{i.st=n;commit(i.t+': '+ST[i.k][n])});
  if(i.k==='planner')return set(1);if(i.k==='hack'&&verb==='submitted')return set(3);if(i.k==='intern'&&verb.startsWith('applied'))return set(1);
  const pick=()=>ask2(`What status should “${i.t}” have now?`,ST[i.k],v=>{const n=ST[i.k].indexOf(v);n<0?pick():set(n)});pick()};
 cur={};
 if(!found.length)ask2(`I found no open entry matching “${name}”. Add it as a new entry?`,['Yes','No'],a=>/^(yes|y)$/i.test(a)?draft(name,verb.startsWith('applied')?{k:'intern',st:1}:verb==='submitted'?{k:'hack',st:3}:{}):close('Nothing saved.'));
 else{const all=()=>ask2(found.length>1?'Which one do you mean?':'Did you mean this?',[...found.map(f=>f.label),'None of these'],a=>{const f=found.find(f=>f.label===a);f?use(f):a==='None of these'?close('Nothing saved. Try the exact name.'):all()});all()}
 return true}

function start2(text){cur={};if(finish(text)||tracker(text))return;draft(text)}
organise=function(text){const parts=text.split(/\n|;|\s+and then\s+/i).map(s=>s.replace(/[.\s]+$/,'').trim()).filter(Boolean);if(!parts.length)return;if(waiting){queue.push(...parts);return}queue=parts.slice(1);start2(parts[0])};

const before=run;let lastQ='',lastAt=0;run=function(raw){const t=raw.trim().replace(/^(?:(?:hey|ok|okay)\s+)?jarvis\b[\s,.!?:-]+(?=\w)/i,''),q=t.toLowerCase();if(!q)return;
 if(/^(?:continuity|proactive) (?:on|off|clear|status)[.!?]?$/.test(q)){log('> '+t);return converse(t)}
 if(q===lastQ&&Date.now()-lastAt<600)return;lastQ=q;lastAt=Date.now();  /* a double Enter or double click is one request */
 const sw=q.match(/^(?:(start|pause|stop|reset|resume)\s+)?stopwatch(?:\s+(start|pause|stop|reset|resume))?$/);
 if(sw){const a=sw[1]||sw[2];show(true,true);if(a==='pause'||a==='stop')pause();else if(a==='reset'){S=fresh();keep();paint()}else if(!S.on)begin();return}
 const query=/^(what|show|list|find|fetch|get|search|when|which|how|do i|any)\b/.test(q)||/\?$/.test(q)||/^(?:please\s+)?(?:search (?:the )?web for|search online for|ask nvidia)(?:\s|:|$)/i.test(q);
 if(waiting&&!query){
  log('> '+t);
  const choice=q.replace(/[.!]+$/,'');
  if(/^ye+s+$|^yep$|^yeah$/.test(choice)&&waiting.opts.some(x=>x==='Yes'||x==='Save'))return reply('yes');
  if(/^(?:no+|nah|no+ not that)$/.test(choice)&&waiting.opts.some(x=>x==='Yes'||x==='Save'))return reply('no');
  if(cur&&cur.tm===undefined&&waiting.opts.includes('No time')&&/^(?:[1-9]|1[0-2])$/.test(choice)){cur.hour=[choice,undefined];return step()}
  if(cur&&waiting.opts.includes('Save')){
   const fix=choice.match(/^(?:actually[, ]+)?(?:make it|change (?:it|the time) to|at) (\d{1,2})(?::([0-5]\d))?\s*(am|pm)?(?: instead)?$/);
   if(fix&&+fix[1]>=1&&+fix[1]<=12){
    if(!fix[3]){cur.hour=[fix[1],fix[2]];return step()}
    cur.tm=String(+fix[1]%12+(fix[3]==='pm'?12:0)).padStart(2,'0')+':'+(fix[2]||'00');return step()
   }
  }
  return reply(t)
 }
 // Read the saved planner before workflow dispatch or generic keyword searches.
 const plain=q.replace(/’/g,"'").replace(/[.!?]+$/,'').replace(/^(?:hey |hi )?(?:jarvis[, ]+)?(?:please )?/,'').replace(/^(?:can|could|would) you /,'');
 if(/^(?:what|how|why) (?:is|are|does|do) (?:a |an )?(?:deadline|deadlines|pending|overdue|project|projects|task|tasks|internship|internships|hackathon|hackathons)(?: mean| work| in .+)?$/.test(plain)){
  log('> '+t);return converse(t)
 }
 if(/^(?:plan (?:my day|today)|what (?:should|do|can) i (?:do|work on|focus on)(?: now| next| first| today)?|what(?:'s| is) next|which project has (?:the )?(?:nearest|next|closest) deadline|what(?:'s| is) (?:my |the )?(?:next|nearest|closest) deadline)$/.test(plain)||
    /^(?:(?:what|how) (?:abt|about) |and |only )?(?:today|tomorrow|tmrw|this week|overdue)$/.test(plain)&&plain!=='today'||
    /^(?:(?:show|list|tell|get)(?: me)? |what(?:'s|s| is| are)? |do i have |is there |are there )?(?:(?:all|my|the|any|anything|everything|still) )*(?:pending|unfinished|overdue|due|deadlines?|(?:tasks?|projects?|hackathons?|internships?) (?:pending|left|due))(?:(?: (?:tasks?|projects?|hackathons?|internships?|today|tomorrow|tmrw|this week)))*(?: (?:for|in|on) .+)?$/.test(plain)){
  log('> '+t);return converse(t)
 }
 if(!query&&!/^(?:ask nvidia|search |\/|remember that )/.test(q)&&/\b(?:tmrw|tmr|tomorow|tomorrrow)\b/.test(q)&&/^(?:tmrw|tmr|tomorow|tomorrrow|remind me|i have to|i need to|task|add|submit|finish|complete)\b/.test(q)){
  const normalized=t.replace(/\b(?:tmrw|tmr|tomorow|tomorrrow)\b/gi,'tomorrow').replace(/^tomorrow\s+(?:i have to|i need to)\s+(.+)$/i,'$1 tomorrow');
  return before(normalized)
 }
 if(/^(help|focus( mode)?)$/.test(q)){say('That command has been removed.');return}
 return before(t)};
addEventListener('keydown',e=>{if(e.key==='Escape'){lastQ='';if(waiting){queue=[];close('Cancelled. Nothing saved.')}}});
})();
/* Reference composer: retain the original submit handler, shared speaker and microphone. */
(()=>{
 const f=$('#f'),t=$('#in'),send=f.querySelector('button[type=submit]'),original=$('.chips'),
       mic=original.querySelector('.mic'),toggle=Array.from(original.querySelectorAll('button')).find(b=>b.getAttribute('aria-pressed')!==null);
 const row=el('div',null,'crow'),coreIcon=el('span',null,'core7'),tags=el('div',null,'tags'),bar=el('div',null,'cbar'),menu=el('div'),quick=el('div',null,'quickrow'),beam=el('span',null,'beam');
 coreIcon.append(el('i'));coreIcon.setAttribute('aria-hidden','true');tags.setAttribute('aria-live','polite');row.append(coreIcon,t);
 send.id='send';send.setAttribute('aria-label','Send');menu.id='plus';menu.hidden=true;
 const plus=btn('+',()=>{menu.hidden=!menu.hidden;plus.setAttribute('aria-expanded',String(!menu.hidden))});plus.id='quick-actions';plus.setAttribute('aria-label','Quick actions');plus.setAttribute('aria-expanded','false');plus.setAttribute('aria-controls','plus');
 const shut=()=>{menu.hidden=true;plus.setAttribute('aria-expanded','false')};
 const fill=value=>{t.value=value;grow();preview();t.focus()};
 const commands=[['Brief me','brief me'],['Due this week','what is due this week?'],['Focus 25','timer 25']];
 commands.forEach(([label,cmd])=>quick.append(btn(label,()=>{shut();run(cmd)})));
 [...commands.map(([label,cmd])=>[label,()=>run(cmd)]),['Today',()=>run('today')],['New task',()=>fill('task ')],['New project',()=>fill('project ')],['New hackathon',()=>fill('hackathon ')],['New internship',()=>fill('internship ')],['Start stopwatch',()=>run('start stopwatch')]].forEach(([label,fn])=>menu.append(btn(label,()=>{shut();fn()})));
 bar.append(plus,quick);if(toggle){toggle.id='voice-toggle';bar.append(toggle)}if(mic){mic.id='mic';bar.append(mic)}bar.append(send);f.replaceChildren(row,tags,bar,menu,beam);
 const eq=el('div',null,'eq');eq.setAttribute('aria-hidden','true');for(let i=0;i<20;i++)eq.append(el('i'));quick.after(eq);
 function grow(){t.style.height='28px';const h=t.scrollHeight;t.style.height=Math.min(180,Math.max(28,h))+'px';t.style.overflowY=h>180?'auto':'hidden';send.classList.toggle('idle',!t.value.trim())}
 function preview(){const v=t.value.trim();tags.replaceChildren();if(!v||/\?$|^(what|show|list|find|how|when|which)\b/i.test(v))return;const kind=v.match(/^\s*(task|project|agent|hackathon|hack|internship|intern)\b/i);if(!kind)return;
 const o=window.jsmart(v);tags.append(el('span',kind[1].toLowerCase()));if(o.d)tags.append(el('span',o.d));if(o.tm)tags.append(el('span',o.tm));if(o.p)tags.append(el('span',['','low','medium','high'][o.p],o.p===3?'hot':''))}
 const sent=[];let at=0;
 f.addEventListener('submit',()=>{const v=t.value.trim();if(v){sent.push(v);if(sent.length>50)sent.shift();at=sent.length;beam.classList.remove('go');void beam.offsetWidth;beam.classList.add('go')}shut();setTimeout(()=>{grow();preview()})},true);
 t.addEventListener('input',()=>{grow();preview()});
 t.addEventListener('keydown',e=>{
   if(e.key==='Enter'&&!e.shiftKey&&!e.isComposing){e.preventDefault();if(t.value.trim())f.requestSubmit();return}
   if(e.key==='ArrowUp'&&!t.value&&sent.length){e.preventDefault();at=sent.length-1;fill(sent[at])}
   else if(e.key==='ArrowUp'&&at>0&&t.value===sent[at]){e.preventDefault();fill(sent[--at])}
   else if(e.key==='ArrowDown'&&at<sent.length&&t.value===sent[at]){e.preventDefault();fill(sent[++at]||'')}
 });
 addEventListener('click',e=>{if(!menu.contains(e.target)&&e.target!==plus)shut()});
 addEventListener('keydown',e=>{if(e.key==='Escape')shut()});
 const resize=()=>document.body.style.setProperty('--cmdh',$('.cmd').offsetHeight+'px');
 new ResizeObserver(resize).observe($('.cmd'));resize();grow();
 if(mic)new MutationObserver(()=>{f.classList.toggle('hearing',mic.textContent==='Stop');mic.setAttribute('aria-pressed',String(mic.textContent==='Stop'))}).observe(mic,{childList:true});
})();
render();boot();
