// A separate session control works for both administrator and spectator pages.
const response = await fetch('/auth/me', {cache:'no-store'});
if (response.status === 401) location.replace('/login');
else if (response.ok) {
  const session = await response.json();
  if(session.role==='admin'&&session.initial_view_pending&&!session.port_monitor){
    const home=await fetch('/api/session/initial-view',{method:'POST'});
    if(!home.ok)console.warn('RTG initial view is not ready; reload after Kit finishes startup.');
  }
  const panel = document.createElement('form');
  panel.method='post'; panel.action='/auth/logout';
  panel.style.cssText='position:fixed;left:14px;top:12px;z-index:10001;display:flex;align-items:center;gap:10px;padding:6px 10px;border-radius:6px;background:#142433df;color:#dce8f3;font:13px system-ui';
  const label=document.createElement('span');
  label.textContent=`${session.username} · ${{admin:'管理员',driver:'集卡司机',rtg_driver:'RTG司机',rtg06_driver:'RTG06司机',sts_driver:'STS司机',viewer:'观众',iecs:'IECS 调度员',sim:'SIM 调试员'}[session.role]||session.role}`;
  const button=document.createElement('button');button.type='submit';button.textContent='退出登录';
  button.style.cssText='padding:5px 9px;background:#344d62;color:white;border:0;border-radius:4px;cursor:pointer';
  panel.append(label,button);
  if(session.role==='admin'){
    for (const [href, title] of [['/auth/accounts', '账号管理'], ['/auth/devices', '设备管理'], ['/shadows', '影子系统'], ['/sim2real', '抓箱仿真'], ['/product', '产品展示']]) {
      const link=document.createElement('a');link.href=href;link.textContent=title;link.style.color='#9dd9ff';panel.append(link);
    }
  }
  document.body.append(panel);
  if(session.port_monitor && ['/', '/index.html'].includes(location.pathname)){
    const monitor = installPortMonitor(panel);
    if(session.port_hdt && session.role==='admin' && !new URLSearchParams(location.search).has('spectator')) {
      import('./smartport-hdt.js?v=40').then(({installHdt})=>installHdt(monitor,panel))
        .catch(error=>console.warn('港区工作台加载失败',error));
    }
    if(session.role==='admin' && session.port_roam===true) {
      monitor.dataset.portRoam='ready';
      window.dispatchEvent(new Event('smartport-roam-ready'));
    }
  }
}

