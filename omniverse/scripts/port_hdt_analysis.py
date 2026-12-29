"""Shift summaries from the local monitor. No gateway calls or raw task IDs in responses."""
import math
import re
from collections import Counter
from datetime import datetime, timezone, timedelta


def shift_start(params):
    shift = params.get('shift')
    if shift not in ('day', 'night'):
        raise ValueError('工班无效')
    day = datetime.strptime(params.get('date', ''), '%Y-%m-%d').replace(tzinfo=timezone(timedelta(hours=8)))
    return int((day + timedelta(hours=8 if shift == 'day' else 20)).timestamp() * 1000)


def vehicle_context(row, job):
    info = row.get('info') or {}
    block = (row.get('work_lane') or {}).get('block') or str(row.get('site') or '').removeprefix('Yard_')
    block = str(block) if re.fullmatch('[A-Z0-9]{2}', str(block)) else ''
    area = str(info.get('targetAreaCode') or '')
    target = '岸区' if area == 'ANQU' else '场区' if area.startswith('XQ') else ''
    deck = row.get('deck_load') or {}
    size = job.get('size')
    if not size and str(info.get('withContainer')) in ('1','Y') and not deck.get('estimated_size'):
        size = '20*2' if deck.get('count') == 2 else str(deck.get('size') or '')
    return row['model'], block, target, size


def crane_record(key, model):
    return dict(name=key.split('/')[-1], model=model, seconds=0, plc=0, idle=0, stops=0, move=0,
                bins=[None]*48, hourly=[0]*12, boxes=0, teu=0, best=None, lifts=0,
                incoming=[0,0], outgoing=[0,0], flips=[0,0], unknown=0, group='')


