(() => {
  'use strict';

  const get = name => document.getElementById('airs-' + name);
  function write(name, text) {
    const node = get(name);
    if (node.textContent !== text) node.textContent = text;
  }
  const tasks = {
    truck: {label:'集卡车顶号', cameras:['C8', 'C9', 'C22'],
      guide:'C8、C9 从两侧门腿上方俯拍，C22 从电气房侧大车内侧中央俯拍。切换相机可比较车顶字符的清晰度。'},
    number: {label:'集装箱箱号',
      guide:'箱侧按尺寸自动选机，20 尺用 C12，40 尺和 45 尺用 C13。切换到 C22 可俯视箱顶读取箱号。'},
    type: {label:'集装箱类型', cameras:['C11', 'C12', 'C13'],
      guide:'从箱侧读取 ISO 代码判断箱型，并检查危险品标牌。可切换鞍梁相机复核标记。'},
    door: {label:'箱门状态', cameras:['C4', 'C5', 'C6', 'C7'],
      guide:'C4、C7 看左端，C5、C6 看右端。任一机位测得开度大于 3° 时，集卡停住，视频和门扇运动继续。选择「关闭」可复位。'},
  };
  const mounts = {C4:'吊具左后角', C5:'吊具右后角', C6:'吊具右前角', C7:'吊具左前角',
    C8:'拖链侧门腿上方', C9:'非拖链侧门腿上方', C22:'电气房侧大车内侧中央',
    C11:'鞍梁内侧中间偏左', C12:'鞍梁内侧中间偏右', C13:'鞍梁内侧最右端'};
  const taskButtons = document.querySelectorAll('[data-airs-task]');
  const cameras = get('cameras').querySelectorAll('button');
  const presets = document.querySelectorAll('[data-airs-angle]');
  const direction = get('direction'), angle = get('angle'), cycle = get('cycle');
  const size = get('feet'), sample = get('sample'), pause = get('pause');
  const frame = get('frame'), still = get('still'), box = get('box'), crop = get('crop');
  const annotation = get('annotation'), line = get('line'), dots = annotation.querySelectorAll('circle');
  const visible = () => active && !document.hidden && !paused;
  let active = false, paused = false, opening = angle.valueAsNumber;
  let task = 'truck', camera = 'C8';
  let timer, request, data, started = 0, retryAt = 0;
  const sideCamera = () => size.value === '20' ? 'C12' : 'C13';
  const roofSelected = () => task === 'number' && camera === 'C22';
  const cinema = window.sim2realCinema(get, restart);

  function configure() {
    const truck = task === 'truck';
    const number = task === 'number';
    const door = task === 'door';
    const {label, guide} = tasks[task];
    const allowed = number ? [sideCamera(), 'C22'] : tasks[task].cameras;
    for (const button of taskButtons) button.setAttribute('aria-pressed', String(button.dataset.airsTask === task));
    get('samples').hidden = get('iso-row').hidden = truck;
    get('limits').hidden = truck || door;
    get('sample-row').hidden = get('text-metrics').hidden = door;
    get('door-settings').hidden = get('door-model').hidden = get('door-metrics').hidden = !door;
    write('angle-label', cycle.checked ? '最大开度' : '固定开度');
    angle.value = opening;
    for (const button of presets) button.setAttribute('aria-pressed', String(button.dataset.airsAngle === angle.value));
    for (const option of sample.options) {
      option.disabled = size.value === '45' ? option.value !== 'dry' : size.value === '40' && option.value === 'tank';
    }
    if (sample.selectedOptions[0].disabled) sample.value = 'dry';
    for (const button of cameras) {
      const id = button.dataset.airsCamera;
      button.hidden = !allowed.includes(id);
      button.textContent = number ? id + (id === 'C22' ? ' 箱顶' : ' 箱侧') : id;
      button.setAttribute('aria-pressed', String(id === camera));
    }
    write('heading', roofSelected() ? 'C22 · 箱顶俯视' : camera + ' · ' + (mounts[camera] || '鞍梁侧面'));
    write('label', label);
    write('guide', roofSelected()
      ? 'C22 俯拍箱顶或端梁，读取箱号和 ISO 代码。切换尺寸时保留俯视视角，也可切到 ' + sideCamera() + ' 箱侧复核。'
      : guide);
  }

  function status(mode, text) {
    get('status').dataset.status = mode;
    write('status', text);
  }

  function renderOverlay() {
    const result = data?.recognition;
    const show = (!frame.hidden || !still.hidden) && get('overlay').checked;
    box.hidden = !show || !result?.box;
    if (!box.hidden) {
      const [x, y, w, h] = result.box;
      Object.assign(box.style, {left:x * 100 + '%', top:y * 100 + '%', width:w * 100 + '%', height:h * 100 + '%'});
    }
    const segment = result?.line;
    const draw = show && task === 'door' && segment?.length === 4;
    annotation.toggleAttribute('hidden', !draw);
    if (!draw) return;
    for (let i = 0; i < 2; i++) {
      const x = segment[i*2] * 100 + '%', y = segment[i*2+1] * 100 + '%';
      line.setAttribute('x' + (i+1), x);
      line.setAttribute('y' + (i+1), y);
      dots[i].setAttribute('cx', x);
      dots[i].setAttribute('cy', y);
    }
  }

  function renderResult(result) {
    // The evidence can come from another camera in the same inspection.
    crop.hidden = !result?.crop;
    get('empty').hidden = !crop.hidden;
    if (crop.hidden) crop.removeAttribute('src');
    else {
      const source = 'data:image/jpeg;base64,' + result.crop;
      if (crop.getAttribute('src') !== source) crop.src = source;
    }
    write('value', result?.value || '—');
    write('iso', result?.iso || '—');
    write('score', Number.isFinite(result?.score) ? (result.score * 100).toFixed(1) + '%' : '—');
    write('result-frame', result?.frame != null ? '识别帧 ' + result.frame : '');
    const door = task === 'door';
    const alarm = door && result?.alarm === true;
    const held = door && result?.stopped && !alarm;
    get('alarm').hidden = !alarm && !held;
    get('workspace').classList.toggle('airs-alarm', alarm);
    write('alarm', held ? 'E201 · 保持停机' : alarm ? [result.code, '仿真停机'].filter(Boolean).join(' · ') : '');
    write('source', result?.source || '—');
    write('door-end', ({left:'左端', right:'右端'})[result?.direction] || '—');
    write('opening', Number.isFinite(result?.angle) ? result.angle + '°' : '—');
    const missing = door ? '未识别到箱门' : '未识别到有效标记';
    write('reason', result?.reason || (result && !result.value ? missing : ''));
    if (door && !result && !frame.hidden) write('reason', '等待集卡到位');
    renderOverlay();
  }

  function disconnect() {
    cinema.hide();
    frame.removeAttribute('src');
    frame.hidden = true;
    started = 0;
  }

  function stop() {
    clearTimeout(timer);
    request?.abort();
    request = null;
    disconnect();
  }

  function waiting(error) {
    disconnect();
    data = null;
    pause.disabled = true;
    still.hidden = true;
    get('placeholder').hidden = false;
    status(error ? 'offline' : 'opening', error ? '等待重连' : '正在连接');
    write('loading', error ? '正在重新连接' : '正在连接 ' + camera);
    write('message', error || '等待 Omniverse RTX 首帧');
    write('spec', '仿真视频流 · MJPEG');
    renderResult(null);
  }

  function showFrame() {
    if (!visible() || !data || !frame.hasAttribute('src') || !frame.naturalWidth) return;
    frame.hidden = false;
    const moving = cinema.show(data.tour);
    pause.disabled = moving;
    get('placeholder').hidden = true;
    get('stage').style.aspectRatio = frame.naturalWidth + ' / ' + frame.naturalHeight;
    status('playing', moving ? '机位展示中' : '实时识别中');
    const rate = data.fps > 0 ? ' · ' + data.fps.toFixed(1) + ' fps' : '';
    write('spec', frame.naturalWidth + ' × ' + frame.naturalHeight + rate + ' · 视频帧 ' + data.frame);
    renderResult(data.recognition);
  }

  function streamError() {
    if (!frame.hasAttribute('src')) return;
    retryAt = Date.now() + 1000;
    waiting('相机视频流已中断。');
  }

  function update(next) {
    if (!next.streamReady || next.viewId !== data?.viewId) waiting();
    if (!next.streamReady || Date.now() < retryAt) return;
    data = next;
    if (!frame.hasAttribute('src')) {
      started = Date.now();
      frame.src = '/api/sim2real/airs-stream?view=' + encodeURIComponent(next.viewId) + '&t=' + started;
    } else if (frame.naturalWidth) showFrame();
    else if (Date.now() - started > 12000) streamError();
  }

  async function poll() {
    if (!visible() || request) return;
    const job = new AbortController();
    request = job;
    const timeout = setTimeout(() => job.abort(), 8000);
    let delay = task === 'door' ? 95 : 300;
    try {
      const settings = task === 'truck' ? {feet:20, sample:'dry'} : {feet:Number(size.value), sample:sample.value};
      if (task === 'door') {
        Object.assign(settings, {sample:'dry', direction:direction.value, angle:opening});
        if (!cycle.checked) settings.cycle = false;
      }
      const response = await window.sim2realFetch('/api/sim2real/airs', {
        method:'POST', cache:'no-store', credentials:'same-origin', signal:job.signal,
        headers:{'Content-Type':'application/json'}, body:JSON.stringify({task, camera, ...settings, ...cinema.options()}),
      });
      if (job !== request) return;
      if (response.status === 401 || (response.redirected && new URL(response.url).pathname === '/login')) {
        location.replace('/login');
        return;
      }
      const next = await response.json().catch(() => null);
      if (job !== request) return;
      if (!response.ok || !next?.viewId) throw Error(next?.detail || '视觉识别服务暂不可用。');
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

  function restart() {
    stop();
    paused = false;
    retryAt = 0;
    write('pause', '暂停识别');
    configure();
    cinema.select(task, camera, '观察' + tasks[task].label);
    waiting();
    poll();
  }

  function selectDefault() {
    if (task === 'door') camera = direction.value === 'left' ? 'C4' : 'C5';
    else camera = task === 'truck' ? 'C8' : sideCamera();
    restart();
  }

  for (const button of taskButtons) button.addEventListener('click', () => {
    if (task === button.dataset.airsTask) return;
    task = button.dataset.airsTask;
    selectDefault();
  });
  for (const button of cameras) button.addEventListener('click', () => {
    if (camera === button.dataset.airsCamera) return;
    camera = button.dataset.airsCamera;
    restart();
  });
  size.addEventListener('change', () => roofSelected() || task === 'door' ? restart() : selectDefault());
  sample.addEventListener('change', restart);
  direction.addEventListener('change', selectDefault);
  cycle.addEventListener('change', restart);
  angle.addEventListener('keydown', event => { if (event.key === 'Enter') angle.blur(); });
  angle.addEventListener('change', () => {
    if (!angle.reportValidity()) {
      angle.value = opening;
      return;
    }
    if (opening === angle.valueAsNumber) return;
    opening = angle.valueAsNumber;
    restart();
  });
  for (const button of presets) button.addEventListener('click', () => {
    angle.value = button.dataset.airsAngle;
    angle.dispatchEvent(new Event('change'));
  });
  get('overlay').addEventListener('change', renderOverlay);
  pause.addEventListener('click', () => {
    if (paused) return restart();
    still.width = frame.naturalWidth;
    still.height = frame.naturalHeight;
    still.getContext('2d').drawImage(frame, 0, 0);
    still.hidden = false;
    paused = true;
    stop();
    renderOverlay();
    status('paused', '已暂停');
    write('pause', '继续识别');
  });
  frame.addEventListener('load', showFrame);
  frame.addEventListener('error', streamError);
  window.airsWorkbench = {setActive(value) {
    active = value;
    if (!active) { cinema.reset(); stop(); }
    else if (!paused) restart();
  }};
})();
