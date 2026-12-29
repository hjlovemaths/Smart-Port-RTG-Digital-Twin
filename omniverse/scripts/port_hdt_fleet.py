"""Compact admin overview of ITK, OTK and AIV. No per-vehicle detail polling."""
import math
import re


TRUCK_ID = re.compile(r'(?:[A-Z0-9_-]{1,32}|[\u4e00-\u9fff][A-Z][A-Z0-9]{5,6})')


def energy_percent(value):
    """IECS energyLevel is already a percentage. Zero is a valid reading."""
    if isinstance(value,str):
        value=value.strip().removesuffix('%').strip()
        if not re.fullmatch(r'[0-9]+(?:\.[0-9]+)?',value):
            return None
        value=float(value)
    if type(value) in (float,int) and 0<=value<=100:
        return round(value,1)
    return None


def _job(row, tasks, now):
    info = row.get('info') or {}
    ident = info.get('taskId')
    if (not tasks or tasks.get('model') != row['model'] or tasks.get('state') != 'active'
            or not 0 <= now-tasks.get('updated',0) < 12000):
        return {}
    if ident and tasks.get('reported') != ident:
        return {}
    items = [job for job in tasks.get('items',()) if not ident or job.get('id') == ident]
    return items[0] if len(items)==1 else {}


def _load(info, deck, job):
    signal = str(info.get('withContainer','')).upper()
    # ITK may keep reporting 0 after a measured handoff. The deck controller
    # expires those loads independently and identifies route-based estimates.
    if signal in ('0','N') and deck.get('source') not in ('handoff','route','contact'):
        return '无'
    if signal not in ('1','Y') and not deck:
        return '未知'
    location = str(info.get('containerLocation',''))
    if deck.get('count')==2 or deck.get('slot')=='both':
        return '双小箱'
    if signal in ('1','Y') and location in ('1','2'):
        return '前小箱' if location=='1' else '后小箱'
    if deck.get('slot') in ('front','rear') and deck.get('slot_source')!='default':
        return '前小箱' if deck['slot']=='front' else '后小箱'
    if not deck.get('estimated_size') and str(deck.get('size')) in ('40','45'):
        return '单大箱'
    # A reported location of 3 alone is ambiguous between one long box and twins.
    if job.get('size')=='20*2' or (job.get('size')=='20' and job.get('secondSize')=='20'):
        return '双小箱'
    if job.get('size') in ('40','45'):
        return '单大箱'
    return {'front':'前小箱','rear':'后小箱'}.get(job.get('deckSlot'),'未知')


def _place(row, job):
    lane = row.get('work_lane') or {}
    road = str(row.get('roadName') or (row.get('info') or {}).get('reportedRoad') or '')
    if road.isdecimal():
        road = ''
    block = lane.get('block') or str(row.get('site') or '').removeprefix('Yard_')
    bay = lane.get('bay')
    if not re.fullmatch('[0-9A-Z]{2}',block):
        block = ''
    if job.get('stage') in ('驶入锁钮机','到达锁钮机','到达锁钮作业位置','拆装锁钮完成'):
        return '锁钮机作业道', '锁钮机作业道'
    if '锁钮' in road or '锁扭' in road:
        group = '锁钮机作业道'
    elif row.get('junction') or '路口' in road:
        group = '路口道路'
    elif row.get('bridge') or '引桥' in road:
        group = '引桥路'
    elif row.get('quay') or '前沿' in road or '岸区' in road:
        group = '岸区作业道'
    elif road.startswith(('经','径')):
        group = '经路'
    elif road.startswith('纬'):
        group = '纬路'
    elif block or '作业道' in road or '作业路' in road or '堆区通道' in road:
        group = '堆区作业道'
    elif road:
        group = '内部路'
    elif row.get('in_yard'):
        group = '堆区作业道'
    else:
        group = '未知'
    label = block+' 堆'+(' '+str(bay).zfill(2)+' 贝' if bay else '') if block else road
    return group, label or (group if group!='未知' else '')


