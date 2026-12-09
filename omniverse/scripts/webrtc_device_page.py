"""Server-rendered pages and JSON routes for administrator equipment CRUD."""

from html import escape
import json
from urllib.parse import parse_qs, urlencode

from starlette.responses import HTMLResponse, JSONResponse, RedirectResponse, Response

from webrtc_account_page import PAGE_STYLE
from webrtc_device_store import CATEGORIES, EDGE_PORTS, FIELDS, VEHICLE_TYPES, DeviceNotFound, DuplicateDeviceNumber


PAGE = '/auth/devices'
API = '/api/admin/devices'
LABELS = {
    'number': '车辆编号', 'name': '名称', 'edge_address': '边缘服务地址',
    'license_plate': '车牌号', 'vin': '车架号', 'vehicle_type': '车辆类型',
    'plc_address': 'PLC 地址', 'host_address': '单机上位机地址',
}
NUMBER_LABELS = {'vehicle': '车辆编号', 'sts': '桥吊序号', 'rtg': '机械号'}
FORM_FIELDS = {
    'vehicle': ('number', 'name', 'vehicle_type', 'license_plate', 'vin', 'edge_address'),
    'sts': ('number', 'name', 'edge_address', 'plc_address', 'host_address'),
    'rtg': ('number', 'name', 'edge_address', 'host_address'),
}
DEVICE_STYLE = """
    .top-links,.category-tabs,.editor-actions { display:flex; flex-wrap:wrap; gap:8px 15px; align-items:center; }
    .category-tabs { margin:0 0 18px; }
    .category-tabs a { padding:9px 14px; border:1px solid #30485e; border-radius:7px; text-decoration:none; }
    .category-tabs [aria-current=page] { background:#1d3850; color:#e8f5ff; border-color:#6293b7; }
    .layout { grid-template-columns:minmax(0,1fr) minmax(280px,350px); }
    .numeric { font-variant-numeric:tabular-nums; }
    .editor-actions { justify-content:space-between; }
    .destructive { background:#ffd2cf; color:#551c25; }
    .destructive:hover { background:#ffa9ae; }
    .destructive-link { color:#ffb3b6; }
    .linked-model { overflow-wrap:anywhere; }
    @media (min-width:821px) { #device-editor { position:sticky; top:16px; } }
    @media (max-width:820px) { .layout { grid-template-columns:minmax(0,1fr); } }
    @media (max-width:520px) { .page-head { align-items:flex-start; flex-direction:column; } }
"""


def _link(category, **params):
    return f'{PAGE}?{urlencode(dict(category=category, **params))}'


def _table(records, category, selected):
    if not records:
        return '<p class="empty">此分类暂无设备。</p>'
    rows = []
    for item in records:
        device_id = item['id']
        active = selected and selected['id'] == device_id
        link = escape(_link(category, device=device_id) + '#device-editor', quote=True)
        number = escape(item['number'])
        name = escape(item['name'] or '—')
        vehicle_type = VEHICLE_TYPES.get(item['vehicle_type'])
        details = f'<small class="current">{vehicle_type}</small>' if vehicle_type else ''
        address = escape(item['edge_address'] or '—')
        rows.append(f"""<tr{' class="selected"' if active else ''}>
          <td data-label="{NUMBER_LABELS[category]}"><span class="identity numeric">{number}</span></td>
          <td data-label="名称">{name}{details}</td><td class="numeric" data-label="边缘服务地址">{address}</td>
          <td><a class="row-action" href="{link}" aria-label="编辑设备 {number}"
             {' aria-current="page"' if active else ''}>编辑</a></td></tr>""")
    return f"""<table class="table"><thead><tr><th scope="col">{NUMBER_LABELS[category]}</th>
      <th scope="col">名称</th><th scope="col">边缘服务地址</th><th scope="col">操作</th></tr></thead>
      <tbody>{''.join(rows)}</tbody></table>"""


