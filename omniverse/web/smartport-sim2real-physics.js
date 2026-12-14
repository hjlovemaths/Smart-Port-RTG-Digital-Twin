(function (root, factory) {
  const physics = factory();
  if (typeof module === 'object' && module.exports) module.exports = physics;
  else root.SmartPortSim2RealPhysics = physics;
})(globalThis, function () {
  'use strict';

  const GRAVITY = 9.81;
  const AIR_DENSITY = 1.225;
  const DRAG_COEFFICIENT = 1.2;
  const SPREADER_MASS_KG = 5800;
  const TIME_STEP = 1 / 120;
  const AXIS_ACCELERATION = 0.65;
  const HOIST_ACCELERATION = 0.8;
  const LOCK_TIME = 0.7;
  const OBSERVATION_TIME = 7;
  const ALIGNMENT_HEIGHT = 0.14;
  const ALIGNMENT_TOLERANCE = 0.035;
  const CONTACT_TOLERANCE = 0.012;
  const POSITION_TOLERANCE = 0.001;

  const defaults = Object.freeze({
    massKg: 24000,
    ropeLengthM: 10.5,
    ropeDamping: 0.23,
    windSpeedMps: 10,
    windDirectionDeg: 90,
    gantrySpeedMps: 2.3,
    trolleySpeedMps: 2,
    hoistSpeedMps: 1,
  });
  const limits = Object.freeze({
    massKg: Object.freeze({ min: 2500, max: 36000, step: 100 }),
    ropeLengthM: Object.freeze({ min: 6, max: 10.8, step: 0.1 }),
    ropeDamping: Object.freeze({ min: 0.05, max: 0.8, step: 0.01 }),
    windSpeedMps: Object.freeze({ min: 0, max: 25, step: 0.5 }),
    windDirectionDeg: Object.freeze({ min: 0, max: 359, step: 1 }),
    gantrySpeedMps: Object.freeze({ min: 0.2, max: 3, step: 0.1 }),
    trolleySpeedMps: Object.freeze({ min: 0.2, max: 3, step: 0.1 }),
    hoistSpeedMps: Object.freeze({ min: 0.2, max: 1, step: 0.1 }),
  });
  const layout = Object.freeze({
    pickup: Object.freeze({ x: -6, y: -4, z: 5.182 }),
    dropoff: Object.freeze({ x: 6, y: 4, z: 1.2 }),
    anchorHeight: 20.5516,
    container: Object.freeze({ length: 6.058, width: 2.438, height: 2.591 }),
    spreader: Object.freeze({ length: 6.15, width: 2.55, height: 1.8122 }),
    crane: Object.freeze({ width: 24.15, length: 12, height: 22.5 }),
  });
  const phases = Object.freeze({
    pickLower: '下降对位',
    grip: '锁箱',
    pickRaise: '起吊提箱',
    transfer: '带箱行走',
    settle: '停车观摆',
    dropLower: '对位落箱',
    release: '解锁放箱',
    clear: '空吊具回升',
    complete: '循环完成',
  });

  function clamp(value, min, max) {
    return Math.min(max, Math.max(min, value));
  }

  function validate(parameters) {
    const settings = { ...defaults };
    for (const [key, limit] of Object.entries(limits)) {
      if (!Object.hasOwn(parameters, key)) continue;
      const value = parameters[key];
      if (!Number.isFinite(value) || value < limit.min || value > limit.max) {
        throw new RangeError(`${key} must be between ${limit.min} and ${limit.max}`);
      }
      settings[key] = value;
    }
    return settings;
  }

  function axis(position) {
    return { position, velocity: 0, acceleration: 0, angle: 0, angularVelocity: 0 };
  }

  function atTarget(axis, target) {
    return Math.abs(axis.position - target) <= POSITION_TOLERANCE && Math.abs(axis.velocity) < 0.012;
  }

  function toward(axis, target, maxSpeed, maxAcceleration) {
    const distance = target - axis.position;
    // Plan for braking distance and integrate the average velocity over this step.
    const stepSpeed = maxAcceleration * TIME_STEP;
    const previous = axis.velocity;
    const direction = Math.sign(distance);
    const brakingDistance = Math.abs(distance) - direction * previous * TIME_STEP / 2;
    const brakingSpeed = Math.max(0, Math.sqrt(Math.max(0, stepSpeed ** 2 / 4 +
       2 * maxAcceleration * brakingDistance)) - stepSpeed / 2);
    const targetSpeed = direction * Math.min(maxSpeed, brakingSpeed);
    axis.velocity += clamp(targetSpeed - axis.velocity, -stepSpeed, stepSpeed);
    let movement = (previous + axis.velocity) * TIME_STEP / 2;
    if (Math.abs(distance) < POSITION_TOLERANCE && Math.abs(axis.velocity) <= stepSpeed) {
      movement = distance;
      axis.velocity = 0;
    }
    axis.position += movement;
    axis.acceleration = (axis.velocity - previous) / TIME_STEP;
  }

  function createSimulation(parameters = {}) {
    const settings = validate(parameters);
    const x = axis(layout.pickup.x);
    const y = axis(layout.pickup.y);
    const winch = axis(settings.ropeLengthM);
    const windDirection = settings.windDirectionDeg * Math.PI / 180;
    const windX = settings.windSpeedMps * Math.cos(windDirection);
    const windY = settings.windSpeedMps * Math.sin(windDirection);
    let phase = 'pickLower';
    let phaseElapsed = 0;
    let time = 0;
    let remainder = 0;
    let attached = false;
    let parkedAt = layout.pickup;
    let hold;

    function changePhase(next) {
      phase = next;
      phaseElapsed = 0;
    }

    function ropeVector() {
      const length = winch.position;
      return {
        x: length * Math.sin(x.angle) * Math.cos(y.angle),
        y: length * Math.sin(y.angle),
        z: -length * Math.cos(x.angle) * Math.cos(y.angle),
      };
    }

    function windAcceleration(relativeWind, facing, transverse) {
      const area = facing * layout.spreader.height + (attached ? transverse * layout.container.height : 0);
      const mass = SPREADER_MASS_KG + (attached ? settings.massKg : 0);
      return AIR_DENSITY * DRAG_COEFFICIENT * area * relativeWind * Math.abs(relativeWind) / (2 * mass);
    }

    function endpointSpeed(horizontalAxis, offset) {
      return horizontalAxis.velocity + winch.position * horizontalAxis.angularVelocity + winch.velocity * offset / winch.position;
    }

    function alignAxis(horizontalAxis, destination, wind, facing, transverse, maxSpeed) {
      const equilibrium = Math.atan2(windAcceleration(wind, facing, transverse), GRAVITY);
      const anchorTarget = destination - winch.position * Math.sin(equilibrium);
      const sway = winch.position * (horizontalAxis.angle - equilibrium);
      const swaySpeed = winch.position * horizontalAxis.angularVelocity;
      // Anchor feedback damps sway while keeping the settled payload centered on the fixed cell.
      const requestedAcceleration = 0.55 * (anchorTarget - horizontalAxis.position) -
        1.6 * horizontalAxis.velocity + 0.55 * sway + 0.85 * swaySpeed;
      const previous = horizontalAxis.velocity;
      horizontalAxis.velocity = clamp(
        previous + clamp(requestedAcceleration, -AXIS_ACCELERATION, AXIS_ACCELERATION) * TIME_STEP,
        -maxSpeed, maxSpeed,
      );
      horizontalAxis.position += (previous + horizontalAxis.velocity) * TIME_STEP / 2;
      horizontalAxis.acceleration = (horizontalAxis.velocity - previous) / TIME_STEP;
    }

    function advanceSway(horizontalAxis, wind, facing, transverse, offset) {
      const relativeWind = wind - endpointSpeed(horizontalAxis, offset);
      const horizontalAcceleration = windAcceleration(relativeWind, facing, transverse) - horizontalAxis.acceleration;
      const damping = 2 * (settings.ropeDamping + winch.velocity / winch.position);
      const angularAcceleration = (horizontalAcceleration * Math.cos(horizontalAxis.angle) -
        GRAVITY * Math.sin(horizontalAxis.angle)) / winch.position - damping * horizontalAxis.angularVelocity;
      horizontalAxis.angularVelocity += angularAcceleration * TIME_STEP;
      horizontalAxis.angle += horizontalAxis.angularVelocity * TIME_STEP;
    }

    function approachContact(target, offset) {
      const distance = Math.hypot(x.position + offset.x - target.x, y.position + offset.y - target.y);
      const speed = Math.hypot(endpointSpeed(x, offset.x), endpointSpeed(y, offset.y));
      const aligned = distance <= ALIGNMENT_TOLERANCE && speed <= 0.07;
      const contactZ = target.z + layout.container.height + layout.spreader.height;
      const verticalRatio = -offset.z / winch.position;
      const clearance = aligned ? 0 : ALIGNMENT_HEIGHT;
      const targetLength = (layout.anchorHeight - contactZ - clearance) / verticalRatio;
      toward(winch, targetLength, settings.hoistSpeedMps, HOIST_ACCELERATION);
      return aligned && Math.abs(layout.anchorHeight + offset.z - contactZ) <= CONTACT_TOLERANCE &&
        Math.abs(winch.velocity) < 0.025;
    }

    function keepRopeAboveContact(target) {
      const minimumZ = target.z + layout.container.height + layout.spreader.height;
      const contactLength = (layout.anchorHeight - minimumZ) / (Math.cos(x.angle) * Math.cos(y.angle));
      if (winch.position > contactLength) {
        winch.position = contactLength;
        winch.velocity = Math.min(0, winch.velocity);
      }
    }

    function advance() {
      const offset = ropeVector();
      const aligning = phase === 'pickLower' || phase === 'grip' || phase === 'dropLower' || phase === 'release';
      const target = phase === 'pickLower' || phase === 'grip' || phase === 'pickRaise' ? layout.pickup : layout.dropoff;
      if (aligning) {
        alignAxis(x, target.x, windX, layout.spreader.width, layout.container.width, settings.gantrySpeedMps);
        alignAxis(y, target.y, windY, layout.spreader.length, layout.container.length, settings.trolleySpeedMps);
      } else {
        toward(x, hold?.x ?? target.x, settings.gantrySpeedMps, AXIS_ACCELERATION);
        toward(y, hold?.y ?? target.y, settings.trolleySpeedMps, AXIS_ACCELERATION);
      }

      time += TIME_STEP;
      phaseElapsed += TIME_STEP;
      switch (phase) {
        case 'pickLower':
          if (approachContact(layout.pickup, offset)) changePhase('grip');
          break;
        case 'grip':
          if (!approachContact(layout.pickup, offset)) changePhase('pickLower');
          break;
        case 'pickRaise':
          toward(winch, settings.ropeLengthM, settings.hoistSpeedMps, HOIST_ACCELERATION);
          if (atTarget(winch, settings.ropeLengthM)) {
            hold = undefined;
            changePhase('transfer');
          }
          break;
        case 'transfer':
          if (atTarget(x, layout.dropoff.x) && atTarget(y, layout.dropoff.y)) changePhase('settle');
          break;
        case 'settle':
          if (phaseElapsed >= OBSERVATION_TIME) changePhase('dropLower');
          break;
        case 'dropLower':
          if (approachContact(layout.dropoff, offset)) changePhase('release');
          break;
        case 'release':
          if (!approachContact(layout.dropoff, offset)) changePhase('dropLower');
          break;
        case 'clear':
          toward(winch, settings.ropeLengthM, settings.hoistSpeedMps, HOIST_ACCELERATION);
          if (atTarget(winch, settings.ropeLengthM)) changePhase('complete');
          break;
      }

      advanceSway(x, windX, layout.spreader.width, layout.container.width, offset.x);
      advanceSway(y, windY, layout.spreader.length, layout.container.length, offset.y);
      if (aligning) keepRopeAboveContact(target);

      if (phaseElapsed >= LOCK_TIME && phase === 'grip') {
        attached = true;
        hold = { x: x.position, y: y.position };
        changePhase('pickRaise');
      }
      if (phaseElapsed >= LOCK_TIME && phase === 'release') {
        attached = false;
        parkedAt = layout.dropoff;
        hold = { x: x.position, y: y.position };
        changePhase('clear');
      }
    }

    function snapshot() {
      const offset = ropeVector();
      const anchor = { x: x.position, y: y.position, z: layout.anchorHeight };
      const ropeEnd = { x: anchor.x + offset.x, y: anchor.y + offset.y, z: anchor.z + offset.z };
      const spreader = { ...ropeEnd, z: ropeEnd.z - layout.spreader.height / 2 };
      const container = attached
        ? { ...spreader, z: spreader.z - (layout.spreader.height + layout.container.height) / 2 }
        : { ...parkedAt, z: parkedAt.z + layout.container.height / 2 };
      const swayOffset = Math.hypot(offset.x, offset.y);
      return {
        time,
        phase,
        phaseLabel: phases[phase],
        phaseElapsed,
        complete: phase === 'complete',
        attached,
        anchor,
        ropeEnd,
        spreader,
        container,
        ropeLength: winch.position,
        sway: { x: offset.x, y: offset.y, offset: swayOffset, angleDeg: Math.atan2(swayOffset, -offset.z) * 180 / Math.PI },
        velocity: { gantry: x.velocity, trolley: y.velocity, hoist: -winch.velocity },
      };
    }

    function step(seconds) {
      if (!Number.isFinite(seconds) || seconds < 0) throw new RangeError('seconds must be a non-negative finite number');
      remainder += seconds;
      while (remainder + 1e-9 >= TIME_STEP && phase !== 'complete') {
        advance();
        remainder -= TIME_STEP;
      }
      return snapshot();
    }

    return { step, snapshot };
  }

  return Object.freeze({ defaults, limits, layout, phases, createSimulation });
});
