// Runs only against local application modules and anonymous sample data.
// Set NODE_PATH to a directory containing playwright-core if it isn't local.
const assert=require('node:assert/strict');
const test=require('node:test');
const path=require('node:path');
const fs=require('node:fs');
let chromium;
try {({chromium}=require('playwright-core'));} catch(e) {if(e.code!=='MODULE_NOT_FOUND') throw e;}
const executablePath=[process.env.SMARTPORT_TEST_BROWSER,'C:/Program Files/Google/Chrome/Application/chrome.exe',
  'C:/Program Files (x86)/Microsoft/Edge/Application/msedge.exe',chromium?.executablePath()].find(p=>p&&fs.existsSync(p));
// A packaged viewer can also be checked without connecting to its live server.
const packaged=process.env.SMARTPORT_TEST_WEB_ROOT;
const root=packaged||path.join(__dirname,'../omniverse/web');
const viewer=fs.readFileSync(packaged?path.join(root,'index.html'):path.join(__dirname,'../omniverse/scripts/rtg_webrtc_viewer.py'),'utf8');
const styles=[...viewer.matchAll(/<style>([\s\S]*?)<\/style>/g)].map(m=>m[1]).join('\n');
const html=`<!doctype html><html lang="zh" class="smartport-video-only"><head>
<meta charset="utf-8"><meta name="viewport" content="width=device-width,initial-scale=1">
<style>.stream-content {display:flex;align-items:center;justify-content:center}${styles}</style>
${viewer.split('\n').filter(s=>/^<(link|script).*smartport-(agent\.css|hdt[^"]*\.css|session\.js|navigation\.js)/.test(s)).join('\n')}
</head><body><div class="stream-content"><video id="remote-video" playsinline muted></video></div>
<script>Object.defineProperties(document.querySelector('video'),{videoWidth:{value:1920},videoHeight:{value:1080}})</script></body></html>`;

async function mount(page,historyRows) {
  const commands=[],errors=[];
  const now=Date.now(),start=now-90000;
  const vehicles=Array.from({length:135},(_,i)=>({key:'vehicle/H'+(300+i),name:'H'+(300+i),model:'ITK',
    available:true,online:true,task:'装船',place:'测试路',speed:20}));
  const devices=vehicles.map(v=>[v.key,v.model,v.name,true]);
  devices.push(['rtg/H245','RTG','H245',true],['ship/TEST','SHIP','TEST',true]);
  const sample={devices,link:'subscribed',now,layers:9,labelKinds:[],streams:{},fleet:{directory:true,vehicles},
    ships:{'ship/TEST':{start:15,english:'TEST STAR',state:'靠泊'}},
    yards:{'35':{block:'35',updated:now,count:3,capacity:16,flows:{出口箱:3}}},
    yard:{block:'35',updated:now,bays:{'06':{'5':['1','2']},'28':{'4':['1']},'52':{'3':['2']},'90':{'2':['1']}}}};
  const samples=Array.from({length:8},(_,i)=>({at:start+i*10000,x:i*16,y:0,speed:12,task:'A',type:'LOAD',load:true,road:'测试路'}));
  let mode='';
  page.on('pageerror',e=>errors.push(e.message));
  await page.route('**/*',async route=>{
    const request=route.request(),url=new URL(request.url()),p=url.searchParams,pathname=url.pathname;
    if(url.origin!=='https://port.test') return route.abort();
    if(pathname==='/') return route.fulfill({contentType:'text/html',body:html});
    if(pathname.startsWith('/static/')) {
      const file=path.join(root,path.basename(pathname));
      if(!fs.existsSync(file)) {errors.push('Missing '+pathname);return route.abort();}
      return route.fulfill({path:file});
    }
    const ok=json=>route.fulfill({json});
    if(pathname==='/auth/me') return ok({role:'admin',username:'demo',port_monitor:true,port_hdt:true,port_roam:true});
    if(request.method()==='POST') {
      const raw=request.postData(),body=raw.startsWith('{')?JSON.parse(raw):Object.fromEntries(new URLSearchParams(raw));
      commands.push({pathname,...body});
      if(pathname.endsWith('inspect-at')) return ok({rows:[],yardSlot:{block:'35',bay:6,row:5,level:2}});
      if(pathname==='/api/port-roam') {
        if(body.op==='enter') mode=body.mode;
        if(['exit','home'].includes(body.op)) mode='';
        return ok({active:!!mode,mode,lease:'demo',label:'漫游'});
      }
      if(body.highlightSlot) return ok({baySection:{block:'35',bay:'06',lanes:{'5':[1,2]}}});
      if(body.labelKinds) {sample.labelKinds=body.labelKinds==='none'?[]:body.labelKinds.split(',');return ok({labelKinds:sample.labelKinds});}
      return ok({ok:true,distance_m:200});
    }
    if(pathname.endsWith('device-map')) return ok({map:{name:'港区',production:true,regions:[],size_m:{width:100,height:100},
      bounds:{sw:{latitude:0,longitude:0},ne:{latitude:1,longitude:1}}},devices:[
      {kind:'worker',name:'人员',id:'w',monitorKey:'worker/1',position:{latitude:.5,longitude:.5}},
      {kind:'rtg',name:'H245',id:'rtg',monitorKey:'rtg/H245',position:{latitude:.4,longitude:.4}}]});
    const key=p.get('key'),detail={key,now,timestamp:now,link:'subscribed',tasks:{state:'idle',items:[]},info:{}};
    if(key==='worker/1')return ok({...detail,model:'WORKER',name:'人员',x:0,y:0});
    if(key?.startsWith('vehicle/'))return ok({...detail,name:key.slice(8),model:'ITK',position:{x:0,y:0},info:{taskId:'A',vehicleSpeed:12}});
    if(key?.startsWith('rtg/'))return ok({...detail,name:'H245',model:'RTG',rtg:{block:'35',bay:6},sample:{},motion:{},plc:{values:{}}});
    if(key?.startsWith('ship/'))return ok({...detail,name:'TEST',model:'SHIP',layoutVersion:'v1',info:{
      scheduleId:1,vesselEnName:'TEST STAR',shipLengthUsed:96,shipWidthUsed:16,pictureTotal:1,pictureCount:1,taskCount:1}});
    if(p.has('shipBays')) return ok({key:'ship/TEST',schedule:1,layoutVersion:'v1',geometry:{centers:{1:0,2:3.16,3:6.32},bridge:21,
      spacing:2.5,centered:{1:true,3:true}},limits:[[1,0,2,4],[3,1,2,4]],slots:[[1,0,82,20,'box',{}]],moves:[]});
    const hdt=p.get('hdt');
    if(hdt==='truck') return ok({samples,first:start});
    if(hdt==='truckJobs') return ok({rows:historyRows||[
      {id:'A',type:'LOAD',start,end:start+70000,box:'DEMO1234567'},
      {id:'B',type:'DSCH',start:start+71000,end:start+81000,box:'DEMO7654321'}]});
    if(hdt==='truckTrack'||hdt==='truckReplay')return ok({source:'session',ticket:'demo',points:samples});
    if(hdt==='rtg')return ok({at:now,total:2,rows:[
      {macNo:'H245',oisCompletionTimeStr:'2026-12-28 09:20:00',oisCntrNo:'TEST0000001',opModeStr:'卸船'},
      {macNo:'H245',oisCompletionTimeStr:null,oisCntrNo:'TEST0000002',opModeStr:'装船'}]});
    if(hdt==='analysis')return ok({first:start,last:now,cranes:[],queues:[],observed:[],jobs:[],roads:[]});
    if(hdt) return ok({rows:[],total:0,at:now});
    return ok(sample);
  });
  await page.goto('https://port.test/');
  await page.locator('[data-filter=ITK]').waitFor();
  return {commands,errors,sample};
}

