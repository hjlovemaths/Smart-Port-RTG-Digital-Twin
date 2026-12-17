(() => {
  'use strict';
  const get = id => document.getElementById('ys-' + id);
  const set = (id, value) => { get(id).textContent = value; };
  const bay = n => String(n).padStart(3, '0');
  const row = n => 'R' + String(n).padStart(2, '0');
  const key = s => s.bay + '/' + s.row;
  const location = s => bay(s.bay) + ' 贝 · ' + row(s.row);
  const muted = '#9eb7c9', cyan = '#77e7e0', alert = '#ff988c', amber = '#ffcb7b';
  const status = {ok:'四角已识别', offset:'中心偏差超限', missing:'角线不完整', occupied:'已有堆箱'};

  function heightPanel({height:h, target}) {
    const alarms = h.alarms.map(location);
    const blind = h.suspects.map(location);
    get('height-state').dataset.kind = alarms.length ? 'alarm' : blind.length || !h.measured ? 'warn' : '';
    set('height-verdict', alarms.length ? '7 层超高报警 · 仿真已停机' :
      blind.length ? '疑似超高 · 暂停待复核' : h.measured ? '已测范围内未见超高' : '没有有效回波');
    const notes = [];
    if (target) notes.push('演练样本');
    if (alarms.length) notes.push(alarms.join('、') + ' 达到 ' + h.threshold + ' m 阈值');
    if (blind.length) notes.push(blind.join('、') + ' 无回波，场景参考值超限');
    if (!h.stop) notes.push(h.blind ? h.blind + ' 个槽位未测得，需补扫。' : '当前贝和邻贝均已测得。');
    set('height-text', notes.join(' · '));
    set('peak', h.peak ? location(h.peak) + '　' + h.peak.height.toFixed(3) + ' m' : '—');
    set('coverage', h.measured + ' / ' + h.slots.length);
    get('reset').hidden = !h.stop && !target;
    get('challenge').hidden = !get('reset').hidden;
  }

  function cornerPanel(data) {
    const list = get('corner-slot');
    const items = data.corners;
    const fingerprint = items.map(s => key(s) + s.status).join(',');
    if (list.dataset.slots !== fingerprint) {
      list.dataset.slots = fingerprint;
      list.replaceChildren(...items.map(s => new Option(location(s) + '　' + status[s.status], key(s))));
    }
    list.value = data.cornerFocus;
    const s = items.find(v => key(v) === data.cornerFocus);
    const count = s.corners.filter(Boolean).length;
    get('corner-state').dataset.kind = s.status === 'ok' ? '' : s.status === 'offset' ? 'alarm' : 'warn';
    set('corner-verdict', status[s.status]);
    set('corner-text', s.status === 'occupied' ? '首层已占用，请选择空位。' :
      count + ' / 4 个角点 · ' + (s.center ? '中心偏差 ' + s.errorMm.toFixed(1) + ' mm' : '暂不输出着箱中心'));
    for (const [i, name] of ['e', 'n', 'z'].entries()) set('center-' + name, s.center ? s.center[i].toFixed(3) : '—');
    const signed = n => (n > 0 ? '+' : '') + n.toFixed(1);
    set('across', s.offsetMm ? signed(s.offsetMm[0]) : '—');
    set('along', s.offsetMm ? signed(s.offsetMm[1]) : '—');
    set('distance', s.center ? s.errorMm.toFixed(1) : '—');
    set('corner-total', '扫描范围内有 ' + items.filter(i => i.center).length + ' 个箱位检出四角，共 ' +
      items.length + ' 个槽位。');
  }

  function text(ctx, value, x, y, size, color, align='left') {
    ctx.font = '600 ' + size + 'px "Microsoft YaHei UI", sans-serif';
    ctx.textAlign = align;
    ctx.fillStyle = color;
    ctx.fillText(value, x, y);
  }
  function line(ctx, x1, y1, x2, y2, color, width=1) {
    ctx.strokeStyle = color;
    ctx.lineWidth = width;
    ctx.beginPath();
    ctx.moveTo(x1,y1);
    ctx.lineTo(x2,y2);
    ctx.stroke();
  }

  // A measured roof is drawn only when the slot has returns. The slots in
  // other bays remain visible in the grid and participate in the same alarm.
  function profile(ctx, data, detail) {
    const h = data.height;
    const slots = h.slots.filter(s => s.bay === detail);
    const max = Math.max(20, Math.ceil((h.peak?.height || 0) / 5) * 5);
    const y = m => 614 - m * 498 / max;
    const step = 1120 / slots.length;
    ctx.save();
    ctx.fillStyle = '#0a1621';
    ctx.fillRect(0,0,1280,720);
    text(ctx, data.scan.area + ' / ' + bay(detail) + ' 贝　堆高剖面', 54, 60, 30, '#e6f4ff');
    text(ctx, data.target ? '仿真演练  /  七层堆箱' : 'L2 – L5  /  实时回波', 1224, 59, 23, data.target ? amber : muted, 'right');
    for (let i = 0; i <= max; i += 5) {
      line(ctx,96,y(i),1216,y(i),i ? '#243849' : '#678495',i ? 1 : 2);
      text(ctx, i + ' m', 78, y(i)+7, 20, muted, 'right');
    }
    const limit = y(h.threshold);
    ctx.setLineDash([12,8]);
    line(ctx,96,limit,1216,limit,alert,2);
    ctx.setLineDash([]);
    text(ctx, h.threshold + ' m', 81, limit+6, 18, alert,'right');
    slots.forEach((s, i) => {
      const x = 96 + (i+.5)*step, w = Math.min(step*.69,170), top = y(s.height || 0);
      const suspect = h.suspects.some(other => key(other) === key(s));
      const color = s.alarm ? alert : suspect ? amber : s.hits ? cyan : muted;
      if (s.height > 0) {
        const grad = ctx.createLinearGradient(0,top,0,614);
        grad.addColorStop(0, s.alarm ? '#ba4851' : '#217e89');
        grad.addColorStop(1, s.alarm ? '#562a37' : '#153a4f');
        ctx.fillStyle = grad;
        ctx.fillRect(x-w/2, top, w, 614-top);
        for (let j = x-w/2+11; j < x+w/2; j+=12) line(ctx,j,top+3,j,612,'#06152144',3);
        const tier = data.scan.bays.find(b => b.bay === detail).rows[i].tier;
        for (let j=1; j<tier; j++) {
          const seam = y(s.height*j/tier);
          line(ctx,x-w/2,seam,x+w/2,seam,'#0b1924',4);
        }
        line(ctx,x-w/2,top,x+w/2,top,color,4);
      } else {
        ctx.setLineDash(s.hits ? [] : [7,7]);
        line(ctx,x-w/2,608,x+w/2,608,color,4);
        ctx.setLineDash([]);
      }
      const label = suspect ? '待复核' : !s.hits ? '未测得' : s.height ? s.height.toFixed(3) : '空位';
      const labelY = Math.abs(top-17-limit) < 23 ? limit-18 : top-17;
      text(ctx, label, x, labelY, 25, color, 'center');
      text(ctx, row(s.row), x, 655, 23, color, 'center');
      text(ctx, s.alarm ? '超高报警' : s.hits + ' 点', x, 689, 19, s.alarm ? alert : muted,'center');
    });
    ctx.restore();
  }

  // An inspection camera sees the whole footprint from above. All four
  // crops come from this same RTX image. Local +along points right and
  // +across points down. The survey window is independent of the fitted L.
  function corners(ctx, data, frame, quad) {
    const s = data.corners.find(v => key(v) === data.cornerFocus);
    const width = data.groundWidth || 8.5;
    // The original paint is 10 mm above the floor and the optical centre
    // is 4 m above it. Match the projected paint plane when drawing marks.
    const scale = 1280 / width;
    const paintScale = scale * 4 / 3.99;
    const detected = s.corners;
    ctx.save();
    ctx.fillStyle = '#0a1621';
    ctx.fillRect(0,0,1280,720);
    const areas = quad && s.status !== 'occupied' ? [2,0,3,1] : [-1];
    areas.forEach((id,index) => {
      const tile = id >= 0, w = tile ? 636 : 1280, h = tile ? 356 : 720;
      const left = index % 2 * 644, top = Math.floor(index / 2) * 364;
      const dx = tile ? (index%2 ? 3.12 : -3.12) : 0;
      const dy = tile ? (index>1 ? 1.268 : -1.268) : 0;
      const zoom = tile ? 2.08 : 1;
      const u = x => left + w/2 + (x-dx) * paintScale * zoom;
      const v = y => top + h/2 + (y-dy) * paintScale * zoom;
      ctx.save();
      ctx.beginPath();
      ctx.rect(left,top,w,h);
      ctx.clip();
      if (frame) ctx.drawImage(frame,u(0)-640*zoom,v(0)-360*zoom,1280*zoom,720*zoom);
      if (!tile && s.center) {
        ctx.setLineDash([12,7]);
        const [a,b,c,d] = detected.map(k => [u(k.point[1]), v(k.point[0])]);
        line(ctx,...a,...d,'#9bfff5b0',2);
        line(ctx,...b,...c,'#9bfff5b0',2);
        ctx.setLineDash([]);
        const x = u(s.offsetMm[1]/1000), y = v(s.offsetMm[0]/1000);
        line(ctx,x-20,y,x+20,y,cyan,3);
        line(ctx,x,y-20,x,y+20,cyan,3);
      }
      for (const c of tile ? [detected[id]] : detected) {
        if (!c) continue;
        for (const [x1,y1,x2,y2] of c.lines) {
          if (!frame) line(ctx,u(y1),v(x1),u(y2),v(x2),amber,10*zoom);
          line(ctx,u(y1),v(x1),u(y2),v(x2),'#071c25',5);
          line(ctx,u(y1),v(x1),u(y2),v(x2),cyan,2.5);
        }
        ctx.beginPath();
        ctx.arc(u(c.point[1]),v(c.point[0]),tile ? 12 : 8,0,Math.PI*2);
        ctx.lineWidth = 3;
        ctx.strokeStyle = cyan;
        ctx.stroke();
      }
      const title = tile ? ['左上','右上','左下','右下'][index] + '  /  ' +
        (detected[id] ? '已识别' : '未检出') : location(s) + '  /  ' + status[s.status];
      ctx.font = '600 21px "Microsoft YaHei UI", sans-serif';
      ctx.fillStyle = '#07151ddd';
      ctx.fillRect(left+16,top+16,ctx.measureText(title).width+30,44);
      text(ctx,title,left+31,top+46,21,(tile ? detected[id] : s.center) ? cyan : amber);
      ctx.restore();
    });
    ctx.restore();
  }
  window.yardDetection = {heightPanel, cornerPanel, profile, corners};
})();
