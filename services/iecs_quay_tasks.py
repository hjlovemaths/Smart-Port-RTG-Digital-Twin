"""IECS read-only HTTPS queries for Waisi."""
import argparse
from contextlib import closing
import getpass
import http.client
import json
import os
from pathlib import Path
import re
import socket
import ssl
import time
from urllib.parse import urlencode, urlsplit


GATEWAY = urlsplit('https://10.140.20.163:31710')
TLS_NAME = 'tianji'
CERTIFICATE = Path(__file__).with_name('certs') / 'tianji.pem'
# Only reviewed read paths. Never construct a URL from a caller-supplied path.
ROUTES = {
    name: '/iecs/' + controller + '/' + name
    for controller, methods in {
        'iecsYardContainers': ('getCNTR',),
        'iecsOperateInstrCranes': ('getQuayCraneTask', 'getAllQuayCraneTask'),
        'iecsOperateInstrMachines': ('getRTGTask', 'getAllRTGTask', 'getTaskID', 'getTaskStatus'),
        'iecsOperateInstrTrucks': ('getVTask', 'getAllVTask'),
        'uwb': ('getWorker',),
        'geographicFence': ('getEFence',),
        'iecsBpsVessels': ('getVESSEL', 'getVESSELStructure'),
        'iecsDmsShipPictureIn': ('selectShipPictureDTOByVslCnName',),
        'tos': ('getAnalysisOperationYearPlanComMessage', 'getOperationDayNightMessage'),
    }.items()
    for name in methods
}

# The equipment management pages use read-only JSON POST queries on the
# monitor gateway. Keep these separate from the OAuth task GET routes.
DEVICE_PAGES = {
    'vehicle': ('/monitor/iecsYardTrucks/selectIecsYardTrucksPage', 'trkTrkno', 'trkType'),
    'qc': ('/monitor/iecsYardCranes/selectIecsYardCranesPage', 'gcnGcraneno', 'gcnCraneType'),
    'rtg': ('/monitor/iecsYardMachines/selectIecsYardMachinesPage', 'ymcMchno', 'ymcMachineType'),
}


class _MissingCredentials(ValueError):
    pass


class _GatewayFailure(RuntimeError):
    """Only fixed labels and HTTP status codes may reach the scene or log."""
    _LABELS = {
        'oauth': 'IECS OAuth 授权失败',
        'token': 'IECS OAuth 未签发有效令牌',
        'http': 'IECS 业务接口请求失败',
        'business': 'IECS 业务查询失败',
        'size': 'IECS 响应过大',
        'format': 'IECS 返回格式异常',
        'certificate': 'IECS 网关证书加载失败',
    }

    def __init__(self, kind, status=None):
        self.reason = self._LABELS[kind]
        if type(status) is int and 100 <= status <= 599:
            self.reason += f'（HTTP {status}）'
        super().__init__(self.reason)


def query_failure(exc):
    """Describe a failed read without echoing URLs, tokens or server messages."""
    if isinstance(exc, _GatewayFailure):
        return exc.reason
    if isinstance(exc, _MissingCredentials):
        return '缺少 IECS OAuth 客户端凭据'
    if isinstance(exc, ssl.SSLCertVerificationError):
        return 'IECS 网关证书校验失败'
    if isinstance(exc, ssl.SSLError):
        return 'IECS TLS 连接失败'
    if isinstance(exc, TimeoutError):
        return 'IECS 查询超时'
    if isinstance(exc, OSError):
        return 'IECS 网络连接失败'
    if isinstance(exc, http.client.HTTPException):
        return 'IECS HTTP 响应异常'
    if isinstance(exc, (ValueError, TypeError, KeyError)):
        return 'IECS 返回格式异常'
    return 'IECS 查询失败'


