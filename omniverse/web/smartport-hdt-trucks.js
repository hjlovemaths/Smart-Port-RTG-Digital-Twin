import {aivBattery,hdtIcon} from './smartport-hdt-art.js?v=2';
import {basemap,esc,query,secondsText,timeText} from './smartport-hdt-analysis.js?v=2';
import {installEta} from './smartport-hdt-eta.js?v=2';

const tripColors=['#ef5154','#ff843a','#87d859','#478bff','#25d4eb'];
const planColor='#428cff';
const tripColor=speed=>tripColors[speed<10?0:speed<20?1:speed<35?2:speed<40?3:4];
const jobName=value=>String(({LOAD:'装船',DSCH:'卸船','02':'提箱',2:'提箱',16:'进箱',61:'转堆提箱',62:'转堆进箱',63:'翻箱',64:'翻箱'})[value]||value||'未分类');
const jobColor=type=>type.startsWith('装船')?'#4bdfbf':type.startsWith('卸船')?'#77b3ff':'#f3c373';
const minutesText=n=>n>=3600?secondsText(Math.round(n)):secondsText(Math.round(n)).slice(3);
const truckShiftStart=s=>Date.parse(s.date+(s.shift==='day'?'T08:00:00':'T20:00:00')+'+08:00');
const tripModes={road:'道路耗时',stop:'停车点',drive:'驾驶模式'};
function truckIcon(name) {
  return hdtIcon(({pin:'flag',chart:'route'})[name]||name);
}

// The speed belongs to the interval ending at this point. A lost fix, jump
// or change of task never becomes a straight line across the port.
function truckIntervals(points) {
  const spans=[];
  for(let i=1;i<points.length;i++) {
    const a=points[i-1], b=points[i], seconds=(b.at-a.at)/1000;
    if(seconds<=0 || seconds>20 || !Number.isFinite(b.speed)) continue;
    const distance=Math.hypot(b.x-a.x,b.y-a.y);
    if(distance>=25*seconds) continue;
    spans.push({a,b,seconds,distance,stopped:distance<.08*seconds,road:b.road||a.road||'未知道路',mode:b.mode??a.mode});
  }
  return spans;
}

function truckSegments(spans,mode) {
  const groups=[];
  for(const span of spans) {
    const name=mode==='drive'?(span.mode==null?'未上报':'模式 '+span.mode):
      mode==='stop'?(span.stopped?'停车 · '+span.road:'行驶'):span.road;
    let group=groups.at(-1);
    if(group?.name!==name || group.end!==span.a.at) {
      group={name,start:span.a.at,seconds:0,distance:0,stopped:span.stopped,mode:span.mode};
      groups.push(group);
    }
    group.end=span.b.at;
    group.seconds+=span.seconds;
    group.distance+=span.distance;
    group.speed=group.distance*3.6/group.seconds;
    group.color=mode==='stop'?(group.stopped?tripColors[0]:tripColors[2]):
      mode==='drive'?(group.mode==null?'#98a1ac':tripColors[2+String(group.mode).charCodeAt(0)%3]):tripColor(group.speed);
    span.group=group;
  }
  return groups;
}

function truckJobs(samples,live,history,arrival) {
  const jobs=new Map();
  for(const p of samples) {
    if(!p.task) continue;
    const id=String(p.task);
    if(!jobs.has(id)) jobs.set(id,{id,points:[],start:p.at});
    const job=jobs.get(id);
    job.points.push(p);
    if(p.type) job.type=jobName(p.type);
    if(p.target) job.target=p.target;
  }
  for(const row of history) {
    const id=String(row.id);
    const points=jobs.get(id)?.points||[];
    const start=row.start||row.end;
    const end=row.legEnd||row.end;
    jobs.set(id,{...row,id,points,start,history:true,completionOnly:!row.start,
      stage:row.leg==='1'?'空车':row.leg==='2'?'重车':'已执行',
      type:jobName(row.type),seconds:end && row.start?(end-start)/1000:0});
  }
  if(live) {
    const info=live.info||{}, tasks=live.tasks||{};
    const items=['active','unconfirmed'].includes(tasks.state)?[...(tasks.items||[])]:[];
    if(info.taskId && !items.some(j=>j.id===info.taskId) && info.trackingState!=='held')
      items.push({id:info.taskId,type:info.taskType,stage:'车辆上报'});
    items.forEach((item,i)=>{
      const id=String(item.id||'@'+i);
      if(jobs.get(id)?.history) return;
      const job=jobs.get(id)||{points:[],start:live.now};
      Object.assign(job,item,{active:true,type:jobName(item.type||job.type||info.taskType),
        target:item.target||item.to||job.target});
      jobs.set(id,job);
    });
  }
  if(arrival && !jobs.get(arrival.id)?.history) {
    const prior=jobs.get(arrival.id)||{points:[]};
    jobs.set(arrival.id,{...prior,...arrival,type:jobName(arrival.type),target:arrival.target||prior.target,
      active:true,eta:true,seconds:Math.max(0,(live.now-arrival.start)/1000)});
  }
  return [...jobs].map(([key,j])=>({...j,key,type:j.type||'未分类',
    seconds:j.seconds??truckIntervals(j.points).reduce((n,s)=>n+s.seconds,0)}))
    .sort((a,b)=>a.start-b.start||a.key.localeCompare(b.key));
}

function truckLeg(job) {
  return job.type+(job.leg==='1'?'一':job.leg==='2'?'二':'');
}

function truckCycles(jobs) {
  const pairs=new Map();
  for(const j of jobs) {
    if(!j.pair || !j.end || !['装船','卸船'].includes(j.type)) continue;
    const key=j.type+j.pair;
    if(!pairs.has(key)) pairs.set(key,new Set());
    pairs.get(key).add(j.leg);
  }
  return [...pairs.values()].filter(legs=>legs.has('1') && legs.has('2')).length;
}

function etaMapMarker(position,path) {
  // The first plan point is a projection. The live fix can be off the lane
  // or already ahead of it, so the connector is not a travel direction.
  for(let i=1;i<path.length;i++) {
    const [x,y]=path[i], dx=x-path[i-1][0], dy=y-path[i-1][1];
    if(Math.hypot(dx,dy)<.05) continue;
    // The live fix refreshes more often than the plan. Advance past a turn
    // when the truck has crossed the end of this segment.
    if(i<path.length-1 && (position.x-x)*dx+(position.y-y)*dy>=0) continue;
    return {...position,heading:Math.atan2(dx,dy)*180/Math.PI};
  }
  return position;
}