async function checkToolbarCentre(page) {
  const offset=await page.evaluate(()=>{
    const rect=s=>document.querySelector(s).getBoundingClientRect();
    const top=document.querySelector('#hdt.hd-ships')?rect('.hd-fleet').bottom:rect('.hd-top').bottom;
    const dock=document.querySelector('.hd-dock'),bottom=dock.hidden?innerHeight:rect('.hd-dock').top;
    const bar=rect('.hd-tools');
    return Math.abs(bar.top+bar.bottom-top-bottom)/2;
  });
  assert.ok(offset<2,'toolbar stays on the vertical centre of the scene: '+offset);
}

async function gesture(client,points) {
  const send=(type,list)=>client.send('Input.dispatchTouchEvent',{type,
    touchPoints:list.map(([x,y],id)=>({x,y,id:id+1}))});
  await send('touchStart',points[0]);
  for(const point of points.slice(1)) {
    await send('touchMove',point);
    await new Promise(resolve=>setTimeout(resolve,25));
  }
  await send('touchEnd',[]);
}
const pinch=(client,x,y)=>gesture(client,[35,47,62,78].map(d=>[[x-d,y],[x+d,y]]));

test('touch panel reachability, search, device return, camera gestures and replay on tablet',
  {skip:!chromium||!executablePath?'requires playwright-core and Chromium':false,timeout:120000},async()=>{
  const browser=await chromium.launch({executablePath,headless:true,args:['--use-angle=swiftshader','--enable-unsafe-swiftshader',
    '--disable-background-networking','--no-first-run']});
  try {
    const ctx=await browser.newContext({viewport:{width:768,height:1024},hasTouch:true,isMobile:true,deviceScaleFactor:1,locale:'zh-CN'});
    const page=await ctx.newPage();
    page.setDefaultTimeout(4500);
    const {commands,errors,sample}=await mount(page);
    const client=await ctx.newCDPSession(page);
    const $=selector=>page.locator(selector).first(),tap=selector=>$(selector).tap();
    const wait=async()=>page.waitForTimeout(140);
    async function visible(selector) {
      await $(selector).waitFor({state:'visible'});
      const obscured=await page.locator(selector).evaluateAll(elements=>elements.filter(e=>{
        const r=e.getBoundingClientRect(),x=r.left+r.width/2,y=r.top+r.height/2;
        return r.left<0||r.top<0||r.right>innerWidth+1||r.bottom>innerHeight+1||
          !e.contains(document.elementFromPoint(x,y));
      }).map(e=>e.outerHTML.slice(0,90)));
      assert.deepEqual(obscured,[],selector+' must be visible and tappable');
    }
    async function rotate(width,height) {
      await page.setViewportSize({width,height});
      await page.waitForTimeout(235);
    }
    const art=await page.locator('.hv-dock .hv-art use').evaluateAll(list=>list.map(el=>el.getBBox().width));
    assert.equal(art.length,8);
    assert.ok(art.every(n=>n>20),'each equipment profile resolves to visible SVG geometry');
    await rotate(390,844);
    await visible('[data-tab],.hd-top>button');
    for(const [w,h] of [[768,1024],[1024,768],[1180,820],[820,1180],[1366,1024],[744,1133],[1024,650]]) {
      await rotate(w,h);
      await visible('[data-tab],[data-filter],[data-label-toggle],.hd-close,[data-tool=locate],#web-device-map-toggle');
      assert.equal(await $('[data-tool=locate]').getAttribute('aria-pressed'),'false');
    }
    await rotate(768,1024);
    await tap('[data-tool=more]');
    await visible('[data-shortcut=history],[data-shortcut=road],[data-shortcut=tour]');
    await tap('.hd-close');
    await tap('[data-tool=search]');
    await $('[aria-label="快速定位"]').fill('H331');
    await visible('.hd-search-list [data-focus="vehicle/H331"]');
    await tap('.hd-close');
    await tap('[data-tool=locate]');
    const pictures=()=>commands.filter(c=>c.pathname.endsWith('inspect-at'));
    await pinch(client,352,490);await wait();
    assert.ok(commands.some(c=>c.zoom>0),'pinch zooms the scene');
    await gesture(client,[[[220,480],[350,480]],[[238,500],[368,500]],[[277,534],[407,534]]]);await wait();
    assert.ok(commands.some(c=>c.pan_x>0 && c.pan_y>0),'two fingers pan the camera');
    assert.equal(pictures().length,0,'two-finger release never picks a box');
    await page.touchscreen.tap(352,490);
    await visible('.hd-box [aria-label="关闭面板"]');
    assert.ok(pictures().at(-1).pickContainers);
    await tap('[data-tool=locate]');
    await page.touchscreen.tap(352,490);await wait();
    assert.equal(pictures().at(-1).pickContainers,false);
    assert.equal(await $('.hd-box').count(),0);
    await tap('[data-filter=ITK]');
    await visible('.hv-search,.hv-tabs button');
    // A poll between touchstart and touchend must not remove the pressed card.
    const tile=$('.hv-tile[data-focus="vehicle/H300"]');
    const tileArea=await tile.boundingBox();
    await client.send('Input.dispatchTouchEvent',{type:'touchStart',touchPoints:[{x:tileArea.x+32,y:tileArea.y+40,id:1}]});
    // Keep later five-second polls consistent with the incoming update, even
    // if the real browser reaches the periodic refresh during this gesture.
    sample.fleet.vehicles[0].speed=30;
    await page.evaluate(()=>{
      const monitor=document.getElementById('port-monitor');
      const next=structuredClone(monitor.snapshot);
      next.fleet.vehicles[0].speed=30;
      monitor.hdt.overview(next);
    });
    assert.match(await tile.innerText(),/20.0/);
    await client.send('Input.dispatchTouchEvent',{type:'touchEnd',touchPoints:[]});
    await tap('.hd-list-return');
    await wait();
    assert.match(await tile.innerText(),/30.0/);
    const field=$('.hv-search');
    await field.fill('h4 01');
    assert.equal(await page.locator('.hv-tile').count(),1);
    await tap('.hv-tile');
    await visible('[data-truck-close],[data-truck-fold],.hd-list-return');
    await tap('.hd-list-return');
    assert.equal(await field.inputValue(),'h4 01');
    await field.fill('331');
    await tap('.hv-tile');
    await page.locator('.ht-info strong',{hasText:'H331'}).waitFor();
    await visible('.ht-jump');
    await visible('[data-truck-panel]');
    await tap('[data-truck-panel]');
    assert.ok(await $('.hd-dock').isHidden());
    assert.equal(await $('[data-truck-panel]').getAttribute('aria-expanded'),'false');
    await tap('[data-truck-panel]');
    await visible('.ht-jump');
    await $('.ht-jump').selectOption('A');
    await wait();
    assert.deepEqual(errors,[]);
    assert.ok(await $('.ht-replay').isVisible(),await $('.hd-dock').innerText());
    await tap('[data-truck-play]');
    await visible('[data-truck-exit],[data-truck-camera],[data-truck-seek],[data-truck-rate]');
    const recent=commands.length;
    await tap('[data-truck-panel]');
    assert.ok(await $('.hd-dock').isHidden());
    await visible('[data-truck-play],[data-truck-panel],[data-truck-camera]');
    await tap('[data-truck-panel]');
    assert.ok(await $('.hd-dock').isVisible());
    await page.touchscreen.tap(175,258);
    await pinch(client,350,500);
    await gesture(client,[[[311,490]],[[345,492]],[[370,508]]]);await wait();
    await gesture(client,[[[220,480],[350,480]],[[238,500],[368,500]],[[277,534],[407,534]]]);await wait();
    const moves=commands.slice(recent).filter(c=>c.ticket==='demo' && ['zoom','camera'].includes(c.replay));
    assert.ok(moves.some(c=>c.zoom>0));
    assert.ok(moves.some(c=>c.orbit_x>0 && c.orbit_y>0));
    assert.ok(moves.some(c=>c.pan_x>0 && c.pan_y>0));
    assert.ok(!commands.slice(recent).some(c=>c.replay==='stop'||c.pathname.endsWith('/navigate')));
    for(const [w,h] of [[390,844],[744,1133],[1024,650],[1024,768],[1194,834],[768,1024]]) {
      await rotate(w,h);
      await visible('[data-truck-exit],[data-truck-camera],[data-truck-seek],[data-truck-rate],[data-truck-close],[data-truck-play]');
    }
    await tap('[data-truck-exit]');await tap('[data-truck-close]');
    await tap('[data-filter=WORKER]');
    await visible('.map-close');
    await page.waitForSelector('[data-kind=worker][aria-pressed=true]');
    assert.equal(await page.locator('.map-device:visible').count(),1);
    const layer=$('.map-layer'),before=await layer.evaluate(e=>e.style.transform);
    const rect=await $('.map-canvas').boundingBox();
    await pinch(client,rect.x+rect.width/2,rect.y+rect.height*.4);await wait();
    assert.notEqual(await layer.evaluate(e=>e.style.transform),before);
    await tap('.map-legend [data-kind=sts]');
    await visible('.map-empty button');
    assert.match(await $('.map-empty span').innerText(),/暂无/);
    await tap('.map-empty button');
    assert.equal(await page.locator('.map-device:visible').count(),2);
    await tap('.map-close');
    await tap('[data-filter=RTG]');await tap('.hv-rtg');
    await visible('[data-qc-fold],[data-qc-close],.hd-list-return');
    await visible('.hq-jump,[data-qc-opt]');
    await $('.hq-jump').selectOption('1');
    assert.equal(await $('[data-qc-index="1"]').getAttribute('aria-current'),'true');
    await tap('[data-qc-close]');
    await tap('[data-tab=yard]');await visible('.hy-zone [data-zone],.hy-zone [role=switch]');
    await tap('[data-zone="-1"]');await tap('[data-yard-key="35"]');
    await visible('[data-yard-back],[data-yard-lane],[data-yard-jump],[data-bay-id="6"] .hy-cells button');
    await $('[data-yard-jump]').selectOption('90');
    await wait();
    await visible('[data-bay-id="90"] .hy-cells button');
    assert.ok(commands.some(c=>c.highlightBay==='3590'));
    await tap('[data-bay-id="90"] .hy-cells button');
    await visible('.hd-box [aria-label="关闭面板"]');
    await tap('[data-tab=ships]');await tap('.hd-hull:enabled');
    await page.waitForSelector('canvas[data-renderer=webgl2]');
    const model=$('.hs-water canvas'),r=await model.boundingBox();
    await pinch(client,r.x+r.width/2,r.y+r.height/2);
    assert.equal(await page.locator('.hs-grid [aria-pressed=true]').count(),0);
    assert.equal(await $('[data-pose=top]').getAttribute('aria-pressed'),'false');
    await visible('[data-return],[data-tool=locate],[data-shift-bay],[data-expand-bays]');
    const height=(await $('.hs-board').boundingBox()).height;
    await tap('[data-expand-bays]');
    assert.ok((await $('.hs-board').boundingBox()).height>height);
    await tap('[data-expand-bays]');
    assert.equal(await $('[data-expand-bays]').getAttribute('aria-expanded'),'false');
    await tap('[data-return]');
    sample.devices.push(['ship/TEST2','SHIP','TEST2',true]);
    sample.ships['ship/TEST2']={start:110,english:'SECOND',frame:[.31,.04]};
    await page.evaluate(data=>document.getElementById('port-monitor').hdt.overview(data),sample);
    const first=await $('[data-ship="ship/TEST"]').boundingBox();
    const swipe=distances=>gesture(client,distances.map(dx=>[[first.x+dx,first.y+first.height/2]]));
    await swipe([130,110,82,48,20]);
    assert.equal(await $('.hd-fleet [aria-pressed=true]').getAttribute('data-ship'),'ship/TEST2');
    await swipe([20,48,82,110,130]);
    assert.equal(await $('.hd-fleet [aria-pressed=true]').getAttribute('data-ship'),'ship/TEST');
    assert.equal(await page.locator('.hd-manifest').count(),0);
    for(const tab of ['sim','reports','analysis']) {
      await tap('[data-tab='+tab+']');
      // A pending camera acknowledgement must never dismiss a newer panel.
      await page.evaluate(()=>document.getElementById('port-monitor').hdt.select('ship/TEST'));
      assert.equal(await $('[data-tab][aria-current=true]').getAttribute('data-tab'),tab);
      if(tab==='sim') {
        await $('.hd-estimate input').fill('120');
        assert.match(await $('.hd-data').innerText(),/180\.0/);
        assert.equal(await page.locator('.hd-scenario .hd-gantt').count(),2);
        assert.equal(await page.locator('.hd-launchers a').count(),3);
        assert.ok(await $('.hd-gantt i').evaluate(el=>el.offsetWidth>0));
        await tap('.hd-estimate [type=reset]');
        assert.equal(await $('.hd-estimate input').inputValue(),'60');
      } else if(tab==='reports') {
        await $('.hd-filter-row input').fill('H245 TEST0000002');
        assert.equal(await page.locator('.hd-table tbody tr:visible').count(),1);
        assert.match(await $('.hd-table tbody tr:visible').innerText(),/装船/);
        await $('.hd-filter-row input').fill('');
        assert.equal(await page.locator('.hd-table tbody tr:visible').count(),2);
      }
    }
    for(const mode of ['bridge','queue','move','lift']) {
      await tap('[data-ha=mode][data-value='+mode+']');await wait();
      await visible('[data-close-analysis],.ha-toolbar button');
      assert.ok(await $('.hd-content').evaluate(e=>e.scrollWidth<=e.clientWidth+1),'no page overflow on '+mode);
    }
    await tap('[data-close-analysis]');await tap('[data-tab=home]');await tap('[data-tool=more]');
    await tap('[data-tool=fly]');await wait();
    const pad=await $('[data-move=w]').boundingBox();
    assert.ok(pad);
    const touch={x:pad.x+18,y:pad.y+18,id:1};
    await client.send('Input.dispatchTouchEvent',{type:'touchStart',touchPoints:[touch]});
    await wait();
    await client.send('Input.dispatchTouchEvent',{type:'touchCancel',touchPoints:[]});
    await wait();
    assert.ok(commands.some(c=>c.op==='input'&&c.forward===1));
    assert.ok(commands.some(c=>c.op==='stop'));
    await tap('[data-op=exit]');
    assert.deepEqual(errors,[]);
  } finally {await browser.close()}
});

