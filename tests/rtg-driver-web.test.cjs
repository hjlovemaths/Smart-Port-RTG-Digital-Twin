const assert=require('node:assert/strict');
const fs=require('node:fs'),vm=require('node:vm');
function runDriver(name,scope){
  const source=fs.readFileSync(`omniverse/web/${name}.js`,'utf8');
  vm.runInNewContext(source.replace(/^import \{startJpegFrames\} from '\.\/smartport-jpeg\.js';$/m,''),scope);
}
function viewerPageClasses(pathname){
  const viewer=fs.readFileSync('omniverse/scripts/rtg_webrtc_viewer.py','utf8');
  const script=viewer.match(/VIEWER_HEAD = """[\s\S]*?<script>([\s\S]*?)<\/script>/)[1];
  const names=new Set();
  const classList={add(...values){for(const value of values)names.add(value);},contains:name=>names.has(name)};
  vm.runInNewContext(script,{document:{documentElement:{classList}},location:{pathname,search:'?controls=1'},URLSearchParams});
  return classList;
}
async function runCase(rtg06,survey=false){
  const route=rtg06?'rtg06-driver':'rtg-driver',classList=viewerPageClasses('/'+route);
  assert(classList.contains('smartport-driver')&&classList.contains('smartport-video-only'));
  assert(classList.contains('smartport-rtg-driver'));
  assert.equal(classList.contains('smartport-rtg06-driver'),rtg06);
  const events={},requests=[],intervals=[],nodes={};let hold=false,pending,readyEvents=0,clock=1000,hud,jpegClosed=false,rejectLock=false;
  const node=()=>({textContent:'',hidden:false,style:{},append(){},setAttribute(){},focus(){},
    remove(){this.removed=true;},insertAdjacentHTML(position,html){this.inserted=html;},
    querySelector(s){return nodes[s]??=node();}});
  const video=Object.assign(node(),{readyState:2,paused:false,addEventListener(name,fn){events['video:'+name]=fn;}});
  const body=Object.assign(node(),{append(element){if(element.id==='rtg-driver-hud')hud=element;}});
  const document={documentElement:{classList},head:node(),body,createElement:node,
    getElementById:id=>id==='remote-video'?video:null,addEventListener(name,fn){events['doc:'+name]=fn;}};
  const window={addEventListener(name,fn){events[name]=fn;},dispatchEvent(e){if(e.type==='smartport-driver-ready')readyEvents++;}};
  const scope={document,window,performance:{now:()=>clock},crypto:{getRandomValues(a){a.fill(8);return a;}},Event:class{constructor(type){this.type=type;}},AbortController,console,
    setInterval(fn){intervals.push(fn);},setTimeout(fn,delay){if(delay===250)setImmediate(fn);return 1;},clearTimeout(){},
    navigator:{sendBeacon(url,body){requests.push({url,action:'release',body:JSON.parse(body)});}},location:{replace(){throw Error('unexpected redirect');}},
    startJpegFrames(stream,clientId){
      assert(rtg06&&stream===route);assert.equal(clientId,requests[0].body.client_id);
      return {ready:()=>video.readyState>=2,close:()=>{jpegClosed=true;}};
    },
    fetch:async(url,options)=>{
      assert(url.startsWith('/api/'+route+'/'),'each RTG page must remain within its vehicle commands');
      const action=url.split('/').pop().split('?')[0],body=options.body?JSON.parse(options.body):{};requests.push({url,action,body,method:options.method});
      if(rejectLock&&body.lock===true)return {ok:false,status:400,json:async()=>({detail:'锁头未插入'})};
      const response={ok:true,status:200,json:async()=>({status:'driving',view:body.view||'under',fov:body.fov??90,available_views:['under','side','end','oblique','overview'],stream_ready:action!=='acquire',input_seq:-1,stream:{transport:rtg06?'jpeg':'webrtc'},cargo_control:survey,spreader_size_ft:survey?40:undefined})};
      if(action==='input'&&hold){hold=false;return await new Promise(resolve=>pending=()=>resolve(response));}return response;
    }};
  runDriver('smartport-rtg-driver',scope);
  const settle=()=>new Promise(resolve=>setImmediate(resolve));for(let i=0;i<5;i++)await settle();
  const key=(type,code,repeat=false)=>{let consumed=false;events[type]({code,key:code,repeat,target:{closest:()=>null},preventDefault(){consumed=true;},stopImmediatePropagation(){}});assert(consumed);};
  assert.equal(requests[0].action,'acquire');assert.equal(readyEvents,1);
  assert.equal(window.smartportDriverTransport,rtg06?'jpeg':'webrtc');
  const motion=[['KeyW','gantry',1],['KeyS','gantry',-1],['KeyD','trolley',1],['KeyA','trolley',-1],['KeyQ','hoist',1],['KeyE','hoist',-1]];
  if(!rtg06&&!survey)motion.push(['KeyZ','roll',-1],['KeyC','roll',1],['KeyJ','yaw',1],['KeyL','yaw',-1]);
  for(const [code,axis,value] of motion){
    key('keydown',code);await settle();assert.equal(requests.at(-1).body[axis],value);
    key('keyup',code);await settle();assert.equal(requests.at(-1).body[axis],0);
  }
  for(let fov=80;fov>=10;fov-=10){key('keydown','KeyF');await settle();assert.equal(requests.at(-1).body.fov,fov);}
  key('keydown','KeyF',true);await settle();assert.equal(requests.at(-1).body.fov,10,'held F must not skip angles');
  key('keydown','KeyF');await settle();assert.equal(requests.at(-1).body.fov,10);
  for(let fov=20;fov<=90;fov+=10){key('keydown','KeyG');await settle();assert.equal(requests.at(-1).body.fov,fov);}
  hold=true;intervals[0]();await settle();key('keydown','KeyV');pending();await settle();
  assert.equal(requests.at(-1).body.view,'side','late replies must preserve requested view');
  key('keydown','KeyV');await settle();assert.equal(requests.at(-1).body.view,'end');
  key('keydown','KeyV');await settle();assert.equal(requests.at(-1).body.view,'oblique');
  key('keydown','KeyV');await settle();assert.equal(requests.at(-1).body.view,'overview');assert.equal(requests.at(-1).body.fov,90);
  key('keydown','KeyF');await settle();assert.equal(requests.at(-1).body.fov,80);
  key('keydown','KeyG');await settle();assert.equal(requests.at(-1).body.fov,90);
  key('keydown','KeyG');await settle();assert.equal(requests.at(-1).body.fov,90);
  key('keydown','KeyV');await settle();assert.equal(requests.at(-1).body.view,'under');assert.equal(requests.at(-1).body.fov,90);
  if(survey){
    assert.match(nodes['.position'].inserted,/闭锁 K/);
    if(!rtg06)assert(nodes['.tools'].removed);
    rejectLock=true;key('keydown','KeyK');await settle();await intervals[0]();
    assert.match(nodes.output.textContent,/锁头未插入/);
    rejectLock=false;
    for(const [code,value] of [['KeyK',true],['KeyU',false]]){
      key('keydown',code);await settle();assert.equal(requests.at(-1).body.lock,value);
      await intervals[0]();assert.equal(requests.at(-1).body.lock,undefined);
    }
  }else if(rtg06){
    assert.match(hud.innerHTML,/RTG06/);
    assert.doesNotMatch(hud.innerHTML,/倾斜|旋转|20尺|40尺|闭锁|姿态回零/);
    for(const code of ['KeyZ','KeyC','KeyJ','KeyL','KeyH','Digit1','Digit2','KeyK','KeyU']){
      key('keydown',code);await settle();
      key('keyup',code);await settle();
    }
  }else{
    for(const [code,field,value] of [['KeyH','zero',true],['Digit1','size_ft',20],['Digit2','size_ft',40],['KeyK','lock',true],['KeyU','lock',false]]){
      key('keydown',code);await settle();assert.equal(requests.at(-1).body[field],value);
      await intervals[0]();assert.equal(requests.at(-1).body[field],undefined,'tool actions must not repeat on the input heartbeat');
      key('keydown',code,true);await settle();assert.equal(requests.at(-1).body[field],undefined);
    }
    hold=true;intervals[0]();await settle();key('keydown','Digit2');pending();await settle();
    assert.equal(requests.at(-1).body.size_ft,40,'a pending tool click must survive an in-flight heartbeat');
  }
  hold=true;key('keydown','KeyW');key('keyup','KeyW');pending();await settle();
  assert.equal(requests.at(-1).body.gantry,0,'release must flush as soon as the previous request finishes');
  hold=true;key('keydown','KeyW');key('keydown','Space');await settle();
  assert.equal(requests.at(-1).body.brake,true,'space must bypass a slow input request');
  pending();await settle();await intervals[0]();assert.equal(requests.at(-1).body.brake,true);
  key('keyup','Space');await settle();assert.equal(requests.at(-1).body.gantry,0);
  events.blur();await settle();assert.equal(requests.at(-1).body.brake,true);
  await intervals[0]();assert.equal(requests.at(-1).body.brake,true,'an unfocused page must not resume auxiliary movement');
  video.readyState=0;key('keydown','KeyW');await settle();assert.equal(requests.at(-1).body.brake,true);
  const inputs=requests.filter(r=>r.action==='input');assert(inputs.every((r,i)=>i===0||r.body.seq>inputs[i-1].body.seq));
  if(survey||rtg06)assert(inputs.every(r=>['roll','yaw','size_ft','zero',...(!survey?['lock']:[])].every(k=>!Object.hasOwn(r.body,k))));
  events.pagehide();assert.equal(requests.at(-1).action,'release');assert.equal(requests.at(-1).body.client_id,requests[0].body.client_id);
  assert.equal(requests.at(-1).url,'/api/'+route+'/release');assert.equal(jpegClosed,rtg06);
  console.log(route+(survey?' Waigaoqiao':'')+' web: supported controls, FOV/views, focus/video loss and scoped release passed.');
  // Shared video-only class must not cause the truck module to acquire a truck.
  const count=requests.length;runDriver('smartport-driver',scope);assert.equal(requests.length,count);
}
async function jpegCadence(){
  let clock=100,decode,scheduled;
  const picture={style:{},setAttribute(){},remove(){},decode:()=>new Promise(resolve=>{decode=resolve;})};
  const revoked=[];
  const scope={document:{createElement:()=>picture,body:{append(){}}},performance:{now:()=>clock},
    fetch:async()=>({ok:true,blob:async()=>({})}),URL:{createObjectURL:()=>'frame',revokeObjectURL:url=>revoked.push(url)},
    console,AbortController,setTimeout:(fn,delay)=>{scheduled={fn,delay};},clearTimeout:()=>{scheduled=null;}};
  vm.runInNewContext(fs.readFileSync('omniverse/web/smartport-jpeg.js','utf8').replace('export function','function'),scope);
  const stream=scope.startJpegFrames('rtg-driver','test',20);
  await new Promise(setImmediate);
  assert.equal(stream.ready(),false);
  clock+=30;decode();await new Promise(setImmediate);
  assert.equal(scheduled.delay,20);
  assert(stream.ready());
  scheduled.fn();await new Promise(setImmediate);
  stream.close();decode();await new Promise(setImmediate);
  assert(!stream.ready());assert.equal(scheduled,null);assert.equal(revoked.length,2);
}
jpegCadence().then(()=>runCase(false)).then(()=>runCase(true)).then(()=>runCase(false,true)).then(()=>runCase(true,true))
  .catch(e=>{console.error(e);process.exitCode=1;});
