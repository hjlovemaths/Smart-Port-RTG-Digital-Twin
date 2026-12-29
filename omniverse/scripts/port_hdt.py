"""Read-only Waisi visualisation queries and bounded, session-local map history."""
import asyncio
import http.client
from collections import deque, namedtuple
from contextlib import closing
from datetime import datetime, timedelta, timezone
import json
import math
import re
import time
import port_hdt_analysis as analytics
from port_hdt_rtg import RtgHistory
from port_hdt_fleet import TRUCK_ID


SHANGHAI = timezone(timedelta(hours=8))
ROUTES = {
    'rtg': 'deviceReport/rtgWorkPage',
    'qc': 'deviceReport/qcWorkPage',
    'qcMoves': 'iecsOperateInstrCranes/selectIecsOperateInstrCranesMonitorPage',
    'rtgUse': 'deviceReport/rtgUsePage',
    'qcUse': 'deviceReport/qcUsePage',
    'overview': 'iecsMachinesWorkSituation/selectIecsMachinesWorkSituationPage',
    'fuel': 'iecsYardMachines/selectRtgOilData',
    'wait': 'iecsReportRtg/getIecsWaitTimeReportList',
    'box': 'iecsYardContainers/selectIecsYardContainersPage',
    'truckJobs': 'iecsOperateInstrTrucks/selectIecsOperateInstrTrucksMonitorDonePage',
}
TRUCK_ARCHIVE = 'iecsOperateInstrTrucks/selectIecsHisOperateInstrTrucksMonitorPage'
WORK = ('macNo oisOpinstridId oisCntrNo oisCntrSize oisCntrType opModeStr workFlowStr '
        'workModelStr manualStr oisTruckType oisCompletionTimeStr vslCnname voyage bcStr oisEffgStr').split()
BOX = ('iycCntrno iycYlocation iycIsocd iycCszCsizecd iycCtypecdN iycCtypecd iycCweight '
       'iycEffg iycCstCopercd iycImportvslcnname iycImportvslenname iycImportvoyage '
       'iycExportvslcnname iycExportvslenname iycExportvoyage iycDtpDnggcd iycInsertdt '
       'iycLstupddt iycDstport iycTypeN iycThroughflagN').split()
USAGE = ['machNo','usetype','usedate','xj','pjzyl','rggycs'] + [f'hh{i}' for i in range(24)]
FIELDS = {
    'rtg': WORK, 'qc': WORK, 'box': BOX, 'rtgUse': USAGE, 'qcUse': USAGE,
    'fuel': 'rtgNo rtgType shiftDate shiftNo workCntrNum oilConsumption currentOilCapacity'.split(),
    'wait': 'deviceNo waitTimeText waitPro'.split(),
    'overview': ('icwsDate icwsMachMo icwsStartTime icwsEndTime icwsDurationTime icwsWorkUnit '
                 'icwsWorkTy icwsWorkYt icwsWorkLoad icwsWorkDsch icwsWorkYy').split(),
}


def yard_lookup(monitor, params):
    """Match exact identities in the latest mapped stock. No USD or network reads."""
    keys = set(params) - {'hdt', 'page'}
    if keys not in ({'box'}, {'owner'}):
        raise ValueError('请选择箱号或持箱人')
    field = 'box' if 'box' in keys else 'owner'
    value = params[field].strip().upper()
    pattern = (r'[A-Z]{4}[0-9]{7}' if field == 'box' else
               r'[A-Z0-9\u4e00-\u9fff][A-Z0-9\u4e00-\u9fff ._&-]{0,31}')
    if not re.fullmatch(pattern, value) or not re.fullmatch('[1-9][0-9]{0,4}', params.get('page', '1')):
        raise ValueError('请输入完整箱号或持箱人代码')
    page, limit = int(params.get('page', '1')), 30
    matches, known = [], 0
    for block, summary in monitor.yards.items():
        if not summary.get('updated') or summary.get('failed') or summary.get('stale'):
            continue
        yard = monitor.stacks.yards.get(block)
        if not yard or not yard.synced or monitor.layouts.get(block, {}).get('updated') != summary['updated']:
            continue
        # Inventory swaps whole dictionaries. Copy each block before scanning
        # so a lift, landing or refresh cannot change an iteration in progress.
        boxes, hidden = yard.boxes.copy(), yard.hidden.copy()
        for slot, box in boxes.items():
            if slot in hidden or not box.real or not box.number:
                continue
            key = box.number if field == 'box' else box.owner_code
            if key:
                known += 1
            if key == value:
                matches.append((f'{block}{slot:04d}', box.number))
    matches.sort()
    start = (page-1)*limit
    return dict(total=len(matches), page=page, pageSize=limit, available=bool(known),
                rows=[dict(slot=slot, box=number) for slot, number in matches[start:start+limit]])


