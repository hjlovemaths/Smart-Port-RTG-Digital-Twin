(() => {
  'use strict';

  const get = key => document.getElementById('gmss-' + key);
  const text = (key, value) => {
    const node = get(key);
    if (node.textContent !== value) node.textContent = value;
  };
  const ends = ['C18', 'C19', 'C20', 'C21'];
  const cameras = {
    steer: ends,
    collision: [...ends, 'C23', 'C8', 'C9', 'C22'],
    rail: ['front', 'rear'],
  };
  const mounts = {
    C18:'电气房拖链侧', C19:'电气房非拖链侧', C20:'动力房非拖链侧', C21:'动力房拖链侧',
    C23:'电气房外侧', C8:'拖链侧门腿上方', C9:'非拖链侧门腿上方', C22:'电气房侧大车内侧中央',
    front:'拖链侧', rear:'非拖链侧',
  };
  const samples = {
    steer:{right:'初始向动力房偏 80 mm', left:'初始向电气房偏 80 mm', center:'偏移在 ±50 mm 内', outside:'偏移超过 100 mm', fault:'测距中断'},
    end:{walk:'前方行人', box:'近处工具箱', sudden:'行人突然闯入', clear:'前方无障碍'},
    outer:{walk:'外侧有人', clear:'外侧无人'},
    lane:{walk:'车道内有人', strip:'夹道内有人', clear:'车道与夹道无人'},
    rail:{normal:'正常间距', near:'距离过近', far:'距离过远', skew:'两端间距不一', fault:'测距中断'},
  };
  const rules = {
    steer:{
      heading:'横向偏移 · mm',
      ticks:[-100, -50, 0, 50, 100], meters:[''],
      hint:'负值偏向电气房，正值偏向动力房。偏移超过 50 mm 开始纠偏，超过 100 mm 停车。',
      note:'用动力房两端的模拟激光测距配合跑道黄线识别，计算偏移和航向角。四台电机的速度只用于仿真。',
    },
    end:{
      heading:'两端防护区 · 宽 2 m',
      zones:[[0, '超过 16 m', '全速'], [1, '5 m < 距离 ≤ 16 m', '100% 降至 30%'],
        [2, '4 m < 距离 ≤ 5 m', '30% 降至 0%'], [3, '距离 ≤ 4 m', '抱闸急停']],
      note:'当前机位的画面与模拟激光点云用于检测前方障碍物。选择 C23 查看电气房外侧，选择 C8、C9 或 C22 查看内侧。',
    },
    side:{
      heading:'侧面人员防护区 · 长 18 m',
      zones:[[4, '外侧 1 m', '有人缓停'], [5, '内侧 3.75 m', '有人缓停']],
      hint:'内侧包括跑道与车道之间的 1 m 夹道和 2.75 m 集卡车道。',
      note:'电气房侧面仅检测人员。选择 C18 至 C21 查看大车两端的障碍物检测与分区减速。',
    },
    rail:{
      heading:'两端激光测距 · mm',
      meters:[mounts.front, mounts.rear], ticks:[770, 920, 1070],
      hint:'任一端低于 770 mm 或高于 1070 mm，速度限制为 0%。',
      note:'画面用于观察滑触线。本仿真将激光标称读数设为 920 mm，图纸的 430 mm 是结构净空，二者分开处理。',
    },
  };
  const areaNames = {end:'大车端部', outer:'电气房外侧', lane:'集卡车道', strip:'夹道'};
  const kinds = {person:'行人', box:'工具箱', unknown:'未知障碍物'};
  const tasks = document.querySelectorAll('[data-gmss-task]');
  const frame = get('frame'), still = get('still'), pause = get('pause'), sample = get('sample');
  const annotation = get('annotation'), overlay = get('overlay');
  const views = get('views').querySelectorAll('button');
  let task = 'steer', camera = ends[0], run = 0, active = false, paused = false;
  let overview = false;
  const cinema = window.sim2realCinema(get, connect);
  let request, timer, current, started;
  const live = () => active && !document.hidden && !paused;
  const percent = n => Math.min(100, Math.max(0, n)) + '%';
  const position = n => percent(task === 'rail' ? (n - 620) / 6 : (n + 150) / 3);
  const unit = (n, suffix, digits = 0, signed = false) =>
    Number.isFinite(n) ? (signed && n > 0 ? '+' : '') + n.toFixed(digits) + suffix : '—';
  const mm = n => unit(n, ' mm');
  const speed = n => unit(n, '%', n > 0 && n < 0.1 ? 2 : 1);

  function row(label, value) {
    const pair = document.createElement('div');
    const dt = document.createElement('dt'), dd = document.createElement('dd');
    dt.textContent = label;
    dd.textContent = value;
    pair.append(dt, dd);
    return pair;
  }

  function showView() {
    const sensors = task === 'collision' && ends.includes(camera) ? camera + ' + L' + camera.slice(1) : camera;
    const source = (task === 'rail' ? '动力房内侧' : sensors) + ' · ' + mounts[camera];
    get('views').hidden = task === 'rail';
    for (const button of views) {
      button.disabled = paused;
      button.setAttribute('aria-pressed', String(button.dataset.gmssView === (overview ? 'overview' : 'sensor')));
    }
    overlay.parentElement.hidden = overview || task === 'rail';
    get('source').hidden = !overview;
    text('source', '识别机位 ' + source);
    const side = camera === 'C20' || camera === 'C21' ? '动力房侧' : '电气房侧';
    text('heading', overview ? 'RTG220 · 随车俯视 · ' + side : source);
    frame.alt = overview ? 'Omniverse RTG220 从' + side + '随车俯视行驶前方' : 'Omniverse 大车行走仿真视频';
  }

  function configure() {
    const end = ends.includes(camera);
    const mode = task !== 'collision' ? task : end ? 'end' : camera === 'C23' ? 'outer' : 'lane';
    const options = samples[mode], previous = sample.value;
    sample.replaceChildren(...Object.entries(options).map(([key, label]) => new Option(label, key)));
    if (previous in options) sample.value = previous;
    for (const button of get('cameras').children) button.setAttribute('aria-pressed', String(button.dataset.gmssCamera === camera));
    const rule = rules[mode] || rules.side;
    text('rule', rule.heading);
    text('hint', rule.hint || '');
    text('note', rule.note + ' 本页仅演示仿真控制，不向实际设备发送指令。');
    get('zones').replaceChildren(...(rule.zones || []).map(([zone, range, action]) => {
      const pair = row(range, action);
      pair.dataset.zone = zone;
      return pair;
    }));
    const gauge = get('gauge');
    gauge.dataset.task = task;
    gauge.replaceChildren();
    for (const label of rule.meters || []) {
      const meter = document.createElement('div'), track = document.createElement('div');
      meter.className = 'gmss-meter';
      track.className = 'gmss-track';
      track.append(document.createElement('i'));
      if (label) meter.append(label);
      meter.append(track);
      gauge.append(meter);
    }
    if (rule.ticks) {
      const scale = document.createElement('div');
      scale.className = 'gmss-ticks';
      for (const tick of rule.ticks) {
        const mark = document.createElement('span');
        mark.textContent = tick;
        mark.style.left = position(tick);
        scale.append(mark);
      }
      gauge.append(scale);
    }
    connect();
  }

  function selectTask(next) {
    task = next;
    if (task === 'rail') overview = false;
    camera = cameras[task][0];
    sample.value = '';
    for (const item of tasks) item.setAttribute('aria-pressed', String(item.dataset.gmssTask === task));
    get('cameras').replaceChildren(...cameras[task].map(id => {
      const button = document.createElement('button');
      button.className = 'button button-small';
      button.type = 'button';
      button.dataset.gmssCamera = id;
      button.textContent = task === 'rail' ? mounts[id] : id;
      button.title = mounts[id];
      button.addEventListener('click', () => {
        if (id === camera) return;
        camera = id;
        configure();
      });
      return button;
    }));
    configure();
  }

  function readings(r) {
    if (task === 'collision') {
      const values = [
        ['检测目标', kinds[r?.kind] || (r?.level === 'ok' && r.zone === 0 ? '未检出' : '—')],
        ['目标距离', unit(r?.distance, ' m', 3)], ['所在区域', r?.kind ? areaNames[r.area] : '—'],
      ];
      if (ends.includes(camera)) values.push(['点云命中', unit(r?.points, ' 点')]);
      return values;
    }
    const [front, rear] = r?.lasers || [];
    if (task === 'rail') return [['拖链侧测距', mm(front)], ['非拖链侧测距', mm(rear)]];
    const motors = i => [speed(r?.motors?.[i]), speed(r?.motors?.[i+1])].join(' / ');
    return [
      ['融合偏移', unit(r?.offset, ' mm', 0, true)], ['航向角', unit(r?.heading, '°', 2, true)],
      ['黄线偏移', unit(r?.vision, ' mm', 0, true)], ['拖链侧 / 非拖链侧', mm(front) + ' / ' + mm(rear)],
      ['电气房 M1 / M2', motors(0)], ['动力房 M3 / M4', motors(2)],
    ];
  }

  function mark(tag, attrs) {
    const item = document.createElementNS('http://www.w3.org/2000/svg', tag);
    for (const [key, value] of Object.entries(attrs)) item.setAttribute(key, value);
    annotation.append(item);
    return item;
  }

  function annotate(r) {
    annotation.replaceChildren();
    if (overview) {
      annotation.setAttribute('hidden', '');
      return;
    }
    const boxes = r?.boxes || [], lines = r?.lines || [];
    // End views project the two runway sides, then the 4, 5 and 16 m crossbars.
    const end = task === 'collision' && ends.includes(camera) && lines.length === 5;
    const targetRight = Math.max(0, ...boxes.map(([x,,w]) => x + w));
    lines.forEach(([[x1,y1],[x2,y2]], i) => {
      const distance = end && [4, 5, 16][i - 2];
      if (distance) {
        // Keep the dashed crossbar out of the detected obstacle's silhouette.
        const crossing = boxes.find(([,y,,h]) => y <= y2 && y2 <= y + h);
        const [left, right] = [Math.min(x1,x2), Math.max(x1,x2)];
        const segments = crossing ? [[left, crossing[0]], [crossing[0] + crossing[2], right]] : [[left, right]];
        for (const [start,stop] of segments) {
          if (start < right && stop > left) {
            mark('line', {x1:Math.max(left,start), y1, x2:Math.min(right,stop), y2, 'data-range':distance});
          }
        }
        const x = Math.max(right, targetRight) + 18;
        mark('text', {x, y:y2, 'data-range':distance}).textContent = distance + ' m';
      } else if (task === 'steer') {
        mark('line', {x1,y1,x2,y2, class:'gmss-edge'});
        for (const [cx,cy] of [[x1,y1],[x2,y2]]) mark('circle', {cx,cy,r:6});
      } else mark('line', {x1,y1,x2,y2});
    });
    for (const [x,y,width,height] of boxes) mark('rect', {x,y,width,height});
    annotation.toggleAttribute('hidden', !overlay.checked || !annotation.childElementCount);
  }

  function render(r) {
    get('workspace').dataset.level = get('readout').dataset.level = r?.level || 'unknown';
    text('title', r?.title || '等待读数');
    text('detail', r?.detail || '');
    text('result-frame', r ? '检测帧 ' + r.frame : '');
    text('speed', speed(r?.speed));
    text('travel', unit(r?.travel, ' m', 2));
    get('speed-fill').style.width = percent(r?.speed || 0);
    get('metrics').replaceChildren(...readings(r).map(([key, value]) => row(key, value)));
    for (const zone of get('zones').children) {
      if (r?.level !== 'unknown' && Number(zone.dataset.zone) === r?.zone) zone.setAttribute('aria-current', 'step');
      else zone.removeAttribute('aria-current');
    }
    const values = task === 'steer' ? [r?.offset] : r?.lasers || [];
    get('gauge').querySelectorAll('i').forEach((pin, index) => {
      pin.hidden = !Number.isFinite(values[index]);
      if (!pin.hidden) pin.style.left = position(values[index]);
    });
    annotate(r);
  }

  function status(name, label) {
    get('status').dataset.status = name;
    text('status', label);
  }

  function clearStream() {
    cinema.hide();
    current = null;
    frame.hidden = true;
    frame.removeAttribute('src');
  }

  function stop() {
    clearTimeout(timer);
    request?.abort();
    request = null;
    clearStream();
  }

  function waiting(message) {
    clearStream();
    pause.disabled = still.hidden = true;
    get('placeholder').hidden = false;
    status(message ? 'offline' : 'opening', message ? '等待重连' : '正在连接');
    text('loading', message ? '正在重新连接' : overview ? '正在连接随车俯视画面' : '正在连接仿真视口');
    text('message', message || '等待 Omniverse RTX 首帧');
    text('spec', 'Omniverse RTX · MJPEG');
    render(null);
  }

  function showFrame() {
    if (!live() || !current || !frame.naturalWidth) return;
    get('placeholder').hidden = true;
    frame.hidden = false;
    const moving = cinema.show(current.tour);
    pause.disabled = moving;
    status('playing', moving ? '机位展示中' : '实时仿真');
    const fps = current.fps > 0 ? ' · ' + current.fps.toFixed(1) + ' fps' : '';
    text('spec', frame.naturalWidth + ' × ' + frame.naturalHeight + fps + ' · 视频帧 ' + current.frame);
    render(current.recognition);
  }

  function update(next) {
    if (!next.streamReady) return waiting();
    if (next.viewId !== current?.viewId) {
      waiting();
      current = next;
      started = Date.now();
      frame.src = '/api/sim2real/gmss-stream?view=' + encodeURIComponent(next.viewId) + '&t=' + started;
    } else {
      current = next;
      if (frame.naturalWidth) showFrame();
      else if (Date.now() - started > 12000) throw Error('视频加载超时。');
    }
  }

  async function poll() {
    if (!live() || request) return;
    const job = request = new AbortController();
    const timeout = setTimeout(() => job.abort(), 8000);
    let delay = 150;
    try {
      const selection = {task,camera,sample:sample.value,run,...cinema.options()};
      if (overview) selection.view = 'overview';
      const response = await window.sim2realFetch('/api/sim2real/gmss', {
        method:'POST', cache:'no-store', credentials:'same-origin', signal:job.signal,
        headers:{'Content-Type':'application/json'}, body:JSON.stringify(selection),
      });
      if (job !== request) return;
      if (response.status === 401 || (response.redirected && new URL(response.url).pathname === '/login')) {
        location.replace('/login');
        return;
      }
      const next = await response.json().catch(() => null);
      if (job !== request) return;
      if (!response.ok || !next?.viewId) throw Error(next?.detail || '大车行走安全服务暂不可用。');
      update(next);
      if (next.tour) delay = 95;
    } catch (error) {
      if (job !== request) return;
      delay = 2000;
      waiting(error.name === 'AbortError' ? '相机响应超时。' : error.message);
    } finally {
      clearTimeout(timeout);
      if (job === request) {
        request = null;
        timer = setTimeout(poll, delay);
      }
    }
  }

  function connect() {
    stop();
    const subject = task === 'steer' ? '观察车轮与跑道黄线的偏移' : task === 'rail' ? '查看测距仪与滑触线的间距' :
      ends.includes(camera) ? '查看大车前方的障碍物' : '查看侧面防护区内的人员';
    cinema.select(task, camera, subject, overview);
    paused = false;
    showView();
    text('pause', '暂停画面');
    waiting();
    poll();
  }

  for (const button of tasks) button.addEventListener('click', () => {
    if (button.dataset.gmssTask !== task) selectTask(button.dataset.gmssTask);
  });
  function changeView(next) {
    if (!live() || task === 'rail' || overview === next) return;
    overview = next;
    connect();
  }
  for (const button of views) button.addEventListener('click', () => changeView(button.dataset.gmssView === 'overview'));
  window.addEventListener('keydown', event => {
    if (!live() || task === 'rail' || event.defaultPrevented || event.repeat || event.isComposing ||
        event.ctrlKey || event.metaKey || event.altKey || event.shiftKey ||
        (event.code !== 'KeyV' && !/^[vV]$/.test(event.key)) ||
        event.target.isContentEditable || event.target.matches?.('input, textarea, [role="textbox"]')) return;
    event.preventDefault();
    changeView(!overview);
  });
  sample.addEventListener('change', connect);
  get('restart').addEventListener('click', () => {
    run = (run + 1) % 2147483648;
    connect();
  });
  pause.addEventListener('click', () => {
    if (paused) return connect();
    still.width = frame.naturalWidth;
    still.height = frame.naturalHeight;
    still.getContext('2d').drawImage(frame, 0, 0);
    still.hidden = false;
    paused = true;
    showView();
    stop();
    status('paused', '已暂停');
    text('pause', '恢复实时');
  });
  overlay.addEventListener('change', () => annotation.toggleAttribute('hidden', !overlay.checked || !annotation.childElementCount));
  frame.addEventListener('load', () => { if (frame.hidden) showFrame(); });
  frame.addEventListener('error', () => { if (current) waiting('大车行走视频已中断。'); });
  window.gmssWorkbench = {setActive(value) {
    active = value;
    if (!active) cinema.reset();
    if (!active || paused) stop();
    else if (sample.options.length) connect();
    else selectTask(task);
  }};
})();
