"""Read-only, current-leg truck ETA. No client-supplied geography or task lookup."""
import asyncio
from collections import OrderedDict
import http.client
import math
import re
import time

from port_hdt_tracks import MAX_POINTS, _point, _read, _road, _stamp


def _time(raw):
    if not raw:
        return None
    try:
        return _stamp(raw)
    except (ValueError,TypeError,OverflowError):
        return None


def current_job(machine, now):
    data = _read('active',dict(oisTrkNoBatch=machine,oisOpstatus='3',page=1,rows=10))
    if not isinstance(data,dict) or not isinstance(data.get('rows'),list):
        raise RuntimeError('在途指令查询失败')
    rows = data['rows']
    if not rows:
        return None
    if len(rows)!=1 or str(data.get('total',1))!='1':
        raise ValueError('在途指令不唯一')
    row = rows[0]
    if not isinstance(row,dict) or row.get('oisTrkno')!=machine or str(row.get('oisOpstatus'))!='3':
        raise ValueError('车辆指令不匹配')
    ident = str(row.get('oisOpinstridId') or '')
    leg = str(row.get('oisOpinstrSeq') or '')
    start = _time(row.get('oisDepartureTime'))
    if (not re.fullmatch('[A-Za-z0-9_-]{1,64}',ident) or leg not in ('1','2')
            or not start or not -1000<=now-start<12*3600000):
        return None
    arrival = _time(row.get('oisTaskPreArriveTime'+leg))
    if arrival is not None and not start<=arrival<=start+7200000:
        arrival = None
    equipment = row.get('oisLoadMachNo' if leg=='1' else 'oisUnLoadMachNo')
    operation = str(row.get('oisOpmode') or '')[:16]
    yard = (operation,leg) not in (('DSCH','1'),('LOAD','2'))
    job = dict(id=ident,leg=leg,start=start,type=operation,
               ship=str(row.get('vslCnname') or row.get('vslEnname') or '')[:48],
               target=str(row.get('oisYlocation') or '')[:12] if yard else '',equipment=str(equipment or '')[:24],
               stage=str(row.get('oisPlanType') or '已发车')[:32],arrival=arrival)
    return job, row.get('oisToloc')


def _target(raw):
    try:
        return _point(*str(raw).split(','))
    except (ValueError,TypeError,OverflowError):
        return None


def _build(line):
    # Split sparse IECS polylines so road labels also change on long straights.
    parts=line.split()
    if not 2<=len(parts)<=MAX_POINTS:
        return None
    points=[]
    for value in parts:
        end=_point(*value.split(','))
        if not points:
            points.append((*end,0.,None))
            continue
        x,y,d,_=points[-1]
        distance=math.dist((x,y),end)
        if distance<.05:
            continue
        count=math.ceil(distance/10.)
        if d+distance>15000 or len(points)+count>MAX_POINTS:
            return None
        for i in range(1,count+1):
            t=i/count
            a,b=x+t*(end[0]-x),y+t*(end[1]-y)
            road=_road((a+points[-1][0])/2,(b+points[-1][1])/2)
            points.append((a,b,d+t*distance,road or '未匹配道路'))
    return points if points[-1][2]>=1 else None


def project(points,x,y,heading=None,minimum=0.):
    """Find a point on the line, not merely the nearest reported vertex."""
    best=None
    for i in range(1,len(points)):
        a,b=points[i-1],points[i]
        if b[2]<minimum:
            continue
        length=b[2]-a[2]
        u,v=(b[0]-a[0])/length,(b[1]-a[1])/length
        t=min(length,max(0.,(x-a[0])*u+(y-a[1])*v))
        px,py=a[0]+t*u,a[1]+t*v
        gap=math.hypot(x-px,y-py)
        penalty=0. if heading is None else 2.*(1.-math.cos(math.radians(heading)-math.atan2(v,u)))
        if best is None or gap+penalty<best[0]:
            best=(gap+penalty,gap,a[2]+t,i,(px,py))
    return best


def plan_for(job,target,position):
    raw = _read('plan',dict(taskId=job['id']))
    if not isinstance(raw,list):
        return None
    destination=_target(target)
    candidates=[]
    for line in raw[:8]:
        if not isinstance(line,str):
            continue
        try:
            points=_build(line)
        except (TypeError,ValueError,OverflowError):
            continue
        if not points:
            continue
        miss=math.dist(destination,points[-1][:2]) if destination else 0.
        if miss>35:
            continue
        gap=project(points,position['x'],position['y'],position.get('yaw'))[0]
        candidates.append((gap+miss,points))
    return min(candidates,key=lambda v:v[0])[1] if candidates else None


def fresh(row):
    return (row and not row.get('offSurface') and not row.get('pin') and
            (row.get('info') or {}).get('trackingState') not in ('held','pending','stale') and
            all(type(row.get(k)) in (int,float) and math.isfinite(row[k]) for k in ('x','y')))


