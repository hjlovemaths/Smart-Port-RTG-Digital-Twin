"""Read-only IECS vessel calls. Keep raw tasks and box identities in this worker only."""
import hashlib
import http.client
import json
import re
import time
from datetime import datetime, timedelta, timezone

if __package__:
    from .iecs_quay_tasks import query_failure, query_iecs
else:
    from iecs_quay_tasks import query_failure, query_iecs


VESSEL = 'getVESSEL'
STRUCTURE = 'getVESSELStructure'
PICTURE = 'selectShipPictureDTOByVslCnName'
ACTIVE = 'getAllQuayCraneTask'
TASKS = 'getQuayCraneTask'
FIELDS = ('vslCnname', 'vesselEnName', 'vslEnname', 'vbtAbthdt', 'vbtAdptdt', 'vbtAbthdirect',
          'vbtAstpst', 'vbtAedpst', 'shipLength', 'shipWidth', 'vslDeckmaxtiers', 'vslDeckmaxrows',
          'vslHatchmaxtiers', 'vslHatchmaxrows', 'scdIvoyage', 'scdEvoyage', 'scheduleId', 'bayNum',
          'vslVtpcode','vesselType','vbtAbthno','berthNo','actuaInOutFlag','actualInOutFlag','berthStatus')
STATES = {'C':'完成', 'D':'删除', 'H':'暂停', 'P':'等待', 'T':'已配集卡', 'L':'已装车',
          'B':'暂放岸边', 'RC':'退箱完成', 'O':'外集卡已出场', 'R':'待退箱'}
LIFT_TTL_MS = 90_000  # One 60 s active-task poll plus scheduling slack.


def norm(s):
    return ' '.join(str(s or '').upper().split())


def matches(task, vessel):
    name, voyage = norm(task.get('vslEnname')), norm(task.get('scdVoyage'))
    direction = {'DSCH':'scdIvoyage', 'LOAD':'scdEvoyage'}.get(task.get('soaTaskType'))
    return bool(direction and name and voyage and voyage == norm(vessel.get(direction))
                and name in {norm(vessel.get(k)) for k in ('vesselEnName','vslEnname','vslCnname')})


def slot(value, size, deck=None):
    text = str(value or '').strip()
    if not re.fullmatch(r'[0-9]{6,7}', text) or text.startswith('9999'):
        return None
    bay, row, tier = int(text[:-4]), int(text[-4:-2]), int(text[-2:])
    if not 1 <= bay <= 199 or row > 40 or tier % 2 or not (2 <= tier < 80 or 82 <= tier <= 98):
        return None
    if deck in ('Y', 'N') and (deck == 'Y') != (tier >= 82):
        return None
    feet = str(size or '')[:2]
    return dict(bay=bay, row=row, tier=tier, size=int(feet) if feet in ('20','40','45') else (20 if bay%2 else 40))


def _box_traits(record):
    """Keep recognised attributes only. A missing flag does not mean false."""
    kind = norm(record.get('vpcType') or record.get('containerType') or record.get('vpcSize'))
    iso = norm(record.get('isoCd') or record.get('vpcIsoCd'))
    family = {'GP':'gp','DC':'gp','RF':'cold','RH':'cold','TK':'tank','OT':'frame',
              'FR':'frame','FL':'frame','HC':'high','HQ':'high'}.get(kind[-2:])
    if not family and re.fullmatch(r'[A-Z0-9]{4}', iso):
        family = {'G':'gp','R':'cold','T':'tank','U':'frame','P':'frame'}.get(iso[2])
    traits = {}
    if family:
        for k in ('gp','cold','tank','frame'):
            traits[k] = family == k
    for key, field in (('danger','dangerFlag'),('cold','reeferFlag'),('frame','overLimitFlag')):
        flag = norm(record.get(field))
        if flag in ('Y','1','N','0'):
            traits[key] = traits.get(key,False) or flag in ('Y','1')
    if kind.endswith('DG'):
        traits['danger'] = True
    empty = norm(record.get('efFg') or record.get('vpcEffg'))
    if empty in ('E','F','1','2'):
        traits['empty'] = empty in ('E','1')
    return traits


