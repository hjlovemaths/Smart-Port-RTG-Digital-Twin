"""Read-only, task-scoped Waisi replay. Never send arbitrary client paths to Kit."""
import asyncio
from contextlib import closing
from datetime import datetime, timezone, timedelta
from functools import lru_cache
import http.client
import json
import math
from pathlib import Path
import re
import time
from port_hdt_fleet import TRUCK_ID


SHANGHAI = timezone(timedelta(hours=8))
PATHS = {
    'active':'/monitor/iecsOperateInstrTrucks/selectIecsOperateInstrTrucksMonitorUnDonePage',
    'timed':'/monitor/iecsOperateInstructionsTmp/getAIVTackData',
    'track':'/monitor/iecsOperateInstrTrucks/getTrackData',
    'plan':'/monitor/iecsOperateInstrTrucks/selectLine',
}
MAX_POINTS = 12000
MAP_ROOT = Path(__file__).resolve().parents[2]/'doc/map/iecs'


def _read(source, body):
    from iecs_quay_tasks import TianjiConnection
    with closing(TianjiConnection()) as conn:
        conn.request('POST', PATHS[source], json.dumps(body),
                     {'Content-Type':'application/json', 'Accept':'application/json'})
        response = conn.getresponse()
        raw = response.read(4194305)
        if response.status != 200 or len(raw)>4194304:
            raise RuntimeError('轨迹查询失败')
        data = json.loads(raw)
    if source=='timed' and isinstance(data,list):
        return data
    if not isinstance(data,dict) or str(data.get('resultCode'))!='200':
        raise RuntimeError('轨迹查询失败')
    return data.get('resultData')


@lru_cache(maxsize=1)
def projection():
    from waigaoqiao_iecs import LocalENU
    return LocalENU(121.6457,31.3348)


def _point(lon,lat):
    lon,lat = float(lon),float(lat)
    if not (121.60<lon<121.69 and 31.30<lat<31.37):
        raise ValueError('超出港区')
    x,y = projection()((lon,lat))
    if abs(x)>1250 or abs(y)>1250:
        raise ValueError('超出底图范围')
    return round(x,2),round(y,2)


@lru_cache(maxsize=1)
def _roads():
    from waigaoqiao_iecs import shapefile_features
    names = {r['rvid']:r.get('roadname') for r,_ in shapefile_features(MAP_ROOT/'road_vector.shp')}
    cells = {}
    for row,parts in shapefile_features(MAP_ROOT/'lane_vector.shp'):
        name=names.get(row['rvid'])
        if not name or row.get('dummy')!='2':
            continue
        for part in parts:
            coords=[projection()(p) for p in part]
            for (x,y),(u,v) in zip(coords,coords[1:]):
                length=math.hypot(u-x,v-y)
                if length<.01:
                    continue
                leg=(x,y,(u-x)/length,(v-y)/length,length,name)
                for i in range(math.floor((min(x,u)-10)/25),math.floor((max(x,u)+10)/25)+1):
                    for j in range(math.floor((min(y,v)-10)/25),math.floor((max(y,v)+10)/25)+1):
                        cells.setdefault((i,j),[]).append(leg)
    return cells


def _road(x,y):
    best,label=10.,None
    for sx,sy,a,b,length,name in _roads().get((math.floor(x/25),math.floor(y/25)),()):
        t=max(0.,min(length,(x-sx)*a+(y-sy)*b))
        d=math.hypot(x-sx-t*a,y-sy-t*b)
        if d<best:
            best,label=d,name
    return label


def _stamp(value):
    if str(value).isdigit():
        return int(value)
    dt=datetime.fromisoformat(str(value))
    return int((dt if dt.tzinfo else dt.replace(tzinfo=SHANGHAI)).timestamp()*1000)


