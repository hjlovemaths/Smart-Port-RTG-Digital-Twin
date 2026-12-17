// The optimization lab runs on the viewing device. No Kit or protocol commands.
(() => {
  const clock = s => [Math.floor(s/3600), Math.floor(s/60)%60, Math.floor(s)%60]
    .map(n => String(n).padStart(2,'0')).join(':');
  const carId = n => 'AIV' + String(n).padStart(3,'0');
  const fmt = (x,d=1) => x.toLocaleString('zh-CN',{minimumFractionDigits:d, maximumFractionDigits:d});
  let show;
  window.openAivScale = host => {
    if (!show) show = create(host);
    show();
  };

  function create(host) {
    const modal = document.createElement('dialog');
    modal.className = 'aiv-scale';
    modal.setAttribute('aria-labelledby', 'aiv-scale-title');
    modal.innerHTML = `
      <header>
        <div><strong id="aiv-scale-title">大规模调度优化</strong>
          <div>IECS / 离线离散事件仿真 · 16 台岸桥与 30 台场桥 · 简化路网</div></div>
        <button data-export disabled>导出明细 CSV</button>
        <button data-close>返回工作台</button>
      </header>
      <form>
        <label>车队规模<input name="vehicles" type="number" required min="1" max="300" value="100"></label>
        <label>任务数<input name="orders" type="number" required min="1" max="10000" value="1000"></label>
        <label>随机种子<input name="seed" type="number" required min="0" max="4294967295" value="42"></label>
        <button class="iecs-primary" type="submit">运行对比</button>
        <span data-message role="status"></span>
      </form>
      <div class="aiv-comparison" hidden>
        <div>
          <div class="aiv-mapbar">
            <select aria-label="回放策略" data-policy><option value="optimized">滚动优化</option><option value="fifo">先到先派</option></select>
            <span data-summary></span>
          </div>
          <canvas aria-label="港区车队轨迹回放"></canvas>
          <div class="aiv-play">
            <button data-play>播放</button>
            <select data-rate aria-label="回放倍速"><option>10</option><option>30</option><option selected>60</option><option>120</option><option>300</option></select>×
            <input type="range" min="0" value="0" step="1" aria-label="回放时间">
            <span data-time></span>
          </div>
          <div class="aiv-detail">
            <select data-car aria-label="跟踪车辆"></select>
            <span data-detail></span>
          </div>
        </div>
        <div>
          <h2>同批任务对比</h2>
          <table><thead><tr><th>指标</th><th>先到先派</th><th>滚动优化</th><th>变化</th></tr></thead><tbody></tbody></table>
          <p>通行等待包括道路合流和起重机排队。待派时间从任务到达算到派车。两种方案使用相同到单时刻、设备和作业时长，最后一箱落地时结束计时。</p>
          <p>点击地图车辆查看路线。数字表示同位置的车辆数。回放仅模拟资源占用与通行时距，不检测车身碰撞，不向 Kit 或设备派单。</p>
        </div>
      </div>`;
    host.append(modal);
    const get = s => modal.querySelector(s);
    const form = get('form'), view = get('.aiv-comparison'), canvas = get('canvas');
    const policy = get('[data-policy]'), rate = get('[data-rate]'), slider = get('[type=range]');
    const play = get('[data-play]'), car = get('[data-car]'), message = get('[data-message]');
    const save = get('[data-export]');
    let data, input, worker, frame, last, time = 0, hits = [];
    const result = () => data[policy.value];
    function overview() {
      const rows = [
        ['总用时', 'makespan', 1, false], ['吞吐量 / 箱每小时','throughput',1,true],
        ['空驶 / km','emptyM',1000], ['平均待派 / s','queueS',input.orders],
        ['平均通行等待 / s','waitS',input.orders], ['其中等桥 / s','craneWaitS',input.orders],
        ['其中等路 / s','roadWaitS',input.orders], ['加急平均耗时 / s','urgentMeanS',1]
      ];
      const body = get('tbody');
      body.replaceChildren();
      for (const [title,key,div,more] of rows) {
        const a = data.fifo.metrics[key]/div, b = data.optimized.metrics[key]/div;
        const format = key === 'makespan' ? clock : x => fmt(x);
        const row = body.insertRow();
        row.insertCell().textContent = title;
        row.insertCell().textContent = format(a);
        row.insertCell().textContent = format(b);
        const change = row.insertCell();
        change.textContent = !a ? '—' : (b > a ? '+' : '') + fmt((b/a - 1)*100) + '%';
        if (a !== b) change.className = (b > a) === Boolean(more) ? 'better' : 'worse';
      }
      const selected = Number(car.value);
      car.replaceChildren(new Option('选择车辆','0'), ...Array.from({length:input.vehicles},
        (_,i) => new Option(carId(i+1),String(i+1))));
      car.value = String(selected <= input.vehicles ? selected : 0);
    }
    function draw() {
      if (!data || !modal.open) return;
      const {trips,metrics} = result();
      time = Math.min(time,metrics.makespan);
      slider.max = metrics.makespan;
      slider.value = Math.floor(time);
      get('[data-time]').textContent = clock(time) + ' / ' + clock(metrics.makespan);
      const selected = Number(car.value);
      hits = window.drawAivScale(canvas, data.points, trips, time, selected, input.vehicles);
      let busy = 0, done = 0, pending = 0, total = 0, finished = 0, now;
      for (const t of trips) {
        if (t.end <= time) done++;
        else if (t.start <= time) busy++;
        else if (t.ready <= time) pending++;
        if (t.car === selected) {
          total++;
          if (t.end <= time) finished++;
          else if (t.start <= time) now = t;
        }
      }
      get('[data-summary]').textContent = `待派 ${pending}　作业车 ${busy}　落箱 ${done} / ${trips.length}`;
      get('[data-detail]').textContent = !selected ? '点击车标或选择车号查看当前任务' :
        `完成 ${finished}/${total} 票　` + (now ?
          `${now.urgent ? '加急 ' : ''}#${now.id}　STS ${now.sts} → RTG ${now.rtg}　预计落箱 ${clock(now.end)}` : '待命');
    }
    function stop() {
      cancelAnimationFrame(frame);
      frame = null;
      play.textContent = '播放';
    }
    function tick(ts) {
      if (ts-last >= 40) {
        time += Math.min(250, ts-last) * +rate.value / 1000;
        last = ts;
        draw();
      }
      if (time >= result().metrics.makespan) stop();
      else frame = requestAnimationFrame(tick);
    }
    function start() {
      if (time >= result().metrics.makespan) time = 0;
      last = performance.now();
      play.textContent = '暂停';
      frame = requestAnimationFrame(tick);
    }
    play.onclick = () => frame ? stop() : start();
    slider.oninput = () => { stop(); time = +slider.value; draw(); };
    policy.onchange = car.onchange = draw;
    canvas.onclick = e => {
      let radius = 16, hit;
      for (const item of hits) {
        const dist = Math.hypot(item.x-e.offsetX, item.y-e.offsetY);
        if (dist < radius) { hit = item; radius = dist; }
      }
      car.value = String(hit?.car || 0);
      draw();
    };
    new ResizeObserver(draw).observe(canvas);
    get('[data-close]').onclick = () => modal.close();
    modal.onclose = () => { stop(); worker?.terminate(); worker = null; };
    save.onclick = () => {
      const lines = ['策略,车辆数,种子,票号,加急,车辆,岸桥,场桥,到单秒,派车秒,装车开始秒,重车发车秒,卸车开始秒,落箱秒,空驶米,重载米,道路等待秒,设备等待秒'];
      for (const name of ['fifo','optimized']) {
        for (const t of data[name].trips) lines.push([name,input.vehicles,input.seed,t.id,+t.urgent,carId(t.car),
          t.sts,t.rtg,t.ready,t.start,t.pick,t.loaded,t.drop,t.end,t.emptyM,t.loadedM,t.roadWaitS,t.craneWaitS].join(','));
      }
      const a = document.createElement('a');
      a.href = URL.createObjectURL(new Blob(['\ufeff'+lines.join('\r\n')],{type:'text/csv;charset=utf-8'}));
      a.download = `AIV-${input.vehicles}车-${input.orders}票-${input.seed}.csv`;
      a.click();
      setTimeout(() => URL.revokeObjectURL(a.href),1000);
    };
    function run() {
      worker?.terminate();
      stop();
      save.disabled = view.hidden = true;
      data = null;
      message.textContent = '正在计算两种方案…';
      input = Object.fromEntries([...new FormData(form)].map(([k,v])=>[k,Number(v)]));
      const fail = text => {
        message.textContent = text;
        worker?.terminate();
        worker = null;
      };
      try {
        worker = new Worker('/static/smartport-aiv-optimizer.js?v=1');
        worker.onerror = () => fail('模拟器加载失败，请检查网页服务后重试');
        worker.onmessage = event => {
          if (event.data.error) return fail(event.data.error);
          worker.terminate();
          worker = null;
          data = event.data;
          overview();
          save.disabled = view.hidden = false;
          message.textContent = `${input.vehicles} 车 · ${input.orders} 票 · 种子 ${input.seed}`;
          time = Math.min(420, result().metrics.makespan * .2);
          draw();
          start();
        };
        worker.postMessage(input);
      } catch (err) { fail(err.message); }
    }
    form.onsubmit = event => { event.preventDefault(); run(); };
    return () => {
      modal.showModal();
      if (!data) run(); else draw();
    };
  }
})();
