// The browser sends one current orbit target at a time. Kit owns the camera,
// geometry, lighting and pin projections in an isolated, view-only scene.
const $ = id => document.getElementById(id);
const stage = $('stage'), frame = $('frame'), markers = $('markers');
const clamp = (n, min, max) => Math.min(max, Math.max(n, min));
const wrap = a => ((a % 360) + 540) % 360 - 180;
const kinds = {lidar3d:'三维激光雷达', lidar2d:'二维激光雷达', camera:'摄像头', rtk:'卫星定位', imu:'惯性测量', microphone:'拾音器'};
const camera = {focus:'overview', zoom:1, soft:false};
const DEVICE_EXIT_ZOOM = .60, WHEEL_QUIET_MS = 220;
let ignoreWheelOutUntil = 0;
let view, regions=[], devices=[], current, region, members=[], pins={}, hiddenAt=0;
let dirty = 0, rendered = -1, timer, busy = false, stopped = false, labels = true;
let rotating=false, momentum=0, lastStep=performance.now(), lastInput=0;
const pointers = new Map();

function node(tag, text, className) {
  const el = document.createElement(tag);
  if (text) el.textContent = text;
  if (className) el.className = className;
  return el;
}
function pressed(id, state) {
  $(id).setAttribute('aria-pressed', String(state));
}
function menu(open) {
  $('browse').setAttribute('aria-expanded', String(open));
  $('menu').hidden = !open;
}
function count(id) {
  return devices.filter(d => d.region === id).length;
}
function highlight(id, state) {
  for (const el of document.querySelectorAll('[data-point]')) {
    if (el.dataset.point === id) el.classList.toggle('highlight', state);
  }
}
function action(item, className) {
  const button = node('button', '', className);
  button.dataset.point = item.id;
  button.title = item.region ? item.id + ' · ' + item.name : item.name;
  button.setAttribute('aria-label', button.title);
  button.onclick = () => select(item.id);
  button.onpointerenter = () => highlight(item.id, true);
  button.onpointerleave = () => highlight(item.id, false);
  return button;
}
function catalogue(data) {
  regions = data.regions;
  devices = data.devices;
  $('port').hidden = !data.admin;
  $('source').textContent = 'HIT 方案 · ' + devices.length + ' 个点位示意';
  $('menu').replaceChildren();
  for (const item of [{id:'overview', name:'查看整机'}, ...regions]) {
    const btn = action(item);
    btn.append(item.name, node('small', (item.id === 'overview' ? devices.length : count(item.id)) + ' 台'));
    $('menu').append(btn);
  }
}
function panel() {
  current = devices.find(d => d.id === camera.focus);
  region = regions.find(r => r.id === (current?.region || camera.focus));
  members = devices.filter(d => d.region === region?.id);
  document.body.classList.toggle('inspecting', !!region);
  $('back').hidden = $('panel').hidden = !region;
  $('labels').hidden = !!current;
  $('solo').hidden = !current;
  if (!current) delete camera.solo;
  pressed('solo',!!camera.solo);
  $('paging').hidden = !current || members.length < 2;
  const details = $('details'), list = $('list');
  list.replaceChildren();
  details.replaceChildren();
  if (!region) return;
  $('back').querySelector('span').textContent = current ? region.name : '整机';
  const title = current ? current.id + '　' + kinds[current.kind] : 'RTG 220　/　' + members.length + ' 台设备';
  details.append(node('div', title, 'kicker'), node('h1', (current || region).name),
                 node('p', (current || region).description));
  if (current) {
    const specs = node('dl');
    specs.append(node('dt','设备型号'), node('dd',current.model), node('dt', '安装位置'), node('dd', current.location));
    details.append(specs, node('p','HIT 设计点位与外形示意。左右以从电气房望向动力房为准。','note'));
    $('paging').querySelector('span').textContent = region.name + '　' + (members.indexOf(current)+1) + ' / ' + members.length;
  } else {
    for (const item of members) {
      const btn = action(item);
      btn.innerHTML = '<span class="code"></span><span></span><svg><use href="#right"/></svg>';
      btn.children[0].textContent = item.id;
      btn.children[1].textContent = item.name;
      list.append(btn);
    }
  }
  details.scrollTop = list.scrollTop = 0;
}
function auto(on) {
  rotating = on;
  pressed('rotate', on);
  momentum = 0;
}
function reset() {
  auto(false);
  ignoreWheelOutUntil = 0;
  delete camera.yaw;
  delete camera.pitch;
  camera.zoom = 1;
  change();
}
function select(id) {
  if (!regions.length) return;
  menu(false);
  camera.focus = id;
  pins = {};
  markers.replaceChildren();
  panel();
  reset();
}
function back() {
  if (!$('menu').hidden) menu(false);
  else select(current ? region.id : 'overview');
}
function step(offset) {
  if (current) select(members[(members.indexOf(current)+offset+members.length) % members.length].id);
}
function fit() {
  const aspect = stage.clientWidth / stage.clientHeight;
  const minAspect = current ? 1.04 : region ? 1.65 : 1.26;
  const clearance = region ? 1 : Math.min(1, (document.querySelector('.dock').getBoundingClientRect().top/stage.clientHeight-.51)/.36);
  return clamp(Math.min(aspect / minAspect, Math.min(1, (16/9) / aspect)*clearance), .25, 1);
}

