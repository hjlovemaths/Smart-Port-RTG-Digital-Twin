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
].find(file=>file && fs.existsSync(file));

function setup(enabled,role) {
  const video=document.querySelector('#remote-video');
  video.setPointerCapture=()=>{};
  video.hasPointerCapture=()=>false;
  const result=window.result={commands:[],max:0,width:innerWidth};
  const point=(longitude,latitude)=>({longitude,latitude});
  const map={map:{name:'外四',production:true,regions:[
    {name:'4C',yard_id:'4C',kind:'yard',sw:point(.1,.15),ne:point(.35,.4)}],
    bounds:{sw:point(0,0),ne:point(1,1)},size_m:{width:2750,height:1800}},
    map_heading_deg:32,map_heading_time:2,
    map_camera:{center:point(.5,.4),pitch_deg:44,span_m:[1350,950]},devices:[]};
  let active=0,mode='',serial=0,lease='';
  window.fetch=async(url,options={})=>{
    const success=body=>({ok:true,json:async()=>body});
    if(url==='/auth/me') return success({username:'Demo',role,port_monitor:true,port_roam:enabled || undefined});
    if(url==='/api/port-monitor' && options.method==='POST') {
      result.commands.push({op:'follow',key:options.body.get('key')});
      return success({ok:true});
    }
    if(url.startsWith('/api/port-monitor')) return success({devices:[],link:'subscribed',fps:31});
    if(url.endsWith('/device-map')) return success(structuredClone(map));
    const cmd=JSON.parse(options.body);
    result.commands.push(cmd);
    if(url.endsWith('/device-view')) return success({});
    if(url.endsWith('/navigate')) return success({distance_m:55});
    if(url!=='/api/port-roam' || options.method!=='POST' || cmd.action!=='roam') throw Error('Unexpected route');
    result.max=Math.max(result.max,++active);
    if(result.delay && cmd.op==='input') await new Promise(resolve=>setTimeout(resolve,120));
    active--;
    if(result.revoked) return success({ok:true,active:false});
    if(result.noLanding && cmd.mode==='walk') {
      return {ok:false,status:400,json:async()=>({detail:'附近没有可步行路面'})};
    }
    const changed=cmd.op==='enter' || cmd.op==='goto';
    if(changed) {mode=cmd.mode || 'fly';lease='camera-'+ ++serial;}
    else if(cmd.lease!==lease) result.badLease=true;
    else if(cmd.op==='exit' || cmd.op==='home') mode='';
    else if(mode==='tour' && ['stop','input'].includes(cmd.op)) mode='fly';
    return success({ok:true,active:!!mode,mode,lease:changed?lease:undefined,
      height_m:mode==='walk'?1.7:152.6,speed_mps:8.4,blocked:cmd.right===1,label:'<b>共享画面</b>'});
  };
}

