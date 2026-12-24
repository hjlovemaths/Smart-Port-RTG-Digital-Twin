(() => {
  'use strict';

  const get = id => document.getElementById('cpgs-' + id);
  const buttons = [...document.querySelectorAll('[data-cpgs-mode]')];
  const modes = Object.fromEntries(buttons.map(el => [el.dataset.cpgsMode, el.textContent.trim()]));
  const frame = get('frame'), still = get('still'), pause = get('pause'), overlay = get('overlay');
  const cameraButton = get('camera');
  const cinema = window.sim2realCinema(get, connect);
  const lane = get('lane'), truck = get('truck'), slot = get('slot');
  const sign = get('sign'), light = get('light');
  const visible = () => active && !document.hidden && !paused;
  let active = false, paused = false, mode = 'auto', run = 0;
  let camera = 'overhead', switchingUntil = 0;
  let request, timer, data, started, retryAt = 0;

  function write(name, text) {
    const el = get(name);
    if (el.textContent !== text) el.textContent = text;
  }

  function status(state, title) {
    get('status').dataset.status = state;
    write('status', title);
  }

  function screen(result) {
    const state = result?.state || '';
    get('state').dataset.state = state;
    write('state', modes[state] || '等待信号');
    const signal = result?.light || 'off';
    light.dataset.light = signal;
    light.setAttribute('aria-label', {red:'红灯', green:'绿灯', off:'信号灯未亮'}[signal]);
    write('instruction', result?.instruction || '—');
    sign.dataset.color = result?.color || '';
    const text = result?.text || '';
    if (sign.textContent === text) return;

    // Keep the truck ID on a separate line from the container length.
    // Lay out the exact strings from the controller, never the test inputs.
    const split = {idle:'无关人员', standby:'请注意', fault:'暂停', guiding:'引导中',
      aligned:'引导到位', complete:'作业完成'};
    let at = text.indexOf(split[state]);
    if (state === 'guiding') at = text.search(/(?:[前后]20|40)尺/);
    else if (at >= 0 && (state === 'aligned' || state === 'complete')) at += split[state].length;
    const lines = at > 0 ? [text.slice(0, at), text.slice(at)] : [text];
    sign.replaceChildren(...lines.map(line => {
      const el = document.createElement('span');
      el.textContent = line;
      return el;
    }));
  }

  function outline(id, vertices) {
    const poly = get(id);
    poly.toggleAttribute('hidden', !vertices);
    if (!vertices) return;
    const pixels = vertices.map((v, i) => v * (i % 2 ? 900 : 1600));
    poly.setAttribute('points', pixels.join(' '));
    return pixels;
  }

  function annotate(result) {
    const target = outline('target', result?.target);
    get('cross').toggleAttribute('hidden', !target);
    if (target) {
      const x = (target[0] + target[2] + target[4] + target[6]) / 4;
      const y = (target[1] + target[3] + target[5] + target[7]) / 4;
      get('cross').setAttribute('transform', 'translate(' + x + ' ' + y + ')');
    }
    outline('polygon', result?.polygon);
    const center = get('center');
    center.toggleAttribute('hidden', !result?.center);
    if (result?.center) {
      center.setAttribute('cx', result.center[0] * 1600);
      center.setAttribute('cy', result.center[1] * 900);
    }
    showAnnotation();
  }

  function showAnnotation() {
    get('annotation').toggleAttribute('hidden', camera !== 'overhead' || !overlay.checked ||
      (frame.hidden && still.hidden) || get('target').hasAttribute('hidden'));
  }

  function render(result) {
    screen(result);
    annotate(result);
    write('result-frame', result ? '识别帧 ' + result.frame : '');
    write('vehicle', result?.vehicle || '—');
    for (const field of ['longitudinal', 'lateral', 'yaw']) {
      const v = result?.[field];
      const unit = field === 'yaw' ? '°' : ' cm';
      write(field, Number.isFinite(v) ? (v > 0 ? '+' : '') + v + unit : '—');
    }
  }

  function disconnect() {
    cinema.hide();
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

  function waiting(error, recognition) {
    disconnect();
    still.hidden = true;
    pause.disabled = true;
    get('placeholder').hidden = false;
    if (error) switchingUntil = 0;
    const switching = Date.now() < switchingUntil;
    status(error ? 'offline' : 'opening', error ? '等待重连' : '正在连接');
    write('loading', error ? '正在重新连接' : switching ? '正在切换视角' :
      camera === 'driver' ? '正在连接司机视角' : '正在连接岸桥相机');
    write('message', error || '等待 Omniverse RTX 首帧');
    write('spec', 'Omniverse RTX · MJPEG');
    // The overhead reader keeps running while the other viewport opens.
    if (!switching) render(null);
    else if (recognition !== undefined) render(recognition);
    else showAnnotation();
  }

  function showFrame() {
    if (!visible() || !data || !frame.naturalWidth) return;
    switchingUntil = 0;
    frame.hidden = false;
    const moving = cinema.show(data.tour);
    pause.disabled = moving;
    get('placeholder').hidden = true;
    get('stage').style.aspectRatio = frame.naturalWidth + ' / ' + frame.naturalHeight;
    status('playing', moving ? '机位展示中' : '实时定位中');
    const rate = data.fps > 0 ? ' · ' + data.fps.toFixed(1) + ' fps' : '';
    write('spec', 'Omniverse RTX · ' + frame.naturalWidth + ' × ' + frame.naturalHeight + rate + ' · 视频帧 ' + data.frame);
    render(data.recognition);
  }

  function streamError() {
    if (!data) return;
    retryAt = Date.now() + 1000;
    waiting('岸桥视频流已中断。');
  }

  function update(next) {
    if (Date.now() < retryAt) return;
    if (!next.streamReady) return waiting(null, next.recognition);
    if (next.viewId !== data?.viewId) {
      waiting(null, next.recognition);
      data = next;
      started = Date.now();
      frame.src = '/api/sim2real/cpgs-stream?view=' + encodeURIComponent(next.viewId) + '&t=' + started;
    } else {
      data = next;
      if (frame.naturalWidth) showFrame();
      else if (Date.now() - started > 12000) streamError();
      else if (switchingUntil) render(Date.now() < switchingUntil ? next.recognition : null);
    }
  }

  async function poll() {
    if (!visible() || request) return;
    const job = new AbortController();
    request = job;
    const timeout = setTimeout(() => job.abort(), 8000);
    let delay = 120;
    try {
      const response = await window.sim2realFetch('/api/sim2real/cpgs', {
        method:'POST', cache:'no-store', credentials:'same-origin', signal:job.signal,
        headers:{'Content-Type':'application/json'},
        body:JSON.stringify({lane:Number(lane.value), truck:truck.value, slot:slot.value, mode, run, camera,
          ...cinema.options()}),
      });
      if (job !== request) return;
      if (response.status === 401 || (response.redirected && new URL(response.url).pathname === '/login')) {
        location.replace('/login');
        return;
      }
      const next = await response.json().catch(() => null);
      if (job !== request) return;
      if (!response.ok || !next?.viewId) throw Error(next?.detail || '集卡引导服务暂不可用。');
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

  function connect(nextCamera = camera) {
    stop();
    switchingUntil = camera !== nextCamera ? Date.now() + 8000 : 0;
    camera = nextCamera;
    const driver = camera === 'driver';
    cinema.select(lane.value, driver ? '驾驶室' : 'STS_08',
      driver ? '从驾驶室查看引导屏' : '观察集卡与目标箱位的对齐情况');
    write('heading', driver ? 'STS_08 · 司机视角' : 'STS_08 · 岸桥俯视');
    write('next-view', driver ? '岸桥俯视' : '司机视角');
    frame.alt = driver ? 'Omniverse 集卡司机侧视引导屏实时视频' : 'Omniverse 岸桥下集卡车道实时视频';
    get('legend').hidden = driver;
    get('driver-note').hidden = !driver;
    cameraButton.disabled = false;
    paused = false;
    retryAt = 0;
    for (const button of buttons) button.setAttribute('aria-pressed', String(button.dataset.cpgsMode === mode));
    write('pause', '暂停画面');
    waiting();
    poll();
  }

  for (const button of buttons) button.addEventListener('click', () => {
    if (mode === button.dataset.cpgsMode) return;
    mode = button.dataset.cpgsMode;
    connect();
  });
  for (const input of [lane, truck, slot]) input.addEventListener('change', () => connect());
  cameraButton.addEventListener('click', () => connect(camera === 'driver' ? 'overhead' : 'driver'));
  window.addEventListener('keydown', event => {
    if (!visible() || event.defaultPrevented || event.repeat || event.isComposing ||
        event.ctrlKey || event.metaKey || event.altKey || event.shiftKey ||
        (event.code !== 'KeyV' && !/^[vV]$/.test(event.key)) ||
        event.target.isContentEditable || event.target.matches?.('input, textarea, [role="textbox"]')) return;
    event.preventDefault();
    cameraButton.click();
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
    cameraButton.disabled = true;
    stop();
    write('pause', '恢复实时');
    status('paused', '已暂停');
  });
  overlay.addEventListener('change', showAnnotation);
  frame.addEventListener('load', () => { if (frame.hidden) showFrame(); });
  frame.addEventListener('error', streamError);
  window.cpgsWorkbench = {setActive(value) {
    active = value;
    if (!active) { cinema.reset(); stop(); }
    else if (!paused) connect();
  }};
})();
