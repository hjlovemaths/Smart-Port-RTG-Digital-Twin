const assert = require('node:assert/strict');
const fs = require('node:fs');
const test = require('node:test');
const vm = require('node:vm');
const worker = require.resolve('../omniverse/web/smartport-aiv-optimizer.js');
const {run} = require(worker);

function checkPlan({trips, metrics, vehicles}, points) {
  const cars = new Map(), windows = new Map();
  function reserve(key, start, end) {
    if (!windows.has(key)) windows.set(key, []);
    windows.get(key).push([start, end]);
  }
  function checkLeg(path, from, to, first, last, length) {
    assert.deepEqual(path[0], [first, ...points[from]]);
    assert.deepEqual(path.at(-1), [last, ...points[to]]);
    const dir = points[to][0] < points[from][0] ? 'W' : 'E';
    let distance = 0;
    for (let i = 1; i < path.length; i++) {
      const [t0,x0,y0] = path[i-1], [t,x,y] = path[i];
      assert.ok(t > t0 && (x === x0 || y === y0));
      const m = Math.round(Math.abs(x0-x)*1800 + Math.abs(y0-y)*900);
      if (m) assert.equal(m, 6*(t-t0));
      distance += m;
      if (m && (y0 === .26 || y0 === .34)) reserve([dir,x0,y0].join('/'), t0, t0+4);
    }
    assert.equal(distance, length);
  }
  let clock = 0, finish = 0, empty = 0, loaded = 0, wait = 0, queue = 0, urgent = [];
  for (const t of trips) {
    assert.ok(t.start >= clock && t.start >= t.ready);
    clock = t.start;
    assert.ok(t.car >= 1 && t.car <= vehicles);
    const prior = cars.get(t.car);
    assert.equal(t.from, prior ? 'R'+prior.rtg : 'P');
    if (prior) assert.ok(prior.end <= t.start);
    else reserve('parking', t.start, t.start+4);
    cars.set(t.car, t);
    checkLeg(t.emptyPath, t.from, 'S'+t.sts, t.start, t.pick, t.emptyM);
    checkLeg(t.loadedPath, 'S'+t.sts, 'R'+t.rtg, t.loaded, t.drop, t.loadedM);
    reserve('S'+t.sts, t.pick, t.loaded);
    reserve('R'+t.rtg, t.drop, t.end);
    assert.equal(t.loaded - t.pick, t.stsTime);
    assert.equal(t.end - t.drop, t.rtgTime);
    const delay = t.end - t.start - t.stsTime - t.rtgTime - (t.emptyM + t.loadedM)/6;
    assert.equal(delay, t.craneWaitS + t.roadWaitS);
    assert.ok(t.craneWaitS >= 0 && t.roadWaitS >= 0);
    finish = Math.max(finish, t.end);
    empty += t.emptyM;
    loaded += t.loadedM;
    wait += delay;
    queue += t.start - t.ready;
    if (t.urgent) urgent.push(t.end - t.ready);
  }
  for (const [resource, spans] of windows) {
    spans.sort((a,b) => a[0] - b[0]);
    for (let i = 1; i < spans.length; ++i) {
      assert.ok(spans[i][0] >= spans[i-1][1], resource + ' overlap');
    }
  }
  assert.equal(metrics.makespan, finish);
  assert.equal(metrics.throughput, 3600*trips.length/finish);
  assert.equal(metrics.emptyM, empty);
  assert.equal(metrics.loadedM, loaded);
  assert.equal(metrics.waitS, wait);
  assert.equal(metrics.waitS, metrics.craneWaitS + metrics.roadWaitS);
  assert.equal(metrics.queueS, queue);
  assert.equal(metrics.urgentMeanS, urgent.length ? urgent.reduce((a,b) => a+b)/urgent.length : 0);
}

test('100 AIV, 1000 jobs: same releases and workloads, conflict-free book of slots', () => {
  const {fifo, optimized, points} = run();
  assert.equal(Object.keys(points).length, 47);
  const byId = [...optimized.trips].sort((a,b) => a.id - b.id);
  assert.equal(fifo.trips.length, 1000);
  assert.equal(byId.length, 1000);
  fifo.trips.forEach((t,i) => {
    assert.equal(t.id, i+1);
    for (const k of ['id','ready','urgent','sts','rtg','stsTime','rtgTime','loadedM']) {
      assert.equal(t[k], byId[i][k]);
    }
  });
  checkPlan(fifo, points);
  checkPlan(optimized, points);
  for (const k of ['makespan','emptyM','waitS','urgentMeanS']) {
    assert.ok(optimized.metrics[k] < fifo.metrics[k], k);
  }
});

test('one vehicle, many idle vehicles and small batches replay reproducibly', () => {
  for (const options of [{vehicles: 1, orders: 57, seed: 0}, {vehicles: 300, orders: 1, seed: 7},
                         {vehicles: 12, orders: 100, seed: 4294967295}]) {
    const result = run(options);
    assert.deepEqual(run(options), result);
    for (const plan of [result.fifo, result.optimized]) {
      assert.equal(plan.trips.length, options.orders);
      assert.equal(plan.vehicles, options.vehicles);
      checkPlan(plan, result.points);
    }
  }
});

test('worker validates limits, returns an error, then accepts a fresh request', () => {
  let reply;
  const self = {postMessage: result => { reply = result; }};
  vm.runInNewContext(fs.readFileSync(worker, 'utf8'), {self});
  for (const data of [{vehicles: 0}, {vehicles: 301}, {orders: 1.5}, {orders: 10001},
                      {seed: -1}, {seed: 4294967296}, {seed: '1'}, null]) {
    self.onmessage({data});
    assert.ok(reply.error);
  }
  const data = {vehicles: 2, orders: 10, seed: 21};
  self.onmessage({data});
  assert.deepEqual(structuredClone(reply), run(data));
});