def query_args(params):
    kind = params.get('hdt')
    if kind not in ROUTES:
        raise ValueError('未知报表')
    if kind == 'box':
        value = params.get('box', '').upper()
        if re.fullmatch(r'[A-Z]{4}[0-9]{7}', value):
            return kind, dict(iycCntrno=value)
        if re.fullmatch(r'[A-Z0-9]{2}[0-9]{2}[1-9][1-9]', value):
            return kind, dict(iycYlocation=value)
        raise ValueError('请输入完整箱号或六位场位')
    machine = params.get('machine', '').upper()
    if not (TRUCK_ID.fullmatch(machine) if kind=='truckJobs' else re.fullmatch(r'[A-Z0-9_-]{1,32}', machine)):
        raise ValueError('设备号无效')
    shift = params.get('shift', '')
    if shift not in ('day','night','full') or (kind == 'truckJobs' and shift == 'full'):
        raise ValueError('工班无效')
    day = datetime.strptime(params.get('date',''), '%Y-%m-%d').replace(tzinfo=SHANGHAI)
    start = day + timedelta(hours=20 if shift == 'night' else 8)
    end = start + timedelta(hours=24 if shift == 'full' else 12) - timedelta(seconds=1)
    if kind == 'fuel':
        return kind, dict(rtgNo=machine, startDate=day.date().isoformat(), endDate=day.date().isoformat())
    args = dict(startTime=start.strftime('%Y-%m-%d %H:%M:%S'), endTime=end.strftime('%Y-%m-%d %H:%M:%S'))
    if kind == 'truckJobs':
        return kind, dict(oisTrkNoBatch=machine, oisOpstatus='8',
                          oisCompletionTimeStartTime=args['startTime'], oisCompletionTimeEndTime=args['endTime'])
    if kind == 'qcMoves':
        return kind, dict(oisGcraneno=machine, oisOpstatus='3', **args)
    args['deviceNo' if kind == 'wait' else 'machNos'] = machine
    return kind, args


def fetch_page(kind, args, page):
    # Loaded via the same services path as port_yard_clearance in the full monitor.
    from iecs_quay_tasks import TianjiConnection, _response
    body = args if kind == 'wait' else dict(args, page=page, rows=500 if kind=='qcMoves' else 100)
    with closing(TianjiConnection()) as conn:
        route = TRUCK_ARCHIVE if kind == 'truckArchive' else ROUTES[kind]
        conn.request('POST', '/monitor/' + route, json.dumps(body),
                     {'Content-Type':'application/json', 'Accept':'application/json'})
        result = _response(conn, 'report')
    if str(result.get('resultCode')) != '200':
        raise RuntimeError('IECS 查询失败')
    data = result.get('resultData')
    if kind == 'wait' and isinstance(data, list):
        return data, len(data)
    if not isinstance(data, dict) or not isinstance(data.get('rows'), list):
        raise RuntimeError('IECS 返回格式异常')
    total = str(data.get('total'))
    if not total.isdecimal() or len(total) > 8:
        raise RuntimeError('IECS 分页异常')
    return data['rows'], int(total)


def _truck_time(value):
    if not value:
        return None
    stamp = datetime.fromisoformat(str(value))
    if stamp.tzinfo is None:
        stamp = stamp.replace(tzinfo=SHANGHAI)
    return int(stamp.timestamp()*1000)


