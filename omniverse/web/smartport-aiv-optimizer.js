/* IECS planning benchmark. Local discrete events on a stylized port, in metres and seconds. */
'use strict';

const STS_COUNT = 16, RTG_COUNT = 30;
const WIDTH = 1800, HEIGHT = 900, SPEED = 6, HEADWAY = 4;
const MAX_QUAY_WAIT = 120;
const points = {P: [.95, .94]};
for (let i = 0; i < STS_COUNT; ++i) points['S' + (i+1)] = [(5 + 6*i)/100, .10];
for (let i = 0; i < RTG_COUNT; ++i) points['R' + (i+1)] = [(5 + 10*(i%10))/100, (48 + 18*Math.floor(i/10))/100];

function manifest(count, seed) {
  // Generate once. Both policies see each job only after its release event.
  function draw(n) {
    seed = (Math.imul(seed, 1664525) + 1013904223) >>> 0;
    return Math.floor(n * seed / 4294967296);
  }
  let ready = 0;
  return Array.from({length: count}, (_, i) => {
    if (i >= 48) ready += 1 + draw(5);
    return {id: i+1, ready, sts: draw(STS_COUNT)+1, rtg: draw(RTG_COUNT)+1,
      urgent: draw(10) === 0, stsTime: 85 + draw(19), rtgTime: 43 + draw(17)};
  });
}

// Insert into gaps in the calendar. An earlier dispatch may reach a machine later.
function slot(calendar, arrival, duration, book) {
  let left = 0, right = calendar.length;
  while (left < right) {
    const mid = (left + right) >> 1;
    if (calendar[mid][1] <= arrival) left = mid+1;
    else right = mid;
  }
  let at = arrival;
  while (left < calendar.length && calendar[left][0] < at + duration) at = calendar[left++][1];
  if (book) calendar.splice(left, 0, [at, at + duration]);
  return at;
}

function roadNetwork() {
  // Empty and loaded traffic use separate corridors. Same-direction movements
  // reserve a headway at every shared access point, including merges.
  const columns = Array.from(new Set(Object.values(points).map(p => p[0]))).sort((a,b) => a-b);
  const lanes = Array.from({length: 4}, () => new Map(columns.map(x => [x, []])));
  function road(from, to, loaded) {
    const [a,b] = points[from], [c,d] = points[to], y = loaded ? .26 : .34;
    const lane = lanes[(loaded ? 2 : 0) + (a > c ? 1 : 0)];
    const xs = columns.filter(x => Math.min(a,c) <= x && x <= Math.max(a,c));
    if (a > c) xs.reverse();
    const gates = xs.map((x,i) => ({
      x, queue: lane.get(x),
      seconds: Math.round((i ? Math.abs(x-xs[i-1])*WIDTH : Math.abs(y-b)*HEIGHT) / SPEED),
    }));
    const metres = Math.round(Math.abs(a-c)*WIDTH + Math.abs(b-d)*HEIGHT);
    return {gates, metres, y, last: Math.round(Math.abs(y-d)*HEIGHT/SPEED)};
  }
  const back = {}, out = {};
  for (const from of Object.keys(points).filter(key => !key.startsWith('S'))) {
    back[from] = {};
    for (let s = 1; s <= STS_COUNT; ++s) {
      back[from][s] = road(from, 'S'+s, false);
      if (from !== 'P') {
        out[s] ??= {};
        out[s][Number(from.slice(1))] = road('S'+s, from, true);
      }
    }
  }
  return {back, out};
}

function drive(road, time, path) {
  for (const gate of road.gates) {
    time += gate.seconds;
    const enter = slot(gate.queue, time, HEADWAY, !!path);
    if (path) {
      path.push([time, gate.x, road.y]);
      if (enter > time) path.push([enter, gate.x, road.y]);
    }
    time = enter;
  }
  return time + road.last;
}

