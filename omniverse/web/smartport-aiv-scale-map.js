// Replay the timed waypoints from the IECS dispatch comparison. All geometry
// uses the optimizer's normalized port coordinates, not WebRTC camera space.
(() => {
  'use strict';
  const maps = new WeakMap();
  const palette = {
    '空驶': '#8edaff', '重载': '#28e1b6', '交接': '#ffc463',
    '等待': '#ff817c', '待命': '#8ca1b8'
  };
  const id = n => String(n).padStart(2, '0');
  const clamp = (n, lo, hi) => Math.max(lo, Math.min(hi, n));

  function box(c, x, y, w, h, color, radius = 0) {
    c.fillStyle = color;
    if (!radius) return c.fillRect(x, y, w, h);
    c.beginPath();
    c.roundRect(x, y, w, h, radius);
    c.fill();
  }
  function label(c, x, y, text, size, color, align = 'center') {
    c.fillStyle = color;
    c.font = '600 ' + size + 'px system-ui, "Microsoft YaHei", sans-serif';
    c.textBaseline = 'middle';
    c.textAlign = align;
    c.fillText(text, x, y);
  }
  function line(c, x, y, x1, y1, color, width) {
    c.beginPath();
    c.moveTo(x, y);
    c.lineTo(x1, y1);
    c.strokeStyle = color;
    c.lineWidth = width;
    c.stroke();
  }

  function ship(c, w, h) {
    const water = c.createLinearGradient(0, 0, 0, h * .085);
    water.addColorStop(0, '#07344b');
    water.addColorStop(1, '#11637c');
    box(c, 0, 0, w, h * .085, water);
    // Tapered bow, deck rail, accommodation block and stacks in the holds.
    c.save();
    c.scale(w, h);
    c.beginPath();
    c.moveTo(.021, .012);
    c.lineTo(.924, .012);
    c.quadraticCurveTo(.963, .012, .988, .044);
    c.quadraticCurveTo(.963, .076, .924, .076);
    c.lineTo(.021, .076);
    c.quadraticCurveTo(.005, .046, .021, .012);
    c.fillStyle = '#708d9a';
    c.fill();
    c.restore();
    box(c, w * .024, h * .015, w * .912, h * .057, '#1a3447');
    box(c, w * .027, h * .022, w * .016, h * .044, '#c1d1d8', 1);
    box(c, w * .03, h * .027, w * .007, h * .033, '#495e6e');
    const paint = ['#298896', '#b4634d', '#a67d46', '#517da5', '#b6c1b8'];
    for (let i = 0; i < 45; i++) {
      for (let j = 0; j < 4; j++) {
        box(c, w * (.052 + i * .0195), h * (.019 + j * .013),
          w * .018, h * .011, paint[(i * 3 + j * 2 + (i * j % 3)) % paint.length]);
      }
    }
    box(c, 0, h * .083, w, h * .005, '#8da3a8');
  }

  function baseMap(c, points, w, h, s) {
    box(c, 0, 0, w, h, '#0b1e2c');
    ship(c, w, h);
    const entries = Object.entries(points);
    const quay = entries.filter(([key]) => key.startsWith('S'));
    const yard = entries.filter(([key]) => key.startsWith('R'));
    const font = clamp(w / 82, 8, 13);
    function road(x, y, endX, endY, width) {
      line(c, x, y, endX, endY, '#3f5a6d', width + 1.6);
      line(c, x, y, endX, endY, '#1f3749', width);
      c.setLineDash([5 * s, 6 * s]);
      line(c, x, y, endX, endY, '#547080', 1);
      c.setLineDash([]);
    }
    for (const [, [x, y]] of quay) road(x * w, y * h, x * w, h * .34, 12 * s);
    const lanes = new Map();
    for (const [, [x, y]] of [...yard, ['P', points.P]]) {
      lanes.set(x, Math.max(lanes.get(x) || 0, y));
    }
    for (const [x, y] of lanes) road(x * w, h * .26, x * w, y * h, 12 * s);
    for (const y of [.26, .34]) {
      road(w * .015, y * h, w * .985, y * h, 18 * s);
      const tint = y === .26 ? '#237570' : '#335f7b';
      line(c, w * .015, y * h - 8 * s, w * .985, y * h - 8 * s, tint, 2 * s);
    }
    // STS booms project over the ship. Keep the transfer position clear.
    for (const [key, [x, y]] of quay) {
      const px = x * w;
      box(c, px - 3 * s, h * .028, 6 * s, h * (y + .005), '#81acb8');
      box(c, px - s, h * .034, 2 * s, h * (y - .005), '#31586d');
      for (const rail of [.098, .13]) {
        box(c, px - 9 * s, rail * h, 18 * s, 3 * s, '#96bec7');
      }
      const name = (w > 540 ? 'S' : '') + id(key.slice(1));
      label(c, px + w * .019, h * .169, name, font, '#c9e0ea');
    }
    const colors = ['#335a70', '#275665', '#255363', '#465769', '#4d5361'];
    for (const [key, [x, y]] of yard) {
      const px = x * w, py = y * h;
      for (const side of [-1, 1]) {
        const left = px + w * (side < 0 ? -.043 : .012);
        box(c, left, py - h * .053, w * .031, h * .103, '#132e3d');
        for (let row = 0; row < 6; row++) {
          const tone = colors[(row + Number(key.slice(1)) + side) % colors.length];
          box(c, left + 1, py + h * (row * .016 - .047), w * .031 - 2, h * .0135, tone);
        }
        box(c, px + side * w * .035 - s, py - h * .052, 2 * s, h * .101, '#486877');
      }
      // RTG crossbeam and the two end carriages.
      box(c, px - w * .036, py - h * .005, w * .072, h * .01, '#7796a5');
      for (const sign of [-1, 1]) {
        box(c, px + sign * w * .035 - 2 * s, py - 6 * s, 4 * s, 12 * s, '#90abba');
      }
      const name = 'R' + id(key.slice(1));
      box(c, px - font * 1.32, py + h * .054, font * 2.64, font * 1.3, '#102435', 2);
      label(c, px, py + h * .054 + font * .65, name, font, '#b4cfde');
    }
    box(c, 0, h * .921, w, h * .079, '#091a26');
    const legend = Object.entries(palette);
    const step = Math.min(w * .14, s * 89);
    legend.forEach(([text, color], i) => {
      const x = w * .024 + step * i;
      box(c, x, h * .96 - 3 * s, 11 * s, 6 * s, color, s * 1.5);
      label(c, x + 16 * s, h * .96, text, Math.max(9, font), '#cee0e8', 'left');
    });
  }

  // A cached static layer avoids repainting every container at playback rate.
  function backdrop(canvas, points, w, h, dpr, s) {
    const pw = Math.round(w * dpr), ph = Math.round(h * dpr);
    let map = maps.get(canvas);
    if (!map || map.points !== points || map.layer.width !== pw || map.layer.height !== ph) {
      const layer = document.createElement('canvas');
      layer.width = canvas.width = pw;
      layer.height = canvas.height = ph;
      const c = layer.getContext('2d');
      c.scale(dpr, dpr);
      baseMap(c, points, w, h, s);
      map = {points, layer};
      maps.set(canvas, map);
    }
    return map;
  }

  // Keep per-car timelines so scrubbing backwards and switching policies
  // cost the same as playing forward, independent of the number of old jobs.
  function timelines(map, trips) {
    if (map.trips !== trips) {
      map.trips = trips;
      map.cars = new Map();
      for (const trip of trips) {
        if (!map.cars.has(trip.car)) map.cars.set(trip.car, []);
        map.cars.get(trip.car).push(trip);
      }
    }
    return map.cars;
  }

  function position(queue, t, points) {
    let lo = 0, hi = queue.length;
    while (lo < hi) {
      const mid = (lo + hi) >> 1;
      if (queue[mid].start <= t) lo = mid + 1;
      else hi = mid;
    }
    if (!lo) return {xy: points.P, phase: '待命'};
    const trip = queue[lo - 1];
    if (t >= trip.end) return {xy: points['R' + trip.rtg], phase: '待命'};
    if (t >= trip.drop) return {xy: points['R' + trip.rtg], phase: '交接', trip};
    if (t >= trip.pick && t < trip.loaded) return {xy: points['S' + trip.sts], phase: '交接', trip};
    const empty = t < trip.pick;
    const path = empty ? trip.emptyPath : trip.loadedPath;
    for (let i = 1; i < path.length; i++) {
      const [end, x1, y1] = path[i];
      if (t >= end) continue;
      const [start, x, y] = path[i - 1];
      if (x === x1 && y === y1) return {xy: [x, y], phase: '等待', trip};
      const f = clamp((t - start) / (end - start), 0, 1);
      return {xy: [x + (x1 - x) * f, y + (y1 - y) * f],
        phase: empty ? '空驶' : '重载', angle: Math.atan2(y1 - y, x1 - x), trip};
    }
    return {xy: path.at(-1).slice(1), phase: '等待', trip};
  }

  function route(c, trip, w, h, s) {
    c.lineJoin = 'round';
    for (const [path, color] of [[trip.emptyPath, palette['空驶']], [trip.loadedPath, palette['重载']]]) {
      c.beginPath();
      for (const [, x, y] of path) c.lineTo(x * w, y * h);
      c.strokeStyle = color + '44';
      c.lineWidth = 8 * s;
      c.stroke();
      c.strokeStyle = color;
      c.lineWidth = 2 * s;
      if (path === trip.emptyPath) c.setLineDash([5 * s, 3 * s]);
      c.stroke();
      c.setLineDash([]);
    }
  }

  function vehicle(c, item, s) {
    const {x, y, phase, angle = 0} = item;
    const color = palette[phase];
    c.save();
    c.translate(x, y);
    c.rotate(angle);
    c.scale(s, s);
    box(c, -8, -4.5, 16, 9, '#061924', 2);
    box(c, -7, -3.5, 14, 7, color, 1.5);
    box(c, -5.5, -2.2, 9, 4.4, phase === '空驶' ? '#264b64' : '#11283548', 1);
    box(c, 5, -2, 1, 4, '#eefbff');
    c.restore();
  }

  function highlight(c, item, w, h, s) {
    const {x, y, car, phase} = item;
    const color = palette[phase];
    c.beginPath();
    c.arc(x, y, s * 12, 0, Math.PI * 2);
    c.strokeStyle = '#f7ffff';
    c.lineWidth = 2 * s;
    c.stroke();
    const font = clamp(12 * s, 10, 15);
    const width = font * 8.7, height = font * 1.75;
    const left = clamp(x - width / 2, 3, w - width - 3);
    const top = y - height - 17 * s > 0 ? y - height - 17 * s : y + 17 * s;
    box(c, left, top, width, height, color, 4);
    label(c, left + width / 2, top + height / 2, 'AIV' + String(car).padStart(3, '0') + '  ' + phase,
      font, '#061b28');
  }

  window.drawAivScale = function(canvas, points, trips, time, selectedCar, fleetSize) {
    const w = canvas.clientWidth, h = canvas.clientHeight;
    if (!w || !h) return [];
    const dpr = Math.min(window.devicePixelRatio || 1, 3);
    const s = clamp(Math.min(w / 950, h / 560), .53, 1.6);
    const map = backdrop(canvas, points, w, h, dpr, s);
    const c = canvas.getContext('2d');
    c.setTransform(1, 0, 0, 1, 0, 0);
    c.drawImage(map.layer, 0, 0);
    c.scale(dpr, dpr);
    const groups = new Map();
    const hits = [];
    const queues = timelines(map, trips);
    let selected, parked = Math.max(0, (fleetSize || 0) - queues.size);
    for (const [car, queue] of queues) {
      const state = position(queue, time, points);
      const [x, y] = state.xy;
      const item = {...state, x: x * w, y: y * h, car};
      if (car === Number(selectedCar)) selected = item;
      if (state.xy === points.P) {
        parked++;
        continue;
      }
      const key = Math.round(item.x) + ',' + Math.round(item.y);
      const group = groups.get(key);
      if (!group) groups.set(key, {item, count: 1, waiting: state.phase === '等待'});
      else {
        group.count++;
        group.waiting ||= state.phase === '等待';
        if (state.phase === '交接' || group.item.phase === '待命') group.item = item;
      }
    }
    if (selected?.trip) route(c, selected.trip, w, h, s);
    for (const {item, count, waiting} of groups.values()) {
      const {car, x, y} = item;
      vehicle(c, item, s);
      hits.push({car, x, y});
      if (count > 1) {
        const r = Math.max(6, 8 * s);
        box(c, x, y - r * 2.4, 2 * r, 2 * r, waiting ? palette['等待'] : '#082033', r);
        label(c, x + r, y - r * 1.4, count, r * 1.25, waiting ? '#061b28' : '#e7f4fe');
      }
    }
    const inLot = selected?.xy === points.P || (!selected && selectedCar > 0 && selectedCar <= fleetSize);
    const parking = inLot ? 'AIV' + String(selectedCar).padStart(3, '0') + ' 停车场 ' + parked : '停车场  ' + parked;
    label(c, w * .98, h * .96, parking, clamp(s * 13, 9, 15), inLot ? '#fff' : '#b4cfde', 'right');
    if (selected && !inLot) {
      vehicle(c, selected, s);
      highlight(c, selected, w, h, s);
    }
    return hits;
  };
})();