function installPortMonitor(panel) {
  const url = '/api/port-monitor';
  const overviewInterval = 5000;
  const card = document.createElement('section');
  card.id = 'port-monitor';
  card.style.cssText = 'position:fixed;z-index:10000;left:14px;background:#102535ed;border:1px solid #57778780;border-radius:9px;color:#ebf5fa;font:13px system-ui;padding:10px 12px;box-shadow:0 4px 18px #00101d40';
  card.innerHTML = `
    <style>
      #port-monitor {box-sizing:border-box;max-width:calc(100vw - 28px)}
      #port-monitor form,#port-monitor header {display:flex;gap:6px;align-items:center}
      #port-monitor form {margin:9px 0 0;flex-wrap:wrap}
      #port-monitor button,#port-monitor select,#port-monitor input {font:inherit;color:inherit;background:#254154;border:1px solid #496478;border-radius:5px;padding:5px 8px}
      #port-monitor button {cursor:pointer}
      #port-monitor button:hover {background:#356278}
      #port-monitor input {width:123px;user-select:text}
      #port-monitor input::placeholder {color:#b7ccda}
      #port-monitor > header {flex-wrap:wrap;font-variant-numeric:tabular-nums}
      #port-monitor output {margin-left:auto;color:#7ee6c2}
      #port-monitor .playback-rate {white-space:nowrap;color:#92d8ef}
      #port-monitor button[type=submit] {color:#06283b;background:#71dbc8}
      #port-monitor small {display:block;margin-top:7px;color:#b3cfdf;font-size:12px;max-width:350px;overflow-wrap:anywhere}
      #port-monitor details {margin-top:7px;color:#b3cfdf;font-size:12px}
      #port-monitor summary {cursor:pointer;color:#92d8ef}
      #port-monitor .feeds,#port-monitor .yard {max-width:min(360px,calc(100vw - 54px));font-variant-numeric:tabular-nums;overflow-wrap:anywhere}
      #port-monitor .feed-body {width:min(360px,calc(100vw - 54px));max-height:min(42dvh,360px);
        display:flex;flex-direction:column;gap:6px;overflow:auto;overscroll-behavior:contain;margin-top:6px}
      #port-monitor .feed-stats {background:#163549;padding:6px 8px;border-radius:5px;line-height:1.6;flex:none}
      #port-monitor .feed-stats div:first-child {color:#ebf5fa;white-space:pre-line}
      #port-monitor .feed-filter {display:flex;gap:8px;align-items:center;flex:none}
      #port-monitor .feed-filter input {flex:1;min-width:0}
      #port-monitor .feed-refresh {color:#92d8ef}
      #port-monitor .load-plans {display:flex;align-items:center;gap:7px;flex-wrap:wrap;margin-top:7px;color:#b3cfdf;font-size:12px}
      #port-monitor .load-plans select {padding:3px 5px;color:#ebf5fa}
      #port-monitor .load-plans span {color:#ffd186}
      #port-monitor .streams {min-height:62px;overflow:auto;overscroll-behavior:contain;user-select:text;scrollbar-gutter:stable}
      #port-monitor .stream {padding:6px 0;border-top:1px solid #385365;line-height:1.55}
      #port-monitor .stream-heading + div {white-space:pre-line}
      #port-monitor .stream-heading {display:flex;justify-content:space-between;gap:6px;color:#ebf5fa}
      #port-monitor .stream-heading span {flex:none;color:#7ee6c2}
      #port-monitor .stream-heading span[data-empty] {color:#ffd186}
      #port-monitor .stream-heading span[data-rejected] {color:#ffa59b}
      #port-monitor .live-device {position:absolute;top:calc(100% + 9px);left:-1px;background:#0b2132f7;
        box-sizing:border-box;width:min(340px,calc(100vw - 28px));max-height:calc(100vh - var(--monitor-edge) - 14px);
        overflow:auto;overscroll-behavior:contain;border:1px solid #436474;border-radius:10px;padding:14px 16px;
        font-variant-numeric:tabular-nums;box-shadow:0 6px 24px #0004;user-select:text}
      #port-monitor .live-device header {justify-content:space-between;font-size:16px}
      #port-monitor .live-device header strong {overflow-wrap:anywhere}
      #port-monitor .live-device button {font-size:13px}
      #port-monitor .live-device time {display:block;font-size:12px;color:#7ee6c2;margin:6px 0 10px}
      #port-monitor .live-device time[data-stale] {color:#ffd186}
      #port-monitor .live-device dl {display:grid;grid-template-columns:7em 1fr;gap:8px;margin:10px 0 0}
      #port-monitor .live-device dt {color:#a8c4d6}
      #port-monitor .live-device dd {margin:0;overflow-wrap:anywhere}
      #port-monitor .live-device .section {grid-column:1/-1;border-top:1px solid #385365;
        padding-top:9px;margin-top:3px;color:#a8dfee;font-weight:600}
      #port-monitor .live-device .highlight {color:#85e8d7;font-weight:600}
      #port-monitor .live-device .warning {color:#ffd186}
      #port-monitor .live-device .vehicle-timing {grid-template-columns:6em minmax(0,1fr);gap:5px 8px;
        margin:0 0 12px;padding-bottom:10px;border-bottom:1px solid #385365;line-height:1.45}
      #port-monitor .live-device .device-tasks {grid-template-columns:5em minmax(0,1fr);gap:5px 8px;
        margin:0 -4px 14px;padding:10px 12px;border-radius:7px;background:#163549;line-height:1.45}
      #port-monitor .device-tasks dt:first-child {color:#d5e9f5;font-weight:600}
      #port-monitor .device-tasks .task-time {font-size:12px;text-align:right;color:#b3cfdf}
      #port-monitor .device-tasks .task-note {grid-column:1/-1;color:#ffd186}
      #port-monitor .device-tasks .task-state {grid-column:1/-1;color:#c8d9e5}
      #port-monitor .device-tasks dt.task-name {grid-column:1/-1;color:#85e8d7;font-size:14px;font-weight:600}
      #port-monitor .device-tasks dt.task-name ~ dt.task-name {border-top:1px solid #36566a;margin-top:4px;padding-top:8px}
      #port-monitor .live-device .cranes {display:flex;gap:5px;flex-wrap:wrap}
      #port-monitor .live-device .cranes button {padding:2px 6px;color:#a8dfee}
      #port-monitor .live-device[data-vessel] {position:fixed;left:14px;width:min(356px,calc(100vw - 28px));
        --vessel-top:min(var(--monitor-edge),calc(100dvh - 170px));top:var(--vessel-top);
        max-height:calc(100dvh - var(--vessel-top) - 12px);padding:10px 14px}
      #port-monitor .live-device[data-vessel] header {position:sticky;top:-10px;background:#0b2132;padding:5px 0}
      #port-monitor .live-device[data-vessel] dl {grid-template-columns:7em minmax(0,1fr);gap:5px 8px}
      #port-monitor .live-device[data-worker] {position:fixed;left:14px;border-top:3px solid #b6ec65;
        --worker-top:min(var(--monitor-edge),calc(100dvh - 315px));top:max(8px,var(--worker-top));
        max-height:calc(100dvh - max(8px,var(--worker-top)) - 12px)}
      #port-monitor .live-device[data-worker] dl {grid-template-columns:5em minmax(0,1fr)}
      #port-monitor .live-device[data-worker] header {position:sticky;top:-14px;background:#0b2132;padding:5px 0}
      #port-monitor .live-device[data-worker] header strong {color:#c0f583}
      #port-monitor .live-device .sample {font-size:12px;color:#cfdfeb}
      #port-monitor .live-device footer {display:flex;align-items:center;justify-content:space-between;
        margin-top:12px;padding-top:10px;border-top:1px solid #385365;color:#a8c4d6;font-size:12px}
      #port-monitor .live-device footer button {border-color:#62c6b7;color:#85e8d7}
      #port-monitor ~ #web-container-info,body:has(#port-monitor) #web-container-info {top:var(--monitor-edge);max-height:calc(100vh - var(--monitor-edge) - 8px)}
      #port-monitor [hidden],#port-monitor .live-device [hidden]{display:none}
    </style>
    <header><strong>生产监视</strong><output>连接中</output>
      <span class="playback-rate" title="浏览器呈现的视频帧率，可能包含重复画面" hidden></span>
      <a class="monitor-login" href="/login" style="color:#ffd186" hidden>重新登录</a>
      <button type="button" aria-label="展开或收起">−</button></header>
    <div><form>
      <select aria-label="设备类型"><option value="">全部</option></select>
      <input aria-label="设备编号" placeholder="输入或选择编号" list="port-id-list" autocomplete="off">
      <datalist id="port-id-list"></datalist>
      <button type="submit">跟随</button>
      <button type="button" data-key="rtg/H220">H220</button>
      <button type="button" data-key="overview">全景</button>
    </form><small>只读订阅 · 橙色表示状态待核实</small>
    <small class="worker-status" hidden></small>
    <label class="load-plans" hidden><span>黄色装船计划框</span>
      <select aria-label="装船计划框显示方式">
        <option value="all">全部计划</option><option value="active">仅当前作业</option><option value="off">隐藏</option>
      </select>共享画面
    </label>
    <details hidden class="feeds"><summary></summary>
      <div class="feed-body">
        <div class="feed-stats"><div></div><div></div><div></div></div>
        <label class="feed-filter">
          <input type="search" autocomplete="off" aria-label="搜索设备编号或主题" placeholder="搜索设备编号或主题">
          <span></span>
        </label>
        <div class="feed-refresh"></div>
        <div class="streams" tabindex="0" aria-label="订阅主题"><div hidden>没有匹配的订阅主题</div></div>
      </div>
    </details>
    <details hidden class="yard"><summary></summary>
      <select aria-label="作业箱区" style="margin:6px 0"></select>
      <span class="progress"></span>
      <div style="max-height:24vh;overflow:auto"><table style="width:100%;text-align:center;font-variant-numeric:tabular-nums"></table></div>
    </details></div>`;
  document.body.append(card);
  const place = () => {
    card.style.top = (panel.getBoundingClientRect().bottom + 8)+'px';
    document.documentElement.style.setProperty('--monitor-edge',(card.getBoundingClientRect().bottom+8)+'px');
  };
  const observer = new ResizeObserver(place);
  observer.observe(panel);
  observer.observe(card);
  window.addEventListener('smartport-roam-mode',place);
  place();
  const form = card.querySelector('form'), type = form.querySelector('select');
  const field = form.querySelector('input'), list = form.querySelector('datalist');
  const note = card.querySelector('small'), status = card.querySelector('output');
  const login = card.querySelector('.monitor-login');
  const workerStatus = card.querySelector('.worker-status');
  installPlaybackRate(document.getElementById('remote-video'), card.querySelector('.playback-rate'));
  const planLabel=card.querySelector('.load-plans'), planMode=planLabel.querySelector('select');
  let savedMode='all', planRevision=0;
  planMode.onchange=async()=>{
    planMode.disabled=true;
    planRevision++;
    try {
      const r=await fetch(url,{method:'POST',body:new URLSearchParams({planMode:planMode.value})});
      if(!r.ok || (await r.json()).planMode!==planMode.value) throw Error();
      savedMode=planMode.value;
    } catch {
      planMode.value=savedMode;
      warn('装船计划框切换失败，请重试');
    } finally {
      planRevision++;
      planMode.disabled=false;
    }
  };
  const feeds = card.querySelector('details'), feedList = feeds.querySelector('.streams');
  const yard = card.querySelector('.yard');
  const blocks = yard.querySelector('select');
  let lastYard, blockSignature, refreshTimer, seq=0;
  blocks.onchange = () => {
    clearTimeout(refreshTimer);
    yard.querySelector('table').replaceChildren();
    lastYard = undefined;
    refresh();
  };
  function showYard(y, yards={}) {
    yard.hidden = !y;
    if (!y) { lastYard = undefined; return; }
    const names=Object.keys(yards).sort();
    const signature=JSON.stringify(names.map(k=>[k,yards[k].count,yards[k].failed]));
    if (signature!==blockSignature) {
      blockSignature=signature;
      const old=blocks.value;
      blocks.replaceChildren(new Option('自动跟随箱区',''),...names.map(k=>{
        const b=yards[k];
        return new Option(k+' · '+(b.updated?b.count+' 箱':'等待查询')+(b.failed?'（重试中）':''),k);
      }));
      blocks.value=names.includes(old)?old:'';
    }
    blocks.hidden=!names.length;
    yard.querySelector('.progress').textContent=names.length?
      '已查询 '+names.filter(k=>yards[k].updated).length+' / '+names.length+' 个作业区':'';
    const stamp = [y.block,y.updated,y.failed,!!y.bays,y.mapped,y.error].join('/');
    if (stamp === lastYard) return;
    lastYard = stamp;
    const summary = yard.querySelector('summary'), table = yard.querySelector('table');
    table.replaceChildren();
    summary.textContent = y.block+' 堆场 · ';
    const failure=typeof y.error==='string' && y.error ? '查询失败 · '+y.error : '查询失败，等待重试';
    if (!y.updated || !y.bays) {
      summary.textContent += y.failed ? failure : y.error ? '场景加载失败' : '等待加载';
      return;
    }
    const order = (a,b) => a.localeCompare(b,'zh-CN',{numeric:true});
    const bays = Object.keys(y.bays).sort(order);
    const lanes = [...new Set(Object.values(y.bays).flatMap(b => Object.keys(b)))].sort(order);
    summary.textContent += y.count+' 箱 · '+bays.length+' 贝 · '+new Date(y.updated).toLocaleTimeString('zh-CN',{timeZone:'Asia/Shanghai',hour12:false});
    if (y.stale) summary.textContent+=' · 上次数据';
    if (y.failed) summary.textContent+=' · '+failure;
    if (y.mapped===null) summary.textContent+=' · 未匹配模型';
    else if (y.mapped!=null && y.mapped!==y.count) summary.textContent+=' · 已映射 '+y.mapped+' 箱';
    table.createCaption().textContent = '格内数字为有箱层号，— 表示无记录';
    const header = table.insertRow();
    for (const label of ['贝',...lanes.map(l=>l+'排')]) header.insertCell().textContent = label;
    for (const bay of bays) {
      const row = table.insertRow();
      row.insertCell().textContent = bay;
      for (const lane of lanes) row.insertCell().textContent = y.bays[bay][lane]?.slice().sort(order).join('·') || '—';
    }
  }
  const feedSearch=feeds.querySelector('input'), matches=feeds.querySelector('.feed-filter span');
  const feedRefresh=feeds.querySelector('.feed-refresh');
  const [feedState,feedTraffic,feedTiming]=feeds.querySelector('.feed-stats').children;
  const noMatches=feedList.firstElementChild, feedRows=new Map();
  const feedClock=new Intl.DateTimeFormat('zh-CN',{hour:'2-digit',minute:'2-digit',second:'2-digit',fractionalSecondDigits:3,
    hourCycle:'h23',timeZone:'Asia/Shanghai'});
  const feedNumber=new Intl.NumberFormat('zh-CN',{maximumFractionDigits:2});
  const feedErrors={rejected:'服务端已拒绝',timeout:'确认超时',send_failed:'发送失败',capacity:'连接容量不足'};
  const hasSession=v=>Number.isInteger(v.session) && v.session>0;
  let latestFeeds, rowTimer, rowRequest;
  function stopRowRefresh() {
    clearTimeout(rowTimer);
    rowRequest?.abort();
    rowRequest=null;
  }
  function refreshRows(topics) {
    stopRowRefresh();
    const fast=feeds.open && !feeds.hidden && !form.parentElement.hidden && !document.hidden &&
      Number.isFinite(latestFeeds?.now) && topics.length>0 && topics.length<=8;
    feedRefresh.textContent=fast?'筛选结果约 1 秒刷新 · 汇总约 5 秒刷新':'订阅列表和汇总约 5 秒刷新';
    if(!fast) return;
    const params=new URLSearchParams();
    for(const topic of topics) params.append('topic',topic);
    rowRequest=new AbortController();
    const {signal}=rowRequest;
    async function poll() {
      try {
        const response=await fetch(url+'?'+params,{cache:'no-store',signal});
        if(!response.ok) throw Error();
        const data=await response.json();
        if(signal.aborted) return;
        for(const topic of topics) {
          if(Object.hasOwn(data.streams,topic)) updateStream(topic,data.streams[topic],data.now);
        }
        feedRefresh.textContent='筛选结果约 1 秒刷新 · 汇总约 5 秒刷新';
      } catch {
        if(!signal.aborted) feedRefresh.textContent='筛选结果更新失败，正在重试';
      } finally {
        if(!signal.aborted) rowTimer=setTimeout(poll,1000);
      }
    }
    rowTimer=setTimeout(poll,1000);
  }
  function filterFeeds() {
    const query=feedSearch.value.trim().toLowerCase();
    const topics=[];
    for(const [topic,{row,search}] of feedRows) {
      row.hidden=!search.includes(query);
      if(!row.hidden) topics.push(topic);
    }
    matches.textContent=topics.length+'/'+feedRows.size+' 个主题';
    noMatches.hidden=topics.length>0;
    refreshRows(query?topics:[]);
  }
  feedSearch.addEventListener('input',()=>{filterFeeds();feedList.scrollTop=0;});
  function updateStream(topic,v,now) {
    let entry=feedRows.get(topic);
    if(!entry) {
      // Keep existing rows in place across polls, even as new devices appear.
      const row=document.createElement('div'), heading=document.createElement('div');
      const badge=document.createElement('span'), detail=document.createElement('div');
      row.className='stream';
      heading.className='stream-heading';
      heading.append(topic,badge);
      row.append(heading,detail);
      feedList.append(row);
      entry={row,badge,detail};
      feedRows.set(topic,entry);
    }
    const session=hasSession(v)?'连接 '+v.session:'';
    // Old snapshots grouped timeouts and send failures under "rejected".
    const error=!session && v.status==='rejected' ? '已拒绝' : Object.hasOwn(feedErrors,v.status) ? feedErrors[v.status] : '';
    entry.badge.textContent=error || (v.granted?'已订阅':v.status==='pending'?'待确认':'未确认');
    entry.search=[topic,v.device,session,entry.badge.textContent].join(' ').toLowerCase();
    entry.badge.toggleAttribute('data-empty',!v.granted || !v.count);
    entry.badge.toggleAttribute('data-rejected',!!error);
    const stats=[v.count?'累计 '+feedNumber.format(v.count)+' 包':'未收到'];
    if(session) stats.unshift(session);
    if(Number.isFinite(v.rate)) stats.push(feedNumber.format(v.rate)+' 包/秒');
    if(Number.isFinite(v.last)) {
      stats.push('最后接收 '+feedClock.format(v.last));
      if(Number.isFinite(now) && now-v.last>=2000 && topic.startsWith('real_data/receipt/'))
        stats.push('已 '+((now-v.last)/1000).toFixed(1)+' 秒未收直报');
    }
    const gaps=packetGaps(v);
    entry.detail.textContent=stats.join(' · ')+(gaps?'\n收包间隔 '+gaps:'');
  }
  feeds.addEventListener('toggle',()=>{
    if(feeds.open && latestFeeds) showFeeds(latestFeeds);
    else stopRowRefresh();
  });
  document.addEventListener('visibilitychange',()=>{if(feeds.open) filterFeeds();});
  function showFeeds(data) {
    stopRowRefresh();
    latestFeeds=data;
    const entries=Object.entries(data.streams || {});
    feeds.hidden=!entries.length;
    if(!entries.length) return;
    const granted=entries.filter(([,v])=>v.granted).length;
    const seen=entries.filter(([,v])=>v.count>0).length;
    const devices=new Set(entries.map(([,v])=>v.device).filter(Boolean));
    const registered=new Set(entries.filter(([,v])=>v.registered).map(([,v])=>v.device));
    feeds.querySelector('summary').textContent=(data.transport || 'MQTT')+' 只读 · 已订阅 '+granted+'/'+entries.length+
      (devices.size?' · 已发现 '+devices.size+' 台设备':' · 已收包 '+seen+' 个主题');
    if(!feeds.open) return;
    const sessions=new Map(), failures={rejected:0,timeout:0,send_failed:0,capacity:0};
    let pending=0;
    for(const [,v] of entries) {
      if(Object.hasOwn(failures,v.status)) failures[v.status]++;
      else if(!v.granted) pending++;
      if(!hasSession(v)) continue;
      if(!sessions.has(v.session)) sessions.set(v.session,{granted:0,total:0});
      const group=sessions.get(v.session);
      group.total++;
      if(v.granted) group.granted++;
    }
    const lines=[];
    if(registered.size) lines.push('台账 '+registered.size+' 台 · 监视补充 '+(devices.size-registered.size)+' 台');
    lines.push('已收包 '+seen+' 个主题 · 待确认 '+pending+' · 拒绝 '+failures.rejected);
    const errors=Object.keys(failures).filter(k=>k!=='rejected' && failures[k]);
    if(errors.length) lines.push(errors.map(k=>feedErrors[k]+' '+failures[k]).join(' · '));
    if(sessions.size) lines.push([...sessions].sort(([a],[b])=>a-b)
      .map(([id,s])=>'连接 '+id+' 已订阅 '+s.granted+'/'+s.total).join(' · '));
    feedState.textContent=lines.join('\n');
    const total=(key,unit)=>{
      const samples=entries.map(([,v])=>v[key]).filter(Number.isFinite);
      if(!samples.length) return '';
      const n=key==='maxMs'?Math.max(...samples):samples.reduce((a,b)=>a+b,0);
      return feedNumber.format(n)+' '+unit;
    };
    const traffic=[total('rate','包/秒'),total('kbps','kbps 载荷')].filter(Boolean);
    const busy=total('busyMs','ms/秒'), peak=total('maxMs','ms');
    feedTraffic.textContent=traffic.length?'近 5 秒 · '+traffic.join(' · '):'';
    feedTiming.textContent=busy || peak ? ['本机回调耗时',busy,peak && '单次最高 '+peak].filter(Boolean).join(' · '):'';
    for(const [topic,entry] of feedRows) {
      if(Object.hasOwn(data.streams,topic)) continue;
      entry.row.remove();
      feedRows.delete(topic);
    }
    for(const [topic,v] of entries) updateStream(topic,v,data.now);
    filterFeeds();
  }
  const toggle = card.querySelector('header button');
  toggle.onclick = () => {
    form.parentElement.hidden = !form.parentElement.hidden;
    toggle.textContent = form.parentElement.hidden ? '+' : '−';
    if(feeds.open) filterFeeds();
  };
  for(const name of ['RTG','QC','ITK','AIV','OTK','ECH','SHIP']) {
    type.add(new Option(({QC:'STS / QC',SHIP:'货船'})[name] || name,name));
  }
  const details = installLiveDetails(card, url, focus);
  let selectionRevision=0, pendingFocus=null, switching=false;
  // A conversational action awaits its own camera request and first detail,
  // never a subsequent status poll or another viewer's selected device.
  let awaitedFocus=null;
  card.awaitFocus=(key,start,signal)=>new Promise((resolve,reject)=>{
    const cancel=()=>finish('已取消定位');
    const finish=message=>{
      signal.removeEventListener('abort',cancel);
      if(awaitedFocus?.finish===finish) awaitedFocus=null;
      if(message) reject(Error(message)); else resolve();
    };
    if(signal.aborted) return cancel();
    signal.addEventListener('abort',cancel,{once:true});
    awaitedFocus={key,signal,finish};
    try {start();} catch(e) {finish(e.message);}
    if(awaitedFocus?.finish===finish) finish('未能发起设备定位');
  });
  window.addEventListener('smartport-monitor-pick', e=>{
    // The scene inspector clears its previous hit before resolving a new one.
    if(!e.detail && card.hdt?.shipsActive?.()) return;
    if(card.hdt?.deviceKey?.(e.detail)) return focus(e.detail);
    selectionRevision++;
    pendingFocus?.requested?.finish('已取消定位');
    pendingFocus=null;
    card.hdt?.changingDevice?.(null);
    details(e.detail);
  });
  window.addEventListener('smartport-monitor-follow', e=>focus(e.detail));
  let items = [], signature = '', messageUntil = 0;
  const filtered = () => items.filter(([,model]) => !type.value || model === type.value);
  const motionLabel = state => state==='live'?' · PLC 联动':state==='held'?' · 姿态保持':'';
  const options = () => {
    const group = filtered();
    const next = JSON.stringify(group.map(item=>[item[0],item[1],item[14],item[15],item[16]==='held']));
    if(next === signature) return;
    signature = next;
    list.replaceChildren(...group.map(item=>new Option(
      item[1]==='SHIP' ? item[15] || '货船' : item[1]+(item[16]==='held'?' · 定位暂缺':motionLabel(item[14])),item[2])));
  };
  type.onchange = () => {
    field.value='';
    field.placeholder=type.value==='SHIP'?'船名或船舶代码':'输入或选择编号';
    field.setAttribute('aria-label',type.value==='SHIP'?'船名或船舶代码':'设备编号');
    options();
    field.focus();
  };
  function warn(text) {
    note.textContent=text;
    messageUntil=Date.now()+3000;
    if(!document.body.classList.contains('hd-console')) card.hdt?.notify?.(text);
  }
  async function focus(key) {
    // Serialize shared camera changes and skip superseded map selections.
    const requested=awaitedFocus?.key===key?awaitedFocus:null;
    if(requested) awaitedFocus=null;
    if(card.hdt?.shipView?.(key)) card.hdt.shipTarget(key);
    else card.hdt?.prepareFocus?.(key);
    pendingFocus?.requested?.finish('已切换定位目标');
    pendingFocus={key,revision:++selectionRevision,requested};
    card.hdt?.changingDevice?.(key);
    if(items.some(row=>row[0]===key && row[12]==='off_surface')) {
      pendingFocus=null;
      card.hdt?.changingDevice?.(null);
      details(key);
      requested?.finish('该设备定位超出场景范围');
      warn('定位超出场景范围，已打开设备记录');
      return;
    }
    if(switching) return;
    switching=true;
    while(pendingFocus) {
      const {key,revision,requested}=pendingFocus;
      pendingFocus=null;
      try {
        if(card.roam?.active) {
          await card.roam.exit();
          if(revision!==selectionRevision) continue;
        }
        const params=new URLSearchParams({key});
        const shipView=card.hdt?.shipView?.(key);
        if(shipView) params.set('shipView','top');
        else {
          const mode=card.hdt?.deviceView?.(key);
          if(mode) params.set('deviceView',mode);
        }
        const timeout=AbortSignal.timeout(10000);
        const signal=requested?AbortSignal.any([timeout,requested.signal]):timeout;
        if(signal.aborted) continue;
        const r = await fetch(url, {method:'POST',body:params,signal});
        if(revision!==selectionRevision || signal.aborted) continue;
        if(!r.ok) {
          if(shipView) card.hdt.shipError('船舶定位已失效或当前无权限');
          requested?.finish('目标已离线或当前无定位权限');
          warn(key.startsWith('worker/')?'人员定位已失效或当前无权限':'设备已离线或当前无权限');continue;
        }
        messageUntil=0;
        const ready=details(key==='overview' ? null : key,true);
        if(params.has('deviceView')) card.hdt.deviceTarget(key);
        if(requested) Promise.resolve(ready).then(ok=>requested.finish(
          revision!==selectionRevision?'已切换定位目标':key==='overview'||ok?'':'暂时无法读取目标详情'));
      } catch {
        requested?.finish('查看器连接中断');
        if(revision===selectionRevision && !requested?.signal.aborted) {
          if(card.hdt?.shipView?.(key)) card.hdt.shipError('查看器连接中断');
          warn('查看器连接中断');
        }
      } finally {
        if(revision!==selectionRevision) requested?.finish('已切换定位目标');
        if(revision===selectionRevision) card.hdt?.changingDevice?.(null);
      }
    }
    switching=false;
  }
  form.onsubmit = event => {
    event.preventDefault();
    const query=field.value.trim().toUpperCase();
    const matches = filtered().filter(item=>item[2].toUpperCase()===query ||
      (item[1]==='SHIP' && item[15] && item[15].toUpperCase()===query));
    if(matches.length!==1) return warn(matches.length ?
      (matches.every(item=>item[1]==='SHIP')?'船名重复，请选择船舶代码':'请先选择设备类型') :
      (type.value==='SHIP'?'未找到这艘船，请从列表选择':'未找到该编号，请从列表选择'));
    focus(matches[0][0]);
  };
  for(const button of form.querySelectorAll('[data-key]')) button.onclick = () => focus(button.dataset.key);
  for(const event of ['keydown','keyup','keypress','pointerdown','pointerup','mousedown','mouseup','wheel'])
    card.addEventListener(event,e=>e.stopPropagation());
  function unavailable(message, signedOut=false) {
    card.snapshot=null;
    card.hdt?.overview(null);
    card.roam?.disconnect();
    workerStatus.hidden=true;
    planLabel.hidden=true;
    showFeeds({});
    showYard(null);
    items=[];
    options();
    status.title='';
    status.textContent=message;
    login.hidden=!signedOut;
    note.textContent=signedOut ? '请重新登录查看实时画面' : '数据暂停更新，正在重试';
    if(signedOut) details(null);
  }
  async function refresh() {
    const current=++seq, revision=planRevision;
    try {
      const r = await fetch(blocks.value?url+'?block='+encodeURIComponent(blocks.value):url,{cache:'no-store'});
      if (current!==seq) return;
      if(r.status===503 || r.status===401) {
        unavailable(r.status===401?'会话已失效':'正在加载设备…', r.status===401);
        refreshTimer=setTimeout(refresh,overviewInterval);
        return;
      }
      if(!r.ok) throw Error();
      const data = await r.json();
      if (current!==seq) return;
      if(data.replay) {
        status.textContent='任务回放 · '+data.replay.machine;
        card.hdt?.overview(data);
        refreshTimer=setTimeout(refresh,1000);
        return;
      }
      card.roam?.connect();
      login.hidden=true;
      showFeeds(data);
      showYard(data.yard,data.yards);
      workerStatus.hidden=!data.workers;
      workerStatus.textContent=workerLabel(data.workers);
      workerStatus.style.color=data.workers?.state==='live'?'#c0f583':'#ffd186';
      if(revision===planRevision && !planMode.disabled) {
        planLabel.hidden=!data.planMode || !data.devices.some(item=>item[1]==='SHIP');
        if(!planLabel.hidden) savedMode=planMode.value=data.planMode;
      }
      items=data.devices.sort((a,b)=>a[2].localeCompare(b[2]));
      card.snapshot=data;
      card.hdt?.overview(data);
      options();
      status.textContent=(data.link==='subscribed'?'实时 · ':'等待数据 · ')+items.length+' 个对象'+
        (data.fps>0?' · Kit '+Math.round(data.fps)+' FPS':'');
      status.title='Kit 视口渲染帧率'+(data.frameP95Ms>0?
        ' · 最近采样中 95% 的主循环间隔不超过 '+Math.ceil(data.frameP95Ms)+' 毫秒':'');
      const active=items.find(item=>item[0]===data.focus);
      if(Date.now()>messageUntil) note.textContent=active?.[1]==='SHIP'
        ? '跟随货船 · '+[active[15],active[2]].filter(Boolean).join(' · ')+(active[3]?'':' · 定位待核实')
        : active
        ? '跟随 '+active[1]+' '+active[2]+(active[16]==='held'?' · 保持上次位置':active[3]?'':' · 状态待核实')+
          motionLabel(active[14])+
          (active[4]?' · '+active[4].replace('Yard_', '箱区 ').replace('quay','岸线')+' 横向校正 '+Math.abs(active[5]).toFixed(2)+' m':'')+
          (active[0].startsWith('vehicle/') ? (active[6]?' · '+(active[10]==='reported'?'':'推定 ')+active[6]+' 车道 · 横移 '+active[7]+' m':' · 未匹配车道'):'')+
          (active[8]?' · 车距校正 '+Math.abs(active[8])+' m':'')+
          (active[11]?' · 上报箱位 '+active[11]:'')+
          (active[13]?' · 端部校正 '+Math.abs(active[13]).toFixed(2)+' m':'')+
          (active[12]==='off_surface'?' · 定位超出场景范围，暂停显示':
            active[12]==='no_track'?' · 箱区无适配轮道，仅标点':
            active[12]==='unresolved'?' · 轮道位置待核实，仅标点':active[9]?' · 位置待核实，显示橙色标记':'')
        : data.focus?.startsWith('worker/') ? '正在跟随工人 · 点击全景退出跟随'
        : data.focus ? '等待 '+data.focus.slice(data.focus.indexOf('/')+1)+' 定位 · 保持当前视角'
        : '单击设备或货船查看详情 · 未同步箱区保留场景布置';
    } catch {if(current!==seq) return;unavailable('监视服务不可用');}
    refreshTimer=setTimeout(refresh,overviewInterval);
  }
  refresh();
  return card;
}

