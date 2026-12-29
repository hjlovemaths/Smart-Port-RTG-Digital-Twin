const assert = require('node:assert/strict');
const fs = require('node:fs');
const vm = require('node:vm');
const test = require('node:test');

function navigation() {
  const listeners = {}, commands = [], timers = [];
  const button = {};
  let now = 0, reply, zoomFromMap, layoutReads = 0;
  const video = {
    videoWidth: 1000, videoHeight: 800, focus() {}, setAttribute() {}, setPointerCapture() {},
    hasPointerCapture: () => false,
    getBoundingClientRect() {
      layoutReads++;
      return {left: 0, top: 0, right: 1000, bottom: 800, width: 1000, height: 800};
    },
  };
  const output = {dataset: {}, removeAttribute() {}};
  const scope = {
    window: {addEventListener: (name, callback) => { listeners[name] = callback; }},
    document: {
      documentElement: {classList: {contains: name => name === 'smartport-video-only'}},
      body: {append() {}}, getElementById: id => id === 'remote-video' ? video : null,
      createElement: () => ({querySelector: selector => selector === 'button' ? button : output}),
    },
    createSceneInspector: (_api, zoom) => { zoomFromMap = zoom; return null; },
    performance: {now: () => now},
    setTimeout: (callback, delay) => { timers.push({callback, delay}); return timers.length; },
    fetch: async (url, options) => {
      assert.equal(url, '/api/smartport-agent/navigate');
      commands.push(JSON.parse(options.body));
      return new Promise(resolve => { reply = () => resolve({ok: true, json: async () => ({distance_m: 60})}); });
    },
  };
  const script = fs.readFileSync('omniverse/web/smartport-touch.js','utf8').replace(/^export /gm,'')+'\n'+
    fs.readFileSync('omniverse/web/smartport-navigation.js', 'utf8').replace(/^import .*$/gm, '');
  vm.runInNewContext(script, scope);
  const pointer = (x, type) => ({pointerId: 1, type, button: 0, clientX: x, clientY: 200, target: {},
    preventDefault() {}, stopImmediatePropagation() {}});
  return {commands, timers, pointer, listeners, button, document:scope.document, get layoutReads() { return layoutReads; },
    zoomFromMap: pixels => zoomFromMap(pixels), setClock: value => { now = value; },
    async replyAt(value) {
      now = value;
      reply();
      await new Promise(setImmediate);
    }};
}

test('port monitor buttons keep their click even when the video is underneath', () => {
  const nav = navigation();
  const press = nav.pointer(200, 'pointerdown');
  press.target.closest = selector => selector.includes('#port-monitor');
  press.preventDefault = () => assert.fail('navigation intercepted a monitor button');
  nav.listeners.pointerdown(press);
  nav.listeners.pointermove(nav.pointer(216));
  nav.listeners.pointerup(nav.pointer(216,'pointerup'));
  assert.equal(nav.commands.length, 0);
  assert.equal(nav.layoutReads, 0);
});

test('focused video gives the open bay inspector first use of arrow keys and Escape', () => {
  const nav=navigation();
  nav.listeners.pointerdown(nav.pointer(200,'pointerdown'));
  const get=nav.document.getElementById;
  nav.document.getElementById=id=>id==='hdt'?{querySelector:()=>({classList:{contains:()=>false}})}:get(id);
  for(const key of ['ArrowLeft','ArrowUp','Escape']) {
    nav.listeners.keydown({key, target:{}, stopImmediatePropagation(){assert.fail('key captured by camera');}});
  }
  assert.equal(nav.commands.length,0);
});

test('map zoom shares the orbit queue without adding another wait or overlapping requests', async () => {
  const nav = navigation();
  nav.listeners.pointerdown(nav.pointer(200));
  nav.listeners.pointermove(nav.pointer(210));
  assert.equal(nav.commands.length, 1);
  nav.listeners.pointermove(nav.pointer(217));
  nav.listeners.pointermove(nav.pointer(225));
  nav.listeners.pointerup(nav.pointer(228, 'pointerup'));
  nav.zoomFromMap(-120);
  assert.equal(nav.commands.length, 1);
  assert.equal(nav.timers.length, 0);
  assert.equal(nav.layoutReads, 1);
  await nav.replyAt(32);
  assert.equal(nav.timers.length, 0);
  assert.deepEqual(nav.commands.map(c => c.orbit_x), [10, 18]);
  assert.equal(nav.commands[1].zoom, 1.2);
  await nav.replyAt(58);
  assert.equal(nav.commands.length, 2);
});

test('queued live camera gestures cannot replace the replay camera', async () => {
  const nav = navigation();
  nav.zoomFromMap(-120);
  nav.button.onclick();
  nav.zoomFromMap(120);
  const get=nav.document.getElementById, hdt={replaying:true};
  nav.document.getElementById=id=>id==='port-monitor'?{hdt}:get(id);
  await nav.replyAt(32);
  assert.equal(nav.commands.length,1);
  hdt.replaying=false;
  nav.zoomFromMap(-80);
  assert.deepEqual(nav.commands[1],{zoom:.8});
});

test('fast replies retain the frame budget and a reset separates earlier and later motion', async () => {
  const nav = navigation();
  nav.listeners.pointerdown(nav.pointer(200));
  nav.listeners.pointermove(nav.pointer(210));
  nav.listeners.pointermove(nav.pointer(220));
  nav.button.onclick();
  nav.listeners.pointermove(nav.pointer(225));
  await nav.replyAt(10);
  assert.equal(nav.commands.length, 1);
  assert.ok(nav.timers[0].delay > 0 && nav.timers[0].delay < 8);
  nav.setClock(17);
  nav.timers.shift().callback();
  assert.deepEqual(nav.commands[1], {action: 'reset'});
  await nav.replyAt(38);
  assert.deepEqual(nav.commands[2], {orbit_x: 5, orbit_y: 0});
  await nav.replyAt(57);
  assert.equal(nav.commands.length, 3);
});
