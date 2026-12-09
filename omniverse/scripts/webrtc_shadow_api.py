"""Admin and machine ingress routes for the port shadow databases."""
import asyncio
import json
import re
from sqlite3 import Error as DatabaseError

from starlette.exceptions import HTTPException
from starlette.requests import Request
from starlette.responses import HTMLResponse, JSONResponse
from starlette.routing import Route

from port_shadow import MODES, PortShadowStore
from webrtc_device_store import DeviceStore
from webrtc_shadow_page import SHADOW_PAGE


PREFIX = '/api/admin/shadows'
SYNC_LIMIT = 2 * 1024 * 1024


def _admin(request):
    if (request.scope.get('smartport_session') or {}).get('role') != 'admin':
        raise HTTPException(403, '仅管理员可查看影子系统')


def install_shadow_routes(app, project_root):
    stores = {mode: PortShadowStore(project_root, mode) for mode in MODES}
    register = DeviceStore(project_root / '.cache' / 'webrtc-auth' / 'devices.sqlite3')

    async def shadow_page(request: Request):
        _admin(request)
        return HTMLResponse(SHADOW_PAGE, headers={'Cache-Control': 'private, no-store'})

    def snapshot(mode, yard):
        data = stores[mode].snapshot(yard)
        devices = {item['id']: item for item in data['devices']}
        for profile in register.list_devices():
            reported = devices.get(profile['number'])
            key = profile['scene_id'] or (profile['number'] if reported and reported.get('category') in (
                None, profile['category']) else profile['id'])
            if key in devices:
                item = devices[key]
                if item.get('category') and item['category'] != profile['category']:
                    continue
                item.update(name=profile['name'] or profile['number'], category=profile['category'])
                if profile['vehicle_type']:
                    item['vehicle_type'] = profile['vehicle_type']
            else:
                devices[key] = dict(id=key, name=profile['name'] or profile['number'], category=profile['category'],
                                    vehicle_type=profile['vehicle_type'])
        data['devices'] = list(devices.values())
        return data

    async def shadow_snapshot(request: Request):
        _admin(request)
        mode = request.path_params['mode'].replace('-', '_')
        if mode not in stores:
            raise HTTPException(404, '未知的影子系统')
        yard = request.query_params.get('yard', '').strip().upper()
        if yard and not re.fullmatch(r'[A-Z0-9_.-]{1,40}', yard):
            raise HTTPException(400, '无效的箱区编号')
        try:
            state = await asyncio.to_thread(snapshot, mode, yard or None)
        except (OSError, DatabaseError):
            raise HTTPException(503, '影子系统暂不可读') from None
        return JSONResponse(state, headers={'Cache-Control': 'private, no-store'})

    async def digital_twin_sync(request: Request):
        if not request.scope.get('smartport_shadow_machine'):
            _admin(request)
        size = 0
        chunks = []
        async for chunk in request.stream():
            size += len(chunk)
            if size > SYNC_LIMIT:
                raise HTTPException(413, '同步报文过长')
            chunks.append(chunk)
        try:
            payload = json.loads(b''.join(chunks))
        except (UnicodeDecodeError, ValueError, RecursionError):
            raise HTTPException(400, '同步报文必须是 JSON') from None
        try:
            result = await asyncio.to_thread(stores['digital_twin'].apply_event, payload)
        except (OSError, DatabaseError):
            raise HTTPException(503, '数字孪生影子暂不可写') from None
        except (ValueError, OverflowError, RecursionError) as error:
            raise HTTPException(400, str(error)) from None
        return JSONResponse(result, headers={'Cache-Control': 'private, no-store'})

    app.router.routes[:0] = [Route('/shadows', shadow_page, methods=['GET']),
                            Route(PREFIX + '/digital-twin/sync', digital_twin_sync, methods=['POST']),
                            Route(PREFIX + '/{mode}', shadow_snapshot, methods=['GET'])]
