import {createSceneInspector} from './smartport-device-map.js?v=27';
import {touchPair} from './smartport-touch.js?v=1';

// Model-view controls run before the SDK's document handlers, including when
// its transparent cursor layer (rather than the video) receives the event.
const pageClasses = document.documentElement.classList;
const iecsView = pageClasses.contains('smartport-iecs');
if(pageClasses.contains('smartport-video-only') && (!pageClasses.contains('smartport-spectator') || iecsView) && !pageClasses.contains('smartport-driver')) {
  const video = document.getElementById('remote-video');
  const bar = document.createElement('aside'); bar.id = 'web-navigation';
  bar.innerHTML = `<button type="button" aria-label="恢复港区视角">恢复视角</button><span title="左键拖动：环绕；中键或 Shift+左键：平移；滚轮或 +/-：缩放；方向键或 WASD：平移；Home：复位。">左键环绕 · 中键平移 · 滚轮缩放</span><output aria-live="polite"></output>`;
  document.body.append(bar);
  const output = bar.querySelector('output');
  video.tabIndex = 0;
  video.setAttribute('aria-label', '港区模型视图');
  let drag = null, focused = false, pending = {}, resetPending = false, timer = null, busy = false;
  let lastSend = -Infinity;
  const inputInterval = 1000/60;
  const api = iecsView ? '/api/iecs' : '/api/smartport-agent';
  const inspector = createSceneInspector(api, zoomFromWheel);
  let roam = null;
  let panScale=1;
  const fingers=touchPair(({dx,dy,scale})=>{
    if(roam?.active) return;
    const change={};
    if(scale!==1) change.zoom=10*Math.log(scale);
    if(dx || dy) {change.pan_x=dx*panScale;change.pan_y=dy*panScale;}
    enqueue(change);
  });
  async function attachRoaming() {
    const card = document.getElementById('port-monitor');
    // The monitor and the video initialise independently. An older running
    // server has neither the capability flag nor the new asset.
    if(iecsView || card?.dataset?.portRoam!=='ready') return;
    card.dataset.portRoam='loading';
    try {
      const {installRoaming} = await import('./smartport-roam.js?v=3');
      roam = card.roam = installRoaming(card, scheduleFlush, () => {
        if(drag && video.hasPointerCapture(drag.id)) video.releasePointerCapture(drag.id);
        drag=null;
        fingers.reset();
        pending={};
        resetPending=false;
        focused=true;
        video.focus({preventScroll:true});
      });
      card.dataset.portRoam='installed';
    } catch(error) {
      card.dataset.portRoam='unavailable';
      console.warn('港区漫游暂不可用', error);
    }
  }
  window.addEventListener('smartport-roam-ready',attachRoaming);
  attachRoaming();
  function consume(e) {e.preventDefault(); e.stopImmediatePropagation();}
  function editing(e) {
    // These controls float over the video. Never capture their pointer on
    // the video element, or pointerup and click miss the original button.
    if(e.target?.closest?.('#iecs-aiv-card,#port-monitor,#hdt')) return true;
    return e.target?.closest?.('input,textarea,select,[contenteditable="true"],#web-agent,#web-agent-settings,#web-agent-response,#web-live-camera,#web-ship-scan,#web-yard-scan,.sts-report-panel,#web-navigation,#web-container-info,#web-device-map,#web-device-map-toggle,#transfer-cinema,#iecs-workbench,#spectator-fullscreen,form[action="/auth/logout"]');
  }
  function settingsOpen() {
    const settings = document.getElementById('web-agent-settings');
    return settings && !settings.hidden;
  }
  function scenePoint(e) {
    if(editing(e) || settingsOpen()) return false;
    const r = video.getBoundingClientRect();
    if(!r.width || !r.height || e.clientX<r.left || e.clientX>=r.right || e.clientY<r.top || e.clientY>=r.bottom) return false;
    const w = video.videoWidth || 2560, h = video.videoHeight || 1440;
    const cover=iecsView && getComputedStyle(video).objectFit!=='contain';
    const scale=(cover ? Math.max : Math.min)(r.width/w,r.height/h), width=w*scale, height=h*scale;
    const left=r.left+(r.width-width)/2, top=r.top+(r.height-height)/2;
    const point={x:(e.clientX-left)/width,y:(e.clientY-top)/height,viewportWidth:r.width,viewportHeight:r.height};
    if(point.x<0 || point.x>=1 || point.y<0 || point.y>=1) return false;
    if(iecsView || document.getElementById('port-monitor')) return point;
    const x=point.x*w, y=point.y*h;
    // The streamed Kit cards retain their own buttons and scrolling.
    const m=Math.min(14,w/20,h/20), available=w-2*m;
    const iw=Math.min(560,Math.max(280,w*.3),available), ih=Math.min(100,h-2*m), iy=h-m-ih;
    const ow=Math.min(320,Math.max(240,w*.18),available), ox=w-m-ow;
    let oh=Math.min(340,Math.max(190,h*.4),h-2*m), oy=h-m-oh;
    if((w+iw)/2+m>ox){oh=Math.max(0,Math.min(oh,iy-2*m));oy=Math.max(m,iy-m-oh);}
    return y>44 && !(x>=ox && x<=w-m && y>=oy && y<=oy+oh) &&
      !(x>=(w-iw)/2 && x<=(w+iw)/2 && y>=iy && y<=iy+ih) && point;
  }
  function enqueue(change) {
    const workspace=document.getElementById('port-monitor')?.hdt;
    if(workspace?.manualView?.(change)) return;
    if(workspace?.planView && ('orbit_x' in change || 'orbit_y' in change)) {
      change={pan_x:change.orbit_x||0,pan_y:change.orbit_y||0};
    }
    if(change.action === 'reset') {
      resetPending=true;
      pending={};
    } else for(const [key,value] of Object.entries(change)) {
      const limit=key.startsWith('pan_')?100:180;
      pending[key]=Math.max(-limit,Math.min(limit,(pending[key]||0)+value));
    }
    scheduleFlush();
  }
  function zoomFromWheel(pixels) {
    if(!pixels || settingsOpen() || document.getElementById('port-monitor')?.hdt?.berthLocked) return;
    if(roam?.active) roam.adjustSpeed(-Math.sign(pixels));
    else enqueue({zoom:-Math.max(-2,Math.min(2,pixels/100))});
  }
  function scheduleFlush() {
    if(timer!==null || busy || (!roam?.pending && !resetPending && !Object.keys(pending).length)) return;
    // Respond immediately if the Kit round trip already used this input slot.
    const wait=inputInterval-(performance.now()-lastSend);
    if(wait>0) timer=setTimeout(flush,wait);
    else void flush();
  }
  async function flush() {
    timer=null;
    const flight = roam?.take();
    if(!flight && !resetPending && !Object.keys(pending).length) return;
    // Drop any live gesture still queued when the replay took the viewport.
    const workbench=document.getElementById('port-monitor')?.hdt;
    if(!flight && (workbench?.replaying || workbench?.berthLocked)) {
      resetPending=false;
      pending={};
      return;
    }
    busy=true;
    lastSend=performance.now();
    const command=flight || (resetPending?{action:'reset'}:pending);
    if(!flight) {
      if(resetPending) resetPending=false;
      else pending={};
    }
    // Do not replay a large accumulated wheel burst after a slow response.
    if(command.zoom) command.zoom=Math.max(-3,Math.min(3,command.zoom));
    try {
      const response=await fetch(flight?'/api/port-roam':`${api}/navigate`,{
        method:'POST',headers:{'Content-Type':'application/json'},body:JSON.stringify(command),
        ...(flight ? {signal:AbortSignal.timeout(3000)} : {})
      });
      const state=await response.json();
      if(!response.ok) throw Object.assign(new Error(state.detail || '视角操作暂不可用'),{status:response.status});
      if(flight && !roam.accept(flight,state)) return;
      inspector?.setCamera(state);
      if(flight) return;
      const label=`距离 ${Math.round(state.distance_m)} m`;
      if(output.textContent!==label) output.textContent=label;
      output.dataset.distance=state.distance_m; output.dataset.height=state.height_m; output.dataset.pitch=state.pitch_deg;
      output.removeAttribute('data-error');
    } catch(e) {
      if(flight) roam.failed(flight,e);
      else {pending={};output.textContent=e.message;output.dataset.error='true';}
    }
    finally {busy=false;scheduleFlush();}
  }
  bar.querySelector('button').onclick=()=>{focused=true;video.focus({preventScroll:true});enqueue({action:'reset'});};
  window.addEventListener('wheel', e=>{
    const point=scenePoint(e);
    if(!point) return;
    consume(e); focused=true;
    const pixels=e.deltaY*(e.deltaMode===1?16:e.deltaMode===2?point.viewportHeight:1);
    zoomFromWheel(pixels);
  },{capture:true,passive:false});
  window.addEventListener('pointerdown', e=>{
    const point=scenePoint(e);
    if(!point){
      if(e.pointerType==='touch' && drag) drag.pick=false;
      focused=false;
      roam?.releaseKeys();
      // A drag starting in a letterbox margin is not a scene hit. Keep the
      // active replay selected even when using a mouse on a wide display.
      const hdt=document.getElementById('port-monitor')?.hdt;
      if(inspector && e.button===0 && !editing(e) && !settingsOpen() &&
         !hdt?.replaying && !(e.pointerType==='touch' && hdt)) inspector.dismiss();
      return;
    }
    consume(e);focused=true;video.focus({preventScroll:true});
    if(e.button!==0 && e.button!==1) return;
    video.setPointerCapture(e.pointerId);
    if(fingers.down(e)) {
      drag=null;
      panScale=1000/Math.max(400,point.viewportWidth);
      return;
    }
    drag={id:e.pointerId,x:e.clientX,y:e.clientY,pan:e.button===1 || e.shiftKey,moved:false,
      threshold:e.pointerType==='touch'?9:5,
      scale:1000/Math.max(400,point.viewportWidth),
      pick:inspector && e.button===0 && !e.shiftKey && !e.altKey && !e.ctrlKey && !e.metaKey};
  },true);
  function updateDrag(e) {
    const x=e.clientX-drag.x,y=e.clientY-drag.y;
    if((!x && !y) || (!drag.moved && Math.hypot(x,y)<drag.threshold)) return;
    drag.moved=true;
    const dx=x*drag.scale,dy=y*drag.scale;
    drag.x=e.clientX;drag.y=e.clientY;
    if(document.getElementById('port-monitor')?.hdt?.berthLocked) return;
    if(roam?.active) roam.look(dx*.22,-dy*.18);
    else enqueue(drag.pan?{pan_x:dx,pan_y:dy}:{orbit_x:dx,orbit_y:dy});
  }
  // Don't pass a second stream of cursor motion to the native camera.
  function guardHover(e) {
    if(!drag && !e.buttons && document.getElementById('port-monitor') && scenePoint(e))
      e.stopImmediatePropagation();
  }
  window.addEventListener('pointermove', e=>{
    if(fingers.move(e)) return consume(e);
    guardHover(e);
    if(!drag || drag.id!==e.pointerId) return;
    consume(e);
    updateDrag(e);
  },true);
  function endDrag(e) {
    if(fingers.end(e)) return consume(e);
    if(!drag || drag.id!==e.pointerId) return;
    if(e.type==='pointerup') updateDrag(e);
    const point=e.type==='pointerup' && drag.pick && !drag.moved && scenePoint(e);
    consume(e);drag=null;
    if(video.hasPointerCapture(e.pointerId)) video.releasePointerCapture(e.pointerId);
    if(point && video.videoWidth) {
      if(document.getElementById('port-monitor')?.hdt?.locate(point)) return;
      inspector.pick({x:point.x,y:point.y});
    }
  }
  window.addEventListener('pointerup',endDrag,true);
  window.addEventListener('pointercancel',endDrag,true);
  window.addEventListener('lostpointercapture',e=>{
    if(e.target!==video) return;
    fingers.end(e);
    if(drag?.id===e.pointerId) drag=null;
  },true);
  // Block legacy mouse events as well; otherwise Kit can also rotate/pan.
  for(const name of ['mousedown','mouseup','auxclick','dblclick','contextmenu'])
    window.addEventListener(name,e=>{if(drag || scenePoint(e)) consume(e);},true);
  window.addEventListener('mousemove',e=>{if(drag) consume(e); else guardHover(e);},true);
  window.addEventListener('blur',()=>{drag=null;fingers.reset();focused=false;roam?.stop();});
  const handledKeys=new Set(['ArrowLeft','ArrowRight','ArrowUp','ArrowDown','w','a','s','d','W','A','S','D','+','=','-','_','Home']);
  window.addEventListener('keydown',e=>{
    const workspace=document.getElementById('port-monitor')?.hdt;
    const flightKey=!e.ctrlKey&&!e.altKey&&!e.metaKey && /^(w|a|s|d|q|e)$/i.test(e.key);
    // Start flying from the current 3D eye on the first movement key.
    // Leave ordinary orbit/zoom untouched until a key is actually held.
    if(flightKey && workspace?.keyboardFly && roam && !roam.active && !settingsOpen() &&
       !e.target?.closest?.('input,textarea,select,[contenteditable],#web-agent,#web-agent-settings,#web-device-map,#port-monitor')) {
      consume(e);
      if(!e.repeat) roam.startFlight(e);
      return;
    }
    if(!focused || editing(e) || settingsOpen()) return;
    const hdt=document.getElementById('hdt');
    if(e.key==='Escape' && hdt?.querySelector('[data-tool=locate][aria-pressed=true],.hd-sheet:not([hidden])')) return;
    const box=hdt?.querySelector('.hd-box');
    if(box && e.key.startsWith('Arrow') && !box.classList.contains('hd-fold')) return;
    // Preserve browser shortcuts, and isolate all other keys from free flight.
    if((e.ctrlKey || e.metaKey || e.altKey) && !['+','=','-','_'].includes(e.key)) {e.stopImmediatePropagation();return;}
    if(roam?.active) {
      if(roam.key(e,true)) consume(e);
      else e.stopImmediatePropagation();
      return;
    }
    if(!handledKeys.has(e.key)){e.stopImmediatePropagation();return;}
    consume(e);const key=e.key.toLowerCase(),step=e.shiftKey?22:10;
    if(e.key==='Home') enqueue({action:'reset'});
    else if(['+','='].includes(key)) enqueue({zoom:.6});
    else if(['-','_'].includes(key)) enqueue({zoom:-.6});
    else enqueue({pan_x:['a','arrowleft'].includes(key)?step:['d','arrowright'].includes(key)?-step:0,
                  pan_y:['w','arrowup'].includes(key)?step:['s','arrowdown'].includes(key)?-step:0});
  },true);
  window.addEventListener('keyup',e=>{
    if(roam?.active) roam.key(e,false);
    if(focused && !editing(e)) e.stopImmediatePropagation();
  },true);
}
