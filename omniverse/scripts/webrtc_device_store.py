"""Local equipment registry with immutable IDs and optional scene bindings."""

from contextlib import closing, contextmanager
from ipaddress import ip_address
from pathlib import Path
import re
import sqlite3
from uuid import uuid4


STORE = Path(__file__).resolve().parents[2] / '.cache/webrtc-auth/devices.sqlite3'
CATEGORIES = {'vehicle': '车辆', 'sts': 'STS 桥吊', 'rtg': 'RTG 场桥'}
VEHICLE_TYPES = {'aiv': 'AIV', 'internal_truck': '内集卡', 'external_truck': '外集卡', 'support_vehicle': '保障车'}
EDGE_PORTS = {'vehicle': 48745, 'sts': 48743, 'rtg': 48744}
SCENE_ID = re.compile(r'[A-Za-z0-9_.-]{1,100}')
COMMON_FIELDS = ('number', 'name', 'edge_address')
FIELDS = {
    'vehicle': (*COMMON_FIELDS, 'vehicle_type', 'license_plate', 'vin'),
    'sts': (*COMMON_FIELDS, 'plc_address', 'host_address'),
    'rtg': (*COMMON_FIELDS, 'host_address'),
}
DETAIL_FIELDS = tuple(dict.fromkeys(field for fields in FIELDS.values() for field in fields))
CREATE_DEVICES = '''
    CREATE TABLE IF NOT EXISTS devices (
        id TEXT PRIMARY KEY NOT NULL,
        scene_id TEXT UNIQUE,
        category TEXT NOT NULL CHECK (category IN ('vehicle', 'sts', 'rtg')),
        number TEXT NOT NULL,
        name TEXT NOT NULL,
        edge_address TEXT NOT NULL,
        vehicle_type TEXT NOT NULL,
        license_plate TEXT NOT NULL,
        vin TEXT NOT NULL,
        plc_address TEXT NOT NULL,
        host_address TEXT NOT NULL,
        deleted INTEGER NOT NULL DEFAULT 0 CHECK (deleted IN (0, 1))
    )
'''
UNIQUE_NUMBER = '''
    CREATE UNIQUE INDEX IF NOT EXISTS live_device_number
    ON devices(category, number COLLATE NOCASE) WHERE deleted = 0
'''
RECORD_FIELDS = ('id', 'scene_id', 'category', *DETAIL_FIELDS)
INSERT = 'INSERT INTO devices (' + ', '.join(RECORD_FIELDS) + ') VALUES (' + ', '.join(f':{key}' for key in RECORD_FIELDS) + ')'
UPDATE = 'UPDATE devices SET ' + ', '.join(f'{key} = :{key}' for key in DETAIL_FIELDS) + ' WHERE id = :id AND deleted = 0'
SELECT = 'SELECT ' + ', '.join(RECORD_FIELDS) + ' FROM devices WHERE deleted = 0'
EDGE_VEHICLE_BINDINGS = '''
    CREATE TABLE IF NOT EXISTS iecs_vehicle_bindings (
        alias TEXT PRIMARY KEY NOT NULL,
        device_id TEXT NOT NULL UNIQUE
    )
'''


class DeviceNotFound(ValueError):
    """The device was deleted or never existed."""


class DuplicateDeviceNumber(ValueError):
    """The number is already in use by a device of this category."""


def _text(data, field, label, *, required=False, limit=100):
    value = data.get(field, '')
    if not isinstance(value, str):
        raise ValueError(f'{label}格式无效')
    value = value.strip()
    if required and not value:
        raise ValueError(f'请输入{label}')
    if len(value) > limit or any(ord(char) < 32 or 127 <= ord(char) < 160 for char in value):
        raise ValueError(f'{label}最多 {limit} 字，不能包含控制字符')
    return value


def _address(value, label, default_port=None):
    if not value:
        return ''
    port = default_port
    try:
        try:
            address = ip_address(value)
        except ValueError:
            ipv6_with_port = re.fullmatch(r'\[([^\]]+)\](?::([0-9]{1,5}))?', value)
            ipv4_with_port = re.fullmatch(r'([^:\[\]]+):([0-9]{1,5})', value)
            match = ipv6_with_port or ipv4_with_port
            if not match:
                raise ValueError
            address = ip_address(match[1])
            if address.version != (6 if ipv6_with_port else 4):
                raise ValueError
            if match[2]:
                port = int(match[2])
        if getattr(address, 'scope_id', None) is not None or (port is not None and not 1 <= port <= 65535):
            raise ValueError
    except ValueError as exc:
        raise ValueError(f'{label}请输入有效 IP 或 IP:端口（IPv6 指定端口时使用方括号）') from exc
    if port is None:
        return str(address)
    return f'[{address}]:{port}' if address.version == 6 else f'{address}:{port}'