def timed_points(data, machine, job, start, end):
    if not isinstance(data,list) or len(data)>MAX_POINTS:
        return []
    by_time={}
    for item in data:
        if not isinstance(item,dict):
            continue
        if any(item.get(k) and item[k]!=machine for k in ('vehicleNo','trkTrkno','machNo')):
            raise ValueError('轨迹归属不匹配')
        if item.get('taskId') and str(item['taskId'])!=job['id']:
            continue
        try:
            ts=_stamp(item.get('timestamp') or item.get('ts') or item.get('time') or item.get('curTime'))
            if start<=ts<=end:
                x,y=_point(item['longitude'],item['latitude'])
                by_time[ts]=dict(at=ts,x=x,y=y,mode=str(item.get('workingMode') or '')[:24] or None)
        except (KeyError,TypeError,ValueError,OverflowError):
            continue
    return [by_time[t] for t in sorted(by_time)]


def line_points(line,start,end):
    """IECS polylines have no clock. Distribute time by arc length, explicitly estimated."""
    if not isinstance(line,str):
        return []
    parts=line.split()
    if not 2<=len(parts)<=MAX_POINTS:
        return []
    coords=[]
    length=0.
    for part in parts:
        x,y=_point(*part.split(','))
        if coords:
            distance=math.hypot(x-coords[-1][0],y-coords[-1][1])
            if distance<.05:
                continue
            length+=distance
        coords.append((x,y,length))
    if length<1 or length>15000:
        return []
    duration=end-start
    if duration<=0 or length/duration>=.025:
        return []
    # Densify long straight sections only, so the clock and road labels can
    # advance without confusing a sparse polyline with a gap in telemetry.
    points=[]
    for (x,y,d),(u,v,e) in zip(coords,coords[1:]):
        count=max(1,math.ceil((e-d)/8),math.ceil(duration*(e-d)/length/10000))
        if count+len(points)>=MAX_POINTS:
            return []
        for i in range(count):
            t=i/count
            at=start+round(duration*(d+t*(e-d))/length)
            if not points or at>points[-1]['at']:
                points.append(dict(at=at,x=round(x+t*(u-x),2),y=round(y+t*(v-y),2)))
    points.append(dict(at=end,x=coords[-1][0],y=coords[-1][1]))
    return points


@lru_cache(maxsize=1)
def _bay_stops():
    """Surveyed lane projection of each bay, independent of the live USD stage."""
    from waigaoqiao_iecs import shapefile_features
    stops={}
    for row,_ in shapefile_features(MAP_ROOT/'obj_bayposition.shp'):
        try:
            stops[row['area']+row['bayno']]=_point(*row['projpt'].split())
        except (KeyError,TypeError,ValueError):
            continue
    return stops


def _plan_points(lines,job,start,end):
    if not isinstance(lines,list) or not lines:
        return [],False
    # Both legs carry the same yard slot. Only the yard-bound leg ends there.
    target=str(job.get('target') or '').strip().upper()
    stop=None
    if ((job.get('type'),job.get('leg')) in (('DSCH','2'),('LOAD','1'))
            and re.fullmatch(r'[A-Z0-9]{2}[0-9]{2}(?:[A-Z0-9][1-9])?',target)):
        try:
            stop=_bay_stops().get(target[:4])
        except (OSError,ValueError):
            pass
    first=[]
    # selectLine may return alternatives or partial lines. Never join them.
    for line in lines:
        try:
            points=line_points(line,start,end)
        except (TypeError,ValueError,OverflowError):
            continue
        if not points:
            continue
        # Same endpoint tolerance as live ETA.
        if stop is None or math.dist(stop,(points[-1]['x'],points[-1]['y']))<=35:
            return points,False
        if not first:
            first=points
    return first,bool(first)


def annotate(points, source):
    previous=None
    usable=False
    for p in points:
        if not p.get('road'):
            p['road']=_road(p['x'],p['y'])
        valid=source!='session' or p.get('speed') is not None
        p['speed']=None
        if previous:
            dt=(p['at']-previous['at'])/1000
            dx,dy=p['x']-previous['x'],p['y']-previous['y']
            distance=math.hypot(dx,dy)
            if valid and 0<dt<=20 and distance<25*dt:
                usable=True
                p['speed']=round(distance*3.6/dt,2)
                if distance>.15:
                    previous['heading']=round(math.degrees(math.atan2(dx,dy))%360,2)
        previous=p
    heading=next((p['heading'] for p in points if 'heading' in p),0.)
    for p in points:
        heading=p.setdefault('heading',heading)
    return points if usable else []


