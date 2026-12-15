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
].find(file => file && fs.existsSync(file));

function fixture() {
  const defaults = {massKg:24000, ropeLengthM:10.5, ropeDamping:0.23, windSpeedMps:10,
    windDirectionDeg:90, trolleySpeedMps:2, hoistSpeedMps:1};
  window.sim = {status:'opening', controller:true, streamReady:false, parameters:defaults, duration:40, time:0};
  window.commands = [];
  window.scans = [];
  window.renders = {requests:[], active:0, peak:0, hold:true, fail:0, releases:[]};
  window.fetch = async (url, options) => {
    if (url === '/auth/me') return Response.json({username:'sim2real', role:'sim2real'});
    if (url === '/api/sim2real/ship-scan') {
      scans.push(JSON.parse(options.body));
      if (scans.length === 1) return Response.json({detail:'请稍后重试'}, {status:409});
      const settings = {crane:'STS_08', mode:'scan', locked:false, bay:17, row:null, travelHeight:16,
        clearance:1, trolleySpeed:2, hoistSpeed:1, ...scans.at(-1)};
      const scene = {crane:settings.crane, vessel:'Vessel_02', beam:40.6, origin:[0,0,37],
        trolleyOffset:[-4,0,0], cameraOffset:[0,0,0], spreaderSize:[2.8,6.4,1.5],
        spreaderBelowLock:.32, hangers:[], bays:[{number:17,y:0}], rows:[{number:1,x:0}],
        obstacles:[], boxes:[]};
      const frame = {time:0, phase:'align', feet:20, origin:[4,0,37], spreader:[0,0,16], protection:15.68,
        currentBay:17, currentRow:1, trolley:1, gantry:0, profile:[0], neighbor:[0], distances:[null,null],
        velocity:[0,0,0], trolleyLimit:2, hoistLimit:0, landing:null, matched:0, detections:[], points:[]};
      const outbound = {...frame, phase:'scan', scanning:true, points:[[0,0,0]], time:.25};
      const frames = [frame, outbound, {...outbound, time:.5, phase:'return', recognizedBays:[17,19]}];
      if (settings.mode === 'landing') {
        frames.push({...frame, time:.75, phase:'position', feet:40}, {...frame, time:1, phase:'landed', feet:40});
      } else if (settings.locked) {
        frames.push({...frame, time:.75, phase:'blocked', reason:'相邻贝防撞停车'});
      } else frames.push({...frame, time:.75, phase:'complete'});
      const targetBay = settings.mode === 'landing' ? 18 : settings.bay;
      let imageIndices;
      if (window.turnaround) {
        frames.splice(2, 0, {...outbound, phase:'return', trolley:2});
        frames.forEach((f,i)=> { f.time = i * .25; });
        imageIndices = [0,1,2,1,4];
      }
      return Response.json({scene, settings, imageIndices, renderId:'scan-' + scans.length,
        jobs:[{bay:17,row:1,reachable:true,feet:20,targetBay:17},
          {bay:17,row:2,reachable:true,feet:40,targetBay:18,cargo:'180282'}],
        scanBays:[{number:17,feet:20},{number:18,feet:40}], fov:{gantry:[-10,10],trolley:[-60,60]},
        targetBay, targetFeet:targetBay === 18 ? 40 : 20, targetY:0, scanStartX:-20, scanEndX:20,
        period:.25, frames});
    }
    if (url === '/api/sim2real/ship-frame') {
      const request = JSON.parse(options.body);
      renders.requests.push(request);
      renders.peak = Math.max(renders.peak, ++renders.active);
      if (renders.hold) await new Promise(resolve => renders.releases.push(resolve));
      renders.active--;
      if (renders.fail) {
        const status = renders.fail;
        renders.fail = 0;
        return Response.json({detail:status === 410 ? '任务过期' : '渲染器忙'}, {status});
      }
      const image = document.createElement('canvas');
      image.width = 160;
      image.height = 90;
      const ctx = image.getContext('2d');
      ctx.fillStyle = {overview:'red', follow:'green', mount:'blue'}[request.camera];
      ctx.fillRect(0, 0, 160, 90);
      const bytes = atob(image.toDataURL('image/jpeg').split(',')[1]);
      return new Response(Uint8Array.from(bytes, c => c.charCodeAt(0)), {headers:{'Content-Type':'image/jpeg'}});
    }
    if (url === '/api/sim2real/command') {
      const command = JSON.parse(options.body);
      commands.push(command);
      if (command.action === 'compare') sim.status = 'solving';
      if (command.action === 'pause') sim.status = 'paused';
      if (command.action === 'replay') {
        sim.antiSway = command.antiSway;
        sim.status = 'playing';
      }
    } else if (url !== '/api/sim2real/state') throw Error('Unexpected URL ' + url);
    return Response.json(sim);
  };
}

