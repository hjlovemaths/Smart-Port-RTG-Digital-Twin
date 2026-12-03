"""Run the workbench as IECS against equipment that owns its own state."""

import sys
import time
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch

import pytest


ROOT = Path(__file__).resolve().parents[1]
sys.path[:0] = [str(ROOT / folder) for folder in (
    'services', 'omniverse/scripts', 'omniverse/extensions/smartport.agent_panel',
)]


def test_iecs_dispatches_to_independent_devices():
    Usd = pytest.importorskip('pxr.Usd')
    from iecs_edge_device import EdgeDevice
    from iecs_runtime import Runtime
    from smartport.agent_panel.project_interfaces import external_iecs

    stage = Usd.Stage.Open(str(ROOT / 'omniverse/scenes/smart_port.usda'))
    names = ('STS01', 'RTG05', 'AIV01', 'RTG06')
    ports = dict.fromkeys(names, 0)
    runtime = Runtime(stage, port=None, with_ui=False, subscribe=False, db_path=':memory:',
                      edge=True, edge_config=(0, ports))
    iecs = runtime.external
    devices = []
    try:
        for name in names:
            device = EdgeDevice(name, 0, iecs_port=iecs.transport.port, log=lambda _: None)
            devices.append(device)
            ports[name] = device.port
        assert len({iecs.transport.port, *ports.values()}) == 5

        runtime.process({'action': 'speed', 'value': 20})
        with patch('smartport.agent_panel.project_interfaces.iecs_runtime', return_value=runtime):
            external_iecs(SimpleNamespace(stage=stage), {'action': 'dispatch_edge'})
        deadline = time.monotonic() + 40
        while time.monotonic() < deadline and not iecs.fault:
            for device in devices:
                device.tick()
            runtime.advance(.1)
            if iecs.snapshot()['status'] == 'completed':
                break
            time.sleep(.003)

        state = iecs.snapshot()
        assert (state['status'], state['fault']) == ('completed', '')
        assert state['location'] == state['yard_slot']
        assert any(event['kind'] == 'target_confirmed' and event['target'] == state['yard_slot']
                   for event in runtime.engine.events)
        assert runtime.engine.vehicles['ITT-001']['position'] == runtime.engine.vehicles['ITT-001']['home']
        assert [device.phase for device in devices] == ['done', 'done', 'done', 'idle']
        assert all(device['online'] for device in state['edge_devices'])
        outbound = {(item['machine'], item['pid']) for item in iecs.transport.traffic.read(direction='sent')}
        inbound = {(item['machine'], item['pid']) for item in iecs.transport.traffic.read(direction='received')}
        assert {('STS01', 114), ('RTG05', 211), ('AIV01', 412)} <= outbound
        assert {('STS01', 116), ('RTG05', 213), ('AIV01', 417)} <= inbound
        assert any(item['machine'] == 'RTG06' and item['pid'] == 215
                   for item in iecs.transport.traffic.read(direction='received', telemetry=True))
        assert any(item['machine'] == 'RTG06' and item['pid'] == 243
                   for item in iecs.transport.traffic.read(direction='sent', telemetry=True))
        for device in devices[:3]:
            assert {item['machine'] for item in device.transport.traffic.read()} == {device.name}
    finally:
        for device in devices:
            device.close()
        runtime.close()