def _queue(points,progress,key,rows):
    """Only count stopped trucks ahead on the final 65 m of the same approach."""
    count=0
    end=points[-1]
    for other,row in rows.items():
        if other==key or row['model'] not in ('ITK','OTK','AIV') or not fresh(row):
            continue
        if math.hypot(row['x']-end[0],row['y']-end[1])>70:
            continue
        info=row.get('info') or {}
        if str(info.get('vehicleDrivingState'))!='0' and info.get('vehicleSpeed') not in (0,'0','0.0'):
            continue
        hit=project(points,row['x'],row['y'],row.get('yaw'),max(progress,end[2]-65))
        if hit and hit[1]<2.6 and hit[0]<3.5 and hit[2]>progress+4:
            count+=1
    return count


def estimate(job,points,key,rows,now,speed_kmh=None):
    row=rows.get(key)
    result=dict(job=job,now=now,source='none')
    if not fresh(row):
        return dict(result,reason='实时定位暂缺')
    predicted=job.get('arrival')
    if predicted and now<predicted:
        result.update(arrival=predicted,source='IECS',seconds=math.ceil((predicted-now)/1000))
    if not points:
        return dict(result,reason='未取得当前任务的规划线路')
    _,gap,progress,index,position=project(points,row['x'],row['y'],row.get('yaw'))
    total=points[-1][2]
    result['length']=round(total,1)
    if gap>16 or (total-progress<=4 and gap>5):
        return dict(result,reason='车辆偏离规划线路，等待更新')
    remaining=total-progress
    queue=_queue(points,progress,key,rows)
    result.update(remaining=round(remaining,1),queue=queue)
    # A stop is not a zero cruising speed. Use a disclosed nominal 15 km/h
    # until motion is observed. No guessed handling time is added for a queue.
    measured=type(speed_kmh) in (int,float) and 3.6<=speed_kmh<=72
    speed=min(10.,max(2.,speed_kmh/3.6)) if measured else 15/3.6
    arrival=remaining<=4 and gap<=5
    if arrival:
        result.update(source='near',arrival=now,seconds=0,remaining=0.)
    elif 'arrival' not in result:
        seconds=math.ceil(max(0.,remaining-20)/speed+min(remaining,20)/min(speed,2.5))
        result.update(source='speed' if measured else 'nominal',arrival=now+1000*seconds,seconds=seconds)
    # Group consecutive samples on the same named section, retaining the
    # current and upcoming roads separately even if the route loops.
    sections=[]
    for i in range(index,len(points)):
        _,_,d,road=points[i]
        meters=d-(progress if i==index else points[i-1][2])
        if meters<=.01:
            continue
        if not sections or sections[-1]['road']!=road:
            sections.append(dict(road=road,meters=0.))
        sections[-1]['meters']+=meters
    elapsed=distance=0.
    for s in sections:
        distance+=s['meters']
        end=round(result['seconds']*distance/max(.01,remaining))
        s.update(meters=round(s['meters'],1),seconds=end-round(elapsed))
        elapsed=end
    path=[position]+[point[:2] for point in points[index:]]
    result.update(sections=sections,path=[[round(x,2),round(y,2)] for x,y in path])
    return result


class LivePlans:
    """Share bounded, short-lived IECS lookups across viewers of the same truck."""
    def __init__(self):
        self.lock=asyncio.Lock()
        self.cache=OrderedDict()

    async def query(self,monitor,machine):
        if not re.fullmatch('[A-Za-z0-9_-]{1,32}',machine):
            raise ValueError('车辆编号错误')
        key='vehicle/'+machine
        row=monitor.rows.get(key)
        if not row or row['model'] not in ('ITK','AIV'):
            raise ValueError('无有效车辆')
        if monitor.link!='subscribed':
            return dict(job=None,reason='实时连接暂不可用')
        async with self.lock:
            now=time.monotonic()
            old=self.cache.get(key)
            if not old or now>=old[0]:
                current=await asyncio.to_thread(current_job,machine,int(time.time()*1000))
                job,points,expires,target=None,None,now,None
                if current:
                    job,target=current
                    if (old and old[1] and old[1]['id']==job['id'] and old[1]['leg']==job['leg']
                            and old[2] and target==old[4] and now<old[3]):
                        points,expires=old[2],old[3]
                    else:
                        try:
                            points=await asyncio.to_thread(plan_for,job,target,row)
                        except (RuntimeError,OSError,http.client.HTTPException):
                            points=None
                        expires=time.monotonic()+45
                self.cache[key]=(time.monotonic()+12,job,points,expires,target)
                self.cache.move_to_end(key)
                while len(self.cache)>24:
                    self.cache.popitem(last=False)
            _,job,points,_,_=self.cache[key]
        rows=monitor.rows
        row=rows.get(key)
        if not job or not row or row['model'] not in ('ITK','AIV') or monitor.link!='subscribed':
            return dict(job=None,reason='暂无有效在途指令')
        reported=(row.get('info') or {}).get('taskId')
        if reported and str(reported)!=job['id']:
            return dict(job=None,reason='车辆任务已切换，等待同步')
        fleet=monitor.fleet.snapshot or {}
        speed=next((v.get('speed') for v in fleet.get('vehicles',()) if v['key']==key),None)
        return estimate(job,points,key,rows,int(time.time()*1000),speed)
