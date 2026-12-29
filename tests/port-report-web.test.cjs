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

function mockApi() {
  const monitor=document.createElement('div');
  monitor.id='port-monitor';
  monitor.hdt={agentAction:async command=>{
    document.body.dataset.slot=command.slot;
    document.body.dataset.moves=String(Number(document.body.dataset.moves||0)+1);
    return '已定位到 '+command.box+'，12 堆 07 贝 3 排 3 层。';
  }};
  document.body.append(monitor);
  const state={chat:[],busy:false,production_reports:[['场桥任务汇总','RTG 任务统计']]};
  const base={view:'dataset',production:true,source:'生产监视 · getAllRTGTask',summary:'共 2 条任务。',
    input_rows:2,rows:[['H220',2]],columns:['设备','条数'],unit:'条',
    series:[{label:'H220',value:2,share:1,detail:''}]};
  const reports=['pie','chart','table'].map((format,i)=>({...base,format,title:['状态','对比','任务明细'][i],revision:'v'+i}));
  window.fetch=async (url,opts)=>{
    let body=state;
    if(url.endsWith('/send')) {
      const {text,previousBox}=JSON.parse(opts.body);
      document.body.dataset.sent=text;
      if(text.includes('聚焦') || text.includes('只查')){
        const box=previousBox||'TCKU7341695';
        document.body.dataset.previous=previousBox||'';
        return {ok:true,json:async()=>({accepted:true,port:{text:box+' 在 120733。',box,
          action:text.includes('聚焦')?{kind:'box',slot:'120733',box}:undefined}})};
      }
      state.sts_analysis='v0';
      body={accepted:true};
    }
    if(url.endsWith('/sts-analysis')){
      if(opts.body) {state.sts_analysis=null;body={visible:false};}
      else body={...reports[0],reports};
    }
    return {ok:true,json:async()=>structuredClone(body)};
  };
}

async function exercise() {
  const get=s=>document.querySelector(s), wait=ms=>new Promise(r=>setTimeout(r,ms)), result={};
  try {
    await wait(120);
    result.clean=!get('.agent-report-menu') && get('.agent-dataset-button').hidden && !!get('#web-agent-open');
    const input=get('#web-agent-input');
    input.value='只查 TCKU7341695 在哪';
    get('#web-agent form').requestSubmit();
    await wait(85);
    result.query=get('.conversation').textContent.includes('120733') && !document.body.dataset.moves;
    input.value='聚焦刚才那个箱子';
    get('#web-agent form').requestSubmit();
    await wait(85);
    result.focus=get('.conversation').textContent.includes('12 堆 07 贝 3 排 3 层') &&
      document.body.dataset.slot==='120733' && document.body.dataset.previous==='TCKU7341695';
    input.value='RTG 任务统计';
    get('#web-agent form').requestSubmit();
    await wait(120);
    result.sent=document.body.dataset.sent;
    const pane=get('#web-sts-analysis');
    result.pie=!pane.hidden && !pane.querySelector('.agent-pie').hidden;
    result.summary=pane.querySelector('.production-report-summary').innerText;
    const tabs=pane.querySelectorAll('.agent-report-picker button');
    tabs[1].click();
    result.chart=pane.querySelector('.sts-analysis-chart').innerText;
    tabs[2].click();
    result.detail=pane.querySelector('tbody').innerText;
    pane.querySelector('.sts-statistics-close').click();
    await wait(800);
    result.closed=pane.hidden;
    result.moves=document.body.dataset.moves;
  } catch(e){result.error=e.stack;}
  get('#result').textContent=encodeURIComponent(JSON.stringify(result));
}

test('Waisi Agent hides the two controls, focuses a box once and opens reports from text',{skip:!browser},()=>{
  const dir=fs.mkdtempSync(path.join(os.tmpdir(),'port-report-'));
  try{
    const file=path.join(dir,'index.html');
    const asset=name=>fs.readFileSync(path.join(__dirname,'../omniverse/web/smartport-'+name),'utf8');
    const scripts=['panel-drag.js','sts-statistics.js','agent.js'].map(n=>asset(n).replace(/^import .*$/gm,'')).join('\n');
    fs.writeFileSync(file,'<!doctype html><html class="smartport-video-only"><meta charset="utf-8"><style>'+
      asset('agent.css')+'</style><body><video id="remote-video" width="1280" height="720"></video><pre id="result"></pre>'+
      '<script type="module">('+mockApi+')();\n'+scripts+'\n;('+exercise+')()</script>');
    const html=execFileSync(browser,['--headless=new','--disable-gpu','--disable-extensions',
      '--disable-background-networking','--no-first-run','--no-default-browser-check','--virtual-time-budget=1900',
      '--window-size=1280,800','--user-data-dir='+path.join(dir,'profile'),'--dump-dom',pathToFileURL(file).href],
      {encoding:'utf8',timeout:18000,windowsHide:true,stdio:['ignore','pipe','pipe']});
    const r=JSON.parse(decodeURIComponent(html.match(/<pre id="result">([^<]+)<\/pre>/)[1]));
    assert.equal(r.error,undefined);
    assert.equal(r.sent,'RTG 任务统计');
    assert.ok(r.clean && r.pie && r.closed,JSON.stringify(r));
    assert.ok(r.query && r.focus && r.moves==='1',JSON.stringify(r));
    assert.match(r.summary,/2 条任务/);
    assert.match(r.chart,/H220/);
    assert.match(r.detail,/H220/);
  } finally {
    fs.rmSync(dir,{recursive:true,force:true,maxRetries:3});
  }
});
