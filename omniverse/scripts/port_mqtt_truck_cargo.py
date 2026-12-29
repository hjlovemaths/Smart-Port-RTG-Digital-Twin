"""Session-only truck cargo from crane handoffs, reports and transport legs."""
from dataclasses import dataclass, replace
import math

from pxr import Gf, UsdGeom

from port_mqtt_stacks import HEIGHT, MODELS, _scale
from port_yard_models import print_load
from port_mqtt_spreader import BOX_LENGTH
from port_mqtt_otk import ExternalStops
from port_mqtt_truck_slots import SEATS, SMALL, crane_task, position_hint, short_seat, single


# Normal capture requires a lock within 3.25 m longitudinally and 1.3 m laterally.
# Include either short seat and the ITK's 45 ft rearward allowance.
_DOCK_REACH = math.hypot(max(abs(x) for x, _ in SEATS.values()) +
                          max(max(map(abs, SMALL.values())), (13.716-12.192)/2) + 3.25, 1.3) + .001


def _quay_lane_match(row, truck, job, x, y, cross, longitudinal, previous):
    """Corroborate a painted-lane offset independently of the rendered pose."""
    from port_mqtt_quay import CENTERS, local
    lane = truck.get('number')
    if (row.get('site') != 'quay' or lane not in ('1','2','3','4','5','6')
            or truck['model'] not in ('ITK','AIV') or truck.get('offSurface')
            or (job.get('truckModel') and job['truckModel'] != truck['model'])
            or row['info'].get('positionConflict') or str(row['info'].get('moveBayStatus'))=='1'):
        return False
    index = int(lane)-1
    v = local(x,y)[1]
    if abs(local(truck['x'],truck['y'])[1]-CENTERS[index]) > .25:
        return False
    nearest = min(range(len(CENTERS)), key=lambda i: abs(CENTERS[i]-v))
    if abs(cross)>4.25 or abs(nearest-index)>1 or nearest//3 != index//3:
        return False
    info = truck['info']
    # The vehicle can report its next destination on the unlock sample.
    # Retain only a previously verified seat at the same stopped position.
    if (previous and previous.name==truck['name'] and previous.locks
            and row['motion']['hoist_m'] <= 6. and previous.approach
            and math.dist(previous.approach[:2],(truck['x'],truck['y'])) < .25
            and math.dist(previous.approach[2:],(x,y)) < .45):
        return 'held_stop'
    if info.get('targetAreaCode') != 'ANQU':
        return False
    if nearest == index and abs(cross) < 1.75:
        return 'lane'
    if job.get('truck') == truck['name']:
        return 'instruction'
    # H103: a GPS fix between two lanes can be close to the PLC while the
    # rendered truck is on the next painted centre. Check BOTH observations.
    # No inference from an adjacent truck's displayed proximity alone.
    fix = truck.get('_roadFix') or truck.get('_quayFix')
    operation = info.get('taskType')
    if (not fix or operation not in ('LOAD','DSCH') or abs(longitudinal)>1.5
            or (row.get('lift') or {}).get('type') not in (None,'',operation)):
        return False
    u,raw_v = local(*fix[:2])
    # The central divider makes the gap between lanes 3 and 4 wider.
    # The independently measured positions must agree on the same side.
    mid = .5*(CENTERS[2]+CENTERS[3])
    median = (index in (2,3) and nearest==index and abs(v-mid)>.25
              and (min(range(len(CENTERS)),key=lambda i:abs(CENTERS[i]-raw_v))==index
                   or (abs(raw_v-mid)<.35 and abs(longitudinal)<.85)))
    if (abs(raw_v-v)<1.75 and (abs(raw_v-CENTERS[index])<1.75 or median)
            and abs(u-local(truck['x'],truck['y'])[0])<2.):
        return 'measured_stop'
    return False


@dataclass
class Dock:
    name: str
    center: float
    floor: float
    reading: float
    shift: float
    crane: str
    # Quay only: centre of the selected lock set in world coordinates.
    locks: tuple = ()
    slot: str = ''
    slot_source: str = ''
    # Box +Y relative to the cab, in degrees. Only set at an RTG interchange.
    box_yaw_offset: float | None = None
    approach: tuple = ()
    basis: str = ''
    landing: tuple = ()
    seat_offset: float = 0.


@dataclass
class Cargo:
    box: object
    dock: Dock
    released: int
    task: str
    confirmed: bool = False
    source: str = 'handoff'
    leg: str = ''
    last_evidence: float = 0.
    estimated_size: bool = False
    partial: bool = False  # One end has already been picked up by a crane.