def fetch_track(machine,model,job,local):
    start,end=job.get('start'),job.get('legEnd') or job.get('end')
    params=dict(trkTrkno=machine,trkType=model,taskId=job['id'])
    window=start and end and 0<end-start<=7200000
    sources=['timed','session','track','plan'] if window else ['session']
    failed=partial=False
    for source in sources:
        try:
            if source=='session':
                points=[dict(p) for p in local if str(p.get('task'))==job['id'] or
                        (window and not p.get('task') and start<=p['at']<=end)]
            elif source=='timed':
                raw=_read(source,dict(params,startTime=start,endTime=end))
                points=timed_points(raw,machine,job,start,end)
            elif source=='plan':
                points,partial=_plan_points(_read(source,{'taskId':job['id']}),job,start,end)
            else:
                points=line_points(_read(source,params),start,end)
            if annotate(points,source):
                if partial:
                    return dict(source=source,points=points,partialPlan=True)
                return dict(source=source,points=points)
        except (TypeError,ValueError,RuntimeError,OSError,http.client.HTTPException,OverflowError):
            failed=True
    return dict(source='none',points=[],failed=failed)


def session_track(monitor,params):
    """Use the same isolated USD player for local tasks and shift-only tracks."""
    machine=params.get('machine','')
    key='vehicle/'+machine
    model=monitor.rows.get(key,{}).get('model')
    task=params.get('task','')
    if model not in ('ITK','OTK','AIV') or not task or len(task)>128:
        raise ValueError('无效车辆或任务')
    frames=monitor.history.truck(dict(vehicle=key,date=params.get('date',''),shift=params.get('shift','')))
    samples=[]
    skipped=False
    for p in frames['samples']:
        if task!='*' and str(p.get('task') or '')!=task:
            skipped=True
            continue
        if skipped:
            p['speed']=None
        samples.append(p)
        skipped=False
    points=annotate(samples,'session')
    result=dict(points=points,source='session')
    if points:
        result['ticket']=monitor.replay.offer(machine,model,dict(id=task),result)
    return result


async def query_track(reports,monitor,params):
    machine=params.get('machine','')
    task=params.get('task','')
    if not TRUCK_ID.fullmatch(machine) or not re.fullmatch(r'[A-Za-z0-9_-]{1,64}',task):
        raise ValueError('参数错误')
    key='vehicle/'+machine
    model=monitor.rows.get(key,{}).get('model')
    if model not in ('ITK','OTK','AIV'):
        raise ValueError('无效车辆')
    shift=dict(machine=machine,date=params.get('date',''),shift=params.get('shift',''))
    report=await reports.query(dict(hdt='truckJobs',**shift))
    job=next((row for row in report['rows'] if row['id']==task),None)
    if not job:
        raise ValueError('工班任务不匹配')
    local=monitor.history.truck(dict(vehicle=key,**shift))['samples']
    cache_key=(machine,model,task,job['start'],job.get('legEnd'),job['end'],
               job.get('type'),job.get('leg'),job.get('target'))
    async with reports.track_lock:
        now=time.monotonic()
        reports.tracks={k:v for k,v in reports.tracks.items() if v[0]>now}
        if cache_key in reports.tracks:
            return reports.tracks[cache_key][1]
        result=await asyncio.to_thread(fetch_track,machine,model,job,local)
        if result['points']:
            result['ticket']=monitor.replay.offer(machine,model,job,result)
        if len(reports.tracks)>=12:
            reports.tracks.pop(next(iter(reports.tracks)))
        reports.tracks[cache_key]=(now+(300 if result['source'] in ('timed','track') else 30),result)
        return result
