import {hdtIcon} from './smartport-hdt-art.js?v=1';
import {esc, types, timeText, secondsText, query} from './smartport-hdt-analysis.js?v=3';

const modes={bridge:'桥机停车分析',queue:'集卡排队分析',move:'水平运输任务态势分析',lift:'垂直运输任务态势分析'};
const colors=['#579eff','#49d8bf','#f2bb74','#8acaed','#b295ff','#fa9661','#f57494'];
const range=n=>Array.from({length:n},(_,i)=>i);
const sum=(rows,get)=>rows.reduce((a,r)=>a+get(r),0);
const pad=n=>String(n).padStart(2,'0');
const hm=n=>Number.isFinite(n)?secondsText(n).slice(0,-3):'—';
const ms=n=>Number.isFinite(n)?pad(Math.floor(n/60))+':'+pad(Math.floor(n)%60):'—';
const dec=n=>Number.isFinite(n)?n.toFixed(1):'—';
const clock=(s,min)=>pad((s.start+Math.floor(min/60))%24)+':'+pad(min%60);
const empty=message=>`<div class="ha-empty">${esc(message)}</div>`;
const button=(key,value,label,active=false,attr='')=>`<button data-ha="${key}" data-value="${esc(value)}" aria-pressed="${active}" ${attr}>${label}</button>`;
const choices=(s,key,items,cls='segments')=>`<div class="ha-${cls}">${Object.entries(items).map(([v,label])=>button(key,v,label,String(s[key])===v)).join('')}</div>`;
const intervals=(s,key,steps)=>choices(s,key,Object.fromEntries(steps.map(n=>[n,'每'+n+'分钟'])),'intervals');
const closeDetail=()=>button('detail','','×',false,'aria-label="关闭详情" class="ha-close"');
const legend=series=>`<div class="ha-legend">${series.map(r=>`<span><i style="background:${r.color}"></i>${esc(r.name)}</span>`).join('')}</div>`;
function orderControls(s,key,items) {
  return `<span>排序</span>${choices(s,key,items,'radio')}<div class="ha-order">${[1,-1].map(d=>
    button(key+'Dir',d,d===1?'↑':'↓',s[key+'Dir']===d,'aria-label="'+(d===1?'升序':'降序')+'"')).join('')}</div>`;
}
function ordered(rows,s,key) {
  const field=s[key], dir=s[key+'Dir'];
  return rows.slice().sort((a,b)=>{
    const cmp=a.name.localeCompare(b.name,'zh-CN',{numeric:true});
    if(field==='name') return dir*cmp;
    if(a[field]==null || b[field]==null) return (a[field]==null)-(b[field]==null)||cmp;
    return dir*(a[field]-b[field])||cmp;
  });
}
function pathFor(values,x,y) {
  return values.map((n,i)=>n==null?'':(i && values[i-1]!=null?'L':'M')+x(i).toFixed(2)+','+y(n).toFixed(2)).join('');
}
function spark(values,queue=false) {
  const peak=Math.max(1,...values), x=i=>2+i*296/Math.max(values.length-1,1), y=n=>68-n*63/peak;
  const line=pathFor(values,x,y);
  const fill=values.map((v,i)=>v==null?'':`M${x(i)-1} 68V${y(v)}L${x(i+1)} ${y(values[i+1]??v)}V68Z`).join('');
  return `<svg class="ha-spark" viewBox="0 0 300 78" preserveAspectRatio="none" aria-hidden="true">
    <path d="M1 68H299" stroke="#435a76"/><path d="${fill}" fill="url(#ha-${queue?'ice':'sea'})"/>
    <path d="${line}" stroke="${queue?'#9bcbff':'#60e3d1'}" stroke-width="2" fill="none"/>
    </svg>`;
}
function scale(max,ticks) {
  const unit=10**Math.floor(Math.log10(Math.max(1,max)/ticks));
  return [1,1.5,2,2.5,3,4,5,6,8,10].find(x=>x*unit*ticks>=max)*unit*ticks;
}
function plot({labels,series,height=400,limit,ticks=4,fmt=n=>+n.toFixed(2),every=1,tilt=false,reference,
               right,units=[],horizontal=false,detail=false}) {
  if(!labels.length) return empty('所选工班暂无可用样本');
  // Match the viewBox to the available width. A fixed 1340-unit chart
  // horizontally compresses axis text on a portrait tablet.
  const width=Math.max(tilt?labels.length*32:0,Math.min(1340,Math.max(620,innerWidth-72)));
  const left=horizontal?125:59, top=units.length?39:16, bottom=height-(tilt?46:36);
  const w=width-left-(right?58:30), h=bottom-top, step=(horizontal?h:w)/labels.length;
  const peak=limit||scale(Math.max(ticks,...series.map(r=>Math.max(0,...r.data))),ticks);
  const x=i=>left+step*(i+.5), y=n=>bottom-n*h/peak;
  const label=(a,b,str,align='middle',attr='')=>`<text x="${a}" y="${b}" text-anchor="${align}" ${attr}>${esc(str)}</text>`;
  let html=units.length?label(5,18,units[0],'start')+label(width-4,18,units[1],'end'):'';
  for(let i=0;i<=ticks;i++){
    const n=i*peak/ticks, pos=left+i*w/ticks;
    html+=`<path stroke="${i?'#7ea6c730':'#496786'}" stroke-width="${i?1:2}" d="${horizontal?'M'+pos+' '+top+'v'+h:'M'+left+' '+y(n)+'h'+w}"/>`;
    html+=horizontal?label(pos,bottom+23,fmt(n)):label(left-9,y(n)+5,fmt(n),'end');
    if(right) html+=label(left+w+10,y(n)+5,dec(right*i/ticks),'start');
  }

  const bars=series.filter(r=>!r.line);
  const bw=Math.min(30,step*.72/bars.length);
  for(const [j,r] of bars.entries()) {
    r.data.forEach((n,i)=>{
      if(n==null) return;
      const color=r.shades?.[i]||r.color;
      if(horizontal) html+=`<rect x="${left}" y="${top+step*(i+.18)}" width="${w*n/peak}" height="${step*.64}" fill="${color}"/>`;
      else {
        html+=`<rect rx="2" x="${x(i)+(j-bars.length/2)*bw}" y="${y(n)}" width="${bw*.94}" height="${bottom-y(n)}" fill="${color}"/>`;
        if(detail && step>=24) html+=label(x(i),y(n)-6,n);
      }
    });
  }
  if(reference!=null) html+=`<path d="M${left} ${y(reference)}h${w}" stroke="#ff8994" stroke-width="1.5" stroke-dasharray="7 4"/>`;
  for(const r of series.filter(r=>r.line)) {
    const py=n=>y(r.right?n*peak/right:n);
    html+=`<path d="${pathFor(r.data,x,py)}" stroke="${r.color}" stroke-width="${series.length===1?2.8:1.7}" fill="none"/>`;
    r.data.forEach((n,i)=>{
      if(n!=null && (detail || (r.data[i-1]==null && r.data[i+1]==null)))
        html+=`<circle cx="${x(i)}" cy="${py(n)}" r="3" fill="${r.color}"/>`;
    });
  }
  labels.forEach((name,i)=>{
    const cy=top+step*(i+.5);
    if(horizontal) html+=label(left-9,cy+5,name,'end');
    else if(i%every===0) html+=label(x(i),bottom+17,name,tilt?'start':'middle',tilt?`transform="rotate(40 ${x(i)} ${bottom+17})"`:'');
    const tip=[name,...series.map(r=>r.name+'　'+(r.data[i]==null?'—':(r.fmt||fmt)(r.data[i])))].join('\n');
    html+=`<rect class="ha-hit" data-tip="${esc(tip)}" x="${horizontal?left:left+i*step}" y="${horizontal?cy-step/2:top}"
      width="${horizontal?w:step}" height="${horizontal?step:h}"/>`;
  });
  return `<svg class="ha-plot" viewBox="0 0 ${width} ${height}" preserveAspectRatio="none" role="img" aria-label="${esc(series.map(r=>r.name).join('、'))}">${html}</svg>`;
}