def _truck_page_rows(kind, args):
    records = {}
    for page in range(1, 11):
        batch, total = fetch_page(kind, args, page)
        if len(batch) > 100:
            raise RuntimeError('车辆任务分页异常')
        before = len(records)
        for item in batch:
            if not isinstance(item, dict) or item.get('oisTrkno') != args['oisTrkNoBatch']:
                raise RuntimeError('车辆归属不匹配')
            ident = str(item.get('oisOpinstridId') or '')
            if not re.fullmatch(r'[A-Za-z0-9_-]{1,64}', ident) or str(item.get('oisOpstatus')) != '8':
                raise RuntimeError('车辆指令编号或状态异常')
            records[ident] = item
        if len(records) >= total or len(records) == before:
            break
        time.sleep(.25)
    return records, len(records) != total


def read_truck_jobs(args):
    # Recently completed rows and archived rows overlap. Some executed
    # instructions have a departure but no completion and only appear when
    # querying by dispatch. Never count a placeholder without either event.
    start = _truck_time(args['oisCompletionTimeStartTime'])
    stop = _truck_time(args['oisCompletionTimeEndTime']) + 1000
    dispatch = {k.replace('CompletionTime','DispatchTime'):v for k,v in args.items()}
    records = {}
    partial = False
    succeeded = 0
    for kind, filters in [('truckJobs',args), ('truckJobs',dispatch), ('truckArchive',args)]:
        try:
            batch, incomplete = _truck_page_rows(kind, filters)
            for ident, item in batch.items():
                end = _truck_time(item.get('oisCompletionTime'))
                departure = _truck_time(item.get('oisDepartureTime'))
                sent = _truck_time(item.get('oisDispatchTime'))
                if end is None and (filters is not dispatch or not departure or not sent or not start <= sent < stop):
                    continue
                if not start <= (end or departure) < stop:
                    continue
                if ident in records and (records[ident]['end'] or not end):
                    continue
                seq = str(item.get('oisOpinstrSeq') or '')
                if end and departure and departure > end:
                    departure = None
                # Both legs often have the same dispatch and completion.
                # Dispatch alone is not a reliable start for the second leg.
                begin = departure or (sent if seq == '1' and sent and sent <= end else None)
                records[ident] = dict(
                    id=ident, type=str(item.get('oisOpmode') or '')[:20],
                    leg=seq if seq in ('1','2') else '', pair=str(item.get('oisRelId') or '')[:64],
                    start=begin, end=end, dispatched=sent, departed=bool(departure),
                    target=str(item.get('oisYlocation') or '')[:32],
                    box=str(item.get('oisCntrNo') or '')[:32], size=str(item.get('oisContainerSize') or '')[:8])
            partial |= incomplete
            succeeded += 1
        except (RuntimeError, ValueError, OverflowError, OSError, http.client.HTTPException):
            partial = True
    if not succeeded:
        raise RuntimeError('车辆工班查询失败')
    # When IECS assigns both legs the same completion, use the departure
    # of the second leg as the boundary. Keep the actual completion intact.
    second = {r['pair']:r for r in records.values() if r['pair'] and r['leg']=='2' and r['departed']}
    for row in records.values():
        other = second.get(row['pair'])
        if (row['leg']=='1' and other and row['start'] and row['end'] and row['end']==other['end']
                and row['start'] < other['start'] < row['end']):
            row['legEnd'] = other['start']
    rows = sorted(records.values(), key=lambda r:(r['start'] or r['end'],r['id']))
    return dict(rows=rows, total=len(rows), partial=partial, at=int(time.time()*1000))


def read_qc_moves(args):
    """The monitor can ignore date filters. Allow only matching completed moves."""
    start, stop = _truck_time(args['startTime']), _truck_time(args['endTime'])+1000
    moves = {}
    for page in range(1,5):
        batch,total = fetch_page('qcMoves',args,page)
        if len(batch)>500:
            raise ValueError('岸桥分页异常')
        for row in batch:
            if (not isinstance(row,dict) or row.get('oisGcraneno')!=args['oisGcraneno']
                    or str(row.get('oisOpstatus'))!='3'):
                raise ValueError('岸桥指令条件不匹配')
            end = _truck_time(row.get('oisCompletionTime'))
            ident = str(row.get('oisOpinstridId') or '')
            if not end or not start<=end<stop or not re.fullmatch('[A-Za-z0-9_-]{1,64}',ident):
                continue
            move = dict(id=ident,end=end)
            generated = _truck_time(row.get('oisGentm'))
            if generated and 0<=end-generated<=86400000:
                move['seconds'] = (end-generated)//1000
            slot = str(row.get('oisVlocation') or '')
            if re.fullmatch('[0-9]{6,7}',slot) and not slot.startswith('9999'):
                move['slot'] = slot
            truck = str(row.get('oisTruckNo') or row.get('oisTrkno') or '')
            if re.fullmatch('[A-Za-z0-9_-]{1,32}',truck):
                move['truck'] = truck
            moves[ident] = move
        if not batch or page*500>=total:
            break
        time.sleep(.25)
    return dict(rows=list(moves.values()), partial=page*500<total, at=int(time.time()*1000))


