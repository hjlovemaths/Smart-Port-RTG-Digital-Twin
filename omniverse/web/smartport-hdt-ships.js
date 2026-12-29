import {hdtIcon} from './smartport-hdt-art.js?v=1';
import {esc,localTime,secondsText} from './smartport-hdt-analysis.js?v=3';
import {installShipBays} from './smartport-hdt-ship-bays.js?v=8';

export function berthTime(value) {
  if(!value) return null;
  const raw=String(value).trim();
  const t=/^\d{13}$/.test(raw)?Number(raw):Date.parse(raw.replace(' ','T')+
    (/^\d{4}-\d\d-\d\d[ T]\d\d:\d\d(:\d\d(\.\d+)?)?$/.test(raw)?'+08:00':''));
  return Number.isFinite(t)?t:null;
}

function shipInfo(row,meta,live) {
  const i=live?.info||{};
  const start=berthTime(i.vbtAbthdt??meta?.arrival), end=berthTime(i.vbtAdptdt??meta?.departure);
  const until=end && end<live?.now?end:live?.now;
  const duration=start && until>=start?secondsText(Math.floor((until-start)/1000)):'—';
  const stamp=t=>t?localTime(t).slice(0,16).replace('T',' '):'—';
  const left=i.vbtAbthdirect==='L', right=i.vbtAbthdirect==='R';
  const length=i.shipLengthUsed??i.shipLength, width=i.shipWidthUsed??i.shipWidth;
  const metres=n=>n!=null && n!=='' && Number.isFinite(+n)?Number((+n).toFixed(2))+' m':'—';
  const cn=esc(i.vslCnname||row[15]||row[2]), en=esc(i.vesselEnName||meta?.english||row[2]);
  const status=!live?'等待读取船期':i.stale?'数据待更新':i.berthHeld?'沿用上次泊位':i.status||'状态待核实';
  const callout=`<strong>${en}</strong><b>${cn}</b>
    <span>靠泊　${stamp(start).slice(-11)}</span><span>离泊　${stamp(end).slice(-11)}</span>`;
  const ratio=Math.min(10,Math.max(3,Number(length)/Number(width)||6));
  const detail=`<div class="hd-ship-info">
    <section class="hd-voyage">
      <div><small>船舶信息　/　${esc(row[2])}</small><h2>${cn}</h2><b>${en}</b>
        <strong class="hd-ship-status" data-stale="${!!(i.stale||i.berthHeld)}">${esc(status)}</strong></div>
      <dl><dt>进港航次</dt><dd>${esc(i.scdIvoyage||'—')}</dd>
        <dt>出港航次</dt><dd>${esc(i.scdEvoyage||'—')}</dd>
        <dt>靠泊时间</dt><dd>${stamp(start)}</dd>
        <dt>离泊时间</dt><dd>${stamp(end)}</dd>
        <dt>靠泊时长</dt><dd data-duration></dd></dl>
    </section>
    <section class="hd-berth">
      <div><span>泊位　<b>${meta?.estimatedBerth?'约 ':''}${esc(meta?.berth)}</b></span>
      <span>档位　<b>${meta?.estimatedTier?'约 ':''}${esc(meta?.tier)}</b></span>
      <span>偏离　<b>${metres(i.vbtAstpst??meta?.start)}</b></span>
      <span>船头方向　<b>${left?'左':right?'右':'—'}</b></span></div>
      <figure><span>${metres(width)}</span>
        <button class="hd-hull" data-open-ship ${live?'':'disabled'} style="aspect-ratio:${ratio}" data-bow="${left?'left':right?'right':'unknown'}" aria-label="查看${cn}的船舶贝位详情" title="点击查看船舶贝位详情"></button>
        <figcaption>${metres(length)}</figcaption></figure>
      <footer><small>${esc(i.placement||'泊位信息待更新')}　${metres(i.vbtAstpst??meta?.start)} – ${metres(i.vbtAedpst)}</small>
        <button data-open-ship ${live?'':'disabled'}>贝位详情${hdtIcon('right')}</button></footer>
    </section>
    <section class="hd-work">
      <div><span>任务完成量</span><strong>${esc(i.finished)}</strong><span>执行中</span><b>${esc(i.working)}</b></div>
      <div><span>卸船任务</span><b>${esc(i.discharging)}</b><span>装船任务</span><b>${esc(i.loading)}</b></div>
      <div><span>关联岸桥</span><b>${esc(i.cranes?.join('、')||'—')}</b></div>
    </section>
  </div>`;
  return {detail,callout,duration};
}

