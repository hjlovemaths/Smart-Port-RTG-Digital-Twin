import {esc,query,secondsText} from './smartport-hdt-analysis.js?v=3';
import {installVessel3D,shipTraits} from './smartport-hdt-ship-3d.js?v=5';

const traitIcons={
  danger:['危险','<path d="M12 1 23 12 12 23 1 12Z M12 7v6m0 2v2"/>'],
  tank:['罐箱','<rect x="2" y="2" width="20" height="20"/><circle cx="12" cy="12" r="8" fill="currentColor"/>'],
  cold:['冷藏','<path d="M12 1v22M2 6l20 12M2 18 22 6M9 3l3 3 3-3M9 21l3-3 3 3M3 10l4-1-1-4M21 14l-4 1 1 4M6 19l1-4-4-1M18 5l-1 4 4 1"/>'],
  frame:['框超','<path d="M5 3v18h14V3M2 4h6m8 0h6M2 12h20M5 9l-3 3 3 3m14-6 3 3-3 3"/>'],
  empty:['空箱','<rect x="3" y="2" width="18" height="20"/><path d="M6 2v20m12-20v20"/>']
};
function shipLegend(boxes,active) {
  return shipTraits.map(k=>{
    const [label,paths]=traitIcons[k];
    const reported=boxes.filter(b=>b.traits[k]!=null);
    const count=reported.filter(b=>b.traits[k]).length;
    const value=!reported.length?'—':reported.length<boxes.length?count+'+':count;
    const tip=label+' · '+(reported.length?'已上报 '+reported.length+' / '+boxes.length+' 箱':'未上报')+
      (count?' · 点选高亮':'');
    return `<button data-trait="${k}" title="${tip}" aria-pressed="${k===active}" ${count?'':'disabled'}>
      <svg viewBox="0 0 24 24" aria-hidden="true">${paths}</svg><small>${label}</small><b>${value}</b></button>`;
  }).join('');
}

const bayLabel=n=>String(n).padStart(2,'0');
const portToStarboard=(a,b)=>(a%2?a:-a)-(b%2?b:-b);
const bayHalves=b=>b%2?[b]:[b-1,b+1];

export function buildManifest(data) {
  const bays=new Map(), occupied=new Set(), boxes=[];
  function bay(n) {
    if(!bays.has(n)) bays.set(n,{n,limits:new Map(),cells:new Map(),count:0,holdCount:0});
    return bays.get(n);
  }
  function cell(b,r,t) {
    const cells=bay(b).cells, k=r*1000+t;
    if(!cells.has(k)) cells.set(k,{r,t,jobs:[]});
    return cells.get(k);
  }
  for(const [b,r,hold,deck] of data.limits) bay(b).limits.set(r,{hold,deck});
  for(const [b,r,t,size,kind,traits={}] of data.slots) {
    const item=cell(b,r,t);
    if(kind==='plan') item.plan=size;
    else {
      item.box=size;
      item.loaded=kind==='loaded';
      bay(b).count++;
      if(t<80) bay(b).holdCount++;
      item.traits=traits;
      boxes.push({b,r,t,size,traits});
      for(const half of bayHalves(b)) occupied.add(half+'/'+r+'/'+t);
    }
  }
  for(const [b,r,t,flow,done,seconds] of data.moves) cell(b,r,t).jobs.push({flow,done,seconds});
  const list=[...bays.values()].sort((a,b)=>a.n-b.n);
  for(const item of list) {
    const {n,limits,cells}=item;
    // A long cell may exist even if IECS supplied only the two short bay structures.
    if(n%2===0 && !limits.size) {
      const left=bays.get(n-1), right=bays.get(n+1);
      if(left && right) for(const [r,a] of left.limits) {
        const b=right.limits.get(r);
        if(b) limits.set(r,{hold:Math.min(a.hold,b.hold),deck:Math.min(a.deck,b.deck)});
      }
    }
    const rows=new Set(limits.keys()), tiers=new Set();
    const vacant={all:0,deck:0,hold:0};
    for(const [r,lim] of limits) {
      for(let i=1;i<=lim.hold+lim.deck;i++) {
        const t=i<=lim.hold?i*2:80+2*(i-lim.hold);
        tiers.add(t);
        if(!bayHalves(n).some(h=>occupied.has(h+'/'+r+'/'+t))) {
          vacant.all++;
          vacant[t<80?'hold':'deck']++;
        }
      }
    }
    for(const {r,t} of cells.values()) {rows.add(r);tiers.add(t);}
    item.rows=[...rows].sort(portToStarboard);
    item.tiers=[...tiers].sort((a,b)=>b-a);
    item.vacant=limits.size?vacant:null;
    item.counts={all:item.count,hold:item.holdCount,deck:item.count-item.holdCount};
  }
  const estimated=boxes.some(box=>!Number.isFinite(data.geometry?.centers?.[box.b]));
  const holdCount=list.reduce((sum,bay)=>sum+bay.holdCount,0);
  return {list,boxes,occupied,geometry:data.geometry,estimated,holdCount};
}