// Project through the exact centred crop created by object-fit: cover.
// Each dot stays on its USD target. Only the ends of the leaders move
// to separate neighbours such as a camera and a LiDAR on the same bracket.
function placeMarkers() {
  markers.replaceChildren();
  const w=stage.clientWidth, h=stage.clientHeight;
  const vw=Math.max(w, h*16/9), vh=vw*9/16;
  const points = Object.entries(pins).map(([id,[u,v]]) => ({
    item:(region ? members : regions).find(i => i.id === id),
    x:Math.round(w/2 + (u-.5)*vw), y:Math.round(h/2 + (v-.5)*vh)
  })).filter(p => p.item && p.x > 8 && p.x < w-8 && p.y > 8 && p.y < h-8);
  const top = Math.min(h*.23, document.querySelector('header').getBoundingClientRect().bottom + 24);
  const bottom = Math.max(top+40,document.querySelector('.dock').getBoundingClientRect().top - 25);
  const occupied = [];
  const left = new Set(points.slice().sort((a,b) => a.x-b.x).slice(0,Math.floor(points.length/2)));
  points.sort((a,b) => a.y-b.y);
  for (const point of points) {
    const {item,x,y} = point;
    const pin = node('div','',region ? 'pin point' : 'pin');
    pin.dataset.point = item.id;
    pin.style.left = x + 'px';
    pin.style.top = y + 'px';
    const tag = action(item,'tag');
    const dot = action(item,'dot');
    dot.tabIndex = -1;
    tag.textContent = region ? item.id : item.name;
    if (!region) {
      tag.append(node('small',String(count(item.id)).padStart(2,'0')));
      tag.insertAdjacentHTML('beforeend','<svg><use href="#right"/></svg>');
    }
    pin.innerHTML='<svg aria-hidden="true"><path/><circle r="3"/></svg>';
    pin.append(dot, tag);
    markers.append(pin);
    const tw=tag.offsetWidth, th=tag.offsetHeight;
    const side = (region ? x < w/2 : left.has(point)) ? -1 : 1;
    let best, score = Infinity;
    const gap = region ? 42 : 53;
    const base = region ? x + side*clamp(w*.079,50,110) : w*(side<0 ? .216 : .784);
    const shift = region ? (y>h*.7 ? -44 : y<h*.4 ? 44 : -38) : clamp((y/h-.56)*150,-64,24);
    for (let i=0; i<13; i++) {
      const ty=clamp(y + shift + (i%2 ? -1 : 1)*Math.ceil(i/2)*gap,top,bottom);
      for (const [ref,direction] of [[base,side],[x-side*70,-side],[x+side*145,side]]) {
        const tx=clamp(ref + direction*tw/2,tw/2+10,w-tw/2-10);
        const collide=occupied.some(b => Math.abs(b.x-tx)<(tw+b.width)/2+9 && Math.abs(b.y-ty)<th+7);
        const crowded=occupied.some(b => Math.abs(b.x-tx)<tw+90 && Math.abs(b.y-ty)<th+5);
        const covers=points.some(p => Math.abs(p.x-tx)<tw/2+13 && Math.abs(p.y-ty)<th/2+12);
        const cost=(collide?10000:0)+(covers?1000:0)+(crowded?90:0)+Math.abs(ty-y-shift)+Math.abs(ref-base)*.85;
        if (cost<score) {
          best={x:tx,y:ty,width:tw};
          score=cost;
        }
      }
    }
    if (score>=10000) {
      tag.remove(); // The projected dot and scrollable register remain selectable.
      continue;
    }
    occupied.push(best);
    const dx=best.x-x, dy=best.y-y;
    tag.style.left=(dx-tw/2)+'px';
    tag.style.top=(dy-th/2)+'px';
    const end=dx-Math.sign(dx)*(tw/2+5);
    const bend=end-Math.sign(end)*Math.min(Math.abs(end)*.4,32);
    pin.querySelector('path').setAttribute('d','M0 0L'+bend+' '+dy+'H'+end);
  }
  markers.classList.remove('moving');
}

