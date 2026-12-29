// The Kit update loop integrates motion. The browser only sends held axes
// and newly accumulated look deltas, using the navigation request queue.
const axes = {
  w: ['forward',1], s: ['forward',-1], a: ['right',-1], d: ['right',1],
  arrowup: ['forward',1], arrowdown: ['forward',-1],
  arrowleft: ['right',-1], arrowright: ['right',1], q: ['up',-1], e: ['up',1]
};
const speeds = [.25,.5,1,2,4];
const clampAngle = n => Math.max(-180, Math.min(180, n));
const starts = op => op==='enter' || op==='goto';

export function installRoaming(card, schedule, focusVideo) {
  const panel = document.createElement('section');
  panel.id='port-roaming';
  panel.setAttribute('aria-label','港区漫游');
  panel.innerHTML=`
    <div class="roam-modes" role="group" aria-label="漫游模式">
      <strong>漫游</strong>
      <button type="button" data-mode="fly">自由飞行</button>
      <button type="button" data-mode="walk">步行巡检</button>
      <button type="button" data-mode="tour">自动巡航</button>
    </div>
    <div class="roam-controls" hidden>
      <div class="roam-actions">
        <label>速度<select aria-label="漫游速度倍率">
          ${speeds.map(n=>`<option value="${n}">${n}×</option>`).join('')}
        </select></label>
        <button type="button" data-op="stop">停住</button>
        <button type="button" data-op="home">回全景</button>
        <button type="button" data-op="exit">退出漫游</button>
      </div>
      <div class="roam-meter"></div>
      <div class="roam-help"></div>
      <div class="roam-pad" role="group" aria-label="按住移动，松开停止">
        <button type="button" data-move="w" aria-label="前进">↑</button>
        <button type="button" data-move="a" aria-label="左移">←</button>
        <button type="button" data-move="s" aria-label="后退">↓</button>
        <button type="button" data-move="d" aria-label="右移">→</button>
        <button type="button" data-move="e" aria-label="上升">升</button>
        <button type="button" data-move="q" aria-label="下降">降</button>
      </div>
    </div>
    <div class="roam-message" role="status" aria-live="polite"></div>`;
  card.querySelector(':scope > div').after(panel);
  const controls=panel.querySelector('.roam-controls');
  const meter=panel.querySelector('.roam-meter');
  const message=panel.querySelector('.roam-message');
  const help=panel.querySelector('.roam-help');
  const pad=panel.querySelector('.roam-pad');
  const touch=matchMedia('(any-pointer:coarse)').matches;
  let press=null;
  const select=panel.querySelector('select');
  const modes=panel.querySelectorAll('[data-mode]');
  const held=new Set();
  let mode='', lease='', pending=null, inFlight=null, speedIndex=2, yaw=0, pitch=0, rejection='';
  let dirty=false, boost=false, heartbeat=null, completeExit=null, exiting=null, rendered='';
  select.value='1';

  function render() {
    const switching=starts(pending?.op) || starts(inFlight?.op);
    const layout=[mode, switching, !!exiting].join('/');
    if(rendered===layout) return;
    rendered=layout;
    const changed=panel.hasAttribute('data-active')!==!!mode;
    controls.hidden=!mode;
    panel.toggleAttribute('data-active', !!mode);
    for(const button of modes) {
      button.setAttribute('aria-pressed',String(button.dataset.mode===mode));
      button.disabled=!!exiting || switching;
    }
    select.parentElement.hidden=mode==='tour';
    const hint=mode==='tour'?'空格停止巡航 · 拖动接管镜头':
      'WASD 移动 · 拖动转向'+(mode==='fly'?' · Q 降 E 升':'')+' · Shift 加速 · 滚轮调速';
    pad.hidden=!touch || switching || !!exiting || !['fly','walk'].includes(mode);
    pad.classList.toggle('roam-walk',mode==='walk');
    help.textContent=touch?(mode==='tour'?'点「停住」停止巡航，拖动画面接管镜头':'按住方向键移动，松开停止。单指拖动画面转向。'):
      hint+'\n双击地图飞往目标 · Home 全景 · Esc 退出';
    if(changed) window.dispatchEvent(new Event('smartport-roam-mode'));
  }

  function clearMotion() {
    press?.button.removeAttribute('aria-pressed');
    press=null;
    held.clear();
    boost=false;
    dirty=false;
    yaw=pitch=0;
  }
  function finish(text='') {
    clearTimeout(heartbeat);
    clearMotion();
    pending=inFlight=null;
    mode=lease=rejection='';
    meter.textContent='';
    message.textContent=text;
    completeExit?.();
    completeExit=exiting=null;
    render();
  }
  function pulse() {
    clearTimeout(heartbeat);
    if(!mode || !lease || exiting || document.hidden) return;
    const moving=held.size>0;
    heartbeat=setTimeout(()=>{
      if(!mode || !lease || exiting || document.hidden || pending || inFlight || dirty) return;
      if(held.size) dirty=true;
      else pending={op:'state'};
      schedule();
    }, moving?100:1000);
  }
  function enter(command) {
    if(card.hdt?.berthLocked || card.hdt?.replaying || exiting || starts(inFlight?.op) || starts(pending?.op)) return;
    clearMotion();
    clearTimeout(heartbeat);
    focusVideo();
    mode=command.mode || 'fly';
    meter.textContent='正在切换…';
    message.textContent=rejection='';
    pending={...command, speed:mode==='tour'?1:speeds[speedIndex]};
    render();
    schedule();
  }
  function exit(op='exit') {
    if(!mode) return Promise.resolve();
    if(exiting) return exiting;
    clearTimeout(heartbeat);
    clearMotion();
    if(!lease && !inFlight) {
      finish();
      return Promise.resolve();
    }
    exiting=new Promise(resolve=>{completeExit=resolve;});
    pending={op};
    render();
    schedule();
    return exiting;
  }
  function stop() {
    clearMotion();
    if(!mode || exiting || pending?.op==='stop' || inFlight?.op==='stop') return;
    if(!lease && !inFlight) return finish();
    pending={op:'stop'};
    schedule();
  }
  function adjustSpeed(direction) {
    if(mode==='tour' || !mode || exiting) return;
    speedIndex=Math.max(0,Math.min(speeds.length-1,speedIndex+direction));
    select.value=String(speeds[speedIndex]);
    // A zero-axis input would cancel a map flight. Send the new speed
    // with the next actual input instead.
    if(held.size) {dirty=true; schedule();}
  }
  function key(event,down) {
    const code=event.key.toLowerCase();
    if(!mode || exiting) return false;
    if(['escape','home',' ','+','=','_','-'].includes(code)) {
      if(down && !event.repeat) {
        if(code==='escape') exit();
        else if(code==='home') exit('home');
        else if(code===' ') stop();
        else adjustSpeed(['+','='].includes(code)?1:-1);
      }
      return true;
    }
    if(code==='shift') {
      if(held.size) {dirty=true; schedule();}
      return true;
    }
    if(!Object.hasOwn(axes,code)) return false;
    if(down && (event.repeat || (mode==='walk' && axes[code][0]==='up'))) return true;
    if(down) held.add(code);
    else if(!held.delete(code)) return false;
    if(!held.size) stop();
    else {dirty=true; schedule();}
    return true;
  }

  function take() {
    if(!mode || inFlight) return null;
    if(pending?.op==='state' && dirty) pending=null;
    const cmd=pending;
    pending=null;
    if(cmd) {
      inFlight={action:'roam',...cmd};
      if(!starts(cmd.op)) inFlight.lease=lease;
    } else if(dirty && lease) {
      const move={forward:0,right:0,up:0};
      for(const code of held) {
        const [axis,sign]=axes[code];
        move[axis]+=sign;
      }
      for(const axis of Object.keys(move)) move[axis]=Math.sign(move[axis]);
      inFlight={action:'roam',op:'input',lease,...move,boost,speed:speeds[speedIndex],yaw,pitch};
      dirty=false;
      yaw=pitch=0;
    }
    return inFlight;
  }
  function accept(command,state) {
    if(command!==inFlight) return false;
    inFlight=null;
    if(command.op==='exit' || command.op==='home') {
      finish();
      return true;
    }
    if(!state.active || (starts(command.op) && !state.lease)) {
      finish(state.label || '当前视角已切换');
      return false;
    }
    if(starts(command.op)) lease=state.lease;
    if(!exiting && !starts(pending?.op)) {
      if(state.mode) mode=state.mode;
      const status=[state.label,Number.isFinite(state.height_m)?'高度 '+state.height_m.toFixed(1)+' m':'',
                    Number.isFinite(state.speed_mps)?state.speed_mps.toFixed(1)+' m/s':''].filter(Boolean).join(' · ');
      if(meter.textContent!==status) meter.textContent=status;
      if(command.op==='input') rejection='';
      const warning=state.blocked?'前方受阻，请改变方向':rejection;
      if(message.textContent!==warning) message.textContent=warning;
      render();
      pulse();
    }
    return true;
  }
  for(const button of modes) button.onclick=()=>enter({op:'enter',mode:button.dataset.mode});
  pad.addEventListener('pointerdown',e=>{
    const button=e.target.closest('[data-move]');
    if(!button || e.button!==0 || press || pad.hidden || !lease) return;
    e.preventDefault();
    button.setPointerCapture(e.pointerId);
    press={id:e.pointerId,button};
    button.setAttribute('aria-pressed','true');
    key({key:button.dataset.move},true);
  });
  for(const type of ['pointerup','pointercancel','lostpointercapture']) pad.addEventListener(type,e=>{
    if(press?.id!==e.pointerId) return;
    const {button}=press;
    press=null;
    button.removeAttribute('aria-pressed');
    key({key:button.dataset.move},false);
  });
  pad.addEventListener('contextmenu',e=>e.preventDefault());
  for(const button of panel.querySelectorAll('[data-op]')) button.onclick=()=>{
    focusVideo();
    if(button.dataset.op==='stop') stop();
    else exit(button.dataset.op);
  };
  select.onchange=()=>{
    speedIndex=speeds.indexOf(Number(select.value));
    focusVideo();
    adjustSpeed(0);
  };
  document.addEventListener('visibilitychange',()=>document.hidden?stop():pulse());
  window.addEventListener('pagehide',stop);
  document.addEventListener('focusin',e=>{
    if(held.size && e.target.id!=='remote-video') stop();
  });
  render();
  return {
    get active(){return !!mode;},
    get pending(){return !!pending || (dirty && !!lease);},
    take,accept,exit,stop,adjustSpeed,
    failed(command,error) {
      if(command!==inFlight) return;
      // A rejected destination (e.g. no walkable surface) leaves the
      // previous camera in control. Stop it using its original lease.
      if(starts(command.op) && lease && error.status===400) {
        inFlight=null;
        rejection=error.message;
        stop();
        return;
      }
      finish(error.name==='TimeoutError'?'漫游连接超时，请重试':error.message);
    },
    disconnect() { finish(); panel.hidden=true; },
    connect() {panel.hidden=false;},
    goto(target) {enter({op:'goto',...target});},
    startFlight(event) {
      enter({op:'enter',mode:'fly'});
      boost=!!event.shiftKey;
      if(mode==='fly') key(event,true);
    },
    releaseKeys() {if(held.size) stop();},
    key(event,down) {
      boost=event.key==='Shift'?down:!!event.shiftKey;
      return key(event,down);
    },
    look(dx,dy) {
      if(exiting) return;
      yaw=clampAngle(yaw+dx);
      pitch=clampAngle(pitch+dy);
      dirty=true;
      schedule();
    }
  };
}
