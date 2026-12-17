"""Cache-independent IECS entry point. Reopening does not reset active tasks."""
import builtins
import importlib.util
import sys
from pathlib import Path

PROJECT=Path(__file__).resolve().parents[2]


def survey_fleet_available(stage):
    if stage is None or not hasattr(stage, 'GetRootLayer'):
        return False
    layer = stage.GetRootLayer()
    return bool(layer and Path(layer.realPath).name.casefold() == 'waisi.usda'
                and stage.GetPrimAtPath('/World/PortMapData'))


def _add_services_path():
    service_dir = str(PROJECT / 'services')
    if service_dir not in sys.path:
        sys.path.insert(0, service_dir)


def survey_fleet_cranes():
    _add_services_path()
    from iecs_edge_device import device_kind, load_fleet_config

    _, _, _, bindings = load_fleet_config()
    return tuple(scene_id for alias, scene_id in bindings.items() if device_kind(alias) == 'QC')


def _launch_survey_fleet(stage, restart, *, subscribe, db_path, config, guard, shadow_store):
    from waigaoqiao_iecs_fleet import SurveyFleetExternalRuntime

    if config is None:
        raise ValueError('五单接入需要本机 IECS 地址配置')
    old = getattr(builtins, '_iecs_runtime', None)
    if old and not old.closed:
        if not restart:
            if old.stage == stage and old.external and old.external.snapshot().get('fleet'):
                return old
            raise ValueError('请先关闭当前 IECS 接入')
        if any(order['status'] != 'completed' for order in old.engine.orders.values()):
            raise ValueError('请先完成或复位当前模拟任务')
        old.close()
    runtime = SurveyFleetExternalRuntime(stage, subscribe=subscribe, db_path=db_path, config=config,
                                         guard=guard, shadow_store=shadow_store)
    builtins._iecs_runtime = runtime
    return runtime


def _launch_survey_edge_fleet(stage, restart, options, *, jobs=False, aiv_only=False):
    from waigaoqiao_iecs_edge_fleet import SurveyEdgeFleetRuntime
    runtime_type = SurveyEdgeFleetRuntime
    if jobs:
        from waigaoqiao_iecs_edge_jobs import SurveyEdgeJobRuntime
        runtime_type = SurveyEdgeJobRuntime

    old = getattr(builtins, '_iecs_runtime', None)
    if old and not old.closed:
        if (old.stage == stage and isinstance(old, runtime_type)
                and getattr(old, 'protocol_jobs', False) == jobs
                and getattr(old, 'aiv_only', False) == aiv_only):
            return old
        if old.external or not restart or old.stage != stage:
            raise ValueError('请先关闭当前 IECS 接入')
        if any(order['status'] != 'completed' for order in old.engine.orders.values()):
            raise ValueError('请先完成或复位当前模拟任务')
        old.close()
    extra = {'aiv_only': True} if aiv_only else {}
    runtime = runtime_type(stage, subscribe=options.get('subscribe', True), guard=options.get('external_guard'), **extra)
    builtins._iecs_runtime = runtime
    return runtime


def launch(restart=False,stage=None,**runtime_options):
    if stage is None:
        import omni.usd
        stage = omni.usd.get_context().get_stage()
    if not stage:
        raise ValueError('Open smart_port.usda before launching IECS.')
    from waigaoqiao_iecs_runtime import survey_layout
    fleet = runtime_options.pop('fleet', False)
    edge_fleet = runtime_options.pop('edge_fleet', False)
    edge_jobs = runtime_options.pop('edge_jobs', False)
    aiv_only = runtime_options.pop('aiv_scale', False)
    if aiv_only and edge_jobs:
        raise ValueError('请在 76 台混编和 96 台 AIV 测试中选择一种')
    edge_jobs = edge_jobs or aiv_only
    old = getattr(builtins, '_iecs_runtime', None)
    if old and not old.closed and getattr(old, 'aiv', None) and (restart or fleet or edge_fleet or edge_jobs):
        raise ValueError('请先复位 AIV 动态调度')
    if edge_fleet or edge_jobs:
        if not (survey_layout(stage) and survey_fleet_available(stage)):
            raise ValueError('边缘联测需要打开本机 waisi.usda 场景')
        if (fleet or (edge_fleet and edge_jobs) or runtime_options.get('edge')
                or runtime_options.get('edge_config') or runtime_options.get('external_config')):
            raise ValueError('边缘联测使用独立的本机设备配置，请选择一种接入模式')
        _add_services_path()
        return _launch_survey_edge_fleet(stage, restart, runtime_options, jobs=edge_jobs, aiv_only=aiv_only)
    if fleet and not (survey_layout(stage) and survey_fleet_available(stage)):
        raise ValueError('五单接入需要打开已标定的本机 waisi.usda 场景')
    if survey_layout(stage):
        if any(runtime_options.get(key) for key in ('edge', 'edge_config')):
            raise ValueError('外高桥 Kit 支持 IECS 下发数字孪生任务，边缘设备控制需现场配置。')
        if stage.GetPrimAtPath('/World/PortMapData'):
            from waigaoqiao_iecs_runtime import launch_simulation
            _add_services_path()
            start = _launch_survey_fleet if fleet else launch_simulation
            return start(stage, restart=restart, subscribe=runtime_options.get('subscribe',True),
                         db_path=runtime_options.get('db_path'), config=runtime_options.get('external_config'),
                         guard=runtime_options.get('external_guard'), shadow_store=runtime_options.get('shadow_store'))
        raise ValueError('请打开 Waigaoqiao_Kit.usda 以运行 1C46 交接仿真。')
    world = stage.GetPrimAtPath('/World')
    layout = world.GetAttribute('smartPort:operatingLayout') if world else None
    if layout and layout.Get() == 'site_visual':
        raise ValueError('外四港 USD 已布置设备。IECS 需要先标定外四港的作业路线和交接位置。')
    old=getattr(builtins,'_iecs_runtime',None)
    if old and not old.closed and not restart:
        if stage!=old.stage:
            raise ValueError('IECS belongs to another stage; use restart=True explicitly.')
        if old.window:old.window.visible=True
        return old
    if old and not old.closed:old.close()
    for folder in (PROJECT/'services',PROJECT/'omniverse/scripts'):
        if str(folder) not in sys.path:sys.path.insert(0,str(folder))
    for name,folder in (('iecs_geometry','services'),('iecs_collision','services'),('iecs_inventory','services'),('iecs_core','services'),
                        ('iecs_external_http','services'),('iecs_edge_device','services'),
                        ('iecs_aiv','omniverse/scripts'),('iecs_edge_dispatch','omniverse/scripts'),
                        ('iecs_external','omniverse/scripts'),
                        ('iecs_scene_checks','omniverse/scripts'),
                        ('iecs_quay_clearance','omniverse/scripts'),
                        ('rtg_transfer_motion','omniverse/scripts'),('iecs_port','omniverse/scripts'),
                        ('iecs_ship_pickup','omniverse/scripts'),('iecs_runtime','omniverse/scripts')):
        previous=sys.modules.get(name)
        spec=importlib.util.spec_from_file_location(name,PROJECT/folder/(name+'.py'))
        module=importlib.util.module_from_spec(spec);sys.modules[name]=module
        try:spec.loader.exec_module(module)
        except Exception:
            if previous is None:sys.modules.pop(name,None)
            else:sys.modules[name]=previous
            raise
    runtime=sys.modules['iecs_runtime'].Runtime(stage,**runtime_options)
    builtins._iecs_runtime=runtime
    if runtime.window:runtime.render_ui()
    return runtime
