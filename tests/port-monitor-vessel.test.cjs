const assert = require('node:assert/strict');
const {execFileSync} = require('node:child_process');
const fs = require('node:fs');
const os = require('node:os');
const path = require('node:path');
const test = require('node:test');
const {pathToFileURL} = require('node:url');
const vm = require('node:vm');

const source = fs.readFileSync(path.join(__dirname,'../omniverse/web/smartport-session.js'),'utf8');
const monitor = source.slice(source.indexOf('function installPortMonitor('),source.indexOf('if(new URLSearchParams(location.search)'));
const browser = [process.env.SMARTPORT_TEST_BROWSER,
  'C:/Program Files/Google/Chrome/Application/chrome.exe',
  'C:/Program Files (x86)/Microsoft/Edge/Application/msedge.exe',
].find(candidate=>candidate && fs.existsSync(candidate));

// The card renders its lane diagnostics separately from the live cargo fields.
const vehicleFields = vm.runInNewContext(monitor+';d => [...vehicleDiagnostics(d),...liveFields(d)]');

test('worker summary distinguishes missing data from visible ground fixes',()=>{
  const label=vm.runInNewContext(monitor+';workerLabel');
  assert.equal(label(undefined),'');
  assert.match(label({state:'live',count:3,total:5}),/绿圈 3 处.*未显示 2 条/);
  assert.match(label({state:'empty'}),/未返回记录/);
  assert.match(label({state:'invalid'}),/暂无有效/);
  assert.match(label({state:'stale'}),/过期/);
  assert.match(label({state:'error'}),/失败/);
});

function playbackMonitor(compositor) {
  let tick, callback, clock=0;
  const events={}, label={hidden:true};
  const document={hidden:false,addEventListener(name,fn){events[name]=fn;}};
  const video={
    readyState:2, videoWidth:1920, srcObject:{active:true},
    addEventListener(name,fn){events[name]=fn;},
    getVideoPlaybackQuality(){return this.quality;},
    quality:{totalVideoFrames:0,droppedVideoFrames:0},
  };
  if(compositor){
    video.requestVideoFrameCallback=fn=>{ assert.equal(callback,undefined); callback=fn; return 0; };
    video.cancelVideoFrameCallback=id=>{ assert.equal(id,0); callback=undefined; };
  }
  const install=vm.runInNewContext(monitor+';installPlaybackRate',{
    document, performance:{now:()=>clock},
    setInterval(fn,ms){assert.equal(ms,1000);tick=fn;},clearInterval(){tick=undefined;},
  });
  install(video,label);
  return {video, label, events, document, tick(ms){clock=ms; tick?.();},
    present(frames,ms){
      const fn=callback;
      callback=undefined;
      fn(ms+100,{presentedFrames:frames,presentationTime:ms});
      assert.equal(callback,undefined); // No per-frame rescheduling.
    }};
}

test('monitor shows browser presentations independently of Kit and discards stale counters',()=>{
  const {video,label,events,document,tick,present}=playbackMonitor(true);
  present(100,0);
  assert.ok(label.hidden);
  tick(1250); present(175,1250);
  assert.ok(!label.hidden);
  assert.equal(label.textContent,'播放 60 FPS');
  tick(2250); tick(3250); // Stream stalled before presenting a frame.
  assert.ok(label.hidden);
  present(202,3250);
  assert.ok(label.hidden);
  tick(4250); present(232,4250);
  assert.equal(label.textContent,'播放 30 FPS');
  document.hidden=true;
  events.visibilitychange();
  assert.ok(label.hidden);
  tick(6250);
  document.hidden=false;
  events.visibilitychange();
  present(259,6250);
  assert.ok(label.hidden);
  tick(7250);
  video.srcObject={active:true};
  present(320,7250);
  assert.ok(label.hidden);
  tick(8250); present(351,8250);
  assert.ok(label.hidden);
  tick(9250); present(402,9250);
  assert.equal(label.textContent,'播放 51 FPS');
  video.srcObject=null;
  tick(10250);
  assert.ok(label.hidden);
});

test('browser FPS fallback subtracts dropped frames and rejects resets or long sample gaps',()=>{
  const {video,label,events,tick}=playbackMonitor(false);
  video.quality={totalVideoFrames:60,droppedVideoFrames:8};
  tick(1000);
  assert.equal(label.textContent,'播放 52 FPS');
  video.quality={totalVideoFrames:2,droppedVideoFrames:0};
  tick(2000);
  assert.ok(label.hidden);
  video.quality.totalVideoFrames=90;
  tick(5000);
  assert.ok(label.hidden);
  tick(6000);
  assert.equal(label.textContent,'播放 0 FPS');
  events.pause();
  assert.ok(label.hidden);
});

test('quay truck details distinguish inferred lanes from raw measurements', () => {
  const data = {model:'ITK',name:'H406',info:{positionDelta:7.43},quay:'岸桥海侧',
    source:'nearest',number:'1',shift:5.21,deck_alignment:{tool:true,crane:'H105',shift:.503}};
  const detail = Object.fromEntries(vehicleFields(data));
  assert.equal(detail['作业区'],'岸桥海侧');
  assert.equal(detail['匹配车道'],'1 号（推定）');
  assert.equal(detail['车架对位'],'H105 · 吊具与锁孔原始偏差 0.50 m');
  assert.equal(detail['显示横移'],'5.21 m');
  assert.equal(detail['两路位置差'],'7.43 m');
  data.deck_load={crane:'H104',size:40,source:'handoff',confirmed:false,height_offset_m:2.3205};
  const handoff=Object.fromEntries(vehicleFields(data));
  assert.match(handoff['车架箱'],/推定，待车辆确认/);
  assert.match(handoff['交接依据'],/连续着箱与开锁.*2.32 m/);
});

test('H321 yard registration shows the source, lateral shift and unresolved footprint separately',()=>{
  const data={model:'ITK',name:'H321',info:{heading:302.11,reportedRoad:'1000000085351438301',reportedLane:'1'},
    number:'1',shift:5.42,source:'reported',yardHeading:302.09,yardGuard:'reported'};
  const aligned=Object.fromEntries(vehicleFields(data));
  assert.equal(aligned['显示横移'],'5.42 m');
  assert.match(aligned['堆场边界'],/按上报道路和车道校正/);
  assert.match(aligned['匹配车道'],/1 号/);
  assert.notEqual(aligned['上报航向'],aligned['模型航向']);
  const waiting=Object.fromEntries(vehicleFields({model:'ITK',info:{},pin:true,yardGuard:'blocked'}));
  assert.match(waiting['堆场边界'],/无法确定/);
  assert.equal(waiting['显示方式'],'堆场位置待核实，显示橙色地面轮廓');
});

test('vehicle cards distinguish waiting, coincident reports, wheel conflicts and parked corrections',()=>{
  const field=extra=>Object.fromEntries(vehicleFields({model:'ITK',info:{},...extra}));
  assert.match(field({clearance:.67})['车辆间距'],/0.67 m/);
  assert.match(field({pin:true,pinReason:'coincident'})['显示方式'],/多个设备定位接近重合/);
  assert.match(field({pin:true,pinReason:'wheel'})['显示方式'],/岸桥轮组/);
  assert.match(field({pin:true,pinReason:'vehicle'})['显示方式'],/其他车辆位置冲突/);
  assert.match(field({model:'OTK',yardGuard:'parked'})['堆场边界'],/停车航向异常/);
  assert.match(field({quaySeparation:true})['岸区定位'],/相邻车道/);
  assert.equal(field({clearance:.1})['显示方式'],undefined);
});

