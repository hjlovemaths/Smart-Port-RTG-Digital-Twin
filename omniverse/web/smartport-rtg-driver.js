// This page sends only RTG commands; native streaming input remains disabled.
import {startJpegFrames} from './smartport-jpeg.js';
if (document.documentElement.classList.contains('smartport-rtg-driver')) {
  const rtg06=document.documentElement.classList.contains('smartport-rtg06-driver');
  const equipment=rtg06?'RTG06':'RTG',route=rtg06?'rtg06-driver':'rtg-driver',apiBase=`/api/${route}/`;
  const primaryTools='<p class="tools"><button type="button" class="zero">姿态回零 H</button> <button type="button" class="size20">20尺 1</button> <button type="button" class="size40">40尺 2</button> <button type="button" class="lock">闭锁 K</button> <button type="button" class="unlock">开锁 U</button> <span class="spreader"></span></p>';
  const surveyTools='<p class="tools"><button type="button" class="lock">闭锁 K</button> <button type="button" class="unlock">开锁 U</button> <span class="spreader"></span></p>';
  const style=document.createElement('style');
  style.textContent=`#rtg-driver-hud{position:fixed;left:50%;bottom:20px;transform:translateX(-50%);z-index:10020;width:min(900px,94vw);box-sizing:border-box;padding:16px 22px;background:#10202feb;border:1px solid #456278;border-radius:14px;color:#edf5ff;font:14px system-ui}#rtg-driver-hud header{display:flex;flex-wrap:wrap;gap:12px;align-items:center}#rtg-driver-hud strong{font-size:18px;font-variant-numeric:tabular-nums}#rtg-driver-hud p{margin:9px 0 0;color:#aac1d5}#rtg-driver-hud button{padding:7px 12px;background:#244b68;border:1px solid #5c7f99;border-radius:6px;color:white;cursor:pointer}#rtg-driver-hud output{display:block;min-height:21px;margin-top:8px;color:#ffd08a}#web-agent,#web-agent-response,#web-navigation,#transfer-cinema{display:none!important}`;
  document.head.append(style);
  const hud=document.createElement('aside');hud.id='rtg-driver-hud';
  hud.innerHTML=`<header><span><span class="equipment">${equipment}</span> · <b class="view">小车架底部</b></span><strong class="fov">90°</strong><button type="button" class="zoom">放大 F</button><button type="button" class="zoom-out">缩小 G</button><button type="button" class="view-toggle">切换视角 V</button></header>
    <p class="keys">W / S 大车　A / D 小车　Q / E 升降${rtg06?'':'　Z / C 倾斜　J / L 旋转'}　空格 停止</p>
    ${rtg06?'':primaryTools}<p class="position"></p><output role="status">正在进入${equipment}驾驶模式…</output><button type="button" class="retry" hidden>重新进入驾驶</button>`;
  document.body.append(hud);
  const video=document.getElementById('remote-video');
  if(video){video.tabIndex=0;video.setAttribute('aria-label',equipment+'司机独立画面');video.focus();}
  const keys=new Set(),labels={under:'小车架底部',side:'吊具侧向',end:'吊具端向',oblique:'斜下看吊具',overview:'机外全景'};
  let views=['under','side','end'];
  const MIN_FOV = 10, MAX_FOV = 90;
  let active=false,busy=false,closed=false,seq=0,view='under',fov=MAX_FOV,lastVideoFrame=0,focused=true,jpegView=null;
  let surveyCargo=false,inputChanged=false;
  let commandError='',commandErrorUntil=0;
  const pending=[];
  const clientId=Array.from(crypto.getRandomValues(new Uint8Array(16)),value=>value.toString(16).padStart(2,'0')).join('');
  if(video?.requestVideoFrameCallback){
    const frame=()=>{lastVideoFrame=performance.now();if(!closed)video.requestVideoFrameCallback(frame);};video.requestVideoFrameCallback(frame);
  }
  const output=hud.querySelector('output'),retry=hud.querySelector('.retry');
  const hasTrim=()=>!rtg06&&!surveyCargo;
  function pictureReady(){return focused&&!document.hidden&&(jpegView?jpegView.ready():!!video&&video.readyState>=2&&!video.paused&&(!video.requestVideoFrameCallback||performance.now()-lastVideoFrame<750));}
  function render(state){
    if(state.cargo_control&&!surveyCargo){
      surveyCargo=true;
      if(!rtg06)hud.querySelector('.tools').remove();
      hud.querySelector('.position').insertAdjacentHTML('beforebegin',surveyTools);
      hud.querySelector('.equipment').textContent='RTG06';
      hud.querySelector('.keys').textContent='W / S 大车　A / D 小车　Q / E 升降　空格 停止';
      bindLocks();
    }
    if(state.available_views)views=state.available_views.filter(name=>Object.hasOwn(labels,name));
    hud.querySelector('.view').textContent=labels[state.view||view];
    hud.querySelector('.fov').textContent=`${state.fov??fov}°`;
    const positions=`大车 ${(state.gantry_m||0).toFixed(2)} m　小车 ${(state.trolley_m||0).toFixed(2)} m　起升 ${(state.hoist_m||0).toFixed(2)} m`;
    let instruction='';
    hud.querySelector('.position').textContent=positions+(hasTrim()?`　倾角 ${(state.roll_deg||0).toFixed(1)}°　旋转 ${(state.yaw_deg||0).toFixed(1)}°`:'');
    if(!rtg06||surveyCargo){
      const lockLabel=state.lock_transition==='closing'?'闭锁上翻中':state.lock_transition==='opening'?'开锁回落中':state.locked?'已闭锁':'已开锁';
      hud.querySelector('.spreader').textContent=`${state.spreader_size_ft==null?'尺型未知':state.spreader_size_ft.toFixed(1)+'尺'} · ${lockLabel}${!surveyCargo&&state.spreader_ready===false?' · 伸缩未到位':''}${state.returning_zero?' · 回零中':''}`;
      if(!surveyCargo)for(const selector of ['.size20','.size40'])hud.querySelector(selector).disabled=!!state.locked;
      hud.querySelector('.lock').disabled=!!state.locked||state.spreader_ready===false;
      hud.querySelector('.unlock').disabled=!state.locked||!!state.lock_transition;
      instruction=surveyCargo?(state.locked?'1C46 演示箱 · 落稳后可开锁。':'1C46 演示箱 · 对准四角并下降，锁头插入后可闭锁。'):
        state.spreader_target_ft?'正在伸缩至'+state.spreader_target_ft+'尺…':'闭锁前对齐四角并落到箱顶；开锁前须将箱子落稳。';
    }
    const feedback=performance.now()<commandErrorUntil?commandError:'';
    output.textContent=!pictureReady()?`正在等待${equipment}画面，设备保持停止…`:feedback||state.notice||instruction;
  }
  async function api(action,data={}){
    data={...data,client_id:clientId};if(action==='input')data.seq=seq++;
    const controller=new AbortController(),timer=setTimeout(()=>controller.abort(),action==='acquire'?60000:8000);
    try{
      const response=await fetch(apiBase+action+(action==='state'?'?client_id='+clientId:''),
        action==='state'?{method:'GET',cache:'no-store',signal:controller.signal}:
        {method:'POST',headers:{'Content-Type':'application/json'},body:JSON.stringify(data),signal:controller.signal});
      if(response.status===401){location.replace('/login');throw new Error('登录已失效');}
      const state=await response.json();
      if(!response.ok){const error=new Error(state.detail||`暂时无法操作${equipment}`);error.status=response.status;error.retryable=response.status===503;throw error;}return state;
    }catch(error){
      if(controller.signal.aborted){const timeout=new Error(`${equipment}服务响应超时，设备保持停止，请稍后重试`);timeout.retryable=true;throw timeout;}throw error;
    }finally{clearTimeout(timer);}
  }
  async function acquire(){
    if(busy||closed)return;busy=true;retry.hidden=true;
    try{
      let state=await api('acquire');active=true;seq=Math.max(seq,(state.input_seq??-1)+1);view=state.view||view;fov=Math.min(MAX_FOV,Math.max(MIN_FOV,state.fov??fov));render(state);
      const deadline=performance.now()+120000;
      while(state.stream_ready===false){
        if(closed)return;if(performance.now()>deadline)throw new Error(`${equipment}独立画面启动超时，请重新进入`);
        output.textContent=`正在启动${equipment}独立画面，设备保持停止…`;
        await new Promise(resolve=>setTimeout(resolve,250));
        try{state=await api('state');}catch(error){if(error.retryable)continue;throw error;}
        if(state.status==='idle')throw new Error(`${equipment}驾驶会话已结束，请重新进入`);
      }
      if(state.stream?.transport==='jpeg')jpegView=startJpegFrames(route,clientId,state.stream.target_fps||20);
      window.smartportDriverTransport=state.stream?.transport||'webrtc';
      window.smartportDriverReady=true;window.dispatchEvent(new Event('smartport-driver-ready'));
    }catch(error){active=false;keys.clear();output.textContent=error.message;retry.hidden=false;}finally{busy=false;}
  }
  async function flush(){
    if(!active||busy||closed)return;busy=true;inputChanged=false;
    const pressed=code=>Number(keys.has(code));
    const command={gantry:pressed('KeyW')-pressed('KeyS'),trolley:pressed('KeyD')-pressed('KeyA'),
      hoist:pressed('KeyQ')-pressed('KeyE'),brake:keys.has('Space'),view,fov};
    if(hasTrim()){
      command.roll=pressed('KeyC')-pressed('KeyZ');command.yaw=pressed('KeyJ')-pressed('KeyL');
    }
    if(!pictureReady()||command.brake){
      const holdingBrake=keys.has('Space');
      command.brake=true;keys.clear();pending.length=0;
      if(holdingBrake)keys.add('Space');
    }
    else if(pending.length)Object.assign(command,pending.shift());
    try{
      const state=await api('input',command);
      if(state.status==='idle'){active=false;keys.clear();retry.hidden=false;output.textContent=`${equipment}驾驶会话已结束，请重新进入。`;}else render(state);
    }catch(error){
      keys.clear();
      if(error.status===400){
        commandError='操作未完成：'+error.message;commandErrorUntil=performance.now()+5000;
        output.textContent=commandError;
      }else output.textContent=`连接中断，${equipment}已停止。`+error.message;
    }
    finally{busy=false;if(inputChanged)void flush();}
  }
  function sendChange(){commandErrorUntil=0;inputChanged=true;void flush();}
  function zoom(){fov=Math.max(MIN_FOV,fov-10);sendChange();}
  function zoomOut(){fov=Math.min(MAX_FOV,fov+10);sendChange();}
  function toggle(){view=views[(views.indexOf(view)+1)%views.length];sendChange();}
  function tool(command){if(!active||closed||!pictureReady()||keys.has('Space'))return;keys.clear();pending.length=0;pending.push(command);sendChange();}
  function bindLocks(){
    hud.querySelector('.lock').onclick=()=>tool({lock:true});
    hud.querySelector('.unlock').onclick=()=>tool({lock:false});
  }
  hud.querySelector('.zoom').onclick=zoom;hud.querySelector('.zoom-out').onclick=zoomOut;hud.querySelector('.view-toggle').onclick=toggle;retry.onclick=acquire;
  if(!rtg06){
    hud.querySelector('.zero').onclick=()=>tool({zero:true});
    hud.querySelector('.size20').onclick=()=>tool({size_ft:20});hud.querySelector('.size40').onclick=()=>tool({size_ft:40});
    bindLocks();
  }
  function consume(event){event.preventDefault();event.stopImmediatePropagation();}
  for(const name of ['keydown','keyup'])window.addEventListener(name,event=>{
    if(event.ctrlKey||event.metaKey||event.altKey||event.key==='F11'||event.key==='Escape'){event.stopImmediatePropagation();return;}
    if(event.target.closest?.('input,textarea,select,[contenteditable="true"]')){event.stopImmediatePropagation();return;}
    if(event.key==='Tab'||(event.target.closest?.('button,a')&&event.key==='Enter')){event.stopImmediatePropagation();return;}
    consume(event);
    if(name==='keyup'){if(keys.delete(event.code))sendChange();}
    else if(event.repeat)return;
    else if(event.code==='KeyF')zoom();
    else if(event.code==='KeyG')zoomOut();
    else if(event.code==='KeyV')toggle();
    else if(hasTrim()&&event.code==='KeyH')tool({zero:true});
    else if(hasTrim()&&event.code==='Digit1')tool({size_ft:20});
    else if(hasTrim()&&event.code==='Digit2')tool({size_ft:40});
    else if((!rtg06||surveyCargo)&&event.code==='KeyK')tool({lock:true});
    else if((!rtg06||surveyCargo)&&event.code==='KeyU')tool({lock:false});
    else if(['KeyW','KeyS','KeyA','KeyD','KeyQ','KeyE','Space'].includes(event.code)||
            (hasTrim()&&['KeyZ','KeyC','KeyJ','KeyL'].includes(event.code))){
      if(event.code==='Space'){keys.clear();pending.length=0;}
      else if(keys.has('Space'))return;
      keys.add(event.code);
      if(event.code==='Space'&&active&&busy){
        void api('input',{brake:true,view,fov}).catch(()=>{});
      }
      sendChange();
    }
  },true);
  for(const name of ['pointerdown','pointerup','pointermove','mousedown','mouseup','mousemove','wheel','dblclick','contextmenu'])
    window.addEventListener(name,event=>{if(!event.target.closest?.('#rtg-driver-hud,form,button,a,input'))consume(event);},{capture:true,passive:false});
  function stop(){keys.clear();pending.length=0;if(active&&!closed)void api('input',{brake:true,view,fov}).catch(()=>{});}
  window.addEventListener('blur',()=>{focused=false;stop();});window.addEventListener('focus',()=>{focused=true;});
  for(const name of ['waiting','emptied','pause','error'])video?.addEventListener(name,stop);
  document.addEventListener('visibilitychange',()=>{if(document.hidden)stop();});
  window.addEventListener('pagehide',()=>{closed=true;keys.clear();jpegView?.close();navigator.sendBeacon(apiBase+'release',JSON.stringify({client_id:clientId}));});
  setInterval(flush,100);void acquire();
}
