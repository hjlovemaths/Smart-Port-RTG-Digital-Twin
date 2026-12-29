import {hdtIcon} from './smartport-hdt-art.js?v=1';
import {esc,query,secondsText,timeText} from './smartport-hdt-analysis.js?v=3';

export const rtgKinds=['装船','卸船','翻箱','提箱','进箱','其它'];
const rtgModes=['全自动','远程辅助','远程手动','本地司机'];
const fixedAxis=(n,d=2)=>Number.isFinite(n)?n.toFixed(d):'—';
function yardAddress(value) {
  const s=String(value||'');
  return /^[A-Z0-9]{2}\d{2}[1-6][1-9]$/.test(s)?
    `${s.slice(0,2)} 堆 ${s.slice(2,4)} 贝 0${s[4]} 排 0${s[5]} 层`:'';
}

export function rtgJob(row,index,slots,duration) {
  const places=[...new Set([row.oisFromloc,row.oisToloc,row.oisYlocation].map(yardAddress).filter(Boolean))];
  const title=[row.opModeStr,row.oisCntrNo,row.truck,...places].filter(Boolean).join(' · ');
  return `<article class="hq-task hr-card" data-qc-index="${index}" tabindex="-1" data-kind="${esc(row.opModeStr)}" title="${esc(title)}">
    <span><time>${esc(row.oisCompletionTimeStr?.slice(11,16))}</time>
      <small>${duration?secondsText(row.seconds):esc(row.workModelStr||'')}</small>
      ${row.canReplay===true?`<button data-rtg-job="${index}" aria-label="查看任务回放 ${esc(title)}">${hdtIcon('play')}回放</button>`:''}</span>
    <span><b>${esc(row.opModeStr)}</b>${esc(row.truck||row.oisTruckType||'—')}</span>
    <button ${row.oisCntrNo?`data-box="${esc(row.oisCntrNo)}" aria-label="定位在场箱 ${esc(row.oisCntrNo)}"`:'disabled'}>
      <strong>${esc(row.oisCntrNo||'无箱号')}${row.oisCntrNo?' ↗':''}</strong>
      <small>${slots?(places.join(' → ')||'任务箱位未上报'):esc(places[0]||[row.oisCntrSize?row.oisCntrSize+' 尺':'',row.workFlowStr,row.oisEffgStr].filter(Boolean).join(' · ')||'—')}</small>
    </button></article>`;
}

// Keep dragging independent of box / replay clicks inside each card.
export function rtgSlider(track,initial,select) {
  const strip=track.querySelector('.hq-items'), cards=[...strip.children];
  const prev=track.querySelector('[data-task-prev]'), next=track.querySelector('[data-task-next]');
  let active=-1,drag=null,swiped=false,wheel=0,wheelAt=0;
  for(const card of cards) if(!card.hasAttribute('tabindex') && card.tagName!=='BUTTON') card.tabIndex=-1;
  function choose(index,center=true) {
    index=Math.min(cards.length-1,Math.max(0,index));
    if(active!==index) {
      cards[active]?.removeAttribute('aria-current');
      cards[index]?.setAttribute('aria-current','true');
      prev.disabled=index<=0;
      next.disabled=index===cards.length-1;
      active=index;
      select(index);
    }
    if(center) {
      const card=cards[index];
      strip.scrollLeft=card.offsetLeft-(strip.clientWidth-card.offsetWidth)/2;
    }
  }
  prev.onclick=()=>choose(active-1);
  next.onclick=()=>choose(active+1);
  track.onkeydown=e=>{
    if(e.key!=='ArrowLeft'&&e.key!=='ArrowRight') return;
    e.preventDefault();
    choose(active+(e.key==='ArrowRight'?1:-1));
    cards[active].focus({preventScroll:true});
  };
  strip.onpointerdown=e=>{
    swiped=false;
    if(e.button===0 && e.isPrimary) drag={id:e.pointerId,x:e.clientX,left:strip.scrollLeft,index:active};
  };
  strip.onpointermove=e=>{
    if(drag?.id!==e.pointerId) return;
    const dx=e.clientX-drag.x;
    if(!swiped && Math.abs(dx)<6) return;
    if(!swiped) {swiped=true;strip.setPointerCapture(e.pointerId);}
    strip.scrollLeft=drag.left-dx;
  };
  strip.onpointerup=e=>{
    if(drag?.id!==e.pointerId) return;
    if(swiped) {
      const dx=drag.x-e.clientX;
      const stride=Math.max(1,cards[1].offsetLeft-cards[0].offsetLeft);
      choose(drag.index+Math.sign(dx)*Math.max(1,Math.round(Math.abs(dx)/stride)));
    }
    drag=null;
  };
  strip.onpointercancel=()=>{drag=null;};
  strip.onlostpointercapture=e=>{if(e.target===strip) drag=null;};
  strip.addEventListener('click',e=>{
    if(swiped && e.detail) {e.preventDefault();e.stopPropagation();swiped=false;return;}
    const card=e.target.closest('.hq-task');
    if(card) choose(cards.indexOf(card),false);
  },true);
  strip.addEventListener('wheel',e=>{
    if(e.ctrlKey || !(e.deltaX||e.deltaY)) return;
    e.preventDefault();
    const delta=Math.abs(e.deltaX)>Math.abs(e.deltaY)?e.deltaX:e.deltaY;
    if(e.timeStamp-wheelAt>180 || wheel*delta<0) wheel=0;
    wheelAt=e.timeStamp;
    wheel+=delta*(e.deltaMode===1?36:e.deltaMode===2?100:1);
    if(Math.abs(wheel)>=60) {
      choose(active+Math.sign(wheel));
      wheel=0;
    }
  },{passive:false});
  choose(initial);
  return choose;
}

