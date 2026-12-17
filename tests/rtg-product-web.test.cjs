const assert = require('node:assert/strict');
const fs = require('node:fs');
const test = require('node:test');
const vm = require('node:vm');

function viewer(id) {
  let now = 1000;
  const elements = {};
  const element = () => ({
    dataset: {}, children: [{}, {}], classList: {add() {}, toggle() {}},
    append() {}, replaceChildren() {}, setAttribute() {}, querySelector: () => ({}),
    addEventListener(name, handler) { this[name] = handler; },
  });
  const document = Object.assign(element(), {
    body: element(), getElementById: key => elements[key] ??= element(), createElement: element,
  });
  const context = vm.createContext({
    document, window: element(), performance: {now: () => now},
    ResizeObserver: class { observe() {} }, requestAnimationFrame() {}, clearTimeout() {}, setTimeout() {},
  });
  vm.runInContext(fs.readFileSync('omniverse/web/smartport-product.js','utf8'), context);
  context.catalogue({regions:[{id:'wheels',name:'大车两端'}],
    devices:['C21','L21'].map(id => ({id, region:'wheels'}))});
  context.select(id);
  return {
    camera: vm.runInContext('camera', context), elements, document,
    wheel(deltaY, elapsed=16) {
      now+=elapsed;
      elements.stage.wheel({target:{closest:()=>null}, deltaY, deltaMode:0, preventDefault() {}});
    },
  };
}

test('zooming out from a device restores the region once and absorbs wheel inertia', () => {
  const {camera, elements, wheel} = viewer('C21');
  elements.solo.onclick();
  wheel(160);
  wheel(160);
  assert.equal(camera.focus, 'C21');
  assert.ok(camera.zoom > .60 && camera.zoom < .65);
  wheel(40);
  assert.equal(camera.focus, 'wheels');
  assert.equal(camera.solo, undefined);
  assert.equal(camera.zoom, 1);
  wheel(120, 150);
  wheel(120, 150);
  assert.equal(camera.zoom, 1);
  wheel(240, 300);
  assert.ok(camera.zoom < 1);
  wheel(240);
  assert.equal(camera.focus, 'wheels');
});

test('buttons and keys stay on a device and reverse wheel input works immediately after return', () => {
  const {camera, elements, document, wheel} = viewer('L21');
  for (let i=0; i<4; i++) elements.minusBtn.onclick();
  document.keydown({key:'-'});
  assert.equal(camera.focus, 'L21');
  wheel(120);
  assert.equal(camera.focus, 'wheels');
  wheel(-120);
  assert.ok(camera.zoom > 1);
});
