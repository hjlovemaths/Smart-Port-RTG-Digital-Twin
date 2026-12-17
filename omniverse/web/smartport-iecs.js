if (document.documentElement.classList.contains('smartport-iecs')) {
  const speedOptions = [1,5,10,20].map(value => `<option value="${value}">${value}×</option>`).join('');
  const choices = (count, label) => Array.from({length:count}, (_, i) => `<option value="${i+1}">${label(i+1)}</option>`).join('');
  const yardOptions = '<option value="">自动分配</option>' + choices(8, number => `${number} 号场`);
  const host = document.createElement('aside');
  host.id = 'iecs-workbench';
  host.setAttribute('aria-labelledby', 'iecs-title');
  host.innerHTML = `
    <h1 id="iecs-title">IECS 作业工作台</h1>
    <nav class="iecs-toolbar iecs-modes" aria-label="调度模式">
      <button data-mode="simulation" aria-pressed="true">模拟调度</button>
      <button data-mode="aiv" aria-pressed="false">AIV 调度</button>
      <button data-mode="external" aria-pressed="false">真实 IECS 调度</button>
    </nav>
    <p class="iecs-status"><span data-state>正在读取仿真状态</span><span data-picture-rate></span></p>
    <p class="iecs-feedback" data-feedback role="status"></p>
    <section data-aiv hidden></section>
    <section data-simulation>
      <h2>派单与聚焦</h2>
      <label for="iecs-flow">标准流程</label>
      <select id="iecs-flow">
        <option value="unload">卸船入场</option><option value="load">堆场装船</option>
        <option value="gate_in">外车进场落箱</option><option value="gate_out">外车提箱出场</option>
        <option value="transfer">场内转栈</option>
      </select>
      <div class="iecs-toolbar" data-port-options hidden>
        <label data-source-yard>来源场 <select id="iecs-source-yard">${yardOptions}</select></label>
        <label data-target-yard>目标场 <select id="iecs-target-yard">${yardOptions}</select></label>
        <label data-quay-control>货船 <select id="iecs-vessel"><option value="">自动分配</option></select></label>
        <label data-quay-control>岸桥 <select id="iecs-crane"><option value="">自动分配</option></select></label>
        <label data-quay-control>交接车道 <select id="iecs-lane"><option value="">自动分配</option>${choices(5, number => `${number} 号车道`)}</select></label>
        <label>箱型 <select id="iecs-size"><option value="20">20 尺</option><option value="40">40 尺</option></select></label>
      </div>
      <div class="iecs-toolbar">
        <button class="iecs-primary" data-action="start">启动仿真</button>
        <button class="iecs-primary" data-action="submit">提交一单</button>
        <button data-action="mixed" hidden>混合作业（5 单并行）</button>
        <button data-action="port_batch" hidden>基础联动（8 单）</button>
        <button class="iecs-primary" data-action="port_full" hidden>全港联动（28 单）</button>
        <button data-action="focus">聚焦当前任务</button>
      </div>
      <label data-survey-batch-crane hidden>联动岸桥
        <select id="iecs-survey-crane" aria-label="联动岸桥"></select>
      </label>
      <p data-survey-batch-scenario hidden></p>
    </section>
    <section data-simulation>
      <h2>演示控制</h2>
      <div class="iecs-toolbar">
        <button data-action="pause">暂停</button><button data-action="resume">继续</button>
        <button data-action="check_scene">检查场景</button><button data-action="reset">复位演示</button>
      </div>
      <label for="iecs-speed">仿真速度</label>
      <select id="iecs-speed">${speedOptions}</select>
    </section>
    <section data-external hidden>
      <h2>IECS 接入</h2>
      <p data-link-description>一车一箱卸船入场 · 数字桥吊与 RTG</p>
      <div class="iecs-toolbar">
        <button class="iecs-primary" data-link="start">开启接入</button>
        <button class="iecs-primary" data-link="start_fleet" hidden>开启五单接入</button>
        <button class="iecs-primary" data-link="start_edge_jobs" hidden>76 台五类作业接入</button>
        <button class="iecs-primary" data-link="start_aiv_scale" title="启动 50 辆 AIV、16 台岸桥和 30 台场桥的独立边缘设备" hidden>96 台边缘设备 · AIV 大规模测试</button>
        <button class="iecs-primary" data-link="dispatch_edge_jobs" title="按登记车型调度 AIV 和内集卡，派发五类作业共 34 单" hidden>混编调度 · 派发 34 单</button>
        <button data-link="start_edge_fleet" title="16 台桥吊、30 台 RTG、30 台集卡/AIV 同步运动" hidden>76 台往返压测</button>
        <button data-link="start_edge">开启边缘设备接入</button>
        <button class="iecs-primary" data-link="dispatch_edge" hidden>派发卸船任务</button>
        <button data-link="focus">聚焦作业</button>
        <button data-link="aiv_parking" hidden>查看停车区</button>
        <button data-link="stop">关闭接入</button>
      </div>
      <div class="iecs-scale" data-scale-panel hidden>
        <div class="iecs-scale-line"><strong data-scale-status></strong><span data-scale-wave></span></div>
        <div class="iecs-scale-line"><span data-scale-count></span><span data-scale-percent></span></div>
        <progress data-scale-progress value="0" max="1000" aria-label="大规模调度完成进度"></progress>
        <p data-scale-plan></p>
        <div class="iecs-toolbar">
          <button class="iecs-primary" data-link="dispatch_aiv_scale">开始 1,000 单测试</button>
          <button data-link="aiv_pause" hidden>暂停</button>
          <button data-link="aiv_resume" hidden>继续</button>
          <button data-link="aiv_finish_wave" hidden>本轮后停止</button>
        </div>
        <div class="iecs-feedback" data-scale-warning role="status"></div>
      </div>
      <div data-aiv-inspection hidden></div>
      <label for="iecs-external-speed">数字场景速度</label>
      <select id="iecs-external-speed">${speedOptions}</select>
      <dl class="iecs-link-details" data-link-details></dl>
      <details data-motion-devices hidden><summary>边缘设备明细</summary><ul data-motion-rows></ul></details>
    </section>
    <section data-task-section><h2>任务与载箱</h2><ol data-orders></ol><p data-checks></p></section>
    <section data-order-review aria-labelledby="iecs-order-review-title">
      <h2 id="iecs-order-review-title">单票作业复盘</h2>
      <form class="iecs-toolbar" data-review-form>
        <input name="order_id" aria-label="IECS 订单号" placeholder="IECS-00001" required maxlength="17" autocomplete="off">
        <select name="source" aria-label="订单来源"><option value="simulation">模拟</option><option value="external">真实联调</option></select>
        <button type="submit">查询</button>
      </form>
      <p data-review-status class="iecs-event" role="status"></p>
      <div data-review-result hidden>
        <div class="iecs-toolbar"><label for="iecs-review-run">记录批次</label><select id="iecs-review-run"></select></div>
        <dl class="iecs-link-details" data-review-summary></dl>
        <p class="iecs-event" data-review-note></p>
        <section id="iecs-event-telemetry" class="iecs-evidence" data-review-evidence hidden aria-labelledby="iecs-evidence-title">
          <h3 id="iecs-evidence-title"></h3>
          <p class="iecs-event" data-evidence-status role="status"></p>
          <div class="iecs-toolbar" data-evidence-parts hidden>
            <label for="iecs-evidence-part">遥测时段</label><select id="iecs-evidence-part"></select>
          </div>
          <input type="range" min="0" value="0" aria-label="遥测采样位置" data-evidence-scrub hidden>
          <p class="iecs-event" data-evidence-time></p>
          <dl class="iecs-link-details" data-evidence-telemetry></dl>
        </section>
        <ol data-review-events class="iecs-review-timeline"></ol>
      </div>
    </section>
    <section data-traffic-section hidden>
      <details id="iecs-traffic">
        <summary>IECS 收发报文</summary>
        <div class="iecs-toolbar">
          <label for="iecs-message-direction">方向</label>
          <select id="iecs-message-direction"><option value="">全部</option><option value="received">收到</option><option value="sent">发出</option></select>
          <label><input type="checkbox" data-traffic-heartbeat> 包含心跳</label>
        </div>
        <label for="iecs-message">本轮报文</label>
        <select id="iecs-message"><option value="">跟随最新</option></select>
        <p data-traffic-status>等待报文</p>
        <div data-traffic-payload hidden>
          <h3 data-request-label>请求</h3><pre data-request></pre>
          <h3 data-response-label>响应</h3><pre data-response></pre>
        </div>
      </details>
    </section>
    <section data-event-section>
      <h2>事件记录</h2><ol class="iecs-event" data-events></ol>
      <div class="iecs-toolbar">
        <button data-history="older">更早事件</button><button data-history="latest">返回最新</button>
      </div>
    </section>`;
  document.body.append(host);

  const flow = host.querySelector('#iecs-flow');
  const portOptions = host.querySelector('[data-port-options]');
  const sourceYard = host.querySelector('#iecs-source-yard');
  const targetYard = host.querySelector('#iecs-target-yard');
  const craneSelect = host.querySelector('#iecs-crane');
  const surveyCrane = host.querySelector('#iecs-survey-crane');
  const vesselSelect = host.querySelector('#iecs-vessel');
  const laneSelect = host.querySelector('#iecs-lane');
  const sizeSelect = host.querySelector('#iecs-size');
  const speed = host.querySelector('#iecs-speed');
  const externalSpeed = host.querySelector('#iecs-external-speed');
  const trafficPanel = host.querySelector('#iecs-traffic');
  const direction = host.querySelector('#iecs-message-direction');
  const heartbeat = host.querySelector('[data-traffic-heartbeat]');
  const messageSelect = host.querySelector('#iecs-message');
  const trafficStatus = host.querySelector('[data-traffic-status]');
  const trafficPayload = host.querySelector('[data-traffic-payload]');
  const feedback = host.querySelector('[data-feedback]');
  const status = host.querySelector('[data-state]');
  const pictureRate = host.querySelector('[data-picture-rate]');
  const video = document.getElementById('remote-video');
  const showAivInspector = window.mountIecsAivView?.(host.querySelector('[data-aiv-inspection]'), video, api);
  let lastPictureSample;
  let pictureCallback;
  let previousPresentation;
  let longestPresentationGap = 0;
  let presentationCount = 0;
  const checks = host.querySelector('[data-checks]');
  const orderList = host.querySelector('[data-orders]');
  const eventList = host.querySelector('[data-events]');
  const linkDetails = host.querySelector('[data-link-details]');
  const motionDevices = host.querySelector('[data-motion-devices]');
  const motionRows = motionDevices.querySelector('ul');
  const modeButtons = host.querySelectorAll('[data-mode]');
  const simulationSections = host.querySelectorAll('[data-simulation]');
  const aivSection = host.querySelector('[data-aiv]');
  const aivView = window.mountAivDispatch?.(aivSection, command);
  if (!aivView) host.querySelector('[data-mode="aiv"]').hidden = true;
  const externalSection = host.querySelector('[data-external]');
  const taskSection = host.querySelector('[data-task-section]');
  const trafficSection = host.querySelector('[data-traffic-section]');
  const eventSection = host.querySelector('[data-event-section]');
  const reviewSection = host.querySelector('[data-order-review]');
  const reviewForm = reviewSection.querySelector('form');
  const reviewRun = reviewSection.querySelector('#iecs-review-run');
  const reviewStatus = reviewSection.querySelector('[data-review-status]');
  const reviewResult = reviewSection.querySelector('[data-review-result]');
  const evidence = reviewSection.querySelector('[data-review-evidence]');
  const evidenceStatus = evidence.querySelector('[data-evidence-status]');
  const evidenceParts = evidence.querySelector('#iecs-evidence-part');
  const evidenceScrub = evidence.querySelector('[data-evidence-scrub]');
  let evidenceRequest, evidenceSelection;
  const names = Object.fromEntries(Array.from(flow.options, option => [option.value, option.textContent]));
  const statusNames = {queued:'排队中',running:'执行中',completed:'已完成',failed:'失败'};
  const surveyBatchNames = {mixed:'混合作业', port_batch:'基础联动', port_full:'外高桥联动'};
  const linkChanges = new Set(['start', 'start_edge', 'start_fleet', 'start_edge_fleet', 'start_edge_jobs', 'start_aiv_scale', 'stop']);
  const legacyBatchNames = {mixed:'混合作业（5 单并行）', port_batch:'基础联动（8 单）', port_full:'全港联动（28 单）'};
  const eventNames = {order_created:'订单提交',pause:'暂停',resume:'继续',reset:'复位',speed:'调整倍率',
    command_rejected:'指令被拒绝',order_completed:'订单完成',ship_demo_box_bound:'绑定演示船箱',gate_admitted:'外车入闸',
    session_started:'启动会话',batch_started:'启动外高桥联动',order_prepared:'确认作业箱位',target_confirmed:'确认目标箱位',order_rejected:'订单未能准备',
    wait_started:'开始等待',wait_ended:'结束等待',assigned:'分配集卡',step_completed:'完成阶段',
    transfer_started:'开始交接',transfer_completed:'交接完成',real_yard_box_bound:'绑定场箱'};
  let state = {running:false};
  let mode = aivView && new URLSearchParams(location.search).get('aiv') === '1' ? 'aiv' : null;
  let pending = false;
  let refreshInFlight = false;
  let commandGeneration = 0;
  let historyCursor = null;
  let browsingHistory = false;
  let trafficRevision = 0;
  let trafficInFlight = false;
  let trafficList = '';
  let trafficEntry = '';
  let reviewGeneration = 0;
  let selectedReview = null;
  async function api(path, payload) {
    const response = await fetch('/api/iecs/' + path, payload ? {
      method:'POST', headers:{'Content-Type':'application/json'}, body:JSON.stringify(payload)
    } : {cache:'no-store'});
    if (response.status === 401) location.replace('/login');
    const data = await response.json();
    if (!response.ok) throw Error(typeof data.detail === 'string' ? data.detail : 'IECS 请求失败');
    return data;
  }
  function setText(element, text) {
    if (element.textContent !== text) element.textContent = text;
  }
  function list(target, items, empty) {
    const lines = items.length ? items : [empty];
    // Only reuse plain rows. An order with action buttons must be removed
    // when the list returns to its single empty-state message.
    if (target.children.length === lines.length && !target.firstElementChild?.childElementCount) {
      lines.forEach((text, index) => setText(target.children[index], text));
      return;
    }
    const nodes = lines.map(text => {
      const li = document.createElement('li'); li.textContent = text; return li;
    });
    target.replaceChildren(...nodes);
  }
  function eventLine(event) {
    const details = event.payload || event;
    if (event.kind === 'iecs_message') return `${event.time.toFixed(1)} 秒 · ${details.direction} ${details.pid ?? ''} · ${details.message}`;
    if (event.kind === 'iecs_fault') return `${event.time.toFixed(1)} 秒 · 联调暂停 · ${details.error}`;
    if (event.kind === 'batch_started') return `${event.time.toFixed(1)} 秒 · 启动外高桥联动 · ${details.count} 单`;
    if (event.kind === 'wait_started' || event.kind === 'wait_ended') {
      return `${event.time.toFixed(1)} 秒 · ${eventNames[event.kind]} ${details.order} · ${details.reason}`;
    }
    const timer = event.kind === 'order_completed' && Number.isFinite(details.elapsed_s)
      ? ` · 耗时 ${details.elapsed_s.toFixed(1)} 仿真秒（等待 ${details.wait_s.toFixed(1)} 秒）` : '';
    return `${event.time.toFixed(1)} 秒 · ${eventNames[event.kind] || event.kind} ${details.order || ''}${timer}`;
  }
  function renderOrders(orders, allowFocus) {
    if (!orders.length) {
      list(orderList, [], '暂无订单');
      return;
    }
    const vehicles = new Map((state.vehicles || []).map(vehicle => [vehicle.id, vehicle]));
    const vessels = new Map((state.port_vessels || []).map(vessel => [vessel.path, vessel]));
    const endpoint = item => {
      if (item.yard) return `${item.yard} 号场 / ${item.equipment}`;
      if (!item.equipment) return '闸口';
      const ship = vessels.get(item.vessel);
      return [ship?.name, item.equipment, item.lane && `${item.lane} 号车道`].filter(Boolean).join(' / ');
    };
    const rows = new Map(Array.from(orderList.children, row => [row.dataset.order, row]));
    const hideFocus = !allowFocus;
    const protocolOrder = state.external?.mode === 'edge_protocol_fleet';
    orders.forEach((order, index) => {
      let row = rows.get(order.id);
      if (!row) {
        row = document.createElement('li');
        row.dataset.order = order.id;
        row.innerHTML = '<div class="iecs-order-row"><span></span><button type="button" data-order-review-id>复盘</button><button type="button" data-order-focus>聚焦</button></div>';
        const reviewButton = row.querySelector('[data-order-review-id]');
        reviewButton.dataset.orderReviewId = order.id;
        reviewButton.setAttribute('aria-label', `复盘订单 ${order.id}`);
        row.querySelector('[data-order-focus]').dataset.orderFocus = order.id;
      }
      const button = row.querySelector('[data-order-focus]');
      row.querySelector('[data-order-review-id]').toggleAttribute('hidden', protocolOrder);
      const focusLabel = `聚焦第 ${index + 1} 条任务 ${order.id}`;
      if (button.getAttribute('aria-label') !== focusLabel) button.setAttribute('aria-label', focusLabel);
      if (button.hidden !== hideFocus) button.hidden = hideFocus;
      if (button.disabled !== pending) button.disabled = pending;
      const vehicle = vehicles.get(order.vehicle);
      const truckLabel = vehicle?.id.startsWith('EXT-') && vehicle.number !== vehicle.id
        ? `${vehicle.id}（${vehicle.number}）` : order.vehicle || '待派车';
      let location = '';
      const route = order.port ? ` · ${endpoint(order.source)} → ${endpoint(order.target)}` :
        state.survey_batch_active ? ` · ${order.source.id} → ${order.target.id}` : '';
      if (order.flow === 'gate_out' && vehicle) {
        if (vehicle.status === 'waiting_gate') location = ' · 入口候场';
        else if (vehicle.status === 'departed') location = ' · 已出场';
        else if (order.step === 1) location = ` · 取箱位 ${order.source.block}/${String(order.source.bay).padStart(3, '0')}`;
        else if (order.step >= 3) location = ' · 出口车道';
      }
      const waitingFor = order.wait_reason?.replace('Collision wait:', '等待前方车辆');
      const summary = waitingFor || ((!state.survey_batch_active || order.status === 'completed') && Number.isFinite(order.elapsed_s)
        ? `耗时 ${order.elapsed_s.toFixed(1)} 仿真秒` : order.step_name || '');
      const orderStatus = state.survey_batch_active && order.status === 'queued' ? '待调度' : statusNames[order.status] || order.status;
      const carrier = order.vehicle || order.external_vehicle;
      const profile = state.external?.registry_devices?.[carrier];
      const prep = order.crane_prep;
      const preparingCrane = prep && (state.external?.registry_devices?.[prep.crane]?.display_name || prep.crane);
      const preparing = protocolOrder && state.external.status === 'preparing_routes' && order.status === 'queued';
      const text = protocolOrder
        ? [order.id, names[order.flow], orderStatus, order.container, order.carrier_type,
           profile?.display_name || profile?.registry_number || carrier,
           order.quay_lane && `岸桥第 ${order.quay_lane} 车道`,
           prep && `${preparingCrane} ${prep.ready ? '已对位，等待车辆停准' : '空吊具提前对位'}`,
           order.error || (preparing ? '等待本批路线校验' : order.wait_reason || order.phase || order.step_name)].filter(Boolean).join(' · ')
        : `${order.id} · ${names[order.flow]} · ${orderStatus} · ${truckLabel}${route}${location} · ${summary}${vehicle?.load ? ' · 载箱 ' + vehicle.load : ''}`;
      setText(row.querySelector('span'), text);
      if (orderList.children[index] !== row) {
        orderList.insertBefore(row, orderList.children[index] || null);
      }
      rows.delete(order.id);
    });
    for (const row of rows.values()) row.remove();
  }
  function renderReview(report) {
    const formatTime = seconds => Number.isFinite(seconds) ? `${seconds.toFixed(2)} 秒` : '';
    const status = report.status === 'rejected' ? '订单未能准备'
      : report.status === 'unrecorded' ? '无完工记录' : statusNames[report.status] || report.status;
    const entries = [
      ['订单', `${report.order_id} · ${report.flow || '未知流程'} · ${status}`],
      ['箱号 / 集卡', [report.container, report.vehicle].filter(Boolean).join(' / ')],
      ['起点 → 目标', report.from || report.to ? `${report.from || '未记录'} → ${report.to || '未记录'}` : ''],
      ['阶段 / 箱子位置', [report.phase, report.location].filter(Boolean).join(' / ')],
      ['派车前排队', formatTime(report.queued_s)],
      ['派车后总耗时', formatTime(report.elapsed_s)],
      ['派车后累计等待', formatTime(report.wait_s)],
      ['当前等待', [report.wait_reason, formatTime(report.current_wait_s)].filter(Boolean).join(' · ')],
      ['最长已记录等待', report.longest_recorded_wait
        ? [report.longest_recorded_wait.reason, formatTime(report.longest_recorded_wait.duration_s)].join(' · ') : ''],
    ];
    descriptionList(reviewSection.querySelector('[data-review-summary]'), entries);
    const timeLabel = new Intl.DateTimeFormat('zh-CN', {timeZone:'Asia/Shanghai', dateStyle:'short', timeStyle:'medium'});
    const batches = report.runs.map(run => new Option(
      `#${run.id}${run.recorded_at ? ' · ' + timeLabel.format(new Date(run.recorded_at * 1000)) : ''}${run.container ? ' · ' + run.container : ''}`,
      run.id));
    if (!report.runs.some(run => run.id === report.run_id)) batches.push(new Option(`#${report.run_id}`, report.run_id));
    reviewRun.replaceChildren(...batches);
    reviewRun.value = String(report.run_id);
    const notes = ['时间以订单建立为零点，耗时使用仿真时钟。'];
    if (report.paused) notes.push('本轮已暂停。');
    if (!report.wait_details_recorded && report.wait_s > 0) notes.push('此记录缺少分段等待原因。');
    if (!report.evidence_recordable) notes.push('此记录生成时尚未采集遥测。');
    else if (!report.events.some(item => item.has_telemetry)) notes.push('本批次暂无可查看的遥测。');
    if (report.truncated) notes.push('显示最近 240 条事件。');
    reviewSection.querySelector('[data-review-note]').textContent = notes.join('');
    reviewSection.querySelector('[data-review-events]').replaceChildren(...report.events.map(item => {
      const row = document.createElement('li');
      const time = document.createElement('span');
      time.className = 'iecs-event';
      time.textContent = `+${formatTime(item.offset_s)}`;
      const detail = document.createElement('div');
      const name = document.createElement('strong');
      name.textContent = item.label;
      const description = document.createElement('span');
      description.textContent = [item.detail, formatTime(item.duration_s)].filter(Boolean).join(' · ');
      detail.append(name, description);
      if (item.has_telemetry) {
        const button = document.createElement('button');
        button.type = 'button';
        button.textContent = '设备遥测';
        button.setAttribute('aria-label', `查看 +${formatTime(item.offset_s)} ${item.label}的设备遥测`);
        button.setAttribute('aria-controls', evidence.id);
        button.setAttribute('aria-expanded', 'false');
        button.onclick = () => {
          if (evidenceSelection?.button === button) {
            closeEvidence();
            return;
          }
          closeEvidence();
          evidenceSelection = {report, item, button};
          button.setAttribute('aria-expanded', 'true');
          row.append(evidence);
          openEvidence(1);
          evidence.scrollIntoView({block:'nearest'});
        };
        detail.append(button);
      }
      row.append(time, detail);
      return row;
    }));
    reviewResult.hidden = false;
  }
  function descriptionList(list, entries) {
    const details = entries.filter(([,value]) => value);
    if (list.children.length !== details.length * 2) {
      list.replaceChildren(...details.flatMap(() => [document.createElement('dt'), document.createElement('dd')]));
    }
    details.forEach(([label,value], index) => {
      setText(list.children[2 * index], label);
      setText(list.children[2 * index + 1], value);
    });
  }
  function resetEvidence() {
    evidenceRequest?.abort();
    evidence.querySelector('[data-evidence-parts]').hidden = true;
    evidenceScrub.hidden = true;
    evidenceScrub.oninput = null;
    renderTelemetry(null);
  }
  function closeEvidence() {
    resetEvidence();
    evidence.hidden = true;
    evidenceSelection?.button.setAttribute('aria-expanded', 'false');
    evidenceSelection = null;
  }
  function renderTelemetry(sample) {
    const time = evidence.querySelector('[data-evidence-time]');
    time.textContent = sample ? `数字场景遥测 · 场景时钟 ${sample.sim_s.toFixed(2)} 秒` : '这个时段没有可显示的遥测';
    const axes = values => values ? [values.gantry, values.trolley, values.hoist].map(value => value.toFixed(2)).join(' / ') + ' m' : '';
    const vehicle = sample?.vehicle;
    descriptionList(evidence.querySelector('[data-evidence-telemetry]'), [
      ['作业阶段', sample?.phase],
      ['等待原因', sample?.wait_reason?.replace('Collision wait:', '等待前方车辆')],
      ['箱子位置 / 归属', [sample?.cargo_location, sample?.cargo_owner].filter(Boolean).join(' / ')],
      ['集卡', [vehicle?.id, vehicle?.load ? '载箱 ' + vehicle.load : ''].filter(Boolean).join(' · ')],
      ['集卡 XYZ', vehicle ? vehicle.xyz_m.map(value => value.toFixed(2)).join(' / ') + ' m' : ''],
      ['车速（采样估算）', Number.isFinite(vehicle?.speed_m_s) ? vehicle.speed_m_s.toFixed(2) + ' m/s' : ''],
      ['岸桥 大车/小车/起升', axes(sample?.sts_axes)],
      ['RTG 三轴相对位移', axes(sample?.rtg_offsets)],
    ]);
  }
  async function openEvidence(part) {
    const {report, item} = evidenceSelection;
    resetEvidence();
    evidence.hidden = false;
    evidence.querySelector('h3').textContent = `${item.label} · +${item.offset_s.toFixed(2)} 秒`;
    evidenceStatus.textContent = '正在读取遥测…';
    const request = evidenceRequest = new AbortController();
    const query = new URLSearchParams({order_id:report.order_id, source:report.source,
      run_id:report.run_id, event_id:item.id, part});
    const url = '/api/iecs/order-evidence?' + query;
    try {
      const response = await fetch(url, {cache:'no-store', signal:request.signal});
      if (response.status === 401) location.replace('/login');
      const record = await response.json();
      if (!response.ok) {
        throw Error(typeof record.detail === 'string' ? record.detail : '无法读取遥测');
      }
      if (request.signal.aborted) return;
      const {samples} = record;
      renderTelemetry(samples[0]);
      evidenceStatus.textContent = record.truncated ? '本段显示前 300 个采样点。' : '';
      if (samples.length > 1) {
        evidenceScrub.max = samples.length - 1;
        evidenceScrub.value = 0;
        evidenceScrub.hidden = false;
        evidenceScrub.oninput = () => renderTelemetry(samples[Number(evidenceScrub.value)]);
      }
      if (record.parts > 1) {
        evidenceParts.replaceChildren(...Array.from({length:record.parts}, (_,i) => new Option(`第 ${i + 1} 段`, i + 1)));
        evidenceParts.value = String(part);
        evidence.querySelector('[data-evidence-parts]').hidden = false;
      }
    } catch (error) {
      if (!request.signal.aborted) evidenceStatus.textContent = error.message;
    }
  }
  evidenceParts.addEventListener('change', () => openEvidence(Number(evidenceParts.value)));
  async function openReview(orderId, source, runId = null, scroll = false) {
    const generation = ++reviewGeneration;
    closeEvidence();
    reviewForm.elements.order_id.value = orderId;
    reviewForm.elements.source.value = source;
    reviewResult.hidden = true;
    reviewStatus.textContent = '正在读取订单复盘…';
    if (scroll) reviewSection.scrollIntoView({block:'nearest'});
    const params = new URLSearchParams({order_id: orderId, source});
    if (runId !== null) params.set('run_id', runId);
    try {
      const report = await api('order-review?' + params);
      if (generation !== reviewGeneration) return;
      selectedReview = report;
      reviewForm.elements.order_id.value = report.order_id;
      reviewStatus.textContent = '';
      renderReview(report);
    } catch (error) {
      if (generation === reviewGeneration) reviewStatus.textContent = error.message;
    }
  }
  reviewForm.addEventListener('submit', event => {
    event.preventDefault();
    const orderId = reviewForm.elements.order_id.value.trim().toUpperCase();
    const source = reviewForm.elements.source.value;
    openReview(orderId, source);
  });
  reviewRun.addEventListener('change', () => openReview(selectedReview.order_id, selectedReview.source, reviewRun.value));
  window.addEventListener('smartport-iecs-order-review', event => {
    const {order_id, source, run_id} = event.detail;
    openReview(order_id, source, run_id, true);
  });
  function syncOptions(select, items) {
    const key = JSON.stringify(items);
    if (select.dataset.options === key) return;
    const selected = select.value;
    select.replaceChildren(new Option('自动分配', ''), ...items.map(([value, label]) => new Option(label, value)));
    select.value = items.some(([value]) => value === selected) ? selected : '';
    select.dataset.options = key;
  }

  function render() {
    const externalTab = mode === 'external';
    const aivTab = mode === 'aiv';
    const external = state.external;
    const survey = state.mode === 'survey_handoff';
    const jobTest = external?.mode === 'edge_protocol_fleet';
    showAivInspector?.(externalTab && jobTest ? external : null);
    const edge = external?.role === 'iecs' && !jobTest;
    const fleet = external?.fleet;
    const motionTest = external?.mode === 'edge_motion_fleet';
    const matchesMode = !aivTab && externalTab === Boolean(external);
    const activeOrders = jobTest ? (external.job_batch?.orders || []) : (state.orders || []);
    const orders = matchesMode ? activeOrders : [];
    const working = orders.some(order => order.status !== 'completed') || external?.status === 'finalizing';
    const completed = orders.filter(order => order.status === 'completed').length;
    const active = orders.filter(order => order.status === 'running').length;
    const waiting = orders.filter(order => order.status !== 'completed' && order.wait_reason).length;
    const dispatch = state.survey_batch_active && state.dispatch;
    const progress = dispatch
      ? `执行 ${active}/${state.max_active_trucks} 单 · 行驶 ${dispatch.transport} 台 · 交接 ${dispatch.handling} 单 · 待派车 ${dispatch.ready} 单 · 前序未完 ${dispatch.dependent} 单${waiting ? ` · 交通等待 ${waiting} 台` : ''}`
      : `${survey ? '1C46 ↔ 01号集卡' : `车辆 ${active}/${state.max_active_trucks || 5}`} · 等待 ${waiting} 单`;
    for (const button of modeButtons) {
      const pressed = String(button.dataset.mode === (mode || 'simulation'));
      if (button.getAttribute('aria-pressed') !== pressed) button.setAttribute('aria-pressed', pressed);
    }
    for (const section of simulationSections) section.toggleAttribute('hidden', externalTab || aivTab);
    aivSection.hidden = !aivTab;
    reviewSection.hidden = aivTab;
    externalSection.toggleAttribute('hidden', !externalTab);
    taskSection.toggleAttribute('hidden', !matchesMode || motionTest);
    trafficSection.toggleAttribute('hidden', !externalTab || !external || motionTest || jobTest);
    eventSection.toggleAttribute('hidden', !matchesMode || motionTest || jobTest);
    if (aivTab) {
      setText(status, aivView(state, pending));
      return;
    }
    setText(status, state.aiv ? 'AIV 调度正在占用场景，请先在 AIV 调度中结束本轮。' : externalTab
      ? (external ? `${external.fault || external.phase} · ${state.speed}×` : '真实 IECS 接入尚未开启')
      : external ? '真实 IECS 正在接入，请在其页面关闭接入后启动模拟。'
      : state.running
      ? `${state.paused ? '已暂停' : '运行中'} · ${state.speed}× · ${Math.floor(state.simulation_time)} 秒 · ${progress} · 完成 ${completed}/${orders.length} 单`
      : '仿真尚未启动');
    const scale = external?.aiv_scale;
    setText(host.querySelector('[data-link-description]'), scale
      ? '96 台边缘设备 · 50 辆 AIV · 16 台岸桥 · 30 台场桥' : jobTest
      ? '76 台设备按 IECS 协议接单、执行并回报' : motionTest
      ? '76 台边缘设备同步运动' : fleet
      ? '五组在场设备 · 40 尺卸船入堆' : '一车一箱卸船入场 · 数字桥吊与 RTG');
    const details = !externalTab || !external ? [] : jobTest ? jobDeviceCounts(external) : motionTest ? motionDeviceCounts(external.fleet_76) : fleet ? [
      ['五单进度', `已完成 ${completed}/${fleet.length} 单，执行中 ${active} 单`],
      ...fleet.map(group => [
        `${group.scene_qc} → ${group.scene_vehicle} → ${group.scene_rtg}`,
        [group.fault || group.phase, group.listen && `${group.listen}/process`,
          group.sample?.ship_slot && `${group.sample.ship_slot} → ${group.sample.yard_slot || '暂无空位'}`,
          group.box && `${group.box} · ${group.location}`].filter(Boolean).join(' · '),
      ]),
    ] : [
      [edge ? 'IECS 回执入口' : '设备入口', external.listen + '/process'],
      edge ? ['边缘服务', (external.edge_devices || []).map(device =>
        `${device.name}:${device.port} ${device.online ? '在线' : '待连接'}`).join(' / ')] : ['IECS 回调', external.peer],
      ['设备', `${external.scene_qc || external.qc} / ${external.scene_rtg || external.rtg}`],
      [external.vehicle_type === 'AIV' ? 'AIV' : '集卡', external.scene_vehicle || `${external.vehicle} · 场景 ${external.truck_number} 号`],
      [edge ? '设备响应' : '回调状态', external.callback_error ? '暂未连通 · ' + external.callback_error :
        edge ? (external.last_callback ? '已收到设备响应' : '等待设备响应') :
        external.last_callback ? '已收到 IECS 响应' : '正在等待 IECS 响应'],
      ['最近来报', external.last_seen ? new Date(external.last_seen * 1000).toLocaleTimeString() :
        edge ? '等待设备消息' : '等待 IECS 消息'],
      ['设备任务', [external.qc_task, external.rtg_task, external.aiv_task].filter(Boolean).join(' / ')],
      ['箱号及归属', external.box ? `${external.box} · ${external.location}` : ''],
      ['源位 → 目标位', external.ship_slot ? `${external.ship_slot} → ${external.yard_slot || '待 IECS 指定'}` : ''],
      ['可用联调示例', external.sample.ship_slot + ' → ' + (external.sample.yard_slot || '暂无空位')],
    ];
    descriptionList(linkDetails, details);
    motionDevices.toggleAttribute('hidden', !motionTest && !jobTest);
    if (motionTest || jobTest) renderMotionDevices();
    else motionDevices.open = false;
    const startDisabled = pending || !!external || !!state.aiv || activeOrders.some(order => order.status !== 'completed');
    host.querySelector('[data-link="start"]').toggleAttribute('disabled', startDisabled);
    host.querySelector('[data-link="start_edge"]').toggleAttribute('disabled', survey || startDisabled);
    const startFleet = host.querySelector('[data-link="start_fleet"]');
    startFleet.toggleAttribute('hidden', !state.survey_fleet_available && !fleet);
    startFleet.toggleAttribute('disabled', startDisabled);
    const startMotion = host.querySelector('[data-link="start_edge_fleet"]');
    startMotion.toggleAttribute('hidden', !state.survey_fleet_available && !motionTest);
    startMotion.toggleAttribute('disabled', startDisabled);
    const startJobs = host.querySelector('[data-link="start_edge_jobs"]');
    startJobs.toggleAttribute('hidden', !state.survey_fleet_available && !jobTest);
    startJobs.toggleAttribute('disabled', startDisabled);
    const startScale = host.querySelector('[data-link="start_aiv_scale"]');
    startScale.toggleAttribute('hidden', !state.survey_fleet_available || !!scale);
    startScale.toggleAttribute('disabled', startDisabled);
    for (const key of ['start','start_fleet','start_edge','start_edge_fleet','start_edge_jobs']) {
      host.querySelector(`[data-link="${key}"]`).classList.toggle('iecs-scale-inactive', !!scale);
    }
    renderScale(external, scale);
    const edgeDispatch = host.querySelector('[data-link="dispatch_edge"]');
    edgeDispatch.toggleAttribute('hidden', !edge);
    edgeDispatch.toggleAttribute('disabled', pending || !edge || Boolean(external?.fault) || activeOrders.length > 0);
    const focusLink = host.querySelector('[data-link="focus"]');
    focusLink.toggleAttribute('disabled', pending || !external ||
      (!motionTest && !jobTest && !orders.some(order => order.vehicle && order.status === 'running')));
    setText(focusLink, motionTest || jobTest ? '查看全港' : '聚焦作业');
    const stopLink = host.querySelector('[data-link="stop"]');
    const jobRunning = ['starting','running'].includes(external?.job_batch?.status) || scale?.status === 'running';
    const dispatchJobs = host.querySelector('[data-link="dispatch_edge_jobs"]');
    dispatchJobs.toggleAttribute('hidden', !jobTest || !!scale);
    dispatchJobs.toggleAttribute('disabled', pending || !jobTest || jobRunning ||
      !['waiting','completed','failed','cancelled'].includes(external?.status) ||
      !external?.fleet_76?.ready || external.fleet_76.online !== external.fleet_76.total || !!external?.fault);
    stopLink.toggleAttribute('disabled', pending || !external || (jobTest ? jobRunning : !motionTest && working && !external.fault));
    setText(stopLink, motionTest ? '结束边缘联测' : external?.fault && working ? '结束本轮并恢复场景' : '关闭接入');
    setText(checks, state.scene_checks
      ? (state.scene_checks.ok ? (state.scene_checks.scenario || '场景检查通过') : state.scene_checks.errors.join(' / ')) : '');
    renderOrders(orders, !externalTab || Boolean(fleet) || jobTest);
    externalSpeed.toggleAttribute('disabled', pending || !external);
    if (external && externalSpeed.value !== String(state.speed)) externalSpeed.value = String(state.speed);
    // Both 76-device modes hide simulation controls and the event history.
    // Switching tabs calls render() again with the latest snapshot.
    if (externalTab && (motionTest || jobTest)) return;
    const batchScenario = host.querySelector('[data-survey-batch-scenario]');
    batchScenario.hidden = !survey || state.survey_batch_active || !state.survey_batch_scenario;
    const surveyCranes = state.survey_batch_cranes ?? [];
    const surveyCraneKey = surveyCranes.join(',');
    if (surveyCrane.dataset.options !== surveyCraneKey) {
      const old = surveyCrane.value;
      surveyCrane.replaceChildren(...surveyCranes.map(crane => new Option(crane, crane)));
      if (surveyCranes.includes(old)) surveyCrane.value = old;
      surveyCrane.dataset.options = surveyCraneKey;
    }
    surveyCrane.parentElement.hidden = !survey || surveyCranes.length < 2 || state.survey_batch_active;
    surveyCrane.disabled = pending || Boolean(orders.length);
    setText(batchScenario, (state.survey_batch_scenario || '').replace('STS01', surveyCrane.value.replace('_', '') || 'STS01'));
    if (!browsingHistory) {
      const events = (state.events || []).slice(-8).reverse();
      list(eventList, events.map(eventLine), '暂无事件');
    }
    for (const button of host.querySelectorAll('button[data-action]')) {
      const action = button.dataset.action;
      const batch = Object.hasOwn(surveyBatchNames, action);
      if (batch) {
        const count = state.survey_batches?.[action];
        const available = {mixed:!state.port_available, port_batch:state.port_available, port_full:state.full_port_available};
        button.hidden = survey ? !count : !available[action];
        setText(button, survey && count ? `验证 ${count} 单（${surveyBatchNames[action]}）` : legacyBatchNames[action]);
      }
      button.disabled = pending || !!external || !!state.aiv || (action === 'start' ? state.running :
        !state.running ||
        (batch && orders.length > 0) || (action === 'submit' && (state.survey_batch_active ||
          (survey && state.supported_flows?.length === 0))) || (action === 'focus' && !working) ||
        (action === 'pause' && state.paused) || (action === 'resume' && !state.paused));
    }
    for (const option of flow.options) {
      option.hidden = option.disabled = survey && option.value !== 'transfer';
    }
    if (survey) flow.value = 'transfer';
    portOptions.hidden = survey || !state.port_available;
    for (const select of [sourceYard, targetYard]) {
      const count = state.full_port_available ? 24 : 8;
      if (select.options.length !== count + 1) {
        const selected = select.value;
        select.innerHTML = '<option value="">自动分配</option>' + choices(count, number => `${number} 号场`);
        if (Number(selected) <= count) select.value = selected;
      }
    }
    portOptions.querySelector('[data-source-yard]').hidden = !['load','gate_out','transfer'].includes(flow.value);
    portOptions.querySelector('[data-target-yard]').hidden = !['unload','gate_in','transfer'].includes(flow.value);
    const quay = ['unload','load'].includes(flow.value);
    for (const control of portOptions.querySelectorAll('[data-quay-control]')) control.hidden = !quay;
    const vessels = state.port_vessels || [];
    syncOptions(vesselSelect, vessels.map(vessel => [vessel.id, vessel.name]));
    const berth = vessels.find(vessel => vessel.id === vesselSelect.value);
    const cranes = berth?.cranes ?? [...new Set(vessels.flatMap(vessel => vessel.cranes))];
    syncOptions(craneSelect, cranes.map(crane => [crane, crane]));
    const compactBerth = vessels.find(vessel => vessel.id === 'berth_03');
    const compactCargo = quay && (berth?.id === 'berth_03' ||
      !!compactBerth?.cranes.includes(craneSelect.value));
    sizeSelect.querySelector('option[value="40"]').disabled = compactCargo;
    if (compactCargo && sizeSelect.value === '40') sizeSelect.value = '20';
    flow.disabled = pending;
    speed.disabled = pending || !!external || !!state.aiv || !state.running;
    if (state.running && [...speed.options].some(option => +option.value === state.speed)) speed.value = String(state.speed);
    host.querySelector('[data-history="older"]').disabled = pending || !state.running || !matchesMode;
  }
  function renderScale(external, scale) {
    const panel = host.querySelector('[data-scale-panel]');
    panel.toggleAttribute('hidden', !scale);
    const parking = host.querySelector('[data-link="aiv_parking"]');
    parking.toggleAttribute('hidden', !scale);
    if (!scale) return;
    const fleet = external.fleet_76;
    const running = scale.status === 'running';
    const paused = external.status === 'paused';
    const ready = fleet?.ready && fleet.online === 96 && external.status !== 'starting';
    parking.toggleAttribute('disabled', pending || !ready);
    const labels = {waiting:'待派单', running:'调度中', completed:'已完成', stopped:'已停止', failed:'测试中断'};
    setText(panel.querySelector('[data-scale-status]'), paused ? '已暂停' : !ready ? '等待设备上线' :
      scale.stop_requested && running ? '完成本轮后停止' : labels[scale.status]);
    setText(panel.querySelector('[data-scale-wave]'), `第 ${scale.wave || 1} / ${scale.waves} 轮`);
    setText(panel.querySelector('[data-scale-count]'), `累计完成 ${scale.completed} / ${scale.total.toLocaleString('en-US')} 单`);
    setText(panel.querySelector('[data-scale-percent]'), (scale.completed * 100 / scale.total).toFixed(1) + '%');
    setText(panel.querySelector('[data-scale-plan]'),
      `每轮 ${scale.wave_size} 单，最多 ${scale.concurrent_limit} 单并发。仅卸船、装船和场内转栈，全部返场后恢复测试库存。`);
    const bar = panel.querySelector('progress');
    if (bar.max !== scale.total) bar.max = scale.total;
    if (bar.value !== scale.completed) bar.value = scale.completed;
    setText(panel.querySelector('[data-scale-warning]'), scale.error || external.fault || '');
    const start = panel.querySelector('[data-link="dispatch_aiv_scale"]');
    start.toggleAttribute('hidden', running);
    start.toggleAttribute('disabled', pending || !ready || paused || !!external.fault ||
      !['waiting','completed','stopped'].includes(scale.status) ||
      ['starting','running','ready'].includes(external.job_batch?.status));
    for (const [name, enabled] of [['aiv_pause', !paused], ['aiv_resume', paused], ['aiv_finish_wave', !scale.stop_requested]]) {
      const button = panel.querySelector(`[data-link="${name}"]`);
      button.toggleAttribute('hidden', !running || !enabled);
      button.toggleAttribute('disabled', pending);
    }
  }
  function motionDeviceCounts(fleet) {
    const groups = [['STS', '桥吊'], ['RTG', 'RTG'], ['AIV', fleet?.aiv_only ? 'AIV' : '集卡/AIV']].map(([kind, label]) => {
      const group = fleet?.by_kind?.[kind];
      if (!group) return [label, '等候设备状态'];
      const {total, online, moving} = group;
      return [label, `在线 ${online}/${total} 台 · 运行 ${moving} 台 · 在线待运行 ${online - moving} 台 · 待连接 ${total - online} 台`];
    });
    const sample = fleet?.sampling;
    let result = '等待首轮回读';
    if (sample?.rounds) {
      result = `第 ${sample.rounds} 轮成功 ${sample.last_round_successes}/${fleet.total} 台 · 耗时 ${sample.last_duration_ms.toFixed(1)} ms`;
      if (Number.isFinite(sample.p95_latency_ms)) result += ` · P95 响应 ${sample.p95_latency_ms.toFixed(1)} ms`;
    }
    const details = [...groups, ['HTTP 并发回读', result]];
    const timing = fleet?.scene_timing;
    if (timing?.window_s > 0 && Number.isFinite(timing.updated_fps)) {
      const fps = timing.updated_fps > 0 && timing.updated_fps < 10 ? timing.updated_fps.toFixed(1) : Math.round(timing.updated_fps);
      let text = `${fps} FPS`;
      if (Number.isFinite(timing.p95_frame_ms)) text += ` · 帧间隔 P95 ${timing.p95_frame_ms.toFixed(1)} ms`;
      details.push(['三维动作更新', text]);
    }
    return details;
  }
  function jobDeviceCounts(external) {
    const batch = external.job_batch || {};
    const summary = batch.total ? `已完成 ${batch.completed}/${batch.total} 单 · 执行中 ${batch.running} 单 · 排队 ${batch.queued} 单 · 失败 ${batch.failed} 单`
      : batch.status === 'starting' ? '已连接 IECS，正在登记工单' : '设备就绪后可点击混编调度，或使用外部 IECS 脚本派单';
    const scale = external.aiv_scale;
    const details = [[scale ? '本轮进度' : '作业进度',
      scale && !batch.total ? '等待派单 · 不含外集卡' : summary], ...motionDeviceCounts(external.fleet_76)];
    const fleet = external.fleet_76;
    if (fleet?.devices) {
      const assigned = new Set((batch.orders || []).filter(o => o.status === 'running').map(o => o.vehicle));
      const groups = [['aiv', 'AIV'], ['internal_truck', '内集卡']].map(([kind, label]) => {
        const vehicles = fleet.devices.filter(row => row.vehicle_type === kind);
        return vehicles.length ? `${label} ${vehicles.filter(row => assigned.has(row.id)).length}/${vehicles.length} 辆执行中` : '';
      }).filter(Boolean);
      if (groups.length) details.splice(1, 0, [scale ? '场内车队' : '混编车队', groups.join(' · ')]);
    }
    if (batch.coordinated && Number.isFinite(batch.prepositioned_s)) {
      const now = batch.orders.filter(order => order.crane_prep).length;
      details.splice(2, 0, ['车机协同', `当前 ${now} 台提前对位 · 累计 ${batch.prepositioned_count} 次 · 与行车重叠 ${batch.prepositioned_s.toFixed(1)} 仿真秒`]);
    }
    if (batch.total && Number.isFinite(fleet?.traffic_moving)) {
      details.splice(1, 0, ['实际行驶', `当前 ${fleet.traffic_moving} 辆 · 本轮峰值 ${fleet.peak_traffic_moving} 辆`]);
    }
    if (external.status === 'preparing_routes') {
      details.splice(1, 0, ['出车准备', external.phase || '正在校验出口、行车路线和吊装位']);
    } else if (batch.running && fleet?.devices) {
      const waiting = fleet.devices.filter(row => row.role === 'AIV' && row.status === 'running' &&
        row.source === 'PARK-' + row.id && row.progress === 0 && row.traffic_wait);
      if (waiting.length) {
        const sample = waiting.slice(0, 2).map(row => `${row.display_name || row.registry_number || row.id}：${row.traffic_wait}`);
        details.splice(1, 0, ['已接单待出车', `${waiting.length} 辆 · ${sample.join(' / ')}`]);
      }
    }
    if (batch.error) details.push(['调度异常', batch.error]);
    if (batch.report_error) details.push(['作业报告', batch.report_error]);
    for (const [id, message] of Object.entries(external.fleet_76?.visual_issues || {})) {
      details.push([id + ' 三维显示', message]);
    }
    return details;
  }
  function renderMotionDevices() {
    if (!motionDevices.open || motionDevices.hidden || externalSection.hidden) return;
    const devices = state.external?.fleet_76?.devices || [];
    const labels = {running:'运行中', paused:'已暂停', stopped:'已停止', fault:'故障', idle:'空闲', done:'已完工', completed:'已完工'};
    list(motionRows, devices.map(row => {
      const phase = row.online ? (labels[row.status] || '在线待运行') : '待连接';
      const number = row.display_name || row.registry_number || row.id;
      return [number, number !== row.id && '接入编号 ' + row.id,
        row.port ? '端口 ' + row.port : '等待端口', phase, row.orderId || row.taskId,
        row.container_on_vehicle && '载箱 ' + row.container_on_vehicle, row.traffic_wait].filter(Boolean).join(' · ');
    }), '等候设备接入');
  }
  function samplePictureRate() {
    if (document.hidden || !video?.videoWidth || !video.srcObject) {
      if (pictureCallback != null) video?.cancelVideoFrameCallback(pictureCallback);
      pictureCallback = undefined;
      previousPresentation = undefined;
      lastPictureSample = null;
      setText(pictureRate, '');
      return;
    }
    const now = performance.now();
    const composited = typeof video.requestVideoFrameCallback === 'function';
    if (lastPictureSample?.stream !== video.srcObject) {
      previousPresentation = now;
      longestPresentationGap = 0;
      presentationCount = 0;
    }
    if (composited && pictureCallback == null) {
      const presented = time => {
        if (previousPresentation !== undefined) {
          longestPresentationGap = Math.max(longestPresentationGap, time - previousPresentation);
        }
        previousPresentation = time;
        presentationCount++;
        pictureCallback = video.requestVideoFrameCallback(presented);
      };
      pictureCallback = video.requestVideoFrameCallback(presented);
    }
    if (!composited && !video.getVideoPlaybackQuality) return;
    const quality = composited ? null : video.getVideoPlaybackQuality();
    const frames = composited ? presentationCount : quality.totalVideoFrames - quality.droppedVideoFrames;
    if (lastPictureSample && lastPictureSample.stream === video.srcObject && frames >= lastPictureSample.frames) {
      const elapsed = now - lastPictureSample.time;
      if (elapsed < 500) return;
      const fps = Math.round(1000 * (frames - lastPictureSample.frames) / elapsed);
      const longest = Math.max(longestPresentationGap, now - (previousPresentation ?? lastPictureSample.time));
      const resolution = video.videoHeight ? ` · ${video.videoWidth}×${video.videoHeight}` : '';
      const rate = composited ? `视频呈现 ${fps} FPS · 最长间隔 ${Math.round(longest)} ms` : `视频帧 ${fps} FPS`;
      setText(pictureRate, ` · ${rate}${resolution}`);
      longestPresentationGap = 0;
    } else {
      setText(pictureRate, '');
    }
    lastPictureSample = {stream:video.srcObject, frames, time:now};
  }
  async function refresh() {
    if (document.hidden || pending || refreshInFlight) return;
    refreshInFlight = true;
    const generation = commandGeneration;
    try {
      const next = await api('state');
      if (!pending && generation === commandGeneration) {
        if (next.error && next.error !== state.error) setText(feedback, next.error);
        if (Boolean(state.external) !== Boolean(next.external)) {
          browsingHistory = false; historyCursor = null; resetTraffic();
        }
        state = next;
        if (mode === null) {
          mode = next.external ? 'external' : next.aiv && aivView ? 'aiv' : 'simulation';
          if (!selectedReview && mode !== 'aiv') reviewForm.elements.source.value = mode;
        }
        render();
      }
    } catch (error) { feedback.textContent = error.message; }
    finally { refreshInFlight = false; }
  }
  function resetTraffic() {
    trafficRevision++;
    trafficList = '';
    trafficEntry = '';
    messageSelect.replaceChildren(new Option('跟随最新',''));
    trafficPayload.hidden = true;
    trafficStatus.textContent = '等待报文';
  }
  function messageLine(message) {
    const timestamp = new Date(message.time * 1000).toLocaleTimeString('zh-CN',{hour12:false});
    const side = message.direction === 'received' ? '收到' : '发出';
    const status = message.pending ? '处理中' : message.error ? '失败' : `HTTP ${message.status}`;
    return [timestamp,side,message.pid == null ? message.path : `PID ${message.pid}`,status].join(' · ');
  }
  async function refreshTraffic() {
    if (document.hidden || trafficInFlight || !trafficPanel.open || trafficSection.hidden || mode !== 'external' || !state.external) return;
    trafficInFlight = true;
    const revision = trafficRevision;
    try {
      const query = new URLSearchParams({direction:direction.value,heartbeat:String(heartbeat.checked)});
      const {messages} = await api('external/messages?' + query);
      if (revision !== trafficRevision) return;
      const listKey = JSON.stringify(messages);
      if (listKey !== trafficList) {
        const selected = messageSelect.value;
        messageSelect.replaceChildren(new Option('跟随最新',''), ...messages.map(msg => new Option(messageLine(msg),msg.id)));
        messageSelect.value = messages.some(msg => msg.id === selected) ? selected : '';
        trafficList = listKey;
      }
      const next = messages.find(msg => msg.id === messageSelect.value) || messages[0];
      if (!next) {
        trafficEntry = ''; trafficStatus.textContent = '暂无符合条件的报文'; trafficPayload.hidden = true;
        return;
      }
      const entryKey = JSON.stringify(next);
      if (entryKey === trafficEntry) return;
      const {message} = await api('external/messages?message_id=' + next.id);
      if (revision !== trafficRevision || !message) return;
      trafficEntry = entryKey;
      trafficStatus.textContent = [messageLine(message),message.path,message.machine,
        message.attempts > 1 ? `尝试 ${message.attempts} 次` : '',message.error].filter(Boolean).join(' · ');
      const received = message.direction === 'received';
      const edge = state.external?.role === 'iecs';
      host.querySelector('[data-request-label]').textContent = edge
        ? (received ? '设备发来的请求' : 'IECS 发出的请求')
        : (received ? 'IECS 发来的请求' : 'Twin 发出的请求');
      host.querySelector('[data-response-label]').textContent = edge
        ? (received ? 'IECS 返回的响应' : '设备返回的响应')
        : (received ? 'Twin 返回的响应' : 'IECS 返回的响应');
      host.querySelector('[data-request]').textContent = message.request || '无报文正文';
      host.querySelector('[data-response]').textContent = message.pending ? '等待响应' : message.response || '无报文正文';
      trafficPayload.hidden = false;
    } catch (error) {
      if (revision === trafficRevision) trafficStatus.textContent = error.message;
    } finally {
      trafficInFlight = false;
      if (revision !== trafficRevision) refreshTraffic();
    }
  }
  async function command(action, extra = {}) {
    if (pending) return;
    if (action === 'reset' && !window.confirm('复位将清空本轮订单并恢复场景，继续吗？')) return;
    commandGeneration++; pending = true; feedback.textContent = ''; render();
    try {
      state = await api('command', {action, ...extra});
      feedback.textContent = state.focus
        ? `已聚焦 ${state.focus.order_id} · ${state.focus.focus_label}` : state.error || '';
      if (action === 'reset') { browsingHistory = false; historyCursor = null; }
    } catch (error) { feedback.textContent = error.message; }
    finally { pending = false; render(); }
  }
  async function externalCommand(action, extra = {}) {
    if (pending) return;
    commandGeneration++; pending = true;
    feedback.textContent = action === 'start_edge_jobs' ? '正在打开 76 台设备的作业协议端口…'
      : action === 'start_aiv_scale' ? '正在接入 96 台设备并布置双侧 AIV 车位…'
      : action === 'dispatch_aiv_scale' ? '正在校验首轮 50 单的路线和交接点…'
      : action === 'dispatch_edge_jobs' ? '正在登记混编车队与五类作业…'
      : action === 'start_edge_fleet' ? '正在连接 76 台边缘设备…'
      : action === 'start_fleet' ? '正在校验五组设备、路网和箱位…' : '';
    render();
    try {
      state = await api('external/command', {action, ...extra});
      feedback.textContent = '';
      if (linkChanges.has(action)) { browsingHistory = false; historyCursor = null; resetTraffic(); }
    } catch (error) { feedback.textContent = error.message; }
    finally { pending = false; render(); }
  }
  host.addEventListener('click', async event => {
    const button = event.target.closest('button');
    if (!button || pending) return;
    if (button.dataset.mode) {
      mode = button.dataset.mode; browsingHistory = false; historyCursor = null;
      if (!selectedReview && mode !== 'aiv') reviewForm.elements.source.value = mode;
      feedback.textContent = ''; render();
      refreshTraffic();
    } else if (button.dataset.link) {
      const action = button.dataset.link;
      const abort = action === 'stop' && Boolean(state.external?.fault &&
        (state.external.status === 'finalizing' || state.orders?.some(order => order.status !== 'completed')));
      if (abort && !window.confirm('结束本轮联调会恢复数字场景，IECS 上游任务需由调度员核对。继续吗？')) return;
      if (linkChanges.has(action) && !abort && state.orders?.length &&
          !window.confirm('此操作会恢复本轮数字场景，继续吗？')) return;
      await externalCommand(action, {abort});
    } else if (button.dataset.orderReviewId) {
      await openReview(button.dataset.orderReviewId, mode === 'external' ? 'external' : 'simulation', null, true);
    } else if (button.dataset.orderFocus) {
      await command('focus', {order_id:button.dataset.orderFocus});
    } else if (button.dataset.action) {
      const action = button.dataset.action;
      const payload = action === 'submit' ? {flow:flow.value} : {};
      if (Object.hasOwn(surveyBatchNames, action) && state.survey_batch_cranes?.includes(surveyCrane.value)) {
        payload.crane = surveyCrane.value;
      }
      if (action === 'submit' && state.port_available) {
        Object.assign(payload, {port:true, size_ft:Number(sizeSelect.value)});
        if (sourceYard.value && !sourceYard.parentElement.hidden) payload.source_yard = Number(sourceYard.value);
        if (targetYard.value && !targetYard.parentElement.hidden) payload.target_yard = Number(targetYard.value);
        if (craneSelect.value && !craneSelect.parentElement.hidden) payload.crane = craneSelect.value;
        if (vesselSelect.value && !vesselSelect.parentElement.hidden) payload.vessel = vesselSelect.value;
        if (laneSelect.value && !laneSelect.parentElement.hidden) payload.lane = Number(laneSelect.value);
      }
      await command(action, payload);
    } else if (button.dataset.history === 'latest') {
      browsingHistory = false; historyCursor = null; render();
    } else if (button.dataset.history === 'older') {
      pending = true; render();
      try {
        const page = await api('events' + (historyCursor === null ? '' : '?before=' + historyCursor));
        if (page.events.length) {
          browsingHistory = true; historyCursor = page.events.at(-1).id;
          list(eventList, page.events.map(e => `#${e.id} · ${eventLine(e)}`), '');
          feedback.textContent = '';
        } else feedback.textContent = '没有更早的事件';
      } catch (error) { feedback.textContent = error.message; }
      finally { pending = false; render(); }
    }
  });
  speed.addEventListener('change', () => command('speed', {speed:Number(speed.value)}));
  flow.addEventListener('change', render);
  vesselSelect.addEventListener('change', render);
  craneSelect.addEventListener('change', render);
  surveyCrane.addEventListener('change', render);
  externalSpeed.addEventListener('change', () => externalCommand('speed', {speed:Number(externalSpeed.value)}));
  trafficPanel.addEventListener('toggle', refreshTraffic);
  motionDevices.addEventListener('toggle', renderMotionDevices);
  for (const control of [direction,heartbeat]) {
    control.addEventListener('change', () => { resetTraffic(); refreshTraffic(); });
  }
  messageSelect.addEventListener('change', () => { trafficRevision++; refreshTraffic(); });
  document.addEventListener('visibilitychange', () => {
    samplePictureRate();
    if (!document.hidden) {
      refresh();
      refreshTraffic();
    }
  });
  render();
  refresh();
  setInterval(() => { samplePictureRate(); refresh(); }, 900);
  setInterval(refreshTraffic, 1000);
}
