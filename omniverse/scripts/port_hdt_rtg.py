"""Anonymous, bounded axes samples for a confirmed RTG job. No broker queries."""
from collections import deque, namedtuple
from bisect import bisect_left, bisect_right
from datetime import datetime, timezone, timedelta
import math


Point = namedtuple('Point','at x y yaw site bay template trolley hoist locked size lane mode task row epoch carrying')
ZONE = timezone(timedelta(hours=8))


def _time(value):
    return int(datetime.fromisoformat(value[:19]).replace(tzinfo=ZONE).timestamp()*1000)


class RtgHistory:
    def __init__(self):
        self.frames = deque()
        # Only explicit crane/truck assignments, never coincident neighbours.
        self.links = deque(maxlen=24000)
        self.count = 0
        self.last = None
        self.epoch = 0
        self.interrupted = False

    def sample(self, rows, now, tasks):
        if self.last is not None:
            if now < self.last:
                self.__init__()
            elif now-self.last < 1:
                return
        self.last = now
        if self.interrupted:
            self.epoch += 1
            self.interrupted = False
        at = int(now*1000)
        frame = {}
        for key,row in rows.items():
            if row['model'] not in ('RTG','QC') or not row.get('site') or row.get('pin') or row.get('offSurface'):
                continue
            info = row.get('info') or {}
            if info.get('trackingState') in ('held','pending','stale'):
                continue
            motion = row.get('motion') or {}
            plc = (row.get('plc') or {}).get('received') or 0
            if motion.get('state')!='live' or not 0<=at-plc<3000:
                motion = {}
            task = info.get('taskId')
            report = (tasks or {}).get(key) or {}
            items = report.get('items') or ()
            job = (items[0] if len(items)==1 and report.get('model')==row['model'] and
                   report.get('state')=='active' and 0<=at-report.get('updated',0)<12000 and
                   (not task or str(task)==str(items[0].get('id'))) else {})
            task = task or job.get('id')
            truck = job.get('truck')
            if row['model']=='QC' and not truck:
                continue
            point = Point(at,row['x'],row['y'],row.get('yaw',0),row['site'],
                row.get('alignedBay') or row.get('reportedBay'),row.get('template','RTG'),
                motion.get('trolley_m'),motion.get('hoist_m'),motion.get('locked'),
                motion.get('display_size_ft') or motion.get('size_ft'),row.get('railStation'),
                info.get('sosWorkMode'),str(task or ''),motion.get('aligned_row'),self.epoch,
                motion.get('load')=='yard' and motion.get('locked') is True)
            if row['model']=='RTG':
                frame[key] = point
            vehicle = rows.get('vehicle/'+truck) if truck else None
            if (vehicle and vehicle['model'] in ('ITK','OTK','AIV') and not vehicle.get('offSurface')
                    and not vehicle.get('pin') and (vehicle.get('info') or {}).get('trackingState') not in ('held','stale','pending')
                    and math.hypot(vehicle['x']-point.x,vehicle['y']-point.y)<90):
                vehicle_task = (vehicle.get('info') or {}).get('taskId')
                if not vehicle_task:
                    vr = (tasks or {}).get('vehicle/'+truck) or {}
                    jobs = vr.get('items') or ()
                    if len(jobs)==1 and vr.get('state')=='active' and 0<=at-vr.get('updated',0)<12000:
                        vehicle_task=jobs[0].get('id')
                self.links.append((key,point,truck,str(vehicle_task or ''),vehicle['model'],
                                   vehicle['x'],vehicle['y'],vehicle.get('yaw',0)))
        if frame:
            self.frames.append((at,frame))
            self.count += len(frame)
        while self.frames and (self.count>300000 or self.frames[0][0]<at-86400000):
            self.count -= len(self.frames.popleft()[1])
        while self.links and self.links[0][1].at<at-86400000:
            self.links.popleft()

    def partners(self, machine, model, job, start, end):
        """Return local co-participant samples only for the exact selected task."""
        tracks={}
        ident=str(job.get('id') or '')
        if not ident:
            return tracks
        for key,p,truck,truck_task,kind,x,y,yaw in list(self.links):
            if not start<=p.at<=end:
                continue
            if model=='RTG':
                if key!='rtg/'+machine or p.task!=ident or (job.get('truck') and job['truck']!=truck):
                    continue
                partner=(truck,kind)
                point=dict(at=p.at,x=x,y=y,yaw=yaw)
            else:
                if machine!=truck or truck_task!=ident or model!=kind:
                    continue
                partner=(key.split('/')[-1],'RTG' if key.startswith('rtg/') else 'QC')
                point=dict(at=p.at,x=p.x,y=p.y,yaw=p.yaw,site=p.site,template=p.template,
                           hoist=p.hoist,trolley=p.trolley,locked=p.locked,size=p.size)
            samples=tracks.setdefault(partner,[])
            prev=samples[-1] if samples else None
            point['epoch']=p.epoch
            point['gap']=bool(prev and (p.at-prev['at']>3000 or p.epoch!=prev['epoch']
                              or point.get('template')!=prev.get('template') or point.get('site')!=prev.get('site')
                              or math.hypot(point['x']-prev['x'],point['y']-prev['y'])>25*(p.at-prev['at'])/1000))
            samples.append(point)
        return {k:v for k,v in tracks.items() if len(v)>1 and any(not p['gap'] for p in v[1:])}

    def samples(self, key):
        # One immutable, per-machine snapshot for the entire shift report.
        return [frame[key] for _,frame in list(self.frames) if key in frame]

    def segment(self, key, ident, start, end, *, samples=None):
        if samples is None:
            samples = self.samples(key)
        lo = bisect_left(samples,start,key=lambda p:p.at)
        hi = bisect_right(samples,end,key=lambda p:p.at)
        points = samples[lo:hi]
        exact = [p for p in points if ident and p.task==ident]
        if exact:
            points = [p for p in points if exact[0].at<=p.at<=exact[-1].at]
        if len(points)<2:
            return [],False
        last = next((p for p in reversed(points) if not ident or not p.task or p.task==ident),None)
        if not last:
            return [],False
        out = []
        interrupted = False
        prev_epoch = None
        for p in points:
            if ((ident and p.task and p.task!=ident) or p.site!=last.site or
                    p.template!=last.template or abs(p.yaw-last.yaw)>.1):
                interrupted = True
                continue
            current = p._asdict()
            current.pop('task')
            current.pop('epoch')
            prev = out[-1] if out else None
            current['gap'] = bool(prev and (interrupted or p.epoch!=prev_epoch or p.at-prev['at']>3000 or
                math.hypot(p.x-prev['x'],p.y-prev['y']) > 1.+.0025*(p.at-prev['at'])))
            out.append(current)
            prev_epoch = p.epoch
            interrupted = False
        return out, bool(exact)


