(() => {
  'use strict';

  const CAMERA_PRESETS = {
    overview: {yaw: -.98, tilt: .47, zoom: 1},
    side: {yaw: 0, tilt: .14, zoom: 1},
    end: {yaw: -Math.PI / 2, tilt: .14, zoom: 1},
  };
  const COLORS = {
    structure: ['#e68d64', '#bb593e', '#963e35', '#503331'],
    trim: ['#f5b68b', '#cd7754', '#ad543d', '#5b3c31'],
    steel: ['#6f8c9f', '#405567', '#32485a', '#1a2a37'],
    spreader: ['#ffe18f', '#edb659', '#cc8a3d', '#775237'],
    container: ['#63d4ac', '#278e75', '#20715e', '#154e44'],
    white: ['#e1ebeb', '#b8c9ce', '#93aeb7', '#42616c'],
    glass: ['#729aa9', '#385d70', '#2e4b57', '#1c3743'],
    pickup: '#69dce1',
    dropoff: '#ecb76f',
  };
  const CUBE_FACES = [
    [[0, 3, 2, 1], [0, 0, -1], 3],
    [[4, 5, 6, 7], [0, 0, 1], 0],
    [[0, 1, 5, 4], [0, -1, 0], 1],
    [[3, 7, 6, 2], [0, 1, 0], 1],
    [[0, 4, 7, 3], [-1, 0, 0], 2],
    [[1, 2, 6, 5], [1, 0, 0], 2],
  ];
  const CAD_URL = '/static/smartport-sim2real-rtg220.bin';
  const DEPTH_METRES = 80;

  async function loadCad() {
    const response = await fetch(CAD_URL);
    if (!response.ok || !response.body) throw new Error(`CAD HTTP ${response.status}`);
    const stream = response.body.pipeThrough(new DecompressionStream('gzip'));
    const buffer = await new Response(stream).arrayBuffer();
    const decoder = new TextDecoder();
    if (decoder.decode(new Uint8Array(buffer, 0, 8)) !== 'RTG220V1') throw new Error('Invalid RTG CAD');
    const infoLength = new DataView(buffer).getUint32(8, true);
    const info = JSON.parse(decoder.decode(new Uint8Array(buffer, 12, infoLength)));
    const positionOffset = (12 + infoLength + 3) & ~3;
    const indexOffset = (positionOffset + info.positionCount * 2 + 3) & ~3;
    return {info,
      positions: new Int16Array(buffer, positionOffset, info.positionCount),
      indices: new Uint32Array(buffer, indexOffset, info.indexCount)};
  }

  function shaderProgram(gl, vertex, fragment) {
    const program = gl.createProgram();
    for (const [type, source] of [[gl.VERTEX_SHADER, vertex], [gl.FRAGMENT_SHADER, fragment]]) {
      const shader = gl.createShader(type);
      gl.shaderSource(shader, source);
      gl.compileShader(shader);
      if (!gl.getShaderParameter(shader, gl.COMPILE_STATUS)) throw new Error(gl.getShaderInfoLog(shader));
      gl.attachShader(program, shader);
      gl.deleteShader(shader);
    }
    gl.linkProgram(program);
    if (!gl.getProgramParameter(program, gl.LINK_STATUS)) throw new Error(gl.getProgramInfoLog(program));
    return program;
  }

  function clipPoint([x, y, depth], width, height) {
    return [2 * x / width - 1, 1 - 2 * y / height, depth / DEPTH_METRES];
  }

  function projectionMatrix(project, width, height) {
    const origin = clipPoint(project([0, 0, 0]), width, height);
    const columns = [[1, 0, 0], [0, 1, 0], [0, 0, 1]].map(point =>
      [...clipPoint(project(point), width, height).map((component, index) => component - origin[index]), 0]);
    return new Float32Array([...columns.flat(), ...origin, 1]);
  }

  const rgbCache = new Map();

  function rgba(color) {
    if (!rgbCache.has(color)) {
      const channels = color.slice(1).match(/../g).map(channel => parseInt(channel, 16) / 255);
      if (channels.length === 3) channels.push(1);
      rgbCache.set(color, channels);
    }
    return rgbCache.get(color);
  }

  function overlayTriangles(elements, width, height) {
    const vertices = [];

    function triangle(a, b, c, color) {
      for (const point of [a, b, c]) vertices.push(...clipPoint(point, width, height), ...color);
    }

    function stroke(from, to, widthPixels, dash, color) {
      const dx = to[0] - from[0];
      const dy = to[1] - from[1];
      const distance = Math.hypot(dx, dy);
      if (distance < .01) return;
      const nx = -dy * widthPixels / (2 * distance);
      const ny = dx * widthPixels / (2 * distance);
      const at = (s, side) => [from[0] + dx * s + nx * side, from[1] + dy * s + ny * side,
        from[2] + (to[2] - from[2]) * s - .006];
      const drawing = dash[0] || distance;
      const gap = dash[1] || 0;
      for (let start = 0; start < distance; start += drawing + gap) {
        const end = Math.min(1, (start + drawing) / distance);
        const progress = start / distance;
        const a = at(progress, -1);
        const b = at(progress, 1);
        const c = at(end, 1);
        const d = at(end, -1);
        triangle(a, b, c, color);
        triangle(a, c, d, color);
      }
    }

    for (const {path, fill, stroke: color, width: widthPixels, dash} of elements) {
      if (fill) {
        for (let i = 1; i < path.length - 1; i++) triangle(path[0], path[i], path[i + 1], rgba(fill));
      }
      if (color) {
        const edges = path.length > 2 ? path.length : 1;
        for (let i = 0; i < edges; i++) stroke(path[i], path[(i + 1) % path.length], widthPixels, dash, rgba(color));
      }
    }
    return new Float32Array(vertices);
  }

  function createCadRenderer(target, onLost) {
    const surface = document.createElement('canvas');
    const gl = surface.getContext('webgl2', {alpha: true, antialias: true});
    if (!gl) return null;
    surface.addEventListener('webglcontextlost', onLost, {once: true});
    const cad = shaderProgram(gl, `#version 300 es
      layout(location=0) in vec3 positionMM;
      uniform mat4 projection;
      uniform vec3 offsetM;
      out vec3 world;
      void main() {
        world = positionMM * .001 + offsetM;
        gl_Position = projection * vec4(world, 1.0);
      }`, `#version 300 es
      precision highp float;
      in vec3 world;
      uniform vec3 albedo;
      out vec4 color;
      void main() {
        vec3 n = normalize(cross(dFdx(world), dFdy(world)));
        float key = max(0.0, dot(n, normalize(vec3(.35, -.45, .83))));
        color = vec4(albedo * (.56 + .43 * key) + .035, 1.0);
      }`);
    const overlay = shaderProgram(gl, `#version 300 es
      layout(location=0) in vec3 position;
      layout(location=1) in vec4 rgba;
      out vec4 vColor;
      void main() {
        gl_Position = vec4(position, 1.0);
        vColor = rgba;
      }`, `#version 300 es
      precision mediump float;
      in vec4 vColor;
      out vec4 color;
      void main() { color = vColor; }`);
    const projection = gl.getUniformLocation(cad, 'projection');
    const offset = gl.getUniformLocation(cad, 'offsetM');
    const albedo = gl.getUniformLocation(cad, 'albedo');
    const cadVAO = gl.createVertexArray();
    const overlayVAO = gl.createVertexArray();
    const coordinates = gl.createBuffer();
    const triangles = gl.createBuffer();
    const overlayBuffer = gl.createBuffer();
    let batches;
    gl.bindVertexArray(cadVAO);
    gl.bindBuffer(gl.ARRAY_BUFFER, coordinates);
    gl.enableVertexAttribArray(0);
    gl.vertexAttribPointer(0, 3, gl.SHORT, false, 0, 0);
    gl.bindBuffer(gl.ELEMENT_ARRAY_BUFFER, triangles);
    gl.bindVertexArray(overlayVAO);
    gl.bindBuffer(gl.ARRAY_BUFFER, overlayBuffer);
    gl.enableVertexAttribArray(0);
    gl.enableVertexAttribArray(1);
    gl.vertexAttribPointer(0, 3, gl.FLOAT, false, 28, 0);
    gl.vertexAttribPointer(1, 4, gl.FLOAT, false, 28, 12);

    return {
      setModel({info, positions, indices}) {
        batches = info.batches.map(batch => ({...batch, color: batch.color.map(channel => channel / 255)}));
        gl.bindVertexArray(cadVAO);
        gl.bindBuffer(gl.ARRAY_BUFFER, coordinates);
        gl.bufferData(gl.ARRAY_BUFFER, positions, gl.STATIC_DRAW);
        gl.bufferData(gl.ELEMENT_ARRAY_BUFFER, indices, gl.STATIC_DRAW);
      },
      draw(width, height, view, state, elements) {
        if (!batches || gl.isContextLost()) return false;
        if (surface.width !== target.width) surface.width = target.width;
        if (surface.height !== target.height) surface.height = target.height;
        gl.viewport(0, 0, surface.width, surface.height);
        gl.clearColor(0, 0, 0, 0);
        gl.enable(gl.DEPTH_TEST);
        gl.depthFunc(gl.LEQUAL);
        gl.clear(gl.COLOR_BUFFER_BIT | gl.DEPTH_BUFFER_BIT);
        gl.disable(gl.BLEND);
        gl.useProgram(cad);
        gl.bindVertexArray(cadVAO);
        gl.uniformMatrix4fv(projection, false, projectionMatrix(view.project, width, height));
        const {anchor, ropeEnd} = state;
        const translations = {gantry: [anchor.x, 0, 0], trolley: [anchor.x, anchor.y, anchor.z],
          spreader: [ropeEnd.x, ropeEnd.y, ropeEnd.z]};
        for (const batch of batches) {
          gl.uniform3fv(offset, translations[batch.part]);
          gl.uniform3fv(albedo, batch.color);
          gl.drawElements(gl.TRIANGLES, batch.count, gl.UNSIGNED_INT, batch.start * 4);
        }

        gl.useProgram(overlay);
        gl.bindVertexArray(overlayVAO);
        gl.enable(gl.BLEND);
        gl.blendFuncSeparate(gl.SRC_ALPHA, gl.ONE_MINUS_SRC_ALPHA, gl.ONE, gl.ONE_MINUS_SRC_ALPHA);
        gl.bindBuffer(gl.ARRAY_BUFFER, overlayBuffer);
        const vertices = overlayTriangles(elements, width, height);
        gl.bufferData(gl.ARRAY_BUFFER, vertices, gl.STREAM_DRAW);
        gl.drawArrays(gl.TRIANGLES, 0, vertices.length / 7);
        return true;
      },
      renderTo(context, width, height) { context.drawImage(surface, 0, 0, width, height); },
      destroy() {
        surface.removeEventListener('webglcontextlost', onLost);
        for (const buffer of [coordinates, triangles, overlayBuffer]) gl.deleteBuffer(buffer);
        for (const vao of [cadVAO, overlayVAO]) gl.deleteVertexArray(vao);
        for (const program of [cad, overlay]) gl.deleteProgram(program);
      },
    };
  }

  function projection(width, height, camera, layout) {
    const sinYaw = Math.sin(camera.yaw);
    const cosYaw = Math.cos(camera.yaw);
    const sinTilt = Math.sin(camera.tilt);
    const cosTilt = Math.cos(camera.tilt);
    const towardCamera = [-sinYaw * cosTilt, -cosYaw * cosTilt, sinTilt];
    const raw = ([x, y, z]) => [
      x * cosYaw - y * sinYaw,
      -((x * sinYaw + y * cosYaw) * sinTilt + z * cosTilt),
      -x * towardCamera[0] - y * towardCamera[1] - z * towardCamera[2],
    ];
    const {pickup, dropoff, crane} = layout;
    const minX = Math.min(pickup.x, dropoff.x) - crane.length / 2;
    const maxX = Math.max(pickup.x, dropoff.x) + crane.length / 2;
    const halfWidth = crane.width / 2;
    const extent = [];
    for (const x of [minX - 1.8, maxX + 1.8]) {
      for (const y of [-halfWidth - 1.6, halfWidth + 1.6]) {
        extent.push(raw([x, y, 0]), raw([x, y, crane.height + 1.6]));
      }
    }
    const u = extent.map(point => point[0]);
    const v = extent.map(point => point[1]);
    const minU = Math.min(...u);
    const maxU = Math.max(...u);
    const minV = Math.min(...v);
    const maxV = Math.max(...v);
    const scale = Math.min((width * .91) / (maxU - minU), (height * .95) / (maxV - minV)) * camera.zoom;
    return {
      towardCamera,
      project(point) {
        const [u, v, depth] = raw(point);
        return [width / 2 + (u - (minU + maxU) / 2) * scale,
          height / 2 + (v - (minV + maxV) / 2) * scale, depth];
      },
    };
  }

  function makePainter(context, view) {
    const elements = [];

    function polygon(points, fill, stroke = undefined, width = 1, dash = [], layer = 0, depthAnchor) {
      const path = points.map(view.project);
      const depth = depthAnchor ? view.project(depthAnchor)[2] : path.reduce((total, point) => total + point[2], 0) / path.length;
      elements.push({path, fill, stroke, width, dash, layer, depth});
    }

    function line(from, to, color, width = 1, dash = [], layer = 0, depthAnchor) {
      polygon([from, to], undefined, color, width, dash, layer, depthAnchor);
    }

    function box([x, y, z], [length, width, height], palette, edge = '#15293799') {
      const left = x - length / 2;
      const right = x + length / 2;
      const near = y - width / 2;
      const far = y + width / 2;
      const bottom = z - height / 2;
      const top = z + height / 2;
      const corners = [[left, near, bottom], [right, near, bottom], [right, far, bottom], [left, far, bottom],
        [left, near, top], [right, near, top], [right, far, top], [left, far, top]];
      for (const [indices, [nx, ny, nz], shade] of CUBE_FACES) {
        if (nx * view.towardCamera[0] + ny * view.towardCamera[1] + nz * view.towardCamera[2] <= 0) continue;
        polygon(indices.map(index => corners[index]), palette[shade], edge, .55);
      }
    }

    function render(include = () => true) {
      elements.sort((a, b) => a.layer - b.layer || b.depth - a.depth);
      context.lineJoin = 'round';
      context.lineCap = 'round';
      for (const element of elements) {
        if (!include(element)) continue;
        const {path, fill, stroke, width, dash} = element;
        context.beginPath();
        context.moveTo(path[0][0], path[0][1]);
        for (const [x, y] of path.slice(1)) context.lineTo(x, y);
        if (path.length > 2) context.closePath();
        if (fill) {
          context.fillStyle = fill;
          context.fill();
        }
        if (stroke) {
          context.strokeStyle = stroke;
          context.lineWidth = width;
          context.setLineDash(dash);
          context.stroke();
        }
      }
      context.setLineDash([]);
    }

    return {polygon, line, box, render, elements};
  }

  function flatRectangle(x, y, length, width, z = 0) {
    return [[x - length / 2, y - width / 2, z], [x + length / 2, y - width / 2, z],
      [x + length / 2, y + width / 2, z], [x - length / 2, y + width / 2, z]];
  }

  function addYard(painter, layout, state) {
    const {box, line, polygon} = painter;
    const halfSpan = layout.crane.width / 2;
    const centerX = (layout.pickup.x + layout.dropoff.x) / 2;
    const halfYard = Math.abs(layout.pickup.x - layout.dropoff.x) / 2 + layout.crane.length;
    const edge = halfSpan + 4.5;
    polygon(flatRectangle(centerX, 0, halfYard * 2, edge * 2), '#243949', '#527085', 1, [], -5);
    for (let x = -halfYard + 2; x < halfYard; x += 4) {
      line([centerX + x, -edge, 0], [centerX + x, edge, 0], '#4c64734f', .7, [], -4);
    }
    for (let y = -12; y <= 12; y += 4) {
      line([centerX - halfYard, y, 0], [centerX + halfYard, y, 0], '#4c64734f', .7, [], -4);
    }
    for (const side of [-1, 1]) {
      const y = side * halfSpan;
      polygon(flatRectangle(centerX, y, halfYard * 2, 2.8), '#344b58', undefined, 1, [], -4);
      for (const offset of [-1.4, 1.4]) {
        line([centerX - halfYard, y + offset, 0], [centerX + halfYard, y + offset, 0], '#a99561a3', .8, [], -3);
      }
      const lane = side * (halfSpan + 3.1);
      line([centerX - halfYard + .5, lane, 0], [centerX + halfYard - .5, lane, 0], '#69828eac', 1, [9, 9], -3);
      polygon(flatRectangle(state.anchor.x, y, layout.crane.length + .4, 2.35), '#0a172699', undefined, 1, [], -2);
    }

    for (const [slot, color] of [[layout.pickup, COLORS.pickup], [layout.dropoff, COLORS.dropoff]]) {
      const corners = flatRectangle(slot.x, slot.y, layout.container.length + .65, layout.container.width + .65);
      polygon(corners, `${color}1c`, `${color}a0`, 1.15, [5, 4], -2);
      for (const [x, y, z] of corners) {
        line([x, y, z], [x + Math.sign(slot.x - x) * .72, y, z], color, 1.65, [], -1);
        line([x, y, z], [x, y + Math.sign(slot.y - y) * .52, z], color, 1.65, [], -1);
      }
    }

    const {length, width, height} = layout.container;
    polygon(flatRectangle(state.container.x, state.container.y, length, width), '#0a17268a', undefined, 1, [], -1);

    const {pickup, dropoff} = layout;
    const [slate, blue, rust] = [
      ['#7a8e97', '#536a76', '#405967', '#263e48'],
      ['#67889f', '#475f80', '#3d5270', '#293748'],
      ['#b78966', '#886552', '#704d44', '#443a3d'],
    ];
    for (let top = pickup.z; top > .02; top -= height) {
      box([pickup.x, pickup.y, top - height / 2], [length, width, height], top > height ? rust : blue);
    }
    // Keep adjacent stacks clear of both fixed stops and the load's transfer corridor.
    for (const [x, y, tiers] of [[pickup.x - length - .34, pickup.y, 2],
      [pickup.x, pickup.y - width - .6, 1], [pickup.x - length - .34, pickup.y + width + .6, 2],
      [centerX + halfYard - 4, halfSpan - 2.8, 1]]) {
      box([x, y, height / 2], [length, width, height], slate);
      if (tiers > 1) box([x, y, height * 1.5], [length, width, height], blue);
    }

    for (const side of [-1, 1]) {
      const lane = dropoff.y + 2.25 * side;
      line([centerX - halfYard + .5, lane, 0], [centerX + halfYard - .5, lane, 0], '#c9ab74a0', 1, [12, 7], -3);
    }
    addTruck(painter, layout);
  }

  function addWheel(painter, x, y, radius, width) {
    const ring = (atY, r) => Array.from({length: 12}, (_, index) => {
      const angle = Math.PI * index / 6;
      return [x + Math.cos(angle) * r, atY, radius + Math.sin(angle) * r];
    });
    const near = ring(y - width / 2, radius);
    const far = ring(y + width / 2, radius);
    for (let i = 0; i < near.length; i++) {
      const next = (i + 1) % near.length;
      const treadShade = Math.sin((i + .5) * Math.PI / 6) > 0 ? '#2f4350' : '#172935';
      painter.polygon([near[i], near[next], far[next], far[i]], treadShade, '#132530', .55);
    }
    for (const side of [-1, 1]) {
      const outer = y + side * width / 2;
      painter.polygon(side < 0 ? near : far, '#172835', '#39515f', 1);
      painter.polygon(ring(outer + side * .015, radius * .51), '#758b92', '#182d39', .8);
      painter.polygon(ring(outer + side * .025, radius * .23), '#354d5a');
    }
  }

  function addTruck(painter, layout) {
    const {box, polygon} = painter;
    const {x, y, z} = layout.dropoff;
    const {length} = layout.container;
    const cabX = x + length / 2 + 1.85;
    polygon(flatRectangle(x + 1.3, y, length + 3.85, 2.6), '#0a1726a0', undefined, 1, [], -2);
    box([x + .21, y, z - .17], [length + .92, 2.61, .34], COLORS.steel);
    box([cabX - .14, y, .66], [3.02, 2.26, .45], COLORS.steel);
    box([cabX, y, 1.75], [2.45, 2.37, 1.82], COLORS.white);
    box([cabX + 1.218, y, 2.15], [.067, 2.11, .53], COLORS.glass);
    for (const side of [-1, 1]) {
      box([cabX + .34, y + 1.189 * side, 2.15], [1.46, .06, .5], COLORS.glass);
      box([cabX + .93, y + 1.32 * side, 1.96], [.26, .2, .31], COLORS.steel);
      for (const axle of [x - 2.54, x - 1.47, cabX - .68, cabX + .83]) {
        addWheel(painter, axle, y + 1.01 * side, .48, .31);
      }
      box([cabX + 1.26, y + .88 * side, .97], [.13, .33, .2], COLORS.spreader);
    }
    box([cabX + 1.25, y, .76], [.15, 2.41, .26], COLORS.steel);
  }

  function addRTG(painter, layout, anchor) {
    const {box, line} = painter;
    const {width, length, height} = layout.crane;
    const halfSpan = width / 2;
    const stride = length * .38;
    const bridge = height - .72;
    for (const end of [-1, 1]) {
      const x = anchor.x + end * stride;
      for (const side of [-1, 1]) {
        const y = side * halfSpan;
        box([x, y, 1.74], [3.6, 2.08, 1.03], COLORS.steel);
        for (const dx of [-.94, .94]) {
          for (const dy of [-.59, .59]) addWheel(painter, x + dx, y + dy, .88, .74);
        }
        for (let base = 2; base < bridge - .45; base += 3.4) {
          const segment = Math.min(3.4, bridge - .45 - base);
          box([x, y, base + segment / 2], [1.44, 1.5, segment], COLORS.structure, '#523c3165');
        }
        box([x, y, 2.65], [1.65, 1.7, .22], COLORS.trim);
      }
      for (let from = -halfSpan - 1.1; from < halfSpan + 1.1; from += 3.6) {
        const span = Math.min(3.6, halfSpan + 1.1 - from);
        box([x, from + span / 2, bridge], [1.48, span, 1.48], COLORS.structure, '#172c3633');
      }
      box([x, 0, bridge + .79], [.14, width + 2.15, .13], COLORS.steel);
    }

    for (const side of [-1, 1]) {
      const y = halfSpan * side;
      box([anchor.x, y, 3.02], [stride * 2 + 2.05, 1.51, .86], COLORS.structure);
      box([anchor.x, y, bridge], [stride * 2 + 1.35, 1.31, 1.26], COLORS.trim);
    }

    const cabX = anchor.x - stride - 1.14;
    const cabY = -halfSpan + 1.85;
    box([cabX, cabY, 15.85], [2.2, 2.8, .35], COLORS.steel);
    box([cabX, cabY, 16.76], [1.94, 2.49, 1.54], COLORS.steel);
    box([cabX, cabY, 17.61], [2.17, 2.64, .22], COLORS.trim);
    const platformX = anchor.x - stride - 1.15;
    const platformZ = bridge - .32;
    box([platformX, 0, platformZ], [1.12, width + 1.6, .22], COLORS.steel);
    for (let y = -halfSpan; y <= halfSpan + .01; y += width / 8) {
      line([platformX - .5, y, platformZ], [platformX - .5, y, platformZ + 1.05], '#d79446', 1.1);
    }
    line([platformX - .5, -halfSpan, platformZ + 1.05], [platformX - .5, halfSpan, platformZ + 1.05], '#f4b963', 1.25);

    const trolleyZ = anchor.z + (bridge - anchor.z) * .76;
    box([anchor.x, anchor.y, trolleyZ + .92], [stride * 2 + 1.43, 3.27, .42], COLORS.steel);
    box([anchor.x + 1.71, anchor.y + .13, trolleyZ + 1.49], [3.9, 2.88, .89], COLORS.white);
    box([anchor.x - 2.13, anchor.y + .06, trolleyZ + 1.29], [2.17, 2.55, .61], COLORS.white);
    for (const dx of [-2.85, 2.85]) {
      box([anchor.x + dx, anchor.y, trolleyZ - .57], [.63, 2.6, .67], COLORS.steel);
    }
  }

  function addLoad(painter, view, layout, state, cadModel) {
    const {box, line} = painter;
    const {anchor, ropeEnd, spreader, container} = state;
    const {length, width, height} = layout.container;
    box([container.x, container.y, container.z], [length, width, height], COLORS.container);
    const [viewX, viewY] = view.towardCamera;
    const wallY = container.y + Math.sign(viewY) * (width / 2 + .02);
    const wallX = container.x + Math.sign(viewX) * (length / 2 + .02);
    const bottom = container.z - height / 2;
    const top = container.z + height / 2;
    if (Math.abs(viewY) > .07) {
      const longFace = [container.x, wallY, container.z];
      for (let rib = 1; rib < 13; rib++) {
        const x = container.x - length / 2 + length * rib / 13;
        line([x, wallY, bottom + .13], [x, wallY, top - .12], '#0d4d42b8', .8, [], 0, longFace);
      }
    }
    if (Math.abs(viewX) > .07) {
      const shortFace = [wallX, container.y, container.z];
      for (const offset of [-.72, 0, .72]) {
        const y = container.y + offset;
        line([wallX, y, bottom + .16], [wallX, y, top - .16], '#0d4d42', .9, [], 0, shortFace);
      }
    }
    if (state.attached) {
      line([anchor.x, anchor.y, anchor.z - .35], [anchor.x, anchor.y, ropeEnd.z], '#c7e3ef85', .8, [3, 4], .02);
      line([anchor.x, anchor.y, ropeEnd.z], [ropeEnd.x, ropeEnd.y, ropeEnd.z], '#f6c16aaa', 1, [2, 3], .02);
    }

    if (cadModel) {
      for (const [[ax, ay, az], [bx, by, bz]] of cadModel.ropes) {
        line([anchor.x + ax, anchor.y + ay, anchor.z + az],
          [ropeEnd.x + bx, ropeEnd.y + by, ropeEnd.z + bz], '#bfe3ea', 1.05);
      }
      return;
    }
    box([spreader.x, spreader.y, spreader.z],
      [layout.spreader.length, layout.spreader.width, layout.spreader.height], COLORS.spreader);
    for (const end of [-1, 1]) {
      const dx = end * layout.spreader.length * .41;
      for (const side of [-1, 1]) {
        const dy = side * layout.spreader.width * .37;
        box([spreader.x + dx, spreader.y + dy, ropeEnd.z + .09], [.36, .33, .21], COLORS.steel);
        const topPoint = [anchor.x + end * 2.85, anchor.y + side * .91, anchor.z];
        const lowerPoint = [ropeEnd.x + dx, ropeEnd.y + dy, ropeEnd.z + .16];
        // Short projected segments let near and far crane legs occlude the proper cable sections.
        let from = topPoint;
        for (let part = 1; part <= 12; part++) {
          const to = topPoint.map((start, axis) => start + (lowerPoint[axis] - start) * part / 12);
          line(from, to, '#bfe3ea', 1.05);
          from = to;
        }
      }
    }
  }

  function slotLabels(context, project, layout) {
    const labels = [[layout.pickup, '箱垛 A', COLORS.pickup, -1], [layout.dropoff, '集卡 B', COLORS.dropoff, 1]];
    context.font = '600 11px system-ui, sans-serif';
    context.textAlign = 'center';
    context.textBaseline = 'middle';
    for (const [slot, title, color, direction] of labels) {
      const labelY = slot.y + direction * (layout.container.width / 2 + 1.28);
      const [x, y] = project([slot.x, labelY, slot.z + .03]);
      const labelWidth = context.measureText(title).width + 13;
      context.fillStyle = '#0f2332ee';
      context.fillRect(x - labelWidth / 2, y - 10, labelWidth, 20);
      context.fillStyle = color;
      context.fillRect(x - labelWidth / 2, y - 10, 2, 20);
      context.fillText(title, x + 1, y);
    }
  }

  function createRTGView(canvas, layout) {
    const context = canvas.getContext('2d');
    const events = new AbortController();
    let camera = {...CAMERA_PRESETS.overview};
    let state;
    let drag;
    let cadModel;
    let cadRenderer;

    function modelState(model) {
      if (canvas.dataset.model === model) return;
      canvas.dataset.model = model;
      canvas.dispatchEvent(new CustomEvent('sim2realmodelchange', {detail: {model}}));
    }

    async function prepareCad() {
      modelState('loading');
      try {
        cadRenderer = createCadRenderer(canvas, () => {
          cadModel = undefined;
          modelState('unavailable');
          repaint();
        });
        if (!cadRenderer) throw new Error('WebGL 2 unavailable');
        const model = await loadCad();
        if (events.signal.aborted) return false;
        cadRenderer.setModel(model);
        cadModel = model.info;
        repaint();
        return true;
      } catch (error) {
        if (!events.signal.aborted) {
          modelState('unavailable');
          console.warn('Waisi RTG_220 CAD unavailable:', error);
        }
        return false;
      }
    }

    function repaint() {
      const width = canvas.clientWidth;
      const height = canvas.clientHeight;
      if (!context || !state || width < 1 || height < 1) return;
      const ratio = Math.min(window.devicePixelRatio || 1, 2);
      const pixelsWide = Math.round(width * ratio);
      const pixelsHigh = Math.round(height * ratio);
      if (canvas.width !== pixelsWide) canvas.width = pixelsWide;
      if (canvas.height !== pixelsHigh) canvas.height = pixelsHigh;
      context.setTransform(ratio, 0, 0, ratio, 0, 0);
      const background = context.createLinearGradient(0, 0, width * .8, height);
      background.addColorStop(0, '#142835');
      background.addColorStop(.6, '#142537');
      background.addColorStop(1, '#0e1d29');
      context.fillStyle = background;
      context.fillRect(0, 0, width, height);

      const view = projection(width, height, camera, layout);
      const painter = makePainter(context, view);
      addYard(painter, layout, state);
      if (cadModel) {
        addLoad(painter, view, layout, state, cadModel);
        painter.render(element => element.layer < 0);
        if (cadRenderer.draw(width, height, view, state, painter.elements.filter(element => element.layer >= 0))) {
          cadRenderer.renderTo(context, width, height);
          modelState('rtg220');
        }
      } else {
        addRTG(painter, layout, state.anchor);
        addLoad(painter, view, layout, state);
        painter.render();
      }
      slotLabels(context, view.project, layout);
    }

    function setCamera(preset) {
      if (!Object.hasOwn(CAMERA_PRESETS, preset)) return;
      camera = {...CAMERA_PRESETS[preset]};
      repaint();
    }

    function orbit(yaw, tilt) {
      camera.yaw += yaw;
      camera.tilt = Math.max(.07, Math.min(1.26, camera.tilt + tilt));
      repaint();
    }

    function zoom(multiplier) {
      camera.zoom = Math.max(.72, Math.min(2.5, camera.zoom * multiplier));
      repaint();
    }

    const listener = {signal: events.signal};
    canvas.addEventListener('pointerdown', event => {
      if (event.button !== 0 || drag) return;
      canvas.setPointerCapture(event.pointerId);
      drag = {id: event.pointerId, x: event.clientX, y: event.clientY};
    }, listener);
    canvas.addEventListener('pointermove', event => {
      if (drag?.id !== event.pointerId) return;
      orbit((event.clientX - drag.x) * .009, (event.clientY - drag.y) * .008);
      drag.x = event.clientX;
      drag.y = event.clientY;
    }, listener);
    canvas.addEventListener('lostpointercapture', event => {
      if (drag?.id === event.pointerId) drag = undefined;
    }, listener);
    canvas.addEventListener('wheel', event => {
      if (event.ctrlKey || !state) return;
      event.preventDefault();
      zoom(Math.exp(-event.deltaY * (event.deltaMode === 1 ? .032 : .0013)));
    }, {...listener, passive: false});
    canvas.addEventListener('keydown', event => {
      switch (event.key) {
        case 'ArrowLeft': orbit(-.12, 0); break;
        case 'ArrowRight': orbit(.12, 0); break;
        case 'ArrowUp': orbit(0, -.1); break;
        case 'ArrowDown': orbit(0, .1); break;
        case '+': zoom(1.12); break;
        case '-': zoom(1 / 1.12); break;
        case 'Home': setCamera('overview'); break;
        default: return;
      }
      event.preventDefault();
    }, listener);

    const resize = new ResizeObserver(repaint);
    resize.observe(canvas);
    return {
      ready: prepareCad(),
      draw(nextState) {
        state = nextState;
        repaint();
      },
      setCamera,
      resetCamera() { setCamera('overview'); },
      destroy() {
        events.abort();
        resize.disconnect();
        cadRenderer?.destroy();
      },
    };
  }

  window.SmartPortSim2RealView = {createRTGView};
})();