test('external truck correction is separate from the lane and observed RTG handoff',()=>{
  const d={model:'OTK',info:{vehicleSpeed:0,taskType:'16'},number:'3',shift:0,
    deck_alignment:{crane:'H220',shift:2.081,along:2.08,across:.024},
    deck_load:{size:40,source:'contact',crane:'H220',confirmed:false}};
  const current=()=>Object.fromEntries(vehicleFields(d));
  assert.equal(current()['车架对位'],'H220 · 按平板中心对位');
  assert.equal(current()['停靠修正'],'向车头 2.08 m · 横向 0.02 m');
  assert.equal(current()['显示横移'],'0.00 m');
  assert.match(current()['车架箱'],/40 英尺.*吊具尺寸.*推定/);
  d.deck_alignment.retained=true;
  delete d.deck_load;
  assert.match(current()['车架对位'],/保持停车位置/);
  assert.equal(current()['车架箱'],'载箱状态未确认');
  d.deck_alignment.departing=true;
  assert.match(current()['车架对位'],/驶离/);
});

test('front and rear locks, obstacle guards and transparent vehicles remain distinguishable',()=>{
  const fields=vm.runInNewContext(monitor+';liveFields');
  const tasks=vm.runInNewContext(monitor+';taskFields');
  const row={model:'ITK',info:{containerLocation:2,withContainer:'1'},
    deck_load:{size:20,slot:'rear',slot_source:'vehicle',source:'vehicle'},
    tasks:{state:'active',count:1,items:[{size:'20',deckSlot:'rear'}]},
    pathFilter:'steering',obstacleGuard:{reason:'qc',shift:.4}};
  const read=()=>Object.fromEntries(fields(row));
  assert.match(read()['20 尺箱位'],/后位.*靠车尾.*车辆上报/);
  assert.match(read()['上报载箱位置'],/后小箱/);
  assert.match(Object.fromEntries(tasks(row))['任务箱位'],/后 20 尺/);
  assert.match(read()['模型避让'],/岸桥轮组.*0.40 m/);
  assert.match(read()['轨迹校正'],/抑制横移/);
  row.pathFilter='straight';
  assert.match(read()['轨迹校正'],/保持堆场车道方向/);
  row.deck_load.slot_source='default';row.deck_load.slot='front';
  assert.match(read()['20 尺箱位'],/暂按前位/);
  row.deck_load.count=2;row.deck_load.slot='both';
  assert.equal(read()['20 尺箱位'],'前后各一只');
  assert.match(read()['车架箱'],/双 20 英尺/);
  row.pin=true;row.pinReason='water';row.offSurface=true;
  assert.match(read()['显示方式'],/仅保留定位记录/);
  const crane=Object.fromEntries(fields({model:'QC',info:{},now:2000,
    motion:{state:'live',inferred_truck:{named:false,basis:'locks'}},
    plc:{received:1900,values:{},invalid:[]}}));
  assert.match(crane['推定车辆'],/半透明/);
  assert.match(crane['推定依据'],/旋锁.*车号未确认/);
});

test('H350 shows separate receipt and business time differences', () => {
  const rows=Object.fromEntries(vehicleFields({model:'ITK',timestamp:1797920344356,
    info:{positionReceived:1797920346630,businessTime:1797920344292}}));
  assert.equal(rows['收报时差'],'2.274 秒（含时钟差）');
  assert.equal(rows['报文与业务时差'],'64 毫秒');
});

test('H366 distinguishes monitor lane, display lane, direct gaps and a fallback fix', () => {
  const d={model:'ITK',number:'3',source:'nearest',timestamp:3000,now:6000,
    info:{reportedLane:'2',reportedRoad:'A',vehicleLane:'3',positionReceived:5650,positionSource:'monitor_realMsg'},
    directStream:{last:2900,gapMs:425,maxGapMs:3405}};
  const rows=Object.fromEntries(vehicleFields(d));
  assert.equal(rows['上报车道'],'2 号 · 路段 A');
  assert.equal(rows['匹配车道'],'3 号（推定）');
  assert.equal(rows['直报收包间隔'],'425 ms · 近 5 秒最长 3.405 秒');
  assert.match(Object.fromEntries(vehicleFields({...d,info:{...d.info,laneTimestamp:100}}))['上报车道'],/相差超过 2 秒/);
  assert.equal(rows['距上次直报'],'3.10 秒');
  assert.equal(rows['定位已接收'],'0.35 秒前');
  assert.ok(vehicleFields(d).some(([key,,kind])=>key==='匹配车道' && kind==='warning'));
  const held=Object.fromEntries(vehicleFields({...d,info:{trackingState:'held'}}));
  assert.equal(held['上报车道'],undefined);
  assert.equal(held['匹配车道'],undefined);
  assert.equal(held['距上次直报'],'3.10 秒');
  const first=Object.fromEntries(vehicleFields({...d,directStream:{last:5900},info:{laneNum:0}}));
  assert.equal(first['直报收包间隔'],undefined);
  assert.ok(!JSON.stringify(first).match(/undefined|NaN/));
});

test('parked external truck keeps the zero reading separate from its inferred heading', () => {
  const detail = Object.fromEntries(vehicleFields({model:'OTK',info:{heading:'0.0',vehicleSpeed:0},
    number:'3',source:'nearest',shift:2.39,yardHeading:302.08}));
  assert.equal(detail['上报航向'],'0.00°');
  assert.equal(detail['模型航向'],'302.08°（按车道推定）');
  assert.equal(detail['匹配车道'],'3 号（推定）');
  assert.equal(detail['显示横移'],'2.39 m');
});

test('yard pole strip preserves the reported lane and explains the displayed working lane once',()=>{
  for(const number of ['1','3']){
    const d={model:'ITK',number:'2',source:'reported',info:{reportedLane:'2'},shift:5.69,
      poleStrip:{kind:'lane',number,shift:5.69},obstacleGuard:{reason:'poleStrip',shift:5.69}};
    const rows=vehicleFields(d), detail=Object.fromEntries(rows);
    assert.equal(detail['上报车道'],'2 号');
    assert.equal(detail['匹配车道'],number+' 号（推定）');
    assert.equal(detail['灯杆中带'],'模型移至 '+number+' 号作业道，横移 5.69 m');
    assert.equal(detail['模型避让'],undefined);
    assert.equal(detail['显示横移'],undefined);
    assert.doesNotMatch(JSON.stringify(rows),/违规|逆行/);
    const held=vehicleFields({...d,info:{trackingState:'held'}});
    assert.doesNotMatch(JSON.stringify(held),/灯杆中带|作业道/);
  }
});

test('blocked pole strip and standalone guard share one explanation, retaining unrelated obstacles',()=>{
  const d={model:'OTK',number:'2',info:{reportedLane:'2'},pin:true};
  for(const fields of [{poleStrip:{kind:'blocked'}},{pinReason:'poleStrip'},
    {obstacleGuard:{reason:'poleStrip'}},
    {poleStrip:{kind:'blocked'},pinReason:'poleStrip',obstacleGuard:{reason:'poleStrip'}}]){
    const rows=vehicleFields({...d,...fields});
    assert.equal(Object.fromEntries(rows)['匹配车道'],'未匹配');
    assert.equal(rows.filter(r=>r.join('').includes('灯杆中带')).length,1);
    assert.match(Object.fromEntries(rows)['显示方式'],/灯杆中带.*冲突.*仅显示橙色地面轮廓/);
    assert.doesNotMatch(JSON.stringify(rows),/undefined|NaN|违规|逆行/);
  }
  const guard=g=>Object.fromEntries(vehicleFields({...d,pin:false,obstacleGuard:{reason:'poleStrip',...g}}));
  assert.match(guard({waiting:true})['模型避让'],/灯杆中带.*暂留/);
  assert.match(guard({shift:1.1})['模型避让'],/灯杆中带.*1.10 m/);
  const both=Object.fromEntries(vehicleFields({...d,pin:false,poleStrip:{kind:'lane',number:'3',shift:5.6},
    obstacleGuard:{reason:'rtg',shift:.3}}));
  assert.match(both['模型避让'],/场桥支腿/);
  assert.match(both['灯杆中带'],/3 号作业道/);
});