function metricCard(name,labels,values,chart='',summary=false) {
  return button('detail',name,`<b>${esc(name)}</b>${labels.map((k,i)=>`<span>${k}<strong>${esc(values[i])}</strong></span>`).join('')}${chart}`,
    false,`class="ha-metric ${summary?'ha-total':''}"`);
}
function craneSum(rows,name) {
  const bins=range(48).map(i=>rows.some(r=>r.bins[i]!=null)?sum(rows,r=>r.bins[i]||0):null);
  const out={name,bins};
  for(const k of ['idle','stops','seconds','plc','boxes','move','lifts','unknown']) out[k]=sum(rows,r=>r[k]);
  out.hourly=range(12).map(i=>sum(rows,r=>r.hourly[i]));
  for(const key of ['incoming','outgoing','flips']) out[key]=[0,1].map(i=>rows.every(r=>r[key][i]!=null)?sum(rows,r=>r[key][i]):null);
  out.teu=rows.every(r=>r.teu!=null)?sum(rows,r=>r.teu):null;
  return out;
}
function bridgePage(s,data) {
  const rows=ordered(data.cranes.filter(r=>s[r.model]),s,'sort');
  // Fit early-shift data to whole-minute ticks without losing the zero baseline.
  const longest=Math.max(0,...rows.map(r=>r.idle));
  const step=[1,2,5,10,15,20,30,45,60,90,120,150].find(n=>n*5*60>=longest) || Math.ceil(longest/300);
  const peak=5*step*60;
  const validRows=rows.filter(r=>r.seconds>0);
  const mean=validRows.length?sum(validRows,r=>r.idle)/validRows.length:null;
  const chart=plot({labels:rows.map(r=>r.name),height:206,tilt:rows.length*56>innerWidth-155,limit:peak,ticks:5,
    fmt:hm,reference:mean,
    series:[{name:'停车时长',data:rows.map(r=>r.seconds?r.idle:null),color:colors[0],fmt:secondsText}]});
  const card=r=>metricCard(r.name,['累计停车时长','平均停车时长'],
    [secondsText(r.seconds?r.idle:null),secondsText(r.stops?r.idle/r.stops:r.seconds?0:null)],spark(r.bins),r.name.endsWith('整体'));
  let cards='', selected;
  for(const model of ['RTG','QC']) {
    if(!s[model]) continue;
    const group=rows.filter(r=>r.model===model), total=craneSum(group,types[model]+'整体');
    selected||=[total,...group].find(r=>r.name===s.detail);
    cards+=`<div class="ha-strip">${card(total)}<div class="ha-scroll">${group.map(card).join('')||empty('暂无'+types[model]+'采样')}</div></div>`;
  }
  if(selected) {
    const stride=s.parking/15, values=range(48/stride).map(i=>{
      const part=selected.bins.slice(i*stride,(i+1)*stride).filter(v=>v!=null);
      return part.length?sum(part,n=>n):null;
    });
    const valid=values.filter(n=>n!=null);
    cards=`<div class="ha-detail"><div class="ha-line"><b>${esc(selected.name)}</b><div class="ha-spacer"></div>
      ${intervals(s,'parking',[15,30,60])}${closeDetail()}</div>
      ${plot({labels:values.map((_,i)=>clock(s,(i+1)*s.parking)),height:320,detail:true,fmt:ms,ticks:2,
        every:Math.ceil(60/s.parking),limit:Math.max(s.parking*60,...valid),reference:valid.length?sum(valid,n=>n)/valid.length:null,
        series:[{name:'停车时长',line:true,data:values,color:'#6586ef'}]})}</div>`;
  }
  return `<div class="ha-panel ha-bridge"><div class="ha-line"><b>全场桥机停车时长</b><small>时长（时:分）</small>
    ${mean==null?'':`<span class="ha-mean">均值 ${secondsText(mean)}</span>`}
    <div class="ha-spacer"></div>筛选 ${['RTG','QC'].map(k=>button(k,'',types[k],s[k])).join('')}
    ${orderControls(s,'sort',{idle:'时长',name:'设备号'})}</div><div class="ha-scroll ha-overview" style="--cols:${rows.length}">${chart}</div></div>
    <div class="ha-panel ha-equipment"><div class="ha-line"><b>单设备停车时长</b><small>时长 （hh:mm:ss）</small></div>${cards}</div>`;
}