test('roam controls stay inside the visible panel on wide touch displays and tablets',
  {skip:!chromium||!executablePath?'requires playwright-core and Chromium':false,timeout:45000},async()=>{
  const browser=await chromium.launch({executablePath,headless:true,args:['--disable-background-networking','--no-first-run']});
  try {
    const page=await browser.newPage({viewport:{width:2200,height:1065},hasTouch:true,locale:'zh-CN'});
    page.setDefaultTimeout(5000);
    const {errors}=await mount(page);
    await page.locator('.hd-close').first().click();
    await page.waitForFunction(()=>!!document.getElementById('port-monitor').roam);
    await page.keyboard.down('e');await page.waitForTimeout(250);await page.keyboard.up('e');
    await page.locator('#port-roaming .roam-pad').waitFor();
    for(const [width,height] of [[2200,1065],[1024,768],[820,680],[390,844],[360,680],[844,390]]) {
      await page.setViewportSize({width,height});
      await page.waitForTimeout(200);
      const outside=await page.evaluate(()=>{
        const panel=document.querySelector('#port-monitor').getBoundingClientRect();
        const issues=[];
        for(const el of document.querySelectorAll('#port-roaming button,#port-roaming select,.roam-help,.roam-meter')) {
          const r=el.getBoundingClientRect();
          if(!r.width || r.left<0 || r.right>innerWidth || r.bottom>innerHeight || r.top<0 ||
             (!el.closest('.roam-pad') && (r.left<panel.left || r.right>panel.right || r.bottom>panel.bottom)) ||
             (el.closest('.roam-pad') && r.top<panel.bottom && r.left<panel.right) || el.scrollWidth>el.clientWidth+1)
            issues.push([el.textContent.slice(0,10),r.x,r.y,r.width,r.height]);
        }
        return issues;
      });
      assert.deepEqual(outside,[],width+'x'+height+' '+JSON.stringify(outside));
    }
    assert.deepEqual(errors,[]);
  } finally {await browser.close();}
});

