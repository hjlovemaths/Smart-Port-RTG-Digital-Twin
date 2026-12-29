import {hdtIcon,portMark,fleetDefs,fleetArt} from './smartport-hdt-art.js?v=2';
import {installYards} from './smartport-hdt-yard.js?v=13';
import {types,esc,localTime,timeText,secondsText,query,stats,table,reportBody,showTracks} from './smartport-hdt-analysis.js?v=4';
import {analysis} from './smartport-hdt-realtime.js?v=3';
import {installShips} from './smartport-hdt-ships.js?v=11';
import {installTrucks} from './smartport-hdt-trucks.js?v=15';
import {installVehicles} from './smartport-hdt-vehicles.js?v=10';
import {installQuay} from './smartport-hdt-quay.js?v=6';

const shortTabs={home:'总览',yard:'堆场',ships:'船舶',sim:'仿真',reports:'报表',analysis:'分析'};
const tabs = {home:'全局总览',yard:'堆场专题',ships:'船舶专题',sim:'生产仿真',reports:'电子报表',analysis:'实时分析'};
const tools = {
  search:['⌕','快捷搜索'], back:['↶','上次设备'], tour:['✣','自动巡航'], history:['◷','历史回溯'],
  road:['≋','道路通行'], view:['2D','切换俯视与斜视'], locate:['⊕','点选定位'], home:['⌂','全景复位'],
  orbit:['⟳','定点环视'], settings:['⚙','显示选项'], more:['···','更多工具']
};
const compactLabels={search:'搜索',locate:'点选定位',view:'切换视角',home:'复位',settings:'显示',more:'更多'};
const reports = {rtg:'场桥作业',qc:'岸桥作业',rtgUse:'场桥使用',qcUse:'岸桥使用',overview:'场桥概况',wait:'场桥等待',fuel:'场桥油耗'};
const slotPattern=/^[A-Z0-9]{2}\d{2}[1-6][1-9]$/;
const formatStamp=value=>value?String(value).replace('T',' ').slice(0,19):'—';

function addressStrip(slot) {
  if(!slotPattern.test(slot)) return '';
  const parts=[slot.slice(0,2),slot.slice(2,4),slot[4],slot[5]];
  return `<div class="hd-address" aria-label="场箱位">${['堆','贝','排','层'].map((label,i)=>
    `<span><b>${esc(parts[i])}</b>${label}</span>`).join('')}</div>`;
}

function boxNumber(value) {
  const number=String(value||'');
  if(!/^[A-Z]{4}\d{7}$/.test(number)) return esc(number||'—');
  return `<span>${number.slice(0,3)}</span><i>${number[3]}</i>${number.slice(4,10)}<i>${number[10]}</i>`;
}

function boxIdentity(row) {
  const type=({GP:'干货箱',RF:'冷藏箱',TK:'罐箱',FR:'框架箱',OT:'开顶箱'})[row.iycCtypecd]||row.iycCtypecdN||row.iycCtypecd;
  const load=({F:'重箱',E:'空箱',1:'空箱',2:'重箱'})[row.iycEffg]||row.iycEffg;
  return `<div class="hd-box-id">
    <div class="hd-box-meta"><span>箱经营人　<b>${esc(row.iycCstCopercd)}</b></span><strong>${esc(load||'空重未知')}</strong></div>
    <h3>${boxNumber(row.iycCntrno)}</h3>
    <div class="hd-box-meta"><span>ISO　<b>${esc(row.iycIsocd)}</b></span><span>${esc(type)}</span>
    <span>${esc(row.iycCszCsizecd)} 英尺</span></div></div>`;
}

function boxDetails(row) {
  const field=(key,value)=>`<div><dt>${key}</dt><dd>${esc(value||'—')}</dd></div>`;
  return `<dl class="hd-box-fields">
      ${field('进口船舶',row.iycImportvslcnname||row.iycImportvslenname)}${field('进口航次',row.iycImportvoyage)}
      ${field('出口船舶',row.iycExportvslcnname||row.iycExportvslenname)}${field('出口航次',row.iycExportvoyage)}
      ${field('箱重',row.iycCweight?row.iycCweight+' kg':null)}${field('目的港',row.iycDstport)}
    </dl>
    <details class="hd-box-extra"><summary>更多箱务信息</summary>
      <dl class="hd-box-fields">${field('在场状态',row.iycTypeN)}${field('过境标志',row.iycThroughflagN)}
      ${field('危险品代码',row.iycDtpDnggcd)}${field('箱型代码',row.iycCtypecd)}
      ${field('入库时间',formatStamp(row.iycInsertdt))}${field('记录更新',formatStamp(row.iycLstupddt))}</dl>
    </details>`;
}

function options(items,selected) {
  return Object.entries(items).map(([k,label])=>`<option value="${esc(k)}" ${k===selected?'selected':''}>${esc(label)}</option>`).join('');
}
function shiftAt(now) {
  const date = localTime(now-8*3600000);
  return {date:date.slice(0,10),shift:Number(date.slice(11,13))<12?'day':'night'};
}
function shiftControls(shift) {
  return `<button data-shift="-1" aria-label="上一工班">${hdtIcon('left')}</button>
    <input aria-label="作业日期" type="date" value="${shift.date}">
    <select aria-label="工班">${options({day:'白班 08–20',night:'夜班 20–08',full:'24H · 08 起'},shift.shift)}</select>
    <button data-shift="1" aria-label="下一工班">${hdtIcon('right')}</button>`;
}
function bindShift(scope,shift,change) {
  const date=scope.querySelector('input[type=date]'), kind=scope.querySelector('[aria-label="工班"]');
  date.onchange=kind.onchange=()=>{
    if(!date.value) return;
    Object.assign(shift,{date:date.value,shift:kind.value});
    change();
  };
  for(const button of scope.querySelectorAll('[data-shift]')) button.onclick=()=>{
    const step=Number(button.dataset.shift);
    if(kind.value==='full' || (kind.value==='night')===(step===1)) {
      date.valueAsNumber+=step*86400000;
    }
    if(kind.value!=='full') kind.value=kind.value==='day'?'night':'day';
    date.onchange();
  };
}
function safeError(target,error) {
  if(error.name!=='AbortError') target.textContent=error.message || '读取失败';
}
function boxAddress(slot) {
  return slot.block+String(slot.bay).padStart(2,'0')+slot.row+slot.level;
}

function adjacentBox(slot,lanes,step,height) {
  if(!lanes) return '';
  const row=Number(slot[4]), level=Number(slot[5]);
  const levels=r=>(lanes[r]||[]).map(Number).filter(n=>Number.isInteger(n)&&n>=1&&n<=9);
  if(height) {
    const candidates=levels(row).filter(n=>(n-level)*height>0);
    if(candidates.length) return slot.slice(0,5)+(height>0?Math.min(...candidates):Math.max(...candidates));
  } else if(step) {
    // Skip empty rows. A shorter neighbouring stack selects its nearest occupied tier.
    for(let r=row+step;r>=1&&r<=6;r+=step) {
      const cells=levels(r);
      if(cells.length) {
        cells.sort((a,b)=>Math.abs(a-level)-Math.abs(b-level)||a-b);
        return slot.slice(0,4)+r+cells[0];
      }
    }
  }
  return '';
}

function bayGrid(block,bay,lines,selected='') {
  const cells=[];
  const lanes=new Map(Object.entries(lines).map(([k,levels])=>[Number(k),new Set(levels.map(Number))]));
  const height=Math.min(9,Math.max(6,Number(selected[5]||0),...Object.values(lines).flat().map(Number).filter(Number.isFinite)));
  for(let z=height;z>=1;z--) {
    for(let row=1;row<=6;row++) {
      const occupied=lanes.get(row)?.has(z);
      const slot=boxAddress({block,bay:Number(bay),row,level:z});
      const label=`${row} 排 ${z} 层 · ${occupied?'有箱':'空位'}`;
      cells.push(`<button data-box="${esc(slot)}" title="${label}" aria-label="${label}"
        ${selected?`aria-pressed="${selected===slot}"`:''} ${occupied?'':'disabled'}>${occupied?z:''}</button>`);
    }
  }
  const axis=selected?[1,2,3,4,5,6].map(i=>`<span>${i}排</span>`).join(''):'';
  return `<div class="hd-grid">${cells.join('')}${axis}</div>`;
}

function timeline(rows,shift) {
  const start=Date.parse(shift.date+(shift.shift==='night'?'T20:00:00':'T08:00:00')+'+08:00');
  const length=shift.shift==='full'?24:12;
  const dots=rows.map((r,i)=>{
    const t=Date.parse(r.oisCompletionTimeStr.replace(' ','T')+'+08:00');
    if(!Number.isFinite(t)) return '';
    const percent=(t-start)/3600000/length*100;
    return `<button data-jump="${i}" style="left:${percent}%" title="${esc(r.oisCompletionTimeStr)} · ${esc(r.opModeStr)}"></button>`;
  });
  return `<div class="hd-axis"><span>${timeText(start).slice(0,5)}</span><div>${dots.join('')}</div><span>${timeText(start+length*3600000).slice(0,5)}</span></div>`;
}

