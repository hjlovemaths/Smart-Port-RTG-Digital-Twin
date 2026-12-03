"""Deterministic IECS scheduling kernel; independent of Kit and USD.

Trucks reserve overlapping travel corridors and wait for work lanes and cranes.
"""
import copy
import json
import math
import sqlite3
import time
from collections import deque
from uuid import uuid4
# Kit may cache the services directory before a newly added sibling exists.
# Resolve the calibration file explicitly instead of depending on that cache.
import importlib.util
import sys
from pathlib import Path
if 'iecs_geometry' not in sys.modules:
    _geometry_path=Path(__file__).resolve().with_name('iecs_geometry.py')
    _geometry_spec=importlib.util.spec_from_file_location('iecs_geometry',_geometry_path)
    _geometry_module=importlib.util.module_from_spec(_geometry_spec)
    sys.modules['iecs_geometry']=_geometry_module
    try:
        _geometry_spec.loader.exec_module(_geometry_module)
    except Exception:
        sys.modules.pop('iecs_geometry',None)
        raise
from iecs_geometry import TRUCK_LANE_X,YARD_ROW_ONE_X,GATE_ENTRY_STOP,GATE_ENTRY_FRONT_STOP,GATE_EXIT_STOP,GATE_EXIT_END,truck_load_point
from iecs_collision import TRUCK_MOTION_SUBSTEP, route_conflicts_with_stop
MAX_ACTIVE_TRUCKS=5
TRUCK_FORWARD_SPEED=8.
TRUCK_REVERSE_SPEED=2.
QUAY_CROSSINGS=(-5.375,126.05,256.30,386.55)
CROSS_LANE_OFFSET=1.85
QUAY_END_TURN_Y=503.5
QUAY_RETURN_X=-206.2

FLOWS = {'unload': '卸船入场', 'load': '堆场装船', 'gate_in': '外车进场落箱',
         'gate_out': '外车提箱出场', 'transfer': '场内转栈'}
BLOCKS = {'1C': (-5.375,126.05), '2C': (126.05,256.30),
          '3C': (256.30,386.55), '4C': (386.55,496.30)}


def distance(a,b):
    return math.dist(a,b)


def yard(block='2C', bay=40):
    lower,upper=BLOCKS[block]
    if bay % 2 or not 2 <= bay <= (40 if block=='4C' else 90):
        raise ValueError('40FT 演示箱需要有效偶数贝位')
    y=lower+3.7+((bay-2)/2)*2.675+2.475
    return {'id':f'{block}{bay:03d}/R1/T1','kind':'yard', 'block':block,
            'bay':bay,'point':[YARD_ROW_ONE_X,y,.57], 'stop':[TRUCK_LANE_X,y,.085]}


def quay(index=0):
    y=170+index*10
    return {'id':f'SHIP/DEMO/{index:03d}','kind':'quay',
            'point':[-246,y,1.1], 'stop':[-231.15,y,.085]}


def shift_x(point, offset):
    return [point[0]+offset,*point[1:]]


def gate(index=0,*,outbound=False,parking_shift=0.):
    stop=GATE_EXIT_STOP if outbound else GATE_ENTRY_STOP
    stop=shift_x(stop,parking_shift)
    return {'id':f'GATE/{index:03d}','kind':'gate',
            'point':[*stop[:2],.57], 'stop':list(stop)}


def quay_crossings(start,end,source,target):
    if target and target['kind']=='quay':
        # Enter upstream of the lift, with room to straighten out before stopping.
        upstream=[y for y in QUAY_CROSSINGS if y+CROSS_LANE_OFFSET>end[1]+6.]
        if not upstream and target.get('terminal_turn') and QUAY_END_TURN_Y>end[1]+6.:
            upstream=[QUAY_CROSSINGS[-1]]
        return sorted(upstream,key=lambda y:(round(abs(y-start[1])+abs(y-end[1]),3),abs(y-start[1]),y))
    if source and source['kind']=='quay':
        # All five work lanes under the STS run toward decreasing scene Y.
        return [y for y in reversed(QUAY_CROSSINGS) if y-CROSS_LANE_OFFSET<start[1]-.5]
    return []