test('yard camera and lighting, full body picks, locked ship overview and keyboard flight',
  {skip:!chromium||!executablePath?'requires playwright-core and Chromium':false,timeout:50000},async()=>{
  const browser=await chromium.launch({executablePath,headless:true,args:['--disable-background-networking','--no-first-run',
    '--use-angle=swiftshader','--enable-unsafe-swiftshader']});
  try {
    const page=await browser.newPage({viewport:{width:1600,height:900},locale:'zh-CN',reducedMotion:'reduce'});
    page.setDefaultTimeout(5000);
    const {commands,errors,sample}=await mount(page);
    const click=s=>page.locator(s).first().click();
    const wait=()=>page.waitForTimeout(135);
    const view=page.locator('[data-tool=view]');
    const latest=k=>commands.findLast(c=>k in c);
    const checkCentre=()=>checkToolbarCentre(page);
    await click('.hd-close');
    await checkCentre();
    await click('.hd-tools #web-device-map-toggle');
    assert.ok(await page.locator('#web-device-map').isVisible());
    await click('.map-close');
    await page.waitForFunction(()=>!!document.getElementById('port-monitor').roam);
    assert.equal(await view.getAttribute('data-current'),'3d');
    await page.keyboard.down('w');await page.waitForTimeout(275);
    await page.keyboard.up('w');await wait();
    assert.ok(commands.some(c=>c.op==='enter' && c.mode==='fly'),JSON.stringify({
      errors,commands,state:await page.evaluate(()=>{const m=document.getElementById('port-monitor');return {
        key:m.hdt.keyboardFly,active:m.roam.active,focus:document.activeElement.tagName+':'+document.activeElement.className,
        status:m.querySelector('.roam-message').textContent
      }})
    }));
    assert.ok(commands.some(c=>c.op==='input' && c.forward===1));
    assert.equal(latest('op').op,'stop');
    await click('[data-op=exit]');await wait();
    await click('[data-tab=yard]');
    await click('[data-lights="2"]');await wait();
    assert.equal(latest('yardTypes').yardTypes,'4');
    assert.equal(latest('yardView').yardMode,'oblique');
    assert.equal(latest('yardView').yardTargets,'35');
    await view.click();await wait();
    assert.equal(latest('yardView').yardMode,'top');
    await click('[data-zone="2"]');await click('[data-yard-key="35"]');await wait();
    assert.equal(await page.locator('[data-yard-view]').getAttribute('aria-checked'),'false');
    await click('[data-yard-view]');await wait();
    assert.equal(latest('yardView').yardMode,'oblique');
    assert.equal(latest('yardView').yardFocus,'35');
    await checkCentre();
    assert.equal(await view.getAttribute('data-current'),'3d');
    await click('[data-yard-bay="6"]');await wait();
    assert.equal(latest('highlightBay').highlightBay,'3506');
    assert.equal(latest('highlightBay').closeUp,'oblique');
    await page.locator('[data-yard-jump]').selectOption('28');await wait();
    assert.equal(latest('highlightBay').highlightBay,'3528');
    assert.equal(latest('highlightBay').closeUp,'oblique');
    assert.equal(await page.locator('[data-yard-view]').getAttribute('aria-checked'),'true');
    await click('[data-box="350652"]');await wait();
    assert.equal(latest('highlightSlot').closeUp,'oblique');
    // The adjacent level in the same bay must change only the selection.
    await click('.hy-bay [data-box="350651"]');await wait();
    assert.equal(latest('highlightSlot').highlightSlot,'350651');
    assert.ok(!('bayView' in latest('highlightSlot')));
    await click('.hy-bay [data-box="350652"]');await wait();
    assert.equal(latest('highlightSlot').highlightSlot,'350652');
    assert.ok(!('bayView' in latest('highlightSlot')));
    for(const [key,direction] of [['q',-1],['e',1]]) {
      const n=commands.length;
      await page.keyboard.down(key);await page.waitForTimeout(275);
      await page.keyboard.up(key);await wait();
      assert.ok(commands.slice(n).some(c=>c.op==='input' && c.up===direction),JSON.stringify(commands.slice(n)));
      assert.equal(latest('op').op,'stop');
      assert.equal(latest('highlightSlot').highlightSlot,'350652');
      assert.ok(await page.locator('.hd-box').isVisible());
    }
    await click('[data-op=exit]');await wait();
    await view.click();await wait();
    assert.equal(latest('highlightSlot').closeUp,'1');
    await click('.hd-box [aria-label="关闭面板"]');await wait();
    assert.equal(await page.locator('[data-yard-view]').getAttribute('aria-checked'),'false');
    const move=async()=>{
      await page.mouse.move(590,236);await page.mouse.down();
      await page.mouse.move(640,285,{steps:4});await page.mouse.up();await wait();
    };
    let before=commands.length;
    await move();await page.keyboard.press('q');await wait();
    assert.ok(commands.slice(before).some(c=>c.pan_y));
    assert.ok(!commands.slice(before).some(c=>'orbit_y' in c || c.op==='enter'));
    await click('[data-tab=home]');await click('.hd-close');
    await click('[data-filter=ITK]');
    assert.ok(await page.locator('.hv-groups').isHidden());
    await click('.hv-tile');await wait();
    assert.equal(latest('deviceView').deviceView,'top');
    await view.click();await wait();
    assert.equal(latest('deviceView').deviceView,'oblique');
    const pick=key=>page.evaluate(key=>window.dispatchEvent(new CustomEvent('smartport-monitor-pick',{detail:key})),key);
    await pick('worker/1');await wait();
    assert.equal(latest('deviceView').key,'worker/1');
    assert.equal(latest('deviceView').deviceView,'oblique');
    await view.click();await wait();
    assert.equal(latest('deviceView').deviceView,'top');
    await pick('vehicle/H330');await wait();
    assert.equal(latest('deviceView').deviceView,'top');
    await click('[data-tab=ships]');await wait();
    await checkCentre();
    before=commands.length;
    await move();await page.mouse.wheel(0,-160);await wait();
    assert.ok(!commands.slice(before).some(c=>c.pathname.endsWith('/navigate')));
    await click('.hd-hull');
    await page.waitForSelector('canvas[data-renderer=webgl2]');
    const canvas=page.locator('.hs-water canvas');
    const angle=()=>canvas.evaluate(el=>{
      const gl=el.getContext('webgl2'),program=gl.getParameter(gl.CURRENT_PROGRAM);
      return ['eye','forward'].map(k=>Array.from(gl.getUniform(program,gl.getUniformLocation(program,k))));
    });
    await click('[data-pose=side]');await wait();
    const [eye0,forward0]=await angle(),area=await canvas.boundingBox();
    const x=area.x+area.width*.5,y=area.y+area.height*.5;
    await page.mouse.move(x,y);await page.mouse.down({button:'right'});
    await page.mouse.move(x+68,y+23,{steps:4});await page.mouse.up({button:'right'});await wait();
    const [eye1,forward1]=await angle();
    assert.ok(eye0.every((v,i)=>Math.abs(v-eye1[i])<.001));
    assert.notDeepEqual(forward0,forward1);
    await page.keyboard.press('f');await wait();
    assert.notDeepEqual((await angle())[0],eye1);
    await click('[data-cutaway]');await wait();
    assert.equal(await canvas.getAttribute('data-render-zone'),'hold');
    assert.match(await page.locator('.hs-hold-count').innerText(),/暂无舱内/);
    await click('[data-return]');
    sample.devices.push(['ship/TEST2','SHIP','TEST2',true]);
    sample.ships['ship/TEST2']={start:110,english:'SECOND',frame:[.31,.04]};
    await page.evaluate(data=>document.getElementById('port-monitor').hdt.overview(data),sample);
    const first=await page.locator('[data-ship="ship/TEST"]').boundingBox();
    await page.mouse.move(first.x+first.width*.8,first.y+20);await page.mouse.down();
    await page.mouse.move(first.x+8,first.y+20,{steps:5});await page.mouse.up();await wait();
    assert.equal(await page.locator('[data-ship="ship/TEST2"]').getAttribute('aria-pressed'),'true');
    assert.ok(await page.locator('.hd-ship-mark').isVisible());
    assert.ok(!await page.locator('.hd-manifest').count());
    assert.deepEqual(errors,[]);
  } finally {await browser.close()}
});