def task_summary(info, tasks):
    live = [t for t in tasks if t.get('oisOpstatus') not in ('C','D','RC')]
    working = sum(str(t.get('taskStatus')) == '1' for t in live)
    def sample(t):
        op = t.get('oisOpstatus')
        loc = str(t.get('oisToloc') or '')
        status = {'1':'执行中', '2':'集卡可驶离'}.get(str(t.get('taskStatus')), STATES.get(op,'待确认'))
        return dict(crane=t.get('machNo'), type='装船' if t['soaTaskType']=='LOAD' else '卸船',
                    slot=loc if t['soaTaskType']=='LOAD' and slot(loc,None) else '',
                    status=status)
    info.update(cranes=sorted({t['machNo'] for t in live if t.get('machNo')}),
                loading=sum(t['soaTaskType']=='LOAD' for t in tasks),
                discharging=sum(t['soaTaskType']=='DSCH' for t in tasks),
                working=working, finished=sum(t.get('oisOpstatus')=='C' for t in tasks),
                taskCount=len(tasks), taskSample=[sample(t) for t in sorted(live,key=lambda t:str(t.get('taskStatus'))!='1')[:3]],
                status='岸桥作业中' if working else '有装卸任务' if live else '在泊 · 暂无执行中任务')


def _executing(task):
    crane, op = task.get('machNo'), norm(task.get('oisOpstatus'))
    return (isinstance(crane, str) and re.fullmatch(r'[A-Za-z0-9_-]{1,32}', crane)
            and str(task.get('taskStatus')) == '1' and op not in ('C','D','H','P','RC','O','R')
            and not (task.get('soaTaskType') == 'DSCH' and op == 'L'))


def _discharge_source(picture, number, size):
    """Require a single, compatible inbound box at an unambiguous ship slot."""
    if not number or not picture:
        return {}
    boxes = [b for b in picture if norm(b.get('cntrNo')) == number]
    if len(boxes) != 1 or norm(boxes[0].get('voyIefg')) not in ('', 'I'):
        return {}
    box = boxes[0]
    loc = norm(box.get('vpcLocation'))
    feet = norm(box.get('vpcSize'))[:2]
    if not slot(loc, feet, box.get('onDeckFlag')):
        return {}
    if sum(norm(b.get('vpcLocation')).lstrip('0') == loc.lstrip('0') for b in picture) != 1:
        return {}
    if feet in ('20', '40', '45'):
        if size and size != int(feet):
            return {}
        return dict(slot=loc, size=int(feet))
    return dict(slot=loc)


def _lift_hints(vessel, tasks, picture, changes):
    """Expose only unambiguous active moves. Keep identities inside this worker."""
    done = {(t.get('soaTaskType'), norm(t['containerNo'])) for t in changes if t.get('containerNo')
            and (t.get('oisOpstatus') == 'C' or
                 (t.get('soaTaskType') == 'DSCH' and t.get('oisOpstatus') == 'L'))}
    moves = {}
    for task in tasks:
        if (not _executing(task) or not matches(task, vessel)
                or (task['soaTaskType'], norm(task.get('containerNo'))) in done):
            continue
        crane = task['machNo']
        moves[crane] = None if crane in moves else task

    hints = {}
    for crane, task in moves.items():
        if not task:
            continue
        size = norm(task.get('containerSize')).replace(' ', '')
        flow = norm(task.get('oisWkFlow'))
        if flow == '3':  # Two spreaders cannot be described by one lift.
            continue
        twin = size == '20*2' or flow == '2'
        hint = dict(type=task['soaTaskType'], count=2 if twin else 1)
        if size == '20*2' or (twin and size == '20'):
            hint['size'] = 20
        elif not twin and size in ('20', '40', '45'):
            hint['size'] = int(size)
        if hint['type'] == 'LOAD':
            # A LOAD slot is a destination only, never a source for pickup.
            loc = norm(task.get('oisToloc'))
            if slot(loc, size):
                hint['slot'] = loc
        elif not twin:
            # DSCH oisToloc is on land. One slot cannot describe a twin lift.
            hint.update(_discharge_source(picture, norm(task.get('containerNo')), hint.get('size')))
        hints[crane] = hint
    return hints


