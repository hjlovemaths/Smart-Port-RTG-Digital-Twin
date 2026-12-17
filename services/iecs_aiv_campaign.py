"""Track a 1,000-order replay. Only finished and acknowledged work counts."""

from collections import Counter
import json
from pathlib import Path
from uuid import uuid4

from iecs_aiv_scale_orders import TOTAL_ORDERS, WAVE_COUNT, WAVE_SIZE, scale_manifest
from iecs_edge_orders import DEFAULT_WORKERS


class AivCampaign:
    def __init__(self):
        self.id = uuid4().hex
        self.status = 'waiting'
        self.error = ''
        self.stop_requested = False
        self.runs = []
        self.current = None
        self.completed = self.failed = self.peak = 0
        self.by_vehicle = Counter()
        self.by_flow = Counter()
        self.directory = Path(__file__).resolve().parents[1] / 'outputs/iecs/aiv_96' / self.id

    def next_manifest(self):
        if self.status not in ('waiting', 'running') or self.current or self.stop_requested:
            raise ValueError('当前测试无法再派发下一轮')
        return scale_manifest(len(self.runs))

    def started(self, run):
        self.current = run
        self.status = 'running'

    def finish_wave(self, report, *, returned):
        if not self.current or report['run_id'] != self.current:
            raise ValueError('回执批次与当前 AIV 测试不符')
        self.current = None
        done = [job for job in report['orders'] if job['status'] == 'completed']
        self.by_vehicle.update(job['vehicle'] for job in done)
        self.by_flow.update(job['flow'] for job in done)
        self.completed += len(done)
        self.failed += report['failed']
        self.peak = max(self.peak, report['peak_concurrent'])
        self.runs.append(report['run_id'])
        expected = {(j['id'], j['vehicle'], j['container']) for j in scale_manifest(len(self.runs) - 1)}
        actual = {(j['id'], j['vehicle'], j['container']) for j in done}
        if report['status'] != 'completed' or actual != expected or len(done) != WAVE_SIZE:
            self.status = 'failed'
            self.error = report.get('error') or next((job['error'] for job in report['orders'] if job.get('error')),
                                                      '本轮未收齐 50 单完工回执，后续轮次未派发')
        elif not returned:
            self.status, self.error = 'failed', '车辆位置或箱权未复位，后续轮次未派发'
        elif self.completed == TOTAL_ORDERS:
            self.status = 'completed'
        elif self.stop_requested:
            self.status = 'stopped'

    def snapshot(self, batch):
        live = batch if self.current and self.current == batch.get('run_id') else {}
        return dict(id=self.id, status=self.status, error=self.error, stop_requested=self.stop_requested,
                    wave=min(len(self.runs) + int(bool(self.current)), WAVE_COUNT), waves=WAVE_COUNT,
                    wave_size=WAVE_SIZE, concurrent_limit=DEFAULT_WORKERS,
                    total=TOTAL_ORDERS, completed=self.completed + live.get('completed', 0),
                    failed=self.failed + live.get('failed', 0), peak=max(self.peak, live.get('peak_concurrent', 0)))

    def save(self):
        data = dict(self.snapshot({}), runs=self.runs, by_vehicle=self.by_vehicle, by_flow=self.by_flow)
        self.directory.mkdir(parents=True, exist_ok=True)
        (self.directory / 'summary.json').write_text(json.dumps(data, ensure_ascii=False, indent=2), encoding='utf-8')
