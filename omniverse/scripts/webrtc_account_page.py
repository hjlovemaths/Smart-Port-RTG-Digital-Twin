"""Server-rendered account management for the port administrator."""

from html import escape
from urllib.parse import urlencode

from starlette.responses import HTMLResponse


ACCOUNTS_PATH = "/auth/accounts"
PAGE_STYLE = """
    :root { color-scheme:dark; font:15px system-ui,sans-serif; }
    * { box-sizing:border-box; }
    body { margin:0; background:#09131e; color:#e7f0f8; }
    main { width:min(1160px, calc(100% - 36px)); margin:38px auto; }
    .page-head,.panel-head { display:flex; align-items:center; justify-content:space-between; gap:14px; }
    .page-head { margin-bottom:20px; }
    h1,h2 { margin:0; }
    h1 { font-size:29px; }
    h2 { font-size:19px; }
    a { color:#a2d8ff; text-underline-offset:4px; }
    a:hover { color:#e0f2ff; }
    .top-links { display:flex; gap:8px 15px; flex-wrap:wrap; align-items:center; }
    :focus-visible { outline:2px solid #82caff; outline-offset:3px; }
    .layout { display:grid; grid-template-columns:minmax(0,1fr) minmax(270px,340px); gap:18px; align-items:start; }
    .panel { min-width:0; background:#122233; border:1px solid #30485e; border-radius:13px; padding:19px; }
    .table { width:100%; border-collapse:collapse; margin-top:12px; text-align:left; }
    th { color:#acbed0; font-size:13px; font-weight:600; }
    th,td { padding:12px 9px; border-bottom:1px solid #2b4054; overflow-wrap:anywhere; }
    th:first-child,td:first-child { padding-left:0; }
    th:last-child,td:last-child { padding-right:0; }
    tr:last-child td { border-bottom:0; }
    tr.selected td { background:#1a3046; }
    .identity { font-weight:600; }
    .current { display:block; color:#a9bed2; font-size:12px; margin-top:3px; }
    .state { display:inline-block; padding:3px 8px; border-radius:5px; font-size:13px; white-space:nowrap; }
    .enabled { background:#153b32; color:#a5e9cd; }
    .disabled { background:#3c2d39; color:#ffd0dd; }
    .row-action { display:inline-block; padding:5px 2px; white-space:nowrap; }
    form { display:grid; gap:15px; margin-top:18px; }
    label { display:grid; gap:7px; font-weight:600; }
    input:not([type=checkbox]),select { width:100%; padding:10px 11px; min-height:41px;
      border:1px solid #46647d; border-radius:6px; background:#0a1826; color:#e7f0f8; font:inherit; }
    input[readonly],select:disabled { color:#b8cbdb; }
    .checkbox { display:flex; gap:9px; align-items:center; min-height:32px; }
    input[type=checkbox] { width:17px; height:17px; accent-color:#419dec; margin:0; }
    small,.empty { color:#b0c3d4; font-size:13px; font-weight:400; line-height:1.45; }
    .empty { margin-bottom:0; }
    button { justify-self:end; border:0; border-radius:7px; padding:10px 16px; min-height:42px;
      background:#8fcfff; color:#08243a; cursor:pointer; font:inherit; font-weight:650; }
    button:hover { background:#b3e0ff; }
    .notice { margin:0 0 16px; border:1px solid #3c7265; border-radius:7px; padding:11px 14px; background:#162c29; color:#bbf2db; }
    .notice.error { border-color:#985c5e; background:#44272f; color:#ffd3d5; }
    @media (max-width:820px) {
      main { margin-top:22px; }
      .layout { grid-template-columns:minmax(0, 1fr); }
    }
    @media (max-width:520px) {
      main { width:calc(100% - 22px); }
      .panel { padding:14px; }
      .table,.table tbody { display:block; }
      thead { position:absolute; width:1px; height:1px; overflow:hidden; clip-path:inset(50%); }
      .table tr { display:grid; grid-template-columns:repeat(2,minmax(0,1fr)); gap:9px 12px;
        border:1px solid #2b4054; padding:10px; border-radius:7px; margin-top:9px; }
      .table tr.selected { background:#1a3046; }
      .table td { padding:0; border:0; }
      .table td::before { display:block; margin-bottom:3px; content:attr(data-label); color:#acbed0; font-size:12px; }
      .table td:first-child { grid-column:1 / -1; }
      .table td:last-child { text-align:right; }
    }
"""