def _cells(position):
    """A 40/45 ft bay spans both neighbouring odd 20 ft cells."""
    bay, row, tier = position
    return {(b, row, tier) for b in ((bay,) if bay % 2 else (bay-1, bay+1))}


def _reserve_deck(aboard, planned, confirmed, protected):
    """Reconcile outbound reservations with the historical inbound picture.

    Do not count a conflict as a discharge or a pending LOAD as a real box.
    Work from the top down so a reservation cannot leave a floating stack.
    """
    reserved = set()
    for pos, plan in planned.items():
        if pos[2] >= 82 and plan.get('crane'):
            reserved.update(_cells(pos))
    if not reserved and not confirmed:
        return 0
    fixed = set()
    for pos in confirmed:
        fixed.update(_cells(pos))
    occupied_above = set()
    conflicts = 0
    for pos in sorted(aboard, key=lambda p: -p[2]):
        if pos[2] < 82:
            continue
        cells = _cells(pos)
        columns = {(b, r) for b,r,_ in cells}
        if pos not in confirmed and (cells & fixed or
                (cells <= reserved and pos not in protected and not columns.intersection(occupied_above))):
            del aboard[pos]
            conflicts += 1
        else:
            occupied_above.update(columns)
    return conflicts


def _move_seconds(task):
    """Use the same generation-to-completion interval as the QC move report."""
    def stamp(value):
        if re.fullmatch(r'[0-9]{13}', str(value)):
            return int(value)
        dt = datetime.fromisoformat(str(value))
        if not dt.tzinfo:
            dt = dt.replace(tzinfo=timezone(timedelta(hours=8)))
        return round(dt.timestamp() * 1000)
    try:
        elapsed = stamp(task.get('oisCompletionTime')) - stamp(task.get('oisGentm'))
        if 0 <= elapsed <= 86400000:
            return elapsed // 1000
    except (ValueError, OverflowError, OSError):
        pass


def _bay_moves(vessel, changes, picture):
    # A discharge target is on land. Only a unique inbound position can
    # substitute for a missing vessel location. Identities stay in this worker.
    inbound, positions = {}, {}
    for box in picture or ():
        ident = norm(box.get('cntrNo'))
        if not ident or norm(box.get('voyIefg')) not in ('', 'I'):
            continue
        pos = slot(box.get('vpcLocation'), box.get('vpcSize'), box.get('onDeckFlag'))
        if pos:
            position = pos['bay'], pos['row'], pos['tier']
            if position in positions:
                inbound[positions[position]] = None
                pos = None
            positions[position] = ident
        inbound[ident] = None if ident in inbound else pos
    moves = {}
    for job in changes:
        if not matches(job, vessel) or job.get('oisOpstatus') in ('D','RC','R'):
            continue
        load = job['soaTaskType'] == 'LOAD'
        pos = slot(job.get('oisToloc') if load else job.get('oisVlocation'), job.get('containerSize'))
        if not load and not pos:
            pos = inbound.get(norm(job.get('containerNo')))
        if not pos:
            continue
        key = (pos['bay'], pos['row'], pos['tier'], 'LOAD' if load else 'DSCH')
        done = job.get('oisOpstatus') == 'C'
        seconds = _move_seconds(job) if done else None
        if key not in moves or (done and (seconds is not None or not moves[key][0])):
            moves[key] = (done,seconds)
    return [list(key + moves[key]) for key in sorted(moves)]