def route(start,end,source=None,target=None,*,quay_cross=None,parking_shift=0.):
    """Work lanes always decrease Y. Reach an upper entrance before the stop."""
    if target and target['kind'] in ('gate_entry','exit'):
        direction=-1 if target['kind']=='gate_entry' else 1
        if direction*(end[0]-start[0])<0 or abs(end[1]-start[1])>1e-6:
            raise ValueError('Invalid straight gate segment')
        return [list(start),list(end)]
    if (source and target and source['kind']==target['kind']=='yard'
            and source.get('block')==target.get('block')
            and abs(start[0]-end[0])<1e-6
            and abs(start[0]-source['stop'][0])<1e-6
            and abs(end[0]-target['stop'][0])<1e-6
            and end[1]<=start[1]):
        # Same work lane, downstream destination: no exit/re-entry loop.
        # The scheduler still reserves the road before executing this segment.
        return [list(start),list(end)]
    points=[list(start)]
    north_x,south_x=119.85+parking_shift,116.15+parking_shift
    def add(x,y):
        p=[x,y,.085]
        if distance(points[-1],p)>1e-6: points.append(p)
    if source and source['kind']=='yard':
        lower,_=BLOCKS[source['block']]
        add(source['stop'][0],lower-1.85); add(south_x,lower-1.85)
    elif source and source['kind']=='quay':
        choices=quay_crossings(start,end,source,None)
        if not choices:raise ValueError('No legal quay exit in current travel direction')
        crossing=quay_cross if quay_cross is not None else choices[0]
        add(start[0],crossing-CROSS_LANE_OFFSET);add(north_x,crossing-CROSS_LANE_OFFSET)
    if target and target['kind']=='yard':
        _,upper=BLOCKS[target['block']]
        approach=upper+1.85
        collector=north_x if approach>=points[-1][1] else south_x
        add(collector,points[-1][1]); add(collector,approach)
        add(target['stop'][0],approach); add(end[0],end[1])
    elif target and target['kind']=='quay':
        choices=quay_crossings(points[-1],end,None,target)
        if not choices:raise ValueError('No suitable upstream quay crossing')
        junction=(quay_cross if quay_cross is not None else choices[0])+CROSS_LANE_OFFSET
        collector=north_x if junction>=points[-1][1] else south_x
        add(collector,points[-1][1]); add(collector,junction)
        if target.get('terminal_turn') and junction <= end[1]+6.:
            add(QUAY_RETURN_X,junction); add(QUAY_RETURN_X,QUAY_END_TURN_Y)
            junction=QUAY_END_TURN_Y
        add(end[0],junction); add(end[0],end[1])
    else:
        collector=north_x if end[1]>=points[-1][1] else south_x
        add(collector,points[-1][1]); add(collector,end[1]); add(end[0],end[1])
    return rounded_path(points)


def rounded_path(points,radius=3.):
    result=[points[0]]
    for a,b,c in zip(points,points[1:],points[2:]):
        u=[b[i]-a[i] for i in range(3)];v=[c[i]-b[i] for i in range(3)]
        lu=math.sqrt(sum(x*x for x in u));lv=math.sqrt(sum(x*x for x in v))
        if lu<1e-6 or lv<1e-6:continue
        cut=min(radius,lu*.3,lv*.3)
        entry=[b[i]-u[i]*cut/lu for i in range(3)]
        leave=[b[i]+v[i]*cut/lv for i in range(3)]
        result.append(entry)
        for n in range(1,17):
            t=n/16
            result.append([(1-t)**2*entry[i]+2*t*(1-t)*b[i]+t*t*leave[i] for i in range(3)])
    result.append(points[-1]);return result


def waterfront_route(vehicle, start, end, source, target, crossing=None, *, parking_shift=0.):
    """Join the collector from an angled bay and reverse the same approach on return."""
    spur = vehicle['parking_exit']
    collector = spur[-1]
    north_x, south_x = collector[0], 116.15+parking_shift
    z = collector[2]
    if target:
        entry_y = ((crossing if crossing is not None else quay_crossings(collector,end,None,target)[0])
                   if target['kind']=='quay' else BLOCKS[target['block']][1]) + CROSS_LANE_OFFSET
        feeder = []
        if entry_y < collector[1]:
            turn_y = next(y for y in QUAY_CROSSINGS if y > collector[1] + 5)
            feeder = [[north_x,turn_y,z], [south_x,turn_y,z]]
        departure = feeder[-1] if feeder else collector
        road = route(departure,end,target=target,quay_cross=crossing,parking_shift=parking_shift)
        return spur + feeder + road[1:], None
    exit_y = ((crossing if crossing is not None else quay_crossings(start,collector,source,None)[0])
              if source['kind']=='quay' else BLOCKS[source['block']][0]) - CROSS_LANE_OFFSET
    if exit_y > collector[1] - 5:
        turn_y = max(y for y in QUAY_CROSSINGS if y < collector[1] - 5)
        road = route(start,[south_x,turn_y,z],source=source,quay_cross=crossing,parking_shift=parking_shift)
        road += [[north_x,turn_y,z],collector]
    else:
        road = route(start,collector,source=source,quay_cross=crossing,parking_shift=parking_shift)
    return road + list(reversed(spur[:-1])), len(road)