def sample_crane(item, motion, pair, speed, seconds, offset, job, group):
    """Keep one short histogram per crane. Never bridge a lost fix or PLC gap."""
    if group in ('传升','传统'):
        item['group'] = group
    if speed is None:
        item.pop('_stop', None)
        item.pop('_cycle', None)
        return
    item['seconds'] += seconds
    if pair:
        item['plc'] += seconds
    moving = speed >= .3
    stopped = not moving and (not pair or pair[0])
    if moving:
        item['move'] += seconds
    if stopped:
        item['idle'] += seconds
        item['stops'] += int(not item.get('_stop'))
    item['_stop'] = stopped
    # Split samples crossing a 15-minute boundary.
    left = max(0., offset-seconds)
    while left < offset:
        index = int(left//900)
        right = min(offset, (index+1)*900)
        item['bins'][index] = (item['bins'][index] or 0) + (right-left if stopped else 0)
        left = right
    if not pair:
        item.pop('_cycle', None)
        return
    if pair[1]:
        item['lifts'] += 1
        item['_cycle'] = dict(at=offset, size='', kind='')
    cycle = item.get('_cycle')
    if not cycle:
        return
    if motion.get('locked'):
        if job.get('type'):
            cycle['kind'] = job['type']
        if job.get('size'):
            cycle['size'] = job['size']
        elif motion.get('size_source') not in (None, 'default') and not cycle['size']:
            cycle['size'] = '20*2' if motion.get('load_count') == 2 else str(motion.get('display_size_ft'))
        return
    del item['_cycle']
    size = cycle['size']
    count = 2 if size == '20*2' else 1
    teu = {'20':1, '40':2, '45':2, '20*2':2}.get(size)
    item['boxes'] += count
    item['hourly'][int(offset//3600)] += count
    item['teu'] = item['teu'] + teu if item['teu'] is not None and teu is not None else None
    duration = (offset-cycle['at'])/count
    item['best'] = min(item['best'] or duration, duration)
    kind = cycle['kind']
    field = ('incoming' if kind in ('卸船','进箱','转堆进箱') else
             'outgoing' if kind in ('装船','提箱','转堆提箱') else 'flips' if kind == '翻箱' else '')
    if field:
        value = item[field]
        value[0] += count
        value[1] = value[1]+teu if value[1] is not None and teu is not None else None
    else:
        item['unknown'] += count


def queues(frames, start, yards, step):
    # A stop belongs to its observed work lane, never to a future task target.
    groups = {'全场统计': ()}
    for flow in ('进口箱','出口箱','中转箱'):
        groups[flow+'区'] = ()
    for block, yard in yards.items():
        if re.fullmatch('[A-Z0-9]{2}', block):
            groups[block] = tuple(f+'区' for f in ('进口箱','出口箱','中转箱') if (yard.get('flows') or {}).get(f))
    stats = {}

    def record(name):
        if name not in stats:
            stats[name] = dict(name=name, count=0, seconds=0, stops=0, bins={})
        return stats[name]

    def labels(block):
        yield '全场统计'
        if block:
            yield block[-1]+'排'
            yield block+'堆'
            yield from groups.get(block, ())

    for block in groups:
        if len(block) == 2:
            for name in labels(block):
                record(name)
        else:
            record(block)

    def finish(stop):
        block, seconds, at = stop
        if seconds >= 30:
            for label in labels(block):
                row = record(label)
                row['seconds'] += seconds
                row['stops'] += 1
                bucket = row['bins'][at]
                bucket[1] += seconds
                bucket[2] += 1

    active = {}
    previous = {}
    last = None
    counts = Counter()
    observed = set()
    for ts, points in frames:
        idx = (ts-start)//(step*60000)
        counts = Counter()
        if points:
            observed.add(idx)
        for key, p in points.items():
            prev = previous.get(key)
            if not prev or p.speed is None or math.hypot(p.x-prev.x,p.y-prev.y) >= .8 or p.block != prev.block:
                if key in active:
                    finish(active.pop(key))
                continue
            seconds = active[key][1] if key in active else 0
            seconds += (ts-last)/1000
            active[key] = p.block, seconds, idx
            if seconds >= 30:
                counts.update(labels(p.block))
        for key in active.keys() - points.keys():
            finish(active.pop(key))
        for label, n in counts.items():
            bucket = record(label)['bins'].setdefault(idx, [0,0,0])
            bucket[0] = max(n,bucket[0])
        previous, last = points, ts
    for stop in active.values():
        finish(stop)
    for label, row in stats.items():
        row['count'] = counts[label] if previous else None
    return dict(queues=list(stats.values()), observed=sorted(observed))


OPERATIONS = {'DSCH':'卸船', '卸船':'卸船', 'LOAD':'装船', '装船':'装船',
              '61':'转堆', '62':'转堆', '转堆':'转堆', '转堆提箱':'转堆', '转堆进箱':'转堆'}


def transport(frames, start):
    previous = {}
    roads, jobs = {}, {}
    last = None
    for ts, points in frames:
        for key, p in points.items():
            prev = previous.get(key)
            if not prev or p.speed is None:
                continue
            dt = (ts-last)/1000
            distance = math.hypot(p.x-prev.x,p.y-prev.y)
            if p.road:
                name = str(p.road)[:48]
                if name not in roads:
                    roads[name] = dict(name=name, bins={})
                road = roads[name]
                bucket = road['bins'].setdefault((ts-start)//300000, [0,0,0])
                bucket[0] += int(prev.road != p.road or prev.speed is None)
                bucket[1] += distance
                bucket[2] += dt
            if prev.task and prev.task != p.task and (key,prev.task) in jobs:
                jobs[key,prev.task]['end'] = (ts-start)//60000
            if not p.task or p.task != prev.task:
                continue
            if (key,p.task) not in jobs:
                jobs[key,p.task] = dict(kind='', leg='', distance=0, seconds=0, aiv=p.model=='AIV', size='')
            item = jobs[key,p.task]
            item['end'] = None
            item['distance'] += distance
            item['seconds'] += dt
            item['kind'] = OPERATIONS.get(str(p.type), item['kind'])
            item['leg'] = p.area or item['leg']
            item['size'] = p.size or item['size']
        previous, last = points, ts
    return dict(roads=list(roads.values()), jobs=[j for j in jobs.values() if j['kind']])


def summarize(history, params, yards):
    start = shift_start(params)
    mode = params.get('mode')
    if mode in ('bridge','lift'):
        saved = history.crane_shifts.get(start)
        if not saved:
            return dict(cranes=[])
        rows = [{k:v[:] if isinstance(v,list) else v for k,v in r.copy().items() if not k.startswith('_')}
                for r in saved['rows'].copy().values()]
        return dict(first=saved['first'], last=saved['last'], cranes=rows)
    frames = [(ts,pts) for ts,pts in list(history.truck_frames) if start <= ts < start+43200000]
    if mode == 'queue':
        step = int(params.get('step',30))
        if step not in (3,15,30,60):
            raise ValueError('无效间隔')
        result = queues(frames, start, yards or {}, step)
    elif mode == 'move':
        result = transport(frames, start)
    else:
        raise ValueError('无效分析维度')
    if frames:
        result.update(first=frames[0][0],last=frames[-1][0])
    return result