function workerLabel(workers) {
  if(!workers) return '';
  const {state,count,total}=workers;
  if(state==='live') return '人员定位 · 绿圈 '+count+' 处'+(count<total?' · 未显示 '+(total-count)+' 条':'')+' · 点击工人查看信息';
  const invalid={time:'定位时间缺失或格式未识别',age:'定位已过期或时钟偏差过大',
    coordinate:'经纬度缺失或越界',offline:'离线或无效'};
  if(state==='invalid' && invalid[workers.reason]) return '人员定位 · '+total+' 条记录均未显示 · '+invalid[workers.reason];
  const reason={pending:'查询中',empty:'接口未返回记录',invalid:'暂无有效地面点位',
    stale:'数据已过期',error:'IECS 查询失败'};
  return '人员定位 · '+(reason[state] || '数据不可用');
}

function installPlaybackRate(video, label) {
  if (!video || !(video.requestVideoFrameCallback || video.getVideoPlaybackQuality)) return;
  let previous, pending, timer;
  const playing = () => !document.hidden && video.srcObject && video.srcObject.active !== false &&
    video.readyState >= 2 && video.videoWidth && !video.paused && !video.ended;
  function reset() {
    if (pending != null) video.cancelVideoFrameCallback(pending);
    previous = pending = null;
    if (!label.hidden) label.hidden = true;
  }
  function sample() {
    if (!playing()) return reset();
    const stream = video.srcObject;
    // Discard a stalled callback or a count carried over from a different stream.
    if (pending != null || previous?.stream !== stream) reset();
    function record(frames, time) {
      pending = null;
      if (!playing() || stream !== video.srcObject || !Number.isFinite(frames)) return reset();
      const elapsed = time - previous?.time;
      if (elapsed >= 500 && elapsed <= 2000 && frames >= previous.frames) {
        const text = '播放 '+Math.round(1000 * (frames-previous.frames) / elapsed)+' FPS';
        if (text !== label.textContent) label.textContent = text;
        if (label.hidden) label.hidden = false;
      } else if (!label.hidden) label.hidden = true;
      previous = {stream, frames, time};
    }
    // One callback per second reads the cumulative compositor count. No
    // per-frame JS loop, network polling or reliance on the display refresh rate.
    if (video.requestVideoFrameCallback) {
      pending = video.requestVideoFrameCallback((now, frame) =>
        record(frame.presentedFrames, frame.presentationTime ?? now));
    } else {
      const quality = video.getVideoPlaybackQuality();
      record(quality.totalVideoFrames - quality.droppedVideoFrames, performance.now());
    }
  }
  function visibilityChanged() {
    clearInterval(timer);
    reset();
    if (!document.hidden) {
      sample();
      timer = setInterval(sample, 1000);
    }
  }
  document.addEventListener('visibilitychange', visibilityChanged);
  video.addEventListener('emptied', reset);
  video.addEventListener('pause', reset);
  visibilityChanged();
}