function queuePage(s,data) {
  const observed=new Set(data.observed);
  const values=(r,k)=>range(720/s.queueStep).map(i=>{
    const bucket=r.bins[i];
    if(!observed.has(i)) return null;
    if(k===0) return bucket?.[0]||0;
    return bucket?.[2]?bucket[1]/bucket[2]/60:0;
  });
  const selected=data.queues.find(r=>r.name===s.detail);
  if(selected) {
    const count=values(selected,0), wait=values(selected,1);
    const peak=Math.max(5,Math.ceil(Math.max(...count)/5)*5);
    const right=Math.max(20,Math.ceil(Math.max(...wait)/5)*5);
    return `<div class="ha-detail ha-queue-detail"><div class="ha-line"><b>${esc(selected.name)}　集卡排队数量图表</b><div class="ha-spacer"></div>
      ${intervals(s,'queueStep',[3,15,30,60])}${closeDetail()}</div>
      <div class="ha-panel"><b>${esc(selected.name)}</b>${plot({labels:count.map((_,i)=>clock(s,i*s.queueStep)),
        limit:peak,right,units:['排队数 / 辆','耗时 / 分钟'],ticks:5,every:60/s.queueStep,detail:true,
        series:[{name:'车辆排队',data:count,shades:wait.map(v=>v>=10?'#d22a50':v>=5?colors[0]:colors[2])},
          {name:'平均耗时（分）',data:wait,fmt:dec,right:true,line:true,color:'#92d16a'}]})}</div></div>`;
  }
  const card=(r,summary=false)=>metricCard(r.name,['集卡排队数','平均时长'],[r.count,ms(r.stops?r.seconds/r.stops:null)],
    summary?'':spark(values(r,1),true),summary);
  const rows=data.queues.filter(r=>r.name.endsWith('排')).sort((a,b)=>a.name.localeCompare(b.name));
  return `<div class="ha-queue"><div>${data.queues.slice(0,4).map(r=>card(r,true)).join('')}</div>
    <div class="ha-queue-grid">${rows.map(r=>`<div class="ha-strip">${card(r,true)}<div class="ha-scroll">
      ${data.queues.filter(b=>b.name.endsWith(r.name[0]+'堆')).sort((a,b)=>a.name.localeCompare(b.name)).map(b=>card(b)).join('')}</div></div>`).join('')||
      empty('暂无箱区定位，可点击全场统计查看趋势')}</div></div>`;
}