async function exercise() {
  const get = selector => document.querySelector(selector);
  const wait = ms => new Promise(resolve => setTimeout(resolve, ms));
  const click = async selector => { get(selector).click(); await wait(25); };
  const waitFor = async predicate => {
    // Chrome's virtual clock advances faster than the JPEG decoder worker.
    for (let i = 0; i < 1000; i++) {
      if (predicate()) return;
      await wait(4);
    }
    throw Error('Timed out waiting for ' + predicate + ' after ' + renders.requests.length + ' frames');
  };
  try {
    await wait(80);
    const result = {preparing:get('#compare-button').disabled && !get('#video-example').disabled};
    Object.assign(sim, {status:'ready', streamReady:true});
    await wait(750);
    result.legacy = get('#compare-button').hidden && get('#gustMps').disabled;
    await click('#run-button');
    sim.capabilities = {antiSway:true};
    sim.parameters = {...sim.parameters, gustMps:0, trolleyAccelMps2:0.65, sensorDelayMs:80};
    sim.antiSway = false;
    await wait(750);
    await click('#video-example');
    result.videoValid = get('#parameters-form').checkValidity() && get('#hoistSpeedMps').valueAsNumber === 0.65;
    await click('#compare-button');
    result.keptDraft = get('#ropeLengthM').valueAsNumber === 7.5 && get('#compare-button').disabled;
    const off = {transferS:4, cycleS:40, peakM:0.5, settlePeakM:0.4, swingPpM:0.3, settleRmsM:0, stopS:23,
      trace:[[-4,-0.5],[0,0.4],[7,0.1]]};
    const on = {...off, transferS:6, cycleS:42, swingPpM:0.15, settleRmsM:0.05, stopS:25,
      trace:[[-6,0.3],[0,-0.2],[7,-0.1]]};
    Object.assign(sim, {status:'playing', parameters:commands.at(-1).parameters, time:23,
      comparison:{off, on, periodS:5.5}});
    await wait(750);
    result.summary = get('#comparison-summary').textContent;
    result.resultLink = !get('#quick-result').hidden && get('#quick-result').hash === '#comparison';
    result.fits = ['.comparison', '.parameters', '.scene-panel'].every(selector =>
      get(selector).scrollWidth <= get(selector).clientWidth);
    result.zeroBaseline = get('#comparison-rows tr:nth-child(2) td:last-child').textContent;
    result.offPoints = get('#trace-off').getAttribute('points');
    result.onPoints = get('#trace-on').getAttribute('points');
    result.cursorAligned = get('#stop-line').getAttribute('x1') === get('#playhead').getAttribute('x1');
    await click('[data-window="stop"]');
    result.stopPoints = get('#trace-on').getAttribute('points');
    Object.assign(off, {waitS:12, stopAmplitudeM:.4, stopSpeedMps:.18, stopErrorM:.36,
                        trace:[[-4,-.5],[0,.4],[12,.01]]});
    Object.assign(on, {waitS:.3, stopAmplitudeM:.004, stopSpeedMps:.001, stopErrorM:.008,
                       trace:[[-6,.3],[0,.005],[.3,.004]]});
    Object.assign(sim, {phase:'settle', landing:{amplitude:.4,speed:.18,error:.36,stableS:0}});
    await wait(750);
    result.wait = get('#comparison-summary').textContent;
    result.waitEnd = get('#wait-end').textContent;
    result.status = get('#landing-status').textContent;
    result.shortTrace = get('#trace-on').getAttribute('points');
    await click('[data-replay="on"]');
    result.mode = get('#take-label').textContent;
    await click('#from-stop');
    await click('[data-replay="off"]');
    await click('[data-action="pause"]');
    await click('#gust-example');
    result.separateDraft = !get('#draft-indicator').hidden && get('#take-parameters').textContent.includes('阵风幅值 1 m/s');
    await click('#anti-sway');
    await click('#run-button');
    await click('a[href="#ship-scan"]');
    result.busy = get('#ss-error').textContent;
    await click('#ss-default');
    const seek = get('#ss-seek');
    const rtx = get('#ss-rtx');
    result.firstWait = get('#ss-play').disabled && rtx.hidden && !get('#ss-frame-panel').hidden &&
      !get('#ss-fallback').hidden && get('[data-renderer="rtx"]').getAttribute('aria-pressed') === 'true';
    await click('[data-camera="follow"]');
    await click('[data-camera="mount"]');
    renders.hold = false;
    renders.releases.shift()();
    await waitFor(() => !rtx.hidden);
    result.mounted = rtx.width === 160 && rtx.height === 90 && !get('#ss-play').disabled &&
      rtx.getContext('2d').getImageData(5, 5, 1, 1).data[2] > 240;
    renders.fail = 409;
    seek.value = seek.max;
    seek.dispatchEvent(new Event('input'));
    await waitFor(() => !get('#ss-retry').hidden);
    result.conflict = rtx.hidden && get('#ss-frame-status').textContent === '渲染器忙';
    await click('#ss-retry');
    await waitFor(() => !rtx.hidden);
    result.retried = renders.requests.at(-1).index === 3;
    renders.fail = 410;
    await click('#ss-rewind');
    result.expired = get('#ss-retry').textContent === '重新扫描';
    await click('#ss-retry');
    await waitFor(() => !rtx.hidden);
    result.renewed = renders.requests.at(-1).renderId === 'scan-3';
    // Advance the playback clock independently of Chrome's decoder worker.
    // Hold the first two JPEGs for more than the entire simulated trip.
    const original = {requestAnimationFrame, cancelAnimationFrame, createImageBitmap};
    let time = performance.now(), decoded = 0, nextId = 0;
    const callbacks = new Map();
    window.requestAnimationFrame = fn => { callbacks.set(++nextId, fn); return nextId; };
    window.cancelAnimationFrame = id => callbacks.delete(id);
    window.createImageBitmap = async blob => {
      const image = await original.createImageBitmap.call(window, blob);
      decoded++;
      return image;
    };
    performance.now = () => time;
    const step = ms => {
      time += ms;
      const pending = [...callbacks.values()];
      callbacks.clear();
      for (const fn of pending) fn(time);
      return seek.valueAsNumber;
    };
    const rate = get('#ss-rate');
    result.defaultRate = rate.value;
    renders.hold = true;
    get('#ss-play').click();
    result.prefetch = renders.active;
    result.cadence = [step(1200)];
    renders.hold = false;
    for (const release of renders.releases.splice(0)) release();
    await waitFor(() => decoded === 3 && seek.value === '1');
    result.cadence.push(step(16), step(233), step(2));
    rate.value = '4';
    rate.dispatchEvent(new Event('change'));
    await waitFor(() => decoded === 4);
    result.cadence.push(step(62), step(1));
    delete performance.now;
    Object.assign(window, original);
    await click('#ss-rewind');
    await waitFor(() => !rtx.hidden);
    await click('[data-view="cloud"]');
    result.align = !get('#ss-cloud-empty').hidden && get('#ss-ply').disabled &&
      get('#ss-count').textContent.includes('未开始') && seek.value === '0';
    const change = (input, value) => {
      input.value = value;
      input.dispatchEvent(new Event('change'));
    };
    const scrub = value => { seek.value = value; seek.dispatchEvent(new Event('input')); };
    const fields = get('#ss-form').elements;
    change(fields.bay, '18');
    await click('#ss-run');
    scrub(1);
    result.outbound = get('#ss-pass').textContent.includes('大车停稳 · 去程扫描') &&
      get('#ss-feet').textContent === '20 尺' && get('#ss-subtitle').textContent.includes('40 尺') &&
      fields.row.disabled && fields.hoistSpeed.disabled && !get('#ss-ply').disabled;
    scrub(2);
    result.back = get('#ss-pass').textContent.includes('回程扫描') && get('#ss-observed').textContent === '17、19';
    scrub(3);
    result.complete = get('#ss-state').textContent === '往返完成' && get('#ss-count').textContent.includes('2 点');
    change(fields.mode, 'landing');
    await click('#ss-run');
    scrub(3);
    result.position = get('#ss-feet').textContent === '40 尺' && get('#ss-phase').textContent === '小车对排';
    change(fields.locked, 'true');
    result.locked = fields.bay.value === '17' && fields.bay.options.length === 1;
    await click('#ss-example');
    seek.value = seek.max;
    seek.dispatchEvent(new Event('input'));
    result.blocked = get('#ss-phase').textContent;
    await click('a[href="#grab"]');
    await click('a[href="#ship-scan"]');
    result.resumed = get('#grab').hidden && !get('#ship-scan').hidden && seek.value === seek.max;
    get('#result').textContent = JSON.stringify({...result, commands, scans, renders});
  } catch (error) { get('#result').textContent = JSON.stringify({error:String(error)}); }
}

