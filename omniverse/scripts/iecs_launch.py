"""Cache-independent IECS entry point. Reopening does not reset active tasks."""
import builtins
import importlib.util
import sys
from pathlib import Path

PROJECT=Path(__file__).resolve().parents[2]


def launch(restart=False,stage=None,**runtime_options):
    if stage is None:
        import omni.usd
        stage = omni.usd.get_context().get_stage()
    if not stage:
        raise ValueError('Open smart_port.usda before launching IECS.')
    from waigaoqiao_iecs_runtime import survey_layout
    if survey_layout(stage):
        if any(runtime_options.get(key) for key in ('edge', 'edge_config')):
            raise ValueError('外高桥 Kit 支持 IECS 下发数字孪生任务，边缘设备控制需现场配置。')
        if stage.GetPrimAtPath('/World/PortMapData'):
            from waigaoqiao_iecs_runtime import launch_simulation
            service_dir = str(PROJECT / 'services')
            if service_dir not in sys.path:
                sys.path.insert(0, service_dir)
            return launch_simulation(stage, restart=restart, subscribe=runtime_options.get('subscribe',True),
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
