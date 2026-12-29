import {touchPair} from './smartport-touch.js?v=1';
const clamp = (value, min, max) => Math.max(min, Math.min(max, value));

export function bindMapControls(map, zoomScene, roaming=()=>false) {
  const canvas = map.querySelector('.map-canvas');
  const layer = map.querySelector('.map-layer');
  const compass = map.querySelector('.map-compass');
  const focus = map.querySelector('.map-focus');
  const followButton = map.querySelector('.map-follow');
  const minusButton = map.querySelector('.map-minus'), plusButton = map.querySelector('.map-plus');
  const zoomHint = map.querySelector('.map-zoom-hint');
  let heading = 0, headingTime = -Infinity, camera = null, follow = true;
  let widthM = 1, heightM = 1, bounds = null, labels = [];
  let zoom = 1, panX = 0, panY = 0, drag = null, dragged = false;
  let frame = null;

  function draw() {
    const w = canvas.clientWidth, h = canvas.clientHeight;
    if(!w || !h) return;
    const angle = follow ? heading * Math.PI / 180 : 0;
    const cos = Math.cos(angle), sin = Math.sin(angle);
    const activeCamera = follow && bounds && camera;
    // Leave a little depth at shallow angles so every pitch step stays visible
    // and the parking and yard polygons are still easy to pick.
    const tilt = activeCamera ? .18 + .82 * Math.sin(clamp(camera.pitch_deg, 0, 90) * Math.PI / 180) : 1;
    const extentX = widthM * Math.abs(cos) + heightM * Math.abs(sin);
    const extentY = (widthM * Math.abs(sin) + heightM * Math.abs(cos)) * tilt;
    const inset = 12;
    const overviewScale = Math.min(Math.max(1, w - 2 * inset) / extentX, Math.max(1, h - 2 * inset) / extentY);
    // Keep some surrounding context at a close zoom and the whole port in
    // reach from the initial overview. Distances stay proportional in between.
    const scale = activeCamera
      ? clamp(.82 * Math.min(w / camera.span_m[0], h / camera.span_m[1]), .65 * overviewScale, 30 * overviewScale)
      : overviewScale;
    // Keep the layer dimensions stable during an orbit so only the transform
    // changes for the basemap, hit regions and device dots.
    const layoutScale = Math.min(w / widthM, h / heightM);
    const width = widthM * layoutScale, height = heightM * layoutScale;
    const magnification = scale * zoom / layoutScale;
    const a = cos * magnification, b = sin * tilt * magnification;
    const c = -sin * magnification, d = cos * tilt * magnification;
    let focusX = 0, focusY = 0, aimX = 0, aimY = 0;
    if(activeCamera) {
      const dx = width * ((camera.center.longitude - bounds.sw.longitude) / (bounds.ne.longitude - bounds.sw.longitude) - .5);
      const dy = height * ((bounds.ne.latitude - camera.center.latitude) / (bounds.ne.latitude - bounds.sw.latitude) - .5);
      const limitX = Math.max(0, (extentX * scale - w) / 2 + inset);
      const limitY = Math.max(0, (extentY * scale - h) / 2 + inset);
      aimX = a * dx + c * dy;
      aimY = b * dx + d * dy;
      focusX = -clamp(aimX / zoom, -limitX, limitX) * zoom;
      focusY = -clamp(aimY / zoom, -limitY, limitY) * zoom;
    }
    // Constrain independent map panning far enough to keep the port reachable.
    const visibleX = extentX * scale * zoom, visibleY = extentY * scale * zoom;
    const limitX = (w + visibleX) / 2 - Math.min(w, visibleX) * .6;
    const limitY = (h + visibleY) / 2 - Math.min(h, visibleY) * .6;
    panX = clamp(focusX + panX, -limitX, limitX) - focusX;
    panY = clamp(focusY + panY, -limitY, limitY) - focusY;
    const tx = focusX + panX, ty = focusY + panY;
    Object.assign(layer.style, {
      width: `${width}px`, height: `${height}px`,
      transform: `translate(-50%, -50%) matrix(${a}, ${b}, ${c}, ${d}, ${tx}, ${ty})`,
    });
    const det = a * d - b * c;
    layer.style.setProperty('--map-marker-transform', `matrix(${d / det}, ${-b / det}, ${-c / det}, ${a / det}, 0, 0)`);
    const northAngle = Math.atan2(-c, d);
    compass.style.transform = `rotate(${northAngle}rad)`;
    focus.hidden = !activeCamera;
    focus.style.transform = `translate(-50%, -50%) translate(${aimX + tx}px, ${aimY + ty}px)`;
    // Project labels to screen pixels without scaling the text's own layer.
    // These positions use the same geometry as the map's hit regions.
    const occupied = [];
    for(const {element, x, y, offsetX = 0} of labels) {
      const dx = (x - .5) * width, dy = (y - .5) * height;
      const cx = Math.round(w / 2 + a * dx + c * dy + tx + offsetX);
      const cy = Math.round(h / 2 + b * dx + d * dy + ty);
      element.hidden = cx < 0 || cy < 0 || cx > w || cy > h;
      if(element.hidden) continue;
      element.style.left = `${cx}px`;
      element.style.top = `${cy}px`;
      const crowded = occupied.some(([px, py]) => Math.abs(cx - px) < 25 && Math.abs(cy - py) < 14);
      element.classList.toggle('crowded', crowded);
      if(!crowded) occupied.push([cx, cy]);
    }
  }

  function scheduleDraw() {
    if(map.hidden || frame !== null) return;
    frame = requestAnimationFrame(() => {
      frame = null;
      draw();
    });
  }

  function setCamera({map_heading_deg: degrees, map_heading_time: time, map_camera: next}) {
    if(!Number.isFinite(degrees) || !Number.isFinite(time) || time < headingTime) return;
    headingTime = time;
    const valid = next && Number.isFinite(next.center?.longitude) && Number.isFinite(next.center?.latitude) &&
      Number.isFinite(next.pitch_deg) && next.span_m?.length === 2 &&
      next.span_m.every(value => Number.isFinite(value) && value > 0);
    const changed = heading !== degrees || (valid && (
      camera?.center.longitude !== next.center.longitude || camera.center.latitude !== next.center.latitude ||
      camera.pitch_deg !== next.pitch_deg || camera.span_m[0] !== next.span_m[0] || camera.span_m[1] !== next.span_m[1]));
    heading = degrees;
    if(valid) camera = next;
    if(changed && follow) {
      if(!drag) {zoom = 1; panX = 0; panY = 0;}
      scheduleDraw();
    }
  }

  function zoomAt(factor, x=0, y=0) {
    const next = clamp(zoom * factor, .55, map.classList.contains('production') ? 32 : 6);
    panX = x + (panX - x) * next / zoom;
    panY = y + (panY - y) * next / zoom;
    zoom = next;
    scheduleDraw();
  }
  function updateZoomHint() {
    const touch=matchMedia('(pointer:coarse)').matches;
    const linked = follow && zoomScene && !roaming() && !touch;
    const target = linked ? '主视角' : '地图';
    zoomHint.textContent = touch?'双指缩放地图':linked ? '滚轮同步缩放' : '滚轮缩放地图';
    canvas.title = touch?'双指缩放地图':linked ? '滚轮缩放主视角，Shift＋滚轮只缩放地图' : '滚轮缩放地图';
    canvas.setAttribute('aria-label', `港区设备地图，${canvas.title}，拖动平移地图`);
    plusButton.setAttribute('aria-label', `放大${target}`);
    minusButton.setAttribute('aria-label', `缩小${target}`);
  }
  function zoomWithButton(direction) {
    if(follow && zoomScene && !roaming() && !matchMedia('(pointer:coarse)').matches) zoomScene(-60 * direction);
    else zoomAt(1.15 ** direction);
  }
  plusButton.onclick = () => zoomWithButton(1);
  minusButton.onclick = () => zoomWithButton(-1);
  updateZoomHint();
  window.addEventListener('smartport-roam-mode',updateZoomHint);
  function setFollow(enabled) {
    follow = enabled;
    zoom = 1; panX = 0; panY = 0;
    followButton.setAttribute('aria-pressed', String(follow));
    followButton.textContent = follow ? '跟随主视角' : '港区总览';
    updateZoomHint();
    scheduleDraw();
  }
  followButton.onclick = () => setFollow(!follow);
  new ResizeObserver(scheduleDraw).observe(canvas);
  canvas.addEventListener('wheel', event => {
    event.preventDefault(); event.stopPropagation();
    const rect = canvas.getBoundingClientRect();
    const pixels = event.deltaY * (event.deltaMode === 1 ? 16 : event.deltaMode === 2 ? rect.height : 1);
    if(follow && zoomScene && !roaming() && !event.shiftKey) zoomScene(pixels);
    else zoomAt(Math.exp(-clamp(pixels, -120, 120) * .0012),
      event.clientX - rect.left - rect.width / 2, event.clientY - rect.top - rect.height / 2);
  }, {passive:false});
  const fingers=touchPair(({x,y,dx,dy,scale})=>{
    const r=canvas.getBoundingClientRect();
    panX+=dx;panY+=dy;
    zoomAt(scale,x-r.left-r.width/2,y-r.top-r.height/2);
  });
  canvas.addEventListener('pointerdown', event => {
    if(event.button !== 0) return;
    if(fingers.down(event)) {
      event.target.setPointerCapture(event.pointerId);
      event.stopPropagation();
      drag=null;dragged=true;
      canvas.classList.remove('panning');
      return;
    }
    if(drag) return;
    dragged = false;
    drag = {id:event.pointerId, x:event.clientX, y:event.clientY, panX, panY};
    // Capture on the original target so a stationary press still clicks its yard.
    event.target.setPointerCapture(event.pointerId);
    event.stopPropagation();
  });
  canvas.addEventListener('pointermove', event => {
    if(fingers.move(event)) return event.stopPropagation();
    if(!drag || event.pointerId !== drag.id) return;
    const dx = event.clientX - drag.x, dy = event.clientY - drag.y;
    if(!dragged && Math.hypot(dx, dy) < (event.pointerType==='touch'?9:4)) return;
    dragged = true; canvas.classList.add('panning');
    panX = drag.panX + dx; panY = drag.panY + dy;
    scheduleDraw(); event.stopPropagation();
  });
  for(const name of ['pointerup', 'pointercancel', 'lostpointercapture'])
    canvas.addEventListener(name, event => {
      fingers.end(event);
      if(drag?.id === event.pointerId) {drag = null; canvas.classList.remove('panning');}
    });
  canvas.addEventListener('click', event => {
    if(dragged && event.detail) {event.preventDefault(); event.stopImmediatePropagation();}
  }, true);
  window.addEventListener('blur',()=>{fingers.reset();drag=null;canvas.classList.remove('panning');});
  for(const name of ['mousedown', 'mousemove', 'mouseup', 'dblclick'])
    canvas.addEventListener(name, event => event.stopPropagation());

  return {
    setCamera,
    draw: scheduleDraw,
    setLayout(layout, regionLabels) {
      if(!bounds && layout.production) setFollow(false);
      widthM = layout.size_m?.width || layout.aspect_ratio || 1;
      heightM = layout.size_m?.height || 1;
      bounds = layout.bounds;
      labels = regionLabels;
      scheduleDraw();
    },
  };
}