function truckMap(canvas,map,points,spans,marker,view) {
  const w=canvas.clientWidth,h=canvas.clientHeight;
  if(!w || !h) return;
  const ratio=Math.min(2,devicePixelRatio||1);
  const width=Math.round(w*ratio),height=Math.round(h*ratio);
  if(canvas.width!==width || canvas.height!==height) {
    canvas.width=width;
    canvas.height=height;
  }
  const ctx=canvas.getContext('2d');
  ctx.setTransform(ratio,0,0,ratio,0,0);
  const plan=view==='plan',route=view==='route'||plan;
  // A replay only moves the pointer. Reuse the fitted road network and route
  // until the task, render mode, map or canvas dimensions change.
  const cached=canvas.routeLayer;
  if(route && cached && cached.spans===spans && cached.map===map && cached.w===w && cached.h===h && cached.ratio===ratio) {
    ctx.drawImage(cached.image,0,0,w,h);
    truckPointer(ctx,cached.x,cached.y,marker,true);
    return;
  }
  canvas.routeLayer=null;
  ctx.fillStyle='#0b1c2b';
  ctx.fillRect(0,0,w,h);
  if(!points.length) return;
  const xs=points.map(p=>p.x),ys=points.map(p=>p.y);
  const x0=Math.min(...xs),x1=Math.max(...xs),y0=Math.min(...ys),y1=Math.max(...ys);
  // Keep the endpoint, live marker and direction arrow clear of the scale
  // and north indicator, including when the whole route runs diagonally.
  const margin=Math.min(30,h*.23);
  const k=view==='live'?w/240:Math.max(.01,Math.min((w-64)/Math.max(90,x1-x0),(h-2*margin)/Math.max(75,y1-y0)));
  const x=v=>w/2+(v-(x0+x1)/2)*k, y=v=>h/2-(v-(y0+y1)/2)*k;
  if(map) {
    const [left,bottom,right,top]=map.bounds;
    ctx.save();
    ctx.translate(x(left),y(top));
    ctx.scale(k*(right-left)/10000,k*(top-bottom)/10000);
    const colors={land:'#162d40',quay:'#263f55',bridge:'#44647b',road:'#405e76',structure:'#20384c',
      'marking-white':'#64849a','marking-yellow':'#9b9170','quay-rail':'#496077'};
    for(const [kind,path] of map.layers) {
      ctx.fillStyle=colors[kind]||'#535b60';
      ctx.fill(path,'evenodd');
    }
    ctx.restore();
  }
  function dot(p,color,size) {
    ctx.beginPath();ctx.arc(x(p.x),y(p.y),size,0,Math.PI*2);
    ctx.fillStyle=color;ctx.fill();ctx.strokeStyle='#fff';ctx.lineWidth=2;ctx.stroke();
  }
  ctx.lineCap='round';
  let gap=0;
  for(const s of plan?[]:spans) {
    const ax=x(s.a.x),ay=y(s.a.y),bx=x(s.b.x),by=y(s.b.y);
    ctx.beginPath();ctx.moveTo(ax,ay);ctx.lineTo(bx,by);
    ctx.strokeStyle=s.group.color;ctx.lineWidth=route?3.5:5;ctx.stroke();
    gap+=Math.hypot(bx-ax,by-ay);
    if(!s.stopped && gap>(route?34:55)) {
      ctx.save();
      ctx.translate((ax+bx)/2,(ay+by)/2);
      ctx.rotate(Math.atan2(by-ay,bx-ax));
      if(route) ctx.scale(.74,.74);
      ctx.beginPath();ctx.moveTo(-4,-4);ctx.lineTo(2,0);ctx.lineTo(-4,4);
      ctx.strokeStyle='white';ctx.lineWidth=2;ctx.stroke();
      ctx.restore();
      gap=0;
    }
  }
  if(view==='eta' || plan) {
    // Match the IECS global plan. Stroke once to avoid darker overlaps at joins.
    ctx.save();
    ctx.lineJoin='round';
    ctx.strokeStyle=planColor;
    ctx.lineWidth=3.5;
    ctx.beginPath();
    if(plan) {
      let previous;
      for(const {a,b} of spans) {
        if(a!==previous) ctx.moveTo(x(a.x),y(a.y));
        ctx.lineTo(x(b.x),y(b.y));
        previous=b;
      }
    } else {
      ctx.moveTo(x(points[0].x),y(points[0].y));
      for(let i=1;i<points.length;i++) ctx.lineTo(x(points[i].x),y(points[i].y));
    }
    ctx.save();
    ctx.globalAlpha=.25;
    ctx.lineWidth=8;
    ctx.stroke();
    ctx.restore();
    ctx.stroke();
    ctx.restore();

  }
  // Fit a measured scale to the same ENU transform as the roads.
  const metres=[1,2,5,10,20,50,100,200,500,1000].filter(n=>n*k<=w*.2).at(-1);
  if(metres && h>=130) {
    const len=Math.round(metres*k);
    ctx.save();
    ctx.fillStyle='#071421da';
    ctx.fillRect(7,h-25,len+14,19);
    ctx.strokeStyle='#daedff';ctx.lineWidth=1;
    ctx.beginPath();ctx.moveTo(14,h-13);ctx.lineTo(14,h-10);ctx.lineTo(14+len,h-10);ctx.lineTo(14+len,h-13);ctx.stroke();
    ctx.font='10px "Segoe UI", sans-serif';ctx.fillStyle='#e2f3ff';ctx.textAlign='center';
    ctx.fillText(metres+' m',14+len/2,h-14);ctx.restore();
  }
  if(view==='eta') dot(points.at(-1),'#ff5258',5);
  if(route) {
    if(!plan) for(const s of spans) if(s.stopped && s.a.at===s.group.start) dot(s.a,'#ff714f',3);
    dot(points[0],'#21d88b',5);
    dot(points.at(-1),'#ff6261',5);
    const image=document.createElement('canvas');
    image.width=width;
    image.height=height;
    image.getContext('2d').drawImage(canvas,0,0);
    canvas.routeLayer={image,x,y,w,h,ratio,spans,map};
  }
  truckPointer(ctx,x,y,marker,route);
}

function truckPointer(ctx,x,y,marker,route) {
  if(marker) {
    ctx.save();
    ctx.translate(x(marker.x),y(marker.y));
    ctx.rotate((marker.heading||0)*Math.PI/180);
    if(route) ctx.scale(.78,.78);
    ctx.beginPath();ctx.arc(0,0,17,0,Math.PI*2);
    ctx.fillStyle='#208bff44';ctx.fill();ctx.strokeStyle='#79c1ff99';ctx.lineWidth=1;ctx.stroke();
    ctx.shadowColor='#061d35';ctx.shadowBlur=5;
    ctx.fillStyle='#fff';ctx.strokeStyle='#298cff';ctx.lineWidth=2;
    const arrow=new Path2D('M0 -14 L10 10 L0 6 L-10 10 Z');
    ctx.fill(arrow);ctx.stroke(arrow);
    ctx.restore();
  }
}