def road_cells(path):
    """Reserve 5 m cells around each leg to leave room for the truck envelope."""
    cells=set()
    for a,b in zip(path,path[1:]):
        steps=max(1,math.ceil(distance(a,b)/2.))
        for i in range(steps+1):
            x,y=(a[j]+(b[j]-a[j])*i/steps for j in (0,1))
            for col in range(math.floor((x-4.2)/5),math.floor((x+4.2)/5)+1):
                for row in range(math.floor((y-4.2)/5),math.floor((y+4.2)/5)+1):
                    cells.add((col,row))
    return cells


def work_lane(location):
    if location is None:return None
    if location['kind']=='yard':
        yard_number=location.get('yard')
        return f"yard:{yard_number:02d}:{location['block']}" if yard_number else 'yard:'+location['block']
    if location['kind']=='quay' and 'lane' in location:return f"quay:{location['lane']}"
    if location['kind']=='gate_entry':return 'gate'
    if location['kind'] in ('quay','gate'):return location['kind']
    return None


def required_work_lanes(order, vehicle, destination):
    lane = work_lane(destination)
    required = {lane} if lane else set()
    # Reserve both handoff lanes before dispatch where needed, so a truck
    # cannot hold its source while another truck waits to leave its target.
    if (order['step'] == 0 and order['flow'] in ('unload', 'transfer')
            and (not order.get('requested_vehicle') or vehicle.get('parking_exit'))):
        required.add(work_lane(order['target']))
    if destination and destination['kind'] == 'gate_entry' and order['flow'] == 'gate_out':
        required.add(work_lane(order['source']))
    return required


def trip_route(vehicle, step, start, end, source, target, crossing=None, *, parking_shift=0.):
    if vehicle.get('parking_exit') and step in (0, 4):
        return waterfront_route(vehicle, start, end, source, target, crossing, parking_shift=parking_shift)
    return route(start, end, source, target, quay_cross=crossing, parking_shift=parking_shift), None


class PortRoad:
    """Reserve a swept truck envelope, releasing cells after the last pass."""

    def __init__(self, path, vehicle, reverse_from):
        length, width = vehicle.get('body_size', (7.9, 1.6))
        turn_radius = math.hypot(length, width) / 2 + TRUCK_MOTION_SUBSTEP
        previous_heading = vehicle['heading']
        releases = []
        last_pass = {}
        for leg, (start, end) in enumerate(zip(path, path[1:]), 1):
            dx, dy = end[0] - start[0], end[1] - start[1]
            segment = distance(start, end)
            if segment < 1e-8:
                continue
            heading = math.degrees(math.atan2(dx, -dy))
            if reverse_from is not None and leg >= reverse_from:
                heading += 180.
            radians = math.radians(heading)
            extent_x = (abs(math.sin(radians)) * length + abs(math.cos(radians)) * width) / 2
            extent_y = (abs(math.cos(radians)) * length + abs(math.sin(radians)) * width) / 2
            turns = abs((heading - previous_heading + 180.) % 360. - 180.) > 1e-8
            steps = math.ceil(segment / 2.)
            x, y = start[:2]
            for i in range(1, steps + 1):
                nx, ny = end[:2] if i == steps else (start[0] + dx * i / steps, start[1] + dy * i / steps)
                low_x, high_x = min(x, nx) - extent_x, max(x, nx) + extent_x
                low_y, high_y = min(y, ny) - extent_y, max(y, ny) + extent_y
                if i == 1 and turns:
                    low_x, high_x = min(low_x, x - turn_radius), max(high_x, x + turn_radius)
                    low_y, high_y = min(low_y, y - turn_radius), max(high_y, y + turn_radius)
                for col in range(math.floor(low_x), math.floor(high_x) + 1):
                    for row in range(math.floor(low_y), math.floor(high_y) + 1):
                        last_pass[col, row] = len(releases)
                releases.append((leg, -segment * (steps - i) / steps, set()))
                x, y = nx, ny
            previous_heading = heading
        for cell, index in last_pass.items():
            releases[index][2].add(cell)
        self.cells = set(last_pass)
        self.releases = deque(releases)

    def release_behind(self, path_index, remaining):
        progress = (path_index, -remaining)
        while self.releases and self.releases[0][:2] < progress:
            _, _, cells = self.releases.popleft()
            self.cells.difference_update(cells)