const roadGroups=[['纬路','#35df79'],['经路','#527ced'],['引桥','#aa77ce'],['泊位路','#ef813c'],['其他','#8ba1b5']];
function roadGroup(name) {
  return name.includes('引桥')?2:/泊位|岸区|前沿/.test(name)?3:/^纬/.test(name)?0:/^[经径]/.test(name)?1:4;
}
function roadChart(s,roads) {
  const trend=s.view==='trend';
  const metrics=trend?{count:'道路车次分时图 (辆)',time:'道路任务耗时分时图 (mm:ss)'}:
    {count:'道路通过车次 (辆)',distance:'道路通过里程 (km)',time:'道路通过耗时 (hh:mm:ss)',speed:'道路通过平均车速 (km/h)'};
  const key=trend?'trendKey':'roadKey', field=s[key];
  const fmt=field==='time'?(trend?ms:secondsText):field==='count'?n=>+n.toFixed(1):dec;
  const value=([count,meters,seconds])=>({count,distance:meters/1000,time:seconds,speed:seconds?meters*3.6/seconds:0})[field];
  const groups=roadGroups.map(([name,color],i)=>button('roadGroup',i,`<i style="background:${color}"></i>${name}`,s.roadGroup===i));
  const list=roads.filter(r=>s.roadGroup<0||roadGroup(r.name)===s.roadGroup).sort((a,b)=>roadGroup(a.name)-roadGroup(b.name)||a.name.localeCompare(b.name,'zh-CN'));
  const head=`<div class="ha-line">${choices(s,key,metrics)}<div class="ha-spacer"></div>${trend?intervals(s,'roadStep',[5,15,30,60]):''}
    <div class="ha-legend">${groups.join('')}</div></div>`;
  if(!list.length) return head+empty('暂无匹配的道路通行记录');
  const bins=list.map(r=>{
    const result=range(720/s.roadStep).map(()=>[0,0,0]);
    for(const [idx,b] of Object.entries(r.bins)) b.forEach((n,i)=>result[Math.floor(idx*5/s.roadStep)][i]+=n);
    return result;
  });
  if(trend) {
    const series=list.map((r,i)=>({name:r.name,color:colors[i%colors.length],line:true,data:bins[i].map(b=>b[2]?value(b):null)}));
    return head+plot({series,fmt,every:60/s.roadStep,labels:bins[0].map((_,i)=>clock(s,i*s.roadStep))});
  }
  const data=bins.map(row=>value(range(3).map(i=>sum(row,b=>b[i]))));
  const h=Math.max(390,list.length*17+54);
  return head+`<div class="ha-road-list" style="--height:${h/13.4}cqw">${plot({labels:list.map(r=>r.name),height:h,horizontal:true,fmt,
    ticks:field==='time'?5:7,series:[{name:metrics[field],data,shades:list.map(r=>roadGroups[roadGroup(r.name)][1])}]})}</div>`;
}