function truckOverview(jobs,shift,now,filter,options,notice,hasTrack) {
  const start=truckShiftStart(shift), pct=t=>Math.max(0,Math.min(100,(t-start)/432000));
  const inShift=now>=start && now<start+43200000;
  const counts=new Map(jobs.length?[['装船',0],['卸船',0]]:[]);
  for(const j of jobs) counts.set(j.type,(counts.get(j.type)||0)+1);
  const cards=jobs.map((j,i)=>{
    const target=options.slot && (j.target||j.from);
    const label=target?(j.target?'任务箱位':'起始位置'):j.box?'箱号':'任务编号';
    const text=target && /^[A-Z0-9]{2}\d{2}[1-9][1-9]$/.test(target)?
      target.slice(0,2)+'堆 '+target.slice(2,4)+'贝 '+target[4]+'排 '+target[5]+'层':target||j.box||j.id;
    const status=j.active?'当前':j.history?(j.completionOnly?'完成时间':!j.end?'缺完成时间':'已执行'):'采样';
    return filter && j.type!==filter?'':`<button class="ht-task" data-trip="${i}" data-state="${j.eta?'eta':j.active?'active':'record'}" style="--job:${jobColor(j.type)}" title="${esc(j.id)} · ${esc(j.box||status)}">
      <span><time>${timeText(j.start)}</time><small>${j.eta?'<em class="he-link">在途 · ETA ›</em>':options.duration && j.seconds?truckIcon('clock')+minutesText(j.seconds):status}</small></span>
      <strong>${esc(truckLeg(j))}<small>${esc(j.stage||j.workflow||'')}</small></strong>
      <span class="ht-inset"><small>${label}${j.size?' · '+esc(j.size)+' 尺':''}</small>
      <b title="${esc(text)}">${esc(text||'未上报')}</b></span></button>`;
  }).join('');
  const cycles=jobs.some(j=>j.history)?`　<b>${truckCycles(jobs)}</b> 装卸圈`:'';
  return `<aside class="ht-groups"><button data-category="" aria-pressed="${!filter}" title="同一关联号的空车和重车装卸任务均已完成计一圈">
    ${jobs.length?`<b>${jobs.length}</b> 总任务${cycles}`:'任务类别　总任务　总圈数'}</button>
    <div>${[...counts].map(([label,n])=>`<button data-category="${esc(label)}" aria-pressed="${filter===label}" style="--job:${jobColor(label)}">
      <b>${n}</b>${esc(label)}<span>›</span></button>`).join('')}</div></aside>
    <section class="ht-work"><header><span>${esc(notice)}</span>
      <div class="ht-shift"><button aria-label="上一工班" data-truck-shift="-1">${hdtIcon('left')}</button>
        <button data-truck-shift="0" title="返回当前工班">${hdtIcon('calendar')}<b>${shift.date}　${shift.shift==='day'?'白班':'夜班'}</b></button>
        <button aria-label="下一工班" data-truck-shift="1" ${start+43200000>now?'disabled':''}>${hdtIcon('right')}</button></div>
      <label><input type="checkbox" data-trip-option="slot" ${options.slot?'checked':''}>任务箱位</label>
      <label><input type="checkbox" data-trip-option="duration" ${options.duration?'checked':''}>任务耗时</label>
      <div class="ht-pager"><button data-page-trips="-1" aria-label="查看较早任务">${hdtIcon('left')}</button><button data-page-trips="1" aria-label="查看较晚任务">${hdtIcon('right')}</button></div></header>
      <div class="ht-axis">${Array.from({length:7},(_,i)=>inShift && Math.abs(i/6*100-pct(now))<5?'':
        `<span style="left:${i/6*100}%">${timeText(start+i*7200000).slice(0,5)}</span>`).join('')}
        ${jobs.map((j,i)=>`<button style="left:${pct(j.start)}%;width:${pct(j.start+j.seconds*1000)-pct(j.start)}%;background:${jobColor(j.type)}"
          title="${esc(truckLeg(j))} · ${timeText(j.start)}" data-trip="${i}"></button>`).join('')}
        ${inShift?`<b style="left:${pct(now)}%">${timeText(now).slice(0,5)}</b>`:''}</div>
      <div class="ht-cards">${cards||`<p>${filter?'该类别暂无记录':'该工班暂无带任务号的记录'}　
        ${hasTrack?'<button data-truck-chart>查看工班轨迹 ›</button>':''}</p>`}</div>
    </section>`;
}

function truckDetail(job,spans,groups,mode,route) {
  const estimate=['plan','track'].includes(route?.source);
  const planned=route?.source==='plan';
  const estimateLabel=route?.partialPlan?'IECS 规划线路未覆盖目标贝位 · 仅演示已取得路段，按里程估时':
    (planned?'IECS 规划线路演示':'IECS 行驶轨迹')+' · 无逐点时间，按里程估时';
  const distance=spans.reduce((sum,s)=>sum+s.distance,0);
  const seconds=spans.reduce((sum,s)=>sum+s.seconds,0);
  const stat=(k,v)=>`<div>${k}<b>${v}</b></div>`;
  const stamp=t=>t?timeText(t):'—';
  const record=job.history?`<div class="ht-record">
    ${stat('车辆任务 ID',esc(job.id))}${stat('箱号',esc(job.box||'—'))}${stat('任务箱位',esc(job.target||'—'))}
    ${stat('调度时间',stamp(job.dispatched))}${stat('发车时间',stamp(job.departed?job.start:null))}
    ${stat('完成时间',stamp(job.end))}</div>`:'';
  const noTrack=job.history?`<div class="ht-no-track">${record}<small>${route?.loading?'正在查询历史轨迹…':
    route?.failed?'轨迹查询失败且无可用采样，无法回放。':'没有连续定位或可用规划线路，无法回放轨迹。'}</small></div>`:
    `<p>${esc(job.stage||'暂无连续定位采样')}　${esc(job.from||'')} ${job.target?'→ '+esc(job.target):''}</p>`;
  const legend=mode==='road'?`速度 (km/h) <div class="ht-scale">${tripColors.map((c,i)=>
    `<span style="border-color:${c}">${[0,10,20,35,'40+'][i]}</span>`).join('')}</div>`:
    mode==='stop'?'红色为停车，绿色为行驶':'车辆上报的驾驶模式';
  return `<aside class="ht-summary"><button data-truck-back>${hdtIcon('left')}任务详情</button>
    <section>${stat('任务类型',`<em style="color:${jobColor(job.type)}">${esc(truckLeg(job))}</em>`)}
      ${job.history?stat(job.legEnd?'分段估时':'任务耗时',job.seconds?minutesText(job.seconds):'—'):stat('规划路径里程','—')}
      ${stat(planned?'规划里程':'轨迹里程',spans.length?(distance/1000).toFixed(2)+' km':'—')}
      ${stat(estimate?'分段计时':'采样耗时',estimate?'按里程估算':spans.length?minutesText(seconds):'—')}
      <small>${esc(job.target||job.id||job.stage||'本次会话')}</small></section></aside>
    <section class="ht-work"><header><span>${estimate?estimateLabel:!groups.length && job.history?'IECS · 车辆指令履历':legend}</span>${groups.length && !estimate?'渲染模式':''}
      ${groups.length && !estimate?Object.entries(tripModes).map(([k,label])=>`<button data-trip-mode="${k}" aria-pressed="${k===mode}">${label}</button>`).join(''):''}</header>
      ${groups.length?record:''}
      <div class="ht-route">${!groups.length?noTrack:
        `<div class="ht-end">${truckIcon('clock')}<b>起点</b><small>${timeText(groups[0].start)}</small></div>`+
        groups.map((g,i)=>`<button data-segment="${i}" style="--segment:${g.color};flex-grow:${g.seconds}"
          title="${esc(g.name)} · ${timeText(g.start)} · ${estimate?'估算 ':''}${g.speed.toFixed(1)} km/h">
          <b>${esc(g.name)}</b><i></i><span>${estimate?'约 ':''}${minutesText(g.seconds)}</span></button>`).join('')+
        `<div class="ht-end">${truckIcon('pin')}<b>${route?.partialPlan?'路段末端':job.active?'当前位置':'终点'}</b><small>${timeText(groups.at(-1).end)}</small></div>`}
      </div></section>`;
}

