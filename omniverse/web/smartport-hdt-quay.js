import {hdtIcon} from './smartport-hdt-art.js?v=1';
import {esc,query,secondsText,timeText} from './smartport-hdt-analysis.js?v=3';
import {rtgKinds,rtgJob,rtgSide,rtgSlider,installRtgReplay} from './smartport-hdt-rtg.js?v=5';

const qcStates={done:'已完成',active:'执行中',pending:'待执行',near:'排队中'};
const qcKinds=['装船','卸船','其它'];
const qcModeLabels={auto:'全自动',remote:'远控',semi:'半自动',manual:'人工'};
const qcStart=s=>Date.parse(s.date+(s.shift==='day'?'T08:00:00':'T20:00:00')+'+08:00');
const qcStamp=t=>Date.parse(String(t||'').slice(0,19).replace(' ','T')+'+08:00');
const qcKind=k=>qcKinds.includes(k)?k:'其它';
const qcNum=(x,n=2)=>Number.isFinite(x)?x.toFixed(n):'—';
const qcLock=value=>value===true?'闭锁':value===false?'开锁':'—';
function qcSlot(value) {
  const slot=String(value||'');
  return /^\d{6,7}$/.test(slot)&&!slot.startsWith('9999')?
    slot.slice(0,-4)+' 贝 '+slot.slice(-4,-2)+' 排 '+slot.slice(-2)+' 层':'—';
}

function craneDrawing(m) {
  const clamp=(v,min,max)=>Math.max(min,Math.min(max,v));
  const x=clamp(111+(m.trolley_m||0)*2.1,43,281);
  const y=clamp(130-(m.hoist_m||0)*1.65,52,141);
  const cables=Array.from({length:5},(_,i)=>`<path d="M113 8L${147+36*i} 38"/>`).join('');
  const truss=Array.from({length:16},(_,i)=>`M${32+i*16} 44l8-6 8 6`).join('');
  return `<svg class="hq-section" viewBox="0 0 320 158" role="img" aria-label="岸桥小车和吊具位置示意">
    <path fill="#20435d" d="M0 144H174v14H0z"/>
    <path stroke="#5198be" d="M174 153h146m-133 3h42m15 0h64"/>
    <g fill="none" stroke-linejoin="round">
      <g stroke="#6c9cbc" stroke-width="1.25">${cables}<path d="M113 7 32 38M113 7 51 38M113 7 70 38M81 135 144 95M143 134 82 95"/></g>
      <path stroke="#77abc7" stroke-width="4" d="M78 144L90 45H134L149 144M90 38L110 7h6l17 31"/>
      <path stroke="#5385ac" stroke-width="2.5" d="M90 46L141 97H83L134 46"/>
      <path stroke="#517f9e" stroke-width="6" d="M68 141H89M139 141H160M52 35H91"/>
      <path fill="#37617f" stroke="#8abfdf" stroke-width="1.3" d="M30 37H301V45H30z"/>
      <path stroke="#92bcdc" stroke-width="1" d="${truss}"/>
    </g>
    <g fill="#9bcae2"><rect x="48" y="26" width="25" height="10" rx="2"/><rect x="293" y="34" width="9" height="12" rx="1"/></g>
    <path d="M182 134h119l-12 15h-93Z" fill="#3b6e90" stroke="#70acc9"/>
    <path d="M189 142h105" stroke="#e1936a" stroke-width="2"/>
    <path fill="#4dacc4" d="M194 123h22v9h-22zM219 123h22v9h-22zM244 123h22v9h-22z"/>
    <path fill="#648ac3" d="M219 112h22v9h-22zM244 112h22v9h-22z"/>
    <path fill="#a8c1d8" d="M269 132v-19h17v19z"/><path stroke="#20384f" stroke-width="3" d="M270 117h15"/>
    ${Number.isFinite(m.trolley_m)&&Number.isFinite(m.hoist_m)?`<g transform="translate(${x} 0)">
      <path stroke="#4cfbdb" stroke-dasharray="3 3" d="M0 22V150"/>
      <path stroke="#a6e0fd" fill="none" stroke-width="1.5" d="M-6 45V${y}H6V45"/>
      <rect x="-10" y="34" width="20" height="12" rx="2" fill="#35d2b8" stroke="#aefff2"/>
      <rect x="-12" y="${y}" width="24" height="5" rx="1" fill="${m.locked?'#ffb049':'#52f0cd'}"/></g>`:''}
  </svg>`;
}