function releaseLabel(event) {
  if(!event) return '';
  const kind=({deck:'甲板落箱，待船图确认',hold:'舱内放箱推定，待船图确认',land:'陆侧开锁',
    returned:'放回原船位',unmatched:event.marker==='point'?'青色十字标示开锁位置，箱位未确认':'已开锁，落点未确认'})[event.kind];
  if(!kind) return '';
  const stamp=Number.isFinite(event.received)?new Date(event.received).toLocaleTimeString(
    'zh-CN',{hour12:false,timeZone:'Asia/Shanghai'}):'';
  return [stamp,kind,event.obstruction?'与模型'+event.obstruction+'重叠':'',event.truck?'集卡 '+event.truck+'（推定）':'',
    event.height_offset_m?'连续着箱推定 · 高度修正 '+event.height_offset_m.toFixed(2)+' m':'',event.ship,(event.slots||[]).join(' / '),
    event.target?'任务目标 '+event.target:'',event.observedHold?'舱内推定箱位 '+event.observedHold:''].filter(Boolean).join(' · ');
}

function hatchFields(states) {
  if(!Array.isArray(states)) return [];
  if(!states.length) return [['舱盖板','状态未知 · 暂无开合依据']];
  const reasons={entry:'吊具舱内着箱',hold:'舱内放箱',deck:'甲板落箱',confirmed:'甲板装船任务完成'};
  const ordered=[...states].sort((a,b)=>Number(b.open)-Number(a.open)||b.received-a.received);
  return ordered.map(h=>{
    const label=[h.ship,String(h.bay).padStart(2,'0')+' 贝舱盖板'].filter(Boolean).join(' ');
    const stamp=new Date(h.received).toLocaleTimeString('zh-CN',{hour12:false,timeZone:'Asia/Shanghai'});
    return [label,[h.open?'局部开启（推定）':'对应盖板已合（推定）',
      h.supportRetained?'箱下盖板保留支撑':'',h.crane,reasons[h.reason],stamp]
      .filter(Boolean).join(' · '),h.open?'highlight':''];
  });
}

