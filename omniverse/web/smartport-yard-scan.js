(() => {
  'use strict';

  const get = name => document.getElementById('ys-' + name);
  const write = (name, value) => {
    const node = get(name);
    if (node.textContent !== value) node.textContent = value;
  };
  const bayName = number => String(number).padStart(3, '0');
  const rowName = number => 'R' + String(number).padStart(2, '0');
  const cameras = [...get('cameras').querySelectorAll('button')];
  const frame = get('frame');
  const canvas = get('image');
  const context = canvas.getContext('2d');
  const pad = '—';
  const prompt = get('prompt').textContent;
  const visible = () => active && !document.hidden;
  let active = false, paused = false, device = '', camera = 'overview', detailBay = null;
  let request, timer, data, frameStarted = 0, retryAt = 0, viewId = '';
  let listKey = '', gridKey = '', previousBay = '';
  let yaw = -.52, tilt = .64, drag;

  function element(tag, label) {
    const node = document.createElement(tag);
    if (label !== undefined) node.textContent = label;
    return node;
  }

  function status(mode, label) {
    get('status').dataset.status = mode;
    write('status', label);
  }

  function closeStream() {
    frame.removeAttribute('src');
    frame.hidden = true;
    frameStarted = 0;
    get('pins').hidden = canvas.hidden = true;
    get('placeholder').hidden = false;
  }

  function cancel() {
    clearTimeout(timer);
    request?.abort();
    request = null;
    closeStream();
  }

  function renderDevices(devices) {
    const query = get('query').value.trim().toUpperCase();
    const shown = devices.filter(d => (d.id + ' ' + d.area).toUpperCase().includes(query));
    write('total', (query ? shown.length + ' / ' : '') + devices.length + ' 台');
    get('empty').hidden = shown.length !== 0;
    const key = JSON.stringify(shown.map(d => [d.id, d.area]));
    const pins = get('pins'), list = get('list');
    if (key !== listKey) {
      listKey = key;
      list.replaceChildren();
      pins.replaceChildren();
      for (const d of shown) {
        const pin = element('button'), row = element('button', d.id);
        pin.append(element('span', d.area));
        row.append(element('span', d.area + ' 区'));
        pin.title = d.id + ' · ' + d.area + ' 区';
        pin.setAttribute('aria-label', pin.title);
        for (const button of [pin, row]) {
          button.type = 'button';
          button.dataset.device = d.id;
          button.addEventListener('click', () => choose(d.id));
          const highlight = on => {
            pin.classList.toggle('highlight', on);
            row.classList.toggle('highlight', on);
            pin.firstChild.textContent = on ? d.id : d.area;
          };
          button.addEventListener('mouseenter', () => highlight(true));
          button.addEventListener('mouseleave', () => highlight(false));
          button.addEventListener('focus', () => highlight(true));
          button.addEventListener('blur', () => highlight(false));
        }
        pins.append(pin);
        list.append(row);
      }
    }
    shown.forEach((d, i) => {
      const style = pins.children[i].style;
      style.left = d.u * 100 + '%';
      style.top = d.v * 100 + '%';
    });
  }

  function choose(id) {
    device = id;
    camera = id ? 'follow' : 'overview';
    paused = false;
    for (const button of cameras) button.disabled = false;
    get('overlay').disabled = false;
    get('pause').disabled = true;
    write('pause', '暂停扫描');
    previousBay = gridKey = listKey = '';
    get('query').value = '';
    get('list').replaceChildren();
    get('pins').replaceChildren();
    get('empty').hidden = true;
    get('grid').replaceChildren();
    get('choose').hidden = Boolean(id);
    get('results').hidden = get('cameras').hidden = !id;
    write('prompt', id ? '跟随大车更新扫描范围。点击堆高分布中的贝位，查看各排顶层箱信息。' : prompt);
    write('heading', id ? id + ' · 正在定位' : '外四码头 · 堆场总览');
    write('source', id ? '小车下方 · L2–L5 激光雷达' : '设备选择');
    write('total', '');
    yaw = -.52;
    tilt = .64;
    restart();
  }

  function selectBay(number) {
    detailBay = number;
    renderResults();
  }

  function buildGrid(scan) {
    const key = JSON.stringify(scan.bays.map(b => [b.bay, b.rows.map(r => r.row)]));
    if (key === gridKey) return;
    gridKey = key;
    const grid = get('grid');
    const labels = element('div');
    labels.className = 'ys-labels';
    labels.append(element('span', '排位'), ...scan.bays[0].rows.map(r => element('span', rowName(r.row))));
    grid.style.gridTemplateColumns = '34px repeat(' + scan.bays.length + ',minmax(0,1fr))';
    grid.replaceChildren(labels);
    get('tabs').replaceChildren();
    for (const b of scan.bays) {
      const column = element('button'), tab = element('button');
      column.append(element('b'), ...b.rows.map(() => element('span')));
      tab.className = 'button button-small';
      for (const button of [column, tab]) {
        button.type = 'button';
        button.addEventListener('click', () => selectBay(b.bay));
      }
      grid.append(column);
      get('tabs').append(tab);
    }
  }

  function renderResults() {
    const {scan, cloud} = data;
    const location = scan.area + ' / ' + bayName(scan.bay);
    if (location !== previousBay) detailBay = scan.bay;
    previousBay = location;
    write('heading', device + ' · ' + scan.area + ' 箱区');
    write('bay', bayName(scan.bay));
    write('count', cloud.points.length.toLocaleString('zh-CN'));
    get('mounts').hidden = !data.cameras;
    if (data.cameras) {
      for (const [name, mode] of [['C1', 'rear'], ['C2', 'front']]) {
        const row = get(name);
        row.classList.toggle('selected', camera === mode);
        data.cameras[name].forEach((v, i) => { row.cells[i + 1].textContent = v.toFixed(3); });
      }
    }
    buildGrid(scan);
    let peak = null;
    scan.bays.forEach((b, i) => {
      const column = get('grid').children[i + 1], tab = get('tabs').children[i];
      const label = (b.bay === scan.bay ? '当前贝 ' : '邻贝 ') + bayName(b.bay);
      tab.textContent = column.firstChild.textContent = label;
      for (const button of [column, tab]) button.setAttribute('aria-pressed', String(b.bay === detailBay));
      const rows = [];
      b.rows.forEach((r, j) => {
        const hits = cloud.hits[i][j];
        const cell = column.children[j + 1];
        cell.dataset.level = hits ? Math.min(r.tier, 3) : '';
        cell.textContent = hits ? (r.tier ? r.height.toFixed(2) : '空') : pad;
        if (hits) peak = Math.max(peak ?? 0, r.height);
        if (b.bay !== detailBay) return;
        const tr = element('tr');
        tr.dataset.empty = String(!r.tier || !hits);
        const xyz = hits && r.tier ? (r.center || r.position).map(v => v.toFixed(3)) : [pad, pad, pad];
        const values = [rowName(r.row), hits ? (r.tier ? r.container || pad : '空位') : '未测得',
          hits && r.feet ? r.feet + ' 尺' : pad, hits ? r.tier : pad, hits ? r.height.toFixed(3) : pad, ...xyz, hits];
        tr.append(...values.map(v => element('td', v)));
        rows.push(tr);
      });
      if (b.bay === detailBay) get('rows').replaceChildren(...rows);
    });
    write('details', scan.area + ' / ' + bayName(detailBay) + ' 贝位明细');
    write('height', peak === null ? pad : peak.toFixed(2) + ' m');
    get('info').hidden = false;
    get('pause').disabled = false;
  }

  function drawCloud() {
    const {scan, cloud, projection} = data;
    const orbit = camera === 'cloud';
    const {width, height} = canvas;
    const [ax, ay] = scan.axis;
    const [cx, cy] = scan.position;
    const c = Math.cos(yaw), s = Math.sin(yaw);
    function project([x, y, z]) {
      if (orbit) {
        const across = (y - cy) * ax - (x - cx) * ay;
        const along = (x - cx) * ax + (y - cy) * ay;
        return [width * .5 + 26 * (across * c - along * s),
          height * .54 + 26 * ((along * c + across * s) * Math.sin(tilt) - (z - 3) * Math.cos(tilt))];
      }
      const m = projection.matrix;
      const coord = i => x * m[0][i] + y * m[1][i] + z * m[2][i] + m[3][i];
      const depth = -coord(2);
      if (depth < .1) return null;
      const scale = width * projection.focal / (36 * depth);
      return [width * .5 + scale * coord(0), height * .5 - scale * coord(1)];
    }

    if (orbit) {
      context.strokeStyle = '#385163';
      context.lineWidth = 1.5;
      for (const b of scan.bays) {
        for (const r of b.rows) {
          const [x, y, z] = r.position;
          context.beginPath();
          for (const [u, v] of [[-1,-1],[1,-1],[1,1],[-1,1]]) {
            context.lineTo(...project([x + ax * u * 3 - ay * v * 1.22, y + ay * u * 3 + ax * v * 1.22, z - r.height]));
          }
          context.closePath();
          context.stroke();
        }
      }
    }
    let index = 0;
    scan.bays.forEach((b, i) => b.rows.forEach((row, j) => {
      context.fillStyle = ['#9dacbc', '#49cbdf', '#74f1b6', '#ffbc61'][Math.min(row.tier, 3)];
      const size = orbit ? 4 : 3;
      for (let n = 0; n < cloud.hits[i][j]; n++) {
        const p = project(cloud.points[index++]);
        if (!p) continue;
        context.fillRect(Math.round(p[0]) - 1, Math.round(p[1]) - 1, size, size);
      }
    }));
  }

  function renderFrame() {
    if (!visible() || !data || paused) return;
    const orbit = camera === 'cloud';
    const ready = data.streamReady && frame.hasAttribute('src') && frame.naturalWidth > 0;
    const showCloud = Boolean(device) && (orbit || (ready && get('overlay').checked));
    frame.hidden = !ready || orbit;
    get('pins').hidden = !ready || Boolean(device);
    get('placeholder').hidden = ready || orbit;
    get('overlay-label').hidden = !device || orbit;
    canvas.hidden = !showCloud;
    canvas.classList.toggle('orbit', orbit);
    if (showCloud) {
      context.clearRect(0, 0, canvas.width, canvas.height);
      drawCloud();
    }
    if (device) status('playing', '实时扫描中');
    else status(ready ? 'ready' : 'opening', ready ? '等待选车' : '视口加载中');
    write('caption', orbit ? '拖动旋转点云 · 颜色表示堆高' : !ready ? '正在接收 Omniverse 画面' :
      device ? '当前贝及邻贝 · 仿真回波' : '点击画面中的箱区标记开始扫描');
  }

  function update(dataIn) {
    if (viewId !== dataIn.viewId || !dataIn.streamReady) closeStream();
    data = dataIn;
    viewId = data.viewId;
    get('error').hidden = true;
    write('loading', device ? '正在连接扫描视角' : '正在打开堆场视口');
    write('message', device ? '等待 RTX 画面时也可切换到点云视图' : '等待 Omniverse RTX 首帧');
    if (device) {
      renderResults();
      write('time', new Date(data.timestamp * 1000).toLocaleTimeString('zh-CN', {hour12:false}));
    } else renderDevices(data.devices);
    if (data.streamReady && camera !== 'cloud') {
      if (frameStarted && !frame.naturalWidth && Date.now() - frameStarted > 12000) closeStream();
      if (!frame.hasAttribute('src') && Date.now() >= retryAt) {
        frameStarted = Date.now();
        frame.src = '/api/sim2real/yard-stream?view=' + encodeURIComponent(viewId) + '&t=' + frameStarted;
      }
    }
    renderFrame();
  }

  function clearResults() {
    get('info').hidden = get('overlay-label').hidden = get('mounts').hidden = true;
    get('pause').disabled = true;
    for (const id of ['bay', 'height', 'count']) write(id, pad);
    write('time', '');
    get('grid').replaceChildren();
    gridKey = '';
    data = null;
  }

  async function poll() {
    if (!visible() || paused || request) return;
    const job = new AbortController();
    request = job;
    const timeout = setTimeout(() => job.abort(), 8000);
    let delay = device ? 300 : 1000;
    try {
      const response = await fetch('/api/sim2real/yard-scan', {
        method:'POST', cache:'no-store', credentials:'same-origin', signal:job.signal,
        headers:{'Content-Type':'application/json'},
        body:JSON.stringify({device, camera:camera === 'cloud' ? 'follow' : camera}),
      });
      if (response.status === 401 || (response.redirected && new URL(response.url).pathname === '/login')) {
        location.replace('/login');
        return;
      }
      const result = await response.json().catch(() => null);
      if (job !== request) return;
      if (!response.ok || !result) throw Error(result?.detail || '堆场扫描服务暂不可用。');
      update(result);
    } catch (error) {
      if (job !== request) return;
      delay = 2000;
      closeStream();
      clearResults();
      status('offline', '等待重连');
      write('loading', '暂时无法扫描');
      write('message', '正在自动重试');
      write('error', error.name === 'AbortError' ? '堆场视口响应超时。' : error.message);
      get('error').hidden = false;
      write('caption', device ? '可更换设备或等待恢复' : '正在重新连接堆场');
    } finally {
      clearTimeout(timeout);
      if (job === request) {
        request = null;
        timer = setTimeout(poll, delay);
      }
    }
  }

  function restart() {
    cancel();
    if (!visible() || paused) return;
    clearResults();
    write('loading', device ? '正在连接扫描视角' : '正在打开堆场视口');
    write('message', '等待 Omniverse RTX 首帧');
    write('caption', device ? '正在读取堆场数据' : '点击画面中的箱区标记开始扫描');
    retryAt = 0;
    get('error').hidden = true;
    status('opening', '正在连接');
    for (const button of cameras) button.setAttribute('aria-pressed', String(button.dataset.ysCamera === camera));
    poll();
  }

  get('query').addEventListener('input', () => {
    if (data?.devices) renderDevices(data.devices);
  });
  get('change').addEventListener('click', () => choose(''));
  for (const button of cameras) button.addEventListener('click', () => {
    if (button.dataset.ysCamera !== camera) {
      camera = button.dataset.ysCamera;
      restart();
    }
  });
  get('pause').addEventListener('click', () => {
    paused = !paused;
    write('pause', paused ? '继续扫描' : '暂停扫描');
    for (const button of cameras) button.disabled = paused;
    get('overlay').disabled = paused;
    if (!paused) return restart();
    status('paused', '已暂停');
    if (!frame.hidden) {
      context.drawImage(frame, 0, 0, canvas.width, canvas.height);
      if (get('overlay').checked) drawCloud();
    }
    const frozen = !frame.hidden || camera === 'cloud';
    cancel();
    canvas.hidden = !frozen;
    get('placeholder').hidden = frozen;
    write('loading', '扫描已暂停');
    write('message', '');
    write('caption', '已冻结本次采样');
  });
  get('overlay').addEventListener('change', renderFrame);
  canvas.addEventListener('pointerdown', e => {
    if (camera !== 'cloud' || paused) return;
    canvas.setPointerCapture(e.pointerId);
    drag = {x:e.clientX, y:e.clientY, yaw, tilt};
  });
  canvas.addEventListener('pointermove', e => {
    if (!drag || !canvas.hasPointerCapture(e.pointerId)) return;
    yaw = drag.yaw + (e.clientX - drag.x) * .008;
    tilt = Math.max(.25, Math.min(1.3, drag.tilt + (e.clientY - drag.y) * .006));
    renderFrame();
  });
  canvas.addEventListener('lostpointercapture', () => { drag = null; });
  frame.addEventListener('load', renderFrame);
  frame.addEventListener('error', () => {
    if (!frame.hasAttribute('src')) return;
    closeStream();
    retryAt = Date.now() + 1000;
  });
  window.yardScan = {setActive(value) {
    active = value;
    if (!paused) restart();
  }};
  document.addEventListener('visibilitychange', () => { if (active && !paused) restart(); });
  window.addEventListener('pagehide', () => { if (!paused) cancel(); });
  window.addEventListener('pageshow', event => { if (event.persisted && active && !paused) restart(); });
})();
