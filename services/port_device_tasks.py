"""On-demand IECS tasks for the devices currently inspected in Waisi."""
import http.client
import json
import re
import time

if __package__:
    from .iecs_quay_tasks import query_iecs
    from .port_vessel_data import _executing
else:
    from iecs_quay_tasks import query_iecs
    from port_vessel_data import _executing


METHODS = {'RTG': 'getRTGTask', 'QC': 'getQuayCraneTask', 'AIV': 'getVTask', 'ITK': 'getVTask'}
OPERATIONS = {'LOAD': '装船', 'DSCH': '卸船', '02': '提箱', '2': '提箱', '16': '进箱',
              '63': '翻箱', '64': '翻箱', '61': '转堆提箱', '62': '转堆进箱'}
# IECS 2.6 sections 1.4.9–11 and 1.4.16–18. Truck states are not crane states.
TRUCK_STAGES = {'1': '待装车', '2': '已装车', '3': '已发车', '4': '到达锁钮机',
                '5': '离开锁钮机', '6': '到达指定位置', '7': '到达作业位置',
                '12': '拆装锁钮完成', '13': '到达锁钮作业位置', '14': '驶入锁钮机'}
WORKFLOWS = {'1': '单箱吊', '2': '双箱吊', '3': '双吊具'}
QUERY_ERRORS = (OSError, http.client.HTTPException, RuntimeError, ValueError, TypeError)


def _text(value):
    if type(value) not in (int, str):
        return ''
    return ' '.join(str(value).split())[:64]


def task_id(value):
    text = str(value).strip() if type(value) in (int, str) else ''
    if text.lower() not in ('0', '-1', 'null', 'none') and re.fullmatch(r'[A-Za-z0-9_-]{1,64}', text):
        return text
    return ''


def _identity(row):
    return next((value for k in ('oisOpinstridId', 'oisOpinstrid', 'taskId', 'TID')
                 if (value := task_id(row.get(k)))), '')


def _stage(model, row):
    """Empty means inactive, None means a returned task needs confirmation."""
    status = _text(row.get('taskStatus'))
    if model in ('AIV', 'ITK'):
        return '' if status in ('0', '8', '9', '10', '11', '99') else TRUCK_STAGES.get(status)
    op = _text(row.get('oisOpstatus')).upper()
    if status in ('0', '2') or op in ('C', 'D', 'H', 'RC', 'O', 'R'):
        return ''
    if op == 'P':
        return None if status == '1' else ''
    if model == 'QC':
        if row.get('soaTaskType') == 'DSCH' and op == 'L':
            return ''
        return '执行中' if _executing(row) else None
    return '执行中' if status == '1' else None


def _item(model, row, stage):
    # Explicit projection. Never send raw instructions, personnel, box numbers
    # or the vehicle route to the scene, browser or snapshot.
    code = _text(row.get('soaTaskType')).upper()
    item = dict(type=OPERATIONS.get(code, code or '作业类型未上报'), stage=stage or '')
    if ident := _identity(row):
        item['id'] = ident
    for key, field in (('from', 'oisFromloc'), ('to', 'oisToloc'), ('target', 'oisTargetPosition'),
                       ('truck', 'truckNo'), ('ship', 'vslEnname'), ('voyage', 'scdVoyage'),
                       ('move', 'oisWorkMoveNum'), ('secondTarget', 'oisTargetPosition2')):
        if value := _text(row.get(field)):
            item[key] = value
    for key, fields in (('size', ('containerSize','oisContainerSize','soaCntrSize')),
                        ('secondSize', ('containerSize2','oisContainerSize2'))):
        size = next((_text(row.get(f)) for f in fields if _text(row.get(f))),'').replace(' ', '')
        if size in ('20', '40', '45', '20*2'):
            item[key] = size
    workflow = WORKFLOWS.get(_text(row.get('oisWkFlow')))
    if model=='QC':
        workflow = workflow or WORKFLOWS.get(_text(row.get('soaWorkflow')))
        if (_text(row.get('soaIsplatform'))=='1' or _text(row.get('soaLocType')).upper() in ('PF','PT')
                or _text(row.get('soaTrolleytype')).upper()=='P'):
            item['platform'] = True
    if model in ('AIV','ITK'):
        workflow = WORKFLOWS.get(_text(row.get('containerWorkType')), workflow)
        # containerSize is the first box. The task configuration describes
        # the whole trailer, even when the first size is already present.
        space = _text(row.get('oisTaskCntrSpace')) or _text(row.get('noisTaskCntrSpace'))
        if space == '2' or (model=='ITK' and space in ('','0') and workflow=='双箱吊'
                            and item.get('size')=='20' and item.get('secondSize') in (None,'20')):
            item['size'] = '20*2'
        elif space in ('1','3','4'):
            item.setdefault('size', {'1':'20','3':'40','4':'45'}[space])
    if workflow:
        item['workflow'] = workflow
    if model in ('QC','RTG'):
        if 'truck' not in item and (vehicle:=_text(row.get('vehicleNo'))):
            item['truck'] = vehicle
        vehicle_type = _text(row.get('soaTruckType') or row.get('truckType')).upper()
        if vehicle_type in ('ITK','AIV','OTK'):
            item['truckModel'] = vehicle_type
    # Only the position on the chassis. soaTruckPos is a yard address,
    # and the door direction is unrelated to the active lock set.
    if (item.get('size') in (None,'20') and not item.get('secondSize')
            and item.get('workflow') not in ('双箱吊','双吊具')):
        slots = {_text(row.get(field)) for field in ('containerSpace','oisContainerSpace',
                 'soaCntrPosition','cntrPosInVehicle')}-{'','0'}
        if not slots and item.get('size')=='20':
            slots = {_text(row.get('curWorkPosition'))}
        if slots in ({'1'},{'2'}):
            item['deckSlot'] = 'front' if '1' in slots else 'rear'
    if model in ('QC', 'RTG') and 'to' in item and 'from' not in item and 'target' not in item:
        item['target'] = item.pop('to')
    return item


