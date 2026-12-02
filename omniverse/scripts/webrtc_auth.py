"""Account login and role enforcement for the HTTP WebRTC viewer service."""
import hashlib,hmac,html,json,secrets,socket,time,threading
from pathlib import Path
from urllib.parse import parse_qs,urlsplit
from starlette.requests import Request
from starlette.responses import HTMLResponse,JSONResponse,RedirectResponse
from spectator_stream import DRIVER_SIGNAL_PORTS, ROLE_SIGNAL_PORTS, SPECTATOR_SIGNAL_PORTS, spectator_stream_profile

STORE=Path(__file__).resolve().parents[2]/'.cache/webrtc-auth/accounts.json'
COOKIE='smartport_session'
TTL=8*3600
HOME={'admin':'/','viewer':'/?spectator=1','driver':'/driver','rtg_driver':'/rtg-driver',
      'sts_driver':'/sts-driver','iecs':'/iecs?spectator=1','sim':'/sim?spectator=1'}
ACCOUNT_ROLES={'/auth/driver-account':'driver','/auth/rtg-driver-account':'rtg_driver',
               '/auth/sts-driver-account':'sts_driver','/auth/iecs-account':'iecs','/auth/sim-account':'sim'}

def password_hash(password,salt):
    return hashlib.pbkdf2_hmac('sha256',password.encode(),bytes.fromhex(salt),310000).hex()

class Accounts:
    def __init__(self,path=STORE,available_ports=None):
        self.path=Path(path);self.sessions={};self.attempts={};self.lock=threading.Lock();self.available_ports=available_ports
    def read(self):
        return json.loads(self.path.read_text(encoding='utf-8')) if self.path.exists() else None
    def initialize(self,admin,admin_password,viewer,viewer_password):
        with self.lock:
            if self.path.exists():raise ValueError('账号已初始化')
            if admin==viewer:raise ValueError('管理员与观众账号不能相同')
            records={}
            for name,password,role in ((admin,admin_password,'admin'),(viewer,viewer_password,'viewer')):
                if not 1<=len(name)<=64 or not name.isascii() or not all(c.isalnum() or c in '_-.' for c in name):raise ValueError('账号限1–64位英文字母、数字、下划线、点或短横线')
                if not 10<=len(password)<=128:raise ValueError('密码长度须为10–128位')
                salt=secrets.token_hex(16)
                records[name]={'role':role,'salt':salt,'hash':password_hash(password,salt)}
            self.path.parent.mkdir(parents=True,exist_ok=True)
            with self.path.open('x',encoding='utf-8') as f:json.dump(records,f)
    def login(self,username,password,ip):
        now=time.monotonic()
        attempts=[t for t in self.attempts.get(ip,[]) if now-t<60]
        if len(attempts)>=8:raise ValueError('尝试次数过多，请一分钟后重试')
        attempts.append(now);self.attempts[ip]=attempts
        record=(self.read() or {}).get(username)
        salt=record['salt'] if record else '00'*16
        digest=password_hash(password,salt)
        if not record or not hmac.compare_digest(digest,record['hash']):raise ValueError('账号或密码错误')
        self.attempts.pop(ip,None)
        self.sessions={k:v for k,v in self.sessions.items() if v['expires']>time.time()}
        token=secrets.token_urlsafe(32)
        self.sessions[token]={'username':username,'role':record['role'],'expires':time.time()+TTL,
                              'initial_view_pending':record['role']=='admin'}
        return token
    def set_driver(self,username,password,role='driver'):
        if role not in ACCOUNT_ROLES.values():raise ValueError('无效作业角色')
        if not 1<=len(username)<=64 or not username.isascii() or not all(c.isalnum() or c in '_-.' for c in username):
            raise ValueError('账号限1–64位英文字母、数字、下划线、点或短横线')
        if not 10<=len(password)<=128:raise ValueError('密码长度须为10–128位')
        with self.lock:
            records=self.read()
            if not records:raise ValueError('请先初始化管理员账号')
            if username in records and records[username]['role']!=role:raise ValueError('不能覆盖其他权限账号')
            if any(r['role']==role and name!=username for name,r in records.items()):raise ValueError('该角色已有账号，请使用已有账号名')
            salt=secrets.token_hex(16)
            records[username]=dict(role=role,salt=salt,hash=password_hash(password,salt))
            temporary=self.path.with_suffix('.tmp');temporary.write_text(json.dumps(records),encoding='utf-8');temporary.replace(self.path)
            for session in self.sessions.values():
                if session['username']==username:session.update(expires=0,driver_released=True)
    def spectator_port(self,session):
        now=time.time()
        available=tuple(self.available_ports()) if self.available_ports else ROLE_SIGNAL_PORTS
        # A driver stream is a different render product, not a copy of admin.
        device_port=DRIVER_SIGNAL_PORTS.get(session.get('role'))
        allowed=(device_port,) if device_port else SPECTATOR_SIGNAL_PORTS
        available=tuple(p for p in available if p in allowed)
        active={v.get('spectator_port') for v in self.sessions.values() if v is not session and v.get('lease_until',0)>now and v['expires']>now}
        port=session.get('spectator_port')
        if port not in available or port in active:
            port=next((p for p in available if p not in active),None)
        if port is None:raise ValueError('独立画面流均已占用或未就绪，请稍后再试')
        session.update(spectator_port=port,lease_until=now+90)
        return port
    def session(self,token):
        value=self.sessions.get(token)
        return value if value and value['expires']>time.time() else None

