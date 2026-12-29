"""Account login and role enforcement for the HTTP WebRTC viewer service."""
import hashlib,hmac,html,json,os,secrets,socket,sqlite3,time,threading
from pathlib import Path
from urllib.parse import parse_qs,urlencode,urlsplit
from starlette.requests import Request
from starlette.responses import HTMLResponse,JSONResponse,RedirectResponse
from spectator_stream import DRIVER_SIGNAL_PORTS, LIVESTREAM_SETTINGS, ROLE_SIGNAL_PORTS, SPECTATOR_SIGNAL_PORTS, spectator_stream_profile
from webrtc_account_catalog import ACCOUNT_PROFILES
from webrtc_account_page import account_management_page
from webrtc_account_store import AccountStore
from webrtc_device_page import API as DEVICE_API, PAGE as DEVICE_PAGE, handle_devices
from webrtc_device_store import DeviceStore
from sim2real_stream_gateway import METHODS as SIM2REAL_STREAM_METHODS

STORE=Path(__file__).resolve().parents[2]/'.cache/webrtc-auth/accounts.sqlite3'
COOKIE='smartport_session'
TTL=8*3600
PRODUCT_PATH='/product'
PRODUCT_API='/api/product'
PRODUCT_ASSETS=frozenset(('/static/smartport-product.js', '/static/smartport-product.css'))
PRODUCT_METHODS={f'{PRODUCT_API}/view': ('POST',), f'{PRODUCT_API}/stream': ('GET',)}
SIM2REAL_PATH='/sim2real'
SIM2REAL_PHYSX_PATH='/api/sim2real/physx'
SIM2REAL_ASSETS=frozenset('/static/' + name for name in (
    'smartport-sim2real.css', 'smartport-sim2real.js',
    'smartport-sim2real-physics.js', 'smartport-sim2real-view.js',
    'smartport-sim2real-rtg220.bin',
    'smartport-ship-scan.css', 'smartport-ship-scan-view.js', 'smartport-ship-scan.js',
    'smartport-ship-usd.js', 'smartport-ship-usd.bin',
    'smartport-yard-scan.css', 'smartport-yard-detection.js', 'smartport-yard-scan.js',
    'smartport-msps.css', 'smartport-msps.js',
    'smartport-camera-tour.js', 'smartport-gmss.css', 'smartport-gmss.js',
    'smartport-airs.css', 'smartport-airs.js',
    'smartport-aiss.css', 'smartport-aiss.js',
    'smartport-cpgs.css', 'smartport-cpgs.js',
    'smartport-amls.css', 'smartport-amls.js',
))
HOME={'admin':'/','viewer':'/?spectator=1','driver':'/driver','rtg_driver':'/rtg-driver',
      'rtg06_driver':'/rtg06-driver','sts_driver':'/sts-driver','iecs':'/iecs?spectator=1','sim':'/sim?spectator=1',
      'sim2real':SIM2REAL_PATH,'product':PRODUCT_PATH}
ACCOUNT_ROLES={'/auth/driver-account':'driver','/auth/rtg-driver-account':'rtg_driver',
               '/auth/rtg06-driver-account':'rtg06_driver','/auth/sts-driver-account':'sts_driver',
               '/auth/iecs-account':'iecs','/auth/sim-account':'sim'}
DRIVER_API_ROLES={'/api/truck-driver/':'driver','/api/rtg-driver/':'rtg_driver',
                  '/api/rtg06-driver/':'rtg06_driver','/api/sts-driver/':'sts_driver'}
DRIVER_HOME_PATHS={HOME[role] for role in DRIVER_SIGNAL_PORTS}
SHADOW_API='/api/admin/shadows'
TWIN_SHADOW_SYNC=f'{SHADOW_API}/digital-twin/sync'


def _video_rect(value):
    x, y, w, h = map(float, value.split(','))
    if not (0 <= x and 0 <= y and .1 <= w and .1 <= h and x+w <= 1.00001 and y+h <= 1.00001):
        raise ValueError
    return x, y, w, h


def iecs_primary_stream(settings=None):
    if settings is None:
        try:
            import carb.settings
        except ImportError:
            return None
        settings = carb.settings.get_settings()
    if not settings.get('/smartport/webrtc/iecsPrimary'):
        return None
    prefix = LIVESTREAM_SETTINGS + '/primaryStream/'
    stream = {key: settings.get(prefix + setting) for key, setting in (
        ('port', 'signalPort'), ('width', 'width'), ('height', 'height'), ('targetFps', 'targetFps')
    )}
    if any(type(value) is not int or value <= 0 for value in stream.values()):
        raise ValueError('IECS 主画面配置尚未就绪，请稍后重试')
    return dict(name='IECS 主画面', type='primary', streamType='webrtc', allowDynamicResize=False, **stream)


def authorized_machine_sync(request, path):
    if path != TWIN_SHADOW_SYNC or request.method != 'POST':
        return False
    token = os.environ.get('SMARTPORT_TWIN_SHADOW_TOKEN')
    scheme, _, provided = request.headers.get('authorization', '').partition(' ')
    return bool(token and scheme.lower() == 'bearer' and hmac.compare_digest(token.encode(), provided.encode()))

def password_hash(password,salt):
    return hashlib.pbkdf2_hmac('sha256',password.encode(),bytes.fromhex(salt),310000).hex()


def new_credentials(password):
    if not 10 <= len(password) <= 128:
        raise ValueError('密码长度须为10–128位')
    salt = secrets.token_hex(16)
    return {'salt': salt, 'hash': password_hash(password, salt)}


