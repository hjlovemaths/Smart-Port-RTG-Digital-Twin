const assert = require('node:assert/strict');
const {execFileSync} = require('node:child_process');
const fs = require('node:fs');
const os = require('node:os');
const path = require('node:path');
const test = require('node:test');
const {pathToFileURL} = require('node:url');

const browser = [process.env.SMARTPORT_TEST_BROWSER,
  'C:/Program Files/Google/Chrome/Application/chrome.exe',
  'C:/Program Files (x86)/Microsoft/Edge/Application/msedge.exe',
].find(candidate => candidate && fs.existsSync(candidate));

function installFixture() {
  const video=document.createElement('video');
  video.id='remote-video';
  document.body.append(video);
  Object.defineProperties(video,{videoWidth:{value:1920}, videoHeight:{value:1080}, srcObject:{value:new MediaStream()}});
  video.requestVideoFrameCallback=cb=>setTimeout(()=>cb(performance.now()),20);
  video.cancelVideoFrameCallback=clearTimeout;
  video.getVideoPlaybackQuality=()=>({totalVideoFrames:performance.now()*.120,droppedVideoFrames:0});
  const idle = {mode:'survey_handoff', running:false, survey_fleet_available:true, orders:[]};
  const by_kind = {}, devices = [];
  for (const [role, total] of [['STS',16], ['RTG',30], ['AIV',30]]) {
    by_kind[role] = {total, online:total, moving:total};
    for (let n = 1; n <= total; n++) {
      devices.push({id:role + String(n).padStart(2, '0'), port:48801+devices.length, online:true, status:'running'});
    }
  }
  by_kind.RTG.online--;
  by_kind.RTG.moving--;
  devices.find(d => d.id === 'RTG11').online = false;
  const fleet_76 = {total:76, by_kind, devices,scene_timing:{window_s:5,updated_fps:.2,p95_frame_ms:5185.6},
    sampling:{rounds:3, last_round_successes:75, last_duration_ms:31, p95_latency_ms:16}};
  const active = {...idle, running:true, speed:10,
    external:{mode:'edge_motion_fleet', role:'device', status:'running', phase:'运行中', fleet_76}};
  const jobs = {...idle, speed:1, running:true, external:{
    mode:'edge_protocol_fleet', status:'waiting', phase:'等待 IECS 作业脚本', fleet_76,
    registry_devices:{AIV27:{registry_number:'车管-027'}}, job_batch:{total:0, orders:[]}
  }};
  window.finishProtocolJob = () => {
    Object.assign(devices.find(d => d.id === 'AIV03'), {
      role:'AIV', vehicle_type:'aiv', source:'PARK-AIV03', progress:0, traffic_wait:'等待倒车入位车辆',
    });
    jobs.external.job_batch = {status:'running',total:5,completed:3,running:1,queued:1,failed:0,
      coordinated:true, prepositioned_count:2, prepositioned_s:23.5,
      orders:[{id:'IECS76-TEST',flow:'gate_out',external_vehicle:'EXT-001',container:'TEST0000001',
        phase:'已出场',status:'completed'},
      {id:'IECS76-QU27',flow:'transfer',vehicle:'AIV27',container:'TEST0000027',
        phase:'等待可用资源',wait_reason:'等待场桥',status:'queued'},
      {id:'IECS76-OUT3',flow:'load',vehicle:'AIV03',status:'running',wait_reason:'等待倒车入位车辆',
        crane_prep:{crane:'RTG09',ready:false}},
      {id:'IECS76-IN1',flow:'unload',vehicle:'AIV01',status:'completed'},
      {id:'IECS76-IN2',flow:'gate_in',external_vehicle:'EXT-002',status:'completed'}]};
  };
  window.updateProtocolDevice = () => {
    fleet_76.sampling.rounds++;
    devices.at(-1).taskId = 'TEST-AIV30';
  };
  window.finishProtocolBatch = () => {
    const batch = jobs.external.job_batch;
    Object.assign(batch, {status:'completed', completed:5, queued:0, running:0});
    batch.orders[1].status = 'completed';
    batch.orders[2].status = 'completed';
  };
  let current = idle;
  window.actions = [];
  window.focused = [];
  window.fetch = async (url, options) => {
    if (url === '/api/iecs/external/command') {
      const {action} = JSON.parse(options.body);
      window.actions.push(action);
      if (action === 'dispatch_edge_jobs') window.finishProtocolJob();
      else if (action === 'start_aiv_scale') {
        current = structuredClone(jobs);
        const ext = current.external;
        ext.aiv_scale = {status:'waiting', total:1000, completed:0, wave:0, waves:20, wave_size:50, concurrent_limit:24};
        ext.job_batch = {orders:[]};
        Object.assign(ext.fleet_76, {aiv_only:true, ready:true, online:96, total:96});
      } else if (action === 'dispatch_aiv_scale') {
        Object.assign(current.external.aiv_scale, {status:'running', wave:3, completed:123});
      } else if (action === 'aiv_pause') current.external.status = 'paused';
      else if (action === 'aiv_resume') current.external.status = 'running';
      else if (action === 'aiv_finish_wave') current.external.aiv_scale.stop_requested = true;
      else {
        current = action === 'stop' ? idle : action === 'start_edge_jobs' ? jobs : active;
        if (action === 'start_edge_jobs') Object.assign(fleet_76, {ready:true, online:76});
      }
    } else if (url === '/api/iecs/command') {
      const args = JSON.parse(options.body);
      window.focused.push(args);
      const focus = {order_id:args.order_id, focus_label:'停车场车位'};
      return {ok:true, json:async () => structuredClone({...current, focus})};
    } else if (url !== '/api/iecs/state') {
      throw Error('Unexpected request to ' + url);
    }
    return {ok:true, json:async () => structuredClone(current)};
  };
}

