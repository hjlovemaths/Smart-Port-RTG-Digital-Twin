const assert = require('node:assert/strict');
const {execFileSync} = require('node:child_process');
const fs = require('node:fs');
const path = require('node:path');
const os = require('node:os');
const test = require('node:test');
const {pathToFileURL} = require('node:url');
const browser = [process.env.SMARTPORT_TEST_BROWSER,'C:/Program Files/Google/Chrome/Application/chrome.exe',
  'C:/Program Files (x86)/Microsoft/Edge/Application/msedge.exe'].find(p=>p&&fs.existsSync(p));

async function exercise() {
  const $=s=>document.querySelector(s), pause=()=>new Promise(r=>setTimeout(r,60));
  const result={};
  window.addEventListener('unhandledrejection',e=>{result.rejection=String(e.reason?.stack||e.reason);});
  const now=Date.now(), devices=[['rtg/H245','RTG','H245',true],['qc/H101','QC','H101',true]];
  const ships={'ship/B':{start:40,english:'BETA',frame:[.30,.045],line:'支线',state:'离泊'},
    'ship/A':{start:165,english:'ALPHA',frame:[.30,.045],line:'干线',state:'靠泊',berth:2,tier:'外档',direction:'R',arrival:'2026-12-29 08:42:00'}};
  for(const k of ['A','B']) {
    const row=['ship/'+k,'SHIP',k,true];
    row[15]=k==='A'?'甲号':'乙号';
    devices.push(row);
  }
  const cameras=[];
  const yardCranes=[
    {model:'RTG',name:'H245',key:'rtg/H245',block:'1C',bay:26,station:147.82,online:true,available:true,equipment:'传升',task:'卸船',faults:['定位异常']},
    {model:'RTG',name:'H207',key:'rtg/H207',block:'13',bay:21,station:0,online:false,available:false,equipment:'传统',task:'其它',faults:['设备故障']}
  ];
  let rtgView='',emptyReplay=false;
  let manifestMode='';
  const quayCranes=Array.from({length:12},(_,i)=>({
    model:'QC',key:'qc/H'+(101+i),name:'H'+(101+i),online:i<8,available:true,station:107.8+i*81,
    task:i<3?'卸船':i<10?'装船':'其它',equipment:i<7?'传升':'传统',ship:'测试船'
  }));
  let qcView='';
  const truck='vehicle/H331';
  const otk='vehicle/沪GJ2780';
  let truckView='';
  const replayCommands=[];
  let unavailable=false;
  const fleet={directory:true,vehicles:[
    {key:otk,name:'沪GJ2780',model:'OTK',available:true,area:'堆区作业道',place:'2F 堆',speed:37,task:'无',load:'无',faults:['定位错误']},
    {key:'vehicle/沪A12345',name:'沪A12345',model:'OTK',available:true,area:'经路',speed:0,task:'装船',load:'单大箱'},
    {key:truck,name:'H331',model:'ITK',available:true,online:true,area:'纬路',place:'纬三路',speed:35,task:'卸船',load:'双小箱',faults:[]},
    {key:'vehicle/H400',name:'H400',model:'ITK',available:false,online:false},
    {key:'vehicle/H332',name:'H332',model:'ITK',available:true,online:true,area:'经路',place:'经四路',speed:60,task:'装船',load:'单大箱',faults:['定位错误']},
    {key:'vehicle/H801',name:'H801',model:'AIV',energyLevel:62,available:true,online:true,mode:'智驾',speed:0,task:'无',load:'无'}
  ]};
  let labelKinds=[];
  const fences={enabled:true,active:7,total:9,rejected:0,state:'ok',updated:now/1000};
  let historyOffline=false;
  const start=new Date(now+28800000);
  start.setUTCHours(start.getUTCHours()<8?-4:start.getUTCHours()<20?8:20,0,0,0);
  const begin=start.getTime()-28800000;
  const samples=Array.from({length:8},(_,i)=>({at:begin+i*10000,x:i===4?90:i*30,y:0,
    task:i<2?'A':'B',type:i<2?'LOAD':'DSCH',road:i<4?'经二路':'纬三路',speed:i===4?0:10.8,mode:i<4?1:2,load:true}));
  const yards={'34':{block:'34',updated:now,count:1,categories:{空箱:1},capacity:10},
    '35':{block:'35',updated:now,count:1,capacity:4,teu:2,flows:{出口箱:1}}};
  const lighting=[],yardViews=[],bayPicks=[],closeUps=[],lanePicks=[];
  const marks=[], views=[], etaActions=[];
  const picks=[], ground=[];
  let hit={yardSlot:{block:'35',bay:6,row:5,level:2},rows:[]};
  window.fetch=async (url,opts={})=>{
    if(url.endsWith('/inspect-at')) {
      picks.push(JSON.parse(opts.body).pickContainers);
      return {ok:true,json:async()=>hit};
    }
    if(url.endsWith('/navigate')) {
      ground.push(JSON.parse(opts.body));
      return {ok:true,json:async()=>({})};
    }
    if(url.includes('hdt-hull.bin')) return new Response(Uint8Array.from(atob(hullBytes),c=>c.charCodeAt(0)));
    if(opts.body?.has('eta')) etaActions.push(Object.fromEntries(opts.body));
    if(opts.body?.has('replay')) replayCommands.push(Object.fromEntries(opts.body));
    if(unavailable && ['start','sync'].includes(opts.body?.get('replay'))) return {ok:false};
    if(opts.body?.has('yardLights')) lighting.push(opts.body.get('yardLights'));
    if(opts.body?.has('yardLane')) lanePicks.push(Object.fromEntries(opts.body));
    if(opts.body?.has('yardView')) yardViews.push(Object.fromEntries(opts.body));
    if(opts.body?.has('highlightSlot')) marks.push(opts.body.get('highlightSlot'));
    if(opts.body?.has('layers')) return {ok:true,json:async()=>({layers:Number(opts.body.get('layers'))})};
    const p=new URL(url,'http://test.invalid').searchParams;
    const block=p.get('block')||'34';
    if(opts.body?.has('labelKinds')) labelKinds=opts.body.get('labelKinds').split(',');
    if(opts.body?.has('showFences')) {
      fences.enabled=opts.body.get('showFences')==='1';
      return {ok:true,json:async()=>({enabled:fences.enabled})};
    }
    let data={link:'subscribed',devices,ships,yards,fleet,quayCranes,qcDirectory:true,labelKinds,now,layers:9,streams:{},yard:{...yards[block],bays:{'06':{'5':['2']}}}};
    data.fences={...fences};
    if(opts.body?.has('deviceView')) {
      const device=opts.body.get('key'),view=opts.body.get('deviceView');
      if(device.startsWith('qc/')) qcView=view;
      if(device.startsWith('vehicle/')) truckView=view;
      if(device.startsWith('rtg/')) rtgView=view;
    }
    if(data.devices) Object.assign(data,{yardCranes,rtgDirectory:true,rtgAreas:['10','13','1C']});
    if(opts.body?.has('key')) cameras.push([opts.body.get('key'),opts.body.get('shipView')]);
    if(opts.body?.has('bayView') || (opts.body?.has('highlightSlot') && opts.body.get('highlightSlot')!=='clear')) {
      const value=opts.body.get('highlightSlot')||opts.body.get('highlightBay');
      if(opts.body.has('highlightBay')) bayPicks.push(value);
      else if(opts.body.has('bayView')) {
        closeUps.push(opts.body.get('closeUp'));
        views.push(opts.body.get('bayView').split(',').map(Number));
      }
      data={baySection:{block:value.slice(0,2),bay:value.slice(2,4),measured:true,
        lanes:{'1':[1],'2':[1],'4':[1,2],'5':[1,2,3],'6':[1]}}};
      if(opts.body.has('expectedBox')) {
        if(opts.body.get('expectedBox')!=='TEST1111111') return {ok:false,json:async()=>({detail:'当前箱位已变化'})};
        data.stockNumber='TEST1111111';
      }
    }
    if(p.get('key')) data={name:'H245',key:'rtg/H245',model:'RTG',info:{sosWorkMode:'4'},now,timestamp:now,link:'subscribed',
      rtg:yardCranes[0],rtgBounds:[.38,.15,.51,.57],plc:{received:now,values:{},invalid:[]},
      motion:{state:'live',encoder_m:19.56,trolley_m:19.56,hoist_m:11.93,locked:true,aligned_row:1},
      sample:{distance:4600,mode4:2711},section:{block:'1C',bay:'26',lanes:{1:[1,2],2:[1]}},
      tasks:{state:'idle',pendingCount:1,pending:[{stage:'待执行',id:'123',type:'装船'}]}};
    if(p.get('key')==='qc/H101') data={key:'qc/H101',name:'H101',model:'QC',now,timestamp:now,link:'subscribed',
      info:{qcWorkType:'自动'},quay:quayCranes[0],qcBounds:[.37,.13,.43,.57],sample:{distance:2553,auto:75},
      plc:{received:now,values:{},invalid:[]},motion:{state:'live',trolley_m:12.67,hoist_m:27.35,locked:true},
      tasks:{state:'active',count:1,items:[{id:'A',type:'卸船'}],pendingCount:1,pending:[{id:'B',type:'装船'}]},
      nearby:[{key:truck,name:'H331',distance:25,seconds:88}]};
    if(p.get('key')===truck) data={key:truck,name:'H331',model:'ITK',now,timestamp:now,link:'subscribed',
      info:{taskId:'B',vehicleSpeed:8,withContainer:1,reportedLane:'3'},position:{x:210,y:0,heading:30},road:'纬三路',
      tasks:{state:'active',items:[{id:'B',type:'卸船',target:'340652',size:'40',stage:'已装车'}]}};
    if(p.get('key')===otk) data={key:otk,model:'OTK',name:'沪GJ2780',now,timestamp:now,link:'subscribed',
      info:{reportedLane:'2',withContainer:0},position:{x:210,y:0,heading:30},road:'2F堆区通道',vehicle:fleet.vehicles[0],
      truckBounds:[.31,.34,.58,.46]};
    if(ships[p.get('key')]) {
      const key=p.get('key'), second=key==='ship/A';
      data={key,model:'SHIP',name:key.slice(-1),now,link:'subscribed',
        info:{vesselEnName:ships[key].english,vbtAstpst:ships[key].start,vbtAedpst:second?280:149,
          scdEvoyage:'Y0543W',shipLengthUsed:96,shipWidthUsed:16,vbtAbthdirect:second?'R':'L',
          vbtAbthdt:now-3600000,vbtAdptdt:now+3600000,finished:second?15:0,cranes:['H101','H102'],
          pictureTotal:6,pictureCount:6,taskCount:30,loading:15,discharging:15,scheduleId:12},layoutVersion:'v1',
        shipBounds:{[key]:[.35,.46,.65,.54],[second?'ship/B':'ship/A']:second?[.01,.46,.31,.54]:[.69,.46,.99,.54]}};
    }
    if(p.has('shipBays')) data={key:p.get('shipBays'),schedule:12,layoutVersion:'v1',
      geometry:{centers:{1:0,2:3.16,3:6.32},bridge:21,spacing:2.5,centered:{1:true,3:true}},
      limits:[1,3,5,7,9,11,13].flatMap(b=>[0,1,2].map(r=>[b,r,2,4])),
      slots:[[1,0,82,20,'box',{gp:false,cold:true}],[2,1,82,40,'loaded',{gp:true,cold:false}],
             [3,2,2,20,'box',{gp:true,cold:false}],[3,2,4,20,'box',{gp:true,cold:false}],
             [1,1,2,20,'box',{gp:true,cold:false}],[3,2,82,20,'box',{gp:true,cold:false}],[5,0,82,20,'plan']],
      moves:[[2,1,82,'LOAD',true,155],[5,0,82,'LOAD',false,null]]};
    if(p.has('shipBays') && manifestMode==='changed') data.schedule=13;
    if(p.has('shipBays') && manifestMode==='empty') Object.assign(data,{slots:[],limits:[],moves:[]});
    if(p.has('hdt')) {
      const row={macNo:'H245',oisCntrNo:'TEST1111111',oisCompletionTimeStr:'2026-12-28 08:09:19',opModeStr:'装船'};
      data={rows:[row],total:1,at:now};
      if(p.get('hdt')==='rtg') data={rows:Array.from({length:9},(_,i)=>({...row,oisOpinstridId:'R'+(i+1),
        oisCntrNo:i?'TEST3333333':row.oisCntrNo,oisToloc:'1C2623',canReplay:i===0,
        seconds:176,truck:'H319',oisCompletionTimeStr:localTime(begin+600000+i*300000).replace('T',' ')})),total:9,at:now};
      if(p.get('hdt')==='rtgTrack') data=emptyReplay?{points:[],notice:'无可用采样'}:{
        source:'task',ticket:'rtg-test',points:[0,1,2,3,4,5].map(i=>({at:begin+595000+i*1000,x:i,y:3,site:'Yard_1C',
          lane:150+i,bay:26,trolley:4+i,hoist:9-i,locked:i>=3,mode:1}))};
      if(p.get('hdt')==='qc') data={rows:[{...row,macNo:'H101',oisOpinstridId:'K1',vslCnname:'测试船',
        oisCompletionTimeStr:localTime(begin+600000).replace('T',' ')}],total:1,at:now};
      if(p.get('hdt')==='qcMoves') data={rows:[{id:'K1',truck:'H339',slot:'091284',seconds:98,end:begin+600000}],at:now};
      if(p.get('hdt')==='box') data={rows:[
        {iycCntrno:'TEST1111111',iycYlocation:p.get('box'),iycLstupddt:'2022-01-01'},
        {iycCntrno:'TEST2222222',iycYlocation:p.get('box'),iycCtypecdN:'<em>箱</em>',iycLstupddt:'2026-12-28'}
      ],total:2,at:now};
      if(p.get('box')==='350641') {
        await pause();
        data.rows[1].iycCntrno='LATE1234567';
      }
      if(p.get('box')==='350632') throw Error('测试查询失败');
      if(p.get('box')==='350642') data.rows=[];
      if(p.get('box')==='350653') data.stockNumber='TEST1111111';
      if(p.get('box')==='TEST1111111') data.rows=[{iycYlocation:'351561',iycCntrno:'TEST1111111'}];
      if(p.get('box')==='TEST3333333') data.rows=[{iycYlocation:'350611',iycCntrno:'TEST3333333'}];
      if(p.get('hdt')==='tracks') data={first:now,last:now,frames:[[now,{'rtg/H245':['RTG',0,0,0]}]],metrics:{}};
      if(p.get('hdt')==='analysis') {
        const crane={model:'RTG',seconds:1500,idle:750,plc:1200,move:50,stops:3,boxes:2,lifts:2,unknown:0,
          incoming:[2,3],outgoing:[0,0],flips:[0,0],teu:3,hourly:[2,...Array(11).fill(0)],bins:[300,450,...Array(46).fill(null)]};
        const queue={count:1,seconds:45,stops:1,bins:{0:[1,45,1]}};
        data={first:begin,last:now,cranes:[{...crane,name:'H245',group:'传升'},{...crane,name:'H101',model:'QC'}],
          queues:['全场统计','进口箱区','出口箱区','中转箱区','7排','17堆'].map(name=>({...queue,name})),observed:[0],
          roads:[{name:'经四路',bins:{0:[3,100,20],1:[1,70,30]}}],
          jobs:[{kind:'卸船',leg:'场区',distance:450,seconds:320,aiv:true,size:'40',end:15}]};
      }
      if(p.get('hdt')==='truck') data={first:begin,samples:p.get('vehicle')===truck &&
        p.get('shift')===(start.getUTCHours()===8?'day':'night')?samples:[]};
      if(p.get('hdt')==='truckEta') data={now,arrival:now+93000,seconds:93,source:'IECS',
        job:{id:'B',type:'DSCH',start:begin+30000,target:'340652',equipment:'H103',leg:'1',stage:'已发车'},
        length:120,remaining:26,queue:0,path:[[210,0],[210,0],[236,0]],sections:[{road:'四泊位路',meters:26,seconds:93}]};
      if(p.get('hdt')==='truckTrack') data=p.get('task')==='A'?
        {source:'plan',partialPlan:true,points:samples.slice(0,2),ticket:'preview'}:{source:'none',points:[]};
      if(p.get('hdt')==='truckReplay') data={source:'session',ticket:'local',
        points:samples.filter(s=>s.task===p.get('task')||p.get('task')==='*')};
      if(p.get('hdt')==='truckJobs') {
        if(historyOffline) throw Error('offline');
        const match=p.get('machine')==='H331' && p.get('shift')===(start.getUTCHours()===8?'day':'night');
        data={rows:match?[
          {id:'A',type:'LOAD',leg:'1',pair:'R',start:begin,end:begin+20000,legEnd:begin+10000},
          {id:'C',type:'LOAD',leg:'2',pair:'R',start:begin+10000,end:begin+20000,box:'TEST1234567',target:'7226V3'}
        ]:[]};
      }
    }
    if(url.includes('basemap')) data={bounds_m:[-1,-1,1,1],layers:[]};
    return {ok:true,json:async()=>data};
  };
  try {
    const card=installPortMonitor($('#auth'));
    installHdt(card,$('#auth'));
    await pause();
    result.count=document.querySelectorAll('.hd-tools button[data-tool]:not([data-tool=more])').length;
    result.mapDocked=!!$('.hd-tools [data-tool=search]+#web-device-map-toggle') &&
      document.querySelectorAll('#web-device-map-toggle').length===1;
    const video=$('#remote-video'), locate=$('[data-tool=locate]');
    result.defaults=!$('.hd-pop').hidden && $('[data-dock]').checked && !$('.hd-dock').hidden &&
      video.muted && !$('[data-audio]').checked && !$('.hd-pop select').disabled && $('.hd-pop select').value==='9' &&
      document.querySelectorAll('[data-model]:not(:checked)').length===8 &&
      document.querySelectorAll('[data-label-toggle][aria-checked=false]').length===8 && locate.ariaPressed==='false';
    const fence=$('[data-fences]'), fenceNote=$('[data-fence-state]');
    result.fences=fence.checked && !fence.disabled && fenceNote.textContent==='7 有效';
    fence.click();
    await pause();
    result.fences &&= !fences.enabled && !fence.checked && !fence.disabled;
    fence.click();
    await pause();
    card.hdt.overview({...card.snapshot,fences:{...fences,state:'stale',active:0}});
    result.fences &&= fences.enabled && fenceNote.textContent==='数据过期';
    card.hdt.overview(card.snapshot);
    Object.defineProperties(video,{videoWidth:{value:1920},videoHeight:{value:1080}});
    video.setPointerCapture=()=>{};
    function sceneClick() {
      for(const type of ['pointerdown','pointerup']) video.dispatchEvent(new PointerEvent(type,{
        bubbles:true,pointerId:1,button:0,clientX:innerWidth/2,clientY:innerHeight/2
      }));
    }
    sceneClick();
    await pause();
    result.picking=picks[0]===false && !$('.hd-box') && !marks.length;
    locate.click();
    sceneClick();
    await pause();
    result.picking &&= picks[1]===true && marks.at(-1)==='350652' && !views.length && !ground.length &&
      getComputedStyle(locate).borderLeftColor==='rgb(73, 207, 189)' &&
      !!$('.hd-box') && locate.ariaPressed==='true' && $('.hd-pop').hidden;
    sceneClick();
    locate.click();
    await pause();
    result.picking &&= !$('.hd-box') && marks.at(-1)==='clear' && locate.ariaPressed==='false';
    hit={rows:[]};
    locate.click();
    sceneClick();
    await pause();
    window.dispatchEvent(new KeyboardEvent('keydown',{key:'Escape'}));
    result.picking &&= ground.length===1 && ground[0].view_mode==='locate' && locate.ariaPressed==='false';
    hit={yardSlot:{block:'35',bay:6,row:5,level:2},rows:[]};
    $('[data-label-toggle=AIV]').click();
    await pause();
    const vehicleTab=k=>$('[data-vehicle-tab="'+k+'"]').click();
    const vehicleGroup=k=>$('[data-vehicle-group="'+k+'"]').click();
    const shownTrucks=()=>[...document.querySelectorAll('.hv-tile')].map(el=>el.dataset.focus).join();
    $('[data-label-toggle=ITK]').click();
    await pause();
    result.labels=labelKinds.includes('AIV') && labelKinds.includes('ITK') && $('.hd-sheet').hidden;
    const tabsText=()=>[...document.querySelectorAll('.hv-tabs button')].map(b=>b.textContent).join();
    $('[data-filter=SHIP]').click();
    result.shipList=tabsText()==='船名,干支线,靠离泊' && document.querySelectorAll('.hv-ship').length===2 &&
      $('[data-filter=SHIP]').textContent.includes('50%') && $('[data-focus="ship/A"].hv-ship').textContent.includes('2026-12-29 08:42');
    vehicleTab('line');
    vehicleGroup('支线');
    result.shipList &&= shownTrucks()==='ship/B';
    vehicleTab('state');
    vehicleGroup('靠泊');
    const before=cameras.length;
    result.shipList &&= shownTrucks()==='ship/A' && $('.hv-ship').textContent.includes('外档');
    $('.hv-ship').click();
    await pause();
    result.shipCard=cameras.length===before+1 && cameras.at(-1).join()==='ship/A,top' &&
      $('.hd-sheet').hidden && $('.hd-fleet [aria-pressed=true]')?.dataset.ship==='ship/A' && !$('.hd-ship-mark').hidden &&
      $('.hd-berth').textContent.includes('外档');
    $('[data-tab=home]').click();
    await pause();
    $('[data-filter=OTK]').click();
    result.externalList=tabsText()==='设备编号,任务执行,行驶状态,位置,配载状态' && document.querySelectorAll('.hv-tile').length===2;
    vehicleTab('task');vehicleGroup('无');
    result.externalList &&= shownTrucks()===otk;
    vehicleTab('speed');vehicleGroup('35 < S ≤ 40');
    result.externalList &&= shownTrucks()===otk && $('.hv-tile').textContent.includes('37.0 km/h');
    vehicleTab('area');vehicleGroup('堆区作业道');
    result.externalList &&= shownTrucks()===otk;
    vehicleTab('load');vehicleGroup('双小箱');
    result.externalList &&= !shownTrucks();
    vehicleGroup('无');
    $('.hv-tile').click();
    await pause();
    result.externalCard=truckView==='oblique' && cameras.at(-1)[0]===otk && !$('.ht-target').hidden &&
      $('.ht-info strong').textContent==='沪GJ2780' && $('.ht-state').textContent==='故障中' &&
      $('.ht-location').textContent.includes('2F堆区通道') && document.querySelectorAll('.ht-load i').length===2 &&
      $('.ht-speed b').textContent==='37' && !!$('.ht-mini') && !!$('.ht-axis');
    card.hdt.manualView();
    result.externalCard &&= $('.ht-target').hidden;
    // A direct mesh hit is a real focus request even without the label.
    const modeButton=$('[data-tool=view]');
    hit={monitorKey:otk,labelHit:false,rows:[]};
    const beforeTruckPick=cameras.length;
    sceneClick();
    await pause();
    result.meshPick=cameras.length===beforeTruckPick+1 && cameras.at(-1)[0]===otk &&
      truckView==='oblique' && modeButton.dataset.current==='3d' && !$('.ht-target').hidden;
    modeButton.click();
    await pause();
    result.meshPick &&= truckView==='top' && modeButton.dataset.current==='2d';
    sceneClick();
    await pause();
    result.meshPick &&= truckView==='top' && !$('.ht-target').hidden;
    hit={yardSlot:{block:'35',bay:6,row:5,level:2},rows:[]};
    $('[data-truck-close]').click();
    await pause();
    $('[data-filter=ITK]').click();
    result.directory=$('.hd-vehicles h2').textContent==='内集卡' && document.querySelectorAll('[data-vehicle-tab]').length===7 &&
      shownTrucks()==='vehicle/H331,vehicle/H332,vehicle/H400' && $('.hv-groups').hidden && !$('[data-vehicle-group]') &&
      $('[data-filter=ITK]').getAttribute('aria-expanded')==='true';
    vehicleTab('online');
    vehicleGroup('离线');
    result.offline=shownTrucks()==='vehicle/H400' && $('.hv-tile').disabled;
    vehicleTab('task');
    vehicleGroup('卸船');
    result.jobGroup=shownTrucks()===truck;
    vehicleTab('speed');
    vehicleGroup('40 < S ≤ 60');
    result.speedGroup=shownTrucks()==='vehicle/H332';
    vehicleGroup('10 < S ≤ 35');
    result.speedGroup &&= shownTrucks()===truck;
    vehicleTab('area');
    vehicleGroup('纬路');
    result.area=shownTrucks()===truck && $('.hv-place').textContent.includes('纬三路');
    vehicleTab('load');
    vehicleGroup('双小箱');
    result.deck=shownTrucks()===truck && !!$('.hv-deck[data-load=twin]');
    vehicleTab('fault');
    vehicleGroup('惯导错误');
    result.zeroFault=!shownTrucks() && !!$('.hv-grid .hd-empty');
    vehicleGroup('定位错误');
    result.fault=shownTrucks()==='vehicle/H332';
    card.hdt.overview({...card.snapshot,fleet:{...fleet,vehicles:fleet.vehicles.slice(0,2)}});
    result.refreshed=!shownTrucks() && $('[data-vehicle-group="定位错误"]').getAttribute('aria-pressed')==='true';
    card.hdt.overview(card.snapshot);
    $('[data-filter=AIV]').click();
    vehicleTab('mode');
    result.aiv=shownTrucks()==='vehicle/H801' && $('.hv-name em').textContent==='auto' && $('.hv-battery').textContent.trim()==='62%' && !$('[data-vehicle-tab=fault]');
    window.dispatchEvent(new KeyboardEvent('keydown',{key:'Escape'}));
    result.escape=$('.hd-sheet').hidden && !$('.hd-vehicles');
    $('[data-filter=QC]').click();
    result.qcDirectory=document.querySelectorAll('.hv-qc').length===12 &&
      document.querySelectorAll('.hv-tabs button').length===4 && $('.hv-qc').textContent.includes('107.8 m');
    vehicleTab('online');
    result.qcOnline=document.querySelectorAll('.hv-qc').length===8;
    vehicleTab('equipment');
    result.qcKind=document.querySelectorAll('.hv-qc').length===5 && $('.hv-qc').textContent.includes('H108');
    vehicleTab('task');
    result.qcJobs=document.querySelectorAll('.hv-qc').length===3;
    $('.hv-qc[data-focus="qc/H101"]').click();
    await pause();
    result.qcFocus=qcView==='top' && !$('.hq-outline').hidden && $('.hq-info').textContent.includes('12.67') &&
      $('.hq-summary').textContent.includes('2.55 km') && $('.hq-items').textContent.includes('TEST1111111');
    $('[data-qc-opt=slots]').click();
    $('[data-qc-opt=duration]').click();
    result.qcOptions=$('.hq-task').textContent.includes('09 贝 12 排 84 层') &&
      $('.hq-task').textContent.includes('00:01:38') && $('.hq-task').textContent.includes('H339');
    $('.hq-task[data-box]').click();
    await pause();
    const selectedCount=marks.length;
    for(const gesture of [{orbit_x:12},{pan_y:7},{zoom:1}]) card.hdt.manualView(gesture);
    window.dispatchEvent(new Event('resize'));
    await new Promise(resolve=>setTimeout(resolve,230));
    result.qcTaskOrbit=marks.at(-1)==='351561' && marks.length===selectedCount && !card.hdt.planView &&
      !$('.hd-sheet').hidden && $('.hd-box-id h3').textContent==='TEST1111111';
    $('.hd-sheet header button').click();
    await pause();
    result.qcTaskOrbit &&= marks.at(-1)==='clear';
    $('[data-qc-kind="卸船"]').click();
    result.qcFilter=!$('.hq-task');
    $('[data-qc-state=pending]').click();
    result.qcPending=$('.hq-task').textContent.includes('B');
    $('[data-qc-state=near]').click();
    result.qcNear=$('.hq-task').textContent.includes('H331');
    $('[data-qc-shift="-1"]').click();
    await pause();
    result.qcShift=$('[data-qc-state=pending]').disabled && !$('[data-qc-shift="1"]').disabled;
    $('[data-qc-fold]').click();
    result.qcFold=$('.hq-info section').hidden;
    $('[data-qc-close]').click();
    await pause();
    result.qcClose=$('.hq-layer').hidden && !!$('[data-filter=QC]');
    $('[data-filter=RTG]').click();
    result.rtgDirectory=document.querySelectorAll('.hv-rtg').length===2 &&
      document.querySelectorAll('.hv-tabs button').length===6 && $('.hv-rtg').textContent.includes('0.0 m');
    vehicleTab('online');
    result.rtgOnline=document.querySelectorAll('.hv-rtg').length===1 && $('.hv-rtg').textContent.includes('147.8 m') &&
      !$('.hv-rtg[data-fault]') && getComputedStyle($('.hv-name i')).backgroundColor==='rgb(73, 217, 130)';
    vehicleTab('fault');
    result.rtgFault=$('.hv-rtg').disabled;
    vehicleTab('task');
    result.rtgTypes=document.querySelectorAll('[data-vehicle-group]').length===6 && $('.hv-rtg').textContent.includes('H245');
    vehicleTab('block');
    $('[data-vehicle-group="10"]').click();
    result.rtgZero=!$('.hv-rtg');
    $('[data-vehicle-group="1C"]').click();
    $('.hv-rtg').click();
    await pause();
    result.rtgTop=rtgView==='top' && !$('.hq-outline').hidden && $('.hq-info').textContent.includes('11.93') &&
      !!$('.hr-section') && $('.hq-summary').textContent.includes('4.60 km');
    const priorRtgViews=views.length;
    sceneClick();
    await pause();
    result.rtgPick=picks.at(-1)===false && !$('.hd-box') && views.length===priorRtgViews;
    locate.click();
    sceneClick();
    await pause();
    result.rtgPick &&= picks.at(-1)===true && views.length===priorRtgViews+1 &&
      marks.at(-1)==='350652' && card.hdt.rtgPickKey==='rtg/H245' && locate.ariaPressed==='true';
    window.dispatchEvent(new KeyboardEvent('keydown',{key:'ArrowUp'}));
    await pause();
    result.rtgPick &&= marks.at(-1)==='350653' && views.length===priorRtgViews+2;
    hit={yardSlot:{block:'35',bay:6,row:4,level:1},rows:[]};
    sceneClick();
    await pause();
    result.rtgPick &&= marks.at(-1)==='350641' && views.length===priorRtgViews+3 &&
      $('.hd-box').getBoundingClientRect().left>innerWidth/2;
    hit={yardSlot:{block:'35',bay:6,row:5,level:2},rows:[]};
    locate.click();
    await pause();
    result.rtgPick &&= !$('.hd-box') && marks.at(-1)==='clear';
    $('[data-qc-opt=slots]').click();
    $('[data-qc-opt=duration]').click();
    result.rtgJob=$('.hr-card').textContent.includes('00:02:56') && $('.hr-card').textContent.includes('26 贝');
    result.playable=document.querySelectorAll('.hr-card').length===9 && document.querySelectorAll('[data-rtg-job]').length===1 &&
      !$('.hr-card[data-qc-index="1"]').textContent.includes('回放');
    const selectedTask=()=>$('.hr-card[aria-current=true]').dataset.qcIndex;
    $('[data-task-next]').click();
    result.slide=selectedTask()==='1';
    const strip=$('.hr-slider .hq-items');
    strip.setPointerCapture=()=>{};
    for(const [type,x] of [['pointerdown',600],['pointermove',400],['pointerup',400]])
      strip.dispatchEvent(new PointerEvent(type,{pointerId:48,isPrimary:true,button:0,bubbles:true,clientX:x}));
    result.slide &&= +selectedTask()>=2 && !$('.hr-detail');
    $('[data-task-prev]').click();
    strip.dispatchEvent(new KeyboardEvent('keydown',{key:'ArrowLeft',bubbles:true}));
    result.slide &&= selectedTask()==='0' && $('[data-task-prev]').disabled;
    strip.dispatchEvent(new WheelEvent('wheel',{deltaX:100,bubbles:true,cancelable:true}));
    result.slide &&= selectedTask()==='1' && !$('.hr-detail');
    $('.hr-card[data-qc-index="1"] [data-box]').click();
    await pause();
    result.taskBox=marks.at(-1)==='350611' && views.at(-1)[0]===0 &&
      $('.hd-box').getBoundingClientRect().left>innerWidth/2 && !$('.hr-detail');
    $('.hd-sheet header button').click();
    await pause();
    $('.hr-section [data-box]').dispatchEvent(new MouseEvent('click',{bubbles:true}));
    await pause();
    result.rtgSection=marks.at(-1)==='1C2611' && !$('.hd-sheet').hidden && views.at(-1)[2]<.7;
    $('.hd-sheet header button').click();
    await pause();
    marks.length=views.length=closeUps.length=0;
    $('[data-rtg-job]').click();
    await pause();
    result.rtgReplay=replayCommands.at(-1)?.ticket==='rtg-test' && replayCommands.at(-1)?.replay==='start' &&
      $('.hr-metrics').textContent.includes('15.0 m') && $('.hr-events').textContent.includes('闭锁');
    result.agentReplay=await card.hdt.agentAction({kind:'box',slot:'350652',box:'TEST1111111'})
      .then(()=>false,e=>e.message.includes('回放') && !$('.hr-player').hidden);
    $('.hr-player [data-play]').click();
    $('.hr-player [data-rate="1"]').click();
    const rtgSeek=$('.hr-player input');
    rtgSeek.value=begin+597000;
    rtgSeek.dispatchEvent(new Event('input'));
    await pause();await pause();
    result.rtgSeek=replayCommands.at(-1)?.rate==='0' && +replayCommands.at(-1)?.at===begin+597000;
    $('.hr-player [data-play]').click();
    await pause();
    result.rtgRate=replayCommands.at(-1)?.rate==='2';
    $('[data-rtg-back]').click();
    await pause();
    result.rtgStop=replayCommands.at(-1)?.replay==='stop' && !!$('.hr-card') && $('.hr-player').hidden;
    emptyReplay=true;
    $('[data-rtg-job]').click();
    await pause();
    result.rtgEmpty=$('.hr-player').hidden && $('.hr-notice').textContent.includes('无可用采样');
    $('[data-rtg-back]').click();
    result.rtgEmpty &&= !$('[data-rtg-job]');
    $('[data-qc-close]').click();
    await pause();
    replayCommands.length=0;
    $('[data-tab=yard]').click();
    $('[data-lights="2"]').click();
    await pause();
    result.lit=yardViews[0].yardFocus==='all' && lighting.at(-1)==='35' && $('.hd-sheet').hidden &&
      document.querySelectorAll('.hy-zone').length===8 && $('[data-zone="2"]').textContent.includes('25%');
    $('[data-lights="0"]').click();
    await pause();
    result.multi=lighting.at(-1)==='34,35';
    $('[data-lights="0"]').click();
    await pause();
    $('[data-zone="-1"]').click();
    $('[data-group="4"]').click();
    result.filtered=!!$('[data-yard-key="34"]') && !$('[data-yard-key="35"]');
    $('[data-zone="2"]').click();
    result.category=!!$('[data-yard-key="35"]') && !$('[data-yard-key="34"]');
    $('[data-yard-key="35"]').click();
    await pause();
    result.framed=yardViews.at(-1).yardFocus==='35' && Number(yardViews.at(-1).yardView.split(',')[3])<.6 &&
      document.querySelectorAll('.hy-cells button').length===1 && $('.hd-sheet').hidden;
    const viewCount=yardViews.length;
    for(const lane of ['1','5','6','0']) {
      const button=$('[data-yard-lane="'+lane+'"]');
      button.click();
      await pause();
      const sent=lanePicks.at(-1);
      if(sent.yardFocus!=='35'||sent.yardLane!==lane||sent.yardLights!=='35'||
          button.getAttribute('aria-pressed')!=='true'||yardViews.length!==viewCount ||
          ($('.hy-cells button').style.opacity==='0.3')!==!['0','5'].includes(lane))
        throw Error('lane mismatch '+lane);
    }
    $('[data-yard-lane="2"]').click();
    $('[data-yard-lane="6"]').click();
    await pause();
    result.lane=lanePicks.at(-1).yardLane==='6';
    $('.hy-bay[data-bay-id="6"]').click();
    await pause();
    result.whole=bayPicks.at(-1)==='3506' && $('.hd-sheet').hidden &&
      $('[data-yard-bay="6"]').getAttribute('aria-pressed')==='true' && marks.length===0;
    $('[data-box="350652"]:enabled').click();
    await pause();
    const number=()=>$('.hd-box-id h3').textContent;
    result.box=number()==='TEST2222222' && !$('.hd-content em') && !$('.hd-labels') &&
      $('.hy-bays [aria-pressed=true][data-box]')?.dataset.box==='350652' &&
      $('.hd-dock').offsetHeight>0 && views.length===0 && marks.at(-1)==='350652';
    const beforeLaneViews=views.length;
    card.hdt.manualView({zoom:1});
    await pause();
    result.laneAnchor=marks.at(-1)==='350652';
    $('[data-yard-lane="0"]').click();
    card.hdt.manualView({zoom:1});
    await pause();
    result.laneAnchor &&= marks.at(-1)==='350652' && !$('.hd-sheet').hidden;
    $('[data-yard-lane="2"]').click();
    await pause();
    result.laneAnchor &&= marks.at(-1)==='350652' && views.length===beforeLaneViews &&
      lanePicks.at(-1).yardLane==='2' && $('.hy-bays [aria-pressed=true][data-box]')?.dataset.box==='350652';
    $('.hd-box [data-refocus]').click();
    await pause();
    result.closeUp=closeUps[0]===(card.hdt.planView?'1':'obliqueBox') && bayPicks.length===1 &&
      $('[data-refocus]').textContent==='聚焦本贝' && views[0][3]<.6;
    const marked=()=>$('.hd-bay [aria-pressed=true]')?.dataset.box;
    result.bay=marked()==='350652' && $('.hd-bay-info small').textContent.includes('同步库存') &&
      document.querySelectorAll('.hd-bay button').length===36 &&
      document.querySelectorAll('.hd-bay button:enabled').length===8 &&
      views[0][0]===0 && views[0][2]<.7 && views[0][2]>.4;
    const candidates=$('.hd-candidates select');
    candidates.value='1';
    candidates.dispatchEvent(new Event('change'));
    $('.hd-box [data-refresh]').click();
    await pause();
    result.refresh=number()==='TEST1111111';
    $('.hd-box [data-height="1"]').click();
    await pause();
    result.adjacent=marks.at(-1)==='350653' && marked()==='350653' && $('.hd-address').textContent.includes('3层') &&
      number()==='TEST1111111';
    $('.hd-bay [data-box="350642"]').click();
    await pause();
    result.grid=marked()==='350642' && marks.at(-1)==='350642' && $('.hd-box-hero').textContent.includes('暂无');
    window.dispatchEvent(new KeyboardEvent('keydown',{key:'ArrowLeft'}));
    await pause();
    result.gap=marked()==='350621' && !$('.hd-bay [aria-pressed=true]').disabled &&
      $('.hd-box [data-height="1"]').disabled;
    await card.hdt.inspect('350632');
    await pause();
    result.gap &&= $('.hd-bay [aria-pressed=true]').disabled && $('.hd-box-hero').textContent.includes('测试查询失败');
    $('.hd-bay [data-box="350641"]').click();
    $('.hd-box [data-step="1"]').click();
    await pause();
    await pause();
    result.latest=marked()==='350651' && marks.at(-1)==='350651' && number()==='TEST2222222';
    await card.hdt.inspect('TEST3333333',.9);
    await pause();
    result.viaNumber=marked()==='350611' && views.at(-1)[0]===0 && views.at(-1)[2]<.7 &&
      $('.hd-box [data-step="-1"]').disabled && $('.hd-box [data-height="-1"]').disabled;
    $('.hd-bay [data-box="350642"]').click();
    await pause();
    const panel=$('.hd-box').getBoundingClientRect();
    result.right=panel.left>innerWidth/2 && panel.top<100 && marked()==='350642';
    card.hdt.overview({...card.snapshot,baySection:{block:'35',bay:'06',measured:true,lanes:{'1':[1,7]}}});
    result.live=marked()==='350642' && $('.hd-bay [aria-pressed=true]').disabled &&
      document.querySelectorAll('.hd-bay button').length===42;
    $('.hd-box-fold').click();
    result.collapsed=$('.hd-box').classList.contains('hd-fold');
    $('.hd-sheet header button').click();
    await pause();
    result.cleared=marks.at(-1)==='clear' && !$('.hy-bays [aria-pressed=true]');
    const beforePick=views.length;
    sceneClick();
    await pause();
    result.sceneBox=picks.at(-1)===false && !$('.hd-box') && marks.at(-1)==='clear';
    locate.click();
    sceneClick();
    await pause();
    result.sceneBox &&= marked()==='350652' && number()==='TEST2222222' && views.length===beforePick;
    for(const [key,slot] of [['ArrowUp','350653'],['ArrowDown','350652'],['ArrowLeft','350642'],['ArrowRight','350652']]) {
      const count=views.length;
      window.dispatchEvent(new KeyboardEvent('keydown',{key}));
      await pause();
      result.sceneBox &&= marked()===slot && marks.at(-1)===slot && views.length===count;
      if(key==='ArrowUp') result.sceneBox &&= number()==='TEST1111111' && $('.hd-box [data-height="1"]').disabled;
    }
    $('.hd-box [data-step="-1"]').click();
    await pause();
    result.sceneBox &&= marked()==='350642' && views.length===beforePick;
    $('.hd-sheet header button').click();
    await pause();
    $('[data-yard-back]').click();
    result.returned=!!$('.hd-areas') && !!$('[data-yard-key="35"]');
    $('[data-tab=ships]').click();
    await pause();
    result.unlit=lighting.at(-1)==='none';
    const chosen=()=>$('.hd-fleet [aria-pressed=true]')?.dataset.ship;
    const mark=$('.hd-ship-mark');
    result.ships=chosen()==='ship/B' && cameras.at(-1).join()==='ship/B,top' &&
      !mark.hidden && mark.textContent.includes('BETA') && $('.hd-work strong').textContent==='0' &&
      $('.hd-voyage').textContent.includes('01:00:00') && $('.hd-hull').dataset.bow==='left' &&
      Math.abs(mark.getBoundingClientRect().width-.3*Math.min(innerWidth,innerHeight*16/9))<1 &&
      getComputedStyle($('.live-device')).display==='none';
    for(const type of ['pointerdown','pointerup']) video.dispatchEvent(new PointerEvent(type,{
      bubbles:true,pointerId:1,button:0,clientX:innerWidth/2+.3*Math.min(innerWidth,innerHeight*16/9),clientY:innerHeight/2
    }));
    result.hullHit=chosen()==='ship/A' && !card.hdt.locate({x:.7,y:.2});
    await pause();
    result.switched=chosen()==='ship/A' && cameras.at(-1).join()==='ship/A,top' &&
      $('.hd-work strong').textContent==='15' && $('.hd-hull').dataset.bow==='right';
    const beforeBays=cameras.length;
    // Drive the inspection camera deterministically under Chrome virtual time.
    const originalFrame=window.requestAnimationFrame,originalCancel=window.cancelAnimationFrame;
    window.requestAnimationFrame=f=>setTimeout(()=>f(performance.now()),16);
    window.cancelAnimationFrame=clearTimeout;
    $('.hd-hull').click();
    await pause();
    result.bayPlan=!!$('.hd-manifest') && $('.hs-vessel').textContent.includes('ALPHA') &&
      $('.hs-rate b').textContent==='50%' && $('.hs-counts.hs-sizes').textContent.includes('TEU7') &&
      !!$('.hs-cross[data-cell="010182"]') && !!$('.hs-cross[data-cell="030182"]') &&
      !!$('.hs-cross[data-cell="020082"]') && document.querySelectorAll('.hs-plan').length===1 &&
      $('.hs-grid [data-cell="010082"]').textContent==='□';
    const model=$('.hs-water canvas');
    for(let j=0;j<10&&!model.dataset.renderer;j++) await pause();
    result.webgl=model.dataset.renderer==='webgl2' && model.dataset.instances==='6';
    const gl=model.getContext('webgl2'), program=gl.getParameter(gl.CURRENT_PROGRAM);
    const eye=()=>gl.getUniform(program,gl.getUniformLocation(program,'eye'));
    const rect=model.getBoundingClientRect();
    model.setPointerCapture=()=>{};
    function clickShipBox() {
      for(const type of ['pointerdown','pointerup']) model.dispatchEvent(new PointerEvent(type,{
        button:0,buttons:type==='pointerdown'?1:0,bubbles:true,pointerId:42,
        clientX:rect.left+rect.width/2,clientY:rect.top+rect.height/2
      }));
    }
    clickShipBox();
    const control=locate.getBoundingClientRect();
    result.modelPick=!$('.hs-grid [aria-pressed=true]') && locate.ariaPressed==='false' &&
      document.elementFromPoint(control.left+10,control.top+10)===locate;
    locate.click();
    clickShipBox();
    result.modelPick &&= $('.hs-grid [aria-pressed=true]')?.dataset.cell==='010082' && gl.getError()===gl.NO_ERROR;
    $('[data-trait=cold]').click();
    result.legend=$('.hs-sizes').textContent.includes('40GP1') && $('[data-trait=cold] b').textContent==='1' &&
      $('[data-trait=empty] b').textContent==='—' && $('.hs-match')?.dataset.cell==='010082';
    $('[data-trait=cold]').click();
    $('[data-pose=fly]').click();
    await pause();
    const startEye=eye();
    const key=(type,code)=>model.dispatchEvent(new KeyboardEvent(type,{code,bubbles:true,cancelable:true}));
    result.roam=$('[data-pose=fly]').getAttribute('aria-pressed')==='true' && !key('keydown','KeyW');
    await pause();
    key('keyup','KeyW');
    result.flyMoved=eye()[0]>startEye[0] && eye()[2]<startEye[2];
    key('keydown','Home');
    result.roam=result.roam && $('[data-pose=top]').getAttribute('aria-pressed')==='true';
    $('[data-pose=side]').click();
    $('[data-layer=task]').click();
    result.shipSide=$('[data-pose=side]').getAttribute('aria-pressed')==='true' &&
      document.querySelectorAll('.hs-job').length===2 && cameras.length===beforeBays;
    $('[data-layer=duration]').click();
    $('[data-cell="020182"]').click();
    result.bayTask=$('.hs-selected').dataset.holdBay==='2' && $('.hs-board output').textContent.includes('00:02:35') &&
      $('.hs-timed').textContent==='2′';
    const region=$('select[data-zone]');
    const slotId=()=>gl.getUniform(program,gl.getUniformLocation(program,'slot'));
    const drawInstances=gl.drawArraysInstanced.bind(gl);
    let ghostPasses=0,depthPasses=0;
    gl.drawArraysInstanced=(kind,start,count,total)=>{
      if(kind===gl.TRIANGLES && count===36 && gl.getUniform(program,gl.getUniformLocation(program,'ghost'))) {
        if(!gl.getParameter(gl.COLOR_WRITEMASK).some(Boolean)) depthPasses++;
        if(gl.isEnabled(gl.BLEND) && gl.getParameter(gl.DEPTH_FUNC)===gl.EQUAL) ghostPasses++;
      }
      drawInstances(kind,start,count,total);
    };
    const holdCell=$('[data-cell="030202"]'),deckCell=$('[data-cell="030282"]');
    const fullView=()=>region.value==='all' && model.dataset.renderZone==='all' &&
      model.dataset.instances==='6' && $('[data-cutaway]').ariaPressed==='false';
    holdCell.click();
    await pause();
    result.cutaway=region.value==='all' && model.dataset.renderZone==='hold' && model.dataset.instances==='3' &&
      $('[data-cutaway]').ariaPressed==='true' && holdCell.ariaPressed==='true' &&
      $('.hs-hold-count').textContent.includes('3 箱') && deckCell.isConnected && slotId()===1;
    key('keydown','KeyF');
    await pause();
    clickShipBox();
    result.cutaway &&= $('.hs-grid [aria-pressed=true]')?.dataset.cell==='030202';
    ghostPasses=depthPasses=0;
    deckCell.click();
    await pause();
    result.ghost=fullView() && slotId()>0 && ghostPasses>0 && depthPasses===ghostPasses && holdCell.isConnected &&
      gl.getParameter(gl.DEPTH_FUNC)===gl.LESS && gl.getParameter(gl.COLOR_WRITEMASK).every(Boolean) &&
      gl.getParameter(gl.DEPTH_WRITEMASK) && !gl.isEnabled(gl.BLEND) && !gl.isEnabled(gl.STENCIL_TEST);
    holdCell.click();
    await pause();
    result.cutaway &&= region.value==='all' && model.dataset.renderZone==='hold';
    ghostPasses=0;
    $('[data-shift-bay="1"]').click();
    await pause();
    result.ghost &&= fullView() && !slotId() && !ghostPasses && !$('.hs-grid [aria-pressed=true]');
    deckCell.click();
    await pause();
    $('[data-hold-bay="2"] header button').click();
    await pause();
    result.ghost &&= fullView() && !slotId();
    // Cross-bay reservations, plans and vacant cells must not isolate a bay.
    for(const el of [$('.hs-cross'),$('.hs-plan'),$('.hs-free')]) {
      el.click();
      await pause();
      result.ghost &&= !slotId() && fullView();
    }
    holdCell.click();
    $('[data-bay-list]').value='1';
    $('[data-bay-list]').dispatchEvent(new Event('change'));
    await pause();
    result.ghost &&= !slotId() && fullView();
    $('[data-cutaway]').click();
    await pause();
    result.cutaway &&= region.value==='all' && model.dataset.renderZone==='hold' && !slotId();
    $('[data-cutaway]').click();
    result.cutaway &&= fullView() && gl.getError()===gl.NO_ERROR;
    gl.drawArraysInstanced=drawInstances;
    region.value='hold';
    region.dispatchEvent(new Event('change'));
    result.hold=model.dataset.instances==='3' && !!$('[data-cell="030202"]') && !$('[data-cell="010082"]') &&
      $('.hs-board output').textContent.includes('暂无可核实');

    $('[data-return]').click();
    window.requestAnimationFrame=originalFrame;
    window.cancelAnimationFrame=originalCancel;
    result.shipBack=!$('.hd-manifest') && chosen()==='ship/A' && !mark.hidden && locate.ariaPressed==='false';
    card.hdt.locate({x:.5,y:.5});
    await pause();
    result.openCurrent=!!$('.hd-manifest');
    window.dispatchEvent(new KeyboardEvent('keydown',{key:'Escape'}));
    manifestMode='changed';
    $('[data-ship="ship/A"]').click();
    await pause();
    result.shipChanged=!!$('.hs-strip [data-retry]') && !$('.hs-strip [data-cell]');
    manifestMode='empty';
    $('[data-retry]').click();
    await pause();
    result.emptyBays=$('.hs-strip').textContent.includes('暂无船图') && $('[data-bay-list]').disabled;
    manifestMode='';
    $('[data-return]').click();
    $('.hd-fleet [aria-label="上一艘船"]').click();
    await pause();
    result.arrow=chosen()==='ship/B' && $('.hd-fleet [aria-label="上一艘船"]').disabled;
    const beforeGestures=ground.length;
    video.dispatchEvent(new WheelEvent('wheel',{deltaY:-100,bubbles:true,cancelable:true,clientX:720,clientY:320}));
    for(const [type,x,y] of [['pointerdown',500,300],['pointermove',610,350],['pointerup',640,360]])
      video.dispatchEvent(new PointerEvent(type,{button:0,pointerId:91,clientX:x,clientY:y,bubbles:true}));
    await pause();
    card.hdt.overview(card.snapshot);
    result.manual=!mark.hidden && ground.length===beforeGestures && $('[data-tool=orbit]').disabled;
    const shipStrip=$('.hd-fleet>div');
    shipStrip.setPointerCapture=()=>{};
    for(const [type,x] of [['pointerdown',430],['pointermove',360],['pointerup',345]])
      shipStrip.dispatchEvent(new PointerEvent(type,{button:0,pointerId:24,isPrimary:true,clientX:x,clientY:90,bubbles:true}));
    result.swipe=chosen()==='ship/A' && !mark.hidden && mark.dataset.activeVessel==='ship/A' && mark.textContent.includes('ALPHA');
    await pause();
    result.swipe &&= cameras.at(-1)[0]==='ship/A' && !$('.hd-manifest');
    window.dispatchEvent(new CustomEvent('smartport-monitor-pick',{detail:null}));
    window.dispatchEvent(new CustomEvent('smartport-monitor-pick',{detail:'ship/A'}));
    await pause();
    result.scenePick=chosen()==='ship/A' && cameras.at(-1).join()==='ship/A,top' && !mark.hidden;
    $('[data-ship="ship/B"]').click();
    $('[data-ship="ship/A"]').click();
    await pause();
    result.lastShip=chosen()==='ship/A' && cameras.at(-1).join()==='ship/A,top';
    card.hdt.overview({...card.snapshot,devices:devices.filter(row=>row[0]!=='ship/A')});
    await pause();
    result.departed=chosen()==='ship/B';
    card.hdt.overview({...card.snapshot,devices:[]});
    result.emptyShip=mark.hidden && !chosen() && !$('.hd-ship-info');
    $('[data-tab=home]').click();
    window.dispatchEvent(new CustomEvent('smartport-monitor-pick',{detail:'rtg/H245'}));
    await pause();
    result.crane=$('.hd-dock').textContent.includes('TEST1111111');
    $('[data-mode-tab=queue]').click();
    result.pending=$('.hd-dock').textContent.includes('123');
    window.dispatchEvent(new CustomEvent('smartport-monitor-pick',{detail:null}));
    $('[data-filter=ITK]').click();
    $('.hv-tile[data-focus="vehicle/H331"]').click();
    await pause();
    result.fleetFollow=cameras.at(-1)[0]===truck && $('.hd-sheet').hidden;
    result.truck=$('.ht-info').textContent.includes('纬三路') &&
      $('.ht-time').textContent.includes('00:01:10') && getComputedStyle($('.live-device')).display==='none' &&
      document.querySelectorAll('.ht-task').length===3 && $('.ht-groups').textContent.includes('1 装卸圈');
    document.querySelectorAll('.ht-task')[1].click();
    await pause();
    result.truckHistory=$('.ht-record').textContent.includes('TEST1234567') && $('.ht-replay').hidden &&
      $('.ht-route').textContent.includes('无法回放');
    $('[data-truck-back]').click();
    $('.ht-task').click();
    await pause();
    const mainVisible=()=>!$('.ht-route-map') && document.elementFromPoint(innerWidth/2,innerHeight*.36)===$('#remote-video');
    const routeVisible=()=>mainVisible() && !!$('.ht-info canvas[aria-label="任务路线与回放位置"]') &&
      $('.ht-mini').getBoundingClientRect().left>innerWidth/2 && !$('.ht-mini').hidden;
    const routeImage=()=>$('.ht-mini').toDataURL();
    const initialRoute=routeImage();
    const fitted=$('.ht-mini').routeLayer.image;
    const [red,green,blue]=fitted.getContext('2d').getImageData(fitted.width/2,fitted.height/2,1,1).data;
    result.plan=$('.ht-replay').textContent.includes('规划演示') && !$('.ht-replay').hidden &&
      blue>green && green>red && $('[data-segment]').style.getPropertyValue('--segment')==='#428cff' &&
      $('.ht-work').textContent.includes('未覆盖目标贝位') && $('.ht-route').textContent.includes('路段末端') &&
      !document.querySelector('[data-trip-mode=stop]') && routeVisible();
    $('[data-truck-play]').click();
    await pause();
    result.replay3d=replayCommands[0]?.replay==='start' && routeVisible() &&
      $('[data-truck-camera]').textContent==='停止跟车';
    const beforeZoom=ground.length;
    function wheelTruck(deltaY) {
      video.dispatchEvent(new WheelEvent('wheel',{deltaY,clientX:innerWidth/2,clientY:innerHeight*.36,
        bubbles:true,cancelable:true}));
    }
    wheelTruck(-100);
    wheelTruck(-100);
    await pause();
    result.truckZoom=ground.length===beforeZoom && replayCommands.at(-1).replay==='zoom' &&
      +replayCommands.at(-1).zoom===2 && $('.ht-replay').textContent.includes('暂停回放') &&
      $('[data-truck-camera]').textContent==='停止跟车' && routeVisible();
    function gesture(type,dx,dy,button=0,pointerId=5,pointerType='mouse') {
      video.dispatchEvent(new PointerEvent(type,{pointerId,pointerType,button,bubbles:true,cancelable:true,
        clientX:innerWidth/2+dx,clientY:innerHeight/2+dy}));
    }
    // Starting in a black margin should not dismiss the replay. A subsequent
    // real drag or pinch must go to the ticketed camera, never live navigation.
    gesture('pointerdown',0,1-innerHeight/2);
    gesture('pointerup',0,0);
    gesture('pointerdown',0,0);
    gesture('pointermove',72,-36);
    card.hdt.overview(null);
    gesture('pointerup',144,-72);
    await pause();
    const orbitCmd=replayCommands.at(-1);
    const cameraScale=1000/video.getBoundingClientRect().width;
    result.truckDrag=orbitCmd.replay==='camera' && orbitCmd.ticket==='preview' &&
      +orbitCmd.orbit_x===144*cameraScale && +orbitCmd.orbit_y===-72*cameraScale &&
      !('at' in orbitCmd || 'follow' in orbitCmd || 'rate' in orbitCmd) &&
      $('.ht-replay').textContent.includes('暂停回放') && $('[data-truck-camera]').ariaPressed==='true' && routeVisible();
    $('[data-truck-play]').click();
    const seek=$('[data-truck-seek]'), rate=$('[data-truck-rate]');
    seek.value=String(begin+5000);
    seek.dispatchEvent(new Event('input',{bubbles:true}));
    rate.value='8';
    rate.dispatchEvent(new Event('input',{bubbles:true}));
    await pause();
    result.scrub=+replayCommands.at(-1).at===begin+5000 && replayCommands.at(-1).rate==='0' &&
      routeImage()!==initialRoute && routeVisible();
    $('[data-truck-camera]').click();
    await pause();
    result.stopFollow=replayCommands.at(-1).replay==='sync' && replayCommands.at(-1).follow==='0' && routeVisible();
    wheelTruck(100);
    await pause();
    result.truckZoom &&= replayCommands.at(-1).replay==='zoom' && +replayCommands.at(-1).zoom===1 &&
      !replayCommands.some(c=>c.replay==='stop') && ground.length===beforeZoom &&
      $('[data-truck-camera]').ariaPressed==='false' && +seek.value===begin+5000;
    gesture('pointerdown',0,0,1);
    gesture('pointerup',72,36,1);
    await pause();
    const panCmd=replayCommands.at(-1);
    result.truckDrag &&= panCmd.replay==='camera' && +panCmd.pan_x===72*cameraScale && +panCmd.pan_y===36*cameraScale;
    gesture('pointerdown',-60,0,0,6,'touch');
    gesture('pointerdown',60,0,0,7,'touch');
    gesture('pointermove',100,0,0,7,'touch');
    gesture('pointerup',100,0,0,7,'touch');
    gesture('pointerup',-60,0,0,6,'touch');
    await pause();
    const pinch=replayCommands.at(-1);
    result.truckDrag &&= pinch.replay==='camera' && +pinch.pan_x>0 && +pinch.zoom>1;
    video.dispatchEvent(new KeyboardEvent('keydown',{key:'Home',bubbles:true}));
    await pause();
    result.truckDrag &&= replayCommands.at(-1).reset==='1' && replayCommands.at(-1).replay==='camera';
    wheelTruck(-100);
    await pause();
    result.truckDrag &&= +replayCommands.at(-1).zoom===1 && !replayCommands.some(c=>c.replay==='stop') &&
      ground.length===beforeZoom && $('[data-truck-camera]').ariaPressed==='false' &&
      +seek.value===begin+5000 && routeVisible();
    const liveCameraCount=cameras.length;
    $('[data-tool=home]').click();
    await pause();
    result.truckDrag &&= replayCommands.at(-1).reset==='1' && cameras.length===liveCameraCount && routeVisible();
    unavailable=true;
    $('[data-truck-camera]').click();
    await pause();
    result.followFailed=routeVisible() && $('[data-truck-camera]').textContent==='重试跟车';
    unavailable=false;
    $('[data-truck-camera]').click();
    await pause();
    result.reconnect=routeVisible() && replayCommands.at(-1).replay==='start' && +replayCommands.at(-1).at===begin+5000;
    $('[data-truck-play]').click();
    await pause();
    result.rate=replayCommands.at(-1).rate==='8' && routeVisible();
    $('[data-truck-exit]').click();
    await pause();
    result.restore=replayCommands.at(-1).replay==='stop' && routeVisible() && routeImage()===initialRoute;
    $('[data-truck-back]').click();
    const nextFix=await (await fetch('/api/port-monitor?key='+truck)).json();
    nextFix.now+=1000;
    nextFix.position.x+=8;
    nextFix.position.heading=270;
    card.hdt.detail(nextFix);
    result.speed=$('.ht-speed b').textContent==='29';
    $('[data-truck-fold]').click();
    result.fold=$('.ht-info section').hidden;
    $('[data-truck-fold]').click();
    $('[data-category="卸船"]').click();
    result.filter=document.querySelectorAll('.ht-task').length===1 && $('.ht-task').textContent.includes('34堆 06贝 5排 2层');
    const mini=$('.ht-mini').getContext('2d'),rotateMini=mini.rotate;
    let arrowAngle;
    mini.rotate=function(angle){arrowAngle=angle;rotateMini.call(this,angle);};
    $('.ht-task').click();
    await pause();
    // West-facing vehicle, eastbound plan, and a slightly stale projected start.
    result.etaArrow=Math.abs(arrowAngle-Math.PI/2)<1e-6 && nextFix.position.heading===270 &&
      etaMapMarker(nextFix.position,[[210,0],[215,0],[215,8]]).heading===0 &&
      etaMapMarker(nextFix.position,[[218,0],[218,0]]).heading===270;
    mini.rotate=rotateMini;
    result.arrival=$('.he-panel').textContent.includes('预计到达') && $('.he-clock').textContent.includes(timeText(now+93000)) &&
      $('.he-road').textContent.includes('四泊位路') && $('.he-road').textContent.includes('26 m') &&
      mainVisible() && $('.ht-replay').hidden && etaActions.at(-1)?.eta==='show';
    $('[data-eta-route]').click();
    await pause();
    result.etaStop=etaActions.at(-1)?.eta==='stop';
    result.trip=$('.ht-summary').textContent.includes('00:50') && $('.ht-route').textContent.includes('经二路') &&
      routeVisible() && !$('.ht-replay').hidden;
    $('[data-trip-mode=stop]').click();
    result.stop=$('.ht-route').textContent.includes('停车 · 纬三路');
    $('[data-trip-mode=drive]').click();
    $('[data-segment="1"]').click();
    result.drive=$('.ht-route').textContent.includes('模式 2') && $('[data-segment="1"]').hasAttribute('data-at');
    $('[data-truck-play]').click();
    await pause();
    result.play=$('.ht-replay').textContent.includes('暂停回放') && replayCommands.at(-1).ticket==='local';
    $('[data-truck-back]').click();
    $('[data-truck-shift="-1"]').click();
    await pause();
    result.prior=!$('.ht-task') && $('.ht-cards').textContent.includes('暂无');
    historyOffline=true;
    $('[data-truck-shift="0"]').click();
    await pause();
    result.fallback=document.querySelectorAll('.ht-task').length===2 && $('.ht-work').textContent.includes('IECS 暂不可用');
    $('[data-truck-chart]').click();
    await pause();
    result.truckWhole=$('.ht-summary').textContent.includes('工班轨迹') && routeVisible();
    card.hdt.detail({...nextFix,info:{withContainer:0},tasks:{state:'idle'}});
    result.unladen=document.querySelectorAll('.ht-load i').length===2 && routeVisible();
    $('[data-truck-close]').click();
    result.leaveTruck=!$('.ht-info') && !!$('[data-filter=ITK]');
    $('[data-tab=reports]').click();
    await pause();
    result.report=$('.hd-content').textContent.includes('TEST1111111');
    $('[data-tab=analysis]').click();
    await pause();
    const ha=(key,value)=>document.querySelector('[data-ha="'+key+'"][data-value="'+value+'"]');
    result.metrics=!!ha('detail','H245') && $('[data-tab=analysis]').getAttribute('aria-current')==='true';
    const shift=ha('now','').textContent;
    $('.ha-toolbar input').click();
    ha('step',-1).click();
    result.priorShift=ha('now','').textContent!==shift && !$('.ha-toolbar input').checked;
    ha('step',1).click();
    await pause();
    result.nextShift=ha('now','').textContent===shift;
    ha('detail','H245').click();
    ha('parking',15).click();
    result.parking=document.querySelectorAll('.ha-detail .ha-hit').length===48;
    $('.ha-close').click();
    ha('QC','').click();
    result.filteredCrane=!ha('detail','H101');
    ha('mode','queue').click();
    await pause();
    ha('detail','17堆').click();
    ha('queueStep',3).click();
    await pause();
    result.queues=document.querySelectorAll('.ha-queue-detail .ha-hit').length===240;
    ha('mode','move').click();
    await pause();
    ha('dist','end').click();
    result.taskChart=document.querySelectorAll('.ha-plot .ha-hit').length===12;
    ha('view','capacity').click();
    ha('roadKey','speed').click();
    $('.ha-hit').dispatchEvent(new PointerEvent('pointermove',{bubbles:true}));
    result.roads=!$('.ha-tip').hidden && $('.ha-tip').textContent.includes('12.2');
    ha('view','trend').click();
    ha('roadStep',30).click();
    result.trends=document.querySelectorAll('.ha-hit').length===24;
    ha('mode','lift').click();
    await pause();
    ha('liftType','QC').click();
    result.lift=$('.ha-lift-grid').textContent.includes('H101');
    $('[data-tool=history]').click();
    await pause();
    result.history=!!$('.hd-content canvas');
    $('[data-tab=sim]').click();
    result.sim=$('.hd-content').textContent.includes('正常用时');
    card.hdt.overview(card.snapshot);
    const run=card.hdt.agentAction;
    const answer=await run({kind:'box',slot:'350652',box:'TEST1111111'});
    result.agentBox=answer.includes('TEST1111111') && marks.at(-1)==='350652' && closeUps.at(-1)===(card.hdt.planView?'1':'oblique') &&
      $('.hd-sheet').dataset.box==='TEST1111111' && !$('.hd-candidates') && marked()==='350652';
    result.agentMismatch=await run({kind:'box',slot:'350652',box:'TEST3333333'}).then(()=>false,
      e=>e.message.includes('已变化') && !$('.hd-box'));
    const aborted=new AbortController();
    aborted.abort();
    const previousMarks=marks.length;
    result.agentAbort=await run({kind:'box',slot:'350652'},aborted.signal).then(()=>false,()=>marks.length===previousMarks);
    await run({kind:'yard',slot:'35'});
    result.agentYard=yardViews.at(-1).yardFocus==='35';
    await run({kind:'yard',slot:'3506'});
    result.agentYard &&= bayPicks.at(-1)==='3506';
    await run({kind:'ship',key:'ship/A'});
    result.agentShip=chosen()==='ship/A';
    await run({kind:'shipBays',key:'ship/A'});
    result.agentShip &&= !!$('.hd-manifest');
    await run({kind:'device',key:'rtg/H245'});
    result.agentDevice=cameras.at(-1)[0]==='rtg/H245' && !!$('.hr-card');
    await run({kind:'fleet',model:'OTK'});
    result.agentFleet=!!$('.hv-external');
    await run({kind:'tool',tool:'settings'});
    await run({kind:'fences',enabled:false});
    await run({kind:'label',model:'RTG',enabled:true});
    await run({kind:'layers',limit:3});
    result.agentDisplay=!fences.enabled && labelKinds.includes('RTG') && $('.hd-pop select').value==='3';
    await run({kind:'tab',tab:'home'});
    result.agentHome=cameras.at(-1)[0]==='overview' && $('.hd-sheet').hidden;
    await run({kind:'view',top:true});
    result.agentDisplay &&= card.hdt.planView;
    await run({kind:'view',top:false});
    await run({kind:'map',enabled:true});
    result.agentDisplay &&= !card.hdt.planView && $('#web-device-map-toggle').getAttribute('aria-expanded')==='true';
    await run({kind:'map',enabled:false});
    await run({kind:'label',model:'all',enabled:true});
    result.agentDisplay &&= labelKinds.length===8;
  } catch(error) {result.error=error.stack;}
  $('#result').textContent=encodeURIComponent(JSON.stringify(result));
}
test('HDT switches yards and ships, handles hull clicks, and opens crane records, reports and replay',{skip:!browser},()=>{
  const dir=fs.mkdtempSync(path.join(os.tmpdir(),'smartport-hdt-'));
  try {
    const asset=name=>fs.readFileSync(path.join(__dirname,'../omniverse/web/smartport-'+name),'utf8');
    const session=asset('session.js');
    const file=path.join(dir,'index.html');
    fs.writeFileSync(file,`<!doctype html><html class="smartport-video-only"><meta charset="utf-8"><style>${asset('hdt.css')}${asset('hdt-realtime.css')}${asset('hdt-tablet.css')}</style>
      <body><video id="remote-video" style="position:fixed;inset:0;width:100vw;height:100vh"></video><div id="auth"></div><pre id="result"></pre><script type="module">
      ${asset('touch.js')}
      ${asset('map-controls.js').replace(/^import .*$/gm,'')}
      ${asset('device-map.js').replace(/^import .*$/m,'')}
      const hullBytes='${fs.readFileSync(path.join(__dirname,'../omniverse/web/smartport-hdt-hull.bin')).toString('base64')}';
      ${asset('navigation.js').replace(/^import .*$/gm,'')}
      ${session.slice(session.indexOf('function installPortMonitor('),session.indexOf('if(new URLSearchParams(location.search)'))}
      ${asset('hdt-art.js')}
      ${asset('hdt-analysis.js')}
      const analysis=(()=>{${asset('hdt-realtime.js').replace(/^import .*$/gm,'').replace('export function analysis','function analysis')}
        return analysis;})();
      ${asset('hdt-ship-3d.js').replace(/^import .*$/gm,'')}
      ${asset('hdt-ship-bays.js').replace(/^import .*$/gm,'')}
      ${asset('hdt-ships.js').replace(/^import .*$/gm,'')}
      ${asset('hdt-eta.js').replace(/^import .*$/gm,'')}
      ${asset('hdt-trucks.js').replace(/^import .*$/gm,'')}
      ${asset('hdt-yard.js').replace(/^import .*$/gm,'')}
      ${asset('hdt-vehicles.js').replace(/^import .*$/gm,'')}
      ${asset('hdt-rtg.js').replace(/^import .*$/gm,'')}
      ${asset('hdt-quay.js').replace(/^import .*$/gm,'')}
      ${asset('hdt.js').replace(/^import .*$/gm,'')}
      (${exercise})();</script>`);
    const html=execFileSync(browser,['--headless=new','--use-angle=swiftshader','--enable-unsafe-swiftshader','--disable-extensions','--disable-background-networking',
      '--no-first-run','--virtual-time-budget=8000','--window-size=1440,900','--user-data-dir='+path.join(dir,'profile'),
      '--dump-dom',pathToFileURL(file).href],{encoding:'utf8',windowsHide:true,maxBuffer:4*1024*1024,timeout:25000,stdio:['ignore','pipe','pipe']});
    const result=JSON.parse(decodeURIComponent(html.match(/<pre id="result">([^<]+)<\/pre>/)[1]));
    assert.deepEqual(result,{count:10,mapDocked:true,lit:true,multi:true,filtered:true,category:true,framed:true,lane:true,laneAnchor:true,whole:true,
      defaults:true,fences:true,picking:true,labels:true,directory:true,offline:true,jobGroup:true,speedGroup:true,area:true,deck:true,zeroFault:true,
      agentReplay:true,agentBox:true,agentMismatch:true,agentAbort:true,agentYard:true,agentShip:true,
      agentDevice:true,agentFleet:true,agentDisplay:true,agentHome:true,
      fault:true,refreshed:true,aiv:true,escape:true,fleetFollow:true,
      shipList:true,shipCard:true,externalList:true,externalCard:true,meshPick:true,
      qcDirectory:true,qcOnline:true,qcKind:true,qcJobs:true,qcFocus:true,qcOptions:true,qcFilter:true,
      qcPending:true,qcNear:true,qcShift:true,qcFold:true,qcClose:true,qcTaskOrbit:true,
      rtgDirectory:true,rtgOnline:true,rtgFault:true,rtgTypes:true,rtgZero:true,rtgTop:true,rtgPick:true,rtgJob:true,
      playable:true,slide:true,taskBox:true,rtgSection:true,rtgReplay:true,rtgSeek:true,rtgRate:true,rtgStop:true,rtgEmpty:true,
      returned:true,unlit:true,box:true,closeUp:true,bay:true,refresh:true,adjacent:true,grid:true,gap:true,
      latest:true,viaNumber:true,right:true,live:true,collapsed:true,cleared:true,sceneBox:true,
      ships:true,hullHit:true,switched:true,arrow:true,manual:true,swipe:true,scenePick:true,lastShip:true,departed:true,emptyShip:true,
      bayPlan:true,webgl:true,modelPick:true,legend:true,roam:true,flyMoved:true,shipSide:true,bayTask:true,cutaway:true,ghost:true,hold:true,shipBack:true,openCurrent:true,shipChanged:true,emptyBays:true,
      crane:true,pending:true,truck:true,speed:true,fold:true,filter:true,trip:true,stop:true,drive:true,play:true,prior:true,truckWhole:true,unladen:true,
      truckHistory:true,plan:true,replay3d:true,truckZoom:true,truckDrag:true,scrub:true,stopFollow:true,followFailed:true,reconnect:true,
      rate:true,restore:true,arrival:true,etaArrow:true,etaStop:true,
      fallback:true,leaveTruck:true,report:true,metrics:true,parking:true,filteredCrane:true,
      priorShift:true,nextShift:true,queues:true,taskChart:true,roads:true,trends:true,lift:true,history:true,sim:true});
  } finally {fs.rmSync(dir,{recursive:true,force:true,maxRetries:3});}
});
