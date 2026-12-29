// Browser-native IME controls. Scene operations still use the existing Agent.
import {createStsStatisticsPanel} from './smartport-sts-statistics.js?v=7';
import {enablePanelDrag} from './smartport-panel-drag.js?v=1';

function createScanPanel(api, refresh, yard = false) {
  const panel = document.createElement('aside');
  panel.id = yard ? 'web-yard-scan' : 'web-ship-scan';
  panel.className = 'web-scan-demo';
  panel.hidden = true;
  panel.setAttribute('aria-labelledby', panel.id + '-title');
  panel.innerHTML = `<header><h2 id="${panel.id}-title"></h2>
    <div><button type="button" data-action="replay">回放</button><button type="button" data-action="close">关闭</button></div></header>
    <p role="status"></p>
    <progress max="1" aria-label="扫描演示进度"></progress>
    ${yard ? '' : '<div class="scan-downloads" data-scan-files hidden></div>'}
    ${yard ? '<section class="bay-height-profile" hidden><h3>贝扫高度图</h3><p>以箱区地面为零点 · 仿真场景高度</p><ol></ol></section>' : ''}`;
  document.body.append(panel);
  const title = panel.querySelector('h2');
  const profile = panel.querySelector('.bay-height-profile');
  const message = panel.querySelector('p[role=status]');
  const progress = panel.querySelector('progress');
  const replay = panel.querySelector('[data-action=replay]');
  const files = panel.querySelector('[data-scan-files]');
  let currentId, dismissedId, currentBay, plottedId, crane;
  let replaying = false, replayError = '';

  panel.querySelector('[data-action=close]').onclick = () => {
    dismissedId = currentId;
    panel.hidden = true;
  };

  replay.onclick = async () => {
    if (replay.disabled) return;
    replaying = replay.disabled = true;
    replayError = '';
    try {
      const text = yard ? `用 RTG 去 ${currentBay} 演示堆场集装箱扫描` : `用 ${crane} 演示船型扫描`;
      const result = await api('send', {text});
      if (!result.accepted) replayError = '暂时无法回放，请稍后重试。';
    } catch (error) {
      replayError = error.message;
    } finally {
      replaying = false;
      await refresh();
    }
  };

  function render(scan, agentBusy) {
    const id = scan?.operation_id;
    if (id && id !== currentId) replayError = '';
    currentId = id;
    currentBay = scan?.bay_id;
    crane = scan?.crane_id ?? 'STS_01';
    panel.hidden = !id || id === dismissedId;
    if (panel.hidden) return;
    title.textContent = yard ? `RTG 堆场扫描 · ${currentBay}` :
      `${crane} 船型扫描${currentBay ? ` · ${currentBay} 贝` : ''}`;
    replay.disabled = replaying || agentBusy || scan.status === 'running' || scan.status === 'cancelling';
    progress.hidden = scan.status !== 'running';
    progress.value = scan.progress ?? 0;
    const points = (scan.result?.point_count ?? scan.point_count ?? 0).toLocaleString('zh-CN');
    const running = yard ? ({raise: '正在提升吊具', travel: `正在驶向 ${currentBay}`,
      prepare: '正在准备扫描位置', center: '小车正在驶向箱区中心', scan: '正在扫描当前贝'}[scan.phase] || '正在准备演示…')
      : scan.phase === 'position' ? '正在对准船舶贝位'
      : scan.phase === 'show_returns' ? '展示船体与箱体回波'
      : scan.range_m ? `小车扫掠中 · 量程 ${scan.range_m} 米` : '正在准备扫描…';
    message.textContent = replayError || {
      running: yard ? running : `${running} · ${points} 点`,
      completed: yard ? `${currentBay} 扫描完成` : `演示完成 · ${points} 个仿真点`,
      cancelling: '正在取消演示…',
      cancelled: '演示已停止',
      failed: scan.error || '演示失败',
    }[scan.status] || '';
    if (files) {
      const resultFiles = scan.result?.files;
      files.hidden = !resultFiles;
      if (resultFiles && plottedId !== id) {
        plottedId = id;
        files.replaceChildren(...Object.entries(resultFiles).map(([format, url]) => {
          const link = document.createElement('a');
          link.href = url;
          link.download = '';
          link.textContent = `下载 ${format.toUpperCase()}`;
          return link;
        }));
      }
    }
    if (profile) {
      const rows = scan.result?.rows;
      profile.hidden = !rows;
      if (rows && plottedId !== id) {
        plottedId = id;
        const max = Math.max(1, ...rows.map(row => row.height_m ?? 0));
        profile.querySelector('ol').replaceChildren(...rows.map(row => {
          const item = document.createElement('li');
          item.innerHTML = '<div class="bay-height-track"><i></i></div><strong></strong><span></span>';
          const label = row.height_m == null ? '未测得' : `${row.height_m.toFixed(2)} m`;
          item.querySelector('i').style.height = `${100 * (row.height_m ?? 0) / max}%`;
          item.querySelector('strong').textContent = label;
          item.querySelector('span').textContent = `R${row.row}`;
          if (row.container) item.title = `顶层 ${row.container} · 第 ${row.tier} 层`;
          return item;
        }));
      }
    }
  }
  return {render};
}

