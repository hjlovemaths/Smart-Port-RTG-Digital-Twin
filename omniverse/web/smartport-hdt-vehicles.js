import {aivBattery,fleetArt} from './smartport-hdt-art.js?v=2';
import {esc,types,localTime} from './smartport-hdt-analysis.js?v=3';
import {berthTime} from './smartport-hdt-ships.js?v=10';

const fleetTabs={id:'设备编号',online:'在线状态',task:'任务执行',speed:'行驶状态',area:'位置',block:'堆区',load:'配载状态',fault:'设备故障',mode:'驾驶模式',equipment:'设备类型'};
const speedRanges=['S > 60','40 < S ≤ 60','35 < S ≤ 40','10 < S ≤ 35','0 < S ≤ 10','S = 0'];
const fleetGroups={
  shipName:['船名'],line:['干线','支线'],state:['靠泊','离泊'],plate:['设备编号'],
  online:['在线','离线'],task:['装船','卸船','其它','无'],speed:speedRanges,equipment:['传统','传升'],
  area:['经路','纬路','引桥路','内部路','路口道路','堆区作业道','岸区作业道','锁钮机作业道'],
  load:['双小箱','单大箱','前小箱','后小箱','无'],fault:['惯导错误','定位错误'],mode:['自动驾驶','人工驾驶']
};
const fleetOrder=['ITK','AIV','OTK','RTG','QC','SHIP','WORKER','ECH'];
const numberSort=new Intl.Collator('zh-CN',{numeric:true});
const vehicleOnline=row=>row.online==null?'未知':row.online?'在线':'离线';
function drivingMode(mode) {
  if(!mode) return '未知';
  if(/^(智驾|自动|自动驾驶|无人驾驶|auto)$/i.test(mode)) return '自动驾驶';
  if(/^(人工|手动|人工驾驶|手动驾驶|manual)$/i.test(mode)) return '人工驾驶';
  return mode;
}
function vehicleGroups(row,tab) {
  if(tab==='shipName') return ['船名'];
  if(tab==='plate') return ['设备编号'];
  if(tab==='id') return [row.name.match(/^[a-z]+\d/i)?.[0]||row.name.slice(0,2)];
  if(tab==='online') return [vehicleOnline(row)];
  if(tab==='speed') {
    const s=row.speed;
    return [Number.isFinite(s)?speedRanges[s>60?0:s>40?1:s>35?2:s>10?3:s>0?4:5]:'未知'];
  }
  if(tab==='fault') return row.faults||[];
  if(tab==='mode') return [drivingMode(row.mode)];
  return [row[tab]||'未知'];
}

