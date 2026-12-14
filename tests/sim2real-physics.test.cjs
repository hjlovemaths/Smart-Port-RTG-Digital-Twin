const assert = require('node:assert/strict');
const test = require('node:test');
const { createSimulation, defaults, layout, limits, phases } = require('../omniverse/web/smartport-sim2real-physics.js');

function runCycle(parameters, checkFrame = () => {}) {
  const simulation = createSimulation(parameters);
  let frame = simulation.snapshot();
  while (!frame.complete && frame.time < 240) {
    frame = simulation.step(1 / 30);
    checkFrame(frame);
  }
  assert.ok(frame.complete, `cycle stalled during ${frame.phase}`);
  return frame;
}

function stationaryLoad(parameters, seconds = 6.5) {
  const simulation = createSimulation(parameters);
  let frame = simulation.snapshot();
  while (frame.phase !== 'settle' && frame.time < 150) frame = simulation.step(1 / 120);
  assert.equal(frame.phase, 'settle');
  return simulation.step(seconds);
}

test('automatically picks up from the stack and releases onto the exact truck deck', () => {
  const halfHeight = layout.container.height / 2;
  assert.deepEqual(createSimulation().snapshot().container, { ...layout.pickup, z: layout.pickup.z + halfHeight });
  const visited = new Set();
  const final = runCycle({}, (frame) => {
    visited.add(frame.phase);
    const { anchor, ropeEnd, ropeLength } = frame;
    const measuredLength = Math.hypot(ropeEnd.x - anchor.x, ropeEnd.y - anchor.y, ropeEnd.z - anchor.z);
    assert.ok(Math.abs(measuredLength - ropeLength) < 1e-10);
    if (frame.phase === 'transfer') {
      assert.equal(frame.attached, true);
      assert.equal(frame.container.x, frame.spreader.x);
      assert.equal(frame.container.y, frame.spreader.y);
      assert.ok(frame.container.z - halfHeight > layout.pickup.z);
    }
    if (frame.phase === 'release') assert.ok(frame.container.z - halfHeight >= layout.dropoff.z - 1e-10);
  });
  assert.deepEqual([...visited], Object.keys(phases));
  assert.equal(final.attached, false);
  assert.deepEqual(final.container, { ...layout.dropoff, z: layout.dropoff.z + halfHeight });
  assert.ok(final.time > 25 && final.time < 50);
});

test('axial motion excites two-axis sway that persists and decays while the anchor is stopped', () => {
  const simulation = createSimulation({ windSpeedMps: 0 });
  let frame;
  do { frame = simulation.step(1 / 120); } while (frame.phase !== 'settle' && frame.time < 50);
  assert.equal(frame.phase, 'settle');
  let earlyPeak = 0;
  let latePeak = 0;
  const signsX = new Set();
  const signsY = new Set();
  for (let sample = 1; sample <= 26; sample++) {
    frame = simulation.step(0.25);
    assert.equal(frame.phase, 'settle');
    assert.ok(Math.hypot(frame.velocity.gantry, frame.velocity.trolley) < 1e-8);
    if (sample <= 8) earlyPeak = Math.max(earlyPeak, frame.sway.offset);
    if (sample >= 20) latePeak = Math.max(latePeak, frame.sway.offset);
    signsX.add(Math.sign(frame.sway.x));
    signsY.add(Math.sign(frame.sway.y));
  }
  assert.ok(earlyPeak > 0.5);
  assert.ok(latePeak > 0.05 && latePeak < earlyPeak / 2);
  assert.equal(signsX.size, 2);
  assert.equal(signsY.size, 2);
});

test('wind direction sets the sway bias and heavier boxes deflect less in the same wind', () => {
  const conditions = { ropeDamping: 0.4, windSpeedMps: 25, windDirectionDeg: 90 };
  const light = stationaryLoad({ ...conditions, massKg: limits.massKg.min });
  const heavy = stationaryLoad({ ...conditions, massKg: limits.massKg.max });
  const reverse = stationaryLoad({ ...conditions, massKg: limits.massKg.min, windDirectionDeg: 270 });
  const calm = stationaryLoad({ ...conditions, massKg: limits.massKg.min, windSpeedMps: 0 });
  assert.ok(light.sway.y > heavy.sway.y + 0.5);
  assert.ok(heavy.sway.y > calm.sway.y + 0.15);
  assert.ok(reverse.sway.y < -0.8);
});

test('applies the requested speed caps and travel rope length through the whole cycle', () => {
  const parameters = { gantrySpeedMps: 0.9, trolleySpeedMps: 0.6, hoistSpeedMps: 0.45, ropeLengthM: 9 };
  const peak = { gantry: 0, trolley: 0, hoist: 0 };
  const final = runCycle(parameters, (frame) => {
    for (const axis of Object.keys(peak)) {
      peak[axis] = Math.max(peak[axis], Math.abs(frame.velocity[axis]));
      assert.ok(peak[axis] <= parameters[`${axis}SpeedMps`] + 1e-9);
    }
    if (frame.phase === 'settle') assert.ok(Math.abs(frame.ropeLength - parameters.ropeLengthM) < 0.001);
  });
  for (const axis of Object.keys(peak)) assert.ok(peak[axis] > parameters[`${axis}SpeedMps`] * 0.95);
  assert.ok(Math.abs(final.ropeLength - parameters.ropeLengthM) < 0.001);
  assert.ok(final.time > createSimulation().step(200).time);
});

test('still lands safely using the longest travel rope and the strongest side wind', () => {
  const final = runCycle({ ropeLengthM: limits.ropeLengthM.max, ropeDamping: limits.ropeDamping.min,
    windSpeedMps: limits.windSpeedMps.max, massKg: limits.massKg.min }, (frame) => {
    if (frame.phase === 'dropLower' || frame.phase === 'release') {
      assert.ok(frame.container.z - layout.container.height / 2 >= layout.dropoff.z - 1e-10);
    }
  });
  assert.equal(final.container.z, layout.dropoff.z + layout.container.height / 2);
});

test('fixed integration steps preserve the same trajectory at different frame rates', () => {
  const coarse = createSimulation().step(17);
  const realtime = createSimulation();
  for (let frame = 0; frame < 60 * 17; frame++) realtime.step(1 / 60);
  assert.deepEqual(realtime.snapshot(), coarse);
  assert.throws(() => realtime.step(-1), RangeError);
  assert.throws(() => createSimulation({ massKg: Number.NaN }), RangeError);
  assert.throws(() => createSimulation({ ropeLengthM: defaults.ropeLengthM + 10 }), RangeError);
});