function berthGrid(item,manifest,zone,mode) {
  const tiers=item.tiers.filter(t=>zone==='all'||(zone==='hold'?t<80:t>=82));
  if(!tiers.length) return '<p>当前区域无贝位数据</p>';
  const size=Math.min(32,Math.max(16,Math.floor(355/Math.max(1,item.rows.length))));
  const rowLabels=item.rows.map(n=>`<span class="hs-axis">${bayLabel(n)}</span>`).join('');
  const lines=tiers.map(t=>{
    const cells=item.rows.map(r=>{
      const c=item.cells.get(r*1000+t), lim=item.limits.get(r);
      const valid=lim && (t<80?t<=2*lim.hold:t<=80+2*lim.deck);
      if(!valid && !c) return '<i></i>';
      const across=!c?.box && bayHalves(item.n).some(h=>manifest.occupied.has(h+'/'+r+'/'+t));
      const kind=c?.loaded?'loaded':c?.box?'box':across?'cross':c?.plan?'plan':'free';
      const details=[c?.box?c.box+' 尺'+(c.loaded?'已装船':'实箱'):across?'相邻贝占用':'',c?.plan?c.plan+' 尺计划装船':''];
      const tags=shipTraits.filter(k=>c?.traits?.[k]);
      details.push(...tags.map(k=>traitIcons[k][0]));
      const jobs=c?.jobs||[], durations=jobs.map(j=>j.seconds).filter(Number.isFinite);
      for(const j of jobs) details.push((j.flow==='LOAD'?'装船':'卸船')+(j.done?'已完成':'待完成')+
        (Number.isFinite(j.seconds)?' '+secondsText(j.seconds):''));
      const address=[item.n,r,t].map(bayLabel).join('');
      const label=bayLabel(item.n)+' 贝 '+bayLabel(r)+' 排 '+bayLabel(t)+' 层　'+
        (details.filter(Boolean).join(' · ')||'未记录实箱');
      const task=jobs.length||c?.plan||c?.loaded;
      const seconds=durations.length?Math.max(...durations):null;
      const symbol=mode==='duration'?(seconds===null?'':Math.floor(seconds/60)+'′'):
        c?.box?(c.box===20?'□':'◇'):across?'×':c?.plan?'+':'';
      return `<button data-cell="${address}" ${tags.length?'data-tags="'+tags.join(' ')+'"':''} aria-label="${esc(label)}" title="${esc(label)}"
        class="hs-${kind}${mode==='task' && task?' hs-job':''}${mode==='duration' && seconds!==null?' hs-timed':''}">${symbol}</button>`;
    }).join('');
    return `<span class="hs-tier">${bayLabel(t)}</span>${cells}`;
  });
  return `<div class="hs-grid" style="--rows:${item.rows.length};--cell:${size}px">${lines.join('')}<i></i>${rowLabels}</div>`;
}