async function exercise(enabled) {
  const get=s=>document.querySelector(s), wait=(ms=35)=>new Promise(done=>setTimeout(done,ms));
  const result=window.result, commands=result.commands;
  const video=get('#remote-video');
  function key(key,down=true,extra={}) {
    return video.dispatchEvent(new KeyboardEvent(down?'keydown':'keyup',{key,bubbles:true,cancelable:true,...extra}));
  }
  function press(selector) {get(selector).click();}
  function pointer(type,x,y) {
    video.dispatchEvent(new PointerEvent(type,{button:0,pointerId:1,clientX:x,clientY:y,bubbles:true}));
  }
  try {
    await wait(90);
    result.hasControl=!!get('#port-roaming');
    if(!enabled) {
      pointer('pointerdown',400,250);
      key('w');
      return;
    }
    const panel=get('#port-roaming');
    const clickMode=mode=>press('[data-mode="'+mode+'"]');
    clickMode('fly');
    await wait();
    const rect=panel.getBoundingClientRect();
    result.fits=rect.right<=innerWidth && rect.bottom<=innerHeight && panel.scrollWidth<=panel.clientWidth;
    result.meter=get('.roam-meter').innerText;
    result.safe=!get('.roam-meter b');
    key('w',true,{shiftKey:true});
    await wait(245);
    key('w',false);
    await wait();
    result.held=commands.slice();
    key('d');
    await wait();
    result.blocked=get('.roam-message').textContent;
    window.dispatchEvent(new Event('blur'));
    await wait(170);
    result.blur=commands.at(-1);
    pointer('pointerdown',120,270);
    pointer('pointermove',200,230);
    pointer('pointerup',200,230);
    await wait();
    result.look=commands.at(-1);
    video.dispatchEvent(new WheelEvent('wheel',{clientX:120,clientY:275,deltaY:-90,bubbles:true}));
    key('e');
    await wait();
    result.rise=commands.at(-1);
    key('e',false);
    await wait();
    clickMode('walk');
    await wait();
    const count=commands.length;
    key('q');
    key('q',false);
    const input=get('#port-monitor form input');
    input.focus();
    input.dispatchEvent(new KeyboardEvent('keydown',{key:'w',bubbles:true}));
    await wait();
    result.walk=commands.length===count && get('.roam-meter').innerText.includes('1.7 m');
    clickMode('tour');
    await wait(1100);
    result.tourSpeed=commands.find(c=>c.mode==='tour').speed;
    result.heartbeat=commands.at(-1);
    result.noLanding=true;
    clickMode('walk');
    await wait(80);
    result.failedLanding=[commands.at(-1),get('.roam-message').textContent,get('[data-mode=fly]').getAttribute('aria-pressed')];
    result.noLanding=false;
    press('#web-device-map-toggle');
    await wait(100);
    const area=get('[data-yard-id="4C"].map-region');
    result.hint=get('.map-datum').innerText+' '+area.title;
    area.dispatchEvent(new MouseEvent('click',{detail:1,bubbles:true}));
    area.dispatchEvent(new MouseEvent('dblclick',{detail:2,bubbles:true}));
    await wait();
    result.yard=commands.at(-1);
    const map=get('#web-device-map');
    result.separate=map.getBoundingClientRect().top>=panel.getBoundingClientRect().bottom ||
      map.getBoundingClientRect().left>=panel.getBoundingClientRect().right;
    press('.map-follow');
    press('.map-plus');
    await wait(100);
    const svg=get('.map-basemap');
    const coord=new DOMPoint(5750,4200).matrixTransform(svg.getScreenCTM());
    get('.map-canvas').dispatchEvent(new MouseEvent('dblclick',{bubbles:true,clientX:coord.x,clientY:coord.y}));
    await wait();
    result.point=commands.at(-1);
    result.delay=true;
    key('w');
    await wait(24);
    key('a');
    key('w',false);
    key('a',false);
    await wait(180);
    result.delayed=commands.slice(-2);
    key('Escape');
    await wait();
    result.exit=commands.at(-1);
    area.click();
    await wait();
    result.orbitYard=commands.at(-1);
    clickMode('tour');
    await wait();
    window.dispatchEvent(new CustomEvent('smartport-monitor-follow',{detail:'rtg/H220'}));
    await wait(95);
    result.handoff=commands.slice(-2);
    clickMode('fly');
    await wait();
    key('Home');
    await wait();
    result.home=commands.at(-1);
    clickMode('walk');
    result.revoked=true;
    await wait(1150);
    result.taken=!panel.hasAttribute('data-active');
  } catch(error) {
    result.error=error.stack;
  } finally {
    get('#result').textContent=encodeURIComponent(JSON.stringify(result));
    parent.postMessage(get('#result').textContent,'*');
  }
}