class Accounts:
    def __init__(self,path=STORE,available_ports=None):
        self.path=Path(path);self.sessions={};self.attempts={};self.lock=threading.Lock();self.available_ports=available_ports
        self.open_store()

    def open_store(self):
        legacy = self.path.with_suffix('.json')
        if self.path.suffix.lower() == '.json':
            self.path = self.path.with_suffix('.sqlite3')
        self.store = AccountStore(self.path, legacy)
        self._configured = False

    def configured(self):
        if not self._configured:
            self._configured = self.store.configured()
        return self._configured

    def read(self):
        return self.store.read()

    def list_accounts(self):
        return [dict(username=name, role=record['role'], device_id=record['device_id'], enabled=record['enabled'])
                for name, record in (self.read() or {}).items()]

    def initialize(self,admin,admin_password,viewer,viewer_password):
        if admin == viewer:
            raise ValueError('管理员与观众账号不能相同')
        with self.lock:
            if self.configured():
                raise ValueError('账号已初始化')
            self.store.initialize({
                admin: dict(role='admin', **new_credentials(admin_password)),
                viewer: dict(role='viewer', **new_credentials(viewer_password)),
            })
            self._configured = True

    def login(self,username,password,ip):
        with self.lock:
            now = time.monotonic()
            attempts = [t for t in self.attempts.get(ip, []) if now - t < 60]
            if len(attempts) >= 8:
                raise ValueError('尝试次数过多，请一分钟后重试')
            self.attempts[ip] = attempts + [now]
            record = self.store.get(username)
            digest = password_hash(password, record['salt'] if record else '00'*16)
            if not record or not hmac.compare_digest(digest, record['hash']) or not record['enabled']:
                raise ValueError('账号或密码错误')
            role, device_id = record['role'], record['device_id']
            if role not in HOME or device_id != ACCOUNT_PROFILES[role]['device_id']:
                raise ValueError('账号设备配置无效')
            self.attempts.pop(ip, None)
            now = time.time()
            self.sessions = {key: value for key, value in self.sessions.items() if value['expires'] > now}
            token = secrets.token_urlsafe(32)
            self.sessions[token] = dict(username=username, role=role, device_id=device_id, expires=now+TTL,
                                        initial_view_pending=role=='admin')
            return token

    def revoke(self, username):
        for session in self.sessions.values():
            if session['username'] == username:
                session.update(expires=0, driver_released=True)

    def save_account(self, username, role, device_id, password, enabled, create, actor):
        profile = ACCOUNT_PROFILES.get(role)
        if profile is None:
            raise ValueError('请选择有效的账号类型')
        if device_id and device_id != profile['device_id']:
            raise ValueError('账号类型与设备绑定不匹配')
        credentials = new_credentials(password) if create or password else None
        with self.lock:
            previous = self.store.get(username) if not create else None
            updated = self.store.save(username, role=role, device_id=profile['device_id'], enabled=enabled,
                                      credentials=credentials, create=create, protected_username=actor)
            if previous and updated != previous:
                self.revoke(username)

    def set_driver(self, username, password, role='driver', actor=None):
        if role not in ACCOUNT_ROLES.values():
            raise ValueError('无效作业角色')
        credentials = new_credentials(password)
        with self.lock:
            record = self.store.get(username)
            self.store.save(username, role=role, device_id=ACCOUNT_PROFILES[role]['device_id'],
                            enabled=record['enabled'] if record else True, credentials=credentials,
                            create=record is None, exclusive_role=True, protected_username=actor)
            self.revoke(username)

    def spectator_port(self,session):
        available=tuple(self.available_ports()) if self.available_ports else ROLE_SIGNAL_PORTS
        # A driver stream is a different render product, not a copy of admin.
        device_port=DRIVER_SIGNAL_PORTS.get(session.get('role'))
        allowed=(device_port,) if device_port else SPECTATOR_SIGNAL_PORTS
        available=tuple(p for p in available if p in allowed)
        return self.lease_stream(session,available)

    def lease_stream(self,session,available):
        now=time.time()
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

def page(setup=False,error='',*,sim2real_only=False):
    fields='''<label>管理员账号<input name="admin" value="admin" autocomplete="username" required></label><label>管理员密码<input name="admin_password" type="password" minlength="10" maxlength="128" autocomplete="new-password" required></label><label>观众账号<input name="viewer" value="viewer" required></label><label>观众密码<input name="viewer_password" type="password" minlength="10" maxlength="128" autocomplete="new-password" required></label>''' if setup else '''<label>账号<input name="username" autocomplete="username" required autofocus></label><label>密码<input name="password" type="password" autocomplete="current-password" required></label>'''
    title='初始化港区账号' if setup else '登录智慧港口'
    description='请设置管理员和观众账号，密码至少10位。' if setup else '管理员操作港区，观众同步观看；集卡和RTG司机使用各自独立的驾驶画面。'
    if sim2real_only and not setup:
        title='登录 Sim2Real 工作台'
        description='当前为 Sim2Real 专用模式，请使用仿真员或管理员账号登录。'
    body='''<!doctype html><html lang="zh-CN"><meta charset="utf-8"><meta name="viewport" content="width=device-width,initial-scale=1"><title>智慧港口 · 登录</title><style>body{margin:0;min-height:100vh;display:grid;place-items:center;background:#09131e;color:#e6eef6;font:16px system-ui}main{width:min(360px,80vw);padding:36px;background:#152536;border:1px solid #334c64;border-radius:16px;box-shadow:0 24px 80px #0005}h1{font-size:25px;margin:8px 0}p{color:#a9bccd;line-height:1.6}label{display:grid;gap:7px;margin:17px 0}input{box-sizing:border-box;width:100%;padding:11px;background:#0b1927;border:1px solid #49647c;border-radius:6px;color:white;font:inherit}button{width:100%;padding:12px;border:0;border-radius:6px;background:#2d8bd8;color:white;font:inherit;cursor:pointer}.error{color:#ffb2a9}</style><main><small>SMART PORT · DIGITAL TWIN</small>'''
    return HTMLResponse(body+f'<h1>{title}</h1><p>{description}</p><p class="error">{html.escape(error)}</p><form method="post" action="/auth/{"setup" if setup else "login"}">{fields}<button>{"保存账号并登录" if setup else "登录"}</button></form></main></html>',status_code=400 if error else 200)