// Orthographic projection in ship coordinates. Bow is always left; this
// local cutaway never moves the shared Kit camera or alters live visibility.
function paintManifest(canvas,manifest,info,selected,side,zone,address) {
  const w=canvas.clientWidth,h=canvas.clientHeight;
  if(!w || !h) return [];
  const dpr=Math.min(devicePixelRatio||1,2);
  canvas.width=w*dpr;canvas.height=h*dpr;
  const ctx=canvas.getContext('2d');
  ctx.scale(dpr,dpr);
  const {list,boxes}=manifest;
  const last=Math.max(...list.map(b=>b.n+(b.n%2?0:1)),1);
  const rows=Math.max(1,...list.map(b=>Math.max(b.rows.length,...b.rows)),Number(info.vslDeckmaxrows)||0);
  const width=Number(info.shipWidthUsed||info.shipWidth)||Math.max(12,rows*2.5);
  const length=Number(info.shipLengthUsed||info.shipLength)||Math.max(60,last*3.5);
  const visible=boxes.filter(s=>zone==='hold'?s.t<80:s.t>=82);
  const depth=visible.reduce((max,s)=>Math.max(max,s.t>=82?(s.t-80)/2:s.t/2),1);
  const angle=side ? .53 : Math.PI/2, sin=Math.sin(angle),cos=Math.cos(angle);
  const scale=Math.min((w-50)/length,(h-70)/(width*sin+(Math.max(15,depth*2.6)+9)*cos));
  if(scale<=0) return [];
  const L=length*scale,W=width*scale*sin, rise=scale*2.59*cos;
  const x0=(w-L)/2,y0=h/2+(Math.max(15,depth*2.6)-9)*scale*cos/2;
  const line=(x,y,x2,y2,color,weight=1)=>{
    ctx.beginPath();ctx.moveTo(x,y);ctx.lineTo(x2,y2);ctx.strokeStyle=color;ctx.lineWidth=weight;ctx.stroke();
  };
  function shade(x,y,a,b,c,d) {
    const g=ctx.createLinearGradient(x,y,a,b);
    g.addColorStop(0,c);g.addColorStop(1,d);return g;
  }
  const split=Number(info.bridgeBetween?.[0])||last;
  const pitch=L*.79/(last+1);
  const station=n=>x0+L*.101+n*pitch+(n>split?L*.065:0);
  const bridge=split<last?station(split)+pitch+.033*L:x0+L*.925;
  const ship=new Path2D();
  ship.moveTo(x0,y0);
  ship.bezierCurveTo(x0+.011*L,y0-.32*W,x0+.046*L,y0-.5*W,x0+.1*L,y0-.5*W);
  ship.lineTo(x0+.977*L,y0-.5*W);
  ship.quadraticCurveTo(x0+L,y0-.5*W,x0+L,y0-.34*W);
  ship.lineTo(x0+L,y0+.34*W);
  ship.quadraticCurveTo(x0+L,y0+.5*W,x0+.977*L,y0+.5*W);
  ship.lineTo(x0+.1*L,y0+.5*W);
  ship.bezierCurveTo(x0+.046*L,y0+.5*W,x0+.011*L,y0+.32*W,x0,y0);
  ctx.save();
  ctx.shadowColor='#102f3f88';ctx.shadowBlur=14;ctx.shadowOffsetY=10;
  ctx.translate(0,scale*8*cos);ctx.fillStyle='#743e39';ctx.fill(ship);ctx.restore();
  if(side) {
    ctx.save();ctx.translate(0,scale*6*cos);ctx.fillStyle='#172c3b';ctx.fill(ship);ctx.restore();
  }
  ctx.fillStyle=shade(0,y0-W/2,0,y0+W/2,'#657783','#344552');ctx.fill(ship);
  ctx.lineWidth=Math.max(2,scale*.7);ctx.strokeStyle='#142c3a';ctx.stroke(ship);
  ctx.save();ctx.clip(ship);
  for(let x=x0;x<x0+L;x+=Math.max(4,pitch)) line(x,y0-W/2,x,y0+W/2,'#152b394f');
  for(const sign of [-1,1]) {
    const y=y0+sign*W*.44;
    line(x0+L*.07,y,x0+L,y,'#b4c1c3');
    for(let i=0;i<28;i++) ctx.fillRect(x0+L*(.08+i*.033),y-2,4,4);
  }
  ctx.restore();
  for(const x of [x0+L*.046,x0+L*.066,x0+L*.98]) {
    ctx.beginPath();ctx.arc(x,y0,Math.max(1,W*.055),0,2*Math.PI);ctx.fillStyle='#253745';ctx.fill();ctx.strokeStyle='#c3d0d4';ctx.lineWidth=1;ctx.stroke();
  }
  const beam=W*.86/rows;
  function block(x,y,a,b,z,top,front,edge,ribs=false) {
    const X=x-a/2,Y=y-b/2-z;
    if(z>.1) {
      ctx.fillStyle=front;ctx.fillRect(X,Y+b,a,z);
      if(ribs) {
        for(let j=2;j<a;j+=3) line(X+j,Y+b,X+j,Y+b+z,'#ffffff19');
        ctx.strokeStyle='#0e335d';ctx.lineWidth=.7;ctx.strokeRect(X,Y+b,a,z);
      }
    }
    ctx.fillStyle=top;ctx.fillRect(X,Y,a,b);
    if(ribs) for(let j=2;j<a-1;j+=3) line(X+j,Y+1,X+j,Y+b-1,'#0b376638',.7);
    ctx.strokeStyle=edge;ctx.lineWidth=.7;ctx.strokeRect(X,Y,a,b);
  }
  const centered=new Set(list.filter(b=>b.rows.includes(0)||(!b.limits.size && rows%2)).map(b=>b.n));
  // Draw each recorded tier so an unreported lower box is never invented.
  const target=address && visible.find(s=>s.b===selected && s.r===address.r && s.t===address.t);
  const arranged=visible.map(s=>({...s,rank:!target||s.b!==selected?0:s===target?2:1,
    offset:(s.r%2?-1:1)*(s.r?Math.ceil(s.r/2)-(centered.has(s.b)?0:.5):0)
  })).sort((a,b)=>a.rank-b.rank || a.offset-b.offset || a.t-b.t);
  for(const box of arranged) {
    const level=box.t>=82?(box.t-80)/2:box.t/2;
    const x=station(box.b),y=y0+box.offset*beam-(level-1)*rise;
    const a=Math.min(pitch*(box.b%2?1.96:3.96),scale*box.size*.3048),b=beam*.96;
    if(target && !box.rank) {
      ctx.save();
      ctx.globalAlpha=.38;
      block(x,y,a*.986,b*.965,rise*.96,'#aecbdb','#62869c','#405e76',true);
      ctx.restore();
      continue;
    }
    const color=box.rank===2?'#ffcb42':box.b===selected?'#61f4de':zone==='hold'?'#86afc0':'hsl(210 65% '+(53+Math.min(level,8)*3)+'%)';
    block(x,y,a,b,rise,color,box.rank===2?'#e89919':'#1b538a','#133f68',true);
  }
  if(zone!=='hold') {
    const house=Math.min(.054*L,scale*10);
    block(bridge,y0,house,W*.76,4.5*rise,'#dbe3e7','#99aebc','#324b5a');
    block(bridge-house*.18,y0-4.5*rise,house*.65,W*.88,.7*rise,'#f4f6f4','#304e65','#5a758b');
    block(bridge+house*.34,y0-4.5*rise,house*.26,W*.26,rise,'#213b50','#ac5a45','#2c4251');
    for(let j=-4;j<=4;j++) {
      const y=y0+j*W*.087-5.2*rise;
      ctx.fillStyle='#48697d';ctx.fillRect(bridge-house*.45,y-W*.025,house*.12,W*.05);
      if(side) ctx.fillRect(bridge-house*.41+(j+4)*house*.093,y0+W*.38-3.4*rise,house*.06,rise*.33);
    }
  }
  const hit=[];
  for(const item of list) {
    const x=station(item.n),active=item.n===selected;
    hit.push({x,b:item.n});
    if(!active) continue;
    const half=pitch*(item.n%2?1:2),y=y0-W*.5-rise*depth-4,height=W+rise*depth+8;
    ctx.fillStyle='#71ffec28';ctx.fillRect(x-half,y,half*2,height);
    ctx.strokeStyle='#22f5da';ctx.lineWidth=2;ctx.strokeRect(x-half,y,half*2,height);
    line(x,y+height,x,y+height+8,'#104b5a');
    ctx.fillStyle='#103846';ctx.fillRect(x-31,y+height+8,62,21);
    ctx.fillStyle='white';ctx.font='bold 12px system-ui';ctx.textAlign='center';
    ctx.fillText('BAY '+bayLabel(item.n),x,y+height+23);
  }
  return hit;
}