def page(setup=False,error=''):
    fields='''<label>管理员账号<input name="admin" value="admin" autocomplete="username" required></label><label>管理员密码<input name="admin_password" type="password" minlength="10" maxlength="128" autocomplete="new-password" required></label><label>观众账号<input name="viewer" value="viewer" required></label><label>观众密码<input name="viewer_password" type="password" minlength="10" maxlength="128" autocomplete="new-password" required></label>''' if setup else '''<label>账号<input name="username" autocomplete="username" required autofocus></label><label>密码<input name="password" type="password" autocomplete="current-password" required></label>'''
    title='初始化港区账号' if setup else '登录智慧港口'
    description='请设置管理员和观众账号，密码至少10位。' if setup else '管理员操作港区，观众同步观看；集卡和RTG司机使用各自独立的驾驶画面。'
    body='''<!doctype html><html lang="zh-CN"><meta charset="utf-8"><meta name="viewport" content="width=device-width,initial-scale=1"><title>智慧港口 · 登录</title><style>body{margin:0;min-height:100vh;display:grid;place-items:center;background:#09131e;color:#e6eef6;font:16px system-ui}main{width:min(360px,80vw);padding:36px;background:#152536;border:1px solid #334c64;border-radius:16px;box-shadow:0 24px 80px #0005}h1{font-size:25px;margin:8px 0}p{color:#a9bccd;line-height:1.6}label{display:grid;gap:7px;margin:17px 0}input{box-sizing:border-box;width:100%;padding:11px;background:#0b1927;border:1px solid #49647c;border-radius:6px;color:white;font:inherit}button{width:100%;padding:12px;border:0;border-radius:6px;background:#2d8bd8;color:white;font:inherit;cursor:pointer}.error{color:#ffb2a9}</style><main><small>SMART PORT · DIGITAL TWIN</small>'''
    return HTMLResponse(body+f'<h1>{title}</h1><p>{description}</p><p class="error">{html.escape(error)}</p><form method="post" action="/auth/{"setup" if setup else "login"}">{fields}<button>{"保存账号并登录" if setup else "登录"}</button></form></main></html>',status_code=400 if error else 200)