function runWorkbench(scenario) {
  const dir = fs.mkdtempSync(path.join(os.tmpdir(), 'smartport-sim2real-'));
  try {
    const web = file => fs.readFileSync(path.join(__dirname, '../omniverse/web', file), 'utf8');
    const page = path.join(dir, 'index.html');
    const html = web('sim2real.html')
      .replace(/<link rel="stylesheet" href="\/static\/([^"]+)">/g, (_, file) => '<style>' + web(file) + '</style>')
      .replace(/<script src=".*?<\/script>/g, '')
      .replace('</body>', () => '<output id="result"></output><script>(' + fixture + ')()</script><script>' +
        web('smartport-ship-scan-view.js') + '</script><script>' + web('smartport-ship-scan.js') + '</script><script>' +
        web('smartport-yard-scan.js') + '</script><script>' +
        web('smartport-sim2real.js') + '</script><script>(' + scenario + ')()</script></body>');
    fs.writeFileSync(page, html);
    const dom = execFileSync(browser, ['--headless=new', '--disable-gpu', '--disable-extensions',
      '--disable-background-networking', '--no-first-run', '--no-default-browser-check', '--virtual-time-budget=18500',
      '--user-data-dir=' + path.join(dir, 'profile'), '--dump-dom', pathToFileURL(page).href],
      {encoding:'utf8', timeout:20000, windowsHide:true, stdio:['ignore','pipe','pipe']});
    const result = JSON.parse(dom.match(/<output id="result">([^<]+)<\/output>/)[1]);
    assert.equal(result.error, undefined);
    return result;
  } finally {
    if (path.dirname(dir) === path.resolve(os.tmpdir()) && path.basename(dir).startsWith('smartport-sim2real-')) {
      fs.rmSync(dir, {recursive:true, force:true, maxRetries:3, retryDelay:150});
    }
  }
}