def _faults(info):
    # Communication codes, map adjustments and missing poses are not INS faults.
    message = str(info.get('colorMsg') or '')+' '+str(info.get('locationStatus') or '')
    faults = []
    if re.search(r'惯(?:性导航|导)(?:系统|设备|信号)?(?:异常|故障|错误|失效|丢失)',message):
        faults.append('惯导错误')
    if (info.get('locationLose')=='Y' or str(info.get('coordinateState'))=='0'
            or re.search(r'(?:定位|GPS|GNSS)(?:系统|设备|信号)?(?:异常|故障|错误|失效|丢失)',message,re.I)):
        faults.append('定位错误')
    return faults


class VehicleFleet:
    def __init__(self):
        self.fixes = {}
        self.last = None
        self.snapshot = None

    def update(self, rows, roster, tasks, link, now):
        """Use adjacent accepted metre positions, not an assumed raw speed unit."""
        if self.last is not None and 0 <= now-self.last < 1 and link==self.snapshot['link']:
            return
        subscribed = link=='subscribed'
        vehicles = {}
        fixes = {}
        for key,row in rows.items():
            model = row['model']
            if model not in ('ITK','OTK','AIV'):
                continue
            info = row.get('info') or {}
            held = info.get('trackingState')=='held'
            if model=='OTK' and (held or row.get('offSurface') or info.get('trackingState') in ('stale','pending')):
                continue
            comm = info.get('aivCommstatus')
            online = None
            if subscribed and (held or comm is not None):
                online = not held and str(comm)=='1'
            item = dict(key=key, model=model, name=row['name'], online=online, available=subscribed and not held)
            vehicles[key] = item
            if held or not subscribed:
                continue
            job = _job(row,(tasks or {}).get(key),now*1000)
            task = str(job.get('type') or info.get('taskType') or '').strip().upper()
            item['task'] = {'LOAD':'装船','DSCH':'卸船','装船':'装船','卸船':'卸船','0':'无','无':'无'}.get(
                task, '其它' if task or info.get('taskId') else ('未知' if model=='OTK' else '无'))
            deck = row.get('deck_load') or {}
            item['load'] = _load(info,deck,job)
            if deck and (not deck.get('confirmed') or deck.get('estimated_size')) and item['load']!='无':
                item['estimated'] = True
            if model=='AIV':
                item['mode'] = str(info.get('workingMode',''))[:20]
                if online is not False and info.get('trackingState') not in ('stale','pending'):
                    item['energyLevel'] = energy_percent(info.get('energyLevel'))
            else:
                item['faults'] = _faults(info)
            if row.get('offSurface') or info.get('trackingState') in ('stale','pending'):
                continue
            item['area'], item['place'] = _place(row, job)
            stamp = row.get('poseStamp') or row.get('timestamp') or now*1000
            point = (row.get('x'),row.get('y'))
            if not all(type(v) in (int,float) and math.isfinite(v) for v in (*point,stamp)):
                continue
            previous = self.fixes.get(key)
            speed = None
            if previous and not row.get('positionReset') and model==previous[0]:
                dt = (stamp-previous[1])/1000
                if .2 <= dt <= 6:
                    velocity = math.dist(point,previous[2])/dt
                    if velocity < 25:
                        speed = round(velocity*3.6,1)
                elif dt==0:
                    speed = previous[3]
            if str(info.get('vehicleDrivingState'))=='0' or info.get('vehicleSpeed') in (0,'0','0.0'):
                speed = 0.
            item['speed'] = speed
            fixes[key] = (model,stamp,point,speed)
        for key,model in (roster or {}).items():
            if model in ('ITK','AIV') and key not in rows:
                vehicles[key] = dict(key=key,model=model,name=key.split('/')[-1],
                                     online=False if subscribed else None,available=False)
        self.fixes = fixes
        self.last = now
        self.snapshot = dict(link=link, directory=bool(roster), vehicles=list(vehicles.values()))