function run(viewport, enabled, role='admin') {
  const directory=fs.mkdtempSync(path.join(os.tmpdir(),'port-roam-ui-'));
  try {
    const asset=name=>fs.readFileSync(path.join(__dirname,'../omniverse/web/smartport-'+name),'utf8');
    const moduleUrl=code=>'data:text/javascript;base64,'+Buffer.from(code).toString('base64');
    const touch=code=>code.replace(/\.\/smartport-touch\.js\?v=\d+/,moduleUrl(asset('touch.js')));
    const map=asset('device-map.js').replace(/\.\/smartport-map-controls\.js\?v=\d+/,moduleUrl(touch(asset('map-controls.js'))));
    const nav=touch(asset('navigation.js')).replace(/\.\/smartport-device-map\.js\?v=\d+/,moduleUrl(map))
      .replace(/\.\/smartport-roam\.js\?v=\d+/,moduleUrl('window.result.loaded=true;'+asset('roam.js')));
    const file=path.join(directory,'index.html');
    const session=asset('session.js').replace("['/', '/index.html'].includes(location.pathname)",'true');
    const [width,height]=viewport.split(',').map(Number);
    const modules=width<500?[session,nav]:[nav,session];
    const fixture=`<!doctype html><html class="smartport-video-only"><meta charset="utf-8">
      <style>body{margin:0;overflow:hidden}#remote-video{width:100vw;height:100vh}${asset('agent.css')}</style>
      <body><video id="remote-video"></video><pre id="result"></pre>
      <script> (${setup})(${enabled},${JSON.stringify(role)})</script>
      <script type="module">
        await import('${moduleUrl(modules[0])}');
        await import('${moduleUrl(modules[1])}');
        await (${exercise})(${enabled && role==='admin'});
      </script>`;
    // Chrome may enforce a minimum desktop window width. Use an actual
    // narrow frame and verify its CSS pixel width in the assertions below.
    const page=fixture.replaceAll('&','&amp;').replaceAll('"','&quot;');
    fs.writeFileSync(file,`<!doctype html><meta charset="utf-8"><pre id="result" hidden></pre>
      <script>onmessage=e=>document.querySelector('#result').textContent=e.data</script>
      <iframe width="${width}" height="${height}" srcdoc="${page}"></iframe>`);
    const html=execFileSync(browser,['--headless=new','--disable-gpu','--disable-extensions',
      '--disable-background-networking','--no-first-run','--no-default-browser-check',
      '--virtual-time-budget=5100','--window-size='+viewport,'--user-data-dir='+path.join(directory,'profile'),
      '--dump-dom',pathToFileURL(file).href],{encoding:'utf8',timeout:20000,windowsHide:true,maxBuffer:3000000,
      stdio:['ignore','pipe','pipe']});
    return JSON.parse(decodeURIComponent(html.match(/<pre id="result"[^>]*>([^<]*)<\/pre>/)[1]));
  } finally {
    assert.equal(path.dirname(directory),path.resolve(os.tmpdir()));
    fs.rmSync(directory,{recursive:true,force:true,maxRetries:3});
  }
}

test('old production servers retain orbit controls with no roaming request',{skip:!browser},()=>{
  const r=run('1280,720',false);
  assert.equal(r.error,undefined);
  assert.equal(r.hasControl,false);
  assert.equal(r.loaded,undefined);
  assert.equal(r.commands[0].pan_y,10);
});

test('a non-admin never loads the roaming module',{skip:!browser},()=>{
  const r=run('1280,720',true,'viewer');
  assert.equal(r.error,undefined);
  assert.equal(r.hasControl,false);
  assert.equal(r.loaded,undefined);
});

for(const viewport of ['1366,768','360,680']) test('roaming controls and camera handoff '+viewport,{skip:!browser},()=>{
  const r=run(viewport,true);
  assert.equal(r.error,undefined);
  assert.equal(r.width,Number(viewport.split(',')[0]));
  assert.ok(r.loaded && r.hasControl && r.fits && r.safe);
  assert.match(r.meter,/152.6 m/);
  assert.ok(r.held.filter(c=>c.op==='input' && c.forward===1 && c.boost).length>=2);
  assert.equal(r.held.at(-1).op,'stop');
  assert.match(r.blocked,/受阻/);
  assert.equal(r.blur.op,'stop');
  assert.ok(r.look.yaw>0 && r.look.pitch>0 && r.look.op==='input');
  assert.equal(r.rise.up,1);
  assert.equal(r.rise.speed,2);
  assert.ok(r.walk);
  assert.equal(r.heartbeat.op,'state');
  assert.equal(r.tourSpeed,1);
  assert.equal(r.failedLanding[0].op,'stop');
  assert.deepEqual(r.failedLanding.slice(1),['附近没有可步行路面','true']);
  assert.ok(r.separate);
  assert.match(r.hint,/双击堆场或空地.*双击飞往4C堆场/);
  assert.equal(r.yard.yard_id,'4C');
  assert.ok(Math.abs(r.point.x-.575)<.02 && Math.abs(r.point.y-.42)<.02);
  assert.deepEqual(r.delayed.map(c=>c.op),['input','stop']);
  assert.equal(r.exit.op,'exit');
  assert.deepEqual(r.orbitYard,{yard_id:'4C'});
  assert.deepEqual(r.handoff.map(c=>c.op),['exit','follow']);
  assert.equal(r.home.op,'home');
  assert.ok(r.taken);
  assert.equal(r.max,1);
  assert.equal(r.badLease,undefined);
  assert.ok(!r.commands.some(c=>c.orbit_x || c.pan_x || c.zoom));
});