test('yard-only searches frame a block, bay, slot, box or holder and restore the overview finder',
  {skip:!chromium||!executablePath?'requires playwright-core and Chromium':false,timeout:52000},async()=>{
  const browser=await chromium.launch({executablePath,headless:true,args:['--disable-background-networking','--no-first-run']});
  try {
    const page=await browser.newPage({viewport:{width:1536,height:864},locale:'zh-CN',reducedMotion:'reduce'});
    page.setDefaultTimeout(4000);
    const {commands,errors,sample}=await mount(page);
    sample.yards['1C']={block:'1C',updated:sample.now,count:1,capacity:30};
    await page.evaluate(s=>document.getElementById('port-monitor').hdt.overview(s),sample);
    const hits=[{box:'TEST0000001',slot:'350652'},{box:'TEST0000002',slot:'359021'},{box:'TEST0000003',slot:'1C4623'}];
    await page.route('**/api/port-monitor?*',async route=>{
      const params=new URL(route.request().url()).searchParams;
      const respond=json=>route.fulfill({json});
      if(params.get('hdt')==='yardLookup') {
        const holder=params.get('owner'),box=params.get('box');
        if(holder==='SLOW') await page.waitForTimeout(350);
        if(holder==='PAGED') {
          const n=Number(params.get('page'));
          return respond({available:true,total:3,rows:hits.slice((n-1)*2,n*2),page:n,pageSize:2});
        }
        const rows=holder==='ABC'||holder==='SLOW'?hits.slice(0,2):holder==='ONE'?[hits[2]]:hits.filter(r=>r.box===box);
        return respond({available:true,total:rows.length,rows,page:1,pageSize:30});
      }
      if(params.get('hdt')==='box') {
        if(params.get('box')==='FALL1234567') return respond({rows:[{iycCntrno:'FALL1234567',iycYlocation:'352841'}]});
        const hit=hits.find(i=>i.slot===params.get('box'));
        return respond({at:sample.now,rows:hit?[{iycCntrno:hit.box,iycYlocation:hit.slot}]:[]});
      }
      if(params.get('block')==='1C') return respond({...sample,yard:{...sample.yards['1C'],bays:{46:{2:[3]}}}});
      await route.fallback();
    });
    const loc=s=>page.locator(s).first(),click=s=>loc(s).click();
    const wait=()=>page.waitForTimeout(160);
    const search=async(kind='slot')=>{
      await click('[data-tool=search]');
      await loc('.hy-search').waitFor();
      assert.deepEqual(await page.locator('.hy-kind button').allTextContents(),['堆号','集装箱号','持箱人']);
      assert.equal(await page.locator('.hd-pop .hd-search-list').count(),0);
      if(kind!=='slot') await click('[data-find='+kind+']');
    };
    const input=(k,v)=>loc('.hy-search [name='+k+']').fill(v);
    const submit=async()=>{await click('.hy-submit');await wait()};
    const last=k=>commands.findLast(c=>k in c);
    await click('[data-tab=yard]');
    await search();await input('block','35');await submit();
    assert.equal(last('yardView').yardFocus,'35');
    await search();await input('block','35');await input('bay','6');await input('row','5');await submit();
    assert.equal(last('highlightBay').highlightBay,'3506');
    assert.equal(last('yardLane').yardLane,'5');
    await search();await input('block','350652');await submit();
    assert.equal(last('highlightSlot').highlightSlot,'350652');
    assert.equal(last('highlightSlot').closeUp,'oblique');
    assert.equal(await loc('.hd-box-id h3').textContent(),'TEST0000001');
    await click('.hd-box [aria-label="关闭面板"]');
    await search('box');await input('box','test 0000002');
    await loc('.hy-search [name=box]').press('Enter');await wait();
    assert.equal(last('highlightSlot').highlightSlot,'359021');
    assert.equal(await loc('[data-yard-jump]').inputValue(),'90');
    await click('.hd-box [aria-label="关闭面板"]');
    await search('owner');await input('owner','abc');await submit();
    assert.equal(await page.locator('.hy-match').count(),2);
    assert.equal(last('highlightSlot').highlightSlot,'350652');
    await click('[data-hit="1"]');await wait();
    assert.equal(last('highlightSlot').highlightSlot,'359021');
    await click('[data-info="1"]');await wait();
    assert.equal(await loc('.hd-box-id h3').textContent(),'TEST0000002');
    await click('.hd-box [aria-label="关闭面板"]');
    await search('box');await input('box','FALL1234567');await submit();
    assert.equal(last('highlightSlot').highlightSlot,'352841');
    await click('.hd-box [aria-label="关闭面板"]');
    await search('owner');await input('owner','PAGED');await submit();
    await click('.hy-search [aria-label="下一页"]');await wait();
    assert.equal(last('highlightSlot').highlightSlot,'1C4623');
    assert.equal(await page.locator('.hy-match').count(),1);
    await click('.hy-search [aria-label="上一页"]');await wait();
    assert.equal(last('highlightSlot').highlightSlot,'350652');
    await input('owner','ONE');await submit();
    assert.equal(last('highlightSlot').highlightSlot,'1C4623');
    assert.ok((await loc('.hy-info strong').innerText()).includes('1C'));
    await click('.hd-box [aria-label="关闭面板"]');
    await search('owner');const n=commands.filter(c=>c.highlightSlot && c.highlightSlot!=='clear').length;
    await input('owner','NONE');await submit();
    assert.match(await loc('.hy-search [role=status]').textContent(),/没有匹配/);
    await input('owner','SLOW');await click('.hy-submit');await click('[data-find=slot]');
    await input('block','35');await input('row','7');await submit();
    assert.match(await loc('.hy-search [role=status]').textContent(),/排号/);
    await page.waitForTimeout(400);
    assert.equal(commands.filter(c=>c.highlightSlot && c.highlightSlot!=='clear').length,n);
    await click('[data-tab=home]');await wait();await click('[data-tool=search]');
    assert.ok(await loc('[aria-label="快速定位"]').isVisible());
    assert.equal(await page.locator('.hy-search').count(),0);
    await loc('[aria-label="快速定位"]').fill('H331');
    assert.ok(await loc('.hd-search-list [data-focus="vehicle/H331"]').isVisible());
    assert.deepEqual(errors,[]);
  } finally {await browser.close()}
});