function vesselFields(d) {
  const i=d.info || {}, rows=[];
  const present=v=>v!=null && String(v).trim()!=='';
  const add=(label,value,kind)=>{
    if(present(value)) rows.push([label,value,kind]);
  };
  const pair=(label,a,b,join=' / ',suffix='')=>{
    if(present(a)||present(b)) add(label,(present(a)?a:'—')+join+(present(b)?b:'—')+suffix);
  };
  const moment=value=>{
    if(!present(value)) return '';
    if(typeof value==='string'&&!/^\d{13}$/.test(value)) return value.replace(/(\d)T(\d)/,'$1 $2');
    const date=new Date(Number(value));
    return Number.isFinite(date.getTime()) ? date.toLocaleString('zh-CN',{hour12:false,timeZone:'Asia/Shanghai'}) : '';
  };
  add('船舶状态',i.status || '待核实','highlight');
  add('船期查询失败',i.vesselError,'warning');
  if(i.berthHeld) add('泊位定位','定位暂缺，沿用本船期上次泊位');
  add('船舶代码',i.vslEnname || d.name);
  add('英文船名',i.vesselEnName);
  pair('进 / 出航次',i.scdIvoyage,i.scdEvoyage);
  pair('长 × 宽',i.shipLength ?? i.shipLengthUsed,i.shipWidth ?? i.shipWidthUsed,' × ',' m');
  pair('泊位起止',i.vbtAstpst,i.vbtAedpst,' – ',' m');
  if(Array.isArray(i.bridgeBetween)) add('驾驶楼位置',i.bridgeBetween.join(' 与 ')+' 贝之间（结构推定）');
  else if(i.bridgeBetween===null) add('驾驶楼位置','按通用船模估算');
  const corrections=Object.entries(i.bayAdjustments || {});
  if(corrections.length) add('贝位校准',corrections.map(([b,m])=>b+' 贝 '+(m>=0?'+':'')+m.toFixed(2)+' m').join(' · ')+'（正值向船尾）');

  rows.push(['岸桥作业',null,'section']);
  rows.push(...hatchFields(i.hatches));
  if(Array.isArray(i.cranes) && i.cranes.length) add('跟随岸桥',i.cranes,'cranes');
  for(const [name,m] of Object.entries(d.spreaders || {})) {
    const size=m.display_size_ft ? m.display_size_ft+' 英尺'+(m.size_source==='plc'?'':'（参考）') : '';
    const lock=m.locked==null?'旋锁过渡':m.locked?'闭锁':'开锁';
    const load=m.load_count===2?'双箱':m.load==='ship'?'已抓取船箱':m.load?'带箱（估算）':m.landed?'已着箱':'';
    add(name+' 吊具',[size,lock,load].filter(Boolean).join(' · '));
    if(m.bridge_guard) add(name+' 模型避让',m.bridge_guard.ship+' · '+m.bridge_guard.part,'warning');
    if(m.last_release?.ship && m.last_release.ship===d.name && m.last_release.schedule===String(i.scheduleId||i.vbtScdId||''))
      add(name+' 最近放箱',releaseLabel(m.last_release));
  }
  add('返回任务数',present(i.taskCount)?i.taskCount+' 条':'暂未取得');
  pair('装船 / 卸船',i.loading,i.discharging,' / ',' 条');
  pair('作业中 / 完成',i.working,i.finished,' / ',' 条');
  if(i.plannedSlots>0 || (present(i.taskCount) && present(i.plannedSlots))) add('装船目标箱位',i.plannedSlots+' 个');
  if(i.planMode==='off') add('黄色计划框','已隐藏');
  else if(i.planRendered>0 || (i.plannedSlots>0 && i.planRendered===0))
    add('黄色计划框',i.planMode==='active'&&!i.activePlans?'暂无明确的甲板作业目标':
      i.planRendered+' 个'+(i.activePlans?' · 亮黄 '+i.activePlans+' 个当前目标':''));
  if(Array.isArray(i.taskSample)) {
    for(const task of i.taskSample.slice(0,3)) {
      const label=[task.crane,task.type].filter(present).join(' · ');
      add(label || '任务样例',[task.slot,task.status].filter(present).join(' · '),'sample');
    }
  }
  add('任务更新',moment(i.tasksUpdated));

  rows.push(['船图与箱位',null,'section']);
  add('船图查询失败',i.pictureError,'warning');
  const fromTasks=i.pictureCount>0 && (i.pictureTotal===0 || i.pictureSource==='已完成装船任务');
  add(fromTasks?'任务可定位':'船图可定位',present(i.pictureCount)?i.pictureCount+' 个':'暂未取得','highlight');
  if(present(i.pictureTotal)) add('船图记录',i.pictureTotal+' 条');
  if(i.inboundConflicts>0) add('进口船图冲突',i.inboundConflicts+' 个箱位与装船计划重叠，暂不显示原箱');
  if(present(i.pictureCount) || i.deckEstimated>0) {
    pair('甲板显示 / 舱内',i.deckRendered,i.holdCount,' / ',' 箱');
    if(i.cutawayCount>0) add('舱口作业',i.cutawayCount+' 个甲板箱暂时隐藏，仍计入甲板数量');
    if(i.deckEstimated>0) add('待船图确认',i.deckEstimated+' 箱（已计入甲板显示）');
  }
  if(i.deckAdjusted>0) add('甲板高度校正',i.deckAdjusted+' 箱按已知支撑面显示，原船图层号保留');
  if(i.deckUnseated>0) add('支撑待核实',i.deckUnseated+' 箱仅在船图中保留');
  if(i.holdCount>0 && present(i.holdRendered)) add('舱内实箱显示',i.holdRendered+' 箱 · 船图及已完成任务');
  if(i.holdEstimated>0) add('舱内待确认',i.holdEstimated+' 箱 · 青色轮廓，未计入船图');
  if(Number.isFinite(i.holdFloorZ)) add('舱底高度',i.holdFloorZ.toFixed(2)+' m（模型估算）');
  if(present(i.pictureCount)) {
    if(present(i.deckRendered) && present(i.holdCount)) {
      const skipped=i.pictureCount-i.deckRendered-i.holdCount+(i.deckEstimated||0);
      if(skipped>0) add('未绘制甲板箱',skipped+' 箱 · 待核实');
    }
    if(i.removed>0) add('已卸剔除',i.removed+' 条');
    if(i.unknownSlots>0 || i.duplicateSlots>0) pair('位置无效 / 重复',i.unknownSlots,i.duplicateSlots,' / ',' 条');
  }
  add('箱位来源',fromTasks?'已完成装船任务':i.pictureTotal>0?
    (present(i.taskCount)?'进口船图＋任务修正':'进口船图'):i.pictureSource);
  add('船图更新',moment(i.pictureUpdated));
  if(i.pictureTotal>0) add('数据范围','进口船图和已收到的作业信息，可能缺少接入前的装卸记录');

  if([i.vbtAbthdt,i.vbtAdptdt,i.vbtAbthdirect,i.headingDeg,i.vslDeckmaxrows,i.vslDeckmaxtiers,
      i.vslHatchmaxrows,i.vslHatchmaxtiers,i.placement].some(present))
    rows.push(['靠泊与船型',null,'section']);
  add('实际靠泊',moment(i.vbtAbthdt));
  add('离泊时间',moment(i.vbtAdptdt));
  add('船头朝向码',i.vbtAbthdirect);
  if(Number.isFinite(i.headingDeg)) add('模型艏向',i.headingDeg.toFixed(1)+'°');
  pair('甲板最大排 / 层',i.vslDeckmaxrows,i.vslDeckmaxtiers);
  pair('舱内最大排 / 层',i.vslHatchmaxrows,i.vslHatchmaxtiers);
  add('场景对齐',i.placement);
  return rows;
}

function yardPosition(p) {
  return p && p.block+' 区 '+p.bay+' 贝 '+p.row+' 排 '+p.level+' 层';
}

function craneActivity(d) {
  const info=d.info || {}, m=d.motion;
  if(!['RTG','QC'].includes(d.model) || d.link!=='subscribed' || info.trackingState==='held') return [];
  const age=d.now-(info.positionReceived ?? d.timestamp);
  const plcAge=d.now-d.plc?.received;
  const live=m?.state==='live' && plcAge>=0 && plcAge<3000;
  if(d.model==='QC') {
    if(!live || !(m.locked===true || m.load || m.landed)) return [];
    const state=m.locked==null?'旋锁过渡':m.locked?'闭锁':'开锁';
    const rows=[['PLC 实时 · 海侧'+state+(m.landed?' · 已着箱':''),null,'task-name']];
    if(m.hatch_ship) rows.push(['作业舱口',m.hatch_ship]);
    if(m.load) rows.push(['随吊箱',m.load==='ship'?'匹配船图箱位':'闭锁估算，箱号未确认']);
    return rows;
  }
  const working=age>=-1000 && age<8000 && String(info.sosWorkStatus)==='1';
  if(!working && !(live && m.locked===true)) return [];
  const rows=[[working?'设备直报 · 作业中':'PLC 实时 · 吊具闭锁',null,'task-name']];
  if(live) {
    const lock=m.locked==null?'旋锁过渡':m.locked?'闭锁':'开锁';
    const move=m.landed?'已着箱':({up:'起升',down:'下降',across:'小车横移'})[m.travel];
    const size=m.size_ft?m.size_ft+' 英尺':'';
    rows.push(['吊具状态',[size,lock,move].filter(Boolean).join(' · ')]);
    if(m.load_origin) rows.push(['匹配取箱位',yardPosition(m.load_origin)]);
  }
  if(d.slot && age>=-1000 && age<8000)
    rows.push(['当前作业位置',d.slot+(live && m.aligned_row?' · '+m.aligned_row+' 排':'')]);
  return rows;
}

function taskFields(d) {
  const tasks=d.tasks;
  if(!tasks || d.model==='SHIP' || d.info?.trackingState==='held') return [];
  const {state,updated}=tasks;
  const date=new Date(Number(updated));
  const time=updated && Number.isFinite(date.getTime())
    ? (state==='stale'?'上次更新 ':'任务更新 ')+date.toLocaleTimeString('zh-CN',{hour12:false,timeZone:'Asia/Shanghai'}) : '';
  const rows=[['当前任务',time,'task-time']];
  const messages={
    loading:'正在查询任务…', idle:'暂无执行中任务', unconfirmed:'任务状态待确认',
    unavailable:'任务查询失败，等待重试', stale:'任务数据已过期，等待更新',
    disabled:'未启用任务查询', unsupported:'该设备暂无任务接口'
  };
  const items=(state==='active' || state==='unconfirmed') && Array.isArray(tasks.items)
    ? tasks.items.slice(0,3) : [];
  if(state!=='active' || !items.length) {
    const activity=craneActivity(d);
    rows.push(...activity);
    let note=Object.hasOwn(messages,state)? messages[state] : '任务状态待确认';
    if(activity.length && state==='idle')
      note='IECS 暂未匹配执行指令'+(d.model==='RTG' && !d.info.taskId?'，设备未报任务号':'');
    rows.push([note,null,activity.length || ['unconfirmed','unavailable','stale'].includes(state)?'task-note':'task-state']);
  }
  const add=(name,value)=>{
    if(value!==undefined && value!==null && value!=='') rows.push([name,String(value)]);
  };
  const size=v=>v==='20*2'?'双 20 英尺':v?v+' 英尺':'';
  const join=(...parts)=>parts.filter(Boolean).join(' · ');
  const count=Math.max(tasks.count || 0,items.length);
  items.forEach((item,index)=>{
    const label=join(item.type, state==='active'?(item.stage || '执行中'):'', size(item.size));
    rows.push([(count>1?(index+1)+' / '+count+'  ':'')+(label || '任务信息'),null,
               state==='active'?'task-name':'task-note']);
    if(item.from && item.to) add('作业路线',item.from+' → '+item.to);
    else add(item.from?'起点':'终点',item.from || item.to);
    if(item.target!==item.to) add('目标场位',item.target);
    if(item.deckSlot) add('任务箱位',item.deckSlot==='front'?'前 20 尺（靠车头）':'后 20 尺（靠车尾）');
    add('第二箱',join(item.secondTarget,size(item.secondSize)));
    add('关联集卡',item.truck);
    add('船名',item.ship);
    add('航次',item.voyage);
    add('关号',item.move);
    add('作业工艺',item.workflow);
    add('任务编号',item.id);
  });
  if(items.length && count>items.length) rows.push(['另有 '+(count-items.length)+' 条任务',null,'task-state']);
  if(!items.some(item=>item.id===d.info.taskId)) add('直报任务号',d.info.taskId);
  return rows;
}