function sectionDrawing(section,m) {
  const lanes=section?.lanes||{}, cells=[];
  for(let i=1;i<=6;i++){
    const x=13+(i-1)*50;
    for(const z of lanes[i]||[]) if(z>0&&z<=9) {
      const address=section.block+String(section.bay).padStart(2,'0')+i+z;
      cells.push(`<rect x="${x+3}" y="${147-z*14}" width="38" height="12" rx="2" fill="${i===Number(m.aligned_row)?'#14766f':'#2c648e'}" stroke="${i===Number(m.aligned_row)?'#7ef5da':'#7eb7dc'}"
        data-box="${esc(address)}" tabindex="0" role="button" aria-label="查看 ${esc(yardAddress(address))}"><title>${esc(yardAddress(address))}</title></rect>`);
    }
    cells.push(`<text x="${x+22}" y="164" fill="#e5ecf1" text-anchor="middle">${i}</text>`);
  }
  const x=m.aligned_row?35+(m.aligned_row-1)*50:Math.max(16,Math.min(308,35+(18.02-m.trolley_m)/2.82*50));
  const y=Math.min(144,Math.max(20,147-m.hoist_m*14/2.591));
  return `<svg class="hr-section" viewBox="0 0 320 170" role="group" aria-label="场桥六排堆箱剖面">
    <g stroke="#5281a6" fill="none" stroke-width=".65" stroke-opacity=".45">
      ${Array.from({length:9},(_,i)=>`<path d="M12 ${146-i*14}h296"/>`).join('')}
      ${Array.from({length:5},(_,i)=>`<path d="M${60+i*50} 14v132"/>`).join('')}
    </g>
    <path stroke="#689aba" d="M10 147H310M10 9H310" stroke-width="2"/>
    ${Number.isFinite(x)?`<rect x="${x-12}" y="4" width="24" height="9" rx="2" fill="#35d2b8" stroke="#aefff2"/>`:''}
    ${cells.join('')}
    ${Number.isFinite(x)&&Number.isFinite(y)?`<path stroke="#3be3a3" stroke-dasharray="3 3" d="M0 ${y}H320"/>
      <path stroke="#b2c9d8" stroke-width="1.4" fill="none" d="M${x-5} 13V${y}H${x+5}V13"/>
      <rect x="${x-13}" y="${y-4}" width="26" height="5" rx="1" fill="${m.locked?'#ffad41':'#38dfb0'}"/>`:''}
    ${section?'':'<text x="160" y="113" text-anchor="middle" fill="#9eb6bf">暂无该贝库存</text>'}
  </svg>`;
}