class ViewerAuth:
    def __init__(self,app,accounts=None):self.app=app;self.accounts=accounts or Accounts()
    async def __call__(self,scope,receive,send):
        if scope['type']!='http':return await self.app(scope,receive,send)
        request=Request(scope,receive);path=request.url.path
        try:response=await self.handle(request,path)
        except ValueError as error:response=page(path=='/auth/setup',str(error))
        if response is None:return await self.app(scope,receive,send)
        response.headers['Cache-Control']='no-store'
        response.headers['X-Frame-Options']='DENY'
        await response(scope,receive,send)
    async def handle(self,r,path):
        host=r.url.hostname
        local=r.client and r.client.host in ('127.0.0.1','::1') and host in ('localhost','127.0.0.1','::1')
        configured=self.accounts.path.exists()
        if r.method not in ('GET','HEAD','OPTIONS'):
            origin=r.headers.get('origin')
            if not origin or urlsplit(origin).netloc!=r.headers.get('host'):return JSONResponse({'detail':'请求来源不匹配'},403)
        if path=='/auth/setup':
            if not local:return HTMLResponse('请先在服务器本机打开 http://127.0.0.1:8011 完成账号初始化。',403)
            if configured:return RedirectResponse('/login',303)
            if r.method=='GET':return page(True)
            if r.method!='POST':return JSONResponse({},405)
            data=await self.form(r)
            self.accounts.initialize(data.get('admin','').strip(),data.get('admin_password',''),data.get('viewer','').strip(),data.get('viewer_password',''))
            return RedirectResponse('/login',303)
        if not configured:
            return RedirectResponse('/auth/setup',303) if local else HTMLResponse('管理员尚未初始化账号，请稍后重试。',503)
        session=self.accounts.session(r.cookies.get(COOKIE))
        if path=='/login':return page()
        if path=='/auth/login':
            if r.method!='POST':return JSONResponse({},405)
            data=await self.form(r)
            token=self.accounts.login(data.get('username','').strip(),data.get('password',''),r.client.host if r.client else '')
            role=self.accounts.session(token)['role']
            response=RedirectResponse(HOME.get(role,'/login'),303)
            response.set_cookie(COOKIE,token,max_age=TTL,httponly=True,samesite='strict',secure=r.url.scheme=='https')
            return response
        if not session:
            return JSONResponse({'detail':'请先登录'},401) if path.startswith('/api/') else RedirectResponse('/login',303)
        if session.get('role') not in HOME:
            return JSONResponse({'detail':'账号角色无效'},403)
        r.scope['smartport_session']=session
        r.scope['smartport_session_token']=r.cookies.get(COOKIE)
        home=HOME[session['role']]
        if path in ('/driver','/rtg-driver','/sts-driver') and path!=home:
            return RedirectResponse(home,303)
        if path in ACCOUNT_ROLES:
            if session['role']!='admin':return JSONResponse({'detail':'仅管理员可设置作业账号'},403)
            account_role=ACCOUNT_ROLES[path]
            equipment={'sts_driver':'STS司机','rtg_driver':'RTG司机','driver':'01号集卡驾驶员','iecs':'IECS 作业账号','sim':'SIM 调试账号'}[account_role]
            error='';saved=False
            if r.method=='POST':
                data=await self.form(r)
                try:self.accounts.set_driver(data.get('username','').strip(),data.get('password',''),account_role);saved=True
                except ValueError as exc:error=str(exc)
            elif r.method!='GET':return JSONResponse({},405)
            username=next((name for name,record in (self.accounts.read() or {}).items() if record['role']==account_role),{'sts_driver':'STS01','rtg_driver':'RTG01','driver':'driver','iecs':'iecs','sim':'sim'}[account_role])
            description={'iecs':'登录后打开 IECS 作业工作台。','sim':'登录后打开数字 RTG 调试工作台。'}.get(account_role,'登录后进入对应设备的驾驶视角。')
            return HTMLResponse('<!doctype html><html lang="zh-CN"><meta charset="utf-8"><meta name="viewport" content="width=device-width,initial-scale=1"><title>作业账号</title><style>body{background:#0b1722;color:#e5edf5;font:16px system-ui;max-width:440px;margin:8vh auto;padding:24px}label{display:grid;gap:8px;margin:20px 0}input,button{font:inherit;padding:12px}a{color:#80c7ff}</style><h1>'+equipment+'</h1><p>'+description+'</p><p role="status">'+html.escape(error or ('账号已保存。' if saved else '密码至少10位，保存会使该账号的旧会话失效。'))+'</p><form method="post"><label>账号<input name="username" value="'+html.escape(username,quote=True)+'" maxlength="64" required></label><label>密码<input name="password" type="password" minlength="10" maxlength="128" autocomplete="new-password" required></label><button>保存账号</button></form><p><a href="/">返回港区</a></p></html>',status_code=400 if error else 200)
        if path=='/auth/logout':
            if r.method!='POST':return JSONResponse({},405)
            session.update(driver_released=True,expires=0);self.accounts.sessions.pop(r.cookies.get(COOKIE),None)
            response=RedirectResponse('/login',303);response.delete_cookie(COOKIE);return response
        if path=='/auth/release':
            if r.method!='POST':return JSONResponse({},405)
            session.pop('spectator_port',None);session.pop('lease_until',None)
            session['driver_released']=True
            return JSONResponse({'ok':True})
        if path=='/auth/me':
            if session.get('spectator_port'):session['lease_until']=time.time()+90
            return JSONResponse({'username':session['username'],'role':session['role'],
                                 'initial_view_pending':session.get('initial_view_pending',False)})
        if path.startswith(('/api/iecs/','/api/sim/')):
            role='iecs' if path.startswith('/api/iecs/') else 'sim'
            if session['role'] not in (role,'admin'):return JSONResponse({'detail':f'需要 {role.upper()} 工作台权限'},403)
            return None
        if path in ('/iecs','/sim'):
            role=path[1:]
            if session['role'] not in (role,'admin'):return RedirectResponse(home,303)
            if r.query_params.get('spectator')!='1':return RedirectResponse(HOME[role],303)
            return None
        if session['role'] in ('iecs','sim'):
            if path in ('/','/index.html'):return RedirectResponse(home,303)
            if not (r.method in ('GET','HEAD') and (path=='/api/stream-config' or path.startswith('/static/'))):
                return JSONResponse({'detail':f'{session["role"].upper()} 账号仅可操作对应工作台'},403)
        if path.startswith(('/api/truck-driver/','/api/rtg-driver/','/api/sts-driver/')):
            required_role='sts_driver' if path.startswith('/api/sts-driver/') else 'rtg_driver' if path.startswith('/api/rtg-driver/') else 'driver'
            if session['role']!=required_role:return JSONResponse({'detail':'仅对应设备驾驶员账号可操作'},403)
            if session.get('spectator_port'):session['lease_until']=time.time()+90
            method='GET' if path.endswith(('/state','/frame')) else 'POST'
            if r.method!=method:return JSONResponse({},405,headers={'Allow':method})
            return None
        if session['role'] in ('driver','rtg_driver','sts_driver'):
            if path in ('/','/index.html'):return RedirectResponse(home,303)
            if path==home and r.method=='GET':return None
            if not ((path=='/api/stream-config' and r.method=='GET') or (path.startswith('/static/') and r.method in ('GET','HEAD'))):
                return JSONResponse({'detail':'驾驶员仅可操作对应设备，无管理员操作权限'},403)
        if path=='/api/stream-config' and (session['role'] in ('viewer','driver','rtg_driver','sts_driver','iecs','sim') or r.query_params.get('spectator')=='1'):
            # Config is fetched before /driver acquires its viewport. Connect
            # is deferred by the browser until that dedicated server is ready.
            try:port=DRIVER_SIGNAL_PORTS.get(session['role']) or self.accounts.spectator_port(session)
            except ValueError as error:return JSONResponse({'detail':str(error)},409)
            index=ROLE_SIGNAL_PORTS.index(port)
            stream = {'name':{'driver':'集卡司机独立画面','rtg_driver':'RTG司机独立画面','sts_driver':'STS司机独立画面'}.get(session['role'],'观众流 '+str(index+1)),
                      'type':'spectator','port':port,'streamType':'webrtc','allowDynamicResize':False,'spectatorIndex':index}
            if port in SPECTATOR_SIGNAL_PORTS:
                stream.update(spectator_stream_profile(index))
            return JSONResponse({'streams':[stream]})
        if path.startswith('/api/speech/'):
            if session['role']!='admin':return JSONResponse({'detail':'仅管理员可使用语音功能'},403)
            from speech_web import handle_speech
            return await handle_speech(r)
        if session['role']=='viewer':
            if path=='/api/transfer-camera/state' and r.method=='GET':return None
            if path in ('/','/index.html'):
                if r.query_params.get('spectator')!='1':return RedirectResponse('/?spectator=1',303)
                return None
            if path=='/api/stream-config':
                return JSONResponse({'streams':[{'name':'观众流','type':'spectator','port':SPECTATOR_SIGNAL_PORTS[0],'streamType':'webrtc','allowDynamicResize':False,'spectatorIndex':0}]})
            if not path.startswith('/static/'):return JSONResponse({'detail':'观众账号没有操作权限'},403)
            if r.method not in ('GET','HEAD'):return JSONResponse({},403)
        return None
    async def form(self,r):
        body=bytearray()
        async for part in r.stream():
            body.extend(part)
            if len(body)>4096:raise ValueError('提交内容过长')
        return {k:v[-1] for k,v in parse_qs(body.decode('utf-8')).items()}