// Native touch/trackpad scrolling stays intact. For a mouse, capture the
// strip only after a horizontal drag, preserving ordinary clicks and focus.
function installStripPan(root) {
  const strips=[
    '.hd-top nav','.hd-scroll','.hv-tabs','.hv-groups','.hy-cards','.hy-filters','.hy-bays','.hy-controls',
    '.ht-cards','.ht-route','.ht-work header','.ht-groups','.ht-summary','.he-path','.he-main','.he-panel header',
    '.hq-items','.hq-bar','.hq-types','.hq-states','.hd-dock footer>div','.hr-events',
    '.hs-strip','.hs-mode','.ha-strip>.ha-scroll','.ha-tabs','.ha-segments'
  ].join(',');
  let drag, suppressed;
  function scroller(node) {
    for(let el=node.closest(strips);el && root.contains(el);el=el.parentElement?.closest(strips)) {
      if(el.scrollWidth>el.clientWidth+2 && /auto|scroll/.test(getComputedStyle(el).overflowX)) return el;
    }
    return null;
  }
  root.addEventListener('pointerdown',e=>{
    suppressed=null;
    if(e.pointerType!=='mouse' || e.button!==0 || e.target.closest('.hr-slider,input,textarea,select,[contenteditable]')) return;
    const el=scroller(e.target);
    if(el) drag={el,id:e.pointerId,x:e.clientX,y:e.clientY,left:el.scrollLeft,active:false};
  },true);
  window.addEventListener('pointermove',e=>{
    if(drag?.id!==e.pointerId) return;
    const dx=e.clientX-drag.x;
    const {el}=drag;
    if(!drag.active) {
      if(Math.abs(dx)<6 || Math.abs(dx)<Math.abs(e.clientY-drag.y)) return;
      if(!el.isConnected || !e.buttons) {drag=null;return;}
      drag.active=true;
      el.classList.add('hd-scrolling');
      el.setPointerCapture(e.pointerId);
    }
    e.preventDefault();
    el.scrollLeft=drag.left-dx;
  },true);
  function end(e) {
    if(!drag || (e.pointerId!=null && e.pointerId!==drag.id)) return;
    if(drag.active) {
      drag.el.classList.remove('hd-scrolling');
      if(e.type==='pointerup') suppressed=drag.el;
    }
    drag=null;
  }
  for(const type of ['pointerup','pointercancel','lostpointercapture','blur']) window.addEventListener(type,end,true);
  root.addEventListener('click',e=>{
    if(suppressed?.contains(e.target) && e.detail) {
      e.preventDefault();e.stopImmediatePropagation();
    }
    suppressed=null;
  },true);
  root.addEventListener('wheel',e=>{
    if(e.deltaX || !e.deltaY || e.shiftKey || e.ctrlKey || e.target.closest('.hr-slider,select,input,.hs-rack')) return;
    const el=scroller(e.target);
    if(!el || !el.matches('.ht-cards,.ht-route,.hv-tabs,.hv-groups,.hy-bays,.hy-cards,.hq-items,.he-path,.hr-events')) return;
    if(el.scrollHeight>el.clientHeight+3) return;
    e.preventDefault();
    el.scrollLeft+=e.deltaY*(e.deltaMode===1?30:e.deltaMode===2?el.clientWidth:1);
  },{capture:true,passive:false});
}