test('Sim2Real compares anti-sway runs and replays ship scans with ordered RTX frames', {skip:!browser}, () => {
  const result = runWorkbench(exercise);
  assert.equal(result.busy, '请稍后重试');
  assert.equal(result.blocked, '相邻贝防撞停车');
  assert.deepEqual(result.scans.slice(0, 2), [{}, {}]);
  assert.equal(result.scans.length, 6);
  assert.equal(result.scans[2].crane, 'STS_08');
  assert.equal(result.scans[3].bay, 18);
  assert.equal(result.scans[3].mode, 'scan');
  assert.equal(result.scans[3].row, undefined);
  assert.equal(result.scans[4].bay, 17);
  assert.equal(result.scans[4].row, 2);
  assert.equal(result.scans[4].mode, 'landing');
  assert.equal(result.renders.peak, 2);
  assert.equal(result.prefetch, 2);
  assert.equal(result.defaultRate, '1');
  assert.deepEqual(result.cadence, [0, 1, 1, 2, 2, 3]);
  assert.ok(result.align && result.outbound && result.back && result.complete && result.position && result.locked);
  assert.deepEqual(result.renders.requests.slice(0, 2), [
    {renderId:'scan-2', index:0, camera:'overview'},
    {renderId:'scan-2', index:0, camera:'mount'}
  ]);
  assert.ok(result.firstWait && result.mounted && result.conflict && result.retried);
  assert.ok(result.expired && result.renewed);
  assert.ok(result.resumed);
  assert.ok(result.preparing && result.legacy && result.videoValid && result.keptDraft && result.separateDraft);
  assert.ok(result.resultLink && result.fits);
  const [legacy, compare, replayOn, replayOff, pause, single] = result.commands;
  assert.equal(legacy.action, 'run');
  assert.equal(Object.keys(legacy.parameters).length, 7);
  assert.equal(legacy.antiSway, undefined);
  assert.deepEqual(compare, {action:'compare', parameters:{massKg:24000, ropeLengthM:7.5,
    ropeDamping:0.16, windSpeedMps:4, windDirectionDeg:90, trolleySpeedMps:1,
    trolleyAccelMps2:0.3, hoistSpeedMps:0.65, sensorDelayMs:80, gustMps:1}});
  assert.match(result.summary, /峰峰值减少 50.0%，整轮耗时增加 2.00 s/);
  assert.equal(result.zeroBaseline, '增加 0.050 m');
  assert.equal(result.offPoints, '153.8,200.00 461.5,20.00 1000.0,80.00');
  assert.equal(result.onPoints, '0.0,40.00 461.5,140.00 1000.0,120.00');
  assert.ok(result.cursorAligned);
  assert.equal(result.stopPoints, '0.0,150.00 1000.0,125.00');
  assert.match(result.wait, /停车等待减少 11.70 s/);
  assert.equal(result.waitEnd, '+12.00 s');
  assert.match(result.status, /摆速 18.0/);
  assert.match(result.shortTrace, / 25\.0,/);
  assert.equal(result.mode, '防摇开启');
  assert.deepEqual(replayOn, {action:'replay', antiSway:true, fromStop:true});
  assert.deepEqual(replayOff, {action:'replay', antiSway:false, fromStop:false});
  assert.deepEqual(pause, {action:'pause'});
  assert.deepEqual(single, {action:'run', antiSway:false,
    parameters:{...legacy.parameters, gustMps:2, trolleyAccelMps2:0.65, sensorDelayMs:80}});
});