export function installShipBays({sheet,content,openSheet,closeSheet,canPickBox}) {
  let current=null;
  function show(initial) {
    const signal=openSheet('船舶贝位详情');
    sheet.classList.add('hd-manifest');
    content.innerHTML=`<div class="hs-vessel">
      <aside></aside><section class="hs-water">
        <div class="hs-mode"><button data-pose="top" aria-pressed="true">俯视图</button><button data-pose="side" aria-pressed="false">侧视图</button><button data-pose="fly" aria-pressed="false">自由漫游</button>
          <button data-cutaway aria-pressed="false" title="隐藏甲板箱和舱盖，透视船体查看舱内实箱">舱内剖视</button></div>
        <output class="hs-hold-count" hidden></output>
        <canvas tabindex="0" aria-label="三维船舶及集装箱，开启右侧点选定位后可选箱，WASD 移动，Q 降 E 升，方向键转向，Home 复位"></canvas>
        <footer><span></span><span class="hs-controls">Alt＋左键环绕　中键平移　右键看向　滚轮推拉　WASD 移动　Q 降 E 升　F 聚焦　Home 复位</span></footer>
      </section>
    </div>
    <div class="hs-board">
      <div class="hs-bar">
        <button data-return aria-label="返回船舶专题">‹ 返回船舶</button>
        <button data-expand-bays aria-expanded="false">展开贝图</button>
        <select aria-label="跳转贝位" data-bay-list></select>
        <select aria-label="显示区域" data-zone><option value="all">全部层</option><option value="deck">甲板</option><option value="hold">舱内</option></select>
        <label><input type="checkbox" data-layer="task">任务箱位</label>
        <label><input type="checkbox" data-layer="duration">任务耗时</label>
        <div><button data-shift-bay="-1" aria-label="上一贝">‹</button><button data-shift-bay="1" aria-label="下一贝">›</button></div>
      </div>
      <div class="hs-strip" aria-label="船舶贝位列表"></div>
      <footer><div>□ 20 尺　◇ 40 / 45 尺　× 跨贝占用　<span>＋ 计划</span></div><output></output></footer>
    </div>`;
    const $=s=>content.querySelector(s);
    const strip=$('.hs-strip'), select=$('[data-bay-list]'), note=$('.hs-board output');
    if(matchMedia('(pointer:coarse)').matches) {
      const hint='单指旋转 · 双指缩放或平移 · 点「俯视图」复位';
      $('.hs-controls').textContent=hint;
      $('canvas').setAttribute('aria-label','三维船舶及集装箱，开启右侧点选定位后可选箱。'+hint);
    }
    let canvas=$('canvas'), model=null, trait='', address=null;
    let live=initial, manifest=null, selected=0, side=false, zone='all', mode='', hits=[];
    // The grid filter belongs to the user. A box pick changes only the
    // model, so either side of the hatch can be selected from the same grid.
    let manualCutaway=false,renderZone='all';
    let revision='', pending, lastSummary='';
    function summary() {
      const i=live.info||{}, total=i.taskCount;
      const percent=total>0 && Number.isFinite(i.finished)?Math.min(100,Math.round(i.finished/total*100)):null;
      const known=i.pictureCount!=null || manifest?.boxes.length;
      const sizes=[20,40,45].map(size=>known?manifest?.boxes.filter(s=>s.size===size).length:null);
      const teu=manifest && known?sizes[0]+2*(sizes[1]+sizes[2]):null;
      const boxes=manifest?.boxes||[];
      const sizeMetric=(feet,count)=>{
        const group=boxes.filter(b=>b.size===feet);
        return group.length && group.every(b=>b.traits.gp!=null)?
          [feet+'GP',group.filter(b=>b.traits.gp).length]:[feet+' 尺',count];
      };
      const html=`<h2>${esc(i.vslCnname||live.name)}</h2><b>${esc(i.vesselEnName||live.name)}</b>
        <p>${esc(i.scdIvoyage||'—')} / ${esc(i.scdEvoyage||'—')}</p>
        <strong>${esc(i.status||'状态待核实')}</strong>
        <div class="hs-rate"><span>任务进度</span><b>${percent===null?'—':percent+'%'}</b></div>
        <progress max="100" value="${percent||0}"></progress>
        <div class="hs-counts">${[['总任务',total],['已完成',i.finished],['卸船',i.discharging],['装船',i.loading]].map(([label,value])=>
          `<div><small>${label}</small><b>${esc(value)}</b></div>`).join('')}</div>
        <div class="hs-counts hs-sizes">${[sizeMetric(20,sizes[0]),['TEU',teu],sizeMetric(40,sizes[1]),
          ...(sizes[2]?[['45 尺',sizes[2]]]:[])].map(([label,value])=>
          `<div><small>${label}</small><b>${esc(value)}</b></div>`).join('')}</div>
        <div class="hs-legend" aria-label="特殊箱图例">${shipLegend(boxes,trait)}</div>
        <div class="hs-cranes" title="关联岸桥"><svg viewBox="0 0 32 24" aria-hidden="true"><path d="M1 7h30M9 2v20M19 2v20M9 18h10M4 3v8M9 3h10l10 4M25 7v8M22 15h6"/></svg>
          <b>${esc(i.cranes?.join('、')||'—')}</b></div>`;
      if(lastSummary!==html) $('.hs-vessel aside').innerHTML=lastSummary=html;
      $('.hs-water footer span').textContent=[i.stale?'数据待更新':'',i.pictureError||i.pictureSource,manifest?.estimated?'贝位间距为估算值':'',
        i.pictureUpdated?'船图 '+new Date(i.pictureUpdated).toLocaleTimeString('zh-CN',{timeZone:'Asia/Shanghai',hour12:false}):''].filter(Boolean).join(' · ')||(manifest?'船图已加载':'等待船图');
    }
    function draw() {
      if(!manifest) return;
      if(model) model.update(manifest,live.info,selected,renderZone,trait,address);
      else hits=paintManifest(canvas,manifest,live.info,selected,side,renderZone,address);
    }
    function highlight(n,scroll=true,box=null) {
      selected=n;
      address=box && {b:n,r:box.r,t:box.t};
      select.value=String(n);
      const list=manifest.list;
      const index=list.findIndex(b=>b.n===n);
      const occupied=box && list[index]?.cells.get(box.r*1000+box.t)?.box;
      if(occupied) manualCutaway=false;
      const revealHold=zone==='all' && (manualCutaway || (occupied && box.t<80));
      setModelZone(revealHold?'hold':zone);
      $('[data-shift-bay="-1"]').disabled=index<=0;
      $('[data-shift-bay="1"]').disabled=index<0||index===list.length-1;
      for(const card of strip.querySelectorAll('[data-hold-bay]')) {
        const active=Number(card.dataset.holdBay)===n;
        card.classList.toggle('hs-selected',active);
        card.querySelector('header button').setAttribute('aria-pressed',String(active));
        if(active && scroll) strip.scrollLeft=card.offsetLeft-(strip.clientWidth-card.offsetWidth)/2;
      }
      strip.querySelector('[data-cell][aria-pressed]')?.removeAttribute('aria-pressed');
      note.textContent=!list.length?'':mode==='duration'?
        (strip.querySelector('.hs-timed')?'显示任务生成至完成的分钟数，点格子查看明细':'所选区域暂无可核实的任务耗时'):
        mode==='task'?(strip.querySelector('.hs-job')?'金色框标记有任务记录的箱位':'所选区域暂无已定位的任务'):
        '点选贝位或箱格查看详情';
      if(box) {
        const target=strip.querySelector('[data-cell="'+[n,box.r,box.t].map(bayLabel).join('')+'"]');
        if(target) {
          target.setAttribute('aria-pressed','true');
          note.textContent=target.title;
          if(scroll) target.scrollIntoView({block:'nearest',inline:'nearest'});
        }
      }
      draw();
    }
    function markTraits() {
      for(const cell of strip.querySelectorAll('[data-tags]')) {
        cell.classList.toggle('hs-match',!!trait && cell.dataset.tags.split(' ').includes(trait));
      }
    }
    function setModelZone(region) {
      renderZone=region;
      const cut=region==='hold',toggle=$('[data-cutaway]');
      toggle.setAttribute('aria-pressed',String(cut));
      toggle.textContent=cut?'退出剖视':'舱内剖视';
      toggle.title=cut?'恢复甲板和船体':'隐藏甲板箱和舱盖，透视船体查看舱内实箱';
      const count=$('.hs-hold-count');
      count.hidden=!cut || !manifest;
      if(!count.hidden) {
        count.textContent=manifest.holdCount?`舱内实箱 ${manifest.holdCount} 箱`:'船图暂无舱内实箱记录';
        count.title=manifest.holdCount?'三维箱体按船壳轮廓适配，贝、排、层编号以船图为准':'';
      }
    }
    function changeZone(region) {
      zone=region;
      manualCutaway=false;
      address=null;
      if(manifest && !manifest.list.find(b=>b.n===selected)?.counts[zone])
        selected=manifest.list.find(b=>b.counts[zone])?.n??selected;
      $('select[data-zone]').value=region;
      renderBays(true);
    }
    function renderBays(scroll=false) {
      if(!manifest) return;
      const left=strip.scrollLeft, oldTop=new Map([...strip.querySelectorAll('[data-hold-bay]')].map(c=>[c.dataset.holdBay,c.lastElementChild.scrollTop]));
      const hasPicture=live.info.pictureTotal>0 && !live.info.stale && !live.info.unknownSlots && !live.info.duplicateSlots;
      strip.innerHTML=manifest.list.map(item=>`<section data-hold-bay="${item.n}">
        <header><button aria-label="选择 ${bayLabel(item.n)} 贝">${bayLabel(item.n)} <small>Bay</small></button>
        <span>实箱 <b>${live.info.pictureCount!=null||item.count?item.counts[zone]:'—'}</b></span>
        <span title="按船图和结构推算，已扣除跨贝占用">空箱位 <b>${hasPicture?esc(item.vacant?.[zone]):'—'}</b></span></header>
        <div class="hs-rack">${berthGrid(item,manifest,zone,mode)}</div>
        </section>`).join('')||'<p>暂无船图和贝位结构，等待同步</p>';
      for(const c of strip.querySelectorAll('[data-hold-bay]')) c.lastElementChild.scrollTop=oldTop.get(c.dataset.holdBay)||0;
      strip.scrollLeft=left;
      markTraits();
      // Updating task labels or refreshing the same manifest is not a bay change.
      const cell=address?.b===selected && manifest.list.find(b=>b.n===selected)?.cells.get(address.r*1000+address.t);
      highlight(selected,scroll,cell?address:null);
    }
    async function update(data) {
      if(!data || data.key!==initial.key) return closeSheet();
      live=data;
      const info=live.info||{};
      const schedule=info.scheduleId||info.vbtScdId;
      const next=JSON.stringify([schedule,live.layoutVersion,info.tasksUpdated,info.pictureUpdated,info.stale,
        info.shipLengthUsed??info.shipLength,info.shipWidthUsed??info.shipWidth,info.vslHatchmaxtiers,info.vslDeckmaxrows,
        info.bridgeBetween,info.bayAdjustments]);
      if(revision===next) {summary();return;}
      revision=next;
      pending?.abort();
      const request=pending=new AbortController();
      manifest=null;
      $('.hs-hold-count').hidden=true;
      hits=[];
      if(model) model.clear();else canvas.width=1;
      strip.innerHTML='<p>正在读取船图…</p>';
      select.disabled=true;
      select.replaceChildren();
      note.textContent='';
      summary();
      try {
        const plan=await query({shipBays:data.key},request.signal);
        if(request.signal.aborted) return;
        if(plan.key!==live.key || String(plan.schedule??'')!==String(schedule??'') ||
          plan.layoutVersion!==live.layoutVersion) throw Error('船期或船图已更新，等待重新同步');
        manifest=buildManifest(plan);
        if(trait && !manifest.boxes.some(b=>b.traits[trait])) trait='';
        const list=manifest.list;
        if(!list.some(item=>item.n===selected)) selected=list.find(item=>item.counts[zone])?.n||list[0]?.n||0;
        select.replaceChildren(...list.map(item=>new Option(bayLabel(item.n)+' 贝',item.n)));
        select.disabled=!list.length;
        summary();
        renderBays(true);
      } catch(error) {
        if(request.signal.aborted) return;
        strip.innerHTML=`<p>${esc(error.message)}　<button data-retry>重新读取</button></p>`;
      }
    }
    const viewer=new AbortController();
    const poseChanged=name=>{
      for(const b of content.querySelectorAll('[data-pose]')) b.setAttribute('aria-pressed',String(b.dataset.pose===name));
    };
    let observer;
    function fallback() {
      if(signal.aborted||observer) return;
      viewer.abort();
      model=null;
      const flat=canvas.cloneNode(false);
      flat.dataset.renderer='2d';
      flat.setAttribute('aria-label','二维船图，点击选择贝位');
      canvas.replaceWith(flat);
      canvas=flat;
      $('.hs-controls').textContent='3D 不可用 · 二维船图';
      $('[data-pose=fly]').hidden=true;
      poseChanged(side?'side':'top');
      observer=new ResizeObserver(draw);
      observer.observe(canvas);
      flat.onclick=e=>{
        if(!hits.length) return;
        const x=e.clientX-flat.getBoundingClientRect().left;
        highlight(hits.reduce((a,b)=>Math.abs(x-b.x)<Math.abs(x-a.x)?b:a).b);
      };
      draw();
    }
    try {
      model=installVessel3D(canvas,viewer.signal,(n,box)=>{
        if(!box || canPickBox()) highlight(n,true,box);
      },poseChanged,fallback);
    } catch(error) {console.warn(error);}
    if(!model) fallback();
    select.onchange=()=>highlight(Number(select.value));
    $('select[data-zone]').onchange=e=>changeZone(e.target.value);
    for(const input of content.querySelectorAll('[data-layer]')) input.onchange=()=>{
      mode=input.checked?input.dataset.layer:'';
      for(const box of content.querySelectorAll('[data-layer]')) box.checked=box.dataset.layer===mode;
      renderBays();
    };
    $('.hs-vessel').onclick=e=>{
      const kind=e.target.closest('[data-trait]')?.dataset.trait;
      if(kind) {
        trait=trait===kind?'':kind;
        summary();markTraits();highlight(selected,false);
        canvas.focus({preventScroll:true});
        return;
      }
      if(e.target.closest('[data-cutaway]')) {
        const next=renderZone!=='hold';
        if(zone!=='all') changeZone('all');
        manualCutaway=next;
        if(manifest) highlight(selected,false);
        else setModelZone(next?'hold':'all');
        canvas.focus({preventScroll:true});
        return;
      }
      const pose=e.target.closest('[data-pose]');
      if(!pose) return;
      side=pose.dataset.pose==='side';
      if(model) {
        canvas.focus({preventScroll:true});
        return model.fit(pose.dataset.pose);
      }
      poseChanged(pose.dataset.pose);
      draw();
    };
    $('.hs-board').onclick=e=>{
      const button=e.target.closest('button');
      if(button?.hasAttribute('data-return')) return closeSheet();
      if(button?.hasAttribute('data-expand-bays')) {
        const expanded=sheet.classList.toggle('hs-expanded');
        button.setAttribute('aria-expanded',String(expanded));
        button.textContent=expanded?'收起贝图':'展开贝图';
        const picked=strip.querySelector('[data-cell][aria-pressed=true]');
        picked?.scrollIntoView({block:'nearest',inline:'nearest'});
        return;
      }
      if(button?.hasAttribute('data-retry')) {revision='';return update(live);}
      if(!manifest) return;
      if(button?.dataset.shiftBay) {
        const index=manifest.list.findIndex(b=>b.n===selected);
        const to=manifest.list[index+Number(button.dataset.shiftBay)];
        if(to) highlight(to.n);
      }
      const card=e.target.closest('[data-hold-bay]');
      if(!card) return;
      const n=Number(card.dataset.holdBay),code=button?.dataset.cell?.slice(bayLabel(n).length);
      const cell=code?{r:Number(code.slice(0,2)),t:Number(code.slice(2))}:null;
      highlight(n,!code,cell);
    };
    strip.onwheel=e=>{
      if(e.deltaX||e.shiftKey||e.ctrlKey) return;
      const rack=e.target.closest('.hs-rack');
      if(rack && (e.deltaY<0?rack.scrollTop>0:rack.scrollTop+rack.clientHeight<rack.scrollHeight-1)) return;
      strip.scrollLeft+=e.deltaY;
      e.preventDefault();
    };
    signal.addEventListener('abort',()=>{
      pending?.abort();
      viewer.abort();
      observer?.disconnect();
      sheet.classList.remove('hd-manifest','hs-expanded');
      current=null;
    },{once:true});
    current=update;
    $('[data-return]').focus({preventScroll:true});
    update(live);
  }
  return {show,update(data){current?.(data);}};
}
