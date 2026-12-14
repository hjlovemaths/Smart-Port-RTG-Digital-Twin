"""Five local IECS links driving one surveyed Waisi stage and traffic plan."""

from contextlib import ExitStack
from dataclasses import replace
from ipaddress import IPv4Address
from pathlib import Path
from types import SimpleNamespace
from urllib.parse import urlsplit

from iecs_edge_device import load_fleet_config
from iecs_external_http import TELEMETRY
from waigaoqiao_iecs_external import SurveyExternalDispatch, SurveyExternalRuntime
from waigaoqiao_iecs_fleet_batch import SurveyFleetBatch


class FleetOrderDispatch(SurveyExternalDispatch):
    def __init__(self, runtime, config, guard, store, group, *, primary):
        self.primary = primary
        super().__init__(runtime, config, guard, store, batch=group)

    def snapshot(self):
        return {**super().snapshot(), 'scene_ship_path': self.sources[self.sample['ship_slot']]}

    def health(self):
        with self.runtime.snapshot_lock:
            state = self.runtime.cached.get('external', {})
            fleet = state.get('fleet', ())
            group = next((row for row in fleet if row['qc'] == self.config.qc), None)
            if group is None:
                return {'ready': False}
            if self.primary:
                return {**group, 'fleet': fleet, 'batch_status': state['status']}
            return group


class FleetTraffic:
    def __init__(self, dispatches):
        self.logs = [dispatch.transport.traffic for dispatch in dispatches]

    def read(self, message_id='', direction='', telemetry=False):
        if message_id:
            return next((entry for log in self.logs if (entry := log.read(message_id))), None)
        records = [entry for log in self.logs for entry in log.read(direction=direction, telemetry=telemetry)]
        records.sort(key=lambda entry: entry['time'], reverse=True)
        business = [entry for entry in records if entry['pid'] not in TELEMETRY][:100]
        if not telemetry:
            return business
        heartbeat = [entry for entry in records if entry['pid'] in TELEMETRY][:30]
        return sorted(business + heartbeat, key=lambda entry: entry['time'], reverse=True)


class FleetExternalLink:
    def __init__(self, runtime, config, guard, store):
        self.links = []
        self._fault = ''
        with ExitStack() as cleanup:
            for index, group in enumerate(runtime.batch.groups.values(), start=1):
                # The default Twin entry point advertises all five links. The other
                # four bind ephemeral loopback ports, leaving the configured edges free.
                endpoint = replace(config, port=config.port if index == 1 else 0, qc=group.crane,
                                   rtg=group.yard_key, vehicle=group.vehicle_id, truck_number=index)
                link = FleetOrderDispatch(runtime, endpoint, guard, store, group, primary=index == 1)
                self.links.append(link)
                cleanup.callback(link.close)
            self.config = self.links[0].config
            self.transport = SimpleNamespace(port=self.links[0].transport.port,
                                             traffic=FleetTraffic(self.links))
            self.cleanup = cleanup.pop_all()

    @property
    def fault(self):
        return self._fault or next((f'{link.config.qc} · {link.fault}' for link in self.links if link.fault), '')

    def snapshot(self):
        fleet = [{'ready': True, **link.snapshot()} for link in self.links]
        completed = sum(row['status'] == 'completed' for row in fleet)
        running = sum(row['status'] == 'running' for row in fleet)
        queued = sum(row['status'] == 'queued' for row in fleet)
        if completed == len(fleet):
            status = 'completed'
        elif running or completed:
            status = 'running'
        elif queued:
            status = 'queued'
        else:
            status = 'waiting'
        phase = f'五单联动 · 执行中 {running} · 已完成 {completed}/{len(fleet)}'
        return {**fleet[0], 'fleet': fleet, 'status': status, 'phase': phase, 'fault': self.fault}

    def fail(self, message):
        if not self._fault:
            self._fault = message
        for link in self.links:
            if not link.order or link.order['status'] != 'completed':
                link.fail(self._fault)

    def poll(self):
        for link in self.links:
            link.poll()
        if fault := self.fault:
            self.fail(fault)

    def observe(self):
        for link in self.links:
            link.observe()
        if fault := self.fault:
            self.fail(fault)

    def close(self):
        self.cleanup.close()


class SurveyFleetExternalRuntime(SurveyExternalRuntime):
    def open_link(self, config, crane, guard, store):
        loopback = (config.bind, config.peer, urlsplit(config.callback).hostname)
        if any(not IPv4Address(host).is_loopback for host in loopback):
            raise ValueError('五单三维联动须使用本机设备入口、对端与回调地址')
        _, _, scene, devices = load_fleet_config()
        if not scene or Path(self.stage.GetRootLayer().realPath).name.casefold() != scene.casefold():
            raise ValueError(f'请打开五单联动配置的 {scene or "waisi.usda"} 场景')
        indices = range(1, 6)
        expected = {f'{family}{i:02d}' for family in ('STS', 'RTG', 'AIV') for i in indices}
        if devices.keys() != expected:
            raise ValueError('五单联动须配置五组岸桥、场桥和集卡')
        groups = {devices[f'STS{i:02d}']: (devices[f'RTG{i:02d}'], devices[f'AIV{i:02d}']) for i in indices}
        self.batch = SurveyFleetBatch(self, groups)
        self.vehicles = self.batch.vehicles
        self.containers = self.batch.cargo
        self.external = FleetExternalLink(self, config, guard, store)
        self.speed = 10
        self.scene_report = dict(ok=True, errors=[], scenario='五组岸桥、集卡、场桥 · 40 尺卸船入堆')