function lastPositionFields(d) {
  const rows=[];
  if(d.slot) rows.push(['上次箱位',d.slot]);
  if(d.number) rows.push(['上次车道',d.number+' 号'+(d.source==='reported'?'':'（推定）')]);
  if(d.info.longitude!=null) rows.push(['上次经度',d.info.longitude+'°']);
  if(d.info.latitude!=null) rows.push(['上次纬度',d.info.latitude+'°']);
  return rows;
}

function packetGaps(stream) {
  if(!Number.isFinite(stream?.gapMs)) return '';
  const duration=ms=>ms<1000?Math.round(ms)+' ms':(ms/1000).toFixed(3)+' 秒';
  return duration(stream.gapMs)+(Number.isFinite(stream.maxGapMs)?' · 近 5 秒最长 '+duration(stream.maxGapMs):'');
}

function blockedPoleStrip(d) {
  return d.poleStrip?.kind==='blocked' || d.pinReason==='poleStrip' ||
    (d.pin && !d.pinReason && d.obstacleGuard?.reason==='poleStrip');
}

function vehicleDiagnostics(d) {
  if(!['ITK','OTK','AIV','VEHICLE'].includes(d.model)) return [];
  const i=d.info, stream=d.directStream, rows=[];
  if(i.trackingState!=='held') {
    const reported=i.reportedLane ?? (i.vehicleLane || i.laneNum);
    const hasLane=reported!=null && String(reported).trim()!=='';
    const moved=d.poleStrip?.kind==='lane';
    const number=blockedPoleStrip(d)?null:moved?d.poleStrip.number:d.number;
    const mismatch=hasLane && number && String(reported)!==String(number);
    const outOfSync=Number.isFinite(i.laneTimestamp) && Math.abs(i.laneTimestamp-d.timestamp)>2000;
    rows.push(['上报车道',(hasLane?reported+' 号':'未上报')+(i.reportedRoad?' · 路段 '+i.reportedRoad:'')+
      (outOfSync?'（与定位相差超过 2 秒）':''),outOfSync?'warning':'']);
    rows.push([d.work_lane?'原匹配车道':'匹配车道',number?number+' 号'+
      (moved || d.source==='nearest' || d.laneCorrection?.kind==='lane'?'（推定）':''):'未匹配',mismatch?'warning':'highlight']);
    if(Number.isFinite(i.positionReceived) && Number.isFinite(d.timestamp)) {
      const lag=(i.positionReceived-d.timestamp)/1000;
      rows.push(['收报时差',lag.toFixed(3)+' 秒（含时钟差）']);
    }
  }
  if(stream) {
    const waiting=Number.isFinite(stream.last) && Number.isFinite(d.now)?Math.max(0,d.now-stream.last):null;
    const gaps=packetGaps(stream);
    if(gaps) rows.push(['直报收包间隔',gaps,stream.gapMs>=2000 || stream.maxGapMs>=2000?'warning':'']);
    if(waiting==null || waiting>=2000 || stream.last!==i.positionReceived || i.positionSource!=='real_data')
      rows.push(['距上次直报',waiting==null?'暂无收包记录':(waiting/1000).toFixed(2)+' 秒',waiting>=2000?'warning':'']);
  }
  return rows;
}