def compose(vessel, structure, picture, tasks, history=(), *, lift_tasks=None, picture_fresh=True):
    """Do not treat structural capacity, inbound positions and LOAD targets alike."""
    info = {k:vessel[k] for k in FIELDS if vessel.get(k) is not None}
    if structure:
        info.update({k:structure[k] for k in FIELDS if structure.get(k) is not None and k not in info})
    info['status'] = '在泊'
    if tasks is not None:
        task_summary(info, tasks)
        if not (info.get('vslVtpcode') or info.get('vesselType')):
            kinds = {norm(t.get('vslVtpcode')) for t in tasks if matches(t,vessel)} & {'BAR','FCS'}
            if len(kinds)==1:
                info['vslVtpcode'] = kinds.pop()
    aboard, planned = {}, {}
    changes = [*history, *(tasks or ())]
    if lift_tasks is None:
        lift_tasks = tasks or ()
    # Per-call executing work, independent of whether a slot can be drawn.
    info['quayOps'] = {t['machNo']: t['soaTaskType'] for t in lift_tasks
                       if _executing(t) and matches(t, vessel)}
    info['liftHints'] = _lift_hints(vessel, lift_tasks, picture if picture_fresh else None, changes)
    unloaded = {norm(t['containerNo']) for t in changes if t.get('containerNo')
                and t['soaTaskType']=='DSCH' and t.get('oisOpstatus') in ('C','L')}
    protected_ids = {norm(t['containerNo']) for t in changes if t.get('containerNo')
                     and t.get('oisOpstatus') not in ('C','D','RC')}
    confirmed, protected = set(), set()
    unknown = repeats = removed = 0
    def key(p):
        return p['bay'],p['row'],p['tier']
    for box in picture or ():
        if norm(box.get('cntrNo')) in unloaded:
            removed += 1
            continue
        p = slot(box.get('vpcLocation'), box.get('vpcSize'), box.get('onDeckFlag'))
        if not p or norm(box.get('voyIefg')) not in ('', 'I'):
            unknown += 1
        elif key(p) in aboard:
            repeats += 1
        else:
            if traits := _box_traits(box):
                p['traits'] = traits
            aboard[key(p)] = p
        if p and (norm(box.get('cntrNo')) in protected_ids or norm(box.get('voyIefg')) != 'I'):
            protected.add(key(p))
    for task in changes:
        if task['soaTaskType'] != 'LOAD' or task.get('oisOpstatus') in ('D','R','RC'):
            continue
        p = slot(task.get('oisToloc'), task.get('containerSize'))
        if not p or not matches(task, vessel):
            continue
        pos = key(p)
        if task.get('oisOpstatus') == 'C':
            confirmed.add(pos)
            if traits := _box_traits(task):
                p['traits'] = traits
            if p['tier'] >= 82:
                # Distinguish a completed deck move from the inbound picture.
                # Never copy task IDs, container numbers or the whole job.
                p['loaded'] = True
            aboard[pos] = p
            planned.pop(pos, None)
        elif pos not in confirmed:
            crane = task.get('machNo')
            if (task.get('oisOpstatus') != 'H' and isinstance(crane,str)
                    and re.fullmatch(r'[A-Za-z0-9_-]{1,32}', crane)
                    and (pos not in planned or planned[pos].get('crane') == crane)):
                p['crane'] = crane
            planned[pos] = p
    conflicts = _reserve_deck(aboard, planned, confirmed, protected)
    if conflicts:
        info['inboundConflicts'] = conflicts
    if picture is not None:
        info.update(pictureTotal=len(picture), unknownSlots=unknown, duplicateSlots=repeats,
                    removed=removed, pictureCount=len(aboard),
                    pictureSource='进口船图及岸桥任务' if picture else '船图返回空列表')
    elif aboard:
        info.update(pictureCount=len(aboard), pictureSource='已完成装船任务')
    else:
        info['pictureSource']='等待船图'
    info['plannedSlots'] = len(planned)
    # The layout needs only the bay, row and height limits.
    bays = []
    for bay in (structure or {}).get('vesselBayDTOS') or ():
        if isinstance(bay, dict) and bay.get('bayNo') is not None:
            rows = [{key:r.get(key) for key in ('rowNo','tierNum','vesselHNum')}
                    for r in bay.get('vesselRowDTOs') or () if isinstance(r, dict)]
            bays.append(dict(bayNo=bay['bayNo'], vesselRowDTOs=rows))
    bays.sort(key=lambda b:str(b['bayNo']))
    data = dict(slots=[aboard[k] for k in sorted(aboard)],
                plannedSlots=[planned[k] for k in sorted(planned.keys()-aboard.keys())], structure=bays)
    version = hashlib.sha256(json.dumps(data,sort_keys=True).encode()).hexdigest()[:16]
    return dict(data, info=info, layoutVersion=version,
                bayMoves=_bay_moves(vessel, changes, picture if picture_fresh else None))


