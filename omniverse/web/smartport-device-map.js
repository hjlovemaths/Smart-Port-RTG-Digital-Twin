import {bindMapControls} from './smartport-map-controls.js?v=7';

const svgNamespace = 'http://www.w3.org/2000/svg';
const liveKinds = {rtg:'RTG', sts:'STS', itk:'内集卡 ITK', otk:'外集卡 OTK', aiv:'无人车 AIV', worker:'人员'};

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
    <button type="button" class="map-close" aria-label="关闭设备地图">×</button>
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
    <div class="map-legend"></div>
    <div class="map-empty" role="status" hidden><span></span><button type="button">查看全部</button></div>
    <select aria-label="选择地图设备"><option value="">选择设备</option></select>
    <output aria-live="polite"></output>`;
  document.body.append(panel,toggle,map);
  window.dispatchEvent(new Event('smartport-map-ready'));

  const layer = map.querySelector('.map-layer'), selection = map.querySelector('select'), status = map.querySelector('output');
  const basemap = map.querySelector('.map-basemap');
  const labelLayer = map.querySelector('.map-labels');
  const activeRoam = () => document.getElementById('port-monitor')?.roam?.active;
  const controls = bindMapControls(map, zoomScene, activeRoam);
  const legend = map.querySelector('.map-legend');
  const empty=map.querySelector('.map-empty');
  empty.querySelector('button').onclick=()=>{
    filter='';
    if(state) render(state);
  };
  let filter = '', optionsKey = '';
  const dots = new Map();
  const yards = new Map();
  let activeYard = null;
  let state = null, activeId = null, picking = null, polling = false, timer = null, lastPanel = '';
  let pendingView = null, switching = false, viewError = '', mapError = '';
  let layoutSignature = '', basemapError = '', basemapUrl = '';

  function updateStatus() {
    status.textContent = viewError || mapError || basemapError;
  }

  function updateRoamHint(layout) {
    if(!layout?.production) return;
    const roaming=activeRoam();
    map.querySelector('.map-datum').textContent=layout.name+' · '+(roaming?
      '双击堆场或空地飞往目标 · 点设备跟随' : '点设备跟随 · 点黄色人形跟随人员');
    for(const {area} of yards.values()) {
      area.title=(roaming?'双击飞往':'俯视')+area.dataset.place;
      area.setAttribute('aria-label',(roaming?'飞往':'俯视')+area.dataset.place);
    }
  }
  window.addEventListener('smartport-roam-mode',()=>updateRoamHint(state?.map));

  function buildLegend(production) {
    if(!production) filter = '';
    legend.replaceChildren();
    const types = production ? {'':'全部', ...liveKinds} : {sts:'STS',rtg:'RTG',truck:'集卡'};
    for(const [kind,name] of Object.entries(types)) {
      const item = document.createElement(production ? 'button' : 'span');
      item.dataset.kind = kind;
      item.textContent = name;
      if(production) {
        item.type = 'button';
        item.onclick = () => {
          filter = kind;
          render(state);
        };
      }
      legend.append(item);
    }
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
    selection.value = activeId && !dots.get(activeId)?.hidden ? activeId : '';
  }

  function setMapOpen(open) {
    map.hidden = !open;
    toggle.setAttribute('aria-expanded',String(open));
    if(!open && map.contains(document.activeElement)) toggle.focus({preventScroll:true});
    if(open) {
      document.getElementById('port-monitor')?.hdt?.mapOpened?.();
      controls.draw();refresh();
    }
  }

  function selectDevice(device, focusCamera = false) {
    if(!device) return;
    activeId = device.id;
    if(device.monitorKey) {
      markSelection();
      const action = focusCamera ? 'smartport-monitor-follow' : 'smartport-monitor-pick';
      if((device.kind==='worker' && map.getBoundingClientRect().left < innerWidth*.58) ||
         (focusCamera && document.body.classList.contains('hd-active') && matchMedia('(pointer:coarse)').matches) ||
         (document.getElementById('port-roaming') && innerWidth<=900)) setMapOpen(false);
      window.dispatchEvent(new CustomEvent(action,{detail:device.monitorKey}));
      return;
    }
    showDevice(device);
    markSelection();
    setMapOpen(true);
    if(focusCamera) {
      pendingView = {id:device.id};
      switchView();
    }
  }

  function dismiss(keepMonitor=false) {
    picking?.abort();
    picking = null;
    activeId = null;
    activeYard = null;
    panel.hidden = true;
    if(keepMonitor!==true && document.getElementById('port-monitor'))
      window.dispatchEvent(new CustomEvent('smartport-monitor-pick',{detail:null}));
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
      map.classList.toggle('production', !!layout.production);
      buildLegend(layout.production);
      layer.querySelectorAll('.map-region,.map-landmark').forEach(element => element.remove());
      labelLayer.replaceChildren();
      yards.clear();
      const labels = [];
      const locations = layout.regions.some(region => region.kind === 'parking' && region.yard_id)
        ? '点击堆场或停车场定位' : '点击堆场定位';
      if(!layout.production) map.querySelector('.map-datum').textContent = layout.name+' · '+locations;
      selection.setAttribute('aria-label',layout.production ? '选择地图设备或人员' : '选择地图设备');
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
          area.dataset.place = region.kind === 'parking' ? '停车场'
            : `${region.yard_id.startsWith('extension/')?'扩建':''}${region.name}堆场`;
          area.title='俯视'+area.dataset.place;
          area.setAttribute('aria-label',area.title);
          area.onclick = event => {
            if(layout.production && activeRoam()) {
              // Wait for a double click, except for keyboard activation.
              if(event.detail===0) flyTo({yard_id:region.yard_id});
              return;
            }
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
      updateRoamHint(layout);
      controls.setLayout(layout,labels);
    }
    const visible = filter ? devices.filter(d=>d.kind===filter) : devices;
    empty.hidden=!layout.production || !filter || !!visible.length;
    if(!empty.hidden) empty.querySelector('span').textContent='当前暂无'+liveKinds[filter]+'有效定位';
    const signature = JSON.stringify([!!layout.production, filter, devices.map(d=>[d.id,d.name,d.kind])]);
    if(signature !== optionsKey) {
      optionsKey = signature;
      const ids = new Set(devices.map(d=>d.id));
      for(const [id,dot] of dots) {
        if(ids.has(id)) continue;
        dot.remove();
        dots.delete(id);
      }
      if(layout.production) {
        for(const item of legend.children) {
          const kind = item.dataset.kind;
          const count = kind ? devices.filter(d=>d.kind===kind).length : devices.length;
          item.textContent = (liveKinds[kind] || '全部')+' '+count;
          item.setAttribute('aria-pressed',String(filter===kind));
        }
      }
      selection.replaceChildren(new Option(layout.production ? '选择设备或人员' : '选择设备',''),...visible.map(d=>new Option(d.name,d.id)));
    }
    state = snapshot;
    for(const device of devices) {
      let dot = dots.get(device.id);
      if(!dot) {
        dot = document.createElement('button');
        dot.type = 'button';
        dot.className = 'map-device';
        if(device.operating_mode === 'static') dot.dataset.operatingMode = 'static';
        dot.onclick = () => {
          dismiss();
          selectDevice(state.devices.find(d=>d.id===device.id),true);
        };
        layer.append(dot);
        dots.set(device.id,dot);
      }
      const {x,y} = plot(device.position,layout.bounds);
      dot.dataset.kind = device.kind;
      dot.setAttribute('aria-label',device.name);
      dot.hidden = (filter && device.kind!==filter) || x<0 || x>100 || y<0 || y>100;
      dot.title = `${device.name} · ${device.position.longitude.toFixed(6)}°, ${device.position.latitude.toFixed(6)}°`;
      Object.assign(dot.style,{left:`${x}%`,top:`${y}%`});
    }
    if(activeId) {
      const device = devices.find(d=>d.id===activeId);
      if(layout.production) {
        // The live card has its own stale-data handling and refresh timer.
        if(!device) activeId = null;
      } else if(device) showDevice(device);
      else dismiss();
    }
    markSelection();
  }

  async function refresh() {
    if(polling || document.hidden || (map.hidden && (!activeId || state?.map.production))) return;
    clearTimeout(timer);
    polling = true;
    const deviceId = map.hidden ? activeId : null;
    try {
      const query = deviceId ? `?${new URLSearchParams({device_id:deviceId})}` : '';
      const response = await fetch(`${api}/device-map${query}`,{cache:'no-store'});
      if(!response.ok) throw new Error('设备位置暂不可用');
      const snapshot = await response.json();
      if(!deviceId) {
        render(snapshot);
        selection.disabled=false;
        legend.hidden=false;
      }
      else if(activeId === deviceId) {
        if(snapshot.device) showDevice(snapshot.device);
        else dismiss();
      }
      mapError = '';
    } catch(error) {
      if(state?.map.production) {
        // Keep the surveyed basemap and zoom. Stale pins must not remain
        // selectable, or imply a live location after the stream has died.
        viewError = '';
        mapError = '设备位置暂不可用，正在重试';
        render({...state, devices:[]});
        empty.hidden=true;
        selection.disabled=true;
        legend.hidden=true;
      } else {
        mapError = error.message;
      }
    } finally {
      updateStatus();
      polling = false;
      if(!document.hidden && (!map.hidden || (activeId && !state?.map.production))) {
        timer = setTimeout(refresh,deviceId && !map.hidden ? 0 : 1000);
      }
    }
  }

  async function pick(point) {
    const monitor=document.getElementById('port-monitor');
    const hdt=monitor?.hdt, pickSignal=hdt?.pickSignal, crane=hdt?.rtgPickKey;
    // Keep the crane and wireframe hit targets until the ray has resolved.
    dismiss(!!crane);
    const containers=!!pickSignal;
    const payload=monitor?{...point,pickContainers:containers}:point;
    const request = picking = new AbortController();
    try {
      const response = await fetch(`${api}/inspect-at`,{
        method:'POST',headers:{'Content-Type':'application/json'},body:JSON.stringify(payload),signal:request.signal,
      });
      if(!response.ok) throw new Error(`场景点选失败（${response.status}）`);
      const {rows,device,aiv,monitorKey,yardSlot,labelHit} = await response.json();
      if(picking !== request || pickSignal?.aborted || (crane && hdt.rtgPickKey!==crane)) return;
      if(monitor && !monitorKey && !containers && (yardSlot || rows?.length)) return;
      if(yardSlot) {
        if(hdt) hdt.inspect(yardSlot,point.x);
        else showPanel('场箱位',[{label:'堆 / 贝 / 排 / 层',value:[yardSlot.block,yardSlot.bay,yardSlot.row,yardSlot.level].join(' / ')}]);
        return;
      }
      if(monitorKey) window.dispatchEvent(new CustomEvent(
        hdt?.deviceKey?.(monitorKey) || labelHit || monitorKey.startsWith('worker/')?'smartport-monitor-follow':'smartport-monitor-pick',{detail:monitorKey}));
      else if(aiv) window.dispatchEvent(new CustomEvent('iecs-pick-aiv',{detail:aiv}));
      else if(device) selectDevice(device);
      else if(rows?.length) showPanel('箱信息',rows);
      else if(pickSignal) hdt.locateGround(point);
    } catch(error) {
      if(!request.signal.aborted) console.warn(error);
    } finally {
      if(picking === request) picking = null;
    }
  }

  function flyTo(target) {
    const roam=document.getElementById('port-monitor')?.roam;
    if(!roam?.active || !state?.map.production) return;
    dismiss();
    activeYard=target.yard_id || null;
    markSelection();
    roam.goto(target);
  }
  map.querySelector('.map-canvas').addEventListener('dblclick',event=>{
    if(!activeRoam() || !state?.map.production || event.target.closest('.map-device,.map-north')) return;
    const yard=event.target.closest('button[data-yard-id]');
    if(yard) return flyTo({yard_id:yard.dataset.yardId});
    // Invert the exact on-screen SVG matrix, including the rotated,
    // panned, tilted and inset map. Never fly from an outside border.
    const transform=basemap.getScreenCTM();
    if(!transform) return;
    const point=new DOMPoint(event.clientX,event.clientY).matrixTransform(transform.inverse());
    const bounds=basemap.viewBox.baseVal;
    const x=(point.x-bounds.x)/bounds.width, y=(point.y-bounds.y)/bounds.height;
    if(x>=0 && x<=1 && y>=0 && y<=1) flyTo({x,y});
  });
  toggle.onclick = () => setMapOpen(map.hidden);
  window.addEventListener('smartport-map-workers',()=>{
    filter='worker';
    if(state?.map.production) render(state);
    setMapOpen(true);
  });
  map.querySelector('.map-close').onclick=()=>setMapOpen(false);
  selection.onchange = () => {
    const device = state?.devices.find(d=>d.id===selection.value);
    dismiss();
    selectDevice(device,true);
  };
  document.addEventListener('visibilitychange',refresh);
  return {pick,dismiss,setCamera:controls.setCamera};
}
