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
  const note = get('note').textContent;
  const tasks = [...document.querySelectorAll('[data-ys-task]')];
  const detect = window.yardDetection;
  let task = 'scan', slot = '', challenge = false, stopped = false;
  const views = {scan:['follow','rear','front','cloud'], height:['profile','follow','rear','front','cloud'],
    corners:['quad','ground']};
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

  function configure() {
    const height = task === 'height', corners = task === 'corners';
    const message = height ? '根据激光雷达回波检测当前贝及邻贝。堆高达到 17.6 m 时上报 7 层报警并停止本次仿真。' :
      corners ? '选取首层空位，识别地面四角标线，计算着箱中心及相对标定中心的偏差。' :
      device ? '跟随大车更新扫描范围。点击堆高分布中的贝位，查看各排顶层箱信息。' : prompt;
    write('prompt', !device && (corners || height) ? '先选择一台 RTG。' + message : message);
    write('note', height ? 'YPSS · 仅停止本次检测演练，不控制港区设备。方案目标为准确率超过 99%、漏检率为 0，尚未经现场验证。' :
      corners ? 'YPSS · 临时俯视相机提供实景特写。仿真检测使用外四原有黄色标线的 USD 俯视投影，中心偏差按平面距离计算。' : note);
    get('results').dataset.task = task;
    write('result-title', corners ? '首层着箱对位' : height ? '超高检测' : '堆高分布 · 米');
    get('height-panel').hidden = get('corner-panel').hidden = true;
    get('alarm-key').hidden = !height;
    for (const button of tasks) button.setAttribute('aria-pressed', String(button.dataset.ysTask === task));
    for (const button of cameras) button.hidden = !views[task].includes(button.dataset.ysCamera);
    write('engine', camera === 'profile' ? '点云剖面' : camera === 'cloud' ? '仿真点云' : 'Omniverse RTX');
    write('source', !device ? '设备选择' : corners ? '首层箱角线' : challenge ? '独立演练样本' : '小车下方 · L2–L5 激光雷达');
    canvas.setAttribute('aria-label', corners ? '首层箱位角线与对位中心' : height ? '堆高及超限检测结果' : '堆场扫描点云');
  }

  function resume() {
    stopped = false;
    paused = false;
    get('corner-slot').disabled = false;
    get('pause').hidden = false;
    for (const button of cameras) button.disabled = false;
    get('overlay').disabled = false;
    get('pause').disabled = true;
    write('pause', '暂停扫描');
  }

  function choose(id) {
    device = id;
    slot = '';
    challenge = false;
    camera = id ? views[task][0] : 'overview';
    resume();
    previousBay = gridKey = listKey = '';
    get('query').value = '';
    get('list').replaceChildren();
    get('pins').replaceChildren();
    get('empty').hidden = true;
    get('grid').replaceChildren();
    get('choose').hidden = Boolean(id);
    get('results').hidden = get('cameras').hidden = !id;
    write('heading', id ? id + ' · 正在定位' : '外四码头 · 堆场总览');
    configure();
    write('total', '');
    yaw = -.52;
    tilt = .64;
    restart();
  }

  function selectBay(number) {
    if (!data?.scan) return;
    detailBay = number;
    renderResults();
    if (camera === 'profile') detect.profile(context, data, detailBay);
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
    if (location !== previousBay || !scan.bays.some(b => b.bay === detailBay)) {
      detailBay = data.height?.peak?.height > 0 ? data.height.peak.bay : scan.bay;
    }
    previousBay = location;
    write('heading', device + ' · ' + scan.area + ' 箱区');
    if (task === 'corners') {
      if (!data.corners) throw Error('未收到箱角线检测结果');
      slot = data.cornerFocus;
      detect.cornerPanel(data);
      get('corner-panel').hidden = false;
      get('pause').disabled = false;
      write('source', scan.area + ' / ' + get('corner-slot').selectedOptions[0].textContent.split('　')[0]);
      return;
    }
    if (task === 'height') {
      const h = data.height;
      if (!h) throw Error('未收到超高检测结果');
      if (!stopped && h.stop) {
        stopped = true;
        detailBay = (data.target || h.alarms[0] || h.suspects[0]).bay;
        camera = 'profile';
        closeStream();
        write('engine','点云剖面');
        get('pause').hidden = true;
        for (const button of cameras) {
          button.disabled = true;
          button.setAttribute('aria-pressed', String(button.dataset.ysCamera === camera));
        }
      }
      detect.heightPanel(data);
      get('height-panel').hidden = false;
    }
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
        const reading = data.height?.slots.find(s => s.bay === b.bay && s.row === r.row);
        const value = reading ? reading.height : r.height;
        const alarm = Boolean(reading?.alarm);
        const suspect = data.height?.suspects.some(s => s.bay === b.bay && s.row === r.row);
        cell.dataset.alarm = String(alarm);
        cell.dataset.suspect = String(Boolean(suspect));
        cell.dataset.level = hits ? Math.min(r.tier, 3) : '';
        cell.textContent = suspect ? '复核' : hits && value !== null ? (r.tier ? value.toFixed(reading ? 3 : 2) : '空') : pad;
        if (hits && value !== null) peak = Math.max(peak ?? 0, value);
        if (b.bay !== detailBay) return;
        const tr = element('tr');
        tr.dataset.empty = String(!r.tier || !hits);
        tr.dataset.alarm = String(alarm);
        const xyz = hits && r.tier ? (r.center || r.position).map(v => v.toFixed(3)) : [pad, pad, pad];
        const values = [rowName(r.row), hits ? (r.tier ? r.container || pad : '空位') : '未测得',
          hits && r.feet ? r.feet + ' 尺' : pad, hits ? r.tier : pad, hits && value !== null ? value.toFixed(3) : pad, ...xyz, hits];
        tr.append(...values.map(v => element('td', v)));
        rows.push(tr);
      });
      if (b.bay === detailBay) get('rows').replaceChildren(...rows);
    });
    write('details', scan.area + ' / ' + bayName(detailBay) + (challenge ? ' 演练样本' : ' 贝位明细'));
    write('height', peak === null ? pad : peak.toFixed(2) + ' m');
    get('info').hidden = false;
    get('pause').disabled = false;
  }

  function showRays() {
    return device && camera === 'follow' && (task === 'scan' || task === 'height');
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
    if (showRays()) {
      context.save();
      context.lineWidth = 1.5;
      context.strokeStyle = 'rgba(34,235,255,.68)';
      context.fillStyle = '#affaff';
      cloud.rays?.forEach((indices, sensor) => {
        const start = project(cloud.origins[sensor]);
        if (!start || !indices.length) return;
        context.beginPath();
        for (const index of indices) {
          const end = project(cloud.points[index]);
          if (!end) continue;
          context.moveTo(...start);
          context.lineTo(...end);
        }
        context.stroke();
        context.beginPath();
        context.arc(...start, 3, 0, Math.PI * 2);
        context.fill();
      });
      context.restore();
    }
    if (!orbit && !get('overlay').checked) return;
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
    if (device && (camera === 'profile' || task === 'corners')) {
      frame.hidden = get('placeholder').hidden = get('pins').hidden = get('overlay-label').hidden = true;
      canvas.hidden = false;
      canvas.classList.remove('orbit');
      if (camera === 'profile') {
        detect.profile(context, data, detailBay);
        status(stopped ? 'alarm' : 'playing', stopped ? '仿真已停机' : '超高检测中');
        write('caption', stopped ? '已冻结报警样本，可切换贝位复核。复位后重新读取港区数据。' :
          '红色虚线为 17.6 m 报警阈值 · 点击堆高分布切换贝位');
      } else {
        detect.corners(context, data, ready ? frame : null, camera === 'quad');
        status('playing', '箱角线检测中');
        write('caption', ready ? '同一俯视镜头 · 青色标记为拟合角线与交点' : '标线投影 · 正在接收 RTX 画面');
      }
      return;
    }
    const showCloud = Boolean(device) && (orbit || (ready && (showRays() || get('overlay').checked)));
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
    if (data.streamReady && !['cloud','profile'].includes(camera)) {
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
    get('height-panel').hidden = get('corner-panel').hidden = true;
    for (const name of ['center-e','center-n','center-z','distance','across','along']) write(name,pad);
    get('pause').disabled = true;
    for (const id of ['bay', 'height', 'count']) write(id, pad);
    write('time', '');
    get('grid').replaceChildren();
    gridKey = '';
    data = null;
  }

  async function poll() {
    if (!visible() || paused || stopped || request) return;
    const job = new AbortController();
    request = job;
    const timeout = setTimeout(() => job.abort(), 8000);
    let delay = device ? 300 : 1000;
    try {
      const payload = {device, camera: ['cloud','profile','quad','ground'].includes(camera) ? 'follow' : camera};
      if (device && task !== 'scan') payload.task = challenge ? 'challenge' : task;
      if (device && task === 'corners' && slot) payload.slot = slot;
      const response = await window.sim2realFetch('/api/sim2real/yard-scan', {
        method:'POST', cache:'no-store', credentials:'same-origin', signal:job.signal,
        headers:{'Content-Type':'application/json'},
        body:JSON.stringify(payload),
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
        if (!stopped) timer = setTimeout(poll, delay);
      }
    }
  }

  function restart() {
    if (stopped) return;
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
  for (const button of tasks) button.addEventListener('click', () => {
    if (button.dataset.ysTask === task) return;
    task = button.dataset.ysTask;
    if (device) choose(device);
    else configure();
  });
  function heightRun(demo) {
    resume();
    camera = 'profile';
    challenge = demo;
    previousBay = '';
    configure();
    restart();
  }
  get('challenge').onclick = () => heightRun(true);
  get('reset').onclick = () => heightRun(false);
  get('corner-slot').onchange = event => {
    slot = event.target.value;
    restart();
  };
  for (const button of cameras) button.addEventListener('click', () => {
    if (button.dataset.ysCamera !== camera) {
      camera = button.dataset.ysCamera;
      if (task === 'corners' && data?.corners) {
        for (const b of cameras) b.setAttribute('aria-pressed', String(b === button));
        return renderFrame();
      }
      configure();
      restart();
    }
  });
  get('pause').addEventListener('click', () => {
    paused = !paused;
    get('corner-slot').disabled = paused;
    write('pause', paused ? '继续扫描' : '暂停扫描');
    for (const button of cameras) button.disabled = paused;
    get('overlay').disabled = paused;
    if (!paused) return restart();
    status('paused', '已暂停');
    if (!frame.hidden) {
      context.drawImage(frame, 0, 0, canvas.width, canvas.height);
      if (device && (showRays() || get('overlay').checked)) drawCloud();
    }
    const frozen = !frame.hidden || !canvas.hidden;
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
})();
