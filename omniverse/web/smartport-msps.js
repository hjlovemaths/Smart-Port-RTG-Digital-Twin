(() => {
  'use strict';
  const get = name => document.getElementById('mp-' + name);
  const tasks = [...document.querySelectorAll('[data-mp-task]')];
  const cameras = [...document.querySelectorAll('[data-mp-camera]')];
  const video = get('video'), pause = get('pause'), signal = get('signal'), target = get('target');
  const command = {task: 'gantry', signal: 'fixed', target: 15, camera: 'auto', paused: false, run: 0};
  const bayCode = v => String(v).padStart(3, '0');
  const bay = {choices:[13,15,17], label:'目标贝位', option:bayCode, range:[-7,7],
    origin:'015 贝中心为零点，向 013 贝为正'};
  const modes = {
    gantry: {...bay, labelValue:'大车位置', camera:'大车跟随'},
    assist: {...bay, labelValue:'辅助定位', camera:'车道侧贝号'},
    trolley: {choices:[2,3,4,5], label:'目标排位', option:n => 'R0' + n, range:[-3,7],
      origin:'门架中心为零点，向动力房为正', labelValue:'小车位置', camera:'小车俯视'},
    hoist: {choices:[9,11,13], label:'目标高度', option:n => n + ' m', range:[8,14.5],
      origin:'吊具接触面相对场景零高的高度', labelValue:'起升高度', camera:'吊具跟随'}
  };
  const phases = {travel:'自动行走', fine:'微动对位', aligned:'已到位', paused:'已暂停', backup:'备用定位'};
  const metre = n => Number.isFinite(n) ? n.toFixed(3) + ' m' : '—';
  const sign = (n, decimals) => (n > 0 ? '+' : '') + n.toFixed(decimals);
  const mm = n => sign(n * 1000, 1) + ' mm';
  const visible = () => active && !document.hidden;
  let active = false, timer, request, current, started;

  function text(id, value) {
    const node = get(id);
    if (node.textContent !== value) node.textContent = value;
  }
  function status(state, label) {
    get('status').dataset.status = state;
    text('status', label);
  }
  function configure() {
    const {task, camera, paused} = command, mode = modes[task];
    for (const button of tasks) {
      const on = button.dataset.mpTask === task;
      button.setAttribute('aria-pressed', String(on));
      if (on) text('heading', button.querySelector('strong').textContent);
    }
    for (const button of cameras) {
      button.hidden = button.dataset.mpCamera === 'antenna' && task !== 'gantry';
      button.setAttribute('aria-pressed', String(button.dataset.mpCamera === camera));
    }
    cameras[0].textContent = mode.camera;
    get('condition').hidden = mode.choices !== bay.choices;
    signal.value = command.signal;
    text('label', mode.labelValue);
    text('origin', mode.origin);
    text('target-label', mode.label);
    text('extra-label', get('condition').hidden ? '目标位置' : '当前贝位');
    text('pause', paused ? '继续' : '暂停');
    if (target.dataset.task !== task) {
      target.replaceChildren(...mode.choices.map(v => new Option(mode.option(v), String(v))));
      target.dataset.task = task;
    }
    target.value = String(command.target);
    target.disabled = pause.disabled = command.signal === 'backup';
    const info = {
      fixed:['双天线融合定位', 'RTK1 与 RTK2 共同估算位置和航向。结合地面贝号与箱角线，自动行走至目标贝位并微动对位。'],
      delay:['卫星观测超时', '暂时剔除延迟的卫星数据，使用地面贝号与箱角线估计位置。信号恢复后重新融合双天线数据。'],
      lost:['卫星信号中断', '通过备用相机识别地面贝号，结合箱角线短时辅助对位。偏移与航向由模拟箱角观测估算。'],
      backup:['主电源失电', '大车停止运动。仅模拟备用电源维持的贝号相机，反馈所在贝位和粗略位置。恢复供电后继续对位。']
    };
    if (task === 'assist' && command.signal === 'fixed') {
      info.fixed = ['车道侧贝号识别', '识别集卡车道与堆场之间的两位贝号，根据字形位置和箱角线估计大车位置。可切换卫星延迟或中断，观察辅助定位接管。'];
    }
    const [title, note] = task === 'trolley'
      ? ['绝对值编码器定位', '按方案模拟绝对值编码器反馈，控制小车向目标排位移动。外四 L23、L24 为毫米波定位雷达，单独模拟测距作对照。']
      : task === 'hoist'
        ? ['编码器与 3D 激光冗余校验', '模拟绝对值编码器作为起升闭环的主反馈，使用 L5 激光雷达独立校验吊具高度。']
        : info[command.signal];
    text('mode', title);
    text('note', note);
  }

  function readings(rows) {
    const list = get('readings');
    if (list.childElementCount !== rows.length) {
      list.replaceChildren(...rows.map(() => {
        const row = document.createElement('div');
        row.append(document.createElement('dt'), document.createElement('dd'));
        return row;
      }));
    }
    rows.forEach(([label,value], i) => {
      const row = list.children[i];
      if (row.firstChild.textContent !== label) row.firstChild.textContent = label;
      row.lastChild.textContent = value;
    });
  }
  function plot(errors, row) {
    const limit = row.limit * 1000;
    const cap = Math.max(limit, ...errors.map(v => Math.abs(v) * .8));
    const half = 38 * limit / cap;
    const area = get('plot').querySelector('rect');
    area.setAttribute('y', 53 - half);
    area.setAttribute('height', 2 * half);
    get('plot').querySelector('.mp-limits').setAttribute('d', 'M1 ' + (53-half) + 'H307M1 ' + (53+half) + 'H307');
    for (const id of ['high','low']) {
      text(id,(id === 'high' ? '+' : '−') + limit);
      get(id).setAttribute('y', 57 + (id === 'high' ? -half : half));
    }
    const points = errors.map((v,i) => [307 - (errors.length - i - 1) * 306 / 99, 53 - 38*v/cap]);
    get('line').setAttribute('points', points.join(' '));
    const dot = get('last');
    dot.removeAttribute('hidden');
    dot.setAttribute('cx',307);
    dot.setAttribute('cy',points.at(-1)[1]);
    get('error').dataset.ok = String(row.ok);
    text('error', mm(row.error) + (row.ok ? ' · 范围内' : ' · 超出目标'));
    text('score', '范围内 ' + errors.filter(v => Math.abs(v) <= limit).length + ' / ' + errors.length);
  }
  // MJPEG and telemetry arrive independently. Display the same decoded
  // frame that we inspect for strokes. Tracking never changes the reading.
  const frame = document.createElement('canvas');
  frame.hidden = true;
  frame.setAttribute('aria-hidden', 'true');
  get('overlay').prepend(frame);
  const preview = frame.getContext('2d', {alpha:false});
  const band = document.createElement('canvas');
  band.width = 800;
  band.height = 40;
  const pixels = band.getContext('2d', {willReadFrequently:true});
  function visibleWord(x, y) {
    const {width, height} = frame;
    const scale = width / band.width;
    pixels.drawImage(frame, 0, y*height - 20*scale, width, 40*scale, 0, 0, band.width, band.height);
    const data = pixels.getImageData(0, 0, band.width, band.height).data;
    const groups = [];
    for (let col = 6; col < band.width-6; col++) {
      let strokes = 0;
      for (let i = 4*col + 1; i < data.length; i += band.width*4) {
        if (data[i] > Math.max(data[i-24],data[i+24]) + 18) strokes++;
      }
      if (strokes < 3) continue;
      if (!groups.length || col - groups.at(-1).last > 45) groups.push({first:col, last:col});
      else groups.at(-1).last = col;
    }
    const words = groups.filter(g => g.last - g.first >= 30 && g.last - g.first <= 55)
      .map(g => (g.first + g.last + 1) / (2 * band.width))
      .filter(center => Math.abs(center - x) < .3);
    return words.sort((a,b) => Math.abs(a-x) - Math.abs(b-x))[0];
  }
  let tracking, lastFrame = 0;
  function stopTracking() {
    cancelAnimationFrame(tracking);
    tracking = undefined;
    frame.hidden = true;
    lastFrame = 0;
  }
  function trackBay(now) {
    const pin = get('pins').querySelector('[data-bay]');
    const coords = pin && current?.position?.pins[pin.dataset.bay];
    if (!coords || !visible() || video.hidden) return stopTracking();
    tracking = requestAnimationFrame(trackBay);
    const width = video.naturalWidth, height = video.naturalHeight;
    if (!width || !height || now - lastFrame < 32) return;
    lastFrame = now;
    if (frame.width !== width || frame.height !== height) {
      frame.width = width;
      frame.height = height;
    }
    preview.drawImage(video, 0, 0);
    frame.hidden = false;
    const center = visibleWord(...coords);
    pin.hidden = center === undefined;
    if (!pin.hidden) pin.style.left = center * 100 + '%';
  }
  function annotate(p) {
    const pins = get('pins');
    const names = Object.keys(p.pins);
    if (pins.dataset.keys !== names.join(',')) {
      pins.dataset.keys = names.join(',');
      pins.replaceChildren(...names.map(name => {
        const pin = document.createElement('span');
        if (/^\d+$/.test(name)) pin.dataset.bay = name;
        else pin.textContent = ({hoist:'吊具', trolley:'小车'})[name] || name;
        return pin;
      }));
    }
    names.forEach((key,i) => {
      const [x,y] = p.pins[key], pin = pins.children[i];
      pin.style.top = y*100 + '%';
      if (pin.hasAttribute('data-bay') && preview && pixels) {
        if (!pin.style.left) pin.hidden = true;
        if (tracking === undefined) tracking = requestAnimationFrame(trackBay);
      } else {
        pin.style.left = x*100 + '%';
      }
    });
    const [low,high] = modes[p.task].range;
    for (const [id,n] of [['marker',p[p.task].fused],['goal',p.goal]]) {
      get(id).style.left = Math.max(0, Math.min(100, 100*(n-low)/(high-low))) + '%';
    }
  }
  function render(p) {
    const row = p[p.task], inputs = row.sources;
    const axis = p.task === 'trolley' || p.task === 'hoist';
    const phase = p.phase === 'travel' && axis ? (p.task === 'hoist' ? '起升调高' : '小车横移') : phases[p.phase];
    const backup = p.signal === 'backup';
    status(p.phase === 'paused' || p.coarse ? 'opening' : 'playing',
      p.phase === 'paused' ? phase : backup ? '主电源失电' : p.coarse ? '辅助接管' : '定位中');
    text('phase', '4C · ' + phase);
    text('time', (p.tick / 10).toFixed(1) + ' s');
    text('value', metre(row.fused));
    text('extra', axis ? metre(p.goal) : '4C / ' + bayCode(p.bay));
    text('remaining', '距目标 ' + metre(Math.abs(p.goal - row.fused)));
    get('source').dataset.backup = String(p.coarse);
    text('source', axis ? '模拟绝对值编码器' : backup ? '备用相机 · 粗定位' :
      p.coarse || p.task === 'assist' ? '贝号 + 箱角线' : '双 RTK + 视觉');
    const rows = [['场景真值',metre(row.truth)]];
    if (axis) {
      const trolley = p.task === 'trolley';
      rows.push(['编码器反馈',metre(inputs.encoder)], [trolley ? 'L23 / L24 测距' : 'L5 激光测高',metre(trolley ? inputs.radar : inputs.L5)],
        ['校验差值',mm(row.checkError)], ['冗余校验',row.checkOk ? '一致' : '差值超限']);
    } else {
      if (p.task === 'assist') rows.push(['车道侧读号', String(p.bay)]);
      if (p.task === 'gantry' && !backup) {
        rows.push(['RTK1 / RTK2 折算位置', p.coarse ? (p.signal === 'lost' ? '信号中断' : '延迟剔除') :
          inputs.RTK1.toFixed(3) + ' / ' + inputs.RTK2.toFixed(3) + ' m']);
      }
      rows.push(['贝号视觉定位',metre(inputs.bay)]);
      if (p.task === 'assist' || backup) rows.push(['相对贝中心',mm(p.bayDelta)]);
      if (!backup) rows.push(['箱角线定位',metre(inputs.corner)], ['横向偏移',mm(p.offset.fused)],
        ['航向偏角',sign(p.heading.fused,2) + '°']);
    }
    readings(rows);
    plot(p.errors, row);
    annotate(p);
  }

  function clearStream(message) {
    stopTracking();
    current = null;
    video.hidden = get('overlay').hidden = true;
    video.removeAttribute('src');
    get('wait').hidden = false;
    status(message ? 'offline' : 'opening', message ? '等待重连' : '正在连接');
    text('loading',message ? '正在重新连接' : '正在加载定位视口');
    text('message',message || '等待 Omniverse RTX 首帧');
    for (const name of ['source','error','score','high','low']) text(name,'');
    for (const name of ['value','extra','remaining']) text(name,'—');
    get('line').removeAttribute('points');
    get('last').setAttribute('hidden','');
    get('readings').replaceChildren();
    text('spec','Omniverse RTX');
  }
  function show() {
    if (!visible() || !current || !video.naturalWidth || !current.position) return;
    get('wait').hidden = true;
    video.hidden = get('overlay').hidden = false;
    render(current.position);
    text('spec','Omniverse RTX · ' + current.width + ' × ' + current.height);
  }
  async function poll() {
    if (!visible() || request) return;
    const controller = request = new AbortController();
    const timeout = setTimeout(() => controller.abort(), 30000);
    let delay = command.paused ? 700 : 100;
    try {
      const response = await window.sim2realFetch('/api/sim2real/msps', {method:'POST', headers:{'Content-Type':'application/json'},
        body:JSON.stringify(command), signal:controller.signal});
      if (request !== controller) return;
      if (response.status === 401) { location.assign('/login'); return; }
      const result = await response.json();
      if (request !== controller) return;
      if (!response.ok) throw Error(result.detail || '定位服务暂不可用');
      if (!result.streamReady) {
        if (current) clearStream();
      } else if (current?.viewId !== result.viewId) {
        current = result;
        started = Date.now();
        video.src = '/api/sim2real/msps-stream?view=' + encodeURIComponent(result.viewId) + '&t=' + started;
      } else {
        current = result;
        if (video.hidden && Date.now() - started > 12500) throw Error('定位视频加载超时');
        show();
      }
    } catch (error) {
      if (request === controller) { clearStream(error.message); delay = 1600; }
    } finally {
      clearTimeout(timeout);
      if (request === controller) {
        request = null;
        timer = setTimeout(poll, delay);
      }
    }
  }
  function refresh() {
    clearTimeout(timer);
    request?.abort();
    request = null;
    clearStream();
    configure();
    if (visible()) poll();
  }
  for (const item of tasks) item.addEventListener('click', () => {
    const task = item.dataset.mpTask;
    if (command.task === task) return;
    const keepBay = !get('condition').hidden && ['gantry','assist'].includes(task);
    command.task = task;
    if (!keepBay) { command.target = {trolley:5,hoist:9}[task] || 15; command.signal = 'fixed'; }
    command.paused = false;
    command.camera = 'auto';
    refresh();
  });
  for (const item of cameras) item.onclick = () => {
    if (command.camera === item.dataset.mpCamera) return;
    command.camera = item.dataset.mpCamera;
    refresh();
  };
  signal.onchange = () => { command.signal = signal.value; command.paused = false; refresh(); };
  target.onchange = () => { command.target = Number(target.value); command.paused = false; refresh(); };
  pause.onclick = () => { command.paused = !command.paused; refresh(); };
  get('reset').onclick = () => { command.run++; command.paused = false; refresh(); };
  video.onload = show;
  video.onerror = () => { if (current) clearStream('视频已中断'); };
  window.mspsWorkbench = {setActive(value) {
    if (active !== value) { active = value; refresh(); }
  }};
})();
