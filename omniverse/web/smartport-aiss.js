(() => {
  'use strict';

  const get = key => document.getElementById('aiss-' + key);
  const write = (key, text) => {
    const node = get(key);
    if (node.textContent !== text) node.textContent = text;
  };
  const corners = ['C4', 'C5', 'C6', 'C7'];
  const lane = ['C8', 'C9', 'C22'];
  const mounts = {
    C1:'小车架右后方', C2:'小车架左前方', C3:'吊具姿态俯视',
    C4:'吊具左后角', C5:'吊具右后角', C6:'吊具右前角', C7:'吊具左前角',
    C8:'拖链侧门腿上方', C9:'非拖链侧门腿上方', C22:'电气房侧大车内侧中央',
    C14:'长箱左侧', C15:'20 尺箱左侧', C16:'20 尺箱右侧', C17:'长箱右侧',
    C18:'电气房拖链侧', C21:'动力房拖链侧', C19:'电气房非拖链侧', C20:'动力房非拖链侧', C23:'电气房外侧',
    'STS-104':'岸桥船扫相机',
  };
  const modes = {
    people: {
      sizes:[20], cameras:['C18', 'C21', 'C19', 'C20', 'C23', ...lane, ...corners],
      samples:{walk:'人员通行', empty:'无人'},
      guide:'切换机位，查看大车两端、电气房外侧、集卡车道和吊具下方。按荧光绿安全帽和橙色工装检测仿真人员。',
    },
    cab: {
      samples:{close:'车头过近', normal:'正常间距'},
      guide:'识别车头与吊具外缘的水平间距，小于 40 cm 时告警。切换左右侧机位可更换集卡行驶方向。',
    },
    guide: {
      cameras:corners, samples:{offset:'横向错位', tight:'纵向间隙过小', aligned:'导板对正'},
      guide:'从吊具四角观察导板。横向偏差超过 15 cm 或纵向间隙小于 5 cm 时告警。',
    },
    lift: {
      samples:{caught:'车板随箱上升', normal:'正常分离'},
      guide:'在提箱过程中，观察箱底与车板是否分离，检查车板是否随箱抬升。',
    },
    adjacent: {
      sizes:[20], cameras:corners, samples:{overlap:'邻箱侵入落箱范围', clear:'邻箱留有间隙'},
      guide:'从吊具角部观察集卡上的相邻 20 尺箱，检查落箱时是否存在刮蹭风险。',
    },
    locks: {
      samples:{one:'残留 1 个底锁', two:'残留 2 个底锁', three:'残留 3 个底锁', four:'残留 4 个底锁', none:'无残锁'},
      guide:'提箱后从左右两端检查箱底四角，汇总残留扭锁数量。画面只标注当前机位的目标。',
    },
    twin: {
      sizes:[40,45], cameras:[...lane, 'C1', 'C2'], samples:{double:'双 20 尺箱', single:'单个长箱'},
      guide:'检查长吊具下方的箱顶接缝和端梁。C8、C9、C22 看集卡车道，C1、C2 看堆场。',
    },
    pickup: {
      cameras:[...corners, 'C3'],
      samples:{jam:'放箱 · 导板卡住', incomplete:'放箱 · 不完全开锁', place:'放箱 · 正常分离',
        outside:'抓箱 · 孔外闭锁', pick:'抓箱 · 正常提起'},
      guide:'抓放箱后，用 C4 至 C7 检查锁孔的遮挡状态，切换到 C3 复核吊具偏角。仅凭锁孔画面无法区分导板卡箱与不完全开锁。',
    },
    'yard-lcps': {
      sizes:[20], cameras:['C1', 'C2', ...corners],
      samples:{row:'邻排过近', bay:'邻贝过近', clear:'正常间距'},
      guide:'从标定色带测量 20 尺空吊具与邻箱的间距。仿真中，邻排或邻贝间距小于 20 cm 且吊具低于箱顶上方 50 cm 时停止升降。切换工况可重新演练。',
    },
    'ship-lcps': {
      sizes:[20], cameras:['STS-104'],
      samples:{low:'运行方向箱高超限', bay:'邻贝过近', clear:'安全高度通过'},
      guide:'从岸桥 104 号相机画面测量前方箱高。邻贝间距小于 20 cm 时也计入邻贝箱高。仿真安全高度取最高箱顶加 50 cm，20 尺空吊具低于此高度时小车禁行。',
    },
  };
  const tasks = document.querySelectorAll('[data-aiss-task]');
  const targets = document.querySelectorAll('[data-aiss-target]');
  const cameras = get('cameras'), size = get('feet'), sample = get('sample');
  const frame = get('frame'), still = get('still'), pause = get('pause');
  const overlay = get('overlay'), boxes = get('boxes');
  const visible = () => active && !document.hidden && !paused;
  let active = false, paused = false, task = 'people', target = 'cab', camera;
  let timer, request, data, started, retryAt;
  const cinema = window.sim2realCinema(get, restart);
  const subjects = {
    people:'查看作业区域内的人员', cab:'观察车头与吊具的间距', guide:'查看导板与箱角的间隙',
    lift:'观察箱底与车板是否分离', adjacent:'查看邻箱与落箱范围', locks:'检查箱底残留扭锁',
    twin:'查看箱顶接缝和端梁', pickup:'检查吊具与锁孔的对位',
    'yard-lcps':'观察吊具与邻箱的间距', 'ship-lcps':'查看小车前方的箱堆高度',
  };

  function configure(changeMode) {
    const clearance = task === 'clearance';
    const mode = modes[clearance ? target : task];
    if (changeMode) {
      for (const button of tasks) {
        const selected = button.dataset.aissTask === task;
        button.setAttribute('aria-pressed', String(selected));
        if (selected) write('title', button.textContent.trim());
      }
      get('target').hidden = !clearance;
      for (const button of targets) button.setAttribute('aria-pressed', String(button.dataset.aissTarget === target));
      const sizes = mode.sizes || [20,40,45], previous = Number(size.value);
      get('length').hidden = sizes.length === 1;
      size.replaceChildren(...sizes.map(n => new Option(n + ' 尺', n)));
      if (sizes.includes(previous)) size.value = previous;
      sample.replaceChildren(...Object.entries(mode.samples).map(([key, name]) => new Option(name, key)));
      write('guide', mode.guide);
    }
    const allowed = mode.cameras || (size.value === '20' ? ['C15', 'C16'] : ['C14', 'C17']);
    if (changeMode || !allowed.includes(camera)) camera = allowed[0];
    cameras.replaceChildren(...allowed.map(id => {
      const button = document.createElement('button');
      button.type = 'button';
      button.className = 'button button-small';
      button.dataset.aissCamera = button.textContent = id;
      button.title = id + ' · ' + mounts[id];
      button.addEventListener('click', () => {
        if (camera === id) return;
        camera = id;
        restart();
      });
      return button;
    }));
    restart();
  }

  function status(mode, text) {
    get('status').dataset.status = mode;
    write('status', text);
  }

  function render(result) {
    const state = result?.alarm === true ? 'alarm' : result?.alarm === false ? 'clear' : 'unknown';
    get('workspace').dataset.state = state;
    write('alarm', !result ? '等待读数' : {alarm:'仿真告警', clear:'未触发告警', unknown:'暂无法判断'}[state]);
    write('value', result?.value || '—');
    write('detail', result?.detail || '');
    write('result-frame', result ? '识别帧 ' + result.frame : '');
    get('metrics').replaceChildren(...(result?.metrics || []).map(([label, value]) => {
      const row = document.createElement('div');
      const dt = document.createElement('dt'), dd = document.createElement('dd');
      dt.textContent = label;
      dd.textContent = value;
      row.append(dt, dd);
      return row;
    }));
    boxes.replaceChildren(...(result?.boxes || []).map(([x,y,w,h]) => {
      const box = document.createElement('div');
      Object.assign(box.style, {left:x * 100 + '%', top:y * 100 + '%', width:w * 100 + '%', height:h * 100 + '%'});
      return box;
    }));
  }

  function disconnect() {
    cinema.hide();
    frame.hidden = true;
    frame.removeAttribute('src');
    data = null;
  }

  function stop() {
    clearTimeout(timer);
    request?.abort();
    request = null;
    disconnect();
  }

  function waiting(message) {
    disconnect();
    pause.disabled = still.hidden = true;
    get('placeholder').hidden = false;
    status(message ? 'offline' : 'opening', message ? '等待重连' : '正在连接');
    write('loading', message ? '正在重新连接' : '正在连接 ' + camera);
    write('message', message || '等待 Omniverse RTX 首帧');
    write('spec', '仿真视频流 · MJPEG');
    render(null);
  }

  function showFrame() {
    if (!visible() || !data || !frame.naturalWidth) return;
    frame.hidden = false;
    const moving = cinema.show(data.tour);
    pause.disabled = moving;
    get('placeholder').hidden = true;
    get('stage').style.aspectRatio = frame.naturalWidth + ' / ' + frame.naturalHeight;
    status('playing', moving ? '机位展示中' : '实时识别中');
    const rate = data.fps > 0 ? ' · ' + data.fps.toFixed(1) + ' fps' : '';
    write('spec', frame.naturalWidth + ' × ' + frame.naturalHeight + rate + ' · 视频帧 ' + data.frame);
    render(data.recognition);
  }

  function streamError() {
    if (!data) return;
    retryAt = Date.now() + 1000;
    waiting('相机视频流已中断。');
  }

  function update(next) {
    if (Date.now() < retryAt) return;
    if (!next.streamReady) return waiting();
    if (data?.viewId !== next.viewId) {
      waiting();
      data = next;
      started = Date.now();
      frame.src = '/api/sim2real/aiss-stream?view=' + encodeURIComponent(next.viewId) + '&t=' + started;
    } else {
      data = next;
      if (frame.naturalWidth) showFrame();
      else if (Date.now() - started > 12000) streamError();
    }
  }

  async function poll() {
    if (!visible() || request) return;
    const job = new AbortController();
    request = job;
    const timeout = setTimeout(() => job.abort(), 8000);
    let delay = 180;
    try {
      const response = await window.sim2realFetch('/api/sim2real/aiss', {
        method:'POST', cache:'no-store', credentials:'same-origin', signal:job.signal,
        headers:{'Content-Type':'application/json'},
        body:JSON.stringify({task, camera, feet:Number(size.value), sample:sample.value, ...cinema.options()}),
      });
      if (job !== request) return;
      if (response.status === 401 || (response.redirected && new URL(response.url).pathname === '/login')) {
        location.replace('/login');
        return;
      }
      const next = await response.json().catch(() => null);
      if (job !== request) return;
      if (!response.ok || !next?.viewId) throw Error(next?.detail || '安全感知服务暂不可用。');
      update(next);
      if (next.tour) delay = 95;
    } catch (error) {
      if (job !== request) return;
      delay = 2000;
      waiting(error.name === 'AbortError' ? '相机响应超时。' : error.message);
    } finally {
      clearTimeout(timeout);
      if (job === request) {
        request = null;
        timer = setTimeout(poll, delay);
      }
    }
  }

  function restart() {
    stop();
    const mode = task === 'clearance' ? target : task;
    cinema.select(mode, camera, camera === 'C3' ? '查看吊具偏角' : subjects[mode]);
    paused = false;
    retryAt = 0;
    for (const button of cameras.children) {
      button.setAttribute('aria-pressed', String(button.dataset.aissCamera === camera));
    }
    write('heading', camera + ' · ' + mounts[camera]);
    write('pause', '暂停识别');
    waiting();
    poll();
  }

  for (const button of tasks) button.addEventListener('click', () => {
    if (task === button.dataset.aissTask) return;
    task = button.dataset.aissTask;
    configure(true);
  });
  for (const button of targets) button.addEventListener('click', () => {
    if (target === button.dataset.aissTarget) return;
    target = button.dataset.aissTarget;
    configure(true);
  });
  size.addEventListener('change', () => configure(false));
  sample.addEventListener('change', restart);
  overlay.addEventListener('change', () => { boxes.hidden = !overlay.checked; });
  pause.addEventListener('click', () => {
    if (paused) return restart();
    still.width = frame.naturalWidth;
    still.height = frame.naturalHeight;
    still.getContext('2d').drawImage(frame, 0, 0);
    still.hidden = false;
    paused = true;
    stop();
    status('paused', '已暂停');
    write('pause', '继续识别');
  });
  frame.addEventListener('load', () => { if (frame.hidden) showFrame(); });
  frame.addEventListener('error', streamError);
  window.aissWorkbench = {setActive(value) {
    active = value;
    if (!active) cinema.reset();
    if (!active || paused) stop();
    else if (camera) restart();
    else configure(true);
  }};
})();