function distribution(s,jobs) {
  const field=s.dist;
  const complete=field==='end', distance=field==='distance';
  const step=distance?0.3:complete?60:5, length=complete?12:17;
  const labels=range(length).map(i=>complete?clock(s,i*step):(i===length-1?'≥':'')+(i*step).toFixed(distance?1:0));
  const series=[];
  for(const [kind,leg,title] of [['卸船','岸区','卸船（起点-岸区）'],['卸船','场区','卸船（岸区-场区）'],
    ['装船','场区','装船（起点-场区）'],['装船','岸区','装船（场区-岸区）'],['转堆','','转堆'],['','','方向未知']]) {
    const data=range(length).map(()=>0);
    for(const job of jobs) {
      if(job[field]==null) continue;
      if(kind?job.kind!==kind || (leg && job.leg!==leg):job.leg || job.kind==='转堆') continue;
      const n=job[field]/(distance?1000:complete?1:60);
      data[Math.min(length-1,Math.floor(n/step))]++;
    }
    series.push({name:title,color:colors[series.length],data});
  }
  if(!series.at(-1).data.some(Boolean)) series.pop();
  return `<div class="ha-line">${choices(s,'dist',{distance:'距离分布',seconds:'耗时分布',end:'完成时间分布'})}
    <div class="ha-spacer"></div>${legend(series)}</div>
    ${series.some(r=>r.data.some(Boolean))?plot({labels,series,fmt:n=>+n.toFixed(1)}):empty(complete?'暂无观测到任务切换的记录':'暂无可识别的运输任务')}
    <small>${distance?'距离 (km)':complete?'任务切换时间（估算）':'耗时 (分钟)'} · 全部任务</small>`;
}
function transportPanel(s,data) {
  const jobs=data.jobs.filter(j=>j.kind===s.job);
  const loaded=jobs.filter(j=>j.kind==='转堆'||j.leg===(s.job==='卸船'?'场区':'岸区'));
  const known=loaded.length && loaded.every(j=>['20','20*2','40','45'].includes(j.size));
  const measures=[['任务数',data.first?jobs.length:'—'],['箱量',known?sum(loaded,j=>j.size==='20*2'?2:1):'—'],
    ['TEU',known?sum(loaded,j=>j.size==='20'?1:2):'—'],['AIV运输占比',jobs.length?(100*jobs.filter(j=>j.aiv).length/jobs.length).toFixed(2)+'%':'—']];
  function summary(distance) {
    const val=j=>distance?j.distance/1000:j.seconds;
    const total=distance?dec:secondsText, fmt=distance?dec:ms;
    const parts=s.job==='转堆'?['全部']:s.job==='卸船'?['岸区','场区']:['场区','岸区'];
    return `<div class="ha-panel ha-summary"><div class="ha-line"><b>${distance?'运输距离':'运输耗时'}</b>
      <div class="ha-spacer"></div><span>最长</span><span>最短</span><span>平均</span></div>
      <div class="ha-measures"><div>总计<strong>${jobs.length?total(sum(jobs,val)):'—'}</strong><small>单位 (${distance?'km':'hh:mm:ss'})</small></div>
      <div>${parts.map((leg,i)=>{
        const arr=jobs.filter(j=>leg==='全部'||j.leg===leg).map(val);
        return `<div class="ha-breakdown"><span style="color:${i?'#62dfbe':'#77aaff'}">→ ${leg}</span>
          <strong>${arr.length?total(sum(arr,n=>n)):'—'}</strong>${(arr.length?[Math.max(...arr),Math.min(...arr),sum(arr,n=>n)/arr.length]:[null,null,null]).map(n=>`<span>${fmt(n)}</span>`).join('')}</div>`;
      }).join('')}</div></div></div>`;
  }
  const views={capacity:'道路通行能力分析',execution:'任务执行分析',trend:'道路通行趋势分析'};
  return `<div class="ha-move">${choices(s,'job',{卸船:'卸船任务',装船:'装船任务',转堆:'转堆任务'},'jobs')}
    <div class="ha-summaries"><div class="ha-panel"><b>任务数据</b><div class="ha-figures">
    ${measures.map(([label,n])=>`<span>${label}<strong>${n}</strong></span>`).join('')}</div></div>${summary(true)}${summary(false)}</div>
    <div class="ha-work">${choices(s,'view',views,'views')}<div class="ha-panel ha-work-chart">
    ${s.view==='execution'?distribution(s,data.jobs):roadChart(s,data.roads)}</div></div></div>`;
}

