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
  Object.defineProperties(video,{videoWidth:{value:1920}, srcObject:{value:new MediaStream()}});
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
    mode:'edge_protocol_fleet', phase:'等待 IECS 作业脚本', fleet_76,
    registry_devices:{AIV27:{registry_number:'车管-027'}}, job_batch:{total:0, orders:[]}
  }};
  window.finishProtocolJob = () => {
    Object.assign(devices.find(d => d.id === 'AIV03'), {
      role:'AIV', source:'PARK-AIV03', progress:0, traffic_wait:'等待倒车入位车辆',
    });
    jobs.external.job_batch = {status:'running',total:3,completed:1,running:1,queued:1,failed:0,
      orders:[{id:'IECS76-TEST',flow:'gate_out',external_vehicle:'EXT-001',container:'TEST0000001',
        phase:'已出场',status:'completed'},
      {id:'IECS76-QU27',flow:'transfer',vehicle:'AIV27',container:'TEST0000027',
        phase:'等待可用资源',wait_reason:'等待场桥',status:'queued'},
      {id:'IECS76-OUT3',flow:'load',vehicle:'AIV03',status:'running',wait_reason:'等待倒车入位车辆'}]};
  };
  window.finishProtocolBatch = () => {
    const batch = jobs.external.job_batch;
    Object.assign(batch, {status:'completed', completed:3, queued:0, running:0});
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
      current = action === 'stop' ? idle : action === 'start_edge_jobs' ? jobs : active;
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
    result.awaitingJobs = get('[data-link-details]').textContent.includes('等待 IECS 脚本派单') &&
      !get('[data-task-section]').hidden && get('[data-link="start_edge_jobs"]').disabled;
    window.finishProtocolJob();
    await new Promise(resolve => setTimeout(resolve, 1600));
    result.completedJob = get('[data-orders]').textContent;
    result.exitWait = get('[data-link-details]').textContent;
    result.focusOrderCount = Array.from(document.querySelectorAll('[data-order-focus]')).filter(button => !button.hidden).length;
    await click('[data-order-focus="IECS76-QU27"]');
    result.focused = window.focused;
    result.focusFeedback = get('[data-feedback]').textContent;
    window.finishProtocolBatch();
    await new Promise(resolve => setTimeout(resolve, 950));
    await click('[data-link="stop"]');
    result.actions = window.actions;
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
      '--disable-background-networking', '--no-first-run', '--no-default-browser-check', '--virtual-time-budget=5000',
      '--user-data-dir=' + path.join(dir, 'profile'), '--dump-dom', pathToFileURL(page).href],
      {encoding:'utf8', timeout:20000, windowsHide:true, stdio:['ignore','pipe','pipe']});
    const result = JSON.parse(html.match(/<output id="result">([^<]+)<\/output>/)[1]);
    assert.equal(result.error, undefined);
    assert.deepEqual(result.actions, ['start_edge_fleet', 'stop', 'start_edge_jobs', 'stop']);
    assert.ok(result.awaitingJobs);
    assert.match(result.completedJob, /IECS76-TEST · 外车提箱出场 · 已完成 · TEST0000001 · EXT-001 · 已出场/);
    assert.match(result.completedJob, /IECS76-QU27 · 场内转栈 · 排队中 · TEST0000027 · 车管-027 · 等待场桥/);
    assert.match(result.exitWait, /已接单待出车1 辆 · AIV03：等待倒车入位车辆/);
    assert.equal(result.focusOrderCount, 3);
    assert.deepEqual(result.focused, [{action:'focus', order_id:'IECS76-QU27'}]);
    assert.equal(result.focusFeedback, '已聚焦 IECS76-QU27 · 停车场车位');
    assert.ok(result.startAvailable && result.oldFleetAvailable && result.closed && result.orderPanelHidden);
    assert.equal(result.rowsBeforeOpening, 0);
    assert.ok(result.retainedRows);
    assert.match(result.stats, /在线 29\/30 台 · 运行 29 台 · 在线待运行 0 台 · 待连接 1 台/);
    assert.match(result.stats, /成功 75\/76 台 · 耗时 31\.0 ms · P95 响应 16\.0 ms/);
    assert.match(result.stats, /三维动作更新0\.2 FPS · 帧间隔 P95 5185\.6 ms/);
    const presentation=result.videoRate.match(/视频呈现 (\d+) FPS · 最长间隔 (\d+) ms/);
    assert.ok(presentation && +presentation[1]>=45 && +presentation[1]<=53 && +presentation[2]>=20);
    assert.equal(result.devices.length, 76);
    assert.ok(result.devices.includes('RTG11 · 端口 48827 · 待连接'));
    assert.ok(result.devices.includes('AIV30 · 端口 48876 · 运行中'));
  } finally {
    fs.rmSync(dir, {recursive:true, force:true, maxRetries:3, retryDelay:150});
  }
});
