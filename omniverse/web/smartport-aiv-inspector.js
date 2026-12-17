// The shared Kit viewport renders the road and seconds. Only the card has a 2D map.
const palette = {
  granted: ['#38e290','已获通行权'], plan: ['#428cff','全局规划'],
  pending: ['#ffdb4d','等待预约'], conflict: ['#ff5265','冲突 / 禁行'],
  detour: ['#c482ff','动态绕行'], topology: ['#f3f7ff','道路中心线'],
  prediction: ['#ff963f','预测占用'],
};
// Paint in the same order as the ground layers in Kit.
const bands = ['topology','plan','detour','granted','pending'];
const areas = ['prediction','conflict'];
const order = [...bands,...areas];
const defaultLayer = key => key === 'granted';
const defaultTransparency = 70;
const fields = [
  ['task','当前任务'],['source','起点'],['target','终点'],['speed_kmh','当前速度'],
  ['remaining_m','剩余距离'],['eta_s','预计到达'],['lane','当前车道'],['next_lane','下一车道'],
  ['permission','路权状态'],['wait_reason','等待原因'],['replans','重规划次数'],
];
function set(el, value) {
  const next = value == null || value === '' ? '—' : String(value);
  if (el.textContent !== next) el.textContent = next;
}
function fitCanvas(canvas, width, height) {
  const scale = Math.min(window.devicePixelRatio || 1, 2);
  const w = Math.ceil(width*scale), h = Math.ceil(height*scale);
  if (canvas.width !== w) canvas.width = w;
  if (canvas.height !== h) canvas.height = h;
  const ctx = canvas.getContext('2d');
  ctx.setTransform(scale,0,0,scale,0,0);
  ctx.clearRect(0,0,width,height);
  ctx.lineCap = ctx.lineJoin = 'round';
  return ctx;
}
function routes(ctx, layers, project, transparency) {
  function trace(line) {
    if (!line.length) return;
    ctx.moveTo(...project(line[0]));
    for (let i=1; i<line.length; i++) ctx.lineTo(...project(line[i]));
  }
  ctx.globalAlpha = 1-transparency/100;
  ctx.lineWidth = 7*.54;
  for (const key of bands) {
    if (!layers[key]?.length) continue;
    // Stroke once per colour so coinciding segments do not stack opacity.
    ctx.beginPath();
    for (const line of layers[key]) trace(line);
    ctx.strokeStyle = palette[key][0];
    ctx.stroke();
  }
  ctx.globalAlpha = 1;
  ctx.lineWidth = 2*.54;
  for (const key of areas) {
    ctx.strokeStyle = palette[key][0];
    ctx.fillStyle = palette[key][0]+'3c';
    for (const line of layers[key] || []) {
      ctx.beginPath();
      trace(line);
      ctx.closePath();
      ctx.fill();
      ctx.stroke();
    }
  }
}
function overview(canvas, row, layers, transparency) {
  const w=canvas.clientWidth, h=canvas.clientHeight;
  if (!w || !h) return;
  const ctx = fitCanvas(canvas,w,h);
  let [x0,y0] = row.xyz, x1=x0, y1=y0;
  for (const key of order) for (const line of layers[key] || []) for (const [x,y] of line) {
    x0=Math.min(x0,x); x1=Math.max(x1,x); y0=Math.min(y0,y); y1=Math.max(y1,y);
  }
  const k=Math.min((w-24)/Math.max(30,x1-x0),(h-20)/Math.max(20,y1-y0));
  const project=([x,y])=>[w/2+k*(x-(x0+x1)/2),h/2-k*(y-(y0+y1)/2)];
  routes(ctx,layers,project,transparency);
  ctx.translate(...project(row.xyz)); ctx.rotate(-row.yaw);
  ctx.beginPath();ctx.moveTo(7,0);ctx.lineTo(-5,5);ctx.lineTo(-3,0);ctx.lineTo(-5,-5);ctx.closePath();
  ctx.strokeStyle='#102031';ctx.lineWidth=3;ctx.stroke();ctx.fillStyle='white';ctx.fill();
}
window.mountIecsAivView = function mount(root, video, api) {
  if (!video || !root) return;
  root.innerHTML = `
    <div class="aiv-top"><strong>AIV 路径规划</strong><label><input data-timers type="checkbox" checked> 等待计时</label></div>
    <div class="aiv-top"><select aria-label="选择场景中的 AIV"><option value="">点选画面中的 AIV</option></select>
      <button data-toggle type="button" aria-expanded="false">路径图层</button></div>
    <div class="aiv-layers" hidden>${Object.entries(palette).map(([key,[color,label]])=>
      `<label style="--route:${color}"><input type="checkbox" value="${key}" ${defaultLayer(key)?'checked':''}><span class="${bands.includes(key)?'aiv-band':''}"></span>${label}</label>`).join('')}
      <button type="button" data-all>全部打开</button>
      <div class="aiv-path-band" title="同步调节已获通行权、全局规划、等待预约、动态绕行和道路中心线的透明度">
        <label for="aiv-transparency">路径带透明度</label><strong data-transparency-value>${defaultTransparency}%</strong>
        <input id="aiv-transparency" data-transparency type="range" min="0" max="100" step="1"
               value="${defaultTransparency}" aria-valuetext="${defaultTransparency}%">
        <small>不透明</small><small>全透明</small>
      </div>
    </div>
    <p data-health role="status"></p>`;
  const card=document.createElement('aside');
  card.id='iecs-aiv-card';card.setAttribute('aria-label','AIV 实时信息');
  card.hidden=true;
  card.innerHTML=`
    <header><strong></strong><span data-status></span><button type="button" data-close aria-label="关闭车辆信息">×</button></header>
    <div data-preview hidden><b>静态预览 · 未派单</b>多选路径可分段对比颜色，秒数为示例</div>
    <div data-wait hidden></div>
    <dl>${fields.map(([id,label])=>`<dt>${label}</dt><dd data-field="${id}">—</dd>`).join('')}</dl>
    <div class="aiv-actions"><button type="button" data-follow>跟随车辆</button><button type="button" data-path>显示路径</button><button type="button" data-replan>重新规划</button></div>
    <p role="status"></p>
    <figure hidden><canvas aria-label="所选车辆路线俯视图"></canvas><figcaption>路线总览 · 箭头为当前车位</figcaption></figure>`;
  document.body.append(card);
  const pick=root.querySelector('select'), sw=root.querySelector('[data-timers]'), health=root.querySelector('[data-health]');
  const toggle=root.querySelector('[data-toggle]'), legend=root.querySelector('.aiv-layers');
  const boxes=[...legend.querySelectorAll('input[type=checkbox]')], all=root.querySelector('[data-all]');
  const slider=legend.querySelector('[data-transparency]'), percent=legend.querySelector('[data-transparency-value]');
  const preview=card.querySelector('[data-preview]');
  const close=card.querySelector('[data-close]'), follow=card.querySelector('[data-follow]');
  const path=card.querySelector('[data-path]'), replan=card.querySelector('[data-replan]');
  const notice=card.querySelector('p'), figure=card.querySelector('figure'), wait=card.querySelector('[data-wait]');
  const display=Object.fromEntries(fields.map(([key])=>[key,card.querySelector('[data-field="'+key+'"]')]));
  let active=false, selected='', frame, shown=false, running=false, arrived=0;
  let writing=false, queued=null, slideTimer=null;
  function transparency(value) {
    if (!Number.isInteger(value) || value < 0 || value > 100) return;
    if (slider.valueAsNumber!==value) slider.valueAsNumber=value;
    const label=value+'%';
    set(percent,label);
    if(slider.getAttribute('aria-valuetext')!==label) slider.setAttribute('aria-valuetext',label);
  }
  // Reflect every thumb movement locally. Send at most one drag sample per
  // 90 ms, flushing the final value together with any intervening layer edits.
  slider.oninput=()=>{
    transparency(slider.valueAsNumber);
    request++;
    if (slideTimer===null) slideTimer=setTimeout(publish,90);
  };
  slider.onchange=()=>{if (slideTimer!==null) publish();};
  // Coalesce rapid toggles without letting a late response undo a newer selection.
  async function publish() {
    clearTimeout(slideTimer);slideTimer=null;
    queued={action:'guidance',vehicle:selected,layers:shown?enabled():[],timers:sw.checked,
            transparency:slider.valueAsNumber};
    request++;
    if (writing) return;
    writing=true;
    try {
      while(queued) {
        const next=queued;queued=null;
        try { await api('aiv-control',next); }
        catch(e) { health.textContent=e.message; }
      }
    } finally {writing=false;refresh();}
  }
  let request=0, busy=false, timer, listKey='', scale=false, sent=false;
  const enabled=()=>boxes.filter(b=>b.checked).map(b=>b.value);
  function expand(open) { legend.hidden=!open;toggle.setAttribute('aria-expanded',String(open)); }
  toggle.onclick=()=>expand(legend.hidden);
  function layersChanged() {
    const count=enabled().length;
    set(all,count===boxes.length?'全部关闭':'全部打开');
    shown=Boolean(count && selected);
    publish();
  }
  boxes.forEach(b=>b.onchange=layersChanged);
  all.onclick=()=>{
    const check=enabled().length!==boxes.length;
    boxes.forEach(b=>b.checked=check);layersChanged();
  };
  sw.onchange=publish;
  function choose(key) {
    if (!active) return;
    if (selected && key!==selected && frame?.following===selected) {
      api('aiv-control',{action:'release',vehicle:selected}).catch(e=>{health.textContent=e.message;});
    }
    selected=key; pick.value=key; notice.textContent=''; card.hidden=true;
    shown=Boolean(key && enabled().length);
    if (!key) expand(false);
    publish();
  }
  pick.onchange=()=>choose(pick.value);
  window.addEventListener('iecs-pick-aiv',e=>choose(e.detail));
  close.onclick=()=>choose('');
  path.onclick=()=>{
    shown=!shown;
    if(shown && !enabled().length) { boxes.forEach(b=>b.checked=defaultLayer(b.value));set(all,'全部打开'); }
    expand(shown);publish();
  };
  async function act(action) {
    if (sent || !selected || !frame) return;
    const id=selected;
    sent=true;notice.textContent='';follow.disabled=replan.disabled=true;
    try {
      const result=await api('aiv-control',{action,vehicle:id,run_id:frame.run_id});
      if (selected===id && result.message) notice.textContent=result.message;
    } catch(e) { if(selected===id)notice.textContent=e.message; }
    finally {sent=false;refresh();}
  }
  follow.onclick=()=>act(frame?.following===selected?'release':'follow');
  replan.onclick=()=>act('replan');
  function paint() {
    if (!frame || !active) return;
    const row=frame.vehicles.find(v=>v.id===selected);
    card.hidden=!row;
    if (row) {
      set(card.querySelector('strong'),row.name);
      preview.hidden=!frame.ground.preview;
      const status=card.querySelector('[data-status]');
      set(status,frame.paused?'已暂停':row.status);
      status.classList.toggle('is-waiting',row.waiting);
      for (const [key] of fields) {
        const unit=({speed_kmh:' km/h',eta_s:' s',remaining_m:' m'})[key] || '';
        let value=row[key];
        if (key==='wait_reason' && !value) value='无';
        if (value!=null && unit) value+=unit;
        set(display[key],value);
      }
      display.eta_s.title='当前行程预计剩余仿真时间，不含后续等待';
      const followed=frame.following===selected;
      set(follow,followed?'停止跟随':'跟随车辆'); follow.setAttribute('aria-pressed',String(followed));
      set(path,shown?'隐藏路径':'显示路径'); path.setAttribute('aria-pressed',String(shown));
      follow.disabled=sent;
      replan.disabled=sent || !!frame.ground.preview || !scale || frame.paused || !running || !row.task || !row.can_replan;
      if(row.replan_pending || row.replan_message) set(notice,row.replan_message || '正在重新规划…');
      replan.title=replan.disabled?'仅 96 台测试运行中尚未到位的行车任务可重算':'保留工单与交接点，重新计算当前行程';
      const hasRoute=shown && bands.some(k=>frame.layers[k]?.length);
      figure.hidden=!hasRoute;
      if (hasRoute) overview(figure.querySelector('canvas'),row,frame.layers,slider.valueAsNumber);
      wait.hidden=!row.waiting;
      if(row.waiting) set(wait,'本次等待  '+Math.floor(row.wait_s)+' 秒  ·  仿真时间');
    }
  }
  async function poll() {
    if (busy || writing || slideTimer!==null || !active || document.hidden) return;
    busy=true;
    const rev=request;
    try {
      const data=await api('aiv-view');
      if (rev!==request || !active) return;
      frame=data;arrived=performance.now();
      const ground=data.ground;
      transparency(ground.transparency);
      if (ground.vehicle!==selected) { selected=ground.vehicle; notice.textContent=''; }
      shown=ground.layers.length>0;
      sw.checked=ground.timers;
      if(shown) {
        for (const b of boxes) b.checked=ground.layers.includes(b.value);
        set(all,enabled().length===boxes.length?'全部关闭':'全部打开');
      }
      const key=JSON.stringify(data.vehicles.map(r=>[r.id,r.name]));
      if (key!==listKey) {
        listKey=key;
        pick.replaceChildren(new Option('点选画面中的 AIV',''),...data.vehicles.map(r=>new Option(r.name,r.id)));
        pick.value=selected;
      }
      pick.value=selected;
      health.textContent=ground.error || '';
      paint();
    } catch(e) {
      if (rev!==request || !active) return;
      health.textContent=e.message;
      if (performance.now()-arrived>1500) {
        frame=null;card.hidden=true;
      }
    } finally {
      busy=false;
      if (active) timer=setTimeout(poll,rev!==request?0:selected?280:750);
    }
  }
  function refresh() {
    request++;clearTimeout(timer);
    if (active) poll();
  }
  document.addEventListener('visibilitychange',()=>{ if(!document.hidden && active) refresh(); });
  window.addEventListener('resize',paint);
  return external=>{
    const on=Boolean(external && external.status!=='starting' &&
      (external.aiv_scale || external.fleet_76?.devices?.some(d=>d.vehicle_type==='aiv')));
    running=external?.aiv_scale?.status==='running';
    scale=Boolean(external?.aiv_scale);
    if(on===active)return;
    if(!on) {
      clearTimeout(slideTimer);slideTimer=null;queued=null;
      selected='';pick.value='';shown=false;frame=null;card.hidden=true;
    }
    active=on;root.hidden=!active;refresh();
  };
};
