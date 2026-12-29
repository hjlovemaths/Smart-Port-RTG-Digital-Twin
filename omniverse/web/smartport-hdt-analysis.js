// Map coordinates are the same local ENU metres used by the Waisi session camera.
export const types = {RTG:'场桥',QC:'岸桥',ITK:'内集卡',AIV:'AIV',OTK:'外集卡',ECH:'堆高机',SHIP:'船舶',WORKER:'人员'};
export const esc = value => String(value ?? '—').replace(/[&<>"']/g, c=>({
  '&':'&amp;','<':'&lt;','>':'&gt;','"':'&quot;',"'":'&#39;'
})[c]);
export const timeText = t => new Date(t).toLocaleTimeString('zh-CN',{hour12:false,timeZone:'Asia/Shanghai'});
export const localTime = t => new Date(t+28800000).toISOString().slice(0,19);
export const secondsText = n => Number.isFinite(n)
  ? [Math.floor(n/3600),Math.floor(n/60)%60,Math.floor(n)%60].map(x=>String(x).padStart(2,'0')).join(':')
  : '—';

export async function query(params,signal) {
  const response = await fetch('/api/port-monitor?'+new URLSearchParams(params),{cache:'no-store',signal});
  const result = await response.json();
  if(!response.ok) throw Error(result.detail || '服务暂不可用');
  return result;
}

export function table(columns,rows) {
  if(!rows.length) return '<p class="hd-empty">当前条件下没有记录</p>';
  return `<div class="hd-table"><table><thead><tr>${columns.map(x=>`<th>${esc(x)}</th>`).join('')}</tr></thead>
    <tbody>${rows.map(row=>`<tr>${row.map(x=>`<td>${esc(x)}</td>`).join('')}</tr>`).join('')}</tbody></table></div>`;
}

export function stats(items) {
  return `<div class="hd-stats">${items.map(([label,value])=>
    `<div><small>${esc(label)}</small><strong>${esc(value)}</strong></div>`).join('')}</div>`;
}

export function bars(data) {
  const peak = Math.max(1,...data.map(([,n])=>n));
  return `<div class="hd-bars">${data.map(([label,value])=>
    `<div><span>${esc(label)}</span><meter min="0" max="${peak}" value="${value}"></meter><b>${esc(value)}</b></div>`
  ).join('')}</div>`;
}

export function reportBody(data,kind) {
  const {rows,total,partial,at} = data;
  let html = `<p>IECS · ${timeText(at)} 查询 · 共 ${total} 条${partial?` · 已载入 ${rows.length} 条，统计仅含已载入记录`:''}</p>`;
  if(!rows.length) return html + '<p class="hd-empty">当前筛选下没有明细</p>';
  if(kind==='wait') return html+table(['设备','等待时长','占比 (%)'],rows.map(r=>[r.deviceNo,r.waitTimeText,r.waitPro]));
  if(kind==='fuel') return html+table(['场桥','日期','工班','作业箱量','油耗','剩余油量'],
    rows.map(r=>[r.rtgNo,r.shiftDate,r.shiftNo,r.workCntrNum,r.oilConsumption,r.currentOilCapacity]));
  if(kind==='overview') return html+table(['场桥','日期','开始','结束','时长原值','作业箱量','装船','卸船'],
    rows.map(r=>[r.icwsMachMo,r.icwsDate,r.icwsStartTime,r.icwsEndTime,r.icwsDurationTime,r.icwsWorkUnit,r.icwsWorkLoad,r.icwsWorkDsch]));
  if(kind.endsWith('Use')) {
    const hours=Array.from({length:24},(_,i)=>(i+8)%24);
    return html+table(['日期','使用指标','小计',...hours.map(h=>h+' 时')],
      rows.map(r=>[r.usedate,r.usetype,r.xj,...hours.map(h=>r['hh'+h])]));
  }
  const groups = new Map(), hours = new Map(),times=[];
  for(const r of rows) {
    const type = r.opModeStr || '未分类', stamp=String(r.oisCompletionTimeStr||'');
    const time=Date.parse(stamp.replace(' ','T')+'+08:00');
    const hour=Number.isFinite(time)?stamp.slice(5,13).replace('T',' '):'确认时间未知';
    if(Number.isFinite(time)) times.push(time);
    groups.set(type,1+(groups.get(type)||0));
    hours.set(hour,1+(hours.get(hour)||0));
  }
  const minutes=times.length>1?(Math.max(...times)-Math.min(...times))/60000:0;
  html+=stats([['确认记录',rows.length],...groups,['平均确认间隔',times.length>1?(minutes/(times.length-1)).toFixed(1)+' 分':'—']]);
  html+='<h3>分时确认记录</h3>'+bars([...hours].sort(([a],[b])=>a.localeCompare(b)));
  return html+table(['确认时间','设备','作业','箱号','尺寸','空重','作业方式','工艺','船名','航次','任务 ID'],
    rows.map(r=>[r.oisCompletionTimeStr,r.macNo,r.opModeStr,r.oisCntrNo,r.oisCntrSize,r.oisEffgStr,
      r.workModelStr,r.workFlowStr,r.vslCnname,r.voyage,r.oisOpinstridId]));
}

const vehicles = ['ITK','OTK','AIV'];
const speedColor = speed => speed==null?'#8098a6':speed<5?'#ff6968':speed<15?'#f8ad45':speed<25?'#e7d75a':'#48dcaa';
let base;
export async function basemap() {
  if(!base) {
    const response=await fetch('/static/smartport-port-basemap.json');
    if(!response.ok) throw Error('港区底图暂不可用');
    const map=await response.json();
    base={bounds:map.bounds_m,layers:map.layers.map(l=>[l.kind,new Path2D(l.path)])};
  }
  return base;
}

