"""Independent, persistent simulation and digital-twin port state."""
import hashlib
import json
import math
import sqlite3
import time
from contextlib import contextmanager
from pathlib import Path


MODES = ('simulation', 'digital_twin')
PROJECT_ROOT = Path(__file__).resolve().parents[2]


def _encode(value):
    return json.dumps(value, ensure_ascii=False, sort_keys=True, allow_nan=False, separators=(',', ':'))


def _identifier(value):
    if not isinstance(value, str) or not value.strip() or len(value) > 160 or not value.isprintable():
        raise ValueError('影子记录缺少有效的标识')
    return value.strip()


def _finite(value):
    return type(value) in (int, float) and abs(value) <= 1e12 and math.isfinite(value)


def _device(data):
    if not isinstance(data, dict):
        raise ValueError('设备记录必须是对象')
    record = dict(data, id=_identifier(data.get('id')))
    if 'position_m' in record:
        pos = record['position_m']
        if not isinstance(pos, (list, tuple)) or len(pos) != 3 or not all(map(_finite, pos)):
            raise ValueError('设备 position_m 必须是三个有效的米制坐标')
    if 'axes_m' in record:
        axes = record['axes_m']
        if not isinstance(axes, dict) or not axes or not all(map(_finite, axes.values())):
            raise ValueError('设备 axes_m 必须包含有限的米制轴值')
    if not {'position_m', 'axes_m'}.intersection(record):
        raise ValueError('设备记录需要 position_m 或 axes_m')
    return record


def _container(data):
    if not isinstance(data, dict):
        raise ValueError('箱记录必须是对象')
    record = dict(data, id=_identifier(data.get('id')), yard=_identifier(data.get('yard')).upper())
    for field in ('bay', 'row', 'tier'):
        if type(record.get(field)) is not int or not 1 <= record[field] <= 999:
            raise ValueError(f'{field} 必须是正整数')
    if record.get('size_ft') not in (20, 40):
        raise ValueError('箱型必须是 20 或 40 尺')
    if (record['bay'] % 2 == 0) != (record['size_ft'] == 40):
        raise ValueError('20 尺箱使用奇数贝，40 尺箱使用偶数贝')
    number = record.get('container_no', '')
    if number:
        record['container_no'] = _identifier(number)
    return record


