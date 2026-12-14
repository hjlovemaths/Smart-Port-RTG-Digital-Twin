const assert = require('node:assert/strict');
const {execFileSync} = require('node:child_process');
const fs = require('node:fs');
const os = require('node:os');
const path = require('node:path');
const test = require('node:test');
const vm = require('node:vm');

// Exercise the actual NVIDIA page from Kit when installed, including its connect button.
const extensionRoot = path.join(os.homedir(), 'AppData/Local/ov/data/exts/v2');
const [stock] = process.env.SMARTPORT_WEBRTC_STOCK_HTML ? [process.env.SMARTPORT_WEBRTC_STOCK_HTML] :
  fs.existsSync(extensionRoot) ? fs.globSync('omni.services.livestream.webrtc-*/omni/services/livestream/webrtc/web/index.smartport-original.html',
    {cwd:extensionRoot}).map(file => path.join(extensionRoot, file)) : [];

test('WebRTC role pages connect only to their assigned stream and request its frame rate', {skip: !stock}, async () => {
  const python = [
    'from pathlib import Path', 'import sys', 'sys.path.insert(0, "omniverse/scripts")',
    'from rtg_webrtc_viewer import build_viewer_page',
    'sys.stdout.buffer.write(build_viewer_page(Path(sys.argv[1]).read_text(encoding="utf8")).encode("utf8"))',
  ].join('\n');
  const html = execFileSync('python', ['-c', python, stock], {encoding:'utf8'});
  const scripts = [...html.matchAll(/<script(?: type="module")?>([\s\S]*?)<\/script>/g)].map(match => match[1]);
  const primary = {type:'primary', port:49101, width:1920, height:1080, targetFps:120, allowDynamicResize:false};
  const spectator = {type:'spectator', port:49020, width:1280, height:720, targetFps:30, allowDynamicResize:false};

  async function open(pathname, search, streams, status = 200) {
    const nodes = new Map(), classes = new Set(), ready = [], connections = [];
    const element = () => ({
      style:{}, listeners:{}, value:'', appendChild(){}, setAttribute(){}, removeAttribute(){},
      addEventListener(name, fn) { this.listeners[name] = fn; },
    });
    const document = {
      documentElement:{classList:{add:(...names) => names.forEach(name => classes.add(name)), contains:name => classes.has(name)}},
      addEventListener(name, fn) { if (name === 'DOMContentLoaded') ready.push(fn); },
      createElement:element, body:element(),
      getElementById(id) { if (!nodes.has(id)) nodes.set(id, element()); return nodes.get(id); },
    };
    const location = {pathname, search, hostname:'localhost'};
    const context = vm.createContext({document, location, URLSearchParams, console:{log(){}, warn(){}, error(){}},
      window:{location, addEventListener(){}, smartportDriverReady:true},
      fetch:async () => ({ok:status === 200, status, json:async () => status === 200 ? {streams} : {detail:'画面已分配'}}),
      StreamType:{DIRECT:'direct'}, AppStreamer:{connect:async ({streamConfig}) => {
        connections.push(streamConfig); return {status:'inProgress'};
      }},
    });
    for (const script of scripts) vm.runInContext(script.replace(/^\s*import \{ AppStreamer, StreamType \}[^;]+;/m, ''), context);
    for (const callback of ready) callback();
    await new Promise(setImmediate);
    return {connections, nodes};
  }

  const dedicated = await open('/iecs', '?spectator=1', [primary]);
  assert.equal(dedicated.connections.length, 1);
  const config = dedicated.connections[0];
  assert.deepEqual([config.signalingPort, config.fps, config.width, config.height], [49101, 120, 1920, 1080]);
  assert.equal(config.localizeTextInput, false);
  assert.equal(config.nativeTouchEvents, false);
  const shared = await open('/iecs', '?spectator=1', [primary, spectator]);
  assert.deepEqual(shared.connections.map(c => c.signalingPort), [49020]);

  for (const [route, query] of [['/', '?spectator=1'], ['/sim', '?spectator=1'], ['/driver', '']]) {
    const page = await open(route, query, [primary]);
    assert.deepEqual(page.connections, []);
    assert.equal(page.nodes.get('connect-button').disabled, true);
    await page.nodes.get('connect-button').listeners.click();
    assert.deepEqual(page.connections, []);
  }
  const badPort = await open('/iecs', '?spectator=1', [{...primary, port:0}]);
  assert.deepEqual(badPort.connections, []);
  const conflict = await open('/', '', [], 409);
  assert.deepEqual(conflict.connections, []);
  assert.equal(conflict.nodes.get('connect-button').disabled, true);
  assert.equal(conflict.nodes.get('loading-info').textContent, '画面已分配');
});
