# -*- coding: utf-8 -*-
"""Standalone HTML of the wall monitor (no Odoo web client, no login: the link token is the key)."""

WALL_HTML = r"""<!doctype html>
<html lang="en"><head><meta charset="utf-8">
<meta name="viewport" content="width=device-width,initial-scale=1">
<meta name="referrer" content="no-referrer">
<title>__TITLE__</title>
<style>
*{box-sizing:border-box}html,body{margin:0;height:100%;background:#0b0f14;color:#e5e7eb;font-family:system-ui,Segoe UI,Roboto,sans-serif;overflow:hidden}
#bar{position:fixed;top:0;left:0;right:0;height:34px;display:flex;align-items:center;gap:14px;padding:0 12px;background:#111827;z-index:5;font-size:14px}
#bar .t{font-weight:600}#bar .sp{flex:1}
.pill{padding:2px 9px;border-radius:99px;font-size:12px;font-weight:600}
.pill.g{background:#065f46;color:#d1fae5}.pill.r{background:#991b1b;color:#fee2e2}.pill.k{background:#374151}
button{background:#1f2937;color:#e5e7eb;border:1px solid #374151;border-radius:6px;padding:3px 10px;cursor:pointer;font-size:13px}
#grid{position:fixed;top:34px;left:0;right:0;bottom:0;display:grid;gap:5px;padding:5px}
body.kiosk #bar{display:none}body.kiosk #grid{top:0}
.tile{position:relative;background:#000;border:3px solid #14532d;border-radius:6px;overflow:hidden;display:flex;flex-direction:column;min-width:0;min-height:0}
.tile.red{border-color:#ef4444;animation:pulse 1s infinite}
.tile.off{border-color:#374151}.tile.hide{display:none}
@keyframes pulse{50%{box-shadow:0 0 0 4px rgba(239,68,68,.45) inset}}
.head{height:24px;flex:none;display:flex;align-items:center;gap:8px;padding:0 8px;background:rgba(17,24,39,.92);font-size:13px}
.head .n{font-weight:600;white-space:nowrap;overflow:hidden;text-overflow:ellipsis}
.dot{width:10px;height:10px;border-radius:50%;background:#22c55e;flex:none}.tile.red .dot{background:#ef4444}.tile.off .dot{background:#6b7280}
.view{position:relative;flex:1;min-height:0;display:flex;align-items:center;justify-content:center}
.pic{position:relative}.pic img{width:100%;height:100%;display:block;object-fit:fill}
.box{position:absolute;border:2px solid #22c55e;pointer-events:none}.box.red{border-color:#ef4444;border-width:3px}
.box span{position:absolute;left:-2px;top:-17px;font-size:11px;padding:0 4px;background:#16a34a;color:#fff;white-space:nowrap}
.box.red span{background:#dc2626}
.msg{position:absolute;color:#9ca3af;font-size:14px;text-align:center;padding:10px}
.banner{position:absolute;left:0;right:0;bottom:0;background:rgba(220,38,38,.92);color:#fff;font-weight:700;padding:6px 12px;font-size:clamp(14px,2.2vw,28px);display:none}
.tile.red .banner{display:block}
#snd{position:fixed;right:12px;bottom:12px;z-index:9}
.body{flex:1;min-height:0;min-width:0;display:flex}
.head{cursor:pointer}.head .pin{margin-left:auto;color:#64748b;font-size:11px}
.tile.pinned{border-color:#3b82f6}
.side{flex:0 0 34%;min-width:140px;max-width:360px;background:#0f172a;border-left:1px solid #1f2937;padding:6px 8px;overflow:hidden;display:flex;flex-direction:column;gap:5px;font-size:clamp(10px,1.05vw,15px);line-height:1.25}
.side h4{margin:2px 0 0;font-size:.78em;letter-spacing:.07em;text-transform:uppercase;color:#64748b;font-weight:600}
.srow{display:flex;gap:5px;flex-wrap:wrap;align-items:center}
.st{padding:0 8px;border-radius:99px;font-size:.85em;font-weight:600;background:#374151}
.st.running{background:#065f46;color:#d1fae5}.st.stale{background:#92400e;color:#fef3c7}.st.off{background:#374151;color:#d1d5db}.st.bad{background:#991b1b;color:#fee2e2}
.kpis{display:flex;gap:5px}.kpi{flex:1;background:#111827;border-radius:5px;padding:2px 4px;text-align:center;min-width:0}
.kpi b{display:block;font-size:1.8em;line-height:1.05}.kpi small{color:#94a3b8;font-size:.8em}
.kpi.g b{color:#4ade80}.kpi.r b{color:#f87171}.kpi.y b{color:#fbbf24}
.chip{display:inline-block;background:#1e293b;border-radius:99px;padding:0 7px;font-size:.92em;white-space:nowrap}
.chip.who{background:#1e3a8a;color:#dbeafe}
.plate{font-family:ui-monospace,Menlo,Consolas,monospace;background:#fde68a;color:#111;border-radius:3px;padding:0 5px;font-weight:700}
.plate.bad{background:#fca5a5}
.ev{display:flex;gap:6px;align-items:baseline}.ev i{font-style:normal;color:#64748b;font-size:.85em;flex:none;min-width:2.4em}
.ev span{overflow:hidden;text-overflow:ellipsis;white-space:nowrap}.ev.r span{color:#fca5a5;font-weight:600}
.muted{color:#64748b}
.tile.compact .more{display:none}
.tile.red .side{background:#2a0f12}
</style></head><body>
<div id="bar"><span class="t" id="title">__TITLE__</span><span id="cnt" class="pill k"></span><span class="muted" id="hint" style="font-size:12px"></span><span class="sp"></span>
<span id="clock"></span><button id="bsnd" style="display:none">&#128266; Enable sound</button><button id="bfs">Full screen</button><button id="bk">Hide bar</button></div>
<div id="grid"></div>
<script>
(function(){
var TOKEN="__TOKEN__", Q=location.search||"";
var tiles={}, holdUntil={}, lastRed={}, cfg={hold:25,overlay:true,sound:true,fullscreen_on_alert:true,layout:'panel'}, pinned=null, curLayout=null, lastCams=[], lastData=null;
var audio=null, soundOn=false, knownAlert={};
var grid=document.getElementById('grid');
function el(t,c,x){var e=document.createElement(t);if(c)e.className=c;if(x!==undefined)e.textContent=x;return e}
function bestGrid(n,W,H,AR){AR=AR||16/9;if(n<=0)return{c:1,r:1};var best=null;for(var c=1;c<=n;c++){var r=Math.ceil(n/c),cw=(W-5*(c-1))/c,ch=(H-5*(r-1))/r-24;if(cw<=0||ch<=0)continue;var w=Math.min(cw,ch*AR),a=w*(w/AR),e=c*r-n;if(!best||a>best.a*1.01||(a>=best.a*.99&&e<best.e))best={c:c,r:r,a:a,e:e}}return best?{c:best.c,r:best.r}:{c:Math.ceil(Math.sqrt(n)),r:Math.ceil(n/Math.ceil(Math.sqrt(n)))}}
function makeTile(cam){
  var t=el('div','tile'),h=el('div','head'),d=el('span','dot'),n=el('span','n',cam.name),x=el('span','n');x.style.marginLeft='auto';x.style.color='#9ca3af';
  h.appendChild(d);h.appendChild(n);h.appendChild(x);
  var v=el('div','view'),pic=el('div','pic'),img=el('img'),ov=el('div'),msg=el('div','msg'),bn=el('div','banner'),body=el('div','body'),side=null;
  ov.style.cssText='position:absolute;inset:0';pic.appendChild(img);pic.appendChild(ov);v.appendChild(pic);v.appendChild(msg);body.appendChild(v);
  if(cfg.layout==='panel'){side=el('div','side');body.appendChild(side)}
  t.appendChild(h);t.appendChild(body);t.appendChild(bn);
  h.title='Click to enlarge / back to all cameras';
  h.onclick=function(){pinned=(pinned===cam.id)?null:cam.id;if(lastData)render(lastData)};
  var o={el:t,img:img,pic:pic,ov:ov,msg:msg,bn:bn,info:x,side:side,id:cam.id,ar:16/9,src:'',retry:0};
  img.onload=function(){if(img.naturalWidth){o.ar=img.naturalWidth/img.naturalHeight;fit(o);msg.textContent=''}};
  img.onerror=function(){msg.textContent='No picture - retrying';setTimeout(function(){if(o.src){o.retry++;img.src=o.src+(o.src.indexOf('?')>-1?'&':'?')+'_r='+o.retry}},5000)};
  grid.appendChild(t);return o}
function fit(o){o.el.classList.toggle('compact',o.el.clientHeight>0&&o.el.clientHeight<250);var v=o.pic.parentNode,W=v.clientWidth,H=v.clientHeight;if(!W||!H)return;var w=Math.min(W,H*o.ar);o.pic.style.width=w+'px';o.pic.style.height=(w/o.ar)+'px'}
var DET={human:'People',vehicle:'Vehicles',face:'Faces',animal:'Animals',fire:'Fire',smoke:'Smoke',tamper:'Tamper',container:'Containers',meter:'Meters',other:'Other'};
function ago(s){s=+s||0;return s<60?s+'s':s<3600?Math.floor(s/60)+'m':Math.floor(s/3600)+'h'}
function kpi(cls,n,label){var k=el('div','kpi '+cls);k.appendChild(el('b','',String(n)));k.appendChild(el('small','',label));return k}
function fillSide(o,cam){
  var s=o.side;if(!s)return;var a=cam.ai||{},c=a.counts||{};s.innerHTML='';
  var r=el('div','srow'),st=a.state||'off';
  r.appendChild(el('span','st '+st,st==='running'?'AI running':st==='stale'?'AI not reporting':'AI off'));
  r.appendChild(el('span','st '+(cam.health==='offline'?'bad':'off'),cam.health==='offline'?'Camera offline':(cam.health||'')));
  s.appendChild(r);
  var k=el('div','kpis');
  k.appendChild(kpi('g',a.people_now||c.human||0,'People'));
  k.appendChild(kpi('',c.vehicle||0,'Vehicles'));
  k.appendChild(kpi(cam.red>0?'r':'',cam.red||0,'Red marks'));
  s.appendChild(k);
  var keys=Object.keys(c);
  if(keys.length){var d=el('div','srow');keys.forEach(function(x){d.appendChild(el('span','chip',(DET[x]||x)+' x'+c[x]))});s.appendChild(d)}
  if(a.people&&a.people.length){s.appendChild(el('h4','','Recognised'));var w=el('div','srow');a.people.forEach(function(n){w.appendChild(el('span','chip who',n))});s.appendChild(w)}
  if(a.plates&&a.plates.length){s.appendChild(el('h4','','Vehicles seen'));a.plates.forEach(function(p){var e=el('div','ev'),i=el('i','',ago(p.age)),sp=el('span');sp.appendChild(el('b','plate'+(p.ok?'':' bad'),p.plate));sp.appendChild(document.createTextNode(' '+(p.kind||'')+(p.speed?' '+p.speed+' km/h':'')));e.appendChild(i);e.appendChild(sp);s.appendChild(e)})}
  s.appendChild(el('h4','','Latest AI events'));
  var evs=a.events||[];
  if(!evs.length)s.appendChild(el('div','muted','No events in the last 30 min'));
  evs.forEach(function(ev){var e=el('div','ev'+(ev.red?' r':''));e.appendChild(el('i','',ago(ev.age)));e.appendChild(el('span','',(ev.label||ev.det)+(ev.n>1?' x'+ev.n:'')+(ev.who?' - '+ev.who:'')+(ev.conf?' ('+ev.conf+'%)':'')));s.appendChild(e)});
  var m=el('div','more');m.style.cssText='margin-top:auto;display:flex;flex-direction:column;gap:3px';
  var tl=[];if(a.today!==undefined)tl.push('Today: '+a.today+' events, '+(a.today_red||0)+' red');
  if(a.footfall)tl.push('In '+a.footfall.in+' / Out '+a.footfall.out+' / Inside '+a.footfall.inside);
  if(a.queue)tl.push('Queue '+a.queue.count+(a.queue.wait?' (~'+Math.round(a.queue.wait/60)+' min wait)':'')+(a.queue.over?' - OVER LIMIT':''));
  tl.forEach(function(x){m.appendChild(el('div','muted',x))});
  if(a.caps&&a.caps.length){var cp=el('div','srow');a.caps.slice(0,6).forEach(function(x){cp.appendChild(el('span','chip',x))});m.appendChild(cp)}
  s.appendChild(m);
}
function beep(){if(!soundOn||!audio)return;try{var o=audio.createOscillator(),g=audio.createGain();o.type='square';o.frequency.value=880;g.gain.value=.15;o.connect(g);g.connect(audio.destination);o.start();setTimeout(function(){o.frequency.value=660},180);setTimeout(function(){o.stop()},420)}catch(e){}}
function active(cam){if(cam.red>0)return true;var a=cam.alerts&&cam.alerts[0];return !!(a&&a.age<=10)}
function render(data){
  lastData=data;cfg=data;document.getElementById('title').textContent=data.title;document.title=data.title;
  if(curLayout!==null&&curLayout!==data.layout){Object.keys(tiles).forEach(function(id){tiles[id].el.remove();delete tiles[id]})}
  curLayout=data.layout;
  document.getElementById('hint').textContent=pinned?'Click the camera name to go back to all cameras':'Click a camera name to enlarge it';
  var now=Date.now()/1000,cams=data.cameras,red=0,green=0;
  if(pinned&&!cams.some(function(c){return c.id===pinned}))pinned=null;
  cams.forEach(function(cam){
    var o=tiles[cam.id]||(tiles[cam.id]=makeTile(cam));
    fillSide(o,cam);
    if(cam.stream&&o.src!==cam.stream){o.src=cam.stream;o.img.src=cam.stream}
    if(!cam.stream)o.msg.textContent='No stream URL set on this camera';
    if(active(cam)){holdUntil[cam.id]=now+(data.hold||25);if(!knownAlert[cam.id]){beep()}knownAlert[cam.id]=true}else if((holdUntil[cam.id]||0)<now){knownAlert[cam.id]=false}
    var isRed=(holdUntil[cam.id]||0)>now;
    o.el.classList.toggle('red',isRed);o.el.classList.toggle('off',cam.health==='offline');
    var a=cam.alerts&&cam.alerts[0];
    o.bn.textContent=isRed?('ALERT: '+cam.name+(a&&a.label?' - '+a.label:'')+(cam.location?'  ('+cam.location+')':'')):'';
    o.info.textContent=(cam.green||cam.red)?(cam.green+' ok / '+cam.red+' red'):'';
    green+=cam.green;red+=cam.red;
    o.ov.innerHTML='';
    if(data.overlay&&cam.frame_w&&cam.frame_h){cam.tracks.forEach(function(tr){var b=el('div','box '+(tr.color==='red'?'red':''));b.style.cssText='left:'+tr.x/cam.frame_w*100+'%;top:'+tr.y/cam.frame_h*100+'%;width:'+tr.w/cam.frame_w*100+'%;height:'+tr.h/cam.frame_h*100+'%';if(tr.label)b.appendChild(el('span','',tr.label));o.ov.appendChild(b)})}
  });
  Object.keys(tiles).forEach(function(id){if(!cams.some(function(c){return String(c.id)===id})){tiles[id].el.remove();delete tiles[id]}});
  var alerting=cams.filter(function(c){return (holdUntil[c.id]||0)>now});
  var focus=data.fullscreen_on_alert&&alerting.length>0,pin=!focus&&pinned!==null;
  cams.forEach(function(c){var hide=focus?!((holdUntil[c.id]||0)>now):(pin&&c.id!==pinned);tiles[c.id].el.classList.toggle('hide',hide);tiles[c.id].el.classList.toggle('pinned',pin&&c.id===pinned)});
  var shown=focus?alerting.length:(pin?1:cams.length),H=document.getElementById('grid'),g=bestGrid(shown,H.clientWidth-10,H.clientHeight-10,data.layout==='panel'?2.6:16/9);
  H.style.gridTemplateColumns='repeat('+g.c+',1fr)';H.style.gridTemplateRows='repeat('+g.r+',1fr)';
  var c=document.getElementById('cnt');c.textContent=cams.length+' cameras - '+red+' red / '+green+' green';c.className='pill '+(alerting.length?'r':'g');
  Object.keys(tiles).forEach(function(id){fit(tiles[id])});
}
function poll(){fetch('/cctv/wall/'+TOKEN+'/state'+Q,{cache:'no-store'}).then(function(r){if(!r.ok)throw 0;return r.json()}).then(render).catch(function(){var c=document.getElementById('cnt');c.textContent='Connection lost - retrying';c.className='pill k'}).then(function(){setTimeout(poll,1500)})}
setInterval(function(){document.getElementById('clock').textContent=new Date().toLocaleTimeString()},1000);
document.getElementById('bfs').onclick=function(){var d=document.documentElement;if(!document.fullscreenElement){(d.requestFullscreen||d.webkitRequestFullscreen).call(d)}else{document.exitFullscreen()}};
document.getElementById('bk').onclick=function(){document.body.classList.add('kiosk')};
document.addEventListener('keydown',function(e){if(e.key==='Escape'){document.body.classList.remove('kiosk');pinned=null;if(lastData)render(lastData)}});
var bs=document.getElementById('bsnd');bs.style.display='';bs.onclick=function(){try{audio=audio||new (window.AudioContext||window.webkitAudioContext)();soundOn=!soundOn;bs.textContent=soundOn?'\u{1F50A} Sound on':'\u{1F507} Sound off';if(soundOn)beep()}catch(e){}};
window.addEventListener('resize',function(){Object.keys(tiles).forEach(function(id){fit(tiles[id])})});
poll();
})();
</script></body></html>"""