test('the same lane number on either side of a divider can still require a model correction',()=>{
  const d={model:'ITK',name:'H389',number:'1',source:'reported',info:{heading:'121.31',reportedLane:'1'},
    laneCorrection:{kind:'lane',heading:122.09}};
  const detail=Object.fromEntries(vehicleFields(d));
  assert.equal(detail['上报车道'],'1 号');
  assert.equal(detail['匹配车道'],'1 号（推定）');
  assert.equal(detail['上报航向'],'121.31°');
  assert.equal(detail['模型航向'],'122.09°');
  assert.match(detail['模型校正'],/地面箭头.*上报航向.*同向车道/);
  assert.doesNotMatch(JSON.stringify(detail),/违规|逆行/);
});

test('cab heading correction takes precedence over the older yard heading and preserves zero',()=>{
  const rows=vehicleFields({model:'ITK',name:'H439',info:{heading:'1.2'},yardHeading:180,
    laneCorrection:{kind:'heading',heading:0}});
  const detail=Object.fromEntries(rows);
  assert.equal(detail['上报航向'],'1.20°');
  assert.equal(detail['模型航向'],'0.00°');
  assert.equal(rows.filter(([k])=>k==='模型航向').length,1);
  assert.match(detail['模型校正'],/连续定位.*车头/);
});

test('a blocked same-direction lane shows only the marker reason without inventing a heading',()=>{
  const d={model:'OTK',pin:true,info:{heading:0},yardHeading:180,laneCorrection:{kind:'blocked'}};
  const rows=vehicleFields(d), detail=Object.fromEntries(rows);
  assert.equal(detail['上报航向'],'0.00°');
  assert.equal(detail['模型航向'],undefined);
  assert.equal(rows.filter(([k])=>k==='显示方式').length,1);
  assert.match(detail['显示方式'],/同向车道.*冲突.*仅显示橙色地面轮廓/);
  assert.doesNotMatch(JSON.stringify(detail),/undefined|NaN|违规|逆行/);
  const held=Object.fromEntries(vehicleFields({...d,info:{trackingState:'held'}}));
  assert.equal(held['模型航向'],undefined);
  assert.doesNotMatch(JSON.stringify(held),/同向车道/);
});

test('current tasks show matching instructions and an update time separate from telemetry', () => {
  const fields = vm.runInNewContext(monitor+';taskFields');
  const device = {model:'RTG',info:{taskId:'T-1'},timestamp:Date.UTC(2026,11,22,4,38,48)};
  const job = {type:'翻箱',stage:'执行中',id:'T-1',size:'40',target:'2C18063'};
  const tasks = {state:'active',updated:Date.UTC(2026,11,22,4,38,51),items:[job],count:1};
  const active = Object.fromEntries(fields({...device,tasks}));
  assert.equal(active['当前任务'],'任务更新 12:38:51');
  assert.ok(Object.hasOwn(active,'翻箱 · 执行中 · 40 英尺'));
  assert.equal(active['目标场位'],'2C18063');
  assert.equal(active['任务编号'],'T-1');
  assert.equal(active['直报任务号'],undefined);
  const vehicle = Object.fromEntries(fields({model:'AIV',info:{},tasks:{...tasks,items:[
    {type:'卸船',stage:'已发车',from:'H101',to:'2C',target:'2C18',size:'20*2',secondTarget:'2C20',secondSize:'20'}
  ]}}));
  assert.ok(Object.hasOwn(vehicle,'卸船 · 已发车 · 双 20 英尺'));
  assert.equal(vehicle['作业路线'],'H101 → 2C');
  assert.equal(vehicle['第二箱'],'2C20 · 20 英尺');
  const multi = fields({model:'QC',info:{},tasks:{...tasks,count:4,items:[
    {type:'装船',move:3,workflow:'单箱吊',ship:'V01',voyage:'Y2',truck:'H811'},
    {type:'卸船',id:'ID2'},{type:'装船',id:'ID3'},{type:'装船',id:'ID4'}
  ]}});
  assert.equal(multi.filter(([, ,kind])=>kind==='task-name').length,3);
  for(const text of ['V01','Y2','单箱吊','H811','ID2','ID3','另有 1 条任务']) assert.ok(multi.flat().includes(text),text);
  assert.ok(!multi.flat().includes('ID4'));
  assert.equal(fields({...device,model:'SHIP',tasks}).length,0);
  assert.equal(fields(device).length,0);
});

test('stale and failed queries hide old work, and unconfirmed tasks are marked separately', () => {
  const fields = vm.runInNewContext(monitor+';taskFields');
  const items=[{type:'提箱',id:'JOB-2'}];
  for(const [state,label] of Object.entries({
    loading:'正在查询任务…',idle:'暂无执行中任务',unavailable:'任务查询失败，等待重试',
    stale:'任务数据已过期，等待更新',disabled:'未启用任务查询',unsupported:'该设备暂无任务接口'
  })) {
    const rows=fields({model:'RTG',info:{},tasks:{state,items}});
    assert.ok(rows.flat().includes(label),state);
    assert.ok(!rows.flat().includes('JOB-2'));
    assert.ok(!JSON.stringify(rows).match(/undefined|NaN|Invalid Date/));
  }
  const pending=fields({model:'RTG',info:{taskId:'RAW-1'},tasks:{state:'unconfirmed',items}});
  for(const value of ['RAW-1','JOB-2','任务状态待确认']) assert.ok(pending.flat().includes(value));
  assert.ok(!JSON.stringify(pending).includes('执行中'));
});

test('working H220 shows telemetry separately when IECS has no matching instruction', () => {
  const fields=vm.runInNewContext(monitor+';taskFields');
  const data={model:'RTG',link:'subscribed',name:'H220',slot:'4C25',now:4000,
    info:{sosWorkStatus:'1',positionReceived:3000},tasks:{state:'idle',items:[]},
    plc:{received:3800},motion:{state:'live',locked:true,size_ft:20,travel:'up',aligned_row:3,
      load_origin:{block:'4C',bay:25,row:3,level:4}}};
  const visible=Object.fromEntries(fields(data));
  assert.ok(Object.hasOwn(visible,'设备直报 · 作业中'));
  assert.ok(Object.hasOwn(visible,'IECS 暂未匹配执行指令，设备未报任务号'));
  assert.equal(visible['匹配取箱位'],'4C 区 25 贝 3 排 4 层');
  assert.equal(visible['吊具状态'],'20 英尺 · 闭锁 · 起升');
  assert.equal(visible['当前作业位置'],'4C25 · 3 排');
  assert.equal(visible['任务编号'],undefined);
  assert.ok(!fields(data).flat().includes('暂无执行中任务'));
  const stale=Object.fromEntries(fields({...data,now:7000,tasks:{state:'stale'}}));
  assert.ok(Object.hasOwn(stale,'任务数据已过期，等待更新'));
  assert.equal(stale['吊具状态'],undefined);
  assert.ok(!fields({...data,now:15000}).flat().includes('设备直报 · 作业中'));
  assert.equal(fields({...data,info:{...data.info,trackingState:'held'}}).length,0);
  assert.ok(!fields({...data,tasks:{state:'active',items:[{type:'提箱'}]}}).flat().includes('设备直报 · 作业中'));
});