def _sim2real_only(request):
    app = request.scope.get('app')
    return bool(app and getattr(app.state, 'smartport_sim2real_only', False))


class ViewerAuth:
    def __init__(self,app,accounts=None,devices=None):
        self.app=app;self.accounts=accounts or Accounts()
        self.devices=devices or DeviceStore(self.accounts.path.with_name('devices.sqlite3'))
    async def __call__(self,scope,receive,send):
        if scope['type']!='http':return await self.app(scope,receive,send)
        request=Request(scope,receive);path=request.url.path
        try:response=await self.handle(request,path)
        except ValueError as error:response=page(path=='/auth/setup',str(error),sim2real_only=_sim2real_only(request))
        except sqlite3.Error:response=JSONResponse({'detail':'账号数据库暂不可用，请稍后重试'},503)
        if response is None:return await self.app(scope,receive,send)
        response.headers['Cache-Control']='no-store'
        response.headers['X-Frame-Options']='DENY'
        await response(scope,receive,send)
    async def handle(self,r,path):
        if authorized_machine_sync(r, path):
            r.scope['smartport_shadow_machine'] = True
            return None
        host=r.url.hostname
        local=r.client and r.client.host in ('127.0.0.1','::1') and host in ('localhost','127.0.0.1','::1')
        try:
            configured = self.accounts.configured()
        except (OSError, ValueError, sqlite3.Error):
            return JSONResponse({'detail':'账号配置不可用'}, 503)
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
        sim2real_only = _sim2real_only(r)
        session=self.accounts.session(r.cookies.get(COOKIE))
        if path=='/login':return page(sim2real_only=sim2real_only)
        if path=='/auth/login':
            if r.method!='POST':return JSONResponse({},405)
            data=await self.form(r)
            token=self.accounts.login(data.get('username','').strip(),data.get('password',''),r.client.host if r.client else '')
            role=self.accounts.session(token)['role']
            if sim2real_only and role not in ('admin', 'sim2real'):
                self.accounts.sessions.pop(token, None)
                return page(error='此账号需要完整港区服务，请联系管理员切换启动模式。', sim2real_only=True)
            response=RedirectResponse(SIM2REAL_PATH if sim2real_only else HOME.get(role,'/login'),303)
            response.set_cookie(COOKIE,token,max_age=TTL,httponly=True,samesite='strict',secure=r.url.scheme=='https')
            return response
        if not session:
            return JSONResponse({'detail':'请先登录'},401) if path.startswith('/api/') else RedirectResponse('/login',303)
        if session.get('role') not in HOME:
            return JSONResponse({'detail':'账号角色无效'},403)
        r.scope['smartport_session']=session
        r.scope['smartport_session_token']=r.cookies.get(COOKIE)
        home=HOME[session['role']]
        if sim2real_only and path in ('/', '/index.html') and session['role'] in ('admin', 'sim2real'):
            return RedirectResponse(SIM2REAL_PATH, 303)
        if path in DRIVER_HOME_PATHS and path!=home:
            return RedirectResponse(home,303)
        if path == '/auth/accounts' or path in ACCOUNT_ROLES:
            if session['role'] != 'admin':
                return JSONResponse({'detail':'仅管理员可管理账号'},403)
            return await self.manage_accounts(r, session, ACCOUNT_ROLES.get(path))
        if path == DEVICE_PAGE or path == DEVICE_API or path.startswith(DEVICE_API + '/'):
            if session['role'] != 'admin':
                return JSONResponse({'detail':'仅管理员可管理设备'},403)
            if not hasattr(self, 'devices'):
                self.devices = DeviceStore(self.accounts.path.with_name('devices.sqlite3'))
            try:
                return await handle_devices(r, path, self.devices, lambda: self.accounts.session(r.cookies.get(COOKIE)) is session)
            except (OSError, sqlite3.Error):
                return JSONResponse({'detail':'设备台账暂不可用，请稍后重试'},503)
        if path in ('/shadows', SHADOW_API) or path.startswith(SHADOW_API + '/'):
            if session['role'] != 'admin':
                return JSONResponse({'detail':'仅管理员可访问影子系统'},403)
            return None
        if path=='/auth/logout':
            if r.method!='POST':return JSONResponse({},405)
            session.update(driver_released=True,expires=0);self.accounts.sessions.pop(r.cookies.get(COOKIE),None)
            response=RedirectResponse('/login',303);response.delete_cookie(COOKIE);return response
        if path=='/auth/release':
            if r.method!='POST':return JSONResponse({},405)
            session.pop('spectator_port',None);session.pop('lease_until',None)
            session['driver_released']=True
            return JSONResponse({'ok':True})
        state = getattr(r.scope.get('app'), 'state', None)
        monitor = getattr(state, 'port_monitor', None)
        # The HTTP service accepts connections before Kit opens the stage.
        # A stopped monitor explicitly sets port_monitor to None.
        starting = bool(os.environ.get('SMARTPORT_MONITOR_DIR')) and not hasattr(state, 'port_monitor')
        roam = getattr(monitor, 'roam', None)
        if path == '/api/port-roam':
            if session['role'] != 'admin':
                return JSONResponse({'detail':'仅管理员可控制共享相机'}, 403)
            if r.method != 'POST':
                return JSONResponse({}, 405, headers={'Allow':'POST'})
            if roam is None:
                if starting:
                    return JSONResponse({'detail':'港区相机正在加载'}, 503, headers={'Retry-After':'2'})
                return JSONResponse({'detail':'当前场景未启用漫游'}, 404)
            if r.headers.get('content-type','').partition(';')[0].strip().lower() != 'application/json':
                return JSONResponse({'detail':'需要 JSON 格式'}, 415)
            body = bytearray()
            async for chunk in r.stream():
                if len(body)+len(chunk) > 2048:
                    return JSONResponse({'detail':'漫游请求过长'}, 413)
                body.extend(chunk)
            try:
                data = json.loads(body)
            except (ValueError, RecursionError):
                return JSONResponse({'detail':'无效的 JSON 请求'}, 400)
            if self.accounts.session(r.cookies.get(COOKIE)) is not session:
                return JSONResponse({'detail':'请重新登录'}, 401)
            try:
                return JSONResponse(await roam.submit(data, session))
            except ValueError as error:
                return JSONResponse({'detail':str(error)}, 400)
            except RuntimeError as error:
                return JSONResponse({'detail':str(error)}, 503)
        if path == '/api/port-monitor':
            if session['role'] != 'admin':
                return JSONResponse({}, 403)
            if monitor is None:
                if starting:
                    return JSONResponse({'starting': True}, 503, headers={'Retry-After':'2', 'Cache-Control':'no-store'})
                return JSONResponse({}, 404)
            if r.method == 'GET':
                if 'shipBays' in r.query_params:
                    from port_vessel_catalog import ship_bays
                    key = r.query_params['shipBays']
                    row = monitor.rows.get(key)
                    if not key.startswith('ship/') or not row or row.get('model') != 'SHIP':
                        return JSONResponse({'detail':'船舶定位已失效'},404)
                    return JSONResponse(ship_bays(key, row), headers={'Cache-Control':'no-store'})
                if 'hdt' in r.query_params:
                    import asyncio
                    from port_hdt import Reports
                    headers = {'Cache-Control':'no-store'}
                    try:
                        kind = r.query_params['hdt']
                        if kind == 'yardLookup':
                            from port_hdt import yard_lookup
                            if not monitor.stacks:
                                return JSONResponse({'detail':'当前场景未加载堆场'},409,headers=headers)
                            result = await asyncio.to_thread(yard_lookup, monitor, r.query_params)
                            if getattr(state,'port_monitor',None) is not monitor:
                                return JSONResponse({'detail':'生产会话已切换'},409,headers=headers)
                        elif kind == 'tracks':
                            result = await asyncio.to_thread(monitor.history.read, r.query_params.get('cursor'))
                        elif kind == 'analysis':
                            from port_hdt_analysis import summarize
                            result = await asyncio.to_thread(summarize, monitor.history, r.query_params,
                                                             getattr(monitor, 'yards', {}))
                            if getattr(state,'port_monitor',None) is not monitor:
                                return JSONResponse({'detail':'生产会话已切换'},409,headers=headers)
                        elif kind == 'truck':
                            result = await asyncio.to_thread(monitor.history.truck, r.query_params)
                        elif kind == 'truckReplay':
                            from port_hdt_tracks import session_track
                            result = session_track(monitor,r.query_params)
                        elif kind in ('catalog','report'):
                            from smartport.agent_panel import production_reports
                            if kind == 'catalog':
                                result = production_reports.CATALOG
                            else:
                                job = {k:r.query_params[k] for k in ('method','target','timestamp') if k in r.query_params}
                                try:
                                    result = await asyncio.to_thread(production_reports.request, monitor, job)
                                except ValueError as error:
                                    return JSONResponse({'detail':str(error)},400,headers=headers)
                        else:
                            if not getattr(monitor, 'report_folder', None):
                                return JSONResponse({'detail':'等待生产采集端启用 IECS 查询'},503,headers=headers)
                            if not hasattr(monitor,'hdt_reports'):
                                monitor.hdt_reports = Reports()
                            if kind == 'rtgTrack':
                                from port_hdt_rtg import rtg_track
                                result = await rtg_track(monitor.hdt_reports,monitor,r.query_params)
                            elif kind == 'truckEta':
                                result = await monitor.hdt_reports.live_plans.query(monitor,r.query_params.get('machine',''))
                            elif kind == 'truckTrack':
                                from port_hdt_tracks import query_track
                                result = await query_track(monitor.hdt_reports,monitor,r.query_params)
                            else:
                                result = await monitor.hdt_reports.query(r.query_params)
                            if kind=='rtg':
                                from port_hdt_rtg import replay_availability
                                result = await asyncio.to_thread(replay_availability, monitor.history.rtgs,
                                                                 r.query_params.get('machine','').upper(), result)
                            if kind == 'box' and monitor.stacks:
                                location = r.query_params.get('box','').upper()
                                if len(location)==6:
                                    number = monitor.stacks.stock_number(location)
                                    if number:
                                        result = dict(result, stockNumber=number)
                            if getattr(state,'port_monitor',None) is not monitor:
                                return JSONResponse({'detail':'生产会话已切换'},409,headers=headers)
                        return JSONResponse(result, headers=headers)
                    except (ValueError, OverflowError):
                        return JSONResponse({'detail':'请核对查询类型、工班和编号'},400,headers=headers)
                    except Exception:
                        return JSONResponse({'detail':'生产查询暂不可用，请稍后重试'},502,headers=headers)
                if 'topic' in r.query_params:
                    # Refresh only the filtered rows. Do not run detail() here:
                    # inspecting subscriptions must never request IECS tasks.
                    topics = r.query_params.getlist('topic')
                    if len(topics) > 8:
                        return JSONResponse({'detail':'一次最多刷新 8 个主题'}, 400)
                    streams = monitor.streams
                    return JSONResponse({'now':int(time.time()*1000),
                                         'streams':{k:streams[k] for k in topics if k in streams}},
                                        headers={'Cache-Control':'no-store'})
                if 'key' in r.query_params:
                    detail = monitor.detail(r.query_params['key'])
                    if detail is None:
                        return JSONResponse({'detail':'设备实时数据已过期或暂不可用'}, 404)
                    return JSONResponse(detail, headers={'Cache-Control':'no-store'})
                block = r.query_params.get('block')
                return JSONResponse(monitor.status(block) if block else monitor.status(), headers={'Cache-Control':'no-store'})
            if r.method == 'POST':
                form = await self.form(r)
                if 'showFences' in form:
                    if set(form)!={'showFences'} or form['showFences'] not in ('0','1'):
                        return JSONResponse({'detail':'电子围栏显示参数无效'},400)
                    # Shared viewport visibility only. This never writes to IECS.
                    monitor.show_fences = form['showFences']=='1'
                    return JSONResponse({'enabled':monitor.show_fences})
                if 'eta' in form:
                    if set(form)!={'eta','machine','task'} or not hasattr(monitor,'hdt_reports'):
                        return JSONResponse({'detail':'请先查询在途任务'},400)
                    try:
                        monitor.arrival.select(form['eta'],'vehicle/'+form['machine'],form['task'],session,
                                               monitor.hdt_reports.live_plans.cache)
                    except ValueError:
                        return JSONResponse({'detail':'在途指令或线路已失效'},409)
                    return JSONResponse({'ok':True})
                if 'replay' in form:
                    if form['replay']=='zoom':
                        if set(form)!={'replay','ticket','zoom'}:
                            return JSONResponse({'detail':'回放缩放参数无效'},400)
                    elif form['replay']=='camera':
                        fields=set(form)-{'replay','ticket'}
                        reset=fields=={'reset'} and form['reset']=='1'
                        if not form.get('ticket') or not fields or not (
                                reset or fields <= {'orbit_x','orbit_y','pan_x','pan_y','zoom'}):
                            return JSONResponse({'detail':'回放镜头参数无效'},400)
                    elif set(form)-{'replay','ticket','at','rate','follow'} or form.get('follow','1') not in ('0','1'):
                        return JSONResponse({'detail':'回放参数无效'},400)
                    try:
                        return JSONResponse(await monitor.replay.submit(form,session))
                    except ValueError:
                        return JSONResponse({'detail':'回放已结束或参数无效，请重新打开任务'},400)
                    except RuntimeError:
                        return JSONResponse({'detail':'三维视口不可用，请检查漫游和其他回放'},409)
                if any(k in form for k in ('yardLane','yardLights','yardFocus','yardView','yardMode','yardTargets','yardTypes')):
                    if not monitor.stacks:
                        return JSONResponse({'detail':'当前场景未加载堆场'},409)
                    yards = monitor.stacks.yards
                    focus = form.get('yardFocus', '')
                    fields = set(form)
                    if 'yardView' in form:
                        if 'yardFocus' not in form or fields-{'yardView','yardFocus','yardMode','yardTargets'}:
                            return JSONResponse({'detail':'堆场视角参数无效'},400)
                        overview = focus == 'all' and bool(yards)
                        if not overview and focus not in yards:
                            return JSONResponse({'detail':'该堆区缺少场景标定'},400)
                        mode = form.get('yardMode','top')
                        targets = frozenset(form['yardTargets'].split(',')) if 'yardTargets' in form else frozenset()
                        if mode not in ('top','oblique') or (targets and (not overview or not targets.issubset(yards))):
                            return JSONResponse({'detail':'堆场定位范围或视角无效'},400)
                        try:
                            rect = _video_rect(form['yardView'])
                        except ValueError:
                            return JSONResponse({'detail':'堆场视窗范围无效'},400)
                        monitor.pending = monitor.highlight = None
                        frame = (None if overview else focus, rect)
                        monitor.yard_frame = frame+(mode,targets) if targets or 'yardMode' in form else frame
                    else:
                        if ('yardLights' not in form or fields-{'yardLights','yardFocus','yardLane','yardTypes'}
                                or ('yardFocus' in form and focus not in yards) or ('yardLane' in form and not focus)):
                            return JSONResponse({'detail':'请指定有效堆场和排号'},400)
                        names = [] if form['yardLights']=='none' else form['yardLights'].split(',')
                        keys = frozenset(names)
                        if not keys.issubset(yards) or len(names)!=len(keys):
                            return JSONResponse({'detail':'堆场标定范围无效'},400)
                        lane = form.get('yardLane','0')
                        if lane not in ('0','1','2','3','4','5','6'):
                            return JSONResponse({'detail':'排号范围为 1 至 6，0 表示全部'},400)
                        # Eight category bits per surveyed block, in yardLights order.
                        signs = ()
                        if 'yardTypes' in form:
                            masks = form['yardTypes'].split(',')
                            if len(masks)!=len(names) or not all(
                                    m.isascii() and m.isdigit() and len(m)<=3 and 1<=int(m)<=255 for m in masks):
                                return JSONResponse({'detail':'箱区图标参数无效'},400)
                            signs = tuple(sorted(zip(names,map(int,masks))))
                        if keys or focus:
                            monitor.yard_lights = (session, keys, focus, time.monotonic()+45., int(lane), signs)
                        elif monitor.yard_lights and monitor.yard_lights[0] is session:
                            monitor.yard_lights = None
                    return JSONResponse({'ok':True})
                if set(form)=={'highlightBay','bayView'} or (
                        set(form)=={'highlightBay','bayView','closeUp'} and form['closeUp']=='oblique'):
                    import re
                    address = form['highlightBay']
                    if not monitor.stacks:
                        return JSONResponse({'detail':'当前场景未加载堆场'},409)
                    if not re.fullmatch(r'[A-Z0-9]{2}[0-9]{2}',address):
                        return JSONResponse({'detail':'贝号格式不正确'},400)
                    yard = monitor.stacks.yards.get(address[:2])
                    if not yard or int(address[2:]) not in yard.bays:
                        return JSONResponse({'detail':'该贝暂无场景标定'},400)
                    try:
                        rect = _video_rect(form['bayView'])
                    except ValueError:
                        return JSONResponse({'detail':'贝位视窗范围无效'},400)
                    section = monitor.bay_section(address)
                    monitor.pending = None
                    monitor.highlight = (session, address, time.monotonic()+90., rect, form.get('closeUp',True))
                    return JSONResponse({'ok':True,'baySection':section},headers={'Cache-Control':'no-store'})
                if set(form)-{'expectedBox'} in ({'highlightSlot'}, {'highlightSlot','bayView'}, {'highlightSlot','bayView','closeUp'}):
                    import re
                    slot = form['highlightSlot']
                    if not monitor.stacks:
                        return JSONResponse({'detail':'当前场景未加载箱位'},409)
                    expected = form.get('expectedBox')
                    if expected is not None and (slot=='clear' or not re.fullmatch('[A-Z]{4}[0-9]{7}',expected)):
                        return JSONResponse({'detail':'请核对目标箱号'},400)
                    if slot=='clear' and 'bayView' not in form:
                        if monitor.highlight and monitor.highlight[0] is session:
                            monitor.highlight = None
                    elif re.fullmatch(r'[A-Z0-9]{2}[0-9]{2}[1-6][1-9]',slot):
                        rect = None
                        if 'bayView' in form:
                            try:
                                rect = _video_rect(form['bayView'])
                            except ValueError:
                                return JSONResponse({'detail':'贝位视窗范围无效'},400)
                        if form.get('closeUp','0') not in ('0','1','oblique','obliqueBox'):
                            return JSONResponse({'detail':'未知箱位视角'},400)
                        number = monitor.stacks.stock_number(slot)
                        if expected and (number!=expected or monitor.replay.active):
                            return JSONResponse({'detail':'当前箱位已变化或正在回放，请重新查询。'},409)
                        angle = form.get('closeUp')
                        if angle not in ('oblique','obliqueBox'):
                            angle = angle=='1'
                        monitor.highlight = (session, slot, time.monotonic()+90., rect, angle, expected)
                        result = {'ok':True,'baySection':monitor.bay_section(slot)}
                        if isinstance(number,str) and number:
                            result['stockNumber'] = number
                        return JSONResponse(result,headers={'Cache-Control':'no-store'})
                    else:
                        return JSONResponse({'detail':'场位格式不正确'},400)
                    return JSONResponse({'ok':True})
                if set(form)=={'labelKinds'}:
                    from port_mqtt_hud import LABEL_KINDS
                    enabled = frozenset() if form['labelKinds']=='none' else frozenset(form['labelKinds'].split(','))
                    if not enabled <= LABEL_KINDS:
                        return JSONResponse({'detail':'未知标签类型'},400)
                    if not monitor.hud:
                        return JSONResponse({'detail':'视口标签尚未就绪'},409)
                    monitor.label_kinds = enabled
                    return JSONResponse({'labelKinds':sorted(enabled)})
                if set(form)=={'layers'}:
                    if form['layers'] not in tuple('0123456789'):
                        return JSONResponse({'detail':'箱层范围为 0 至 9'},400)
                    if not getattr(monitor, 'stacks', None):
                        return JSONResponse({'detail':'当前场景未加载箱层'},409)
                    monitor.layer_limit = int(form['layers'])
                    return JSONResponse({'layers':monitor.layer_limit})
                if 'planMode' in form:
                    if form['planMode'] not in ('all','active','off') or 'key' in form:
                        return JSONResponse({'detail':'无效的装船计划显示方式'}, 400)
                    # Only the Kit update loop applies this to the shared stage.
                    monitor.plan_mode = form['planMode']
                    return JSONResponse({'ok':True,'planMode':monitor.plan_mode})
                key = form.get('key', '')
                if 'shipView' in form and (set(form) != {'key','shipView'} or
                                           form['shipView'] != 'top' or not key.startswith('ship/')):
                    return JSONResponse({'detail':'船舶视角参数无效'}, 400)
                if 'deviceView' in form:
                    if (set(form)!={'key','deviceView'} or form['deviceView'] not in ('oblique','top') or
                            not (key=='overview' or key.startswith(('worker/','vehicle/','rtg/','qc/','ship/')))):
                        return JSONResponse({'detail':'设备视角参数无效'},400)
                    accepted = monitor.select(key,device_view=form['deviceView'])
                elif 'truckView' in form:
                    if set(form)!={'key','truckView'} or form['truckView']!='top' or not key.startswith('vehicle/'):
                        return JSONResponse({'detail':'集卡视角参数无效'},400)
                    accepted = monitor.select(key,truck_top=True)
                elif 'rtgView' in form:
                    if set(form)!={'key','rtgView'} or form['rtgView']!='top' or not key.startswith('rtg/'):
                        return JSONResponse({'detail':'场桥视角参数无效'},400)
                    accepted = monitor.select(key,rtg_top=True)
                elif 'qcView' in form:
                    if set(form)!={'key','qcView'} or form['qcView']!='top' or not key.startswith('qc/'):
                        return JSONResponse({'detail':'岸桥视角参数无效'},400)
                    accepted = monitor.select(key,qc_top=True)
                else:
                    accepted = monitor.select(key, ship_top=True) if 'shipView' in form else monitor.select(key)
                if accepted:
                    # The detail query immediately following a pick needs the
                    # new screen bounds. Give Kit one update, without blocking
                    # other clients or reading the stage on the HTTP thread.
                    if 'deviceView' in form:
                        import asyncio
                        for _ in range(12):
                            pending=getattr(monitor,'pending',None)
                            if not isinstance(pending,tuple) or pending[0]!=key:
                                break
                            await asyncio.sleep(.01)
                    return JSONResponse({'ok': True})
                return JSONResponse({'detail': '该设备暂无实时位置'}, 404)
            return JSONResponse({}, 405)
        if path=='/auth/me':
            if session.get('spectator_port'):session['lease_until']=time.time()+90
            can_roam = roam is not None or (starting and os.environ.get('SMARTPORT_MONITOR_ROAM') == '1')
            return JSONResponse({'username':session['username'],'role':session['role'],'device_id':session.get('device_id'),
                                 **({'sim2real_only': True} if sim2real_only else {}),
                                 **({'port_roam': True} if can_roam and session['role']=='admin' else {}),
                                 **({'port_hdt': True} if (monitor is not None or starting) and session['role']=='admin' else {}),
                                 **({'port_monitor': True} if (monitor is not None or starting) and session['role']=='admin' else {}),
                                 'initial_view_pending':session.get('initial_view_pending',False)})
        if path == PRODUCT_PATH or path in PRODUCT_ASSETS or path in PRODUCT_METHODS:
            if session['role'] not in ('admin', 'product'):
                if path == PRODUCT_PATH:
                    return RedirectResponse(home, 303)
                return JSONResponse({'detail':'需要产品展示权限'}, 403)
            methods = PRODUCT_METHODS.get(path, ('GET', 'HEAD'))
            if r.method not in methods:
                return JSONResponse({}, 405, headers={'Allow':', '.join(methods)})
            return None
        if path == SIM2REAL_PATH or path in SIM2REAL_ASSETS:
            if session['role'] not in ('admin', 'sim2real'):
                if path == SIM2REAL_PATH:
                    return RedirectResponse(home, 303)
                return JSONResponse({'detail':'需要 Sim2Real 仿真权限'}, 403)
            if r.method not in ('GET', 'HEAD'):
                return JSONResponse({}, 405, headers={'Allow':'GET, HEAD'})
            return None
        if path == SIM2REAL_PHYSX_PATH:
            if session['role'] not in ('admin', 'sim2real'):
                return JSONResponse({'detail':'需要 Sim2Real 仿真权限'}, 403)
            from sim2real_physx_web import handle
            return await handle(r)
        if path in SIM2REAL_STREAM_METHODS:
            if session['role'] not in ('admin', 'sim2real'):
                return JSONResponse({'detail':'需要 Sim2Real 仿真权限'}, 403)
            method = SIM2REAL_STREAM_METHODS[path]
            if r.method != method:
                return JSONResponse({}, 405, headers={'Allow':method})
            return None
        if session['role'] in ('sim2real', 'product'):
            if path in ('/', '/index.html', '/iecs', '/sim'):
                return RedirectResponse(home, 303)
            if session['role'] == 'product':
                return JSONResponse({'detail':'产品展示账号仅可浏览产品'}, 403)
            return JSONResponse({'detail':'Sim2Real 账号仅可访问仿真工作台'}, 403)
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
        required_role=next((role for prefix,role in DRIVER_API_ROLES.items() if path.startswith(prefix)),None)
        if required_role:
            if (session['role'] != required_role
                    or session.get('device_id') != ACCOUNT_PROFILES[required_role]['device_id']):
                return JSONResponse({'detail':'仅对应设备驾驶员账号可操作'},403)
            if session.get('spectator_port'):session['lease_until']=time.time()+90
            method='GET' if path.endswith(('/state','/frame')) else 'POST'
            if r.method!=method:return JSONResponse({},405,headers={'Allow':method})
            return None
        if session['role'] in DRIVER_SIGNAL_PORTS:
            if path in ('/','/index.html'):return RedirectResponse(home,303)
            if path==home and r.method=='GET':return None
            if not ((path=='/api/stream-config' and r.method=='GET') or (path.startswith('/static/') and r.method in ('GET','HEAD'))):
                return JSONResponse({'detail':'驾驶员仅可操作对应设备，无管理员操作权限'},403)
        if path == '/api/stream-config' and session['role'] not in DRIVER_SIGNAL_PORTS:
            try:
                primary = iecs_primary_stream()
            except ValueError as error:
                return JSONResponse({'detail': str(error)}, 503)
            if primary:
                if session['role'] != 'iecs':
                    return JSONResponse({'detail': '当前服务的主画面专供 IECS 账号使用'}, 409)
                try:
                    self.accounts.lease_stream(session, (primary['port'],))
                except ValueError as error:
                    return JSONResponse({'detail': str(error)}, 409)
                return JSONResponse({'streams': [primary]})
        if path=='/api/stream-config' and (session['role'] in DRIVER_SIGNAL_PORTS or session['role'] in ('viewer','iecs','sim') or r.query_params.get('spectator')=='1'):
            # Config is fetched before /driver acquires its viewport. Connect
            # is deferred by the browser until that dedicated server is ready.
            try:port=DRIVER_SIGNAL_PORTS.get(session['role']) or self.accounts.spectator_port(session)
            except ValueError as error:return JSONResponse({'detail':str(error)},409)
            index=ROLE_SIGNAL_PORTS.index(port)
            stream = {'name':{'driver':'集卡司机独立画面','rtg_driver':'RTG司机独立画面',
                              'rtg06_driver':'RTG06 司机独立画面','sts_driver':'STS司机独立画面'}.get(session['role'],'观众流 '+str(index+1)),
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
    async def manage_accounts(self, request, session, legacy_role):
        actor = session['username']
        selected = request.query_params.get('username')
        saved = request.query_params.get('saved') == '1'
        error = ''
        form = None
        if request.method == 'POST':
            try:
                data = await self.form(request)
                if self.accounts.session(request.cookies.get(COOKIE)) is not session:
                    return RedirectResponse('/login', 303)
                username = data.get('username', '').strip()
                password = data.get('password', '')
                if legacy_role:
                    self.accounts.set_driver(username, password, legacy_role, actor=actor)
                    selected, saved = username, True
                else:
                    action = data.get('action', '')
                    role = data.get('role', '')
                    enabled = data.get('enabled') == '1'
                    form = dict(action=action, username=username, role=role, enabled=enabled)
                    if action not in ('create', 'update'):
                        raise ValueError('无效的账号管理操作')
                    if action == 'update':
                        selected = username
                    self.accounts.save_account(username, role, data.get('device_id'), password,
                                               enabled, action == 'create', actor)
                    if username == actor and password:
                        return RedirectResponse('/login', 303)
                    query = urlencode({'saved': 1, 'username': username})
                    return RedirectResponse('/auth/accounts?' + query, 303)
            except ValueError as exc:
                error = str(exc)
        elif request.method != 'GET':
            return JSONResponse({}, 405, headers={'Allow': 'GET, POST'})

        accounts = self.accounts.list_accounts()
        if legacy_role and not selected:
            selected = next((item['username'] for item in accounts if item['role'] == legacy_role), None)
            if selected is None:
                form = dict(action='create', role=legacy_role, enabled=True)
        return account_management_page(accounts, list(ACCOUNT_PROFILES.values()), actor,
                                       selected_username=selected, error=error, saved=saved, form=form)

    async def form(self,r):
        body=bytearray()
        async for part in r.stream():
            body.extend(part)
            if len(body)>4096:raise ValueError('提交内容过长')
        return {k:v[-1] for k,v in parse_qs(body.decode('utf-8')).items()}

def activate_pending_sts_account(accounts):
    """Activate a pre-provisioned role only after the new auth code is loaded."""
    with accounts.lock:
        accounts.store.activate_pending_sts_account()

def _activate_pending_accounts(store):
    store.activate_pending_sts_account()
    store.activate_pending_sim2real_account()
    store.activate_pending_product_account()


def install_auth(app):
    if getattr(app.state,'smartport_auth_installed',False):
        middleware = app.middleware_stack
        if type(middleware).__module__ == __name__ and type(middleware).__name__ == 'ViewerAuth':
            # Keep active sessions and spectator leases on a Kit extension reload.
            accounts = middleware.accounts
            accounts.__class__ = Accounts
            middleware.__class__ = ViewerAuth
            with accounts.lock:
                accounts.open_store()
                _activate_pending_accounts(accounts.store)
                records = accounts.read() or {}
                for session in accounts.sessions.values():
                    record = records.get(session['username'])
                    if not record or not record['enabled'] or record['role'] != session['role']:
                        session.update(expires=0, driver_released=True)
                    else:
                        session['device_id'] = record['device_id']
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
    app.middleware_stack=ViewerAuth(app.middleware_stack or app.build_middleware_stack(),accounts)
    app.state.smartport_auth_installed=True
    accounts.configured()
    with accounts.lock:
        _activate_pending_accounts(accounts.store)