function vehicleTile(row,model,tab) {
  if(model==='SHIP') {
    const t=berthTime(row.arrival);
    const time=t?localTime(t).slice(0,16).replace('T',' '):'—';
    const direction=({L:'左',R:'右'})[row.direction]||'—';
    const offset=Number.isFinite(row.start)?row.start+' m':'—';
    const label=[row.name,row.english,row.line,row.state,'靠泊时间 '+time,'进入船舶专题'].filter(Boolean).join(' · ');
    return `<button class="hv-tile hv-ship" data-focus="${esc(row.key)}" ${row.available?'':'disabled'}
        title="${esc(label)}" aria-label="${esc(label)}">
      <span class="hv-name"><b>${esc(row.name)}</b><span>${esc(row.line||'未知')}</span></span>
      <span class="hv-berth-time">靠泊时间 <strong>${time}</strong></span>
      <span class="hv-mooring"><span>泊位 <strong>${row.estimatedBerth?'约 ':''}${esc(row.berth)}</strong></span>
        <span>偏离 <strong>${offset}</strong></span>
        <span>档位 <strong>${row.estimatedTier?'约 ':''}${esc(row.tier)}</strong></span>
        <span>朝向 <strong>${direction}</strong></span></span></button>`;
  }
  if(model==='RTG') {
    const place=row.block?row.block+'堆 '+(row.bay?String(row.bay).padStart(2,'0')+'贝':'—贝'):'—';
    const station=Number.isFinite(row.station)?row.station.toFixed(1)+' m':'—';
    const label=[row.name,vehicleOnline(row),row.equipment,row.task,place,'轨道偏移 '+station,...(row.faults||[]),
      row.available?'':'无实时定位'].filter(Boolean).join(' · ');
    return `<button class="hv-tile hv-rtg" data-focus="${esc(row.key)}" ${row.available?'':'disabled'}
      title="${esc(label)}" aria-label="${esc(label)}" ${tab==='fault'&&row.faults?.length?'data-fault':''}
      data-status="${row.online==null?'unknown':row.online?'on':'off'}">
      <span class="hv-name"><b>${esc(row.name)}</b>${tab==='fault'?'<em>异常</em>':''}<i title="${vehicleOnline(row)}"></i></span>
      <span>位置 <strong>${esc(place)}</strong></span>
      <span>轨道偏移 <strong>${station}</strong></span></button>`;
  }
  if(model==='QC') {
    const position=Number.isFinite(row.station)?row.station.toFixed(1)+' m':'—';
    const place=row.offSurface?'超出轨道范围':!row.available?'无实时定位':position;
    const label=[row.name,vehicleOnline(row),row.equipment,row.task,row.ship,'岸线偏移 '+place].filter(Boolean).join(' · ');
    return `<button class="hv-tile hv-qc" data-focus="${esc(row.key)}" ${row.available?'':'disabled'}
      aria-label="${esc(label)}" title="${esc(label)}" data-status="${row.online==null?'unknown':row.online?'on':'off'}">
      <span class="hv-name"><b>${esc(row.name)}</b><i title="${vehicleOnline(row)}"></i></span>
      <span>作业船舶 <strong>${esc(row.ship||'—')}</strong></span>
      <span>岸线偏移 <strong>${place}</strong></span></button>`;
  }
  const status=vehicleOnline(row), mode=drivingMode(row.mode);
  const load=row.load||'未知', task=row.task||'未知';
  const deck=({'前小箱':'front','后小箱':'rear','双小箱':'twin','单大箱':'long','无':'empty'})[load]||'unknown';
  const speed=Number.isFinite(row.speed)?row.speed.toFixed(1)+' km/h':'— km/h';
  const place=row.place||(!row.available?'暂无实时定位':'位置未知');
  const flag=model==='AIV'&&mode!=='未知'?(mode==='自动驾驶'?'auto':mode):'';
  const loadLabel=(row.estimated?'推定配载':'配载')+' · '+load;
  const power=model==='AIV'?(row.energyLevel==null?'暂无电量数据':'剩余电量 '+row.energyLevel+'%'):'';
  const title=[row.name,status,place,speed,'任务 '+task,loadLabel,flag,power,...(row.faults||[])].filter(Boolean).join(' · ');
  const name=model==='OTK'?row.name.replace(/^([\u4e00-\u9fff][A-Z])(?=[A-Z0-9])/,'$1 '):row.name;
  const fault=!!row.faults?.length;
  return `<button class="hv-tile" data-focus="${esc(row.key)}" ${row.available?'':'disabled'} title="${esc(title)}"
    aria-label="${esc(title)}" data-status="${row.online==null?'unknown':row.online?'on':'off'}" ${fault?'data-fault':''}>
    <span class="hv-name"><b>${esc(name)}</b><em>${esc(flag)}</em><i title="${esc(fault?row.faults.join(' / '):status)}"></i></span>
    <span class="hv-place">${esc(place)}<small>${esc(tab==='fault'?row.faults.join(' / '):task!=='未知'&&task!=='无'?task:'')}</small></span>
    <span class="hv-line"><strong>${speed}</strong>${model==='AIV'?aivBattery(row.energyLevel):''}
      <span class="hv-deck" data-load="${deck}" title="${esc(loadLabel)}">${deck==='unknown'?'待核实':(row.estimated?'估':'')+'<i></i><i></i>'}</span>
    </span></button>`;
}