def _fresh(row, now, seconds, *, cargo_only=False):
    info = row.get('info', {})
    received = info.get('positionReceived', row.get('timestamp'))
    # A lamp-strip registration doesn't change the reported transport leg.
    # Never use that inferred lane as evidence of contact with a spreader.
    guard = row.get('obstacleGuard')
    reliable = not guard or (cargo_only and guard.get('reason')=='poleStrip' and not guard.get('waiting'))
    return (not row.get('pin') and not row.get('clearance') and reliable
            and not info.get('trackingState') and received is not None
            and 0 <= now-received/1000 < seconds)


def _leg(info):
    # The yard and waterside instructions have separate IDs. Both legs
    # of a move have the same taskType, but only one transports a box.
    area = str(info.get('targetAreaCode',''))
    operation = info.get('taskType')
    if not info.get('taskId') or operation not in ('LOAD','DSCH'):
        return ''
    if area == 'ANQU':
        return 'outbound' if operation == 'LOAD' else 'empty'
    if area.startswith('XQ') and len(area)==6 and area[2:].isalnum():
        return 'inbound' if operation == 'DSCH' else 'empty'
    return ''


def current_task(truck, tasks, now):
    data = (tasks or {}).get('vehicle/'+truck['name'])
    ident = truck.get('info',{}).get('taskId')
    if (data and ident and data.get('model') == truck['model'] and data.get('reported') == ident
            and data.get('state')=='active' and 0 <= now-data.get('updated',0)/1000 < 12.):
        matches = [item for item in data.get('items',()) if item.get('id')==ident]
        if len(matches)==1:
            return matches[0]
    return {}