test('QC lock activity does not become an invented IECS assignment', () => {
  const fields=vm.runInNewContext(monitor+';taskFields');
  const d={model:'QC',name:'H103',link:'subscribed',info:{},now:1000,plc:{received:900},
    tasks:{state:'idle'},motion:{state:'live',locked:true,hatch_ship:'TEST',load:'estimated'}};
  const rows=Object.fromEntries(fields(d));
  assert.ok(Object.hasOwn(rows,'PLC 实时 · 海侧闭锁'));
  assert.ok(Object.hasOwn(rows,'IECS 暂未匹配执行指令'));
  assert.equal(rows['作业舱口'],'TEST');
  assert.equal(rows['任务编号'],undefined);
  assert.ok(fields({...d,now:5000}).flat().includes('暂无执行中任务'));
});

test('QC distinguishes measured Z, aligned deck or truck and an unresolved unlock point', () => {
  const fields=vm.runInNewContext(monitor+';liveFields');
  const motion={state:'live',hoist_m:8.648,display_z:9.927,deck_contact:'100986',constrained:true,
    alignment:{slot:'100986',along:-4.73,across:.36}};
  const data={model:'QC',name:'H105',info:{},now:1000,plc:{received:900,values:{},invalid:[]},motion};
  const rows=Object.fromEntries(fields(data));
  assert.equal(rows['PLC 起升高度'],'8.65 m');
  assert.equal(rows['模型接触面高度'],'9.93 m · 贴合推定箱位 100986');
  assert.equal(rows['对位箱位'],'100986');
  motion.bay_guide={bay:10,along:-4.73,residual_m:0};
  assert.equal(Object.fromEntries(fields(data))['对位贝号'],'10 贝 · 模型沿轨偏差 0.00 m');
  assert.equal(rows['吊具模型修正'],'沿轨 -4.73 m · 向海 0.36 m');
  motion.alignment.pick_basis='geometry';
  motion.alignment.residual_m=.075;
  assert.equal(Object.fromEntries(fields(data))['取箱依据'],'按位置推定，未确认箱号');
  assert.equal(Object.fromEntries(fields(data))['模型水平偏差'],'0.075 m');
  motion.alignment.pick_basis='instruction';
  assert.equal(Object.fromEntries(fields(data))['取箱依据'],'卸船指令与船图匹配');
  motion.deck_contact=null;
  motion.alignment={truck:'H459',along:-.35,across:.1};
  assert.equal(Object.fromEntries(fields(data))['对位集卡'],'H459 · 车板锁孔');
  motion.last_release={kind:'unmatched',marker:'point',ship:'TEST',slots:[]};
  assert.match(Object.fromEntries(fields(data))['最近放箱'],/青色十字.*箱位未确认/);
  delete motion.last_release.marker;
  assert.match(Object.fromEntries(fields(data))['最近放箱'],/已开锁，落点未确认/);
  motion.last_release={kind:'land',truck:'H451',height_offset_m:2.3205};
  assert.match(Object.fromEntries(fields(data))['最近放箱'],/H451.*推定.*2.32 m/);
});

test('QC hold release is labelled as estimated and limited to the same vessel call', () => {
  const fields=vm.runInNewContext(monitor+';vesselFields');
  const event={kind:'hold',ship:'TEST',schedule:'17',slots:[],target:'220104'};
  const data={name:'TEST',info:{scheduleId:17},spreaders:{H105:{last_release:event}}};
  assert.equal(Object.fromEntries(fields(data))['H105 最近放箱'],'舱内放箱推定，待船图确认 · TEST · 任务目标 220104');
  data.info.scheduleId=18;
  assert.equal(Object.fromEntries(fields(data))['H105 最近放箱'],undefined);
});

test('H242 separates source clock skew, PLC age, and inferred H393 handoff', () => {
  const fields=vm.runInNewContext(monitor+';liveFields');
  const data={model:'RTG',name:'H242',info:{positionReceived:8000},timestamp:4000,now:8200,
    plc:{received:8100,values:{},invalid:[]},motion:{state:'live',deck_vehicle:'H393',deck_shift:.47,
      yard_release:{received:8000,truck:'H393',destination:null}}};
  const rows=Object.fromEntries(fields(data));
  assert.equal(rows['收报时差'],'4.000 秒');
  assert.equal(rows['定位已接收'],'0.20 秒前');
  assert.equal(rows['PLC 已接收'],'0.10 秒前');
  assert.match(rows['最近开锁'],/集卡 H393（推定）/);
  assert.match(rows['对位集卡'],/H393/);
  const truck=Object.fromEntries(fields({model:'ITK',info:{withContainer:'0'},
    deck_load:{size:40,crane:'H242',confirmed:false}}));
  assert.equal(truck['载箱上报'],'未载箱');
  assert.match(truck['车架箱'],/H242 放箱 · 推定/);
});

test('vehicle cards distinguish measured, inferred and task-corrected poses', () => {
  const fields=vehicleFields;
  const data={model:'ITK',name:'H428',number:'2',info:{withContainer:'0'},
    work_lane:{block:'25',bay:58,shift:6.1},
    deck_load:{size:40,source:'route',estimated_size:true,leg:'outbound'}};
  const truck=Object.fromEntries(fields(data));
  assert.equal(truck['载箱上报'],'未载箱');
  assert.equal(truck['原匹配车道'],'2 号');
  assert.match(truck['模型作业道'],/25 区 58 贝侧/);
  assert.match(truck['车架箱'],/尺寸暂按 40 英尺 · 装船去岸区 · 按运输方向推定/);
  data.deck_load={size:20,source:'vehicle',confirmed:true};
  assert.equal(Object.fromEntries(fields(data))['车架箱'],'20 英尺 · 车辆已报载箱');
});

test('RTG details separate raw readings, display corrections and the original yard slot', () => {
  const fields = vm.runInNewContext(monitor+';liveFields');
  const d={model:'RTG',name:'H220',info:{positionDelta:3.11},slot:'2C18',offset:1.98,now:1200,
    gantryAdjustment:-.776,alignedBay:18,plc:{received:1000,values:{ADDR_MTROLLEYPOS:370},invalid:[]},
    motion:{state:'live',encoder_m:3.70,aligned_row:6,row_adjustment_m:.176,locked:true,
      display_size_ft:40,size_source:'load',load:'yard',load_origin:{block:'2C',bay:18,row:6,level:3}}};
  const detail=Object.fromEntries(fields(d));
  assert.equal(detail['大车沿轨修正'],'-0.78 m · 对齐 18 贝');
  assert.equal(detail['轮道横向修正'],'1.98 m');
  assert.equal(detail['小车横向修正'],'0.18 m · 对齐 6 排');
  assert.equal(detail['小车读数'],'3.70 m');
  assert.equal(detail['小车位置'],'370');
  assert.equal(detail['取箱原位'],'2C 区 18 贝 6 排 3 层');
  assert.equal(detail['吊具长度'],'40 英尺 · 随吊箱尺寸');
  assert.equal(Object.fromEntries(fields({...d,now:4000}))['取箱原位'],undefined);
});