async function turnExercise() {
  const get = selector => document.querySelector(selector);
  const wait = ms => new Promise(resolve => setTimeout(resolve, ms));
  const until = async test => {
    for (let i=0; i<300; ++i) { if (test()) return; await wait(10); }
    throw Error('Turnaround timed out at frame ' + get('#ss-seek').value + ' requests ' + renders.requests.map(r=>r.index));
  };
  try {
    window.turnaround = true;
    renders.hold = false;
    await wait(80);
    get('a[href="#ship-scan"]').click();
    await until(() => !get('#ss-error').hidden);
    get('#ss-default').click();
    await until(() => !get('#ss-rtx').hidden);
    const seek = get('#ss-seek');
    const shown = [];
    window.requestAnimationFrame = fn => setTimeout(() => fn(performance.now()), 16);
    window.cancelAnimationFrame = clearTimeout;
    new MutationObserver(() => shown.push(+seek.value))
      .observe(get('#ss-time'), {childList:true});
    get('#ss-play').click();
    await until(() => seek.value === '4');
    const requests = renders.requests.map(r=>r.index);
    get('[data-camera="follow"]').click();
    await until(() => !get('#ss-rtx').hidden);
    seek.value = 3;
    seek.dispatchEvent(new Event('input'));
    await until(() => !get('#ss-rtx').hidden);
    get('#result').textContent = JSON.stringify({requests, shown, last:renders.requests.at(-1)});
  } catch (error) {
    get('#result').textContent = JSON.stringify({error:error.message});
  }
}