class TruckDecks:
    def __init__(self, stacks, ground, yard=None):
        self.stacks, self.ground = stacks, ground
        self.external = ExternalStops(yard)
        self.loads = {}
        self.second = {}
        self.trucks = {}
        self.stopped = []
        self.claims = {}
        self.incoming = set()
        self.candidates = {}
        self.picked = {}
        self.lock_modes = {}
        self.drawn = {}
        self.drawn_second = {}
        self.checked_tasks = {}

    def cargo_request(self, requests, now):
        """Use one spare read-only task slot for a loaded ITK of uncertain size."""
        if len(requests)>=8:
            return None
        candidates = []
        for name, truck in self.trucks.items():
            key = 'vehicle/'+name
            cargo = self.loads.get(name)
            if (truck['model']!='ITK' or key in requests or not cargo or cargo.partial
                    or name in self.second or truck.get('offSurface')
                    or not _fresh(truck,now,3.,cargo_only=True)):
                continue
            task = truck['info'].get('taskId')
            if not task or not (cargo.estimated_size or cargo.box.length<9.):
                continue
            checked, retry = self.checked_tasks.get(name,(None,0.))
            if checked != task or now >= retry:
                candidates.append((cargo.estimated_size, retry if checked==task else 0., key))
        return min(candidates)[2] if candidates else None

    def begin(self, rows, now, tasks=None):
        self.now = now
        self.tasks = tasks or {}
        self.slot_hints = {}
        self.claims.clear()
        self.incoming.clear()
        self.trucks = {r['name']:r for r in rows if r['model'] in SEATS}
        # A close approach alone is ephemeral. A cached CAD instance can
        # outlive the truck's observation, but must not resurrect this box.
        for name,cargo in list(self.loads.items()):
            if cargo.source=='contact' and not cargo.confirmed and name not in self.trucks:
                self.forget(name)
        self.quay_targets = {}
        owners = {}
        for ship in rows:
            if ship['kind'] != 'ship' or ship.get('info',{}).get('stale') or ship.get('info',{}).get('hasShift'):
                continue
            for p in ship.get('plannedSlots') or ():
                if not p.get('crane'):
                    continue
                try:
                    bay, row, tier = (int(p[k]) for k in ('bay','row','tier'))
                except (KeyError,ValueError,TypeError,OverflowError):
                    continue
                if 0 < bay < 200 and 0 <= row < 100 and 0 < tier < 100:
                    owners.setdefault(bay*10000+row*100+tier,set()).add((ship.get('name'),p['crane']))
        self.candidates = {k:v for k,v in self.candidates.items() if k in self.trucks}
        for name, truck in self.trucks.items():
            truck.pop('deck_load', None)
            truck.pop('deck_alignment', None)
            item = current_task(truck,tasks,now)
            self.slot_hints[name] = position_hint(truck,item,now)
            if truck['model']=='OTK':
                # The external feed has no dedicated job query. A task type
                # or a zero-speed report alone cannot identify its load.
                if _fresh(truck,now,8.,cargo_only=True) and (name in self.loads or name in self.picked):
                    self._observe(truck,now,{})
                continue
            if _fresh(truck,now,3.,cargo_only=True):
                self._observe(truck,now,item)
                result = self.tasks.get('vehicle/'+name)
                task = truck.get('info',{}).get('taskId')
                if (truck['model']=='ITK' and name in self.loads and task and result
                        and result.get('reported')==task and result.get('model')=='ITK'):
                    # Do not let a pre-loading response suppress the first
                    # check after departure, even if the task ID is unchanged.
                    known = (item.get('size') and item.get('stage')!='待装车'
                             and not self.loads[name].estimated_size)
                    retry = math.inf if known else result.get('updated',0)/1000+30.
                    self.checked_tasks[name] = task, retry
                target = str(item.get('target',''))
                if (truck.get('quay') and truck.get('info',{}).get('targetAreaCode')=='ANQU'
                        and target.isascii() and target.isdigit() and len(target) in (6,7)
                        and target != '999999' and 0 < int(target)//10000 < 200):
                    self.quay_targets[name] = int(target), owners.get(int(target),set())
        self.external.begin(rows,now)
        # A spreader can query the same batch on many render ticks. Only
        # stopped vehicles can be captured. Keep row references so clearance,
        # interpolation and previous cranes' claims still take effect.
        self.stopped = []
        for name, truck in self.trucks.items():
            speed = truck.get('info', {}).get('vehicleSpeed')
            if (truck.get('quay') or truck.get('in_yard')) and type(speed) in (int, float) and abs(speed) <= .2:
                self.stopped.append((name, truck))

    def _otk_task_ok(self,row,truck,feet):
        """Reject a conflicting RTG instruction, including multi-box work."""
        task = self.tasks.get('rtg/'+row['name']) or {}
        if task.get('state')!='active' or not 0<=self.now-task.get('updated',0)/1000<12.:
            return True
        items = task.get('items',())
        if len(items)!=1:
            return False
        item = items[0]
        return (not item.get('secondSize') and item.get('workflow') not in ('双箱吊','双吊具')
                and item.get('size') in (None,'',str(feet))
                and item.get('truck') in (None,'',truck['name']))

    def _otk_contact(self, truck, dock, motion, feet, height, now):
        """A close single-box approach to a stopped inbound external truck."""
        name,info = truck['name'],truck['info']
        signal = str(info.get('withContainer',''))
        if (name in self.picked or motion.get('locked') is not False
                or signal in ('0','N') or (signal not in ('1','Y') and str(info.get('taskType'))!='16')
                or not -.55<=height-(dock.floor+HEIGHT)<=3.5):
            return
        current = self.loads.get(name)
        if current:
            if current.source=='contact':
                current.last_evidence = now
            return
        box = self.stacks.fallback(BOX_LENGTH[feet])
        self.stacks.discard(box)
        self.loads[name] = Cargo(box,dock,int(now*1000),info.get('taskId'),signal in ('1','Y'),
                                 source='contact',last_evidence=now)

    def _complete_pair(self, truck, cargo):
        """Keep the observed 20 ft box on its locks and fill the opposite end."""
        name = truck['name']
        if name in self.second or cargo.partial or cargo.box.length >= 9.:
            return
        dock = cargo.dock
        if dock.slot not in SMALL:
            dock.center,dock.slot,dock.slot_source = short_seat(truck['model'])
        if dock.slot_source=='default':
            dock.slot_source = 'task'
        end = 'front' if dock.slot=='rear' else 'rear'
        opposite = replace(dock,center=SEATS[truck['model']][0]+SMALL[end],
                           slot=end,slot_source='task',crane='',locks=())
        box = self.stacks.fallback(BOX_LENGTH[20])
        self.stacks.discard(box)
        self.second[name] = replace(cargo,box=box,dock=opposite,
                                    source='vehicle' if cargo.confirmed else 'route')

    def _observe(self, truck, now, item):
        name,info = truck['name'],truck.get('info',{})
        stamp = info.get('positionReceived',truck.get('timestamp'))
        task = info.get('taskId')
        signal = str(info.get('withContainer',''))
        full,empty = signal in ('1','Y'),signal in ('0','N')
        leg = _leg(info) if truck['model']=='ITK' else ''
        carrying = leg in ('outbound','inbound') and item.get('stage')!='待装车'
        hint = self.slot_hints[name]
        twin_task = (item.get('size')=='20*2' or
                     (item.get('size')=='20' and item.get('secondSize')=='20'))
        pair = twin_task and (not hint[0] or truck['model']=='ITK')
        if truck['model']=='ITK' and item.get('stage')=='待装车':
            pair = False
        size = '20' if hint[0] or pair else item.get('size')
        # Do not regenerate an inferred load from the same transport leg
        # after a crane has taken it, even if the empty report is delayed.
        if name in self.picked:
            old_task,old_leg = self.picked[name]
            if (task and task!=old_task) or (leg and leg!=old_leg) or (empty and not old_leg):
                self.picked.pop(name)
            else:
                return
        cargo = self.loads.get(name)
        if cargo:
            if (name in self.second and hint[1]=='vehicle' and cargo.source!='handoff'
                    and not pair and (truck['model']!='ITK' or item or task!=cargo.task)):
                other = self.second.pop(name)
                if other.dock.slot==hint[0]:
                    cargo = self.loads[name] = other
            if (not cargo.partial and name not in self.second and cargo.box.length<9. and hint[0]
                    and (cargo.dock.slot_source in ('','default','geometry') or hint[1]=='vehicle')
                    and not (pair and cargo.source=='handoff' and cargo.dock.slot in SMALL)):
                cargo.dock.center,cargo.dock.slot,cargo.dock.slot_source = short_seat(truck['model'],hint)
            # IECS can arrive after the position used to draw a single box.
            # A repeated position is enough to refine an existing load.
            upgrade = (truck['model']=='ITK' and pair and not cargo.partial and (full or carrying)
                       and name not in self.second and (not cargo.leg or cargo.leg==leg))
            refine = cargo.estimated_size and size in ('20','40','45') and (full or carrying)
            if stamp < cargo.released or (stamp==cargo.released and not (upgrade or refine)):
                return
            if cargo.source=='contact' and empty:
                self.forget(name)
                return
            if full:
                cargo.confirmed = True
                cargo.last_evidence = stamp/1000
            elif cargo.confirmed and empty:
                self.unload(name)
                return
            elif cargo.confirmed and now-cargo.last_evidence >= 180.:
                self.forget(name)
                return
            if carrying and (not cargo.leg or leg==cargo.leg):
                cargo.task,cargo.leg = task,leg
                cargo.last_evidence = stamp/1000
            elif not cargo.confirmed:
                # A task-number change alone is NOT an unloading event.
                # Bound an unsupported handoff, but keep the measured box
                # through the entire matching trip, including long waits.
                ended = ((cargo.leg and leg and leg!=cargo.leg) or
                         (cargo.source=='route' and item.get('stage')=='待装车'))
                ttl = 180. if cargo.source=='handoff' else 12.
                if ended or now-cargo.last_evidence >= ttl:
                    self.forget(name)
                return
            if upgrade and cargo.box.length < 9.:
                self._complete_pair(truck, cargo)
            if cargo.source in ('handoff','contact'):
                return
            if cargo.confirmed:
                cargo.source = 'vehicle'
            if not ((cargo.estimated_size and size in ('20','40','45'))
                    or (upgrade and cargo.box.length>=9.)):
                return
            full = cargo.confirmed
            self.forget(name)
        elif not full:
            # ITK can report zero for the whole haul. Require two distinct
            # fresh observations of the same loaded leg, never just LOAD.
            if not carrying:
                self.candidates.pop(name,None)
                return
            before = self.candidates.get(name)
            if not before or before[:2]!=(task,leg) or not 0 <= stamp-before[2] < 3000:
                self.candidates[name] = (task,leg,stamp)
                return
            if before[2]==stamp:
                return
        if truck['model']=='OTK':
            return
        self.candidates.pop(name,None)
        known = size in ('20','40','45')
        feet = int(size) if known else 40
        center,floor = SEATS[truck['model']]
        if feet==45 and truck['model']=='ITK':
            center -= (BOX_LENGTH[45]-BOX_LENGTH[40])/2
        dock = Dock(name,center,floor+self.ground,0.,0.,'')
        if feet==20:
            dock.center,dock.slot,dock.slot_source = short_seat(truck['model'],hint)
        box = self.stacks.fallback(BOX_LENGTH[feet])
        self.stacks.discard(box)
        self.loads[name] = Cargo(box,dock,stamp,task,full,'vehicle' if full else 'route',
                                 leg if carrying else '',stamp/1000,not known)
        if pair:
            self._complete_pair(truck, self.loads[name])

    def align(self, row, motion, rig, load, now):
        # Resolve from the actual trolley stop, never from an instruction's
        # target bay. Do not extrapolate a moving truck to compensate for lag.
        if (not rig.guide or not _fresh(row,now,8.) or not row.get('site','').startswith('Yard_')
                or row.get('info',{}).get('mgRunning') in ('1',1) or row.get('dockingBay')
                or 'lane_reading_m' in motion or 'trolley_direction' in motion):
            return None
        reading, lane = rig.guide[0]
        if abs(motion['trolley_m']-reading) > 1.05:
            return None
        feet = (20 if load.length < 9 else 45 if load.length > 13 else 40) if load else motion.get('size_ft')
        if feet not in (20,40,45):
            return None
        theta = math.radians(row['yaw'])
        c,s = math.cos(theta), math.sin(theta)
        along = -rig.datum[1]
        x,y = row['x']+c*along-s*lane, row['y']+s*along+c*lane
        result = self._unique(row,x,y,c,s,feet,reading,now,False)
        if result:
            dock,truck,tx,ty,yaw = result
            # Keep the door end of a suspended box. For an inbound OTK
            # without a previous lift, use the local stack's model axis.
            carried = self.stacks.poses.get(load)
            yard = self.stacks.yards.get(row['site'][5:])
            if carried or yard:
                box_yaw = carried[2] if carried else yard.yaw
                dock.box_yaw_offset = 180. if math.cos(math.radians(box_yaw-yaw)) < 0 else 0.
            if truck['model']=='OTK':
                dock.shift = self.external.register(truck,row['name'],(tx,ty,yaw),now)
                if load is None:
                    height = rig.contact(motion)[2]+motion['hoist_m']
                    self._otk_contact(truck,dock,motion,feet,height,now)
            else:
                truck.update(x=tx,y=ty,yaw=yaw,deck_alignment=dict(crane=row['name'],shift=dock.shift))
            motion.update(deck_vehicle=dock.name, deck_shift=dock.shift)
            if dock.slot:
                truck['deck_alignment'].update(slot=dock.slot,slot_source=dock.slot_source)
                motion.update(deck_slot=dock.slot,deck_slot_source=dock.slot_source)
            if load:
                self.incoming.add(dock.name)
            return dock

    def _check_landing(self, row, truck, dock, previous, feet, x, y):
        """Confirm an elevated discharge stop without changing the PLC datum."""
        from port_mqtt_quay import CENTERS, LAND_WHEEL, local
        motion,info = row['motion'],truck['info']
        lane = truck.get('number')
        delta = motion['hoist_m']-dock.floor-HEIGHT
        # H104: repeated landed readings at 6.35 m for an empty single
        # chassis. Do not reinterpret all heights or admit a fly-over.
        if (not motion.get('landed') or feet not in (20,40) or truck['model']!='ITK'
                or (feet==20 and dock.slot_source=='default')
                or motion.get('size_ft') not in (feet,None) or abs(delta-HEIGHT)>.45
                or lane not in ('1','2','3','4','5','6') or dock.shift>2.5
                or info.get('taskType')!='DSCH'
                or (row.get('lift') or {}).get('type')=='LOAD'
                or str(row['info'].get('moveBayStatus'))=='1' or row['info'].get('positionConflict')
                or truck.get('offSurface') or truck.get('pin') or self._occupied(dock)
                or str(info.get('withContainer')) not in ('0','N')):
            return
        v = local(x,y)[1]
        if (abs(CENTERS[int(lane)-1]-v)>1.6 or
                abs(CENTERS[int(lane)-1]-local(*dock.locks)[1])>.25):
            return
        # monitor_realMsg can report DSCH / ANQU throughout the stop
        # without an instruction ID. Require the measured station to
        # corroborate the rendered seat in that case. Never invent an ID.
        task_id = info.get('taskId')
        if not task_id:
            fix = truck.get('_roadFix')
            if not fix:
                return
            raw_u,raw_v = local(*fix[:2])
            # A stopped ITK at the inland rail can report the wheel-side
            # antenna. Require the very same outer lane and measured seat.
            edge = (lane=='6' and LAND_WHEEL<=raw_v<=CENTERS[5]
                    and abs(v-CENTERS[5])<=1.5 and dock.shift<=1.7)
            if (info.get('positionSource') not in ('monitor_realMsg','real_data')
                    or info.get('targetAreaCode')!='ANQU' or info.get('positionConflict')
                    or abs(raw_u-local(truck['x'],truck['y'])[0])>1.1
                    or (abs(raw_v-v)>2.5 and not edge)):
                return
        stamp = row['plc']['received']
        if previous and previous.name==dock.name and previous.landing and previous.center==dock.center:
            started,task,top,origin = previous.landing
            if (0 <= stamp-started <= 4500 and abs(top-motion['hoist_m'])<=.20
                    and math.dist(origin,dock.locks)<.35 and task==task_id):
                dock.landing = previous.landing
                if previous.seat_offset:
                    dock.seat_offset = previous.seat_offset
                elif motion['locked'] is True and stamp-started>=120:
                    dock.seat_offset = round(delta,4)
                return
        if (motion['locked'] is True and motion.get('size_ft')==feet
                and info.get('targetAreaCode')=='ANQU'):
            dock.landing = (stamp,task_id,motion['hoist_m'],dock.locks)

    def quay_dock(self, row, x, y, c, s, feet, previous=None):
        # Use the raw contact for eligibility. A rendered correction must
        # never expand the capture radius or pull a queue into another lane.
        motion = row['motion']
        if (feet not in BOX_LENGTH or motion['trolley_m']>14. or not _fresh(row,self.now,8.)
                or row.get('info',{}).get('gantryState') in (1,'1')
                or motion['hoist_m'] > 10.):
            return None
        result = self._unique(row,x,y,c,s,feet,0.,self.now,True,previous)
        if not result:
            return None
        dock,truck,_,_,_ = result
        target, assignments = self.quay_targets.get(dock.name,(None,()))
        hint = row.get('lift') or {}
        # Different vessels can use the same bay/row/tier number.
        owners = {crane for ship,crane in assignments if not hint.get('ship') or ship==hint['ship']}
        if ((owners and owners != {row['name']}) or
                (target and hint.get('slot') and str(target) != str(hint['slot']).lstrip('0'))):
            return None
        cargo = self._occupied(dock)
        if cargo and not cargo.estimated_size and abs(cargo.box.length-feet*.3048) > .15:
            return None
        if cargo and feet == 20 and not cargo.estimated_size and abs(cargo.dock.center-dock.center) > .2:
            return None
        angle = math.radians(truck['yaw'])
        dock.locks = (truck['x']+math.cos(angle)*dock.center, truck['y']+math.sin(angle)*dock.center)
        self._check_landing(row,truck,dock,previous,feet,x,y)
        if dock.seat_offset:
            motion['deck_height_offset_m'] = dock.seat_offset
        if motion['hoist_m'] <= 6.:
            dock.approach = previous.approach if dock.basis=='held_stop' else (truck['x'],truck['y'],x,y)
        self.claims[dock.name] = dock
        truck['deck_alignment'] = dict(crane=row['name'],shift=dock.shift,tool=True)
        motion.update(deck_vehicle=dock.name,deck_shift=dock.shift,
                      deck_lane=truck.get('number'),deck_basis=dock.basis)
        if dock.slot:
            truck['deck_alignment'].update(slot=dock.slot,slot_source=dock.slot_source)
            motion.update(deck_slot=dock.slot,deck_slot_source=dock.slot_source)
        return dock

    def _unique(self, row, x, y, c, s, feet, reading, now, quay, previous=None):
        candidates = []
        job = crane_task(row,self.tasks,now)
        if quay:
            task = self.tasks.get('qc/'+row['name']) or {}
            if job.get('platform'):
                return None
            if (task.get('state')=='active' and 0<=now-task.get('updated',0)/1000<12.
                    and (not job or task.get('count',len(task.get('items',())))!=1)):
                return None
        if job and (not single(job) or job.get('size') not in ('',None,str(feet))):
            return None
        for name, truck in self.stopped:
            if job.get('truck') and job['truck']!=name:
                continue
            if name in self.second and feet!=20:
                continue
            external = truck['model']=='OTK'
            if name in self.claims or not truck.get('quay' if quay else 'in_yard'):
                continue
            if external:
                # A held correction cannot authorize another shift on the next bay.
                px,py,angle = self.external.originals[name]
            else:
                px,py,angle = truck['x'],truck['y'],truck['yaw']
            if (abs(x-px) > _DOCK_REACH or abs(y-py) > _DOCK_REACH
                    or not _fresh(truck,now,8. if external else 3.)):
                continue
            if external:
                if (quay or feet not in (20,40) or not truck.get('number')
                        or any(str(row['info'].get(k))=='1' for k in ('mgRunning','gantryState','moveBayStatus'))
                        or row['info'].get('positionConflict')
                        or row.get('motion',{}).get('size_ft')!=feet
                        or not self._otk_task_ok(row,truck,feet)):
                    continue
                cargo = self.loads.get(name)
                if cargo and abs(cargo.box.length-BOX_LENGTH[feet])>.15:
                    continue
            if quay and (truck.get('changing') or truck.get('work_lane')):
                continue
            # A lateral rescue from a stack does not establish a handoff.
            # Wait for an independently verified arrival at this work lane.
            if (not quay and not truck.get('work_lane')
                    and truck.get('yardGuard') in ('reported','unique','continuity')):
                continue
            if not quay and truck.get('work_lane'):
                stop = truck['work_lane']
                bay = row.get('alignedBay') or row.get('reportedBay')
                if stop['block']!=row['site'][5:] or (bay and bay!=stop['bay']):
                    continue
            delta = math.radians(angle-row['yaw'])
            if abs(math.sin(delta)) > .12:
                continue
            sign = 1 if math.cos(delta)>0 else -1
            dx,dy = x-px, y-py
            parallel, cross = sign*(dx*c+dy*s), dy*c-dx*s
            seat_axis = parallel
            queued = quay and bool(truck.get('spacing'))
            if queued:
                # Infer a short seat from the measured station, then align
                # to the visible lock set. Never move the queue to the tool.
                fix = truck.get('_roadFix')
                info = truck['info']
                if (truck['model']!='ITK' or not fix or abs(truck['spacing'])>1.
                        or info.get('targetAreaCode')!='ANQU' or info.get('taskType') not in ('DSCH','LOAD')
                        or abs(cross)>1.6 or abs((y-fix[1])*c-(x-fix[0])*s)>2.5):
                    continue
                seat_axis = sign*((x-fix[0])*c+(y-fix[1])*s)
                if abs(seat_axis-parallel)>1.1:
                    continue
            center, floor = SEATS[truck['model']]
            slot = source = ''
            if feet == 20:
                load = self.loads.get(name)
                hint = (None,None) if name in self.second else self.slot_hints.get(name,(None,None))
                if job.get('truck')==name and job.get('deckSlot') in SMALL:
                    # The sensor may still describe the first box when a
                    # second, individually assigned one is being lowered.
                    hint = job['deckSlot'],'crane'
                previous_seat = load.dock if load and name not in self.second else None
                # A second single lift can serve the opposite seat after
                # the same truck has advanced by one 20 ft lock interval.
                if (quay and previous_seat and not hint[0] and load.source=='handoff'
                        and load.box.length<9. and previous_seat.crane==row['name']
                        and truck['info'].get('taskType')=='DSCH'
                        and truck['info'].get('targetAreaCode')=='ANQU'
                        and abs(previous_seat.center-seat_axis)>4.8):
                    previous_seat = None
                center,slot,source = short_seat(truck['model'],hint,
                    job=job, previous=previous_seat, parallel=seat_axis)
                if name in self.second and source=='default':
                    continue
            elif feet == 45 and truck['model']=='ITK':
                center -= (13.716-12.192)/2
            if abs(parallel-center)>(3.25 if feet==20 else 3.):
                continue
            if queued and (abs(seat_axis-center)>1.35 or abs(parallel-center)>2.25):
                continue
            basis = 'queue_stop' if queued else 'direct'
            if abs(cross)>1.3:
                basis = quay and _quay_lane_match(row,truck,job,x,y,cross,parallel-center,previous)
                if not basis:
                    continue
            yaw = (row['yaw']+(180. if sign < 0 else 0.))%360.
            tx,ty = x-c*sign*center,y-s*sign*center
            if (external or (feet==20 and not quay)) and not self.external.clear(truck,(tx,ty,yaw)):
                continue
            dock = Dock(name, center, floor+self.ground, reading,
                        round(math.hypot(parallel-center,cross),3), row['name'],slot=slot,slot_source=source,
                        basis=basis)
            candidates.append((dock,truck,tx,ty,yaw))
        if len(candidates)!=1:
            return None
        dock = candidates[0][0]
        cargo = self.at(dock)
        if (feet==20 and cargo and cargo.box.length<9 and cargo.dock.slot_source=='default'
                and dock.slot_source!='default'):
            cargo.dock.center,cargo.dock.slot,cargo.dock.slot_source = dock.center,dock.slot,dock.slot_source
        if not quay:
            self.claims[dock.name] = dock
        return candidates[0]

    def forget(self, name):
        self.checked_tasks.pop(name,None)
        self.candidates.pop(name,None)
        self.picked.pop(name,None)
        self.lock_modes.pop(name,None)
        self.drawn.pop(name,None)
        self.drawn_second.pop(name,None)
        other = self.second.pop(name,None)
        if other:
            self.stacks.transferred.discard(other.box)
        cargo = self.loads.pop(name, None)
        if cargo:
            self.stacks.transferred.discard(cargo.box)
        return cargo

    def unload(self, name):
        cargo = self.forget(name)
        info = self.trucks[name].get('info',{})
        self.picked[name] = (info.get('taskId') or cargo.task, _leg(info) or cargo.leg)

    def at(self,dock):
        other = self.second.get(dock.name)
        if other and other.dock.slot==dock.slot:
            return other
        return self.loads.get(dock.name)

    def _occupied(self,dock):
        cargo = self.at(dock)
        if (cargo and cargo.source=='handoff' and cargo.box.length<9.
                and {cargo.dock.slot,dock.slot}==set(SMALL)
                and dock.slot_source!='default'):
            return None
        return cargo

    def take(self, dock, height, feet):
        cargo = self.at(dock)
        if not cargo or abs(height-dock.floor-cargo.box.height) > .85:
            return None
        # Match the actual deck mesh after any turns en route. A vehicle
        # report without a preceding handoff uses zero offset in _render_box.
        yaw = None
        if dock.box_yaw_offset is not None:
            yaw = self.trucks[dock.name]['yaw'] + (cargo.dock.box_yaw_offset or 0.)
        if cargo.estimated_size and feet!=40:
            self.unload(dock.name)
            return self.stacks.fallback(BOX_LENGTH[feet],yaw=yaw)
        if abs(cargo.box.length-feet*.3048) > .15 or abs(cargo.dock.center-dock.center) > .2:
            return None
        if dock.name in self.second:
            if feet!=20 or dock.slot_source=='default':
                return None
            other = self.second.pop(dock.name)
            if other is not cargo:
                self.loads[dock.name] = other
            self.loads[dock.name].partial = True
            self.stacks.transferred.discard(cargo.box)
        else:
            self.unload(dock.name)
        # The old yard slot no longer owns the load, including on PLC loss.
        box = replace(cargo.box,block='',slot=0,real=False,yaw=yaw)
        self.stacks.held[box] = None
        return box

    def place(self, dock, box, received, height):
        old = self.loads.get(dock.name)
        if abs(height-box.height-dock.floor)>.85:
            return False
        opposite = (old and (old.source=='handoff' or old.partial) and {old.dock.slot,dock.slot}==set(SMALL)
                    and old.box.length<9. and box.length<9. and dock.slot_source!='default')
        if dock.name in self.second:
            # A late physical landing can replace a task-inferred box on
            # the same locks. Never discard a box received from a crane.
            if not opposite or self.second[dock.name].source=='handoff':
                return False
        if old and old.source=='handoff' and not opposite:
            return False
        if not opposite:
            self.forget(dock.name)
        else:
            old.partial = False
        self.incoming.discard(dock.name)
        task = self.trucks[dock.name].get('info',{}).get('taskId')
        self.stacks.discard(box)
        self.stacks.transferred.add(box)
        target = self.second if opposite else self.loads
        target[dock.name] = Cargo(box,dock,received,task,last_evidence=received/1000)
        return True

    def visible_load(self,row):
        cargo = self.loads.get(row['name'])
        if row.get('pin') or (cargo and row['name'] in self.incoming and cargo.source!='handoff'):
            return None
        return cargo

    def render(self, row, root):
        # A child of the live vehicle follows the exact interpolated pose,
        # including turns and dropouts, without a second independent track.
        cargo = self.visible_load(row)
        other = self.second.get(row['name']) if cargo else None
        if row['model'] in ('OTK','ITK') and not row.get('pin'):
            # Select this truck's locks, never those on the shared tractor.
            # A verified landing can select the short lock set before release.
            dock = self.claims.get(row['name'])
            slot = cargo.dock.slot if cargo else dock.slot if dock else ''
            mode = {'front':'ISO20Front','rear':'ISO20Rear'}.get(slot,'ISO40')
            if other:
                mode = 'ISO20Twin'
            name = row['name']
            if self.lock_modes.get(name) != mode:
                from port_mqtt_steering_cad import select_deck_locks
                if select_deck_locks(root, mode):
                    self.lock_modes[name] = mode
        self._render_box(root,'DeckLoad',row['name'],cargo,self.drawn)
        self._render_box(root,'SecondDeckLoad',row['name'],other,self.drawn_second)
        if not cargo:
            return
        box, dock = cargo.box, cargo.dock
        row['deck_load'] = dict(crane=dock.crane, received=cargo.released,
                                size=round(box.length/.3048), confirmed=cargo.confirmed,
                                source=cargo.source, estimated_size=cargo.estimated_size, leg=cargo.leg)
        if dock.seat_offset:
            row['deck_load']['height_offset_m'] = dock.seat_offset
        if dock.slot:
            row['deck_load'].update(slot=dock.slot,slot_source=dock.slot_source)
        if other:
            row['deck_load'].update(count=2,slot='both')

    def _render_box(self,root,child,name,cargo,drawn):
        # The truck root carries the child's motion. Only a different box
        # or a corrected seat needs USD work. Snapshot the mutable dock
        # coordinates separately, and remember empty slots until forget().
        seat = (cargo.dock.center, cargo.dock.floor) if cargo else None
        previous = drawn.get(name)
        if previous and previous[0] is cargo and previous[1] == seat:
            return
        stage = root.GetStage()
        existing = root.GetChild(child)
        if existing and (not cargo or not previous or previous[0] is not cargo):
            stage.RemovePrim(existing.GetPath())
            existing = None
        if not cargo:
            drawn[name] = (None, None)
            return
        box,dock = cargo.box,cargo.dock
        if existing:
            pos = existing.GetAttribute('xformOp:translate')
            center = Gf.Vec3d(dock.center,0.,dock.floor-self.ground)
            if pos.Get()!=center:
                pos.Set(center)
            drawn[name] = (cargo, seat)
            return
        path = str(root.GetPath())+'/'+child
        body = UsdGeom.Xform.Define(stage,path)
        body.AddTranslateOp().Set(Gf.Vec3d(dock.center,0.,dock.floor-self.ground))
        body.AddRotateZOp().Set((dock.box_yaw_offset or 0.)-90.)
        body.AddScaleOp().Set(Gf.Vec3f(*_scale(box)))
        yard = self.stacks.yards.get(box.block)
        schema = UsdGeom.Xform if yard and box.model in yard.models else UsdGeom.Mesh
        mesh = schema.Define(stage,path+'/CAD').GetPrim()
        source = (yard.inst.GetPrototypesRel().GetTargets()[yard.display_index(box)] if yard else
                  MODELS+next(iter(self.stacks.yards.values())).names[box.proto])
        mesh.GetReferences().AddInternalReference(source)
        mesh.SetInstanceable(False)
        if yard:
            print_load(stage,path,yard,box)
        drawn[name] = (cargo, seat)