function schedule(ms) {
  clearTimeout(timer);
  if (!stopped && !busy && !document.hidden) timer = setTimeout(sync,ms);
}
function change() {
  dirty++;
  markers.classList.add('moving');
  if (!busy) schedule(0);
}
function disconnected(message) {
  stopped=true;
  clearTimeout(timer);
  auto(false);
  document.body.classList.remove('ready');
  $('loading').hidden=false;
  $('reconnect').hidden=false;
  document.querySelector('.spinner').hidden=true;
  $('message').textContent=message;
  markers.replaceChildren();
}
async function sync() {
  if (busy || stopped || document.hidden) return;
  const revision = dirty;
  busy=true;
  let delay=100;
  try {
    const response=await fetch('/api/product/view',{
      method:'POST', headers:{'Content-Type':'application/json'},
      body:JSON.stringify({...camera, fit:fit(), view}), signal:AbortSignal.timeout(45000)
    });
    if (response.status===401 || response.redirected) {
      location.replace('/login');
      return;
    }
    const data=await response.json();
    if (response.status===410 && hiddenAt && !document.hidden) {
      // The server freed the GPU while this tab was in the background.
      // Reopen at the same device and camera pose.
      view=undefined;
      hiddenAt=0;
      frame.removeAttribute('src');
      document.body.classList.remove('ready');
      $('loading').hidden=false;
      markers.classList.add('moving');
      return;
    }
    if (!response.ok) {
      disconnected(data.detail || '展示视口暂不可用');
      return;
    }
    if (!document.hidden) hiddenAt=0;
    if (!view) {
      view=data.view;
      catalogue(data);
      panel();
      frame.src='/api/product/stream?view='+encodeURIComponent(view);
    }
    if (revision===dirty) {
      camera.yaw=data.yaw;
      camera.pitch=data.pitch;
      if (data.ready && frame.naturalWidth) {
        document.body.classList.add('ready');
        $('loading').hidden=true;
        if (data.settled) {
          if (rendered !== revision) {
            pins=data.pins;
            rendered=revision;
            placeMarkers();
          }
          delay=2000;
        }
      }
    }
  } catch {
    disconnected('未能连接 Omniverse 视口');
  } finally {
    busy=false;
    schedule(revision===dirty ? delay : 0);
  }
}
frame.onerror=() => {
  if (view && !document.hidden && !hiddenAt) disconnected('画面连接已中断');
};
function release() {
  clearTimeout(timer);
  if (view) navigator.sendBeacon('/api/product/view',JSON.stringify({view,release:true}));
  view=undefined;
  frame.removeAttribute('src');
}
window.addEventListener('pagehide',release);
window.addEventListener('pageshow',event => { if (event.persisted) location.reload(); });
document.addEventListener('visibilitychange',() => {
  if (document.hidden) {
    hiddenAt=Date.now();
    auto(false);
    clearTimeout(timer);
  } else {
    if (Date.now()-hiddenAt<8000) hiddenAt=0;
    rendered=-1;
    schedule(0);
  }
});
$('reconnect').onclick=() => location.reload();

