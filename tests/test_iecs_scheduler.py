"""Exercise fleet scheduling through independent localhost edge listeners."""

from collections import Counter
from contextlib import ExitStack
import json
from pathlib import Path
import sys
import time
from urllib.request import Request

import pytest


sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'services'))

from iecs_edge_device import EdgeDevice, device_kind, load_fleet_config
from iecs_device_service import direct_opener
from iecs_scheduler import Scheduler


@pytest.fixture
def fleet():
    _, configured, scene, scene_devices = load_fleet_config()
    ports = dict.fromkeys(configured, 0)
    with ExitStack() as services:
        scheduler = Scheduler(0, ports, log=lambda _: None, scene=scene, scene_devices=scene_devices)
        services.callback(scheduler.close)
        devices = {}
        for name in configured:
            edge = EdgeDevice(name, 0, iecs_port=scheduler.transport.port, log=lambda _: None)
            services.callback(edge.close)
            devices[name] = edge
            ports[name] = edge.port
        assert len({scheduler.transport.port, *ports.values()}) == 16
        yield scheduler, devices


def wait_for_orders(scheduler, devices, ids):
    deadline = time.monotonic() + 20
    most_running = 0
    while time.monotonic() < deadline:
        for device in devices.values():
            device.tick()
        scheduler.tick()
        orders = {order['id']: order for order in scheduler.snapshot()['orders'] if order['id'] in ids}
        most_running = max(most_running, sum(order['status'] == 'running' for order in orders.values()))
        assert all(order['status'] != 'failed' for order in orders.values()), orders
        if orders.keys() == ids and all(order['status'] == 'completed' for order in orders.values()):
            return orders, most_running
        time.sleep(.005)
    pytest.fail(f'卸船模拟超时：{scheduler.snapshot()}')


def test_config_has_15_unique_fleet_ports():
    iecs_port, devices, scene, scene_devices = load_fleet_config()
    assert Counter(map(device_kind, devices)) == {'QC': 5, 'RTG': 5, 'AIV': 5}
    assert len({iecs_port, *devices.values()}) == 16
    assert scene == 'waisi.usda'
    assert scene_devices.keys() == devices.keys()
    assert len(set(scene_devices.values())) == 15


def test_five_orders_run_in_parallel_and_reuse_the_same_devices(fleet):
    scheduler, devices = fleet
    origin = f'http://127.0.0.1:{scheduler.transport.port}'
    opener = direct_opener()
    payloads = [
        {'container': f'TWIN{index:07d}', 'source': f'SHIP-{index:02d}', 'target': f'YARD-{index:02d}'}
        for index in range(1, 6)
    ]
    request = Request(origin + '/orders', data=json.dumps(payloads[0]).encode(),
                      headers={'Content-Type': 'application/json'}, method='POST')
    with opener.open(request, timeout=3) as reply:
        assert reply.status == 202
        response = json.load(reply)
    assert response['success'] is True
    submitted = {scheduler.submit(payload) for payload in payloads[1:]}
    submitted.add(response['id'])
    assert len(submitted) == 5
    orders, most_running = wait_for_orders(scheduler, devices, submitted)
    assert most_running == 5
    assert {order['target'] for order in orders.values()} == {f'YARD-{index:02d}' for index in range(1, 6)}
    assert all(order['location'] == order['target'] for order in orders.values())
    assigned = Counter(name for order in orders.values() for name in order['devices'].values())
    assert assigned == Counter(devices.keys())
    with opener.open(origin + '/orders', timeout=3) as reply:
        visible = json.load(reply)['orders']
        assert {order['id'] for order in visible} == submitted
        assert all(order['status'] == 'completed' for order in visible)
    with opener.open(origin + '/devices', timeout=3) as reply:
        listed = json.load(reply)['devices']
        assert {device['name']: device['scene_device'] for device in listed} == scheduler.scene_devices

    pids_by_kind = {'QC': (114, 116), 'RTG': (211, 213), 'AIV': (412, 417)}
    for device in devices.values():
        assert device.phase == 'done'
        issue_pid, result_pid = pids_by_kind[device.kind]
        received = device.transport.traffic.read(direction='received')
        sent = device.transport.traffic.read(direction='sent')
        assert any(item['pid'] == issue_pid and item['status'] == 200 for item in received)
        assert any(item['pid'] == result_pid and item['status'] == 200 for item in sent)

    selected = next(iter(orders.values()))['devices']
    scene_selected = {kind: scheduler.scene_devices[name] for kind, name in selected.items()}
    next_order = scheduler.submit({
        'container': 'TWIN0000006',
        'source': 'SHIP-06',
        'target': 'YARD-06',
        'qc': scene_selected['QC'],
        'rtg': scene_selected['RTG'],
        'vehicle': scene_selected['AIV'],
    })
    reused, _ = wait_for_orders(scheduler, devices, {next_order})
    assert reused[next_order]['devices'] == selected
    assert reused[next_order]['scene_devices'] == scene_selected
    assert reused[next_order]['location'] == 'YARD-06'
    assert all(devices[name].phase == 'done' for name in selected.values())


def test_scheduler_rejects_unknown_or_wrong_type_device_pins(fleet):
    scheduler, _ = fleet
    payload = {'container': 'TWIN0000001', 'source': 'SHIP-01', 'target': 'YARD-01'}
    with pytest.raises(ValueError):
        scheduler.submit(dict(payload, qc='STS99'))
    with pytest.raises(ValueError):
        scheduler.submit(dict(payload, rtg='STS01'))
    assert not scheduler.snapshot()['orders']


def test_callback_port_has_only_one_scheduler(fleet):
    scheduler, _ = fleet
    with pytest.raises(OSError):
        duplicate = Scheduler(scheduler.transport.port, scheduler.ports, log=lambda _: None)
        duplicate.close()