def _field(category, field, value):
    label = LABELS[field]
    if field == 'vehicle_type':
        options = '<option value="">请选择</option>'
        for key, name in VEHICLE_TYPES.items():
            options += f'<option value="{key}"{" selected" if key == value else ""}>{name}</option>'
        return f'<label>{label}<select name="{field}" required>{options}</select></label>'
    if field == 'number':
        label = NUMBER_LABELS[category]
    if field == 'edge_address' and category == 'sts':
        label = 'ECS 边缘服务地址'
    max_length = {'number': 48, 'license_plate': 32, 'vin': 40}.get(field, 100)
    hint = (f'<small id="edge-address-hint">仅填写 IP 时使用端口 {EDGE_PORTS[category]}。'
            '也可填写 IP:端口。</small>' if field == 'edge_address' else '')
    attr = ' aria-describedby="edge-address-hint" placeholder="IP 或 IP:端口"' if hint else ''
    if field == 'name' and category in ('rtg', 'sts'):
        fallback = NUMBER_LABELS[category]
        hint = f'<small id="crane-name-hint">同步显示在场景设备上，留空时显示{fallback}。</small>'
        attr = ' aria-describedby="crane-name-hint"'
    if field in ('plc_address', 'host_address'):
        attr = ' placeholder="IP 或 IP:端口"'
    return (f'<label>{label}<input name="{field}" maxlength="{max_length}" value="{escape(value, quote=True)}"'
            f'{" required" if field == "number" else ""}{attr}>{hint}</label>')


def _editor(category, selected, submitted, confirm):
    editing = selected is not None
    if confirm and editing:
        back = escape(_link(category, device=selected['id']) + '#device-editor', quote=True)
        return f"""<h2 id="editor-title">删除设备</h2>
          <p>确认删除 {escape(selected['name'] or selected['number'])} 的台账记录？</p>
          <form method="post" action="{PAGE}">
            <input type="hidden" name="category" value="{category}">
            <input type="hidden" name="device" value="{selected['id']}">
            <input type="hidden" name="action" value="delete">
            <div class="editor-actions"><a href="{back}">取消</a>
            <button class="destructive" type="submit">确认删除</button></div>
          </form>"""
    values = (selected or {}) | (submitted or {})
    inputs = ''.join(_field(category, field, values.get(field, '')) for field in FORM_FIELDS[category])
    action = 'update' if editing else 'create'
    scene = ''
    delete = ''
    identity = ''
    if editing:
        identity = f'<input type="hidden" name="device" value="{selected["id"]}">'
        link = escape(_link(category, device=selected['id'], confirm='delete') + '#device-editor', quote=True)
        delete = f'<a class="destructive-link" href="{link}">删除设备</a>'
        if selected['scene_id']:
            scene = f'<p class="linked-model"><small>场景模型 <code>{escape(selected["scene_id"])}</code></small></p>'
    return f"""<h2 id="editor-title">{'编辑设备' if editing else '新增设备'}</h2>
      {scene}<form method="post" action="{PAGE}">
        <input type="hidden" name="category" value="{category}">
        <input type="hidden" name="action" value="{action}">{identity}{inputs}
        <div class="editor-actions">{delete}<button type="submit">保存设备</button></div>
      </form>"""


def _page(records, category, *, selected=None, submitted=None, confirm=False, error='', result='', status=200):
    tabs = []
    for key, name in CATEGORIES.items():
        current = ' aria-current="page"' if key == category else ''
        tabs.append(f'<a href="{_link(key)}"{current}>{name}</a>')
    notice = ''
    if error:
        notice = f'<p role="alert" class="notice error">{escape(error)}</p>'
    elif result in ('saved', 'deleted'):
        notice = f'<p role="status" class="notice">设备已{"保存" if result == "saved" else "删除"}。</p>'
    rows = _table([device for device in records if device['category'] == category], category, selected)
    return HTMLResponse(f"""<!doctype html><html lang="zh-CN"><head><meta charset="utf-8">
      <meta name="viewport" content="width=device-width,initial-scale=1"><title>智慧港口 · 设备管理</title>
      <style>{PAGE_STYLE}{DEVICE_STYLE}</style></head><body><main>
      <header class="page-head"><h1>设备管理</h1><nav class="top-links" aria-label="管理导航">
        <a href="/auth/accounts">账号管理</a><a href="/shadows">影子系统</a><a href="/">返回港区</a>
      </nav></header>
      <nav class="category-tabs" aria-label="设备分类">{''.join(tabs)}</nav>{notice}
      <div class="layout"><section class="panel" aria-labelledby="equipment-title"><div class="panel-head">
        <h2 id="equipment-title">{CATEGORIES[category]}台账</h2>
        <a href="{_link(category)}#device-editor">新增设备</a></div>{rows}</section>
      <section class="panel" id="device-editor" aria-labelledby="editor-title">
        {_editor(category, selected, submitted, confirm)}</section></div></main></body></html>""", status_code=status)