def summarize(model, rows, reported=''):
    active, unknown = [], []
    for row in rows:
        stage = _stage(model, row)
        if stage == '':
            continue
        (active if stage else unknown).append(_item(model, row, stage))
    # A crane may have multiple executing moves. Preserve all matches instead
    # of claiming that the first entry returned is its current assignment.
    items = active or unknown
    if reported:
        items.sort(key=lambda item: item.get('id') != reported)
    return dict(state='active' if active else 'unconfirmed' if unknown else 'idle',
                count=len(items), items=items[:3])


def fetch_tasks(device, auth, cache):
    name, model = device['name'], device['model']
    if not re.fullmatch(r'[A-Za-z0-9_-]{1,32}', name):
        raise ValueError('Invalid device number')

    def query(method):
        data = query_iecs(method, *auth, machNo=name, _token_cache=cache)
        if not isinstance(data, list) or any(not isinstance(r, dict) for r in data):
            raise ValueError('Invalid task list')
        rows = [r for r in data if r.get('machNo') == name]
        if data and not rows:
            raise ValueError('Task identity mismatch')
        return rows

    rows = query(METHODS[model])
    info = device.get('info', {})
    reported = info.get('taskId')
    def with_queue(source):
        result = summarize(model, source, reported)
        if model in ('RTG','QC'):
            pending = [r for r in source if _text(r.get('taskStatus')) == '0'
                       and _text(r.get('oisOpstatus')).upper() not in ('C','D','H','RC','O','R')]
            result.update(pendingCount=len(pending), pending=[_item(model, r, '待执行') for r in pending[:100]])
        return result

    result = with_queue(rows)
    missing_status = rows and all(not _text(r.get('taskStatus')) for r in rows)
    working = _text(info.get('sosWorkStatus')) == '1'
    if model == 'RTG' and (missing_status or (working and result['state'] != 'active')):
        # 1.4.10 can also return an empty or already finished list while
        # PID 215 still reports work. Check 1.4.17 once for this machine.
        try:
            detailed = query('getAllRTGTask')
        except QUERY_ERRORS:
            if result['state'] == 'idle' and working:
                raise
            return result
        full = with_queue(detailed)
        if (full['state'] == 'active' or result['state'] == 'idle'
                or (missing_status and any(_text(r.get('taskStatus')) for r in detailed))):
            return full
    return result


class TaskFeed:
    """One bounded, serial worker shared by all admin views in this session."""
    def __init__(self):
        self.tokens = {}
        self.results = {}
        self.next_query = 0.

    def update(self, requests, snapshot, auth, now, *, cargo_request=None):
        current = {d['kind']+'/'+d['name']: d for d in snapshot.get('devices', ())
                   if d['model'] in METHODS and d.get('info', {}).get('trackingState') != 'held'}
        wanted = [k for k in requests if isinstance(k, str) and k in current][:8]
        self.results = {k: v for k, v in self.results.items()
                        if k in current and v['model'] == current[k]['model']
                        and now-v['updated'] < 15000}
        if now < self.next_query or not wanted:
            return

        def due(key):
            result = self.results.get(key)
            if not result:
                return 0
            info = current[key].get('info', {})
            reported = info.get('taskId')
            changed = reported and reported != result.get('reported')
            # PID 215 often has no task ID. The idle -> working edge can
            # still invalidate the five-second idle poll for this machine.
            started = (result['model'] == 'RTG' and result['state'] == 'idle'
                       and _text(info.get('sosWorkStatus')) == '1' and not result.get('working'))
            delay = 10000 if result['state'] == 'unavailable' else 5000
            return result['updated'] + (1000 if changed or started else delay)

        # A new background vehicle must never displace a due inspector or
        # crane query. The global one-query-per-second budget is unchanged.
        available = [k for k in wanted if due(k)<=now]
        if not available:
            return
        key = min(available, key=lambda k:(k==cargo_request, due(k)))
        device = current[key]
        self.next_query = now+1000
        try:
            result = fetch_tasks(device, auth, self.tokens)
        except QUERY_ERRORS:
            result = dict(state='unavailable')
        info = device.get('info', {})
        self.results[key] = dict(result, model=device['model'], updated=now,
                                 reported=info.get('taskId'), working=_text(info.get('sosWorkStatus')) == '1')


def poll_tasks(auth, folder, source, latest, stop):
    feed = TaskFeed()
    while not stop.wait(.25):
        try:
            heartbeat = json.loads((folder/'kit.json').read_bytes())
            now = int(time.time()*1000)
            requests = heartbeat.get('task_requests', [])
            if (not isinstance(requests, list) or not 0 <= now-heartbeat['updated']*1000 < 4000):
                requests = []
            feed.update(requests, source.get('snapshot', {}), auth, now,
                        cargo_request=heartbeat.get('cargo_request'))
            latest['deviceTasks'] = {k: feed.results[k] for k in requests
                                     if isinstance(k, str) and k in feed.results}
        except (OSError, ValueError, KeyError, TypeError):
            # The heartbeat is rewritten once per second. Retry a partial read.
            continue