def activate_pending_sts_account(accounts):
    """Activate a pre-provisioned role only after the new auth code is loaded."""
    pending=accounts.path.with_name('pending-sts-account.json')
    if not pending.exists():return
    data=json.loads(pending.read_text(encoding='utf-8'))
    name=data.get('username');record=data.get('record')
    if (not isinstance(name,str) or not 1<=len(name)<=64 or not name.isascii()
        or not all(c.isalnum() or c in '_-.' for c in name)
        or not isinstance(record,dict) or record.get('role')!='sts_driver'
        or set(record)!={'role','salt','hash'}
        or not isinstance(record['salt'],str) or len(record['salt'])!=32
        or not isinstance(record['hash'],str) or len(record['hash'])!=64
        or any(c not in '0123456789abcdef' for c in record['salt']+record['hash'])):
        raise ValueError('待启用的STS账号记录无效')
    with accounts.lock:
        records=accounts.read()
        if not records:raise ValueError('请先初始化管理员账号')
        if name in records and records[name]!=record:raise ValueError('STS账号名已存在，未覆盖已有账号')
        if any(r['role']=='sts_driver' and n!=name for n,r in records.items()):raise ValueError('已有STS司机账号，未覆盖')
        if name not in records:
            records[name]=record
            temporary=accounts.path.with_suffix('.tmp')
            temporary.write_text(json.dumps(records),encoding='utf-8');temporary.replace(accounts.path)
        pending.unlink()

def install_auth(app):
    if getattr(app.state,'smartport_auth_installed',False):
        middleware = app.middleware_stack
        if type(middleware).__module__ == __name__ and type(middleware).__name__ == 'ViewerAuth':
            # Keep active sessions and spectator leases on a Kit extension reload.
            middleware.accounts.__class__ = Accounts
            middleware.__class__ = ViewerAuth
        return
    # Kit has already started its ASGI service by the time the Agent installs.
    def live_ports():
        result=[]
        for port in SPECTATOR_SIGNAL_PORTS:
            with socket.socket() as probe:
                probe.settimeout(.05)
                try:
                    if probe.connect_ex(('127.0.0.1',port))==0:result.append(port)
                except OSError:pass
        return result
    accounts=Accounts(available_ports=live_ports)
    activate_pending_sts_account(accounts)
    app.middleware_stack=ViewerAuth(app.middleware_stack or app.build_middleware_stack(),accounts)
    app.state.smartport_auth_installed=True