export function installVehicles({dock,sheet,content,openSheet,closeSheet}) {
  let model='',tab='id',group='',data,vehicles=[],stats={};
  let lastList=null;
  const countLabel=document.createElement('span');
  countLabel.className='hv-count';
  const search=document.createElement('input');
  search.type='search';
  search.className='hv-search';
  search.autocomplete='off';
  search.enterKeyHint='search';
  search.oninput=()=>render(true);
  search.onkeydown=e=>{
    if(e.isComposing || e.key!=='Enter') return;
    e.preventDefault();
    const options=content.querySelectorAll('.hv-tile');
    if(options.length===1 && !options[0].disabled) options[0].click();
    else search.blur();
  };
  const normalize=value=>String(value??'').toUpperCase().replace(/\s+/g,'');
  // Preserve unchanged buttons while the live counts refresh. Replacing a
  // touched or focused element loses its pending click and focus on iOS.
  function syncList(container,html) {
    const next=document.createElement('template');
    next.innerHTML=html;
    const old=Array.from(container.children);
    const items=Array.from(next.content.children);
    items.forEach((item,i)=>{
      if(!old[i]) container.append(item);
      else if(!item.isEqualNode(old[i])) old[i].replaceWith(item);
    });
    for(const item of old.slice(items.length)) item.remove();
  }
  function selectDock() {
    for(const b of dock.querySelectorAll('[data-filter]'))
      b.setAttribute('aria-expanded',String(b.dataset.filter===model));
  }
  function render(reset=false) {
    if(!model) return;
    const rtgLabels={task:['卸船','装船','翻箱','提箱','进箱','其它'],fault:['设备故障','作业异常','定位异常'],
      block:[...new Set([...(data?.rtgAreas||[]),...Object.keys(data?.yards||{}),
        ...vehicles.filter(r=>r.model==='RTG'&&r.block).map(r=>r.block)])].sort()};
    const labels=model==='QC'&&tab==='task'?['卸船','装船','其它']:
      (model==='RTG'&&rtgLabels[tab])||fleetGroups[tab]||[];
    const buckets=new Map(labels.map(label=>[label,[]]));
    const byId=model==='ITK' && tab==='id';
    // IECS sometimes uses a licence plate as trkTrkno. Keep these entries
    // searchable but don't turn their province prefixes into equipment tabs.
    const plate=row=>/^[\u4e00-\u9fff][A-Z][A-Z0-9]{5,6}$/i.test(row.name);
    const rows=vehicles.filter(row=>row.model===model).sort((a,b)=>
      (byId && Number(plate(a))-Number(plate(b))) || numberSort.compare(a.name,b.name));
    if(!byId) for(const row of rows) for(const key of vehicleGroups(row,tab)) {
      if(!buckets.has(key)) buckets.set(key,[]);
      buckets.get(key).push(row);
    }
    if(!buckets.has(group)) group=[...buckets].find(([,items])=>items.length)?.[0]||buckets.keys().next().value||'';
    const term=normalize(search.value);
    const items=term?rows.filter(row=>[row.name,row.english,row.key?.split('/').pop()].some(v=>normalize(v).includes(term))):
      byId?rows:buckets.get(group)||[];
    const available=items.filter(row=>row.available).length;
    countLabel.innerHTML=`${term?'匹配':byId?'全部设备':'当前分组'} <b>${items.length}</b>　可定位 <b>${available}</b>`;
    const tabs=content.querySelector('.hv-tabs'), groups=content.querySelector('.hv-groups');
    for(const button of tabs.children) button.setAttribute('aria-pressed',String(button.dataset.vehicleTab===tab));
    const scrollLeft=tab===groups.dataset.tab?groups.scrollLeft:0;
    const scrollTop=tab===groups.dataset.tab?groups.scrollTop:0;
    groups.dataset.tab=tab;
    const html=[...buckets].map(([label,entries])=>`<button data-vehicle-group="${esc(label)}" aria-pressed="${label===group}">
      ${esc(label)}${tab==='speed'&&label!=='未知'?' km/h':''}<b>${entries.length}</b></button>`).join('');
    const grid=content.querySelector('.hv-grid');
    const previous=reset?0:grid.scrollTop;
    const focused=document.activeElement;
    const focusKey=focused?.dataset?.focus, focusGroup=focused?.dataset?.vehicleGroup;
    groups.hidden=byId || !!term;
    syncList(groups,html);
    groups.scrollLeft=scrollLeft;
    groups.scrollTop=scrollTop;
    const note=content.querySelector('.hv-note');
    const info=tab==='speed'?'速度按连续定位估算，单位 km/h':tab==='fault'?'仅统计明确上报的惯导、定位异常':tab==='load'?'“估”表示推定配载。箱位或箱长无法确认时归入未知':tab==='online'?'按通信状态统计，缺少状态码时归入未知':'';
    note.textContent=model==='SHIP'?[rows.some(r=>r.estimatedBerth||r.estimatedTier)?'“约”表示按参考泊位位置或场景排布估算':'',
      tab==='line'&&rows.some(r=>!r.line)?'未取得船型代码的船舶归入未知':''].filter(Boolean).join('　·　'):
      model==='OTK'?info:model==='RTG'?[data?.rtgDirectory?'':'当前仅统计已接入场桥',
      ({fault:'仅列出已上报的异常，同一设备可有多项',task:'其它含未取得明确任务类型的场桥',
        online:'在线状态按设备上报，台账设备无定位记录时归入离线',block:'按堆区查看场桥分布，灰色卡片暂无可用定位'})[tab]||
        '轨道偏移按测绘轮道起点计算'].filter(Boolean).join('　·　'):
      model==='QC'?[data?.qcDirectory?'':'当前仅统计已接入岸桥',
      tab==='equipment'?'按台账类型分组，代码 1 为传升，2、3 为传统':tab==='task'?'其它含暂无明确装卸指令的岸桥':'岸线偏移从前沿轨道起点沿轨计算'].filter(Boolean).join('　·　'):
      [data?.fleet?.directory?'':'当前仅统计已接入车辆',info].filter(Boolean).join('　·　');
    if(term) note.textContent='跨分组搜索 · '+items.length+' / '+rows.length+' 项，清空搜索后返回原分组';
    note.hidden=!note.textContent;
    const empty=term?'未找到匹配项，请检查编号或名称':model==='SHIP'?(rows.length?'该分组暂无船舶':'暂无船舶定位'):
      tab==='fault'?'暂无上报的'+group:rows.length?'该分组暂无设备':'暂无设备数据';
    syncList(grid,items.map(row=>vehicleTile(row,model,term?'id':tab)).join('')||`<p class="hd-empty">${esc(empty)}</p>`);
    grid.scrollTop=previous;
    if(focusKey||focusGroup) {
      const match=[...(focusKey?grid:groups).children].find(b=>focusKey?b.dataset.focus===focusKey:b.dataset.vehicleGroup===focusGroup);
      match?.focus({preventScroll:true});
    }
  }
  function show(kind,restore=false) {
    if(model===kind) return closeSheet();
    openSheet(types[kind]);
    model=kind;
    const saved=restore && lastList?.model===kind?lastList:null;
    tab=saved?.tab||(model==='SHIP'?'shipName':model==='OTK'?'plate':'id');
    group=saved?.group||'';
    sheet.classList.add('hd-vehicles');
    sheet.classList.toggle('hv-yard-cranes',model==='RTG');
    sheet.classList.toggle('hv-ships',model==='SHIP');
    sheet.classList.toggle('hv-external',model==='OTK');
    sheet.querySelector('h2').innerHTML=fleetArt(kind)+esc(types[kind]);
    search.value=saved?.query||'';
    search.placeholder=model==='SHIP'?'查找中文名、英文名或船舶代码':model==='OTK'?'查找车牌号':'查找'+types[kind]+'编号';
    search.setAttribute('aria-label',search.placeholder);
    sheet.querySelector('h2').after(countLabel,search);
    const tabs=model==='SHIP'?['shipName','line','state']:model==='OTK'?['plate','task','speed','area','load']:
      model==='RTG'?['id','online','task','equipment','block','fault']:
      model==='QC'?['id','online','task','equipment']:['id','online','task','speed','area','load',model==='ITK'?'fault':'mode'];
    content.innerHTML=`<div class="hv-tabs" role="group" aria-label="设备分类">${tabs.map(key=>
      `<button data-vehicle-tab="${key}">${({shipName:'船名',line:'干支线',state:'靠离泊',plate:'设备编号'})[key]||fleetTabs[key]}</button>`).join('')}</div>
      <div class="hv-groups" role="group" aria-label="设备分组"></div>
      <div class="hv-grid"></div><small class="hv-note" hidden></small>`;
    selectDock();
    render(true);
    if(saved) {
      content.querySelector('.hv-grid').scrollTop=saved.top;
      content.querySelector('.hv-tabs').scrollLeft=saved.tabs;
      content.querySelector('.hv-groups').scrollTo(saved.left,saved.groups);
    }
  }
  return {
    close() {
      if(!model) return;
      const groups=content.querySelector('.hv-groups');
      lastList={model,tab,group,query:search.value,top:content.querySelector('.hv-grid').scrollTop,
        tabs:content.querySelector('.hv-tabs').scrollLeft,left:groups.scrollLeft,groups:groups.scrollTop};
      model='';
      countLabel.remove();
      search.remove();
      sheet.classList.remove('hd-vehicles','hv-yard-cranes','hv-ships','hv-external');
      selectDock();
    },
    update(snapshot) {
      data=snapshot;
      vehicles=data?.fleet?.vehicles??(data?.devices||[]).filter(d=>['ITK','AIV'].includes(d[1]))
        .map(d=>({key:d[0],model:d[1],name:d[2],available:d[16]!=='held',online:null}));
      const devices=data?.devices||[];
      if(!vehicles.some(r=>r.model==='OTK')) {
        vehicles=vehicles.concat(devices.filter(d=>d[1]==='OTK' && d[12]!=='off_surface' && !['held','pending','stale'].includes(d[16]))
          .map(d=>({key:d[0],model:'OTK',name:d[2],available:true,online:null})));
      }
      vehicles=vehicles.concat(devices.filter(d=>d[1]==='SHIP').map(d=>({
        ...data?.ships?.[d[0]],key:d[0],name:d[15]||data?.ships?.[d[0]]?.english||d[2],
        model:'SHIP',state:data?.ships?.[d[0]]?.state||'靠泊',available:d[12]!=='off_surface'
      })));
      vehicles=vehicles.concat(data?.quayCranes??(data?.devices||[]).filter(d=>d[1]==='QC')
        .map(d=>({key:d[0],model:'QC',name:d[2],available:true,online:null,task:'其它'})));
      vehicles=vehicles.concat(data?.yardCranes??(data?.devices||[]).filter(d=>d[1]==='RTG')
        .map(d=>({key:d[0],model:'RTG',name:d[2],available:true,online:null,task:'其它'})));
      stats={};
      for(const kind of ['ITK','AIV','QC','RTG']) {
        const rows=vehicles.filter(r=>r.model===kind);
        stats[kind]=[rows.filter(r=>r.online===true).length,rows.length,rows.some(r=>r.online!=null)];
      }
      render();
    },
    refreshCards(strip) {
      syncList(strip,this.cards());
    },
    cards() {
      return fleetOrder.map(k=>{
        const rows=data?.devices?.filter(d=>d[1]===k)||[];
        const numbered=k in stats;
        const [online,total,known]=stats[k]||[0,0,false];
        const count=numbered?(known?online:null):k==='WORKER'?data?.workers?.count:
          k==='OTK'?vehicles.filter(r=>r.model==='OTK').length:k==='SHIP'?vehicles.filter(r=>r.model==='SHIP'&&r.state==='靠泊').length:rows.length;
        const value=data?count??'—':'—';
        const progress=k==='SHIP'&&rows.length?Math.round(count*100/rows.length):
          numbered&&known&&total?Math.round(online*100/total):null;
        const label=numbered?'在线':['SHIP','OTK'].includes(k)?'在港':k==='WORKER'?'已定位':'已接入';
        const extra=numbered && data && total?' / '+total:k==='SHIP'&&data?' / '+rows.length:'';
        const outside=rows.filter(r=>r[12]==='off_surface').length;
        const summary=k==='WORKER'?'有效定位':outside?outside+' 超出范围':rows.filter(r=>!r[3]).length+' 待核实';
        return `<article class="hv-dock-item">
          <button class="hd-card" data-filter="${k}" aria-expanded="${model===k}">
            <span class="hv-kind">${types[k]}</span>${fleetArt(k)}
            <span class="hv-figure"><b>${value}</b><strong>${extra}</strong></span>
            ${numbered||k==='SHIP'?`<span class="hv-progress">${label}<i style="--ratio:${progress||0}%"></i>${progress==null?'—':progress+'%'}</span>`:
              `<small>${label} · ${summary}</small>`}
          </button>
          <button role="switch" data-label-toggle="${k}" aria-label="${types[k]}场景标签" title="显示或隐藏${types[k]}场景标签" aria-checked="${!!data?.labelKinds?.includes(k)}" ${data?.labelKinds?'':'disabled'}></button>
        </article>`;
      }).join('');
    },
    click(d) {
      if(d.fleetReturn) show(d.fleetReturn,true);
      else if(['ITK','AIV','QC','RTG','SHIP','OTK'].includes(d.filter)) show(d.filter);
      else if(model && d.vehicleTab) {search.value='';tab=d.vehicleTab;group='';render(true);}
      else if(model && d.vehicleGroup) {group=d.vehicleGroup;render(true);}
      else return false;
      return true;
    }
  };
}