def _details(data, category):
    if not isinstance(category, str) or category not in CATEGORIES:
        raise ValueError('请选择设备分类')
    if set(data) - set(FIELDS[category]) - {'category'}:
        raise ValueError('提交包含不适用或不可修改的设备字段')
    number_label = {'vehicle': '车辆编号', 'sts': '桥吊序号', 'rtg': '机械号'}[category]
    details = dict.fromkeys(DETAIL_FIELDS, '')
    details['number'] = _text(data, 'number', number_label, required=True, limit=48)
    details['name'] = _text(data, 'name', '名称')
    edge_label = 'ECS 边缘服务地址' if category == 'sts' else '边缘服务地址'
    details['edge_address'] = _address(_text(data, 'edge_address', edge_label), edge_label, EDGE_PORTS[category])
    if category == 'vehicle':
        vehicle_type = data.get('vehicle_type')
        if not isinstance(vehicle_type, str) or vehicle_type not in VEHICLE_TYPES:
            raise ValueError('请选择车辆类型')
        details['vehicle_type'] = vehicle_type
        details['license_plate'] = _text(data, 'license_plate', '车牌号', limit=32)
        details['vin'] = _text(data, 'vin', '车架号', limit=40)
    if category in ('sts', 'rtg'):
        details['host_address'] = _address(_text(data, 'host_address', '单机上位机地址'), '单机上位机地址')
    if category == 'sts':
        details['plc_address'] = _address(_text(data, 'plc_address', 'PLC 地址'), 'PLC 地址')
    return details


