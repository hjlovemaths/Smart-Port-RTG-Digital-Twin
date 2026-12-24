"""IECS UWB fixes with opaque scene keys and memory-only personnel cards."""
from collections import Counter
from contextlib import closing
from datetime import datetime, timedelta, timezone
import http.client
import json
import math
from multiprocessing.shared_memory import SharedMemory
import re
import secrets
import time

if __package__:
    from . import iecs_quay_tasks as iecs
else:
    import iecs_quay_tasks as iecs


SHANGHAI = timezone(timedelta(hours=8))
TTL = 10.
TIME_FIELDS = ('locationTime', 'positionTime', 'locateTime', 'gpsTime', 'uwbTime',
               'lastLocationTime', 'lastPositionTime', 'positionTimestamp', 'locationTimestamp',
               'curTime', 'reportTime', 'timestamp', 'timeStamp', 'ts', 'updateTime')
COORD_FIELDS = (('longitude', 'latitude'), ('lng', 'lat'), ('lon', 'lat'))
PROFILE_FIELDS = {
    'name': ('personnelName', 'workerName', 'employeeName', 'staffName', 'realName', 'name'),
    'number': ('personnelNo', 'workerNo', 'employeeNo', 'staffNo', 'workNo', 'jobNo'),
    'department': ('departmentName', 'deptName', 'department'),
    'team': ('teamName', 'groupName', 'team'),
    'role': ('jobName', 'postName', 'positionName', 'workTypeName', 'jobTitle', 'roleName'),
    'company': ('companyName', 'unitName'),
}


def _profile(row):
    fields = {}
    for label, aliases in PROFILE_FIELDS.items():
        for field in aliases:
            value = row.get(field)
            if type(value) not in (int, str):
                continue
            text = str(value).strip()
            if text and text.isprintable() and len(text) <= 64 and text.lower() not in ('null', 'none'):
                fields[label] = text
                break
    return fields


class WorkerCards:
    """Keep one previous mapping alive while Kit consumes the next atomic snapshot."""
    def __init__(self):
        self.keys = {}
        self.blocks = []

    def publish(self, observations, directory=()):
        points, profiles, keys = [], {}, {}
        for identity, point, profile in observations:
            # A tag may be reassigned. An array index must never carry a
            # person's identity over to the next poll.
            binding = (identity, profile.get('number'), profile.get('name'))
            token = self.keys.get(binding) if identity[0] else None
            token = token or secrets.token_hex(12)
            keys[binding] = token
            points.append((*point, token))
            profiles[token] = profile
        self.keys = keys
        if directory:
            profiles['directory'] = directory
        name = None
        if profiles:
            raw = json.dumps(profiles, ensure_ascii=False).encode('utf8')
            name = 'smartport_workers_' + secrets.token_hex(16)
            block = SharedMemory(name=name, create=True, size=len(raw))
            self.blocks.append(block)
            block.buf[:len(raw)] = raw
        self._release(2 if profiles else 0)
        return dict(points=sorted(points), cards=name)

    def _release(self, keep):
        while len(self.blocks) > keep:
            block = self.blocks.pop(0)
            block.close()
            block.unlink()

    def close(self):
        self.keys.clear()
        self._release(0)


def _stamp(value):
    if isinstance(value, str):
        value = value.strip()
    if isinstance(value, str) and re.match(r'^\d{4}[-/]\d\d[-/]\d\d[ T]', value):
        dt = datetime.fromisoformat(value.replace('/', '-').replace('Z', '+00:00'))
        return (dt if dt.tzinfo else dt.replace(tzinfo=SHANGHAI)).timestamp()
    if re.fullmatch(r'(?:19|20)\d{12}(?:\d{3})?', str(value)):
        text = str(value)
        dt = datetime.strptime(text[:14], '%Y%m%d%H%M%S').replace(tzinfo=SHANGHAI)
        return dt.timestamp() + int(text[14:] or 0)/1000
    stamp = float(value)
    if not math.isfinite(stamp):
        raise ValueError
    if stamp >= 1e18:
        return stamp / 1e9
    if stamp >= 1e15:
        return stamp / 1e6
    return stamp / 1000 if stamp >= 1e12 else stamp


def _schema(rows):
    """For local checks, describe fixed column names and types, never record values."""
    result = {}
    for row in rows:
        if not isinstance(row, dict):
            continue
        for key, value in row.items():
            if not re.fullmatch(r'[A-Za-z_]{1,48}', key) or len(result) >= 100:
                continue
            if value is None or value == '':
                result.setdefault(key, '空')
                continue
            kind = type(value).__name__
            if re.search(r'time|date|stamp|^ts$', key, re.I):
                if re.fullmatch(r'[0-9 T:/Z.+-]{1,40}', str(value)):
                    kind += ' ' + re.sub(r'[0-9]', '#', str(value))
            result[key] = kind
    return result