def read_report(kind, args):
    if kind == 'qcMoves':
        return read_qc_moves(args)
    if kind == 'truckJobs':
        return read_truck_jobs(args)
    rows = []
    seen = set()
    for page in range(1, 11):
        batch, total = fetch_page(kind, args, page)
        if len(batch) > 1000 or not all(isinstance(r, dict) for r in batch):
            raise RuntimeError('IECS 明细异常')
        for item in batch:
            if kind == 'box':
                if not all(str(item.get(k,'')).strip().upper() == v for k,v in args.items()):
                    raise RuntimeError('在场箱筛选条件不匹配')
            else:
                name = next((item.get(k) for k in ('macNo','machNo','icwsMachMo','rtgNo','deviceNo')
                             if item.get(k)), None)
                if name == '合计' and kind == 'wait':
                    continue
                if name != (args.get('machNos') or args.get('deviceNo') or args.get('rtgNo')):
                    raise RuntimeError('设备归属不匹配')
                if kind in ('rtg','qc'):
                    stamp = str(item.get('oisCompletionTimeStr','')).replace('T',' ')[:19]
                    if not args['startTime'] <= stamp <= args['endTime']:
                        raise RuntimeError('作业时间不在指定工班')
            row = {k:str(item[k])[:100] for k in FIELDS[kind] if type(item.get(k)) in (int,float,str)}
            if kind=='rtg':
                # Only enrich a completed report with fields from that same
                # instruction. Never substitute the container's current slot.
                for field in ('oisYlocation','oisFromloc','oisToloc'):
                    address = str(item.get(field) or '').strip().upper()
                    if re.fullmatch('[A-Z0-9]{2}[0-9]{2}[1-6][1-9]',address):
                        row[field] = address
                truck = str(item.get('oisTruckNo') or item.get('oisTrkno') or '')
                if re.fullmatch('[A-Za-z0-9_\u4e00-\u9fff-]{1,32}',truck):
                    row['truck'] = truck
                try:
                    generated = _truck_time(item.get('oisGentm') or item.get('oisGentmStr'))
                    completed = _truck_time(stamp)
                    if generated and 0<=completed-generated<=86400000:
                        row['seconds'] = (completed-generated)//1000
                except (ValueError,OverflowError,OSError):
                    pass
            if kind in ('rtg','qc'):
                identity = (row.get('oisOpinstridId'), row.get('oisCntrNo'), stamp)
                if identity in seen:
                    continue
                seen.add(identity)
            rows.append(row)
        if kind == 'wait' or len(rows) >= total or not batch or kind == 'box':
            break
        time.sleep(.25)
    if kind in ('rtg','qc'):
        rows.sort(key=lambda item:item['oisCompletionTimeStr'])
    if kind == 'wait':
        total = len(rows)
    return dict(rows=rows, total=total, partial=len(rows)!=total, at=int(time.time()*1000))


class Reports:
    """Per-monitor scheduler. Kit's update thread never waits for the gateway."""
    def __init__(self):
        self.lock = asyncio.Lock()
        self.cache = {}
        self.track_lock = asyncio.Lock()
        self.tracks = {}
        from port_hdt_eta import LivePlans
        self.live_plans = LivePlans()

    async def query(self, params):
        kind, args = query_args(params)
        key = kind, tuple(args.items())
        async with self.lock:
            now = time.monotonic()
            self.cache = {k:v for k,v in self.cache.items() if now < v[0]}
            if key in self.cache and not (kind == 'box' and params.get('refresh')=='1'):
                return self.cache[key][1]
            result = await asyncio.to_thread(read_report, kind, args)
            if len(self.cache) >= 64:
                self.cache.pop(next(iter(self.cache)))
            self.cache[key] = time.monotonic() + (8 if kind == 'box' else 30), result
            return result