test('RTX displays each turn sample once and reuses only matching outbound images', {skip:!browser}, () => {
  const result = runWorkbench(turnExercise);
  assert.deepEqual(result.shown, [1,2,3,4,3]);
  assert.deepEqual(result.requests, [0,1,2,4]);
  assert.equal(result.last.camera, 'follow');
  assert.equal(result.last.index, 3);
});

async function smoothExercise() {
  const get = selector => document.querySelector(selector);
  const wait = ms => new Promise(resolve => setTimeout(resolve, ms));
  const until = async predicate => {
    for (let i = 0; i < 1000; i++) {
      if (predicate()) return;
      await wait(4);
    }
    throw Error('Timed out waiting for ' + predicate);
  };
  const out = {contexts:0, loads:[], paints:[]};
  let finishFirst, fail = false;
  window.ShipUsdView = class {
    constructor(canvas) {
      if (canvas !== get('#ss-usd')) throw Error('Wrong USD canvas');
      out.contexts++;
    }
    async load(run) {
      out.loads.push(run.renderId);
      if (out.loads.length === 1) await new Promise(resolve => { finishFirst = resolve; });
      if (fail) throw Error('Mock mesh unavailable');
    }
    render(run, index, fraction, camera) {
      out.paints.push([run.renderId, index, +fraction.toFixed(3), camera]);
    }
    dispose() {}
  };
  try {
    await wait(80);
    get('a[href="#ship-scan"]').click();
    await until(() => !get('#ss-error').hidden);
    get('#ss-default').click();
    await until(() => !!finishFirst);
    out.waiting = get('#ss-play').disabled && !get('#ss-frame-panel').hidden;
    get('[data-camera="follow"]').click();
    get('#ss-default').click();
    await until(() => scans.length === 3 && get('#ss-loading').hidden);
    finishFirst();
    await until(() => out.paints.length);
    out.smooth = !get('#ss-usd').hidden && !renders.requests.length && get('#ss-rtx').hidden;
    const raf = window.requestAnimationFrame, cancel = window.cancelAnimationFrame;
    let time = 100, id = 0;
    const callbacks = new Map();
    window.requestAnimationFrame = fn => { callbacks.set(++id, fn); return id; };
    window.cancelAnimationFrame = key => callbacks.delete(key);
    performance.now = () => time;
    const step = ms => {
      time += ms;
      const next = [...callbacks.values()];
      callbacks.clear();
      next.forEach(fn => fn(time));
      return out.paints.at(-1).slice(1, 3);
    };
    get('#ss-play').click();
    out.samples = [step(50), step(50), step(120)];
    out.hudHeld = get('#ss-seek').value === '0';
    out.samples.push(step(80));
    out.hudMoved = get('#ss-seek').value === '1';
    get('#ss-play').click();
    const paused = out.paints.length;
    step(500);
    out.paused = out.paints.length === paused;
    get('[data-camera="mount"]').click();
    out.mounted = out.paints.at(-1);
    get('#ss-seek').value = 2;
    get('#ss-seek').dispatchEvent(new Event('input'));
    out.seek = out.paints.at(-1);
    window.requestAnimationFrame = raf;
    window.cancelAnimationFrame = cancel;
    delete performance.now;
    get('[data-renderer="rtx"]').click();
    await until(() => renders.releases.length);
    get('[data-renderer="usd"]').click();
    renders.hold = false;
    renders.releases.shift()();
    await wait(20);
    out.noStale = !get('#ss-usd').hidden && get('#ss-rtx').hidden;
    get('[data-renderer="rtx"]').click();
    await until(() => !get('#ss-rtx').hidden);
    out.native = renders.requests.at(-1);
    get('[data-renderer="usd"]').click();
    get('[data-view="cloud"]').click();
    out.cloud = get('#ss-usd').hidden && !get('#ss-canvas').hidden;
    get('[data-view="scene"]').click();
    fail = true;
    get('#ss-default').click();
    await until(() => !get('#ss-rtx').hidden);
    out.fallback = !get('#ss-fallback').hidden && get('#ss-usd').hidden &&
      renders.requests.at(-1).renderId === 'scan-4';
    get('#result').textContent = JSON.stringify(out);
  } catch (error) { get('#result').textContent = JSON.stringify({error:String(error)}); }
}

