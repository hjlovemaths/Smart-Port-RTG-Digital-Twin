import {hdtIcon} from './smartport-hdt-art.js?v=1';
import {esc,query,timeText,secondsText} from './smartport-hdt-analysis.js?v=3';

const etaDistance=n=>Number.isFinite(n)?n<1000?Math.round(n)+' m':(n/1000).toFixed(2)+' km':'—';
const etaDuration=n=>Number.isFinite(n)?(n<60?n+' 秒':n<3600?Math.floor(n/60)+' 分 '+n%60+' 秒':secondsText(n)):'—';
const etaSource={IECS:'IECS 预计到达',speed:'按当前车速估算',nominal:'按参考车速 15 km/h 估算',near:'已到达终点附近',none:'暂无可靠预计时间'};
const etaTime=t=>t?timeText(t):'—';
const etaOperation=job=>({DSCH:'卸船',LOAD:'装船'})[job.type]||job.type||'运输';
const etaRemaining=(data,now)=>data?.arrival?Math.max(0,Math.ceil((data.arrival-now)/1000)):null;

function etaMarkup(data,now) {
  const job=data?.job;
  const back=`<button data-truck-back>${hdtIcon('left')}任务详情</button>`;
  if(!job) return `<header>${back}<b>ETA</b></header><div class="he-empty">${esc(data?.reason||'正在查询在途指令…')}</div>`;
  const stat=(name,value)=>`<span>${name}<b>${value}</b></span>`;
  const source=etaSource[data.source]||etaSource.none;
  const next=job.equipment||job.target||job.stage||'终点';
  const seconds=etaRemaining(data,now);
  const complete=data.length>0 && Number.isFinite(data.remaining)?
    Math.round(100*Math.max(0,Math.min(1,1-data.remaining/data.length))):null;
  const progress=complete==null?'':`<div class="he-progress"><span>已行驶 ${complete}%</span>
    <meter min="0" max="100" value="${complete}" aria-label="已行驶里程占比"></meter></div>`;
  const road=(data.source==='near'?[]:data.sections||[]).map(s=>{
    const speed=s.seconds?s.meters/s.seconds:0;
    const color=speed<=2.6?'#ff8b89':speed<5?'#f6bd72':'#52dbbd';
    return `<div class="he-road" style="--road:${color};flex-grow:${s.meters}">
      <strong title="${esc(s.road)}">${esc(s.road)}</strong><i>${hdtIcon('right')}</i>
      <b>${secondsText(s.seconds)}</b><small>${etaDistance(s.meters)}</small></div>`;
  }).join('');
  const end=(label,icon,when)=>`<div class="he-end"><strong>${esc(label)}</strong><i>${hdtIcon(icon)}</i><time>${etaTime(when)}</time></div>`;
  return `<header>${back}${stat('规划里程',etaDistance(data.length))}${stat('剩余里程',etaDistance(data.remaining))}
    ${stat('预计耗时',etaDuration(data.seconds))}
    <span title="估算终点前 65 米内同向停驶且在本车前方的车辆">前方排队（估）<b>${data.queue!=null?esc(data.queue)+' 辆':'—'}</b></span>${progress}</header>
    <section class="he-main"><article class="he-task">
      <div>${etaTime(job.start)}<small>已行驶 <time data-eta-elapsed>${secondsText(Math.max(0,Math.floor((now-job.start)/1000)))}</time></small></div>
      <strong>${esc(etaOperation(job))}${job.leg==='1'?'一':'二'}　<small>${job.leg==='1'?'空车':'重车'}</small></strong>
      <div class="he-dest">${hdtIcon('flag')}<b>${esc(next||'待确认')}</b><span>${esc(job.ship||job.stage||'—')}</span></div></article>
      <article class="he-clock"><em>ETA</em><span>预计到达</span><strong>${etaTime(data.arrival)}</strong>
      <time data-eta-count>${data.source==='near'?'已到达附近':etaDuration(seconds)}</time><small>${esc(source)}</small></article>
      <div class="he-path">${end('起点','clock',job.start)}
        ${road||`<div class="he-empty">${esc(data.reason||source)}</div>`}
        ${end(next||'终点','flag',data.arrival)}</div></section>
      <footer><span>${esc(data.reason||job.stage)}　·　${esc(source)}　·　路段按剩余里程分配时间，未计排队等待</span>
      <button data-eta-route>${hdtIcon('route')} 查看行驶轨迹</button></footer>`;
}

// The live arrival view owns no playback ticket and can never change vehicle motion.
export function installEta(dock,follow,onUpdate) {
  let data=null,machine='',selected=false,timer,clock,request,shown='',sequence=Promise.resolve(),received=0;
  const now=()=>data?.now?data.now+performance.now()-received:Date.now();
  function display(task='') {
    if(!task && !shown) return;
    const params=new URLSearchParams({eta:task?'show':'stop',machine,task:task||shown});
    shown=task;
    sequence=sequence.then(async()=>{
      try {
        const r=await fetch('/api/port-monitor',{method:'POST',body:params,keepalive:!task,signal:AbortSignal.timeout(3500)});
        if(!r.ok) throw Error();
      } catch {
        if(task && shown===task && selected) {
          const note=dock.querySelector('.he-panel footer span');
          if(note) note.textContent='三维线路暂不可用，已保留 ETA 和小地图';
        }
      }
    });
  }
  function paint() {
    const scroll=dock.querySelector('.he-path')?.scrollLeft||0;
    dock.innerHTML='<section class="he-panel">'+etaMarkup(data,now())+'</section>';
    const path=dock.querySelector('.he-path');
    if(path) path.scrollLeft=scroll;
  }
  function countdown() {
    if(!data?.job) return;
    const elapsed=dock.querySelector('[data-eta-elapsed]'), countdown=dock.querySelector('[data-eta-count]');
    if(elapsed) elapsed.textContent=secondsText(Math.max(0,Math.floor((now()-data.job.start)/1000)));
    if(countdown && data.arrival && data.source!=='near') {
      const left=etaRemaining(data,now());
      countdown.textContent=left?etaDuration(left):'预计时间已到，等待更新';
    }
  }
  async function poll() {
    clearTimeout(timer);
    request?.abort();
    if(!machine) return;
    const signal=(request=new AbortController()).signal;
    try {
      const response=await query({hdt:'truckEta',machine},signal);
      if(signal.aborted) return;
      data=response.job||response.reason?response:{reason:'暂无在途任务'};
    } catch {
      if(signal.aborted) return;
      data={reason:'暂时无法取得在途指令，正在重试'};
    }
    received=performance.now();
    if(selected) display(data.path?.length?data.job.id:'');
    onUpdate();
    if(machine) timer=setTimeout(poll,selected?3000:15000);
  }
  function hide() {
    if(!selected) return;
    selected=false;
    clearInterval(clock);
    display('');
  }
  function stop() {
    hide();
    clearTimeout(timer);
    request?.abort();
    machine='';
    data=null;
  }
  return {
    start(name) {stop();machine=name;poll();},
    show() {
      if(!machine || selected) return;
      selected=true;
      follow('vehicle/'+machine);
      clock=setInterval(countdown,1000);
      paint();
      poll();
    },
    hide,stop,paint,
    get active(){return selected;},
    get job(){return data?.job;},
    get path(){return data?.path;}
  };
}