TRUCK_FIELDS = 'x y speed task type target road mode load'.split()
TruckPoint = namedtuple('TruckPoint', TRUCK_FIELDS + ['model','block','area','size'])


def truck_road(row):
    info = row.get('info') or {}
    lane = row.get('work_lane') or {}
    return (row.get('bridge') or row.get('quay') or
            (str(lane['block'])+' 作业道' if lane.get('block') else row.get('roadName') or info.get('reportedRoad')))


def truck_point(row, speed, tasks):
    """Project only the fields needed to reconstruct a vehicle's observed trips."""
    info = row.get('info') or {}
    ident = info.get('taskId')
    items = tasks.get('items', ()) if tasks and tasks.get('state') == 'active' else ()
    job = next((t for t in items if ident and t.get('id') == ident), {})
    if not ident and len(items) == 1:
        job = items[0]
    load = str(info.get('withContainer', ''))
    model, block, area, size = analytics.vehicle_context(row, job)
    return TruckPoint(x=round(row['x'],1), y=round(row['y'],1), speed=speed,
                      model=model, block=block, area=area, size=size,
                      task=ident or job.get('id'), type=job.get('type') or info.get('taskType'),
                      target=job.get('target') or job.get('to'), road=truck_road(row), mode=info.get('workingMode'),
                      load=True if load in ('1','Y') else False if load in ('0','N') else None)