async function exerciseWorkbench() {
  const get = selector => document.querySelector(selector);
  const next = () => new Promise(resolve => setTimeout(resolve, 10));
  const click = async selector => { get(selector).click(); await next(); };
  try {
    await next();
    await click('[data-mode="external"]');
    const start = get('[data-link="start_edge_fleet"]');
    const result = {startAvailable: !start.hidden && !start.disabled,
      oldFleetAvailable: !get('[data-link="start_fleet"]').hidden};
    await click('[data-link="start_edge_fleet"]');
    const details = get('[data-motion-devices]'), rows = get('[data-motion-rows]');
    result.rowsBeforeOpening = rows.children.length;
    result.orderPanelHidden = get('[data-task-section]').hidden;
    result.stats = get('[data-link-details]').textContent;
    await click('[data-motion-devices] summary');
    result.devices = Array.from(rows.children, node => node.textContent);
    const first = rows.firstElementChild;
    await new Promise(resolve => setTimeout(resolve, 1950));
    result.retainedRows = rows.firstElementChild === first;
    result.videoRate = get('[data-picture-rate]').textContent;
    await click('[data-link="stop"]');
    result.closed = details.hidden && !details.open && !start.disabled;
    await click('[data-link="start_edge_jobs"]');
    result.awaitingJobs = get('[data-link-details]').textContent.includes('混编调度') &&
      !get('[data-task-section]').hidden && get('[data-link="start_edge_jobs"]').disabled;
    const dispatchJobs = get('[data-link="dispatch_edge_jobs"]');
    result.canDispatch = !dispatchJobs.hidden && !dispatchJobs.disabled;
    await click('[data-link="dispatch_edge_jobs"]');
    result.duplicateBlocked = dispatchJobs.disabled;
    await new Promise(resolve => setTimeout(resolve, 1600));
    result.completedJob = get('[data-orders]').textContent;
    result.exitWait = get('[data-link-details]').textContent;
    result.focusOrderCount = Array.from(document.querySelectorAll('[data-order-focus]')).filter(button => !button.hidden).length;
    await click('[data-motion-devices] summary');
    const devicesBefore = Array.from(rows.children);
    const summary = get('[data-link-details]');
    const metricsBefore = Array.from(summary.children);
    result.updates = [];
    const observer = new MutationObserver(records => {
      for (const {target} of records) result.updates.push(target.tagName);
    });
    for (const section of document.querySelectorAll('[data-external],[data-orders],[data-simulation]')) {
      observer.observe(section, {childList:true, attributes:true, subtree:true});
    }
    window.updateProtocolDevice();
    await new Promise(resolve => setTimeout(resolve, 950));
    observer.disconnect();
    result.retainedDevices = devicesBefore.filter((node, i) => rows.children[i] === node).length;
    result.changedDevice = rows.lastElementChild.textContent;
    result.retainedMetrics = metricsBefore.every((node, i) => summary.children[i] === node);
    result.newSample = summary.textContent.includes('第 4 轮');
    await click('[data-order-focus="IECS76-QU27"]');
    result.focused = window.focused;
    result.focusFeedback = get('[data-feedback]').textContent;
    window.finishProtocolBatch();
    await new Promise(resolve => setTimeout(resolve, 950));
    await click('[data-link="stop"]');
    result.actions = [...window.actions];
    await click('[data-link="start_aiv_scale"]');
    const launch = get('[data-link="dispatch_aiv_scale"]');
    result.scaleReady = !launch.hidden && !launch.disabled && get('[data-link="dispatch_edge_jobs"]').hidden;
    result.scalePlan = get('[data-scale-plan]').textContent;
    await click('[data-link="dispatch_aiv_scale"]');
    result.scaleProgress = get('[data-scale-progress]').value;
    result.scaleRunning = get('[data-link="stop"]').disabled && launch.hidden;
    await click('[data-link="aiv_pause"]');
    result.resume = !get('[data-link="aiv_resume"]').hidden;
    await click('[data-link="aiv_resume"]');
    await click('[data-link="aiv_finish_wave"]');
    result.scaleStopping = get('[data-scale-status]').textContent;
    get('#result').textContent = JSON.stringify(result);
  } catch (error) { get('#result').textContent = JSON.stringify({error:String(error)}); }
}