test('desktop shift task paging, dock collapse and wide-screen fit',
  {skip:!chromium||!executablePath?'requires playwright-core and Chromium':false,timeout:40000},async()=>{
  const browser=await chromium.launch({executablePath,headless:true,args:['--disable-background-networking','--no-first-run']});
  try {
    const page=await browser.newPage({viewport:{width:1536,height:864},locale:'zh-CN',reducedMotion:'reduce'});
    page.setDefaultTimeout(4000);
    const now=Date.now();
    const jobs=Array.from({length:21},(_,i)=>({id:'T'+i,type:i%2?'LOAD':'DSCH',leg:i%2?'1':'2',
      start:now-(24-i)*60000,end:now-(23-i)*60000,box:'TEST00000'+String(i).padStart(2,'0'),target:'1C4623',size:'40'}));
    const {errors}=await mount(page,jobs);
    await page.locator('.hd-close').click();
    await page.locator('[data-filter=ITK]').click();
    await page.locator('.hv-tile[data-focus="vehicle/H300"]').click();
    const cards=page.locator('.ht-cards');
    await page.locator('[data-page-trips="-1"]:enabled').waitFor();
    const scroll=()=>cards.evaluate(e=>e.scrollLeft);
    const initial=await scroll();
    assert.ok(initial>0);
    const box=await cards.boundingBox();
    await page.mouse.move(box.x+40,box.y+44);
    await page.mouse.down();
    await page.mouse.move(box.x+325,box.y+44,{steps:8});
    await page.mouse.up();
    await page.waitForTimeout(180);
    assert.ok(await cards.isVisible() && await scroll()<initial,'dragging the cards browses without selecting a job');
    await cards.evaluate(e=>{e.scrollLeft=e.scrollWidth;});
    await page.locator('[data-page-trips="-1"]').click();
    await page.waitForFunction(max=>document.querySelector('.ht-cards').scrollLeft<max,initial);
    await page.locator('[data-page-trips="1"]').click();
    await page.waitForFunction(()=>document.querySelector('[data-page-trips="1"]').disabled);
    assert.ok(Math.abs((await scroll())-initial)<2);
    for(const [width,height] of [[1280,720],[1440,900],[1920,1080],[2520,1260]]) {
      await page.setViewportSize({width,height});
      await page.evaluate(()=>new Promise(r=>requestAnimationFrame(()=>requestAnimationFrame(r))));
      const overflow=await page.evaluate(()=>[...document.querySelectorAll('.hd-top nav,.ht-task,.ht-info,.ht-actions,.ht-work header')]
        .filter(el=>el.scrollHeight>el.clientHeight+3||el.scrollWidth>el.clientWidth+3).map(el=>el.className));
      assert.deepEqual(overflow,[],width+'px task controls fit their panel');
      await checkToolbarCentre(page);
    }
    await page.locator('[data-truck-panel]').click();
    assert.ok(await page.locator('.hd-dock').isHidden());
    await checkToolbarCentre(page);
    await page.locator('[data-truck-list]').click();
    await checkToolbarCentre(page);
    assert.ok(await cards.isVisible());
    assert.deepEqual(errors,[]);
  } finally { await browser.close(); }
});
