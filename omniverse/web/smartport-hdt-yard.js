import {hdtIcon} from './smartport-hdt-art.js?v=1';
import {esc,timeText,query} from './smartport-hdt-analysis.js?v=4';

const zones=['空箱','进口箱','出口箱','中转箱','冷藏箱','共享箱','框、超箱','危险箱'];
const zoneIcons=['box','inbound','outbound','transit','reefer','shared','large','danger'];
const yardValue=value=>value==null?'—':value.toLocaleString('zh-CN');
const yardTitle=i=>i<0?'全部堆场':zones[i]+'区';
const padYard=n=>String(n).padStart(2,'0');
const yardMeter=p=>`<span class="hy-track"><i style="width:${Math.min(100,p||0)}%"></i></span>`;
const yardPercent=p=>p==null?'—':p+'%';

function yardGroups(y) {
  const c=y.categories||{}, f=y.flows||{};
  return [c.空箱,f.进口箱,f.出口箱,f.中转箱,c.冷藏箱,
    f.进口箱 && f.出口箱, f.框超箱||c.框架箱||c.开顶箱,f.危险箱||c.危险箱].map(Boolean);
}

function yardTotals(rows) {
  const sum=key=>rows.length && rows.every(y=>Number.isFinite(y[key]))?
    rows.reduce((s,y)=>s+y[key],0):null;
  const count=sum('count'), capacity=sum('capacity');
  return {count,capacity,teu:sum('teu'),percent:capacity && count!=null?Math.round(count*100/capacity):null};
}

function yardBays(block,bays) {
  const result=new Map();
  for(const [raw,lanes] of Object.entries(bays||{})) {
    const bay=Number(raw);
    if(!Number.isInteger(bay)||bay<1||bay>99) continue;
    const slots=result.get(bay)||new Set();
    for(const [lane,levels] of Object.entries(lanes)) {
      for(const level of levels) {
        if(/^[1-6]$/.test(Number(lane)) && /^[1-9]$/.test(Number(level))) slots.add(Number(lane)*10+Number(level));
      }
    }
    result.set(bay,slots);
  }
  return [...result].sort(([a],[b])=>a-b).map(([bay,slots])=>{
    const height=Math.max(6,...[...slots].map(s=>s%10));
    const cells=[];
    for(let z=height;z>=1;z--) for(let lane=1;lane<=6;lane++) {
      const slot=block+padYard(bay)+lane+z;
      const label=`${block} 堆 ${padYard(bay)} 贝 ${lane} 排 ${z} 层`;
      cells.push(slots.has(lane*10+z)?
        `<button data-box="${esc(slot)}" data-lane="${lane}" title="${esc(label)}" aria-label="${esc(label)}"><i></i></button>`:
        '<span aria-hidden="true"></span>');
    }
    return `<article class="hy-bay" data-bay-id="${bay}">
      <header><button data-yard-bay="${bay}" aria-label="俯视 ${padYard(bay)} 贝" aria-pressed="false"><b>${padYard(bay)}</b> Bay <span>${slots.size} 箱　${6*height-slots.size} 空位</span></button></header>
      <div class="hy-cells" style="--tiers:${height}">${cells.join('')}</div>
      <footer>${[1,2,3,4,5,6].map(i=>`<span>${padYard(i)}</span>`).join('')}</footer></article>`;
  }).join('');
}

