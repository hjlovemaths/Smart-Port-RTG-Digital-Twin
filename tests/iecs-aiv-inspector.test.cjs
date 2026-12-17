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
].find(candidate => candidate && fs.existsSync(candidate));

async function exercise() {
  const get = selector=>document.querySelector(selector);
  const actions = [], checks = {};
  const layers = {
    plan:[[[-40,0,0],[0,0,0],[15,0,0],[34,0,0]],[[15,0,0],[0,0,0]]],granted:[[[0,0,0],[15,0,0]]],
    pending:[[[15,0,0],[34,0,0]]],detour:[[[0,0,0],[7,4,0],[15,0,0]]],
    topology:[[[0,-20,0],[0,25,0]]],prediction:[[[6,2,0],[12,2,0],[12,-2,0],[6,-2,0],[6,2,0]]],
    conflict:[[[17,2,0],[21,2,0],[21,-2,0],[17,-2,0],[17,2,0]]],
  };
  const guidance=[];
  let following='', requested=[], ground={vehicle:'',layers:[],timers:true,transparency:70};
  const row={id:'AIV08',name:'AIV008',xyz:[0,0,2],yaw:0,task:'IECS96-0008',source:'岸桥 2',target:'2C-15',
    speed_kmh:0,remaining_m:386,eta_s:82,lane:'Lane_102',next_lane:'Lane_108',permission:'待预约',
    status:'等待通行',wait_reason:'等待前车',replans:1,waiting:true,wait_s:72,can_replan:true};
  const api = async (url,body)=>{
    if(body) {
      if (body.action==='guidance') {
        guidance.push(body);
        ground={...ground,...body}; requested=body.layers; return ground;
      }
      actions.push(body);
      if(body.action==='follow') following=body.vehicle;
      else if(body.action==='release') following='';
      return {message:body.action==='replan'?'已重算':''};
    }
    return {ground,vehicles:[row,{...row,id:'AIV09',name:'AIV009',xyz:[2,0,2]}],
      layers:Object.fromEntries(requested.map(k=>[k,layers[k]])),
      following,run_id:'wave7',paused:false,speed:1};
  };
  const tick = ()=>new Promise(resolve=>setTimeout(resolve,40));
  try {
    const sync=window.mountIecsAivView(get('[data-aiv-inspection]'),get('video'),api);
    const overlay=get('#iecs-aiv-card canvas'), ctx=overlay.getContext('2d');
    const stroke=ctx.stroke.bind(ctx), strokes=[];
    ctx.stroke=()=>{
      strokes.push({color:ctx.strokeStyle,width:ctx.lineWidth,alpha:ctx.globalAlpha,dash:ctx.getLineDash()});
      stroke();
    };
    sync({status:'running',aiv_scale:{status:'running'}});await tick();
    window.dispatchEvent(new CustomEvent('iecs-pick-aiv',{detail:row.id}));await tick();
    checks.card=get('#iecs-aiv-card').innerText;
    checks.noOverlay=!get('#iecs-aiv-timers') && !get('#iecs-aiv-overlay');
    checks.defaults=requested;
    checks.defaultStroke=strokes[0];
    const slider=get('[data-transparency]'), number=get('[data-transparency-value]');
    const slide=value=>{slider.value=value;slider.dispatchEvent(new Event('input'));};
    checks.start=[slider.min,slider.max,slider.step,slider.value,number.textContent,ground.transparency];
    checks.sliderTitle=slider.labels[0].textContent;
    get('[data-toggle]').click();
    const count=guidance.length;
    for(let percent=10;percent<=100;percent++) slide(percent);
    checks.live=[number.textContent,slider.getAttribute('aria-valuetext')];
    await new Promise(resolve=>setTimeout(resolve,130));
    checks.throttled=[guidance.length-count,ground.transparency];
    slide(0);slider.dispatchEvent(new Event('change'));await tick();
    checks.clear=[ground.transparency,number.textContent];
    strokes.length=0;
    slide(41); get('[data-all]').click();await tick();checks.layers=requested;
    checks.bands=strokes.slice(0,5);
    checks.areas=strokes.slice(5,7);
    checks.swatches=[...document.querySelectorAll('.aiv-layers .aiv-band')].map(el=>getComputedStyle(el).height);
    checks.merged=ground.transparency;
    ground={...ground,preview:true,transparency:88};
    document.dispatchEvent(new Event('visibilitychange'));await tick();
    checks.preview=[get('[data-preview]').innerText,get('[data-replan]').disabled,
                    slider.valueAsNumber,number.textContent];
    ground={...ground,preview:false};
    document.dispatchEvent(new Event('visibilitychange'));await tick();
    checks.normal=get('[data-preview]').hidden;
    checks.drawn=ctx.getImageData(0,0,overlay.width,overlay.height).data.some(v=>v);
    get('[data-all]').click();await tick();checks.none=requested;
    const topology=get('.aiv-layers input[value=topology]');
    topology.click();await tick();
    checks.topologyOnly=!get('#iecs-aiv-card figure').hidden && requested.length===1 && requested[0]==='topology';
    topology.click();await tick();
    get('[data-path]').click();await tick();checks.restored=requested;
    get('[data-follow]').click();await tick();checks.follow=get('[data-follow]').textContent;
    get('[data-replan]').click();await tick();checks.feedback=get('#iecs-aiv-card p').textContent;
    get('[data-path]').click();await tick();checks.off=requested.length;
    get('[data-timers]').click();await tick();checks.hidden=!ground.timers;
    get('[data-close]').click();await tick();checks.closed=get('#iecs-aiv-card').hidden;
    sync(null);checks.detached=get('[data-aiv-inspection]').hidden;
  } catch (e) { checks.error=e.stack; }
  get('output').textContent=JSON.stringify({actions,checks});
}