test('76-device IECS workbench starts and stops separately and identifies disconnected devices', {skip:!browser}, () => {
  const dir = fs.mkdtempSync(path.join(os.tmpdir(), 'smartport-edge-workbench-'));
  try {
    const app = fs.readFileSync(path.join(__dirname, '../omniverse/web/smartport-iecs.js'), 'utf8');
    const page = path.join(dir, 'index.html');
    fs.writeFileSync(page, '<!doctype html><html class="smartport-iecs"><meta charset="utf-8"><body><output id="result"></output>' +
      '<script>(' + installFixture + ')()</script><script>' + app + '</script><script>(' + exerciseWorkbench + ')()</script>');
    const html = execFileSync(browser, ['--headless=new', '--disable-gpu', '--disable-extensions',
      '--disable-background-networking', '--no-first-run', '--no-default-browser-check', '--virtual-time-budget=6500',
      '--user-data-dir=' + path.join(dir, 'profile'), '--dump-dom', pathToFileURL(page).href],
      {encoding:'utf8', timeout:20000, windowsHide:true, stdio:['ignore','pipe','pipe']});
    const result = JSON.parse(html.match(/<output id="result">([^<]+)<\/output>/)[1]);
    assert.equal(result.error, undefined);
    assert.deepEqual(result.actions, ['start_edge_fleet', 'stop', 'start_edge_jobs', 'dispatch_edge_jobs', 'stop']);
    assert.ok(result.canDispatch && result.duplicateBlocked);
    assert.ok(result.scaleReady && result.scaleRunning && result.resume);
    assert.match(result.scalePlan, /每轮 50 单，最多 24 单并发/);
    assert.equal(result.scaleProgress, 123);
    assert.equal(result.scaleStopping, '完成本轮后停止');
    assert.match(result.completedJob, /RTG09 空吊具提前对位/);
    assert.match(result.exitWait, /AIV 1\/1 辆执行中/);
    assert.match(result.exitWait, /与行车重叠 23.5 仿真秒/);
    assert.ok(result.awaitingJobs);
    assert.match(result.completedJob, /IECS76-TEST · 外车提箱出场 · 已完成 · TEST0000001 · EXT-001 · 已出场/);
    assert.match(result.completedJob, /IECS76-QU27 · 场内转栈 · 排队中 · TEST0000027 · 车管-027 · 等待场桥/);
    assert.match(result.exitWait, /已接单待出车1 辆 · AIV03：等待倒车入位车辆/);
    assert.equal(result.focusOrderCount, 5);
    assert.match(result.completedJob, /IECS76-IN1 · 卸船入场 · 已完成/);
    assert.match(result.completedJob, /IECS76-IN2 · 外车进场落箱 · 已完成/);
    assert.match(result.changedDevice, /AIV30 .*TEST-AIV30/);
    assert.ok(result.newSample);
    assert.equal(result.retainedDevices, 76);
    assert.ok(result.retainedMetrics);
    assert.deepEqual(result.updates.sort(), ['DD', 'LI']);
    assert.deepEqual(result.focused, [{action:'focus', order_id:'IECS76-QU27'}]);
    assert.equal(result.focusFeedback, '已聚焦 IECS76-QU27 · 停车场车位');
    assert.ok(result.startAvailable && result.oldFleetAvailable && result.closed && result.orderPanelHidden);
    assert.equal(result.rowsBeforeOpening, 0);
    assert.ok(result.retainedRows);
    assert.match(result.stats, /在线 29\/30 台 · 运行 29 台 · 在线待运行 0 台 · 待连接 1 台/);
    assert.match(result.stats, /成功 75\/76 台 · 耗时 31\.0 ms · P95 响应 16\.0 ms/);
    assert.match(result.stats, /三维动作更新0\.2 FPS · 帧间隔 P95 5185\.6 ms/);
    const presentation=result.videoRate.match(/视频呈现 (\d+) FPS · 最长间隔 (\d+) ms/);
    assert.match(result.videoRate, /1920×1080/);
    assert.ok(presentation && +presentation[1]>=45 && +presentation[1]<=53 && +presentation[2]>=20);
    assert.equal(result.devices.length, 76);
    assert.ok(result.devices.includes('RTG11 · 端口 48827 · 待连接'));
    assert.ok(result.devices.includes('AIV30 · 端口 48876 · 运行中'));
  } finally {
    fs.rmSync(dir, {recursive:true, force:true, maxRetries:3, retryDelay:150});
  }
});