// Only the yard workspace uses this search. Keep the device finder and
// its keyboard shortcuts in the overview independent of the inventory.
function yardSearchPanel(pop,signal,locate) {
  const panel=pop.querySelector('.hy-search');
  panel.innerHTML=`<div class="hy-kind" role="group" aria-label="查询方式">
      <button type="button" data-find="slot">堆号</button>
      <button type="button" data-find="box">集装箱号</button>
      <button type="button" data-find="owner">持箱人</button>
    </div>
    <form autocomplete="off">
      <div class="hy-position">
      ${['堆','贝','排','层'].map((name,i)=>`<label><input type="text" name="${['block','bay','row','level'][i]}"
        aria-label="${name}号" inputmode="${i?'numeric':'text'}" autocapitalize="characters"
        enterkeyhint="search" placeholder="${['1C','46','2','3'][i]}"><span>${name}</span></label>`).join('')}
      </div>
      <input type="search" name="box" aria-label="集装箱号" placeholder="输入完整集装箱号" autocapitalize="characters" enterkeyhint="search" spellcheck="false">
      <input type="search" name="owner" aria-label="持箱人" placeholder="输入持箱人代码" autocapitalize="characters" enterkeyhint="search" maxlength="32" spellcheck="false">
      <button class="hy-submit" type="submit">${hdtIcon('search')}查询</button>
    </form>
    <p role="status" aria-live="polite"></p>
    <div class="hy-results" hidden></div>`;
  const form=panel.querySelector('form'),fields=form.elements;
  const status=panel.querySelector('[role=status]'),results=panel.querySelector('.hy-results');
  const keys=panel.querySelectorAll('[data-find]'),parts=Array.from(panel.querySelectorAll('.hy-position input'));
  const normal=s=>s.normalize('NFKC').trim().toUpperCase();
  const hint={slot:'可只填堆号，或继续填写贝、排、层。',box:'4 位字母和 7 位数字',owner:'按持箱人代码查找已同步的在场箱。'};
  let mode,request;
  function message(text,failed=false) {
    status.textContent=text;
    status.classList.toggle('hy-error',failed);
  }
  function reset() {
    request?.abort();
    results.hidden=true;
    results.replaceChildren();
    message(hint[mode]);
  }
  signal.addEventListener('abort',()=>request?.abort(),{once:true});
  function choose(kind) {
    mode=kind;
    reset();
    for(const key of keys) key.setAttribute('aria-pressed',String(key.dataset.find===mode));
    panel.querySelector('.hy-position').hidden=mode!=='slot';
    for(const input of parts) input.disabled=mode!=='slot';
    for(const name of ['box','owner']) fields[name].disabled=fields[name].hidden=mode!==name;
    const field=mode==='slot'?fields.block:fields[mode];
    field.focus({preventScroll:true});
    field.select();
  }
  for(const key of keys) key.onclick=()=>choose(key.dataset.find);
  form.oninput=e=>{
    reset();
    if(e.isComposing) return;
    const i=parts.indexOf(e.target);
    if(i<0) return;
    const value=normal(e.target.value);
    if(i===0 && /^[A-Z0-9]{2}\d{4}$/.test(value.replace(/[\s-]/g,''))) {
      const slot=value.replace(/[\s-]/g,'');
      [fields.block.value,fields.bay.value,fields.row.value,fields.level.value]=
        [slot.slice(0,2),slot.slice(2,4),slot[4],slot[5]];
      fields.level.focus();
    } else if(e.inputType?.startsWith('insert') && i<3 && value.length===(i===2?1:2)) {
      parts[i+1].focus();
      parts[i+1].select();
    }
  };
  function readPosition() {
    const [block,bay,row,level]=parts.map(p=>normal(p.value));
    if(!/^[A-Z0-9]{2}$/.test(block)) throw Error('请输入两位堆号，例如 35 或 1C');
    if(bay && (!/^\d{1,2}$/.test(bay) || !+bay)) throw Error('贝号范围为 01 至 99');
    if(row && !/^0?[1-6]$/.test(row)) throw Error('排号范围为 1 至 6');
    if(level && !/^0?[1-9]$/.test(level)) throw Error('层号范围为 1 至 9');
    if(level && (!bay || !row)) throw Error('查询具体箱位时，请填齐贝号和排号');
    if(row && !bay) throw Error('按排定位时，请先填写贝号');
    const slot=block+(bay?padYard(bay):'')+(level?String(+row)+String(+level):'');
    return {slot,row:level?0:+row};
  }
  function list(data,op) {
    const {rows,total,page,pageSize}=data;
    const pages=Math.ceil(total/pageSize);
    results.hidden=false;
    results.innerHTML=`<header><span>匹配 <b>${total}</b> 箱</span>${pages>1?`<button data-page="${page-1}" aria-label="上一页" ${page===1?'disabled':''}>${hdtIcon('left')}</button>
        <small>${page} / ${pages}</small><button data-page="${page+1}" aria-label="下一页" ${page===pages?'disabled':''}>${hdtIcon('right')}</button>`:''}</header>
      <div>${rows.map(({box,slot},i)=>`<div class="hy-match">
        <button data-hit="${i}" aria-pressed="false"><b>${esc(box)}</b>
          <span>${esc(slot.slice(0,2))} 堆 ${esc(slot.slice(2,4))} 贝 ${esc(slot[4])} 排 ${esc(slot[5])} 层</span></button>
        <button data-info="${i}" aria-label="查看 ${esc(box)} 箱信息" title="箱信息">${hdtIcon('right')}</button></div>`).join('')}</div>`;
    const focus=async(i,info=false)=>{
      if(op.aborted) return;
      for(const b of results.querySelectorAll('[data-hit]')) b.setAttribute('aria-pressed',String(+b.dataset.hit===i));
      message('已选 '+rows[i].box+'，点击右侧箭头查看详情。');
      try {
        await locate(rows[i],op,!info);
      } catch(error) {if(!op.aborted) message(error.message,true);}
    };
    results.onclick=e=>{
      const d=e.target.closest('button')?.dataset;
      if(d?.page) run(+d.page);
      else if(d?.hit!=null) focus(+d.hit);
      else if(d?.info!=null) focus(+d.info,true);
    };
    return focus(0);
  }
  async function run(page=1) {
    reset();
    const op=(request=new AbortController()).signal;
    try {
      if(mode==='slot') return await locate(readPosition(),op);
      const value=normal(fields[mode].value);
      const id=mode==='box'?value.replace(/[\s-]/g,''):value;
      if(mode==='box' && !/^[A-Z]{4}\d{7}$/.test(id)) throw Error('请输入 4 位字母和 7 位数字组成的箱号');
      if(mode==='owner' && !/^[A-Z0-9\u4e00-\u9fff][A-Z0-9\u4e00-\u9fff ._&-]{0,31}$/.test(id))
        throw Error('请输入有效的持箱人代码');
      message('正在查询在场箱…');
      const data=await query({hdt:'yardLookup',[mode]:id,page},op);
      if(op.aborted) return;
      if(mode==='box' && !data.total) {
        // The IECS ledger may already have a box in a block awaiting sync.
        const report=await query({hdt:'box',box:id},op);
        if(op.aborted) return;
        const latest=report.rows.filter(r=>r.iycCntrno?.trim().toUpperCase()===id)
          .sort((a,b)=>String(b.iycLstupddt||'').localeCompare(String(a.iycLstupddt||'')))[0];
        const slot=normal(latest?.iycYlocation||'');
        if(!/^[A-Z0-9]{2}\d{2}[1-6][1-9]$/.test(slot)) throw Error('未查到该箱的有效在场位置');
        return await locate({slot,box:id},op);
      }
      if(!data.rows.length) throw Error(data.available?'已同步库存中没有匹配的在场箱':'库存尚未提供持箱人代码');
      if(data.total===1) return await locate(data.rows[0],op);
      document.activeElement?.blur();
      return await list(data,op);
    } catch(error) {
      if(!op.aborted) message(error.message||'查询失败，请稍后重试',true);
    }
  }
  form.onsubmit=e=>{e.preventDefault();run();};
  choose('slot');
}