export function installQuay({root,dock,video,follow,shiftAt,reportShift}) {
  const layer=document.createElement('div');
  layer.className='hq-layer';
  layer.hidden=true;
  layer.innerHTML=`<div class="hq-outline" hidden></div>
    <aside class="hq-info"><header><button data-qc-follow title="重新俯视岸桥"></button>
      <span></span><button data-qc-fold aria-label="折叠岸桥信息" aria-expanded="true">${hdtIcon('down')}</button>
      <button data-qc-close aria-label="关闭岸桥信息">${hdtIcon('close')}</button></header><section></section></aside>
    <div class="hq-summary"></div>`;
  root.append(layer);
  const $=s=>layer.querySelector(s), mark=$('.hq-outline');
  let live=null,shift,controller,timer,manual=false,previous=null,signature='';
  let rows=[],moves=new Map(),state='done',category='',slots=false,duration=false,notice='',extra='',total=null;
  let yard=false,jobList=[],taskIndex=0,chooseTask=null;
  const kindOf=value=>yard?(rtgKinds.includes(value)?value:'其它'):qcKind(value);
  const replay=installRtgReplay({root,dock,layer,
    redraw(point){if(live&&yard) rtgSide($,live,null,point);},
    restore(){if(live){previous=null;side();paint();timer=setTimeout(()=>load(false),60000);}}
  });

  function position() {
    const bounds=yard?live?.rtgBounds:live?.qcBounds,r=video?.getBoundingClientRect();
    mark.hidden=manual || replay.active() || !bounds || !r?.width || !r.height;
    if(mark.hidden) return;
    const vw=video.videoWidth||1920,vh=video.videoHeight||1080;
    const scale=Math.min(r.width/vw,r.height/vh),w=vw*scale,h=vh*scale;
    const [x0,y0,x1,y1]=bounds;
    Object.assign(mark.style,{left:r.left+(r.width-w)/2+x0*w+'px',top:r.top+(r.height-h)/2+y0*h+'px',
      width:(x1-x0)*w+'px',height:(y1-y0)*h+'px'});
  }
  window.addEventListener('resize',position);
  video?.addEventListener('resize',position);

  function side() {
    if(yard) {
      previous=rtgSide($,live,previous);
      position();
      return;
    }
    const q=live.quay||{},m=live.motion||{},stamp=live.plc?.received;
    const valid=m.state==='live' && live.now-stamp>=0 && live.now-stamp<3000;
    const axes=valid?m:{};
    const elapsed=valid&&previous?(stamp-previous.stamp)/1000:0;
    const speed=field=>elapsed>.05&&elapsed<3?qcNum(Math.abs(axes[field]-previous[field])/elapsed):'—';
    const value=(label,v,unit)=>`<div>${label}<b>${v}<small> ${unit}</small></b></div>`;
    const ship=q.ship||axes.hatch_ship||live.tasks?.items?.[0]?.ship||'—';
    const slot=String(axes.deck_contact||axes.alignment?.slot||'');
    const validSlot=qcSlot(slot)!=='—';
    const bay=axes.bay_guide?.bay??(validSlot?slot.slice(0,-4):'—');
    const mode=live.info?.qcWorkType;
    $('[data-qc-follow]').textContent=live.name;
    $('.hq-info header span').textContent=q.online===false?'离线':mode||(q.online?'在线':'未知');
    $('.hq-info section').innerHTML=`<div class="hq-ship"><span title="${esc(ship)}">船舶　${esc(ship)}</span>
      <span>大车 ${esc(bay)} 贝</span><span>小车 ${validSlot?slot.slice(-4,-2):'—'} 排</span></div>
      <div class="hq-axes">${value('小车偏移',qcNum(axes.trolley_m),'m')}${value('小车速度',speed('trolley_m'),'m/s')}
      ${value('吊具高度',qcNum(axes.hoist_m),'m')}${value('起升速度',speed('hoist_m'),'m/s')}</div>
      ${craneDrawing(axes)}
      <div class="hq-locks"><span>海侧　${qcLock(axes.locked)}</span><span>陆侧　${qcLock(axes.land_locked)}</span></div>
      <small>${live.offSurface?'定位超出轨道范围':valid?'PLC 实时 · 速度按相邻读数估算':'等待有效 PLC 数据'}　·　岸线 ${qcNum(q.station,1)} m</small>`;
    previous=valid?{stamp,trolley_m:m.trolley_m,hoist_m:m.hoist_m}:null;
    const sample=live.sample||{};
    $('.hq-summary').innerHTML=`<strong>${esc(live.name)}</strong>
      <span title="暂未接入岸桥电表">总耗电量<b>— kWh</b></span>
      <span title="本工班会话采样">动贝距离<b>${qcNum(sample.distance/1000,2)} km</b></span>
      ${Object.entries(qcModeLabels).map(([k,v])=>`<span>${v}<b>${secondsText(sample[k])}</b></span>`).join('')}`;
    position();
  }
  function doneCard(r,i) {
    const at=qcStamp(r.oisCompletionTimeStr);
    const move=moves.get(String(r.oisOpinstridId));
    const match=move && Math.abs(move.end-at)<1000?move:null;
    return `<button class="hq-task" data-qc-index="${i}" data-kind="${qcKind(r.opModeStr)}"
      ${r.oisCntrNo?`data-box="${esc(r.oisCntrNo)}" title="查询在场箱"`:'disabled'}>
      <span>${Number.isFinite(at)?timeText(at):'—'}<small>${duration?secondsText(match?.seconds):esc(r.opModeStr)}</small></span>
      <span>${esc(r.macNo)}　→　${esc(match?.truck||r.oisTruckType||'—')}</span>
      <strong>${esc(r.oisCntrNo||'无箱号')}</strong>
      <span>${esc(r.vslCnname||'—')}</span>
      <small>${slots?qcSlot(match?.slot):esc([r.oisCntrSize?r.oisCntrSize+' 尺':'',r.workFlowStr,r.workModelStr].filter(Boolean).join(' · '))}</small></button>`;
  }
  function liveCard(j) {
    if(state==='near') return `<button class="hq-task" data-focus="${esc(j.key)}"><strong>${esc(j.name)}</strong>
      <span>${esc(j.distance)} m</span><span>停留 ${secondsText(j.seconds)}</span></button>`;
    const slot=j.target||j.to||j.from;
    return `<article class="hq-task" data-kind="${esc(kindOf(j.type))}"><span>${esc(j.type)}　${esc(j.stage||'待确认')}</span>
      <strong>${esc(j.id||'—')}</strong><span>${esc(j.ship||'—')}</span><span>${esc(j.truck||'—')}　${esc(j.size)} 尺</span>
      <small>${slots?esc(slot||'—'):esc(j.workflow||'')}</small></article>`;
  }
  function paint(reset=false) {
    if(replay.active()) return;
    const current=qcStart(shift)===qcStart(shiftAt(live.now));
    const active=live.tasks||{};
    const lists={done:rows,active:active.items||[],pending:active.pending||[],near:live.nearby||[]};
    const counts={done:total,active:active.count,pending:active.pendingCount,near:lists.near.length};
    if(!current && state!=='done') state='done';
    const list=lists[state];
    const filtered=list.filter(r=>!category||kindOf(r.opModeStr||r.type)===category);
    jobList=state==='done'?filtered:[];
    const start=qcStart(shift),percent=t=>Math.min(100,Math.max(0,(t-start)/432000));
    const marker=state==='done'?filtered.map((r,i)=>{
      const t=qcStamp(r.oisCompletionTimeStr);
      return Number.isFinite(t)?`<button data-qc-jump="${i}" data-kind="${kindOf(r.opModeStr)}" style="left:${percent(t)}%" title="${timeText(t)} · ${esc(r.opModeStr)}"></button>`:'';
    }).join(''):'';
    const info=state==='done'?[notice,extra].filter(Boolean).join('　'):state==='near'?'65 米内停留满 30 秒的车辆，排队归属待确认':
      ({stale:'指令已过期',loading:'读取指令中…',disabled:'未启用指令查询',unavailable:'指令暂不可用',unconfirmed:'执行状态待确认'})[active.state]||
      (counts[state]>list.length?`共 ${counts[state]} 条，当前显示 ${list.length} 条`:'实时指令');
    const old=dock.querySelector('.hq-items');
    const scroll=reset?0:old?.scrollLeft||0;
    const slide=yard && filtered.length>1;
    if(reset) taskIndex=0;
    chooseTask=null;
    const sum=yard&&current&&total!=null&&active.count!=null&&active.pendingCount!=null?
      total+active.count+active.pendingCount:null;
    const ratio=yard?(sum?Math.round(total*100/sum):null):counts[state]?Math.round(filtered.length*100/counts[state]):0;
    dock.innerHTML=`<div class="hq-bar"><div>任务类别 <meter min="0" max="100" value="${ratio||0}"></meter>
      ${yard?`<b title="已完成 ÷（已完成＋执行中＋待执行）">${ratio==null?'—':ratio+'%'}　${sum==null?'已完成':'总任务'} ${sum??total??'—'}</b>`:`<b>${filtered.length} / ${counts[state]??'—'}</b>`}</div>
      <div><button data-qc-shift="-1" aria-label="上一工班">${hdtIcon('left')}</button><button data-qc-shift="0" title="回到当前工班">${hdtIcon('calendar')}${shift.date}　${shift.shift==='day'?'白班':'夜班'}</button>
      <button data-qc-shift="1" aria-label="下一工班" ${current?'disabled':''}>${hdtIcon('right')}</button></div>
      <div><button data-qc-opt="slots" aria-pressed="${slots}">任务箱位</button><button data-qc-opt="duration" aria-pressed="${duration}" title="从指令生成到完成" ${state==='done'?'':'disabled'}>任务耗时</button></div></div>
      <div class="hq-body"><div class="hq-types">${(yard?rtgKinds:qcKinds).map(k=>`<button data-qc-kind="${k}" data-kind="${k}" aria-pressed="${category===k}" ${state==='near'?'disabled':''}>
      <b>${state==='near'?'—':list.filter(r=>kindOf(r.opModeStr||r.type)===k).length}</b>${k}</button>`).join('')}</div>
      <div class="hq-states">${Object.entries(qcStates).map(([k,v])=>`<button data-qc-state="${k}" aria-pressed="${state===k}" ${!current&&k!=='done'?'disabled':''}>${v} <b>${current||k==='done'?counts[k]??'—':'—'}</b></button>`).join('')}</div>
      <div class="hq-track"><div class="hq-hours">${Array.from({length:7},(_,i)=>`<span style="visibility:${current && Math.abs(percent(live.now)-100*i/6)<4?'hidden':'visible'}">${timeText(start+i*7200000).slice(0,5)}</span>`).join('')}</div>
      <div class="hq-axis">${marker}${current?`<i data-now="${timeText(live.now).slice(0,5)}" style="left:${percent(live.now)}%;--label-x:${percent(live.now)<3?'0%':percent(live.now)>97?'-100%':'-50%'}"></i>`:''}</div>
      ${slide?'<div class="hr-slider"><button data-task-prev aria-label="上一任务">‹</button>':''}
      <div class="hq-items">${filtered.map(state==='done'?(yard?(r,i)=>rtgJob(r,i,slots,duration):doneCard):liveCard).join('')||'<p>当前分组暂无记录</p>'}</div>
      ${slide?'<button data-task-next aria-label="下一任务">›</button></div>':''}</div></div>
      <footer><small>${esc(info)}</small><div>${yard?'<button data-mode-tab="queue">指令队列</button><button data-mode-tab="wait">等待时间</button><button data-mode-tab="fuel">工班油耗</button>':''}<button data-mode-tab="motion">设备统计</button><button data-mode-tab="usage">分时使用</button>
      <button data-mode-tab="stats">效率统计</button><button data-expand>作业明细 ↗</button></div></footer>`;
    if(root.classList.contains('hd-touch') && state==='done' && filtered.length>1) {
      const jump=document.createElement('select');
      jump.className='hq-jump';
      jump.setAttribute('aria-label','按时间定位桥机任务');
      jump.add(new Option('按时间选任务',''));
      for(const [i,row] of filtered.entries()) {
        const time=qcStamp(row.oisCompletionTimeStr);
        jump.add(new Option([Number.isFinite(time)?timeText(time):'时间未知',row.opModeStr,row.oisCntrNo||row.truck]
          .filter(Boolean).join(' · '),String(i)));
      }
      jump.onchange=()=>{
        if(jump.value==='') return;
        const index=Number(jump.value);
        jump.value='';
        if(chooseTask) chooseTask(index);
        else {
          dock.querySelector('[data-qc-index][aria-current]')?.removeAttribute('aria-current');
          const card=dock.querySelector('[data-qc-index="'+index+'"]');
          card?.setAttribute('aria-current','true');
          card?.scrollIntoView({block:'nearest',inline:'center'});
        }
      };
      dock.querySelector('.hq-bar meter').replaceWith(jump);
    }
    if(slide) chooseTask=rtgSlider(dock.querySelector('.hr-slider'),taskIndex,i=>{
      taskIndex=i;
      dock.querySelector('[data-qc-jump][aria-current]')?.removeAttribute('aria-current');
      dock.querySelector('[data-qc-jump="'+i+'"]')?.setAttribute('aria-current','true');
    });
    else dock.querySelector('.hq-items').scrollLeft=scroll;
  }
  async function load(reset) {
    clearTimeout(timer);
    controller?.abort();
    const signal=(controller=new AbortController()).signal;
    const params={machine:live.name,...shift};
    if(reset) {
      rows=[];moves.clear();total=null;category='';state='done';signature='';
      notice='正在查询工班作业…';extra='';
      paint(true);
    }
    try {
      const result=await query({hdt:yard?'rtg':'qc',...params},signal);
      if(signal.aborted) return;
      rows=result.rows;
      total=result.total;
      notice=`已确认 ${total} 条 · ${timeText(result.at)}${result.partial?' · 仅统计已载入明细':''}`;
      extra=!yard&&rows.length?'正在关联集卡、箱位和耗时…':'';
      paint();
      if(!yard&&rows.length) {
        try {
          const details=await query({hdt:'qcMoves',...params},signal);
          if(signal.aborted) return;
          moves=new Map(details.rows.map(m=>[m.id,m]));
          extra=details.partial?'指令明细部分载入':'';
        } catch {if(!signal.aborted) extra='指令明细暂不可用';}
      }
    } catch(error) {if(!signal.aborted) notice=(rows.length?'保留上次记录 · ':'')+error.message;}
    if(!signal.aborted) {
      paint();
      timer=setTimeout(()=>load(false),60000);
    }
  }
  function leave() {
    if(!live) return;
    replay.close();
    controller?.abort();
    clearTimeout(timer);
    live=previous=null;
    root.classList.remove('hd-qc','hd-rtg');
    layer.hidden=true;
    rows=[]; moves.clear();
  }
  return {
    leave,
    target(){manual=false;},
    manual(){replay.close(true);manual=true;mark.hidden=true;},
    exitReplay(){replay.close(true);},
    replaying:replay.active,
    update(data) {
      const fresh=live?.key!==data.key;
      if(!fresh && replay.active()) {live=data;return;}
      if(fresh) replay.close();
      const advance=!fresh && qcStart(shift)===qcStart(shiftAt(live.now)) && qcStart(shift)!==qcStart(shiftAt(data.now));
      live=data;
      if(fresh) {
        yard=data.model==='RTG';
        const title=yard?'场桥':'岸桥';
        root.classList.toggle('hd-rtg',yard);
        $('[data-qc-follow]').title='重新俯视'+title;
        $('[data-qc-close]').setAttribute('aria-label','关闭'+title+'信息');
        $('[data-qc-fold]').setAttribute('aria-label','折叠'+title+'信息');
        previous=null;
        root.classList.add('hd-qc');
        layer.hidden=false;
        $('.hq-info section').hidden=false;
        $('[data-qc-fold]').setAttribute('aria-expanded','true');
        manual=slots=duration=false;
      }
      side();
      if(fresh||advance) {
        shift=advance||reportShift.shift==='full'?shiftAt(data.now):{...reportShift};
        Object.assign(reportShift,shift);
        load(true);
      } else {
        const key=JSON.stringify([data.tasks,data.nearby,Math.floor(data.now/60000)]);
        if(signature!==key) {signature=key;paint();}
      }
    },
    click(d) {
      if(!live) return false;
      if(d.rtgJob!=null && yard && jobList[d.rtgJob]?.canReplay===true) {
        controller?.abort();clearTimeout(timer);
        mark.hidden=true;
        replay.open(live,shift,jobList[d.rtgJob]);
      } else if(d.rtgBack!=null) replay.close(true);
      else if(d.rtgAt!=null) replay.seek(+d.rtgAt);
      else if(d.qcClose!=null) {replay.close();follow('overview');}
      else if(d.qcFollow!=null) {replay.close(true);manual=false;follow(live.key);}
      else if(d.qcFold!=null) {
        const el=$('.hq-info section');
        el.hidden=!el.hidden;
        $('[data-qc-fold]').setAttribute('aria-expanded',String(!el.hidden));
      } else if(d.qcShift!=null) {
        shift=Number(d.qcShift)?shiftAt(qcStart(shift)+Number(d.qcShift)*43200000):shiftAt(live.now);
        Object.assign(reportShift,shift);
        load(true);
      } else if(d.qcKind) {category=category===d.qcKind?'':d.qcKind;paint(true);}
      else if(d.qcState) {category='';state=d.qcState;paint(true);}
      else if(d.qcOpt) {
        if(d.qcOpt==='slots') slots=!slots;
        else duration=!duration;
        paint();
      } else if(d.qcJump!=null) {
        const el=dock.querySelector('[data-qc-index="'+d.qcJump+'"]');
        if(chooseTask) chooseTask(+d.qcJump);
        else el?.scrollIntoView({inline:'center',block:'nearest'});
        el?.focus({preventScroll:true});
      } else return false;
      return true;
    }
  };
}