test('H240 retains its displayed height during a PLC gap without replaying old signals', () => {
  const fields = vm.runInNewContext(monitor+';liveFields');
  const received=Date.UTC(2026,11,22,5,31,19);
  const motion={state:'held',received,display_z:14.312,load:'yard',locked:true,landed:true};
  const d={model:'RTG',name:'H240',info:{trackingState:'stale'},now:received+3200,motion};
  for(const plc of [undefined,{received,values:{ADDR_MTROLLEYPOS:109},invalid:[]}]) {
    const detail=Object.fromEntries(fields({...d,plc}));
    assert.equal(detail['位置显示'],'旧报文，保持上次位置');
    assert.equal(detail['PLC'],'近 3 秒无新报文');
    assert.equal(detail['模型联动'],'短时保持上次姿态');
    assert.equal(detail['上次有效读数'],'13:31:19 接收');
    assert.equal(detail['模型接触面高度'],'14.31 m（保持）');
    assert.match(detail['随吊箱'],/等待旋锁更新/);
    for(const key of ['PLC 原始值','小车位置','吊具旋锁','吊具着箱']) assert.equal(detail[key],undefined);
    assert.ok(!JSON.stringify(detail).includes('实时'));
  }
  const expired=Object.fromEntries(fields({...d,motion:undefined}));
  assert.equal(expired['PLC'],'近 3 秒无新报文');
  assert.equal(expired['模型联动'],undefined);
  assert.equal(expired['模型接触面高度'],undefined);
  const qc=Object.fromEntries(fields({...d,model:'QC',name:'H103',
    motion:{state:'held',received,display_z:10.8,load:'held'}}));
  assert.equal(qc['模型联动'],'短时保持上次姿态');
  const bad=Object.fromEntries(fields({...d,model:'QC',name:'H101',plc:{received:d.now,values:{},invalid:[]},
    motion:{state:'held',received,display_z:3.33,load:'held',hold_reason:'limits'}}));
  assert.equal(bad['PLC'],'轴读数超出模型行程');
  assert.equal(bad['模型接触面高度'],'3.33 m（保持）');
  assert.match(bad['随吊箱'],/等待旋锁更新/);
  assert.match(qc['随吊箱'],/等待旋锁更新/);
  assert.equal(qc['海侧旋锁'],undefined);
});

test('ship and crane details show the same live spreader and suspended box', () => {
  const fields = vm.runInNewContext(monitor+';liveFields');
  const m={state:'live',size_ft:40,display_size_ft:40,size_source:'plc',locked:true,
    load_count:1,load:'ship',load_ship:'TEST',load_slots:['220182']};
  const ship=Object.fromEntries(fields({model:'SHIP',info:{cranes:['H105']},spreaders:{H105:m}}));
  assert.equal(ship['H105 吊具'],'40 英尺 · 闭锁 · 已抓取船箱');
  const qc=Object.fromEntries(fields({model:'QC',info:{},now:1100,motion:m,
    plc:{received:1000,values:{SOP_MHSPREADERSIZESEA:40},invalid:[]}}));
  assert.equal(qc['吊具长度'],'40 英尺 · PLC');
  assert.equal(qc['取箱船位'],'TEST · 220182');
  assert.equal(qc['吊具尺寸信号'],'40');
});

test('ship information keeps planned boxes separate from missing and empty inventory', () => {
  const fields = vm.runInNewContext(monitor+';liveFields');
  const info = {vslCnname:'测试一号', taskCount:4, loading:4, discharging:0, finished:2, working:2,
    plannedSlots:3, planRendered:2, deckRendered:0, holdCount:0};
  const rows = () => Object.fromEntries(fields({model:'SHIP',name:'V01',info}));
  assert.equal(rows()['船图可定位'],'暂未取得');
  assert.equal(rows()['船图记录'],undefined);
  assert.equal(rows()['甲板显示 / 舱内'],undefined);
  info.vesselError='IECS 认证失败';
  info.pictureError='查询超时';
  assert.equal(rows()['船期查询失败'],'IECS 认证失败');
  assert.equal(rows()['船图查询失败'],'查询超时');
  assert.equal(rows()['船图可定位'],'暂未取得');
  assert.equal(rows()['船图记录'],undefined);
  delete info.vesselError;
  delete info.pictureError;
  assert.equal(rows()['装船目标箱位'],'3 个');
  assert.equal(rows()['黄色计划框'],'2 个');
  assert.equal(rows()['装船 / 卸船'],'4 / 0 条');
  assert.ok(!JSON.stringify(rows()).match(/%|undefined|NaN|车道|车辆/));
  Object.assign(info,{pictureCount:0,pictureTotal:0});
  assert.equal(rows()['船图可定位'],'0 个');
  assert.equal(rows()['船图记录'],'0 条');
  Object.assign(info,{pictureCount:2,pictureSource:'已完成装船任务'});
  assert.equal(rows()['任务可定位'],'2 个');
  assert.equal(rows()['船图可定位'],undefined);
  assert.equal(rows()['箱位来源'],'已完成装船任务');
  Object.assign(info,{pictureCount:10, pictureTotal:14, unknownSlots:2, duplicateSlots:1, deckRendered:7, holdCount:3,
    removed:1, pictureSource:'进口船图及岸桥任务'});
  assert.equal(rows()['船图可定位'],'10 个');
  assert.equal(rows()['船图记录'],'14 条');
  assert.equal(rows()['已卸剔除'],'1 条');
  assert.equal(rows()['位置无效 / 重复'],'2 / 1 条');
  assert.equal(rows()['甲板显示 / 舱内'],'7 / 3 箱');
  assert.equal(rows()['箱位来源'],'进口船图＋任务修正');
  info.deckRendered=5;
  assert.match(rows()['未绘制甲板箱'],/^2 箱/);
  delete info.taskCount;
  info.plannedSlots=0;
  assert.equal(rows()['装船目标箱位'],undefined);
  assert.equal(rows()['箱位来源'],'进口船图');
});

test('berth and inbound conflicts are distinct from completed discharges and temporary deck loads', () => {
  const fields=vm.runInNewContext(monitor+';liveFields');
  const info={berthHeld:true,pictureTotal:100,pictureCount:92,inboundConflicts:8,removed:0,
    deckRendered:53,deckEstimated:1,holdCount:40,plannedSlots:9,planRendered:0};
  const rows=()=>Object.fromEntries(fields({model:'SHIP',name:'V01',info}));
  const detail=rows();
  assert.equal(detail['泊位定位'],'定位暂缺，沿用本船期上次泊位');
  assert.equal(detail['船图记录'],'100 条');
  assert.equal(detail['船图可定位'],'92 个');
  assert.match(detail['进口船图冲突'],/8 个箱位.*装船计划.*暂不显示原箱/);
  assert.equal(detail['已卸剔除'],undefined);
  assert.equal(detail['甲板显示 / 舱内'],'53 / 40 箱');
  assert.equal(detail['待船图确认'],'1 箱（已计入甲板显示）');
  assert.equal(detail['未绘制甲板箱'],undefined);
  assert.equal(detail['黄色计划框'],'0 个');
  Object.assign(info,{berthHeld:false,inboundConflicts:0,removed:8,deckRendered:52});
  assert.equal(rows()['泊位定位'],undefined);
  assert.equal(rows()['进口船图冲突'],undefined);
  assert.equal(rows()['已卸剔除'],'8 条');
  assert.match(rows()['未绘制甲板箱'],/^1 箱/);
});

