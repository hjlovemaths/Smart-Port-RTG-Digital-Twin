import {bindMapControls} from './smartport-map-controls.js?v=4';

const svgNamespace = 'http://www.w3.org/2000/svg';

function coordinates(position) {
  return [
    {label:'经度', value:`${position.longitude.toFixed(6)}°`},
    {label:'纬度', value:`${position.latitude.toFixed(6)}°`},
  ];
}

export function createSceneInspector(api, zoomScene) {
  const panel = document.createElement('aside');
  panel.id = 'web-container-info';
  panel.hidden = true;
  panel.setAttribute('aria-labelledby','web-container-title');
  panel.innerHTML = '<h2 id="web-container-title"></h2><dl></dl><small hidden></small>';
  const title = panel.querySelector('h2'), fields = panel.querySelector('dl'), basis = panel.querySelector('small');

  const toggle = document.createElement('button');
  toggle.id = 'web-device-map-toggle';
  toggle.type = 'button';
  toggle.textContent = '设备地图';
  toggle.setAttribute('aria-controls','web-device-map');
  toggle.setAttribute('aria-expanded','false');
  const map = document.createElement('aside');
  map.id = 'web-device-map';
  map.hidden = true;
  map.setAttribute('aria-labelledby','web-device-map-title');
  map.innerHTML = `
    <h2 id="web-device-map-title">港区设备地图</h2>
    <p class="map-datum">点击堆场或停车场定位</p>
    <div class="map-tools">
      <button type="button" class="map-follow" aria-pressed="true" title="切换跟随主视角或北向港区总览">跟随主视角</button>
      <span class="map-zoom-hint"></span>
      <button type="button" class="map-minus" aria-label="缩小地图">−</button>
      <button type="button" class="map-plus" aria-label="放大地图">＋</button>
    </div>
    <div class="map-canvas" aria-label="港区设备地图，滚轮缩放，拖动平移">
      <div class="map-layer">
        <svg class="map-basemap" viewBox="0 0 10000 10000" preserveAspectRatio="none" aria-hidden="true"></svg>
      </div>
      <div class="map-labels" aria-hidden="true"></div>
      <span class="map-focus" title="主视角中心" hidden></span>
      <span class="map-north" title="地理北向">北 <b class="map-compass">↑</b></span>
    </div>
    <div class="map-legend"><span data-kind="sts">STS</span><span data-kind="rtg">RTG</span><span data-kind="truck">集卡</span></div>
    <select aria-label="选择地图设备"><option value="">选择设备</option></select>
    <output aria-live="polite"></output>`;
  document.body.append(panel,toggle,map);

  const layer = map.querySelector('.map-layer'), selection = map.querySelector('select'), status = map.querySelector('output');
  const basemap = map.querySelector('.map-basemap');
  const labelLayer = map.querySelector('.map-labels');
  const controls = bindMapControls(map, zoomScene);
  const dots = new Map();
  const yards = new Map();
  let activeYard = null;
  let state = null, activeId = null, picking = null, polling = false, timer = null, lastPanel = '';
  let pendingView = null, switching = false, viewError = '', mapError = '';
  let layoutSignature = '', basemapError = '', basemapUrl = '';

  function updateStatus() {
    status.textContent = viewError || mapError || basemapError;
  }

  async function renderBasemap(url = '') {
    if(url === basemapUrl) return;
    basemapUrl = url;
    basemap.replaceChildren();
    basemapError = '';
    if(!url) return;
    try {
      const response = await fetch(url);
      if(!response.ok) throw new Error('港区底图暂不可用');
      const {layers} = await response.json();
      if(basemapUrl !== url) return;
      basemap.replaceChildren(...layers.map(({kind, path}) => {
        const shape = document.createElementNS(svgNamespace, 'path');
        shape.dataset.kind = kind;
        shape.setAttribute('d', path);
        return shape;
      }));
    } catch {
      if(basemapUrl === url) {
        basemapUrl = '';
        basemapError = '港区底图暂不可用';
      }
    }
    updateStatus();
  }

  async function switchView() {
    if(switching || !pendingView) return;
    const target = pendingView;
    pendingView = null;
    switching = true;
    try {
      const response = await fetch(`${api}/device-view`,{
        method:'POST',headers:{'Content-Type':'application/json'},body:JSON.stringify(target),
      });
      if(!response.ok) {
        const {detail} = await response.json();
        throw new Error(detail || '地图视角切换失败');
      }
      controls.setCamera(await response.json());
    } catch(error) {
      if(target.id === activeId || target.yard_id === activeYard) viewError = error.message;
    } finally {
      switching = false;
      updateStatus();
      if(pendingView) switchView();
    }
  }

  function showPanel(name, rows, note = '') {
    const signature = JSON.stringify([name,rows,note]);
    if(lastPanel !== signature) {
      title.textContent = name;
      fields.replaceChildren(...rows.flatMap(({label,value}) => {
        const dt = document.createElement('dt'), dd = document.createElement('dd');
        dt.textContent = label;
        dd.textContent = value;
        return [dt,dd];
      }));
      basis.textContent = note;
      basis.hidden = !note;
      lastPanel = signature;
    }
    panel.hidden = false;
  }

  function showDevice(device) {
    const rows = coordinates(device.position);
    if (typeof device.container_on_vehicle === 'string') {
      rows.push({label:'载箱', value:device.container_on_vehicle || '空载'});
    }
    if(device.kind !== 'truck' && device.operating_mode !== 'static') {
      for(const [axis,label] of [['gantry','大车位置'],['trolley','小车位置'],['hoist','吊具位置']]) {
        const value = device.axes[axis];
        rows.push({label,value:Number.isFinite(value) ? `${value.toFixed(2)} m` : '—'});
      }
    }
    showPanel(device.name, rows, ['演示地图坐标',device.axis_basis].filter(Boolean).join(' · '));
  }

  function markSelection() {
    for(const [id,dot] of dots) dot.setAttribute('aria-pressed',String(id === activeId));
    for(const [id,{area,label}] of yards) {
      area.setAttribute('aria-pressed',String(id === activeYard));
      label.classList.toggle('selected', id === activeYard);
    }
    selection.value = activeId ?? '';
  }

  function setMapOpen(open) {
    map.hidden = !open;
    toggle.setAttribute('aria-expanded',String(open));
    if(open) {controls.draw();refresh();}
  }

  function selectDevice(device, focusCamera = false) {
    if(!device) return;
    activeId = device.id;
    showDevice(device);
    markSelection();
    setMapOpen(true);
    if(focusCamera) {
      pendingView = {id:device.id};
      switchView();
    }
  }

  function dismiss() {
    picking?.abort();
    picking = null;
    activeId = null;
    activeYard = null;
    panel.hidden = true;
    viewError = '';
    updateStatus();
    markSelection();
  }

  function plot(position,bounds) {
    return {
      x:100*(position.longitude-bounds.sw.longitude)/(bounds.ne.longitude-bounds.sw.longitude),
      y:100*(bounds.ne.latitude-position.latitude)/(bounds.ne.latitude-bounds.sw.latitude),
    };
  }

  function render(snapshot) {
    controls.setCamera(snapshot);
    const {map:layout,devices} = snapshot;
    renderBasemap(layout.basemap_url);
    const nextLayout = JSON.stringify(layout);
    if(nextLayout !== layoutSignature) {
      layoutSignature = nextLayout;
      layer.querySelectorAll('.map-region,.map-landmark').forEach(element => element.remove());
      labelLayer.replaceChildren();
      yards.clear();
      const labels = [];
      const locations = layout.regions.some(region => region.kind === 'parking' && region.yard_id)
        ? '点击堆场或停车场定位' : '点击堆场定位';
      map.querySelector('.map-datum').textContent = layout.name+' · '+locations;
      for(const region of layout.regions) {
        const {x:left,y:bottom} = plot(region.sw,layout.bounds);
        const {x:right,y:top} = plot(region.ne,layout.bounds);
        const area = document.createElement(region.yard_id ? 'button' : 'span');
        area.className = 'map-region';
        area.dataset.kind = region.kind;
        Object.assign(area.style,{left:`${left}%`,top:`${top}%`,width:`${right-left}%`,height:`${bottom-top}%`});
        if(region.polygon && right > left && bottom > top) {
          const points = region.polygon.map(point => {
            const {x,y} = plot(point,layout.bounds);
            return `${(x-left)/(right-left)*100}% ${(y-top)/(bottom-top)*100}%`;
          });
          area.style.clipPath = `polygon(${points.join(',')})`;
        }
        const label = document.createElement('span');
        label.className = 'map-label';
        label.textContent = region.name;
        if(region.name) {
          labelLayer.append(label);
          labels.push({element:label, x:(left+right)/200, y:(top+bottom)/200});
        }
        if(region.yard_id) {
          area.type = 'button';
          area.dataset.yardId = region.yard_id;
          area.title = region.kind === 'parking' ? '俯视停车场'
            : `俯视${region.yard_id.startsWith('extension/')?'扩建':''}${region.name}堆场`;
          area.setAttribute('aria-label',area.title);
          area.onclick = () => {
            dismiss();
            activeYard = region.yard_id;
            markSelection();
            pendingView = {yard_id:activeYard};
            switchView();
          };
          label.dataset.yardId = region.yard_id;
          area.onpointerenter = () => label.classList.add('hovered');
          area.onpointerleave = () => label.classList.remove('hovered');
          area.onfocus = () => label.classList.add('focused');
          area.onblur = () => label.classList.remove('focused');
          yards.set(region.yard_id,{area,label});
        }
        layer.append(area);
      }
      if(layout.control_center) {
        const center = plot(layout.control_center,layout.bounds);
        const landmark = document.createElement('span');
        landmark.className = 'map-landmark';
        landmark.style.left = `${center.x}%`;
        landmark.style.top = `${center.y}%`;
        const label = document.createElement('span');
        label.className = 'map-label map-control-label';
        label.textContent = '主控台';
        labelLayer.append(label);
        labels.push({element:label, x:center.x/100, y:center.y/100, offsetX:-23});
        layer.append(landmark);
      }
      controls.setLayout(layout,labels);
    }
    if(devices.map(d=>d.id).join() !== state?.devices.map(d=>d.id).join()) {
      const ids = new Set(devices.map(d=>d.id));
      for(const [id,dot] of dots) {
        if(ids.has(id)) continue;
        dot.remove();
        dots.delete(id);
      }
      selection.replaceChildren(new Option('选择设备',''),...devices.map(d=>new Option(d.name,d.id)));
    }
    state = snapshot;
    for(const device of devices) {
      let dot = dots.get(device.id);
      if(!dot) {
        dot = document.createElement('button');
        dot.type = 'button';
        dot.className = 'map-device';
        dot.dataset.kind = device.kind;
        if(device.operating_mode === 'static') dot.dataset.operatingMode = 'static';
        dot.setAttribute('aria-label',device.name);
        dot.onclick = () => {
          dismiss();
          selectDevice(state.devices.find(d=>d.id===device.id),true);
        };
        layer.append(dot);
        dots.set(device.id,dot);
      }
      const {x,y} = plot(device.position,layout.bounds);
      dot.hidden = x<0 || x>100 || y<0 || y>100;
      dot.title = `${device.name} · ${device.position.longitude.toFixed(6)}°, ${device.position.latitude.toFixed(6)}°`;
      Object.assign(dot.style,{left:`${x}%`,top:`${y}%`});
    }
    if(activeId) {
      const device = devices.find(d=>d.id===activeId);
      if(device) showDevice(device);
      else dismiss();
    }
    markSelection();
  }

  async function refresh() {
    if(polling || document.hidden || (map.hidden && !activeId)) return;
    clearTimeout(timer);
    polling = true;
    const deviceId = map.hidden ? activeId : null;
    try {
      const query = deviceId ? `?${new URLSearchParams({device_id:deviceId})}` : '';
      const response = await fetch(`${api}/device-map${query}`,{cache:'no-store'});
      if(!response.ok) throw new Error('设备位置暂不可用');
      const snapshot = await response.json();
      if(!deviceId) render(snapshot);
      else if(activeId === deviceId) {
        if(snapshot.device) showDevice(snapshot.device);
        else dismiss();
      }
      mapError = '';
    } catch(error) {
      mapError = error.message;
    } finally {
      updateStatus();
      polling = false;
      if(!document.hidden && (!map.hidden || activeId)) {
        timer = setTimeout(refresh,deviceId && !map.hidden ? 0 : 1000);
      }
    }
  }

  async function pick(point) {
    dismiss();
    const request = picking = new AbortController();
    try {
      const response = await fetch(`${api}/inspect-at`,{
        method:'POST',headers:{'Content-Type':'application/json'},body:JSON.stringify(point),signal:request.signal,
      });
      if(!response.ok) throw new Error(`场景点选失败（${response.status}）`);
      const {rows,device,aiv} = await response.json();
      if(picking !== request) return;
      if(aiv) window.dispatchEvent(new CustomEvent('iecs-pick-aiv',{detail:aiv}));
      else if(device) selectDevice(device);
      else if(rows.length) showPanel('箱信息',rows);
    } catch(error) {
      if(!request.signal.aborted) console.warn(error);
    } finally {
      if(picking === request) picking = null;
    }
  }

  toggle.onclick = () => setMapOpen(map.hidden);
  selection.onchange = () => {
    const device = state?.devices.find(d=>d.id===selection.value);
    dismiss();
    selectDevice(device,true);
  };
  document.addEventListener('visibilitychange',refresh);
  return {pick,dismiss,setCamera:controls.setCamera};
}
