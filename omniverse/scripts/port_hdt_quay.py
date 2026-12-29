"""Crane directories for the shared monitor, without triggering detail polling."""
from collections import defaultdict
import re


def yard_crane_directory(rows, roster, tasks, link, now):
    """Match by identity, keeping machines with no position out of the scene."""
    result = {}
    keys = set(roster) | {key for key,row in rows.items() if row['model']=='RTG'}
    for key in sorted(keys):
        row = rows.get(key) or {}
        if row and row['model'] != 'RTG':
            continue  # Live ECH identification supersedes the startup roster.
        info = row.get('info') or {}
        fresh = link=='subscribed' and info.get('trackingState') not in ('held','stale','pending')
        online = None
        if fresh:
            online = {'0':False,'1':True}.get(str(info.get('onlineState'))) if row else False
        match = re.fullmatch(r'([A-Z0-9]{2})[/-]?([0-9]{1,3})',row.get('slot') or '')
        block = str(row.get('site') or '').removeprefix('Yard_')
        if not re.fullmatch('[A-Z0-9]{2}',block):
            block = match[1] if match else ''
        bay = row.get('alignedBay') or row.get('reportedBay')
        if not bay and match and match[1]==block and fresh:
            bay = int(match[2]) or None
        faults = []
        status = str(info.get('sosWorkStatus'))
        if fresh and row:
            if status=='4':
                faults.append('设备故障')
            if status=='3' or str(info.get('abnormal')).upper() in ('TRUE','1','Y'):
                faults.append('作业异常')
            if info.get('rtgLocationNormal') is False or row.get('issue') in ('no_track','unresolved'):
                faults.append('定位异常')
        report = (tasks or {}).get(key) or {}
        valid = (fresh and row and report.get('model')=='RTG' and report.get('state')=='active'
                 and 0 <= now-report.get('updated',0)<12000
                 and (not info.get('taskId') or report.get('reported')==info['taskId']))
        operations = {j.get('type') for j in report.get('items',())} if valid else set()
        task = next(iter(operations)) if len(operations)==1 else None
        if not operations and fresh and status=='1':
            code = str(info.get('taskType') or '').upper()
            task = {'LOAD':'装船','DSCH':'卸船','63':'翻箱','64':'翻箱',
                    '02':'提箱','2':'提箱','16':'进箱'}.get(code,code)
        result[key] = dict(key=key,name=key.split('/')[-1],model='RTG',online=online,
                           available=bool(row and not row.get('offSurface')),
                           block=block,bay=bay,station=row.get('railStation'),faults=faults,
                           equipment=str(info['rtgType']) if info.get('rtgType') is not None else '未知',
                           task=task if task in ('卸船','装船','翻箱','提箱','进箱') else '其它')
    return result


def quay_directory(rows, roster, tasks, link, now):
    ships = defaultdict(list)
    for row in rows.values():
        if row['model']!='SHIP':
            continue
        info = row.get('info') or {}
        if info.get('stale') or not 0 <= now-(info.get('tasksUpdated') or 0) < 330000:
            continue
        name = info.get('vslCnname') or info.get('vesselEnName') or row['name']
        for crane in set(info.get('cranes') or ()) | set(info.get('quayOps') or {}):
            code = (info.get('quayOps') or {}).get(crane)
            operation = {'LOAD':'装船','DSCH':'卸船'}.get(code)
            ships[crane].append((name,operation))
    keys = set(roster) | {key for key,row in rows.items() if row['model']=='QC'}
    result = {}
    for key in sorted(keys):
        row = rows.get(key)
        if row and row['model']!='QC':
            continue
        name = key.split('/')[-1]
        info = (row or {}).get('info') or {}
        comm = info.get('qcCommstatus')
        # QC has a different communication convention from ITK.
        online = None
        if link=='subscribed':
            if not row or '无心跳' in str(info.get('colorMsg','')):
                online = False
            elif str(comm) in ('0','1'):
                online = str(comm)=='0'
        kind = {'1':'传升','2':'传统','3':'传统'}.get(roster.get(key),'未知')
        current = (tasks or {}).get(key) or {}
        valid = current.get('model')=='QC' and 0 <= now-current.get('updated',0)<12000
        jobs = current.get('items',()) if valid and current.get('state')=='active' else ()
        operations = {j.get('type') for j in jobs}
        vessels = {j['ship'] for j in jobs if j.get('ship')}
        candidates = ships[name]
        if not jobs and not (valid and current.get('state')=='idle'):
            operations = {op for _,op in candidates if op}
        if not vessels:
            active = {s for s,op in candidates if op}
            vessels = active or {s for s,_ in candidates}
        job = next(iter(operations)) if len(operations)==1 else None
        result[key] = dict(key=key, name=name, model='QC', available=bool(row), online=online,
                           equipment=kind, task=job if job in ('装船','卸船') else '其它',
                           ship='、'.join(sorted(vessels)), station=(row or {}).get('railStation'),
                           offSurface=bool((row or {}).get('offSurface')))
    return result