test('H103 and ship cards separate inferred panel states from an unknown state',()=>{
  const fields=vm.runInNewContext(monitor+';liveFields');
  const h={bay:6,open:true,reason:'hold',received:1797990339343,crane:'H103'};
  const ship=Object.fromEntries(fields({model:'SHIP',info:{hatches:[h]}}));
  const supported=Object.fromEntries(fields({model:'SHIP',info:{hatches:[{...h,supportRetained:true}]}}));
  assert.match(supported['06 贝舱盖板'],/箱下盖板保留支撑/);
  assert.match(ship['06 贝舱盖板'],/局部开启（推定） · H103 · 舱内放箱 · \d\d:\d\d:\d\d/);
  const hold=Object.fromEntries(fields({model:'SHIP',info:{holdCount:91,holdRendered:91,holdEstimated:1,holdFloorZ:-13.556}}));
  assert.match(hold['舱内实箱显示'],/91 箱/);
  assert.match(hold['舱内待确认'],/1 箱.*未计入船图/);
  assert.match(hold['舱底高度'],/-13.56 m/);
  const qc=Object.fromEntries(fields({model:'QC',info:{},hatches:[{...h,ship:'GANG YI 1'}]}));
  assert.equal(qc['GANG YI 1 06 贝舱盖板'],ship['06 贝舱盖板']);
  const closed=Object.fromEntries(fields({model:'SHIP',info:{hatches:[{...h,open:false,reason:'confirmed'}]}}));
  assert.match(closed['06 贝舱盖板'],/已合（推定）.*甲板装船任务完成/);
  assert.match(Object.fromEntries(fields({model:'SHIP',info:{hatches:[]}}))['舱盖板'],/状态未知/);
});

test('ship and QC expose inferred geometry, actual PLC height and model-only avoidance',()=>{
  const fields=vm.runInNewContext(monitor+';liveFields');
  const bridge_guard={part:'雷达罩',ship:'GANG YI 1',minimum:11.382};
  const info={bridgeBetween:[31,33],bayAdjustments:{26:1.219},planRendered:2,plannedSlots:42,activePlans:1,planMode:'all'};
  const ship=Object.fromEntries(fields({model:'SHIP',info,spreaders:{H105:{bridge_guard}}}));
  assert.match(ship['驾驶楼位置'],/31 与 33 贝之间/);
  assert.match(ship['贝位校准'],/26 贝 \+1.22 m/);
  assert.match(ship['H105 模型避让'],/雷达罩/);
  assert.match(ship['黄色计划框'],/亮黄 1 个/);
  const qc=Object.fromEntries(fields({model:'QC',info:{},now:1000,plc:{received:900,values:{},invalid:[]},
    motion:{state:'live',bridge_guard,hoist_m:10.667,display_z:11.382,constrained:true}}));
  assert.equal(qc['PLC 起升高度'],'10.67 m');
  assert.match(qc['模型接触面高度'],/11.38 m · 驾驶楼避让/);
  assert.match(qc['模型避让'],/雷达罩/);
  const held=Object.fromEntries(fields({model:'QC',info:{},now:5000,
    motion:{state:'held',received:900,bridge_guard,display_z:11.382}}));
  assert.match(held['模型避让'],/雷达罩/);
  assert.equal(held['PLC 起升高度'],undefined);
});

