(() => {
  'use strict';

  const get = name => document.getElementById('ss-' + name);
  const write = (name, text) => {
    const node = get(name);
    if (node.textContent !== text) node.textContent = text;
  };
  const form = get('form');
  const fields = form.elements;
  const view = new window.ShipScanView(get('canvas'));
  const modes = [...document.querySelectorAll('#ship-scan [data-view]')];
  const cameras = [...get('cameras').querySelectorAll('[data-camera]')];
  const renderers = [...get('cameras').querySelectorAll('[data-renderer]')];
  const native = get('rtx');
  const usdCanvas = get('usd');
  const phases = {align: '大车对贝', scan: '去程扫描', return: '回程扫描', complete: '往返完成',
    position: '小车对排', lower: '下降', landed: '软着陆完成', blocked: '防撞停车'};
  const hints = {
    overview: '全景 · 大车对准贝位后停稳，小车横跨船宽往返一次。',
    follow: '作业近景 · 保留完整长臂，跟随小车查看吊具和落点。',
    mount: '雷达机位 · 主小车架海侧平台下方的 110 号激光雷达。',
    vision: '104 号相机 · 模拟识别框标注箱长和雷达到箱顶中心的斜距。',
    cloud: '累计点云 · 拖动旋转，滚轮缩放，双击复位。'
  };
  const pad = n => String(n).padStart(2, '0');
  const bayLabel = n => pad(n) + (n % 2 ? ' 小贝' : ' 大贝');
  const fmt = n => n == null ? '—' : n.toFixed(2);
  const pair = (a, b, unit) => fmt(a) + ' / ' + fmt(b) + ' ' + unit;
  let active = false, loading = false, playing = false;
  let scanRequest;
  let run, counts, index = 0, mode = 'scene', startTime, requestId;
  let camera = 'overview', shown = null, wanted = null, frameError = null;
  let renderer = 'usd', viewer = null, loadedRun = null, loadingUsd = false, fraction = 0;
  let autoplayAfterScan = false, lastScan = {};
  const smooth = () => mode === 'scene' && renderer === 'usd';
  const usingRtx = () => mode === 'scene' && renderer === 'rtx';

  function plot(frame) {
    const canvas = get('profile');
    const {width: w, height: h} = canvas.getBoundingClientRect();
    if (w < 1 || h < 1) return;
    const dpr = window.devicePixelRatio || 1;
    const widthPx = Math.round(w * dpr), heightPx = Math.round(h * dpr);
    if (canvas.width !== widthPx) canvas.width = widthPx;
    if (canvas.height !== heightPx) canvas.height = heightPx;
    const ctx = canvas.getContext('2d');
    ctx.setTransform(dpr, 0, 0, dpr, 0, 0);
    ctx.clearRect(0, 0, w, h);
    ctx.setLineDash([]);
    const {rows, beam} = run.scene;
    const left = 33, width = w - left - 12, base = h - 32;
    const top = Math.max(20, Math.ceil(run.settings.travelHeight / 5) * 5,
      Math.ceil(Math.max(...frame.profile, ...frame.neighbor) / 5) * 5);
    const x = v => left + width * (.5 + v / beam);
    const y = v => base - (base - 13) * v / top;
    const pitch = width * 2.55 / beam;
    const line = (x0, y0, x1, y1, color, thickness = 1) => {
      ctx.strokeStyle = color;
      ctx.lineWidth = thickness;
      ctx.beginPath();
      ctx.moveTo(x0, y0);
      ctx.lineTo(x1, y1);
      ctx.stroke();
    };
    ctx.font = '11px "Segoe UI", sans-serif';
    ctx.textAlign = 'right';
    ctx.fillStyle = '#9fb5c6';
    for (let tick = 0; tick <= top; tick += 5) {
      line(left, y(tick), w-10, y(tick), '#2b3e4e');
      ctx.fillText(tick + 'm', left-5, y(tick)+4);
    }
    ctx.textAlign = 'center';
    rows.forEach((row, i) => {
      const cx = x(row.x), selected = row.number === run.settings.row;
      if (selected) {
        ctx.fillStyle = '#75e0df14';
        ctx.fillRect(cx-pitch*.5, 4, pitch, base-4);
      }
      const level = frame.profile[i], adjacent = frame.neighbor[i];
      if (level != null) {
        const bar = y(level);
        ctx.fillStyle = selected ? '#49c4c499' : '#49c4c448';
        ctx.fillRect(cx-pitch*.45, bar, pitch*.9, base-bar);
        line(cx-pitch*.45, bar, cx+pitch*.45, bar, '#49c4c4', 2);
        if (pitch > 38 && level > .5) {
          ctx.fillStyle = '#a5f6ef';
          ctx.fillText(fmt(level), cx, bar+15);
        }
      }
      if (adjacent != null) {
        ctx.setLineDash([4, 3]);
        line(cx-pitch*.48, y(adjacent)-3, cx+pitch*.48, y(adjacent)-3, '#92b5f5', 2);
        ctx.setLineDash([]);
      }
      ctx.fillStyle = selected ? '#75e0df' : '#acbdcc';
      ctx.fillText(pad(row.number), cx, base+19);
      if (selected) line(cx-6, base+24, cx+6, base+24, '#75e0df', 2);
    });
    const sx = x(frame.spreader[0]), bottom = y(frame.protection);
    const color = frame.phase === 'blocked' ? '#ff9279' : '#f6bd72';
    ctx.setLineDash([3, 4]);
    line(sx, 3, sx, base, '#cfb18e');
    ctx.setLineDash([]);
    ctx.fillStyle = '#f6bd7266';
    ctx.fillRect(sx-pitch*.48, y(frame.spreader[2]+.75), pitch*.96, bottom-y(frame.spreader[2]+.75));
    line(sx-pitch*.48, bottom, sx+pitch*.48, bottom, color, 3);
    ctx.fillStyle = color;
    const right = sx < w/2;
    ctx.textAlign = right ? 'left' : 'right';
    ctx.fillText(fmt(frame.protection) + ' m', sx+(right ? 1 : -1)*(pitch/2+4), bottom-4);
  }

  function state(status, label) {
    get('state').dataset.status = status;
    write('state', label);
  }

  function useFallback() {
    loadedRun = null;
    get('fallback').hidden = false;
    selectView(mode, camera, 'rtx');
  }

  // A single viewer owns the context. Serialize geometry uploads so an old
  // crane cannot overwrite a newer one if the selection changes mid-load.
  async function prepareUsd() {
    if (loadingUsd) return;
    loadingUsd = true;
    const target = run;
    try {
      viewer ??= new window.ShipUsdView(usdCanvas);
      await viewer.load(target);
      if (target === run && viewer) loadedRun = target;
    } catch {
      if (target === run && smooth()) useFallback();
    } finally {
      loadingUsd = false;
    }
    if (smooth() && active && !document.hidden && run) {
      draw();
      startClock();
    }
  }

  function paintUsd() {
    try {
      viewer.render(run, index, fraction, camera);
    } catch {
      useFallback();
    }
  }

  function frameReady() {
    return shown && shown.renderId === run?.renderId && shown.camera === camera && shown.index === index;
  }

  // Prefetch up to a second of 4 Hz samples plus the frame due next.
  // Keep the render queue short so scrubbing still takes priority.
  const pending = new Set();
  const ahead = new Map();
  // Keep compressed outbound shots for the reverse pass. The server matches
  // the complete pose and hit cloud; never infer a match from time or distance.
  const outbound = new Map();
  const maxOutboundBytes = 40 * 1024 * 1024;
  let outboundBytes = 0;
  let epoch = 0;

  function discardFrames() {
    epoch++;
    wanted = null;
    for (const job of ahead.values()) job.image?.close();
    ahead.clear();
    outbound.clear();
    outboundBytes = 0;
  }

  async function requestJpeg(job) {
    if (!job.renderId) throw Object.assign(Error('缺少渲染任务，请重新扫描。'), {status: 410});
    const response = await window.sim2realFetch('/api/sim2real/ship-frame', {
      method: 'POST', credentials: 'same-origin', cache: 'no-store',
      headers: {'Content-Type': 'application/json'},
      body: JSON.stringify({renderId: job.renderId, index: job.index, camera: job.camera}),
      signal: AbortSignal.timeout(90000)
    });
    if (job.epoch !== epoch) {
      await response.body?.cancel();
      return;
    }
    if (response.status === 401 || (response.redirected && new URL(response.url).pathname === '/login')) {
      discardFrames();
      location.replace('/login');
      return;
    }
    if (!response.ok) {
      const result = await response.json().catch(() => null);
      const message = response.status === 409 ? '当前有其他人使用 Omniverse，请稍后重试。'
        : response.status === 410 ? '渲染任务已过期，请重新扫描。' : 'Omniverse 渲染失败，请重试。';
      throw Object.assign(Error(result?.detail || message), {status: response.status});
    }
    return response.blob();
  }

  async function fetchFrame(job) {
    pending.add(job);
    try {
      const jpeg = outbound.get(job.source) ?? await requestJpeg(job);
      if (job.epoch !== epoch || !jpeg) return;
      if (run.frames[job.index].phase === 'scan' && job.source === job.index && !outbound.has(job.source)) {
        outbound.set(job.source, jpeg);
        outboundBytes += jpeg.size;
        while (outboundBytes > maxOutboundBytes) {
          const oldest = outbound.keys().next().value;
          outboundBytes -= outbound.get(oldest).size;
          outbound.delete(oldest);
        }
      }
      const image = await createImageBitmap(jpeg);
      if (job.epoch !== epoch) image.close();
      else job.image = image;
    } catch (failure) {
      job.error = {message: failure.message, status: failure.status, index: job.index};
    } finally {
      pending.delete(job);
      if (job.epoch === epoch) ahead.set(job.index, job);
      pumpFrames();
    }
  }

  function presentFrame(job) {
    const keepClock = wanted.onTime;
    wanted = null;
    ahead.delete(job.index);
    if (job.error) {
      frameError = job.error;
      pause();
      return;
    }
    const {image} = job;
    if (native.width !== image.width) native.width = image.width;
    if (native.height !== image.height) native.height = image.height;
    native.getContext('2d').drawImage(image, 0, 0);
    image.close();
    shown = job;
    index = job.index;
    if (index === run.frames.length - 1) playing = false;
    draw();
    if (playing) {
      if (keepClock) requestId = requestAnimationFrame(tick);
      else startClock();
    }
  }

  function pumpFrames() {
    if (!active || document.hidden || !usingRtx() || !run || frameError) return;
    if (wanted && ahead.has(wanted.index)) presentFrame(ahead.get(wanted.index));
    const streaming = playing && frameReady();
    if (!wanted && !streaming) return;
    const first = wanted?.index ?? index + 1;
    const end = Math.min(run.frames.length, first + (streaming ? 5 : 1));
    for (let i = first; i < end && pending.size < (streaming ? 2 : 1); i++) {
      const source = run.imageIndices?.[i] ?? i;
      if (ahead.has(i) || [...pending].some(job => job.epoch === epoch && job.source === source)) continue;
      fetchFrame({renderId: run.renderId, index: i, source, camera, epoch});
    }
  }

  function updateControls() {
    const end = run && index === run.frames.length-1;
    const scene = mode === 'scene';
    const waiting = scene && run && !loading && (smooth() ? loadedRun !== run : !frameReady() || frameError);
    get('stage').classList.toggle('ss-scene', scene);
    get('cameras').hidden = !scene;
    get('fullscreen').hidden = !scene || !document.fullscreenEnabled;
    get('canvas').hidden = scene || !run || loading;
    get('cloud-empty').hidden = mode !== 'cloud' || !run || counts[index] > 0;
    native.hidden = !usingRtx() || !run || loading || !!waiting;
    usdCanvas.hidden = !smooth() || !run || loading || !!waiting;
    get('frame-panel').hidden = !waiting;
    get('retry').hidden = !waiting || !frameError;
    if (waiting) {
      get('frame-panel').dataset.error = String(!!frameError);
      write('retry', frameError?.status === 410 ? '重新扫描' : '重试');
      write('frame-status', smooth() ? '正在加载 USD 场景网格…' : frameError
        ? frameError.status ? frameError.message : '未能加载 Omniverse 画面，请检查连接后重试。'
        : !shown ? '正在准备 Omniverse RTX 首帧，可能需要约 60 秒…'
          : '正在渲染第 ' + (index + 1) + ' 帧…');
    }
    for (const name of ['play', 'rewind', 'seek', 'ply', 'csv']) get(name).disabled = !run || loading;
    get('ply').disabled = !run || !counts[index];
    if (waiting && !playing) get('play').disabled = true;
    get('fields').disabled = !run || loading;
    for (const name of ['run', 'example', 'landing-example', 'default']) get(name).disabled = loading;
    if (run && !fields.bay.value) get('run').disabled = true;
    write('play', playing ? '暂停' : end ? '重播' : '播放');
    if (loading) state('solving', '正在计算');
    else if (!get('error').hidden) state('error', '计算失败');
    else if (waiting) state(frameError ? 'error' : 'opening', frameError ? '渲染失败' : '渲染中');
    else if (playing) state('playing', '正在回放');
    else if (end) {
      const phase = run.frames[index].phase;
      state(phase === 'blocked' ? 'error' : 'complete', phases[phase]);
    } else if (run) state(index ? 'paused' : 'ready', index ? '已暂停' : '就绪');
  }

  function draw() {
    if (!run || !active || loading || document.hidden) return;
    const frame = run.frames[index];
    const {settings} = run;
    updateControls();
    if (smooth()) {
      if (loadedRun === run) paintUsd();
      else prepareUsd();
    } else if (usingRtx()) {
      if (!frameReady() && !wanted && !frameError) {
        wanted = {index};
        pumpFrames();
      }
    } else view.render(run, index, mode);
    plot(frame);
    write('hint', frame.reason || hints[mode === 'scene' ? camera : mode]);
    const aligning = frame.phase === 'align';
    const stationary = Math.abs(frame.velocity[1]) < .001 && Math.abs(frame.spreader[1] - run.targetY) < .01;
    const scanState = aligning ? '扫描未开始' : frame.scanning ? '采集中' :
      frame.phase === 'blocked' ? '采集停止' : '扫描完成';
    const points = counts[index].toLocaleString('zh-CN') + ' 点';
    write('count', mode === 'vision' ? (frame.scanning ? '本帧匹配 ' + frame.detections.length :
      '累计匹配 ' + frame.matched) + ' 箱' : scanState + ' · ' + points);
    if (!get('cloud-empty').hidden) {
      const preparing = stationary ? '大车已停稳，等待小车开始扫描。' : '大车对贝中，停稳后开始采集点云。';
      write('cloud-empty', aligning ? preparing : '当前尚无激光回波。');
    }
    get('seek').value = index;
    write('time', fmt(frame.time) + ' / ' + fmt(run.frames.at(-1).time) + ' s');
    const soft = frame.phase === 'lower' && frame.landing != null && frame.landing <= run.softZone;
    const phase = aligning && stationary ? '对贝完成' : soft ? '软着陆减速' : phases[frame.phase];
    const direction = frame.phase === 'scan' ? ' · 陆侧 → 海侧' : frame.phase === 'return' ? ' · 海侧 → 陆侧' : '';
    write('pass', (stationary ? '大车停稳 · ' : '') + phase + direction + ' · ' + frame.feet + ' 尺吊具');
    write('phase', frame.reason || phase);
    get('phase').dataset.phase = frame.phase;
    write('pos', pair(frame.trolley, frame.gantry, 'm'));
    write('vy', (stationary ? '停稳 · ' : '') + fmt(Math.abs(frame.velocity[1])) + ' m/s');
    write('bay', aligning ? '对位至 ' + bayLabel(run.targetBay) :
      bayLabel(run.targetBay) + ' · ' + pad(frame.currentRow) + ' 排');
    write('observed', frame.recognizedBays?.map(pad).join('、') || '—');
    write('feet', frame.feet + ' 尺');
    write('height', pair(frame.spreader[2], frame.protection, 'm'));
    write('gap', pair(...frame.distances, 'm'));
    write('landing', frame.landing == null ? '—' : fmt(frame.landing) + ' m');
    write('vx', pair(Math.abs(frame.velocity[0]), frame.trolleyLimit, 'm/s'));
    write('vz', pair(Math.abs(frame.velocity[2]), frame.hoistLimit, 'm/s'));
    const target = settings.mode === 'landing' ? ' · ' + pad(settings.row) + ' 排' : '';
    write('profile-label', bayLabel(run.targetBay) + target + '。左侧为陆侧，高度相对甲板。');
  }

  function pause() {
    cancelAnimationFrame(requestId);
    if (!wanted || wanted.advancing) discardFrames();
    autoplayAfterScan = false;
    playing = false;
    updateControls();
  }

  function startClock() {
    cancelAnimationFrame(requestId);
    if (!playing || !active || document.hidden || !run ||
        (smooth() && loadedRun !== run) || (usingRtx() && !frameReady())) return;
    const time = run.frames[index].time + fraction * run.period;
    startTime = performance.now() - time * 1000 / Number(get('rate').value);
    if (usingRtx()) pumpFrames();
    requestId = requestAnimationFrame(tick);
  }

  function tick(now) {
    if (!playing || !active || document.hidden || !run) return;
    // A callback queued during this paint can have a timestamp before play().
    const elapsed = Math.max(0, now-startTime) * Number(get('rate').value) / 1000;
    const sample = Math.min(run.frames.length - 1, Math.max(index + fraction, elapsed / run.period));
    const next = Math.floor(sample);
    const continuous = smooth();
    if (continuous) fraction = sample - next;
    if (next > index) {
      if (usingRtx()) {
        // Keep the cadence across normal display refresh jitter. If the JPEG
        // is late or the tab stalled, restart timing from its actual display
        // so a fast cached return trip never repays time spent rendering.
        const target = index + 1;
        wanted = {index: target, advancing: true, onTime: next === target && ahead.has(target)};
        pumpFrames();
        return;
      }
      index = next;
      if (index === run.frames.length-1) playing = false;
      draw();
    } else if (continuous) {
      // The USD geometry moves every refresh. Telemetry, profile and sensor
      // data above advance only at acquisition boundaries.
      paintUsd();
    }
    if (continuous && !smooth()) return; // render failure started the RTX clock
    if (playing) requestId = requestAnimationFrame(tick);
  }

  function play() {
    if (index === run.frames.length-1) index = fraction = 0;
    playing = true;
    draw();
    startClock();
  }

  // Landing jobs use the source small bay in the API. Display the actual
  // destination, deduplicating 40 ft boxes shared by two small bays.
  function availableJobs() {
    return run.jobs.filter(j => j.reachable && (fields.locked.value !== 'true' || j.feet === 20));
  }

  function landingJobs() {
    return availableJobs().filter(j => j.targetBay === Number(fields.bay.value));
  }

  function populateRows(previous = Number(fields.row.value)) {
    const landing = fields.mode.value === 'landing';
    for (const field of [fields.row, fields.hoistSpeed]) {
      field.disabled = !landing;
      field.parentElement.hidden = !landing;
    }
    if (!landing) return;
    const jobs = [...new Map(landingJobs().map(j => [j.row, j])).values()];
    fields.row.replaceChildren(...jobs.map(j => new Option(pad(j.row) + ' · ' +
      (j.cargo ? j.feet + ' 尺' : '空位'), j.row)));
    if (jobs.length) fields.row.value = (jobs.find(j => j.row === previous) || jobs.find(j => j.cargo) || jobs[0]).row;
  }

  function populateBays(selected, row) {
    const bays = fields.mode.value === 'landing'
      ? [...new Set(availableJobs().map(j => j.targetBay))].sort((a, b) => a - b)
      : run.scanBays.map(b => b.number);
    fields.bay.replaceChildren(...bays.map(n => new Option(bayLabel(n), n)));
    if (bays.includes(selected)) fields.bay.value = selected;
    populateRows(row);
    plan();
    get('run').disabled = !bays.length;
  }

  function plan() {
    const bay = Number(fields.bay.value);
    const landing = fields.mode.value === 'landing';
    const target = landing ? landingJobs().find(j => j.row === Number(fields.row.value)) :
      run.scanBays.find(b => b.number === bay);
    if (!target) return write('plan', '闭锁带箱时吊具不能伸缩，请选择可达的 20 尺箱位或切换为空吊具。');
    const extent = (run.scanEndX - run.scanStartX).toFixed(1);
    const after = landing ? '扫完' + (target.feet === 40 ? '切换为 40 尺吊具，' : '后') +
      '对准 ' + pad(target.row) + ' 排下放。' : '';
    write('plan', '锁面中心对准 ' + bayLabel(bay) + '，大车停稳后用 20 尺吊具往返扫描，单程 ' +
      extent + ' m。' + after);
  }

  function applyRun(result) {
    run = result;
    let count = 0;
    counts = run.frames.map(f => count += f.points.length);
    index = 0;
    get('seek').max = run.frames.length - 1;
    const {scene, settings} = run;
    for (const [key, value] of Object.entries(settings)) {
      if (key !== 'bay' && key !== 'row') fields[key].value = String(value);
    }
    populateBays(run.targetBay, settings.row);
    const landing = settings.mode === 'landing';
    for (const name of ['landing', 'vz']) get(name).parentElement.hidden = !landing;
    write('title', scene.crane.replace('_', '-') + '　' + scene.vessel.replace('_', ' '));
    write('subtitle', bayLabel(run.targetBay) + '（' + run.targetFeet + ' 尺）' +
      (landing ? ' · ' + pad(settings.row) + ' 排' : '') + ' · 扫描吊具 20 尺 · ' +
      (settings.locked ? '闭锁带箱' : '开锁空吊具'));
    const {gantry, trolley} = run.fov;
    write('fov', '雷达视场 · 大车（船长）±' + gantry[1] + '° · 小车（船宽）' +
      (trolley[1] - trolley[0]) + '°');
    const [first] = run.frames;
    hints.mount = '110 号雷达相对锁面中心的 CAD 偏移 · 沿小车 ' + fmt(first.origin[0] - first.spreader[0]) +
      ' m · 沿大车 ' + fmt(first.origin[1] - first.spreader[1]) + ' m';
    get('draft').hidden = true;
  }

  async function solve(parameters, autoplay = false) {
    if (!active || loading) return;
    const current = scanRequest = new AbortController();
    loading = true;
    lastScan = parameters;
    run = null;
    loadedRun = null;
    index = fraction = 0;
    discardFrames();
    shown = frameError = null;
    native.width = 0;
    view.clear();
    get('profile').width = 0;
    get('seek').max = 0;
    write('title', parameters.crane?.replace('_', '-') || '船舶作业区');
    write('subtitle', '正在读取岸桥与船舶配载');
    for (const name of ['hint', 'count', 'time', 'phase', 'pass', 'pos', 'bay', 'observed', 'feet', 'height', 'gap', 'vy',
        'landing', 'vx', 'vz', 'profile-label', 'plan']) write(name, '—');
    get('error').hidden = true;
    get('loading').hidden = false;
    write('loading', '正在读取外四场景并生成扫描帧…');
    pause();
    autoplayAfterScan = autoplay;
    try {
      const response = await window.sim2realFetch('/api/sim2real/ship-scan', {
        method: 'POST', credentials: 'same-origin', cache: 'no-store',
        headers: {'Content-Type': 'application/json'}, body: JSON.stringify(parameters), signal: current.signal
      });
      if (response.status === 401 || (response.redirected && new URL(response.url).pathname === '/login')) {
        location.replace('/login');
        return;
      }
      const result = await response.json().catch(() => null);
      if (scanRequest !== current) return;
      if (!response.ok || !result?.frames?.length) {
        throw Error(result?.detail || '船扫接口不可用，请检查 Kit 服务是否已更新。');
      }
      applyRun(result);
    } catch (failure) {
      if (scanRequest !== current) return;
      write('error', failure.message);
      get('error').hidden = false;
      write('subtitle', '扫描任务未就绪');
      write('loading', '未能生成扫描帧，请重试。');
    } finally {
      if (scanRequest === current) {
        scanRequest = null;
        loading = false;
        get('loading').hidden = !!run;
        updateControls();
      }
    }
    if (run && active && autoplayAfterScan && get('error').hidden && !document.hidden) play();
    else draw();
    autoplayAfterScan = false;
  }

  function download(extension) {
    const frames = run.frames.slice(0, index+1);
    const parts = [];
    if (extension === 'ply') {
      parts.push('ply\nformat ascii 1.0\ncomment ship xyz metres above deck\nelement vertex ' +
        counts[index] + '\nproperty float x\nproperty float y\nproperty float z\nend_header\n');
      for (const f of frames) parts.push(f.points.map(p => p.join(' ') + '\n').join(''));
    } else {
      const names = ['时间_s','阶段','作业贝','排号','锁具状态','吊具长度_ft','小车_m','大车_m','锁面_m','保护底面_m',
        '小车速度_mps','小车限速_mps','大车速度_mps','下降速度_mps','下降限速_mps','当前贝净距_m','邻贝净距_m','落点间距_m','本帧点数'];
      for (const label of ['目标贝', '邻贝']) {
        for (const r of run.scene.rows) names.push(label + pad(r.number) + '排_m');
      }
      parts.push('\uFEFF' + names.join(',') + '\r\n');
      for (const f of frames) parts.push([f.time, f.reason || phases[f.phase], run.targetBay, f.currentRow,
        run.settings.locked ? '闭锁' : '开锁', f.feet, f.trolley, f.gantry, f.spreader[2], f.protection,
        f.velocity[0], f.trolleyLimit, f.velocity[1], -f.velocity[2], f.hoistLimit, ...f.distances, f.landing,
        f.points.length, ...f.profile, ...f.neighbor].join(',') + '\r\n');
    }
    const link = document.createElement('a');
    link.href = URL.createObjectURL(new Blob(parts, {type: extension === 'csv' ? 'text/csv;charset=utf-8' : 'application/octet-stream'}));
    link.download = [run.settings.crane, 'bay' + run.targetBay, run.settings.row == null ? '' : 'row' + pad(run.settings.row),
      'frame' + index].filter(Boolean).join('_') + '.' + extension;
    link.click();
    setTimeout(() => URL.revokeObjectURL(link.href), 30000);
  }

  function selectView(nextMode, nextCamera, nextRenderer = renderer) {
    if (nextMode === mode && nextCamera === camera && nextRenderer === renderer) return;
    discardFrames();
    frameError = null;
    mode = nextMode;
    camera = nextCamera;
    renderer = nextRenderer;
    if (!smooth()) fraction = 0;
    if (renderer === 'usd') get('fallback').hidden = true;
    for (const other of modes) other.setAttribute('aria-pressed', String(other.dataset.view === mode));
    for (const other of cameras) other.setAttribute('aria-pressed', String(other.dataset.camera === camera));
    for (const other of renderers) other.setAttribute('aria-pressed', String(other.dataset.renderer === renderer));
    updateControls();
    draw();
    startClock();
  }
  for (const button of modes) button.addEventListener('click', () => selectView(button.dataset.view, camera));
  for (const button of cameras) button.addEventListener('click', () => selectView(mode, button.dataset.camera));
  for (const button of renderers) {
    button.addEventListener('click', () => selectView(mode, camera, button.dataset.renderer));
  }
  get('retry').addEventListener('click', () => {
    if (frameError?.status === 410) return solve(run.settings);
    if (frameError) seek(frameError.index);
  });
  fields.crane.addEventListener('change', () => solve({crane: fields.crane.value, mode: fields.mode.value}));
  fields.mode.addEventListener('change', () => populateBays(Number(fields.bay.value), run.settings.row));
  fields.locked.addEventListener('change', () => populateBays(Number(fields.bay.value), Number(fields.row.value)));
  fields.bay.addEventListener('change', () => { populateRows(); plan(); });
  fields.row.addEventListener('change', plan);
  form.addEventListener('input', e => {
    if (e.target !== fields.crane) get('draft').hidden = false;
  });
  form.addEventListener('submit', e => {
    e.preventDefault();
    if (!run) return solve(lastScan, true);
    const parameters = {};
    for (const [name, value] of new FormData(form)) {
      parameters[name] = name === 'crane' || name === 'mode' ? value : name === 'locked' ? value === 'true' : Number(value);
    }
    if (parameters.mode === 'landing') parameters.bay = landingJobs().find(j => j.row === parameters.row).bay;
    solve(parameters, true);
  });
  get('landing-example').addEventListener('click', () => solve({crane: 'STS_08', mode: 'landing'}, true));
  get('example').addEventListener('click', () => solve({crane: 'STS_08', mode: 'scan', locked: true, travelHeight: 10}, true));
  get('default').addEventListener('click', () => solve({}));
  get('play').addEventListener('click', () => playing ? pause() : play());
  const player = get('player');
  get('fullscreen').addEventListener('click', async () => {
    try {
      if (document.fullscreenElement === player) await document.exitFullscreen();
      else await player.requestFullscreen();
    } catch {
      write('hint', '浏览器未允许全屏。');
    }
  });
  document.addEventListener('fullscreenchange', () => {
    write('fullscreen', document.fullscreenElement === player ? '退出全屏' : '全屏');
    draw();
  });
  get('rate').addEventListener('change', () => { if (playing) { pause(); play(); } });
  function seek(target) {
    pause();
    discardFrames();
    frameError = null;
    index = target;
    fraction = 0;
    draw();
  }
  get('rewind').addEventListener('click', () => seek(0));
  get('seek').addEventListener('input', () => seek(get('seek').valueAsNumber));
  for (const ext of ['csv', 'ply']) get(ext).addEventListener('click', () => download(ext));
  function suspend() {
    scanRequest?.abort();
    scanRequest = null;
    loading = false;
    pending.clear();
    discardFrames();
    pause();
  }
  function releaseUsd() {
    const previous = viewer;
    viewer = loadedRun = null;
    previous?.dispose();
  }
  usdCanvas.addEventListener('webglcontextlost', event => {
    event.preventDefault();
    releaseUsd();
    if (smooth()) useFallback();
  });
  window.addEventListener('pagehide', event => {
    if (!event.persisted) releaseUsd();
  });
  new ResizeObserver(draw).observe(get('canvas').parentElement);
  window.shipScan = {
    setActive(visible) {
      active = visible;
      if (!active) suspend();
      else if (!run) solve(lastScan);
      else draw();
    }
  };
})();
