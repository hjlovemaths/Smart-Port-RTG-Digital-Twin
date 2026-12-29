const assert = require('node:assert/strict');
const {execFileSync} = require('node:child_process');
const fs = require('node:fs');
const os = require('node:os');
const path = require('node:path');
const test = require('node:test');
const {pathToFileURL} = require('node:url');

const browser = [process.env.SMARTPORT_TEST_BROWSER,
  'C:/Program Files/Google/Chrome/Application/chrome.exe',
  'C:/Program Files (x86)/Microsoft/Edge/Application/msedge.exe',
].find(p=>p && fs.existsSync(p));

async function exercise() {
  const result = {}, get = selector => document.querySelector(selector);
  const dots = () => [...document.querySelectorAll('.map-device:not([hidden])')];
  const wait = ms => new Promise(done=>setTimeout(done,ms));
  const point = (longitude,latitude)=>({longitude,latitude});
  const devices = ['rtg','sts','itk','otk','aiv'].map((kind,index)=>({
    kind, id:'/World/ProductionMonitor/'+kind, name:kind+' '+index,
    monitorKey:['rtg/H220','qc/H106','vehicle/H427','vehicle/车牌','vehicle/H852'][index],
    position:point(.15+.15*index,.5),
  }));
  devices.push({kind:'worker',id:'/World/ProductionMonitor/Workers/W_one',name:'人员 · 123ABC',
    monitorKey:'worker/one',position:point(.85,.3)});
  const snapshot = {map:{name:'测试',production:true,regions:[],
    bounds:{sw:point(0,0),ne:point(1,1)},size_m:{width:100,height:100}},
    map_heading_deg:30,map_heading_time:1,map_camera:{center:point(.5,.5),pitch_deg:10,span_m:[20,10]},
    devices};
  const calls = result.calls = [], follows = result.follows = [];
  let offline = false;
  window.fetch = async (url,options={}) => {
    if(url==='/api/test/inspect-at') return {ok:true,json:async()=>({monitorKey:'worker/one'})};
    if(url.startsWith('/api/smartport-agent/')) {
      if(url.endsWith('/send')) {
        result.question=JSON.parse(options.body).text;
        return {ok:true,json:async()=>({accepted:true,personnel:{text:'测试甲 · <em>甲班</em>',key:'worker/one'}})};
      }
      return {ok:true,json:async()=>({chat:[],busy:false,status:'Ready'})};
    }
    if(url.startsWith('/api/port-monitor')) {
      if(options.method==='POST') {
        follows.push(options.body.get('key'));
        await wait(30);
        return {ok:true};
      }
      const key=new URL(url,'https://test.invalid').searchParams.get('key');
      if(key==='worker/one') return {ok:true,json:async()=>({key,model:'WORKER',info:{name:'测试甲'},
        x:10,y:20,timestamp:1000,now:1000})};
      if(key) return {ok:true,json:async()=>({key,name:key.split('/')[1],model:'OTK',
        timestamp:1000,now:1000,link:'subscribed',info:{}})};
      return {ok:true,json:async()=>({devices:[],link:'subscribed'})};
    }
    calls.push(url);
    if(offline) throw new TypeError('Failed to fetch');
    return {ok:true,json:async()=>structuredClone(snapshot)};
  };
  try {
    installPortMonitor(get('#auth'));
    installAgent();
    const inspector=createSceneInspector('/api/test');
    get('#web-device-map-toggle').click();
    await wait(100);
    result.overview = get('.map-follow').getAttribute('aria-pressed');
    result.colors = new Set(dots().map(d=>getComputedStyle(d).backgroundColor)).size;
    result.buttons = [...document.querySelectorAll('.map-legend button')].map(d=>d.textContent);
    get('.map-legend [data-kind=worker]').click();
    result.workers=dots().map(d=>d.dataset.kind);
    dots()[0].click();
    await wait(60);
    result.workerCard=get('.live-device strong').textContent;
    result.workerIcon=getComputedStyle(dots()[0],'::before').backgroundImage;
    await inspector.pick({x:.5,y:.5});
    await wait(60);
    result.sceneCard=get('.live-device strong').textContent;
    get('.map-legend [data-kind=""]').click();
    get('.map-device[data-kind=rtg]').click();
    get('.map-legend [data-kind=otk]').click();
    result.filtered = dots().map(d=>d.dataset.kind);
    const select = get('#web-device-map select');
    result.options = select.options.length;
    select.selectedIndex=1;
    select.dispatchEvent(new Event('change'));
    get('.map-legend [data-kind=""]').click();
    devices.pop();
    devices[0].position=point(.75,.65);
    await wait(1100);
    result.next = [dots().length,get('.map-device[data-kind=rtg]').style.left];
    result.card = get('.live-device strong').textContent;
    offline=true;
    document.dispatchEvent(new Event('visibilitychange'));
    await wait(25);
    result.disconnected = dots().length===0 && select.disabled && getComputedStyle(get('.map-legend')).display==='none' &&
      get('#web-device-map output').textContent.includes('正在重试');
    offline=false;
    document.dispatchEvent(new Event('visibilitychange'));
    await wait(25);
    result.recovered = dots().length===5 && !select.disabled && !get('.map-legend').hidden;
    window.dispatchEvent(new CustomEvent('smartport-monitor-pick',{detail:'vehicle/H427'}));
    get('#web-device-map-toggle').click();
    get('#web-agent-input').value='工号 W001 在哪里';
    get('#web-agent form').requestSubmit();
    await wait(1100);
    result.agentText=get('#web-agent-response .conversation').textContent;
    result.person=get('.live-device strong').textContent;
    result.safe=!get('#web-agent-response em');
    get('#web-agent-clear').click();
    await wait(25);
    result.cleared=!get('#web-agent-response .conversation').textContent && get('.live-device').hidden;
    result.error = get('#web-device-map output').textContent;
  } catch (e) {result.error = e.stack;}
  get('#result').textContent=encodeURIComponent(JSON.stringify(result));
}