function orbit(dx,dy) {
  if (camera.yaw===undefined) return;
  camera.yaw=wrap(camera.yaw - dx);
  camera.pitch=clamp(camera.pitch + dy,-78,82);
  change();
}
function zoom(factor) {
  auto(false);
  camera.zoom=clamp(camera.zoom*factor,.55,3.5);
  change();
}
function separation() {
  const [a,b]=pointers.values();
  return Math.max(1,Math.hypot(a.x-b.x,a.y-b.y));
}
stage.addEventListener('pointerdown',event => {
  if (event.button!==0 || event.target.closest('button, nav, .dock') || !view) return;
  menu(false);
  auto(false);
  stage.setPointerCapture(event.pointerId);
  pointers.set(event.pointerId,{x:event.clientX,y:event.clientY});
  lastInput=performance.now();
  stage.classList.add('dragging');
});
stage.addEventListener('pointermove',event => {
  const prev=pointers.get(event.pointerId);
  if (!prev) return;
  const old=pointers.size===2 ? separation() : 0;
  pointers.set(event.pointerId,{x:event.clientX,y:event.clientY});
  if (old) return zoom(separation()/old);
  const dx=(event.clientX-prev.x)*220/stage.clientWidth;
  const dy=(event.clientY-prev.y)*110/stage.clientHeight;
  const now=performance.now();
  momentum=clamp(momentum*.55+.45*dx/Math.max(8,now-lastInput),-.28,.28);
  lastInput=now;
  orbit(dx,dy);
});
function endDrag(event) {
  if (!pointers.delete(event.pointerId) || pointers.size) return;
  if (performance.now()-lastInput>80 || event.type==='pointercancel') momentum=0;
  stage.classList.remove('dragging');
}
for (const name of ['pointerup','pointercancel','lostpointercapture']) stage.addEventListener(name,endDrag);
stage.addEventListener('wheel',event => {
  if (event.target.closest('nav')) return;
  event.preventDefault();
  if (!event.deltaY) return;
  const now=performance.now();
  // Consume the rest of the same scroll gesture at the subsystem preset.
  if (event.deltaY>0 && now<ignoreWheelOutUntil) {
    ignoreWheelOutUntil=now+WHEEL_QUIET_MS;
    return;
  }
  ignoreWheelOutUntil=0;
  const delta=event.deltaY*(event.deltaMode===1 ? 16 : 1);
  const factor=Math.exp(clamp(-delta*.0015,-.36,.36));
  if (current && delta>0 && camera.zoom*factor<=DEVICE_EXIT_ZOOM) {
    select(current.region);
    ignoreWheelOutUntil=now+WHEEL_QUIET_MS;
    return;
  }
  zoom(factor);
},{passive:false});
stage.addEventListener('dblclick',event => { if (event.target===stage) reset(); });
function animate(now) {
  const elapsed=Math.min(80,now-lastStep);
  if (now-lastStep>=32) {
    lastStep=now;
    if (!pointers.size && !document.hidden) {
      if (rotating) orbit(-.009*elapsed,0);
      else if (Math.abs(momentum)>.005) {
        momentum*=Math.exp(-elapsed/155);
        orbit(elapsed*momentum,0);
      }
    }
  }
  requestAnimationFrame(animate);
}
$('rotate').onclick=() => auto(!rotating);
$('solo').onclick=() => {
  camera.solo=!camera.solo;
  pressed('solo',camera.solo);
  change();
};
$('labels').onclick=() => {
  labels=!labels;
  pressed('labels',labels);
  markers.hidden=!labels;
  if (labels && rendered===dirty) placeMarkers();
};
$('light').onclick=() => {
  camera.soft=!camera.soft;
  pressed('light',camera.soft);
  change();
};
$('browse').onclick=() => menu($('menu').hidden);
$('back').onclick=$('dismiss').onclick=back;
$('overview').onclick=() => select('overview');
$('home').onclick=reset;
$('previous').onclick=() => step(-1);
$('next').onclick=() => step(1);
$('plusBtn').onclick=() => zoom(1.2);
$('minusBtn').onclick=() => zoom(1/1.2);
$('fullscreen').hidden=!document.fullscreenEnabled;
$('fullscreen').onclick=async () => {
  if (document.fullscreenElement) await document.exitFullscreen();
  else await document.documentElement.requestFullscreen();
};
document.addEventListener('keydown',event => {
  if (event.altKey || event.ctrlKey || event.metaKey) return;
  if (event.key==='Escape') back();
  if (event.key==='Home') reset();
  if (event.key==='+' || event.key==='=') zoom(1.2);
  if (event.key==='-') zoom(1/1.2);
  if (event.key.startsWith('Arrow') && !event.target.closest('nav,aside')) {
    auto(false);
    const dir=event.key.slice(5);
    orbit(dir==='Right'?10:dir==='Left'?-10:0,dir==='Up'?6:dir==='Down'?-6:0);
  }
});
new ResizeObserver(change).observe(stage);
requestAnimationFrame(animate);
schedule(0);