export function installShips(root,video,dock,follow,panels) {
  const bays=installShipBays(panels);
  const strip=document.createElement('section'), mark=document.createElement('div');
  strip.className='hd-fleet';
  strip.setAttribute('aria-label','在港船舶');
  strip.innerHTML=`<button aria-label="上一艘船" data-step="-1">${hdtIcon('left')}</button><div></div>
    <button aria-label="下一艘船" data-step="1">${hdtIcon('right')}</button>`;
  mark.className='hd-ship-mark';
  mark.innerHTML='<div></div>';
  strip.hidden=mark.hidden=true;
  root.prepend(strip,mark);
  const list=strip.querySelector('div');
  let ships=[], meta={}, target='', live=null, bounds=null, signature='', detailHtml='';
  function position() {
    const r=video?.getBoundingClientRect(), width=video?.videoWidth||2560, height=video?.videoHeight||1440;
    let rect=bounds?.[target];
    // Same 36 mm berth framing as Kit, with the stream's actual aspect
    // ratio. Do not wait for the 1 Hz detail poll after a vessel change.
    if(!rect && meta[target]?.frame) {
      const [dx,dy]=meta[target].frame;
      const half=dy*.5*width/height;
      rect=[.5-dx*.5,.5-half,.5+dx*.5,.5+half];
    }
    mark.hidden=!rect || !r?.width || !r.height || strip.hidden;
    if(mark.hidden) return;
    const scale=Math.min(r.width/width,r.height/height);
    const w=width*scale,h=height*scale;
    const [x,y,x2,y2]=rect;
    Object.assign(mark.style,{left:r.left+(r.width-w)/2+w*x+'px',top:r.top+(r.height-h)/2+h*y+'px',
      width:(x2-x)*w+'px',height:(y2-y)*h+'px'});
    mark.classList.toggle('hd-short',mark.getBoundingClientRect().top-strip.getBoundingClientRect().bottom<128);
  }
  window.addEventListener('resize',position);
  video?.addEventListener('resize',position);

  function render() {
    const row=ships.find(d=>d[0]===target);
    bays.update(row && live?.key===target?live:null);
    bounds=row && live?.key===target?live.shipBounds:null;
    const info=row?shipInfo(row,meta[target],live?.key===target?live:null):null;
    const html=info?.detail||'<p class="hd-empty">暂无在港船舶定位，等待数据更新</p>';
    if(html!==detailHtml) {
      dock.innerHTML=detailHtml=html;
    }
    const callout=info?.callout||'';
    if(mark.firstElementChild.innerHTML!==callout) mark.firstElementChild.innerHTML=callout;
    if(info) dock.querySelector('[data-duration]').textContent=info.duration;
    position();
  }

  function choose(key) {
    target=key;
    mark.dataset.activeVessel=key;
    const index=ships.findIndex(d=>d[0]===target);
    strip.firstElementChild.disabled=index<=0;
    strip.lastElementChild.disabled=index<0 || index===ships.length-1;
    for(const item of list.children) item.setAttribute('aria-pressed',String(item.dataset.ship===key));
    list.children[index]?.scrollIntoView({block:'nearest',inline:'nearest'});
    render();
  }

  function update(snapshot,selected,data,enter=false) {
    strip.hidden=false;
    live=data;
    meta=snapshot?.ships||{};
    const berth=d=>Number(meta[d[0]]?.start??Infinity);
    ships=(snapshot?.devices||[]).filter(d=>d[1]==='SHIP' && d[12]!=='off_surface')
      .sort((a,b)=>berth(a)-berth(b)||a[2].localeCompare(b[2]));
    const next=JSON.stringify(ships.map(d=>[d[0],d[15],meta[d[0]]?.english,meta[d[0]]?.berth,meta[d[0]]?.estimatedBerth]));
    const changed=signature!==next;
    if(changed) {
      signature=next;
      list.innerHTML=ships.map(d=>{
        const ship=meta[d[0]],berth=ship?.berth;
        const badge=berth==null?hdtIcon('ships'):`<small>${ship.estimatedBerth?'约 ':''}${esc(berth)} 泊</small>`;
        return `<button data-ship="${esc(d[0])}" title="${esc(d[15]||d[2])} · ${esc(ship?.english||d[2])}">
          ${badge}<b>${esc(d[15]||d[2])}</b><span>${esc(ship?.english||d[2])}</span></button>`;
      }).join('');
    }
    if(enter || !ships.some(d=>d[0]===target)) {
      const key=ships.find(d=>d[0]===selected)?.[0]||ships[0]?.[0];
      if(key) follow(key);
      else choose('');
    } else if(changed) choose(target);
    else render();
  }
  function open() {
    if(live?.key===target) bays.show(live);
  }
  // Commit one vessel on release. Dragging over the active card must not
  // open the manifest or issue a camera request for every crossed card.
  let drag=null, wheel=0, wheelAt=0, suppressClick=false;
  function stepBy(count) {
    const index=ships.findIndex(d=>d[0]===target);
    if(index<0 || !ships.length) return;
    const dest=Math.max(0,Math.min(ships.length-1,index+count));
    if(dest!==index) follow(ships[dest][0]);
    else list.children[index]?.scrollIntoView({block:'nearest',inline:'nearest'});
  }
  list.addEventListener('pointerdown',e=>{
    if(e.button!==0 || e.isPrimary===false) return;
    suppressClick=false;
    drag={id:e.pointerId,x:e.clientX,y:e.clientY,left:list.scrollLeft,moved:false};
  });
  list.addEventListener('pointermove',e=>{
    if(e.pointerId!==drag?.id) return;
    const dx=e.clientX-drag.x;
    if(!drag.moved) {
      if(Math.abs(dx)<7 || Math.abs(dx)<Math.abs(e.clientY-drag.y)) return;
      list.setPointerCapture(e.pointerId);
      list.classList.add('hd-dragging');
      drag.moved=true;
    }
    list.scrollLeft=drag.left-dx;
  });
  function endDrag(e) {
    // Touch starts with implicit capture on a card. Its release bubbles
    // when the strip takes over, before the actual end of the swipe.
    if(e.type==='lostpointercapture' && e.target!==list) return;
    if(!drag || (e.pointerId!=null && e.pointerId!==drag.id)) return;
    const {x,moved}=drag;
    drag=null;
    list.classList.remove('hd-dragging');
    if(!moved) return;
    suppressClick=true;
    if(e.type!=='pointerup') return;
    const dx=x-e.clientX;
    const stride=list.children[1]?.offsetLeft-list.children[0]?.offsetLeft || list.clientWidth;
    stepBy(Math.abs(dx)<24?0:Math.sign(dx)*Math.max(1,Math.round(Math.abs(dx)/stride)));
  }
  for(const type of ['pointerup','pointercancel','lostpointercapture']) list.addEventListener(type,endDrag);
  window.addEventListener('blur',endDrag);
  list.addEventListener('keydown',e=>{
    if(!['ArrowLeft','ArrowRight'].includes(e.key)) return;
    e.preventDefault();
    stepBy(e.key==='ArrowLeft'?-1:1);
    list.querySelector('[aria-pressed=true]')?.focus({preventScroll:true});
  });
  list.addEventListener('wheel',e=>{
    const delta=e.deltaX || (e.shiftKey?e.deltaY:0);
    if(!delta || e.ctrlKey) return;
    e.preventDefault();
    if(e.timeStamp-wheelAt>200 || delta*wheel<0) wheel=0;
    wheelAt=e.timeStamp;
    wheel+=delta*(e.deltaMode===1?28:e.deltaMode===2?list.clientWidth:1);
    if(Math.abs(wheel)>80) {stepBy(Math.sign(wheel));wheel=0;}
  },{passive:false});
  strip.onclick=e=>{
    if(suppressClick && e.detail && list.contains(e.target)) {suppressClick=false;return;}
    const b=e.target.closest('button');
    if(!b) return;
    const key=b.dataset.ship||ships[ships.findIndex(d=>d[0]===target)+Number(b.dataset.step)]?.[0];
    if(b.dataset.ship===target && live?.key===target) open();
    else if(key) follow(key);
  };
  return {
    update,choose,open,
    detail(data) {live=data;render();},

    pick({x,y}) {
      if(mark.hidden || !bounds) return false;
      const hit=Object.entries(bounds).find(([,r])=>x>=r[0] && x<=r[2] && y>=r[1] && y<=r[3]);
      if(hit?.[0]===target) open();
      else if(hit) follow(hit[0]);
      return !!hit;
    },
    leave() {
      endDrag({});
      strip.hidden=mark.hidden=true;
      target=detailHtml='';
      bounds=live=null;
    }
  };
}