export function rtgSide($,live,previous,point=null) {
  const i=live.info||{},rtg=live.rtg||{}, t=live.plc?.received;
  const valid=live.motion?.state==='live' && live.now-t>=0 && live.now-t<3000;
  const m=point?{trolley_m:point.trolley,hoist_m:point.hoist,locked:point.locked,aligned_row:point.row}:valid?live.motion:{};
  const block=point?point.site?.replace(/^Yard_/,''):rtg.block;
  const mode=rtgModes[Number(point?point.mode:i.sosWorkMode)-1];
  const dt=valid&&previous?(t-previous.stamp)/1000:0;
  const speed=k=>point?point[k]:dt>.05&&dt<3?Math.abs(m[k]-previous[k])/dt:undefined;
  const val=(name,v,unit)=>`<div>${name}<b>${fixedAxis(v)}<small> ${unit}</small></b></div>`;
  $('[data-qc-follow]').textContent=live.name;
  $('[data-qc-follow]').title='重新俯视场桥';
  $('.hq-info header span').textContent=point?'回放 · '+(mode||'未知'):rtg.online===false?'离线':mode||'未知';
  $('.hq-info section').innerHTML=`<div class="hq-ship"><span>堆场　${esc(block||'—')}</span>
    <span>大车 ${esc((point?point.bay:rtg.bay)||'—')} 贝</span><span>小车 ${esc(m.aligned_row||'—')} 排</span></div>
    <div class="hq-axes">${val('小车偏移',m.trolley_m,'m')}${val('小车速度',speed('trolley_m'),'m/s')}
      ${val('吊具高度',m.hoist_m,'m')}${val('起升速度',speed('hoist_m'),'m/s')}</div>
    ${sectionDrawing(point?null:live.section,m)}
    <div class="hq-locks"><span>旋锁　${m.locked==null?'—':m.locked?'闭锁':'开锁'}</span>
      <span>轨道偏移　${fixedAxis(point?point.lane:rtg.station,1)} m</span></div>
    <small>${point?'历史采样 · 未回放堆箱库存':valid?'PLC 实时 · 速度按相邻读数估算':'等待有效 PLC 数据'}</small>`;
  const sample=live.sample||{};
  $('.hq-summary').innerHTML=`<strong>${esc(live.name)}</strong>
    <span title="未接入场桥电表">总耗电量<b>— kWh</b></span>
    <span title="本工班会话采样">动贝距离<b>${fixedAxis(sample.distance/1000)} km</b></span>
    ${rtgModes.map((label,j)=>`<span>${label}<b>${secondsText(sample['mode'+(j+1)])}</b></span>`).join('')}`;
  return valid?{stamp:t,trolley_m:m.trolley_m,hoist_m:m.hoist_m}:null;
}

function rtgMetrics(points) {
  const axes=['大车','小车','吊具','停车'],distance=[0,0,0],duration=[0,0,0,0],events=[];
  let plc=false,measured=0;
  function event(at,label,kind) {
    events.push({at,label,kind});
  }
  for(let j=1;j<points.length;j++){
    const a=points[j-1],b=points[j],dt=(b.at-a.at)/1000;
    if(b.gap){event(a.at,'采样中断',4);continue;}
    measured+=dt;
    const valid=[a.trolley,b.trolley,a.hoist,b.hoist].every(Number.isFinite);
    plc ||= valid;
    const delta=[Math.hypot(b.x-a.x,b.y-a.y),valid?b.trolley-a.trolley:0,valid?b.hoist-a.hoist:0];
    const labels=[];
    delta.forEach((v,i)=>{
      if(Math.abs(v)<.03) return;
      distance[i]+=Math.abs(v);duration[i]+=dt;
      labels.push(i===0?'动贝':i===1?v>0?'向堆区':'向车道':v>0?'提升':'下放');
    });
    if(valid&&!labels.length){duration[3]+=dt;labels.push('停车');}
    if(!valid) labels.push('轴数据缺失');
    const label=labels.join(' / ');
    const moving=delta.findIndex(v=>Math.abs(v)>=.03);
    if(label!==events.at(-1)?.label) event(a.at,label,moving===-1?3:moving);
    if(b.locked!=null && a.locked!=null && b.locked!==a.locked) event(b.at,b.locked?'闭锁':'开锁',4);
    if(b.bay && b.bay!==a.bay) event(b.at,b.bay+' 贝',0);
    if(b.row && b.row!==a.row) event(b.at,b.row+' 排',1);
  }
  function bar(values,title,value,fmt) {
    const sum=values.reduce((a,b)=>a+b,0);
    return `<section><b>${title}　${value}</b>${values.map((v,i)=>`<span data-axis="${i}">${axes[i]} ${i&&!plc?'—':fmt(v)}</span>`).join('')}
      <div>${values.map((v,i)=>`<i data-axis="${i}" style="width:${sum?v/sum*100:0}%"></i>`).join('')}</div></section>`;
  }
  const elapsed=points.at(-1).at-points[0].at;
  const timeline=events.map((e,i)=>{
    const dt=(events[i+1]?.at??points.at(-1).at)-e.at;
    const duration=dt>0?secondsText(Math.round(dt/1000)):'';
    return `<button data-rtg-at="${e.at}" data-axis="${e.kind}" style="flex-grow:${dt/elapsed}">
      <b>${esc(e.label)}</b><i></i><small>${timeText(e.at)}　${duration}</small></button>`;
  }).join('');
  return `<div class="hr-metrics">${bar(distance,'累计距离',fixedAxis(distance.reduce((a,b)=>a+b,0),1)+' m',v=>fixedAxis(v,1)+' m')}
    ${bar(duration,'有效采样',secondsText(Math.floor(measured)),v=>secondsText(Math.floor(v)))}</div>
    <div class="hr-events">${timeline}</div>`;
}