def _coordinates(row, xy):
    for lon, lat in COORD_FIELDS:
        if lon in row and lat in row:
            return xy(f'{row[lon]},{row[lat]}')
    for field in ('workerCoordinate', 'coordinate'):
        if isinstance(row.get(field), str):
            return xy(row[field])
    # Local tag x/y require an independently surveyed transform.
    raise ValueError


def _fix(row, xy):
    if any(str(row[k]).strip().lower() not in ('1', 'true', 'online')
           for k in ('online', 'isOnline', 'onlineState', 'locationNormal', 'valid') if k in row):
        return None, 'offline'
    try:
        return _coordinates(row, xy), None
    except (TypeError, ValueError, OverflowError):
        return None, 'coordinate'


def _rows(data):
    if isinstance(data, dict):
        for key in ('rows', 'list', 'records', 'workers'):
            if isinstance(data.get(key), list):
                return data[key]
    if not isinstance(data, list):
        raise ValueError
    return data


def normalize(data, now, xy, cards=None):
    rows = _rows(data)
    rejected = Counter()
    latest = {}
    for index, row in enumerate(rows):
        if not isinstance(row, dict):
            rejected['format'] += 1
            continue
        try:
            stamp = _stamp(next((row[k] for k in TIME_FIELDS if row.get(k) not in (None, '')), None))
        except (ValueError, TypeError, OverflowError, OSError):
            rejected['time'] += 1
            continue
        if not -1 <= now - stamp < TTL:
            rejected['age'] += 1
            continue
        # Resolve repeat observations in memory. Never use a name as an ID.
        key = next(((k, str(row[k]).strip()) for k in (*PROFILE_FIELDS['number'], 'workerId', 'staffId', 'tagId', 'cardNo')
                    if type(row.get(k)) in (str, int) and str(row[k]).strip()), (None, index))
        point, error = _fix(row, xy)
        if key in latest:
            rejected['duplicate'] += 1
            previous = latest[key]
            # Multiple assignments for one worker can share curTime, with
            # coordinates on only one row. Keep the entire located record.
            if previous[0] > stamp or (previous[0] == stamp and previous[2] and not point):
                continue
        latest[key] = stamp, row, point, error

    points, observations, coverage = [], [], Counter()
    unlocated = []
    for identity, (stamp, row, point, error) in latest.items():
        if error:
            rejected[error] += 1
            unlocated.append(row)
            continue
        x, y = point
        points.append((round(x, 1), round(y, 1), stamp + TTL))
        profile = _profile(row)
        if cards is not None:
            observations.append((identity, points[-1], profile))
        else:
            coverage.update(profile.keys())
            if identity[0]:
                coverage['key'] += 1
    if cards is None:
        payload = dict(points=sorted(points), coverage=dict(coverage))
    else:
        # No scene key, coordinates or on-site status for unlocated staff.
        directory = []
        for row in (unlocated if latest else rows):
            if isinstance(row, dict):
                profile = _profile(row)
                if profile.get('number') or profile.get('name'):
                    directory.append(profile)
        payload = cards.publish(observations, directory)
    return dict(updated=now, total=len(rows), rejected=dict(rejected), **payload)


def read_workers(auth, xy, cache, cards):
    data = iecs.query_iecs('getWorker', *auth, _token_cache=cache)
    return normalize(data, time.time(), xy, cards)


ERRORS = (OSError, http.client.HTTPException, RuntimeError, ValueError, TypeError, OverflowError)


def check_workers(auth, xy):
    """One HTTPS read, with no MQTT connection, session files, or raw output."""
    try:
        data = iecs.query_iecs('getWorker', *auth, _token_cache={})
        result = normalize(data, time.time(), xy)
        schema = _schema(_rows(data))
    except ERRORS as exc:
        print('getWorker ·', iecs.query_failure(exc))
        return 1
    print(f"getWorker · 返回 {result['total']} 条 · 有效定位 {len(result['points'])} 条")
    if schema:
        print('字段与类型 · ' + ' · '.join(f'{k}({v})' for k, v in sorted(schema.items())))
    if result['points']:
        fields = dict(key='可关联编号', name='姓名', number='工号', department='部门',
                      role='岗位', team='班组', company='单位')
        print('有效定位中含对应字段的记录数 · ' + ' · '.join(
            f"{label} {result['coverage'].get(k, 0)}" for k, label in fields.items()))
    labels = dict(format='记录格式异常', time='定位时间缺失或格式异常', age='过期或时钟偏差',
                  duplicate='重复记录', offline='离线或无效', coordinate='经纬度缺失、格式异常或越界')
    for reason, count in result['rejected'].items():
        print(labels[reason], count)
    return 0 if result['points'] else 2


def poll_workers(auth, xy, latest, stop):
    cache = {}
    with closing(WorkerCards()) as cards:
        while not stop.is_set():
            try:
                result = read_workers(auth, xy, cache, cards)
            except ERRORS as exc:
                cards.close()
                result = dict(updated=time.time(), points=[], error=iecs.query_failure(exc))
            latest['workers'] = result
            stop.wait(15 if 'error' in result else 3)