async def _body(request, *, json_body):
    data = bytearray()
    async for part in request.stream():
        data.extend(part)
        if len(data) > 4096:
            raise ValueError('提交内容过长')
    try:
        text = data.decode('utf-8')
        if json_body:
            return json.loads(text)
        return {k: v[-1] for k, v in parse_qs(text, keep_blank_values=True).items()}
    except (ValueError, RecursionError) as exc:
        raise ValueError('提交内容格式无效') from exc


async def _api(request, path, store, authorized):
    allowed = ('GET', 'POST') if path == API else ('GET', 'PUT', 'DELETE')
    if request.method not in allowed:
        return JSONResponse({}, 405, headers={'Allow': ', '.join(allowed)})
    device_id = path[len(API) + 1:]
    try:
        if request.method == 'GET':
            if path == API:
                return JSONResponse({'devices': store.list_devices()})
            existing = store.get(device_id)
            if existing is None:
                raise DeviceNotFound('设备不存在或已删除')
            return JSONResponse(existing)
        data = await _body(request, json_body=True) if request.method in ('POST', 'PUT') else None
        if not authorized():
            return JSONResponse({'detail': '管理员会话已失效'}, 401)
        if request.method == 'POST':
            device = store.create(data)
            return JSONResponse(device, 201, headers={'Location': f'{API}/{device["id"]}'})
        if request.method == 'PUT':
            return JSONResponse(store.update(device_id, data))
        store.delete(device_id)
        return Response(status_code=204)
    except DeviceNotFound as exc:
        return JSONResponse({'detail': str(exc)}, 404)
    except DuplicateDeviceNumber as exc:
        return JSONResponse({'detail': str(exc)}, 409)
    except ValueError as exc:
        return JSONResponse({'detail': str(exc)}, 400)


async def handle_devices(request, path, store, authorized):
    if path != PAGE:
        return await _api(request, path, store, authorized)
    if request.method not in ('GET', 'POST'):
        return JSONResponse({}, 405, headers={'Allow': 'GET, POST'})
    query = request.query_params
    category = query.get('category', 'vehicle')
    if category not in CATEGORIES:
        category = 'vehicle'
    selected = store.get(query['device']) if 'device' in query else None
    if selected:
        category = selected['category']
    if request.method == 'GET':
        return _page(store.list_devices(), category, selected=selected, confirm=query.get('confirm') == 'delete',
                     result=query.get('result'))

    submitted = None
    try:
        data = await _body(request, json_body=False)
        if not authorized():
            return RedirectResponse('/login', 303)
        action = data.get('action')
        category = data.get('category', category)
        if category not in CATEGORIES:
            category = 'vehicle'
            raise ValueError('请选择设备分类')
        submitted = {field: data[field] for field in FIELDS[category] if field in data}
        if action == 'create':
            saved = store.create(dict(category=category, **submitted))
        elif action in ('update', 'delete'):
            selected = store.get(data.get('device'))
            if selected is None:
                raise DeviceNotFound('设备不存在或已删除')
            if selected['category'] != category:
                category = selected['category']
                submitted = None
                raise ValueError('设备分类与台账记录不符')
            if action == 'delete':
                store.delete(selected['id'])
                return RedirectResponse(_link(category, result='deleted'), 303)
            saved = store.update(selected['id'], submitted)
        else:
            raise ValueError('无效的设备管理操作')
        return RedirectResponse(_link(category, device=saved['id'], result='saved') + '#device-editor', 303)
    except ValueError as exc:
        status = 404 if isinstance(exc, DeviceNotFound) else 409 if isinstance(exc, DuplicateDeviceNumber) else 400
        return _page(store.list_devices(), category, selected=selected, submitted=submitted, error=str(exc), status=status)
