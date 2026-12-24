(() => {
  'use strict';

  const get = key => document.getElementById('amls-' + key);
  const write = (key, value) => {
    const node = get(key);
    if (node.textContent !== value) node.textContent = value;
  };
  const tasks = document.querySelectorAll('[data-amls-task]');
  const cameras = document.querySelectorAll('[data-amls-camera]');
  const frame = get('frame'), still = get('still'), pause = get('pause');
  const area = get('area'), tier = get('tier'), attempts = get('attempts'), sample = get('sample');
  const stages = [...get('steps').children];
  const overlay = get('overlay'), annotation = get('annotation'), history = get('history');
  // The four display channels follow the operator's mosaic. Contact data stays in RTG order.
  const contacts = [...cameras].filter(button => button.dataset.corner).map((button, index) => {
    const {corner, sensor, amlsCamera} = button.dataset;
    const label = amlsCamera + ' · ' + corner;
    button.title = corner + '（联屏' + ['左上', '右上', '左下', '右下'][index] + '）';
    const tile = document.createElement('button');
    tile.type = 'button';
    tile.title = '放大 ' + label;
    tile.setAttribute('aria-label', tile.title);
    const badge = document.createElement('span');
    badge.textContent = label;
    tile.append(badge);
    tile.addEventListener('click', () => {
      button.focus({preventScroll:true});
      button.click();
    });
    get('quad').append(tile);
    const node = document.createElement('span');
    get('contact').append(node);
    return {node, sensor, label};
  });
  const modes = {
    plan:{camera:'overview', title:'作业规划', guide:'根据 C3 画面定位目标与吊具，完成对位后结束规划。'},
    auto:{camera:'C3', title:'抓放控制', guide:'仿真控制器根据对位偏差调整位置，通过 Q 学习选择下降档位。'},
    landing:{camera:'quad', title:'着箱控制', guide:'检查四角接触与闭锁状态。着箱异常时，在尝试上限内重新对位。'},
  };
  const states = {running:'进行中', success:'成功', fault:'失败', retry:'重试中', waiting:'等待中'};
  const marks = Array.from({length:8}, (_, i) => {
    const el = document.createElementNS('http://www.w3.org/2000/svg', i < 4 ? 'rect' : 'circle');
    if (i < 4) {
      el.setAttribute('width', 36);
      el.setAttribute('height', 36);
      el.setAttribute('x', -18);
      el.setAttribute('y', -18);
    } else el.setAttribute('r', 10);
    get('markers').append(el);
    return el;
  });
  let task = 'plan', camera = modes.plan.camera, run = 0, yardTier = tier.value;
  let active = false, paused = false, timer, request, data, started, retryAt = 0;
  let gapTimer;
  const live = () => active && !document.hidden && !paused;
  const cinema = window.sim2realCinema(get, connect);

  function settings() {
    const yard = area.value === 'yard';
    return {
      task, area:area.value, operation:get('operation').value, feet:Number(get('feet').value),
      tier:yard ? Number(tier.value) : 1, sample:task === 'plan' ? 'normal' : sample.value,
      attempts:task === 'plan' ? (yard ? 3 : 1) : Number(attempts.value), run, camera,
    };
  }

  function configure() {
    const {tier, area} = settings();
    const plan = task === 'plan';
    for (const button of tasks) button.setAttribute('aria-pressed', String(button.dataset.amlsTask === task));
    for (const button of cameras) {
      const selected = button.dataset.amlsCamera === camera;
      button.setAttribute('aria-pressed', String(selected));
      if (selected) {
        const code = camera.startsWith('C') ? camera + ' · ' : '';
        const name = code + (button.dataset.corner || button.title);
        write('heading', 'RTG220 · ' + name);
        frame.alt = 'RTG220 ' + name + '实时视频';
      }
    }
    get('legend').hidden = camera !== 'C3';
    get('source').hidden = camera === 'C3';
    sample.parentElement.hidden = attempts.parentElement.hidden = get('sensors').hidden = plan;
    stages.forEach((item, i) => { item.hidden = plan && i > 1; });
    write('title', modes[task].title);
    write('guide', modes[task].guide);
    write('limit-label', area === 'yard' ? '每层尝试上限' : '车道尝试上限');
    const tolerance = area !== 'yard' ? '车道对位小车、大车均 <20 mm' :
      tier === 1 ? '首层 ±50 mm，地标偏差 <30 mm' :
        '叠箱小车 <25 mm、大车 <35 mm，累计偏差 <50 mm';
    write('threshold', '仿真阈值　' + tolerance + (plan ? '' : '，着箱各角 ≤20 mm'));
  }

  function position(node, point) {
    node.toggleAttribute('hidden', !point);
    if (point) node.setAttribute('transform', 'translate(' + point[0] * 1600 + ' ' + point[1] * 900 + ')');
  }

  function annotate(result) {
    const picture = !frame.hidden || !still.hidden;
    get('quad').hidden = !picture || camera !== 'quad';
    annotation.toggleAttribute('hidden', !picture || !overlay.checked || camera !== 'C3' || !result);
    marks.forEach((node, i) => position(node, result?.markers?.[i]));
    position(get('center'), result?.center);
  }

  function measure(v, unit, signed = false) {
    return Number.isFinite(v) ? (signed && v > 0 ? '+' : '') + v + unit : '—';
  }

  function render(r) {
    const state = r?.status || '';
    get('readout').dataset.state = state;
    write('state', states[state] || '');
    write('phase', r?.phase || '等待读数');
    write('detail', r?.detail || '');
    write('reason', r?.reason && !r.detail?.includes(r.reason) ? r.reason : '');
    write('attempt', task !== 'plan' && r?.attempt ? '尝试 ' + r.attempt + ' / ' + r.limit : '');
    write('result-frame', r?.sourceFrame != null ? 'C3 识别帧 ' + r.sourceFrame : '');
    write('locked', typeof r?.locked !== 'boolean' ? '—' : r.locked ? '吊具已闭锁' : '吊具未闭锁');
    write('gap', measure(r?.gap, ' mm'));
    write('speed-title', r?.speed < 0 ? '起升速度' : '下降速度');
    write('speed', measure(r?.speed < 0 ? -r.speed : r?.speed, ' m/s'));
    ['x','y','yaw'].forEach((key, i) => {
      const unit = key === 'yaw' ? '°' : ' mm';
      write('goal-' + key, measure(r?.target?.[i], unit));
      write(key, measure(r?.[key], unit, true));
    });
    contacts.forEach(({node, sensor, label}) => {
      const touch = r?.contact?.[sensor];
      node.dataset.contact = typeof touch === 'boolean' ? String(touch) : '';
      node.textContent = label + ' ' + (touch === true ? '接触' : touch === false ? '未接触' : '—');
    });
    stages.forEach((step, i) => {
      const current = r?.stage === i;
      step.dataset.state = current ? 'current' : r?.stage > i ? 'done' : '';
      if (current) step.setAttribute('aria-current', 'step');
      else step.removeAttribute('aria-current');
    });
    const events = (r?.history || []).slice(-4).reverse();
    if (history.children.length !== events.length || events.some((text, i) => history.children[i].textContent !== text)) {
      history.replaceChildren(...events.map(text => {
        const item = document.createElement('li');
        item.textContent = text;
        return item;
      }));
      history.scrollTop = 0;
    }
    annotate(r);
  }

  function status(mode, text) {
    get('status').dataset.status = mode;
    write('status', text);
  }

  function disconnect() {
    cinema.hide();
    clearTimeout(gapTimer);
    gapTimer = undefined;
    data = null;
    frame.hidden = true;
    frame.removeAttribute('src');
  }

  function stop() {
    clearTimeout(timer);
    request?.abort();
    request = null;
    disconnect();
  }

  function waiting(error) {
    disconnect();
    still.hidden = true;
    pause.disabled = true;
    get('placeholder').hidden = false;
    status(error ? 'offline' : 'opening', error ? '等待重连' : '正在连接');
    write('loading', error ? '正在重新连接' : '正在连接相机');
    write('message', error || '等待 Omniverse RTX 首帧');
    write('spec', 'Omniverse RTX · MJPEG');
    render(null);
  }

  function showFrame() {
    if (!live() || !data || !frame.naturalWidth) return;
    frame.hidden = false;
    const moving = cinema.show(data.tour);
    pause.disabled = moving;
    get('placeholder').hidden = true;
    get('stage').style.aspectRatio = frame.naturalWidth + ' / ' + frame.naturalHeight;
    status('playing', moving ? '机位展示中' : '实时仿真');
    const rate = data.fps > 0 ? ' · ' + data.fps.toFixed(1) + ' fps' : '';
    write('spec', 'Omniverse RTX · ' + frame.naturalWidth + ' × ' + frame.naturalHeight + rate + ' · 视频帧 ' + data.frame);
    render(data.recognition);
  }

  function streamError() {
    if (!data) return;
    retryAt = Date.now() + 1000;
    waiting('作业视频流已中断。');
  }

  function update(next) {
    if (Date.now() < retryAt) return;
    // The same MJPEG connection stays open while the next pass warms up.
    // Keep the decoded image briefly, never its old measurements or markers.
    if (!next.streamReady) {
      if (next.viewId !== data?.viewId || frame.hidden) return waiting();
      if (gapTimer === undefined) {
        pause.disabled = true;
        status('opening', '等待新帧');
        write('spec', '画面暂留 · 等待相机新帧');
        render(null);
        gapTimer = setTimeout(() => waiting(), 1500);
      }
      return;
    }
    clearTimeout(gapTimer);
    gapTimer = undefined;
    if (next.viewId !== data?.viewId) {
      waiting();
      data = next;
      started = Date.now();
      frame.src = '/api/sim2real/amls-stream?view=' + encodeURIComponent(next.viewId) + '&t=' + started;
    } else {
      data = next;
      if (frame.naturalWidth) showFrame();
      else if (Date.now() - started > 12000) streamError();
    }
  }

  async function poll() {
    if (!live() || request) return;
    const job = new AbortController();
    request = job;
    const timeout = setTimeout(() => job.abort(), 8000);
    let delay = 120;
    try {
      const response = await window.sim2realFetch('/api/sim2real/amls', {
        method:'POST', cache:'no-store', credentials:'same-origin', signal:job.signal,
        headers:{'Content-Type':'application/json'}, body:JSON.stringify({...settings(), ...cinema.options()}),
      });
      if (job !== request) return;
      if (response.status === 401 || (response.redirected && new URL(response.url).pathname === '/login')) {
        location.replace('/login');
        return;
      }
      const next = await response.json().catch(() => null);
      if (job !== request) return;
      if (!response.ok || !next?.viewId) throw Error(next?.detail || '自动抓放箱服务暂不可用。');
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
    const subject = {plan:'观察吊具与目标箱位', auto:'查看抓放时的对位和下降过程',
      landing:'检查角孔与锁头的接触位置'};
    cinema.select(task, camera, subject[task], camera === 'overview' || camera === 'quad');
    paused = false;
    retryAt = 0;
    write('pause', '暂停画面');
    configure();
    waiting();
    poll();
  }

  for (const button of tasks) button.addEventListener('click', () => {
    if (task === button.dataset.amlsTask) return;
    task = button.dataset.amlsTask;
    camera = modes[task].camera;
    connect();
  });
  for (const button of cameras) button.addEventListener('click', () => {
    if (camera === button.dataset.amlsCamera) return;
    camera = button.dataset.amlsCamera;
    connect();
  });
  for (const input of document.querySelectorAll('#amls select')) input.addEventListener('change', () => {
    if (input === area) {
      const yard = area.value === 'yard';
      tier.disabled = !yard;
      tier.value = yard ? yardTier : '1';
      attempts.value = yard ? '3' : '1';
    }
    if (input === tier) yardTier = tier.value;
    connect();
  });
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
    stop();
    write('pause', '恢复实时');
    status('paused', '已暂停');
  });
  overlay.addEventListener('change', () => annotation.toggleAttribute('hidden', !overlay.checked || camera !== 'C3'));
  frame.addEventListener('load', () => { if (frame.hidden) showFrame(); });
  frame.addEventListener('error', streamError);
  window.amlsWorkbench = {setActive(value) {
    active = value;
    if (!active) { cinema.reset(); stop(); }
    else if (!paused) connect();
  }};
})();
