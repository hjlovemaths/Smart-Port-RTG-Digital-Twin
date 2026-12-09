"""Administrator view of the two port shadows."""

SHADOW_PAGE = '''<!doctype html>
<html lang="zh-CN">
<head><meta charset="utf-8"><meta name="viewport" content="width=device-width, initial-scale=1">
<title>港区影子系统</title>
<style>
:root{font:15px system-ui,sans-serif;color-scheme:dark;background:#10212e;color:#e6eff4}
body{max-width:1180px;margin:32px auto;padding:0 20px} a{color:#a6d5ee} h1{margin:18px 0} h2{font-size:1.08rem}
nav, .filters{display:flex;gap:16px;align-items:center;flex-wrap:wrap} .filters{margin-bottom:12px}
select,button{background:#203b50;color:inherit;padding:7px 10px;border:1px solid #54758b;border-radius:5px;font:inherit}
section{background:#162c3c;border:1px solid #315067;border-radius:8px;padding:14px;margin:12px 0;overflow:auto}
canvas{width:100%;height:230px;background:#10212e;border-radius:6px;display:block}
table{border-collapse:collapse;width:100%;text-align:left} td,th{border-bottom:1px solid #315067;padding:7px 10px;white-space:nowrap}
#shadow-status{color:#b9d2df;min-height:1.5em}
</style></head>
<body><nav><a href="/">港区首页</a><a href="/auth/devices">设备管理</a></nav>
<h1>港区影子系统</h1>
<div class="filters"><label>系统 <select id="shadow-mode"><option value="simulation">仿真</option><option value="digital_twin">数字孪生</option></select></label>
<label>堆场 <select id="shadow-yard"></select></label><button id="shadow-reload" type="button">刷新</button></div>
<div id="shadow-status" role="status"></div>
<section><h2 id="yard-heading">箱区图</h2><canvas id="shadow-plan" aria-labelledby="yard-heading"></canvas></section>
<section><h2>箱位库存</h2><table><thead><tr><th>箱号 / 仿真标识</th><th>贝位</th><th>排</th><th>层</th><th>箱型</th></tr></thead><tbody id="shadow-containers"></tbody></table></section>
<section><h2>设备位置</h2><table><thead><tr><th>设备</th><th>分类</th><th>坐标（米）</th><th>轴位置（米）</th><th>坐标系</th></tr></thead><tbody id="shadow-devices"></tbody></table></section>
<script src="/static/smartport-shadows.js" defer></script></body></html>'''
