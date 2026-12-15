"""HTTP adapter for the local Sim2Real PhysX solver."""

import asyncio
import json
from starlette.responses import JSONResponse

from sim2real_physx_process import Sim2RealError, available, isaac_root, solve
from sim2real_physx_worker import DEFAULTS, read_parameters


LEGACY_FIELDS = DEFAULTS.keys() - {'gustMps', 'sensorDelayMs', 'trolleyAccelMps2'}


async def read_settings(request):
    body = bytearray()
    async for chunk in request.stream():
        if len(body) + len(chunk) > 4096:
            raise Sim2RealError('仿真参数过长。', 413)
        body.extend(chunk)
    try:
        settings = json.loads(body)
    except (ValueError, UnicodeError) as error:
        raise Sim2RealError('仿真参数须为 JSON。', 400) from error
    if not isinstance(settings, dict) or not LEGACY_FIELDS <= settings.keys() <= DEFAULTS.keys():
        raise Sim2RealError('请填写完整的仿真参数。', 400)
    for name, (_, minimum, maximum) in DEFAULTS.items():
        value = settings.get(name, DEFAULTS[name][0])
        if type(value) not in (float, int) or not minimum <= value <= maximum:
            raise Sim2RealError(f'{name} 的有效范围为 {minimum}–{maximum}。', 400)
    return read_parameters(settings)


async def handle(request):
    install = isaac_root()
    if request.method in ('GET', 'HEAD'):
        return JSONResponse({'available': available(install)})
    if request.method != 'POST':
        return JSONResponse({}, 405, headers={'Allow': 'GET, HEAD, POST'})
    if not available(install):
        return JSONResponse({'detail': '本机 Isaac Sim 运行环境未就绪。'}, 503)
    try:
        settings = await read_settings(request)
        return JSONResponse(await asyncio.to_thread(solve, install, settings))
    except Sim2RealError as error:
        return JSONResponse({'detail': str(error)}, error.status)
