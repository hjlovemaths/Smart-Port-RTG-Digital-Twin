// The IECS shell owns authentication, polling and the one-command-at-a-time guard.
window.mountAivDispatch = (host, command) => {
  host.innerHTML = `
    <div class="aiv-title"><h2>动态任务调度中心</h2><button data-scale>大规模优化 ↗</button></div>
    <div data-intro>
      <p>外四实景卸船 · 4 辆 AIV / 2 台岸桥 / 3 台场桥</p>
      <p>开局 6 票。车辆落箱后可在堆场直接接单。使用左侧三维画面跟随车辆，或打开大规模优化对比两种派车策略。</p>
      <button class="iecs-primary" data-start>启动 AIV 仿真</button>
    </div>
    <div data-live hidden>
      <div class="iecs-toolbar">
        <button data-pause class="iecs-primary">暂停</button>
        <select data-speed aria-label="AIV 仿真速度"><option value="1">1×</option><option value="5">5×</option>
          <option value="10">10×</option><option value="20">20×</option></select>
        <button data-reset>结束本轮</button>
      </div>
      <p data-problem role="status"></p>
      <div class="aiv-counts"></div>
      <div class="aiv-block">
        <h2>车队 <small>点击车号跟随</small></h2>
        <div class="iecs-toolbar"><button data-quay-view>双岸桥</button><button data-yard-view>堆场全景</button></div>
        <div data-vehicles></div>
      </div>
      <div class="aiv-block">
        <h2>新增 40 尺卸船任务</h2>
        <div class="iecs-toolbar">
          <select data-sts aria-label="来源岸桥"></select>
          <select data-area aria-label="目标箱区"></select>
          <button data-add class="iecs-primary">入队</button>
        </div>
        <div data-tickets></div>
        <details><summary>已落箱与撤销记录</summary><div data-finished></div></details>
      </div>
      <details class="aiv-block"><summary>设备停派与恢复</summary>
        <p>停派后完成已接任务，保留待派任务的船箱和目标位。</p><div data-stations></div>
      </details>
      <div class="aiv-block"><h2>调度记录</h2><div data-log></div></div>
    </div>`;
  const get = selector => host.querySelector(selector);
  const send = (name, args) => command('aiv_' + name, args);
  const sts = get('[data-sts]'), area = get('[data-area]'), speed = get('[data-speed]');
  const pause = get('[data-pause]'), add = get('[data-add]');
  let snapshot, busy;
  get('[data-scale]').onclick = () => window.openAivScale(host);
  get('[data-start]').onclick = () => send('start');
  get('[data-quay-view]').onclick = () => send('view', {view:'quay'});
  get('[data-yard-view]').onclick = () => send('view', {view:'yard'});
  get('[data-reset]').onclick = () => {
    if (window.confirm('结束本轮 AIV 仿真并恢复初始场景？本轮任务记录会清空。')) send('reset');
  };
  pause.onclick = () => send(snapshot.paused ? 'resume' : 'pause');
  speed.onchange = () => send('speed', {speed: Number(speed.value)});
  add.onclick = () => send('enqueue', {crane: sts.value, area: area.value});
  function capacity() {
    add.disabled = busy || !snapshot?.stock?.[sts.value] || !snapshot?.slots?.[area.value];
  }
  sts.onchange = area.onchange = capacity;

  function options(select, counts, label) {
    for (const [key, count] of Object.entries(counts || {})) {
      const option = [...select.options].find(o => o.value === key) || new Option('', key);
      if (!option.parentNode) select.add(option);
      option.disabled = !count;
      const text = label(key) + ' · 余' + count;
      if (option.textContent !== text) option.textContent = text;
    }
    if (!counts?.[select.value]) select.value = Object.keys(counts || {}).find(k => counts[k]) || select.options[0]?.value || '';
  }
  function node(tag, text, cls = '') {
    const el = document.createElement(tag);
    el.className = cls;
    el.textContent = text;
    return el;
  }
  function button(text, action, args) {
    const el = node('button', text);
    el.onclick = () => send(action, args);
    return el;
  }
  function textRows(selector, lines) {
    const container = get(selector);
    if (container.dataset.signature === JSON.stringify(lines)) return;
    container.dataset.signature = JSON.stringify(lines);
    container.replaceChildren(...lines.map(text => node('div', text, 'aiv-line')));
  }
  // Keep DOM nodes stable on each 900 ms poll, particularly focused controls.
  const vehicles = new Map();
  function renderCar(v) {
    let row = vehicles.get(v.key);
    if (!row) {
      const el = node('div', '', 'aiv-car');
      const focus = button(v.key, 'focus', {vehicle:v.key});
      const toggle = node('button', '');
      const label = node('strong', '');
      const note = node('small', '');
      el.append(focus, label, toggle, note);
      get('[data-vehicles]').append(el);
      row = {el, toggle, label, note};
      vehicles.set(v.key, row);
    }
    row.toggle.textContent = v.enabled ? '停派' : '恢复';
    row.toggle.onclick = () => send('enabled', {vehicle:v.key, enabled:!v.enabled});
    row.label.textContent = v.status;
    row.el.classList.toggle('held', !v.enabled || Boolean(v.waiting));
    const route = v.phase === 5 ? '停车场' : v.phase === 4 ? '返场' : `${v.box_id} · ${v.crane} → ${v.slot}`;
    row.note.textContent = `${route} · ${(v.speed*3.6).toFixed(1)} km/h` + (v.enabled ? '' : ' · 已停派');
    row.el.title = v.reason || v.status;
  }
  let signature;
  function renderQueue(tickets, stations, disabled) {
    const next = JSON.stringify([tickets, stations, disabled]);
    if (signature === next) return;
    signature = next;
    const queue = get('[data-tickets]'), equipment = get('[data-stations]');
    queue.replaceChildren();
    equipment.replaceChildren();
    const finished = [];
    for (const t of tickets) {
      const title = `${t.box_id} · ${t.crane} → ${t.slot}`;
      if (t.state !== '待派') {
        if (t.state !== '执行中') finished.push(`${title} · ${t.vehicle || ''} ${t.state}`);
        continue;
      }
      const held = disabled.includes(t.crane) || disabled.includes('RTG_' + t.area);
      const row = node('div', '', 'aiv-ticket' + (held || t.urgent ? ' held' : ''));
      row.append(node('span', (held ? '停派 · ' : '') + title),
        button(t.urgent ? '撤急' : '加急', 'urgent', {box_id:t.box_id, urgent:!t.urgent}),
        button('取消', 'cancel', {box_id:t.box_id}));
      queue.append(row);
    }
    if (!queue.children.length) queue.textContent = '暂无待派任务';
    textRows('[data-finished]', finished.length ? finished.reverse() : ['暂无记录']);
    for (const station of stations) {
      const stopped = disabled.includes(station);
      equipment.append(button(station + (stopped ? ' 恢复' : ' 停派'), 'station', {station, enabled:stopped}));
    }
  }
  return (state, pending) => {
    snapshot = state.aiv;
    busy = pending || !snapshot?.ready || !!snapshot?.error;
    get('[data-intro]').hidden = Boolean(snapshot);
    get('[data-live]').hidden = !snapshot;
    if (!snapshot) {
      const reason = state.external ? '请先关闭真实 IECS 接入' : state.survey_batch_active || state.orders?.length ? '请先复位当前模拟调度'
        : state.mode !== 'survey_handoff' || !state.survey_fleet_available ? '请加载外四全港场景以运行实景联运' : '';
      get('[data-start]').disabled = Boolean(pending || reason);
      return reason || '实景联运就绪 · 仅控制数字场景';
    }
    const a = snapshot;
    get('[data-reset]').disabled = pending;
    pause.disabled = speed.disabled = busy || a.done;
    speed.value = String(a.speed);
    pause.textContent = a.paused ? '继续' : '暂停';
    get('[data-problem]').textContent = a.error || (a.disabled_stations?.length ? '已停派 ' + a.disabled_stations.join('、') : '');
    const tickets = a.tickets || [], fleet = a.vehicles || [];
    const counts = ['待派','执行中','已完成'].map(name => tickets.filter(t => t.state === name).length);
    counts.push(fleet.filter(v => v.phase === 5).length);
    get('.aiv-counts').replaceChildren(...counts.map((n,i) => {
      const box = node('div', ['待派','执行中','落箱','在库'][i]);
      box.prepend(node('b', n));
      return box;
    }));
    if (!fleet.length) {
      vehicles.clear();
      get('[data-vehicles]').replaceChildren();
    }
    for (const car of fleet) renderCar(car);
    options(sts, a.stock, k => k);
    options(area, a.slots, k => k + '区');
    capacity();
    renderQueue(tickets, [...Object.keys(a.stock || {}), ...Object.keys(a.slots || {}).map(k => 'RTG_' + k)], a.disabled_stations || []);
    for (const el of host.querySelectorAll('.aiv-block button:not([data-add]),.aiv-block select')) el.disabled = busy;
    textRows('[data-log]', (a.events || []).slice(-8).reverse());
    if (!a.ready || a.error) return a.error ? '仿真停止' : a.stage || '正在构建港区路网';
    return `${a.done ? '全部返场' : a.paused ? '已暂停' : '运行中'} · ${a.speed}× · ${Math.floor(a.time)} 秒`;
  };
};