class VesselFeed:
    def __init__(self):
        self.ships = {}
        self.samples = {}
        self.attempts = {}
        self.failed = set()
        self.picture_errors = {}
        self.confirmed = {}

    def due(self, snapshot, now):
        # Spread calls across the entire sweep; never launch a burst per ship.
        options = []
        def offer(method, ident, period, rank, **params):
            key = method,ident
            last = self.attempts.get(key)
            if last is None or now-last >= period:
                options.append((rank if last is None else max(1,rank-1), last or 0, key, params))
        offer(VESSEL,'',120,0)
        offer(ACTIVE,'',60,1)
        active_tasks = self.samples.get((ACTIVE,''),(0,[]))[1]
        active = {t['machNo'] for t in active_tasks if isinstance(t.get('machNo'), str)}
        cranes = {d['name'] for d in snapshot.get('devices',()) if d['model']=='QC' and d.get('plc')}
        for name in active | cranes:
            if re.fullmatch(r'[A-Za-z0-9_-]{1,32}', name):
                offer(TASKS,name,150,2 if name in active else 4,machNo=name)
        for code,v in self.ships.items():
            rank = 3 if norm(v.get('vslDeckmaxrows')) not in ('', '0') else 6
            if any(matches(t, v) for t in active_tasks):
                rank -= 1
            offer(PICTURE,code,300,rank,vslCnName=code)
            offer(STRUCTURE,code,1800,rank+1,vslEnname=code)
        return min(options)[2:] if options else None

    def reject(self, key, exc):
        self.failed.add(key)
        reason = query_failure(exc)
        if key[0] == PICTURE:
            self.picture_errors[key[1]] = reason
        return reason

    def accept(self, key, rows, stamp):
        method, code = key
        if not isinstance(rows,list) or not all(isinstance(x,dict) for x in rows):
            raise ValueError('Unexpected IECS list')
        if method == VESSEL:
            ships = {norm(v['vslEnname']):v for v in rows if norm(v.get('vslEnname')) and v.get('scheduleId')}
            if rows and not ships:
                raise ValueError('Missing vessel identities')
            for name, old in self.ships.items():
                if ships.get(name,{}).get('scheduleId') != old['scheduleId']:
                    self.confirmed.pop(name, None)
                    self.picture_errors.pop(name, None)
                    for job in (PICTURE,STRUCTURE):
                        self.samples.pop((job,name),None)
                        self.attempts.pop((job,name),None)
                        self.failed.discard((job,name))
            self.ships = ships
        if method == PICTURE:
            self.picture_errors.pop(code, None)
        if method == STRUCTURE:
            rows = [v for v in rows if norm(v.get('vslEnname'))==code
                    and str(v.get('scheduleId'))==str(self.ships[code]['scheduleId'])]
        if method == TASKS:
            rows = [t for t in rows if t.get('machNo')==code]
        if method in (TASKS, ACTIVE):
            # A finished move can disappear from the next active list. Keep
            # its effect on this inbound plan until this call leaves the port.
            for name, vessel in self.ships.items():
                history = self.confirmed.setdefault(name, {})
                for t in rows:
                    if not matches(t, vessel) or not t.get('containerNo'):
                        continue
                    ident = t['soaTaskType'], norm(t['containerNo'])
                    op = t.get('oisOpstatus')
                    if op == 'D':
                        history.pop(ident, None)
                    elif op == 'C' or (op == 'L' and ident[0] == 'DSCH'):
                        history[ident] = t
        self.samples[key] = stamp,rows
        self.failed.discard(key)

    def _current_tasks(self, stamp):
        # A newer complete poll supersedes an older per-crane list, including
        # when a crane has just gone idle. Do not resurrect its last pickup.
        by_crane = {}
        for (method, name), (ts, rows) in sorted(self.samples.items(), key=lambda x:x[1][0]):
            if method not in (ACTIVE, TASKS) or not 0 <= stamp-ts < LIFT_TTL_MS:
                continue
            if method == ACTIVE:
                by_crane.clear()
            else:
                by_crane.pop(name, None)
            if (method, name) in self.failed:
                continue
            for task in rows:
                if _executing(task):
                    by_crane.setdefault(task['machNo'], []).append(task)
        return [jobs[0] for jobs in by_crane.values() if len(jobs) == 1]

    def export(self, stamp):
        result = {}
        current = self._current_tasks(stamp)
        for code,v in self.ships.items():
            def get(method, name=code):
                return self.samples.get((method,name),(None,None))
            updated = get(VESSEL,'')[0]
            picture_time, picture = get(PICTURE)
            _, structure = get(STRUCTURE)
            matched = {}
            task_times = []
            sources = [(ts,rows) for (job,_),(ts,rows) in self.samples.items()
                       if job in (ACTIVE,TASKS) and stamp-ts < 330000]
            for ts, rows in sorted(sources, key=lambda x:x[0]):
                for t in rows:
                    if not matches(t,v):
                        continue
                    identity = t.get('oisOpinstrid') or t.get('oisOpinstridId') or (
                        t.get('machNo'), t.get('containerNo'), t.get('soaTaskType'), t.get('oisToloc'))
                    if t.get('oisOpstatus') == 'D':
                        matched.pop(identity, None)
                        continue
                    if not t.get('oisOpstatus') and identity in matched:
                        t = dict(t, oisOpstatus=matched[identity].get('oisOpstatus'))
                    matched[identity] = t
                    task_times.append(ts)
            stale_picture = ((PICTURE,code) in self.failed or
                             (picture_time is not None and stamp-picture_time>600000))
            data = compose(v,structure[0] if structure else None,picture,
                           list(matched.values()) if matched else None, self.confirmed.get(code,{}).values(),
                           lift_tasks=current, picture_fresh=not stale_picture)
            jobs = [(VESSEL,''),(PICTURE,code),(ACTIVE,''),(STRUCTURE,code)]
            jobs.extend((TASKS,name) for name in data['info'].get('cranes',()))
            data['info'].update(updated=updated, pictureUpdated=picture_time,
                                tasksUpdated=max(task_times,default=None),
                                stale=stale_picture or any(k in self.failed for k in jobs))
            if code in self.picture_errors:
                data['info']['pictureError'] = self.picture_errors[code]
                if picture is None and not data['slots']:
                    data['info']['pictureSource'] = '船图查询失败'
            result[code] = data
        return result