class PortDispatch:
    """Keep a stopped truck from blocking another active order's remaining trip."""

    def __init__(self, orders, vehicles, parking_shift, quay_clearance=None):
        self.trips = {}
        self.conflicts = {}
        self.priority = {}
        self.departures = {}
        for order in orders:
            vehicle = vehicles[order['requested_vehicle']]
            home = vehicle['home']
            source, target = order['source'], order['target']
            legs = {}
            travel_time = 0.
            for step, start, end, origin, destination in (
                (0, home, source['stop'], None, source),
                (2, source['stop'], target['stop'], source, target),
                (4, target['stop'], home, target, None),
            ):
                crossings = quay_crossings(start, end, origin, destination) or [None]
                routes = [trip_route(vehicle, step, start, end, origin, destination, crossing,
                                     parking_shift=parking_shift) for crossing in crossings]
                legs[step] = [path for path, _ in routes]
                travel_time += min(
                    sum(distance(a, b) / (
                        TRUCK_REVERSE_SPEED if reverse_from is not None and i >= reverse_from else TRUCK_FORWARD_SPEED
                    ) for i, (a, b) in enumerate(zip(path, path[1:]), 1))
                    for path, reverse_from in routes
                )
                if step == 0:
                    # Only use the nominal first leg to decide when to dispatch.
                    # The moving truck still plans against current crane positions.
                    cells = next(
                        (PortRoad(path, vehicle, reverse_from).cells for path, reverse_from in routes
                         if source['kind'] != 'quay' or not quay_clearance or not quay_clearance(path, None)),
                        None,
                    )
                    self.departures[order['id']] = (cells, required_work_lanes(order, vehicle, source))
            stops = {2: source['stop'], 4: target['stop']}
            self.trips[order['id']] = (vehicle, legs, stops)
            self.priority[order['id']] = travel_time

    def blocks(self, moving_id, parked_id, moving_step, parked_step):
        key = (moving_id, parked_id)
        if key not in self.conflicts:
            vehicle, legs, _ = self.trips[moving_id]
            parked_vehicle, _, stops = self.trips[parked_id]
            self.conflicts[key] = [
                (leg, departure) for leg, paths in legs.items() for departure, stop in stops.items()
                if any(route_conflicts_with_stop(path, vehicle, stop, parked_vehicle) for path in paths)
            ]
        return any(leg >= moving_step and departure >= parked_step
                   for leg, departure in self.conflicts[key])

    def can_dispatch(self, order, running):
        oid = order['id']
        return all(
            not self.blocks(oid, other['id'], 0, other['step'])
            and not self.blocks(other['id'], oid, other['step'], 0)
            for other in running
        )

    def can_depart(self, order, road_claims, work_lanes):
        cells, lanes = self.departures[order['id']]
        return (lanes.isdisjoint(work_lanes)
                and (cells is None or all(cells.isdisjoint(claim) for claim in road_claims.values())))

    def order_key(self, order):
        if order['status'] == 'running':
            # Favor trucks already leaving a work lane over new arrivals.
            return (0, -order['step'])
        return (1, -self.priority[order['id']])