def _task_segment(history, key, job, completions, samples):
    ident = job.get('oisOpinstridId','')
    end = _time(job['oisCompletionTimeStr'])+999
    index = bisect_left(completions,end-999)
    previous = completions[index-1] if index else end-180000
    seconds = job.get('seconds')
    start = end-999-min(1800,seconds)*1000 if seconds is not None else max(end-900000,previous+1000)
    points,exact = history.segment(key,ident,start,end,samples=samples)
    source = 'task' if exact else 'interval' if seconds is not None else 'window'
    if len(points)<2 or all(p['gap'] for p in points[1:]) or points[-1]['at']<end-12000:
        return dict(points=[],source=source,notice='该任务时段缺少连续的场桥采样，无法回放')
    return dict(points=points,source=source,
                partial=points[0]['at']>start+3000 or points[-1]['at']<end-3000 or any(p['gap'] for p in points))


def replay_availability(history, machine, data):
    """Check the same intervals as playback without issuing tickets or mutating cached reports."""
    key = 'rtg/'+machine
    samples = history.samples(key)
    completions = sorted({_time(r['oisCompletionTimeStr']) for r in data['rows']})
    rows = []
    for job in data['rows']:
        playable = (job.get('macNo')==machine and len(samples)>=2 and
                    bool(_task_segment(history,key,job,completions,samples)['points']))
        rows.append(dict(job,canReplay=playable))
    return dict(data,rows=rows)


async def rtg_track(reports,monitor,params):
    machine = params.get('machine','').upper()
    data = await reports.query(dict(hdt='rtg',machine=machine,date=params.get('date',''),shift=params.get('shift','')))
    ident = params.get('id','')
    job = next((r for r in data['rows'] if r.get('oisOpinstridId','')==ident and
                r.get('oisCompletionTimeStr')==params.get('completed') and r.get('macNo')==machine),None)
    if not job:
        raise ValueError('任务已更新')
    history = monitor.history.rtgs
    key = 'rtg/'+machine
    times = sorted({_time(r['oisCompletionTimeStr']) for r in data['rows']})
    result = _task_segment(history,key,job,times,history.samples(key))
    if not result['points']:
        return result
    result['ticket'] = monitor.replay.offer(machine,'RTG',dict(id=ident,truck=job.get('truck')),result)
    return result