def poll_vessels(auth, folder, source, stop):
    feed, cache = VesselFeed(), {}
    target = folder/'vessels.json'
    while not stop.wait(2.5):
        job = feed.due(source.get('snapshot',{}), time.monotonic())
        if not job:
            continue
        key, params = job
        try:
            rows = query_iecs(key[0], *auth, _token_cache=cache, **params)
            feed.accept(key, rows, int(time.time()*1000))
        except (OSError, http.client.HTTPException, RuntimeError, ValueError, TypeError, KeyError) as exc:
            reason = feed.reject(key, exc)
            if key[0] == VESSEL:
                source['vesselStatus'] = {'error': reason}
            print('Vessel query unavailable:', key[0], reason, flush=True)
        else:
            if key[0] == VESSEL:
                source['vesselStatus'] = {}
        feed.attempts[key] = time.monotonic()
        try:
            payload = feed.export(int(time.time()*1000))
            tmp = target.with_suffix('.tmp')
            tmp.write_text(json.dumps(payload,allow_nan=False,separators=(',',':')), encoding='utf8')
            tmp.replace(target)
        except (OSError, ValueError, TypeError, KeyError) as exc:
            print('Vessel snapshot unavailable:', type(exc).__name__, flush=True)
        if stop.wait(2.5):
            return