test('production map follows equipment, inspects workers and removes expired markers', {skip:!browser},()=>{
  const dir=fs.mkdtempSync(path.join(os.tmpdir(),'port-map-'));
  try {
    const asset=name=>fs.readFileSync(path.join(__dirname,'../omniverse/web/smartport-'+name),'utf8');
    const file=path.join(dir,'index.html');
    fs.writeFileSync(file,'<!doctype html><html class="smartport-video-only"><meta charset="utf-8"><style>'+asset('agent.css')+
      '</style><body><div id="auth"></div><pre id="result"></pre><script type="module">'+
      'function installAgent(){const createStsStatisticsPanel=()=>null,enablePanelDrag=()=>null;\n'+
      asset('agent.js').replace(/^import .*$/gm,'')+'\n}\n'+
      asset('session.js').slice(asset('session.js').indexOf('function installPortMonitor('),
        asset('session.js').indexOf('if(new URLSearchParams(location.search)'))+'\n'+
      asset('touch.js')+'\n'+asset('map-controls.js').replace(/^import .*$/gm,'')+'\n'+asset('device-map.js').replace(/^import .*$/m,'')+
      '\n;('+exercise+')()</script>');
    const html=execFileSync(browser,['--headless=new','--disable-gpu','--disable-extensions',
      '--disable-background-networking','--no-first-run','--no-default-browser-check',
      '--virtual-time-budget=2800','--window-size=1440,900','--user-data-dir='+path.join(dir,'profile'),
      '--dump-dom',pathToFileURL(file).href],{encoding:'utf8',timeout:20000,windowsHide:true,stdio:['ignore','pipe','pipe']});
    const r=JSON.parse(decodeURIComponent(html.match(/<pre id="result">([^<]+)<\/pre>/)[1]));
    assert.equal(r.error,'');
    assert.equal(r.overview,'false');
    assert.equal(r.colors,6);
    assert.equal(r.buttons.length,7);
    assert.ok(r.buttons.includes('人员 1'));
    assert.deepEqual(r.workers,['worker']);
    assert.match(r.workerCard,/现场人员 · 测试甲/);
    assert.match(r.workerIcon,/radial-gradient/);
    assert.deepEqual(r.filtered,['otk']);
    assert.equal(r.options,2);
    assert.match(r.sceneCard,/现场人员 · 测试甲/);
    assert.deepEqual(r.follows,['worker/one','worker/one','rtg/H220','vehicle/车牌']);
    assert.match(r.card,/车牌/);
    assert.equal(r.question,'工号 W001 在哪里');
    assert.match(r.agentText,/人员查询.*测试甲/);
    assert.match(r.person,/现场人员 · 测试甲/);
    assert.ok(r.safe && r.cleared);
    assert.deepEqual(r.next,[5,'75%']);
    assert.ok(r.disconnected && r.recovered);
    assert.deepEqual(r.calls,Array(4).fill('/api/test/device-map'));
  } finally {
    fs.rmSync(dir,{recursive:true,force:true,maxRetries:3});
  }
});