function liftPage(s,data) {
  const rows=data.cranes.filter(r=>r.model===s.liftType);
  const groups=['全场',...(s.liftType==='RTG'?['传升','传统']:[])];
  function metrics(r) {
    const work=Math.max(0,r.seconds-r.idle-r.move);
    return {...r,work,gross:r.plc?r.boxes*3600/r.plc:null,net:r.boxes&&work?r.boxes*3600/work:null,
      avg:r.boxes&&work?work/r.boxes:null,boxes:r.plc?r.boxes:null};
  }
  function card(r,summary=false) {
    const ring=r.seconds?`conic-gradient(#ffcb5f 0 ${r.idle/r.seconds*100}%,#527af7 0 ${(r.idle+r.move)/r.seconds*100}%,#53ef83 0)`:'#383a40';
    const footer=[['进',r.incoming],['出',r.outgoing],['翻',r.flips],['',[r.boxes,r.teu]]].map(([key,pair])=>
      `<span>${key}　${r.plc&&(!key||!r.unknown)?esc(pair[0]):'—'} U<br>　${r.plc&&(!key||!r.unknown)?esc(pair[1]):'—'} T</span>`).join('');
    const info=summary?`<div class="ha-rates"><span><strong>${dec(r.gross)}</strong> 箱 / 时</span>
      <span><strong>${dec(r.avg==null?null:r.avg/60)}</strong> 分 / 箱</span>
      <span>停车　${r.seconds?hm(r.idle):'—'}</span><span>生产　${r.seconds?hm(r.work):'—'}</span></div>`:
      `<div class="ha-rates">${[['毛效率',dec(r.gross)],['净平均',ms(r.avg)],['净最优',ms(r.best)],['停车',hm(r.idle)],
      ['生产',hm(r.work)],['动贝',hm(r.move)]].map(([k,v])=>`<span>${k}<strong>${r.seconds?v:'—'}</strong></span>`).join('')}</div>`;
    const peak=Math.max(1,...r.hourly);
    const hourly=summary?`<div class="ha-hours">${r.hourly.map((n,i)=>`<span title="${clock(s,i*60)} · ${r.plc?n:'—'} 箱" data-hour="${clock(s,i*60).slice(0,2)}"><i style="height:${100*n/peak}%"></i></span>`).join('')}</div>`:'';
    const body=`<div class="ha-line"><b>${esc(r.name)}</b><small>${esc(r.group||'')}</small></div>
      <div class="ha-ring-row"><i style="background:${ring}" title="停车 · 动贝 · 生产"></i>${info}</div>${hourly}
      <div class="ha-units">${footer}</div>`;
    return summary?button('liftGroup',r.name,body,s.liftGroup===r.name,'class="ha-lift-card"'):
      `<div class="ha-lift-card" title="PLC 有效时长 ${secondsText(r.plc)} · 闭锁 ${r.lifts} 次">${body}</div>`;
  }
  const list=ordered(rows.filter(r=>s.liftGroup==='全场'||r.group===s.liftGroup).map(metrics),s,'liftSort');
  return `<div class="ha-lift"><div class="ha-line">${choices(s,'liftType',{QC:'岸 桥',RTG:'场 桥'},'tabs')}
    <div class="ha-spacer"></div>${orderControls(s,'liftSort',{gross:'毛效率',net:'净效率',boxes:'生产箱量',work:'生产耗时',move:'动贝耗时',idle:'停车耗时'})}</div>
    <div class="ha-lift-layout"><div>${groups.map(g=>card(metrics(craneSum(rows.filter(r=>g==='全场'||r.group===g),g)),true)).join('')}</div>
    <div class="ha-lift-grid">${list.map(r=>card(r)).join('')||empty(s.liftGroup==='全场'?'本工班暂无设备采样':'尚无明确标注该类型的场桥')}</div></div></div>`;
}