export function installHdt(card, account) {
  const root=document.createElement('section');
  root.id='hdt';
  installStripPan(root);
  root.innerHTML=`
    ${fleetDefs}
    <header class="hd-top"><strong>${portMark}外四<span>数字孪生</span></strong>
      <nav aria-label="工作台">${Object.entries(tabs).map(([k,label])=>`<button data-tab="${k}" aria-label="${label}" data-short="${shortTabs[k]}">${hdtIcon(k)}${label}</button>`).join('')}</nav>
      <output class="hd-link"></output><time class="hd-clock" title="上海时间"></time>
      ${[['console','监视'],['agent','助手'],['account','管理']].map(([k,label])=>
        `<button data-tool="${k}" aria-label="${label}" title="${label}">${hdtIcon(k)}<span>${label}</span></button>`).join('')}
    </header>
    <aside class="hd-tools" aria-label="场景工具">${Object.entries(tools).map(([k,[icon,title]])=>
      `<button data-tool="${k}" ${k in compactLabels?'data-caption="'+compactLabels[k]+'"':''} title="${title}" aria-label="${title}">${k==='view'?icon:hdtIcon(k==='home'?'reset':k)}</button>`).join('')}</aside>
    <aside class="hd-pop" id="hd-tool-panel" hidden></aside>
    <button class="hd-list-return" data-fleet-return hidden></button>
    <div class="hd-toast" role="status" hidden></div>
    <section class="hd-sheet" hidden><header><h2></h2><button aria-label="关闭面板">${hdtIcon('close')}</button></header><div class="hd-content"></div></section>
    <section class="hd-dock"></section>`;
  const $=selector=>root.querySelector(selector);
  const dock=$('.hd-dock'), sheet=$('.hd-sheet'), content=$('.hd-content'), pop=$('.hd-pop');
  const toast=$('.hd-toast');
  const returnButton=$('.hd-list-return');
  const video=document.getElementById('remote-video');
  let updatingLabels=false;
  const reportShift=shiftAt(Date.now());
  const clock=$('.hd-clock'), link=$('.hd-link');
  function tickClock() {
    if(!root.isConnected) return;
    if(!document.hidden) {
      const stamp=localTime(Date.now());
      clock.dateTime=stamp.slice(0,19)+'+08:00';
      clock.textContent=stamp.slice(11,19);
      clock.title=stamp.slice(0,10)+' · 上海时间';
    }
    setTimeout(tickClock,1010-Date.now()%1000);
  }
  let tab='home',snapshot=null,selected='',previous='',live=null,mode='tasks',popup='',request=null;
  let dockRequest=null,toastTime,updateTime,orbitTimer,locating=null,topView=false,dockSignature='';
  let lastCrane='',reportKind='rtg';
  const tool=name=>$('[data-tool="'+name+'"]');
  const setPressed=(name,value)=>tool(name).setAttribute('aria-pressed',String(value));
  // Navigation and the workspace can initialise in either order. Move the
  // existing toggle so its live map, handlers and expanded state stay intact.
  function dockMap() {
    const toggle=document.getElementById('web-device-map-toggle');
    if(!toggle) return;
    toggle.dataset.caption='设备地图';
    toggle.setAttribute('aria-label','设备地图');
    toggle.title='设备地图';
    toggle.innerHTML=hdtIcon('map');
    tool('search').after(toggle);
  }
  if(document.getElementById('web-device-map-toggle')) dockMap();
  else window.addEventListener('smartport-map-ready',dockMap,{once:true});
  const touch=matchMedia('(pointer:coarse)').matches;
  root.classList.toggle('hd-touch',touch);
  function currentTab(name) {
    for(const b of root.querySelectorAll('[data-tab]')) b.setAttribute('aria-current',String(b.dataset.tab===name));
  }
  let yardRequest;
  function closePop() {
    if(yardRequest) {
      yardRequest.abort();
      yardRequest=null;
      pop.replaceChildren();
    }
    if(popup) tool(popup)?.setAttribute('aria-expanded','false');
    popup='';
    pop.hidden=true;
  }
  if(touch && window.visualViewport) {
    // iPad's software keyboard reduces the visual viewport without changing
    // the layout viewport. Leave matching rows reachable below the input.
    const viewport=window.visualViewport;
    const fitKeyboard=()=>{
      const keyboard=viewport.scale===1 && document.activeElement?.matches('input,textarea')?
        Math.max(0,innerHeight-viewport.height-viewport.offsetTop):0;
      root.style.setProperty('--keyboard',keyboard+'px');
    };
    viewport.addEventListener('resize',fitKeyboard);
    viewport.addEventListener('scroll',fitKeyboard);
    root.addEventListener('focusin',fitKeyboard);
    root.addEventListener('focusout',()=>requestAnimationFrame(fitKeyboard));
  }
  function closeAuxiliary() {
    document.body.classList.remove('hd-agent','hd-account','hd-console');
    for(const name of ['agent','account','console']) setPressed(name,false);
    if(touch) document.querySelector('#web-device-map-toggle[aria-expanded=true]')?.click();
  }
  for(const name of ['settings','search','more']) {
    tool(name).setAttribute('aria-controls',pop.id);
    tool(name).setAttribute('aria-expanded','false');
  }
  const follow=key=>window.dispatchEvent(new CustomEvent('smartport-monitor-follow',{detail:key}));
  const ships=installShips(root,video,dock,follow,{sheet,content,openSheet,closeSheet,canPickBox:()=>!!locating});
  const trucks=installTrucks(root,dock,shiftAt,follow,video);
  let preferredTop=false;
  const deviceKey=key=>typeof key==='string' && /^(qc|rtg|vehicle|worker|ship)\//.test(key);
  const fleet=installVehicles({dock,sheet,content,openSheet,closeSheet});
  const quay=installQuay({root,dock,video,follow,shiftAt,reportShift});
  function setTop(plan) {
    topView=plan;
    if(tab!=='ships') preferredTop=plan;
    const button=tool('view');
    button.textContent=plan?'2D':'3D';
    button.dataset.current=plan?'2d':'3d';
    const title=tab==='ships'?'泊位总览已锁定':plan?'当前为 2D 俯视，切换到 3D 斜视':'当前为 3D 斜视，切换到 2D 俯视';
    button.title=title;
    button.setAttribute('aria-label',title);
    tool('orbit').disabled=plan || tab==='ships';
    if(plan) stopOrbit();
  }
  const yards=installYards({root,card,dock,sheet,content,video,openSheet,closeSheet,notify,stopOrbit,highlight,
    isTop:()=>topView,setTop,inspectedSlot:()=>activeSlot});
  setTop(false);
  window.addEventListener('smartport-roam-mode',()=>{
    if(card.roam?.active && tab!=='ships') {
      setTop(false);
      if(tab==='yard') {yards.manual(!!activeSlot || !!yards.selected());yards.paintView();}
    }
  });
  function notify(text) {
    clearTimeout(toastTime);
    toast.textContent=text;
    toast.hidden=false;
    toastTime=setTimeout(()=>toast.hidden=true,3500);
  }
  function closeSheet(clearMark=true) {
    if(sheet.classList.contains('hd-manifest')) setLocating(false);
    request?.abort();
    fleet.close();
    if(sheet.classList.contains('hd-box')) {
      if(clearMark) {
        section=null;
        highlight('');
      }
      activeSlot='';
      clearTimeout(resizeTimer);
      sheet.classList.remove('hd-box','hd-fold');
    }
    sheet.classList.remove('hd-areas');
    sheet.classList.remove('hd-analysis');
    currentTab(tab);
    sheet.hidden=true;
    delete sheet.dataset.workspace;
    content.replaceChildren();
    root.classList.remove('hd-modal');
  }
  function openSheet(title,clearMark=true,activeTab=tab) {
    trucks.exitReplay();
    quay.exitReplay();
    closeSheet(clearMark);
    closePop();
    if(touch) closeAuxiliary();
    currentTab(activeTab);
    request=new AbortController();
    sheet.hidden=false;
    if(activeTab==='reports'||activeTab==='sim') sheet.dataset.workspace=activeTab;
    root.classList.add('hd-modal');
    sheet.querySelector('h2').textContent=title;
    content.textContent='正在读取…';
    return request.signal;
  }
  sheet.querySelector('button').onclick=()=>closeSheet();
  window.addEventListener('keydown',event=>{
    if(activeSlot && !sheet.classList.contains('hd-fold') && !event.altKey && !event.ctrlKey && !event.metaKey &&
       !event.target.closest?.('input,select,textarea,[contenteditable]')) {
      const key={ArrowLeft:'step="-1"',ArrowRight:'step="1"',ArrowUp:'height="1"',ArrowDown:'height="-1"'}[event.key];
      if(key) {
        event.preventDefault();
        event.stopImmediatePropagation();
        content.querySelector('[data-'+key+']')?.click();
        return;
      }
    }
    if(event.key!=='Escape') return;
    if(event.target.matches?.('input[type=search]') && event.target.value) {
      event.preventDefault();
      event.stopImmediatePropagation();
      event.target.value='';
      event.target.dispatchEvent(new Event('input',{bubbles:true}));
      return;
    }
    if(!pop.hidden) {
      event.stopImmediatePropagation();
      closePop();
      return;
    }
    if(locating) {
      event.stopImmediatePropagation();
      setLocating(false);
      return;
    }
    if(quay.replaying()) {
      event.stopImmediatePropagation();
      quay.exitReplay();
      return;
    }
    if(sheet.classList.contains('hd-analysis')) {
      event.stopImmediatePropagation();
      const close=content.querySelector('.ha-close');
      if(close) close.click();
      else closeSheet();
      return;
    }
    if(tab==='yard' && sheet.hidden && yards.selected()) {
      event.stopImmediatePropagation();
      highlight('');
      return;
    }
    if(sheet.hidden) return;
    event.stopImmediatePropagation();
    closeSheet();
  },true);
  root.addEventListener('keydown',e=>{
    if((e.key==='Enter'||e.key===' ') && e.target.matches?.('.hr-section [data-box]')) {
      e.preventDefault();
      inspect(e.target.dataset.box);
    }
    if(e.key==='Escape') {closeSheet();closePop();}
    e.stopPropagation();
  });
  for(const type of ['pointerdown','pointerup','mousedown','mouseup','wheel','keyup','keypress','dblclick'])
    root.addEventListener(type,e=>e.stopPropagation());

  // After a rapid ship swipe, mobile Chrome sometimes suppresses the
  // following click as a fling stop. Accept a stationary one-finger tab
  // tap on release. Keep scrolling, multi-touch and mouse clicks native.
  const tabBar=root.querySelector('.hd-top nav');
  let tabTap;
  tabBar.addEventListener('touchstart',e=>{
    tabTap=null;
    const button=e.target.closest('[data-tab]');
    if(tab==='ships' && button && e.touches.length===1) {
      const {identifier,clientX,clientY}=e.touches[0];
      tabTap={button,identifier,clientX,clientY,at:e.timeStamp};
    }
  },{passive:true});
  tabBar.addEventListener('touchcancel',()=>{tabTap=null;});
  tabBar.addEventListener('touchend',e=>{
    const tap=tabTap;
    tabTap=null;
    if(!tap || e.touches.length || !e.cancelable || e.timeStamp-tap.at>600) return;
    const {identifier,clientX,clientY}=e.changedTouches[0];
    if(identifier!==tap.identifier || Math.hypot(clientX-tap.clientX,clientY-tap.clientY)>8 ||
       !tap.button.contains(document.elementFromPoint(clientX,clientY))) return;
    e.preventDefault();
    tap.button.click();
  },{passive:false});

  // A live snapshot can arrive between finger down and the synthesized
  // click. Keep the current hit targets until the interaction is finished.
  const heldControls=new Set();
  let nextOverview,refreshTimer;
  root.addEventListener('pointerdown',event=>{
    if(!event.target.closest('.hd-dock,.hd-vehicles,.hd-areas,.hd-fleet')) return;
    clearTimeout(refreshTimer);
    heldControls.add(event.pointerId);
  },true);
  function releaseControls(event) {
    if(event.type==='blur') heldControls.clear();
    else if(!heldControls.delete(event.pointerId)) return;
    if(heldControls.size || !nextOverview) return;
    refreshTimer=setTimeout(()=>{
      const latest=nextOverview;
      nextOverview=null;
      if(latest) card.hdt.overview(latest);
    },60);
  }
  for(const type of ['pointerup','pointercancel','blur']) window.addEventListener(type,releaseControls,true);

  async function navigate(body) {
    quay.exitReplay();
    trucks.manual();
    if(tab==='ships') return;
    if(card.roam?.active) await card.roam.exit();
    const res=await fetch('/api/smartport-agent/navigate',{
      method:'POST',headers:{'Content-Type':'application/json'},body:JSON.stringify(body)
    });
    const result=await res.json();
    if(!res.ok) throw Error(result.detail || '相机暂不可用');
    return result;
  }
  function stopOrbit() {
    clearTimeout(orbitTimer);
    orbitTimer=null;
    setPressed('orbit',false);
  }
  async function orbit() {
    if(document.hidden || !orbitTimer || trucks.playing() || quay.replaying()) return stopOrbit();
    try {
      await navigate({orbit_x:-4});
      if(orbitTimer) orbitTimer=setTimeout(orbit,125);
    } catch(error) {stopOrbit();notify(error.message);}
  }
  function setLocating(enabled) {
    if(locating) {
      locating.abort();
      if(scenePick && sheet.classList.contains('hd-box')) closeSheet();
      toast.hidden=true;
    }
    locating=enabled?new AbortController():null;
    setPressed('locate',enabled);
    if(enabled && !sheet.classList.contains('hd-manifest')) notify(touch?'轻点箱子查看详情，再点「点选定位」退出':'点击箱子查看箱信息，点击空地定位，按 Esc 退出');
  }
  function locate(point) {
    if(trucks.playing() || quay.replaying()) return true;
    return !locating && tab==='ships' && ships.pick(point);
  }
  function locateGround(point) {
    if(!locating || tab==='ships') return;
    navigate({view_mode:'locate',x:point.x,y:point.y}).catch(e=>notify(e.message));
  }
  function showTools(name,html) {
    const shown=popup===name && !pop.hidden;
    closePop();
    if(shown) return false;
    if(touch) closeAuxiliary();
    popup=name;
    pop.dataset.panel=name;
    tool(name)?.setAttribute('aria-expanded','true');
    pop.onchange=null;
    pop.hidden=false;
    pop.innerHTML=`<button class="hd-close" aria-label="关闭工具">${hdtIcon('close')}</button>${html}`;
    pop.querySelector('.hd-close').onclick=closePop;
    return true;
  }
  function moreTools() {
    const shortcuts=['view','settings','back','tour','history','road','orbit']
      .filter(key=>tool(key).offsetHeight===0);
    const roam=card.roam && !card.roam.active?
      '<button data-tool="walk"><span aria-hidden="true">↟</span>步行巡检</button><button data-tool="fly"><span aria-hidden="true">↗</span>自由飞行</button>':'';
    const full=document.fullscreenEnabled?
      `<button data-tool="fullscreen"><span aria-hidden="true">⛶</span>${document.fullscreenElement?'退出全屏':'全屏显示'}</button>`:'';
    showTools('more',`<h3>更多工具</h3><div class="hd-shortcuts">${shortcuts.map(key=>
      `<button data-shortcut="${key}"><span aria-hidden="true">${key==='view'?tools[key][0]:hdtIcon(key)}</span>${
        key==='orbit'&&orbitTimer?'停止环视':key==='tour'&&card.roam?.active?'退出漫游':tools[key][1]}</button>`).join('')}${roam}${full}</div>
      <p>${touch?'单指拖动旋转视角，双指平移或缩放。':'左键环绕，中键平移，滚轮缩放。'}开启「点选定位」后可连续点箱。</p>`);
  }

  function search() {
    if(tab==='yard') {
      if(!showTools('search',`<h3>${hdtIcon('search')}堆场查询</h3><div class="hy-search"></div>`)) return;
      if(!sheet.hidden) closeSheet();
      yardRequest=new AbortController();
      return yards.search(pop,yardRequest.signal,closePop,inspect);
    }
    if(!showTools('search',`<h3>快速定位</h3><form class="hd-row"><input type="search" enterkeyhint="search" autocapitalize="characters" autocomplete="off" placeholder="设备号、船名、箱号或场位" aria-label="快速定位"><button>查找</button></form>
      <div class="hd-search-list"></div>`)) return;
    const input=pop.querySelector('input'),list=pop.querySelector('.hd-search-list');
    function matches() {
      const q=input.value.trim().toUpperCase();
      return (snapshot?.devices||[]).filter(d=>[d[2],d[15]].some(s=>s?.toUpperCase().includes(q)));
    }
    input.oninput=()=>{
      const rows=matches();
      list.innerHTML=rows.slice(0,50).map(d=>`<button data-focus="${esc(d[0])}"><b>${esc(d[2])}</b><span>${esc(d[15]||types[d[1]]||d[1])}</span>${hdtIcon('right')}</button>`).join('')||
        '<p>没有匹配设备。输入完整箱号或六位场位，点「查找」查询箱信息。</p>';
      if(rows.length>50) list.insertAdjacentHTML('beforeend','<small>仅显示前 50 项，输入关键词缩小范围</small>');
      list.scrollTop=0;
    };
    pop.querySelector('form').onsubmit=e=>{
      e.preventDefault();
      const q=input.value.trim().toUpperCase();
      if(/^(?:[A-Z]{4}\d{7}|[A-Z0-9]{2}\d{4})$/.test(q)) return inspect(q);
      const candidates=matches();
      const found=candidates.filter(d=>[d[2],d[15]].some(v=>v && [q,'H'+q].includes(v.toUpperCase())));
      if(q && !found.length && candidates.length===1) found.push(candidates[0]);
      if(found.length!==1) return notify(found.length?'请选择具体设备':'请从列表选择设备，或输入完整箱号');
      closePop();
      follow(found[0][0]);
    };
    input.oninput();
    input.focus();
  }

  async function changeLabel(kind,visible,signal) {
    if(updatingLabels || !snapshot?.labelKinds) {
      if(signal) throw Error('设备标签暂不可切换');
      return;
    }
    const kinds=new Set(snapshot.labelKinds);
    const targets=kind==='all'?Object.keys(types):[kind];
    for(const target of targets) {
      if(visible) kinds.add(target);
      else kinds.delete(target);
    }
    updatingLabels=true;
    const controls=root.querySelectorAll('[data-model],[data-label-toggle]');
    for(const el of controls) el.disabled=true;
    try {
      const r=await fetch('/api/port-monitor',{method:'POST',signal,body:new URLSearchParams({labelKinds:[...kinds].join(',')||'none'})});
      if(!r.ok) throw Error('设备标签切换失败');
      const state=await r.json();
      if(!Array.isArray(state.labelKinds)||targets.some(k=>state.labelKinds.includes(k)!==visible)) throw Error('标签状态未确认');
      if(snapshot) snapshot.labelKinds=state.labelKinds;
    } catch(error) {
      if(signal) throw error;
      notify(error.message);
    }
    finally {
      updatingLabels=false;
      for(const el of controls) {
        el.disabled=!snapshot?.labelKinds;
        if(el.dataset.model) el.checked=!!snapshot?.labelKinds?.includes(el.dataset.model);
        else el.setAttribute('aria-checked',String(!!snapshot?.labelKinds?.includes(el.dataset.labelToggle)));
      }
    }
  }
  let updatingFences=false;
  function fenceStatus(replay=false) {
    const box=pop.querySelector('[data-fences]');
    if(!box || updatingFences) return;
    const f=snapshot?.fences, note=pop.querySelector('[data-fence-state]');
    box.disabled=!f||replay;
    box.checked=!!f?.enabled&&!replay;
    const warning={stale:'数据过期',error:f?.active?'沿用上次边界':'查询失败',invalid:'绘制失败'};
    note.textContent=replay?'回放隐藏':!f?'未接入':f.state==='pending'?'读取中':
      warning[f.state] || (f.rejected?`${f.active} 有效 · ${f.rejected} 异常`:`${f.active} 有效`);
    note.dataset.warning=String(!replay&&!!(f?.rejected||warning[f?.state]));
    note.title=f?.updated?`IECS · ${localTime(f.updated*1000).replace('T',' ')} · 共 ${f.total} 条，${f.rejected} 条无效`:'等待 IECS 电子围栏数据';
  }
  async function toggleFences(checked,signal) {
    if(!snapshot?.fences||updatingFences) {
      if(signal) throw Error('电子围栏尚未接入或正在切换');
      return;
    }
    updatingFences=true;
    const control=pop.querySelector('[data-fences]');
    if(control) control.disabled=true;
    try {
      const res=await fetch('/api/port-monitor',{method:'POST',signal,body:new URLSearchParams({showFences:checked?'1':'0'})});
      if(!res.ok) throw Error();
      const state=await res.json();
      if(state.enabled!==checked) throw Error();
      if(snapshot?.fences) snapshot.fences.enabled=state.enabled;
    } catch {
      if(signal) throw Error('电子围栏显示切换失败');
      notify('电子围栏显示切换失败');
    }
    finally {
      updatingFences=false;
      fenceStatus(trucks.playing()||quay.replaying());
    }
  }
  async function changeLayers(limit,signal) {
    const r=await fetch('/api/port-monitor',{method:'POST',signal,body:new URLSearchParams({layers:limit})});
    if(!r.ok || Number((await r.json()).layers)!==limit) throw Error('箱层切换失败');
    if(snapshot) snapshot.layers=limit;
    const field=pop.querySelector('[aria-label="箱层"]');
    if(field) field.value=String(limit);
  }
  function settings() {
    const enabled=new Set(snapshot?.labelKinds);
    if(!showTools('settings',`<h3>${hdtIcon('settings')}场景显示</h3>
      <div class="hd-display-options"><label>${hdtIcon('panel')}底部统计<input type="checkbox" data-dock ${dock.hidden?'':'checked'}></label>
      <label>${hdtIcon('audio')}现场音轨<input type="checkbox" data-audio ${video?.muted?'':'checked'} ${video?.srcObject?.getAudioTracks?.().length?'':'disabled'}></label>
      <label>${hdtIcon('flag')}电子围栏<small data-fence-state></small>
        <input type="checkbox" data-fences aria-label="共享画面显示电子围栏" title="仅切换共享画面显示，不改动现场围栏"></label>
      <label>${hdtIcon('yard')}共享画面 · 箱层<select aria-label="箱层" ${snapshot?.layers==null?'disabled':''}>
      ${options({0:'隐藏全部',1:'1 层',2:'至 2 层',3:'至 3 层',4:'至 4 层',5:'至 5 层',6:'至 6 层',9:'全部层'},String(snapshot?.layers??9))}</select></label></div>
      <h3>共享画面 · 设备标签</h3><div class="hd-label-options">${Object.entries(types).map(([key,label])=>`<label>${label}<input type="checkbox" data-model="${key}" ${enabled.has(key)?'checked':''} ${snapshot?.labelKinds?'':'disabled'}></label>`).join('')}</div>`)) return;
    fenceStatus(trucks.playing()||quay.replaying());
    pop.onchange=async e=>{
      const el=e.target;
      if(el.hasAttribute('data-fences')) return toggleFences(el.checked);
      if(el.dataset.model) return changeLabel(el.dataset.model,el.checked);
      if(el.hasAttribute('data-dock')) {
        if(root.classList.contains('hd-truck')) trucks.setPanel(el.checked);
        else dock.hidden=!el.checked;
      }
      if(el.hasAttribute('data-audio')) video.muted=!el.checked;
      if(el.tagName==='SELECT') {
        el.disabled=true;
        try {
          await changeLayers(Number(el.value));
        } catch(error) {el.value=String(snapshot?.layers??9);notify(error.message);}
        finally {el.disabled=false;}
      }
    };
  }

  let activeSlot='', section=null, marking=false, nextMark=null, resizeTimer, singleBox=false, scenePick=false;
  let manualBoxView=false;
  function focusSelection(command,whole=false) {
    if(activeSlot) return highlight(whole?activeSlot.slice(0,4):activeSlot,scenePick && !rtgPickKey(),command,singleBox);
  }
  function bayWindow() {
    // The narrow layout places the entire video below the inspector.
    const panel=sheet.classList.contains('hd-box') && !matchMedia('(max-width: 699px)').matches;
    return yards.yardWindow(panel);
  }

  function drawBay(data, message='') {
    const target=content.querySelector('.hd-bay');
    if(!target || !activeSlot) return;
    const block=activeSlot.slice(0,2), bay=activeSlot.slice(2,4);
    if(data && (data.block!==block || Number(data.bay)!==Number(bay))) return;
    section=data;
    const signature=JSON.stringify([activeSlot,data,message]);
    if(target.dataset.state===signature) return;
    target.dataset.state=signature;
    for(const button of content.querySelectorAll('[data-step],[data-height]')) {
      const next=adjacentBox(activeSlot,data?.lanes,Number(button.dataset.step||0),Number(button.dataset.height||0));
      button.disabled=!next;
      button.onclick=next?()=>inspect(next,0,false,'',tab!=='yard'&&scenePick,null,true):null;
    }
    if(!data) {
      target.textContent=message || '正在读取本贝排列…';
      return;
    }
    const count=Object.values(data.lanes).flat().length;
    const occupied=data.lanes[activeSlot[4]]?.map(Number).includes(Number(activeSlot[5]));
    const source=data.measured?'同步库存':'场景示意';
    target.innerHTML=`${bayGrid(block,bay,data.lanes,activeSlot)}
      <div class="hd-bay-info"><strong>${bay} 贝 · ${count} 箱</strong>
        <small>${message || source+(data.updated?' '+timeText(data.updated):'')}</small>
        <span class="hd-bay-key${occupied?'':' hd-gap'}">${occupied?'当前选中':'当前格无箱'}</span>
        <span class="hd-bay-key hd-filled">有箱</span>
        <span class="hd-bay-key hd-vacant">空位</span>
      </div>`;
  }

  // Serialize changes to the shared Kit view and ignore superseded responses.
  function highlight(slot,keepCamera=false,command=null,zoomBox=false) {
    manualBoxView=false;
    if(slot && snapshot && snapshot.layers==null) {
      if(activeSlot) drawBay(null,'当前场景未加载堆箱');
      else notify('当前场景未加载堆箱');
      return;
    }
    if(tab==='yard') {
      yards.pick(slot);
      if(slot && !keepCamera) scenePick=false;
    }
    nextMark?.reject?.(Error('已切换箱位'));
    const closeUp=tab==='yard'?(topView?'1':zoomBox && slot?.length===6?'obliqueBox':'oblique'):null;
    nextMark={value:slot||'clear',closeUp,keepCamera,command};
    const done=command?new Promise((resolve,reject)=>Object.assign(nextMark,{resolve,reject})):null;
    if(!marking) void flushMarks();
    return done;
  }
  async function flushMarks() {
    marking=true;
    try {
      while(nextMark!==null) {
        const {value,closeUp,keepCamera,command,resolve,reject}=nextMark;
        nextMark=null;
        try {
          const whole=value.length===4;
          const body=new URLSearchParams(whole?{highlightBay:value}:{highlightSlot:value});
          if(command?.box) body.set('expectedBox',command.box);
          if(value!=='clear' && !keepCamera) {
            body.set('bayView',bayWindow());
            if(closeUp && (!whole || closeUp==='oblique')) body.set('closeUp',closeUp);
          }
          const timeout=AbortSignal.timeout(3500);
          const signal=command?AbortSignal.any([timeout,command.signal]):timeout;
          signal.throwIfAborted();
          const res=await fetch('/api/port-monitor',{method:'POST',body,signal});
          if(!res.ok) throw Error((await res.json()).detail);
          if(value==='clear') continue;
          const {baySection,stockNumber}=await res.json();
          if(command && (signal.aborted || nextMark)) throw Error('已切换箱位');
          if(command?.box && stockNumber!==command.box) throw Error('场景库存箱号与目标不符，请刷新后重试');
          if(command && !baySection) throw Error('该贝暂无场景标定');
          if(whole && nextMark===null && !Object.keys(baySection?.lanes||{}).length)
            notify('该贝暂无在场箱');
          if(nextMark===null && activeSlot && (whole?activeSlot.slice(0,4)===value:activeSlot===value)) {
            drawBay(baySection,baySection?'':'该贝暂无场景标定');
            const hero=content.querySelector('.hd-box-hero');
            if(stockNumber && hero && !hero.querySelector('.hd-box-id')) {
              hero.innerHTML=boxIdentity({iycCntrno:stockNumber});
              sheet.dataset.box=stockNumber;
            }
          }
          resolve?.(true);
        } catch(error) {
          reject?.(error);
          if(command?.signal.aborted) continue;
          if(nextMark===null && tab==='yard' && yards.selected()===value) {
            yards.pick('');
            notify(error.message||'堆场视图暂不可用');
          }
          if(nextMark===null && activeSlot===value) drawBay(null,'贝位视图暂不可用，点「聚焦本贝」重试');
        }
      }
    } finally {marking=false;}
  }
  function resizeBay() {
    clearTimeout(resizeTimer);
    if(!activeSlot || manualBoxView) return;
    resizeTimer=setTimeout(focusSelection,180);
  }
  window.addEventListener('resize',resizeBay);
  video?.addEventListener('resize',resizeBay);


  const fold=document.createElement('button');
  fold.type='button';
  fold.className='hd-box-fold';
  fold.title='折叠或展开箱信息';
  fold.textContent='收起';
  fold.onclick=()=>{
    const folded=sheet.classList.toggle('hd-fold');
    fold.textContent=folded?'展开':'收起';
    sheet.querySelector('h2').textContent=folded?'箱信息　'+(sheet.dataset.box||''):'箱信息';
  };
  sheet.querySelector('header').append(fold);

  function rtgPickKey() {
    return tab==='home' && live?.model==='RTG' && !quay.replaying()?live.key:'';
  }
  async function inspect(value,x=0,refresh=false,chosen='',fromScene=typeof value==='object',command=null,gridPick=false) {
    if(fromScene && !locating) return;
    const location=typeof value==='string'?value:boxAddress(value);
    const sameBay=tab==='yard' && (gridPick || refresh) && slotPattern.test(location) &&
      (yards.selected()||activeSlot).slice(0,4)===location.slice(0,4);
    if(!refresh || sameBay) {
      singleBox=tab==='yard' && topView && !sameBay;
      scenePick=fromScene || sameBay;
    }
    const signal=openSheet('箱信息',!slotPattern.test(location));
    stopOrbit();
    sheet.dataset.box=location;
    sheet.classList.add('hd-box');
    fold.textContent='收起';
    content.innerHTML=`<div class="hd-box-picker"></div>
      <div class="hd-box-hero"><p>正在查询在场箱…</p></div>
      <div class="hd-position"></div>
      <section class="hd-bay" aria-label="本贝箱位排列" hidden></section>
      <div class="hd-box-body"></div><p class="hd-box-note" role="status"></p>
      <footer><button data-refresh>刷新</button><button data-refocus hidden>聚焦本贝</button>
        <div class="hd-arrows" hidden>
          <button data-step="-1" aria-label="上一排" title="上一排">←</button>
          <button data-step="1" aria-label="下一排" title="下一排">→</button>
          <button data-height="1" aria-label="上层" title="上层">↑</button>
          <button data-height="-1" aria-label="下层" title="下层">↓</button>
        </div></footer>`;
    const node=selector=>content.querySelector(selector);
    node('[data-refresh]').onclick=()=>inspect(value,x,true,sheet.dataset.box);
    const focusButton=node('[data-refocus]');
    function focusLabel() {
      focusButton.textContent=tab==='yard' && !singleBox?'聚焦单箱':'聚焦本贝';
    }
    focusLabel();
    focusButton.onclick=()=>{
      scenePick=false;
      if(tab==='yard') singleBox=!singleBox;
      focusLabel();
      focusSelection(null,tab==='yard' && !singleBox);
    };
    function position(slot) {
      if(!slotPattern.test(slot) || slot===activeSlot) return;
      activeSlot=slot;
      node('.hd-position').innerHTML=addressStrip(slot);
      node('.hd-bay').hidden=node('.hd-arrows').hidden=node('[data-refocus]').hidden=false;
      const cached=section?.block===slot.slice(0,2) && Number(section.bay)===Number(slot.slice(2,4));
      drawBay(cached?section:null);
      return focusSelection(command);
    }
    if(card.roam?.active && !sameBay) {
      try {await card.roam.exit();} catch {notify('巡航退出失败');}
      if(signal.aborted) return;
    }
    const focused=position(location);
    if(command) {
      try {
        if(!await focused || signal.aborted || command.signal.aborted) throw Error('定位已取消');
      } catch(error) {
        if(!signal.aborted) closeSheet(false);
        throw error;
      }
    }
    try {
      const params={hdt:'box',box:location};
      if(refresh) params.refresh='1';
      const lookup=command?AbortSignal.any([signal,command.signal]):signal;
      const data=await query(params,lookup);
      if(lookup.aborted) return;
      // Location searches can include records from earlier yard visits.
      const rows=data.rows.filter(r=>!command?.box || (r.iycCntrno===chosen && r.iycYlocation===location))
        .sort((a,b)=>String(b.iycLstupddt||'').localeCompare(String(a.iycLstupddt||'')));
      if(command?.box && data.stockNumber && data.stockNumber!==chosen) {
        closeSheet();
        throw Error('该箱已移动，请重新查询');
      }
      if(command?.box && !rows.length) rows.push({iycCntrno:chosen,iycYlocation:location,stockOnly:true});
      if(data.stockNumber && !rows.some(r=>r.iycCntrno===data.stockNumber)) {
        rows.unshift({iycCntrno:data.stockNumber,iycYlocation:location,stockOnly:true});
      }
      node('.hd-box-picker').innerHTML=rows.length>1?`<label class="hd-candidates">同场位 ${rows.length} 条 · 按记录更新时间
        <select aria-label="选择箱号">${rows.map((row,i)=>`<option value="${i}">${esc(row.iycCntrno)}　${esc(formatStamp(row.iycLstupddt))}</option>`).join('')}</select></label>`:'';
      function render(i) {
        const row=rows[i];
        const note=row?.stockOnly?'同步库存 · 台账暂无匹配详情':
          data.stockNumber && row?.iycCntrno!==data.stockNumber?'其他记录 · 模型箱号 '+data.stockNumber:
          `IECS 在场箱 · ${timeText(data.at)} 查询`;
        node('.hd-box-note').textContent=note;
        position(row?.iycYlocation||location);
        node('.hd-box-hero').innerHTML=row?boxIdentity(row):
          `<p>${activeSlot?'该场位暂无在场记录，可切换排或层。':'未查到箱号 '+esc(location)+' 的在场记录。'}</p>`;
        node('.hd-box-body').innerHTML=row?boxDetails(row):'';
        sheet.dataset.box=row?.iycCntrno||location;
        if(sheet.classList.contains('hd-fold')) sheet.querySelector('h2').textContent='箱信息　'+sheet.dataset.box;
      }
      const select=node('select');
      const index=Math.max(0,rows.findIndex(r=>r.iycCntrno===(chosen||data.stockNumber)));
      if(select) {
        select.value=String(index);
        select.onchange=()=>render(Number(select.value));
      }
      render(index);
    } catch(error) {
      if(signal.aborted || command?.signal.aborted) {
        if(command) throw error;
        return;
      }
      safeError(node('.hd-box-id')?node('.hd-box-note'):node('.hd-box-hero'),error);
      node('[data-refresh]').textContent='重试';
      node('[data-refresh]').onclick=()=>inspect(value,x,true,chosen);
    }
    return true;
  }


  function filterTables(target) {
    for(const table of target.querySelectorAll('.hd-table')) {
      const rows=Array.from(table.querySelectorAll('tbody tr'));
      if(!rows.length) continue;
      const search=document.createElement('div');
      search.className='hd-filter-row';
      search.innerHTML='<input type="search" enterkeyhint="search" autocomplete="off" aria-label="筛选本表" placeholder="在本表中搜索"><output aria-live="polite"></output>';
      table.before(search);
      const input=search.querySelector('input'),output=search.querySelector('output');
      const labels=rows.map(row=>Array.from(row.cells,c=>c.textContent).join(' ').toUpperCase());
      input.oninput=()=>{
        const keywords=input.value.trim().toUpperCase().split(/\s+/);
        let count=0;
        rows.forEach((row,i)=>{
          row.hidden=!keywords.every(w=>labels[i].includes(w));
          if(!row.hidden) count++;
        });
        output.textContent=count?'显示 '+count+' / '+rows.length+' 条':'本表没有匹配项';
        table.scrollTop=0;
      };
      input.oninput();
    }
  }
  async function productionReports() {
    const signal=openSheet('生产综合报表',true,'reports');
    try {
      const catalog=await query({hdt:'catalog'},signal);
      if(signal.aborted) return;
      const names=Object.fromEntries(Object.entries(catalog).map(([id,row])=>[id,row[0]]));
      content.innerHTML=`<form class="hd-row"><select aria-label="综合报表">${options(names,'')}</select>
        <input aria-label="查询对象" list="port-id-list" maxlength="64">
        <input aria-label="追溯时间" type="datetime-local" step="1" value="${localTime(Date.now())}">
        <button>查询</button><button type="button" data-work>工班报表</button></form>
        <p class="hd-description"></p><div class="hd-data"></div>`;
      const form=content.querySelector('form'),method=form.querySelector('select');
      const [field,stamp]=form.querySelectorAll('input');
      const target=content.querySelector('.hd-data');
      form.querySelector('[data-work]').onclick=()=>reportsPage();
      method.onchange=()=>{
        const [,example,type]=catalog[method.value];
        field.hidden=!type;
        field.required=!!type && type!=='optional';
        field.placeholder=({device:'设备号',time:'设备号',tid:'任务 ID',ship:'船舶代码',block:'箱区',optional:'设备号（可选）'})[type]||'';
        field.value=type==='block'?activeBlock:type==='time'?lastCrane:'';
        stamp.hidden=type!=='time';
        content.querySelector('.hd-description').textContent='查询示例 · '+example+'　统计周期按接口返回值展示';
        target.replaceChildren();
      };
      method.onchange();
      form.onsubmit=async event=>{
        event.preventDefault();
        const params={hdt:'report',method:method.value};
        if(!field.hidden) params.target=field.value.trim();
        if(!stamp.hidden) params.timestamp=stamp.value.replace('T',' ').padEnd(19,':00');
        target.textContent='正在通过采集端查询…';
        for(const el of form.elements) el.disabled=true;
        try {
          const data=await query(params,signal);
          if(signal.aborted) return;
          target.innerHTML=`<p>${esc(data.summary)}</p>`+(data.report?.reports||[]).map(page=>
            `<h3>${esc(page.title)} ${page.truncated?' · 前 200 项':''}</h3>${table(page.columns,page.rows)}`).join('');
          filterTables(target);
        } catch(error) {safeError(target,error);}
        finally {for(const el of form.elements) el.disabled=false;}
      };
    } catch(error) {safeError(content,error);}
  }

  function reportsPage(kind=reportKind,machine=lastCrane) {
    const signal=openSheet('电子报表',true,'reports');
    const shift={...reportShift};
    content.innerHTML=`<form class="hd-row"><select aria-label="报表类型">${options(reports,kind)}</select>
      <input aria-label="设备编号" placeholder="设备号" required maxlength="32" value="${esc(machine)}" list="port-id-list">
      ${shiftControls(shift)}<button type="submit">${hdtIcon('search')}查询</button><button type="button" data-catalog>综合报表 ${hdtIcon('right')}</button></form><div class="hd-data"></div>`;
    const form=content.querySelector('form'), target=content.querySelector('.hd-data');
    for(const button of form.querySelectorAll('[data-shift]')) button.type='button';
    const type=form.querySelector('select'), field=form.querySelector('input');
    form.querySelector('[data-catalog]').onclick=productionReports;
    function choose() {
      const model=type.value.startsWith('qc')?'QC':'RTG';
      if(!snapshot?.devices.some(d=>d[1]===model && d[2]===field.value))
        field.value=snapshot?.devices.find(d=>d[1]===model)?.[2] || '';
    }
    if(!machine || snapshot?.devices.some(d=>d[2]===machine && d[1]!== (kind.startsWith('qc')?'QC':'RTG'))) choose();
    let previousRequest;
    async function run() {
      previousRequest?.abort();
      const current=previousRequest=new AbortController();
      const name=field.value.trim().toUpperCase();
      if(!name) {target.textContent='请先选择设备号';return;}
      reportKind=type.value;
      target.textContent='正在查询 '+name+'…';
      try {
        const data=await query({hdt:type.value,machine:name,...shift},current.signal);
        if(!current.signal.aborted && !signal.aborted) {
          target.innerHTML=`<h3>${esc(name)} · ${reports[type.value]}${type.value==='fuel'?' · 按日返回各班':''}</h3>`+reportBody(data,type.value);
          filterTables(target);
        }
      } catch(error){if(!current.signal.aborted && !signal.aborted) safeError(target,error);}
    }
    signal.addEventListener('abort',()=>previousRequest?.abort(),{once:true});
    type.onchange=()=>{choose();run();};
    field.oninput=()=>{previousRequest?.abort();target.textContent='点击查询更新报表';};
    bindShift(form,shift,run);
    form.onsubmit=e=>{e.preventDefault();run();};
    run();
  }

  function simulation() {
    openSheet('生产仿真',true,'sim');
    const destinations=[
      ['/sim2real','抓箱与设备仿真','抓箱、视觉识别与设备工况','RTG'],
      ['/sim','SIM 工作台','调试场桥与岸桥动作','QC'],
      ['/iecs','IECS 调度仿真','查看车辆调度与行驶路径','AIV']
    ];
    content.innerHTML=`<div class="hd-launchers">${destinations.map(([path,title,detail,kind])=>
      `<a href="${path}" target="_blank" rel="noopener"><strong>${title}</strong><small>${detail}</small>
        <span>打开工作台 ${hdtIcon('external')}</span>${fleetArt(kind)}</a>`).join('')}</div>
      <div class="hd-sim-title"><h3>任务执行预演</h3><span>本地估算</span></div>
      <div class="hd-scenario"><form class="hd-estimate">
        <h4>作业参数</h4>
        <label>箱量<span><input type="number" min="1" max="100000" value="60" required>箱</span></label>
        <label>桥机数<span><input type="number" min="1" max="100" value="2" required>台</span></label>
        <label>单箱用时<span><input type="number" min="0.1" step="0.1" max="120" value="3" required>分钟</span></label>
        <label>首台停机<span><input type="number" min="0" max="1440" value="30" required>分钟</span></label>
        <button type="submit">计算</button><button type="reset">重置</button>
        <p>各桥机并行作业，每台依次处理单箱。首台恢复后加入分配，优先分给最早空闲的桥机。</p>
      </form><div class="hd-data" aria-live="polite"></div></div>`;
    const form=content.querySelector('form');
    for(const el of form.querySelectorAll('input')) el.inputMode=el.step==='0.1'?'decimal':'numeric';
    function calculate() {
      if(!form.matches(':valid')) {
        content.querySelector('.hd-data').textContent='请填写有效的箱量、桥机数和作业时间。';
        return;
      }
      const [count,n,cycle,delay]=[...form.querySelectorAll('input')].map(el=>Number(el.value));
      const baseline=Math.ceil(count/n)*cycle;
      const start=Array(n).fill(0);
      start[0]=delay;
      const assigned=Array(n).fill(0);
      for(let i=0;i<count;i++) {
        const next=start.indexOf(Math.min(...start));
        start[next]+=cycle;
        assigned[next]++;
      }
      const elapsed=Math.max(...start.filter((_,i)=>assigned[i]));
      const chart=start.map((finish,index)=>{
        const wait=index===0?delay:0;
        const work=assigned[index]*cycle;
        const label=assigned[index]?`停机 ${wait} 分钟，作业 ${work.toFixed(1)} 分钟`:'未分配作业';
        return `<tr><td>桥机 ${String(index+1).padStart(2,'0')}</td><td>${assigned[index]} 箱</td>
          <td><div class="hd-gantt" role="img" aria-label="${label}" title="${label}">
            <i style="width:${assigned[index]?100*wait/elapsed:0}%"></i><i style="width:${100*work/elapsed}%"></i>
          </div></td><td>${assigned[index]?finish.toFixed(1)+' 分':'—'}</td></tr>`;
      }).join('');
      content.querySelector('.hd-data').innerHTML=stats([
        ['正常用时',baseline.toFixed(1)+' 分'],['停机情景',elapsed.toFixed(1)+' 分'],['增加用时',(elapsed-baseline).toFixed(1)+' 分']
      ])+`<div class="hd-distribution"><h4>桥机任务分配</h4><span>停机</span><span>作业</span></div>
        <div class="hd-table"><table><thead><tr><th>设备</th><th>分配箱量</th><th>时间轴（分钟）</th><th>预计完成</th></tr></thead>
        <tbody>${chart}</tbody></table></div>`;
    }
    form.onsubmit=e=>{e.preventDefault();calculate();};
    form.oninput=calculate;
    form.onreset=()=>queueMicrotask(()=>{if(form.isConnected) calculate();});
    calculate();
  }

  function jobs() {
    const current=live?.tasks;
    if(mode==='nearby') {
      const vehicles=live.nearby||[];
      return '<small>距设备 65 米内连续静止超过 30 秒的车辆 · 会话采样，排队归属待确认</small>'+
        `<div class="hd-scroll">${vehicles.map(v=>`<button data-focus="${esc(v.key)}" class="hd-card">
          <small>${esc(v.name)} · ${v.distance} m</small><b>${secondsText(v.seconds)}</b>
          <small>${v.lane?esc(v.lane.block)+' 区 '+esc(v.lane.bay)+' 贝':'作业道待确认'}</small></button>`).join('')||'<p>暂无匹配车辆</p>'}</div>`;
    }
    if(mode==='motion') {
      const m=live.sample||{},section=live.section;
      const metrics=[['大车位移',m.distance==null?'—':m.distance.toFixed(1)+' m'],['PLC 采样',secondsText(m.plcSeconds)],
        ['三轴静止估算',secondsText(m.idle)],['闭锁变化',m.lifts]];
      if(live.model==='RTG') metrics.push(...['自动','远程辅助','远程手动','本地司机室'].map((label,i)=>[label,secondsText(m['mode'+(i+1)])]));
      const grid=section?`<div><small>${esc(section.block)} 区 · ${esc(section.bay)} 贝</small>${bayGrid(section.block,section.bay,section.lanes)}</div>`:'';
      return `<div class="hd-scroll">${grid}<div><small>本工班会话采样 · 每 10 秒记录一次</small>${stats(metrics)}</div></div>`;
    }
    const rows=mode==='queue'?current?.pending:current?.items;
    return `<small>${mode==='queue'?'待执行指令':'当前指令'} · ${esc(mode==='queue'?current?.pendingCount:current?.count)} 条</small>
      <div class="hd-scroll">${rows?.length?rows.map(r=>`<article class="hd-card"><small>${esc(r.stage||'状态待核对')} · ${esc(r.id)}</small>
      <b>${esc(r.type)}　${esc(r.truck||r.ship)}</b><small>${esc(r.target||r.to||r.from)}　${esc(r.size)} 尺</small></article>`).join(''):
      `<p>${esc(({loading:'正在读取指令',unavailable:'指令接口查询失败',stale:'任务已过期',disabled:'采集端未启用指令查询'})[current?.state]||'暂无匹配指令')}</p>`}</div>`;
  }

  async function craneDock() {
    const key=selected,model=live.model,kind=model==='QC'?'qc':'rtg';
    const name=live.name;
    const items={tasks:'工班作业',current:'当前指令',queue:'待执行',nearby:'车辆停留',motion:'设备统计',usage:'分时使用',stats:'效率统计'};
    if(model==='RTG') Object.assign(items,{wait:'等待时间',fuel:'工班油耗'});
    const current=['current','queue','motion','nearby'].includes(mode);
    dock.innerHTML=`<div class="hd-row"><strong>${esc(name)}</strong>${Object.entries(items).map(([k,v])=>
      `<button data-mode-tab="${k}" aria-pressed="${k===mode}">${v}</button>`).join('')}
      ${current?'':shiftControls(reportShift)}<button data-expand>明细 ↗</button></div><div class="hd-jobs"></div>`;
    const target=dock.querySelector('.hd-jobs');
    if(current) {
      target.innerHTML=jobs();
      dock.querySelector('[data-expand]').hidden=true;
      return;
    }
    bindShift(dock,reportShift,()=>renderDock(true));
    const signal=(dockRequest=new AbortController()).signal;
    target.textContent='正在读取 '+name+' 的 IECS 报表…';
    const hdt=mode==='usage'?kind+'Use':['fuel','wait'].includes(mode)?mode:kind;
    try {
      const data=await query({hdt,machine:name,...reportShift},signal);
      if(signal.aborted || key!==selected) return;
      if(mode==='tasks') {
        const ticks=data.rows.map((r,i)=>`<button class="hd-card" data-tick="${i}" data-box="${esc(r.oisCntrNo||'')}" title="查询当前在场位置">
          <small>${esc(r.oisCompletionTimeStr.slice(5,16))} · ${esc(r.opModeStr)}</small>
          <b>${esc(r.oisCntrNo)}</b><small>${esc(r.oisCntrSize)} 尺 · ${esc(r.workModelStr)} · ${esc(r.oisOpinstridId)}</small></button>`);
        target.innerHTML=`<small>已确认 ${data.total} 条 · ${timeText(data.at)} 查询 ${data.partial?' · 部分明细':''}</small>
          ${timeline(data.rows,reportShift)}<div class="hd-scroll">${ticks.join('')||'<p>该工班暂无已确认作业</p>'}</div>`;
      } else target.innerHTML=reportBody(data,hdt);
    } catch(error){safeError(target,error);}
    if(!signal.aborted) updateTime=setTimeout(()=>renderDock(true),60000);
  }

  function renderDock(force=false) {
    const kind=tab==='home' && live?.model;
    returnButton.hidden=!['ITK','OTK','AIV','QC','RTG'].includes(kind);
    if(!returnButton.hidden && returnButton.dataset.fleetReturn!==kind) {
      returnButton.dataset.fleetReturn=kind;
      returnButton.innerHTML=`${hdtIcon('left')}<span>${types[kind]}列表</span>`;
      returnButton.setAttribute('aria-label','返回'+types[kind]+'列表');
    }
    if(tab==='home' && ['QC','RTG'].includes(live?.model) && mode==='tasks') {
      trucks.leave();
      clearTimeout(updateTime);
      dockRequest?.abort();
      dockSignature='';
      root.classList.remove('hd-wide');
      return quay.update(live);
    }
    quay.leave();
    if(tab==='home' && ['ITK','OTK','AIV'].includes(live?.model)) {
      clearTimeout(updateTime);
      dockRequest?.abort();
      dockSignature='';
      root.classList.remove('hd-wide');
      return trucks.update(live);
    }
    trucks.leave();
    if(tab==='ships') return ships.detail(live);
    if(tab==='yard') {
      clearTimeout(updateTime);
      dockRequest?.abort();
      root.classList.remove('hd-wide');
      return yards.update(snapshot,force);
    }
    const crane=tab==='home'&&['RTG','QC'].includes(live?.model);
    const panelData=crane?{current:live.tasks,queue:live.tasks,motion:[live.sample,live.section],nearby:live.nearby}[mode]:null;
    const signature=crane?JSON.stringify([selected,mode,panelData]):'';
    if(crane && !force && signature===dockSignature) return;
    dockSignature=signature;
    clearTimeout(updateTime);
    dockRequest?.abort();
    root.classList.toggle('hd-wide',crane);
    if(crane) {void craneDock();return;}
    if(!dock.querySelector('.hv-dock')) dock.innerHTML='<div class="hd-scroll hv-dock"></div>';
    fleet.refreshCards(dock.firstElementChild);
  }

  function activate(name,shipKey='') {
    stopOrbit();
    setLocating(false);
    closeSheet();
    closePop();
    if(touch) closeAuxiliary();
    if(name==='sim') return simulation();
    if(name==='reports') return reportsPage(selected.startsWith('qc/')?'qc':'rtg');
    if(name==='analysis') {
      const signal=openSheet(tabs.analysis,true,name);
      sheet.classList.add('hd-analysis');
      return analysis(content,signal,shiftAt);
    }
    const leavingShips=tab==='ships' && name!=='ships';
    if(tab==='yard' && name!=='yard') yards.leave();
    tab=name;
    root.classList.toggle('hd-yard',tab==='yard');
    const searchTitle=tab==='yard'?'堆场查询':tools.search[1];
    tool('search').title=searchTitle;
    tool('search').setAttribute('aria-label',searchTitle);
    root.classList.toggle('hd-ships',tab==='ships');
    for(const key of ['view','tour']) tool(key).disabled=tab==='ships';
    setTop(tab==='ships'||preferredTop);
    if(leavingShips) {
      ships.leave();
      if(selected.startsWith('ship/')) window.dispatchEvent(new CustomEvent('smartport-monitor-pick',{detail:null}));
    }
    currentTab(tab);
    dock.hidden=false;
    if(tab==='ships') {
      returnButton.hidden=true;
      trucks.leave();
      quay.leave();
      stopOrbit();
      clearTimeout(updateTime);
      dockRequest?.abort();
      root.classList.remove('hd-wide');
      return ships.update(snapshot,shipKey||selected,live,true);
    }
    renderDock(true);
  }

  async function action(name) {
    if(tab==='ships' && ['tour','fly','walk','orbit','view'].includes(name)) {
      closePop();
      return notify('泊位总览已固定，可打开贝位详情查看三维船模');
    }
    if((trucks.playing() || quay.replaying()) && ['tour','fly','walk','orbit','view','locate'].includes(name)) {
      closePop();
      return notify('正在回放，请先退出回放再切换视角');
    }
    if(name!=='orbit' && name!=='more') stopOrbit();
    if(name!=='locate') setLocating(false);
    if(name==='more') return moreTools();
    if(name==='search') return search();
    if(name==='settings') return settings();
    closePop();
    if(name==='fullscreen') {
      try {
        if(document.fullscreenElement) await document.exitFullscreen();
        else await document.documentElement.requestFullscreen();
      } catch {notify('浏览器无法切换全屏');}
      return;
    }
    if(['agent','account','console'].includes(name)) {
      const show=!document.body.classList.contains('hd-'+name);
      if(!sheet.hidden) closeSheet();
      closeAuxiliary();
      document.body.classList.toggle('hd-'+name,show);
      setPressed(name,show);
    }
    if(name==='home') {
      if(trucks.moveReplay({action:'reset'})) return;
      if(tab==='yard') return yards.reset();
      if(tab==='ships') activate('home');
      follow('overview');
    }
    if(name==='back') previous?follow(previous):notify('暂无上次设备');
    if(name==='locate') setLocating(!locating);
    if(name==='view') {
      if(tab==='yard') return yards.toggleView();
      const next=!topView;
      if(tab==='home' && deviceKey(selected)) {
        setTop(next);
        return follow(selected);
      }
      await navigate({view_mode:next?'top':'perspective'});
      setTop(next);
    }
    if(name==='orbit') {
      if(orbitTimer) stopOrbit();
      else {setPressed('orbit',true);orbitTimer=setTimeout(orbit,10);}
    }
    if(['tour','fly','walk'].includes(name)) {
      if(name==='tour' && card.roam?.active) await card.roam.exit();
      else {
        const b=card.querySelector('[data-mode="'+name+'"]');
        if(!b || b.disabled) return notify('当前会话未启用漫游');
        document.body.classList.toggle('hd-console',!touch);
        setPressed('console',!touch);
        b.click();
      }
    }
    if(name==='history'||name==='road') {
      const signal=openSheet(name==='history'?'设备轨迹回溯':'道路通行 · 速度分布');
      try {await showTracks(content,name==='road',signal);}
      catch(error) {safeError(content,error);}
    }
  }
  function otherFleet(model) {
    if(sheet.classList.contains('hd-vehicles')) closeSheet();
    if(model==='WORKER') return window.dispatchEvent(new Event('smartport-map-workers'));
    const group=snapshot?.devices.filter(d=>d[1]===model)||[];
    showTools(model,`<h3>${types[model]} · ${group.length}</h3><div class="hd-search-list">${group.map(d=>
      `<button data-focus="${esc(d[0])}">${esc(d[15]||d[2])} · ${d[12]==='off_surface'?'超出范围 · 查记录':d[3]?'定位正常':'待核实'}</button>`).join('')||'暂无定位'}</div>`);
  }
  root.onclick=async event=>{
    const button=event.target.closest('button,.hr-section [data-box]')||event.target.closest('.hy-bay')?.querySelector('[data-yard-bay]');
    if(!button) return;
    const data=button.dataset;
    try {
      if(data.tab) {
        if(tab==='yard' && data.tab==='yard' && sheet.hidden) return yards.reset();
        activate(data.tab);
        if(data.tab==='home') {
          follow('overview');
          settings();
        }
        return;
      }
      if(data.shortcut) return tool(data.shortcut).click();
      if(data.closeAnalysis!=null) return closeSheet();
      if(tab==='yard' && yards.click(button)) return;
      if(tab==='ships' && button.hasAttribute('data-open-ship')) return ships.open();
      if(data.labelToggle) return changeLabel(data.labelToggle,button.getAttribute('aria-checked')!=='true');
      if(fleet.click(data)) return;
      if(quay.click(data)) return;
      if(trucks.click(button)) return;
      if(data.tool) {
        if(tab==='yard' && ['home','back','tour','fly','walk','orbit','locate'].includes(data.tool)) yards.manual();
        return await action(data.tool);
      }
      if(data.focus) {
        closePop();
        if(button.classList.contains('hv-ship')) return activate('ships',data.focus);
        if(!data.focus.startsWith('ship/')) activate('home');
        follow(data.focus);
      }
      if(data.filter) return otherFleet(data.filter);
      if(data.box) inspect(data.box,0,false,'',tab!=='yard'&&!!button.closest('.hd-bay')&&scenePick,
                          null,!!button.closest('.hy-bay,.hd-bay'));
      if(data.jump!=null) {
        const tick=dock.querySelector('[data-tick="'+data.jump+'"]');
        tick?.scrollIntoView({block:'nearest',inline:'center'});
        tick?.focus({preventScroll:true});
      }
      if(data.modeTab) {mode=data.modeTab;renderDock(true);}
      if(button.hasAttribute('data-expand')) {
        const k=live.model==='QC'?'qc':'rtg';
        reportsPage(mode==='usage'?k+'Use':['fuel','wait'].includes(mode)?mode:k,live.name);
      }
    } catch(error) {notify(error.message);}
  };

  // Only the submitting administrator calls this bridge. Do not derive
  // commands from shared chat history, report state or monitor polling.
  let agentRun=null, replayVisible=false;
  const cancelAction=()=>agentRun?.abort();
  root.addEventListener('click',e=>{
    if(!e.target.closest('#web-device-map-toggle')) cancelAction();
  },true);
  video?.addEventListener('pointerdown',cancelAction);
  window.addEventListener('keydown',e=>{if(e.key==='Escape') cancelAction();});
  async function agentAction(command,externalSignal) {
    const {kind,slot,box,key,model,enabled,limit,tab:page,tool:shortcut}=command||{};
    if(!snapshot) throw Error('等待生产视图连接');
    if(trucks.playing() || quay.replaying() || replayVisible) throw Error('正在回放，请先退出回放再操作');
    cancelAction();
    const run=agentRun=new AbortController();
    const signal=AbortSignal.any([run.signal,AbortSignal.timeout(18000),...(externalSignal?[externalSignal]:[])]);
    const check=()=>{if(signal.aborted) throw Error('指令已取消或超时');};
    const focus=(key,begin=()=>follow(key))=>card.awaitFocus(key,begin,signal);
    try {
      check();
      if(kind==='box'||kind==='yard') {
        if(typeof slot!=='string' || !(kind==='box'?slotPattern:/^[A-Z0-9]{2}(?:[0-9]{2})?$/).test(slot) ||
           (box && (kind!=='box'||!/^[A-Z]{4}[0-9]{7}$/.test(box)))) throw Error('请核对场位和箱号');
        if(snapshot.layers==null) throw Error('当前场景未加载堆箱');
        const block=slot.slice(0,2), yard=snapshot.yards?.[block];
        if(yard?.mapped===null || (!yard && !snapshot.rtgAreas?.includes(block))) throw Error('该堆号暂无场景标定');
        yards.skipOverview();
        activate('yard');
        window.dispatchEvent(new CustomEvent('smartport-monitor-pick',{detail:null}));
        const located=await yards.locateCommand({slot,box,signal},inspect);
        check();
        if(!located) throw Error('未能定位当前场位，请重新查询');
        const target=block+' 堆'+(slot.length>=4?' '+slot.slice(2,4)+' 贝':'')+
          (slot.length===6?' '+slot[4]+' 排 '+slot[5]+' 层':'');
        return '已定位到'+(box?' '+box+'，':' ')+target+'。';
      }
      if(kind==='device'||kind==='ship'||kind==='shipBays') {
        const item=snapshot.devices?.find(d=>d[0]===key);
        const ship=kind!=='device';
        if(!item || !deviceKey(key) || ship!==(item[1]==='SHIP') ||
           item[12]==='off_surface' || ['held','stale','pending'].includes(item[16])) throw Error('目标暂无有效场景位置');
        if(ship) await focus(key,()=>activate('ships',key));
        else {activate('home');await focus(key);}
        check();
        if(live?.key!==key || selected!==key) throw Error('设备已切换或详情暂不可用');
        const name=item[15]||item[2];
        if(kind==='shipBays') {
          ships.open();
          if(!sheet.classList.contains('hd-manifest')) throw Error('暂时无法打开船舶贝位');
          return '已打开 '+name+' 的船舶贝位详情。';
        }
        return ship?'已在船舶专题定位 '+name+'。':'已跟随 '+name+' 并打开设备详情。';
      }
      if(kind==='fleet' && Object.hasOwn(types,model)) {
        activate('home');
        if(!fleet.click({filter:model})) otherFleet(model);
        return '已打开'+types[model]+'清单。';
      }
      if((kind==='tab' && page==='home') || (kind==='tool' && shortcut==='home')) {
        activate('home');
        await focus('overview');
        return '已返回全局总览。';
      }
      if(kind==='tab' && Object.hasOwn(tabs,page)) {
        await activate(page);
        check();
        return '已打开'+tabs[page]+'。';
      }
      if(kind==='tool' && ['history','road','settings','search'].includes(shortcut)) {
        closeSheet();
        closePop();
        await action(shortcut);
        check();
        return '已打开'+tools[shortcut][1]+'。';
      }
      if(kind==='map' && typeof enabled==='boolean') {
        const toggle=document.getElementById('web-device-map-toggle');
        if(!toggle || toggle.disabled) throw Error('设备地图尚未就绪');
        if((toggle.getAttribute('aria-expanded')==='true')!==enabled) toggle.click();
        if((toggle.getAttribute('aria-expanded')==='true')!==enabled) throw Error('地图状态未确认');
        return enabled?'已打开设备地图。':'已关闭设备地图。';
      }
      if(kind==='view' && typeof command.top==='boolean') {
        if(tab==='ships') throw Error('船舶专题使用专用视角，请先返回全局总览。');
        if(topView!==command.top) {
          if(tab==='home' && deviceKey(selected)) await focus(selected,()=>action('view'));
          else await action('view');
        }
        check();
        if(topView!==command.top) throw Error('视角切换未完成');
        return topView?'当前为 2D 俯视。':'当前为 3D 视图。';
      }
      if(kind==='layers' && [0,1,2,3,4,5,6,9].includes(limit)) {
        if(snapshot.layers==null) throw Error('当前场景未加载堆箱');
        await changeLayers(limit,signal);
        check();
        return limit===0?'已隐藏堆场箱层。':limit===9?'已显示全部箱层。':'已显示至第 '+limit+' 层。';
      }
      if(typeof enabled==='boolean') {
        if(kind==='fences') await toggleFences(enabled,signal);
        else if(kind==='label' && (model==='all'||Object.hasOwn(types,model))) await changeLabel(model,enabled,signal);
        else throw Error('不支持此显示选项');
        check();
        return (enabled?'已显示':'已隐藏')+(kind==='fences'?'电子围栏':model==='all'?'全部设备标签':types[model]+'标签')+'。';
      }
      throw Error('当前视图不支持此操作');
    } catch(error) {
      check();
      if(!/[\u4e00-\u9fff]/.test(error.message)) throw Error('视图操作失败，请检查连接后重试');
      throw error;
    } finally {
      if(agentRun===run) agentRun=null;
    }
  }

  card.hdt={
    agentAction,
    notify,
    changingDevice(key) {
      // Don't leave the previous vehicle's tasks actionable while the shared
      // camera is switching. A failed switch restores the original controls.
      const changing=!!key && key!==selected && tab==='home' && !!live &&
        (root.classList.contains('hd-truck') || root.classList.contains('hd-qc'));
      root.classList.toggle('hd-changing',changing);
      dock.setAttribute('aria-busy',String(changing));
    },
    mapOpened() {
      closePop();
      if(touch) {
        document.body.classList.remove('hd-agent','hd-account','hd-console');
        for(const name of ['agent','account','console']) setPressed(name,false);
      }
    },
    deviceKey,
    prepareFocus(key) {
      if(deviceKey(key) && tab!=='home') activate('home');
    },
    deviceView(key) {
      if(key!=='overview' && !deviceKey(key)) return '';
      return preferredTop?'top':'oblique';
    },
    deviceTarget(key) {
      if(key.startsWith('vehicle/')) trucks.target();
      else if(/^(qc|rtg)\//.test(key)) quay.target();
    },
    shipsActive:()=>tab==='ships',
    shipView:key=>tab==='ships' && key?.startsWith('ship/'),
    shipTarget(key) {
      stopOrbit();
      ships.choose(key);
      setTop(true);
    },
    shipError(message) {
      if(tab!=='ships') return;
      ships.choose(selected.startsWith('ship/')?selected:'');
      notify(message);
    },
    get replaying() {return trucks.playing() || quay.replaying();},
    get berthLocked() {return tab==='ships';},
    get planView() {
      // A crane task opens a perspective bay camera even from a 2D crane.
      if(activeSlot && tab==='home' && (!scenePick || rtgPickKey())) return false;
      return topView;
    },
    get keyboardFly() {
      const yardBox=tab==='yard' && activeSlot && sheet.classList.contains('hd-box');
      return !topView && tab!=='ships' && (sheet.hidden || yardBox) && !trucks.playing() && !quay.replaying();
    },
    manualView(change) {
      if(tab==='ships') return true;
      // Keep the replay camera mounted, including while parked or paused.
      if(trucks.moveReplay(change)) return true;
      if(change && !change.action && quay.replaying()) return true;
      if(activeSlot) {
        manualBoxView=true;
        clearTimeout(resizeTimer);
      }
      trucks.manual();
      if(tab==='home' && deviceKey(selected)) quay.manual();
      if(tab==='yard') yards.manual(!!activeSlot || !!yards.selected());

    },
    overview(data) {
      replayVisible=!!data?.replay;
      if(replayVisible) cancelAction();
      // A missed live poll must not unmount the task or release its camera.
      if(!data && (trucks.playing()||quay.replaying())) return;
      if(data && heldControls.size) {nextOverview=data;return;}
      nextOverview=null;
      if(data?.replay) {
        if(popup==='settings') fenceStatus(true);
        const names=[data.replay.machine,...(data.replay.partners||[]).map(p=>p.name)];
        link.dataset.state='replay';
        link.textContent='回放 · '+names.join('、');
        return;
      }
      snapshot=data;
      fleet.update(data);
      if(data && activeSlot && !marking && 'baySection' in data) {
        const current=data.baySection;
        if(current?.block===activeSlot.slice(0,2) && Number(current.bay)===Number(activeSlot.slice(2,4))) drawBay(current);
        else if(section) drawBay(section,'上次排列 · 可重新聚焦');
      }
      const online=data?.link==='subscribed';
      link.dataset.state=online?'live':'waiting';
      link.textContent=online?`实时 · ${data.devices.length} 个对象`:'等待数据';
      if(!data) {live=null;closeSheet();}
      if(popup==='settings' && !updatingLabels) {
        fenceStatus();
        const layers=pop.querySelector('select');
        layers.disabled=data?.layers==null;
        layers.value=String(data?.layers??9);
        pop.querySelector('[data-audio]').disabled=!video?.srcObject?.getAudioTracks?.().length;
        for(const el of pop.querySelectorAll('[data-model]')) {
          el.disabled=!data?.labelKinds;
          el.checked=!!data?.labelKinds?.includes(el.dataset.model);
        }
      }
      if(tab==='ships') ships.update(data,selected,live);
      else renderDock();
    },
    select(key) {
      if(key) closePop();

      if(selected && selected!==key && !selected.startsWith('worker/')) previous=selected;
      selected=key||'';live=null;mode='tasks';
      Object.assign(reportShift,shiftAt(Date.now()));
      stopOrbit();
      // A camera response may arrive after a swipe and a click on another
      // workspace. Only close the device selector, not the newly opened tab.
      if(!sheet.dataset.workspace && !sheet.classList.contains('hd-analysis')) closeSheet();
      if(tab==='yard' && key?.startsWith('vehicle/')) return activate('home');
      if(tab==='ships' && key && !key.startsWith('ship/')) return activate('home');
      renderDock(true);
    },
    detail(data) {
      if(data && data.key!==selected) return;
      if(!data && (trucks.playing()||quay.replaying())) return;
      live=data;
      if(['RTG','QC'].includes(data?.model)) lastCrane=data.name;
      renderDock();
    },
    get pickSignal() {return locating?.signal;},
    get rtgPickKey() {return rtgPickKey();},
    locate,locateGround,inspect
  };
  document.body.append(root);
  tickClock();
  account.classList.add('hd-user');
  document.body.classList.add('hd-active');
  if(video) video.muted=true;
  activate('home');
  card.hdt.overview(card.snapshot);
  settings();
}