export function installYards({root,card,dock,sheet,content,video,openSheet,closeSheet,notify,stopOrbit,isTop,setTop,highlight,inspectedSlot}) {
  let active=false, data, rows=[], zone=-1, block='', group='', lane=0, signature='', pinned=false;
  let lastHtml='', lights='', busy=false, pending=null, resizeTimer, viewRequest;
  let selection='', entered=false, expiry, waitingForYards=false, jumpTo='';
  const enabled=new Set();
  const members=i=>rows.filter(y=>i<0 || y.groups[i]);
  const areaOpen=()=>sheet.classList.contains('hd-areas');
  async function post(params,signal) {
    const res=await fetch('/api/port-monitor',{method:'POST',body:new URLSearchParams(params),signal});
    if(!res.ok) throw Error((await res.json()).detail||'堆场视图暂不可用');
  }
  function litYards() {
    if(!active || !enabled.size) return [];
    return rows.filter(y=>y.mapped!==null).map(y=>{
      let mask=0;
      for(const i of enabled) if(y.groups[i]) mask|=1<<i;
      return {block:y.block,mask};
    }).filter(y=>y.mask);
  }
  async function illuminate(renew=false) {
    const lit=litYards(), keys=lit.map(y=>y.block), types=lit.map(y=>y.mask);
    const focus=active?block:'';
    const value=keys.join(',')+'|'+types.join(',')+'|'+focus+'|'+(focus?lane:0);
    if(value===lights && !renew) return;
    if(!lights && !keys.length && !focus) return;
    lights=keys.length||focus?value:'';
    pending={yardLights:keys.join(',')||'none'};
    if(types.length) pending.yardTypes=types.join(',');
    if(focus) Object.assign(pending,{yardFocus:focus,yardLane:String(lane)});
    if(busy) return;
    busy=true;
    while(pending) {
      const params=pending;
      pending=null;
      try {await post(params,AbortSignal.timeout(4000));}
      catch(error) {if(active&&!pending) notify(error.message);}
    }
    busy=false;
  }
  setInterval(()=>{if(active && lights && !document.hidden) illuminate(true);},20000);
  document.addEventListener('visibilitychange',()=>{if(active && !document.hidden) illuminate(true);});
  window.addEventListener('pagehide',()=>{
    if(lights) navigator.sendBeacon('/api/port-monitor',new URLSearchParams({yardLights:'none'}));
    lights='';
  });

  function yardWindow(panel=false) {
    const r=video?.getBoundingClientRect();
    if(!r?.width || !r.height) return '0.02,0.1,0.9,0.43';
    const scale=Math.min(r.width/(video.videoWidth||1920),r.height/(video.videoHeight||1080));
    const w=scale*(video.videoWidth||1920), h=scale*(video.videoHeight||1080);
    const x=r.left+(r.width-w)/2,y=r.top+(r.height-h)/2;
    const clip=v=>Math.max(0,Math.min(1,v));
    const t=clip((root.querySelector('.hd-top').getBoundingClientRect().bottom+6-y)/h);
    const b=clip(((dock.offsetHeight?dock.getBoundingClientRect().top:innerHeight)-8-y)/h);
    let right=clip((root.querySelector('.hd-tools').getBoundingClientRect().left-x-6)/w);
    if(panel && !sheet.hidden) {
      const bounds=sheet.getBoundingClientRect();
      right=clip((bounds.left-10-x)/w);
    }
    const results=root.querySelector('.hd-pop:not([hidden]) .hy-results:not([hidden])');
    if(results) {
      const edge=(results.parentElement.getBoundingClientRect().left-10-x)/w;
      if(edge>.24) right=Math.min(right,edge);
    }
    if(right<.1 || b-t<.1) return '0.02,0.1,0.9,0.43';
    return [0,t,right,b-t].map(n=>n.toFixed(5)).join(',');
  }
  function paintPick() {
    const bay=selection.slice(0,2)===block?Number(selection.slice(2,4)):0;
    const jump=dock.querySelector('[data-yard-jump]');
    if(jump) jump.value=bay && jump.querySelector('option[value="'+bay+'"]')?String(bay):'';
    for(const button of dock.querySelectorAll('[data-yard-bay]'))
      button.setAttribute('aria-pressed',String(Number(button.dataset.yardBay)===bay));
    if(bay && jumpTo===selection) {
      const target=dock.querySelector('[data-bay-id="'+bay+'"]');
      if(target) {
        jumpTo='';
        target.scrollIntoView({block:'nearest',inline:'center'});
      }
    }
    const previous=dock.querySelector('[data-box][aria-pressed=true]');
    previous?.removeAttribute('aria-pressed');
    if(selection.length===6 && bay) {
      const picked=dock.querySelector('[data-box="'+selection+'"]');
      picked?.setAttribute('aria-pressed','true');
    }
  }
  function pick(address) {
    clearTimeout(expiry);
    selection=address;
    if(!address) jumpTo='';
    paintPick();
    if(address) {
      pinned=true;
      expiry=setTimeout(()=>pick(''),90000);
    }
  }
  function clearPick() {
    if(selection) highlight('');
  }
  async function selectBay(value) {
    stopOrbit();
    const address=block+padYard(value);
    if(sheet.classList.contains('hd-box')) closeSheet(false);
    if(card.roam?.active) {
      try {await card.roam.exit();} catch {return notify('巡航退出失败');}
    }
    if(active && block===address.slice(0,2)) highlight(address);
  }
  function paintView() {
    const button=dock.querySelector('[data-yard-view]');
    if(button) {
      button.setAttribute('aria-checked',String(!isTop()));
      button.title=isTop()?'切换到沿贝斜视':'切换到平面俯视';
    }
  }
  async function frame(plan=isTop(),command=null) {
    stopOrbit();
    viewRequest?.abort();
    const local=(viewRequest=new AbortController()).signal;
    const signal=command?AbortSignal.any([local,command.signal]):local;
    const previous=isTop();
    setTop(plan);
    paintView();
    try {
      if(card.roam?.active) await card.roam.exit();
      if(signal.aborted || !active) return;
      const params={yardFocus:block||'all',yardView:yardWindow(),yardMode:plan?'top':'oblique'};
      if(!block && enabled.size) {
        const targets=litYards();
        if(targets.length) params.yardTargets=targets.map(y=>y.block).join(',');
      }
      await post(params,signal);
      if(!signal.aborted) pinned=true;
      return !signal.aborted;
    } catch(error) {
      if(!signal.aborted) {
        setTop(previous);
        paintView();
        if(command) throw error;
        notify(error.message);
      }
    }
  }
  function toggleView() {
    const next=!isTop();
    if(block && selection && selection.startsWith(block)) {
      stopOrbit();
      viewRequest?.abort();
      setTop(next);
      paintView();
      return highlight(selection);
    }
    closeSheet();
    clearPick();
    return frame(next);
  }
  function resize() {
    clearTimeout(resizeTimer);
    resizeTimer=setTimeout(()=>{
      if(active && pinned && sheet.hidden) {
        if(selection) highlight(selection);
        else frame();
      }
    },180);
  }
  window.addEventListener('resize',resize);
  video?.addEventListener('resize',resize);

  function cards() {
    const synced=rows.filter(y=>y.updated).length;
    return `<div class="hy-summary"><button data-zone="-1">${hdtIcon('yard')}全部堆场${hdtIcon('right')}</button>
      <span>${synced? `已同步 ${synced} / ${rows.length} 堆`:'等待库存同步'}　·　按在场箱分类，混合堆可重复计入　·　堆内箱量 / 容量</span></div>
      <div class="hy-cards">${zones.map((name,i)=>{
        const list=members(i), s=yardTotals(list);
        const hint=i===5?'同时有进口箱和出口箱的堆场':`${list.length} 个匹配堆场`;
        return `<article class="hy-zone" ${i===7?'data-danger':''}>
          <button data-zone="${i}" title="${hint}"><span>${hdtIcon(zoneIcons[i])}${name}区</span>
          <strong>${yardValue(s.count)}<small> / ${yardValue(s.capacity)}</small></strong>
          <footer>${yardMeter(s.percent)}${yardPercent(s.percent)}</footer></button>
          <button role="switch" aria-checked="${enabled.has(i)}" aria-label="点亮${name}区" data-lights="${i}" title="点亮或关闭${name}区"></button></article>`;
      }).join('')}</div>`;
  }
  function overview() {
    const list=members(zone), stats=yardTotals(list);
    const groups=[...new Set(list.map(y=>y.block.slice(-1)))].sort();
    if(!groups.includes(group)) group='';
    const scroll=content.scrollTop;
    content.innerHTML=`<div class="hy-facts">堆场 <b>${list.length}</b> 总箱量 <b>${stats.count??'—'} U</b>
      折合 <b>${stats.teu??'—'} TEU</b> 堆存密度 <b>${yardPercent(stats.percent)}</b></div>
      <div class="hy-filters">${['',...groups].map(g=>`<button data-group="${esc(g)}" aria-pressed="${g===group}">${g?esc(g)+' 排':'全部'}</button>`).join('')}</div>
      <div class="hy-blocks">${list.filter(y=>!group||y.block.endsWith(group)).map(y=>{
        const s=yardTotals([y]);
        return `<button data-yard-key="${esc(y.block)}" ${y.mapped===null?'disabled':''}>
          <header><b>${esc(y.block)} 堆</b>${yardPercent(s.percent)} 占用</header>${yardMeter(s.percent)}
          <strong>${s.count??'—'} U <span>${s.teu??'—'} TEU</span></strong>
          <small>${y.mapped===null?'无场景标定':y.failed?'库存待更新':y.updated?timeText(y.updated)+(isTop()?'　俯视堆区 ›':'　斜视堆区 ›'):'等待库存同步'}</small></button>`;
      }).join('')}</div>
      ${list.length?'':'<p class="hd-empty">已同步库存中暂无匹配堆场，可从「全部堆场」查看。</p>'}
      <small>按堆号末位筛选排。共享箱区按同堆有进口和出口箱统计。未取得分类或容量时显示 —。</small>`;
    content.scrollTop=scroll;
  }
  function showZone(i) {
    if(i!==zone) group='';
    zone=i;
    openSheet(yardTitle(i)+' · 箱区概览');
    sheet.classList.add('hd-areas');
    overview();
  }
  function detail() {
    const y=rows.find(r=>r.block===block);
    const stock=data?.yard?.block===block?data.yard:null;
    const s=yardTotals(y?[y]:[]);
    const grid=yardBays(block,stock?.bays);
    return `<header class="hy-controls"><button data-yard-back>${hdtIcon('left')}返回</button><b>${esc(block)} 堆</b>
      <button data-yard-view role="switch" aria-label="斜视堆区" aria-checked="${!isTop()}"><span>俯视堆区</span><i></i><span>斜视堆区</span></button>
      <span>排</span>${[0,1,2,3,4,5,6].map(n=>`<button data-yard-lane="${n}" aria-pressed="${lane===n}">${n||'全部'}</button>`).join('')}
      <span class="hy-legend"><i></i>有箱<i></i>空位</span>
      <button data-scroll="-1" aria-label="向前浏览贝位">‹</button><button data-scroll="1" aria-label="向后浏览贝位">›</button></header>
      <div class="hy-detail"><article class="hy-info">
      <small>${yardTitle(zone)}</small><strong>${esc(block)} 堆</strong>
      <select data-yard-jump aria-label="跳转堆场贝位" ${grid?'':'disabled'}><option value="" disabled selected>跳转到贝</option></select>
      <span>堆存密度　${yardPercent(s.percent)}</span>${yardMeter(s.percent)}
      <strong>${s.count??'—'} U</strong><span>${s.teu??'—'} TEU</span>
      <small>${y?.failed?'待更新':y?.updated?'同步 '+timeText(y.updated):'等待同步'}</small></article>
      <div class="hy-bays">${grid||`<p>${!y?'该堆已停止同步':stock?.bays?'暂无在场箱':'等待贝位明细…'}</p>`}</div></div>`;
  }
  function showLane() {
    for(const button of dock.querySelectorAll('[data-yard-lane]'))
      button.setAttribute('aria-pressed',String(Number(button.dataset.yardLane)===lane));
    for(const box of dock.querySelectorAll('[data-lane]'))
      box.style.opacity=lane && Number(box.dataset.lane)!==lane?'.3':'';
  }
  function render(force=false) {
    const stock=block && data?.yard?.block===block?data.yard:null;
    const key=JSON.stringify([block,data?.yards,stock?.updated,!!stock?.bays,stock?.error]);
    if(!force && key===signature) return;
    signature=key;
    rows=Object.entries(data?.yards||{}).sort(([a],[b])=>a.localeCompare(b))
      .map(([id,y])=>({...y,block:id,groups:yardGroups(y)}));
    root.classList.toggle('hd-yard-detail',!!block);
    const scroller=block?'.hy-bays':'.hy-cards';
    const left=dock.querySelector(scroller)?.scrollLeft||0;
    const html=block?detail():cards();
    if(lastHtml!==html) {
      dock.innerHTML=html;
      lastHtml=html;
      dock.querySelector(scroller).scrollLeft=left;
      const jump=dock.querySelector('[data-yard-jump]');
      if(jump) {
        const bays=new Map([...dock.querySelectorAll('[data-bay-id]')].map(el=>[el.dataset.bayId,el]));
        for(const [number,el] of bays) {
          const count=el.querySelectorAll('[data-box]').length;
          jump.add(new Option(padYard(number)+' 贝 · '+count+' 箱',number));
        }
        jump.onchange=()=>{
          const target=bays.get(jump.value);
          if(!target) return;
          target.scrollIntoView({block:'nearest',inline:'center'});
          selectBay(jump.value);
        };
      }
      paintPick();
    }
    showLane();
    paintView();
    if(areaOpen()) overview();
    illuminate();
    if(waitingForYards && !block && litYards().length) {
      waitingForYards=false;
      frame();
    }
  }
  function manual(keepSelection=false) {
    pinned=false;
    viewRequest?.abort();
    if(!keepSelection) clearPick();
  }
  function openBlock(key,row=0) {
    // The next frame or mark supersedes the old one. Avoid a separate
    // clear request that briefly restores the previous camera between hits.
    closeSheet(false);
    manual(true);
    pick('');
    waitingForYards=false;
    dock.hidden=false;
    block=key;
    lane=row;
    render(true);
    const picker=card.querySelector('.yard select');
    if(picker && picker.value!==block && Array.from(picker.options).some(o=>o.value===block)) {
      picker.value=block;
      picker.dispatchEvent(new Event('change'));
    }
  }

  async function locateResult({slot,box='',row=0},signal,close,inspect,keepList=false,command=null) {
    const key=slot.slice(0,2);
    if(!active || signal.aborted) return;
    const y=data?.yards?.[key];
    if(y?.mapped===null || (!y && !data?.rtgAreas?.includes(key)))
      throw Error('该堆号暂无场景标定');
    if(data?.layers==null) throw Error('当前场景未加载堆箱');
    if(card.roam?.active) await card.roam.exit();
    if(!active || signal.aborted) return;
    if(!keepList) close();
    zone=-1;
    group='';
    openBlock(key,row);
    if(slot.length===2) return frame(isTop(),command);
    jumpTo=slot;
    stopOrbit();
    if(slot.length===4 || keepList) return highlight(slot,false,command);
    return inspect(slot,0,false,box,false,command);
  }

  function reset() {
    closeSheet();
    manual();
    block=group='';
    lane=0;
    render(true);
    frame();
  }
  return {
    update(snapshot,force) {
      active=true;
      data=snapshot;
      render(force);
      if(!entered && data?.layers!=null) {
        entered=true;
        frame();
      }
    },
    manual, pick, yardWindow, reset, toggleView, paintView,
    skipOverview(){entered=true;},
    locateCommand(command,inspect) {
      return locateResult(command,command.signal,()=>{},inspect,false,command);
    },
    search(pop,signal,close,inspect) {
      yardSearchPanel(pop,signal,(result,actionSignal,keepList)=>
        locateResult(result,actionSignal,close,inspect,keepList));
    },
    selected:()=>selection,
    leave() {
      manual();
      active=entered=waitingForYards=false;
      block=group=signature='';
      lane=0;
      lastHtml='';
      root.classList.remove('hd-yard-detail');
      enabled.clear();
      illuminate();
    },
    click(button) {
      const d=button.dataset;
      if(d.zone!=null) showZone(Number(d.zone));
      else if(d.lights!=null) {
        const i=Number(d.lights);
        if(areaOpen()) closeSheet();
        if(enabled.has(i)) enabled.delete(i);
        else enabled.add(i);
        waitingForYards=!!enabled.size && !litYards().length;
        if(enabled.has(i) && !members(i).some(y=>y.mapped!==null)) notify('暂无匹配堆场，同步后自动点亮');
        lastHtml='';
        button.setAttribute('aria-checked',String(enabled.has(i)));
        illuminate();
        if(!waitingForYards) frame();
      } else if(d.group!=null) {group=d.group;overview();}
      else if(d.yardKey) {
        openBlock(d.yardKey);
        frame();
      } else if(d.yardBay!=null) selectBay(d.yardBay);
      else if(d.yardView!=null) toggleView();
      else if(d.yardBack!=null) {
        const previous=group;
        reset();
        group=previous;
        showZone(zone);
      } else if(d.yardLane!=null) {
        lane=Number(d.yardLane);
        showLane();
        illuminate(true);
        if(lane && !selection) {
          // Manual zoom can clear the USD mark while the box card remains.
          // Re-anchor on its bay without moving the camera.
          const slot=inspectedSlot();
          if(slot && slot.startsWith(block)) highlight(slot,true);
          else notify('已选第 '+lane+' 排，点贝号或箱格查看本贝和邻贝的白框');
        }
      }
      else if(d.scroll) {
        const list=dock.querySelector('.hy-bays');
        list.scrollBy({left:Number(d.scroll)*((list.querySelector('article')?.offsetWidth||250)+12),behavior:'smooth'});
      } else return false;
      return true;
    }
  };
}