function draw(canvas, map, points, filter, road) {
  const [left,bottom,right,top]=map.bounds;
  const ctx=canvas.getContext('2d');
  const length=canvas.width;
  ctx.setTransform(length/10000,0,0,length/10000,0,0);
  ctx.clearRect(0,0,10000,10000);
  for(const [kind,path] of map.layers) {
    ctx.fillStyle=kind==='land'?'#203948':'#395461';
    ctx.fill(path,'evenodd');
  }
  ctx.setTransform(1,0,0,1,0,0);
  const cells=new Map();
  for(const [model,x,y,speed] of Object.values(points)) {
    if(road ? !vehicles.includes(model) : filter && model!==filter) continue;
    const u=length*(x-left)/(right-left), v=length*(top-y)/(top-bottom);
    if(road) {
      const key=Math.floor(x/30)+','+Math.floor(y/30);
      const cell=cells.get(key) || {u,v,sum:0,count:0};
      if(speed!=null) { cell.sum+=speed; cell.count++; }
      cells.set(key,cell);
    } else {
      ctx.fillStyle=vehicles.includes(model)?'#52e3bd':model==='SHIP'?'#ffd185':'#60bdff';
      ctx.beginPath();
      ctx.arc(u,v,model==='SHIP'?10:5,0,2*Math.PI);
      ctx.fill();
    }
  }
  for(const {u,v,sum,count} of cells.values()) {
    ctx.fillStyle=speedColor(count?sum/count:null);
    ctx.fillRect(u-8,v-8,16,16);
  }
}

export async function showTracks(panel,road,signal) {
  const [map,data]=await Promise.all([basemap(),query({hdt:'tracks'},signal)]);
  if(signal.aborted) return;
  if(!data.frames.length) throw Error('等待采集第一帧定位');
  const {first,last}=data;
  panel.innerHTML=`<div class="hd-row">
    <label>起 <input type="datetime-local" step="1" value="${localTime(first)}"></label>
    <label>止 <input type="datetime-local" step="1" value="${localTime(last)}"></label>
    <select aria-label="回放对象"><option value="">全部设备</option>${Object.entries(types).filter(([k])=>k!=='WORKER').map(([k,v])=>`<option value="${k}">${v}</option>`).join('')}</select>
    <select aria-label="播放倍速">${[.5,1,2,3,4,5,6,8,16].map(n=>`<option ${n===1?'selected':''} value="${n}">${n}×</option>`).join('')}</select>
    <button data-play>播放</button><button data-now>最近采样</button>
    </div><p>本次会话 · 约每 10 秒采样 · 上海时间 · ${road?'车辆位移估算，按 30 米网格聚合，灰色表示速度未知':'蓝色为桥机及场机，绿色为车辆，黄色为船舶'}</p>
    <canvas width="1000" height="1000" aria-label="港区位置回放"></canvas>
    <div class="hd-row"><output></output><input type="range" min="${first}" max="${last}" value="${last}" step="1000" aria-label="时间游标"></div>
    ${road?'<p><b style="color:#ff6968">低于 5</b>　<b style="color:#f8ad45">5–15</b>　<b style="color:#e7d75a">15–25</b>　<b style="color:#48dcaa">25 以上</b>　km/h</p>':''}`;
  const [start,end,range]=panel.querySelectorAll('input');
  const [filter,rate]=panel.querySelectorAll('select');
  filter.hidden=road;
  const canvas=panel.querySelector('canvas'), output=panel.querySelector('output'), play=panel.querySelector('[data-play]');
  let timer, revision=0, playing=false, frames=data.frames;
  function stop() { playing=false; clearTimeout(timer); play.textContent='播放'; }
  signal.addEventListener('abort',stop,{once:true});
  async function show(t) {
    const id=++revision;
    clearTimeout(timer);
    try {
      if(!frames.length || t<frames[0][0] || t>frames.at(-1)[0]) {
        const result=await query({hdt:'tracks',cursor:t},signal);
        if(signal.aborted || id!==revision) return;
        frames=result.frames;
      }
      const frame=frames.find(f=>f[0]>=t);
      if(!frame || frame[0]>Number(range.max)) {stop();output.textContent='所选区间暂无更多样本';return;}
      range.value=frame[0];
      output.textContent=timeText(frame[0]);
      draw(canvas,map,frame[1],filter.value,road);
      if(playing && frame[0]<Number(range.max)) timer=setTimeout(()=>show(frame[0]+1),10000/Number(rate.value));
      else stop();
    } catch(error) {
      if(signal.aborted || id!==revision) return;
      stop();output.textContent=error.message;
    }
  }
  function bounds() {
    const lo=Date.parse(start.value+'+08:00'),hi=Date.parse(end.value+'+08:00');
    if(!Number.isFinite(lo+hi) || lo>hi || lo>last || hi<first-999) {output.textContent='请选取采样范围内的时间';return false;}
    range.min=Math.max(first,lo);
    range.max=Math.min(last,hi+999);
    return true;
  }
  play.onclick=()=>{
    if(playing) return stop();
    if(!bounds()) return;
    playing=true;
    play.textContent='暂停';
    show(Number(range.value)>=Number(range.max)-999?Number(range.min):Number(range.value));
  };
  start.onchange=end.onchange=()=>{stop();if(bounds()) show(Number(range.min));};
  range.onchange=filter.onchange=()=>{stop();show(Number(range.value));};
  panel.querySelector('[data-now]').onclick=()=>{stop();showTracks(panel,road,signal).catch(e=>output.textContent=e.message);};
  await show(last);
}
