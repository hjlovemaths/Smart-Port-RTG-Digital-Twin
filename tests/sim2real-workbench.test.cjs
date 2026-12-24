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
  window.measureOverflow = (module = 'airs') => {
    const preview = document.createElement('iframe');
    preview.height = 1600;
    document.body.append(preview);
    const page = preview.contentDocument;
    for (const style of document.querySelectorAll('style')) page.head.append(style.cloneNode(true));
    page.body.append(document.querySelector('.topbar').cloneNode(true), document.getElementById(module).cloneNode(true));
    const overflow = [320, 375, 640, 768, 880, 1024, 1051, 1280, 1440].filter(width => {
      preview.width = width;
      return page.body.scrollWidth > width || [...page.querySelectorAll('.panel, .airs-readout, .airs-toolbar, .aiss-tasks, .aiss-readout, #cpgs-sign, .cpgs-toolbar, .amls-tasks, .amls-toolbar, .amls-options, #amls-cameras')].some(
        el => el.scrollWidth > el.clientWidth);
    });
    preview.remove();
    return overflow;
  };
  const defaults = {massKg:24000, ropeLengthM:10.5, ropeDamping:0.23, windSpeedMps:10,
    windDirectionDeg:90, trolleySpeedMps:2, hoistSpeedMps:1};
  window.sim = {status:'opening', controller:true, streamReady:false, parameters:defaults, duration:40, time:0};
  window.commands = [];
  window.scans = [];
  window.selections = [];
  window.renders = {requests:[], active:0, peak:0, hold:true, fail:0, releases:[]};
  window.fetch = async (url, options) => {
    if (url === '/auth/me') return Response.json({username:'sim2real', role:'sim2real'});
    if (url === '/api/sim2real/select') {
      selections.push(JSON.parse(options.body));
      return Response.json({ready:true});
    }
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
        web('smartport-yard-detection.js') + '</script><script>' +
        web('smartport-yard-scan.js') + '</script><script>' +
        web('smartport-msps.js') + '</script><script>' +
        web('smartport-camera-tour.js') + '</script><script>' +
        web('smartport-airs.js') + '</script><script>' +
        web('smartport-aiss.js') + '</script><script>' +
        web('smartport-gmss.js') + '</script><script>' +
        web('smartport-cpgs.js') + '</script><script>' +
        web('smartport-amls.js') + '</script><script>' +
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

async function switchExercise() {
  const get = id => document.getElementById(id);
  const wait = ms => new Promise(resolve => setTimeout(resolve, ms));
  const enter = async id => {
    document.querySelector('a[href="#' + id + '"]').click();
    await wait(35);
  };
  const original = window.fetch;
  const out = {badHeaders:[], seen:[], generations:[], attempts:[], images:[]};
  const frame = get('viewport-frame');
  const image = Object.getOwnPropertyDescriptor(HTMLImageElement.prototype, 'src');
  Object.defineProperty(frame, 'src', {set(value) {
    out.images.push(value);
    image.set.call(this, 'data:image/gif;base64,R0lGODlhAQABAIAAAAAAAP///ywAAAAAAQABAAACAUwAOw==');
  }});
  let generation = selections[0].generation;
  out.generations.push(generation);
  let releaseOld, opens = 0, held, stale = false, refused = false, timedOut = false;
  const clock = Date.now;
  Object.assign(sim, {status:'closed', streamReady:false});
  window.fetch = async (url, options) => {
    if (url === '/api/sim2real/select') {
      const job = JSON.parse(options.body);
      if (!job.module) {
        out.release = {job, keepalive:options.keepalive, generation};
        return Response.json({ready:true});
      }
      if (job.module === 'airs' && !releaseOld) {
        held = options.signal;
        out.disconnected = !frame.hasAttribute('src');
        return new Promise(resolve => { releaseOld = () => resolve(Response.json({ready:true})); });
      }
      if (job.module === 'amls') {
        out.attempts.push(job.generation);
        if (out.attempts.length === 1) return Response.json({ready:false});
        if (out.attempts.length === 2) return Response.json({}, {status:503});
      }
      if (job.module === 'cpgs' && !refused) {
        refused = true;
        return Response.json({}, {status:409});
      }
      if (job.module === 'gmss' && !timedOut) {
        timedOut = true;
        Date.now = () => clock() + 21000;
        return Response.json({ready:false});
      }
      generation = job.generation;
      out.generations.push(generation);
      return Response.json({ready:true});
    }
    if (!url.startsWith('/api/sim2real/')) return original(url, options);
    const kind = url.split('/').at(-1);
    out.seen.push(kind);
    if (options.headers?.['X-Sim2Real-Generation'] !== String(generation)) out.badHeaders.push(kind);
    if (kind === 'command') {
      if (++opens === 1) return Response.json({detail:'忙碌'}, {status:503});
      Object.assign(sim, {status:'ready', streamReady:true});
    }
    if (kind === 'cpgs' && stale) {
      stale = false;
      return Response.json({}, {status:409, headers:{'X-Sim2Real-Stale':'1'}});
    }
    if (['command','state','ship-scan','ship-frame'].includes(kind)) return original(url, options);
    return Response.json({viewId:kind, streamReady:false});
  };
  try {
    await wait(80);
    out.canRetry = !get('open-button').disabled && !get('connection-controls').hidden;
    get('open-button').click();
    await wait(40);
    const input = get('ropeLengthM');
    input.value = '8.5';
    input.dispatchEvent(new Event('input'));
    await enter('airs');
    await enter('amls');
    releaseOld(); // A response may already have crossed the wire before abort.
    await wait(350);
    out.waited = held.aborted && !out.seen.includes('amls') && !out.seen.includes('airs') &&
      !get('module-transition').hidden && get('amls').inert;
    await wait(1000);
    out.connected = out.seen.at(-1) === 'amls' && !get('amls').inert && get('module-transition').hidden;
    await enter('cpgs');
    const count = out.seen.length;
    await wait(1500);
    out.refused = out.seen.length === count && !get('module-retry').hidden && get('cpgs').inert;
    stale = true;
    await enter('cpgs');
    await wait(2300);
    out.stopped = !get('module-retry').hidden && out.seen.length === count + 1 && out.seen.at(-1) === 'cpgs';
    get('module-retry').click();
    await wait(40);
    out.back = get('module-transition').hidden && !get('cpgs').inert && out.seen.at(-1) === 'cpgs';
    await enter('gmss');
    Date.now = clock;
    out.timeout = get('module-message').textContent.includes('超时') && !get('module-retry').hidden &&
      !out.seen.includes('gmss');
    get('module-retry').click();
    await wait(35);
    for (const id of ['airs','aiss','msps','yard-scan','ship-scan']) await enter(id);
    get('ss-default').click();
    await wait(50);
    await enter('grab');
    out.draft = input.value;
    window.dispatchEvent(new PageTransitionEvent('pagehide', {persisted:true}));
    out.hidden = !frame.hasAttribute('src');
    window.dispatchEvent(new PageTransitionEvent('pageshow', {persisted:true}));
    await wait(50);
    out.resumed = frame.hasAttribute('src') && out.release.generation < generation;
    const before = generation;
    Object.defineProperty(document, 'hidden', {value:true, configurable:true});
    document.dispatchEvent(new Event('visibilitychange'));
    out.minimized = !frame.hasAttribute('src');
    delete document.hidden;
    document.dispatchEvent(new Event('visibilitychange'));
    await wait(50);
    out.restored = frame.hasAttribute('src') && before < generation;
  } catch (error) { out.error = String(error); }
  get('result').textContent = JSON.stringify(out);
}

test('Sim2Real waits for release, ignores late switches and only reconnects a superseded page on request',
  {skip:!browser}, () => {
    const out = runWorkbench(switchExercise);
    assert.deepEqual(out.badHeaders, []);
    assert.equal(out.canRetry, true);
    assert.equal(out.disconnected, true);
    assert.equal(out.waited, true);
    assert.equal(out.connected, true);
    assert.equal(out.attempts.length, 3);
    assert.equal(new Set(out.attempts).size, 1);
    assert.equal(out.refused, true);
    assert.equal(out.stopped, true);
    assert.equal(out.back, true);
    assert.equal(out.timeout, true);
    assert.equal(out.draft, '8.5');
    assert.equal(out.release.keepalive, true);
    assert.deepEqual(out.release.job, {module:'', generation:out.release.generation});
    assert.equal(out.hidden && out.resumed && out.minimized && out.restored, true);
    assert.ok(out.generations.every((n, i) => Number.isSafeInteger(n) && n > (out.generations[i - 1] || 0)));
    assert.ok(out.images.length >= 4);
    for (const url of out.images) {
      assert.match(url.replace('&amp;', '&'), /^\/api\/sim2real\/stream\?attempt=\d+&generation=\d+$/);
      assert.ok(out.generations.includes(Number(url.split('=').at(-1))));
    }
    for (const kind of ['state','command','ship-scan','ship-frame','yard-scan','airs','aiss','gmss','msps','amls','cpgs']) {
      assert.ok(out.seen.includes(kind), 'Missing request for ' + kind);
    }
  });

async function mspsExercise() {
  const get = id => document.getElementById('mp-' + id);
  const wait = () => new Promise(resolve => setTimeout(resolve, 120));
  const previous = window.fetch;
  const calls = [];
  const out = {};
  try {
    const video = get('video');
    // Decoded strokes lag the telemetry. The visible box must follow the
    // frame, while the readout continues to report the simulated position.
    const scene = document.createElement('canvas');
    scene.width = 800;
    scene.height = 450;
    const paint = scene.getContext('2d');
    paint.fillStyle = 'white';
    for (const x of [296,320,340]) paint.fillRect(x,207,4,36);
    const source = Object.getOwnPropertyDescriptor(HTMLImageElement.prototype, 'src');
    Object.defineProperty(video, 'src', {set:() => source.set.call(video, scene.toDataURL())});
    window.requestAnimationFrame = cb => setTimeout(() => cb(performance.now()), 16);
    window.cancelAnimationFrame = clearTimeout;
    window.fetch = async (url, options) => {
      if (url !== '/api/sim2real/msps') return previous(url, options);
      const data = JSON.parse(options.body);
      calls.push(data);
      const backup = data.signal === 'backup';
      const row = {truth:1, fused:1.01, error:.01, limit:.05, ok:true,
        sources:backup ? {bay:1.01} : {RTK1:1.02, RTK2:1.03, bay:1.01, corner:.99}};
      return Response.json({streamReady:true, viewId:data.signal, width:1600, height:900,
        position:{...data, gantry:row, assist:row, tick:1, bay:15, goal:0, bayDelta:1.01,
          pins:data.task === 'assist' ? {15:[.5,.5]} : {RTK1:[.3,.4]}, phase:backup ? 'backup' : 'travel', errors:[10],
          offset:{fused:.01}, heading:{fused:.01}, coarse:backup}});
    };
    document.querySelector('a[href="#msps"]').click();
    await wait();
    out.default = calls.at(-1);
    out.value = get('value').textContent;
    out.size = window.measureOverflow('msps');
    out.overlay = get('pins').textContent;
    get('signal').value = 'backup';
    get('signal').dispatchEvent(new Event('change'));
    await wait();
    out.backup = get('target').disabled && get('pause').disabled &&
      !get('readings').textContent.includes('RTK1') && get('status').textContent === '主电源失电';
    document.querySelector('[data-mp-task="assist"]').click();
    await wait();
    out.assist = calls.at(-1);
    const pin = get('pins').querySelector('[data-bay="15"]');
    const frame = get('overlay').querySelector('canvas');
    out.tracked = !frame.hidden && !pin.hidden && pin.style.left === '40%' &&
      get('extra').textContent === '4C / 015';
    paint.fillStyle = 'black';
    paint.fillRect(0,0,800,450);
    video.src = 'blank';
    await wait();
    out.blank = pin.hidden;
    document.querySelector('a[href="#grab"]').click();
    await wait();
    const count = calls.length;
    await wait();
    out.closed = video.hidden && frame.hidden && get('value').textContent === '—' && calls.length === count;
  } catch (e) { out.error = String(e); }
  document.getElementById('result').textContent = JSON.stringify(out);
}

test('MSPS shows bay fallback, retires satellite readings and releases hidden views', {skip:!browser}, () => {
  const out = runWorkbench(mspsExercise);
  assert.equal(out.default.task, 'gantry');
  assert.equal(out.default.target, 15);
  assert.equal(out.value, '1.010 m');
  assert.deepEqual(out.size, []);
  assert.equal(out.overlay, 'RTK1');
  assert.equal(out.backup, true);
  assert.equal(out.assist.task, 'assist');
  assert.equal(out.assist.signal, 'backup');
  assert.equal(out.tracked, true);
  assert.equal(out.blank, true);
  assert.equal(out.closed, true);
});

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

async function yardDetectionExercise() {
  const get = id => document.getElementById('ys-' + id);
  const task = name => document.querySelector('[data-ys-task="' + name + '"]');
  const wait = ms => new Promise(resolve => setTimeout(resolve, ms));
  const until = async predicate => {
    for (let i = 0; i < 300; i++) { if (predicate()) return; await wait(10); }
    throw Error('YPSS timed out at ' + predicate + ' ' + get('error').textContent);
  };
  const out = {}, requests = [];
  try {
    const frame = get('frame');
    const jpeg = document.createElement('canvas').toDataURL('image/jpeg');
    Object.defineProperty(frame, 'src', {set:() => frame.setAttribute('src', jpeg)});
    const original = window.fetch;
    window.fetch = async (url, options) => {
      if (url !== '/api/sim2real/yard-scan') return original(url, options);
      const request = JSON.parse(options.body);
      requests.push(request);
      const {device, camera, task} = request;
      const reply = {viewId:[device,camera,task].join('-'), streamReady:true, timestamp:Date.now() / 1000};
      if (!device) return Response.json({...reply, devices:[{id:'RTG_220', area:'4C', u:.5, v:.5}]});
      const challenge = task === 'challenge';
      const rows = [
        {row:1, tier:challenge ? 7 : 2, height:challenge ? 17.6 : 5.182, feet:20, container:'SPTU1234567'},
        {row:2, tier:0, height:0, feet:0, container:''},
        {row:3, tier:0, height:0, feet:0, container:''},
      ].map(r => ({...r, position:[412 + (r.row - 1)*3, -308, r.height]}));
      reply.scan = {id:device, area:'4C', position:[415,-308,0], axis:[0,1], rigAxis:[0,1],
        trolley:[415,-308,18], bay:15, bays:[{bay:15, rows}]};
      reply.cloud = {points:[rows[0].position, rows[1].position], hits:[[1,1,0]]};
      if (!challenge) reply.projection = {matrix:[[1,0,0,0],[0,1,0,0],[0,0,1,0],[-415,308,-30,1]], focal:20};
      if (task === 'height' || challenge) {
        const slots = rows.map(({row,height}, i) => ({bay:15, row, height:i === 2 ? null : height,
          hits:reply.cloud.hits[0][i], alarm:challenge && i === 0}));
        reply.height = {threshold:17.6, measured:2, blind:1, stop:challenge, slots,
          peak:slots[0], alarms:challenge ? [slots[0]] : [], suspects:[]};
        if (challenge) Object.assign(reply, {target:{bay:15, row:1}, streamReady:false});
      }
      if (task === 'corners') {
        reply.cornerFocus = request.slot || '15/2';
        reply.viewId += '-' + reply.cornerFocus;
        reply.groundWidth = 8.5;
        const corners = [[-1,1],[1,1],[-1,-1],[1,-1]].map(([a,b]) => {
          const x = a * 1.268 + .012, y = b * 3.12 - .009;
          return {point:[x,y], lines:[[x,y,x-a*.4,y],[x,y,x,y-b*.4]]};
        });
        const unavailable = {bay:15, center:null, offsetMm:null, errorMm:null, corners:Array(4).fill(null)};
        reply.corners = [
          {...unavailable, row:1, status:'occupied'},
          {bay:15, row:2, status:'ok', center:[415.012,-308.009,0], offsetMm:[12,-9], errorMm:15, corners},
          {...unavailable, row:3, status:'missing', corners:[...corners.slice(0,3),null]}
        ];
      }
      return Response.json(reply);
    };
    document.querySelector('a[href="#yard-scan"]').click();
    await until(() => !get('pins').hidden);
    out.tasks = ['scan','height','corners'].every(name => task(name).getClientRects().length);
    task('height').click();
    await until(() => get('list').firstElementChild);
    get('list').firstElementChild.click();
    await until(() => !get('height-panel').hidden && !get('image').hidden);
    out.initial = requests.at(-1);
    out.coverage = get('coverage').textContent;
    get('challenge').click();
    const stopped = () => get('status').textContent.includes('停');
    await until(stopped);
    out.challenge = requests.at(-1);
    out.peak = get('peak').textContent;
    const count = requests.length;
    await wait(800);
    out.frozen = stopped() && count === requests.length;
    get('reset').click();
    await until(() => requests.at(-1).task === 'height' && !stopped() && !get('image').hidden);
    get('pause').click();
    task('corners').click();
    await until(() => !get('corner-panel').hidden && get('corner-slot').options.length === 3);
    out.corners = requests.at(-1);
    out.panels = get('height-panel').hidden && !get('image').hidden;
    const select = row => {
      get('corner-slot').value = '15/' + row;
      get('corner-slot').dispatchEvent(new Event('change'));
    };
    await until(() => get('center-e').textContent === '415.012');
    out.centerN = get('center-n').textContent;
    out.distance = get('distance').textContent;
    select(1);
    await until(() => requests.at(-1).slot === '15/1' && get('center-e').textContent === '—');
    select(2);
    await until(() => requests.at(-1).slot === '15/2' && get('center-e').textContent === '415.012');
    select(3);
    await until(() => requests.at(-1).slot === '15/3');
    await wait(450);
    out.missing = get('corner-slot').value === '15/3' && get('center-e').textContent === '—';
    task('scan').click();
    await until(() => !frame.hidden && !get('info').hidden);
    out.scan = requests.at(-1);
    out.restored = get('corner-panel').hidden && get('height-panel').hidden &&
      get('height').textContent === '5.18 m';
  } catch (e) { out.error = String(e); }
  document.getElementById('result').textContent = JSON.stringify(out);
}

test('YPSS freezes the seven-tier alarm, resets to live data and clears unavailable corner centers', {skip:!browser}, () => {
  const result = runWorkbench(yardDetectionExercise);
  const selected = {device:'RTG_220', camera:'follow'};
  assert.ok(result.tasks);
  assert.deepEqual(result.initial, {...selected, task:'height'});
  assert.match(result.coverage, /2\s*\/\s*3/);
  assert.deepEqual(result.challenge, {...selected, task:'challenge'});
  assert.match(result.peak, /17\.6/);
  assert.ok(result.frozen);
  assert.equal(result.corners.device, selected.device);
  assert.equal(result.corners.camera, selected.camera);
  assert.equal(result.corners.task, 'corners');
  assert.equal(result.centerN, '-308.009');
  assert.match(result.distance, /15/);
  assert.ok(result.panels);
  assert.ok(result.missing);
  assert.deepEqual(result.scan, selected);
  assert.ok(result.restored);
});

async function cinemaExercise() {
  const get = selector => document.querySelector(selector);
  const until = async check => {
    for (let i = 0; i < 200; i++) {
      if (check()) return;
      await new Promise(resolve => setTimeout(resolve, 10));
    }
    throw Error('Timed out: ' + check);
  };
  const out = {};
  try {
    const original = window.fetch;
    const jpeg = document.createElement('canvas').toDataURL('image/jpeg');
    let request, shot;
    window.fetch = async (url, options) => {
      if (!/^\/api\/sim2real\/(airs|aiss|gmss|cpgs|amls)$/.test(url)) return original(url, options);
      request = JSON.parse(options.body);
      const tour = request.tour && shot ? {phase:shot, marker:[.23,.34], progress:.32, mount:'端梁'} : null;
      return Response.json({viewId:request.camera, streamReady:true, frame:5, tour});
    };
    for (const module of ['airs', 'aiss', 'gmss', 'cpgs', 'amls']) {
      const stage = get('#' + module + '-stage');
      const overlay = stage.querySelector('.camera-tour'), pin = overlay.querySelector('.tour-pin');
      const frame = get('#' + module + '-frame'), pause = get('#' + module + '-pause');
      const replay = get('#' + module + '-spec + button');
      Object.defineProperty(frame, 'src', {set() { frame.setAttribute('src', jpeg); }});
      shot = 'wide';
      get('a[href="#' + module + '"]').click();
      if (module === 'amls') {
        await until(() => request?.camera === 'overview');
        get('[data-amls-task="auto"]').click();
      }
      await until(() => !overlay.hidden);
      const first = request.tour;
      const marked = pin.style.left === '23%' && overlay.textContent.includes('端梁') && pause.disabled;
      shot = 'medium';
      await until(() => overlay.textContent.includes('中景'));
      const stable = request.tour === first;
      overlay.querySelector('button').click();
      await until(() => !replay.hidden);
      const skipped = !request.tour && !pause.disabled && overlay.hidden;
      shot = 'wide';
      replay.click();
      await until(() => !overlay.hidden && overlay.textContent.includes('远景'));
      const replayed = request.tour > 0 && request.tour !== first;
      shot = 'medium';
      await until(() => overlay.textContent.includes('中景'));
      shot = 'handoff';
      await until(() => !stage.querySelector('.tour-dissolve').hidden);
      if (!overlay.textContent.includes('中景')) throw Error('Expected a dissolve from medium shot');
      shot = null;
      await until(() => !replay.hidden && !pause.disabled);
      out[module] = {marked, stable, skipped, replayed};
    }
    get('#result').textContent = JSON.stringify(out);
  } catch (error) { get('#result').textContent = JSON.stringify({error:String(error)}); }
}

test('cinema keeps each lens marked, supports skip, replay and sensor handoff', {skip:!browser}, () => {
  const result = runWorkbench(cinemaExercise);
  for (const module of ['airs', 'aiss', 'gmss', 'cpgs', 'amls']) {
    assert.deepEqual(result[module], {marked:true, stable:true, skipped:true, replayed:true});
  }
});

async function airsExercise() {
  const get = selector => document.querySelector(selector);
  const wait = ms => new Promise(resolve => setTimeout(resolve, ms));
  const until = async predicate => {
    for (let i = 0; i < 300; i++) { if (predicate()) return; await wait(10); }
    throw Error('AIRS timed out waiting for ' + predicate + ' ' + get('#airs-message').textContent);
  };
  const choose = (selector, value) => {
    get(selector).value = value;
    get(selector).dispatchEvent(new Event('change'));
  };
  const out = {}, requests = [], streams = [];
  const frame = get('#airs-frame'), value = get('#airs-value'), box = get('#airs-box');
  let release, empty = false, ready = true;
  try {
    const canvas = document.createElement('canvas');
    canvas.width = 320;
    canvas.height = 180;
    const jpeg = canvas.toDataURL('image/jpeg');
    Object.defineProperty(frame, 'src', {set(url) {
      streams.push(url);
      frame.setAttribute('src', jpeg);
    }});
    const original = window.fetch;
    window.fetch = async (url, options) => {
      if (url !== '/api/sim2real/airs') return original(url, options);
      const {tour, ...request} = JSON.parse(options.body);
      requests.push(request);
      const {task, camera, feet, sample} = request;
      if (camera === 'C9') await new Promise(resolve => { release = resolve; });
      const roof = task === 'number' && camera === 'C22';
      const reading = {truck:'TEST-07', number:roof ? 'SPTU0000134' : 'SPTU0000123', type:'罐箱'}[task];
      const recognition = empty ? {frame:10, value:'', reason:'标记不清'} :
        {frame:10, value:reading, iso:task === 'truck' ? '' : roof ? '22G1' : '22T1', score:.93,
          box:[.1,.2,.5,.2], crop:jpeg.split(',')[1]};
      return Response.json({viewId:[task,camera,feet,sample].join('-'), streamReady:ready,
        frame:11, fps:12.5, width:320, height:180, recognition});
    };
    get('a[href="#airs"]').click();
    await until(() => value.textContent === 'TEST-07');
    out.truck = requests.at(-1);
    out.crop = !box.hidden && box.style.left === '10%' && get('#airs-crop').src === jpeg &&
      get('#airs-score').textContent === '93.0%' && get('#airs-result-frame').textContent === '识别帧 10';
    get('[data-airs-camera="C9"]').click();
    await until(() => !!release);
    out.switching = value.textContent === '—' && frame.hidden && box.hidden;
    get('[data-airs-task="number"]').click();
    await until(() => value.textContent === 'SPTU0000123');
    release();
    await wait(50);
    out.number = requests.at(-1);
    const cameraNames = () => [...document.querySelectorAll('#airs-cameras button:not([hidden])')].map(b => b.textContent);
    out.shortViews = cameraNames();
    out.auto = !get('#airs-cameras').hidden && get('#airs-iso').textContent === '22T1' &&
      value.textContent === 'SPTU0000123' && streams.at(-1).includes('number-C12');
    const c22 = get('[data-airs-camera="C22"]');
    c22.click();
    out.cleared = value.textContent === '—' && frame.hidden && box.hidden && get('#airs-crop').hidden;
    await until(() => value.textContent === 'SPTU0000134');
    out.roof = requests.at(-1);
    out.roofStream = streams.at(-1);
    out.roofView = c22.getAttribute('aria-pressed') === 'true' && get('#airs-iso').textContent === '22G1' &&
      get('#airs-heading').textContent.includes('箱顶') && get('#airs-guide').textContent.includes('C12');
    out.overflow = window.measureOverflow();
    choose('#airs-sample', 'tank');
    choose('#airs-feet', '40');
    await until(() => value.textContent === 'SPTU0000134');
    out.roof40 = requests.at(-1);
    out.longViews = cameraNames();
    get('[data-airs-camera="C13"]').click();
    await until(() => !frame.hidden);
    out.long = requests.at(-1);
    choose('#airs-feet', '45');
    await until(() => !frame.hidden);
    out.onlyDry = [...get('#airs-sample').options].filter(o => !o.disabled).map(o => o.value);
    c22.click();
    await until(() => value.textContent === 'SPTU0000134');
    out.roof45 = requests.at(-1);
    choose('#airs-feet', '20');
    choose('#airs-sample', 'tank');
    await until(() => value.textContent === 'SPTU0000134');
    out.roofTank = requests.at(-1);
    get('[data-airs-task="type"]').click();
    await until(() => value.textContent === '罐箱');
    out.typeViews = cameraNames();
    out.typeDefault = requests.at(-1).camera;
    get('[data-airs-camera="C11"]').click();
    await until(() => value.textContent === '罐箱');
    out.type = requests.at(-1);
    out.stream = streams.at(-1);
    get('#airs-pause').click();
    const count = requests.length;
    await wait(650);
    out.frozen = requests.length === count && !get('#airs-still').hidden && !frame.hasAttribute('src');
    get('#airs-pause').click();
    await until(() => !frame.hidden);
    empty = true;
    await until(() => get('#airs-reason').textContent === '标记不清');
    out.noTarget = value.textContent === '—' && box.hidden && get('#airs-crop').hidden;
    empty = false;
    await until(() => value.textContent === '罐箱');
    ready = false;
    await until(() => frame.hidden);
    out.noVideo = value.textContent === '—' && box.hidden && get('#airs-score').textContent === '—';
    ready = true;
    await until(() => !frame.hidden);
    get('a[href="#grab"]').click();
    await until(() => get('#airs').hidden);
    const last = requests.length;
    await wait(650);
    out.stopped = !frame.hasAttribute('src') && requests.length === last;
    get('#result').textContent = JSON.stringify(out);
  } catch (error) { get('#result').textContent = JSON.stringify({error:String(error)}); }
}

test('AIRS displays video recognition per task and drops frames on switches or loss of signal', {skip:!browser}, () => {
  const result = runWorkbench(airsExercise);
  assert.deepEqual(result.truck, {task:'truck', camera:'C8', feet:20, sample:'dry'});
  assert.deepEqual(result.number, {task:'number', camera:'C12', feet:20, sample:'dry'});
  assert.deepEqual(result.shortViews, ['C12 箱侧', 'C22 箱顶']);
  assert.deepEqual(result.longViews, ['C13 箱侧', 'C22 箱顶']);
  assert.ok(result.cleared && result.roofView);
  assert.match(result.roofStream, /^\/api\/sim2real\/airs-stream\?view=number-C22-20-dry&/);
  assert.deepEqual(result.roof, {task:'number', camera:'C22', feet:20, sample:'dry'});
  assert.deepEqual(result.roof40, {task:'number', camera:'C22', feet:40, sample:'dry'});
  assert.deepEqual(result.roof45, {task:'number', camera:'C22', feet:45, sample:'dry'});
  assert.deepEqual(result.roofTank, {task:'number', camera:'C22', feet:20, sample:'tank'});
  assert.deepEqual(result.overflow, []);
  assert.deepEqual(result.long, {task:'number', camera:'C13', feet:40, sample:'dry'});
  assert.deepEqual(result.onlyDry, ['dry']);
  assert.deepEqual(result.typeViews, ['C11', 'C12', 'C13']);
  assert.equal(result.typeDefault, 'C12');
  assert.deepEqual(result.type, {task:'type', camera:'C11', feet:20, sample:'tank'});
  assert.match(result.stream, /^\/api\/sim2real\/airs-stream\?view=type-C11-20-tank&/);
  assert.ok(result.crop && result.switching && result.auto && result.frozen);
  assert.ok(result.noTarget && result.noVideo && result.stopped);
});

async function doorExercise() {
  const get = selector => document.querySelector(selector);
  const click = selector => get(selector).click();
  const choose = (selector, value) => {
    get(selector).value = value;
    get(selector).dispatchEvent(new Event('change'));
  };
  const waitFor = async (selector, text) => {
    for (let i = 0; i < 300; i++) {
      if (get(selector).textContent === text) return;
      await new Promise(resolve => setTimeout(resolve, 10));
    }
    throw Error('Door timeout ' + selector + ': ' + get(selector).textContent);
  };
  const out = {};
  try {
    const frame = get('#airs-frame'), box = get('#airs-box'), line = get('#airs-line');
    const alarm = get('#airs-alarm'), annotation = get('#airs-annotation');
    const photo = document.createElement('canvas').toDataURL('image/jpeg');
    Object.defineProperty(frame, 'src', {set() { frame.setAttribute('src', photo); }});
    let last;
    const original = window.fetch;
    window.fetch = async (url, options) => {
      if (url !== '/api/sim2real/airs') return original(url, options);
      const {tour, ...selection} = JSON.parse(options.body);
      last = selection;
      const {camera, task, angle, direction} = last;
      const visible = camera !== 'C6';
      // Distinct input and measurement prove the UI never substitutes the simulated settings.
      const measured = angle === 24 ? 23 : angle;
      const stop = measured > 3;
      const recognition = task === 'door' ? {
        frame:5, direction, angle:measured, alarm:stop, code:stop ? 'E201' : '',
        value:stop ? '异常打开' : measured ? '已打开' : '已关闭',
        source:direction === 'left' ? 'C7' : 'C5', crop:photo.split(',')[1],
        box:visible ? [.15,.2,.1,.4] : null, line:visible ? [.15,.2,.25,.6] : null,
      } : {frame:5, value:'TEST-07'};
      return Response.json({viewId:task+'-'+camera, streamReady:true, frame:6, recognition});
    };
    click('a[href="#airs"]');
    await waitFor('#airs-value', 'TEST-07');
    click('[data-airs-task="door"]');
    out.scanning = get('#airs-loading').textContent;
    await waitFor('#airs-value', '异常打开');
    out.first = last;
    click('#airs-cycle');
    await waitFor('#airs-value', '异常打开');
    out.fixed = last.cycle === false && get('#airs-angle-label').textContent === '固定开度';
    click('#airs-cycle');
    await waitFor('#airs-value', '异常打开');
    out.buttons = [...document.querySelectorAll('#airs-cameras button:not([hidden])')].map(b => b.textContent);
    out.result = ['source','door-end','opening','alarm'].map(k => get('#airs-'+k).textContent);
    out.overflow = window.measureOverflow();
    out.drawn = !box.hidden && !annotation.hasAttribute('hidden') && line.getAttribute('x1') === '15%' &&
      line.getAttribute('y2') === '60%' && getComputedStyle(box).outlineColor === 'rgb(255, 66, 66)' &&
      get('#airs-text-metrics').hidden && get('#airs-sample-row').hidden;
    click('#airs-overlay');
    out.off = box.hidden && annotation.hasAttribute('hidden');
    click('#airs-overlay');
    click('[data-airs-camera="C6"]');
    out.reset = alarm.hidden && box.hidden && annotation.hasAttribute('hidden') && get('#airs-opening').textContent === '—';
    await waitFor('#airs-value', '异常打开');
    out.other = last.camera === 'C6' && box.hidden && annotation.hasAttribute('hidden') &&
      !get('#airs-crop').hidden && get('#airs-source').textContent === 'C7';
    choose('#airs-direction', 'right');
    await waitFor('#airs-door-end', '右端');
    out.right = last;
    click('[data-airs-angle="3"]');
    await waitFor('#airs-value', '已打开');
    out.atLimit = last.angle === 3 && alarm.hidden && get('#airs-opening').textContent === '3°';
    click('[data-airs-angle="4"]');
    await waitFor('#airs-value', '异常打开');
    out.above = last.angle === 4 && !alarm.hidden;
    click('[data-airs-angle="0"]');
    await waitFor('#airs-value', '已关闭');
    out.closed = last.angle === 0 && alarm.hidden && get('#airs-opening').textContent === '0°';
    click('[data-airs-camera="C7"]');
    choose('#airs-feet', '45');
    choose('#airs-angle', '60');
    await waitFor('#airs-opening', '60°');
    out.custom = last;
    click('[data-airs-task="truck"]');
    await waitFor('#airs-value', 'TEST-07');
    out.returned = last;
    out.clean = alarm.hidden && get('#airs-door-metrics').hidden && get('#airs-door-settings').hidden &&
      annotation.hasAttribute('hidden') && !get('#airs-text-metrics').hidden;
    get('#result').textContent = JSON.stringify(out);
  } catch (error) { get('#result').textContent = JSON.stringify({error:String(error)}); }
}

test('AIRS door inspection separates four-camera results from simulation inputs and selected video', {skip:!browser}, () => {
  const result = runWorkbench(doorExercise);
  const initial = {task:'door', camera:'C4', feet:20, sample:'dry', direction:'left', angle:24};
  assert.deepEqual(result.first, initial);
  assert.equal(result.scanning, '正在连接 C4');
  assert.ok(result.fixed);
  assert.deepEqual(result.buttons, ['C4', 'C5', 'C6', 'C7']);
  assert.deepEqual(result.result, ['C7', '左端', '23°', 'E201 · 仿真停机']);
  assert.deepEqual(result.overflow, []);
  assert.ok(result.drawn && result.off && result.reset && result.other);
  assert.deepEqual(result.right, {...initial, camera:'C5', direction:'right'});
  assert.ok(result.atLimit && result.above && result.closed);
  assert.deepEqual(result.custom, {...initial, camera:'C7', feet:45, direction:'right', angle:60});
  assert.deepEqual(result.returned, {task:'truck', camera:'C8', feet:20, sample:'dry'});
  assert.ok(result.clean);
});

async function aissExercise() {
  const get = selector => document.querySelector(selector);
  const wait = ms => new Promise(resolve => setTimeout(resolve, ms));
  const until = async predicate => {
    for (let i = 0; i < 300; i++) { if (predicate()) return; await wait(10); }
    throw Error('AISS timeout ' + predicate + ' ' + get('#aiss-message').textContent);
  };
  const frame = get('#aiss-frame'), value = get('#aiss-value'), boxes = get('#aiss-boxes');
  const connected = () => !frame.hidden && value.textContent !== '—';
  const click = async selector => { get(selector).click(); await until(connected); };
  const choose = async (selector, item) => {
    get(selector).value = item;
    get(selector).dispatchEvent(new Event('change'));
    await until(connected);
  };
  const ids = () => [...get('#aiss-cameras').children].map(b => b.textContent);
  const state = () => get('#aiss-workspace').dataset.state;
  const out = {}, requests = [], streams = [];
  let release, alarm = true, ready = true;
  try {
    const canvas = document.createElement('canvas');
    canvas.width = 320;
    canvas.height = 180;
    const jpeg = canvas.toDataURL('image/jpeg');
    Object.defineProperty(frame, 'src', {set(url) {
      streams.push(url);
      frame.setAttribute('src', jpeg);
    }});
    const original = window.fetch;
    window.fetch = async (url, options) => {
      if (url !== '/api/sim2real/aiss') return original(url, options);
      const {tour, ...request} = JSON.parse(options.body);
      requests.push(request);
      const {task, camera, feet, sample} = request;
      if (camera === 'C21') await new Promise(resolve => { release = resolve; });
      const recognition = {frame:18, value:'读数 ' + camera, detail:'来自识别帧', alarm,
        metrics:[['检测值', '0.35 m']], boxes:[[.1,.2,.3,.4],[.6,.3,.2,.5]]};
      return Response.json({viewId:[task,camera,feet,sample].join('-'), streamReady:ready, frame:20, fps:14.3, recognition});
    };
    await click('a[href="#aiss"]');
    out.first = requests.at(-1);
    out.people = ids();
    out.overflow = window.measureOverflow('aiss');
    out.detected = state() === 'alarm' && boxes.childElementCount === 2 && boxes.firstElementChild.style.left === '10%' &&
      get('#aiss-metrics dd').textContent === '0.35 m' && get('#aiss-result-frame').textContent === '识别帧 18';
    get('[data-aiss-camera="C21"]').click();
    await until(() => !!release);
    out.cleared = frame.hidden && value.textContent === '—' && !boxes.childElementCount && !get('#aiss-metrics dd');
    await click('[data-aiss-task="clearance"]');
    out.short = ids();
    await choose('#aiss-feet', '45');
    release();
    await wait(30);
    out.long = ids();
    out.fresh = value.textContent === '读数 C14' && streams.at(-1).includes('clearance-C14-45-close');
    await click('[data-aiss-target="guide"]');
    await click('[data-aiss-camera="C7"]');
    await choose('#aiss-sample', 'tight');
    out.guide = requests.at(-1);
    await click('[data-aiss-task="lift"]');
    out.lift = requests.at(-1);
    await click('[data-aiss-task="adjacent"]');
    out.adjacent = requests.at(-1);
    await click('[data-aiss-task="locks"]');
    await choose('#aiss-sample', 'four');
    out.locks = requests.at(-1);
    await click('[data-aiss-task="twin"]');
    out.twin = ids();
    await click('[data-aiss-camera="C2"]');
    out.yard = requests.at(-1);
    await click('[data-aiss-task="pickup"]');
    await choose('#aiss-sample', 'outside');
    await click('[data-aiss-camera="C3"]');
    out.pickup = requests.at(-1);
    out.stream = streams.at(-1);
    await click('[data-aiss-task="yard-lcps"]');
    out.yardStart = requests.at(-1);
    out.yardCameras = ids();
    await click('[data-aiss-camera="C6"]');
    await choose('#aiss-sample', 'bay');
    out.yardBay = requests.at(-1);
    await choose('#aiss-sample', 'clear');
    out.yardClear = requests.at(-1);
    await click('[data-aiss-task="ship-lcps"]');
    out.shipStart = requests.at(-1);
    out.shipCameras = ids();
    out.shipView = get('#aiss-heading').textContent.includes('岸桥船扫相机') &&
      get('#aiss-length').hidden && get('#aiss-target').hidden;
    await choose('#aiss-sample', 'bay');
    out.shipBay = requests.at(-1);
    await choose('#aiss-sample', 'clear');
    out.shipClear = requests.at(-1);
    out.shipStream = streams.at(-1);
    out.shipOverflow = window.measureOverflow('aiss');
    get('#aiss-pause').click();
    const count = requests.length;
    await wait(600);
    get('#aiss-overlay').click();
    out.paused = requests.length === count && !frame.hasAttribute('src') && !get('#aiss-still').hidden && boxes.hidden;
    get('#aiss-overlay').click();
    alarm = null;
    await click('#aiss-pause');
    out.unknown = !boxes.hidden && state() === 'unknown';
    alarm = false;
    await until(() => state() === 'clear');
    ready = false;
    await until(() => frame.hidden);
    out.noVideo = value.textContent === '—' && !boxes.childElementCount && state() === 'unknown';
    ready = true;
    await until(connected);
    frame.dispatchEvent(new Event('error'));
    out.disconnected = value.textContent === '—' && frame.hidden && !boxes.childElementCount;
    await until(connected);
    get('a[href="#grab"]').click();
    await until(() => get('#aiss').hidden);
    const last = requests.length;
    await wait(600);
    out.stopped = !frame.hasAttribute('src') && requests.length === last;
    get('#result').textContent = JSON.stringify(out);
  } catch (error) { get('#result').textContent = JSON.stringify({error:String(error)}); }
}

test('AISS switches RTX tasks, keeps camera choices valid and clears readings without video', {skip:!browser}, () => {
  const result = runWorkbench(aissExercise);
  assert.deepEqual(result.first, {task:'people', camera:'C18', feet:20, sample:'walk'});
  assert.deepEqual(result.people, ['C18','C21','C19','C20','C23','C8','C9','C22','C4','C5','C6','C7']);
  assert.deepEqual(result.overflow, []);
  assert.ok(result.detected && result.cleared && result.fresh);
  assert.deepEqual(result.short, ['C15','C16']);
  assert.deepEqual(result.long, ['C14','C17']);
  assert.deepEqual(result.guide, {task:'clearance', camera:'C7', feet:45, sample:'tight'});
  assert.deepEqual(result.lift, {task:'lift', camera:'C14', feet:45, sample:'caught'});
  assert.deepEqual(result.adjacent, {task:'adjacent', camera:'C4', feet:20, sample:'overlap'});
  assert.deepEqual(result.locks, {task:'locks', camera:'C15', feet:20, sample:'four'});
  assert.deepEqual(result.twin, ['C8','C9','C22','C1','C2']);
  assert.deepEqual(result.yard, {task:'twin', camera:'C2', feet:40, sample:'double'});
  assert.deepEqual(result.pickup, {task:'pickup', camera:'C3', feet:40, sample:'outside'});
  assert.match(result.stream, /^\/api\/sim2real\/aiss-stream\?view=pickup-C3-40-outside&/);
  assert.deepEqual(result.yardCameras, ['C1','C2','C4','C5','C6','C7']);
  assert.deepEqual(result.yardStart, {task:'yard-lcps', camera:'C1', feet:20, sample:'row'});
  assert.deepEqual(result.yardBay, {task:'yard-lcps', camera:'C6', feet:20, sample:'bay'});
  assert.deepEqual(result.yardClear, {...result.yardBay, sample:'clear'});
  assert.deepEqual(result.shipCameras, ['STS-104']);
  assert.ok(result.shipView);
  assert.deepEqual(result.shipStart, {task:'ship-lcps', camera:'STS-104', feet:20, sample:'low'});
  assert.deepEqual(result.shipBay, {...result.shipStart, sample:'bay'});
  assert.deepEqual(result.shipClear, {...result.shipStart, sample:'clear'});
  assert.match(result.shipStream, /^\/api\/sim2real\/aiss-stream\?view=ship-lcps-STS-104-20-clear&/);
  assert.deepEqual(result.shipOverflow, []);
  assert.ok(result.paused && result.unknown && result.noVideo && result.disconnected && result.stopped);
});

async function gmssExercise() {
  const get = name => document.getElementById('gmss-' + name);
  const vKey = (extra = {}, target = window) => !target.dispatchEvent(new KeyboardEvent('keydown',
    {code:'KeyV', key:'v', cancelable:true, bubbles:true, ...extra}));
  const wait = ms => new Promise(resolve => setTimeout(resolve, ms));
  const until = async check => {
    for (let i = 0; i < 400; i++) { if (check()) return; await wait(10); }
    throw Error('GMSS timeout ' + check + ' ' + get('message').textContent);
  };
  const frame = get('frame'), overlay = get('annotation'), sample = get('sample');
  const connected = () => !frame.hidden && get('title').textContent !== '等待读数';
  const trigger = (key, value) => {
    if (key !== 'sample') document.querySelector('[data-gmss-' + key + '="' + value + '"]').click();
    else { sample.value = value; sample.dispatchEvent(new Event('change')); }
  };
  const select = async (key, value) => { trigger(key, value); await until(connected); };
  const calls = [], out = {};
  let release, ready = true, reading = true;
  try {
    const canvas = document.createElement('canvas');
    canvas.width = 320;
    canvas.height = 180;
    const jpeg = canvas.toDataURL('image/jpeg');
    Object.defineProperty(frame, 'src', {set(url) {
      out.stream = url;
      frame.setAttribute('src', jpeg);
    }});
    const original = window.fetch;
    window.fetch = async (url, options) => {
      if (url !== '/api/sim2real/gmss') return original(url, options);
      const {tour, ...data} = JSON.parse(options.body);
      calls.push(data);
      const {task, camera, sample, run} = data;
      if (camera === 'C19') await new Promise(resolve => { release = resolve; });
      const r = {frame:19, title:'正在纠偏', detail:'仿真测量', level:'warn', speed:80, travel:3.456,
        offset:73, heading:-.125, vision:71, motors:[75,75,85,85], lasers:[990,996], lines:[[[0,450],[700,800]]]};
      if (task === 'collision') Object.assign(r, {title:'抱闸急停', level:'danger', speed:0, area:'end', kind:'person',
        distance:3.8, zone:3, points:12, boxes:[[480,103,600,470]],
        lines:[[[628,862],[748,206]],[[972,862],[852,206]],[[665,661],[935,661]],[[681,574],[919,574]],[[748,206],[852,206]]]});
      if (task === 'rail') Object.assign(r, {title:'激光信号中断', level:'unknown', speed:0, lasers:[null,920], lines:[]});
      return Response.json({viewId:[task,camera,sample,run,data.view].filter(x=>x !== undefined).join('-'), streamReady:ready, fps:13, frame:20,
        recognition:reading ? r : null});
    };
    document.querySelector('a[href="#gmss"]').click();
    await until(connected);
    out.initial = calls.at(-1);
    out.firstStream = out.stream;
    out.steer = get('metrics').textContent.includes('+73 mm') && get('metrics').textContent.includes('75.0% / 75.0%') &&
      get('gauge').querySelector('i').style.left.startsWith('74.3') && overlay.querySelector('line').x2.baseVal.value === 700;
    out.size = window.measureOverflow('gmss');
    trigger('camera','C19');
    await until(() => !!release);
    out.switching = frame.hidden && !overlay.childElementCount && get('speed').textContent === '—';
    await select('camera','C21');
    release();
    await wait(35);
    out.fresh = out.stream.includes('steer-C21-right');
    await select('view','overview');
    out.overview = calls.at(-1);
    out.steerView = out.stream.includes('steer-C21-right-0-overview') && get('heading').textContent.includes('随车俯视 · 动力房侧') &&
      document.querySelector('[data-gmss-view="overview"]').textContent === '随车俯视' && frame.alt.includes('行驶前方') &&
      !get('source').hidden && get('source').textContent.includes('C21') && !overlay.childElementCount &&
      get('overlay').parentElement.hidden && get('metrics').textContent.includes('+73 mm') &&
      document.querySelector('[data-gmss-view="overview"]').getAttribute('aria-pressed') === 'true';
    await select('sample','left');
    await select('camera','C20');
    out.newSensor = calls.at(-1);
    get('restart').click();
    await until(connected);
    out.overviewRestart = calls.at(-1);
    await select('task','collision');
    await select('sample','sudden');
    out.collisionView = calls.at(-1);
    out.overviewSize = window.measureOverflow('gmss');
    out.endView = get('source').textContent.includes('C18 + L18') && get('heading').textContent.includes('随车俯视 · 电气房侧') &&
      !overlay.childElementCount &&
      overlay.hasAttribute('hidden') && get('title').textContent === '抱闸急停';
    get('pause').click();
    out.pauseView = !vKey() && [...get('views').querySelectorAll('button')].every(button=>button.disabled);
    get('pause').click();
    await until(connected);
    out.shortcut = !vKey({ctrlKey:true}) && !vKey({repeat:true}) && !vKey({},get('overlay')) && vKey();
    await until(connected);
    out.collision = calls.at(-1);
    out.restored = get('source').hidden && !get('overlay').parentElement.hidden && !overlay.hasAttribute('hidden') &&
      document.querySelector('[data-gmss-view="sensor"]').getAttribute('aria-pressed') === 'true';
    out.end = overlay.querySelector('rect').width.baseVal.value === 600 && get('zones').querySelector('[aria-current]').dataset.zone === '3' &&
      get('readout').dataset.level === 'danger' && get('speed').textContent === '0.0%';
    out.ranges = [...overlay.querySelectorAll('text')].filter(el => Number(el.getAttribute('x')) > 1080).map(el => el.textContent);
    out.endSize = window.measureOverflow('gmss');
    await select('camera','C23');
    out.outer = sample.value === 'walk' && sample.options.length === 2;
    await select('camera','C8');
    await select('sample','strip');
    out.strip = calls.at(-1);
    get('pause').click();
    const count = calls.length;
    await wait(500);
    get('overlay').click();
    out.paused = calls.length === count && !get('still').hidden && !frame.hasAttribute('src') && overlay.hasAttribute('hidden');
    get('pause').click();
    await until(connected);
    out.resumed = get('still').hidden && overlay.hasAttribute('hidden');
    await select('view','overview');
    out.side = calls.at(-1);
    await select('view','sensor');
    out.keptOff = !get('overlay').checked && overlay.hasAttribute('hidden');
    await select('view','overview');
    await select('task','rail');
    out.noRailView = get('views').hidden && get('source').hidden && !vKey();
    await select('sample','fault');
    await select('camera','rear');
    get('restart').click();
    await until(connected);
    out.restart = calls.at(-1);
    out.rail = get('gauge').querySelectorAll('i:not([hidden])').length === 1 &&
      get('metrics').textContent.includes('920 mm') && get('readout').dataset.level === 'unknown';
    out.railSize = window.measureOverflow('gmss');
    reading = false;
    await until(() => get('speed').textContent === '—');
    out.missing = !frame.hidden && !get('metrics').textContent.includes('920 mm');
    reading = true;
    await until(connected);
    ready = false;
    await until(() => frame.hidden);
    out.noVideo = !frame.hasAttribute('src') && get('title').textContent === '等待读数';
    ready = true;
    await until(connected);
    await select('task','steer');
    out.back = !get('views').hidden && get('source').hidden && !calls.at(-1).view;
    document.querySelector('a[href="#grab"]').click();
    await until(() => document.getElementById('gmss').hidden);
    const last = calls.length;
    await wait(400);
    out.stopped = !frame.hasAttribute('src') && calls.length === last && !vKey();
  } catch (error) { out.error = String(error); }
  document.getElementById('result').textContent = JSON.stringify(out);
}

test('GMSS switches sensors and forward follow view, preserves the run, drops stale measurements and freezes the local video', {skip:!browser}, () => {
  const result = runWorkbench(gmssExercise);
  assert.deepEqual(result.initial, {task:'steer', camera:'C18', sample:'right', run:0});
  assert.match(result.firstStream, /^\/api\/sim2real\/gmss-stream\?view=steer-C18-right-0&/);
  assert.deepEqual(result.overview, {...result.initial, camera:'C21', view:'overview'});
  assert.deepEqual(result.newSensor, {...result.overview, camera:'C20', sample:'left'});
  assert.deepEqual(result.overviewRestart, {...result.newSensor, run:1});
  assert.deepEqual(result.collision, {task:'collision', camera:'C18', sample:'sudden', run:1});
  assert.deepEqual(result.collisionView, {...result.collision, view:'overview'});
  assert.deepEqual(result.ranges, ['4 m', '5 m', '16 m']);
  assert.deepEqual(result.strip, {...result.collision, camera:'C8', sample:'strip'});
  assert.deepEqual(result.side, {...result.strip, view:'overview'});
  assert.deepEqual(result.restart, {task:'rail', camera:'rear', sample:'fault', run:2});
  for (const key of ['size','endSize','railSize','overviewSize']) assert.deepEqual(result[key], [], key);
  for (const key of ['steer','switching','fresh','steerView','endView','pauseView','shortcut','restored','keptOff','back',
    'end','outer','paused','resumed','rail','noRailView','missing','noVideo','stopped']) {
    assert.ok(result[key], key);
  }
});

async function cpgsExercise() {
  const get = id => document.getElementById('cpgs-' + id);
  const wait = ms => new Promise(resolve => setTimeout(resolve, ms));
  const until = async predicate => {
    for (let i = 0; i < 300; i++) { if (predicate()) return; await wait(10); }
    throw Error('CPGS timeout ' + predicate + ' ' + get('message').textContent);
  };
  const frame = get('frame'), sign = get('sign');
  const vKey = (extra = {}, target = window) => !target.dispatchEvent(new KeyboardEvent('keydown',
    {code:'KeyV', key:'v', cancelable:true, bubbles:true, ...extra}));
  const connected = () => !frame.hidden && !!sign.textContent;
  const button = mode => document.querySelector('[data-cpgs-mode="' + mode + '"]');
  const choose = async (id, value) => {
    get(id).value = value;
    get(id).dispatchEvent(new Event('change'));
    await until(connected);
  };
  const out = {}, requests = [], streams = [];
  let release, ready = true;
  try {
    const canvas = document.createElement('canvas');
    canvas.width = 320;
    canvas.height = 180;
    const jpeg = canvas.toDataURL('image/jpeg');
    Object.defineProperty(frame, 'src', {set(url) {
      streams.push(url);
      frame.setAttribute('src', jpeg);
    }});
    const original = window.fetch;
    const states = {
      idle:['远控作业无关人员禁入','white','off'],
      standby:['远控系统待机请注意安全','white','off'],
      guiding:['6车道XK100后20尺箱引导中','red','green'],
      aligned:['6车道引导到位XK100请勿移动','orange','red'],
      complete:['6车道作业完成XK100请驶离','green','green'],
      fault:['故障暂停作业','red','red'],
    };
    window.fetch = async (url, options) => {
      if (url !== '/api/sim2real/cpgs') return original(url, options);
      const request = JSON.parse(options.body);
      const {tour, ...settings} = request;
      requests.push(settings);
      const {mode, lane, truck, slot, run, camera} = request;
      if (lane === 5) await new Promise(resolve => { release = resolve; });
      const state = mode === 'auto' ? 'guiding' : mode;
      const [text, color, light] = states[state];
      const recognition = {frame:18, text, color, light, state, target:[.1,.3,.9,.3,.9,.6,.1,.6]};
      if (state === 'guiding') Object.assign(recognition, {vehicle:'XK100', longitudinal:-42.1, lateral:2, yaw:0,
        instruction:'后退 42 cm', polygon:[.2,.2,.9,.2,.9,.7,.2,.7], center:[.55,.45]});
      if (camera === 'driver') recognition.frame = 19;
      return Response.json({viewId:[lane,truck,slot,mode,run,camera].join('-'), streamReady:ready, frame:20, fps:14.3, recognition});
    };
    document.querySelector('a[href="#cpgs"]').click();
    await until(connected);
    out.initial = requests.at(-1);
    out.stream = streams.at(-1);
    out.overflow = window.measureOverflow('cpgs');
    out.metrics = ['vehicle','longitudinal','lateral','yaw','instruction','result-frame'].map(k=>get(k).textContent);
    out.overlay = !get('annotation').hasAttribute('hidden') && !get('target').hasAttribute('hidden') &&
      Math.abs(get('center').cx.baseVal.value - 880) < .001 && get('polygon').getAttribute('points').startsWith('320 180');
    const input = document.body.appendChild(document.createElement('input'));
    out.ignored = !vKey({}, input) && ['repeat','ctrlKey','metaKey','altKey','shiftKey','isComposing']
      .every(key => !vKey({[key]:true})) && requests.every(req => req.camera === 'overhead');
    input.remove();
    ready = false;
    out.hotkey = vKey({}, get('lane'));
    out.keptReadings = sign.textContent === states.guiding[0] && get('longitudinal').textContent === '-42.1 cm';
    await until(() => get('result-frame').textContent === '识别帧 19');
    out.warming = frame.hidden && sign.dataset.color === 'red' && get('vehicle').textContent === 'XK100';
    ready = true;
    await until(connected);
    out.driver = requests.at(-1);
    out.driverView = streams.at(-1).includes('-driver&') && get('heading').textContent.includes('司机视角') &&
      get('legend').hidden && !get('driver-note').hidden && get('annotation').hasAttribute('hidden') &&
      get('next-view').textContent === '岸桥俯视';
    out.driverOverflow = window.measureOverflow('cpgs');
    get('camera').click();
    await until(connected);
    out.overhead = streams.at(-1).includes('-overhead&') && get('heading').textContent.includes('岸桥俯视') &&
      !get('legend').hidden && get('driver-note').hidden && !get('annotation').hasAttribute('hidden') &&
      get('next-view').textContent === '司机视角';
    get('lane').value = '5';
    get('lane').dispatchEvent(new Event('change'));
    await until(() => !!release);
    out.cleared = frame.hidden && !sign.textContent && get('vehicle').textContent === '—' &&
      get('annotation').hasAttribute('hidden') && get('light').dataset.light === 'off';
    await choose('lane', '6');
    release();
    await wait(25);
    out.fresh = streams.at(-1).includes('6-Y100-40-auto-0');
    await choose('truck','XK100');
    await choose('slot','rear');
    out.screen = true;
    for (const [mode, [text, color, light]] of Object.entries(states)) {
      button(mode).click();
      await until(connected);
      out.screen &&= button(mode).getAttribute('aria-pressed') === 'true' && sign.textContent === text &&
        sign.dataset.color === color && get('state').dataset.state === mode && get('light').dataset.light === light;
      if (mode === 'aligned') out.noOldValues = get('vehicle').textContent === '—' &&
        get('center').hasAttribute('hidden') && get('polygon').hasAttribute('hidden');
      if (mode === 'guiding') out.lines = [...sign.children].map(s=>s.textContent);
    }
    get('restart').click();
    await until(connected);
    out.restart = requests.at(-1);
    get('pause').click();
    out.pausedKey = !vKey() && get('camera').disabled;
    const count = requests.length;
    await wait(500);
    get('overlay').click();
    out.paused = requests.length === count && !frame.hasAttribute('src') && !get('still').hidden &&
      get('annotation').hasAttribute('hidden');
    get('pause').click();
    await until(connected);
    out.resumed = get('still').hidden && get('annotation').hasAttribute('hidden');
    ready = false;
    await until(() => frame.hidden);
    out.noVideo = !sign.textContent && get('light').dataset.light === 'off';
    ready = true;
    await until(connected);
    frame.dispatchEvent(new Event('error'));
    out.lost = frame.hidden && !sign.textContent;
    await until(connected);
    document.querySelector('a[href="#grab"]').click();
    await until(() => document.getElementById('cpgs').hidden);
    const last = requests.length;
    out.inactive = !vKey();
    await wait(400);
    out.stopped = !frame.hasAttribute('src') && requests.length === last;
    document.getElementById('result').textContent = JSON.stringify(out);
  } catch (error) { document.getElementById('result').textContent = JSON.stringify({error:String(error)}); }
}

test('CPGS displays the live six-state sign, measured pose and camera overlay for the active pass', {skip:!browser}, () => {
  const result = runWorkbench(cpgsExercise);
  assert.deepEqual(result.initial, {lane:2, truck:'Y100', slot:'40', mode:'auto', run:0, camera:'overhead'});
  assert.match(result.stream, /^\/api\/sim2real\/cpgs-stream\?view=2-Y100-40-auto-0-overhead&/);
  assert.deepEqual(result.driver, {...result.initial, camera:'driver'});
  for (const key of ['ignored','hotkey','keptReadings','warming','driverView','overhead','pausedKey','inactive']) {
    assert.ok(result[key], key);
  }
  assert.deepEqual(result.driverOverflow, []);
  assert.deepEqual(result.overflow, []);
  assert.deepEqual(result.metrics, ['XK100','-42.1 cm','+2 cm','0°','后退 42 cm','识别帧 18']);
  assert.deepEqual(result.lines, ['6车道XK100','后20尺箱引导中']);
  for (const key of ['overlay', 'cleared', 'fresh', 'noOldValues', 'screen']) assert.ok(result[key], key);
  assert.deepEqual(result.restart, {lane:6, truck:'XK100', slot:'rear', mode:'fault', run:1, camera:'overhead'});
  for (const key of ['paused', 'resumed', 'noVideo', 'lost', 'stopped']) assert.ok(result[key], key);
});

async function amlsExercise() {
  const get = id => document.getElementById('amls-' + id);
  const wait = ms => new Promise(resolve => setTimeout(resolve, ms));
  const until = async predicate => {
    for (let i = 0; i < 300; i++) { if (predicate()) return; await wait(10); }
    throw Error('AMLS timeout ' + predicate + ' ' + get('message').textContent);
  };
  const frame = get('frame');
  const connected = () => !frame.hidden && !!get('state').textContent;
  const choose = async (key, value) => {
    get(key).value = value;
    get(key).dispatchEvent(new Event('change'));
    await until(connected);
  };
  const click = async (key, value) => {
    document.querySelector('[data-amls-' + key + '="' + value + '"]').click();
    await until(connected);
  };
  const out = {}, requests = [], streams = [];
  let ready = true, fail = false, reading = true, release, delayCamera = false;
  try {
    const canvas = document.createElement('canvas');
    canvas.width = 320;
    canvas.height = 180;
    const jpeg = canvas.toDataURL('image/jpeg');
    Object.defineProperty(frame, 'src', {set(url) {
      streams.push(url);
      frame.setAttribute('src', jpeg);
    }});
    const original = window.fetch;
    window.fetch = async (url, options) => {
      if (url !== '/api/sim2real/amls') return original(url, options);
      const input = JSON.parse(options.body);
      const {tour, ...settings} = input;
      requests.push(settings);
      const {sample, attempts, camera, task} = input;
      if (delayCamera && camera === 'C6') await new Promise(resolve => { release = resolve; });
      if (fail) return Response.json({detail:'视口正在使用'}, {status:409});
      const normal = sample === 'normal';
      const recognition = {frame:34, sourceFrame:31, phase:normal ? '自动对位' : '异常暂停',
        status:normal ? 'running' : attempts === 1 ? 'fault' : 'retry', stage:normal ? 1 : 3,
        detail:normal ? '联动大车、小车与吊具旋转，复核四角偏差' : '压锁头，准备重新着箱',
        reason:normal ? '' : '压锁头', attempt:1, limit:attempts, locked:false, contact:[normal,true,false,true],
        x:15, y:-7.4, yaw:0, gap:530, speed:.35, target:[20,15,-.1], history:['开始定位','地标与吊具已定位'],
        markers:Array.from({length:8}, (_,i) => [i/10,.25]), center:[.5,.6]};
      if (task === 'landing' && normal) Object.assign(recognition, {
        phase:'着箱成功', status:'success', stage:4, detail:'四角接触已确认', contact:[true,true,true,true],
        locked:input.operation === 'pick', gap:0, speed:0,
      });
      if (sample === 'jam') Object.assign(recognition, {
        phase:'重新起升', reason:'导板卡住', detail:'准备重新着箱', speed:-.38,
      });
      return Response.json({viewId:[task,camera,input.run].join('-'), streamReady:ready, frame:35,
        fps:14, recognition:reading ? recognition : null});
    };
    document.querySelector('a[href="#amls"]').click();
    await until(connected);
    out.initial = requests.at(-1);
    out.stream = streams.at(-1);
    out.compact = get('sample').parentElement.hidden && get('sensors').hidden &&
      get('steps').querySelectorAll('li:not([hidden])').length === 2;
    out.planSize = window.measureOverflow('amls');
    out.metrics = ['phase','x','y','yaw','gap','speed','goal-yaw','result-frame'].map(k=>get(k).textContent);
    await click('task','auto');
    out.auto = requests.at(-1);
    out.autoSize = window.measureOverflow('amls');
    out.readings = !get('annotation').hasAttribute('hidden') && !get('sensors').hidden &&
      get('markers').querySelectorAll('rect:not([hidden]),circle:not([hidden])').length === 8 &&
      get('center').getAttribute('transform') === 'translate(800 540)' &&
      get('steps').querySelector('[aria-current="step"]').textContent === '对位' &&
      get('history').firstChild.textContent === '地标与吊具已定位' &&
      get('contact').querySelectorAll('[data-contact="true"]').length === 3;
    get('overlay').click();
    out.hideMarkers = get('annotation').hasAttribute('hidden');
    get('overlay').click();
    await choose('operation','place');
    await choose('tier','4');
    await choose('feet','20');
    await choose('sample','lock');
    out.retry = get('readout').dataset.state === 'retry' && get('attempt').textContent === '尝试 1 / 3';
    await choose('area','internal');
    out.lane = requests.at(-1);
    out.fault = get('readout').dataset.state === 'fault' && get('attempt').textContent === '尝试 1 / 1' &&
      get('tier').disabled && get('tier').value === '1';
    await choose('area','external');
    await choose('attempts','2');
    await click('task','landing');
    out.landing = requests.at(-1);
    out.quad = !get('quad').hidden && get('annotation').hasAttribute('hidden') && get('quad').children.length === 4;
    out.landingSize = window.measureOverflow('amls');
    out.contacts = [...get('contact').children].map(node => node.textContent);
    out.views = [];
    for (const tile of get('quad').children) {
      const grid = get('quad').getBoundingClientRect(), box = tile.getBoundingClientRect();
      const stretches = Math.abs(box.width * 2 - grid.width) < 1 && Math.abs(box.height * 2 - grid.height) < 1;
      const row = Math.round(2 * (box.top - grid.top) / grid.height);
      const col = Math.round(2 * (box.left - grid.left) / grid.width);
      tile.click();
      await until(connected);
      const selected = get('cameras').querySelector('[aria-pressed="true"]');
      out.views.push([row, col, stretches, tile.textContent, requests.at(-1).camera,
        selected.textContent, get('heading').textContent, get('quad').hidden]);
      await click('camera','quad');
    }
    delayCamera = true;
    document.querySelector('[data-amls-camera="C6"]').click();
    await until(() => !!release);
    out.switch = frame.hidden && get('x').textContent === '—' && !get('history').children.length;
    await click('camera','C4');
    release();
    await wait(20);
    out.camera = requests.at(-1);
    out.fresh = get('quad').hidden && streams.at(-1).includes('landing-C4-0') && get('heading').textContent.includes('C4');
    get('restart').click();
    await until(connected);
    out.restart = requests.at(-1);
    await choose('area','yard');
    out.restored = get('tier').value === '4' && !get('tier').disabled && get('attempts').value === '3';
    await choose('sample','jam');
    out.recovery = get('reason').textContent === '导板卡住' && get('speed-title').textContent === '起升速度' &&
      get('speed').textContent === '0.38 m/s';
    await choose('sample','normal');
    out.landed = get('readout').dataset.state === 'success' && get('phase').textContent === '着箱成功' &&
      get('steps').querySelector('[aria-current="step"]').textContent === '复核' &&
      get('contact').querySelectorAll('[data-contact="true"]').length === 4 && get('gap').textContent === '0 mm' &&
      get('locked').textContent === '吊具未闭锁';
    await choose('operation','pick');
    out.locked = get('locked').textContent === '吊具已闭锁';
    await choose('operation','place');
    await choose('sample','skew');
    get('pause').click();
    const count = requests.length;
    await wait(450);
    out.paused = requests.length === count && !get('still').hidden && !frame.hasAttribute('src');
    get('pause').click();
    await until(connected);
    reading = false;
    await until(() => !get('state').textContent);
    out.noReading = !frame.hidden && get('gap').textContent === '—' && !get('history').children.length;
    reading = true;
    await until(connected);
    const streamCount = streams.length;
    ready = false;
    await until(() => get('status').textContent === '等待新帧');
    await wait(350);
    out.hold = !frame.hidden && frame.hasAttribute('src') && get('placeholder').hidden &&
      get('pause').disabled && get('gap').textContent === '—' && !get('history').children.length;
    ready = true;
    await until(connected);
    await wait(1550);
    out.resumeStream = connected() && !get('pause').disabled && streams.length === streamCount;
    fail = true;
    await until(() => get('message').textContent === '视口正在使用');
    out.offline = frame.hidden && !get('state').textContent;
    fail = false;
    await until(connected);
    ready = false;
    await until(() => frame.hidden);
    out.lost = get('x').textContent === '—' && get('pause').disabled;
    ready = true;
    await until(connected);
    await click('task','plan');
    out.cleanPlan = requests.at(-1);
    const vKey = () => !window.dispatchEvent(new KeyboardEvent('keydown', {key:'v', code:'KeyV', cancelable:true}));
    out.inactiveV = !vKey();
    document.querySelector('a[href="#cpgs"]').click();
    await until(() => document.getElementById('amls').hidden);
    const last = requests.length;
    out.activeV = vKey();
    await wait(350);
    out.stopped = !frame.hasAttribute('src') && requests.length === last;
    document.getElementById('result').textContent = JSON.stringify(out);
  } catch (error) { document.getElementById('result').textContent = JSON.stringify({error:String(error)}); }
}

test('AMLS serves three exercises, follows the selected lens and clears readings on stale video', {skip:!browser}, () => {
  const result = runWorkbench(amlsExercise);
  assert.deepEqual(result.initial, {task:'plan', area:'yard', operation:'pick', feet:40, tier:2, sample:'normal',
    attempts:3, run:0, camera:'overview'});
  assert.match(result.stream, /^\/api\/sim2real\/amls-stream\?view=plan-overview-0&/);
  assert.deepEqual(result.auto, {...result.initial, task:'auto', camera:'C3'});
  assert.deepEqual(result.metrics, ['自动对位','+15 mm','-7.4 mm','0°','530 mm','0.35 m/s','-0.1°','C3 识别帧 31']);
  assert.deepEqual(result.lane, {...result.auto, area:'internal', operation:'place', feet:20, tier:1, sample:'lock', attempts:1});
  assert.deepEqual(result.landing, {...result.lane, area:'external', task:'landing', camera:'quad', attempts:2});
  assert.deepEqual(result.contacts, ['C7 · 车头端 接触', 'C6 · 车尾端 未接触', 'C4 · 车头端 未接触', 'C5 · 车尾端 接触']);
  assert.deepEqual(result.views, [
    [0, 0, true, 'C7 · 车头端', 'C7', 'C7', 'RTG220 · C7 · 车头端', true],
    [0, 1, true, 'C6 · 车尾端', 'C6', 'C6', 'RTG220 · C6 · 车尾端', true],
    [1, 0, true, 'C4 · 车头端', 'C4', 'C4', 'RTG220 · C4 · 车头端', true],
    [1, 1, true, 'C5 · 车尾端', 'C5', 'C5', 'RTG220 · C5 · 车尾端', true],
  ]);
  assert.deepEqual(result.camera, {...result.landing, camera:'C4'});
  assert.deepEqual(result.restart, {...result.camera, run:1});
  assert.deepEqual(result.cleanPlan, {...result.initial, run:1, operation:'place', tier:4, feet:20});
  for (const key of ['planSize', 'autoSize', 'landingSize']) assert.deepEqual(result[key], [], key);
  for (const key of ['compact', 'readings', 'hideMarkers', 'retry', 'fault', 'quad', 'switch', 'fresh', 'restored',
                     'recovery','landed','locked','paused','noReading','hold','resumeStream','offline','lost','inactiveV','activeV','stopped']) {
    assert.ok(result[key], key);
  }
});