class IECS:
    def __init__(self,db=':memory:',*,parking_shift=0.,parking_centres=None):
        self.parking_shift=parking_shift
        self.db=sqlite3.connect(str(db))
        self.db.execute('PRAGMA journal_mode=WAL')
        self.db.execute('PRAGMA synchronous=FULL')
        self._ticking=False
        self.db.execute('CREATE TABLE IF NOT EXISTS events (id INTEGER PRIMARY KEY, time REAL, kind TEXT, payload TEXT)')
        self.db.execute('CREATE TABLE IF NOT EXISTS checkpoint (id INTEGER PRIMARY KEY CHECK(id=1), payload TEXT)')
        self.events=deque(maxlen=100)
        self.open_waits = {}
        self.speed=1.; self.paused=False; self.time=0.
        self.road_claims={};self.planned_roads={};self.work_lanes={}
        self.port_roads={}
        self.vehicles={}; self.orders={}; self.containers={}; self.reserved={}; self.equipment={}
        self.sequence=0
        self.max_active_trucks=MAX_ACTIVE_TRUCKS
        self.port_dispatch=None
        self.transfer_adapter=None
        self.motion_guard=None
        self.quay_clearance=None
        self.step_gate=None
        parking_centres = parking_centres or {}
        for i in range(1,21):
            identity = f'ITT-{i:03d}'
            default_x = 138.639 + parking_shift
            default_y = (65 if i <= 10 else 160) + ((i - 1) % 10) * 5.4 + 2.2
            x, y = parking_centres.get(identity, (default_x, default_y))
            home = [x, y, .085]
            self.vehicles[identity]={'id':identity,'number':f'{i:02d}',
               'home':home,'position':home[:],'heading':-90.,'status':'idle','order':None,'load':None}
        self.event('session_started')
        self.checkpoint()

    @property
    def road_owner(self):
        return next(iter(self.road_claims),None)

    def gate_location(self,index=0,*,outbound=False):
        return gate(index,outbound=outbound,parking_shift=self.parking_shift)

    def event(self,kind,**payload):
        if isinstance(payload.get('order'), str):
            payload['evidence_clock'] = time.monotonic()
        item={'time':round(self.time,2),'kind':kind,**payload}; self.events.append(item)
        self.db.execute('INSERT INTO events(time,kind,payload) VALUES(?,?,?)',
                        (self.time,kind,json.dumps(payload,ensure_ascii=False)))
        if not self._ticking:self.db.commit()

    def checkpoint(self):
        self.db.execute('INSERT OR REPLACE INTO checkpoint VALUES(1,?)',
                        (json.dumps(self._snapshot_data(),ensure_ascii=False),))
        if not self._ticking:self.db.commit()

    def submit(self,flow,request_id=None,*,container_id=None,vehicle_id=None,source=None,target=None,size_ft=40):
        if flow not in FLOWS: raise ValueError('未知流程')
        if vehicle_id and (flow in ('gate_in','gate_out') or vehicle_id not in self.vehicles
                           or not vehicle_id.startswith('ITT-')):
            raise ValueError('请为场内运输指定已登记的集卡')
        if request_id:
            existing=next((o for o in self.orders.values() if o.get('request_id')==request_id),None)
            if existing:return existing['id']
        self.sequence+=1; n=self.sequence
        if source is None:
            source=quay(n) if flow=='unload' else self.gate_location(n) if flow=='gate_in' else yard('2C',2+((n-1)%40)*2)
        if target is None:
            target=yard('3C',2+((n-1)%40)*2) if flow in ('unload','gate_in','transfer') else quay(n) if flow=='load' else self.gate_location(n,outbound=True)
        if source['id'] in self.reserved or target['id'] in self.reserved:
            raise ValueError('源箱位或目标箱位已被预约')
        if any(c['location']==target['id'] for c in self.containers.values()):
            raise ValueError('目标箱位已占用')
        # Demonstration stock is explicit and isolated from production inventory.
        box=container_id or f'IECS-DEMO-{n:04d}'; oid=f'IECS-{n:05d}'
        if box in self.containers:raise ValueError('箱号已在本轮仿真中')
        self.containers[box]={'id':box,'size_ft':size_ft,'location':source['id'],
            'position':source['point'][:],'heading':0.,'owner':None,'version':0}
        self.orders[oid]={'id':oid,'request_id':request_id,'flow':flow,'name':FLOWS[flow],
            'status':'queued','vehicle':None,'container':box,'source':source,'target':target,
            'step':0,'step_name':'等待派车','progress':0.,'path':[],'path_index':0,
            'transfer_start':None,'transfer_end':None,'wait_reason':'','error':None,
            'created_at':self.time,'started_at':None,'completed_at':None,'elapsed_s':None,'wait_s':0.,
            'evidence_key':uuid4().hex}
        self.reserved[source['id']]=oid; self.reserved[target['id']]=oid
        if vehicle_id:self.orders[oid]['requested_vehicle']=vehicle_id
        self.event('order_created', order=oid, flow=flow, box=box, recorded_at=time.time(),
                   source=source['id'], target=target['id'], evidence_key=self.orders[oid]['evidence_key'])
        self.checkpoint()
        return oid

    def control(self,action,value=None):
        if action=='pause':self.paused=True
        elif action=='resume':self.paused=False
        elif action=='speed':
            value=float(value)
            if not math.isfinite(value) or not .1<=value<=20:raise ValueError('倍率范围 0.1–20')
            self.speed=value
        elif action=='reset':
            for v in self.vehicles.values():
                if v['id'].startswith('ITT'):
                    v.update(position=v['home'][:],heading=v.get('home_heading',-90.),status='idle',order=None,load=None)
            self.vehicles={k:v for k,v in self.vehicles.items() if k.startswith('ITT')}
            self.orders.clear();self.containers.clear();self.reserved.clear();self.equipment.clear()
            self.road_claims.clear();self.planned_roads.clear();self.work_lanes.clear()
            self.port_roads.clear()
            self.open_waits.clear()
            self.paused=False;self.time=0.;self.sequence=0
            self.max_active_trucks=MAX_ACTIVE_TRUCKS
            self.port_dispatch=None
        else:raise ValueError('未知控制')
        self.event(action,value=value);self.checkpoint()

    def assign(self,o,started_at=None):
        running=[task for task in self.orders.values() if task['status']=='running']
        if len(running)>=self.max_active_trucks:
            o['wait_reason']='等待可用车辆名额';return
        group=o.get('dispatch_group')
        if group and any(task.get('dispatch_group')==group for task in running):
            o['wait_reason']='等待泊位交接通道放行';return
        if self.port_dispatch:
            if not self.port_dispatch.can_depart(o, self.road_claims, self.work_lanes):
                o['wait_reason']='等待出车道路放行';return
            if not self.port_dispatch.can_dispatch(o, running):
                o['wait_reason']='等待交接点周边道路放行';return
        if o['flow'] in ('gate_in','gate_out'):
            vid=f'EXT-{o["id"][-5:]}'
            home=shift_x(GATE_ENTRY_STOP,self.parking_shift)
            self.vehicles[vid]={'id':vid,'number':f'E{int(vid[4:]):02d}','home':home,'position':home[:],
                    'heading':-90.,'status':'waiting_gate','order':None,'load':None}
            v=self.vehicles[vid]
        else:
            idle=[v for v in self.vehicles.values() if v['status']=='idle' and v['id'].startswith('ITT')]
            if o.get('requested_vehicle'):
                idle=[v for v in idle if v['id']==o['requested_vehicle']]
            else:
                idle=[v for v in idle if not v.get('parking_exit')]
            if not idle:o['wait_reason']='等待空闲集卡';return
            v=min(idle,key=lambda v:(distance(v['position'],o['source']['stop']),v['id']))
            v['status']='working'
        v['order']=o['id']
        o.update(vehicle=v['id'],status='running',wait_reason='',started_at=self.time if started_at is None else started_at)
        if o['flow']=='gate_in':
            v['load']=o['container'];c=self.containers[o['container']]
            c.update(location=v['id'],owner=v['id'],position=truck_load_point(v,c),
                     heading=v['heading'],version=1,waiting_gate=True)
            o['step']=2
        self.event('assigned',order=o['id'],vehicle=v['id'])

    def admit_gate(self,o,v):
        entry={'gate'}
        if o['flow']=='gate_out':entry.add(work_lane(o['source']))
        for lane in sorted(entry):
            if self.work_lanes.get(lane) not in (None,o['id']):
                o.update(step_name='闸外候场',wait_reason='等待入场车道 '+lane)
                return False
        self.work_lanes.update((lane,o['id']) for lane in entry)
        v['status']='entering_gate'
        if v['load']:self.containers[v['load']].pop('waiting_gate',None)
        self.event('gate_admitted',order=o['id'],vehicle=v['id'])
        return True

    def _move(self,o,v,end,dt,source=None,target=None):
        oid=o['id']
        required=required_work_lanes(o,v,target)
        for needed in sorted(required):
            if self.work_lanes.get(needed) not in (None,oid):
                o['wait_reason']='等待作业车道 '+needed;return False
        if not o['path']:
            def plan_path(crossing=None):
                return trip_route(v,o['step'],v['position'],end,source,target,crossing,
                                  parking_shift=self.parking_shift)

            if self.quay_clearance and any(loc and loc['kind']=='quay' for loc in (source,target)):
                obstacle=None
                for crossing in quay_crossings(v['position'],end,source,target):
                    path,reverse_from=plan_path(crossing)
                    obstacle=self.quay_clearance(path,self.containers[v['load']] if v['load'] else None)
                    if not obstacle:
                        o['path']=path
                        o['reverse_from']=reverse_from
                        break
                if not o['path']:
                    o['wait_reason']='岸桥通道受阻，等待可用引桥'+(f'（{obstacle}）' if obstacle else '')
                    return False
            else:
                o['path'],o['reverse_from']=plan_path()
            o['path_index']=1
            if self.port_dispatch:
                road=PortRoad(o['path'],v,o['reverse_from'])
                self.port_roads[oid]=road
                self.planned_roads[oid]=road.cells
            else:
                self.planned_roads[oid]=road_cells(o['path'])
        if oid not in self.road_claims:
            cells=self.planned_roads[oid]
            if any(not cells.isdisjoint(other) for other in self.road_claims.values()):
                o['wait_reason']='等待冲突路线放行';return False
            self.road_claims[oid]=cells
            self.work_lanes.update((needed,oid) for needed in required)
        o['wait_reason']=''
        remaining_time=dt
        while remaining_time>0 and o['path_index']<len(o['path']):
            dest=o['path'][o['path_index']];length=distance(v['position'],dest)
            if length<1e-8:o['path_index']+=1;continue
            delta=[dest[i]-v['position'][i] for i in range(3)]
            reversing=o.get('reverse_from') is not None and o['path_index']>=o['reverse_from']
            speed=TRUCK_REVERSE_SPEED if reversing else TRUCK_FORWARD_SPEED
            remaining=remaining_time*speed
            amount=min(remaining,length,TRUCK_MOTION_SUBSTEP) if self.motion_guard else min(remaining,length)
            proposed=[v['position'][i]+delta[i]*amount/length for i in range(3)]
            heading=math.degrees(math.atan2(delta[0],-delta[1]))
            if reversing:heading=(heading+360)%360-180
            conflict=self.motion_guard(v,proposed,heading) if self.motion_guard else None
            if conflict:
                o['wait_reason']='Collision wait: '+str(conflict)
                break
            v['position']=proposed
            v['heading']=heading
            remaining_time-=amount/speed
            if amount>=length-1e-8:o['path_index']+=1
        if v['load']:
            c=self.containers[v['load']];c['position']=truck_load_point(v,c);c['heading']=v['heading']
        if o['path_index']>=len(o['path']):
            self.road_claims.pop(oid,None);self.planned_roads.pop(oid,None)
            self.port_roads.pop(oid,None)
            if o['flow']=='gate_out' and o['step']<4:required.add('gate')
            self.work_lanes={name:owner for name,owner in self.work_lanes.items() if owner!=oid or name in required}
            o['path']=[];o.pop('reverse_from',None);return True
        if oid in self.port_roads:
            self.port_roads[oid].release_behind(o['path_index'],distance(v['position'],o['path'][o['path_index']]))
        return False

    def _transfer(self,o,v,pick,dt):
        location=o['source'] if pick else o['target']
        eq=location.get('equipment') or ('STS_01' if location['kind']=='quay' else 'RTG')
        if self.equipment.get(eq) not in (None,o['id']):
            o['wait_reason']='等待 '+eq;return False
        self.equipment[eq]=o['id'];o['wait_reason']='';c=self.containers[o['container']]
        if self.transfer_adapter and o.get('source_prim'):
            if not o.get('transfer_open'):
                o['transfer_open'] = True
                self.event('transfer_started', order=o['id'], equipment=eq, pick=pick)
            done=self.transfer_adapter(o,v,pick,dt)
            if not done:return False
            o.pop('transfer_open', None)
            c.update(location=v['id'] if pick else location['id'],owner=v['id'] if pick else None,
                     heading=v['heading'] if pick else 0.,version=c['version']+1)
            if not pick:c['position']=location['point'][:]
            v['load']=c['id'] if pick else None;self.equipment.pop(eq,None)
            self.event('transfer_completed',order=o['id'],box=c['id'],location=c['location'],equipment=eq,pick=pick)
            return True
        if o['transfer_start'] is None:
            o['transfer_start']=c['position'][:]
            o['transfer_end']=[*v['position'][:2],1.] if pick else location['point'][:]
            self.event('transfer_started',order=o['id'],equipment=eq,pick=pick)
        o['progress']=min(1.,o['progress']+dt/8.)
        t=o['progress'];a=o['transfer_start'];b=o['transfer_end'];high=max(a[2],b[2])+4
        if t<.3:
            p=[a[0],a[1],a[2]+(high-a[2])*t/.3]
        elif t<.7:
            q=(t-.3)/.4;p=[a[i]+(b[i]-a[i])*q for i in range(2)]+[high]
        else:p=[b[0],b[1],high+(b[2]-high)*(t-.7)/.3]
        c.update(position=p,location='SPREADER/'+eq,owner=eq)
        if t>=1:
            c.update(position=b[:],location=v['id'] if pick else location['id'],
                     owner=v['id'] if pick else None,heading=v['heading'] if pick else 0.,version=c['version']+1)
            v['load']=c['id'] if pick else None;self.equipment.pop(eq,None)
            self.event('transfer_completed',order=o['id'],box=c['id'],location=c['location'],equipment=eq,pick=pick)
            o['transfer_start']=None;o['transfer_end']=None;o['progress']=0.;return True
        return False

    def tick(self,dt):
        if not math.isfinite(dt) or dt<0:raise ValueError('Invalid dt')
        if self.paused:return
        self._ticking=True
        try:
            self._advance(dt)
        finally:
            self._ticking=False
            # All events and the checkpoint for this tick share one durable commit.
            if self.db.in_transaction:self.db.commit()

    def _advance(self,dt):
        dt=min(dt,.25)*self.speed;self.time+=dt
        orders=self.orders.values()
        if self.port_dispatch:
            batch = [o for o in orders if o['status'] != 'completed' and o['id'] in self.port_dispatch.trips]
            if batch:
                for order in orders:
                    if order['status'] == 'queued' and order['id'] not in self.port_dispatch.trips:
                        order['wait_reason'] = '等待全港联动完成'
                orders = sorted(batch, key=self.port_dispatch.order_key)
            else:
                self.port_dispatch = None
        for o in orders:
            if o['status']!='completed' and self.step_gate:
                reason=self.step_gate(o)
                if reason:
                    o['wait_reason']=reason
                    if o['status']=='running':o['wait_s']+=dt
                    continue
                o['wait_reason']=''
            if o['status']=='queued':self.assign(o,self.time-dt)
            if o['status']!='running':continue
            v=self.vehicles[o['vehicle']];step=o['step'];done=False
            if v['status']=='waiting_gate' and not self.admit_gate(o,v):
                o['wait_s']+=dt
                continue
            if v['status']=='entering_gate':
                o['step_name']='驶向入口前方'
                if self._move(o,v,shift_x(GATE_ENTRY_FRONT_STOP,self.parking_shift),dt,target={'kind':'gate_entry'}):
                    v['status']='working'
                if o['wait_reason']:o['wait_s']+=dt
                continue
            if step==0:
                o['step_name']='驶往源交接点'
                done=self._move(o,v,o['source']['stop'],dt,target=o['source'])
            elif step==1:
                o['step_name']='取箱交接';done=self._transfer(o,v,True,dt)
            elif step==2:
                o['step_name']='载箱运输';done=self._move(o,v,o['target']['stop'],dt,o['source'],o['target'])
            elif step==3:
                if o['flow']=='gate_out':
                    o['step_name']='载箱闸口交接';done=True
                else:
                    o['step_name']='目标放箱';done=self._transfer(o,v,False,dt)
            elif step==4:
                if o['flow']=='gate_out':
                    o['step_name']='载箱直行出闸'
                    done=self._move(o,v,shift_x(GATE_EXIT_END,self.parking_shift),dt,source=o['target'],target={'kind':'exit'})
                elif o['flow']=='gate_in':
                    o['step_name']='空车出闸'
                    done=self._move(o,v,shift_x(GATE_EXIT_END,self.parking_shift),dt,source=o['target'],target=self.gate_location(outbound=True))
                else:
                    o['step_name']='空车归位';done=self._move(o,v,v['home'],dt,source=o['target'])
            if o['wait_reason']:o['wait_s']+=dt
            if done:
                o['step']+=1;self.event('step_completed',order=o['id'],step=step,phase=o['step_name'])
                if o['step']==5:
                    elapsed=round(self.time-o['started_at'],2)
                    o.update(status='completed',step_name='完成',wait_reason='',completed_at=self.time,elapsed_s=elapsed)
                    v.update(status='idle' if v['id'].startswith('ITT') else 'departed',order=None)
                    if o['flow']=='gate_out':
                        v['load']=None
                        self.containers[o['container']].update(owner=None,version=2)
                    if v['id'].startswith('ITT'):v['heading']=v.get('home_heading',-90.)
                    self.reserved.pop(o['source']['id'],None);self.reserved.pop(o['target']['id'],None)
                    if o['target']['kind']=='gate':self.containers[o['container']]['location']='EXIT/'+o['container']
                    self.work_lanes={name:owner for name,owner in self.work_lanes.items() if owner!=o['id']}
                    self.event('order_completed',order=o['id'],vehicle=v['id'],flow=o['flow'],
                               elapsed_s=elapsed,wait_s=round(o['wait_s'],2),
                               queued_s=round(o['started_at']-o['created_at'],2))
        if dt:
            for order in self.orders.values():
                self.record_wait_transition(order, self.time - dt)
        if int(self.time)!=int(self.time-dt):self.checkpoint()

    def record_wait_transition(self, order, tick_start):
        order_id = order['id']
        reason = order['wait_reason']
        phase = order['step_name']
        active = self.open_waits.get(order_id)
        if active and active['reason'] == reason and active['phase'] == phase:
            return
        if active:
            self.open_waits.pop(order_id)
            duration = max(0., tick_start - active['from_s'])
            self.event('wait_ended', order=order_id, **active, until_s=round(tick_start, 2),
                       duration_s=round(duration, 2))
        if reason:
            opened = {'reason': reason, 'phase': phase, 'from_s': tick_start}
            self.open_waits[order_id] = opened
            self.event('wait_started', order=order_id, **opened)

    def snapshot(self):
        # The sampled routes contain only lists of numeric coordinates. Copy those
        # lists directly and let deepcopy handle all of the dynamic record fields.
        routes = [o['path'] for o in self.orders.values()]
        routes.extend(v['parking_exit'] for v in self.vehicles.values() if 'parking_exit' in v)
        memo = {}
        for path in routes:
            memo[id(path)] = [memo.setdefault(id(point), point[:]) for point in path]
        return copy.deepcopy(self._snapshot_data(), memo)

    def _snapshot_data(self):
        return {'name':'IECS','simulation_time':self.time,'paused':self.paused,
            'speed':self.speed,'road_owner':self.road_owner,'road_owners':list(self.road_claims),
            'work_lanes':self.work_lanes,'max_active_trucks':self.max_active_trucks,'vehicles':list(self.vehicles.values()),
            'orders':list(self.orders.values()),'containers':list(self.containers.values()),
            'reservations':self.reserved,'equipment':self.equipment,'events':list(self.events),
            'mode':'kinematic_demo','traffic_policy':'route_conflict_reservation'}

    def close(self):
        self.checkpoint();self.db.close()
