(() => {
  'use strict';

  const find = (id) => document.getElementById(id);
  const endpoint = '/api/sim2real';
  const form = find('parameters-form');
  const frame = find('viewport-frame');
  const runButton = find('run-button');
  const openButton = find('open-button');
  const cameraButtons = [...document.querySelectorAll('[data-camera]')];
  const playbackButtons = [...document.querySelectorAll('[data-action]')];
  const stages = [...document.querySelectorAll('[data-stages]')];
  const plotSeconds = 20;
  const pollDelay = 700;
  const labels = {
    connecting: '正在连接', offline: '连接中断', closed: '视口未连接', opening: '正在开启视口',
    ready: '待开始', solving: 'PhysX 解算中', playing: '运行中', settle: '停稳观摆',
    paused: '已暂停', complete: '已完成', error: '仿真异常',
  };
  const parameterGroups = [
    ['集装箱与绳索', [
      ['massKg', '集装箱总重', 'kg', 24000, 2500, 36000, 100],
      ['ropeLengthM', '转运绳长', 'm', 10.5, 6, 10.8, 0.1],
      ['ropeDamping', '摆动阻尼', 's⁻¹', 0.23, 0.05, 0.8, 0.01],
    ]],
    ['风场', [
      ['windSpeedMps', '风速', 'm/s', 10, 0, 25, 0.5],
      ['windDirectionDeg', '风向', '°', 90, 0, 359, 1],
    ], '风向按吹向填写，0° 为大车正向，90° 为小车正向。'],
    ['运行速度', [
      ['trolleySpeedMps', '小车速度', 'm/s', 2, 0.2, 3, 0.1],
      ['hoistSpeedMps', '吊具升降速度', 'm/s', 1, 0.2, 1, 0.1],
    ], '大车固定在同一贝位。'],
  ];

  const inputs = buildInputs();
  const drafts = new Set();
  let state = null;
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
        input.setAttribute('aria-describedby', suffix.id);
        input.addEventListener('input', () => drafts.add(key));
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
        fieldset.append(hint);
      }
      find('parameter-groups').append(fieldset);
    }
    return fields;
  }

  async function request(path, options = {}) {
    const response = await fetch(path, {cache: 'no-store', credentials: 'same-origin', ...options});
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
      find('port-home').hidden = session.role !== 'admin';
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
    const shouldStream = online && state.streamReady && !document.hidden;
    if (!shouldStream) {
      stopStream();
      frameFailures = 0;
      frameRetryAt = 0;
    } else if (!frame.hasAttribute('src') && Date.now() >= frameRetryAt) {
      frameStarted = Date.now();
      // A fresh request is only needed after initial connection, a stream failure, or returning to the tab.
      frame.src = `${endpoint}/stream?attempt=${++streamAttempt}`;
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
      const {width, height, fps} = state.render || {};
      const size = `${width || frame.naturalWidth} × ${height || frame.naturalHeight}`;
      setText(spec, Number.isFinite(fps) ? `${size} · 目标 ${fps} fps` : size);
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
    const needsConnection = !online || status === 'closed' || status === 'opening' || !state.streamReady || !state.controller;
    find('connection-controls').hidden = !needsConnection;
    openButton.disabled = Boolean(pending) || (online && status === 'opening');
    openButton.textContent = pending === 'open' || status === 'opening' ? '正在连接…' :
      online && state.streamReady && !state.controller ? '申请控制' : '连接仿真视口';
    text('control-status', online && state.streamReady ? (state.controller ? '控制模式' : '观看模式') : '视口未连接');

    runButton.disabled = !canEdit;
    runButton.textContent = status === 'solving' || pending === 'run' ? '正在解算…' : '求解并播放';
    for (const [, input] of inputs) input.disabled = !canEdit;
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
      pending === 'run' ? 'solving' : state?.status === 'playing' && state.phase === 'settle' ? 'settle' : state?.status || 'connecting';
    const badge = find('run-state');
    badge.dataset.status = mode;
    setText(badge, labels[mode] || '等待仿真');
    const {sway = {}, velocity = {}, time, duration, peakSway, ropeLength, attached, phase, phaseLabel} = connected ? state : {};
    text('scene-phase', phaseLabel || labels[mode] || '等待仿真');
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

  function render() {
    renderControls();
    renderTelemetry();
    renderStream();
  }

  function acceptState(next) {
    if (typeof next.status !== 'string') throw new Error('Omniverse 状态响应不可用。');
    const foreground = !document.hidden;
    const shouldOpen = foreground && !sawInitialState && !pending &&
      (next.status === 'closed' || (next.streamReady && !next.controller));
    if (foreground) sawInitialState = true;
    state = next;
    stateFailures = 0;
    for (const [key, input] of inputs) {
      const value = state.parameters?.[key];
      if (!drafts.has(key) && Number.isFinite(value) && input.valueAsNumber !== value) input.value = value;
    }
    captureSample(state);
    render();
    if (shouldOpen) void send('open');
  }

  function schedulePoll(delay) {
    clearTimeout(pollTimer);
    if (!document.hidden) pollTimer = setTimeout(poll, delay);
  }

  async function poll() {
    if (document.hidden || stateRequest) return;
    const controller = new AbortController();
    stateRequest = controller;
    const deadline = setTimeout(() => controller.abort(), 4500);
    try {
      const next = await request(`${endpoint}/state`, {signal: controller.signal});
      if (stateRequest === controller) acceptState(next);
    } catch (failure) {
      if (stateRequest === controller) {
        stateFailures += 1;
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
    if (pending) return;
    pending = action;
    commandError = '';
    render();
    try {
      const result = await request(`${endpoint}/command`, {method: 'POST', headers: {'Content-Type': 'application/json'},
        body: JSON.stringify({action, ...details})});
      if (action === 'open' && result.controller === false) commandError = '当前由另一个会话控制。可以继续观看画面。';
      if (action === 'run') {
        drafts.clear();
        samples = [];
      }
    } catch (failure) {
      commandError = failure.message;
    } finally {
      pending = '';
      render();
      refresh();
    }
  }

  function respondToVisibility() {
    if (document.hidden) {
      clearTimeout(pollTimer);
      const old = stateRequest;
      stateRequest = null;
      old?.abort();
      stopStream();
    } else {
      refresh();
    }
  }

  form.addEventListener('submit', (event) => {
    event.preventDefault();
    if (runButton.disabled || !form.reportValidity()) return;
    send('run', {parameters: Object.fromEntries([...inputs].map(([key, input]) => [key, input.valueAsNumber]))});
  });
  openButton.addEventListener('click', () => send('open'));
  for (const button of cameraButtons) button.addEventListener('click', () => send('camera', {camera: button.dataset.camera}));
  for (const button of playbackButtons) button.addEventListener('click', () => send(button.dataset.action));
  frame.addEventListener('load', renderStream);
  frame.addEventListener('error', streamFailed);
  document.addEventListener('visibilitychange', respondToVisibility);
  window.addEventListener('pageshow', respondToVisibility);
  checkSession();
  render();
  refresh();
})();