class PortShadowStore:
    def __init__(self, project_root=PROJECT_ROOT, mode='simulation'):
        if mode not in MODES:
            raise ValueError('未知的影子系统')
        self.mode = mode
        self.path = Path(project_root) / '.cache' / 'port-shadows' / (mode + '.sqlite3')

    @contextmanager
    def _connection(self, write=False):
        self.path.parent.mkdir(parents=True, exist_ok=True)
        db = sqlite3.connect(self.path, timeout=5)
        try:
            db.executescript('''
                CREATE TABLE IF NOT EXISTS entities (
                    kind TEXT, id TEXT, yard TEXT, data TEXT NOT NULL,
                    PRIMARY KEY(kind,id));
                CREATE INDEX IF NOT EXISTS entities_yard ON entities(kind,yard);
                CREATE TABLE IF NOT EXISTS updates (
                    source TEXT, event_id TEXT, digest TEXT, sequence INTEGER,
                    received REAL, revision INTEGER NOT NULL, PRIMARY KEY(source,event_id));
                CREATE INDEX IF NOT EXISTS updates_sequence ON updates(source,sequence);
                CREATE TABLE IF NOT EXISTS metadata (id INTEGER PRIMARY KEY CHECK(id=1),
                    revision INTEGER NOT NULL, updated REAL NOT NULL);
                INSERT OR IGNORE INTO metadata VALUES(1,0,0);
            ''')
            db.execute('BEGIN IMMEDIATE' if write else 'BEGIN')
            yield db
            db.commit()
        except BaseException:
            db.rollback()
            raise
        finally:
            db.close()

    @staticmethod
    def _revision(db):
        return db.execute('SELECT revision,updated FROM metadata').fetchone()

    @staticmethod
    def _save(db, kind, records, *, keep_existing=False):
        conflict = 'DO NOTHING' if keep_existing else (
            'DO UPDATE SET yard=excluded.yard,data=excluded.data WHERE data<>excluded.data')
        db.executemany('INSERT INTO entities VALUES(?,?,?,?) ON CONFLICT(kind,id) ' + conflict,
            ((kind, record['id'], record.get('yard', ''), _encode(record)) for record in records))

    @staticmethod
    def _delete(db, kind, ids):
        db.executemany('DELETE FROM entities WHERE kind=? AND id=?', ((kind, key) for key in ids))

    def update_scene(self, *, yards=(), devices=(), containers=(), remove_container_ids=(), remove_device_ids=(), seed=False):
        if self.mode == 'digital_twin' and (devices or containers or remove_container_ids or remove_device_ids or seed):
            raise ValueError('数字孪生设备和库存由外部数据更新')
        with self._connection(write=True) as db:
            before = db.total_changes
            self._save(db, 'yard', yards)
            self._delete(db, 'device', remove_device_ids)
            self._save(db, 'device', map(_device, devices), keep_existing=seed)
            if not seed or self._revision(db)[0] == 0:
                self._delete(db, 'container', remove_container_ids)
                self._save(db, 'container', map(_container, containers))
            if db.total_changes != before:
                db.execute('UPDATE metadata SET revision=revision+1, updated=?', (time.time(),))

    def apply_event(self, payload):
        if self.mode != 'digital_twin':
            raise ValueError('外部事件仅可写入数字孪生影子')
        if not isinstance(payload, dict):
            raise ValueError('同步报文必须是对象')
        source, event_id = (_identifier(payload.get(key)) for key in ('source', 'event_id'))
        groups = ('devices', 'containers', 'remove_container_ids')
        if set(payload) - {'source', 'event_id', 'sequence', 'dispatch', *groups}:
            raise ValueError('同步报文包含未知字段')
        for key in groups:
            if key in payload and not isinstance(payload[key], list):
                raise ValueError(f'{key} 必须是数组')
        dispatch = payload.get('dispatch')
        if dispatch is not None and not isinstance(dispatch, dict):
            raise ValueError('dispatch 必须是对象')
        devices = [_device(item) for item in payload.get('devices', ())]
        containers = [_container(item) for item in payload.get('containers', ())]
        removed = [_identifier(item) for item in payload.get('remove_container_ids', ())]
        if not (devices or containers or removed or dispatch):
            raise ValueError('同步报文没有可更新的数据')
        for records in (devices, containers):
            if len({item['id'] for item in records}) != len(records):
                raise ValueError('同步报文包含重复设备或箱标识')
        if set(removed).intersection(item['id'] for item in containers):
            raise ValueError('同一个箱不可同时更新和删除')
        sequence = payload.get('sequence')
        if sequence is not None and (type(sequence) is not int or not 0 <= sequence < 2**63):
            raise ValueError('sequence 必须是非负整数')
        digest = hashlib.sha256(_encode(payload).encode()).hexdigest()
        now = time.time()
        with self._connection(write=True) as db:
            existing = db.execute('SELECT digest,revision FROM updates WHERE source=? AND event_id=?',
                                  (source, event_id)).fetchone()
            if existing:
                if digest != existing[0]:
                    raise ValueError('这个事件编号已用于其他内容')
                return {'revision': existing[1], 'duplicate': True}
            if sequence is not None:
                latest, = db.execute('SELECT MAX(sequence) FROM updates WHERE source=?', (source,)).fetchone()
                if latest is not None and sequence <= latest:
                    raise ValueError('事件序号早于已接收的同步数据')
            if containers:
                layouts = {row[0]: json.loads(row[1]) for row in db.execute("SELECT id,data FROM entities WHERE kind='yard'")}
                for item in containers:
                    yard = layouts.get(item['yard'])
                    if yard is None and layouts:
                        raise ValueError(f"箱位所属堆场 {item['yard']} 不在港区箱区图内")
                    if yard:
                        row_count = yard.get('row_count')
                        bays = yard.get('bays', ())
                        if (row_count and item['row'] > row_count) or (
                                bays and item['bay'] not in {bay['number'] for bay in bays}):
                            raise ValueError(f"贝位或排号超出 {item['yard']} 箱区图范围")
            self._delete(db, 'container', removed)
            self._save(db, 'container', containers)
            if containers:
                self._check_slots(db, {item['yard'] for item in containers})
            for device in devices:
                previous = db.execute("SELECT data FROM entities WHERE kind='device' AND id=?", (device['id'],)).fetchone()
                state = json.loads(previous[0]) if previous else {}
                for coord, frame in (('position_m', 'position_frame'), ('axes_m', 'axes_frame')):
                    if coord in device and frame not in device:
                        device[frame] = device.get('frame') or state.get(frame)
                if 'axes_m' in device and state.get('axes_frame') == device.get('axes_frame'):
                    device['axes_m'] = dict(state.get('axes_m', {}), **device['axes_m'])
                state.update(device)
                self._save(db, 'device', [state])
            if dispatch:
                self._save(db, 'dispatch', [{'id': _encode([source, event_id]), 'receipt': dispatch, 'received': now}])
            revision = self._revision(db)[0] + 1
            db.execute('UPDATE metadata SET revision=?,updated=?', (revision, now))
            db.execute('INSERT INTO updates VALUES(?,?,?,?,?,?)', (source, event_id, digest, sequence, now, revision))
        return {'revision': revision, 'duplicate': False}

    @staticmethod
    def _check_slots(db, yards):
        for yard in yards:
            used = set()
            for data, in db.execute("SELECT data FROM entities WHERE kind='container' AND yard=?", (yard,)):
                item = json.loads(data)
                bay = item['bay']
                slots = (bay - 1, bay + 1) if item['size_ft'] == 40 and bay % 2 == 0 else (bay,)
                for part in slots:
                    slot = (part, item['row'], item['tier'])
                    if slot in used:
                        raise ValueError(f'{yard} 堆场的贝位 {part} 存在重叠库存')
                    used.add(slot)

    def snapshot(self, yard=None):
        with self._connection() as db:
            revision, updated_at = self._revision(db)
            def load(kind, selected=None):
                sql = 'SELECT data FROM entities WHERE kind=?'
                args = (kind,)
                if selected is not None:
                    sql += ' AND yard=?'
                    args += (selected,)
                return [json.loads(row[0]) for row in db.execute(sql + ' ORDER BY id', args)]

            sites = load('yard')
            totals = dict(db.execute("SELECT yard,COUNT(*) FROM entities WHERE kind='container' GROUP BY yard"))
            present = {item['id'] for item in sites}
            sites.extend({'id': key, 'yard': key, 'bays': []} for key in sorted(set(totals) - present))
            return {'mode': self.mode, 'revision': revision, 'updated_at': updated_at,
                    'yards': [dict(item, container_count=totals.get(item['id'], 0)) for item in sites],
                    'devices': load('device'), 'containers': load('container', yard) if yard else [],
                    'container_count': sum(totals.values())}
