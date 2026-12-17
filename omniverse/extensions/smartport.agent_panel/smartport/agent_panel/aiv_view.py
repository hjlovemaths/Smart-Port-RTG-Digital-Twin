"""Kit main-thread bridge for IECS. The shared viewport owns the ground layers."""
import logging
import math
from .viewport_navigation import CAMERA_PATH

LAYERS = frozenset(('granted', 'plan', 'pending', 'conflict', 'detour', 'topology', 'prediction'))


def _vehicles(runtime):
    if not getattr(runtime, 'protocol_jobs', False) or runtime.closed or runtime.setup is not None:
        return {}
    return {key: runtime.scene.paths[key] for key, profile in runtime.fleet.registry_devices.items()
            if profile.get('vehicle_type') == 'aiv' and key in runtime.scene.paths}


def hit_aiv(runtime, path, world_position=None):
    ground = getattr(runtime, 'guidance', None)
    if ground and ground.timers:
        vehicle = ground.pick(path, world_position)
        if vehicle:
            return vehicle
    for key, root in _vehicles(runtime).items():
        if path == root or path.startswith(root + '/'):
            return key
    return None


def aiv_request(runtime, viewport, navigation, owner, action, payload):
    paths = _vehicles(runtime)
    if not paths:
        raise ValueError('正在等待场景中的 AIV 上线')
    vehicle = payload.get('vehicle', '')
    op = payload.get('action')
    needs_vehicle = action != 'aiv-view' and op != 'guidance'
    if not isinstance(vehicle, str) or ((vehicle or needs_vehicle) and vehicle not in paths):
        raise ValueError('所选 AIV 不在本次调度中')
    following = next((key for key, path in paths.items() if path == navigation.focus_path
                      and str(viewport.camera_path) == CAMERA_PATH and navigation.stage is runtime.stage), '')
    if action == 'aiv-view':
        names = payload.get('layers', '')
        if not isinstance(names, str) or len(names) > 100:
            raise ValueError('路径图层参数无效')
        layers = set(filter(None, names.split(',')))
        if layers - LAYERS:
            raise ValueError('未知的路径图层')
        if runtime.inspector_error:
            raise ValueError('AIV 状态暂不可用')
        display = runtime.ground_display()
        ground = display.state()
        data = runtime.inspector.snapshot(selected=ground['vehicle'], layers=ground['layers'])
        if ground.get('preview'):
            display.apply_preview(data['layers'])
        batch = runtime.external.snapshot().get('job_batch') or {}
        return dict(data, ground=ground, following=following,
                    run_id=batch.get('run_id'), paused=runtime.paused, speed=runtime.speed)
    if op == 'guidance':
        ground = runtime.ground_display()
        ground.configure(vehicle, payload.get('layers'), payload.get('timers'), payload.get('transparency'))
        runtime.auto_follow = False
        return ground.state()
    if op == 'follow':
        if owner:
            owner.pause_transfer_camera('manual')
            owner.follow = owner.follow_viewport = None
        navigation.track_aiv(runtime.stage, viewport, paths[vehicle], runtime.scene.trucks.deck(vehicle))
        return {'following': vehicle}
    if op == 'release':
        if following == vehicle:
            navigation.release_aiv(paths[vehicle])
        return {'following': ''}
    if op == 'replan':
        if not runtime.aiv_only or not runtime.local_dispatch or runtime.campaign.status != 'running':
            raise ValueError('请在 96 台测试运行期间选择有任务的 AIV')
        if not payload.get('run_id') or runtime.local_dispatch.run_id != payload['run_id']:
            raise ValueError('作业轮次已变更，请重新选择当前任务')
        from waisi_aiv_replan import request_replan
        return {'message': request_replan(runtime, vehicle)}
    raise ValueError('未知的 AIV 查看操作')


def update_ground_display(runtime, navigation, owner):
    """Draw after camera navigation, including when the browser is not polling."""
    if not getattr(runtime, 'protocol_jobs', False) or runtime.closed or runtime.setup is not None:
        return
    ground = runtime.ground_display()
    try:
        stage, viewport = navigation._context()
        if runtime.inspector_error or runtime.layout_work or runtime.last_error:
            ground.hide()
            return
        if ground.preview is not None and (runtime.fleet.owner or runtime.local_dispatch):
            ground.preview = None
        if runtime.auto_follow:
            for key in sorted(runtime.scene.traffic.moving):
                track = runtime.inspector.tracks.get(key)
                if not track or track.speed < .4 or track.distance < 2.:
                    continue
                actor = runtime.scene.trucks.vehicles[key]
                aiv_request(runtime, viewport, navigation, owner, 'aiv-control',
                            dict(vehicle=key, action='follow'))
                # Initial rear-quarter view. Subsequent orbit and zoom are manual.
                navigation.yaw = math.degrees(actor['heading']) - 73.
                navigation.pitch, navigation.distance = 27., 32.
                navigation.home = navigation.yaw, navigation.pitch, navigation.distance
                navigation._write()
                ground.configure(key)
                runtime.auto_follow = False
                print(f'[IECS] AIV guidance following {key}', flush=True)
                break
        ground.tick(runtime.inspector, viewport)
        ground.error = ''
    except Exception as exc:
        if not ground.error:
            logging.getLogger(__name__).exception('AIV ground display unavailable')
        ground.error = str(exc)