class TianjiConnection(http.client.HTTPSConnection):
    """Connect to the documented IP and verify the gateway certificate against its DNS name."""
    def __init__(self):
        self.tls = ssl.SSLContext(ssl.PROTOCOL_TLS_CLIENT)
        try:
            self.tls.load_verify_locations(cafile=str(CERTIFICATE))
        except OSError as exc:
            raise _GatewayFailure('certificate') from exc
        super().__init__(GATEWAY.hostname, GATEWAY.port, timeout=8, context=self.tls)

    def connect(self):
        with socket.create_connection((self.host, self.port), self.timeout) as sock:
            self.sock = self.tls.wrap_socket(sock, server_hostname=TLS_NAME)


def _response(connection, operation):
    response = connection.getresponse()
    if response.status != 200:
        raise _GatewayFailure('oauth' if operation == 'OAuth' else 'http', response.status)
    body = response.read(4 * 1024 * 1024 + 1)
    if len(body) > 4 * 1024 * 1024:
        raise _GatewayFailure('size')
    data = json.loads(body)
    if not isinstance(data, dict):
        raise _GatewayFailure('format')
    return data


def device_roster(kind):
    """Read one full directory, retaining only equipment numbers and type codes."""
    if kind not in DEVICE_PAGES:
        raise ValueError('未知设备类别')
    path, number, category = DEVICE_PAGES[kind]
    result = {}
    # All three production lists currently fit in one page each. The server
    # may enforce a smaller page size. Never assume a short page is complete.
    for page in range(1, 101):
        with closing(TianjiConnection()) as conn:
            conn.request('POST', path, json.dumps(dict(page=page, rows=500)),
                         {'Content-Type':'application/json', 'Accept':'application/json'})
            response = _response(conn, kind)
        data = response.get('resultData')
        if str(response.get('resultCode')) != '200' or not isinstance(data, dict):
            raise RuntimeError('设备清单查询失败')
        rows = data.get('rows')
        total = str(data.get('total'))
        if not isinstance(rows, list) or not total.isdecimal() or int(total) > 2048:
            raise RuntimeError('设备清单分页异常')
        before = len(result)
        for row in rows:
            name = row.get(number) if isinstance(row, dict) else None
            if not isinstance(name, str) or not name.strip():
                raise RuntimeError('设备编号缺失')
            code = row.get(category) if category else None
            result[name.strip()] = str(code) if code is not None else ''
        if len(result) == int(total):
            return result
        if len(result) <= before or len(result) > int(total):
            break
    raise RuntimeError('设备清单数量与总数不一致')


def _access_token(conn, client_id, client_secret, cache):
    """The optional in-memory cache belongs to a single polling worker."""
    now = time.monotonic()
    if cache and cache['client_id'] == client_id and now < cache['expires']:
        return cache['token']
    form = urlencode(dict(grant_type='client_credentials', client_id=client_id,
                          client_secret=client_secret))
    conn.request('POST', '/oauth/oauth/token', form,
                 {'Content-Type': 'application/x-www-form-urlencoded', 'Accept': 'application/json'})
    response = _response(conn, 'OAuth')
    token = response.get('access_token')
    if not isinstance(token, str) or not token or not token.isascii() or not token.isprintable():
        raise _GatewayFailure('token')
    if cache is not None:
        try:
            ttl = int(response.get('expires_in', 0))
        except (TypeError, ValueError, OverflowError):
            ttl = 0
        cache.update(client_id=client_id, token=token, expires=now + min(ttl, 3600) - 30)
    return token


