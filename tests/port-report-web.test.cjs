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
  const state={chat:[],busy:false,production_reports:[['场桥任务汇总','RTG 任务统计']]};
  const base={view:'dataset',production:true,source:'生产监视 · getAllRTGTask',summary:'共 2 条任务。',
    input_rows:2,rows:[['H220',2]],columns:['设备','条数'],unit:'条',
    series:[{label:'H220',value:2,share:1,detail:''}]};
  const reports=['pie','chart','table'].map((format,i)=>({...base,format,title:['状态','对比','任务明细'][i],revision:'v'+i}));
  window.fetch=async (url,opts)=>{
    let body=state;
    if(url.endsWith('/send')) {
      document.body.dataset.sent=JSON.parse(opts.body).text;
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
    const menu=get('.agent-report-menu');
    result.visible=!menu.hidden;
    menu.selectedIndex=1;
    menu.dispatchEvent(new Event('change'));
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
  } catch(e){result.error=e.stack;}
  get('#result').textContent=encodeURIComponent(JSON.stringify(result));
}

test('production report selector sends a prompt and displays the summary, pie, chart and table',{skip:!browser},()=>{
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
    assert.ok(r.visible && r.pie && r.closed);
    assert.match(r.summary,/2 条任务/);
    assert.match(r.chart,/H220/);
    assert.match(r.detail,/H220/);
  } finally {
    fs.rmSync(dir,{recursive:true,force:true,maxRetries:3});
  }
});