async function exercise() {
  const result = {actions:[]};
  const video=document.createElement('div');
  let frames=0;
  Object.assign(video,{id:'remote-video',srcObject:{active:true},readyState:2,videoWidth:1920,
    getVideoPlaybackQuality(){return {totalVideoFrames:frames+=32,droppedVideoFrames:0};}});
  document.body.append(video);
  const tick = () => new Promise(resolve=>setTimeout(resolve,20));
  const poll = () => new Promise(resolve=>setTimeout(resolve,1010));
  const get = selector=>document.querySelector(selector);
  const time = 1797902100000;
  const ship = ['ship/V01','SHIP','V01',true];
  ship[15]='测试一号';
  const info = {vslCnname:ship[15], vesselEnName:'<em>TEST SHIP</em>',shipLength:207, shipWidth:28,
    status:'作业中',cranes:['H101'], taskCount:4, finished:1, working:3, plannedSlots:4,
    taskSample:[{crane:'H101',type:'装船',slot:'010282',status:'作业中'}],
    pictureTotal:25, pictureCount:23, deckRendered:10, holdCount:13, pictureUpdated:time, updated:time,
    berthHeld:true, inboundConflicts:2, stale:true};
  let vehicleFrame=0;
  window.fetch = async (url, options) => {
    const key=new URL(url,'https://test.invalid').searchParams.get('key');
    if(options.method==='POST' && options.body.has('planMode')) {
      result.plan=options.body.get('planMode');
      return {ok:true,json:async()=>({planMode:result.plan})};
    }
    if(options.method==='POST') result.actions.push(options.body.get('key'));
    if(key==='worker/sample') return {ok:true,json:async()=>({key,model:'WORKER',
      info:{name:'测试甲',team:'<em>日班</em>',number:'W013',department:'生产部',role:'理货员'},
      timestamp:time-1500,now:time,x:7.2,y:-10.6})};
    if(key==='worker/gone') return {ok:false,status:404};
    if(key==='vehicle/T1') {
      vehicleFrame++;
      if(vehicleFrame===3) return {ok:false,status:404};
      return {ok:true,json:async()=>({key,model:'ITK',name:'T1',now:time+9000,timestamp:time,
        directStream:{last:time+8000,gapMs:520,maxGapMs:3100},number:'3',source:'nearest',
        info:{reportedLane:'2',positionSource:'real_data',longitude:vehicleFrame>=4?121.67:121.65,latitude:31.32,vehicleSpeed:4,positionReceived:time+8000,
          trackingState:vehicleFrame===2?'held':undefined},
        link:'subscribed',tasks:{state:'active',updated:time,items:[{id:'TASK-7',type:'装船',stage:'执行中'}]}})};
    }
    if(key==='vehicle/T2') return {ok:false,status:404};
    if(key==='rtg/H240') return {ok:true,json:async()=>({key,model:'RTG',name:'H240',
      info:{longitude:121,latitude:31},timestamp:time,now:time,link:'subscribed',
      motion:{state:'held',received:time-3500,display_z:14.2}})};
    return {ok:true,json:async()=>key ?
      {key,model:key===ship[0]?'SHIP':'QC',name:key.split('/')[1],info:key===ship[0]?info:{longitude:121,latitude:31},
       now:time,timestamp:time,link:'subscribed',tasks:{state:'active',updated:time,
       items:[{id:'<em>JOB-1</em>',type:'装船',stage:'执行中',size:'40',ship:'VERY-LONG-SHIP-NAME-'.repeat(4)}]}} :
      {devices:[ship,['qc/H101','QC','H101',true]],fps:59.98,frameP95Ms:27.1,planMode:'all',focus:'rtg/H240',link:'subscribed',
       workers:{state:'live',count:3,total:5}}};
  };
  try {
    installPortMonitor(get('#auth'));
    await tick();
    result.workerStatus=get('#port-monitor .worker-status').innerText;
    const selector=get('.load-plans select');
    result.planVisible=!selector.parentElement.hidden && selector.value==='all';
    selector.value='off';
    selector.dispatchEvent(new Event('change'));
    await tick();
    result.planChanged=!selector.disabled && selector.value==='off';
    const type=get('#port-monitor form select'), field=get('#port-monitor input'), pane=get('.live-device');
    type.value='SHIP';
    type.dispatchEvent(new Event('change'));
    result.names=Array.from(get('datalist').options,o=>o.label);
    field.value=ship[15];
    get('#port-monitor form').requestSubmit();
    await tick();
    result.ship=pane.innerText;
    result.stale=pane.querySelector('time').hasAttribute('data-stale');
    result.safe=!pane.querySelector('em');
    const bounds=pane.getBoundingClientRect();
    result.fits=bounds.bottom<=innerHeight && bounds.right<=innerWidth && pane.clientWidth>=pane.scrollWidth;
    pane.querySelector('.cranes button').click();
    await tick();
    result.crane=pane.innerText;
    const card=pane.querySelector('.device-tasks'), box=card.getBoundingClientRect();
    result.taskSafe=!pane.querySelector('em') && pane.scrollWidth<=pane.clientWidth &&
      card.clientWidth>=card.scrollWidth && box.right<=innerWidth && box.top<innerHeight;
    result.taskOrder=pane.querySelector('time').nextElementSibling.classList.contains('device-tasks');
    window.dispatchEvent(new CustomEvent('smartport-monitor-pick',{detail:'rtg/H240'}));
    result.cleared=!pane.querySelector('.device-tasks').textContent && pane.querySelector('.device-tasks').hidden;
    await tick();
    result.held=pane.innerText;
    result.heldFits=pane.scrollWidth<=pane.clientWidth && pane.querySelector('time').hasAttribute('data-stale');
    const pick=key=>window.dispatchEvent(new CustomEvent('smartport-monitor-pick',{detail:key}));
    pick('worker/sample');
    await tick();
    result.worker=pane.innerText;
    result.workerSafe=pane.hasAttribute('data-worker') && !pane.querySelector('em') &&
      pane.querySelector('footer button').hidden && pane.querySelector('.device-tasks').hidden &&
      pane.scrollWidth<=pane.clientWidth && pane.getBoundingClientRect().bottom<=innerHeight;
    pick('worker/gone');
    await tick();
    result.workerGone=pane.innerText;
    pick('worker/sample');
    await tick();
    pane.querySelector('header button').click();
    result.workerCleared=pane.hidden && !pane.textContent.includes('测试甲') && !pane.textContent.includes('W013');
    pick('vehicle/T1');
    await tick();
    result.followRestored=!pane.querySelector('footer button').hidden;
    result.truckLive=pane.innerText;
    await poll();
    result.truckHeld=pane.innerText;
    const header=get('#port-monitor > header');
    result.frameRates=header.innerText;
    result.frameTime=header.querySelector('output').title;
    result.ratesFit=header.scrollWidth<=header.clientWidth;
    result.paused=pane.querySelector('time').hasAttribute('data-stale') && pane.scrollWidth<=pane.clientWidth;
    await poll();
    result.truckExpired=pane.innerText;
    result.waiting=get('#port-monitor small').textContent;
    result.disabled=pane.querySelector('footer button').disabled;
    await poll();
    result.truckBack=pane.innerText;
    result.resumed=!pane.querySelector('time').hasAttribute('data-stale') && !pane.querySelector('footer button').disabled;
    pick('vehicle/T2');
    await tick();
    result.other=pane.innerText;
    window.dispatchEvent(new CustomEvent('smartport-monitor-pick',{detail:ship[0]}));
    await tick();
    result.picked=pane.querySelector('strong').innerText;
    pane.querySelector('footer button').click();
    await tick();
    get('[data-key="overview"]').click();
    await tick();
    result.closed=pane.hidden;

    // Exercise subscriptions against the same narrow viewport, independently of the device card.
    const subscribed={granted:true,status:'granted',count:10,last:Date.UTC(2026,11,22,6,19,6)};
    const streams={
      'real_data/receipt/H350':{...subscribed,device:'vehicle/H350',registered:true,rate:4.2,kbps:80,busyMs:15,maxMs:.28,gapMs:420,maxGapMs:1500},
      'vehicle/peripheral_information/H350':{device:'vehicle/H350',granted:false,status:'pending',count:0,last:null},
      'device_state/rtg/request/H240':{...subscribed,device:'rtg/H240',rate:3.4,kbps:40,busyMs:6,maxMs:.35},
      'plc_data/rtg/H240':{device:'rtg/H240',granted:false,status:'rejected',count:0,last:null},
      ['monitor_realMsg/'+('long'.repeat(25))+'/<em>raw</em>']:{granted:false,count:0,last:null},
    };
    for(let i=0;i<10;i++) streams['extra/topic/'+i]=subscribed;
    const feeds=get('#port-monitor .feeds'), search=feeds.querySelector('input'), rows=feeds.querySelector('.streams');
    const update=async (values,yard)=>{
      window.fetch=async(url)=>{
        const topics=new URL(url,'https://test.invalid').searchParams.getAll('topic');
        if(topics.length) {
          result.requested=topics;
          return {ok:true,json:async()=>({now:subscribed.last+3500,streams:{[topics[0]]:{...values[topics[0]],count:17,gapMs:610}}})};
        }
        return {ok:true,json:async()=>({now:time,transport:'TCP 1883',streams:values,devices:[],link:'subscribed',yard})};
      };
      get('#port-monitor .yard select').dispatchEvent(new Event('change'));
      await tick();
    };
    const filter=value=>{
      search.value=value;
      search.dispatchEvent(new Event('input'));
      return rows.innerText;
    };
    await update(streams);
    result.workerHidden=get('#port-monitor .worker-status').hidden;
    feeds.open=true;
    await tick();
    result.feedSummary=feeds.querySelector('summary').innerText;
    result.feedStats=feeds.querySelector('.feed-stats').innerText;
    result.feedSafe=!feeds.querySelector('em') && rows.innerText.includes('<em>raw</em>');
    result.feedFits=feeds.getBoundingClientRect().right<=innerWidth && rows.scrollWidth<=rows.clientWidth;
    result.feedDevice=filter(' VEHICLE/h350 ');
    await poll();
    result.feedUpdated=rows.innerText;
    result.feedTopic=filter('plc_data');
    result.feedMissing=filter('H999');
    filter('extra');
    search.focus();
    rows.scrollTop=46;
    const oldTop=rows.scrollTop;
    await update({'another/extra/topic':subscribed,...streams,'extra/topic/2':{...subscribed,count:42}});
    result.feedStable=oldTop>0 && rows.scrollTop===oldTop && document.activeElement===search &&
      search.value==='extra' && rows.innerText.includes('42 包') && !rows.innerText.includes('H350');
    filter('');
    await update({
      'real_data/receipt/H902':{session:2,status:'rejected',granted:false},
      'real_data/receipt/H903':{session:2,status:'timeout',granted:false},
      'plc_data/rtg/H240':{session:1,status:'send_failed',granted:false},
      'plc_data/rtg/H220':{session:1,status:'pending',granted:false},
      'plc_data/qc/H103':{status:'capacity',granted:false},
      'monitor_realMsg/ship/#':{...subscribed,session:1},
    },{block:'2C',failed:true,error:'认证失败 <em>401</em>'});
    result.yardFailure=get('#port-monitor .yard summary').innerText;
    result.yardSafe=!get('#port-monitor .yard em');
    result.groupStats=feeds.querySelector('.feed-stats').innerText;
    result.groupRows=rows.innerText;
    result.groupFilter=filter('连接 2');
    filter('');
    await update({'monitor_realMsg/rtg/#':{granted:true,count:12,last:null}});
    result.feedLegacy=feeds.innerText;
    window.fetch=async()=>({ok:false,status:401});
    get('#port-monitor .yard select').dispatchEvent(new Event('change'));
    await tick();
    result.expiredLogin=!get('.monitor-login').hidden && get('.monitor-login').getAttribute('href')==='/login'
      && get('output').textContent==='会话已失效' && feeds.hidden && get('datalist').options.length===0;
  } catch(error) { result.error=error.stack; }
  get('#checks').textContent=encodeURIComponent(JSON.stringify(result));
}

