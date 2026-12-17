const test = require('node:test');
const assert = require('node:assert/strict');
const fs = require('node:fs');
const path = require('node:path');
const os = require('node:os');
const http = require('node:http');
const {execFile} = require('node:child_process');
const {promisify} = require('node:util');

const chrome = [process.env.SMARTPORT_TEST_BROWSER,
  'C:/Program Files/Google/Chrome/Application/chrome.exe',
  'C:/Program Files (x86)/Microsoft/Edge/Application/msedge.exe'].find(p => p && fs.existsSync(p));
const assets = ['smartport-iecs.css','smartport-aiv.css','smartport-aiv-scale-map.js',
  'smartport-aiv-scale.js','smartport-aiv.js','smartport-iecs.js'];
const root = path.resolve(__dirname,'../omniverse/web');

function fixture() {
  const idle = {mode:'survey_handoff',running:false,survey_fleet_available:true,orders:[]};
  const active = {...idle,running:true,aiv:{ready:true,speed:10,time:35,paused:false,
    vehicles:[{key:'AIV004',status:'空车进场',phase:0,speed:4,remaining:243,box_id:'WQ-40-01',
      crane:'STS_01',slot:'17/048/R06',enabled:true}],
    tickets:[{box_id:'WQ-40-03',crane:'STS_01',area:'17',slot:'17/048/R05',state:'待派',urgent:false}],
    stock:{STS_01:2,STS_02:2},slots:{17:1,15:0,13:1},events:[],disabled_stations:[]}};
  let state = idle;
  window.calls = [];
  window.confirm = () => true;
  window.fetch = async (url, opt) => {
    if (url === '/api/iecs/command') {
      const cmd = JSON.parse(opt.body);
      window.calls.push(cmd);
      state = cmd.action === 'aiv_reset' ? {...idle,running:true} : active;
    }
    return {ok:true,json:async () => state};
  };
}

async function interact() {
  const get = s => document.querySelector(s);
  const wait = () => new Promise(resolve => setTimeout(resolve,30));
  const click = async s => { get(s).click(); await wait(); };
  const report = document.querySelector('output');
  try {
    await wait();
    for (const s of ['[data-mode="aiv"]','[data-aiv] [data-start]','[data-vehicles] button','[data-vehicles] button:last-of-type',
        '[data-add]','[data-tickets] button','[data-tickets] button:last-child','[data-stations] button',
        '[data-pause]','[data-reset]']) await click(s);
    const restart = !get('[data-aiv] [data-start]').disabled;
    await click('[data-scale]');
    // Chrome's virtual page clock can outrun the worker's real clock.
    for (let i=0; i<80 && !get('.aiv-scale tbody tr'); i++) {
      await new Promise(resolve => {
        const request = new XMLHttpRequest();
        request.open('GET','/wait');
        request.onloadend = resolve;
        request.send();
      });
    }
    if (!get('.aiv-scale tbody tr')) throw Error(get('[data-message]').textContent);
    await click('.aiv-scale [data-play]');
    const policy = get('[data-policy]');
    const change = (el,val) => { el.value = val; el.dispatchEvent(new Event('change')); };
    change(policy,'fifo');
    change(get('[data-car]'), '1');
    get('.aiv-play input').value = 1200;
    get('.aiv-play input').dispatchEvent(new Event('input'));
    const at = get('.aiv-play [data-time]').textContent;
    change(policy,'optimized');
    const canvas = get('.aiv-scale canvas');
    const pixels = canvas.getContext('2d').getImageData(0,0,canvas.width,canvas.height).data;
    const result = {restart, calls:window.calls, rows:get('.aiv-scale tbody').children.length, at,
      colors:new Set(new Uint32Array(pixels.buffer)).size, cars:get('[data-car]').options.length,
      orders:get('.aiv-scale [data-summary]').textContent, detail:get('.aiv-scale [data-detail]').textContent};
    report.textContent = JSON.stringify(result);
  } catch (error) { report.textContent = JSON.stringify({error:String(error)}); }
}

test('IECS shell issues only local AIV commands and replays both worker schedules', {skip:!chrome}, async () => {
  const dir = fs.mkdtempSync(path.join(os.tmpdir(),'iecs-aiv-'));
  const html = '<!doctype html><html class="smartport-iecs"><meta charset="utf-8"><body><output hidden></output>' +
    '<script>(' + fixture + ')()</script>' +
    assets.map(file => file.endsWith('.css') ? '<link rel="stylesheet" href="/static/'+file+'">' :
      '<script type="module" src="/static/'+file+'"></script>').join('') +
    '<script type="module">(' + interact + ')()</script></body></html>';
  const server = http.createServer((req,res) => {
    if (req.url === '/') return res.end(html);
    if (req.url === '/wait') return setTimeout(() => res.end('ok'),50);
    const file = req.url.split('?')[0].slice(8);
    if (![...assets,'smartport-aiv-optimizer.js'].includes(file)) return res.writeHead(404).end();
    res.setHeader('Content-Type',file.endsWith('.js') ? 'text/javascript' : 'text/css');
    res.end(fs.readFileSync(path.join(root,file)));
  });
  await new Promise(resolve => server.listen(0,'127.0.0.1',resolve));
  try {
    const args = ['--headless=new','--disable-gpu','--no-default-browser-check','--no-first-run',
      '--disable-extensions','--disable-background-networking','--user-data-dir='+dir,
      '--window-size=1440,900','--virtual-time-budget=11000','--dump-dom','http://127.0.0.1:'+server.address().port+'/'];
    const run = argv => promisify(execFile)(chrome,argv,{timeout:35000,windowsHide:true,maxBuffer:2000000});
    const {stdout} = await run(args);
    const result = JSON.parse(stdout.match(/<output hidden[^>]*>([^<]+)<\/output>/)[1]);
    assert.equal(result.error,undefined);
    assert.equal(result.restart,true);
    assert.deepEqual(result.calls.map(x => x.action),['aiv_start','aiv_focus','aiv_enabled','aiv_enqueue',
      'aiv_urgent','aiv_cancel','aiv_station','aiv_pause','aiv_reset']);
    assert.equal(result.calls[1].vehicle,'AIV004');
    assert.equal(result.calls[4].urgent,true);
    assert.ok(result.colors>50);
    assert.ok(result.rows>=6);
    assert.equal(result.cars,101);
    assert.match(result.orders,/1000/);
    assert.match(result.at,/00:20:00/);
    if (process.env.AIV_SCREENSHOT) await run(args.map(x => x === '--dump-dom' ? '--screenshot='+process.env.AIV_SCREENSHOT : x));
  } finally {
    server.close();
    fs.rmSync(dir,{recursive:true,force:true,maxRetries:5});
  }
});