test('Ship scan interpolates USD motion and switches renderers without publishing stale frames', {skip:!browser}, () => {
  const result = runWorkbench(smoothExercise);
  assert.equal(result.contexts, 1);
  assert.deepEqual(result.loads, ['scan-2', 'scan-3', 'scan-4']);
  assert.ok(result.waiting && result.smooth && result.paused);
  assert.deepEqual(result.paints[0], ['scan-3', 0, 0, 'follow']);
  assert.deepEqual(result.samples, [[0, .2], [0, .4], [0, .88], [1, .2]]);
  assert.ok(result.hudHeld && result.hudMoved);
  assert.deepEqual(result.mounted, ['scan-3', 1, .2, 'mount']);
  assert.deepEqual(result.seek, ['scan-3', 2, 0, 'mount']);
  assert.deepEqual(result.native, {renderId:'scan-3', index:2, camera:'mount'});
  assert.ok(result.cloud && result.noStale && result.fallback);
});

async function yardExercise() {
  const get = selector => document.querySelector(selector);
  const wait = ms => new Promise(resolve => setTimeout(resolve, ms));
  const until = async predicate => {
    for (let i=0; i<300; ++i) { if (predicate()) return; await wait(10); }
    throw Error('Yard timed out waiting for ' + predicate + ' ' + get('#ys-error').textContent);
  };
  const out = {}, requests = [], streams = [];
  const frame = get('#ys-frame'), image = get('#ys-image');
  const devices = [{id:'RTG_220', area:'4C', u:.25, v:.5}, {id:'RTG_23', area:'23', u:.75, v:.25}];
  let current = 17, release;
  try {
    // Decode a local JPEG using the real img load event, without a Kit server.
    const jpeg = document.createElement('canvas').toDataURL('image/jpeg');
    Object.defineProperty(frame, 'src', {set(url) {
      streams.push(url);
      frame.setAttribute('src', jpeg);
    }});
    const original = window.fetch;
    window.fetch = async (url, options) => {
      if (url !== '/api/sim2real/yard-scan') return original(url, options);
      const request = JSON.parse(options.body);
      requests.push(request);
      const {device, camera} = request;
      const state = {viewId:device + '-' + camera, streamReady:true, timestamp:Date.now() / 1000};
      if (!device) return Response.json({...state, devices});
      const empty = {row:1, position:[0,0,0], height:0, tier:0, feet:0, container:''};
      const box = {row:1, position:[0,-6,5.182], height:5.182, tier:2, feet:40, container:'SPTU1234567',
        center:[0,-9,5.182]};
      const bay = device === 'RTG_23' ? 9 : current;
      const scan = {id:device, area:devices.find(d => d.id === device).area, position:[0,0,0], axis:[0,1],
        bay, bays:[{bay:bay-2, rows:[box]}, {bay, rows:[empty]}, {bay:bay+2, rows:[empty]}]};
      const cloud = {points:[box.position, empty.position], hits:[[1],[1],[0]]};
      const projection = {matrix:[[1,0,0,0],[0,1,0,0],[0,0,1,0],[0,0,-30,1]], focal:20};
      // Simulate a delayed server that still responds after the request was aborted.
      if (camera === 'front') await new Promise(resolve => { release = resolve; });
      return Response.json({...state, scan, cloud, projection, cameras:{C1:[415,-308,17.6765], C2:[416,-316,19.7265]}});
    };
    get('a[href="#yard-scan"]').click();
    await until(() => !get('#ys-pins').hidden);
    const search = get('#ys-query');
    search.value = '4c';
    search.dispatchEvent(new Event('input'));
    const pin = get('#ys-pins [data-device="RTG_220"]');
    out.filtered = get('#ys-list').childElementCount === 1 && get('#ys-pins').childElementCount === 1 &&
      pin.style.left === '25%' && pin.style.top === '50%';
    pin.click();
    await until(() => !frame.hidden && !get('#ys-info').hidden);
    out.selected = requests.at(-1);
    out.profile = get('#ys-bay').textContent === '017' && get('#ys-height').textContent === '5.18 m' &&
      get('#ys-count').textContent === '2' && get('#ys-rows').textContent.includes('空位') && !image.hidden;
    get('#ys-grid button').click();
    out.neighbor = [...get('#ys-rows tr').cells].map(c => c.textContent);
    get('#ys-tabs button:last-child').click();
    out.missing = get('#ys-rows').textContent.includes('未测得');
    get('#ys-pause').click();
    const pausedCount = requests.length;
    current = 19;
    await wait(700);
    out.paused = requests.length === pausedCount && !frame.hasAttribute('src') && !image.hidden &&
      get('#ys-bay').textContent === '017';
    get('#ys-pause').click();
    await until(() => get('#ys-bay').textContent === '019' && !frame.hidden);
    current = 21;
    await until(() => get('#ys-details').textContent.includes('021'));
    get('[data-ys-camera="rear"]').click();
    await until(() => !frame.hidden);
    out.rear = streams.at(-1);
    out.cad = !get('#ys-mounts').hidden && get('#ys-C1').classList.contains('selected') &&
      get('#ys-C2').cells[2].textContent === '-316.000';
    get('[data-ys-camera="cloud"]').click();
    await until(() => image.classList.contains('orbit') && !image.hidden);
    out.cloud = !frame.hasAttribute('src');
    get('[data-ys-camera="front"]').click();
    await until(() => !!release);
    get('#ys-change').click();
    await until(() => !get('#ys-pins').hidden);
    get('#ys-list [data-device="RTG_23"]').click();
    await until(() => !frame.hidden && get('#ys-bay').textContent === '009');
    release();
    await wait(30);
    out.noStale = get('#ys-bay').textContent === '009' && get('#ys-heading').textContent.includes('RTG_23') &&
      streams.at(-1).includes('RTG_23-follow');
    get('a[href="#grab"]').click();
    await until(() => get('#yard-scan').hidden);
    const hiddenCount = requests.length;
    await wait(1200);
    out.stopped = !frame.hasAttribute('src') && requests.length === hiddenCount;
    get('#result').textContent = JSON.stringify(out);
  } catch (error) { get('#result').textContent = JSON.stringify({error:String(error)}); }
}

test('Yard scan selects an RTG on the viewport and isolates live samples across device changes', {skip:!browser}, () => {
  const result = runWorkbench(yardExercise);
  assert.ok(result.filtered && result.profile && result.missing);
  assert.deepEqual(result.selected, {device:'RTG_220', camera:'follow'});
  assert.deepEqual(result.neighbor, ['R01','SPTU1234567','40 尺','2','5.182','0.000','-9.000','5.182','1']);
  assert.match(result.rear, /^\/api\/sim2real\/yard-stream\?view=RTG_220-rear&/);
  assert.ok(result.cad && result.paused && result.cloud && result.noStale && result.stopped);
});