class DeviceStore:
    def __init__(self, path=STORE):
        self.path = Path(path)

    @contextmanager
    def _db(self, write=False):
        self.path.parent.mkdir(parents=True, exist_ok=True)
        with closing(sqlite3.connect(self.path, timeout=5.)) as db, db:
            db.row_factory = sqlite3.Row
            db.execute(CREATE_DEVICES)
            db.execute(UNIQUE_NUMBER)
            if write:
                db.execute('BEGIN IMMEDIATE')
            yield db

    @staticmethod
    def _get(db, device_id):
        row = db.execute(f'{SELECT} AND id = ?', (device_id,)).fetchone()
        return dict(row) if row else None

    def list_devices(self):
        with self._db() as db:
            return [dict(row) for row in db.execute(f'{SELECT} ORDER BY category, number COLLATE NOCASE, id')]

    def get(self, device_id):
        with self._db() as db:
            return self._get(db, device_id)

    def find_by_scene_id(self, scene_id):
        with self._db() as db:
            row = db.execute(f'{SELECT} AND scene_id = ?', (scene_id,)).fetchone()
            return dict(row) if row else None

    def display_name(self, scene_id, fallback=None):
        device = self.find_by_scene_id(scene_id)
        return (device['name'] or device['number']) if device else fallback

    def create(self, data):
        if not isinstance(data, dict):
            raise ValueError('设备配置须为对象')
        category = data.get('category')
        record = dict(id=str(uuid4()), scene_id=None, category=category, **_details(data, category))
        try:
            with self._db(write=True) as db:
                deleted = db.execute('''SELECT id,scene_id FROM devices WHERE deleted=1 AND category=?
                    AND scene_id IS NOT NULL AND (scene_id=? COLLATE NOCASE OR number=? COLLATE NOCASE)''',
                                     (category, record['number'], record['number'])).fetchall()
                if len(deleted) == 1:
                    old = deleted[0]
                    record['scene_id'] = old['scene_id']
                    db.execute('UPDATE devices SET scene_id=NULL WHERE id=?', (old['id'],))
                db.execute(INSERT, record)
        except sqlite3.IntegrityError as exc:
            raise DuplicateDeviceNumber('同类设备已使用该编号') from exc
        return record

    def update(self, device_id, data):
        if not isinstance(data, dict):
            raise ValueError('设备配置须为对象')
        try:
            with self._db(write=True) as db:
                current = self._get(db, device_id)
                if current is None:
                    raise DeviceNotFound('设备不存在或已删除')
                category = current['category']
                if data.get('category', category) != category:
                    raise ValueError('现有设备分类不可修改')
                inputs = {key: current[key] for key in FIELDS[category]}
                inputs.update(data)
                record = dict(id=device_id, scene_id=current['scene_id'], category=category, **_details(inputs, category))
                db.execute(UPDATE, record)
        except sqlite3.IntegrityError as exc:
            raise DuplicateDeviceNumber('同类设备已使用该编号') from exc
        return record

    def delete(self, device_id):
        with self._db(write=True) as db:
            result = db.execute('UPDATE devices SET deleted = 1 WHERE id = ? AND deleted = 0', (device_id,))
            if not result.rowcount:
                raise DeviceNotFound('设备不存在或已删除')

    def bind_parked_vehicle(self, device_id, scene_id, vehicle_type):
        """Assign a scene identity once a registered vehicle has a simulated stall."""
        if not SCENE_ID.fullmatch(scene_id):
            raise ValueError('场景设备标识无效')
        with self._db(write=True) as db:
            result = db.execute('''UPDATE devices SET scene_id=? WHERE id=? AND scene_id IS NULL
                                   AND category='vehicle' AND vehicle_type=? AND deleted=0''', (scene_id, device_id, vehicle_type))
            return bool(result.rowcount)

    def ensure_scene_devices(self, devices):
        """Register known scene devices once without resetting edits or deleted rows."""
        records = []
        for device in devices:
            details = dict(device)
            scene_id = details.pop('scene_id', None)
            if not isinstance(scene_id, str) or not SCENE_ID.fullmatch(scene_id):
                raise ValueError('场景设备标识无效')
            category = details.get('category')
            records.append(dict(id=str(uuid4()), scene_id=scene_id, category=category, **_details(details, category)))
        with self._db(write=True) as db:
            for device in records:
                if db.execute('SELECT 1 FROM devices WHERE scene_id=?', (device['scene_id'],)).fetchone():
                    continue
                existing = db.execute('''SELECT id, scene_id FROM devices WHERE deleted=0 AND category=?
                                      AND number=? COLLATE NOCASE''', (device['category'], device['number'])).fetchone()
                if existing is None:
                    db.execute(INSERT, device)
                elif existing['scene_id'] is None:
                    db.execute('UPDATE devices SET scene_id=? WHERE id=?', (device['scene_id'], existing['id']))

    def bind_iecs_vehicles(self, aliases):
        """Pin loopback IECS vehicle aliases to existing equipment registry identities."""
        if any(not isinstance(key, str) or not SCENE_ID.fullmatch(key) or kind not in ('aiv', 'external_truck')
               for key, kind in aliases.items()):
            raise ValueError('联测车辆编号或类别无效')
        with self._db(write=True) as db:
            db.execute(EDGE_VEHICLE_BINDINGS)
            profiles = {row['id']: dict(row) for row in db.execute(f"{SELECT} AND category='vehicle'")}
            bindings = dict(db.execute('SELECT alias, device_id FROM iecs_vehicle_bindings'))
            selected = {}
            reserved = set(bindings.values())
            for alias, kind in aliases.items():
                device_id = bindings.get(alias)
                if not device_id:
                    continue
                profile = profiles.get(device_id)
                if profile and profile['vehicle_type'] == kind:
                    selected[alias] = profile
                else:
                    db.execute('DELETE FROM iecs_vehicle_bindings WHERE alias=?', (alias,))
                    reserved.discard(device_id)

            def rank(profile, alias):
                if match := re.fullmatch(r'AIV(\d+)', alias, re.IGNORECASE):
                    long_id = f'AIV{int(match[1]):03}'
                    choices = (long_id, alias)
                else:
                    choices = (alias,)
                rank_by_name = {name.casefold(): index for index, name in enumerate(choices)}
                return min(rank_by_name.get((profile[field] or '').casefold(), len(choices))
                           for field in ('scene_id','number'))

            # Preserve exact known device numbers before consuming unassigned registered vehicles.
            for match_only in (True, False):
                for alias, kind in aliases.items():
                    if alias in selected:
                        continue
                    available = [profile for profile in profiles.values()
                                 if profile['vehicle_type'] == kind and profile['id'] not in reserved]
                    if match_only:
                        rank_limit = 2 if kind == 'aiv' else 1
                        available = [profile for profile in available if rank(profile, alias) < rank_limit]
                    else:
                        # A former temporary AIV01 record is another spelling
                        # of a selected AIV001, rather than a spare vehicle.
                        available = [profile for profile in available if not any(
                            aliases[other] == kind and rank(profile, other) < (2 if kind == 'aiv' else 1)
                            for other in selected)]
                    if available:
                        profile = min(available, key=lambda row: (rank(row, alias), row['number'].casefold(), row['id']))
                        selected[alias] = profile
                        reserved.add(profile['id'])

            for alias, kind in aliases.items():
                if alias in selected and bindings.get(alias) == selected[alias]['id']:
                    continue
                profile = selected.get(alias)
                scene_id = profile['scene_id'] if profile else None
                if not scene_id:
                    scene_id = alias
                    if db.execute('SELECT 1 FROM devices WHERE scene_id=?', (scene_id,)).fetchone():
                        scene_id = f'IECS-vehicle-{uuid4()}'
                if profile is None:
                    number = alias
                    if db.execute(f"{SELECT} AND category='vehicle' AND number=? COLLATE NOCASE", (number,)).fetchone():
                        number = f'IECS-{alias}'
                        if db.execute(f"{SELECT} AND category='vehicle' AND number=? COLLATE NOCASE", (number,)).fetchone():
                            number = f'IECS-{uuid4()}'
                    profile = dict(id=str(uuid4()), scene_id=scene_id, category='vehicle',
                                   **_details(dict(number=number, vehicle_type=kind), 'vehicle'))
                    db.execute(INSERT, profile)
                    selected[alias] = profile
                elif not profile['scene_id']:
                    db.execute('UPDATE devices SET scene_id=? WHERE id=?', (scene_id, profile['id']))
                    profile['scene_id'] = scene_id
                db.execute('INSERT INTO iecs_vehicle_bindings(alias,device_id) VALUES (?,?)', (alias, profile['id']))
            return selected