const iecsAgent = document.documentElement.classList.contains('smartport-iecs');
if (iecsAgent || (document.documentElement.classList.contains('smartport-video-only') && !document.documentElement.classList.contains('smartport-spectator') && !document.documentElement.classList.contains('smartport-driver'))) {
  const host = document.createElement('section');
  host.id = 'web-agent'; host.hidden = true;
  host.innerHTML = `<header><span>SMART PORT / AGENT</span><button type="button" id="web-agent-open">Settings</button></header>
    <form><input id="web-agent-input" aria-label="Agent 输入" placeholder="输入中文指令…" autocomplete="off"><button id="web-agent-send">Send</button></form>
    <div id="web-agent-status" role="status">Ready</div>`;
  const modal = document.createElement('div'); modal.id = 'web-agent-settings'; modal.hidden = true;
  modal.innerHTML = `<form aria-label="Agent Settings"><h2>Agent Settings</h2>
    <label>Chat Completions URL<input name="endpoint" type="url" required></label>
    <label>Model<input name="model" required></label>
    <label>API Key<input name="api_key" type="password" autocomplete="new-password"></label>
    <p>API Key 仅保留在 Kit 当前会话；留空可保留已有 Key。</p>
    <div role="status"></div><footer><button type="button" id="web-agent-close">Close</button><button>Save</button></footer></form>`;
  const responseCard=document.createElement('section'); responseCard.id='web-agent-response';
  responseCard.innerHTML='<header><span>AGENT RESPONSE</span><button type="button" id="web-agent-clear">Clear</button></header><div class="conversation"></div><div class="approval" hidden><p></p><button type="button" data-approved="true">确认执行</button><button type="button" data-approved="false">取消</button></div>';
  if (iecsAgent) modal.querySelector('p').textContent = '请填写公网 HTTPS 接口。配置保留在本次登录中。同一接口域名和端口下，Key 留空可保留已有值。';
  document.body.append(host, modal, responseCard);
  const statistics = iecsAgent ? null : createStsStatisticsPanel(api);
  const analysisReport = iecsAgent ? null : createStsStatisticsPanel(api, {analysis: true});
  const shipScan = iecsAgent ? null : createScanPanel(api, poll);
  const yardScan = iecsAgent ? null : createScanPanel(api, poll, true);
  let importButton, importing = false;
  if (!iecsAgent) {
    const file = document.createElement('input');
    file.type = 'file';
    file.accept = '.xlsx,.csv,.tsv,.json,.jsonl,.ndjson';
    file.hidden = true;
    importButton = document.createElement('button');
    importButton.type = 'button';
    importButton.className = 'agent-dataset-button';
    importButton.textContent = '导入数据';
    importButton.title = '选择 Excel（.xlsx）、CSV、TSV、JSON 或 JSONL。提问时，Agent 将向配置的模型发送字段和查询结果节选。';
    host.querySelector('header button').before(importButton, file);
    importButton.onclick = () => file.click();
    file.onchange = async () => {
      const source = file.files[0];
      if (!source) return;
      importing = true;
      importButton.disabled = true;
      sendButton.disabled = true;
      try {
        if (source.size > 2 * 1024 * 1024) throw new Error('文件超过 2 MiB');
        const response = await fetch('/api/smartport-agent/dataset?name=' + encodeURIComponent(source.name),
          {method: 'POST', body: source});
        const result = await response.json();
        if (!response.ok) throw new Error(result.detail || '导入失败');
        localError = '';
        input.focus();
      } catch (error) {
        status.textContent = localError = error.message;
      } finally {
        file.value = '';
        importing = false;
        await poll();
      }
    };
  }
  const liveCamera = document.createElement('aside');
  liveCamera.id = 'web-live-camera';
  liveCamera.hidden = true;
  liveCamera.setAttribute('aria-labelledby', 'web-live-camera-title');
  liveCamera.innerHTML = `<header><h2 id="web-live-camera-title">实体相机</h2><button type="button">关闭</button></header>
    <div class="camera-feeds"></div>`;
  if (!iecsAgent) document.body.append(liveCamera);
  let cameraRevision = null, dismissedCameraRevision = null, cameraRequests;
  const cameraDrag = iecsAgent ? null : enablePanelDrag(liveCamera, liveCamera.querySelector('header'));
  const cameraGrid = liveCamera.querySelector('.camera-feeds');
  const closeCamera = liveCamera.querySelector('button');

  closeCamera.onclick = async () => {
    const revision = cameraRevision;
    if (!revision) return;
    dismissedCameraRevision = revision;
    renderLiveCameras(null);
    try {
      await api('live-camera/close', {revision});
    } catch (error) {
      if (!cameraRevision && dismissedCameraRevision === revision) {
        localError = `已关闭本页相机预览，服务端关闭失败：${error.message}`;
        status.textContent = localError;
      }
    }
  };

  function renderLiveCameras(preview) {
    if (preview && preview.revision === dismissedCameraRevision) return;
    if (iecsAgent || (preview?.revision ?? null) === cameraRevision) return;
    cameraRequests?.abort();
    cameraRevision = preview?.revision ?? null;
    cameraGrid.replaceChildren();
    liveCamera.hidden = !preview;
    if (!preview) {
      cameraDrag?.cancel();
      return;
    }
    cameraRequests = new AbortController();
    const hasGrid = preview.cameras.length > 1;
    cameraGrid.classList.toggle('four-cameras', hasGrid);
    for (const camera of preview.cameras) {
      const tile = document.createElement('figure');
      tile.innerHTML = '<figcaption></figcaption><div class="camera-screen"><img hidden><span role="status"></span></div>';
      const caption = tile.querySelector('figcaption');
      caption.textContent = `C${camera.number}${camera.location ? ` · ${camera.location}` : ''}`;
      if (hasGrid && (camera.number === 3 || camera.number === 4)) tile.append(caption);
      cameraGrid.append(tile);
      const picture = tile.querySelector('img'), message = tile.querySelector('[role=status]');
      picture.alt = `C${camera.number} 实时画面`;
      message.textContent = camera.configured ? '正在连接 RTSP…' : '未配置 RTSP';
      if (camera.configured) pollCameraFrame(preview.revision, camera.number, picture, message, cameraRequests.signal);
    }
    cameraDrag?.constrain();
  }

  function pollCameraFrame(revision, number, picture, message, signal) {
    const path = `/api/smartport-agent/live-camera/${revision}/${number}`;
    const started = performance.now();
    let frameUrl;
    signal.addEventListener('abort', () => { if (frameUrl) URL.revokeObjectURL(frameUrl); }, {once: true});
    async function pollFrame() {
      if (signal.aborted) return;
      let frame;
      try {
        const response = await fetch(path, {cache: 'no-store', signal});
        if (response.status === 200) frame = await response.blob();
      } catch (error) {
        if (signal.aborted) return;
      }
      if (signal.aborted) return;
      if (frame) {
        if (frameUrl) URL.revokeObjectURL(frameUrl);
        frameUrl = URL.createObjectURL(frame);
        picture.src = frameUrl;
      }
      picture.hidden = !frame;
      message.hidden = !!frame;
      const statusText = performance.now() - started < 5000 ? '正在连接 RTSP…' : '暂未收到 RTSP 画面，正在重连…';
      if (message.textContent !== statusText) message.textContent = statusText;
      setTimeout(pollFrame, frame ? 100 : 500);
    }
    pollFrame();
  }
  let personnelReply=null,previousBox='',localMessages=[],portRequest;
  let viewRevision=0;
  document.addEventListener('pointerdown',e=>{
    if(e.target.closest('#hdt,#port-monitor,#remote-video')) viewRevision++;
  },true);
  window.addEventListener('keydown',e=>{if(e.key==='Escape') viewRevision++;});
  function showPersonnelCard(key) {
    if(key || document.querySelector('#port-monitor .live-device[data-worker]:not([hidden])')) {
      window.dispatchEvent(new CustomEvent('smartport-monitor-pick',{detail:key || null}));
    }
  }
  responseCard.querySelector('#web-agent-clear').onclick=()=>{
    portRequest?.abort();
    previousBox='';
    localMessages=[];
    if(personnelReply) showPersonnelCard(null);
    personnelReply=null;
    speech.stop();api('clear',{}).then(poll).catch(e=>status.textContent=e.message);
  };
  responseCard.querySelectorAll('[data-approved]').forEach(button=>button.onclick=()=>{
    if(!state?.approval)return;
    api('approval',{id:state.approval.id,approved:button.dataset.approved==='true'}).then(poll).catch(e=>status.textContent=e.message);
  });
  let chatVersion='';
  function renderResponse() {
    const messages=state.chat || [];
    const version=JSON.stringify([messages,localMessages,personnelReply]);
    const conversation=responseCard.querySelector('.conversation');
    if(version!==chatVersion){
      const atEnd=conversation.scrollHeight-conversation.scrollTop-conversation.clientHeight<30;
      conversation.replaceChildren();
      for(const message of [...messages,...localMessages,...(personnelReply?[personnelReply]:[])]) {
        const line=document.createElement('p');line.textContent=`${message.speaker}: ${message.text}`;conversation.append(line);
      }
      if(personnelReply||localMessages.length) conversation.scrollTop=conversation.lastElementChild.offsetTop-conversation.offsetTop;
      else if(atEnd)conversation.scrollTop=conversation.scrollHeight;
      chatVersion=version;
    }
    const approval=responseCard.querySelector('.approval');approval.hidden=!state.approval;
    if(state.approval)approval.querySelector('p').textContent=state.approval.summary || `确认场景操作：${state.approval.name} ${JSON.stringify(state.approval.arguments)}`;
  }
  const input = host.querySelector('#web-agent-input'), sendButton = host.querySelector('#web-agent-send');
  const status = host.querySelector('[role=status]'), settings = modal.querySelector('form');
  let composing = false, state = null, pollBusy = false, posting = false, initialized = false, draftTimer, localError = '';
  let iecsPollTimer, iecsRefreshSoon = false;
  // Installed before the SDK's document listeners; keep native IME/default
  // browser editing, but do not also send these keystrokes to the 3D viewport.
  for (const name of ['keydown','keyup','keypress','beforeinput','input','compositionstart','compositionupdate','compositionend']) {
    document.addEventListener(name, event => {
      if (host.contains(event.target) || modal.contains(event.target) || responseCard.contains(event.target) || liveCamera.contains(event.target) || statistics?.element.contains(event.target) || analysisReport?.element.contains(event.target) || event.target.closest?.('.web-scan-demo')) event.stopImmediatePropagation();
    }, true);
  }
  // Target listeners perform editing actions because document capture above
  // intentionally isolates SDK events. Use a capture listener registered first
  // on window to handle Enter and composition without cancelling text input.
  window.addEventListener('compositionstart', e => {if(e.target === input) composing = true;}, true);
  window.addEventListener('compositionend', e => {if(e.target === input){composing = false; scheduleDraft();}}, true);
  window.addEventListener('input', e => {if(e.target === input && !e.isComposing){localError=''; scheduleDraft();}}, true);
  window.addEventListener('keydown', e => {
    if(e.target === input && e.key === 'Enter' && !composing && !e.isComposing && e.keyCode !== 229){e.preventDefault(); submit();}
    if(e.key === 'Escape' && !modal.hidden){modal.hidden = true; input.focus();}
  }, true);
  async function api(action, payload) {
    const route = iecsAgent ? '/api/iecs/agent/' + action :
      '/api/smartport-agent/' + (action === 'state' ? 'state?native_input=true' : action);
    const response = await fetch(route, payload === undefined ? {cache:'no-store'} : {
      method:'POST',headers:{'Content-Type':'application/json'},body:JSON.stringify(payload)
    });
    const result = await response.json();
    if(!response.ok) throw new Error(result.detail || 'Agent 暂不可用');
    return result;
  }
  const scene = iecsAgent ? document.querySelector('.container') : null;
  function layout() {
    const video = document.getElementById('remote-video');
    const surface = scene || video;
    if (!surface) return;
    const rect = surface.getBoundingClientRect(), scale = rect.width / (video?.videoWidth || 2560);
    const bottom = innerHeight - rect.bottom + 14 * scale;
    const rightGap = Math.max(10, 14 * scale);
    const width = Math.min(rect.width - 20, Math.max(300, Math.min(560, (video?.videoWidth || 2560) * .3) * scale));
    host.style.left = `${rect.x + rect.width / 2}px`;
    host.style.bottom = `${bottom}px`;
    host.style.width = `${width}px`;
    responseCard.style.right=`${Math.max(10, innerWidth - rect.right + 14 * scale)}px`;
    responseCard.style.bottom=`${bottom}px`;
    if (iecsAgent) {
      const aboveInput = responseCard.offsetWidth + 8 > (rect.width - width) / 2 - rightGap;
      const offset = aboveInput ? host.offsetHeight + 8 : 0;
      responseCard.style.setProperty('--iecs-agent-response-bottom', `${bottom + offset}px`);
      responseCard.style.maxHeight = `${Math.max(64, rect.height - offset - 66)}px`;
    } else responseCard.style.maxHeight = `${Math.max(120,rect.height-140)}px`;
  }
  function scheduleDraft(){clearTimeout(draftTimer); draftTimer=setTimeout(() => {
    if(!iecsAgent && !composing && !posting && state && !state.busy) api('draft',{text:input.value}).catch(e => status.textContent=e.message);
  }, 250);}
  let shownOrderReview = null;
  async function poll() {
    if (iecsAgent && document.hidden) return;
    if (pollBusy) {
      if (iecsAgent) iecsRefreshSoon = true;
      return;
    }
    if (iecsAgent) clearTimeout(iecsPollTimer);
    pollBusy = true;
    try {
      state = await api('state');
      if (iecsAgent && state.order_review?.revision && state.order_review.revision !== shownOrderReview) {
        shownOrderReview = state.order_review.revision;
        window.dispatchEvent(new CustomEvent('smartport-iecs-order-review', {detail: state.order_review}));
      }
      if(!initialized){input.value = state.draft || ''; initialized = true;}
      const production=!iecsAgent && (!!state.production_reports?.length || !!document.getElementById('port-monitor'));
      if(importButton) importButton.hidden=production;
      if(production && !input.dataset.production) {
        input.dataset.production='1';
        input.placeholder='输入箱号直接定位，或输入“助手帮助”';
      }
      if (host.hidden) host.hidden = false;
      renderResponse();
      speech.update(state);
      if (!iecsAgent) layout();
      renderLiveCameras(state.live_camera);
      statistics?.update(state.sts_statistics ?? null);
      analysisReport?.update(state.sts_analysis ?? null);
      const sequence = scan => Number(scan?.operation_id.split('-').at(-1) ?? -1);
      const yardIsLatest = sequence(state.yard_scan) > sequence(state.ship_scan);
      shipScan?.render(yardIsLatest ? null : state.ship_scan, state.busy);
      yardScan?.render(yardIsLatest ? state.yard_scan : null, state.busy);
      if (importButton) {
        importButton.disabled = importing || state.busy;
        importButton.textContent = importing ? '正在导入…' : (state.dataset || '导入数据');
        importButton.setAttribute('aria-label', state.dataset ? '更换当前数据表 ' + state.dataset : '导入数据');
      }
      const statusText = localError || (posting && production?'正在处理…':state.status === 'URL / Model saved (API key not saved)'
        ? '配置已保存，Key 仅保留在当前会话' : state.status);
      if (status.textContent !== statusText) status.textContent = statusText;
      const disabled = importing || state.busy || posting || state.configured === false;
      if (sendButton.disabled !== disabled) sendButton.disabled = disabled;
    } catch(e){
      renderLiveCameras(null);
      statistics?.update(null);
      analysisReport?.update(null);
      shipScan?.render(null);
      yardScan?.render(null);
      if(initialized || iecsAgent) {
        host.hidden = false; status.textContent = e.message;
        sendButton.disabled = true;
      }
    }
    finally {
      pollBusy = false;
      if (iecsAgent && !document.hidden) {
        const delay = !state || state.busy || posting || iecsRefreshSoon ? 700 : 3500;
        iecsRefreshSoon = false;
        iecsPollTimer = setTimeout(poll, delay);
      }
    }
  }
  async function submit() {
    if(composing || importing || posting || state?.busy || state?.configured === false || !input.value.trim()) return;
    clearTimeout(draftTimer); posting=true; sendButton.disabled=true;
    const text=input.value, revision=viewRevision, controller=portRequest=new AbortController();
    if(input.dataset.production) status.textContent='正在处理…';
    try {
      const result=await api('send',previousBox?{text,previousBox}:{text});
      if(controller.signal.aborted) return;
      if(result.accepted){
        if(input.value===text) input.value='';
        localError='';
        if(result.port) {
          personnelReply=null;
          const reply=result.port;
          if('box' in reply) previousBox=reply.box||'';
          const answer={speaker:'外四助手',text:reply.text||'正在切换视图…'};
          localMessages=[...localMessages.slice(-10),{speaker:'我',text},answer];
          renderResponse();
          if(reply.action) {
            const hdt=document.getElementById('port-monitor')?.hdt;
            try {
              if(revision!==viewRevision) throw Error('视图已变化，本次未自动切换。');
              if(!hdt?.agentAction) throw Error('生产视图尚未就绪，请稍后重试。');
              const done=await hdt.agentAction(reply.action,controller.signal);
              answer.text=(['ship','shipBays'].includes(reply.action.kind)?reply.text||'':'')+done;
            } catch(error) {
              answer.text=(reply.text||'')+(error.message||'视图切换失败。');
            }
            if(!controller.signal.aborted) renderResponse();
          }
          return;
        }
        localMessages=[];
        const reply=result.personnel;
        personnelReply=reply ? {speaker:'人员查询 · '+new Date().toLocaleTimeString('zh-CN',{hour12:false}),text:reply.text} : null;
        if(reply) showPersonnelCard(reply.key);
        renderResponse();
      }
    }
    catch(e){localError=e.message; status.textContent=e.message;}
    finally{posting=false; await poll();}
  }
  host.querySelector('form').addEventListener('submit', e => {e.preventDefault(); submit();});
  host.querySelector('#web-agent-open').onclick = async () => {
    await poll(); if(!state) return;
    if (iecsAgent && !state.endpoint) {
      status.textContent = localError = '港区服务重载后可独立配置 Agent';
      return;
    }
    settings.elements.endpoint.value = state.endpoint; settings.elements.model.value = state.model;
    settings.elements.api_key.value = '';
    settings.elements.api_key.placeholder = state.key_configured ? '已配置；留空保留' : '请输入 API Key';
    settings.querySelector('[role=status]').textContent=''; modal.hidden=false; settings.elements.endpoint.focus();
  };
  modal.querySelector('#web-agent-close').onclick=()=>{modal.hidden=true; input.focus();};
  settings.onsubmit=async e=>{
    e.preventDefault(); const message=settings.querySelector('[role=status]');
    try {await api('settings',{endpoint:settings.elements.endpoint.value, model:settings.elements.model.value,api_key:settings.elements.api_key.value});
      settings.elements.api_key.value=''; localError=''; message.textContent='已保存'; await poll();
    } catch(error){message.textContent=error.message;}
  };
  window.addEventListener('resize',layout); document.getElementById('remote-video')?.addEventListener('resize',layout);
  if (scene) {
    const observer = new ResizeObserver(layout);
    observer.observe(scene);
    observer.observe(host);
  }
  const speech={update(){},stop(){}}; // Voice UI temporarily disabled; text chat remains active.
  try{localStorage.removeItem("smartport-auto-speech");}catch{}
  if (iecsAgent) {
    document.addEventListener('visibilitychange', () => {
      if (document.hidden) clearTimeout(iecsPollTimer);
      else poll();
    });
  } else setInterval(poll,700);
  poll();
}