export function installRtgReplay({root,dock,layer,redraw,restore}) {
  const controls=document.createElement('div');
  controls.className='hr-player';
  controls.hidden=true;
  layer.append(controls);
  let current=null,commands=Promise.resolve();
  function send(session,action) {
    const payload=new URLSearchParams({replay:action,ticket:session.ticket,
      at:String(Math.round(session.at)),rate:String(session.playing?session.rate:0)});
    commands=commands.then(async()=>{
      if(action!=='stop'&&current!==session) return;
      const r=await fetch('/api/port-monitor',{method:'POST',body:payload});
      if(!r.ok) throw Error((await r.json()).detail||'三维回放不可用');
      if(action==='start'&&current===session) {
        session.mounted=true;
        session.last=performance.now();
      }
    }).catch(error=>{
      if(current!==session) return;
      session.playing=false;
      session.mounted=false;
      session.failed=true;
      controls.hidden=true;
      dock.querySelector('.hr-notice').textContent='三维回放已停止 · '+error.message;
      redraw(null);
    });
  }
  function close(back=false) {
    const s=current;
    if(!s) return;
    current=null;
    s.request.abort();
    clearInterval(s.timer);
    clearTimeout(s.seek);
    if(s.ticket) send(s,'stop');
    root.classList.remove('hr-viewing','hr-fx');
    controls.hidden=true;
    if(back) restore();
  }
  function sync(s) {
    if(s.failed) return;
    s.lastSync=performance.now();
    send(s,'sync');
  }
  function draw(s) {
    const {points,at}=s;
    controls.querySelector('time').textContent=timeText(at);
    controls.querySelector('input').value=at;
    controls.querySelector('[data-play]').textContent=s.playing?'Ⅱ':'▶';
    controls.querySelector('output').textContent='×'+s.rate;
    const index=points.findLastIndex(p=>p.at<=at);
    const a=points[index], b=points[index+1];
    const gap=b?.gap;
    const dt=b&&!gap?(b.at-a.at)/1000:0;
    const point={...a};
    if(dt>0){
      const t=(at-a.at)/(dt*1000);
      for(const k of ['hoist','trolley','lane']) if(Number.isFinite(a[k])&&Number.isFinite(b[k])){
        point[k]+=t*(b[k]-a[k]);
        point[k+'_m']=Math.abs(b[k]-a[k])/dt;
      }
    }
    const warning=gap?'采样中断，保持上一帧':!Number.isFinite(a.trolley)||!Number.isFinite(a.hoist)?'缺少 PLC 姿态，仅回放大车':'';
    if(!s.failed) dock.querySelector('.hr-notice').textContent=(warning?warning+' · ':'')+s.source;
    const event=s.events.findLast(b=>+b.dataset.rtgAt<=at);
    if(event!==s.event) {
      s.event?.removeAttribute('aria-current');
      s.event=event;
      event?.setAttribute('aria-current','true');
      event?.scrollIntoView({block:'nearest',inline:'nearest'});
    }
    if(!s.failed) redraw(point);
  }
  function seek(at) {
    const s=current;
    if(!s?.points||s.failed) return;
    s.at=Math.min(s.end,Math.max(s.start,at));
    s.last=performance.now();
    draw(s);
    clearTimeout(s.seek);
    s.seek=setTimeout(()=>sync(s),70);
  }
  async function open(live,shift,row) {
    close();
    const s=current={request:new AbortController(),rate:1,playing:false};
    root.classList.add('hr-viewing');
    dock.innerHTML=`<div class="hr-detail"><aside><button data-rtg-back>‹　任务详情</button>
      <b>${esc(row.opModeStr)}　${esc(row.truck||'')}</b><strong>${esc(row.oisCntrNo)}</strong>
      <small>${esc(row.oisCompletionTimeStr)}</small><small>${esc([...new Set([row.oisFromloc,row.oisToloc,row.oisYlocation].map(yardAddress).filter(Boolean))].join(' → ')||'—')}</small>
      ${row.oisCntrNo?`<button data-box="${esc(row.oisCntrNo)}">查在场箱 ↗</button>`:''}</aside>
      <section><div class="hr-notice" role="status">正在读取场桥采样…</div><div class="hr-charts"></div></section></div>`;
    try {
      const data=await query({hdt:'rtgTrack',machine:live.name,...shift,id:row.oisOpinstridId||'',completed:row.oisCompletionTimeStr},s.request.signal);
      if(s!==current) return;
      const p=data.points;
      if(!data.ticket||!p||p.length<2) {
        row.canReplay=false;
        dock.querySelector('.hr-notice').textContent=data.notice||'本任务无可用回放采样';
        return;
      }
      s.points=p;s.ticket=data.ticket;s.at=s.start=p[0].at;s.end=p.at(-1).at;
      s.source=({task:'任务号匹配',interval:'指令起止时段回看',window:'完成前时段回看 · 未核实任务起点'})[data.source]+
        (data.partial?' · 部分采样':'')+' · 仅显示本任务设备 · 各轴用时可重叠';
      dock.querySelector('.hr-charts').innerHTML=rtgMetrics(p);
      s.events=[...dock.querySelectorAll('[data-rtg-at]')];
      controls.hidden=false;
      controls.innerHTML=`<div><button data-fx aria-pressed="false" title="增强画面对比度">增强</button><button data-reset title="从头回放" aria-label="从头回放">↺</button>
        <button data-play aria-label="播放或暂停">Ⅱ</button><button data-rate="-1" aria-label="减速">−</button>
        <output>×1</output><button data-rate="1" aria-label="加速">＋</button><time></time>
        <button data-fold aria-label="收起进度条">⌃</button><button data-stop aria-label="退出场桥回放">退出</button></div>
        <input type="range" min="${s.start}" max="${s.end}" step="1" aria-label="场桥任务回放进度">`;
      controls.querySelector('input').oninput=e=>seek(+e.target.value);
      s.playing=true;s.last=s.lastSync=performance.now();
      draw(s);
      send(s,'start');
      s.timer=setInterval(()=>{
        if(!s.mounted||s.failed) return;
        const now=performance.now();
        if(s.playing){
          s.at=Math.min(s.end,s.at+(now-s.last)*s.rate);
          if(s.at>=s.end) {s.playing=false;sync(s);}
          draw(s);
        }
        s.last=now;
        if(now-s.lastSync>3000) sync(s);
      },100);
    } catch(error) {
      if(s===current) dock.querySelector('.hr-notice').textContent=error.message;
    }
  }
  controls.onclick=e=>{
    const b=e.target.closest('button'),s=current;
    if(!b||!s) return;
    const d=b.dataset;
    if(d.stop!=null) return close(true);
    if(d.fold!=null){
      const input=controls.querySelector('input');
      input.hidden=!input.hidden;b.textContent=input.hidden?'⌄':'⌃';
      b.setAttribute('aria-label',input.hidden?'展开进度条':'收起进度条');
      return;
    }
    if(d.fx!=null){
      b.setAttribute('aria-pressed',String(root.classList.toggle('hr-fx')));
      return;
    }
    if(s.failed) return;
    if(d.rate) s.rate=Math.max(.5,Math.min(16,s.rate*(+d.rate>0?2:.5)));
    if(d.play!=null) s.playing=!s.playing;
    if(d.reset!=null||s.playing&&s.at>=s.end) {s.at=s.start;s.playing=true;}
    s.last=performance.now();draw(s);sync(s);
  };
  window.addEventListener('pagehide',()=>close());
  return {open,close,seek,active:()=>!!current};
}