def _account_list(accounts, profiles, current_username, selected_username):
    rows = []
    for account in accounts:
        username, role = account["username"], account["role"]
        device_id = account.get("device_id")
        profile = profiles.get(role, {})
        device = profile.get("device_name") if profile.get("device_id") == device_id else None
        device = device or device_id or "—"
        selected = username == selected_username
        link = escape(f"{ACCOUNTS_PATH}?{urlencode({'username': username})}#account-editor", quote=True)
        enabled = bool(account["enabled"])
        rows.append(f"""<tr{' class="selected"' if selected else ''}>
          <td data-label="账号"><span class="identity">{escape(username)}</span>
            {'<span class="current">当前登录</span>' if username == current_username else ''}</td>
          <td data-label="角色">{escape(profile.get("label") or ("管理员" if role == "admin" else role))}</td>
          <td data-label="设备">{escape(str(device))}</td>
          <td data-label="状态"><span class="state {'enabled' if enabled else 'disabled'}">
            {'已启用' if enabled else '已停用'}</span></td>
          <td><a class="row-action" href="{link}" aria-label="编辑账号 {escape(username, quote=True)}"
            {' aria-current="page"' if selected else ''}>编辑</a></td>
        </tr>""")
    if not rows:
        return '<p class="empty">暂无账号。</p>'
    return f"""<table class="table">
      <thead><tr><th scope="col">账号</th><th scope="col">角色</th><th scope="col">设备</th>
        <th scope="col">状态</th><th scope="col">操作</th></tr></thead>
      <tbody>{''.join(rows)}</tbody>
    </table>"""


def _account_form(account, profiles, current_username, form):
    action = "update" if account else "create"
    editing = action == "update"
    submitted = form if form and form.get("action") == action else None
    username = account["username"] if editing else (submitted or {}).get("username", "")
    current_admin = editing and username == current_username
    if submitted and not current_admin:
        role = submitted.get("role", "")
        enabled = submitted.get("enabled") in ("1", 1, True)
    else:
        role = account["role"] if editing else ""
        enabled = bool(account["enabled"]) if editing else True
    if current_admin:
        role_label = profiles.get(role, {}).get("label") or "管理员"
        role_field = (f'<input value="{escape(role_label, quote=True)}" readonly>'
                      f'<input type="hidden" name="role" value="{escape(role, quote=True)}">')
    else:
        options = ['<option value="">选择角色和设备</option>']
        for value, profile in profiles.items():
            label = profile["label"]
            if device_name := profile.get("device_name"):
                label = f"{label} · {device_name}"
            options.append(f'<option value="{escape(value, quote=True)}"'
                           f'{" selected" if value == role else ""}>{escape(label)}</option>')
        role_field = f'<select name="role" required>{"".join(options)}</select>'
    status_value = '<input type="hidden" name="enabled" value="1">' if current_admin and enabled else ""
    new_link = f'<a href="{ACCOUNTS_PATH}#account-editor">新建账号</a>' if editing else ""
    return f"""<div class="panel-head">
      <h2 id="editor-title">{'编辑账号' if editing else '新建账号'}</h2>{new_link}
    </div>
    <form method="post" action="{ACCOUNTS_PATH}">
      <input type="hidden" name="action" value="{action}">
      <label>账号
        <input name="username" value="{escape(username, quote=True)}" autocomplete="off"
          maxlength="64" required{' readonly' if editing else ''}>
      </label>
      <label>角色与设备{role_field}</label>
      <label class="checkbox"><input type="checkbox" name="enabled" value="1"
        {' checked' if enabled else ''}{' disabled' if current_admin else ''}>启用账号</label>
      {status_value}
      <label>{'重置密码' if editing else '密码'}
        <input type="password" name="password" minlength="10" maxlength="128" autocomplete="new-password"
          aria-describedby="password-hint"{'' if editing else ' required'}>
        <small id="password-hint">{'留空时保留现有密码。' if editing else ''}密码至少 10 位。</small>
      </label>
      <button type="submit">保存账号</button>
    </form>"""


def account_management_page(accounts, profiles, current_username, *,
                            selected_username=None, error="", saved=False, form=None) -> HTMLResponse:
    profiles_by_role = {profile["role"]: profile for profile in profiles}
    if selected_username is None and form and form.get("action") == "update":
        selected_username = form.get("username")
    selected = next((account for account in accounts if account["username"] == selected_username), None)
    if error:
        notice = f'<p role="alert" class="notice error">{escape(error)}</p>'
    elif saved:
        notice = '<p role="status" class="notice">账号已保存。</p>'
    else:
        notice = ""
    content = f"""<!doctype html>
    <html lang="zh-CN"><head>
      <meta charset="utf-8"><meta name="viewport" content="width=device-width,initial-scale=1">
      <title>智慧港口 · 账号管理</title><style>{PAGE_STYLE}</style>
    </head><body><main>
      <header class="page-head"><h1>账号管理</h1><nav class="top-links" aria-label="管理导航">
        <a href="/auth/devices">设备管理</a><a href="/shadows">影子系统</a><a href="/">返回港区</a>
      </nav></header>
      {notice}
      <div class="layout">
        <section class="panel" aria-labelledby="accounts-title">
          <h2 id="accounts-title">账号列表</h2>
          {_account_list(accounts, profiles_by_role, current_username, selected_username)}
        </section>
        <section class="panel" id="account-editor" aria-labelledby="editor-title">
          {_account_form(selected, profiles_by_role, current_username, form)}
        </section>
      </div>
    </main></body></html>"""
    return HTMLResponse(content, status_code=400 if error else 200, headers={"Cache-Control": "no-store"})