function liveFields(d) {
  if(d.model==='SHIP') return vesselFields(d);
  const i = d.info, rows = [];
  if(i.trackingState==='held') return [
    ['位置显示',d.pin?'上次位置冲突，显示橙色地面轮廓':'短时保持上次位置'], ...lastPositionFields(d)
  ];
  const add = (label,value) => {
    if(value!==undefined && value!==null && value!=='') rows.push([label,String(value)]);
  };
  const flag = v => v===true || v==='Y' ? '是' : v===false || v==='N' ? '否' : v;
  const meaning = (value, labels) => Object.hasOwn(labels,value) ? labels[value] : value;
  const decimal = v => Number.isFinite(Number(v)) ? Number(v).toFixed(2) : v;
  const stripBlocked=blockedPoleStrip(d);
  const stripMoved=!stripBlocked && d.poleStrip?.kind==='lane';
  add('定位来源',meaning(i.positionSource,{
    real_data:'车辆直报',device_state:'场机直报',qc_location_escalation:'桥吊直报',monitor_realMsg:'监视报文'
  }));
  if(Number.isFinite(i.positionReceived) && Number.isFinite(d.timestamp)) {
    const skew=(i.positionReceived-d.timestamp)/1000;
    const vehicle=['ITK','AIV','OTK','VEHICLE'].includes(d.model);
    if(!vehicle) add('收报时差',skew.toFixed(3)+' 秒');
    if(Number.isFinite(d.now)) {
      add('定位已接收',Math.max(0,(d.now-i.positionReceived)/1000).toFixed(2)+' 秒前');
      if(Math.abs(skew)>=3) add('时差说明','含设备与本机时钟差，不能直接当作网络延迟');
    }
  }
  if(Number.isFinite(i.businessTime) && Number.isFinite(d.timestamp))
    add('报文与业务时差',(d.timestamp-i.businessTime)+' 毫秒');
  if(i.positionDelta!=null) add('两路位置差',decimal(i.positionDelta)+' m'+(i.positionConflict?' · 保留监视定位':''));
  if(i.trackingState) add('位置显示',meaning(i.trackingState,{
    stale:'旧报文，保持上次位置',pending:'定位跳变，等待确认',aligning:'平滑过渡到车道'
  }));
  add('上报状态',i.colorMsg);
  add('出勤',flag(i.attendance));
  add('异常标志',flag(i.abnormal));
  if(d.model==='RTG' || d.model==='ECH') {
    add('上报箱位',d.slot || '未上报');
    if(d.gantryAdjustment!=null) add('大车沿轨修正',decimal(d.gantryAdjustment)+' m'+
      (d.alignedBay!=null?' · 对齐 '+d.alignedBay+' 贝':''));
    add('定位正常',flag(i.rtgLocationNormal));
    add('通信码',i.rtgCommstatus);
    add('在线状态码',i.onlineState);
    add('大车运行码',i.mgRunning);
    add('锁状态码',i.lockStatus);
    add('作业状态',meaning(i.sosWorkStatus,{1:'作业中',2:'等待指令',3:'作业异常',4:'设备故障'}));
    add('作业模式',meaning(i.sosWorkMode,{1:'自动',2:'远程辅助',3:'远程手动',4:'本地司机室'}));
  } else if(d.model==='QC') {
    if(d.issue?.startsWith('quay_')) {
      const reason = d.issue==='quay_end'?'超出轨道端点 '+decimal(d.railOverrun)+' m':
        d.issue==='quay_side'?'横向偏离轨道 '+decimal(Math.abs(d.railOffset))+' m':'轮组超出轨道端部';
      rows.push(['岸桥定位',reason+(d.offSurface?' · 已暂停显示模型':' · 仅标记位置'),'warning']);
    }
    add('作业类型',i.qcWorkType);
    add('定位正常',flag(i.qcLocationNormal));
    add('通信码',i.qcCommstatus);
    add('移贝状态码',i.moveBayStatus);
    add('桥吊状态码',i.qcStatus);
    add('岸桥更新',i.qcUpdateTime);
  } else {
    add('速度上报值',decimal(i.vehicleSpeed));
    if(d.pathFilter) add('轨迹校正',meaning(d.pathFilter,{
      steering:'按行驶方向抑制横移',rest:'抑制停车漂移',reacquired:'重新定位，跳过异常横移',
      straight:'保持堆场车道方向，抑制横移',gap:'定位恢复，沿已核对的直道衔接'
    }));
    if(stripMoved) {
      const {number,shift}=d.poleStrip;
      add('灯杆中带','模型移至 '+number+' 号作业道，横移 '+decimal(shift)+' m');
    }
    if(d.obstacleGuard && !(d.obstacleGuard.reason==='poleStrip' && (stripMoved || stripBlocked))) {
      const g=d.obstacleGuard;
      const reason={building:'建筑物',fixture:'固定设施',rtg:'场桥支腿',qc:'岸桥轮组',water:'水面边界',poleStrip:'灯杆中带'};
      const action=g.waiting?'暂留上次可用位置':Number.isFinite(g.shift)?'位置调整 '+decimal(g.shift)+' m':'已调整位置';
      add('模型避让',(reason[g.reason]||'障碍物')+' · '+action);
    }
    if(d.clearance!=null) add('车辆间距','画面暂缓前进 '+decimal(d.clearance)+' m，等待前方空间');
    if(d.inlandFix) add('岸区定位','已确认停车点在轨道外，沿用车辆定位');
    if(d.quaySeparation) add('岸区定位','停车位置分属相邻车道，已按横向位置校正');
    if(d.yardGuard) add('堆场边界',meaning(d.yardGuard,{
      reported:'车身与堆箱区重叠，已按上报道路和车道校正',
      continuity:'车身与堆箱区重叠，已沿用原车道',
      unique:'车身与堆箱区重叠，已按唯一相邻直道校正',
      parked:'停车航向异常，已按相邻直道推定车身方向',
      raw:'车道修正会进入堆箱区，保留原定位',
      spacing:'排队调整会进入堆箱区，保留原车位',
      blocked:'定位与堆箱区重叠，无法确定可用车道'
    }));
    const correction=d.laneCorrection;
    add(correction || d.yardHeading!=null?'上报航向':'航向',i.heading!=null ? decimal(i.heading)+'°' : null);
    if(correction) {
      if(Number.isFinite(correction.heading)) add('模型航向',decimal(correction.heading)+'°');
      if(correction.kind==='lane') add('模型校正','根据地面箭头和上报航向推定同向车道');
      if(correction.kind==='heading') add('模型校正','根据连续定位和上报航向调整车头朝向');
    } else if(d.yardHeading!=null) add('模型航向',decimal(d.yardHeading)+'°（按车道推定）');
    add('驾驶模式',i.workingMode);
    if(i.energyLevel!=null) add('电量',decimal(i.energyLevel)+'%');
    add('任务类型',i.taskType);
    add('目标区域',i.targetAreaCode);
    add('载箱上报',meaning(i.withContainer,{0:'未载箱',1:'已载箱',Y:'已载箱',N:'未载箱'}));
    add('上报载箱位置',meaning(i.containerLocation,{0:'无箱',1:'前小箱',2:'后小箱',3:'大箱位或双 20 尺'}));
    if(d.work_lane) {
      const w=d.work_lane;
      add('模型作业道',w.block+' 区 '+w.bay+' 贝侧 · 按到达任务推定，修正 '+decimal(w.shift)+' m');
    }
    if(d.model==='OTK' && Number.isFinite(d.deck_alignment?.along)) {
      const a=d.deck_alignment;
      const status=a.departing?'驶离中，逐步解除':a.retained?'保持停车位置':
        a.slot==='front'?'前位对位':a.slot==='rear'?'后位对位':'按平板中心对位';
      add('车架对位',a.crane+' · '+status);
      const along=Math.abs(a.along)<.005?'前后未调整':(a.along>0?'向车头 ':'向车尾 ')+decimal(Math.abs(a.along))+' m';
      add('停靠修正',along+' · 横向 '+decimal(Math.abs(a.across))+' m');
    } else if(d.deck_alignment) add('车架对位',d.deck_alignment.crane+
      (d.deck_alignment.tool?' · 吊具与锁孔原始偏差 ':' · 模型修正 ')+decimal(d.deck_alignment.shift)+' m');
    if(d.deck_load) {
      const box=d.deck_load;
      const size=box.count===2?'双 20 英尺':(box.estimated_size?'尺寸暂按 ':'')+box.size+' 英尺';
      const source=box.source==='contact'?box.crane+' 吊具尺寸与'+(box.confirmed?'载箱上报':'进箱状态')+'推定':
        box.source==='vehicle'?'车辆已报载箱':
        box.source==='route'?(box.leg==='outbound'?'装船去岸区':'卸船去堆场')+' · 按运输方向推定':
        box.crane+' 放箱'+(box.confirmed?' · 车辆已报载箱':' · 推定，待车辆确认');
      add('车架箱',size+' · '+source);
      if(box.height_offset_m) add('交接依据','连续着箱与开锁 · 模型高度修正 '+box.height_offset_m.toFixed(2)+' m');
      if(box.slot && box.size===20) {
        const end=box.slot==='front'?'前位（靠车头）':'后位（靠车尾）';
        const basis={vehicle:'车辆上报',task:'车辆任务',crane:'吊机任务',geometry:'按吊具落点推定'};
        add('20 尺箱位',box.slot==='both'?'前后各一只':
          box.slot_source==='default'?'暂按前位 · 未取得前后箱位':end+' · '+(basis[box.slot_source]||'推定'));
      }
    } else if(d.model==='OTK' && i.withContainer==null) add('车架箱','载箱状态未确认');
    add('通信码',i.aivCommstatus);
    add('定位状态码',i.locationStatus);
    add('周边设备数',i.nearbyCount);
    add('引桥',d.bridge);
    add('作业区',d.quay);
  }
  if(d.model==='RTG' || d.model==='QC') {
    if(d.model==='QC') rows.push(...hatchFields(d.hatches));
    add('大车状态码',i.gantryState);
    const rtg=d.model==='RTG', p=d.plc, m=d.motion;
    if(m?.inferred_truck) {
      const g=m.inferred_truck;
      const by={task:'执行任务与交接位置',locks:'旋锁变化与交接高度',landed:'连续着箱与作业状态'};
      rows.push(['推定车辆','青色半透明 · 未收到可用车辆定位','warning']);
      add('推定依据',by[g.basis]+' · '+(g.named?'有任务车号':'车号未确认'));
    }
    const age=p ? Math.max(0,d.now-p.received) : Infinity;
    if(Number.isFinite(age)) add('PLC 已接收',(age/1000).toFixed(2)+' 秒前');
    if(m?.bridge_guard && (m.state==='held' || age<3000)) rows.push(['模型避让',m.bridge_guard.ship+' · '+m.bridge_guard.part+
      '，接触面最低 '+decimal(m.bridge_guard.minimum)+' m（仅显示修正）','warning']);
    if(m?.state==='held') {
      add('PLC',({limits:'轴读数超出模型行程',invalid:'轴数据无效',disagree:'两路小车读数不一致'})[m.hold_reason] || '近 3 秒无新报文');
      add('模型联动','短时保持上次姿态');
      if(Number.isFinite(m.received)) add('上次有效读数',
        new Date(m.received).toLocaleTimeString('zh-CN',{hour12:false,timeZone:'Asia/Shanghai'})+' 接收');
      if(m.display_z!=null) add('模型接触面高度',decimal(m.display_z)+' m（保持）');
      if(m.load) add('随吊箱','保持上次显示，等待旋锁更新');
    } else if(age>=3000) add('PLC','近 3 秒无新报文');
    else {
      if(m) {
        add('模型联动',meaning(m.state,{
          live:'PLC 实时 · 参考标定',unregistered:'未匹配轨道',invalid:'轴数据无效',
          disagree:'两路小车读数不一致',limits:'超出模型行程',marker:'简化标记',error:'模型暂不可用'
        }));
        if(m.encoder_m!=null) add(rtg?'小车读数':'主小车读数',decimal(m.encoder_m)+' m');
        if(rtg && m.row_adjustment_m!=null) add('小车横向修正',decimal(m.row_adjustment_m)+' m'+
          (m.aligned_row?' · 对齐 '+m.aligned_row+' 排':''));
        if(!rtg && m.trolley_m!=null) add('相对轨道中心',decimal(m.trolley_m)+' m（向海为正）');
        if(!rtg && m.bay_guide) {
          const g=m.bay_guide;
          add('对位贝号',String(g.bay).padStart(2,'0')+' 贝 · 模型沿轨偏差 '+decimal(g.residual_m)+' m');
        }
        if(m.hoist_m!=null) add('PLC 起升高度',decimal(m.hoist_m)+' m');
        if(m.display_size_ft) add('吊具长度',m.display_size_ft+' 英尺 · '+meaning(m.size_source,{
          plc:'PLC',task:'作业任务',last:'上次有效值',default:'模型默认值',load:'随吊箱尺寸'
        }));
        if(m.display_z!=null) add('模型接触面高度',decimal(m.display_z)+' m'+
          (m.bridge_guard?' · 驾驶楼避让':m.deck_contact?' · 贴合推定箱位 '+m.deck_contact:
            m.hatch_ship?' · 舱口剖视':m.below_deck?' · 舱内限位':m.constrained?' · 箱顶限位':''));
        if(m.hatch_ship) add('作业舱口',m.hatch_ship+(m.constrained?' · 舱内高度受限':' · 局部隐藏遮挡'));
        if(!rtg && m.alignment) {
          const a=m.alignment;
          if(a.truck) add('对位集卡',a.truck+' · 车板锁孔');
          if(a.slot) add('对位箱位',a.slot);
          if(a.pick_basis) {
            add('取箱依据',a.pick_basis==='instruction'?'卸船指令与船图匹配':'按位置推定，未确认箱号');
            if(Number.isFinite(a.residual_m)) add('模型水平偏差',a.residual_m.toFixed(3)+' m');
          }
          add('吊具模型修正','沿轨 '+decimal(a.along)+' m · 向海 '+decimal(a.across)+' m');
        }
        if(!rtg && m.last_release) add('最近放箱',releaseLabel(m.last_release));
        if(m.load) add('随吊箱',(m.load_count===2?'双 20 英尺 · ':'')+
          (m.load==='yard'?'已匹配在场箱':m.load==='ship'?'已匹配船图箱位':'闭锁估算，箱号未确认'));
        if(rtg && m.load_origin) add('取箱原位',yardPosition(m.load_origin));
        if(rtg && m.deck_vehicle) add('对位集卡',m.deck_vehicle+' · 车架中心修正 '+decimal(m.deck_shift)+' m');
        if(m.deck_slot) add('吊具对位',m.deck_slot_source==='default'?'20 尺 · 暂按前位':
          m.deck_slot==='front'?'前 20 尺 · 靠车头':'后 20 尺 · 靠车尾');
        if(rtg && m.yard_release && d.now-m.yard_release.received<90000) {
          const e=m.yard_release;
          const at=new Date(e.received).toLocaleTimeString('zh-CN',{hour12:false,timeZone:'Asia/Shanghai'});
          add('最近开锁',at+' · '+(e.origin?yardPosition(e.origin)+' → ':'')+
            (e.truck?'集卡 '+e.truck+'（推定）':e.destination?yardPosition(e.destination)+'（推定）':
              e.lane?'车道开锁，接箱车未确认':'落点未确认'));
        }
        if(m.load_ship) add('取箱船位',m.load_ship+' · '+m.load_slots.join(' / '));
        const lock=v=>v==null?'未确认':v?'闭锁':'开锁';
        add(rtg?'吊具旋锁':'海侧旋锁',lock(m.locked));
        if(!rtg) add('陆侧旋锁',lock(m.land_locked));
        add('吊具着箱',m.landed==null?'未确认':flag(m.landed));
      }
      const read=field=>p.invalid?.includes(field)?'读数异常':(p.values?.[field]??'未上报');
      const prefix=rtg?'ADDR_':'SOP_';
      add('PLC 原始值',Number.isFinite(p.received)?new Date(p.received).toLocaleTimeString('zh-CN',{hour12:false,timeZone:'Asia/Shanghai'})+' 接收':'暂无接收时间');
      add('大车位置',read(prefix+'MGROLLEYPOS'));
      add(rtg?'小车位置':'主小车位置',read(prefix+'MTROLLEYPOS'));
      add(rtg?'吊具起升':'主吊具起升',read(prefix+'MHOISTPOS'));
      if(!rtg) {
        add('副小车位置',read('SOP_PTROLLEYPOS'));
        add('副吊具起升',read('SOP_PHOISTPOS'));
      }
      add(rtg?'锁具信号':'海侧锁具',read(rtg?'ADDR_MH_SPR_LOCK_SEA':'SOP_MHSPREADERLOCKSEA'));
      if(!rtg) add('陆侧锁具',read('SOP_MHSPREADERLOCKLAND'));
      add('着箱信号',read(rtg?'ADDR_MH_SPR_LANDED_SEA':'SOP_MHSPREADERLANDEDSEA'));
      add('吊具尺寸信号',read(rtg?'ADDR_MH_SPR_SIZE_SEA':'SOP_MHSPREADERSIZESEA'));
    }
  }
  if(i.longitude!=null) add('上报经度',i.longitude+'°');
  if(i.latitude!=null) add('上报纬度',i.latitude+'°');
  if(d.site) add('场景对齐',d.site==='quay'?'岸线':d.site.replace('Yard_', '箱区 ')+' 轮道');
  const repeatedShift=d.obstacleGuard?.reason==='poleStrip' && d.obstacleGuard.shift===d.shift;
  if(d.offset!=null || (d.shift!=null && !stripMoved && !stripBlocked && !repeatedShift))
    add(d.model==='RTG'?'轮道横向修正':'显示横移',Math.abs(d.offset ?? d.shift).toFixed(2)+' m');
  if(stripBlocked) {
    rows.push(['显示方式','灯杆中带附近的模型位置冲突，'+(d.offSurface?'仅保留定位记录':'仅显示橙色地面轮廓'),'warning']);
  } else if(d.laneCorrection?.kind==='blocked') {
    rows.push(['显示方式','同向车道位置冲突，'+(d.offSurface?'仅保留定位记录':'仅显示橙色地面轮廓'),'warning']);
  } else if(d.pin && ['ITK','OTK','AIV','VEHICLE'].includes(d.model)) {
    const reason=d.yardGuard==='blocked'?'堆场位置待核实':({
      coincident:'多个设备定位接近重合',wheel:'与岸桥轮组位置冲突',
      vehicle:'与其他车辆位置冲突',held:'上次位置已被占用',building:'建筑物范围内',
      fixture:'与固定设施冲突',rtg:'与场桥支腿冲突',qc:'与岸桥轮组冲突',
      water:'超出陆地、引桥或码头范围',overhang:'随车箱伸出范围异常'
    })[d.pinReason] || '车辆位置待核实';
    rows.push(['显示方式',reason+(d.offSurface?'，仅保留定位记录':'，显示橙色地面轮廓'),'warning']);
  } else if(d.pin && d.model!=='QC') add('显示方式',d.issue==='no_track'?'无适配轮道，仅标点':'轮道待核实，仅标点');
  return rows;
}