export function analysis(panel,signal,shiftAt) {
  const s={mode:'bridge',...shiftAt(Date.now()),auto:true,detail:'',RTG:true,QC:true,sort:'idle',sortDir:1,
    parking:60,queueStep:30,job:'卸船',view:'execution',dist:'distance',roadKey:'count',trendKey:'count',
    roadStep:5,roadGroup:-1,liftType:'RTG',liftGroup:'全场',liftSort:'gross',liftSortDir:-1};
  const notes={
    bridge:'停车按三轴静止估算，缺 PLC 时仅看大车 · 平均按停车次数计算 · 红线为均值',
    queue:'连续静止 ≥ 30 秒计排队候选，按作业道及当前库存分类 · 图示分时峰值和结束时段平均时长',
    move:'定位估算 · 任务按指令号统计，切换时估算完成时间 · 箱量仅计已知载箱段 · 道路统计含全部车辆',
    lift:'黄 停车　蓝 动贝　绿 生产 · PLC 闭锁至开锁估算箱量，毛效率按 PLC 时长，净效率按生产时长 · 未知类型仅计全场'
  };
  panel.innerHTML=`<div class="ha-toolbar"></div><div class="ha-status"></div><div class="ha-body"></div><output class="ha-tip" hidden></output>
    <svg width="0" height="0" style="position:absolute"><defs>
    ${['sea','ice'].map((id,i)=>`<linearGradient id="ha-${id}" x2="0" y2="1"><stop stop-color="${i?'#7ebcff':'#3fdcc3'}" stop-opacity=".55"/>
    <stop offset="1" stop-color="${i?'#3188e8':'#106b7d'}" stop-opacity=".05"/></linearGradient>`).join('')}</defs></svg>`;
  const [toolbar,status,body,tip]=panel.children;
  let data,timer,request,follow=true,cardPositions;
  const scrolls=()=>[...body.querySelectorAll('.ha-scroll,.ha-queue-grid,.ha-road-list,.ha-lift-grid')];
  const positions=()=>scrolls().map(el=>[el.scrollLeft,el.scrollTop]);
  function controls() {
    s.start=s.shift==='day'?8:20;
    toolbar.innerHTML=`<div class="ha-shift">${button('step',-1,hdtIcon('left'),false,'aria-label="上一工班"')}
      ${button('now','',s.date.slice(2)+' '+(s.start===8?'白班':'夜班'),false,'title="返回当前工班"')}
      ${button('step',1,hdtIcon('right'),false,'aria-label="下一工班"')}</div>${choices(s,'mode',modes,'tabs')}
      <div class="ha-actions"><label>自动刷新 <input type="checkbox" ${s.auto?'checked':''}></label>
        <button data-close-analysis aria-label="关闭实时分析">${hdtIcon('close')}</button></div>`;
  }
  function draw(reset=false) {
    tip.hidden=true;
    if(!data) return;
    const pos=reset?[]:(!s.detail && cardPositions)||positions();
    if(!s.detail) cardPositions=null;
    status.textContent=(data.first?timeText(data.first)+' – '+timeText(data.last)+' · ':'本工班暂无会话采样 · ')+notes[s.mode];
    body.innerHTML=({bridge:bridgePage,queue:queuePage,move:transportPanel,lift:liftPage})[s.mode](s,data);
    scrolls().forEach((el,i)=>{if(pos[i]) el.scrollTo(...pos[i]);});
  }
  function schedule() {
    clearTimeout(timer);
    if(s.auto && !signal.aborted) timer=setTimeout(()=>load(false),10500);
  }
  async function load(reset=true) {
    clearTimeout(timer);
    request?.abort();
    const current=request=new AbortController();
    const now=shiftAt(Date.now());
    if(follow && (s.date!==now.date || s.shift!==now.shift)) {
      Object.assign(s,now,{detail:''});
      controls();
      reset=true;
    }
    if(reset) {
      data=null;
      status.textContent='正在读取工班采样…';
      body.replaceChildren();
      tip.hidden=true;
    }
    try {
      const result=await query({hdt:'analysis',mode:s.mode,date:s.date,shift:s.shift,step:s.queueStep},current.signal);
      if(current.signal.aborted) return;
      data=result;
      draw(reset);
    } catch(error) {
      if(current.signal.aborted) return;
      status.textContent=(data?'刷新失败，保留上次结果 · ':'')+error.message;
      status.append(' ');
      status.insertAdjacentHTML('beforeend',button('retry','','重试'));
    }
    schedule();
  }
  toolbar.addEventListener('change',e=>{
    s.auto=e.target.checked;
    if(s.auto) load(false);
    else clearTimeout(timer);
  },{signal});
  panel.addEventListener('click',e=>{
    const target=e.target.closest('[data-ha]');
    if(!target) return;
    const {ha:key,value}=target.dataset;
    if(key==='retry') return load();
    if(key==='detail' && value) cardPositions=positions();
    if(key==='mode'||key==='now'||key==='step') {
      if(key==='step') {
        const time=Date.parse(s.date+'T'+pad(s.start)+':00:00+08:00')+Number(value)*43200000;
        Object.assign(s,shiftAt(time));
        const now=shiftAt(Date.now());
        follow=s.date===now.date&&s.shift===now.shift;
      } else if(key==='now') {
        follow=true;
        Object.assign(s,shiftAt(Date.now()));
      } else s.mode=value;
      s.detail='';
      controls();
      return load();
    }
    if(key==='QC'||key==='RTG') {
      if(!s[key==='QC'?'RTG':'QC'] && s[key]) return;
      s[key]=!s[key];
      s.detail='';
    } else if(key==='roadGroup') {
      s.roadGroup=s.roadGroup===Number(value)?-1:Number(value);
    } else {
      if(key==='liftType') s.liftGroup='全场';
      s[key]=typeof s[key]==='number'?Number(value):value;
    }
    if(key==='queueStep') return load();
    draw(key==='liftType'||key==='liftGroup'||key==='view');
  },{signal});
  let hideTip;
  function showTip(e) {
    clearTimeout(hideTip);
    const label=e.target.dataset.tip;
    tip.hidden=!label;
    if(!label) return;
    tip.textContent=label;
    const left=e.clientX+tip.offsetWidth+24>innerWidth?e.clientX-tip.offsetWidth-18:e.clientX+18;
    tip.style.left=Math.max(4,left)+'px';
    tip.style.top=Math.max(4,Math.min(innerHeight-tip.offsetHeight-8,e.clientY+10))+'px';
  }
  body.addEventListener('pointermove',e=>{if(e.pointerType!=='touch') showTip(e);},{signal});
  body.addEventListener('click',e=>{
    if(!e.target.dataset.tip) return;
    showTip(e);
    hideTip=setTimeout(()=>tip.hidden=true,3200);
  },{signal});
  body.addEventListener('pointerleave',()=>tip.hidden=true,{signal});
  let resizeTimer;
  window.addEventListener('resize',()=>{
    clearTimeout(resizeTimer);
    resizeTimer=setTimeout(()=>draw(),140);
  },{signal});
  signal.addEventListener('abort',()=>{
    clearTimeout(resizeTimer);clearTimeout(hideTip);clearTimeout(timer);request?.abort();
  },{once:true});
  controls();
  return load();
}