for(const viewport of ['520,540','360,640']) test('administrator inspects ship and current crane task at '+viewport, {skip:!browser},()=>{
  const dir=fs.mkdtempSync(path.join(os.tmpdir(),'ship-monitor-'));
  try {
    const file=path.join(dir,'index.html');
    fs.writeFileSync(file,'<!doctype html><meta charset="utf-8"><body><div id="auth">Test</div><span id="checks"></span>'+
      '<script>'+monitor+';('+exercise+')()</script>');
    const html=execFileSync(browser,['--headless=new','--disable-gpu','--disable-extensions','--disable-background-networking',
      '--no-first-run','--no-default-browser-check','--virtual-time-budget=5400','--window-size='+viewport,
      '--user-data-dir='+path.join(dir,'profile'),'--dump-dom',pathToFileURL(file).href],
      {encoding:'utf8',timeout:20000,windowsHide:true,stdio:['ignore','pipe','pipe']});
    const checks=JSON.parse(decodeURIComponent(html.match(/<span id="checks">([^<]+)<\/span>/)[1]));
    assert.equal(checks.error,undefined);
    assert.match(checks.workerStatus,/绿圈 3 处.*未显示 2 条/);
    assert.ok(checks.workerHidden);
    assert.ok(checks.workerSafe && checks.workerCleared && checks.followRestored);
    for(const field of ['现场人员 · 测试甲','W013','理货员','生产部','<em>日班</em>','未提供','X 7.2 m','UWB 定位'])
      assert.ok(checks.worker.includes(field),field);
    assert.match(checks.workerGone,/定位已失效/);
    assert.doesNotMatch(checks.workerGone,/测试甲|W013|worker\/gone/);
    assert.ok(checks.planVisible && checks.plan==='off' && checks.planChanged);
    assert.deepEqual(checks.actions,['ship/V01','qc/H101','ship/V01','overview']);
    assert.deepEqual(checks.names,['测试一号']);
    for(const value of ['货船 · 测试一号','装船目标箱位','010282','23 个','10 / 13 箱','沿用本船期上次泊位','进口船图冲突'])
      assert.ok(checks.ship.includes(value),value);
    assert.ok(checks.heldFits && !checks.held.includes('实时'));
    assert.match(checks.truckLive,/TASK-7/);
    assert.match(checks.truckLive,/实时报文.*1\.0 秒前接收/);
    assert.match(checks.truckLive,/上报车道\s+2 号\s+匹配车道\s+3 号（推定）/);
    assert.match(checks.truckLive,/直报收包间隔\s+520 ms/);
    assert.match(checks.truckHeld,/定位暂缺.*上次报文/);
    assert.match(checks.frameRates,/Kit 60 FPS/);
    assert.match(checks.frameTime,/95%.*28 毫秒/);
    assert.ok(checks.expiredLogin);
    assert.match(checks.frameRates,/播放 32 FPS/);
    assert.ok(checks.ratesFit);
    assert.match(checks.truckHeld,/短时保持上次位置/);
    for(const text of [checks.truckHeld,checks.truckExpired]) {
      assert.match(text,/121\.65°/);
      assert.doesNotMatch(text,/TASK-7|实时报文|速度上报值/);
    }
    assert.match(checks.truckExpired,/等待新报文/);
    assert.match(checks.waiting,/等待 H240 定位 · 保持当前视角/);
    assert.ok(checks.disabled && checks.paused && checks.resumed);
    assert.match(checks.truckBack,/121\.67°/);
    assert.match(checks.truckBack,/TASK-7/);
    assert.doesNotMatch(checks.other,/上次经度|TASK-7|121\.67|T1/);
    for(const value of ['场桥 RTG · H240','定位报文','短时保持上次姿态','近 3 秒无新报文','14.20 m（保持）'])
      assert.ok(checks.held.includes(value),value);
    assert.match(checks.crane,/岸桥 STS · H101/);
    for(const value of ['当前任务','任务更新','装船 · 执行中 · 40 英尺','<em>JOB-1</em>']) assert.ok(checks.crane.includes(value),value);
    assert.ok(checks.taskOrder && checks.cleared && checks.taskSafe);
    assert.ok(!checks.ship.includes('JOB-1'));
    assert.equal(checks.picked,'货船 · 测试一号');
    assert.ok(checks.safe && checks.stale && checks.fits && checks.closed);
    assert.match(checks.feedSummary,/TCP 1883 只读 · 已订阅 12\/15 · 已发现 2 台设备/);
    assert.match(checks.feedStats,/已收包 12 个主题 · 待确认 2 · 拒绝 1/);
    assert.match(checks.feedStats,/台账 1 台 · 监视补充 1 台/);
    assert.match(checks.feedStats,/近 5 秒 · 7\.6 包\/秒 · 120 kbps 载荷/);
    assert.match(checks.feedStats,/本机回调耗时 · 21 ms\/秒 · 单次最高 0\.35 ms/);
    assert.ok(checks.feedSafe && checks.feedFits && checks.feedStable);
    assert.match(checks.feedDevice,/real_data\/receipt\/H350/);
    assert.match(checks.feedDevice,/最后接收 14:19:06/);
    assert.match(checks.feedDevice,/收包间隔 420 ms · 近 5 秒最长 1\.500 秒/);
    assert.deepEqual(checks.requested,['real_data/receipt/H350','vehicle/peripheral_information/H350']);
    assert.match(checks.feedUpdated,/累计 17 包/);
    assert.match(checks.feedUpdated,/收包间隔 610 ms/);
    assert.match(checks.feedUpdated,/已 3\.5 秒未收直报/);
    assert.match(checks.feedDevice,/待确认/);
    assert.doesNotMatch(checks.feedDevice,/H240/);
    assert.match(checks.feedTopic,/已拒绝/);
    assert.doesNotMatch(checks.feedTopic,/H350|device_state/);
    assert.match(checks.feedMissing,/没有匹配的订阅主题/);
    assert.match(checks.yardFailure,/2C 堆场 · 查询失败 · 认证失败 <em>401<\/em>/);
    assert.ok(checks.yardSafe);
    assert.match(checks.groupStats,/待确认 1 · 拒绝 1/);
    assert.match(checks.groupStats,/确认超时 1 · 发送失败 1 · 连接容量不足 1/);
    assert.match(checks.groupStats,/连接 1 已订阅 1\/3 · 连接 2 已订阅 0\/2/);
    for(const s of ['服务端已拒绝','确认超时','发送失败','连接容量不足','待确认','已订阅'])
      assert.ok(checks.groupRows.includes(s),s);
    assert.match(checks.groupFilter,/H902/);
    assert.match(checks.groupFilter,/H903/);
    assert.doesNotMatch(checks.groupFilter,/H240|H220|H103|monitor_realMsg/);
    assert.match(checks.feedLegacy,/已订阅 1\/1 · 已收包 1 个主题/);
    assert.match(checks.feedLegacy,/monitor_realMsg\/rtg\/#/);
    assert.doesNotMatch(checks.feedLegacy,/H350|本机回调|kbps|NaN|undefined|连接 2|确认超时/);
  } finally {
    fs.rmSync(dir,{recursive:true,force:true,maxRetries:3,retryDelay:150});
  }
});
