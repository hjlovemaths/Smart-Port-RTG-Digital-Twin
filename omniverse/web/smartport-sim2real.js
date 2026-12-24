(() => {
  'use strict';

  const find = (id) => document.getElementById(id);
  const endpoint = '/api/sim2real';
  const grab = find('grab');
  const modules = new Map([
    [grab, null], [find('ship-scan'), window.shipScan], [find('yard-scan'), window.yardScan],
    [find('msps'), window.mspsWorkbench], [find('airs'), window.airsWorkbench],
    [find('aiss'), window.aissWorkbench], [find('gmss'), window.gmssWorkbench],
    [find('cpgs'), window.cpgsWorkbench], [find('amls'), window.amlsWorkbench],
  ]);
  let selection = null;
  let generation = 0;
  const grabVisible = () => selection?.ready && selection.page === grab && !document.hidden;
  const form = find('parameters-form');
  const frame = find('viewport-frame');
  const compareButton = find('compare-button');
  const runButton = find('run-button');
  const singleMode = find('anti-sway');
  const openButton = find('open-button');
  const cameraButtons = [...grab.querySelectorAll('[data-camera]')];
  const playbackButtons = [...grab.querySelectorAll('[data-action]')];
  const replayButtons = [...grab.querySelectorAll('[data-replay]')];
  const windowButtons = [...grab.querySelectorAll('[data-window]')];
  const stages = [...grab.querySelectorAll('[data-stages]')];
  const plotSeconds = 20;
  const pollDelay = 700;
  const labels = {
    connecting: '正在连接', offline: '连接中断', closed: '视口未连接', opening: '正在开启视口',
    ready: '待开始', solving: 'PhysX 解算中', playing: '运行中', settle: '落箱判定',
    paused: '已暂停', complete: '已完成', error: '仿真异常',
  };
  const parameterGroups = [
    ['吊载与测量', [
      ['massKg', '集装箱总重', 'kg', 24000, 2500, 36000, 100],
      ['ropeLengthM', '转运绳长', 'm', 10.5, 6, 10.8, 0.1],
      ['ropeDamping', '摆动阻尼', 's⁻¹', 0.23, 0.05, 0.8, 0.01],
      ['sensorDelayMs', '防摇反馈延迟', 'ms', 80, 0, 300, 10],
    ]],
    ['风场', [
      ['windSpeedMps', '平均风速', 'm/s', 10, 0, 25, 0.5],
      ['windDirectionDeg', '风向', '°', 90, 0, 359, 1],
      ['gustMps', '阵风幅值', 'm/s', 0, 0, 6, 0.5],
    ], '风向按吹向填写，0° 为大车正向，90° 为小车正向。'],
    ['小车与起升', [
      ['trolleySpeedMps', '小车速度', 'm/s', 2, 0.2, 3, 0.1],
      ['trolleyAccelMps2', '小车加速度', 'm/s²', 0.65, 0.2, 1.2, 0.05],
      ['hoistSpeedMps', '吊具升降速度', 'm/s', 1, 0.2, 1, 0.05],
    ]],
  ];

  const advanced = new Set(['gustMps', 'sensorDelayMs', 'trolleyAccelMps2']);
  const videoExample = {
    massKg: 24000, ropeLengthM: 7.5, ropeDamping: 0.16, windSpeedMps: 4, windDirectionDeg: 90,
    trolleySpeedMps: 1, trolleyAccelMps2: 0.3, hoistSpeedMps: 0.65, sensorDelayMs: 80, gustMps: 1,
  };
  const inputs = buildInputs();
  const drafts = new Set();
  let state = null;
  let legacy = false;
  let zoomStop = false;
  let chartRange = null;
  let chartKey = '';
  let sawInitialState = false;
  let pending = '';
  let commandError = '';
  let stateFailures = 0;
  let stateRequest = null;
  let pollTimer;
  let frameStarted = 0;
  let frameFailures = 0;
  let frameRetryAt = 0;
  let streamAttempt = 0;
  let samples = [];

  function setText(element, text) {
    if (element.textContent !== text) element.textContent = text;
  }

  function text(id, value) { setText(find(id), value); }

  function buildInputs() {
    const fields = new Map();
    for (const [title, rows, hintText] of parameterGroups) {
      const fieldset = document.createElement('fieldset');
      const legend = document.createElement('legend');
      const grid = document.createElement('div');
      legend.textContent = title;
      grid.className = 'form-fields';
      for (const [key, name, unit, value, min, max, step] of rows) {
        const field = document.createElement('div');
        const label = document.createElement('label');
        const control = document.createElement('div');
        const input = document.createElement('input');
        const suffix = document.createElement('span');
        field.className = 'field';
        label.textContent = name;
        label.htmlFor = key;
        control.className = 'control';
        Object.assign(input, {type: 'number', id: key, name: key, inputMode: 'decimal',
          value, min, max, step, required: true, disabled: true});
        suffix.id = `${key}-unit`;
        suffix.textContent = unit;
        input.title = `${min}–${max} ${unit}`;
        if (key === 'sensorDelayMs') input.title += '，摆角传感器的反馈延迟仅影响防摇控制';
        input.setAttribute('aria-describedby', suffix.id);
        input.addEventListener('input', () => {
          drafts.add(key);
          renderDraft();
        });
        control.append(input, suffix);
        field.append(label, control);
        grid.append(field);
        fields.set(key, input);
      }
      fieldset.append(legend, grid);
      if (hintText) {
        const hint = document.createElement('p');
        hint.className = 'parameter-hint';
        hint.textContent = hintText;
        const gustHint = document.createElement('span');
        gustHint.id = 'gust-hint';
        gustHint.textContent = ' 转运第 0.5–4.5 秒出现一次同向阵风，峰值为平均风速加阵风幅值。';
        hint.append(gustHint);
        fieldset.append(hint);
      }
      find('parameter-groups').append(fieldset);
    }
    return fields;
  }

  function renderDraft() {
    let changed = false;
    for (const [key, input] of inputs) {
      const dirty = drafts.has(key) && !(legacy && advanced.has(key)) &&
        input.valueAsNumber !== state?.parameters?.[key];
      input.closest('.field').classList.toggle('changed', dirty);
      changed ||= dirty;
    }
    find('discard-draft').hidden = !changed || !state?.streamReady;
    find('discard-draft').disabled = inputs.get('massKg').disabled;
    find('draft-indicator').hidden = !changed;
    text('draft-indicator', state?.status === 'solving' ? '正在求解新工况，画面和数据仍为上一轮。' :
      state?.streamReady ? '高亮参数为草稿，重新求解后生效。' : '工况已暂存，连接成功后可求解。');
  }

  function loadExample(overrides) {
    for (const [, fields] of parameterGroups) {
      for (const [key, , , value] of fields) {
        inputs.get(key).value = overrides[key] ?? value;
        drafts.add(key);
      }
    }
    renderDraft();
  }

  function syncInputs() {
    for (const [key, input] of inputs) {
      const value = state.parameters?.[key];
      if (!Number.isFinite(value)) continue;
      // While a solve is pending the server still reports the previous take's parameters.
      if (state.status !== 'solving' && input.valueAsNumber === value) drafts.delete(key);
      if (!drafts.has(key) && input.valueAsNumber !== value) input.value = value;
    }
  }

  // Every request belongs to one acknowledged module. A late response from a
  // previous tab or a cancelled switch cannot restart that module's rendering.
  window.sim2realFetch = async (path, options = {}) => {
    const current = selection;
    if (!current?.ready) throw new DOMException('视口尚未连接', 'AbortError');
    const signal = current.controller.signal;
    const response = await fetch(path, {
      ...options,
      signal: options.signal ? AbortSignal.any([options.signal, signal]) : signal,
      headers: {...options.headers, 'X-Sim2Real-Generation': String(current.generation)},
    });
    if (!signal.aborted && response.status === 409 && response.headers.get('X-Sim2Real-Stale') === '1') {
      superseded();
    }
    signal.throwIfAborted();
    return response;
  };

  async function request(path, options = {}) {
    const sendRequest = path.startsWith(endpoint + '/') ? window.sim2realFetch : fetch;
    const response = await sendRequest(path, {cache: 'no-store', credentials: 'same-origin', ...options});
    if (response.status === 401 || (response.redirected && new URL(response.url).pathname === '/login')) {
      location.replace('/login');
      throw new Error('登录已失效。');
    }
    if (response.status === 204) return {};
    const data = await response.json().catch(() => null);
    if (!response.ok) {
      const detail = data?.detail ?? data?.message;
      throw new Error(typeof detail === 'string' && detail ? detail : '无法连接 Omniverse 服务。');
    }
    if (data === null) throw new Error('Omniverse 服务返回了空响应。');
    return data;
  }

  async function checkSession() {
    try {
      const session = await request('/auth/me');
      text('session-user', session.username || '');
      find('port-home').hidden = session.role !== 'admin' || Boolean(session.sim2real_only);
    } catch (failure) {
      console.warn(failure.message);
    }
  }

  function stopStream() {
    frame.removeAttribute('src');
    frame.hidden = true;
    frameStarted = 0;
  }

  function streamFailed() {
    if (!frame.hasAttribute('src')) return;
    stopStream();
    frameFailures += 1;
    frameRetryAt = Date.now() + Math.min(5500, 450 * 2 ** frameFailures);
    renderStream();
  }

  function renderStream() {
    const online = Boolean(state) && stateFailures === 0;
    const shouldStream = online && state.streamReady && grabVisible();
    if (!shouldStream) {
      stopStream();
      frameFailures = 0;
      frameRetryAt = 0;
    } else if (!frame.hasAttribute('src') && Date.now() >= frameRetryAt) {
      frameStarted = Date.now();
      // A fresh request is only needed after initial connection, a stream failure, or returning to the tab.
      frame.src = `${endpoint}/stream?attempt=${++streamAttempt}&generation=${selection.generation}`;
    }
    const visible = shouldStream && frame.hasAttribute('src') && frame.naturalWidth > 0;
    if (visible) {
      frameFailures = 0;
      frameStarted = 0;
    } else if (shouldStream && frameStarted && Date.now() - frameStarted > 12_000) {
      streamFailed();
      return;
    }
    frame.hidden = !visible;
    find('stream-placeholder').hidden = visible;
    find('scene-readout').hidden = !visible;
    find('scene-sway').hidden = !visible;
    const spec = find('stream-spec');
    spec.hidden = !visible;
    if (visible) {
      const {width, height, fps, captureFps} = state.render || {};
      const size = `${width || frame.naturalWidth} × ${height || frame.naturalHeight}`;
      const rate = captureFps > 0 ? ` · 采集 ${captureFps.toFixed(1)} fps` : '';
      setText(spec, Number.isFinite(fps) ? `${size}${rate} · 目标 ${fps} fps` : size);
      return;
    }

    const placeholders = {
      connecting: ['正在连接原生视口', ''],
      offline: ['与 Omniverse 的连接中断', '正在尝试重新连接。'],
      closed: ['仿真视口尚未开启', '连接后可查看原生 RTG220 画面。'],
      opening: ['正在开启 Omniverse 视口', '等待外四码头 4C 场景完成加载。'],
      error: ['原生视口暂不可用', '可以重新连接。'],
    };
    const mode = stateFailures ? 'offline' : pending === 'open' && !state?.streamReady ? 'opening' : state?.status || 'connecting';
    const [title, description] = placeholders[mode] || (frameFailures
      ? ['正在重新连接实况画面', ''] : ['正在等待 Omniverse 画面', '']);
    text('stream-title', title);
    text('stream-message', description);
  }

  function renderControls() {
    const online = Boolean(state) && stateFailures === 0;
    const status = state?.status;
    const canControl = online && state.controller && state.streamReady;
    const canAct = canControl && !pending && status !== 'solving';
    const canEdit = canAct && status !== 'playing';
    const canPrepare = canEdit || (!state?.streamReady && !pending);
    const supportsComparison = state?.capabilities?.antiSway === true;
    const solving = status === 'solving' || pending === 'run' || pending === 'compare';
    const comparison = state?.comparison;
    const needsConnection = !online || status === 'closed' || status === 'opening' || !state.streamReady || !state.controller;
    find('connection-controls').hidden = !needsConnection;
    openButton.disabled = Boolean(pending) || (online && status === 'opening');
    openButton.textContent = pending === 'open' || (online && status === 'opening') ? '正在连接…' :
      online && state.streamReady && !state.controller ? '申请控制' : '连接仿真视口';
    text('control-status', online && state.streamReady ? (state.controller ? '控制模式' : '观看模式') : '视口未连接');

    compareButton.hidden = legacy;
    compareButton.disabled = !canEdit || !supportsComparison;
    find('single-mode').hidden = legacy;
    find('gust-hint').hidden = legacy;
    find('preset-note').hidden = legacy;
    for (const id of ['gust-example', 'video-example']) {
      find(id).hidden = legacy;
      find(id).disabled = !canPrepare;
    }
    singleMode.disabled = !canPrepare;
    runButton.classList.toggle('primary', legacy);
    runButton.disabled = !canEdit;
    text('run-button', legacy ? (solving ? '正在解算…' : '求解并播放') : '单次求解');
    text('solve-hint', legacy ? '当前服务仅支持单次求解。升级并重启仿真服务后可使用防摇对比。' :
      !online || !state.streamReady ? '正在等待仿真服务，可先设置工况。' :
      solving ? (status === 'solving' && state.message || 'PhysX 正在求解，请稍候。') :
      !state.controller ? '观看模式下可查看本轮数据，申请控制后可操作。' :
      status === 'playing' ? '回放中，暂停后可修改参数并重新求解。' :
      '先播放关闭防摇的轨迹，再播放开启防摇的轨迹。');
    for (const [key, input] of inputs) {
      const omit = legacy && advanced.has(key);
      input.closest('.field').hidden = omit;
      input.disabled = !canPrepare || omit;
    }
    renderDraft();
    find('replay-controls').hidden = !comparison;
    const mode = state?.antiSway ? 'on' : 'off';
    const take = find('take-label');
    take.hidden = !supportsComparison || !state.streamReady;
    take.dataset.mode = mode;
    setText(take, state?.antiSway ? '防摇开启' : '防摇关闭');
    for (const button of replayButtons) {
      button.disabled = !canAct || !comparison;
      button.setAttribute('aria-pressed', String(mode === button.dataset.replay));
    }
    find('from-stop').disabled = !canAct;
    for (const button of cameraButtons) {
      button.disabled = !canAct;
      button.setAttribute('aria-pressed', String(state?.camera === button.dataset.camera));
    }
    const hasTimeline = state?.duration > 0;
    for (const button of playbackButtons) {
      const action = button.dataset.action;
      button.disabled = !canAct || !hasTimeline || (action === 'pause' && status !== 'playing') ||
        (action === 'play' && status === 'playing');
      if (action === 'play') setText(button, status === 'paused' ? '继续' : '播放');
    }
    const error = find('parameter-error');
    const message = commandError || (status === 'error' ? state.message : '');
    setText(error, message || '');
    error.hidden = !message;
  }

  function number(value, digits = 2) {
    return Number.isFinite(value) ? value.toFixed(digits) : '—';
  }

  function renderTelemetry() {
    const connected = Boolean(state) && stateFailures === 0;
    const mode = stateFailures ? 'offline' : pending === 'open' && !state?.streamReady ? 'opening' :
      pending === 'run' || pending === 'compare' ? 'solving' :
      state?.status === 'playing' && state.phase === 'settle' ? 'settle' : state?.status || 'connecting';
    const badge = find('run-state');
    badge.dataset.status = mode;
    setText(badge, labels[mode] || '等待仿真');
    const {sway = {}, velocity = {}, time, duration, peakSway, ropeLength, attached, phase, phaseLabel} = connected ? state : {};
    text('scene-phase', phaseLabel || labels[mode] || '等待仿真');
    const gate = find('landing-status');
    const landing = state?.landing;
    gate.hidden = !(connected && Number.isFinite(landing?.amplitude) && ['transfer', 'settle', 'dropLower'].includes(phase));
    if (!gate.hidden) {
      const cm = v => number(v * 100, 1);
      const status = phase === 'dropLower' ? '已放行' : phase === 'transfer' ? '转运中' :
        '连续达标 ' + number(landing.stableS) + ' / 0.30 s';
      setText(gate, `${status}　余摆幅 ${cm(landing.amplitude)} / 5.5 cm　摆速 ${cm(landing.speed)} / 5 cm/s　对位偏差 ${cm(landing.error)} / 5.5 cm`);
    }
    text('scene-time', Number.isFinite(time) ? `${number(time, 1)} / ${number(duration, 1)} s` : '—');
    text('scene-offset', Number.isFinite(sway.offset) ? `${number(sway.offset)} m` : '—');
    text('scene-angle', Number.isFinite(sway.angleDeg) ? `${number(sway.angleDeg)}°` : '—');
    text('sway-offset', number(sway.offset));
    text('sway-angle', number(sway.angleDeg));
    text('peak-sway', number(peakSway));
    text('rope-length', number(ropeLength));
    for (const axis of ['gantry', 'trolley', 'hoist']) text(`${axis}-speed`, number(Math.abs(velocity[axis])));
    text('grip-status', typeof attached === 'boolean' ? (attached ? '已锁定' : '已解锁') : '—');
    const active = stages.findIndex(stage => stage.dataset.stages.split(' ').includes(phase));
    stages.forEach((stage, index) => {
      stage.dataset.state = active === index ? 'current' : index < active || mode === 'complete' ? 'done' : '';
      if (active === index) stage.setAttribute('aria-current', 'step');
      else stage.removeAttribute('aria-current');
    });
    renderChart();
  }

  function captureSample(next) {
    const offset = next.sway?.offset;
    if (!Number.isFinite(next.time) || !Number.isFinite(offset)) return;
    if (next.time < samples.at(-1)?.time) samples = [];
    if (next.time !== samples.at(-1)?.time) samples.push({time: next.time, offset});
    const cutoff = next.time - plotSeconds;
    while (samples.length > 1 && samples[0].time < cutoff) samples.shift();
  }

  function renderChart() {
    find('sway-chart').hidden = samples.length < 2;
    if (samples.length < 2) return;
    const end = samples.at(-1).time;
    const start = Math.max(0, end - plotSeconds);
    const limit = Math.max(0.1, Math.ceil(Math.max(...samples.map(sample => sample.offset)) * 10) / 10);
    text('chart-max', `${limit.toFixed(1)} m`);
    find('chart-trace').setAttribute('points', samples.map(({time, offset}) =>
      `${((time - start) / plotSeconds * 1000).toFixed(1)},${(95 - offset / limit * 94).toFixed(1)}`).join(' '));
  }

  function change(before, after, unit) {
    if (!Number.isFinite(before) || !Number.isFinite(after)) return '—';
    const delta = after - before;
    if (Math.abs(delta) < 1e-8) return '持平';
    const direction = delta > 0 ? '增加' : '减少';
    // A zero baseline has no defined percentage. Report an absolute amount instead.
    const relative = unit !== 's' && before > 0;
    const amount = relative ? Math.abs(delta) / before * 100 : Math.abs(delta);
    const digits = relative ? 1 : unit === 'm' ? 3 : 2;
    const value = amount < 10 ** -digits ? '不足 ' + 10 ** -digits : number(amount, digits);
    return direction + ' ' + value + (relative ? '%' : ' ' + unit);
  }

  function renderResults({off, on, periodS}) {
    const adaptive = Number.isFinite(off.waitS) && Number.isFinite(on.waitS);
    const rows = [
      ...(adaptive ? [
      ['stopAmplitudeM', '停车余摆幅', 'm'],
      ['stopSpeedMps', '停车摆速', 'm/s'],
      ['stopErrorM', '停车对位偏差', 'm'],
      ] : [
      ['swingPpM', '停车峰峰值', 'm'],
      ['settleRmsM', '停车均方根', 'm'],
      ['settlePeakM', '停车水平峰值', 'm'],
      ]),
      ['peakM', '转运水平峰值', 'm'],
      ['transferS', '转运耗时', 's'],
      ...(adaptive ? [['waitS', '停车等待', 's']] : []),
      ['cycleS', '整轮耗时', 's'],
    ];
    find('comparison-rows').replaceChildren(...rows.map(([key, label, unit]) => {
      const row = document.createElement('tr');
      const name = document.createElement('th');
      name.scope = 'row';
      name.textContent = label + ' (' + unit + ')';
      row.append(name);
      for (const take of [off, on]) {
        const value = document.createElement('td');
        value.textContent = number(take[key], unit === 's' ? 2 : 3);
        row.append(value);
      }
      const delta = document.createElement('td');
      delta.textContent = change(off[key], on[key], unit);
      delta.className = on[key] < off[key] ? 'decrease' : on[key] > off[key] ? 'increase' : '';
      row.append(delta);
      return row;
    }));
    const headline = adaptive ? '停车等待' + change(off.waitS, on.waitS, 's') :
      '停车后峰峰值' + change(off.swingPpM, on.swingPpM, 'm');
    text('quick-result', headline + '　查看对比 ↓');
    find('quick-result').dataset.change = on.cycleS > off.cycleS ? 'increase' : 'decrease';
    text('comparison-summary', headline +
      '，整轮耗时' + change(off.cycleS, on.cycleS, 's') + '。估计摆动周期 ' + number(periodS) + ' s。');
    const values = parameterGroups.flatMap(([, fields]) => fields.map(([key, label, unit]) =>
      label + ' ' + (state.parameters?.[key] ?? '—') + ' ' + unit));
    text('take-parameters', '本轮对比工况　' + values.join('，'));
  }

  function drawTraces({off, on}) {
    const traces = [off, on].map(take => take.trace.filter(([t, y]) =>
      Number.isFinite(t) && Number.isFinite(y) && (!zoomStop || t >= 0)));
    const end = Math.max(...traces.map(trace => trace.at(-1)?.[0] || 0.01));
    text('wait-end', '+' + number(end) + ' s');
    let start = 0;
    let peak = 0;
    for (const trace of traces) {
      for (const [t, y] of trace) {
        start = Math.min(t, start);
        peak = Math.max(Math.abs(y), peak);
      }
    }
    const limit = Math.max(0.01, Math.ceil(peak * 100) / 100);
    const x = seconds => (seconds - start) * 1000 / (end - start);
    chartRange = {start, x};
    text('upper-limit', '+' + number(limit));
    text('lower-limit', '−' + number(limit));
    text('transfer-start', start < 0 ? number(start, 1) + ' s' : '');
    find('stop-label').style.left = x(0) / 10 + '%';
    find('stop-label').classList.toggle('at-start', start === 0);
    find('stop-window').setAttribute('x', x(0));
    find('stop-window').setAttribute('width', 1000 - x(0));
    find('stop-line').setAttribute('x1', x(0));
    find('stop-line').setAttribute('x2', x(0));
    traces.forEach((trace, i) => {
      const points = trace.map(([t, y]) => number(x(t), 1) + ',' + number(100 - y / limit * 100, 2));
      find(i ? 'trace-on' : 'trace-off').setAttribute('points', points.join(' '));
    });
  }

  function renderComparison() {
    const comparison = state?.comparison;
    find('comparison').hidden = !comparison;
    find('quick-result').hidden = !comparison || state.status === 'solving';
    text('comparison-heading', state?.status === 'solving' ? '上一轮防摇效果对比' : '防摇效果对比');
    if (!comparison) {
      chartKey = '';
      return;
    }
    const key = JSON.stringify([comparison, state.parameters, zoomStop]);
    if (chartKey !== key) {
      renderResults(comparison);
      drawTraces(comparison);
      chartKey = key;
    }
    const take = state.antiSway ? comparison.on : comparison.off;
    const seconds = state.time - take.stopS;
    const playhead = find('playhead');
    const active = !stateFailures && seconds >= chartRange.start && seconds <= take.trace.at(-1)?.[0];
    playhead.toggleAttribute('hidden', !active);
    if (active) {
      playhead.setAttribute('x1', chartRange.x(seconds));
      playhead.setAttribute('x2', chartRange.x(seconds));
    }
  }

  function render() {
    renderControls();
    renderTelemetry();
    renderComparison();
    renderStream();
  }

  function acceptState(next) {
    if (typeof next.status !== 'string') throw new Error('Omniverse 状态响应不可用。');
    const foreground = grabVisible();
    const shouldOpen = foreground && !sawInitialState && !pending &&
      (next.status === 'closed' || (next.streamReady && !next.controller));
    if (foreground) sawInitialState = true;
    if (next.antiSway !== state?.antiSway) samples = [];
    if (next.streamReady) legacy = next.capabilities?.antiSway !== true;
    state = next;
    stateFailures = 0;
    syncInputs();
    captureSample(state);
    render();
    if (shouldOpen) void send('open');
  }

  function schedulePoll(delay) {
    clearTimeout(pollTimer);
    if (grabVisible()) pollTimer = setTimeout(poll, delay);
  }

  async function poll() {
    if (!grabVisible() || stateRequest) return;
    const controller = new AbortController();
    stateRequest = controller;
    const deadline = setTimeout(() => controller.abort(), 4500);
    try {
      const next = await request(`${endpoint}/state`, {signal: controller.signal});
      if (stateRequest === controller) acceptState(next);
    } catch (failure) {
      if (stateRequest === controller) {
        stateFailures += 1;
        sawInitialState = false;
        render();
      }
    } finally {
      clearTimeout(deadline);
      if (stateRequest === controller) {
        stateRequest = null;
        schedulePoll(Math.min(5000, pollDelay * 2 ** Math.min(3, stateFailures)));
      }
    }
  }

  function refresh() {
    const old = stateRequest;
    stateRequest = null;
    old?.abort();
    schedulePoll(0);
  }

  async function send(action, details = {}) {
    if (pending || !grabVisible()) return;
    const current = selection;
    pending = action;
    commandError = '';
    render();
    try {
      const result = await request(`${endpoint}/command`, {method: 'POST', headers: {'Content-Type': 'application/json'},
        body: JSON.stringify({action, ...details}), signal: AbortSignal.timeout(15000)});
      if (current !== selection) return;
      if (action === 'open' && result.controller === false) commandError = '当前由另一个会话控制。可以继续观看画面。';
      if (['run', 'compare', 'replay'].includes(action)) samples = [];
      if (result.status) acceptState(result);
    } catch (failure) {
      if (current === selection) commandError = failure.name === 'TimeoutError' ? '视口响应超时，请重新连接。' : failure.message;
    } finally {
      if (current === selection) {
        pending = '';
        render();
        refresh();
      }
    }
  }

  function deactivate() {
    const old = selection;
    selection = null;
    if (!old) return;
    clearTimeout(old.timer);
    old.controller.abort();
    old.page.inert = true;
    if (!old.ready) return;
    if (old.page !== grab) {
      modules.get(old.page).setActive(false);
      return;
    }
    pending = '';
    sawInitialState = false;
    refresh();
    renderStream();
  }

  function notice(message, retry = false) {
    text('module-message', message);
    find('module-retry').hidden = !retry;
    find('module-transition').hidden = !message;
  }

  function superseded() {
    deactivate();
    notice('当前页面的视口已失效或已切换到其他页面。请重新连接。', true);
  }

  function selectRequest(module, generation, options) {
    return fetch(endpoint + '/select', {
      method: 'POST', cache: 'no-store', credentials: 'same-origin',
      headers: {'Content-Type': 'application/json'}, body: JSON.stringify({module, generation}), ...options,
    });
  }

  async function connect(current) {
    let ready = false;
    let problem = '';
    try {
      const signal = AbortSignal.any([current.controller.signal, AbortSignal.timeout(8000)]);
      const response = await selectRequest(current.page.id, current.generation, {signal});
      if (selection !== current) return;
      if (response.status === 409) return superseded();
      if (response.status === 401 || (response.redirected && new URL(response.url).pathname === '/login')) {
        location.replace('/login');
        return;
      }
      const data = await response.json();
      if (response.ok) ready = data.ready === true;
      else problem = typeof data.detail === 'string' && data.detail || '仿真服务暂时繁忙。';
    } catch {
      problem = '暂时无法连接仿真服务。';
    }
    if (selection !== current) return;
    if (!ready) {
      if (Date.now() - current.started >= 20000) {
        deactivate();
        notice(problem || '仿真视口连接超时，请稍后重试。', true);
        return;
      }
      notice(problem ? problem + ' 正在重试…' : '正在等待上一个视口释放…');
      current.timer = setTimeout(() => connect(current), problem ? 1000 : 150);
      return;
    }
    current.ready = true;
    current.page.inert = false;
    notice('');
    if (current.page === grab) refresh();
    else modules.get(current.page).setActive(true);
  }

  function selectModule() {
    const pages = [...modules.keys()];
    const active = pages.find(page => location.hash === '#' + page.id) || grab;
    if (selection?.page === active) return;
    deactivate();
    for (const page of pages) page.hidden = page !== active;
    active.inert = true;
    for (const link of document.querySelectorAll('.workbench-nav a')) {
      if (link.hash === '#' + active.id) {
        link.setAttribute('aria-current', 'page');
        document.title = link.textContent + ' · Sim2Real';
      } else {
        link.removeAttribute('aria-current');
      }
    }
    if (document.hidden) return;
    generation = Math.max(generation + 1, Math.floor((performance.timeOrigin + performance.now()) * 1000));
    selection = {page: active, generation, controller: new AbortController(), started: Date.now(), ready: false};
    notice('正在连接仿真视口…');
    void connect(selection);
  }

  form.addEventListener('submit', (event) => {
    event.preventDefault();
    const compare = !legacy && event.submitter !== runButton;
    if ((compare ? compareButton : runButton).disabled || !form.reportValidity()) return;
    const parameters = Object.fromEntries([...inputs].filter(([, input]) => !input.disabled)
      .map(([key, input]) => [key, input.valueAsNumber]));
    if (compare) send('compare', {parameters});
    else send('run', legacy ? {parameters} : {parameters, antiSway: singleMode.checked});
  });
  find('gust-example').addEventListener('click', () => loadExample({gustMps: 2}));
  find('video-example').addEventListener('click', () => loadExample(videoExample));
  find('discard-draft').addEventListener('click', () => {
    drafts.clear();
    syncInputs();
    renderDraft();
  });
  for (const button of replayButtons) button.addEventListener('click', () =>
    send('replay', {antiSway: button.dataset.replay === 'on', fromStop: find('from-stop').checked}));
  for (const button of windowButtons) button.addEventListener('click', () => {
    zoomStop = button.dataset.window === 'stop';
    for (const option of windowButtons) option.setAttribute('aria-pressed', String(option === button));
    renderComparison();
  });
  openButton.addEventListener('click', () => send('open'));
  for (const button of cameraButtons) button.addEventListener('click', () => send('camera', {camera: button.dataset.camera}));
  for (const button of playbackButtons) button.addEventListener('click', () => send(button.dataset.action));
  frame.addEventListener('load', renderStream);
  frame.addEventListener('error', streamFailed);
  find('module-retry').addEventListener('click', selectModule);
  for (const link of document.querySelectorAll('.workbench-nav a')) {
    link.addEventListener('click', () => {
      if (!selection && link.hash === location.hash) selectModule();
    });
  }
  document.addEventListener('visibilitychange', () => document.hidden ? deactivate() : selectModule());
  window.addEventListener('pagehide', () => {
    deactivate();
    if (generation) void selectRequest('', generation, {keepalive: true}).catch(() => {});
  });
  window.addEventListener('pageshow', event => { if (event.persisted) selectModule(); });
  window.addEventListener('hashchange', selectModule);
  checkSession();
  render();
  selectModule();
})();