function truckDurations(samples) {
  const spans=truckIntervals(samples);
  const values={装载:0,空车:0,停车:0,未知:0};
  for(const s of spans) values[s.stopped?'停车':s.b.load==null?'未知':s.b.load?'装载':'空车']+=s.seconds;
  const total=Object.values(values).reduce((sum,t)=>sum+t,0);
  const rows=Object.entries(values).filter(([k,v])=>k!=='未知'||v);
  return `<div title="本工班有效定位采样"><b>${secondsText(total||null)}</b>采样时长</div><section>
    <div>${rows.map(([label])=>`<span>${label}</span>`).join('')}</div>
    <div class="ht-bar">${rows.map(([,value])=>`<i style="flex:${value}"></i>`).join('')}</div>
    <div>${rows.map(([,value])=>`<span>${total?secondsText(value):'—'}</span>`).join('')}</div>
  </section>`;
}

export function installTrucks(root,dock,shiftAt,follow,video) {
  const overlay=document.createElement('div');
  overlay.className='ht-overlay';
  root.append(overlay);
  const node=s=>overlay.querySelector(s);
  let manual=false;
  function positionTarget() {
    const mark=node('.ht-target');
    if(!mark) return;
    const bounds=live?.truckBounds,r=video?.getBoundingClientRect();
    mark.hidden=manual || started || !bounds || !r?.width || !r.height;
    if(mark.hidden) return;
    const vw=video.videoWidth||1920,vh=video.videoHeight||1080;
    const scale=Math.min(r.width/vw,r.height/vh),w=vw*scale,h=vh*scale;
    const [x0,y0,x1,y1]=bounds;
    Object.assign(mark.style,{left:r.left+(r.width-w)/2+x0*w+'px',top:r.top+(r.height-h)/2+y0*h+'px',
      width:(x1-x0)*w+'px',height:(y1-y0)*h+'px'});
  }
  let live,shift,map,controller,timer,selected,category,mode,options,notice,samples,jobs,scroll,signature;
  let history=[],historyTimer,historyNotice;
  let atLatest=true;
  function updatePager(row) {
    const controls=dock.querySelector('.ht-pager');
    if(!controls || !row?.isConnected) return;
    const end=row.scrollWidth-row.clientWidth;
    controls.hidden=end<2;
    controls.firstElementChild.disabled=row.scrollLeft<=1;
    controls.lastElementChild.disabled=row.scrollLeft>=end-1;
  }
  const cardSize=new ResizeObserver(entries=>{
    for(const {target} of entries) {
      if(atLatest && target.isConnected) target.scrollLeft=target.scrollWidth;
      updatePager(target);
    }
  });
  let spans=[],groups=[],points=[],index=0,playTimer,estimatedSpeed,mapFailed=false;
  const current=()=>truckShiftStart(shift)===truckShiftStart(shiftAt(live.now));
  // A live task list refresh must not remove the task being replayed.
  let replayJob=null;
  const activeJob=()=>replayJob || (selected==='*'?{type:'工班轨迹',points:samples}:jobs.find(j=>j.key===selected));
  const eta=installEta(dock,follow,()=>{
    if(!live) return;
    signature='';
    refreshJobs();
  });
  let route,trackRequest,playhead=0,rate=1,lastFrame=0,leaseTimer,threeD=false,started=false;
  let sequence=Promise.resolve(),seekTimer,cameraIssue=false,following=true;
  let zoomSteps=0,pendingView=null;
  const sourceLabel=()=>({plan:'规划演示 · 估时',track:'行驶轨迹 · 估时',timed:'IECS 定位',session:'会话定位'})[route?.source]||'会话定位';
  function drawRoute() {
    if(!selected || !points.length) return;
    while(index && points[index].at>playhead) index--;
    while(index+1<points.length && points[index+1].at<=playhead) index++;
    const p=points[index],next=points[index+1]||p;
    const valid=Number.isFinite(next.speed) && next.at>p.at && next.at-p.at<=20000;
    const t=valid?(playhead-p.at)/(next.at-p.at):0;
    const previous=points[index-1]||p;
    const heading=p.heading!=null?p.heading+(((next.heading??p.heading)-p.heading+540)%360-180)*t:
      Math.atan2(valid?next.x-p.x:p.x-previous.x,valid?next.y-p.y:p.y-previous.y)*180/Math.PI;
    const marker={x:p.x+t*(next.x-p.x),y:p.y+t*(next.y-p.y),heading};
    const mini=node('.ht-mini');
    mini.hidden=false;
    mini.setAttribute('aria-label','任务路线与回放位置');
    node('.ht-map-note').hidden=true;
    truckMap(mini,map,points,spans,marker,route?.source==='plan'?'plan':'route');
    if(started) {
      node('.ht-state').textContent=playTimer?'回放中':'已暂停';
      node('.ht-state').title=sourceLabel();
      node('.ht-state').classList.remove('ht-moving','ht-fault');
      node('.ht-speed b').textContent=valid?Math.round(next.speed):'—';
      node('.ht-compass').hidden=false;
      node('.ht-compass i').style.transform='rotate('+heading+'deg)';
      node('.ht-load').textContent=activeJob()?.leg==='2'?'重车任务':activeJob()?.leg==='1'?'空车任务':'载箱信息待核实';
      node('.ht-location').textContent=(!valid && next!==p?'定位中断':p.road||'道路未匹配')+' · '+timeText(playhead);
    }
    const range=node('[data-truck-seek]');
    range.value=String(Math.round(playhead));
    const duration=points.at(-1).at-points[0].at;
    range.style.setProperty('--played',duration?100*(playhead-points[0].at)/duration+'%':'0%');
    range.setAttribute('aria-valuetext',timeText(playhead));
    node('.ht-replay time').textContent=timeText(playhead);
    for(const button of dock.querySelectorAll('[data-segment]')) {
      const g=groups[button.dataset.segment];
      const active=playhead>=g.start && (playhead<g.end || playhead===g.end && index===points.length-1);
      if(active && !button.hasAttribute('data-at') && started) {
        const row=button.parentNode;
        if(button.offsetLeft-row.offsetLeft-row.scrollLeft+button.offsetWidth>row.clientWidth ||
           button.offsetLeft-row.offsetLeft<row.scrollLeft)
          row.scrollLeft=button.offsetLeft-row.offsetLeft-(row.clientWidth-button.offsetWidth)/2;
      }
      button.toggleAttribute('data-at',active);
      const progress=g.end>g.start?Math.max(0,Math.min(1,(playhead-g.start)/(g.end-g.start))):0;
      const filled=progress*100+'%';
      if(button.style.getPropertyValue('--progress')!==filled) button.style.setProperty('--progress',filled);
    }
  }
  function controls() {
    if(!live || !points.length) return;
    const range=node('[data-truck-seek]');
    range.min=String(points[0].at);
    range.max=String(points.at(-1).at);
    const planned=route?.source==='plan';
    node('.ht-replay').classList.toggle('ht-plan',planned);
    node('.ht-replay output').textContent=sourceLabel()+(cameraIssue?' · 跟车未连接，主视图实时显示':threeD?' · 仅显示本任务设备':'');
    node('.ht-replay span').textContent=playTimer?'暂停回放':started?'继续回放':planned?'开始规划演示':'开始任务回放';
    node('[data-truck-play] svg').outerHTML=hdtIcon(playTimer?'pause':'play');
    node('[data-truck-rate]').value=String(rate);
    node('[data-truck-exit]').hidden=!started;
    node('[data-truck-camera]').hidden=!route?.ticket;
    node('[data-truck-camera]').textContent=threeD&&following?'停止跟车':cameraIssue?'重试跟车':'三维跟车';
    node('[data-truck-camera]').title=threeD?'左键环绕，中键或 Shift+左键平移，滚轮缩放，Home 复位。停止跟车后仍可调镜头。':'跟随回放车辆';
    node('[data-truck-play]').title=route?.ticket && !started?'将使用共享三维视口跟随回放车辆':'播放或暂停';
    node('[data-truck-camera]').setAttribute('aria-pressed',String(threeD&&following));
    node('[data-truck-focus]').disabled=started;
    if(!started) vehicleCard();
    drawRoute();
  }
  function send(action,view) {
    if(!route?.ticket) return;
    const ref=route;
    const body=new URLSearchParams({replay:action,ticket:ref.ticket});
    if(!view) {
      body.set('at',Math.round(playhead));
      body.set('rate',playTimer?rate:0);
      body.set('follow',following?1:0);
    }
    sequence=sequence.then(async()=>{
      if(action!=='stop' && (!threeD || route!==ref)) return;
      if(view) {
        if(!view.reset && pendingView!==view) return;
        if(pendingView===view) pendingView=null;
        if(Object.keys(view).length===1 && view.zoom!=null) body.set('replay','zoom');
        for(const [key,value] of Object.entries(view)) body.set(key,value);
      }
      try {
        const response=await fetch('/api/port-monitor',{method:'POST',body,keepalive:action==='stop',
          signal:view?AbortSignal.timeout(2500):undefined});
        if(!response.ok) throw Error('三维视口不可用');
      } catch {
        if(action==='stop' || view || route!==ref || !threeD) return;
        clearInterval(playTimer);
        playTimer=null;
        threeD=false;
        cameraIssue=true;
        clearInterval(leaseTimer);
        controls();
      }
    });
  }
  function moveReplay(change) {
    if(!started) return false;
    if(!threeD || !change) return true;
    if(change.action==='reset') {
      pendingView=null;
      zoomSteps=0;
      send('camera',{reset:1});
      return true;
    }
    // Coalesce gestures behind the in-flight request without seeking, changing
    // the playback rate or losing the pan part of a two-finger pinch.
    const view=pendingView||{};
    if(change.zoom) {
      const next=Math.max(-18,Math.min(9,zoomSteps+change.zoom));
      if(next!==zoomSteps) view.zoom=zoomSteps=next;
    }
    for(const key of ['orbit_x','orbit_y','pan_x','pan_y']) {
      if(change[key]) view[key]=Math.max(-1000,Math.min(1000,(view[key]||0)+change[key]));
    }
    if(!pendingView && Object.keys(view).length) {
      pendingView=view;
      send('camera',view);
    }
    return true;
  }
  function camera(enable) {
    if(enable===threeD) return;
    clearInterval(leaseTimer);
    clearTimeout(seekTimer);
    threeD=enable;
    pendingView=null;
    zoomSteps=0;
    following=true;
    cameraIssue=false;
    send(enable?'start':'stop');
    if(enable) leaseTimer=setInterval(()=>send('sync'),3000);
  }
  function stop() {
    clearInterval(playTimer);
    playTimer=null;
    camera(false);
    cameraIssue=false;
    started=false;
    replayJob=null;
  }
  function exitReplay() {
    if(!started) return;
    stop();
    playhead=points[0]?.at||0;
    controls();
  }
  function pause() {
    clearInterval(playTimer);
    playTimer=null;
    if(threeD) send('sync');
    controls();
  }
  function seek(at) {
    if(!points.length) return;
    playhead=Math.max(points[0].at,Math.min(at,points.at(-1).at));
    lastFrame=performance.now();
    drawRoute();
    if(threeD) {
      clearTimeout(seekTimer);
      seekTimer=setTimeout(()=>send('sync'),100);
    }
  }
  function replay() {
    if(playTimer) return pause();
    if(!spans.length || !route?.ticket) return;
    const first=!started;
    if(first) replayJob=activeJob();
    started=true;
    positionTarget();
    if(playhead>=points.at(-1).at) playhead=points[0].at;
    lastFrame=performance.now();
    playTimer=setInterval(()=>{
      const now=performance.now();
      playhead=Math.min(points.at(-1).at,playhead+(now-lastFrame)*rate);
      lastFrame=now;
      if(playhead>=points.at(-1).at) {
        stop();
        controls();
      } else drawRoute();
    },100);
    if(first || !threeD) camera(true);
    else if(threeD) send('sync');
    controls();
  }
  function clearTrip() {
    eta.hide();
    trackRequest?.abort();
    stop();
    route=null;
    playhead=0;
    rate=1;
    index=0;
    points=[];
    spans=[];
    groups=[];
  }
  async function loadTrack(job) {
    const {signal}=trackRequest=new AbortController();
    const params={hdt:job.history?'truckTrack':'truckReplay',machine:live.name,task:job.id||'*',...shift};
    try {
      let data=await query(params,signal).catch(error=>{
        if(signal.aborted || !job.history || job.points.length<2) throw error;
        return null;
      });
      if(!signal.aborted && job.history && !data?.ticket && job.points.length>=2)
        data=await query({...params,hdt:'truckReplay'},signal);
      if(signal.aborted) return;
      route=Array.isArray(data.points)?data:{failed:true};
    } catch {
      if(signal.aborted) return;
      route={failed:true};
    }
    paint();
  }
  overlay.addEventListener('input',e=>{
    if(e.target.hasAttribute('data-truck-seek')) seek(Number(e.target.value));
    if(e.target.hasAttribute('data-truck-rate')) {
      rate=Number(e.target.value);
      if(threeD) send('sync');
    }
  });
  window.addEventListener('pagehide',exitReplay);
  window.addEventListener('pagehide',()=>eta.stop());
  window.addEventListener('pageshow',event=>{
    if(event.persisted && live && live.model!=='OTK' && current()) eta.start(live.name);
  });
  document.addEventListener('visibilitychange',()=>{if(document.hidden) exitReplay();});
  function paint(resetScroll=false) {
    cardSize.disconnect();
    node('[data-truck-eta]').hidden=live.model==='OTK'||!current();
    node('[data-truck-eta]').setAttribute('aria-pressed',String(eta.active));
    if(eta.active) {
      node('.ht-replay').hidden=true;
      node('[data-truck-list]').setAttribute('aria-pressed','false');
      node('[data-truck-chart]').setAttribute('aria-pressed','false');
      node('[data-truck-focus]').disabled=false;
      eta.paint();
      vehicleCard();
      return;
    }
    const job=activeJob();
    if(!job && selected) {clearTrip();selected='';}
    const scroller=dock.querySelector('.ht-route');
    const offset=scroller?.scrollLeft||0;
    const cards=dock.querySelector('.ht-cards');
    if(resetScroll) scroll=null;
    else if(cards) scroll=cards.scrollWidth-cards.clientWidth-cards.scrollLeft<2?null:cards.scrollLeft;
    if(job) {
      points=route?.points?.length?route.points:job.points;
      if(points.length) playhead=Math.max(points[0].at,Math.min(points.at(-1).at,playhead));
      index=Math.max(0,Math.min(points.length-1,index));
      spans=truckIntervals(points);
      groups=truckSegments(spans,mode);
      if(['plan','track'].includes(route?.source))
        for(const g of groups) g.color=route.source==='plan'?planColor:'#39c5ff';
      dock.innerHTML=truckDetail(job,spans,groups,mode,route);
      dock.querySelector('.ht-route').scrollLeft=offset;
    } else {
      stop();
      points=[];
      index=0;
      const hasTrack=truckIntervals(samples).length>0;
      node('[data-truck-chart]').disabled=!hasTrack;
      dock.innerHTML=truckOverview(jobs,shift,live.now,category,options,historyNotice||notice,hasTrack);
      const row=dock.querySelector('.ht-cards');
      if(root.classList.contains('hd-touch') && row.children.length>1) {
        const jump=document.createElement('select');
        jump.setAttribute('aria-label','按时间打开集卡任务');
        jump.className='ht-jump';
        jump.add(new Option('按时间选任务',''));
        for(const button of row.querySelectorAll('[data-trip]')) {
          const j=jobs[button.dataset.trip];
          jump.add(new Option([timeText(j.start),truckLeg(j),j.box||j.id].filter(Boolean).join(' · '),j.key));
        }
        jump.onchange=()=>{if(jump.value) showTrip(jump.value);};
        dock.querySelector('.ht-groups>button').after(jump);
      }
      atLatest=scroll==null;
      row.scrollLeft=scroll??row.scrollWidth;
      row.onscroll=()=>{atLatest=row.scrollWidth-row.clientWidth-row.scrollLeft<2;updatePager(row);};
      updatePager(row);
      cardSize.observe(row);
    }
    node('.ht-replay').hidden=!spans.length||!job||!route?.ticket;
    node('[data-truck-focus]').disabled=started;
    node('[data-truck-list]').setAttribute('aria-pressed',String(selected!=='*'));
    node('[data-truck-chart]').setAttribute('aria-pressed',String(selected==='*'));
    if(points.length) controls();
    else vehicleCard();
  }

  function refreshJobs(resetScroll=false) {
    const key=JSON.stringify([notice,historyNotice,Math.floor(live.now/60000),samples.length,samples[0]?.at,samples.at(-1)?.at,
      current() && [live.info?.taskId,live.info?.taskType,live.info?.trackingState,live.tasks?.state,live.tasks?.items]]);
    if(key===signature) return;
    signature=key;
    jobs=truckJobs(samples,current()?live:null,history,current()?eta.job:null);
    node('.ht-time').innerHTML=truckDurations(samples);
    paint(resetScroll);
  }
  async function load(signal) {
    const params={hdt:'truck',vehicle:live.key,...shift,cursor:samples.at(-1)?.at||0};
    try {
      const data=await query(params,signal);
      if(signal.aborted) return;
      if(!Array.isArray(data.samples)) throw Error('未取得车辆采样');
      samples=samples.filter(p=>p.at>=data.first).concat(data.samples);
      notice=samples.length?'会话采样 · '+timeText(samples[0].at)+' 起':'本工班暂无采样';
    } catch(error) {
      if(signal.aborted) return;
      notice=error.message||'采样读取失败';
    }
    refreshJobs();
    vehicleCard();
    if(current()) timer=setTimeout(()=>load(signal),10000);
  }
  async function loadHistory(signal) {
    let retry=false;
    try {
      const data=await query({hdt:'truckJobs',machine:live.name,...shift},signal);
      if(signal.aborted) return;
      if(!Array.isArray(data.rows)) throw Error('车辆履历格式异常');
      retry=!!data.partial;
      if(retry && history.length) {
        const retained=new Map(history.map(row=>[row.id,row]));
        for(const row of data.rows) retained.set(row.id,row);
        history=[...retained.values()];
      } else history=data.rows;
      historyNotice=`IECS · ${history.length} 条已执行${retry?' · 部分数据':''}`;
    } catch(error) {
      if(signal.aborted) return;
      retry=true;
      historyNotice=history.length?'IECS 暂不可用 · 上次履历':'IECS 暂不可用 · 仅会话数据';
    }
    signature='';
    refreshJobs();
    if(current() || retry) historyTimer=setTimeout(()=>loadHistory(signal),60000);
  }
  function switchShift(next) {
    eta.stop();
    clearTimeout(timer);
    clearTimeout(historyTimer);
    controller?.abort();
    clearTrip();
    controller=new AbortController();
    shift=next;
    category=selected=signature='';
    samples=[];
    history=[];
    historyNotice='正在查询 IECS 工班履历…';
    notice='正在读取采样…';
    refreshJobs(true);
    load(controller.signal);
    loadHistory(controller.signal);
    if(current() && live.model!=='OTK') eta.start(live.name);
  }
  function showTrip(key,trackOnly=false) {
    clearTrip();
    selected=key;
    mode='road';
    const job=activeJob();
    if(!trackOnly && job?.eta) {
      eta.show();
    } else if(job?.history || job?.points?.length>=2) {
      route={loading:true};
      loadTrack(job);
    }
    paint();
  }

  function vehicleCard() {
    positionTarget();
    if(started) return;
    const {info:i={},tasks,position:p,work_lane:lane,deck_load:box}=live;
    const fleet=live.vehicle||{},faults=fleet.faults||[];
    const latest=current()?samples.at(-1):null;
    const kmh=!p?null:fleet.speed??estimatedSpeed??(latest && live.now-latest.at<20000?latest.speed:null);
    const state=faults.length?'故障中':!p?'定位待核实':kmh==null?'已定位':kmh>.72?'行驶中':'停车';
    const load=String(i.withContainer);
    const empty=(['0','N'].includes(load)||fleet.load==='无') && !['handoff','route','contact'].includes(box?.source);
    const loaded=['1','Y'].includes(load);
    const task=tasks?.items?.find(j=>j.id===i.taskId)||tasks?.items?.[0];
    const size=box?.count===2?'双 20 尺':box?.size?(box.estimated_size?'约 ':'')+box.size+' 尺':task?.size?task.size+' 尺任务':'';
    const area=live.bridge?'引桥区':live.quay?'岸区':lane||live.site?.startsWith('Yard_')||fleet.area==='堆区作业道'?'堆场':fleet.area||'—';
    const place=lane?lane.block+' 堆 '+lane.bay+' 贝':live.site?.startsWith('Yard_')?live.site.slice(5)+' 堆':null;
    const field=(label,value)=>`<div>${label}<b title="${esc(value??'—')}">${esc(value??'—')}</b></div>`;
    node('.ht-state').textContent=state;
    node('.ht-state').title=faults.join(' / ');
    node('.ht-state').classList.toggle('ht-fault',!!faults.length);
    node('.ht-state').classList.toggle('ht-moving',state==='行驶中');
    const road=live.road||i.reportedRoad;
    const cargo=empty?'空车':loaded?'已载箱':box?'推定载箱':'载箱状态待核实';
    const details=[empty?null:(size||fleet.load&&fleet.load!=='未知'&&fleet.load),empty?null:task?.workflow,task?.stage]
      .filter(Boolean).join(' · ');
    const feet=Number(box?.size??task?.size);
    const deck=empty?'empty':!box&&!loaded?'unknown':box?.count===2||fleet.load==='双小箱'?'twin':
      fleet.load==='前小箱'?'front':fleet.load==='后小箱'?'rear':feet===20?'short':
      [40,45].includes(feet)||fleet.load==='单大箱'?'long':'unknown';
    node('.ht-load').innerHTML=`<span class="ht-deck" data-load="${deck}" aria-hidden="true"><i></i><i></i></span>
      <div><b>${cargo}</b>${details?`<span title="${esc(details)}">${esc(details)}</span>`:''}</div>
      ${live.model==='AIV'?aivBattery(fleet.energyLevel):''}`;
    node('.ht-location').innerHTML=field('区域',p?area:null)+field('堆场',p?place:null)+
      field('车道号',p?i.reportedLane??i.vehicleLane??i.laneNum??live.number:null)+field(/^\d{9,}$/.test(road)?'道路编号':'路名',p?road:null);
    node('.ht-speed b').textContent=kmh==null?'—':Math.round(kmh);
    node('.ht-compass i').style.transform='rotate('+(p?.heading||0)+'deg)';
    node('.ht-compass').hidden=!p;
    // Keep the route visible when the live card refreshes during inspection.
    if(selected && points.length && !eta.active) return;
    node('.ht-mini').setAttribute('aria-label',eta.active?'预计到达路线':'车辆位置小地图');
    node('.ht-mini').hidden=!p||!map;
    node('.ht-map-note').hidden=!!p&&!!map;
    node('.ht-map-note').textContent=!p?'等待有效定位':mapFailed?'港区底图暂不可用':'港区底图加载中';
    if(p && map) {
      if(eta.active && eta.path?.length) {
        const line=[p,...eta.path.map(([x,y])=>({x,y}))];
        truckMap(node('.ht-mini'),map,line,[],etaMapMarker(p,eta.path),'eta');
      } else truckMap(node('.ht-mini'),map,[p],[],p,'live');
    }
  }
  function setPanel(visible) {
    dock.hidden=!visible;
    const button=node('[data-truck-panel]');
    if(!button) return;
    button.setAttribute('aria-expanded',String(visible));
    button.title=visible?'收起任务面板':'展开任务面板';
    button.setAttribute('aria-label',button.title);
    const option=root.querySelector('[data-dock]');
    if(option) option.checked=visible;
    resize();
  }
  function resize() {
    if(!live) return;
    vehicleCard();
    drawRoute();
  }
  function mount(data) {
    live=data;
    estimatedSpeed=null;
    mapFailed=false;
    options={slot:true,duration:true};
    root.classList.add('hd-truck');
    overlay.classList.toggle('ht-external',data.model==='OTK');
    dock.hidden=false;
    overlay.innerHTML=`<div class="ht-target" hidden aria-hidden="true"><b>${esc(data.name)}</b></div>
      <section class="ht-replay" aria-label="任务回放" hidden>
        <output></output><button data-truck-restart title="回到起点" aria-label="回到起点">${hdtIcon('replay')}</button>
        <button data-truck-play>${truckIcon('play')}<span>开始任务回放</span></button>
        <select data-truck-rate aria-label="回放倍速">${[.5,1,2,4,8,16].map(n=>`<option value="${n}">${n}×</option>`).join('')}</select>
        <time></time><button data-truck-camera title="左键环绕，中键或 Shift＋左键平移，滚轮缩放，Home 复位。其他观看者也会看到回放和镜头调整。">三维跟车</button>
        <button data-truck-exit title="退出回放，恢复实时画面" aria-label="退出回放" hidden>退出</button>
        <input type="range" step="1" data-truck-seek aria-label="回放进度">
      </section>
      <aside class="ht-info"><header><strong>${esc(data.name)}</strong><span class="ht-state"></span>
      <button data-truck-fold aria-label="折叠车辆信息" aria-expanded="true">${hdtIcon('down')}</button>
      <button data-truck-close aria-label="关闭集卡信息">${hdtIcon('close')}</button></header>
      <section><div class="ht-load" aria-label="车架载箱"></div><div class="ht-location"></div>
        <div class="ht-map"><canvas class="ht-mini" aria-label="车辆位置小地图"></canvas><div class="ht-map-note"></div></div></section></aside>
      <div class="ht-hud"><button data-truck-focus title="跟随此设备" aria-label="跟随此设备">
      <span><small>${hdtIcon('locate')}${({ITK:'内集卡',OTK:'外集卡',AIV:'AIV'})[data.model]}</small><b>${esc(data.name)}</b></span>
      <div class="ht-compass" aria-hidden="true"><i></i></div>
      <div class="ht-speed" title="按连续定位估算车速"><b></b>km/h</div></button>
      <div class="ht-time"></div>
      <div class="ht-actions">
        <button data-truck-eta title="当前在途任务 · 预计到达" aria-label="当前任务预计到达">ETA</button>
        <button data-truck-list title="任务列表" aria-label="任务列表">${truckIcon('list')}</button>
        <button data-truck-chart title="工班轨迹" aria-label="工班轨迹">${truckIcon('chart')}</button>
        <button data-truck-panel title="收起任务面板" aria-label="收起任务面板" aria-expanded="true">${hdtIcon('down')}</button>
      </div></div>`;
    switchShift(shiftAt(data.now));
    window.addEventListener('resize',resize);
    video?.addEventListener('resize',positionTarget);
    if(!map) basemap().then(value=>{map=value;resize();}).catch(()=>{
      mapFailed=true;
      if(live) node('.ht-map-note').textContent='港区底图暂不可用';
    });
  }
  dock.addEventListener('change',e=>{
    if(!live || !e.target.dataset.tripOption) return;
    options[e.target.dataset.tripOption]=e.target.checked;
    paint();
  });
  function leave() {
    if(!live) return;
    eta.stop();
    clearTrip();
    clearTimeout(timer);
    clearTimeout(historyTimer);
    controller.abort();
    cardSize.disconnect();
    window.removeEventListener('resize',resize);
    video?.removeEventListener('resize',positionTarget);
    root.classList.remove('hd-truck');
    if(node('[data-truck-panel]')?.getAttribute('aria-expanded')==='false') dock.hidden=false;
    overlay.replaceChildren();
    live=null;
    samples=jobs=points=groups=spans=history=[];
  }
  return {leave,exitReplay,moveReplay,setPanel,playing:()=>started,
    manual(){manual=true;positionTarget();},
    target(){manual=false;positionTarget();},
    update(data) {
      if(data===live) return;
      if(live?.key!==data.key) {
        leave();
        mount(data);
      } else {
        const advance=current() && truckShiftStart(shiftAt(data.now))!==truckShiftStart(shift);
        // Both MQTT feeds leave raw speed units unspecified. Use ENU metres
        // and the observation clock instead of assuming a conversion factor.
        const dt=(data.now-live.now)/1000;
        const a=live.position,b=data.position;
        const speed=a && b && dt>.2 && dt<4?Math.hypot(b.x-a.x,b.y-a.y)/dt:NaN;
        estimatedSpeed=speed<25?speed*3.6:null;
        live=data;
        if(advance) switchShift(shiftAt(data.now));
        else refreshJobs();
      }
      vehicleCard();
    },
    click(button) {
      if(!live) return false;
      const d=button.dataset;
      if(d.truckPanel!=null) {setPanel(dock.hidden);return true;}
      if(d.truckEta!=null || d.truckList!=null || d.truckChart!=null) setPanel(true);
      if(d.pageTrips) {
        const row=dock.querySelector('.ht-cards');
        const step=row.children[1]?.offsetLeft-row.children[0]?.offsetLeft || row.clientWidth;
        row.scrollBy({left:Number(d.pageTrips)*step*Math.max(1,Math.floor(row.clientWidth/step)),
          behavior:matchMedia('(prefers-reduced-motion:reduce)').matches?'instant':'smooth'});
        return true;
      }
      if(d.truckClose!=null) window.dispatchEvent(new CustomEvent('smartport-monitor-pick',{detail:null}));
      else if(d.truckFocus!=null) follow(live.key);
      else if(d.truckFold!=null) {
        const panel=node('.ht-info section');
        panel.hidden=!panel.hidden;

        button.setAttribute('aria-expanded',String(!panel.hidden));
        button.setAttribute('aria-label',panel.hidden?'展开车辆信息':'折叠车辆信息');
        if(!panel.hidden) resize();
      } else if(d.truckShift!=null) {
        switchShift(shiftAt(+d.truckShift?truckShiftStart(shift)+Number(d.truckShift)*43200000:live.now));
      } else if(d.category!=null) {
        category=category===d.category?'':d.category;
        paint(true);
      } else if(d.trip!=null) showTrip(jobs[d.trip].key);
      else if(d.truckEta!=null) {
        clearTrip();
        selected='';
        eta.show();
        paint();
      }
      else if(d.etaRoute!=null) showTrip(eta.job?.id||selected,true);
      else if(d.truckList!=null || d.truckBack!=null) showTrip('');
      else if(d.truckChart!=null) showTrip('*');
      else if(d.tripMode) {mode=d.tripMode;paint();}
      else if(d.truckPlay!=null) replay();
      else if(d.truckExit!=null) exitReplay();
      else if(d.truckRestart!=null) seek(points[0].at);
      else if(d.truckCamera!=null) {
        if(!started) {replay();return true;}
        if(!threeD) camera(true);
        else {
          following=!following;
          send('sync');
        }
        controls();
      }
      else if(d.segment!=null) {
        pause();
        seek(groups[d.segment].start);
      } else return false;
      return true;
    }
  };
}