def query_iecs(method, client_id, client_secret, *, _token_cache=None, **params):
    """Return resultData for an allowlisted GET. No redirects or token persistence."""
    if method not in ROUTES:
        raise ValueError('不支持的 IECS 查询')
    if method == 'getCNTR' and not re.fullmatch(r'[A-Za-z0-9_-]{1,16}', params.get('Block', '')):
        raise ValueError('堆场块号格式无效')
    path = ROUTES[method] + ('?' + urlencode(params) if params else '')
    if not client_id or not client_secret or not client_id.strip() or not client_secret.strip():
        raise _MissingCredentials('缺少 IECS OAuth 客户端凭据')
    with closing(TianjiConnection()) as conn:
        token = _access_token(conn, client_id, client_secret, _token_cache)
        try:
            conn.request('GET', path, headers={'Authorization': 'Bearer ' + token, 'Accept': 'application/json'})
            result = _response(conn, method)
            if str(result.get('resultCode')) != '200':
                raise _GatewayFailure('business')
            if 'resultData' not in result:
                raise _GatewayFailure('format')
        except RuntimeError:
            if _token_cache is not None:
                _token_cache.clear()
            raise
        return result['resultData']


def get_quay_crane_tasks(mach_no, client_id, client_secret):
    if not re.fullmatch(r'[A-Za-z0-9_-]{1,32}', mach_no):
        raise ValueError('岸桥编号格式无效')
    rows = query_iecs('getQuayCraneTask', client_id, client_secret, machNo=mach_no)
    if not isinstance(rows, list) or any(not isinstance(r, dict) or r.get('machNo') != mach_no for r in rows):
        raise RuntimeError('任务返回的岸桥编号与查询不一致')
    return rows


def get_yard_containers(block, client_id, client_secret, *, _token_cache=None):
    rows = query_iecs('getCNTR', client_id, client_secret, Block=block, _token_cache=_token_cache)
    if not isinstance(rows, list):
        raise RuntimeError('箱位列表无效')
    for row in rows:
        if not isinstance(row, dict) or row.get('block') != block:
            raise RuntimeError('箱位所属堆场与查询不一致')
        if not all(re.fullmatch(r'[A-Za-z0-9_-]{1,16}', str(row.get(k, '')).strip())
                   and row.get(k) is not None for k in ('bay', 'row', 'level')):
            raise RuntimeError('箱位坐标无效')
    return rows


def yard_summary(rows):
    """Expose occupied levels only, without box numbers or cargo details."""
    bays = {}
    for r in rows:
        bay, lane, level = (str(r[k]).strip() for k in ('bay', 'row', 'level'))
        bays.setdefault(bay, {}).setdefault(lane, []).append(level)
    return dict(count=len(rows), bays=bays)


def credentials():
    client_id = os.environ.pop('SMARTPORT_IECS_CLIENT_ID', '') or getpass.getpass('IECS client ID: ')
    secret = os.environ.pop('SMARTPORT_IECS_CLIENT_SECRET', '') or getpass.getpass('IECS client secret: ')
    return client_id, secret


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    group = parser.add_mutually_exclusive_group(required=True)
    group.add_argument('mach_no', nargs='?', help='岸桥生产编号')
    group.add_argument('--block', help='堆场块号')
    group.add_argument('--method', choices=sorted(ROUTES))
    parser.add_argument('--param', action='append', default=[], metavar='KEY=VALUE')
    args = parser.parse_args()
    if args.param and (not args.method or any('=' not in v for v in args.param)):
        parser.error('请使用 --method 方法名 --param 参数名=值')
    auth = credentials()
    try:
        if args.block:
            rows = get_yard_containers(args.block, *auth)
            print(f'{args.block} · {len(rows)} 个箱 · {len(yard_summary(rows)["bays"])} 个有箱贝位')
        elif args.method:
            data = query_iecs(args.method, *auth, **dict(v.split('=', 1) for v in args.param))
            print(args.method, len(data) if isinstance(data, list) else type(data).__name__)
        else:
            rows = get_quay_crane_tasks(args.mach_no, *auth)
            print(f'{GATEWAY.geturl()} · 岸桥 {args.mach_no} · {len(rows)} 条任务')
    except (OSError, http.client.HTTPException, RuntimeError, ValueError) as exc:
        parser.exit(1, f'查询失败 · {query_failure(exc)}\n')


if __name__ == '__main__':
    main()