class TrackHistory:
    """Ten-second samples, up to 24 hours, 64 MiB of map frames and 200k vehicle points."""
    def __init__(self):
        self.frames = deque()
        self.size = 0
        self.last = 0
        self.previous = {}
        self.metrics = {}
        self.cranes = {}
        self.shift = None
        self.crane_shifts = {}
        self.truck_frames = deque()
        self.truck_count = 0
        self.rtgs = RtgHistory()

    def interrupt(self):
        """Never count displacement, waiting or lock edges across a suspended feed."""
        self.previous={}
        self.cranes={}
        self.last=0
        self.rtgs.interrupted=True

    def sample(self, rows, now, tasks=None):
        self.rtgs.sample(rows,now,tasks)
        if now - self.last < 10 and now >= self.last:
            return
        if now < self.last:
            self.__init__()
        # 08:00 / 20:00 Shanghai coincide with 00:00 / 12:00 UTC.
        start = (int(now)//43200)*43200000
        if start != self.shift:
            self.metrics = {}
            self.cranes = {}
            self.previous = {}
            self.shift = start
        dt = now - self.last
        self.last = now
        if start not in self.crane_shifts:
            self.crane_shifts = {s:v for s,v in self.crane_shifts.items() if s >= start-86400000}
            self.crane_shifts[start] = dict(first=int(now*1000), rows={})
        summary = self.crane_shifts[start]
        summary['last'] = int(now*1000)
        points, cranes, trucks = {}, {}, {}
        for key,row in rows.items():
            if row.get('offSurface') or row.get('info',{}).get('trackingState') == 'held':
                continue
            x, y = row.get('x'), row.get('y')
            if any(type(v) not in (int,float) or not math.isfinite(v) for v in (x,y)):
                continue
            prior = self.previous.get(key)
            speed = None
            if prior and 0 < dt <= 20:
                distance = math.hypot(x-prior[1],y-prior[2])
                if distance/dt < 25:
                    speed = round(distance*3.6/dt,1)
                    metric = self.metrics.setdefault(key,dict(distance=0,seconds=0,still=0,waiting=0))
                    metric['distance'] += distance
                    metric['seconds'] += dt
                    if distance < .8:
                        metric['still'] += dt
                        metric['waiting'] += dt
                    else:
                        metric['waiting'] = 0
            if speed is None and key in self.metrics:
                self.metrics[key]['waiting'] = 0
            points[key] = [row['model'],round(x,1),round(y,1),speed]
            if row['model'] in ('ITK', 'OTK', 'AIV') and (row.get('info') or {}).get('trackingState') not in ('stale','pending'):
                current_task = (tasks or {}).get(key)
                if current_task and (current_task.get('model') != row['model'] or
                                     not 0 <= now*1000-current_task.get('updated',0) < 12000):
                    current_task = None
                valid = (self.truck_frames and key in self.truck_frames[-1][1] and not row.get('positionReset')
                         and self.truck_frames[-1][1][key].model == row['model'])
                trucks[key] = truck_point(row, speed if valid else None, current_task)
            if row['model'] in ('RTG','QC'):
                info = row.get('info') or {}
                motion = row.get('motion') or {}
                received = (row.get('plc') or {}).get('received') or 0
                if motion.get('state') != 'live' or not 0 <= now*1000-received < 3000:
                    motion = {}
                pose = (motion.get('hoist_m'), motion.get('trolley_m'), motion.get('locked'))
                cranes[key] = pose
                prev = self.cranes.get(key)
                pair = None
                if speed is not None and prev and None not in pose and None not in prev:
                    metric = self.metrics[key]
                    metric['plcSeconds'] = metric.get('plcSeconds',0) + dt
                    idle = speed < .3 and abs(pose[0]-prev[0]) < .05 and abs(pose[1]-prev[1]) < .05 and pose[2]==prev[2]
                    pair = idle, pose[2] and not prev[2]
                    if idle:
                        metric['idle'] = metric.get('idle',0) + dt
                    else:
                        metric.setdefault('idle',0)
                    metric['lifts'] = metric.get('lifts',0) + int(pose[2] and not prev[2])
                report = (tasks or {}).get(key) or {}
                items = report.get('items') or ()
                job = items[0] if (len(items)==1 and report.get('state')=='active' and
                                   report.get('model')==row['model'] and 0 <= now*1000-report.get('updated',0) < 12000) else {}
                if key not in summary['rows']:
                    summary['rows'][key] = analytics.crane_record(key, row['model'])
                analytics.sample_crane(summary['rows'][key], motion, pair, speed, dt, now-start/1000,
                                       job, info.get('rtgType'))
                if speed is not None and row['model']=='QC':
                    mode = {'全自动':'auto','自动':'auto','远控':'remote','远程':'remote',
                            '半自动':'semi','人工':'manual','手动':'manual'}.get(info.get('qcWorkType'))
                    if mode:
                        self.metrics[key][mode] = self.metrics[key].get(mode,0)+dt
                elif speed is not None and str(info.get('sosWorkMode')) in ('1','2','3','4'):
                    mode = 'mode'+str(info['sosWorkMode'])
                    self.metrics[key][mode] = self.metrics[key].get(mode,0)+dt
        self.cranes = cranes
        self.previous = points
        frame = json.dumps(points, separators=(',',':')).encode()
        self.frames.append((int(now*1000),frame))
        self.size += len(frame)
        while self.frames and (self.size > 64*1024*1024 or now*1000-self.frames[0][0] > 86400000):
            self.size -= len(self.frames.popleft()[1])

        # Separate, bounded index so a single-vehicle lookup never decodes the
        # whole port history or exposes task data on the shared tracks feed.
        stamp = int(now*1000)
        self.truck_frames.append((stamp, trucks))
        self.truck_count += len(trucks)
        while self.truck_frames and (self.truck_count > 200000 or stamp-self.truck_frames[0][0] > 86400000):
            self.truck_count -= len(self.truck_frames.popleft()[1])

    def truck(self, params):
        key = params.get('vehicle','')
        if not key.startswith('vehicle/') or not 8 < len(key) <= 108:
            raise ValueError('无效车辆')
        start = analytics.shift_start(params)
        cursor = int(params.get('cursor',0))
        frames = list(self.truck_frames)
        samples = [dict(at=ts, **dict(zip(TRUCK_FIELDS, points[key]))) for ts,points in frames
                   if cursor < ts and start <= ts < start+43200000 and key in points]
        return dict(first=frames[0][0] if frames else None, samples=samples)

    def read(self, cursor):
        frames = list(self.frames)
        if not frames:
            return dict(frames=[])
        first,last = frames[0][0],frames[-1][0]
        if cursor is None:
            return dict(first=first,last=last,frames=[[last,self.previous]],
                        metrics={k:dict(v) for k,v in self.metrics.copy().items() if k in self.previous})
        start = int(cursor)
        selected = [(ts,data) for ts,data in frames if ts >= start][:36]
        return dict(first=first,last=last,frames=[[ts,json.loads(data)] for ts,data in selected])
