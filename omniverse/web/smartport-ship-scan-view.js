(() => {
  'use strict';

  const clamp = (v, min, max) => Math.min(max, Math.max(min, v));
  const offset = (v, d) => v.map((n, i) => n + d[i]);
  const font = '12px "Segoe UI", "Microsoft YaHei", sans-serif';
  const colors = [
    ['#d87d5f', '#a94f3d', '#74312a'], ['#51a5ad', '#267784', '#154455'],
    ['#afc8ce', '#72929d', '#455d6b'], ['#679dd2', '#356798', '#284266'],
    ['#d8a75a', '#a57133', '#70471f'], ['#64b4a8', '#35897f', '#215452'],
    ['#d36859', '#a64032', '#6b2b2c'], ['#86afcb', '#4c799c', '#2b4b64'],
  ];
  const steel = ['#82aebb', '#426878', '#233e51'];
  const yellow = ['#ffe68b', '#ecac32', '#97641d'];
  const spectrum = Array.from({length: 48}, (_, i) => 'hsl(' + (213 - i * 4.25) + ' 93% 62%)');

  function trace(c, points, fill, stroke, thickness = 1) {
    c.beginPath();
    c.moveTo(...points[0]);
    for (let i = 1; i < points.length; i++) c.lineTo(...points[i]);
    if (fill) {
      c.closePath();
      c.fillStyle = fill;
      c.fill();
    }
    if (stroke) {
      c.strokeStyle = stroke;
      c.lineWidth = thickness;
      c.stroke();
    }
  }

  function background(c, w, h) {
    const g = c.createLinearGradient(0, 0, 0, h);
    g.addColorStop(0, '#0b1726');
    g.addColorStop(.6, '#173a4e');
    g.addColorStop(1, '#071725');
    c.fillStyle = g;
    c.fillRect(0, 0, w, h);
  }

  function grid(c, project, y, z, size, step) {
    for (let i = -size; i <= size; i += step) {
      const color = i === 0 ? '#6ea7be55' : '#6ea7be23';
      trace(c, [project(i, y - size, z), project(i, y + size, z)], null, color, .7);
      trace(c, [project(-size, y + i, z), project(size, y + i, z)], null, color, .7);
    }
  }

  function roof(p, {min: [x, y], max: [X, Y, Z]}) {
    return [p(x, y, Z), p(X, y, Z), p(X, Y, Z), p(x, Y, Z)];
  }

  function block(c, p, min, max, paint, detail, camera) {
    const [x, y, z] = min, [X, Y, Z] = max;
    const side = camera[0] < x ? x : X;
    const end = camera[1] > Y ? Y : y;
    const seam = '#04132288';
    if (camera[0] < x || camera[0] > X) {
      trace(c, [p(side, y, z), p(side, Y, z), p(side, Y, Z), p(side, y, Z)], paint[2], seam, .6);
      if (detail) {
        for (let i = y + .25; i < Y; i += .45)
          trace(c, [p(side, i, z + .1), p(side, i, Z - .1)], null, '#e0f7ff22', .8);
      }
    }
    if (camera[1] < y || camera[1] > Y) {
      trace(c, [p(x, end, z), p(X, end, z), p(X, end, Z), p(x, end, Z)], paint[1], seam, .6);
      if (detail) {
        for (const t of [.1, .34, .5, .66, .9]) {
          const a = x + (X - x) * t;
          trace(c, [p(a, end, z + .13), p(a, end, Z - .13)], null, t === .5 ? seam : '#d4edf65c', .85);
        }
        trace(c, [p(x + .35, end, z + .6), p(X - .35, end, z + .6)], null, '#17213380', .8);
        trace(c, [p(X - .68, end, Z - .38), p(X - .27, end, Z - .38)], null, '#fff3cdaf', 1.5);
      }
    }
    trace(c, roof(p, {min, max}), paint[0], detail ? '#142335bf' : '#a2e2ed52', .7);
    if (!detail) return;
    for (let i = y + .3; i < Y - .15; i += .36)
      trace(c, [p(x + .13, i, Z), p(X - .13, i, Z)], null, '#0d1b3036', .8);
    trace(c, [p(x + .09, y + .1, Z), p(x + .09, Y - .1, Z)], null, '#f0fbff69', .9);
    for (const i of [x + .12, X - .12]) {
      for (const j of [y + .1, Y - .1]) {
        const [a, b] = p(i, j, Z);
        c.fillStyle = '#20313e';
        c.fillRect(a - 1.5, b - 1, 3, 2);
      }
    }
  }

  function bayCenter({scene, settings}) {
    return scene.bays.find(b => b.number === settings.bay)?.y ?? scene.origin[1];
  }

  function paintBox(c, p, box, camera) {
    const hash = Math.imul(box.row * 10000 + box.tier * 100 + box.bay, 0x9e3779b1);
    block(c, p, box.min, box.max, colors[hash >>> 29], true, camera);
  }

  function drawSpreader(c, p, run, frame, camera) {
    const {origin: o, spreader: [x, y, z]} = frame;
    const half = frame.feet === 40 ? 6.096 : 3.029;
    const bottom = z - run.scene.spreaderBelowLock;
    const [width, , height] = run.scene.spreaderSize;
    const top = bottom + height;
    if (run.settings.locked) {
      block(c, p, [x - 1.22, y - half, z - 2.59], [x + 1.22, y + half, z], colors[0], true, camera);
    }
    for (const i of [-1, 1]) {
      block(c, p, [x + i * .78 - .24, y - half, z], [x + i * .78 + .24, y + half, top - .25], yellow, false, camera);
      const end = y + i * (half - .3);
      block(c, p, [x - width / 2, end - .3, bottom], [x + width / 2, end + .3, top], yellow, false, camera);
    }
    block(c, p, [x - 1.1, y - 2.25, z], [x + 1.1, y + 2.25, top], yellow, false, camera);
    block(c, p, [x - .6, y - 1.3, top - .25], [x + .6, y + 1.3, top], steel, false, camera);
    for (const {top: a, bottom: b} of run.scene.hangers) {
      const upper = offset(o, a), lower = [o[0] + b[0], o[1] + b[1], top];
      // Clip the hoist cable just below the lens before perspective division.
      if (upper[2] > camera[2] - .2) {
        const t = (camera[2] - .2 - top) / (upper[2] - top);
        for (let i = 0; i < 3; i++) upper[i] = lower[i] + (upper[i] - lower[i]) * t;
      }
      trace(c, [p(...upper), p(...lower)], null, '#192a39d9', 1.2);
    }
  }

  function drawVision(c, run, frame, w, h) {
    const {scene} = run;
    const camera = offset(frame.origin, scene.cameraOffset);
    const f = Math.min(w / 2, h / (2 * Math.tan(65 * Math.PI / 360)));
    const p = (x, y, z) => [w / 2 + (y - camera[1]) * f / (camera[2] - z),
      h / 2 - (x - camera[0]) * f / (camera[2] - z)];
    c.fillStyle = '#071421';
    c.fillRect(0, 0, w, h);
    c.save();
    c.beginPath();
    const vy = f * Math.tan(65 * Math.PI / 360);
    c.rect(w / 2 - f, h / 2 - vy, f * 2, vy * 2);
    c.clip();
    c.fillStyle = '#25485c';
    c.fillRect(0, 0, w, h);
    const r = scene.beam / 2;
    trace(c, roof(p, {min: [-r, camera[1] - 100], max: [r, camera[1] + 100, 0]}), '#425160');
    for (const o of scene.obstacles) {
      if (o.kind !== 'deck' && o.max[2] < camera[2]) block(c, p, o.min, o.max, steel, false, camera);
    }
    const dist = b => Math.hypot(b.min[0] + b.max[0] - 2 * camera[0], b.min[1] + b.max[1] - 2 * camera[1]);
    const boxes = scene.boxes.slice().sort((a, b) => a.min[2] - b.min[2] || dist(b) - dist(a));
    for (const b of boxes) paintBox(c, p, b, camera);
    const vignette = c.createRadialGradient(w / 2, h / 2, f * .22, w / 2, h / 2, f * 1.25);
    vignette.addColorStop(0, '#ffffff05');
    vignette.addColorStop(1, '#06101bc0');
    c.fillStyle = vignette;
    c.fillRect(0, 0, w, h);
    c.textAlign = 'left';
    c.font = w < 520 ? '10px "Segoe UI", sans-serif' : font;
    const labels = [];
    for (const hit of frame.detections) {
      const box = scene.boxes[hit.index];
      const [, [left, top], [right], [, bottom]] = roof(p, box);
      c.strokeStyle = '#65ff9b';
      c.lineWidth = 1.6;
      c.strokeRect(left, top, right - left, bottom - top);
      const text = box.feet + '′ ' + hit.distance.toFixed(1) + ' m';
      const tw = c.measureText(text).width + 8;
      const u = clamp(left, w / 2 - f, w / 2 + f - tw);
      const v = clamp(top, h / 2 - vy, h / 2 + vy - 16);
      if (labels.some(([x, y]) => Math.abs(u - x) < tw && Math.abs(v - y) < 16)) continue;
      labels.push([u, v, text, tw]);
    }
    drawSpreader(c, p, run, frame, camera);
    for (const [u, v, text, tw] of labels) {
      c.fillStyle = '#062d24ed';
      c.fillRect(u, v, tw, 16);
      c.fillStyle = '#8fffb1';
      c.fillText(text, u + 4, v + 12);
    }
    c.restore();
  }

  window.ShipScanView = class ShipScanView {
    constructor(canvas) {
      this.canvas = canvas;
      this.ctx = canvas.getContext('2d');
      this.layer = document.createElement('canvas');
      this.reset();
      canvas.addEventListener('pointerdown', e => {
        if (this.mode !== 'cloud' || e.button !== 0) return;
        canvas.setPointerCapture(e.pointerId);
        this.drag = e;
        canvas.style.cursor = 'grabbing';
      });
      canvas.addEventListener('pointermove', e => {
        if (!this.drag || this.drag.pointerId !== e.pointerId || this.mode !== 'cloud') return;
        this.yaw += (e.clientX - this.drag.clientX) * .009;
        this.tilt = clamp(this.tilt + (e.clientY - this.drag.clientY) * .008, -.3, 1.55);
        this.drag = e;
        this.redraw();
      });
      canvas.addEventListener('lostpointercapture', () => {
        this.drag = null;
        canvas.style.cursor = this.mode === 'cloud' ? 'grab' : '';
      });
      canvas.addEventListener('wheel', e => {
        if (this.mode !== 'cloud') return;
        e.preventDefault();
        this.zoom = clamp(this.zoom * Math.exp(-e.deltaY * .001), .35, 8);
        this.redraw();
      }, {passive: false});
      canvas.addEventListener('dblclick', () => {
        if (this.mode !== 'cloud') return;
        this.reset();
        this.redraw();
      });
    }

    reset() {
      this.yaw = .53;
      this.tilt = .58;
      this.zoom = 1;
    }

    clear() {
      this.run = this.raster = this.depth = this.drag = null;
      this.layerValid = false;
      this.w = this.canvas.width = this.layer.width = 0;
    }

    redraw() {
      this.layerValid = false;
      this.render(this.run, this.index, this.mode);
    }

    render(run, index, mode) {
      const canvas = this.canvas, c = this.ctx;
      const w = canvas.clientWidth, h = canvas.clientHeight;
      if (!w || !h || !run?.frames?.[index]) return;
      const dpr = Math.min(window.devicePixelRatio || 1, 2);
      if (this.w !== w || this.h !== h || this.dpr !== dpr) {
        canvas.width = this.layer.width = Math.round(w * dpr);
        canvas.height = this.layer.height = Math.round(h * dpr);
        this.w = w;
        this.h = h;
        this.dpr = dpr;
        this.layerValid = false;
      }
      if (mode !== this.mode || this.run !== run) {
        this.layerValid = false;
        if (mode !== 'cloud') this.raster = this.depth = null;
        canvas.style.cursor = mode === 'cloud' ? 'grab' : '';
        canvas.style.touchAction = mode === 'cloud' ? 'none' : '';
      }
      this.mode = mode;
      this.run = run;
      this.index = index;
      c.setTransform(dpr, 0, 0, dpr, 0, 0);
      const frame = run.frames[index];
      if (mode === 'vision') return drawVision(c, run, frame, w, h);
      const layer = this.layer.getContext('2d');
      layer.setTransform(dpr, 0, 0, dpr, 0, 0);
      this.drawCloud(layer);
      this.layerValid = true;
    }

    drawCloud(layer) {
      const {run, index, w, h, ctx: c} = this;
      const y0 = run.targetY ?? bayCenter(run);
      const a = Math.cos(this.yaw), b = Math.sin(this.yaw);
      const s = Math.sin(this.tilt), t = Math.cos(this.tilt);
      const floor = Math.min(0, ...run.scene.obstacles.map(o => Math.floor(o.min[2])));
      const ceiling = Math.max(5, ...run.scene.boxes.map(box => Math.ceil(box.max[2])));
      const scale = Math.min(w / (run.scene.beam + 15), h / 36) * this.zoom;
      const project = (x, y, z) => [w / 2 + scale * (a * x + b * (y - y0)),
        h / 2 + scale * (s * (b * x - a * (y - y0)) - t * (z - (ceiling + floor) / 2))];
      const W = this.layer.width, H = this.layer.height;
      const size = Math.max(1, Math.round(clamp(scale * .11, 1.2, 3) * this.dpr));
      if (!this.palette) {
        // Sample the same CSS colours as the legend, in the browser's native byte order.
        layer.save();
        layer.resetTransform();
        spectrum.forEach((paint, k) => {
          layer.fillStyle = paint;
          layer.fillRect(k, 0, 1, 1);
        });
        layer.restore();
        this.palette = new Uint32Array(layer.getImageData(0, 0, spectrum.length, 1).data.buffer);
      }
      if (!this.raster || this.raster.width !== W || this.raster.height !== H) {
        this.raster = layer.createImageData(W, H);
        this.depth = new Float32Array(W * H);
      }
      const pixels = new Uint32Array(this.raster.data.buffer);
      if (!this.layerValid || index < this.drawn) {
        this.drawn = -1;
        pixels.fill(0);
        this.depth.fill(-Infinity);
      }
      // Preserve the nearest point per pixel across frames, including after a seek.
      for (let i = this.drawn + 1; i <= index; i++) {
        for (const [x, y, z] of run.frames[i].points) {
          const [u, v] = project(x, y, z);
          const x0 = Math.round(u * this.dpr), y0 = Math.round(v * this.dpr);
          if (x0 < 0 || x0 + size > W || y0 < 0 || y0 + size > H) continue;
          const ratio = clamp((z - floor) / (ceiling - floor), 0, 1);
          const color = this.palette[Math.round(ratio * (spectrum.length - 1))];
          const depth = t * (b * x - a * (y - y0)) + s * z;
          for (let dy = 0; dy < size; dy++) {
            const start = (y0 + dy) * W + x0;
            for (let n = start; n < start + size; n++) {
              if (depth <= this.depth[n]) continue;
              this.depth[n] = depth;
              pixels[n] = color;
            }
          }
        }
      }
      if (this.drawn !== index) layer.putImageData(this.raster, 0, 0);
      this.drawn = index;
      background(c, w, h);
      grid(c, project, y0, 0, 70, 5);
      c.drawImage(this.layer, 0, 0, w, h);
      c.font = font;
      c.textAlign = 'left';
      c.fillStyle = '#c8e3ef';
      c.fillText(floor + ' m', 15, h - 17);
      c.fillText(ceiling + ' m', 162, h - 17);
      spectrum.forEach((paint, k) => {
        c.fillStyle = paint;
        c.fillRect(56 + k * 2, h - 24, 2, 6);
      });
    }
  };
})();