function simulate(jobs, vehicles, optimized) {
  const {back, out} = roadNetwork();
  const ships = Array.from({length: STS_COUNT+1}, () => []);
  const yards = Array.from({length: RTG_COUNT+1}, () => []);
  const fleet = Array.from({length: vehicles}, (_, i) => ({id: i+1, from: 'P', free: 0}));
  const trips = [];
  let now = 0, parkingExit = 0, released = 0;
  const queues = Array.from({length: STS_COUNT * 2}, () => []);

  function project(car, job, book) {
    const {sts, rtg} = job, {from} = car;
    const empty = back[from][sts], full = out[sts][rtg];
    const emptyPath = book ? [[now, ...points[from]]] : null;
    const onQuay = drive(empty, now, emptyPath);
    const pick = slot(ships[sts], onQuay, job.stsTime, book);
    const loaded = pick + job.stsTime;
    const loadedPath = book ? [[loaded, ...points['S'+sts]]] : null;
    const onYard = drive(full, loaded, loadedPath);
    const drop = slot(yards[rtg], onYard, job.rtgTime, book);
    const end = drop + job.rtgTime;
    const craneWaitS = (pick-onQuay) + (drop-onYard);
    const roadWaitS = (onQuay-now) + (onYard-loaded) - (empty.metres + full.metres)/SPEED;
    if (!book) return {roadWaitS, craneWaitS, emptyS: empty.metres/SPEED, quayWait: pick-onQuay};
    emptyPath.push([onQuay, ...points['S'+sts]]);
    if (pick > onQuay) emptyPath.push([pick, ...points['S'+sts]]);
    loadedPath.push([onYard, ...points['R'+rtg]]);
    if (drop > onYard) loadedPath.push([drop, ...points['R'+rtg]]);
    return {...job, car: car.id, from, start: now, pick, loaded, drop, end,
      emptyPath, loadedPath, emptyM: empty.metres, loadedM: full.metres, roadWaitS, craneWaitS};
  }

  while (trips.length < jobs.length) {
    // Cars at the same position have identical travel costs. Retain the longest-idle one.
    const idle = new Map();
    let nextCar = Infinity, oldest;
    for (const car of fleet) {
      const at = car.from === 'P' ? Math.max(car.free, parkingExit) : car.free;
      if (at > now) nextCar = Math.min(nextCar, at);
      else {
        if (!oldest || oldest.free > car.free) oldest = car;
        if (!idle.has(car.from) || idle.get(car.from).free > car.free) idle.set(car.from, car);
      }
    }
    while (released < jobs.length && jobs[released].ready <= now) {
      const job = jobs[released++];
      if (optimized) queues[2*(job.sts-1) + Number(job.urgent)].push(job);
    }
    const nextRelease = jobs[released]?.ready ?? Infinity;
    if (!oldest || released === trips.length) {
      now = Math.max(oldest ? now : nextCar, released === trips.length ? nextRelease : now);
      continue;
    }
    let car = oldest, job = jobs[trips.length];
    if (optimized) {
      // Rolling horizon: two queue heads per crane, scored against all idle locations.
      // Aging counteracts starvation. Workload attracts cars to busy ship bays.
      let best = Infinity, selected, nextWindow;
      for (const q of queues) {
        if (!q.length) continue;
        // Start longer loaded journeys earlier, so the last box need not
        // span the port after the crane finishes. Limit overtaking by age.
        const tail = t => out[t.sts][t.rtg].metres / SPEED - .3*t.ready;
        const candidate = q.slice(0,6).reduce((a,b) => tail(b) > tail(a) ? b : a);
        const backlog = queues[2*candidate.sts-2].length + queues[2*candidate.sts-1].length;
        for (const v of idle.values()) {
          const p = project(v, candidate, false);
          // Cost in equivalent seconds. Seed each idle crane, then give
          // urgent jobs roughly one lift of priority over ordinary tasks.
          const score = p.emptyS + p.roadWaitS + .85*p.craneWaitS
            - (candidate.urgent ? 100 : 0) - .1*(now-candidate.ready)
            - (ships[candidate.sts].length ? 0 : 200) - .025*(now-v.free) - 10*backlog;
          if (score < best) {
            best = score;
            selected = q;
            car = v;
            job = candidate;
            nextWindow = now + p.quayWait - MAX_QUAY_WAIT;
          }
        }
      }
      // Apply backpressure only after comparing cars. Rejecting close
      // vehicles up front would reward taking a longer route into a queue.
      if (nextWindow > now) {
        now = Math.min(nextCar, nextRelease, nextWindow);
        continue;
      }
      selected.splice(selected.indexOf(job), 1);
    }
    const trip = project(car, job, true);
    trips.push(trip);
    if (car.from === 'P') parkingExit = now + HEADWAY;
    car.free = trip.end;
    car.from = 'R' + job.rtg;
  }
  let makespan = 0, emptyM = 0, loadedM = 0, roadWaitS = 0, craneWaitS = 0, queueS = 0, urgentS = 0, urgent = 0;
  for (const t of trips) {
    makespan = Math.max(makespan, t.end);
    emptyM += t.emptyM;
    loadedM += t.loadedM;
    roadWaitS += t.roadWaitS;
    craneWaitS += t.craneWaitS;
    queueS += t.start - t.ready;
    if (t.urgent) { urgent++; urgentS += t.end - t.ready; }
  }
  const metrics = {makespan, throughput: trips.length*3600/makespan, emptyM, loadedM,
    waitS: roadWaitS + craneWaitS, roadWaitS, craneWaitS, queueS, urgentMeanS: urgent ? urgentS/urgent : 0};
  return {metrics, trips, vehicles};
}

function run({vehicles=100, orders=1000, seed=42} = {}) {
  for (const [label, value, min, max] of [
    ['车辆数', vehicles, 1, 300], ['任务数', orders, 1, 10000], ['随机种子', seed, 0, 4294967295],
  ]) {
    if (!Number.isInteger(value) || value < min || value > max) throw new RangeError(label + '须为 ' + min + ' 至 ' + max + ' 的整数');
  }
  const jobs = manifest(orders, seed);
  return {fifo: simulate(jobs, vehicles, false), optimized: simulate(jobs, vehicles, true), points};
}

if (typeof module !== 'undefined' && module.exports) module.exports = {run};
else self.onmessage = ({data}) => {
  try { self.postMessage(run(data)); }
  catch (error) { self.postMessage({error: error.message}); }
};
