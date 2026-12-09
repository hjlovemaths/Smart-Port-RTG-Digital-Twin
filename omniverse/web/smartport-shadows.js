(() => {
  const $ = id => document.getElementById(id);
  const mode = $('shadow-mode');
  const yard = $('shadow-yard');
  const status = $('shadow-status');
  const canvas = $('shadow-plan');
  const types = {sts:'STS 桥吊', rtg:'RTG 场桥', aiv:'AIV', internal_truck:'内集卡', external_truck:'外集卡', support_vehicle:'保障车', vehicle:'车辆'};
  const axis = {gantry:'大车', trolley:'小车', hoist:'起升'};
  let newestRequest = 0;
  let lastPlot;

  function fill(id, records, empty, span) {
    const rows = records.map(values => {
      const row = document.createElement('tr');
      for (const value of values) row.insertCell().textContent = value;
      return row;
    });
    if (!rows.length) {
      const row = document.createElement('tr');
      const cell = row.insertCell();
      cell.colSpan = span;
      cell.textContent = empty;
      rows.push(row);
    }
    $(id).replaceChildren(...rows);
  }

  function draw(area, containers) {
    canvas.width = Math.max(420, canvas.clientWidth);
    canvas.height = 230;
    const ctx = canvas.getContext('2d');
    const bays = (area?.bays || []).filter(bay => bay.corners_m.length === 4);
    const points = bays.flatMap(bay => bay.corners_m);
    if (!points.length) {
      ctx.fillStyle = '#bdd5e3';
      ctx.font = '14px system-ui';
      ctx.fillText('当前箱区没有测绘轮廓', 20, 32);
      return;
    }
    const extent = points.reduce(([minX,minY,maxX,maxY],[x,y]) =>
      [Math.min(x,minX),Math.min(y,minY),Math.max(x,maxX),Math.max(y,maxY)], [Infinity,Infinity,-Infinity,-Infinity]);
    const [minX,minY,maxX,maxY] = extent;
    const scale = Math.min((canvas.width-48)/Math.max(1,maxX-minX), (canvas.height-34)/Math.max(1,maxY-minY));
    const offsetX = (canvas.width-scale*(maxX-minX))/2;
    const offsetY = (canvas.height-scale*(maxY-minY))/2;
    const screen = ([x,y]) => [offsetX+(x-minX)*scale, offsetY+(maxY-y)*scale];
    const occupancy = new Set(containers.flatMap(box => box.size_ft === 40 && box.bay % 2 === 0 ?
      [box.bay-1,box.bay,box.bay+1] : [box.bay]));
    for (const bay of bays) {
      ctx.beginPath();
      const [start,...others] = bay.corners_m.map(screen);
      ctx.moveTo(...start);
      for (const point of others) ctx.lineTo(...point);
      ctx.closePath();
      ctx.fillStyle = occupancy.has(bay.number) ? '#4da4b2' : '#253d4e';
      ctx.fill();
      ctx.strokeStyle = '#84a5b8';
      ctx.stroke();
    }
    ctx.font = '10px system-ui';
    ctx.textAlign = 'center';
    ctx.fillStyle = '#eff7fa';
    for (const bay of bays.filter(bay => bay.number % 4 === 1)) ctx.fillText(bay.number, ...screen(bay.center_m));
  }

  async function load() {
    const request = ++newestRequest;
    const selected = yard.value || '1C';
    let response;
    try {
      response = await fetch(`/api/admin/shadows/${mode.value}?yard=${encodeURIComponent(selected)}`, {cache:'no-store'});
      if (!response.ok) throw new Error(`读取失败（${response.status}）`);
      const data = await response.json();
      if (request !== newestRequest) return;
      const options = data.yards.map(item => new Option(`${item.id} · ${item.container_count} 箱`, item.id, false, item.id === selected));
      yard.replaceChildren(...options);
      const area = data.yards.find(item => item.id === selected);
      if (!area && options.length) return load();
      const time = data.updated_at ? new Date(data.updated_at * 1000).toLocaleString() : '等待数据';
      status.textContent = `全港 ${data.container_count} 箱 · 版本 ${data.revision} · ${time}`;
      lastPlot = [area, data.containers];
      draw(...lastPlot);
      fill('shadow-containers', data.containers.sort((a,b) => a.bay-b.bay || a.row-b.row || a.tier-b.tier)
        .map(box => [box.container_no || box.id, String(box.bay).padStart(3,'0'), box.row, box.tier, `${box.size_ft} 尺`]), '当前箱区无库存记录', 5);
      fill('shadow-devices', data.devices.map(device => [device.name || device.id,
        types[device.vehicle_type || device.category] || '设备',
        device.position_m?.map(x => x.toFixed(2)).join(' / ') || '—',
        Object.entries(device.axes_m || {}).map(([key,value]) => `${axis[key] || key} ${value.toFixed(2)}`).join(' / ') || '—',
        [device.position_m && (device.position_frame || device.frame),
          device.axes_m && (device.axes_frame || device.frame)].filter(Boolean).filter((frame,index,all) =>
          all.indexOf(frame) === index).join(' / ') || '—']), '等待设备位置数据', 5);
    } catch (error) {
      if (request === newestRequest) status.textContent = error.message;
    }
  }

  mode.addEventListener('change', load);
  yard.addEventListener('change', load);
  $('shadow-reload').addEventListener('click', load);
  window.addEventListener('resize', () => { if (lastPlot) draw(...lastPlot); });
  window.setInterval(() => { if (!document.hidden) load(); }, 8000);
  load();
})();