function installLiveDetails(card,url,focus) {
  const pane=document.createElement('aside');
  pane.className='live-device';
  pane.hidden=true;
  pane.setAttribute('aria-label','设备实时信息');
  pane.innerHTML='<header><strong></strong><button type="button" aria-label="关闭设备信息">×</button></header>'+
    '<time></time><dl class="device-tasks" aria-label="当前任务" hidden></dl><dl class="device-fields"></dl>'+
    '<footer>生产监视 · 只读<button type="button">跟随此设备</button></footer>';
  card.append(pane);
  const title=pane.querySelector('strong'), timestamp=pane.querySelector('time');
  const tasks=pane.querySelector('.device-tasks'), list=pane.querySelector('.device-fields');
  const diagnostics=document.createElement('dl');
  diagnostics.className='vehicle-timing';
  diagnostics.setAttribute('aria-label','车辆定位与直报');
  const follow=pane.querySelector('footer button');
  const labels={RTG:'场桥 RTG',QC:'岸桥 STS',ITK:'内集卡',OTK:'外集卡',AIV:'无人运输车',ECH:'空箱堆高机'};
  let current=null, timer=null, request=null, previous='', previousTasks='', expiry=null;
  let last=null;
  function message(text,position=null) {
    card.hdt?.detail(null);
    if(current?.startsWith('worker/')) title.textContent='现场人员';
    last=position;
    follow.disabled=true;
    timestamp.textContent=text;
    timestamp.dataset.stale='';
    tasks.hidden=true;
    tasks.replaceChildren();
    diagnostics.remove();
    previousTasks='';
    showFields(position?.rows || []);
  }
  function renderRows(target,rows) {
    target.replaceChildren(...rows.flatMap(([k,v,kind])=>{
      const dt=document.createElement('dt'),dd=document.createElement('dd');
      dt.textContent=k;
      if(kind==='section') {
        dt.className=kind;
        return [dt];
      }
      if(kind) dd.className=kind;
      if(kind==='cranes') {
        for(const id of v) {
          const button=document.createElement('button');
          button.type='button';
          button.textContent=id;
          button.setAttribute('aria-label','跟随岸桥 '+id);
          button.onclick=()=>focus('qc/'+id);
          dd.append(button);
        }
      } else dd.textContent=v;
      return [dt,dd];
    }));
  }
  function showFields(rows) {
    const signature=JSON.stringify(rows);
    if(previous===signature) return;
    renderRows(list,rows);
    previous=signature;
  }
  function showWorker(data) {
    const age=data.now-data.timestamp;
    if(data.model!=='WORKER' || !Number.isFinite(age) || age>=10000 || age< -1000) {
      message('定位已失效，请重新点选工人');
      return;
    }
    const person=data.info || {};
    const time=new Date(data.timestamp).toLocaleTimeString('zh-CN',{hour12:false,timeZone:'Asia/Shanghai'});
    title.textContent='现场人员 · '+(person.name || '姓名未提供');
    timestamp.removeAttribute('data-stale');
    timestamp.textContent='UWB 定位 · '+time+' · '+(Math.max(0,age)/1000).toFixed(1)+' 秒前';
    showFields([
      ['工号',person.number || '未提供','highlight'],
      ['岗位',person.role || '未提供'],
      ['班组',person.team || '未提供'],
      ['部门',person.department || '未提供'],
      ['所属单位',person.company || '未提供'],
      ['场景坐标','X '+data.x.toFixed(1)+' m　Y '+data.y.toFixed(1)+' m'],
    ]);
    clearTimeout(expiry);
    expiry=setTimeout(()=>message('定位已失效，请重新点选工人'),10000-age);
  }
  async function refresh(key,signal) {
    try {
      const response=await fetch(url+'?'+new URLSearchParams({key}),{cache:'no-store',signal});
      if(signal.aborted) return;
      if(!response.ok) {
        if(key.startsWith('worker/')) message(response.status===404?'定位已失效，请重新点选工人':'人员信息暂不可用');
        else if(response.status===404) message('等待新报文'+(last?' · 上次报文 '+last.time:''),last);
        else message('暂时无法获取设备数据');
        return;
      }
      const data=await response.json();
      if(signal.aborted || data.key!==key) return;
      if(data.replay) {
        card.hdt?.overview(data);
        return;
      }
      card.hdt?.detail(data);
      if(key.startsWith('worker/')) {
        showWorker(data);
        return true;
      }
      const ship=data.model==='SHIP';
      title.textContent=ship ? '货船 · '+(data.info?.vslCnname || data.name) :
        (labels[data.model] || data.model)+' · '+data.name;
      const stamp=ship ? data.info?.updated : data.timestamp;
      const received=ship ? undefined : data.info?.positionReceived;
      const age=Math.max(0,(data.now-(received ?? stamp))/1000);
      const stale=ship ? !!data.info?.stale || !stamp : data.link!=='subscribed'||age>8||received>data.now+1000;
      const held=data.motion?.state==='held';
      const paused=data.info?.trackingState==='held';
      timestamp.toggleAttribute('data-stale',stale || held || paused || !!data.info?.berthHeld);
      const time=new Date(stamp).toLocaleTimeString('zh-CN',{hour12:false,timeZone:'Asia/Shanghai'});
      last=!ship && stamp ? {time, rows:lastPositionFields(data)} : null;
      follow.disabled=!!data.offSurface;
      timestamp.textContent=ship
        ? (stamp?(stale?'数据待更新 · 上次船舶同步 ':'船舶更新 ')+time:'暂无船舶更新时间')
        : paused ? '定位暂缺 · 上次报文 '+time
        : (stale?'上次报文':held?'定位报文':'实时报文')+'  '+time+'  ·  '+age.toFixed(1)+' 秒前'+(received!=null?'接收':'');
      const metrics=vehicleDiagnostics(data);
      if(metrics.length) {
        renderRows(diagnostics,metrics);
        if(!diagnostics.isConnected) tasks.before(diagnostics);
      } else diagnostics.remove();
      const jobs=taskFields(data), jobSignature=JSON.stringify(jobs);
      if(previousTasks!==jobSignature) {
        tasks.hidden=!jobs.length;
        tasks.replaceChildren(...jobs.flatMap(([label,value,kind])=>{
          const dt=document.createElement('dt');
          dt.textContent=label;
          if(value===null) {
            dt.className=kind;
            return [dt];
          }
          const dd=document.createElement('dd');
          if(kind) dd.className=kind;
          dd.textContent=value;
          return [dt,dd];
        }));
        previousTasks=jobSignature;
      }
      showFields(liveFields(data));
      return true;
    } catch {
      if(!signal.aborted) message('连接中断，正在重试');
    } finally {
      if(!signal.aborted) timer=setTimeout(()=>refresh(key,signal),1000);
    }
  }
  function select(key,refocus=false) {
    if(key===current) {
      // Re-selecting a device after a manual orbit must retrieve new screen
      // bounds immediately, without tearing down its job list or replay.
      if(key && refocus) {
        request?.abort();
        clearTimeout(timer);
        request=new AbortController();
        return refresh(key,request.signal);
      }
      return;
    }
    request?.abort();
    clearTimeout(timer);
    clearTimeout(expiry);
    const worker=!!key?.startsWith('worker/');
    if(current?.startsWith('worker/')) {
      title.textContent='';
      showFields([]);
    }
    current=key;
    card.hdt?.select(key);
    pane.hidden=!key;
    if(!key) return;
    pane.toggleAttribute('data-worker',worker);
    pane.setAttribute('aria-label',worker?'人员实时信息':'设备实时信息');
    pane.querySelector('header button').setAttribute('aria-label',worker?'关闭人员信息':'关闭设备信息');
    follow.hidden=worker;
    pane.toggleAttribute('data-vessel',key.startsWith('ship/'));
    follow.textContent=key.startsWith('ship/')?'跟随此船':'跟随此设备';
    pane.scrollTop=0;
    title.textContent=worker?'现场人员':key.slice(key.indexOf('/')+1);
    message(worker?'正在读取人员信息…':'正在读取设备数据…');
    request=new AbortController();
    return refresh(key, request.signal);
  }
  pane.querySelector('header button').onclick=()=>select(null);
  follow.onclick=()=>{if(current) focus(current);};
  return select;
}

if(new URLSearchParams(location.search).get('spectator')==='1') {
  setInterval(()=>fetch('/auth/me',{cache:'no-store'}).then(r=>{if(r.status===401)location.replace('/login');}),30000);
  window.addEventListener('pagehide',()=>navigator.sendBeacon('/auth/release',''));
}