test('pick AIV, read card, toggle Kit layers without a video overlay, follow, replan and release', {skip:!browser},()=>{
  const dir=fs.mkdtempSync(path.join(os.tmpdir(),'iecs-aiv-hud-'));
  try {
    const read=name=>fs.readFileSync(path.join(__dirname,'../omniverse/web/smartport-aiv-inspector.'+name),'utf8');
    const file=path.join(dir,'index.html');
    fs.writeFileSync(file,'<!DOCTYPE html><html style="--iecs-width:350px"><meta charset="utf-8"><style>'+read('css')+
      '</style><body><video style="width:900px;height:506px;object-fit:contain"></video><div id="iecs-workbench"><div data-aiv-inspection></div></div><output></output><script>'+read('js')+
      '</script><script>('+exercise+')()</script></body></html>');
    const html=execFileSync(browser,['--headless=new','--disable-gpu','--disable-extensions','--disable-background-networking',
      '--no-first-run','--no-default-browser-check','--virtual-time-budget=2500','--user-data-dir='+path.join(dir,'profile'),
      '--dump-dom',pathToFileURL(file).href],{encoding:'utf8',timeout:20000,windowsHide:true,stdio:['ignore','pipe','pipe']});
    const {actions,checks}=JSON.parse(html.match(/<output>([^<]+)<\/output>/)[1]);
    assert.equal(checks.error,undefined);
    for (const text of ['AIV008','IECS96-0008','386 m','82 s','Lane_108','等待前车','72 秒']) assert.ok(checks.card.includes(text),text);
    assert.ok(checks.noOverlay);
    assert.deepEqual(checks.defaults,['granted']);
    assert.equal(checks.defaultStroke.color,'#38e290');
    assert.ok(Math.abs(checks.defaultStroke.alpha-.30)<.001);
    assert.equal(checks.sliderTitle,'路径带透明度');
    assert.deepEqual(checks.start,['0','100','1','70','70%',70]);
    assert.deepEqual(checks.live,['100%','100%']);
    assert.deepEqual(checks.throttled,[1,100]);
    assert.deepEqual(checks.clear,[0,'0%']);
    assert.equal(checks.merged,41);
    assert.deepEqual(checks.bands.map(s=>s.color),['#f3f7ff','#428cff','#c482ff','#38e290','#ffdb4d']);
    for (const band of checks.bands) {
      assert.equal(band.width,checks.defaultStroke.width);
      assert.ok(band.width>3 && Math.abs(band.alpha-.59)<.001);
      assert.deepEqual(band.dash,[]);
    }
    assert.deepEqual(checks.swatches,Array(5).fill('7px'));
    assert.deepEqual(checks.areas.map(s=>s.color),['#ff963f','#ff5265']);
    assert.ok(checks.areas.every(s=>s.alpha===1 && s.width<checks.defaultStroke.width));
    assert.ok(checks.topologyOnly);
    assert.match(checks.preview[0],/静态预览 · 未派单/);
    assert.deepEqual(checks.preview.slice(1),[true,88,'88%']);
    assert.ok(checks.normal);
    assert.equal(checks.layers.length,7);
    assert.deepEqual(checks.none,[]);
    assert.deepEqual(checks.restored,['granted']);
    assert.ok(checks.drawn && checks.closed && checks.detached);
    assert.equal(checks.follow,'停止跟随');
    assert.equal(checks.feedback,'已重算');
    assert.equal(checks.off,0);assert.ok(checks.hidden);
    assert.deepEqual(actions.map(a=>a.action),['follow','replan','release']);
    assert.equal(actions[1].run_id,'wave7');
  } finally {fs.rmSync(dir,{recursive:true,force:true,maxRetries:3,retryDelay:150});}
});
